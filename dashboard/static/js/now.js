"use strict";
/* Now: the one screen that answers "what is the box doing?".

   The hero is the unified pool, drawn at the machine's own scale and split live by what
   holds it. The rack under it shows the lanes as bays, one seated. Then what the
   seated lane is doing, what happened lately, and the vitals of the machine. */

const TOTAL_FALLBACK = 121.6 * GIB;
const mibOf = s => {
  const match = typeof s === 'string' && s.match(/^\s*(\d+(?:\.\d+)?)\s*MiB\s*$/);
  const bytes = match ? Number(match[1]) * MIB_B : 0;
  return Number.isFinite(bytes) ? bytes : 0;
};

// The pool, split so the parts add up to the whole:
//   lane   the serving lane's own processes: its container's anonymous memory and their GPU memory, as the cockpit
//          counts them for a Load (collect_room); without that count, every GPU allocation (not reclaimable)
//   progs  the other programs of 1 GiB or more, named (their anonymous memory, their GPU memory): v1.70.2, discussion
//          #99, where another service held the box and the pool did not show it
//   other  everything else in use (the OS, the desktop, the cockpit, tools)
//   cache  page cache: reclaimable, and where a diffusion lane's mapped weights live
//   free   memory nobody holds
const MIB_B = 1024 * 1024;
function poolParts(){
  const m = (F.machine || {}).mem || {};
  const total = m.MemTotal || TOTAL_FALLBACK;
  const avail = m.MemAvailable != null ? m.MemAvailable : null;
  if (avail == null) return null;
  const rows = F.gpu?.procs;
  const gpuBytes = Array.isArray(rows) ? rows.reduce((a, p) => a + mibOf(p?.mem), 0) : 0;
  const inUse = Math.max(0, total - avail);
  // the cockpit's count, of the lane the page sees serve: during a Load it can be another's, and is not used then
  const r = F.room, s = servingEngine();
  const counted = !!r && typeof r.others_mib === 'number' && typeof r.serving_holds_mib === 'number'
    && (r.serving || null) === (s ? s[0] : null);
  const lane = counted ? Math.min(r.serving_holds_mib * MIB_B, inUse) : Math.min(gpuBytes, inUse);
  const progs = counted ? Math.min(r.others_mib * MIB_B, Math.max(0, inUse - lane)) : 0;
  const cache = Math.min(m.Cached || 0, avail);
  const free = Math.max(0, avail - cache);
  const other = Math.max(0, inUse - lane - progs);
  const others = counted ? (r.others || []).slice().sort((a, b) => b.mib - a.mib) : [];
  return {total, avail, inUse, lane, progs, cache, free, other, swap: (m.SwapTotal || 0) - (m.SwapFree || 0), counted, others};
}
// the other programs in words: the three largest, each with its GiB, on the GPU said so
const progsSaid = p => p.others.slice(0, 3).map(o => `${o.name} ${fmtGiB(o.mib * MIB_B)}${o.gpu ? ' on the GPU' : ''}`).join(', ');
const FLOOR = () => ((F.memFloor || {}).gib || 3) * GIB;
// the floor as the server says it: 3 GiB, or 2 while the DeepSeek lane serves (cockpit.py mem_floor_gib), and the
// tenth an operator's COCKPIT_DS4_MEM_FLOOR_GIB gives it, which a rounding to whole GiB would hide
const floorGiB = () => { const g = FLOOR() / GIB; return Number.isInteger(g) ? String(g) : g.toFixed(1); };

function renderPool(){
  const p = poolParts(); if (!p) return;
  // the box it is, once the cockpit has read it: a 64 GB DGX Spark shows its own scale and name
  setText('h-pool', boxName() ? `Unified memory of this ${boxName()}, shared by CPU and GPU` : 'Unified memory, shared by CPU and GPU');
  const s = servingEngine();
  const laneName = s ? laneLabel(s[0]) : null;
  setText('pool-used', (p.inUse / GIB).toFixed(1));
  setText('pool-of', `of ${(p.total / GIB).toFixed(1)} GiB in use`);
  setText('pool-free', (p.avail / GIB).toFixed(1));
  const room = p.avail - FLOOR();
  setText('pool-free-k', room > 0 ? `GiB available, ${(room / GIB).toFixed(1)} above the ${floorGiB()} GiB floor` : 'GiB available: under the floor');
  $('pool-freebox').className = 'pool-free' + (p.avail < 4 * GIB ? ' crit' : p.avail < 9 * GIB ? ' low' : '');
  // the sentence under the number says what holds the pool, in words
  let sub = '';
  if (s && (s[1].state === 'ready' || s[1].state === 'degraded')){
    sub = s[0] === VIDEO_UNIT ? `${laneName} maps its weights from the drive and streams them at every step: they sit in the page cache, and its working memory grows with the length and size of the video.`
      : isImageLane(s[0]) ? `${laneName} holds its encoder, DiT and VAE; each image adds its working memory while it is made.`
      : `${laneName} holds its weights and its KV pool: ${fmtGiB(p.lane)} on the GPU side of the pool.`;
  } else if (s && TRANSITIONAL.has(s[1].state)) sub = `${laneName} is loading: the pool fills as it boots.`;
  else if (s && s[1].state === 'stopping') sub = `${laneName} is stopping: its memory comes back in a moment.`;
  else sub = p.progs >= GIB ? `No lane holds the pool, and other programs hold ${fmtGiB(p.progs)}: ${progsSaid(p)}. Load one from the rack below.`
    : 'No lane holds the pool. Load one from the rack below.';
  if (s && p.progs >= GIB) sub += ` Other programs hold ${fmtGiB(p.progs)} beside it: ${progsSaid(p)}.`;
  setText('pool-sub', sub);
  // the reservoir: segments in proportion, labels only where they fit
  const parts = [['seg-lane', p.lane, laneName ? `${LANE_NAME[s[0]]} ${fmtGiB(p.lane, 0)}` : ''],
                 ['seg-progs', p.progs, p.progs ? `other programs ${fmtGiB(p.progs, 0)}` : ''],
                 ['seg-other', p.other, `system ${fmtGiB(p.other, 0)}`], ['seg-cache', p.cache, `cache ${fmtGiB(p.cache, 0)}`],
                 ['seg-free', p.free, `free ${fmtGiB(p.free, 0)}`]];
  parts.forEach(([id, v, lab]) => {
    const e = $(id); const pct = 100 * v / p.total;
    e.hidden = !(v > 0);   // its padding alone would draw a part that holds nothing
    e.style.flexBasis = pct.toFixed(2) + '%'; e.style.flexGrow = '0'; e.style.flexShrink = '0';
    const span = e.firstChild; setText(span, pct > 9 ? lab : '');
    e.title = lab;
  });
  $('seg-lane').classList.toggle('filling', !!(s && TRANSITIONAL.has(s[1].state)));
  // the lane's share of the pool in the lane's own hue
  $('seg-lane').style.setProperty('--hue', s ? `var(--lane-${LANE_META[s[0]].lane})` : 'var(--brand-lane)');
  $('floor').style.width = (100 * FLOOR() / p.total).toFixed(2) + '%';
  $('ticks').style.setProperty('--tick', (100 * 16 * GIB / p.total).toFixed(3) + '%');
  const scale = $('pool-scale');
  if (!scale.dataset.total || scale.dataset.total !== String(Math.round(p.total))){
    scale.dataset.total = String(Math.round(p.total)); clear(scale);
    [0, 32, 64, 96].forEach(g => scale.append(el('span', null, g ? g + ' GiB' : '0')));
    scale.append(el('span', null, (p.total / GIB).toFixed(1) + ' GiB'));
  }
  $('reservoir').setAttribute('aria-label', `Unified memory: ${fmtGiB(p.inUse)} in use of ${fmtGiB(p.total)}, ${fmtGiB(p.avail)} available`
    + (p.progs >= GIB ? `, other programs ${fmtGiB(p.progs)}` : ''));
  const lg = $('pool-legend'); clear(lg);
  const item = (color, label, v) => { const sp = el('span'); const i = el('i'); i.style.background = color; sp.append(i, label + ' '); sp.append(el('b', null, v)); lg.append(sp); };
  item(s ? `var(--lane-${LANE_META[s[0]].lane})` : 'var(--brand-lane)', laneName ? `${laneName}, ${p.counted ? 'its engine' : 'GPU allocations'}`
    : 'GPU allocations', fmtGiB(p.lane));
  if (p.progs > 0.05 * GIB) item('color-mix(in srgb, var(--warn) 34%, transparent)', `Other programs (${progsSaid(p)})`, fmtGiB(p.progs));
  item('var(--slate)', 'System and apps', fmtGiB(p.other));
  item('var(--steel)', 'Page cache', fmtGiB(p.cache));
  item('color-mix(in srgb, var(--ok) 45%, transparent)', 'Free', fmtGiB(p.free));
  if (p.swap > 0.05 * GIB) item('var(--warn)', 'Swap in use', fmtGiB(p.swap));
  // the head's other gauge, the GPU's
  const gu = F.gpu || {}, gt = gu.temp_c;
  setText('minigpu-v', F.gpu ? `${gu.use_pct != null ? gu.use_pct + ' %' : 'n/a'}${gt != null ? `, ${gt.toFixed(0)} °C` : ''}` : '…');
  $('mg-use').style.width = (gu.use_pct || 0) + '%';
  // the spine's gauge
  setText('minipool-v', `${(p.avail / GIB).toFixed(1)} GiB available`);
  $('mp-used').style.width = (100 * p.inUse / p.total).toFixed(1) + '%';
  $('mp-used').style.background = s ? `var(--lane-${LANE_META[s[0]].lane})` : 'var(--brand-lane)';
  $('mp-cache').style.width = (100 * p.cache / p.total).toFixed(1) + '%';
  $('mp-free').style.width = (100 * p.free / p.total).toFixed(1) + '%';
}

// ── the rack: a bay per lane ──────────────────────────────────────────────────
const BAYS = new Map();
const bayView = unit => unit === MISTRAL_5_NANO_UNIT && (F.ocEnabled === false || !agentReady())
  ? 'lanes' : LANE_META[unit].view;
function bay(unit){
  let b = BAYS.get(unit); if (b) return b;
  // a button a screen reader calls a button: its listitem role said "list item" for each of the 21 (accessibility audit, 2026-12-07)
  const root = el('button', 'bay'); root.type = 'button';
  const top = el('div', 'top'); const state = el('span', 'cap'); const kind = el('p', 'kind', laneKind(unit));
  top.append(makerMark(unit), state);
  const h = el('h3', null, LANE_META[unit].title);
  const desc = el('p', 'desc', LANE_META[unit].desc);
  const boot = el('div', 'bootbar'); boot.hidden = true;
  const line = el('div', 'facts-line');
  const foot = el('div', 'foot'); const act = el('span', 'act'); const note = el('span', 'faint'); note.style.fontSize = '12px';
  foot.append(note, act);
  root.append(top, h, kind, desc, boot, line, foot); root.title = LANE_META[unit].desc;
  // a new lane says so in pills at its top right, beside its name (NEW_LANES, BETA_LANES)
  const pills = lanePills(unit); if (pills) root.append(pills);
  b = {root, state, h, kind, desc, boot, line, act, note, sig: ''};
  root.addEventListener('click', () => {
    const e = engines()[unit];
    if (!installed(unit)) return toast(`${LANE_NAME[unit]} is not installed on this box. ${installHint(unit)}`, 'warn', 8000);
    if (seated(unit)) return showView(e.state === 'ready' || e.state === 'degraded' ? bayView(unit) : 'lanes');
    askJourney(laneTarget(unit) || LANE_TARGETS[unit][0]);
  });
  BAYS.set(unit, b); $('rack').append(root);
  return b;
}
function renderRack(){
  LANE_UNITS.forEach(unit => {
    const b = bay(unit), e = engines()[unit], has = installed(unit);
    const here = seated(unit);
    const st = e ? e.state : 'absent';
    // the two lanes at the top, where the box can hold them and does not have them yet: what the model is, and how to install it
    const offer = !has && ICON_LANES.has(unit) && laneFits(unit);
    b.root.className = 'bay' + (here && (st === 'ready' || st === 'degraded') ? ' seated' : '') + (TRANSITIONAL.has(st) || st === 'stopping' ? ' booting' : '')
      + (st === 'failed' || st === 'wedged' || st === 'orphan' ? ' broken' : '') + (!has ? ' absent' : '') + (ART_LANES.has(unit) ? ' fresh' : '')
      + (ICON_LANES.has(unit) ? ` with-icon ${ICON_LANES.get(unit).cls}` : '') + (offer ? ' offer' : '')
      // room at the name's end for the pills in the top right corner: one, or New and Beta
      + (NEW_LANES.has(unit) && BETA_LANES.has(unit) ? ' pills-2' : NEW_LANES.has(unit) || BETA_LANES.has(unit) ? ' pills-1' : '');
    cap(b.state, !has ? 'not installed' : stateLabel(e), !has ? '' : startKind(e) || stateKind(st), !has ? false : stateLive(st));
    const t = laneTarget(unit);
    // its version's official name once the lane says which it loads, the lane's own title before:
    // the title and a short version after it read "Nemotron 3.5 Bolt Bolt", and named the 27B's default by its id
    // Nano's checkpoint name does not contain its product name. Keep the checkpoint name visible on hover.
    const full = unit === MISTRAL_5_NANO_UNIT ? LANE_META[unit].title : (t && TARGET_NAME[t]) || LANE_META[unit].title;
    const [fam, rest] = nameParts(full, unit);
    if (unit === MISTRAL_5_NANO_UNIT) b.h.title = TARGET_NAME[t] || full;
    if (b.h.textContent !== full){ clear(b.h); b.h.append(fam); if (rest) b.h.append(' ', el('span', 'ver', rest)); }
    setText(b.kind, laneKind(unit));
    // the boot bar, when it boots
    if (e && TRANSITIONAL.has(st)){
      b.boot.hidden = false; clear(b.boot);
      const m = el('div', 'meter ' + startKind(e)); const i = el('i'); i.style.width = (startPct(unit, e) ?? 8).toFixed(1) + '%'; m.append(i); b.boot.append(m);
      b.boot.append(el('span', 'faint', e.held ? `${heldLabel(e)}: ${e.held}` : `${STATE_LABEL[st]}${e.detail && e.detail !== 'ready' ? ', ' + e.detail : ''}`
        + (e.elapsed ? `, ${fmtDur(e.elapsed)} elapsed, ${startLeft(unit, e)}` : '')));
    } else if (e && st === 'stopping'){
      b.boot.hidden = false; clear(b.boot);
      const m = el('div', 'meter indet'); m.append(el('i')); b.boot.append(m);
    } else b.boot.hidden = true;
    // facts: the engine it runs, then what this lane costs, measured on this box
    clear(b.line);
    const figures = el('div', 'figures'), label = engineLabel(unit), badge = engineBadge(unit);
    if (label){
      const engine = el('span', 'build');
      engine.title = label;
      if (badge) engine.append(badge);
      else engine.append(el('i', null, 'engine '), el('b', null, label));
      b.line.append(engine);
    }
    b.line.append(figures);
    const fact = (k, v) => { const sp = el('span', k === 'up' ? 'uptime' : null); sp.append(k + ' '); sp.append(el('b', null, v)); figures.append(sp); };
    if (offer) figures.append(el('span', null, ICON_LANES.get(unit).spec));
    else if (e) fact('boot', fmtMin(bootSeconds(unit)));
    const pool = e ? lanePool(unit, e) : null;
    if (pool) fact('KV pool', fmtK(pool));
    if (here && e && e.elapsed && (st === 'ready' || st === 'degraded')) fact('up', fmtDur(e.elapsed));
    if (unit === VIDEO_UNIT) fact('4 s clip', '10 to 13 min');
    if (unit === IMAGE_UNIT) fact('1024 image', laneTarget(IMAGE_UNIT) === 'image-turbo' ? 'about 7.5 s' : 'about 34 s');
    if (unit === IMAGE_H3_UNIT) fact('2048 image', 'about 16 s');
    const en = (F.units[unit] || {}).enabled;
    // installed on demand: a lane whose runtime is not built yet says its first Load builds it
    const unbuilt = has && SIDE_LANE[unit] && (F.lanesReady || {})[SIDE_LANE[unit]] === false;
    setText(b.note, offer ? '' : !has ? (laneFits(unit) ? LANE_INSTALL[unit] : NEEDS_128) : unbuilt ? 'built at its first Load' : en === 'enabled' ? 'starts at boot' : en === '?' ? '' : 'manual start');
    // the view's name as the button says it: "Open the agent", "Open transcription"
    const viewOpen = v => ({agent: 'the agent', transcribe: 'transcription'})[v] || v;
    const launch = unit === MISTRAL_5_NANO_UNIT ? 'Load' : 'Load this lane';
    const open = unit === MISTRAL_5_NANO_UNIT ? 'Agent' : viewOpen(LANE_META[unit].view);
    setText(b.act, offer ? 'Install help' : !has ? 'Not installed' : here ? (st === 'ready' || st === 'degraded' ? (bayView(unit) === 'lanes' ? 'Details' : `Open ${open}`) : 'Details') : launch);
    b.root.setAttribute('aria-label', `${LANE_META[unit].title}${NEW_LANES.has(unit) ? ', new' : ''}${BETA_LANES.has(unit) ? ', beta' : ''}: ${!has ? 'not installed' : stateLabel(e)}. ${b.act.textContent}.${badge ? ' ' + badge.title + '.' : ''}`);
  });
  soonBays();
}
// Lanes to come (2026-10-25): cards right after the two lanes that open the rack (ICON_LANES), which say no more than that
// and load nothing; the release that serves one replaces its card with its lane. Qwen named a Qwen4 27B at Apsara (22/09)
// with no date and has not published its weights. Mistral 5 Nano now has its own lane.
const SOONS = [
  {maker: 'qwen', art: true, title: 'Qwen4 27B', kind: 'Text, not released yet',
   desc: "Qwen's next 27B. It arrives here as a lane, measured on this box, the day Qwen publishes its weights.",
   note: 'announced by Qwen, no date yet', said: 'coming soon, not released yet',
   toast: 'Qwen4 27B is not released yet. It comes in an update.'},
];
const SOON_BAYS = [];
function soonBay(s){
  const root = el('button', 'bay soon' + (s.art ? '' : ' plain')); root.type = 'button';
  const top = el('div', 'top'); const state = el('span', 'cap');
  top.append(markOf(s.maker), state); cap(state, 'coming soon', '', false);
  const foot = el('div', 'foot'); const note = el('span', 'faint', s.note); note.style.fontSize = '12px';
  // an action of the same make, unseen and unread, gives the foot its neighbours' height: without it the
  // card's rule sat 13.5 px under theirs (measured on the branch cockpit, 2026-10-25)
  const room = el('span', 'act', 'Load this lane'); room.style.visibility = 'hidden'; room.setAttribute('aria-hidden', 'true');
  foot.append(note, room);
  root.append(top, el('h3', null, s.title), el('p', 'kind', s.kind), el('p', 'desc', s.desc), foot);
  root.setAttribute('aria-label', `${s.title}: ${s.said}.`);
  root.addEventListener('click', () => toast(s.toast, '', 6000));
  return root;
}
function soonBays(){
  if (!SOON_BAYS.length) SOONS.forEach(s => SOON_BAYS.push(soonBay(s)));
  const lead = BAYS.get(LANE_UNITS[ICON_LANES.size - 1]), rack = $('rack');
  if (!lead) return;
  let after = lead.root;
  SOON_BAYS.forEach(b => { if (after.nextSibling !== b) rack.insertBefore(b, after.nextSibling); after = b; });
}

// ── what starts with the box ──────────────────────────────────────────────────
// Each bay said "starts at boot" or "manual start", in words a screen reader was not given (a bay's name is its lane, its
// state and its verb), and this view changed neither: the lane the box starts was chosen in Lanes, under More, on a page
// whose every Load gives the boot to the lane it loads (2026-12-17). One panel under the lanes says it and changes it. The lanes of the
// GPU's turn are one choice, one at most or none, as the switch and the installer hold it: radio buttons, No lane first,
// then each lane that can take the boot now (bootOffered), in the rack's order. Each lane beside, and Speech, starts with
// the box or not on its own: a switch each. Every press asks first (base.js, askBoot) and what is lit is the box as it is.
const BOOT = {sig: null, sides: null};
function bootRadio(unit){
  const b = el('button', 'opt', unit ? LANE_NAME[unit] : 'No lane'); b.type = 'button'; b.setAttribute('role', 'radio'); b.dataset.unit = unit || '';
  b.addEventListener('click', () => {
    if (b.getAttribute('aria-checked') === 'true') return;
    if (unit) return askBoot(unit, true);
    const had = bootUnits()[0]; if (had) askBoot(had, false);
  });
  return b;
}
function bootSide(unit){
  const name = unit === SPEECH_UNIT ? 'Speech' : LANE_NAME[unit];
  const row = el('label', 'switch'), box = el('input'); box.type = 'checkbox'; box.dataset.unit = unit;
  box.setAttribute('aria-label', `Start with the box: ${name}`);
  row.append(box, el('span', null, name));
  box.addEventListener('click', ev => {
    ev.preventDefault();
    if (unit === SPEECH_UNIT) askAction('speech_boot', {verb: (F.speech || {}).boot ? 'disable' : 'enable'}, []);
    else askBoot(unit, (F.units[unit] || {}).enabled !== 'enabled');
  });
  return row;
}
// built again only when the lanes it lists change (one prepared, one removed), the focus kept on the lane it was on
function bootRebuild(box, key, units, make){
  const sig = units.join(' ');
  if (BOOT[key] === sig) return;
  const a = document.activeElement, on = a && box.contains(a) ? a.dataset.unit : null;
  BOOT[key] = sig; clear(box); units.forEach(u => box.append(make(u)));
  if (on != null){ const back = [...box.querySelectorAll('[data-unit]')].find(x => x.dataset.unit === on); if (back) back.focus(); }
}
// why the lane the box starts would not start, in words, or '': what the cockpit read of it, its runtime and the files its
// unit reads (lanes_ready, lanes_startable: what its Load brings back), or its GPU (a start that failed, issue #54)
function bootCannot(unit){
  const lane = SIDE_LANE[unit], e = engines()[unit] || {};
  return e.cannot ? `this GPU cannot start it: ${e.cannot}`
    : (F.lanesReady || {})[lane] === false ? 'cannot start as it is installed: its runtime is not built, which its Load does'
    : (F.lanesStartable || {})[lane] === false ? 'cannot start as it is installed: a file it reads is missing, which its Load brings back' : '';
}
function renderBoot(){
  const pick = $('boot-pick'); if (!pick) return;
  // nothing is said of systemd before the first state has come: a page just opened has read nothing yet
  const read = !!F.units && Object.keys(F.units).length > 0, mute = 'systemd did not say which lane starts with the box.';
  const at = bootUnits(), known = bootKnown(), why = busyWhy();
  bootRebuild(pick, 'sig', [''].concat(LANE_UNITS.filter(u => !BESIDE_UNITS.has(u) && bootOffered(u))), u => bootRadio(u || null));
  // two lanes left at boot (a unit enabled by hand) are no choice of one: none is lit, and either choice settles it
  const lit = at.length === 1 ? at[0] : !at.length && known ? '' : null;
  const rs = [...pick.querySelectorAll('[role="radio"]')];
  rs.forEach(b => {
    b.setAttribute('aria-checked', String(b.dataset.unit === lit));
    // No lane takes the boot from the lane that has it: with none known to take it from, it has nothing to do
    const idle = !b.dataset.unit && !at.length && !known;
    b.disabled = !!why || idle; b.title = why || (idle && read ? mute : '');
  });
  // one Tab stop, on the choice lit, else on the first that can be pressed: one that is off takes no focus, and the group's
  // only stop on it left the keyboard no way in. While the focus is on a choice the arrows moved it to, the stop is that
  // one: every frame put it back on the one lit, and Tab and Shift+Tab left the group from where the focus was not (code
  // review, 2026-12-23)
  const a = document.activeElement, held = rs.includes(a) && !a.disabled ? a : null;
  const stop = held || rs.find(b => b.dataset.unit === lit && !b.disabled) || rs.find(b => !b.disabled) || rs[0];
  rs.forEach(b => { b.tabIndex = b === stop ? 0 : -1; });
  const line = $('boot-line'), cant = at.length === 1 ? bootCannot(at[0]) : '';
  setText(line, at.length > 1 ? `${listed(at.map(u => LANE_NAME[u]))} are ${at.length > 2 ? 'all' : 'both'} set to start with the box, which starts one lane at most: `
      + 'choose the one to keep, or No lane, which takes them off one at a time.'
    // a lane that cannot start as it is installed, or on this GPU, was said to start, with how long it takes (code review,
    // 2026-12-23): its unit fails at every boot until its Load brings back what it lacks
    : cant ? `${LANE_NAME[at[0]]} is set to start with the box, and ${cant}.`
    : at.length ? `${LANE_NAME[at[0]]} starts with the box, and answers ${readyIn(at[0])} after it.`
    // and until when: a Load gives the boot to the lane it loads (code review, 2026-12-23)
    : known ? `No lane starts with the box: after a boot none serves until one is loaded here, or started on the box. ${LOAD_GIVES_BOOT}`
    : read ? mute : '');
  line.classList.toggle('warn-t', at.length > 1 || !!cant);
  // the lanes beside, each on its own
  const sides = $('boot-sides'), speech = F.speech || {};
  bootRebuild(sides, 'sides', [EMBED_UNIT, CLIPSTRAL_UNIT, OCR_UNIT].filter(bootOffered).concat(speech.installed ? [SPEECH_UNIT] : []), bootSide);
  const boxes = [...sides.querySelectorAll('input')];
  boxes.forEach(box => {
    const u = box.dataset.unit, no = why || bootRefused(u);
    box.checked = u === SPEECH_UNIT ? !!speech.boot : (F.units[u] || {}).enabled === 'enabled';
    box.disabled = !!no; box.title = box.parentNode.title = no;
  });
  sides.hidden = $('boot-sides-label').hidden = !boxes.length;
}
// the arrow keys move the focus over the choices, and Enter or Space asks for the one it is on: what the box starts is a
// change that asks first, so the arrows never ask by themselves (as the GPU clock cap's, ops.js)
function wireBoot(){
  const pick = $('boot-pick'); if (!pick) return;
  pick.addEventListener('keydown', ev => {
    const step = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
    if (!step || ev.altKey || ev.ctrlKey || ev.metaKey) return;
    ev.preventDefault();
    const live = [...pick.querySelectorAll('[role="radio"]')].filter(b => !b.disabled); if (!live.length) return;
    const i = live.indexOf(document.activeElement), next = live[(Math.max(0, i) + step + live.length) % live.length];
    // the group's one Tab stop goes with the focus (a roving tabindex), as a group of radio buttons keeps it
    pick.querySelectorAll('[role="radio"]').forEach(b => { b.tabIndex = b === next ? 0 : -1; });
    next.focus();
  });
}
on('busy', () => renderBoot());

// ── the spine's serving capsule, and its line of light ────────────────────────
// the line at the foot of the head: the lane's hue while it serves, filling as it loads, amber as it stops, red when broken
function beam(kind, pct, lane){
  const b = $('beam'); if (!b) return;
  b.className = 'beam ' + kind; b.firstChild.style.width = pct.toFixed(1) + '%';
  b.style.setProperty('--hue', lane ? `var(--lane-${lane})` : 'transparent');
}
function renderServing(){
  const s = servingEngine();
  if (!s){
    $('serving-lamp').className = 'lamp';
    $('serving-mark').hidden = true;
    if ($('serving-name').textContent !== 'Nothing is serving'){ clear($('serving-name')); $('serving-name').append(el('span', 'fam', 'Nothing is serving')); }
    $('serving-name').className = ''; $('serving').title = ''; beam('', 0);
    setText('lanebtn', 'Load a lane'); $('lanebtn').classList.add('primary');
    setPageTitle('Alzeo cockpit');
    const u = bootUnit();
    setText('serving-sub', !F.units || !Object.keys(F.units).length ? '' : u ? `${LANE_NAME[u]} starts at boot; load a lane from Lanes`
      : bootKnown() ? 'no lane starts at boot; load one from Lanes' : 'load a lane from Lanes');
    sayOnce('lane', 'nothing serving');
    return;
  }
  const [unit, e] = s, st = e.state;
  $('serving-lamp').className = 'lamp ' + (startKind(e) || stateKind(st) || '') + (stateLive(st) === 'live' ? ' live' : '');
  // the maker's mark of what serves
  const mark = $('serving-mark'), src = `/static/img/logos/${LANE_META[unit].maker}.svg`;
  if (mark.firstChild.getAttribute('src') !== src) mark.firstChild.setAttribute('src', src);
  mark.hidden = false;
  const [fam, rest] = nameParts(unit === MISTRAL_5_NANO_UNIT ? LANE_META[unit].title : laneLabel(unit), unit), nm = $('serving-name');
  if (nm.textContent !== `${fam}${rest ? ' ' + rest : ''}, ${stateLabel(e)}`){
    // three parts: a name too long for its place is cut, its state never is
    clear(nm); nm.append(el('span', 'fam', fam)); if (rest) nm.append(el('span', 'ver', ' ' + rest)); nm.append(el('span', 'sep', ', '), el('span', 'st', stateLabel(e)));
  }
  nm.className = startKind(e) || stateKind(st);
  setText('lanebtn', 'Change lane'); $('lanebtn').classList.remove('primary');
  // the browser's tab says it too: several boxes are several tabs
  setPageTitle(`${fam}, ${stateLabel(e)} · Alzeo`);
  beam(TRANSITIONAL.has(st) ? (startKind(e) === 'err' ? 'err' : 'load') : st === 'stopping' ? 'stop' : stateKind(st), TRANSITIONAL.has(st)
    ? startPct(unit, e) ?? 2 : 100, LANE_META[unit].lane);
  let sub = '';
  const l = F.load || {};
  if ((st === 'ready' || st === 'degraded') && unit === VIDEO_UNIT) sub = VID_NOW.label || 'idle, one video at a time';
  else if ((st === 'ready' || st === 'degraded') && isImageLane(unit)) sub = IMG_NOW.label || 'idle, one image at a time';
  // the transcribe lane serves no text: no load and no KV pool are read for it, only its own port
  // (its unit's Conflicts= keep it beside no text lane, so the text port is closed) (review of v1.53.0, 2026-11-19)
  else if ((st === 'ready' || st === 'degraded') && unit === TRANSCRIBE_UNIT) sub = 'speech to text, on its own port' + (e.elapsed ? `, up ${fmtDur(e.elapsed)}` : '');
  else if (st === 'ready' || st === 'degraded') sub = (loadWords(l) || 'idle') + (F.pool ? `, KV pool ${Math.round(100 * physTokens(l) / F.pool)} %` : '') + (e.elapsed ? `, up ${fmtDur(e.elapsed)}` : '');
  else if (TRANSITIONAL.has(st)) sub = [e.elapsed ? `${fmtDur(e.elapsed)} elapsed` : '', startLeft(unit, e)].filter(Boolean).join(', ');
  else if (st === 'stopping') sub = `${e.state_elapsed != null ? fmtDur(e.state_elapsed) : ''} elapsed`;
  // the engine first, what it does after: « SGLang 1.0.0 · idle, KV pool 3 %, up 2 h »
  setText('serving-sub', [engineLabel(unit), sub].filter(Boolean).join(' · '));
  const whole = `${nm.textContent}\n${$('serving-sub').textContent}`; if ($('serving').title !== whole) $('serving').title = whole;
  sayOnce('lane', `${laneLabel(unit)}: ${stateLabel(e)}`);
}

// ── connect a client: the address, the model and the key, ready to copy ───────
// Asked on 2026-10-18: the address to give a client, plain and in sight, for whoever reads nothing else. The proxy
// listens where its unit says (api, read every 30 s); everywhere, it answers on the address this page was reached by.
const API = {d: null, model: '', target: null, said: ''};
on('api', d => { API.d = d; renderApi(); });
function readApiModel(d = {}){
  API.model = (d.info || {}).served_model_name || '';
  API.target = d.served_target || null;
  renderApi();
}
on('engine_info', readApiModel);
on('engine_info_down', () => { if (lastState?.engine_info?.data?.error) readApiModel(); });
on('lifecycle', () => renderApi());
on('lifecycle_down', () => renderApi());
const LOOPBACK = ['127.0.0.1', 'localhost', '::1'];
const apiUrl = (d, host) => `${d.tls ? 'https' : 'http'}://${host.includes(':') ? '[' + host + ']' : host}:${d.port}`;
function apiBase(d){
  // a proxy on every interface answers on the address this page was reached by; one bound to an address, on that one.
  // An IPv6 address comes in brackets from location.hostname: unwrapped, or "[[::1]]" (review of v1.45.1)
  const any = !d.bind || d.bind === '0.0.0.0' || d.bind === '::';
  const host = any ? location.hostname.replace(/^\[(.*)\]$/, '$1') : d.bind;
  return {host, base: apiUrl(d, host)};
}
// A failed read has a new timestamp but no usable model or service state.
// Keep the Model row, the copied command and the local test in agreement.
const apiReadFailed = () => lastState?.engine_info?.data?.error || lastState?.lifecycle?.data?.error;
function apiTextModel(s){
  if (!s || !API.target || s[1].target !== API.target || !textReady() ||
      apiReadFailed() || modelReadBeforeStart(lastState, s[1])) return '';
  return API.model;
}
function probeTarget(){
  const s = servingEngine();
  if (!API.d || !apiTextModel(s) || s[1].state !== 'ready' || cannotWhy('smoke')) return '';
  return JSON.stringify([s[0], API.target, API.model, !!F.config.dry_run]);
}
function updateProbe(){
  const button = $('api-probe'), s = servingEngine();
  const offer = !!API.d && textReady() && !cannotWhy('smoke');
  const why = !offer ? '' : apiReadFailed() ? 'Waiting for a fresh reading of the model and service.' : !probeTarget() ?
    (s[1].state === 'ready' ? 'Waiting for the model name and variant to match.' : 'Wait for the model to be ready.') : busyWhy();
  if (!offer && document.activeElement === button) $('api-heading').focus();
  show(button, offer);
  button.setAttribute('aria-disabled', why ? 'true' : 'false');
  button.title = why;
  let note = why;
  if (offer && !why){
    const j = (F.job?.recent || []).find(x => x.action === 'smoke' && !x.dry_run &&
      x.params?.expect_model === API.model && x.params?.expect_target === API.target);
    // Job history survives an engine restart. Both times below come from
    // this Spark, so a client clock offset cannot revive an earlier result.
    const age = s[1].elapsed, sample = lastState?.lifecycle?.ts;
    if (j?.ended && !j.result?.stopped && Number.isFinite(age) && Number.isFinite(sample)
        && j.started > sample - age){
      note = 'Last test at ' + clockTime(j.ended) + ' · ' + probeResult(j.result || {}, j.status === 'done', API.model);
    }
  }
  if (!note && document.activeElement === $('api-probe-note')) (offer ? button : $('api-heading')).focus();
  setText('api-probe-note', note);
  show('api-probe-note', !!note);
  if (SHEET?.name === 'smoke') SHEET.reviewValid?.();
}
on('busy', updateProbe);
$('api-probe').addEventListener('click', () => {
  const target = probeTarget();
  if (!target || busyWhy()) return;
  let expired = '', notice = '';
  function reviewValid(){
    if (SHEET?.reviewValid !== reviewValid || SHEET.running) return false;
    const go = $('sh-go'), status = $('sh-status'), current = probeTarget();
    if (target !== current && !expired) expired = current ?
      'The model or test settings changed. Cancel and review the Model row.' :
      'The model is no longer ready for this test. Cancel and check Now.';
    const why = expired || busyWhy();
    if (why && document.activeElement === go) $('sh-cancel').focus();
    go.disabled = !!why;
    if (expired || !status.textContent || (notice && status.textContent === notice)){
      notice = why;
      setText(status, notice);
      status.className = notice ? 'status err' : 'status';
    }
    return !why;
  }
  function onClose(){
    if ($('api-probe').hidden) OPENER.sheet = $('api-heading');
  }
  askAction('smoke', {expect_model:API.model, expect_target:API.target}, [], {reviewValid, onClose});
});

function renderApi(){
  const d = API.d, box = $('api-facts'), row = $('api-copy');
  updateProbe();
  if (!d || !box) return;
  const {host, base} = apiBase(d);
  // the proxy's own interface decides who can reach it, not the address this page was opened by: a page opened on
  // the box (127.0.0.1) said a proxy on every interface listened on the box only (captures of 2026-11-09)
  const boxOnly = LOOPBACK.includes(d.bind);
  const others = !boxOnly && LOOPBACK.includes(host) ? (d.addresses || []).map(a => `${apiUrl(d, a.addr)}/v1 (${a.iface})`) : [];
  const s = servingEngine(), model = apiTextModel(s);
  const modelSaid = model || (!servingEngine() ? 'nothing serves now' : !textReady() ? 'no text lane serves now' : 'reading the lane that serves…');
  // with client keys, the proxy refuses every other key, the cockpit's login included (keepalive-proxy.py, its wall)
  const keySaid = d.client_keys ? "a client key of yours, from the proxy's keys file: it refuses any other, the cockpit's login included"
    : `the cockpit's login, in ${d.key_file} on the box`;
  // the header through a descriptor, never an argument of curl's, where any local user reads it in /proc (the rule of
  // tests/test_no_secret_in_argv.py, which caught this command at first)
  const keyHeader = `@<(printf 'Authorization: Bearer %s\\n' "${d.client_keys ? '$YOUR_CLIENT_KEY' : `$(cat ${d.key_file})`}")`;
  const m = model || 'MODEL';
  // 2,048 and not 8: a lane that reasons first spent the 8 on it and answered nothing (the smoke's reason too)
  // claude-local sets Claude Code up for the lane that serves (proxy, key, model, budgets: docs/clients.md); the test
  // reads the key from its file, on the box, and never shows it
  const testCmd = `curl -s ${base}/v1/chat/completions -H ${keyHeader} -H 'Content-Type: application/json' -d '{"model":"${m}","messages":[{"role":"user","content":"Say ok."}],"max_tokens":2048}'`;
  // the transcribe lane serves no text: once it answers (ready or degraded, like the capsule), its own
  // address is the one to give a client, and the proxy's rows say they do not reach it (review of v1.53.0, 2026-11-19)
  const tr = transcribeReady() && d.transcribe && d.transcribe.installed ? d.transcribe : null;
  // the transcribe test, copied from its field like the others: the key read from its file, never an argument
  const trCmd = tr ? `printf 'Authorization: Bearer %s\\n' "$(cat ${d.key_file})" | curl -s ${tr.base}/v1/audio/transcriptions -H @- -F file=@meeting.wav -F language=fr` : '';
  const rows = [
    ['OpenAI API', `${base}/v1`, 'wrap', `${base}/v1`, 'Copy the OpenAI API address'],
    ['Anthropic API', base, 'wrap', base, 'Copy the Anthropic API address'],
    ['Model', modelSaid, 'wrap', model, 'Copy the model name'],
    ['Key', keySaid, 'wrap'],
    ['Claude Code', 'claude-local', 'wrap', 'claude-local', 'Copy the Claude Code launcher'],
    // one of Vibe's own models once Vibe is on the box (clients/vibe-gen.py, docs/vibe.md): what is written there names the
    // box's own key and plain http, so behind client keys or a certificate the page to read, and no command to copy
    !(s && s[0] === MISTRAL_5_NANO_UNIT) ? [null, null]
      : d.client_keys || d.tls ? ['Mistral Vibe', `on this box it needs ${d.client_keys ? 'a client key of its own' : 'the https address'} first: docs/vibe.md`, 'wrap']
      : ['Mistral Vibe', 'vibe --model mistral-5-nano-local', 'wrap', 'vibe --model mistral-5-nano-local', 'Copy the Mistral Vibe command'],
    // the test is offered only when a model is known: copied with "MODEL" in it, it would be refused by a
    // proxy with no text lane behind it (review of v1.53.0, 2026-11-19)
    model ? ['Test call', d.client_keys ? 'a curl call, with your client key in $YOUR_CLIENT_KEY' : 'a curl call, with the key read from its file on the box', 'wrap', testCmd, 'Copy a test call']
      : ['Test call', d.client_keys ? 'a curl call, with your client key in $YOUR_CLIENT_KEY' : 'a curl call, with the key read from its file on the box', 'wrap'],
    boxOnly ? ['Other machines', `the proxy listens on this box only (PROXY_BIND=${d.bind}): PROXY_BIND=0.0.0.0 ./install.sh opens it, the key still the gate`, 'wrap']
      : others.length ? ['From another machine', others.join('\n'), 'wrap lines'] : [null, null],
    // part of the proxy's settings in a file the cockpit cannot read: what it sets is not known here (review of v1.45.1)
    d.env_unread ? ['Not read', "the proxy's environment file: if it sets a certificate the address is https, and with client keys only those are taken", 'wrap'] : [null, null]];
  if (tr) rows.unshift(['Speech to text', tr.base, 'wrap', tr.base, 'Copy the transcribe address'],
                       ['Its routes', '/v1/audio/transcriptions, /v1/realtime (websocket)', 'wrap'],
                       [`Proxy ${proxyPort()}`, 'has no text engine behind it now and does not relay this lane: it answers 503', 'wrap'],
                       // a copied test reads the box's key from its file, never an argument of the command
                       ['Transcribe test', 'a curl call to the lane, with the key read from its file on the box', 'wrap', trCmd, 'Copy a transcribe test']);
  // the unit not read: the proxy's usual port, said as a guess (review of v1.45.1)
  const aside = !d.known ? `its port not read: ${d.port} assumed` : boxOnly ? 'from this box only' : 'OpenAI and Anthropic APIs';
  // built again only when what it says changed: rebuilt at every tick of the lanes (2 s), a selection or a focus on
  // it was lost within two seconds (review of v1.45.1)
  const said = JSON.stringify([rows, aside]);
  if (said === API.said) return;
  API.said = said;
  setText('api-aside', aside);
  const fk = focusKey(box);
  clear(box);
  rows.forEach(([k, v, cls, copy, label]) => {
    if (v == null) return;
    box.append(el('dt', null, k));
    const dd = el('dd', cls || null);
    dd.append(document.createTextNode(v));
    if (copy){
      const button = copyIconButton(copy, label);
      button.dataset.fk = 'api-' + k;
      dd.append(button);
    }
    box.append(dd);
  });
  if (fk && !refocus(box, fk)) $('api-heading').focus();
  if (row.children.length) return;
  const a = el('a', 'btn sm ghost', 'Every client, step by step'); a.href = 'https://github.com/hasso5703/alzeo/blob/main/docs/clients.md';
  a.target = '_blank'; a.rel = 'noopener'; row.append(a);
}

// ── activity: what the seated lane is doing ───────────────────────────────────
function renderActivity(){
  const s = servingEngine(), fx = $('act-facts');
  const l = F.load || {};
  if (!s){
    setText('act-title', 'Activity'); setText('act-v', 'Idle'); setText('act-k', 'no lane is loaded');
    const u = bootUnit();
    facts(fx, u ? [['Boot lane', LANE_NAME[u]], ['Loads in', readyIn(u)]] : [['Boot lane', bootKnown() ? 'none' : 'unknown']]); return;
  }
  const [unit, e] = s;
  if (TRANSITIONAL.has(e.state)){
    const pct = startPct(unit, e), level = startLevel(e);
    setText('act-title', `Booting ${laneLabel(unit)}`); setText('act-v', level === 'still' ? 'Barely moving' : level === 'long' ? 'Longer than usual' : pct != null ? Math.round(pct) + ' %' : '…'); setText('act-k', STATE_LABEL[e.state] + (e.detail && e.detail !== 'ready' ? `, ${e.detail}` : ''));
    const stages = e.stages && e.stages.length ? e.stages : ALL_STAGES;
    facts(fx, [['Stages done', `${(e.stage_done || []).length} of ${stages.length}`], ['Elapsed', e.elapsed ? fmtDur(e.elapsed) : 'just started'],
               ['Usually', startLeft(unit, e) || null, 'wrap' + (level === 'normal' ? '' : startKind(e) === 'err' ? ' err-t' : ' warn-t')]]
      .concat(e.held ? [] : startFacts(e).map(([k, v]) => [k, v, 'wrap'])));
    return;
  }
  if (unit === VIDEO_UNIT){
    setText('act-title', 'Video');
    const r = VID_NOW.run || {};
    if (r.phase === 'denoise' && r.step != null){ setText('act-v', `${r.step} of ${r.steps}`); setText('act-k', `denoising steps, ${r.s_per_step ? r.s_per_step.toFixed(1) + ' s each' : ''}`); }
    else if (r.phase){ setText('act-v', r.phase === 'encode' ? 'Prompt' : 'Decoding'); setText('act-k', r.label); }
    else { setText('act-v', 'Idle'); setText('act-k', 'one video at a time on this lane'); }
    facts(fx, [['Left, about', r.left_s != null ? fmtDur(r.left_s + (r.phase === 'denoise' ? 25 : 0)) : null], ['Up', e.elapsed ? fmtDur(e.elapsed) : null],
               ['Listens on', `127.0.0.1:${VID_NOW.port || 30022}, behind this cockpit`]]);
    if (r.phase === 'denoise' && r.steps) push('act', 100 * r.step / r.steps, 120);
    drawSpark($('act-spark'), 'act', cssVar('--brand'), 100, {what: 'Activity', empty: 'no video yet in this window'});
    return;
  }
  if (isImageLane(unit)){
    setText('act-title', 'Images'); setText('act-v', IMG_NOW.label ? 'Busy' : 'Idle'); setText('act-k', IMG_NOW.label || 'one image at a time on this lane');
    facts(fx, [['Up', e.elapsed ? fmtDur(e.elapsed) : null],
               ['Listens on', `127.0.0.1:${imgNowPort(unit)}, behind this cockpit`]]);
    imgPortAsk(unit);
    return;
  }
  if (unit === TRANSCRIBE_UNIT){
    // no text engine on this lane: nothing of SGLang's load is read for it, so no request count and no
    // KV pool here, only where it answers (its port, from the api collector) and how long it is up
    const tr = (API.d && API.d.transcribe) || {};
    setText('act-title', 'Speech to text');
    setText('act-v', 'on its own port');
    setText('act-k', `the proxy on ${proxyPort()} is a text client and does not relay it`);
    facts(fx, [['Listens on', tr.base || 'http://127.0.0.1:30036', 'wrap'], ['Up', e.elapsed ? fmtDur(e.elapsed) : null]]);
    SERIES.act = []; drawSpark($('act-spark'), 'act', cssVar('--brand'), 4, {what: 'Activity', empty: 'not counted on this page'});
    return;
  }
  // a text lane
  const n = runningReqs(l), w = waitingReqs(l);
  setText('act-title', 'Requests'); setText('act-v', String(n)); setText('act-k', (n ? 'running' : 'nothing running') + (n || w ? `, ${w} waiting` : ''));
  push('act', n, 180); drawSpark($('act-spark'), 'act', cssVar('--brand'), requestScale('act'), {what: 'Requests running', empty: 'quiet so far'});
  const held = physTokens(l);
  // a long prompt the cache could not serve, with how far it has got, so a wait is not taken for a hang (issue #61;
  // said by the Now view's lede before, gone with it on 2026-11-08)
  facts(fx, [['Computing its prompt', n === 1 && F.prompt ? promptProgress(F.prompt) : null, 'wrap'],
             ['KV pool held', F.pool ? `${fmtN(held)} of ${fmtN(F.pool)} tokens` : 'waiting for the engine'],
             ['One prompt, at most', singleLimit() ? `about ${fmtK(singleLimit())} tokens` : null],
             ['Generation probe', F.canaryTxt || null], ['Up', e.elapsed ? fmtDur(e.elapsed) : null]]);
}
on('canary', d => {
  let txt;
  if (d.skipped && !textReady()) txt = imageServing() ? 'no text engine (the image lane serves)' : videoServing() ? 'no text engine (the video lane serves)' : transcribeServing() ? 'no text engine (the NVIDIA Nemotron Transcribe lane serves)' : 'no text engine';
  // the Kolibri lane is not probed: the last Qwen lane's result read as its own (review, 2026-10-14)
  else if (d.skipped && (servingEngine() || [])[0] === KOLIBRI_UNIT) txt = `not run: ${d.why || 'the Kolibri-1 lane is checked by its own /health'}`;
  else if (d.skipped && isVllmTable((servingEngine() || [])[0])) txt = `not run: ${d.why || b12xName((servingEngine() || [])[0]) + ' is checked by its own /health'}`;
  else if (d.skipped && isLlamacpp((servingEngine() || [])[0])) txt = `not run: ${d.why || llamacppName((servingEngine() || [])[0]) + ' is checked by its own /health'}`;
  else if (d.skipped && isTensorfold((servingEngine() || [])[0])) txt = `not run: ${d.why || tensorfoldName((servingEngine() || [])[0]) + ' is checked by its own /health'}`;
  // ds4-dfm-rs has no /health: its GET /v1/models says it serves, and a generation would write its KV to the disk
  else if (d.skipped && isDs4((servingEngine() || [])[0])) txt = `not run: ${d.why || `the ${LANE_NAME[DEEPSEEK_V41_UNIT]} lane is checked by its GET /v1/models`}`;
  else if (d.skipped && d.last_ok == null) txt = 'not yet run';
  else if (d.fails > 0) txt = `${d.fails} failure${d.fails > 1 ? 's' : ''} in a row: ${d.last_err || ''}`;
  else if (d.last_ok) txt = `ok, ${d.latency} s` + (d.skipped ? ` (skipped this round: ${d.why || 'busy'})` : '');
  else txt = 'idle';
  F.canaryTxt = txt; F.canary = d;
});

// ── the timeline: events, a row kept once drawn ───────────────────────────────
const EVT_KIND = {boot: 'clay', state: 'gold', job: 'cool', kernel: 'ember', guard: 'ember', belt: 'clay', error: 'clay'};
function evtDot(ev){
  if (/failed|wedged|crash|killed/.test(ev.msg)) return 'clay';
  if (/→ ready|ready$/.test(ev.msg)) return 'ok';
  return EVT_KIND[ev.kind] || '';
}
// Group consecutive NV_ERR_NO_MEMORY messages. The timeline survives updates,
// so include events written in the older "GPU driver refused" format.
function foldEvents(evs){
  const out = [];
  evs.forEach(ev => {
    const m = ev.kind === 'kernel' && (ev.msg.match(/^Kernel logged (\d+) NV_ERR_NO_MEMORY messages?$/)
      || ev.msg.match(/^GPU driver refused (\d+) allocation/));
    const last = out[out.length - 1];
    if (m && last && last.fold){ last.n += Number(m[1]); last.first = ev.ts; last.count++; return; }
    out.push(m ? {ts: ev.ts, first: ev.ts, kind: 'kernel', fold: true, n: Number(m[1]), count: 1, msg: ev.msg} : ev);
  });
  return out.map(e => {
    if (!e.fold) return e;
    const msg = `Kernel logged ${e.n} NV_ERR_NO_MEMORY message${e.n === 1 ? '' : 's'}`;
    if (e.count === 1) return {ts: e.ts, kind: 'kernel', msg};
    return {ts: e.ts, kind: 'kernel', msg: `${msg}, ${clockTime(e.first)} to ${clockTime(e.ts)}`, key: 'fold' + e.first};
  });
}
const phoneTimeline = window.matchMedia?.('(max-width:720px)');
function timelineFocus(phone = phoneTimeline?.matches){
  const box = $('now-timeline');
  if (phone && box.children.length > 3){
    if (box.getAttribute('tabindex') !== '0') box.setAttribute('tabindex', '0');
  } else if (box.hasAttribute('tabindex')) box.removeAttribute('tabindex');
}
phoneTimeline?.addEventListener?.('change', () => timelineFocus());

function renderEvents(box, n){
  if (!box) return;
  const evs = foldEvents(((F.life || {}).events || []).slice().reverse()).slice(0, n);
  if (!evs.length){ if (!box.querySelector('.none')){ clear(box); box.append(el('li', 'none faint', 'No event yet in this cockpit session.')); } return; }
  box.querySelectorAll('.none').forEach(x => x.remove());
  const seen = {}; const keys = evs.map(ev => { const k = ev.key || `${ev.ts}|${ev.kind}|${ev.msg}`; seen[k] = (seen[k] || 0) + 1; return k + '#' + seen[k]; });
  const have = new Map([...box.children].map(r => [r.dataset.ev, r]));
  have.forEach((r, k) => { if (!keys.includes(k)) r.remove(); });
  evs.forEach((ev, i) => {
    let row = have.get(keys[i]);
    if (!row){
      row = el('li'); row.dataset.ev = keys[i];
      row.append(el('time'), el('span', 'dot ' + evtDot(ev)), el('span', 'm'));
    }
    const t = clockTime(ev.ts); if (row.firstChild.textContent !== t) row.firstChild.textContent = t;
    setText(row.lastChild, ev.msg.replace(/^qwen38-/, '').replace(' \u2192 ', ' to '));
    if (box.children[i] !== row) box.insertBefore(row, box.children[i] || null);
  });
}

// ── vitals ────────────────────────────────────────────────────────────────────
function vital(id, v, s, kind){ const e = $(id); if (!e) return; setText(e.children[1], v); setText(e.children[2], s || ''); e.className = 'vital' + (kind ? ' ' + kind : ''); }
// A fill icon reads from the bottom: the clip rectangles are 24 units tall, so a ratio
// becomes a height and a top edge. Null is no reading, and the glyph stays an empty outline.
function setGauge(id, ratio, kind){
  const e = $(id); if (!e) return;
  const pct = ratio == null || isNaN(ratio) ? null : Math.max(0, Math.min(1, ratio));
  e.dataset.kind = pct == null ? 'none' : (kind || 'ok');
  e.dataset.pct = pct == null ? 'none' : String(Math.round(pct * 100));
  const rect = e.querySelector('.gauge-fill-rect');
  if (rect){
    // Each icon owns the vertical span of its own fill path: the memory stick is thin, the
    // thermometer tall, and a 24-unit clip would make the stick read full at half use.
    const top = Number(e.dataset.fillTop || 0), bottom = Number(e.dataset.fillBottom || 24);
    const h = pct == null ? 0 : (bottom - top) * pct;
    rect.setAttribute('y', String(bottom - h)); rect.setAttribute('height', String(h));
  }
}
function setBars(id, ratio){
  const e = $(id); if (!e) return;
  const pct = ratio == null || isNaN(ratio) ? null : Math.max(0, Math.min(1, ratio));
  e.dataset.kind = pct == null ? 'none' : 'bars';
  e.dataset.pct = pct == null ? 'none' : String(Math.round(pct * 100));
  const lit = pct == null ? 0 : Math.ceil(pct * 5);
  [...e.querySelectorAll('i')].forEach((b, i) => b.classList.toggle('on', i < lit));
}
// '…' until the collector first answers; after that, a reading it could not take is 'n/a' (the
// Machine view's word), and the line under it says nothing that was not read: with
// nvidia-smi silent, the GPU vitals read '…' for good, the temperature "cool" and the
// processes "0" (found by the monkey check, 2026-10-02)
const unread = src => src ? 'n/a' : '…';
function renderVitals(){
  const m = F.machine || {}, g = F.gpu || {};
  const cpu = (m.cpu_pct || {}).cpu;
  vital('vt-cpu', cpu != null ? cpu.toFixed(0) + ' %' : unread(F.machine), (m.load || []).length ? `load ${m.load[0].toFixed(2)}` : '', cpu > 85 ? 'warn' : '');
  setBars('vt-cpu-glyph', cpu == null ? null : cpu / 100);
  // full is a GPU at work, not one in trouble: the glyph fills and keeps its colour
  const use = g.use_pct, mhz = (g.clock || {}).mhz;
  vital('vt-use', use != null ? `${use} %` : unread(F.gpu), mhz != null ? `${fmtN(mhz)} MHz` : '');
  setGauge('vt-use-glyph', use == null ? null : use / 100, 'ok');
  const procs = gpuProcesses(g.procs);
  const pw = g.power_w, pwRatio = pw == null ? null : pw / 100;
  vital('vt-gpu', pw != null ? pw.toFixed(0) + ' W' : unread(F.gpu), procs ? `${procs.length} process${procs.length === 1 ? '' : 'es'}` : '');
  setGauge('vt-gpu-glyph', pwRatio, pwRatio == null ? 'none' : pwRatio >= .9 ? 'bad' : pwRatio >= .7 ? 'orange' : pwRatio >= .5 ? 'warn' : 'ok');
  const t = g.temp_c;
  const tempKind = t == null ? 'none' : t >= 85 ? 'bad' : t >= 80 ? 'orange' : t >= 75 ? 'warn' : 'ok';
  vital('vt-temp', t != null ? t.toFixed(0) + ' °C' : unread(F.gpu), t == null ? '' : t >= 85 ? 'hot: give it air' : t >= 75 ? 'warm' : 'cool', t == null ? '' : tempKind === 'bad' ? 'err' : tempKind === 'warn' || tempKind === 'orange' ? 'warn' : '');
  setGauge('vt-temp-glyph', t == null ? null : t / 100, tempKind);
  // the tightest of the disks the box works on (its home, Docker's, the models'), against the line each is watched at:
  // Now said 128 GiB free of the home while the disk of the models had 2 left (audit, 2026-11-30)
  const line = x => Math.min(60 * GIB, x.total * .2);
  const [dkName, dk] = Object.entries(m.disks || {}).filter(([, x]) => x && x.total).sort((a, b) => a[1].free / line(a[1]) - b[1].free / line(b[1]))[0] || [];
  const alone = dk && !Object.values(m.disks).some(x => x && (x.total !== dk.total || Math.abs(x.free - dk.free) > GIB));   // two of one size are two
  const diskRatio = dk && dk.total ? dk.free / dk.total : null;
  // a small volume is not a full one: the warning line follows the smaller of the 60 GiB the box
  // has always watched and a fifth of the volume, so a 31 GiB container with 28 GiB free stays green
  const diskLow = dk ? dk.free < Math.min(60 * GIB, dk.total * .2) : false;
  const diskVeryLow = dk ? dk.free < Math.min(30 * GIB, dk.total * .1) : false;
  vital('vt-disk', dk ? fmtGiB(dk.free, 0) : unread(F.machine), dk ? `of ${fmtGiB(dk.total, 0)}` + (alone ? '' : `, ${({home: 'home', docker: 'Docker', models: 'models'})[dkName] || dkName}`) : '', diskLow ? 'warn' : '');
  setGauge('vt-disk-glyph', diskRatio, !dk ? 'none' : diskVeryLow ? 'bad' : diskLow ? 'orange' : 'ok');
  const mem = m.mem || {}; const sw = (mem.SwapTotal || 0) - (mem.SwapFree || 0);
  const swapRatio = mem.SwapTotal ? sw / mem.SwapTotal : null;
  vital('vt-swap', mem.SwapTotal != null ? fmtGiB(sw) : unread(F.machine), mem.SwapTotal ? `of ${fmtGiB(mem.SwapTotal, 0)}` : '', sw > 8 * GIB ? 'warn' : '');
  setGauge('vt-swap-glyph', swapRatio, swapRatio == null ? 'none' : swapRatio >= .75 ? 'bad' : swapRatio >= .5 ? 'orange' : swapRatio >= .25 ? 'warn' : 'ok');
  const k = F.kernel || {}, n = k.nvrm_oom_1h;
  const nvrmKind = n == null ? 'none' : n === 0 ? 'ok' : n <= 10 ? 'warn' : n <= 200 ? 'orange' : 'bad';
  vital('vt-nvrm', n != null ? String(n) : unread(F.kernel), n == null ? '' : k.nvrm_last ? `last ${String(k.nvrm_last).slice(11, 16)}` : 'none', nvrmKind === 'bad' ? 'err' : nvrmKind === 'warn' || nvrmKind === 'orange' ? 'warn' : '');
  setGauge('vt-nvrm-glyph', n == null ? null : n === 0 ? 0 : n <= 10 ? .25 : n <= 50 ? .5 : n <= 200 ? .75 : 1, nvrmKind);
}
on('kernel', d => { F.kernel = d; });

// ── the other box of a pair (docs/pair.md): what its own proxy says of it, read through the
// pair's TLS by this box's proxy. Its words are set as text, never as markup: they come from another box.
on('pair', d => { F.pair = d; });
// a model both boxes serve: what this box sent there, and why (docs/pair.md), or null
function sharedRow(sent){
  sent = sent && typeof sent === 'object' ? sent : {};
  const num = v => Number.isFinite(v) && v > 0 ? Math.floor(v) : 0;
  const kept = num(sent.affinity), even = num(sent.balance), back = num(sent.failover), long = num(sent.too_long),
        saved = num(sent.rescued), parts = [];
  if (kept + even) parts.push(`${kept + even} sent there (${kept} to stay with their conversation, ${even} to even the load)`);
  if (back) parts.push(`${back} served here when it did not answer`);
  if (long) parts.push(`${long} served here as too long for its pool`);
  if (saved) parts.push(`${saved} sent there when this box could not serve it`);
  return parts.length ? ['shared', parts.join(', ')] : null;
}
// Both pair views need a complete reading before they can report RAM in use.
function pairMemory(total, available){
  if (!Number.isFinite(total) || total <= 0 || total > Number.MAX_SAFE_INTEGER ||
      !Number.isFinite(available) || available < 0 || available > total) return null;
  return {used: total - available, total, pct: 100 * (1 - available / total)};
}
function renderPair(){
  const sec = $('now-pair'); if (!sec) return;
  const boxes = (F.pair || {}).boxes || {}, names = Object.keys(boxes);
  sec.hidden = !names.length;
  if (!names.length) return;
  setText('pair-title', names.length === 1 ? `The other box: ${names[0]}` : 'The other boxes');
  const rows = [];
  for (const n of names){
    const b = boxes[n] || {}, s = b.state || {};
    if (b.error){
      // the proxy's own words already name the box: "box spark2 does not answer: <why>"
      const said = `box ${n} does not answer: `, why = String(b.error);
      rows.push([n, `does not answer: ${why.startsWith(said) ? why.slice(said.length) : why}`]);
      // what this box served while it did not answer is said then too (found in review, 2026-11-03)
      const shared = sharedRow(b.sent);
      if (shared) rows.push(shared);
      continue;
    }
    const models = (Array.isArray(s.models) ? s.models : []).filter(v => typeof v === 'string').join(', ');
    rows.push([n, models ? `serves ${models}` : 'no models reported']);
    // its cockpit stopped or not installed: what it serves is still known, the rest is not
    if (s.cockpit) rows.push(['cockpit', `does not answer: ${s.cockpit}`]);
    // the same figures as this box's own memory card: 121.6 GiB, not 122
    const m = pairMemory(s.mem_total, s.mem_available);
    if (m) rows.push(['memory', `${fmtGiB(m.used)} of ${fmtGiB(m.total)} in use`]);
    if (s.gpu_temp_c != null || s.gpu_power_w != null)
      rows.push(['GPU', [s.gpu_temp_c != null ? `${Number(s.gpu_temp_c).toFixed(0)} °C` : '', s.gpu_power_w != null ? `${Number(s.gpu_power_w).toFixed(0)} W` : ''].filter(Boolean).join(', ')]);
    if (s.job && s.job.action) rows.push(['job', `${s.job.action}${s.job.status ? ', ' + s.job.status : ''}${s.job.elapsed != null ? ', ' + fmtDur(s.job.elapsed) : ''}`]);
    if (s.version) rows.push(['Alzeo', 'v' + s.version]);
    const shared = sharedRow(s.sent);
    if (shared) rows.push(shared);
  }
  $('pair-facts').replaceChildren(...rows.flatMap(([k, v]) => {
    const dt = document.createElement('dt'), dd = document.createElement('dd');
    dt.textContent = k; dd.textContent = v;
    return [dt, dd];
  }));
}

// the facts the spine and the video/image studios share, filled by their own views
const VID_NOW = {label: '', run: null, port: 30022};
// the port belongs to whichever image lane serves (Qwen-Image 2.1 on 30020, MiniMax-H3-Image on
// 30026): no default may claim one for the other, so the Image view fills it from /api/image and
// the Now view asks that route once of its own (found in review of v1.50)
// The port is the one the cockpit read for the unit that serves (its "unit" with it): until it says, each lane's own
// default (30020 and 30026), never the other's; a switch from one image lane to the other asks again.
const IMG_NOW = {label: '', port: null, unit: null};
let imgPortAsked = null;
const imgNowPort = unit => (IMG_NOW.unit === unit && IMG_NOW.port) || (unit === IMAGE_H3_UNIT ? 30026 : 30020);
function imgPortAsk(unit){
  if (imgPortAsked === unit || (IMG_NOW.unit === unit && IMG_NOW.port)) return;
  imgPortAsked = unit;
  fetch('/api/image').then(r => r.status === 401 ? null : r.json())
    // kept only when it answers for this unit; any other answer (the other lane mid-switch, a 401) lets the next render ask
    .then(d => { if (d && d.port && d.unit === unit) Object.assign(IMG_NOW, {port: d.port, unit}); else imgPortAsked = null; })
    .catch(() => { imgPortAsked = null; });
}

afterApply(() => {
  renderServing(); renderPool(); renderRack(); renderBoot(); renderActivity(); renderVitals(); renderPair();
  renderEvents($('now-timeline'), 8);
  timelineFocus();
  const bad = Object.values(engines()).find(e => ['wedged', 'failed', 'degraded', 'orphan'].includes(e.state));
  const trans = Object.values(engines()).find(e => TRANSITIONAL.has(e.state) || e.state === 'stopping');
  badge('now', bad ? '!' : '', bad ? 'err' : '');
  // an update that waits for a lane's Load: orange until its Load
  const waits = Object.keys(F.pending || {}).length;
  badge('lanes', bad ? bad.state : trans ? (trans.state === 'stopping' ? 'stopping' : 'booting') : waits ? 'update' : '',
        bad ? 'err' : trans || waits ? 'warn' : '');
});

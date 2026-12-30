"use strict";
/* The server decides whether there is a suggestion. The page can only withdraw it.
   The one way out of the card is a visit to Machine. Its controls still ask first. */
(() => {
  const card = $('advice'), settings = [...$('advice-settings').querySelectorAll('[data-advice]')];
  const key = 'cockpit.advice.', preferences = new Map(), hour = 3600000;
  const note = el('div', 'advice-note'), explanation = el('p');
  note.tabIndex = -1;
  let current = null, expiry = null, lastStamp = null, received = 0;
  let waiting = null, reviewed = null, dismissedUntil = 0;
  function paused(kind){
    const value = preferences.get(kind);
    return value === 'off' || Number(value) > Date.now();
  }
  const GAP = Symbol('missing readings');

  // Only a category and the end of its pause (or "off") stay in this browser.
  function remember(kind, value){
    if (kind === (current || waiting)?.kind && preferences.get(kind) !== value
        && (value === 'off' || Number(value) > Date.now())) forgetNote();
    preferences.set(kind, value);
  }
  function read(control){
    const kind = control.dataset.advice;
    try { remember(kind, localStorage.getItem(key + kind)); } catch { /* private mode */ }
    control.checked = preferences.get(kind) !== 'off';
  }
  function save(kind, value){
    remember(kind, value);
    try { localStorage.setItem(key + kind, value); } catch { /* kept on this page */ }
  }
  function readQuiet(){
    try {
      const until = Number(localStorage.getItem(key + 'quiet'));
      dismissedUntil = Number.isSafeInteger(until) && until <= Date.now() + 60000 ? until : 0;
    } catch { /* private mode keeps the current tab's deadline */ }
  }
  readQuiet();
  for (const control of settings){
    read(control);
    control.addEventListener('change', () => {
      save(control.dataset.advice, control.checked ? '0' : 'off');
      refreshPreference();
    });
  }
  window.addEventListener('storage', e => {
    if (e.key !== null && !e.key.startsWith(key)) return;
    readQuiet();
    settings.forEach(read);
    refreshPreference();
  });

  function same(a, b){
    return a?.kind === b?.kind && a?.cpu === b?.cpu;
  }
  // A setting can change between two readings, even if this tab missed the running job.
  function changedSinceReading(job, kind, cpu, gpu, box){
    // Anti-freeze advice also requires a working memory guard.
    const settings = kind === 'gpu_heat' ? (cpu ? ['cpu-max '] : [])
      : kind === 'anti_freeze' ? ['anti-freeze ', 'memory-guard ']
      : kind === 'memory_guard' || kind === 'repair_guard' ? ['memory-guard '] : [];
    return Array.isArray(job?.recent) && job.recent.some(j => Number.isFinite(j?.ended) && (
      (kind === 'gpu_heat' && j.action === 'gpu_clock' && j.ended >= gpu?.ts) ||
      (j.action === 'box_setting' && typeof j.params?.set === 'string' && j.ended >= box?.ts
        && settings.some(prefix => j.params.set.startsWith(prefix)))));
  }

  // The collectors use the box's clock. Only the time since a frame came uses ours.
  // A held frame in Calm may retract a suggestion, never bring a new one forward.
  function suggestion(state, errors){
    const memory = state?.advice?.data, heat = state?.gpu?.data?.heat;
    const thermal = heat?.kind === 'gpu_heat' ? heat : null;
    // The two workers run independently. A later GPU update owns its
    // decision, while a memory incident still takes priority.
    const first = memory?.kind ? memory : thermal;
    const other = thermal || (memory?.alternative?.kind === 'weight_cache' ? memory.alternative : null);
    const reading = activeView === 'machine' && note.isConnected && (current || waiting)?.kind;
    if ((reading || !first) && (current || waiting)?.kind === 'gpu_heat' && heat === null){
      // A warm reading after a gap is inconclusive while the streak is
      // rebuilding. A cap, cooldown or rejected reading ends the review.
      if (state.gpu.data.heat_pending !== true) return null;
      return checkSuggestion(state, errors, null);
    }
    // Keep an open review stable. A muted memory category should not also
    // mute a separately confirmed GPU or cache reading.
    if (first && ['gpu_heat', 'weight_cache'].includes(other?.kind)
        && ['memory_guard', 'repair_guard', 'anti_freeze'].includes(first.kind)
        && (reading === other.kind || (!reading && paused(first.kind)
            && !paused(other.kind) && Date.now() >= dismissedUntil))){
      const next = checkSuggestion(state, errors, other);
      if (next) return next;
    }
    return checkSuggestion(state, errors, first);
  }
  function checkSuggestion(state, errors, a){
    const {gpu, box, machine, job} = state || {}, previous = current || waiting;
    const subject = a?.kind ? a : previous;
    const kind = subject?.kind, paired = subject?.cpu;
    if (!kind || loadRunning() || state?.update?.data?.install_running || job?.data?.current || job?.data?.locked
        || changedSinceReading(job?.data, kind, paired, gpu, box)) return null;
    // A changed setting ends a review even if the server already cleared its advice or a source is late.
    const b = box?.data, guard = b?.memory_guard, c = gpu?.data?.clock, cpu = b?.cpu;
    if (kind === 'gpu_heat'){
      const reset = c?.set === 'none' && c.tried === 'none' && c.past_grace === true;
      if (c && (c.kept !== 'none' || (!reset && (c.set !== null || c.tried != null)))) return null;
      if (paired && cpu && (!['none', '3400'].includes(cpu.chosen)
          || !Array.isArray(cpu.limits_mhz) || !cpu.limits_mhz.some(m => m > 3000))) return null;
    } else if (guard){
      if (kind === 'repair_guard' && (guard.enabled !== 'enabled' || guard.active !== 'failed')) return null;
      if (kind === 'memory_guard' && (guard.enabled !== 'disabled' || guard.active !== 'inactive')) return null;
      if (kind === 'anti_freeze' && (guard.enabled !== 'enabled' || guard.active !== 'active'
          || b.anti_freeze?.ms !== 0 || b.anti_freeze.chosen !== false)) return null;
    }
    const missing = same(subject, previous) ? GAP : null;
    if (!a?.kind || offline) return missing;
    const age = Date.now() - (lastFrameAt || lastMsgAt);
    const stamp = state?.advice?.ts;
    if (lastStamp !== stamp){ lastStamp = stamp; received = Date.now(); }
    if (age < 0 || age >= 6000 || Date.now() - received >= 7000) return missing;
    const now = Math.max(...Object.values(state).map(w => w?.ts || 0)) + age / 1000;
    if (!Number.isFinite(now)) return missing;
    for (const [name, seconds] of Object.entries({advice: 7, gpu: 6, box: 35, machine: 4, job: 4, lifecycle: 6})){
      if (name === 'gpu' && a.kind !== 'gpu_heat' && a.kind !== 'weight_cache') continue;
      const sample = state[name];
      // A fresh empty memory report is normal when only the GPU is hot.
      if (!sample?.data || (name !== 'advice' && !Object.keys(sample.data).length) ||
          sample.data.error || errors[name] || renderErr[name] ||
          !Number.isFinite(sample.ts) || sample.ts <= 0 || now - sample.ts >= seconds) return missing;
    }
    const mem = machine.data.mem;
    if (job.data.current !== null || job.data.locked !== false || !Number.isFinite(mem?.MemTotal) || mem.MemTotal <= 0
        || !Number.isFinite(mem.MemAvailable) || mem.MemAvailable <= 0 || mem.MemAvailable > mem.MemTotal) return null;
    if (a.kind === 'weight_cache'){
      const hit = state.weight_hint, last = b.guard_last, engines = Object.values(state.lifecycle.data.engines || {});
      if (!hit?.data || hit.data.error || errors.weight_hint || renderErr.weight_hint ||
          !Number.isFinite(hit.ts) || hit.ts <= 0 || now - hit.ts >= 65) return missing;
      if (Array.isArray(job.data.recent) && job.data.recent.some(j =>
        j?.action === 'release_weights' && Number.isFinite(j.ended) && j.ended >= hit.ts)) return null;
      if (hit.data.cached !== a.cached || hit.data.event !== a.event || !Number.isSafeInteger(a.event) ||
          !Number.isSafeInteger(a.cached) || a.cached < 8 * GIB || a.cached > mem.Cached ||
          !Number.isSafeInteger(mem.MemFree) || !Number.isSafeInteger(mem.Cached) ||
          mem.MemFree <= 0 || mem.MemFree > mem.MemTotal / 4 || last?.ended !== true || last.at !== a.event ||
          now < a.event || now - a.event >= 600 || gpu.data.smi != null ||
          !gpuProcesses(gpu?.data?.procs) || gpu.data.procs.length || !engines.length ||
          engines.some(e => !['stopped','failed'].includes(e?.state) || e.restarting)) return null;
      return {kind: a.kind, target: 'mm-review-wrap', short: 'File cache', title: 'After a memory stop',
        line: 'Review model pages', reason: 'One idle model had ' + fmtGiB(a.cached)
          + ' in clean file cache. Linux can reclaim that RAM itself. Review it before another load.'};
    }
    if (a.kind === 'gpu_heat'){
      const g = gpu.data;
      if (a !== g.heat || a.gpu_at !== gpu.ts) return missing;
      if (g.smi != null || !Number.isFinite(g.temp_c) ||
          a.temp_c !== g.temp_c || a.margin_c !== g.margin_c ||
          !Number.isFinite(a.margin_c) || a.margin_c < -3 || a.margin_c > 5 || a.temp_c < 70 || a.temp_c > 110 ||
          a.temp_c + a.margin_c < 80 || a.temp_c + a.margin_c > 110 ||
          (a.cpu !== undefined && typeof a.cpu !== 'boolean') || c?.nvidia_smi !== true ||
          c.error != null || c.kept_bad != null || c.rejected_mhz != null ||
          !Number.isFinite(g.max_mhz) || g.max_mhz > 4000 || !Number.isFinite(c.mhz) || c.mhz <= 2400 || c.mhz > g.max_mhz ||
          !Number.isFinite(g.use_pct) || g.use_pct <= 0 || g.use_pct > 100 ||
          !Number.isFinite(g.power_w) || g.power_w <= 0 || g.power_w >= 300 ||
          !gpuProcesses(g.procs)?.length ||
          !Array.isArray(g.limits) || !g.limits.every(v => ['hardware thermal slowdown', 'software thermal slowdown'].includes(v))) return null;
      // Some cores have a lower hardware maximum. Keep any lower user limit, on every core.
      if (a.cpu && (b.helper !== true || cpu?.policies_match !== true || !Array.isArray(cpu.cores_mhz)
          || !cpu.limits_mhz.every(m => Number.isFinite(m)
            && (m >= 3000 || cpu.cores_mhz?.includes(m))))) return null;
      const gap = a.margin_c === 0 ? 'at' : `${fmtN(Math.abs(a.margin_c))} °C ${a.margin_c > 0 ? 'below' : 'above'}`;
      return {kind: a.kind, target: 'gc-pick', cpu: a.cpu, short: 'GPU heat', title: `Review ${a.cpu ? 'caps' : 'cap'} · GPU at ${fmtN(a.temp_c)} °C`,
        line: a.cpu ? '2,200 MHz GPU + 3,000 MHz CPU' : '2,200 MHz GPU to reduce heat',
        reason: `The GPU stayed hot under load and reached ${fmtN(a.temp_c)} °C, ${gap} its operating limit. A 2,200 MHz GPU cap may reduce heat and slow the lane. Alzeo reapplies it when the cockpit starts.`
          + (a.cpu ? ' A separate 3,000 MHz CPU limit may slow other work. It applies at each boot. Cores with a lower maximum keep their own lower limit.' : '')};
    }
    if (b.helper !== true || !guard) return null;
    if (a.kind === 'repair_guard'){
      return {kind: a.kind, target: 'bx-guard', short: 'Guard fail', title: 'Memory guard failed', line: 'Check the service',
        reason: 'The memory guard is enabled but failed. Check the service log before trying to start it again. It cannot stop a lane to free memory.'};
    }
    if (a.available_gib !== undefined && (!Number.isFinite(a.available_gib) || a.available_gib < 0 || a.available_gib > mem.MemTotal / GIB)) return null;
    const low = a.available_gib === undefined ? 'Available RAM ran low' : `Available RAM fell to ${fmtN(a.available_gib)} GiB`;
    if (a.kind === 'memory_guard'){
      return {kind: a.kind, target: 'bx-guard', short: 'Guard off', title: low, line: 'Review the memory guard',
        reason: low + ' while a lane was running. The guard can stop a lane to keep the box responsive. Restart depends on the lane’s settings and available memory. Two stops in 30 minutes keep the lane down until you select Load.'};
    }
    if (a.kind === 'anti_freeze' && !b.guard_cannot && b.guard_repeat === true && b.lru_gen === true){
      return {kind: a.kind, target: 'bx-freeze', short: 'Low RAM', title: 'Repeated memory pressure', line: 'Review kernel anti-freeze',
        reason: low + ' despite repeated stops by the guard. Kernel anti-freeze may keep the box responsive, but Linux can end a program early, even outside Alzeo. Unsaved work may be lost.'};
    }
    return null;
  }

  function latest(){
    const fresh = CALM.pending ? suggestion(CALM.pending, {}) : suggestion(lastState, lastErrors);
    return fresh === GAP || same(fresh, current || waiting) ? fresh : null;
  }
  function refreshPreference(){
    if (!current) return;
    const fresh = latest();
    render(!fresh || fresh === GAP ? fresh : current);
  }
  function leave(element, fallback = $('stage')){
    if (element === document.activeElement || element.contains(document.activeElement))
      fallback.focus({preventScroll: true});
  }
  function displayCard(visible){
    if (!visible) leave(card);
    show(card, visible);
  }
  function forgetNote(){
    waiting = null;
    // Keep Tab near the setting the user came to review. Focus the group
    // itself so an Enter on a disappearing note can't change a setting.
    if (activeView === 'machine' && reviewed?.isConnected && note.contains(document.activeElement)){
      reviewed.tabIndex = -1;
      reviewed.focus({preventScroll: true});
    }
    reviewed = null;
    leave(note);
    note.remove();
  }
  function render(next){
    const gap = next === GAP;
    if (gap) next = null;
    if (!current && !next){
      if (waiting && !gap) forgetNote();
      return;
    }
    if (waiting && activeView === 'machine' && same(next, waiting)){
      const restore = document.activeElement === note && waiting.focus !== note ? waiting.focus : null;
      setText(explanation, next.reason);
      note.replaceChildren(...waiting.children);
      waiting = null;
      if (restore?.isConnected) restore.focus({preventScroll: true});
    } else if (!same(current, next)){
      if (gap && activeView === 'machine' && note.isConnected && note.contains(document.activeElement)){
        // The user is reading this note. Remove the numbers and the link
        // immediately, but keep their place through a brief sampling gap.
        waiting = {kind: current.kind, cpu: current.cpu, focus: document.activeElement,
          children: [...note.children], started: Date.now()};
        note.replaceChildren(el('p', null, 'Waiting for fresh readings.'));
        note.focus({preventScroll: true});
      } else forgetNote();
    }
    const changed = current?.kind !== next?.kind;
    current = next;
    clearTimeout(expiry);
    setText('advice-reason', next?.reason || 'No current suggestion.');
    // Keep keyboard focus beside the controls when a manual review link expires.
    const panel = $('advice-settings');
    const fallback = activeView === 'machine' && panel.open ? panel.querySelector('summary') : $('stage');
    // A held key must not review or dismiss a different suggestion.
    if (changed) leave(card);
    if (!next || changed) leave($('advice-links'), fallback);
    else if (!next.cpu) leave($('advice-cpu'), fallback);
    show('advice-links', !!next);
    show('advice-cpu', !!next?.cpu);
    if (!next){ displayCard(false); return; }
    // No new frame is needed to remove a dead reading. No timer runs without a suggestion.
    expiry = setTimeout(function check(){
      const fresh = latest();
      if (!fresh || fresh === GAP) render(fresh);
      else expiry = setTimeout(check, 1000);
    }, 1000);
    if (changed) {
      const category = {gpu_heat: 'GPU heat', memory_guard: 'disabled memory guard',
        repair_guard: 'memory guard failure', weight_cache: 'model file cache',
        anti_freeze: 'kernel anti-freeze'}[next.kind];
      for (const [id, label] of [['advice-later', 'Snooze the ' + category + ' suggestion for one hour'],
        ['advice-close', 'Dismiss the ' + category + ' suggestion for 24 hours']]) {
        $(id).setAttribute('aria-label', label);
        setTitle(id, label);
      }
    }
    displayCard(!paused(next.kind));
    setText('advice-title', next.title);
    setText('advice-line', next.line);
    setText('advice-short', next.short);
    if ($('advice-review').title !== next.reason) setTitle('advice-review', next.reason);
    setText('advice-open', next.kind === 'gpu_heat' ? 'Review the GPU cap' : next.kind === 'weight_cache' ? 'Review model pages' : 'Review the setting');
    if (note.isConnected) setText(explanation, next.reason);
  }
  afterApply((state, errors) => render(suggestion(state, errors)));
  // Live frames can take another 12 to 15 s to confirm heat or a guard failure after a gap.
  // Bound the entire wait, and give up earlier when the stream itself stops.
  onFreshness(() => {
    if (!waiting) return;
    const now = Date.now();
    if (now - waiting.started >= 30000 || now - Math.max(waiting.started, lastFrameAt) >= 10000
        || (CALM.pending && !latest())) forgetNote();
  });

  function pause(hours, review = false){
    if (!current || card.hidden) return;
    if (!review) {
      // Share this deadline before muting the primary card in other tabs.
      dismissedUntil = Date.now() + 60000;
      try { localStorage.setItem(key + 'quiet', String(dismissedUntil)); } catch { /* this tab only */ }
    }
    save(current.kind, String(Date.now() + hours * hour));
    displayCard(false);
  }
  function review(cpu = false){
    if (!current) return;
    const fresh = latest();
    if (!fresh || fresh === GAP) return render(fresh);
    if ((cpu && !fresh.cpu)
        || !$('scrim').hidden || !$('menu').hidden || !$('viewer').hidden || document.body.classList.contains('agentmax')) return;
    const pick = $(cpu ? 'bx-cpu' : fresh.target);
    if (!pick?.parentElement) return;
    // Entering Machine flushes a queued Calm frame. Do it before muting
    // this card so that the flush cannot pick an unrelated alternative.
    showView('machine');
    if (!same(current, fresh)) return;
    pause(1, true);
    // Keep both limits reachable even with Machine suggestions folded. Frames only refresh the text.
    setText(explanation, fresh.reason);
    note.replaceChildren(explanation);
    if (fresh.cpu){
      const other = el('button', 'btn sm', cpu ? 'Review the GPU cap' : 'Review the CPU limit');
      other.type = 'button';
      other.id = 'advice-other';
      other.addEventListener('click', () => review(!cpu));
      note.append(other);
    }
    reviewed = pick;
    pick.parentElement.insertBefore(note, pick);
    note.focus({preventScroll: true});
    note.scrollIntoView({block: 'center'});
  }
  function action(id, run){
    const button = $(id);
    let pressed;
    button.addEventListener('pointerdown', () => { pressed = current?.kind; });
    button.addEventListener('pointercancel', () => { pressed = undefined; });
    button.addEventListener('click', event => {
      // Pointerup can follow an incoming frame on this same DOM button.
      const mismatch = pressed && pressed !== current?.kind;
      pressed = undefined;
      if (event.detail > 0 && mismatch) return;
      run();
    });
  }
  action('advice-later', () => pause(1));
  action('advice-close', () => pause(24));
  action('advice-review', () => { if (!card.hidden) review(); });
  action('advice-open', () => review());
  action('advice-cpu', () => review(true));
})();

/* Direct paired Sparks. The page never opens a connection to another host.
   Polling reads status only. A change always needs a new, explicit review. */
const sparkControls = (() => {
  const hint = {
    unsupported: 'Update Alzeo on both Sparks and check that the target supports the selected model.',
    no_approval: 'Control was not approved. Check the other cockpit.',
    unavailable: 'Check that the cockpit and controls are on at the other end.',
    offline: 'No reply. Check the link and the other Spark.',
    unverified: 'Result unknown. Check the other Spark before trying again.',
    invalid: 'Unexpected reply. Check the Alzeo version on both Sparks.',
    expired: 'Control expired. Request access again.',
    declined: 'Control was declined.',
    changed: 'The selection or workload changed. Check this Spark again.',
    failed: 'Check the local cockpit on this Spark.',
    busy: 'This Spark is busy.',
    stale: 'Waiting for fresh readings.',
    memory: 'The current settings need more memory.',
    memory_unknown: 'Waiting for a memory reading.',
    pending: 'Complete the update in the local cockpit first.',
    side_busy: 'A companion service needs attention on this Spark.',
    no_metrics: 'Waiting for request counts.',
    not_installed: 'Finish preparing this model in Lanes first.',
    not_ready: 'Check the engine on this Spark.',
    start_failed: 'The model failed to start. Check Lanes on this Spark.',
    stop_failed: 'The stop failed. Check Lanes on this Spark.',
    conflict: 'Check which model is active on this Spark.',
    timeout: 'Timed out. Check the current model before trying again.',
    cancelled: 'Cancelled.',
    blocked: 'Check the installed model and current workload.',
    lost: 'No confirmation. Check this Spark before trying again.'
  };
  const errorText = code => Object.hasOwn(hint, code) ? hint[code] : hint.failed;
  const phases = {checking: 'Checking', waiting: 'Waiting', stopping: 'Stopping the previous model',
    starting: 'Starting', verifying: 'Checking readiness', ready: 'Ready',
    blocked: 'Blocked', failed: 'Failed', cancelled: 'Cancelled', expired: 'Expired'};
  const progress = job => ['checking','waiting','stopping','starting','verifying'].includes(job?.state);
  const title = unit => Object.hasOwn(LANE_NAME, unit) ? LANE_NAME[unit] : 'Text model';
  const display = opt => opt.target && Object.hasOwn(TARGET_NAME, opt.target) ? TARGET_NAME[opt.target] : title(opt.unit);
  const many = n => n + (n === 1 ? ' request' : ' requests');
  const shortId = () => [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2, '0')).join('');
  const age = mark => performance.now() - mark;
  const controls = new Map(), selected = new Map(), live = new Map(), flights = new Map();
  const switching = new Set(), deciding = new Set(), alerts = new Map(), uncertain = new Map(), missing = new Map();
  let view = [], roster, rosterAt, lastError = '', plan, opener, update, refreshTimer, submitting = false;
  const show = (part, text) => {
    setText(part, text);
    part.hidden = !text;
  };
  const announce = msg => show($('ms-sent'), msg);
  const action = (label, run, primary = false) => {
    const b = el('button', primary ? 'btn primary' : 'btn', label);
    b.type = 'button'; b.addEventListener('click', event => { if (b.isConnected) run(event); });
    return b;
  };
  function rowFor(item){
    const local = item.id === 'local';
    const peer = !local && roster?.peers?.find(p => p.name === item.name);
    const out = peer?.outgoing, link = local ? roster?.marker : peer?.link;
    const cache = live.get(link);
    const valid = roster?.enabled && age(rosterAt) < 12000 && !lastError;
    let data, status;
    if (local){
      data = valid ? roster.local : null;
      status = data ? 'local' : 'unavailable';
    } else if (!valid){
      status = 'unavailable';
    } else if (['pending','connected'].includes(out?.state) && cache?.marker === out.marker && age(cache.at) < 12000){
      status = cache.status;
      if (status === 'connected' && out.state === 'connected') data = cache.data;
    } else {
      status = !peer ? 'unpaired' : !out ? 'enabled' : out.state === 'connected' && cache?.marker === out.marker ? 'unavailable' : out.state;
    }
    const marker = local ? roster?.marker : out?.marker;
    return {...item, local, peer, out, link, status, marker, data};
  }
  async function send(req){
    const limit = new AbortController();
    const timeout = setTimeout(() => limit.abort(), 12500);
    try {
      const result = await postJSON('/api/sparks', {request: req}, limit.signal);
      return result.out?.error || result.ok && result.out?.status ? result.out : {error: 'unverified'};
    } catch { return {error: 'offline'}; }
    finally { clearTimeout(timeout); }
  }
  function remote(p, body){
    return {op: 'remote', name: p.name, link: p.link,
      marker: body.op === 'offer' ? null : p.outgoing?.marker || null, body};
  }
  function remember(p, result){
    const last = live.get(p.link);
    if (result.error === 'busy' && last && age(last.at) < 9000) return;
    live.set(p.link, {at: performance.now(), marker: p.outgoing?.marker,
      data: result.data, status: result.error || result.status});
  }
  async function poll(p){
    if (!p.outgoing || !['pending','connected'].includes(p.outgoing.state) ||
        switching.has(p.link) || flights.has(p.link)) return;
    const task = send(remote(p, {op: 'poll'}));
    flights.set(p.link, task);
    try {
      const result = await task;
      if (!switching.has(p.link) && roster?.enabled &&
          roster.peers?.some(v => v.link === p.link && v.outgoing?.marker === p.outgoing.marker)){
        remember(p, result);
        if (result.status === 'connected' && p.outgoing.state === 'pending') schedule(100);
      }
    } finally { flights.delete(p.link); draw(); }
  }
  function schedule(ms = 0){
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refresh, ms);
  }
  function needed(){
    if (activeView === 'sparks' && !document.hidden) return true;
    return roster?.enabled && (uncertain.size || progress(roster.local?.job) ||
      roster.peers?.some(p => progress(live.get(p.link)?.data?.job)));
  }
  function resetControls(){
    selected.clear(); live.clear(); alerts.clear(); uncertain.clear(); plan = null;
  }
  async function refresh(){
    if (!needed()) return;
    if (update){ schedule(300); return; }
    update = true;
    const previous = roster;
    const limit = new AbortController();
    const timeout = setTimeout(() => limit.abort(), 6500);
    try {
      const response = await fetch('/api/sparks', {cache: 'no-store', signal: limit.signal});
      if (response.status === 401){ login(); return; }
      if (!response.ok) throw new Error();
      const next = await response.json();
      if (roster !== previous) return;  // A disable was confirmed during this read.
      if (typeof next?.enabled !== 'boolean') throw new Error();
      if (roster?.marker && roster.marker !== next.marker) resetControls();
      roster = next; rosterAt = performance.now(); lastError = '';
      const keep = new Set([next.marker, ...(next.peers || []).map(p => p.link)]);
      for (const map of [live, alerts, uncertain]) for (const id of map.keys()) if (!keep.has(id)) map.delete(id);
      // A slow peer must not hold back the local view or the other peers.
      if (roster.enabled) roster.peers.forEach(p => { void poll(p); });
    } catch { lastError = 'Could not refresh the controls. Waiting for the local cockpit.'; }
    finally {
      clearTimeout(timeout); update = false;
      draw();
      if (needed()) schedule(roster?.enabled || lastError ? 2500 : 8000);
    }
  }
  function forBox(row, body){
    return row.local ? {op: 'local', marker: row.marker, body} : remote(row.peer, body);
  }
  // The receiving cockpit distinguishes a refusal before dispatch from a
  // missing acknowledgement. Keep unknown replies locked until verified.
  const refused = result => ['denied','expired','pending'].includes(result?.status) ||
    ['busy','conflict','no_approval','expired','declined','changed','blocked','memory','memory_unknown',
     'stale','side_busy','no_metrics','not_installed','not_ready','unsupported','invalid','csrf'].includes(result?.error);
  async function issue(row, req){
    const decision = req.op === 'approve' || req.op === 'deny';
    const pending = decision ? deciding : switching;
    if (pending.has(row.link)) return;
    pending.add(row.link); alerts.delete(row.link); draw();
    try {
      const reading = !decision && flights.get(row.link);
      if (reading) await reading;
      const result = await send(req);
      if (req.body?.op === 'run' && !refused(result)) uncertain.set(row.link, req.body);
      const release = req.body?.op === 'release';
      if (release) live.delete(row.link);
      if (result.error) {
        alerts.set(row.link, {text: errorText(result.error), releaseMarker: release ? req.marker : null});
      } else {
        if (result.data && row.peer) remember(row.peer, result);
        if (['denied','expired'].includes(result.status) && req.op === 'remote')
          alerts.set(row.link, {text: result.status === 'expired' ? hint.expired : hint.declined});
      }
      return result;
    } finally {
      pending.delete(row.link);
      draw(); schedule();
    }
  }
  function makeControls(host){
    const box = el('div', 'ms-controls');
    const consent = el('div', 'ms-consent'), line = el('p', 'ms-progress'), load = el('p', 'ms-load');
    const commands = el('div', 'ms-buttons'), select = el('select', 'ms-select');
    const help = el('p', 'ms-help'), error = el('p', 'ms-error');
    error.setAttribute('role','status');
    line.setAttribute('aria-live','polite');
    // A sticky footer could intercept a tap on the next Spark. Keep the
    // review step within reach without covering another card.
    const here = action('Review changes', review, true);
    here.classList.add('ms-review-here');
    here.setAttribute('aria-controls', 'ms-plan');
    box.append(consent, load, select, help, here, line, commands, error); host.append(box);
    return {box, consent, load, line, select, help, here, commands, commandButtons: new Map(), error};
  }
  function unknownChange(row){
    return uncertain.has(row.link) || (!row.data && (row.local || ['connected','releasing'].includes(row.out?.state)));
  }
  function interruptWarning(unknown = false){
    return (unknown ? 'A change may still be in progress.' : 'A change is in progress.') +
      ' A Spark may be left without a running model. Continue?';
  }
  function makeCommand(label, name){
    const entry = {};
    entry.button = action(label, () => entry.run());
    entry.button.setAttribute('aria-label', label + ' · ' + name);
    return entry;
  }
  function agreement(row, parts){
    const p = row.peer, incoming = p?.incoming;
    const area = parts.consent, buttons = parts.commands;
    // Keep focused consent buttons mounted while polling the other direction.
    const consentKey = JSON.stringify([row.link, row.name, incoming?.marker, incoming?.state, incoming?.code]);
    parts.changing = !!incoming?.changing;
    if (consentKey !== parts.consentKey){
      parts.consentKey = consentKey;
      area.replaceChildren();
      if (incoming && ['pending','connected'].includes(incoming.state)){
        const decide = op => issue(row, {op, name: p.name, link: p.link, marker: incoming.marker, body: null});
        area.append(el('p'));
        if (incoming.state === 'pending'){
          setText(area.firstChild, 'Match ' + incoming.code + ' on ' + p.name +
            '. Allow it to change installed text models here for up to 4 hours?');
          area.append(action('Allow control', () => decide('approve'), true),
                      action('Decline', () => decide('deny')));
        } else area.append(action('Revoke control', () => {
          if (!parts.changing || window.confirm(interruptWarning())) decide('deny');
        }));
      }
      for (const b of area.querySelectorAll('button')) b.setAttribute('aria-label', b.textContent + ' · ' + row.name);
      area.hidden = !area.childElementCount;
    }
    if (incoming?.state === 'connected'){
      setText(area.firstChild, parts.changing
        ? p.name + ' requested the change in progress here. Revoking control can leave this Spark without a running model.'
        : p.name + ' can change models here. You can revoke control at any time.');
    }
    // Keep each command mounted when a sibling appears or disappears. The
    // same button must still check the latest job before releasing control.
    const visible = [], commands = parts.commandButtons;
    const add = (label, run, jobId) => {
      const key = JSON.stringify([row.link, row.name, row.marker, label, jobId]);
      const entry = commands.get(key) || makeCommand(label, row.name);
      entry.run = run;
      commands.set(key, entry);
      visible.push(entry.button);
    };
    const job = row.data?.job, active = progress(job);
    if (job?.own && ['checking','waiting'].includes(job.state)){
      add('Cancel change', () => issue(row, forBox(row, {op:'cancel', id:job.id})), job.id);
    }
    if (p){
      const ask = () => issue(row, remote(p, {op:'offer'}));
      const end = () => {
        const unknown = unknownChange(rowFor(row));
        if ((unknown || (active && job.own)) && !window.confirm(interruptWarning(unknown))) return;
        issue(row, remote(p, {op:'release'}));
      };
      if (!row.out || ['expired','denied'].includes(row.out.state)){
        add('Request control', ask);
      } else if (row.out.state === 'releasing'){
        add('Retry release', end);
      } else {
        if (row.out.state === 'pending' && !['pending','connected'].includes(row.status)) add('Retry request', ask);
        add(row.out.state === 'pending' ? 'Withdraw request' : 'Release control', end);
      }
    }
    if (uncertain.has(row.link) && !active){
      add('I checked this Spark', () => {
        uncertain.delete(row.link); alerts.delete(row.link); draw();
      }, uncertain.get(row.link).id);
    }
    for (const [key, {button}] of commands){
      if (!visible.includes(button)){ button.remove(); commands.delete(key); }
    }
    visible.forEach((button, i) => {
      if (!button.parentNode) buttons.insertBefore(button, buttons.children[i] || null);
      button.disabled = switching.has(row.link) || submitting || !!lastError;
    });
    buttons.hidden = !visible.length;
    // A separate local consent decision, notably revocation, never needs
    // to wait for an outgoing command or a slow peer.
    for (const b of parts.consent.querySelectorAll('button')) b.disabled = deciding.has(row.link);
  }
  function loadLabel(row){
    const d = row.data;
    if (d){
      if (!d.lane) return d.options.some(o => o.state === 'ready') ? 'Check the local job on this Spark.' : 'Control enabled';
      if (d.requests == null || d.proxy == null) return hint.no_metrics;
      return many(d.requests) + ' on the engine · ' + d.proxy + ' at the proxy';
    }
    if (row.local) return 'Waiting for the local engine state.';
    if (!row.peer) return 'Waiting for pairing details.';
    if (row.out?.state === 'releasing') return 'Check the other Spark to confirm release.';
    if (!row.out) return 'View only';
    if (row.status === 'pending') return 'Match ' + row.out.code + ' in the other cockpit to approve.';
    if (row.status === 'denied') return 'Control declined';
    if (row.status === 'expired') return 'Control expired';
    if (row.status === 'connected') return 'Reading installed models…';
    return errorText(row.status);
  }

  function describe(job, d){
    if (!job) return '';
    const msg = (phases[job.state] || 'Unknown') + ' · ' + title(job.target);
    if (job.state === 'ready') return d.lane === job.target ? msg : 'Previous change finished · ' + title(job.target);
    const extra = job.reason && job.state !== job.reason ? ' · ' + errorText(job.reason) : '';
    if (progress(job)) return msg + extra;
    if (job.stop === 'done') return msg + extra + ' The previous model was stopped. Check this Spark.';
    if (job.stop === 'accepted'){
      const status = job.reason === 'timeout' ? 'Stop timed out.' : 'Stop unconfirmed.';
      return msg + ' · ' + status + ' New text requests may be paused. Check Lanes on this Spark.';
    }
    return msg + extra;
  }
  function options(row, parts){
    const select = parts.select;
    const d = row.data;
    const opts = d?.options.filter(o => o.unit !== d.lane) || [];
    const key = JSON.stringify([row.link, row.marker, d?.lane, opts]);
    if (key !== parts.menu){
      parts.menu = key;
      select.setAttribute('aria-label', 'Choose a text model for ' + row.name);
      const choices = opts.map(o => {
        const opt = el('option', null, display(o) + (!o.revision ? ' · ' + errorText(o.reason) : ''));
        opt.value = o.unit; opt.disabled = !o.revision;
        return opt;
      });
      const blank = el('option', null, d?.lane ? 'Change model…' : 'Choose a model…');
      blank.value = '';
      select.replaceChildren(blank, ...choices);
    }
    const choice = selected.get(row.id);
    select.value = choice?.unit || '';
    parts.here.hidden = !choice;
    parts.here.disabled = !!plan || submitting || !choice;
    if (choice){
      const label = 'Review changes (' + selected.size + ')';
      setText(parts.here, label);
      parts.here.setAttribute('aria-label', label + ' · from ' + row.name);
    }
    select.hidden = !d || !opts.length;
    select.disabled = submitting || !!plan || progress(d?.job) || switching.has(row.link)
      || uncertain.has(row.link) || !opts.some(o => o.revision);
    select.onchange = () => {
      const o = opts.find(x => x.unit === select.value && x.revision);
      if (o && !select.disabled) {
        selected.set(row.id, {unit:o.unit, revision:o.revision, label:display(o),
          marker:row.marker, link:row.link, name:row.name, from:d.lane});
      } else selected.delete(row.id);
      announce(''); draw();
    };
    let help = '';
    if (d && !progress(d.job)){
      if (!opts.length) help = d.lane ? 'No other text models installed.' : 'Prepare a text model in Lanes first.';
      else if (!opts.some(o => o.revision)) help = errorText(opts[0].reason);
    }
    show(parts.help, help);
  }
  function machine(row){
    const host = row.host;
    let parts = controls.get(row.id);
    if (parts && parts.box.parentNode !== host){ parts.box.remove(); parts = null; }
    if (!parts){ parts = makeControls(host); controls.set(row.id, parts); }
    const d = row.data;
    if (d?.job && d.job.id === uncertain.get(row.link)?.id){
      uncertain.delete(row.link); alerts.delete(row.link);
    }
    // A release can finish after the browser timed out. An unanswered offer
    // can also have no outgoing access, so retire only the old release alert.
    const released = alerts.get(row.link)?.releaseMarker;
    if (released && row.peer && row.out?.marker !== released) alerts.delete(row.link);
    agreement(row, parts);
    show(parts.load, loadLabel(row));
    options(row, parts);
    show(parts.line, describe(d?.job, d));
    parts.line.classList.toggle('ms-warn', ['failed','expired','blocked'].includes(d?.job?.state));
    const message = uncertain.has(row.link) ? 'Waiting for confirmation. Check this Spark before sending another change.'
      : (alerts.get(row.link)?.text || '');
    show(parts.error, message);
  }
  function rows(){
    const items = view.map(rowFor);
    const extras = [];
    for (const p of roster?.peers || []){
      const id = 'peer:' + p.name;
      if (items.some(x => x.id === id)) continue;
      extras.push(id);
      let card = missing.get(id);
      if (!card){
        card = el('article','ms-node');
        card.append(el('h3',null,p.name), el('p','ms-intro','Waiting for telemetry'));
        $('ms-missing').append(card); missing.set(id, card);
      }
      items.push(rowFor({id, name:p.name, host:card}));
    }
    for (const [id,card] of missing){
      if (!extras.includes(id)){ card.remove(); missing.delete(id); }
    }
    $('ms-missing').hidden = !extras.length;
    return items;
  }
  function current(row, item){
    return !!(row && row.link === item.link && row.marker === item.marker && row.data &&
      !progress(row.data.job) && !uncertain.has(item.link) && row.data.lane === item.from &&
      row.data.options.some(v => v.unit === item.unit && v.revision === item.revision));
  }
  function interruptible(row){
    return row?.data?.lane && row.data.requests > 0 && row.data.requests === row.data.proxy
      ? row.data.requests : null;
  }
  function validPlan(all){
    if (!plan) return false;
    return plan.every(v => {
      const row = all.find(x => x.id === v.id);
      return !switching.has(v.link) && current(row, v) && (!v.box?.checked || v.total === interruptible(row));
    });
  }
  function draw(){
    const enabled = !!roster?.enabled;
    const toggle = $('ms-enable');
    toggle.disabled = !roster || submitting || switching.size > 0 || deciding.size > 0;
    setText(toggle, enabled ? 'Turn off controls' : 'Enable controls');
    setText('ms-mode', enabled ? 'Beta · Controls on' : 'Beta · Read only');
    let hint = 'Enable controls here and on each paired Spark. Each owner approves access separately. Only installed text models can start.';
    if (enabled){
      hint = roster.peers?.length
        ? 'Request control on a card, then approve the matching code in the other cockpit. Access ends after 4 hours or when either cockpit restarts.'
        : 'Choose an installed text model on this Spark. To manage a second machine, select Pair a Spark.';
    }
    setText('ms-explain', hint);
    show($('ms-access'), lastError || (roster?.pair_error ? 'Check the local pairing settings.' : ''));
    const all = rows(), keep = new Set(all.map(row => row.id));
    for (const [id,parts] of controls){
      if (!enabled || !keep.has(id)){ parts.box.remove(); controls.delete(id); }
    }
    for (const [id,item] of selected){
      if (!current(all.find(o => o.id === id), item) && !plan){
        selected.delete(id);
        if (!submitting) announce('Selection cleared on ' + item.name + '. Review that Spark again.');
      }
    }
    if (enabled) for (const row of all) machine(row);
    $('ms-actions').hidden = !enabled || !!plan;
    $('ms-actions').classList.toggle('ms-chosen', !!selected.size);
    $('ms-review').disabled = !selected.size || submitting;
    $('ms-reset').disabled = !selected.size || submitting;
    setText('ms-review', selected.size ? 'Review changes (' + selected.size + ')' : 'Review changes');
    $('ms-plan').hidden = !plan;
    if (plan){
      const valid = validPlan(all);
      $('ms-submit').disabled = !valid || submitting;
      $('ms-back').disabled = submitting;
      setText('ms-change-warning', submitting ? 'Sending changes…'
        : valid ? 'Leave both cockpits running. Your phone can sleep. If a Spark is unreachable, check it before retrying.'
        : 'A selection, connection or request count changed. Go back and review the current state.');
      for (const p of plan){
        const row = all.find(x => x.id === p.id);
        setText(p.load, row ? loadLabel(row) : 'No reply');
      }
    }
    if (enabled && all.length && sparkReport.observeCards(all)) verifyPreview();
  }
  function review(event){
    if (plan || submitting || !selected.size) return;
    opener = event.currentTarget;
    const items = rows();
    const area = $('ms-changes'); area.replaceChildren();
    plan = [];
    for (const [id, choice] of selected){
      const row = items.find(x => x.id === id);
      if (!current(row, choice)){ plan = null; draw(); return; }
      const section = el('div', 'ms-plan-row');
      const target = choice.from ? title(choice.from) + ' → ' + choice.label : 'Start ' + choice.label;
      const load = el('p','ms-load');
      section.append(el('strong', null, choice.name), el('p','ms-intro',target), load);
      const total = interruptible(row);
      let box = null;
      if (total){
        const label = el('label','ms-interrupt');
        box = el('input'); box.type = 'checkbox';
        box.addEventListener('change', draw);
        label.append(box, el('span', null, 'Interrupt ' + many(total) + ' on ' + choice.name + ' now instead of waiting.'));
        section.append(label);
      } else if (choice.from) {
        section.append(el('p','ms-help','Wait for the engine and proxy to be idle. If counts are unavailable, no stop is sent.'));
      }
      plan.push({...choice, id, box, total, load});
      area.append(section);
    }
    setText('ms-submit', plan.length === 1 ? 'Apply change' : 'Apply ' + plan.length + ' changes');
    announce(''); draw(); $('ms-plan-title').focus();
  }
  async function apply(){
    if (submitting || !plan) return;
    const items = rows();
    if (!validPlan(items)){ draw(); return; }
    const work = plan.map(c => {
      const row = items.find(o => o.id === c.id);
      return {row, req:forBox(row, {op:'run', id:shortId(), target:c.unit, revision:c.revision,
        interrupt:c.box?.checked ? c.total : null})};
    });
    submitting = true; draw();
    $('ms-submit').disabled = true;
    try {
      const results = await Promise.all(work.map(v => issue(v.row, v.req)));
      const failed = results.filter(r => !r || r.error || !['connected','local'].includes(r.status)).length;
      const rejected = results.filter(refused).length;
      const amounts = [rejected && (rejected + ' declined'), failed > rejected && ((failed - rejected) + ' unconfirmed')];
      announce(failed ? 'Changes requested · ' + amounts.filter(Boolean).join(' · ') + '. Check each card.'
        : 'Changes sent. Each Spark will report its own result.');
    } finally {
      submitting = false;
      plan = null; selected.clear(); draw(); schedule();
      $('ms-sent').tabIndex = -1; $('ms-sent').focus();
    }
  }

  function verifyPreview(){
    const shown = $('ms-trial-report');
    if (shown.hidden) return false;
    const valid = shown.textContent === sparkReport.preview();
    for (const id of ['ms-trial-save','ms-trial-copy']) $(id).disabled = !valid;
    setText('ms-trial-note', valid ? 'Review this file before sharing it. Nothing is uploaded.'
      : 'New readings arrived. Preview the trial report again before sharing.');
    return valid;
  }
  function ipCommand(){
    const ip = $('ms-ip').value.trim(), bytes = ip.split('.');
    if (bytes.length !== 4 || !bytes.every(n => /^(0|[1-9][0-9]{0,2})$/.test(n) && Number(n) < 256)
        || [0,127].includes(+bytes[0]) || +bytes[0] >= 224) return '';
    return 'python3 ~/dgx-spark-qwen38/clients/pair.py add ' + ip;
  }
  function bind(){
    $('ms-pair').addEventListener('click', () => {
      $('ms-add').open = true;
      const title = $('ms-add-title');
      title.focus({preventScroll: true});
      title.scrollIntoView?.({block: 'center'});
    });
    $('ms-enable').addEventListener('click', async () => {
      if (submitting || !roster) return;
      const enabled = roster.enabled;
      if (enabled){
        const all = rows(), unknown = uncertain.size > 0 || all.some(unknownChange);
        if ((unknown || all.some(r => progress(r.data?.job))) && !window.confirm(interruptWarning(unknown))) return;
      }
      submitting = true; draw();
      const result = await send({op: enabled ? 'disable' : 'enable'});
      if (result.error) announce(errorText(result.error));
      else if (result.status === 'disabled'){
        resetControls();
        roster = {enabled:false};
        announce('Controls off. Check any change already sent on its Spark.');
        draw();
      } else announce('');
      submitting = false;
      schedule();
    });
    $('ms-review').addEventListener('click', review);
    $('ms-back').addEventListener('click', () => {
      if (submitting) return;
      plan = null; draw();
      if (opener?.isConnected && !opener.hidden && !opener.disabled) opener.focus();
      else ($('ms-review').disabled ? $('ms-enable') : $('ms-review')).focus();
    });
    $('ms-reset').addEventListener('click', () => { selected.clear(); draw(); });
    $('ms-submit').addEventListener('click', apply);
    $('ms-ip').addEventListener('input', () => {
      const cmd = ipCommand();
      show($('ms-cmd'), cmd);
      $('ms-copy-cmd').hidden = !cmd;
      setText('ms-ip-note', cmd ? 'Run on this Spark in a terminal. Confirm the machine name and address before pairing.'
        : 'Enter a valid IPv4 address to prepare a command. Nothing is sent.');
    });
    $('ms-copy-cmd').addEventListener('click', () => {
      const cmd = ipCommand();
      if (cmd && cmd === $('ms-cmd').textContent) copyText(cmd);
    });
    $('ms-trial-show').addEventListener('click', () => {
      const text = $('ms-trial-report');
      if (!roster?.enabled && !JSON.parse(sparkReport.preview()).events.length){
        setText('ms-trial-note', 'Enable controls to start a timeline, or use Check setup for a read-only report.');
        return;
      }
      for (const id of ['ms-trial-report','ms-trial-save','ms-trial-copy']) $(id).hidden = false;
      setText(text, sparkReport.preview()); verifyPreview(); text.focus();
    });
    $('ms-trial-clear').addEventListener('click', () => {
      sparkReport.clear();
      for (const id of ['ms-trial-report','ms-trial-save','ms-trial-copy']) $(id).hidden = true;
      setText('ms-trial-report', '');
      setText('ms-trial-note', 'Timeline cleared. Nothing is uploaded.'); draw();
    });
    $('ms-trial-copy').addEventListener('click', () => {
      if (verifyPreview()) copyText($('ms-trial-report').textContent);
    });
    $('ms-trial-save').addEventListener('click', () => {
      if (!verifyPreview()) return;
      const a = el('a');
      a.href = URL.createObjectURL(new Blob([$('ms-trial-report').textContent], {type:'application/json'}));
      a.download = 'alzeo-multi-spark.json'; a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    });
    onShow('sparks', () => schedule());
    document.addEventListener('visibilitychange', () => { if (!document.hidden && needed()) schedule(); });
  }
  if ($('ms-enable')) bind();
  return {mount(nodes, cards){
    if (!$('ms-enable')) return;
    view = nodes.map(n => ({id:n.id, name:n.name, host:cards.get(n.id).card}));
    draw();
  }};
})();

/* Multi-Spark beta. A picture of the machines in the existing pair, with
   this machine's physical links kept separate. No discovery traffic or
   calls to another machine from the browser. */
(() => {
  const unknown = 'Unknown';
  const peerLimit = 8, modelLimit = 16;   // collect_pair and the proxy's summary
  const peerLabel = i => 'Spark ' + (i + 2);
  const record = v => v && typeof v === 'object' && !Array.isArray(v);
  const number = (v, max) => Number.isFinite(v) && v >= 0 && v <= max;
  const reading = (v, max, suffix) => number(v, max) ? Math.round(v) + suffix : unknown;
  const cards = new Map(), sockets = [];
  let links = null;
  let freshnessKey = '';
  const freshnessOfCards = () =>
    ['pair', 'spark_links', 'lifecycle', 'machine', 'engine_info', 'gpu'].map(fresh).join();

  function recency(key){
    const age = lastAges[key], period = (F.config?.periods || {})[key] || 5;
    const drift = lastFrameAt ? Math.max(0, (Date.now() - lastFrameAt) / 1000) : 0;
    if (lastErrors[key] || renderErr[key] || !Number.isFinite(age)) return 'unavailable';
    return age + drift <= 3 * period + 3 ? 'fresh' : 'stale';
  }
  const fresh = key => recency(key) === 'fresh';
  function local(){
    const age = record(F.life?.engines) ? recency('lifecycle') : 'unavailable';
    const healthy = age === 'fresh';
    const current = healthy ? servingEngine() : null;
    const gpu = fresh('gpu') && F.gpu, machine = fresh('machine') && F.machine;
    const mem = machine?.mem;
    const item = {id: 'local', age, name: 'This Spark', tag: 'Local', mem: pairMemory(mem?.MemTotal, mem?.MemAvailable),
                  cpu: machine?.cpu_pct?.cpu, temp: gpu?.temp_c, watts: gpu?.power_w};
    if (!healthy) return {...item, status: 'Waiting', text: 'Reading local lanes'};
    if (!current) return {...item, status: 'Idle', text: 'No main lane running', lane: 'idle'};
    const [unit, engine] = current;
    // The local proxy also lists remote models. Use only a target reported
    // during the current lifetime of the engine, or the lane family.
    const target = fresh('engine_info') && servedTarget(unit);
    const title = (target && TARGET_NAME[target]) || LANE_NAME[unit] || 'Local lane';
    const label = stateLabel(engine);
    const known = ['ready', 'degraded', 'wedged', 'stopping'].includes(engine.state) && label === STATE_LABEL[engine.state];
    const lane = engine.restarting ? 'restarting' : TRANSITIONAL.has(engine.state) ? 'starting' : known ? engine.state : 'unknown';
    const count = lane === 'ready' && typeof target === 'string' && Object.hasOwn(TARGET_NAME, target) ? 1 : null;
    return {...item, status: sentence(label), tone: stateKind(engine.state), text: title, lane, count};
  }
  function peer(name, entry, recent, i){
    const item = {id: 'peer:' + name, name, tag: peerLabel(i) + ' · Paired'};
    if (!recent) return {...item, status: 'Stale', tone: 'warn', text: 'Waiting for an update'};
    if (entry?.error) return {...item, status: 'No reply', tone: 'warn', text: 'Check the pair in Now'};
    const s = entry?.state;
    const models = record(s) && Array.isArray(s.models) && s.models.slice(0, modelLimit);
    if (!models || models.some(m => typeof m !== 'string' || !m.trim() || m.length > 200))
      return {...item, status: 'Unknown', tone: 'warn', text: 'No model list'};
    // An empty list can mean the remote engine did not answer.
    item.text = models.join(' · ') || 'No models reported';
    item.replied = true;
    item.count = models.length;
    if (s.cockpit) return {...item, status: 'Proxy only', tone: 'warn'};
    return {...item, status: 'Connected', tone: 'ok', mem: pairMemory(s.mem_total, s.mem_available),
            cpu: s.cpu_pct, temp: s.gpu_temp_c, watts: s.gpu_power_w};
  }
  function newCard(parent){
    const card = el('article', 'ms-node');
    const head = el('div', 'ms-row'), chassis = el('span', 'ms-chassis');
    chassis.setAttribute('aria-hidden', 'true');
    const title = el('div', 'ms-label'), tag = el('span', 'ms-tag'), name = el('h3');
    const status = el('span', 'ms-status');
    title.append(tag, name);
    head.append(chassis, title, status);
    const model = el('p', 'ms-model');
    const mem = el('div', 'ms-row ms-mem'), used = el('span');
    mem.append(el('span', null, 'RAM in use'), used);
    const bar = el('div', 'ms-meter'), fill = el('span');
    bar.setAttribute('aria-hidden', 'true'); bar.append(fill);
    const metrics = el('dl', 'ms-readings');
    const slots = ['GPU temp', 'GPU power', 'CPU use'].map(k => {
      const row = el('div'), v = el('dd');
      row.append(el('dt', null, k), v); metrics.append(row); return v;
    });
    card.append(head, model, mem, bar, metrics);
    parent.append(card);
    return {card, tag, name, status, model, used, bar, fill, slots};
  }
  function draw(parent, item){
    const parts = cards.get(item.id) || newCard(parent);
    cards.set(item.id, parts);
    const {card, tag, name, status, model, used, bar, fill, slots} = parts;
    card.classList.toggle('ms-local', item.id === 'local');
    card.dataset.tone = item.tone || '';
    setText(tag, item.tag); setText(name, item.name); setText(status, item.status); setText(model, item.text);
    const m = item.mem;
    setText(used, m ? fmtGiB(m.used) + ' / ' + fmtGiB(m.total) : unknown);
    // Keep the space when a reading expires. An empty meter means zero use.
    bar.style.visibility = m ? '' : 'hidden';
    fill.style.width = (m ? m.pct : 0) + '%';
    setText(slots[0], reading(item.temp, 125, ' °C'));
    setText(slots[1], reading(item.watts, 500, ' W'));
    setText(slots[2], reading(item.cpu, 100, '%'));
    return card;
  }
  function pathState(raw, domain){
    const p = Array.isArray(raw?.paths) && raw.paths.find(v => v?.domain === domain);
    if (p?.observed !== true || !['up', 'down'].includes(p.state)) return {state: 'unknown'};
    const mb = p.speed_mbps;
    const rate = p.state === 'up' && number(mb, 200000) && mb > 0
      ? ' · ' + (mb >= 1000 ? mb / 1000 + ' Gb/s' : mb + ' Mb/s') : '';
    return {state: p.state, rate};
  }
  function linkAge(){
    return ['ok', 'partial'].includes(links?.status) && Array.isArray(links.ports) ? recency('spark_links') : 'unavailable';
  }
  function ports(age){
    const list = age === 'fresh' ? links.ports : [];
    return [0, 1].map(n => {
      const port = list.find(v => v?.port === n);
      return [0, 2].map(d => pathState(port, d));
    });
  }
  function renderLinks(){
    const age = linkAge(), list = ports(age);
    const seen = list.flat().some(p => p.state !== 'unknown');
    const note = age === 'unavailable' ? 'Local port data is unavailable.'
      : age === 'stale' ? 'Local port readings are out of date.'
      : links.status === 'partial' ? 'Only some interface readings are available.'
      : !seen ? 'No matching interface is visible to this cockpit.' : 'Link state and speed per path on this Spark.';
    setText('ms-links-note', note);
    list.forEach((paths, i) => {
      if (!sockets[i]){
        const face = el('div', 'ms-port');
        face.append(el('h3', null, 'Port ' + i));
        sockets[i] = paths.map((_, j) => {
          const row = el('div', 'ms-row'), value = el('span');
          row.append(el('span', null, 'PCI ' + (j ? 2 : 0)), value);
          face.append(row); return value;
        });
        $('ms-ports').append(face);
      }
      paths.forEach((p, j) => {
        const node = sockets[i][j]; node.dataset.state = p.state;
        setText(node, sentence(p.state) + (p.rate || ''));
      });
    });
  }
  function peers(){
    const boxes = F.pair?.boxes, age = record(boxes) ? recency('pair') : 'unavailable';
    const entries = record(boxes) ? Object.entries(boxes) : [], current = age === 'fresh';
    const rows = entries.slice(0, peerLimit).map(([name, v], i) => peer(name, v, current, i));
    const limited = current && (F.pair.more === true || entries.length > peerLimit);
    const received = current ? rows.filter(v => v.replied).length : null;
    return {rows, age, current, limited, received};
  }
  function render(){
    const pane = $('ms-machines');
    if (!pane || activeView !== 'sparks') return;
    const {rows, age, limited, received} = peers(), nodes = [local(), ...rows];
    const label = age === 'unavailable' ? 'Waiting for the local pair reading.'
      : age === 'stale' ? 'Pair readings are out of date.'
      : !rows.length ? 'No paired machines are listed.'
      : 'This Spark and ' + rows.length + ' paired · ' + received + ' of ' + rows.length + ' responding';
    setText('ms-overview', limited ? label + ' · Showing the first ' + rows.length + ' peers.' : label);
    for (const [k, parts] of cards){
      if (!nodes.some(n => n.id === k)){ parts.card.remove(); cards.delete(k); }
    }
    nodes.forEach((item, i) => {
      const card = draw(pane, item);
      if (pane.children[i] !== card) pane.insertBefore(card, pane.children[i]);
    });
    if (typeof sparkControls !== 'undefined') sparkControls.mount(nodes, cards);
    renderLinks();
    freshnessKey = freshnessOfCards();
    checkPreview();
  }
  function modelCount(n){
    if (n == null) return 'models unknown';
    return n + (n === 1 ? ' model' : ' models') + ' reported' + (n === modelLimit ? ' (list limit)' : '');
  }
  function setupLines(){
    // Only the local sampling age is known. Export categories, never ticking seconds,
    // free text from a card, remote versions or a verdict about the remote engine.
    const here = local(), {rows, age, current, limited, received} = peers();
    const result = !current ? age : !rows.length ? 'no peers listed' : !received ? 'no model lists received'
      : received < rows.length ? 'some lists missing' : 'each listed peer returned a model list';
    const lines = ['Pair check: ' + result,
      'Paired machines: ' + (current ? rows.length : 'unknown'),
      'Model lists received: ' + (received ?? 'unknown')];
    if (limited) lines.push('Showing the first ' + rows.length + ' peers.');
    lines.push('', 'Local: ' + here.age + ' · main lane ' + (here.lane || 'unknown') + ' · ' + modelCount(here.count));
    rows.forEach((row, i) => {
      const state = !current ? 'unknown' : row.status === 'No reply' ? 'no reply'
        : !row.replied ? 'no model list' : row.status === 'Proxy only' ? 'proxy only' : 'list received';
      lines.push(peerLabel(i) + ': ' + age + ' · ' + state + ' · ' + modelCount(row.count));
    });
    const localAge = linkAge();
    lines.push('', 'Local links: ' + localAge + (localAge === 'fresh' && links.status === 'partial' ? ' · partial' : ''));
    ports(localAge).forEach((paths, i) => lines.push('Port ' + i + ' (PCI 0, 2): ' + paths.map(p => p.state).join(', ')));
    return lines;
  }
  function snapshot(){
    const lines = ['Alzeo Multi-Spark beta · read-only snapshot'];
    const version = F.config?.version;
    if (typeof version === 'string' && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(version))
      lines.push('Local cockpit: v' + version);
    lines.push(...setupLines());
    return lines.join('\n');
  }
  function checkPreview(){
    const report = $('ms-report');
    if (report.hidden) return false;
    const current = report.textContent === snapshot();
    // Keep keyboard focus while the live readings change. Both actions recheck on click.
    for (const id of ['ms-copy', 'ms-download']){
      const button = $(id);
      if (button.getAttribute('aria-disabled') !== String(!current)) button.setAttribute('aria-disabled', String(!current));
    }
    setText('ms-changed', current ? '' : 'Readings changed. Refresh the report with Check setup before sharing.');
    return current;
  }
  on('spark_links', d => { links = d; });
  onShow('sparks', render);
  afterApply(render);
  onFreshness(() => {
    // Redraw once when a source becomes stale, even if the stream stopped.
    if (activeView === 'sparks' && freshnessKey !== freshnessOfCards()) render();
  });
  $('ms-preview')?.addEventListener('click', () => {
    render();
    setText('ms-report', snapshot());
    $('ms-report').hidden = false; $('ms-copy').hidden = false; $('ms-download').hidden = false;
    checkPreview();
    $('ms-report').focus();
  });
  $('ms-copy')?.addEventListener('click', () => {
    if (checkPreview()) copyText($('ms-report').textContent);
  });
  $('ms-download')?.addEventListener('click', () => {
    if (!checkPreview()) return;
    const a = el('a');
    a.href = URL.createObjectURL(new Blob([$('ms-report').textContent], {type: 'text/plain;charset=utf-8'}));
    a.download = 'alzeo-multi-spark.txt';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  });
})();

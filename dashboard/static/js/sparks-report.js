/* Multi-Spark observations for a volunteer to review. Only this tab holds the
   lookup tables. Build each event from a fixed set of fields before comparing
   or exporting it. See docs/multi-spark.md for the trial and reporting steps. */
const sparkReport = (() => {
  const maxEvents = 512, maxSparks = 64, maxLanes = 64, maxAttempts = 512;
  const statuses = new Set(['local', 'offline', 'unsupported', 'unpaired', 'unavailable',
                            'pending', 'denied', 'enabled', 'connected', 'expired']);
  const finished = new Set(['ready', 'failed', 'cancelled', 'expired', 'blocked']);
  const states = new Set(['waiting', 'checking', 'stopping', 'starting', 'verifying', ...finished]);
  const reasons = new Set(['busy', 'stale', 'unsupported', 'not_installed', 'not_ready',
    'no_metrics', 'no_approval', 'expired', 'declined', 'offline', 'timeout', 'invalid',
    'changed', 'start_failed', 'stop_failed', 'cancelled', 'conflict', 'unavailable',
    'lost', 'unverified', 'blocked', 'failed', 'side_busy', 'memory', 'memory_unknown', 'pending']);
  const key = v => typeof v === 'string' && v.length <= 512 && !!v.trim();
  const unit = v => key(v) && (typeof LANE_NAME === 'undefined' || (LANE_NAME && Object.hasOwn(LANE_NAME, v)));
  const statusOf = row => statuses.has(row.status) && (row.status !== 'local' || row.local) ? row.status : 'unknown';
  const fresh = status => !['offline', 'unavailable', 'unknown'].includes(status);
  const count = v => Number.isSafeInteger(v) && v >= 0 && v <= 1000000 ? v : null;
  const version = v => typeof v === 'string' && /^\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(v) ? v : null;
  // Keep one time origin even if the host later replaces its timing API.
  const clock = globalThis.performance?.now?.bind(globalThis.performance) || Date.now;
  const nodes = new Map(), lanes = new Map(), events = [];
  let start = null, sequence = 0, attempts = 0, stopped = false;

  function clear(){
    nodes.clear(); lanes.clear(); events.length = 0;
    start = null; sequence = 0; attempts = 0; stopped = false;
  }
  function jobReading(node, raw, status, lane){
    if (!key(raw?.id)) return null;
    if (!node.jobs.has(raw.id)) node.jobs.set(raw.id, {attempt: ++attempts});
    const job = node.jobs.get(raw.id), target = lanes.get(raw.target) || null;
    const state = states.has(raw.state) ? raw.state : 'unknown';
    const seconds = raw.elapsed;
    const item = {attempt: job.attempt, target, state, reason: reasons.has(raw.reason) ? raw.reason : null,
                  elapsed_s: Number.isFinite(seconds) && seconds >= 0 && seconds <= 604800 ? seconds : null,
                  interrupted: count(raw.interrupted),
                  stop: raw.stop === 'done' || raw.stop === 'accepted' ? raw.stop : null};
    if (state === 'ready'){
      const online = node.local ? status === 'local' : ['connected', 'enabled'].includes(status);
      item.matched = online && target !== null && target === lane && raw.reason == null;
    }
    job.outcome = item.matched ? 'matchedReady'
      : ['failed', 'cancelled', 'expired', 'blocked'].includes(state) ? state : 'unresolved';
    return item;
  }
  function reading(node, row){
    const status = statusOf(row), current = fresh(status);
    const lane = current ? lanes.get(row.lane) || null : null;
    return {status, version: version(row.version), lane,
            requests: current ? count(row.requests) : null, waiting: current ? count(row.waiting) : null,
            proxy: current ? count(row.proxy) : null, job: jobReading(node, row.job, status, lane)};
  }
  function record(node, data, at_ms){
    // A ticking job must leave the entire preview byte-for-byte unchanged.
    const signature = JSON.stringify(data, (k, v) => k === 'elapsed_s' ? undefined : v);
    if (signature === node.signature) return;
    node.signature = signature;
    node.last = {sequence: ++sequence, at_ms, spark: node.spark, local: node.local, ...data};
    events.push(node.last);
    if (events.length > maxEvents) events.shift();
  }
  function observeCards(cards){
    // A grant can predate the first poll. Until its reply arrives we have
    // neither the remote lane nor evidence of an idle Spark.
    return observe(cards.map(({id, local, status, data}) => {
      if (!data) return {id, local, status: status === 'connected' ? 'unknown' : status};
      // A cockpit keeps its latest job even after it finishes. Ignore an
      // already finished job at this Spark's first reading in a new timeline.
      // Keep a change already in progress, and later changes even if the
      // first reading of the new ID is its outcome.
      const node = nodes.get(id), {version, lane, requests, waiting, proxy, job} = data;
      const previous = node?.sampled ? node.previous
        : finished.has(job?.state) && key(job.id) ? job.id : null;
      return {id, local, status, version, lane, requests, waiting, proxy,
              sampled:true, previous, job: previous === job?.id ? null : job};
    }));
  }
  function observe(rows){
    if (stopped || !Array.isArray(rows) || !rows.length || rows.length > 9) return false;
    // Validate the full frame before marking any previously listed card absent.
    const seen = new Set(), addedLanes = new Set();
    let addedNodes = 0, addedJobs = 0;
    for (const row of rows){
      if (!key(row?.id) || typeof row.local !== 'boolean' || seen.has(row.id)) return false;
      seen.add(row.id);
      const node = nodes.get(row.id);
      if (!node) addedNodes++;
      else if (node.local !== row.local) return false;
      const hasJob = key(row.job?.id);
      if (hasJob && !node?.jobs.has(row.job.id)) addedJobs++;
      for (const value of [fresh(statusOf(row)) && row.lane, hasJob && row.job.target]){
        if (unit(value) && !lanes.has(value)) addedLanes.add(value);
      }
    }
    // Never recycle a label for a different machine, lane or attempt.
    if (nodes.size + addedNodes > maxSparks || lanes.size + addedLanes.size > maxLanes ||
        attempts + addedJobs > maxAttempts){
      stopped = true;
      return true;
    }
    for (const name of addedLanes) lanes.set(name, 'Lane ' + (lanes.size + 1));
    const before = sequence, now = clock();
    if (start === null) start = now;
    const at = Math.max(events.at(-1)?.at_ms || 0, Math.round(now - start));
    for (const row of rows){
      if (!nodes.has(row.id)){
        nodes.set(row.id, {spark: 'Spark ' + (nodes.size + 1), local: row.local, jobs: new Map()});
      }
      const node = nodes.get(row.id);
      if (row.sampled && !node.sampled){
        node.sampled = true;
        node.previous = row.previous;
      }
      record(node, reading(node, row), at);
    }
    for (const [id, node] of nodes){
      if (!seen.has(id) && node.last.status !== 'unlisted') record(node, {status: 'unlisted'}, at);
    }
    return sequence !== before;
  }
  function preview(){
    const current = [], byOutcome = {matchedReady: 0, failed: 0, cancelled: 0, expired: 0, blocked: 0, unresolved: 0};
    for (const node of nodes.values()){
      if (node.last.status !== 'unlisted') current.push(node.last);
      for (const job of node.jobs.values()) byOutcome[job.outcome]++;
    }
    const summary = {listed: current.length, unlisted: nodes.size - current.length,
                     connectedPeers: current.filter(n => !n.local && n.status === 'connected').length,
                     attempts, byOutcome, droppedEvents: sequence - events.length, recordingStopped: stopped};
    return JSON.stringify({format: 'alzeo-multi-spark', version: 1, summary, current, events}, null, 2);
  }
  return Object.freeze({observeCards, observe, preview, clear});
})();

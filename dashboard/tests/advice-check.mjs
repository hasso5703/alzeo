// node dashboard/tests/advice-check.mjs. Page scripts with virtual time and no network.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {runJob} from './fakedom.js';

// Use the page suite's own HTML parser and script order.
const page = JSON.parse(execFileSync('python3', ['-B', '-c', `
import json, pagejs
print(json.dumps(dict(tree=pagejs.tree((pagejs.STATIC / 'index.html').read_text()),
                      scripts=[str(pagejs.STATIC / s) for s in pagejs.SCRIPTS])))
`], {cwd: new URL('.', import.meta.url)}));

async function check(body, options = {}){
  const {result, errors} = await runJob({...page, ...options, body: `
    const expect = (ok, why) => { if (!ok) throw new Error(why); };
    const card = $('advice'), visible = () => !card.hidden, text = id => $(id).textContent;
    function sample(kind = 'gpu_heat'){
      const data = {
        gpu: {temp_c: 91, margin_c: 4, max_mhz: 3003, limits: [], power_w: 65, use_pct: 97, procs: [{pid: 123}],
              clock: {nvidia_smi: true, set: null, kept: 'none', mhz: 2511}},
        box: {helper: true, cpu: {chosen: 'none', limits_mhz: [3900, 2808], cores_mhz: [3900, 2808], policies_match: true},
              memory_guard: {enabled: 'disabled', active: 'inactive'}, anti_freeze: {chosen: false, ms: 0}, lru_gen: true},
        lifecycle: {engines: {}, blocked: {}, events: []},
        machine: {mem: {MemTotal: 120 * GIB, MemAvailable: 18 * GIB}},
        job: {current: null, recent: [], locked: false},
        advice: kind === 'gpu_heat' ? {} : {kind, available_gib: 1.25}
      };
      if (kind === 'repair_guard' || kind === 'anti_freeze')
        data.box.memory_guard = {enabled: 'enabled', active: kind === 'repair_guard' ? 'failed' : 'active'};
      if (kind === 'anti_freeze') data.box.guard_repeat = true;
      // The box clock and the browser clock need not agree.
      const ts = Date.now() / 1000 - 7200;
      if (kind === 'gpu_heat') data.gpu.heat = {kind, temp_c: 91, margin_c: 4, cpu: true, gpu_at: ts};
      return Object.fromEntries(Object.entries(data).map(([k, data]) => [k, {data, ts}]));
    }
    ${body}
    expect(!__fetches.some(r => r.init.method === 'POST'), 'no suggestion may send an action');
    expect(!warned.after, 'the suggestion renderer threw: ' + warned.after);
    report(true);
  `});
  assert.deepEqual(errors, []);
  assert.equal(result, true);
}

await check(`
  for (const id of ['mm-used','mm-avail','mm-free','mm-cache','mm-swap'])
    expect($(id).querySelector('.mem-wait') && text(id).includes('Loading'), id + ' is waiting for its first reading');
  const state = sample(), mem = state.machine.data.mem;
  Object.assign(mem, {Cached:GIB, MemFree:3 * GIB});
  applyCalm(state);
  expect(text('mm-free') === fmtGiB(3 * GIB) && !$('mm-free').querySelector('.mem-wait'), 'first free reading replaces the placeholder');
  mem.MemFree = 0;
  applyCalm(state);
  expect(text('mm-free') === fmtGiB(0), 'zero free is a reading');
  for (const missing of [undefined, -1, null, NaN, '0']){
    mem.MemFree = missing;
    applyCalm(state);
    expect(text('mm-free') === 'unavailable', 'missing values never appear as an old reading or as zero');
  }
  expect(text('mm-swap') === 'unavailable', 'missing swap readings are not zero');
  Object.assign(mem, {Cached:null, SwapTotal:0, SwapFree:0});
  applyCalm(state);
  expect(text('mm-cache') === 'unavailable' && text('mm-swap') === fmtGiB(0), 'zero swap and missing cache differ');
  Object.assign(mem, {Cached:0, SwapTotal:GIB, SwapFree:3 * GIB, MemAvailable:undefined});
  applyCalm(state);
  expect(text('mm-cache') === fmtGiB(0) && text('mm-swap') === 'unavailable', 'an inconsistent swap reading is unavailable');
  expect(text('mm-used') === 'unavailable' && text('mm-avail') === 'unavailable', 'a missing total or available reading cannot calculate use');
  state.machine.data.mem = {};
  applyCalm(state);
  for (const id of ['mm-used','mm-avail','mm-free','mm-cache','mm-swap'])
    expect(text(id) === 'unavailable', id + ' clears a previous reading when memory data is missing');
`);
await check(`
  const field = $('img-prompt');
  field.focus(); field.value = 'draft';
  applyCalm(sample());
  expect(visible() && document.activeElement === field && field.value === 'draft', 'keep the draft and focus');
  expect(!text('banners').includes('2,200 MHz') && !text('notice-say').includes('2,200 MHz'), 'separate from notices');
  expect(text('advice-line').includes('2,200 MHz') && text('advice-line').includes('3,000 MHz'), 'both caps');
  $('advice-review').focus();
  applyCalm(sample());
  expect(document.activeElement === $('advice-review'), 'the same review button keeps focus');
  for (const view of VIEWS){
    showView(view);
    expect(visible() && document.querySelectorAll('#advice').length === 1, 'one card on ' + view);
  }
  $('advice-review').click();
  expect(activeView === 'machine' && document.activeElement.nextElementSibling === $('gc-pick'), 'visit GPU cap');
  const other = $('advice-other');
  expect(!visible() && $('scrim').hidden && !$('advice-settings').open && other.textContent.includes('CPU'), 'review only');
  other.focus();
  const warmer = sample();
  warmer.gpu.data.heat.temp_c = warmer.gpu.data.temp_c = 92;
  applyCalm(warmer);
  expect(other.isConnected && document.activeElement === other && other.parentElement.textContent.includes('92'), 'refresh in place');
  other.click();
  expect(document.activeElement.nextElementSibling === $('bx-cpu') && $('scrim').hidden, 'separate CPU visit');
  expect($('advice-other').textContent.includes('GPU'), 'return to GPU');
  expect($('gc-pick').querySelector('[data-cap="none"]').getAttribute('aria-checked') === 'true', 'no cap change');
  $('advice-other').focus();
  const capped = sample();
  capped.gpu.data.clock.kept = '2200';
  applyCalm(capped);
  expect(!document.querySelector('.advice-note') && $('advice-links').hidden && document.activeElement === $('bx-cpu'), 'cap retracts review beside the last setting');
  applyCalm(sample());
  $('gc-pick').querySelector('[data-cap="2200"]').click();
  expect(!$('scrim').hidden, 'the existing confirmation is still required');
`);

await check(`
  for (const [kind, pick, words] of [
    ['memory_guard', 'bx-guard', 'fell to 1.25 GiB'], ['repair_guard', 'bx-guard', 'enabled but failed'],
    ['anti_freeze', 'bx-freeze', 'outside Alzeo']]){
    applyCalm(sample(kind));
    expect(visible() && text('advice-reason').includes(words), kind);
    $('advice-review').click();
    expect(!visible() && document.activeElement.nextElementSibling === $(pick) && $('scrim').hidden, 'review ' + kind);
  }
  applyCalm(sample('unknown'));
  expect(!visible() && $('advice-links').hidden && !document.querySelector('.advice-note'), 'retract silently');
  const single = sample();
  single.box.data.cpu = {chosen: '2600', limits_mhz: [2600], cores_mhz: [3900, 2808]};
  single.gpu.data.heat.cpu = false;
  single.gpu.data.heat.margin_c = single.gpu.data.margin_c = -1;
  applyCalm(single);
  expect(visible() && !text('advice-reason').includes('3,000') && text('advice-reason').includes('above'), 'only GPU');
  $('advice-review').click();
  expect(document.activeElement.nextElementSibling === $('gc-pick') && !$('advice-other'), 'no CPU visit for GPU alone');
`);

await check(`
  for (const kind of ['repair_guard', 'memory_guard', 'anti_freeze', 'gpu_heat']){
    for (const gpu of [{smi: 'no answer', temp_c: null}, {temp_c: NaN}, {temp_c: -1}]){
      const s = sample(kind); Object.assign(s.gpu.data, gpu); applyCalm(s);
      expect(visible() === (kind !== 'gpu_heat'), 'GPU sensor failure and ' + kind);
    }
    for (const procs of [[null], [null, {pid: 123}], 1, [{pid: 'NaN'}]]){
      const s = sample(kind); s.gpu.data.procs = procs; applyCalm(s);
      expect(visible() === (kind !== 'gpu_heat'), kind + ' with unreadable processes');
      expect(!renderErr.gpu && !warned.after && Number.isFinite(poolParts().lane),
        'malformed process rows must not break Now or Machine');
    }
    for (const change of [s => s.gpu.data.error = 'unavailable', s => s.gpu.ts -= 45, s => delete s.gpu]){
      const s = sample(kind); change(s); applyCalm(s);
      expect(visible() === (kind !== 'gpu_heat'), kind + ' with ' + change);
    }
  }
`);

await check(`
  for (const src of Object.keys(sample())){
    const s = sample();
    s[src].ts -= 45; applyCalm(s); expect(!visible(), 'stale ' + src);
    s[src].ts += 45; s[src].data.error = 'unavailable'; applyCalm(s); expect(!visible(), 'failed ' + src);
    delete s[src]; applyCalm(s); expect(!visible(), 'missing ' + src);
  }
  for (const change of [s => s.job.data.locked = true, s => s.job.data.current = {id: 1, action: 'gpu_clock', params: {cap: '2200'}},
    s => s.gpu.data.clock.kept = '2400', s => s.gpu.data.clock.set = '2000', s => s.gpu.data.clock.error = 'timeout',
    s => s.gpu.data.clock.set = 'none', s => s.gpu.data.clock.tried = 'none',
    s => s.gpu.data.clock.rejected_mhz = 53917, s => s.gpu.data.smi = 'no answer',
    s => s.gpu.data.limits = ['idle'], s => s.gpu.data.limits = ['display clock setting'],
    s => s.gpu.data.limits = ['software power cap'], s => s.gpu.data.limits = ['unknown'],
    s => s.gpu.data.max_mhz = 53917, s => s.gpu.data.use_pct = 0, s => s.gpu.data.power_w = -1,
    s => s.gpu.data.procs = [], s => s.gpu.data.procs = null, s => s.gpu.data.procs = [{pid: 0}],
    s => s.gpu.data.heat.temp_c = s.gpu.data.temp_c = 110,
    s => s.gpu.data.clock.mhz = 2190, s => s.gpu.data.margin_c = 3, s => s.gpu.ts += 0.1, s => s.box.data.cpu.limits_mhz = [3400, 2200],
    s => s.box.data.cpu.policies_match = false,
    s => s.gpu.data.heat.temp_c = '91', s => s.gpu.data.heat.margin_c = NaN, s => delete s.gpu.data.heat]){
    const s = sample(); change(s); applyCalm(s); expect(!visible(), String(change));
  }
  const off = sample('anti_freeze'); off.box.data.lru_gen = false; applyCalm(off); expect(!visible(), 'unsupported kernel');
  const once = sample('anti_freeze'); once.box.data.guard_repeat = false; applyCalm(once); expect(!visible(), 'single stop');
  const stopped = sample('repair_guard'); stopped.box.data.memory_guard.active = 'inactive'; applyCalm(stopped);
  expect(!visible(), 'an intentional stop is not a failure');
  const reset = sample();
  Object.assign(reset.gpu.data.clock, {set: 'none', tried: 'none', past_grace: true});
  reset.gpu.data.limits = ['hardware thermal slowdown'];
  applyCalm(reset); expect(visible(), 'confirmed reset and driver thermal slowdown');
  applyCalm(sample()); expect(visible(), 'fresh again');
  await __advance(7000);
  expect(!visible() && $('advice-links').hidden, 'connection lost without another frame');
`);

for (const id of ['advice-review', 'advice-close', 'advice-later']){
  await check(`
    applyCalm(sample('memory_guard'));
    const control = $('${id}');
    control.focus();
    applyCalm(sample('memory_guard'));
    expect(document.activeElement === control, 'unchanged category keeps focus');
    applyCalm(sample('gpu_heat'));
    expect(visible() && text('advice-short') === 'GPU heat', 'a new reason can appear');
    expect(document.activeElement === $('stage'), 'do not leave the new category under keyboard focus');
    for (const id of ['advice-close', 'advice-later']){
      expect($(id).getAttribute('aria-label').includes('GPU heat'), id + ' tells which category');
      expect($(id).title === $(id).getAttribute('aria-label'), id + ' names match');
    }
    showView('machine');
    $('advice-settings').open = true;
    $('advice-open').focus();
    applyCalm(sample('memory_guard'));
    expect(document.activeElement === $('advice-settings').querySelector('summary'), 'move off a changed manual link');
  `);
}

await check(`
  const preference = document.querySelector('[data-advice="memory_guard"]');
  applyCalm(sample('memory_guard')); $('advice-close').focus(); $('advice-close').click();
  expect(document.activeElement === $('stage'), 'return focus on keyboard dismissal');
  showView('logs'); applyCalm(sample('memory_guard'));
  expect(!visible() && !$('advice-links').hidden, 'dismissed but still available under Memory');
  expect(+localStorage.getItem('cockpit.advice.memory_guard') === Date.now() + 86400000, 'one day');
  applyCalm(sample()); $('advice-later').click(); applyCalm(sample());
  expect(!visible() && +localStorage.getItem('cockpit.advice.gpu_heat') === Date.now() + 3600000, 'one hour');
  preference.checked = false; preference.dispatchEvent({type:'change'});
  expect(localStorage.getItem('cockpit.advice.memory_guard') === 'off', 'mute this category');
`);
await check(`
  applyCalm(sample());
  expect(!visible(), 'reload preserves the earlier dismissal');
  applyCalm(sample('memory_guard')); expect(!visible(), 'category disabled');
  applyCalm(sample('anti_freeze')); expect(visible(), 'independent category');
  await __advance(1001); applyCalm(sample()); expect(visible(), 'pause expired with fresh evidence');
`, {setup: `localStorage.setItem('cockpit.advice.gpu_heat', Date.now() + 1000);
          localStorage.setItem('cockpit.advice.memory_guard', 'off');`});
await check(`
  applyCalm(sample()); $('advice-close').click(); applyCalm(sample()); expect(!visible(), 'private storage');
  applyCalm(sample('memory_guard')); setCalm(true);
  const old = sample('memory_guard'); old.box.data.memory_guard.active = 'active'; applyCalm(old);
  $('advice-review').click(); expect(activeView === 'now', 'recheck held state before navigating');
  await __advance(1000); expect(!visible(), 'retract stale advice in Calm');
`, {opts: {noStorage: true}});
await check(`
  const view = sample('weight_cache'), event = Math.floor(view.box.ts - 25);
  const a = {kind: 'weight_cache', event, cached: 12 * GIB};
  view.advice.data = a;
  view.weight_hint = {data: {event, cached: a.cached}, ts: view.advice.ts};
  view.box.data.guard_last = {at: event, ended: true, available_mib: 2055};
  view.gpu.data.procs = [];
  view.lifecycle.data.engines = {'qwen38-flash.service': {state: 'stopped'}};
  Object.assign(view.machine.data.mem, {MemAvailable: 88 * GIB, MemFree: 9 * GIB, Cached: 80 * GIB});
  for (const change of [
    x => { x.box.data.guard_last.ended = false; },
    x => { x.weight_hint.ts -= 68; },
    x => { x.gpu.data.procs = [{pid: 123}]; },
    x => { x.gpu.data.procs = null; },
    x => { x.lifecycle.data.engines['qwen38-flash.service'].state = 'starting'; },
    x => { x.machine.data.mem.MemFree = 88 * GIB; },
    x => { x.advice.data.cached = x.weight_hint.data.cached = 2 * GIB; },
    x => { x.weight_hint.data.event = event - 1; },
    x => { x.job.data.recent = [{action: 'release_weights', ended: x.weight_hint.ts + 1}]; },
  ]){
    const stale = JSON.parse(JSON.stringify(view));
    change(stale); applyCalm(stale); expect(!visible(), 'a stale, small or busy offer disappeared');
  }
  applyCalm(view); expect(visible() && text('advice-title').includes('memory stop'), 'a fresh cache suggestion');
  $('advice-review').click();
  expect(activeView === 'machine' && $('scrim').hidden, 'review only opens Machine');
  const note = document.activeElement;
  applyCalm({...view, weight_hint: {...view.weight_hint, ts: view.weight_hint.ts - 65}});
  expect(note.isConnected && note.textContent.includes('readings') && $('advice-links').hidden, 'wait for a fresh cache estimate');
  applyCalm(view);
  expect(document.activeElement === note && note.textContent.includes('12.0 GiB'), 'resume a confirmed cache estimate');
  expect(!__fetches.some(r => r.url === '/api/weight-cache'), 'no preview before an explicit request');
  window.__fetch = (url) => url === '/api/weight-cache'
    ? __response(200, {state:'ready', files:3, cached:a.cached, seconds:88, repo:'demo/Test', preview:'a'.repeat(24)})
    : __response(404, {});
  $('mm-review').focus(); $('mm-review').click();
  // The fetch resolves first. Opening the sheet then schedules focus on the next timer.
  await __settle(); await __advance(1);
  expect(text('mm-outcome').includes('demo/Test'), 'review identifies the model');
  expect(!$('scrim').hidden && SHEET.name === 'release_weights', 'confirmation sheet is open');
  expect(text('sh-warns').includes('demo/Test') && text('sh-lede').includes('on disk'), 'scope and cost');
  expect(Object.keys(SHEET.params).join(',') === 'preview' && SHEET.params.preview === 'a'.repeat(24), 'only the preview');
  expect(document.activeElement === $('sh-cancel'), 'focus on Cancel');
  expect(text('sh-warns').includes('88 seconds'), 'a visible review lifetime');
  $('sh-go').focus();
  await __advance(88000);
  expect($('sh-go').disabled && !$('sh-cancel').disabled, 'expiry disables only the release button');
  expect(document.activeElement === $('sh-cancel') && text('sh-status').includes('expired'), 'expiry is announced');
  await sheetGo();
  expect(!__fetches.some(r => r.url === '/api/action'), 'a stale review cannot be submitted');
`);
await check(`
  showView('machine');
  window.__fetch = () => __response(200, {state:'busy'});
  $('mm-review').click(); await __settle(); await __advance(1);
  expect(text('mm-outcome').includes('stopped') && $('scrim').hidden, 'no busy offer');
  window.__fetch = () => __response(200, {state:'ready', files:3, cached:10*GIB, seconds:30, repo:'demo/Test',preview:'bad'});
  $('mm-review').click(); await __settle(); await __advance(1);
  expect(text('mm-outcome').includes('reliable') && $('scrim').hidden, 'no malformed offer');
  window.__fetch = () => __response(200, {state:'ready',files:1,cached:10*GIB,seconds:88,repo:'demo/Test',preview:'b'.repeat(24)});
  $('mm-review').click(); showView('now'); await __settle(); await __advance(1);
  expect(activeView === 'now' && $('scrim').hidden, 'no interruption after changing views');
  expect(text('mm-outcome').includes('Check again'), 'instructions when returning to the review');
`);
await check(`
  showView('machine');
  for (const [state, needle] of [['busy','CPU embedding lanes'],['shared','shared'],['occupied','in use'],['retry','try again'],
     ['unknown','verify'],['empty','256 MiB']]){
    window.__fetch = () => __response(200,{state});
    $('mm-review').click(); await __settle(); await __advance(1);
    expect(text('mm-outcome').toLowerCase().includes(needle.toLowerCase()) && $('scrim').hidden, state + ' is explained');
  }
  let seq = 0;
  HANDLERS.job.forEach(f => f({current:null, recent:[]}));
  function finishReview(result){
    const j = {id:'review-' + (++seq), action:'release_weights', result, params:{},
      status:'done', started:seq, ended:seq + 1, elapsed:1};
    HANDLERS.job.forEach(f => f({current:null, recent:[j]}));
  }
  finishReview({state:'retry'});
  expect(text('mm-outcome').includes('Check again'), 'a concurrent scan is explained');
  finishReview({state:'checked', before:0, after:0});
  expect(text('mm-outcome').includes('no cached pages'), 'Linux had already reclaimed this memory');
  finishReview({state:'checked', before:GIB, after:GIB});
  expect(text('mm-outcome').includes('kept'), 'no claim about memory freed');
  finishReview({state:'partial', before:GIB, after:null});
  expect(text('mm-outcome').includes('partway') && text('mm-outcome').includes('unavailable'), 'partial reading');
`);
await check(`
  showView('machine');
  let seconds=2;
  window.__fetch = (url) => url === '/api/weight-cache'
    ? __response(200, {state:'ready', files:3, cached:GIB, seconds, repo:'demo/Test', preview:'e'.repeat(24)})
    : __response(404, {});
  $('mm-review').focus(); $('mm-review').click(); await __settle(); await __advance(1);
  closeSheet(); await __advance(100);
  seconds=12;
  $('mm-review').focus(); $('mm-review').click(); await __settle(); await __advance(1);
  await __advance(2500);
  expect(!$('scrim').hidden && !$('sh-go').disabled && !text('sh-status'), 'an old timer cannot touch the new sheet');
  __clock.now += 13000;
  await sheetGo();
  expect($('sh-go').disabled && !__fetches.some(r => r.url === '/api/action'), 'check again before sending even after a suspended tab');
`);
await check(`
  const event = {id: 'done-check', status:'done', action:'release_weights', params:{},
    started:1, ended:2, elapsed:1, result:{state:'checked', before:GIB, after:0}};
  HANDLERS.job.forEach(f => f({current:null, recent:[]}));
  HANDLERS.job.forEach(f => f({current:null, recent:[event]}));
  expect(text('mm-outcome').includes('after 0 MiB'), 'first cache job is announced even with no previous history');
  setText('mm-outcome', 'unchanged');
  HANDLERS.job.forEach(f => f({current:null, recent:[event]}));
  expect(text('mm-outcome') === 'unchanged', 'the event fires only once');
`);
await check(`
  const event = {id: 'released', status:'done', action:'release_weights', params:{},
    started:1, ended:2, elapsed:1, result:{state:'checked', before:GIB, after:0}};
  const next = {id:'next-job', status:'running', action:'smoke', params:{}, started:3, elapsed:1};
  const frame = (current, recent) => HANDLERS.job.forEach(f => f({current, recent}));
  frame(null, []);
  frame(next, [event]);
  expect(text('mm-outcome').includes('after 0 MiB'), 'report a release while the next job is running');
  setText('mm-outcome', 'unchanged');
  const done = {...next, ended:4, status:'done'};
  frame(null, [done, event]);
  expect(text('mm-outcome') === 'unchanged', 'another completion does not replay a release');
  const again = {...event, id:'again', started:5, ended:6, result:{state:'checked', before:GIB, after:GIB}};
  const newest = {...done, id:'newest', started:7, ended:8};
  frame(null, [newest, again, done, event]);
  expect(text('mm-outcome').includes('kept'), 'another completion did not hide the release');
  const last = {...event, id:'last', started:11, ended:12, result:{state:'changed'}};
  frame(null, [last, {...again, id:'older', started:9, ended:10}, newest, again, done]);
  expect(text('mm-outcome').includes('expired'), 'the latest of two new releases wins');
  setText('mm-outcome', 'done');
  frame(null, [newest, again, done, event]);
  expect(text('mm-outcome') === 'done', 'a delayed snapshot does not replay an old result');
`);
await check(`
  const previous = {id: 'previous-check', status:'done', action:'release_weights', params:{},
    started:1, ended:2, elapsed:1, result:{state:'checked', before:GIB, after:0}};
  HANDLERS.job.forEach(f => f({current:null, recent:[previous]}));
  expect(!text('mm-outcome'), 'no notification on first sight of history');
`);
await check(`
  showView('machine');
  offline = true;
  $('mm-review').click(); await __settle();
  expect(!__fetches.some(r => r.url === '/api/weight-cache') && text('mm-outcome').includes('unreachable'), 'offline feedback');
  offline = false;
  window.__fetch = () => __response(502, '<html>');
  $('mm-review').click(); await __settle();
  expect(text('mm-outcome').includes('502') && $('scrim').hidden, 'the server refused the review');
  window.__fetch = () => Promise.reject(new Error('test failure'));
  $('mm-review').click(); await __settle();
  expect(text('mm-outcome').includes('connect') && !text('mm-outcome').includes('kernel'), 'network errors stay separate');
`);
await check(`
  showView('machine');
  window.__fetch = () => __response(200, {state:'ready', files:3, cached:GIB, seconds:45, repo:'demo/Test', preview:'e'.repeat(24)});
  $('mm-review').focus(); $('mm-review').click(); await __settle(); await __advance(1);
  let asked = 0;
  runAction = async () => { asked++; return {status:409, out:{message:'No longer available.'}}; };
  await sheetGo();
  expect(asked === 1 && $('scrim').hidden && text('mm-outcome').includes('Check again'), 'show how to recover from 409');
`);
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement;
  $('advice-other').focus();
  await __advance(7100);
  expect($('advice-links').hidden && !visible() && !$('advice-other'), 'no stale action');
  expect(note.isConnected && document.activeElement === note && !note.textContent.includes('3,000')
    && note.textContent.includes('readings'), 'the reader keeps their place during a short gap');
  // A disconnect clears on the first heartbeat following a fresh frame.
  applyCalm(sample()); await __advance(1000); applyCalm(sample());
  expect(note.isConnected && !!$('advice-other') && document.activeElement === $('advice-other')
    && !visible() && $('scrim').hidden, 'the same explanation restores keyboard focus without opening a sheet');
  await __advance(19000);
  expect(!note.isConnected && !visible() && !$('advice-other'), 'a stale explanation does not stay around');
  expect(document.activeElement === $('gc-pick'), 'an expired review leaves focus at the setting, not the top of the page');
`);
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement;
  const missing = sample();
  delete missing.gpu.data.heat;
  applyCalm(missing);
  expect(note.isConnected && !$('advice-other'), 'a missed sample clears expired choices');
  $('mm-review').focus();
  applyCalm(sample('memory_guard'));
  expect(!note.isConnected && document.activeElement === $('mm-review'), 'a replacement never moves focus to the old note');
`);
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement;
  $('advice-other').focus();
  const missing = sample();
  delete missing.gpu.data.heat;
  applyCalm(missing);
  $('mm-review').focus();
  applyCalm(sample());
  expect(note.isConnected && document.activeElement === $('mm-review'), 'a reading must not steal focus back');
`);
// A single collector can lag while new frames still carry the server's suggestion.
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement, other = $('advice-other');
  other.focus();
  for (const delay of [s => s.job.ts -= 5, s => s.machine.ts -= 5, s => s.gpu.ts -= 7,
    s => s.advice.ts -= 8, s => s.gpu.ts += 0.1, s => s.lifecycle.data.error = 'unavailable', s => delete s.box]){
    const late = sample(); delay(late);
    applyCalm(late);
    expect(note.isConnected && document.activeElement === note && note.textContent === 'Waiting for fresh readings.'
      && !visible() && $('advice-links').hidden && !other.isConnected, 'keep only a placeholder for ' + delay);
    applyCalm(late);
    const fresh = sample(); fresh.gpu.data.heat.temp_c = fresh.gpu.data.temp_c = 92;
    applyCalm(fresh);
    expect(document.activeElement === other && other.isConnected && note.textContent.includes('92')
      && !visible() && $('scrim').hidden, 'resume the same review with fresh figures after ' + delay);
  }
`);
await check(`
  for (const end of [s => s.gpu.data.clock.kept = '2200', s => s.box.data.cpu.limits_mhz = [3000, 2808],
    s => s.job.data.locked = true,
    s => s.update = {data: {install_running: true}}, s => s.advice.data = {kind: 'unknown'}]){
    applyCalm(sample());
    $('advice-open').click();
    const note = document.activeElement, late = sample();
    late.job.ts -= 5;
    applyCalm(late);
    expect(note.isConnected, 'hold a late job');
    const done = sample(); delete done.gpu.data.heat; end(done);
    applyCalm(done);
    expect(!note.isConnected && document.activeElement === $('gc-pick') && $('advice-links').hidden,
      'a definitive withdrawal ends even a pending review: ' + end);
    applyCalm(sample());
    expect(!note.isConnected && document.activeElement === $('gc-pick'), 'no review reopens after withdrawal');
  }
`);
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement, other = $('advice-other'), late = sample();
  late.machine.ts -= 5;
  other.focus(); applyCalm(late);
  $('mm-review').focus(); applyCalm(sample());
  expect(note.isConnected && document.activeElement === $('mm-review'), 'recovery leaves moved focus alone');
  const toggle = document.querySelector('[data-advice="gpu_heat"]');
  toggle.checked = false; toggle.dispatchEvent({type:'change'});
  applyCalm(sample());
  expect(!note.isConnected && !visible() && !$('advice-links').hidden, 'muting closes the note but keeps manual review');
  toggle.checked = true; toggle.dispatchEvent({type:'change'});
  $('advice-review').click();
  applyCalm(late);
  const key = 'cockpit.advice.gpu_heat';
  localStorage.setItem(key, 'off');
  window._listeners.storage.forEach(fn => fn({key}));
  applyCalm(sample());
  expect(!note.isConnected && !visible() && document.activeElement === $('gc-pick'), 'a mute in another tab cancels the wait');
`);
await check(`
  for (const [kind, field, action, params] of [
    ['gpu_heat', 'gpu', 'gpu_clock', {cap: '2200'}],
    ['gpu_heat', 'box', 'box_setting', {set: 'cpu-max 3000'}],
    ['memory_guard', 'box', 'box_setting', {set: 'memory-guard on'}],
    ['anti_freeze', 'box', 'box_setting', {set: 'memory-guard off'}],
    ['anti_freeze', 'box', 'box_setting', {set: 'anti-freeze on'}]
  ]){
    const s = sample(kind), now = s.job.ts;
    s[field].ts -= 2;
    s.job.data.recent = [{id: action, action, params, status: 'done', started: now - 2, ended: now - 1, elapsed: 1}];
    applyCalm(s);
    expect(!visible() && $('advice-links').hidden, 'ignore readings from before ' + JSON.stringify(params));
    s[field].ts = now; applyCalm(s);
    expect(visible(), 'a later sample can confirm that no limit is active');
  }
  const s = sample();
  s.box.ts -= 15;
  s.job.data.recent = [{id: 'disk', action: 'box_setting', params: {set: 'models-disk on'}, ended: s.job.ts - 1}];
  applyCalm(s); expect(visible(), 'unrelated changes do not suppress a fresh recommendation');
`);
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement, other = $('advice-other');
  other.focus();
  // The stream stays up. After a delayed read the sampler needs a new 12 s heat streak.
  for (let i = 0; i < 7; i++){
    const s = sample();
    if (i < 3) s.machine.ts -= 5;
    else Object.assign(s.gpu.data, {heat: null, heat_pending: true});
    applyCalm(s);
    await __advance(3000);
    expect(document.activeElement === note && !other.isConnected && $('advice-links').hidden, 'keep place during recheck ' + i);
  }
  applyCalm(sample());
  expect(document.activeElement === other && other.isConnected, 'freshly confirmed heat resumes the review');
  for (let i = 0; i < 11; i++){
    const s = sample(); s.job.ts -= 5; applyCalm(s);
    await __advance(3000);
  }
  applyCalm(sample());
  expect(!note.isConnected && document.activeElement === $('gc-pick'), 'repeated gaps cannot renew a wait indefinitely');
`);
await check(`
  applyCalm(sample('memory_guard'));
  $('advice-review').click();
  const note = document.activeElement, late = sample('memory_guard');
  late.job.ts -= 5; applyCalm(late);
  const enabled = sample('memory_guard');
  enabled.advice.data = {};
  enabled.box.data.memory_guard = {enabled: 'enabled', active: 'active'};
  applyCalm(enabled);
  expect(!note.isConnected && document.activeElement === $('bx-guard'), 'a guard already enabled ends a pending review');
`);
await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement, other = $('advice-other'), late = sample();
  other.focus(); setCalm(true);
  late.job.ts -= 5; applyCalm(late);
  other.click();
  expect(!other.isConnected && note.nextElementSibling === $('gc-pick'), 'a stale held frame cannot navigate');
  await __advance(1000);
  expect(note.isConnected && !other.isConnected && $('advice-links').hidden, 'Calm can hold a review without links');
  const done = sample(); done.gpu.data.clock.kept = '2200'; applyCalm(done);
  await __advance(1000);
  expect(!note.isConnected && document.activeElement === $('gc-pick'), 'a held cap also ends a pending review');
  applyCalm(sample()); setCalm(false);
  expect(!note.isConnected && !visible(), 'a later refresh never brings back a withdrawn review');
`);
await check(`
  showView('machine');
  const panel = $('advice-settings'), title = panel.querySelector('summary');
  panel.open = true;
  applyCalm(sample());
  $('advice-open').focus();
  await __advance(7100);
  expect($('advice-links').hidden && panel.open && document.activeElement === title, 'expired link stays in Machine suggestions');
  applyCalm(sample()); await __advance(1000); applyCalm(sample());
  $('advice-cpu').focus();
  expect(!$('advice-cpu').hidden && !$('advice-links').hidden && document.activeElement === $('advice-cpu'),
    'CPU link back after a fresh sample and heartbeat');
  const cpu = sample(); cpu.box.data.cpu.limits_mhz = [3000, 2808]; cpu.gpu.data.heat.cpu = false;
  applyCalm(cpu);
  expect(!$('advice-links').hidden && $('advice-cpu').hidden && document.activeElement === title,
    'CPU link retires without moving focus outside Machine suggestions');
  $('mm-review').focus(); applyCalm(sample());
  await __advance(7100);
  expect(document.activeElement === $('mm-review'), 'expired links leave an unrelated setting alone');
`);
// Receiving more frames must not extend an old GPU measurement indefinitely.
await check(`
  const snapshot = sample();
  for (let second = 0; second <= 6; second++){
    applyCalm(JSON.parse(JSON.stringify(snapshot)));
    expect(visible() && !$('advice-links').hidden, 'fresh while the source is at most 6 s old');
    await __advance(1000);
  }
  applyCalm(JSON.parse(JSON.stringify(snapshot)));
  expect(!visible() && $('advice-links').hidden, 'repeated timestamps do not keep advice alive');
  applyCalm(sample());
  expect(visible(), 'a genuine new sample restores the card');
`);

await check(`
  applyCalm(sample());
  $('advice-review').click();
  const note = document.activeElement;
  expect(note.nextElementSibling === $('gc-pick'), 'GPU review is focused');
  applyCalm(sample('memory_guard'));
  expect(!note.isConnected && !$('advice-other') && document.activeElement === $('gc-pick'),
    'focus stays at the GPU setting when the kind of advice changes');
  expect(visible() && text('advice-title').includes('1.25 GiB') && $('advice-cpu').hidden,
    'memory advice replaces the GPU card and the CPU link');
  $('advice-review').click();
  expect(document.activeElement.nextElementSibling === $('bx-guard') && !visible() && $('scrim').hidden,
    'the new review goes to the memory guard');
`);

await check(`
  applyCalm(sample()); $('advice-close').click();
  const until = Date.now() + 86400000;
  showView('machine'); $('advice-settings').open = true;
  $('advice-cpu').focus(); $('advice-cpu').click();
  expect(document.activeElement.nextElementSibling === $('bx-cpu') && text('advice-other').includes('GPU'),
    'manual review remains available while dismissed');
  await __advance(1000); applyCalm(sample());
  expect(+localStorage.getItem('cockpit.advice.gpu_heat') === until && !visible() && !!$('advice-other'),
    'manual review must not shorten a dismissal');
`);
// The quiet minute after a dismissal also applies on reload and to a second tab.
for (const reload of [false, true]){
  const pause = `localStorage.setItem('cockpit.advice.quiet', Date.now() + 60000);
    localStorage.setItem('cockpit.advice.memory_guard', Date.now() + 86400000);`;
  await check(`
    const both = () => {
      const f = sample('memory_guard');
      f.gpu.data.heat = sample().gpu.data.heat;
      return f;
    };
    if (!${reload}){
      applyCalm(both());
      expect(visible() && text('advice-title').includes('1.25 GiB'), 'memory first in second tab');
      ${pause}
      window._listeners.storage.forEach(fn => fn({key:'cockpit.advice.memory_guard'}));
    }
    for (let s = 1; s <= 60; s++){
      await __advance(1000);
      applyCalm(both());
      if (s < 60) expect(!visible(), 'a dismissal in another tab keeps the minute quiet');
    }
    expect(visible() && text('advice-line').includes('2,200'), 'a fresh second card after the quiet minute');
  `, reload ? {setup: pause} : {});
}

// A server can confirm two conditions at once. The browser only shows one.
await check(`
  const both = () => {
    const frame = sample('memory_guard');
    frame.gpu.data.heat = sample().gpu.data.heat;
    return frame;
  };
  applyCalm(both());
  expect(visible() && text('advice-title').includes('1.25 GiB'), 'memory first');
  $('advice-close').click(); applyCalm(both());
  expect(!visible(), 'a dismissal does not immediately replace the card');
  expect(+localStorage.getItem('cockpit.advice.quiet') === Date.now() + 60000, 'share only the deadline');
  for (let seconds = 1; seconds <= 61; seconds++){
    await __advance(1000);
    applyCalm(both());
    if (seconds < 60) expect(!visible(), 'a dismissal leaves the screen clear for one minute');
  }
  expect(visible() && text('advice-line').includes('2,200'), 'independent heat is still actionable');
  $('advice-review').click();
  applyCalm(both());
  expect(!visible() && document.activeElement.nextElementSibling === $('gc-pick'),
    'the pause created by Review does not move the focused explanation');
`);

await check(`
  const frame = sample('anti_freeze');
  frame.gpu.data.heat = sample().gpu.data.heat;
  applyCalm(frame);
  expect(visible() && text('advice-line').includes('2,200'), 'a disabled category cannot hide confirmed heat');
  frame.gpu.data.clock.kept = '2200'; applyCalm(frame);
  expect(!visible() && $('advice-cpu').hidden, 'the alternative checks the current cap too');
`, {setup: `localStorage.setItem('cockpit.advice.anti_freeze', 'off');`});

await check(`
  const frame = sample('memory_guard');
  frame.gpu.data.heat = sample().gpu.data.heat;
  applyCalm(frame); $('advice-review').click(); applyCalm(frame);
  expect(!visible() && document.activeElement.nextElementSibling === $('bx-guard'),
    'a memory review stays put when heat is also confirmed');
  expect($('scrim').hidden, 'no automatic confirmation');
`);

// A pending Calm frame is flushed by navigation. Keep the chosen setting
// and its explanation together, even when Review itself mutes that category.
for (const primary of [true, false]) {
  await check(`
    const both = () => {
      const state = sample('memory_guard');
      state.gpu.data.heat = sample().gpu.data.heat;
      return state;
    };
    applyCalm(both());
    const reason = $('advice-review').title;
    setCalm(true); applyCalm(both());
    expect(!!CALM.pending, 'the second frame is waiting for navigation');
    $('advice-review').click();
    const note = document.activeElement;
    expect(note.nextElementSibling === $(${primary ? "'bx-guard'" : "'gc-pick'"}), 'Calm opens the requested control');
    expect(!visible(), 'a pending frame cannot replace a review with another card');
    applyCalm(both()); setCalm(false);
    expect(document.activeElement === note && note.textContent.includes(reason) &&
      !visible(), 'the explanation still belongs to the reviewed setting');
  `, primary ? {} : {setup: `localStorage.setItem('cockpit.advice.memory_guard', 'off');`});
}

// Review keeps focus while it is on screen. It must not pin a hidden tab.
await check(`
  const both = sample('memory_guard');
  both.gpu.data.heat = sample().gpu.data.heat;
  applyCalm(both); $('advice-review').click(); applyCalm(both);
  showView('logs'); applyCalm(both);
  expect(visible() && text('advice-line').includes('2,200'), 'a hidden review cannot hide a different setting');
`);

await check(`
  const view = sample('anti_freeze'), event = Math.floor(view.box.ts - 25);
  const a = {kind: 'weight_cache', event, cached: 12 * GIB};
  view.advice.data.alternative = a;
  view.weight_hint = {data: {event, cached: a.cached}, ts: view.advice.ts};
  view.box.data.guard_last = {at: event, ended: true, available_mib: 2055};
  view.gpu.data.procs = [];
  view.lifecycle.data.engines = {'qwen38-flash.service': {state: 'stopped'}};
  Object.assign(view.machine.data.mem, {MemAvailable: 88 * GIB, MemFree: 9 * GIB, Cached: 80 * GIB});
  applyCalm(view);
  expect(visible() && text('advice-title').includes('memory stop'), 'a paused suggestion permits a live cache estimate');
  $('advice-review').click(); applyCalm(view);
  expect(document.activeElement.nextElementSibling === $('mm-review-wrap'), 'review the measured model pages');
  view.gpu.data.procs = [{pid: 123}]; applyCalm(view);
  expect(!visible() && !text('advice-reason').includes('12.0 GiB'), 'withdraw the estimate when the GPU starts');
  expect(!__fetches.some(r => r.url === '/api/weight-cache'), 'the cache still requires a deliberate preview');
`, {setup: `localStorage.setItem('cockpit.advice.anti_freeze', 'off');`});
console.log('Cockpit suggestions passed.');
// The last memory card may be 2 s older than the new, already confirmed GPU reading.
await check(`
  for (let i = 0; i < 5; i++){
    await __advance(1000);
    const frame = sample();
    frame.advice = {data: {}, ts: frame.gpu.ts - 2};
    const gpu = frame.gpu;
    gpu.data.heat = {kind: 'gpu_heat', temp_c: 91, margin_c: 4, cpu: true, gpu_at: gpu.ts};
    applyCalm(frame);
    expect(visible(), 'a later GPU frame carries independent evidence');
  }
  const done = sample();
  done.advice = {data: {}, ts: done.gpu.ts - 2};
  done.gpu.data.heat = null;
  done.gpu.data.clock.mhz = 65100;
  applyCalm(done);
  expect(!visible() && !$('advice-other'), 'an implausible reading retracts heat immediately');
`);

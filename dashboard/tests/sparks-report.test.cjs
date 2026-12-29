'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../static/js/sparks-report.js'), 'utf8');
const registry = {'unit-a.service': 'Private model A', 'unit-b.service': 'Private model B'};
function fixture({standalone = false, fallback = false} = {}){
  let now = 1800000000000;
  const sandbox = vm.createContext({Date: {now: () => now}});
  if (!fallback) sandbox.performance = {now: () => now};
  if (!standalone) sandbox.LANE_NAME = registry;
  vm.runInContext(source, sandbox);
  const api = vm.runInContext('sparkReport', sandbox);
  return {...api, read: () => JSON.parse(api.preview()), advance: ms => { now += ms; }};
}
const local = Object.freeze({id: 'desk-secret', local: true, status: 'local', version: '1.73.12',
                             lane: 'unit-a.service', requests: null, waiting: 0, job: null});
const peer = (n, extra) => ({...local, id: 'secret-peer-' + n, local: false, status: 'connected', ...extra});
const job = (state, extra) => ({id: 'secret-job', target: 'unit-b.service', state, elapsed: 0, interrupted: null, ...extra});

test('classic script, no browser objects, no sharing, clear starts a new session', () => {
  const r = fixture({standalone: true});
  const empty = r.preview();
  assert.equal(r.read().format, 'alzeo-multi-spark');
  assert.equal(r.read().version, 1);
  assert.deepEqual(r.read().current, []);
  assert.deepEqual(r.read().events, []);
  assert.equal(r.observe([local, peer(2)]), true);
  assert.deepEqual(r.read().events.map(e => [e.spark, e.at_ms, e.lane]),
                   [['Spark 1', 0, 'Lane 1'], ['Spark 2', 0, 'Lane 1']]);
  r.advance(59000);
  r.clear();
  assert.equal(r.preview(), empty);
  r.observe([peer(3, {lane: 'unit-b.service', job: job('waiting')})]);
  const [first] = r.read().current;
  assert.deepEqual([first.spark, first.sequence, first.at_ms, first.lane, first.job.attempt],
                   ['Spark 1', 1, 0, 'Lane 1', 1]);
});

test('two through nine cards retain their numbers when reordered, unlisted, replaced and restored', () => {
  for (let size = 2; size <= 9; size++){
    const r = fixture(), rows = [local, ...Array.from({length: size - 1}, (_, i) => peer(i + 2))];
    r.observe(rows);
    assert.equal(r.read().summary.connectedPeers, size - 1);
    assert.equal(r.observe([...rows].reverse()), false);
    const rest = [local, ...rows.slice(2)];
    r.observe(rest);
    assert.deepEqual(r.read().events.at(-1), {sequence: size + 1, at_ms: 0, spark: 'Spark 2', local: false, status: 'unlisted'});
    assert.equal(r.observe(rest), false);
    r.observe([...rest, peer(99)]);
    assert.equal(r.read().events.at(-1).spark, 'Spark ' + (size + 1));
    r.observe(rows);
    const {current, summary} = r.read();
    assert.equal(summary.unlisted, 1);
    assert.equal(summary.listed, size);
    assert.equal(current[1].spark, 'Spark 2');
    assert.equal(current[1].status, 'connected');
    assert.deepEqual(current.map(v => v.spark), rows.map((_, i) => 'Spark ' + (i + 1)));
  }
});

test('only observed changes advance the timeline, measured relative to the first reading', () => {
  const r = fixture({fallback: true});
  const feed = (state, elapsed, extra) => r.observe([local, peer(2, {job: job(state, {elapsed}), ...extra})]);
  feed('waiting', 0);
  const first = r.preview();
  r.advance(1200);
  assert.equal(feed('waiting', 1.2), false);
  assert.equal(r.preview(), first);
  r.advance(300);
  for (const phase of ['checking', 'stopping', 'starting', 'verifying']){
    assert.equal(feed(phase, 1.5), true);
  }
  r.advance(-10000);
  feed('ready', 2, {lane: 'unit-b.service'});
  const {events, summary} = r.read();
  assert.deepEqual(events.slice(1).map(e => e.job.state), ['waiting', 'checking', 'stopping', 'starting', 'verifying', 'ready']);
  assert.deepEqual(events.map(e => e.sequence), [1, 2, 3, 4, 5, 6, 7]);
  assert.deepEqual(events.map(e => e.at_ms), [0, 0, 1500, 1500, 1500, 1500, 1500]);
  assert.equal(events.at(-1).job.elapsed_s, 2);
  assert.equal(events.at(-1).job.target, 'Lane 2');
  assert.equal(summary.attempts, 1);
  assert.equal(summary.byOutcome.matchedReady, 1);
  assert.doesNotMatch(r.preview(), /1800000/);
});

test('unknown counts stay unknown, real zeroes survive and stale counters disappear offline', () => {
  const r = fixture();
  const feed = extra => r.observe([local, peer(2, extra)]);
  feed({requests: 0, waiting: null, job: job('waiting', {interrupted: 0})});
  const first = r.read().current[1];
  assert.deepEqual([first.requests, first.waiting, first.job.interrupted], [0, null, 0]);
  feed({requests: 7, waiting: 4, job: job('waiting', {interrupted: 1})});
  feed({status: 'offline', requests: 7, waiting: 4});
  const lost = r.read().current[1];
  assert.deepEqual([lost.lane, lost.requests, lost.waiting, lost.job], [null, null, null, null]);
  assert.equal(r.read().summary.connectedPeers, 0);
  feed({job: job('checking')});
  assert.equal(r.read().current[1].job.attempt, 1);
  assert.equal(r.read().summary.attempts, 1);
  assert.equal(r.read().summary.byOutcome.unresolved, 1);
  assert.equal(r.read().events.length, 5);
});

test('attempts are scoped to a card and a ready reading alone never confirms a switch', () => {
  const r = fixture();
  r.observe([local, peer(2, {job: job('ready')}), peer(3, {status: 'offline', lane: 'unit-b.service', job: job('ready')})]);
  assert.equal(r.read().summary.attempts, 2);
  assert.equal(r.read().summary.byOutcome.unresolved, 2);
  r.observe([local, peer(2, {lane: 'unit-b.service', job: job('ready')}), peer(3, {job: job('failed', {reason: 'start_failed'})})]);
  for (const state of ['cancelled', 'expired', 'blocked']){
    r.observe([local, peer(2, {job: job(state, {id: 'secret-' + state, reason: 'busy'})})]);
  }
  const {summary, current} = r.read();
  assert.equal(summary.attempts, 5);
  assert.deepEqual(summary.byOutcome, {matchedReady: 1, failed: 1, cancelled: 1, expired: 1, blocked: 1, unresolved: 0});
  assert.equal(current[1].job.reason, 'busy');
  assert.equal(current[1].job.attempt, 5);
});

test('no names, machine or job keys, addresses, prompts, arbitrary reasons or model text', () => {
  const r = fixture();
  const forbidden = 'secret 192.0.2.3 private prompt';
  const dirty = Object.freeze({...peer(2), id: forbidden, version: '1.2.3\n' + forbidden, lane: 'constructor',
    status: forbidden, requests: '3', waiting: NaN, model: forbidden, prompt: forbidden, key: forbidden,
    job: Object.freeze(job(forbidden, {id: forbidden, target: '__proto__', reason: forbidden, error: forbidden,
      elapsed: Infinity, interrupted: -1})), toJSON(){ throw Error('Input serialized'); }});
  r.observe([local, dirty]);
  const {current} = r.read();
  assert.deepEqual(current[1], {sequence: 2, at_ms: 0, spark: 'Spark 2', local: false, status: 'unknown',
    version: null, lane: null, requests: null, waiting: null, proxy: null,
    job: {attempt: 1, target: null, state: 'unknown', reason: null, elapsed_s: null, interrupted: null, stop: null}});
  assert.doesNotMatch(r.preview(), /secret|192\.0|private|prompt|unit-a|service|constructor|proto/i);
  for (const invalid of [-1, 1.4, '1', false, {}, null, NaN, Infinity, 1800000000]){
    r.observe([local, peer(2, {version: '192.0.2.1', requests: invalid, waiting: invalid, lane: forbidden,
      job: job('ready', {target: forbidden, interrupted: invalid})})]);
    const v = r.read().current[1];
    assert.deepEqual([v.version, v.lane, v.requests, v.waiting, v.job.target, v.job.interrupted], Array(6).fill(null));
    assert.equal(r.read().summary.byOutcome.matchedReady, 0);
  }
});

test('invalid frames cannot silently remove cards', () => {
  const r = fixture();
  r.observe([local, peer(2)]);
  const before = r.preview();
  for (const invalid of [null, {}, [], [null], [local, local], [peer(2, {local: true})],
                         [local, {id: '', local: false}], Array.from({length: 10}, (_, i) => peer(i))]){
    assert.equal(r.observe(invalid), false);
    assert.equal(r.preview(), before);
  }
});

test('a bounded history reports loss and retains the most recent unchanged cards', () => {
  const r = fixture();
  for (let i = 0; i < 540; i++) r.observe([local, peer(2, {requests: i})]);
  const {summary, current, events} = r.read();
  assert.deepEqual([summary.droppedEvents, events.length, events[0].sequence], [29, 512, 30]);
  assert.equal(summary.recordingStopped, false);
  assert.equal(current[0].sequence, 1);
  assert.equal(current[1].requests, 539);
});

test('a full alias table stops before a partial frame or a silent reassignment', () => {
  for (const [limit, row] of [[64, i => peer(i)], [64, i => peer(2, {lane: 'private-' + i})],
                              [512, i => peer(2, {job: job('waiting', {id: 'job-' + i, target: null})})]]){
    const r = fixture({standalone: true});
    for (let i = 0; i < limit; i++) r.observe([row(i)]);
    const before = r.read();
    assert.equal(before.summary.recordingStopped, false);
    assert.equal(r.observe([row(limit)]), true);
    assert.deepEqual(r.read(), {...before, summary: {...before.summary, recordingStopped: true}});
    assert.equal(r.observe([row(0)]), false);
    r.clear();
    assert.equal(r.observe([row(limit)]), true);
    assert.equal(r.read().summary.recordingStopped, false);
  }
});

test('a stale or contradictory ready report stays unresolved, even with the same target', () => {
  const r = fixture();
  const feed = (status, reason) => r.observe([local, peer(2, {status, lane: 'unit-b.service', job: job('ready', {reason})})]);
  for (const status of ['offline', 'unsupported', 'unpaired', 'unavailable', 'pending', 'denied', 'expired']){
    feed(status);
    assert.equal(r.read().current[1].job.matched, false);
  }
  for (const reason of ['not_ready', 'private error text']){
    feed('connected', reason);
    assert.equal(r.read().summary.byOutcome.unresolved, 1);
    assert.equal(r.read().current[1].job.matched, false);
    assert.doesNotMatch(r.preview(), /private error text/);
  }
  assert.equal(feed('connected'), true);
  assert.equal(r.read().summary.byOutcome.matchedReady, 1);
  feed('offline');
  assert.equal(r.read().summary.byOutcome.unresolved, 1);
  feed('connected');
  assert.equal(r.read().summary.attempts, 1);
  assert.equal(r.read().summary.byOutcome.matchedReady, 1);
});

test('hidden stale lanes and malformed jobs cannot consume the lane table', () => {
  const r = fixture({standalone: true});
  for (let i = 0; i < 80; i++){
    r.observe([peer(2, {status: 'offline', lane: 'private' + i, job: {target: 'ignored' + i}})]);
  }
  r.observe([peer(2)]);
  assert.equal(r.read().current[0].lane, 'Lane 1');
  assert.equal(r.read().events.length, 2);
  assert.equal(r.read().summary.recordingStopped, false);
});

test('replacing the host clock cannot mix relative time and a calendar timestamp', () => {
  let now = 40;
  const context = vm.createContext({performance: {now: () => now}, Date: {now: () => 1800000000000}});
  vm.runInContext(source, context);
  const api = vm.runInContext('sparkReport', context);
  api.observe([local]);
  delete context.performance;
  now = 60;
  api.observe([local, peer(2)]);
  assert.equal(JSON.parse(api.preview()).events.at(-1).at_ms, 20);
  assert.doesNotMatch(api.preview(), /1800000/);
});

test('proxy work and a partial stop remain distinct from an interruption and a successful switch', () => {
  const r = fixture();
  for (const [proxy, stop] of [[3, null], [2, 'accepted'], [2, 'done'], ['private', 'private']]){
    r.observe([local, peer(2, {proxy, requests: 2, job: job('blocked', {reason:'side_busy', stop})})]);
  }
  const events = r.read().events.slice(1);
  assert.deepEqual(events.map(e => [e.proxy, e.job.stop]), [[3, null], [2, 'accepted'], [2, 'done'], [null,null]]);
  assert.ok(events.every(e => !e.job.matched && e.job.interrupted === null && e.job.reason === 'side_busy'));
  assert.doesNotMatch(r.preview(), /private/);
});

test('a late first reading sets the baseline once for each Spark, even across a gap', () => {
  for (const state of ['ready', 'failed', 'blocked', 'expired', 'cancelled']){
    const r = fixture();
    const card = (n, data) => ({id: 'peer-' + n, local: false, status: 'connected', data});
    const old = peer(2, {lane:'unit-b.service', job:job(state)});
    const busy = peer(3, {job:job('starting')});
    r.observeCards([card(2), card(3, busy)]);
    const before = r.read();
    assert.equal(before.current[0].status, 'unknown');
    assert.equal(before.summary.connectedPeers, 1);
    assert.equal(before.summary.attempts, 1);
    r.observeCards([card(2, old), card(3, old)]);
    const after = r.read();
    assert.equal(after.summary.connectedPeers, 2);
    assert.equal(after.current[0].job, null);
    assert.equal(after.current[1].job.state, state);
    assert.equal(after.summary.attempts, 1);
    r.observeCards([card(3, old)]);
    r.observeCards([card(2, old), card(3, old)]);
    assert.equal(r.read().summary.attempts, 1);
    r.observeCards([card(2, {...old, job:job('failed', {id:'new-job'})}), card(3, old)]);
    assert.equal(r.read().summary.attempts, 2);
    assert.equal(r.read().current[0].job.state, 'failed');
    r.clear();
    r.observeCards([card(2, old), card(3, old)]);
    assert.equal(r.read().summary.attempts, 0);
    assert.doesNotMatch(r.preview(), /peer-|secret|job-|previous|sampled|service/);
  }
});

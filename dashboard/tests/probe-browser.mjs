// Test this model in Now. The same disposable server and Chrome as touch-check.
// Inject model snapshots and keep every write inside the tab.
function probeFixture() {
  const pass = window.fetch.bind(window);
  const mock = window.__probe = { writes: [], action: null, outcome: 'ok', finished: null };
  Object.defineProperty(navigator, 'clipboard', { value: { writeText: async text => { mock.copied = text; } } });
  window.EventSource = class { close() {} };
  window.fetch = async (url, opts = {}) => {
    const method = opts.method || 'GET', path = new URL(String(url), location.href).pathname;
    if (path === '/api/state') return new Promise(() => {});
    if (method !== 'GET') {
      mock.writes.push(path);
      if (path === '/api/csrf') return Response.json({ token: 'fixture' });
      if (path === '/api/action') {
        mock.action = JSON.parse(opts.body);
        const now = Date.now() / 1000, ok = mock.outcome === 'ok';
        mock.finished = { id: ok ? 'probe-1' : 'probe-2', action: 'smoke', status: ok ? 'done' : 'failed', dry_run: false,
          params: mock.action.params, started: now - 2, ended: now, elapsed: 2, rc: ok ? 0 : 1,
          result: { ok, reply: ok ? 'COCKPIT-SMOKE-OK' : 'hello' } };
        return Response.json({ job: mock.finished.id, dry_run: false }, { status: 202 });
      }
      return Response.json({}, { status: 404 });
    }
    if (path.startsWith('/api/jobs/')) return Response.json({ lines: [] });
    return pass(url, opts);
  };
  window.__shown = id => {
    const e = document.getElementById(id);
    return !e.hidden && e.checkVisibility({ visibilityProperty: true }) && e.getClientRects().length > 0;
  };
  let timer;
  // null stops the fixture. An empty object represents an idle Spark.
  window.__serve = o => {
    clearInterval(timer);
    if (!o) return;
    const { state = null, name = 'qwen3.8-27b', target = 'stock', unit = 'qwen38-sglang.service' } = o;
    const frame = () => {
      const ts = Date.now() / 1000, done = mock.finished;
      const data = {
        lifecycle: { engines: state ? { [unit]: { state, target: 'stock', elapsed: 600 } } : {}, blocked: {}, events: [] },
        engine_info: state ? { served_target: target, info: { served_model_name: name } } : {},
        api: { bind: '127.0.0.1', port: 30001, client_keys: false, key_file: '/fixture/unused' },
        job: { current: null, recent: done ? [done] : [], locked: false },
      };
      if (o.failed) data[o.failed] = { error: 'collector unavailable' };
      applyCalm(Object.fromEntries(Object.entries(data).map(([k, d]) => [k, { data: d, ts }])));
      if (warned.after) throw new Error('rendering the snapshot: ' + warned.after);
    };
    frame();
    timer = setInterval(frame, 1000);
  };
}

export async function checkProbe({ BASE, DESKTOP, ok, events, cdp, evalJs, waitFor, device, aimStill, tapXY, clickXY, key_ }) {
  const start = events.length;
  const PHONE = { name: '360x740 phone', w: 360, h: 740, dpr: 3 };
  const check = async (name, cond) => {
    const pass = await waitFor(cond, 2500);
    ok('test this model: ' + name, pass, pass ? '' : JSON.stringify(await evalJs(`({
      focus: document.activeElement?.id, hidden: $('api-probe').hidden, shown: __shown('api-probe'),
      off: $('api-probe').getAttribute('aria-disabled'), sheet: !$('scrim').hidden,
      writes: __probe.writes, errors: warned })`)));
  };
  const hit = async (sel, touch) => {
    const p = await aimStill(sel);
    ok(`test this model: a ${touch ? 'tap' : 'click'} reaches ${sel}`, p?.self, JSON.stringify(p));
    if (p?.self) await (touch ? tapXY : clickXY)(p.x, p.y);
  };
  const serve = o => evalJs(`(__serve(${JSON.stringify(o)}), 1)`);
  const quiet = `$('scrim').hidden && !__probe.writes.length`;
  const off = why => `__shown('api-probe') && $('api-probe').getAttribute('aria-disabled') === 'true'
    && __shown('api-probe-note') && $('api-probe-note').textContent === $('api-probe').title
    && $('api-probe').title.includes('${why}')`;

  // Keep the help link under a user's finger even when a test becomes available.
  const steady = async width => {
    const result = await evalJs(`(() => {
      const row = () => {
        const panel = $('now-api').getBoundingClientRect(), link = $('api-copy').firstElementChild.getBoundingClientRect();
        const button = $('api-probe').getBoundingClientRect();
        return [panel.height, link.left - panel.left, link.top - panel.top, button.top - panel.top];
      };
      __serve({}); const idle = row();
      __serve({state:'ready'}); const active = row();
      __serve({state:'degraded'}); const degraded = row();
      __serve({}); const back = row();
      return {idle, active, degraded, back};
    })()`);
    const hold = (a,b) => a.every((v,i) => Math.abs(v-b[i]) <= .5);
    ok('test this model: the panel, guide link and test stay in place at ' + width,
      hold(result.idle.slice(0,3),result.active) && hold(result.active,result.degraded)
      && hold(result.idle.slice(0,3),result.back), JSON.stringify(result));
  };

  const added = await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `(${probeFixture})()` });
  try {
    await device(DESKTOP, false);
    await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await cdp('Page.navigate', { url: BASE + '/?probe=1#now' });
    ok('test this model: the page loads', await waitFor(`location.search === '?probe=1'
      && document.readyState === 'complete' && typeof __serve === 'function' && activeView === 'now'`, 15000));

    await steady(DESKTOP.w);
    await serve({});
    await check('nothing serves: no button, no note', `$('api-probe').hidden && !__shown('api-probe-note')`);
    await serve({ state: 'degraded' });
    await check('a degraded lane shows the button off with its reason', off('ready'));
    await hit('#api-probe', false);
    await check('a click on the button turned off opens nothing', quiet);
    await serve({ state: 'ready', target: 'previous' });
    await check('a stale variant keeps it off', off('match'));

    await serve({ state: 'ready' });
    await check('a ready lane offers the test', `__shown('api-probe')
      && $('api-probe').getAttribute('aria-disabled') === 'false' && !$('api-probe').title`);
    await hit('#api-facts [aria-label="Copy the model name"]', false);
    await check('copy just the current name', "__probe.copied === 'qwen3.8-27b' && !__probe.writes.length");
    await serve({ state: 'ready', failed: 'engine_info' });
    await check('a failed sample withdraws the previous model', off('reading')
      + " && !$('api-facts').textContent.includes('qwen3.8-27b') && !__probe.writes.length");
    await check('a lost copy button returns focus to its heading', "document.activeElement === $('api-heading')");
    await serve({ state: 'ready' });
    await check('a good read restores the test', `$('api-probe').getAttribute('aria-disabled') === 'false'`);
    await evalJs("$('api-probe').focus()");
    await key_('Enter');
    await check('Enter opens the review without sending', `!$('scrim').hidden && SHEET?.name === 'smoke'
      && $('sheet').contains(document.activeElement) && $('sh-title').textContent.includes('qwen3.8-27b')
      && $('sh-go').textContent.includes('Send test') && !__probe.writes.length`);
    await key_('Escape');
    await check('Escape sends nothing and gives focus back', `${quiet} && document.activeElement === $('api-probe')`);

    await key_('Enter');
    await evalJs("$('sh-go').focus()");
    await serve({ state: 'stopped' });
    await check('a stopped model turns Send off and moves focus to Cancel', `$('sh-go').disabled
      && document.activeElement === $('sh-cancel') && $('sh-status').classList.contains('err') && $('api-probe').hidden`);
    await key_('Escape');
    await check('without the button, focus returns to the heading', `${quiet} && document.activeElement === $('api-heading')`);

    await serve({ state: 'ready' });
    await evalJs("$('api-probe').focus()");
    await key_('Enter');
    await evalJs("$('sh-cancel').focus()");
    await key_('Tab');
    await check('Tab reaches Send', `document.activeElement === $('sh-go') && !$('sh-go').disabled`);
    await key_('Enter');
    await check('Send posts one pinned action, locally', `$('scrim').hidden
      && __probe.writes.filter(p => p === '/api/action').length === 1 && __probe.action.name === 'smoke'
      && JSON.stringify(__probe.action.params) === '{"expect_model":"qwen3.8-27b","expect_target":"stock"}'`);
    await check('success reads in the dock and under the button', `
      $('dock-last').textContent === 'Test passed · qwen3.8-27b · COCKPIT-SMOKE-OK'
      && $('api-probe-note').textContent.startsWith('Last test at ')
      && $('api-probe-note').textContent.endsWith(' · Test passed · qwen3.8-27b · COCKPIT-SMOKE-OK')`);

    await device(PHONE, true);
    await steady(PHONE.w);
    await serve({ state: 'ready' });
    await evalJs("(__probe.outcome = 'mismatch', $('api-probe').scrollIntoView({block:'center'}), 1)");
    await check('360 px: no sideways scroll, a 44 px target, nothing overlaps', `(() => {
      const d = document.documentElement, b = $('api-probe').getBoundingClientRect(), n = $('api-probe-note');
      return d.scrollWidth <= d.clientWidth + 1 && b.left >= 0 && b.right <= innerWidth && b.height >= 44
        && n.scrollWidth <= n.clientWidth + 1 && $('api-actions').scrollWidth <= $('api-actions').clientWidth + 1
        && [...$('api-copy').querySelectorAll('button, a')].every(c => { const r = c.getBoundingClientRect();
          return r.right <= b.left || r.left >= b.right || r.bottom <= b.top || r.top >= b.bottom; });
    })()`);
    await hit('#api-probe', true);
    await check('360 px: the review fits', `!$('scrim').hidden && $('sheet').scrollWidth <= $('sheet').clientWidth + 1
      && $('sh-go').getBoundingClientRect().right <= innerWidth`);
    await hit('#sh-go', true);
    await check('a wrong reply reads as a failure', `$('scrim').hidden
      && $('dock-last').textContent === 'Expected COCKPIT-SMOKE-OK · Received hello'
      && $('api-probe-note').textContent.endsWith(' · Expected COCKPIT-SMOKE-OK · Received hello')
      && $('api-probe-note').scrollWidth <= $('api-probe-note').clientWidth + 1`);
    // A long last result must remain reachable without pushing the guide out of the panel.
    await check('360 px: long feedback is readable with the keyboard at twice the text size', `(() => {
      __serve(null);
      const note = $('api-probe-note'), link = $('api-copy').firstElementChild;
      const style = note.style.fontSize, text = note.textContent, y = link.getBoundingClientRect().top;
      try {
        note.style.fontSize = parseFloat(getComputedStyle(note).fontSize) * 2 + 'px';
        note.textContent = text + 'x'.repeat(160);
        note.focus({preventScroll:true});
        note.scrollTop = note.scrollHeight;
        return document.activeElement === note && note.scrollTop > 0
          && note.scrollWidth <= note.clientWidth + 1
          && Math.abs(y - link.getBoundingClientRect().top) <= .5;
      } finally {
        note.textContent = text;
        note.style.fontSize = style;
      }
    })()`);
  } finally {
    await evalJs('(__serve(null), 1)').catch(() => {});
    const id = added?.result?.identifier;
    if (id) await cdp('Page.removeScriptToEvaluateOnNewDocument', { identifier: id });
    await cdp('Emulation.setEmulatedMedia', { features: [] });
    await device(DESKTOP, false);
  }

  const reqs = events.slice(start).filter(e => e.method === 'Network.requestWillBeSent').map(e => e.params.request);
  const writes = reqs.filter(r => !['GET', 'HEAD'].includes(r.method)).map(r => r.method + ' ' + new URL(r.url).pathname);
  ok('test this model: no write left the tab', writes.length === 0, writes.join(' | '));
  ok('test this model: no action or state request on the wire',
    !reqs.some(r => ['/api/action', '/api/state'].includes(new URL(r.url).pathname)));
}

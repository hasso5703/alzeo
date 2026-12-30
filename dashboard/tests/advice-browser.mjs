// Machine suggestions in Chromium. Run with node dashboard/tests/touch-check.mjs --advice-only
// or as part of the full touch check. Both tabs use that bench's disposable profile and
// dry-run server. As in stability-check, keep the page's stream out of the way. A fresh
// frame each second keeps the normal expiry logic running during real gestures.
function fixture() {
  const request = window.fetch.bind(window);
  window.fetch = (url, opts) => String(url) === '/api/state' ? new Promise(() => {}) : request(url, opts);
  window.EventSource = class { close() {} };
  window.__shown = id => {
    const e = document.getElementById(id);
    // Chrome can keep a layout box inside a folded <details>.
    return !e.hidden && e.checkVisibility({visibilityProperty: true}) && e.getClientRects().length > 0;
  };

  let timer;
  window.__reading = (kind, notices = true, jobDelay = 0, cpu = true, withHeat = false) => {
    const data = {
      gpu: { temp_c: 91, margin_c: 4, max_mhz: 3003, limits: [], power_w: 65, use_pct: 97, procs: [{ pid: 123 }],
        clock: { nvidia_smi: true, set: null, kept: 'none', mhz: 2511 } },
      box: { helper: true, cpu: { chosen: 'none', limits_mhz: [3900, 2808], cores_mhz: [3900, 2808], policies_match: true },
        memory_guard: { enabled: 'disabled', active: 'inactive' }, anti_freeze: { chosen: false, ms: 0 }, lru_gen: true },
      lifecycle: { engines: {}, blocked: {}, events: [] },
      machine: { mem: { MemTotal: 120 * GIB, MemAvailable: 18 * GIB } },
      job: { current: null, recent: [], locked: false },
      update: { installed: 'v1.0.0', latest: 'v1.2.0', behind: notices, stale_code: notices ? ['static/js/base.js'] : [] },
      advice: kind && kind !== 'gpu_heat' ? { kind, available_gib: 1.25 } : {},
    };
    if (kind === 'repair_guard' || kind === 'anti_freeze')
      data.box.memory_guard = { enabled: 'enabled', active: kind === 'repair_guard' ? 'failed' : 'active' };
    if (kind === 'anti_freeze') data.box.guard_repeat = true;
    if (kind === 'weight_cache') {
      const event = Math.floor(Date.now() / 1000) - 25;
      data.weight_hint = { event, cached: 12 * GIB };
      data.advice = { kind, ...data.weight_hint };
      data.box.guard_last = { at: event, ended: true, available_mib: 2055 };
      data.gpu.procs = [];
      data.lifecycle.engines = { 'qwen38-flash.service': { state: 'stopped' } };
      Object.assign(data.machine.mem, { MemAvailable: 88 * GIB, MemFree: 9 * GIB, Cached: 80 * GIB });
    }
    const frame = () => {
      const ts = Date.now() / 1000;
      if (kind === 'gpu_heat' || withHeat) data.gpu = { ...data.gpu, heat: { kind: 'gpu_heat', temp_c: 91, margin_c: 4, cpu, gpu_at: ts } };
      if (kind === 'weight_cache' && __cache.finished) data.job = { ...data.job, recent: [__cache.finished],
        current: { id: 'later', action: 'smoke', status: 'running', params: {}, started: ts, elapsed: 0 }, locked: true };
      const state = Object.fromEntries(Object.entries(data).map(([k, data]) => [k, { data, ts }]));
      state.job.ts -= jobDelay;
      applyCalm(state);
      if (warned.after) throw new Error('rendering the snapshot: ' + warned.after);
    };
    clearInterval(timer);
    frame();
    timer = setInterval(frame, 1000);
  };
}

// Only the two cache pages get this transport. Nothing falls through to the server.
function cacheFixture() {
  localStorage.removeItem('cockpit.advice.weight_cache');
  const mock = window.__cache = { reads: 0, writes: [], seconds: 30 };
  window.fetch = async (url, { method = 'GET', body } = {}) => {
    if (method !== 'GET') mock.writes.push(url);
    if (url === '/api/state') return new Promise(() => {});
    if (url === '/api/weight-cache' && method === 'GET')
      return Response.json({ state: 'ready', repo: 'demo/Test', files: 3, cached: 12 * GIB,
        preview: String(++mock.reads).repeat(24), seconds: mock.seconds });
    if (url === '/api/csrf' && method === 'POST') return Response.json({ token: 'fixture' });
    if (url === '/api/action' && method === 'POST') {
      mock.action = JSON.parse(body);
      if (mock.refuse) return Response.json({ message: 'The cache review changed or expired. Check again in Machine.' }, { status: 409 });
      // Another job is already running when the first release reaches this tab.
      const now = Date.now() / 1000;
      mock.finished = { id: 'fixture', action: 'release_weights', status: 'done', started: now, ended: now, elapsed: 0,
        result: { state: 'checked', before: 12 * GIB, after: GIB / 2 } };
      return Response.json({ job: 'fixture' }, { status: 202 });
    }
    if (url === '/api/jobs/fixture') return Response.json({ lines: [] });
    return Response.json({}, { status: 404 });
  };
}

function layout(notices) {
  const doc = document.documentElement, view = $('view-now');
  const box = id => $(id).getBoundingClientRect();
  const top = () => view.getBoundingClientRect().top + scrollY;
  const summary = () => [$('notice-say').textContent, $('notice-n').textContent, $('banners').textContent,
    $('notice').getAttribute('aria-label'), localStorage.getItem('cockpit.notices.v1')];
  window.scrollTo(0, 0);
  __reading(null, notices);
  const before = { top: top(), width: doc.scrollWidth, text: summary(), hidden: $('advice').hidden };
  __reading('gpu_heat', notices);
  const buttons = ['advice-review', 'advice-later', 'advice-close'];
  if (notices) buttons.unshift('notice');
  const targets = buttons.map(id => {
    const r = box(id), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return { id, left: r.left, right: r.right, width: r.width, height: r.height, top: r.top, bottom: r.bottom,
      self: __shown(id) && !$(id).disabled && $(id).contains(hit) };
  });
  const label = __shown('advice-brief') ? $('advice-short') : $('advice-title');
  return {
    targets, vw: doc.clientWidth, vh: doc.clientHeight, head: box('spine').bottom, dpr: devicePixelRatio,
    shift: top() - before.top, wider: doc.scrollWidth - before.width,
    appeared: before.hidden && __shown('advice') && document.querySelectorAll('#advice').length === 1,
    label: label.innerText, cut: label.scrollWidth - label.clientWidth,
    count: $('banners').querySelectorAll('.banner').length, said: $('notice-say').textContent,
    same: JSON.stringify(before.text) === JSON.stringify(summary()),
  };
}

function zoomed() {
  const close = $('advice-close');
  close.scrollIntoView({ block: 'center', inline: 'center' });
  const r = close.getBoundingClientRect(), v = visualViewport;
  return Math.abs(v.scale - 2) < 0.05 && v.width <= 161 && __shown('advice')
    && r.left >= v.offsetLeft - 1 && r.right <= v.offsetLeft + v.width + 1
    && r.top >= v.offsetTop - 1 && r.bottom <= v.offsetTop + v.height + 1;
}

export async function checkAdvice({ BASE, DESKTOP, ok, events, send, cdp, evalJs, waitFor, device, aimStill, tapXY, clickXY, key_ }) {
  const start = events.length;
  const install = async tab => {
    await tab('Page.addScriptToEvaluateOnNewDocument', { source: `(${fixture})()` });
    await tab('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  };
  const load = async (tab, tag) => {
    await tab('Page.navigate', { url: BASE + '/?advice=' + tag + '#now' });
    const ready = await waitFor(`location.search === '?advice=${tag}' && document.readyState === 'complete'
      && typeof __reading === 'function' && activeView === 'now' && document.body.dataset.view === 'now'`, 15000, tab);
    if (!ready) throw new Error(`suggestions: ${tag} did not load`);
    await evalJs("__reading('gpu_heat')", tab);
  };
  const check = async (name, condition, tab = cdp) => {
    const pass = await waitFor(condition, 2500, tab);
    ok('suggestions: ' + name, pass, pass ? '' : JSON.stringify(await evalJs(`({
      view: activeView, focus: document.activeElement.id, hidden: $('advice').hidden, visible: __shown('advice'),
      text: $('advice-title').textContent, notices: $('notices').className, errors: warned })`, tab)));
  };
  const hit = async (selector, touch = false) => {
    const point = await aimStill(selector);
    ok(`suggestions: a ${touch ? 'tap' : 'click'} reaches ${selector}`, point?.self, JSON.stringify(point));
    if (point?.self) await (touch ? tapXY : clickXY)(point.x, point.y);
  };
  const tap = selector => hit(selector, true);
  const review = async (id, current, words) => {
    await check(`review focuses the explanation at ${id} and leaves the setting alone`, `(() => {
      const note = document.activeElement, r = note.getBoundingClientRect();
      const selected = $('${id}').querySelectorAll('[aria-checked=true]');
      return activeView === 'machine' && location.hash === '#machine' && $('scrim').hidden && $('advice').hidden
        && note.matches('.advice-note') && note.nextElementSibling === $('${id}') && note.firstElementChild.textContent === $('advice-reason').textContent
        && r.left >= 0 && r.right <= innerWidth + 1 && note.scrollWidth <= note.clientWidth + 1
        && note.textContent.includes('${words}') && r.top >= $('spine').getBoundingClientRect().bottom && r.bottom <= innerHeight + 1
        && (${!current} || selected.length === 1 && selected[0].matches('${current}'));
    })()`);
  };

  await device(DESKTOP, false);
  await install(cdp);
  await load(cdp, 'first');
  await evalJs('document.fonts.ready.then(() => 1)');
  // Halving a desktop's CSS viewport and doubling its pixel ratio gives the reflow at
  // 200% zoom. Pinch zoom changes the visual viewport alone and is exercised separately.
  const zoom = { name: '1280x960 at 200%', w: 640, h: 480, dpr: 2 };
  const phone = { name: '320x568 phone', w: 320, h: 568, dpr: 2 };
  for (const d of [DESKTOP, zoom, phone]) {
    const touch = d === phone, min = touch ? 44 : 38;
    await device(d, touch);
    for (const notices of [false, true]) {
      const m = await evalJs(`(${layout})(${notices})`);
      const name = `suggestions / ${d.name} / ${notices ? 'two notices' : 'quiet'}`;
      ok(`${name}: one readable card, no extra width or shift`, m.appeared && m.vw === d.w && m.vh === d.h && m.dpr === d.dpr
        && m.wider <= 1 && Math.abs(m.shift) <= 0.5 && /GPU/.test(m.label) && m.cut <= 1, JSON.stringify({ ...m, targets: undefined }));
      ok(`${name}: the buttons fit and receive the input`, m.targets.every((t, i) => t.self && t.width >= min && t.height >= min
        && t.top >= m.head && t.bottom <= d.h && t.right <= d.w && t.left >= (i ? m.targets[i - 1].right : 0)), JSON.stringify(m.targets));
      ok(`${name}: the notice count, announcement and history stay theirs`, m.same && m.count === (notices ? 2 : 0)
        && (notices ? m.said.includes('v1.2.0') && m.said.includes('older code') : !m.said), m.said);
    }
  }

  await evalJs("showView('sparks')");
  await check('a suggestion on Multi-Spark leaves pairing and control alone',
    `activeView === 'sparks' && __shown('ms-pair') && __shown('advice') && $('scrim').hidden`);
  await evalJs("showView('now')");
  await check('return to Now keeps the same suggestion', `activeView === 'now' && __shown('advice')`);

  await cdp('Emulation.setPageScaleFactor', { pageScaleFactor: 2 });
  await check('at 2x pinch zoom the close button can be brought fully into view', `(${zoomed})()`);
  await cdp('Emulation.setPageScaleFactor', { pageScaleFactor: 1 });
  await check('back to the full phone viewport', 'Math.abs(visualViewport.scale - 1) < 0.05');
  await tap('#notice');
  await check('the notices open without competing with the card',
    `__shown('banners') && $('notice').getAttribute('aria-expanded') === 'true' && !__shown('advice') && !$('advice').hidden`);
  await key_('Escape');
  await check('Escape closes the notices and returns focus', `!__shown('banners') && document.activeElement === $('notice') && __shown('advice')`);
  await tap('#menubtn');
  await check('the open drawer takes priority', `document.body.classList.contains('railopen') && !__shown('advice')`);
  await tap('.rail .nav[data-view="machine"]');
  await check('the same card at the top of Machine', `activeView === 'machine' && !document.body.classList.contains('railopen')
    && __shown('advice') && $('advice-title').textContent.includes('GPU')`);

  // A real storage event, including while the other tab already has the card.
  const { result: { targetId } } = await send('Target.createTarget', { url: 'about:blank', background: true });
  try {
    const { result: { sessionId } } = await send('Target.attachToTarget', { targetId, flatten: true });
    const other = (m, p = {}) => send(m, p, sessionId);
    await other('Page.enable'); await other('Runtime.enable'); await other('Network.enable');
    await install(other);
    await load(other, 'second');
    await cdp('Page.bringToFront');
    const on = `document.querySelector('[data-advice="gpu_heat"]').checked`;
    await check('heat is shown in the second tab before muting', `__shown('advice') && ${on}`, other);
    await tap('#advice-settings summary');
    await check('the heat preference can be changed', `$('advice-settings').open && ${on}`);
    // Removing a manual review link keeps the next Tab inside these settings.
    const summaryFocused = "document.activeElement === $('advice-settings').querySelector('summary')";
    await evalJs("$('advice-settings').querySelector('summary').focus()");
    await key_('Tab');
    await check('Tab reaches the manual GPU link', "document.activeElement === $('advice-open')");
    await key_('Tab');
    await check('Tab reaches the manual CPU link', "document.activeElement === $('advice-cpu')");
    await evalJs("__reading('gpu_heat', true, 0, false)");
    await check('the CPU link retires and focus stays in suggestions',
      `${summaryFocused} && __shown('advice-open') && !__shown('advice-cpu')`);
    await key_('Tab');
    await check('the remaining GPU link is next', "document.activeElement === $('advice-open')");
    await evalJs("__reading(null)");
    await check('retiring all links returns to the same summary',
      `${summaryFocused} && !__shown('advice-links') && $('advice-settings').open`);
    await evalJs("__reading('gpu_heat')");
    await check('a fresh suggestion leaves the summary focused',
      `${summaryFocused} && __shown('advice-cpu') && __shown('advice') && ${on}`);
    await tap('#advice-close');
    await check('dismissal reaches the other tab without muting', `${on} && $('advice').hidden`, other);
    await tap('[data-advice="gpu_heat"]');
    await check('muting hides the card but keeps review available',
      `!${on} && localStorage.getItem('cockpit.advice.gpu_heat') === 'off' && $('advice').hidden && __shown('advice-open')`);
    const muted = `!${on} && $('advice').hidden && !$('advice-links').hidden && $('advice-title').textContent.includes('GPU')`;
    await check('muting reaches the other tab', muted, other);
    await load(other, 'reloaded');
    await check('muting survives a new document', muted, other);
    await evalJs("__reading('anti_freeze')", other);
    await check('another category still reaches the muted tab', `__shown('advice') && !${on}
      && $('advice-line').textContent.includes('anti-freeze')`, other);
    await evalJs("__reading('gpu_heat')", other);
    await check('the muted category stays quiet on its return', muted, other);
    await evalJs(`document.querySelector('[data-advice="gpu_heat"]').focus()`);
    await key_('Space');
    await check('the card returns while the checkbox still has focus', `${on} && __shown('advice')
      && document.activeElement.matches('[data-advice="gpu_heat"]')`);
    await check('the other tab shows the card again', `${on} && __shown('advice')`, other);
    await tap('#advice-settings summary');
    await check('the settings are folded for the review', `!$('advice-settings').open && !__shown('advice-cpu')`);

    // No earlier quiet minute is allowed to mask a missing cross-tab update.
    await evalJs("localStorage.removeItem('cockpit.advice.quiet')");
    await evalJs("__reading('memory_guard', true, 0, true, true)", other);
    await check('the other tab shows the memory suggestion before snooze', "__shown('advice') && $('advice-line').textContent.includes('memory guard')", other);
    await evalJs("(__reading('memory_guard'), $('stage').focus(), window.scrollTo(0, 0))");
    const later = await evalJs('Date.now()');
    await tap('#advice-later');
    await check('a tap postpones the memory suggestion one hour', `(() => {
      const end = +localStorage.getItem('cockpit.advice.memory_guard');
      return $('advice').hidden && end >= ${later} + 3600000 && end <= Date.now() + 3600000;
    })()`);
    await check('snooze reaches the other tab', "$('advice').hidden && !$('advice-links').hidden", other);
    const stillQuiet = `$('advice').hidden && !$('advice-links').hidden
      && $('advice-line').textContent.includes('memory guard')
      && +localStorage.getItem('cockpit.advice.quiet') > Date.now()`;
    await evalJs("__reading('memory_guard', true, 0, true, true)", other);
    await check('a second tab does not pop up a replacement during the quiet minute', stillQuiet, other);
    await load(other, 'reloaded');
    await evalJs("__reading('memory_guard', true, 0, true, true)", other);
    await check('the quiet minute survives a page reload', stillQuiet, other);
  } finally {
    await send('Target.closeTarget', { targetId });
  }

  await evalJs("(__reading('anti_freeze'), showView('now'))");
  await tap('#advice-review');
  await review('bx-freeze', '[data-set="anti-freeze off"]', 'Unsaved work');

  await device(DESKTOP, false);
  await hit('.rail .nav[data-view="image"]');
  await hit('#img-prompt');
  // The image view can start with an example. Check the real edit and caret.
  const [prior, from, to] = await evalJs(`(() => {
    const field = $('img-prompt');
    return [field.value, field.selectionStart, field.selectionEnd];
  })()`);
  const typed = 'a draft';
  const draft = prior.slice(0, from) + typed + prior.slice(to);
  const caret = from + typed.length;
  await cdp('Input.insertText', { text: typed });
  await evalJs("__reading('repair_guard')");
  await check('the suggestion leaves typing alone', `activeView === 'image' && document.activeElement === $('img-prompt')
    && $('img-prompt').value === ${JSON.stringify(draft)}
    && $('img-prompt').selectionStart === ${caret} && $('img-prompt').selectionEnd === ${caret}
    && !$('advice').hidden && !__shown('advice')`);
  await hit('.rail .nav[data-view="now"]');
  await check('a change of view reveals the same card', `activeView === 'now' && __shown('advice') && $('advice-title').textContent.includes('failed')`);
  // A real Space press spans a reading change. Its release must not pause the new card.
  // A prior snooze can still have a quiet minute. Neither gesture may extend it.
  const quietBefore = await evalJs("localStorage.getItem('cockpit.advice.quiet')");
  await evalJs("$('advice-close').focus()");
  await check('the first suggestion takes focus', "document.activeElement === $('advice-close')");
  const space = {key:' ', code:'Space', windowsVirtualKeyCode:32};
  await cdp('Input.dispatchKeyEvent', {type:'keyDown', ...space});
  await evalJs("__reading('gpu_heat')");
  await check('a category change takes focus off Dismiss', `document.activeElement === $('stage')
    && __shown('advice') && $('advice-close').getAttribute('aria-label') === 'Dismiss the GPU heat suggestion for 24 hours'`);
  await cdp('Input.dispatchKeyEvent', {type:'keyUp', ...space});
  await check('Space does not dismiss a new category', `__shown('advice')
    && !(Number(localStorage.getItem('cockpit.advice.gpu_heat')) > Date.now())
    && localStorage.getItem('cockpit.advice.quiet') === ${JSON.stringify(quietBefore)}`);
  await evalJs("window.scrollTo(0,0)");
  const press = await evalJs(`(() => {
    window.__dismissClicks = 0;
    $('advice-close').addEventListener('click', e => {
      if (e.detail === 1 && e.isTrusted) window.__dismissClicks++;
    }, {capture:true, once:true});
    const {x, y, width, height} = $('advice-close').getBoundingClientRect();
    return {x:x+width/2, y:y+height/2};
  })()`);
  await cdp('Input.dispatchMouseEvent', {type:'mousePressed', ...press, button:'left', buttons:1, clickCount:1});
  await check('mouse starts on Dismiss', "document.activeElement === $('advice-close')");
  await evalJs("__reading('repair_guard')");
  await check('the same Dismiss button is still under the pointer',
    `document.elementFromPoint(${press.x}, ${press.y})?.closest('#advice-close') === $('advice-close')`);
  await cdp('Input.dispatchMouseEvent', {type:'mouseReleased', ...press, button:'left', buttons:0, clickCount:1});
  await check('the changed button receives the click', 'window.__dismissClicks === 1');
  await check('releasing over a changed reason does not dismiss it', `__shown('advice')
    && $('advice-close').getAttribute('aria-label') === 'Dismiss the memory guard failure suggestion for 24 hours'
    && !(Number(localStorage.getItem('cockpit.advice.repair_guard')) > Date.now())
    && localStorage.getItem('cockpit.advice.quiet') === ${JSON.stringify(quietBefore)}`);
  await evalJs("toast('A message to close', 'err')");
  await check('an error takes priority', `__shown('toasts') && $('toasts').querySelector('.toast-x') && !__shown('advice')`);
  await hit('#toasts .toast-x');
  await check('closing the message gives the card back', `!$('toasts').childElementCount && __shown('advice')`);

  await hit('#notice');
  await check('the mouse can still open the notices', `__shown('banners') && !__shown('advice')`);
  await key_('Escape');
  for (const id of ['advice-review', 'advice-later', 'advice-close']) {
    await key_('Tab');
    if (id === 'advice-later') await evalJs("toast('Another message', 'err')");
    await check(`Tab reaches ${id}`, `__shown('${id}') && document.activeElement === $('${id}') && document.activeElement.matches(':focus-visible')`);
  }
  await evalJs("$('toasts').querySelector('.toast-x').click()");
  const closed = await evalJs('Date.now()');
  await key_('Space');
  await check('Space dismisses for one day and gives focus back to the stage', `(() => {
    const end = +localStorage.getItem('cockpit.advice.repair_guard');
    return $('advice').hidden && document.activeElement === $('stage') && end >= ${closed} + 86400000 && end <= Date.now() + 86400000;
  })()`);
  await evalJs("__reading('repair_guard')");
  await check('a fresh frame leaves the dismissed card out of the way',
    "$('advice').hidden && !$('advice-links').hidden && document.activeElement === $('stage')");
  await evalJs("__reading('gpu_heat')");
  await key_('Tab');
  await check('Tab from the stage reaches the notices first', "document.activeElement === $('notice')");
  await key_('Tab');
  await check('Tab reaches the new review button', `document.activeElement === $('advice-review') && __shown('advice')`);
  await key_('Enter');
  await review('gc-pick', '[data-cap="none"]', '2,200 MHz');
  await key_('Tab');
  await evalJs("__reading('gpu_heat')");
  await check('Tab reaches CPU review and keeps focus through a reading', `!$('advice-settings').open && __shown('advice-other')
    && document.activeElement === $('advice-other') && document.activeElement.matches(':focus-visible')
    && document.activeElement.textContent.includes('CPU')`);
  await evalJs("__reading('gpu_heat', true, 5)");
  await check('a late job reading leaves only the focused placeholder',
    `document.activeElement?.matches('.advice-note') && document.activeElement.textContent === 'Waiting for fresh readings.'
      && !$('advice-other') && $('advice-links').hidden && $('advice').hidden && $('scrim').hidden`);
  await evalJs("__reading('gpu_heat')");
  await check('a fresh job reading returns focus to the CPU link without opening a sheet',
    `!!$('advice-other') && document.activeElement === $('advice-other') && $('scrim').hidden`);
  await evalJs('__reading(null)');
  await check('a missing sample keeps focus by the setting without showing the old suggestion',
    `document.activeElement?.matches('.advice-note') && !$('advice-other') && $('scrim').hidden`);
  await evalJs("__reading('gpu_heat')");
  await check('focus returns to the optional CPU review when the same readings come back',
    `!!$('advice-other') && document.activeElement === $('advice-other') && $('scrim').hidden`);
  await key_('Enter');
  await review('bx-cpu', '[data-set="cpu-max none"]', '3,000 MHz');
  await key_('Tab');
  await check('Tab offers the way back to GPU', `__shown('advice-other') && document.activeElement === $('advice-other')
    && document.activeElement.textContent.includes('GPU')`);
  await key_('Tab');
  await check('Tab reaches the current CPU limit without changing it', `$('scrim').hidden
    && document.activeElement.matches('#bx-cpu [data-set="cpu-max none"][aria-checked=true]:focus-visible')`);
  await hit('#bx-cpu [data-set="cpu-max 3000"]');
  await check('choosing a CPU limit separately asks for confirmation',
    `__shown('scrim') && SHEET?.name === 'box_setting' && SHEET.params.set === 'cpu-max 3000' && !$('sh-go').disabled`);
  await key_('Escape');
  await check('Escape keeps the CPU limit', `$('scrim').hidden && $('bx-cpu').querySelector('[data-set="cpu-max none"]').getAttribute('aria-checked') === 'true'`);
  for (const d of [zoom, phone]) {
    await device(d, d === phone);
    await hit('#advice-other', d === phone);
    await review('gc-pick', '[data-cap="none"]', '2,200 MHz');
    await hit('#advice-other', d === phone);
    await review('bx-cpu', '[data-set="cpu-max none"]', '3,000 MHz');
  }
  await device(DESKTOP, false);
  await hit('#gc-pick [data-cap="2200"]');
  await check('choosing a cap separately asks for confirmation',
    `__shown('scrim') && SHEET?.name === 'gpu_clock' && SHEET.params.cap === '2200' && !$('sh-go').disabled`);
  await key_('Escape');
  await check('Escape cancels the confirmation', `$('scrim').hidden && $('gc-pick').querySelector('[data-cap="none"]').getAttribute('aria-checked') === 'true'`);

  await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `(${cacheFixture})()` });
  for (const d of [DESKTOP, phone]) {
    const touch = d === phone, name = `model cache / ${d.name}`;
    await device(d, touch);
    await load(cdp, 'cache-' + d.w);
    await evalJs(`(__cache.refuse = ${!touch}, __reading('weight_cache'))`);
    const label = touch ? 'advice-short' : 'advice-title';
    const card = `__shown('${label}') && $('${label}').innerText.includes('${touch ? 'File cache' : 'memory stop'}')
      && $('${label}').scrollWidth <= $('${label}').clientWidth + 1 && $('advice-review').innerText.includes('Review')
      && !__cache.reads && !__cache.writes.length`;
    await check(name + ' is visible on Now without a request', card);
    if (touch) await tap('#menubtn');
    await hit('.rail .nav[data-view="traffic"]', touch);
    await check(name + ' follows the reader to Traffic', `activeView === 'traffic' && ${card}`);
    await hit('#advice-review', touch);
    await review('mm-review-wrap', null, '12.0 GiB');
    await check(name + ' replaces the memory placeholders with readings', `__shown('mm-free')
      && $('mm-free').innerText === fmtGiB(9 * GIB) && !document.querySelector('.mem-wait')
      && $('mm-explain').innerText.includes('CPU embedding lanes')`);
    await key_('Tab');
    await check(name + ' puts the check next without starting it', `document.activeElement === $('mm-review')
      && !__cache.reads && !__cache.writes.length && !F.job.recent.length`);

    const preview = async (n, seconds) => {
      await evalJs(`__cache.seconds = ${seconds}`);
      await hit('#mm-review', touch);
      await check(name + ' opens review ' + n + ' on Cancel', `__cache.reads === ${n} && !__cache.writes.length
        && __shown('scrim') && SHEET?.name === 'release_weights' && document.activeElement === $('sh-cancel')
        && !$('sh-go').disabled && $('sh-warns').innerText.includes('demo/Test · 12,288 MiB cached in 3 files')
        && $('sh-warns').innerText.includes('expires in') && $('sh-lede').innerText.includes('on disk')
        && $('sheet').scrollWidth <= $('sheet').clientWidth + 1`);
    };
    await preview(1, 30);
    await key_('Enter');
    await check(name + ' cancels by default and restores focus', `$('scrim').hidden
      && document.activeElement === $('mm-review') && !__cache.writes.length`);
    await preview(2, 2);
    await key_('Tab');
    await check(name + ' can focus Release', `document.activeElement === $('sh-go')`);
    await check(name + ' returns focus to Cancel on expiry', `$('sh-go').disabled && !$('sh-cancel').disabled
      && document.activeElement === $('sh-cancel') && $('sh-status').innerText.includes('expired') && !__cache.writes.length`);
    await key_('Escape');
    await check(name + ' dismisses an expired preview without changing the cache',
      `$('scrim').hidden && document.activeElement === $('mm-review') && !__cache.writes.length`);
    await preview(3, 30);
    await hit('#sh-go', touch);
    await check(name + ' submits only the latest preview after approval', `$('scrim').hidden
      && __cache.writes.join(',') === '/api/csrf,/api/action' && __cache.action?.name === 'release_weights'
      && Object.keys(__cache.action.params).join() === 'preview' && __cache.action.params.preview === '3'.repeat(24)`);
    if (touch) await check(name + ' reports a completed release while another job runs', `__shown('mm-outcome')
      && F.job.current?.id === 'later'
      && $('mm-outcome').innerText.includes('before 12,288 MiB, after 512 MiB')`);
    else await check(name + ' explains a refusal', `!F.job.recent.length
      && $('toasts').querySelector('.toast.warn')?.innerText.includes('changed or expired')`);
  }

  const requests = events.slice(start).filter(e => e.method === 'Network.requestWillBeSent').map(e => e.params.request);
  ok('suggestions: network monitoring saw both tabs', ['first', 'second', 'reloaded'].every(tag =>
    requests.some(r => r.method === 'GET' && new URL(r.url).search === '?advice=' + tag)));
  const writes = requests.filter(r => !['GET', 'HEAD'].includes(r.method)).map(r => r.method + ' ' + new URL(r.url).pathname);
  ok('suggestions: no cache check reached the server', !requests.some(r => new URL(r.url).pathname === '/api/weight-cache'));
  ok('suggestions: neither tab sent any action', writes.length === 0, writes.join(' | '));
}

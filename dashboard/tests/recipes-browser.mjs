// The regular touch-check cockpit supplies the actual profile definitions.
// No other machine, external download or access to the user's clipboard.
export async function checkRecipes(args) {
  const { ok, evalJs, DESKTOP, device } = args;
  try {
    await runRecipes(args);
  } catch (e) {
    ok('Recipes: browser flow finishes', false, e.message);
  } finally {
    try {
      await evalJs("if (location.search === '?recipes-test') { delete navigator.clipboard; delete window.__selection; }");
    } finally {
      await device(DESKTOP, false);
    }
  }
}

async function runRecipes({ BASE, DESKTOP, phone, ok, events, cdp, evalJs, waitFor,
                                     device, aimStill, tapXY, key_ }) {
  const test = (label, pass, detail) => ok('Recipes: ' + label, pass, detail);
  const go = async target => {
    await evalJs('showView(' + JSON.stringify(target) + ')');
    return await waitFor('document.body.dataset.view === ' + JSON.stringify(target));
  };
  const pick = (field, value) => evalJs(`(() => {
    const s = document.getElementById('rv-' + ${JSON.stringify(field)});
    s.value = ${JSON.stringify(value)};
    s.dispatchEvent(new Event('change', {bubbles:true}));
    return s.value;
  })()`);
  const settle = () => evalJs('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))');
  const reads = () => events.filter(m => m.method === 'Network.requestWillBeSent'
    && m.params.request.url.startsWith(BASE + '/api/recipes/plans'));
  const ready = `location.search === '?recipes-test' && document.body.dataset.view === 'recipes' && !document.getElementById('rv-output').hidden &&
    document.getElementById('rv-json').textContent.length > 0`;
  const json = "document.getElementById('rv-json').textContent";
  const focus = "document.activeElement?.id";
  const show = async () => {
    const live = await waitFor(ready, 20000);
    test('a reference profile loads', live);
    return live;
  };
  const tap = async sel => {
    const at = await aimStill(sel);
    if (!at?.self) { test('can tap ' + sel, false, at && at.who); return false; }
    await tapXY(at.x, at.y);
    return true;
  };

  await device(DESKTOP, false);
  await cdp('Page.navigate', {url: BASE + '/?recipes-test#recipes'});
  if (!await show()) return;
  await pick('size', '128');
  await pick('lane', 'flash');
  await pick('model', 'flash-nvda');
  await pick('mode', 'throughput');
  const saved = await evalJs(json);
  const s = JSON.parse(saved);
  test('the right selection is displayed', s.id === 'flash-nvda' && s.memory_gb === 128 &&
    s.profile === 'throughput' && Object.keys(s).length === 5 && /^[a-f0-9]{64}$/.test(s.sha256));
  test('the throughput preset shows its limits', await evalJs(
    "document.getElementById('rv-draft').textContent === 'Off' && document.getElementById('rv-capacity').textContent === '24'"));
  // The fake writer is scoped to this document. It records only the portable string.
  await evalJs(`Object.defineProperty(navigator, 'clipboard', {configurable: true,
    value: {writeText: async v => { window.__selection = v; }}});
    document.getElementById('rv-copy').focus()`);
  await key_('Enter');
  test('Enter copies the displayed selection', await waitFor('window.__selection === ' + json));
  const scans = reads().length;
  await go('recipes');
  await settle();
  test('a second click on the tab keeps the selection', await evalJs(json) === saved && reads().length === scans);
  await evalJs("document.getElementById('rv-refresh').focus()");
  await key_('Enter');
  const refreshed = await waitFor(ready + " && document.getElementById('rv-refresh').getAttribute('aria-disabled') === 'false'", 20000);
  test('keyboard refresh reads the inventory once', refreshed && reads().length === scans + 1 &&
    reads().at(-1).params.request.url.endsWith('?refresh=1'));
  test('focus and selection survive a refresh', await evalJs(focus) === 'rv-refresh' && await evalJs(json) === saved);
  await key_('Tab');
  test('Tab moves to the target selector', await evalJs(focus) === 'rv-size');
  await pick('size', '64');
  const small = JSON.parse(await evalJs(json));
  test('a 64 GB target has only native 27B options', small.memory_gb === 64 && small.profile === 'native' &&
    await evalJs("document.getElementById('rv-lane').options.length === 1 && document.getElementById('rv-model').options.length === 4"));
  await pick('size', '128');
  test('switching back restores the previously selected variant', await evalJs(json) === saved);
  await pick('size', '64');
  await go('now');
  await go('recipes');
  if (!await show()) return;
  test('returning to Recipes restores the last preview', (await evalJs(json)) === JSON.stringify(small));

  await device(phone, true);
  if (!await tap('#rv-reopen summary')) return;
  const paste = async value => {
    if (!await tap('#rv-paste')) return false;
    await cdp('Input.insertText', {text: value});
    return await tap('#rv-open');
  };
  const before = reads().length;
  const old = {...s, sha256: (s.sha256[0] === '0' ? '1' : '0') + s.sha256.slice(1)};
  if (!await paste(JSON.stringify(old))) return;
  test('a stale selection leaves the preview alone', await waitFor("document.getElementById('rv-message').textContent.includes('changed')") &&
    (await evalJs(json)) === JSON.stringify(small));
  await evalJs("document.getElementById('rv-paste').value = ''");
  if (!await paste(saved)) return;
  test('opening a portable selection restores the exact profile', await waitFor(json + ' === ' + JSON.stringify(saved)) &&
    await evalJs(focus) === 'rv-size');
  await settle();
  test('opening a selection is local', reads().length === before && reads().every(m => m.params.request.method === 'GET'));
  for (const [d, mobile] of [[{...phone, w: 320}, true], [phone, true], [{...phone, w: 820}, true],
                             [{...DESKTOP, w: 1120}, false], [DESKTOP, false]]) {
    await device(d, mobile);
    await settle();
    const layout = await evalJs(`(() => {
      const viewport = document.documentElement.clientWidth;
      const fields = [...document.querySelectorAll('#rv-pick select, #rv-paste')];
      const boxes = [...fields, ...document.querySelectorAll('#rv-json, #rv-share button, #rv-settings dd')];
      const ctx = document.createElement('canvas').getContext('2d');
      const clipped = fields.filter(e => e.tagName === 'SELECT').filter(e => {
        const s = getComputedStyle(e);
        ctx.font = s.fontWeight + ' ' + s.fontSize + ' ' + s.fontFamily;
        const space = e.clientWidth - parseFloat(s.paddingRight) - parseFloat(s.paddingLeft);
        return [...e.options].some(o => ctx.measureText(o.textContent).width > space + 1);
      }).map(e => e.id);
      return {
        fields: fields.length,
        details: document.querySelectorAll('#rv-settings dd').length,
        clipped,
        outside: boxes.filter(e => { const r = e.getBoundingClientRect();
          return !r.width || r.left < -1 || r.right > viewport + 1 || e.scrollWidth > e.clientWidth + 1;
        }).map(e => e.id || e.tagName),
        text: Math.min(...fields.map(e => parseFloat(getComputedStyle(e).fontSize)))
      };
    })()`);
    test('long names and controls fit at ' + d.w + ' px', layout.fields === 5 && layout.details >= 3 &&
      !layout.outside.length && !layout.clipped.length, JSON.stringify(layout));
    if (mobile) test('fields avoid zoom on focus at ' + d.w + ' px', layout.text >= 16, layout.text);
  }
}

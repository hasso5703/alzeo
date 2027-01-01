// dashboard/tests/live-browser.mjs
// Alzeo Live in the browser, on the same disposable server and Chrome as touch-check.
// Every /api/live call is answered inside the tab. No plan, start, socket or microphone reaches a real service.
function liveFixture() {
  if (new URLSearchParams(location.search).get('live') !== '1') return;
  try { for (const k of Object.keys(localStorage)) if (k.startsWith('alzeo.voice.')) localStorage.removeItem(k); } catch {}
  const pass = window.fetch.bind(window);
  const mock = window.__lv = { ops: [], start: null, plan: null, status: { active: false }, mic: 0, sockets: 0, audio: 0 };
  const refuse = what => { mock[what]++; throw new DOMException('fixture', 'NotAllowedError'); };
  // A labelled input keeps the picker realistic. Any capture attempt is counted and refused.
  Object.defineProperty(navigator, 'mediaDevices', { value: {
    getUserMedia: async () => refuse('mic'),
    enumerateDevices: async () => [{ kind: 'audioinput', deviceId: 'fixture-mic', label: 'Fixture microphone' }],
    addEventListener() {}, removeEventListener() {} } });
  window.AudioContext = class { constructor() { refuse('audio'); } };
  window.WebSocket = class { static OPEN = 1; constructor() { refuse('sockets'); } };
  window.EventSource = class { close() {} };
  const base = { loaded: true, lane: 'mistral-5-nano', profile: ['256k', 'compact'], dry: false, off: false, warnings: [],
    consent: 'fixture-consent', traffic: { requests: 0, proxy: 0 }, nano: { install: false, newUnit: false },
    audio: { ready: true, missing: [], free: 1, required: 0 },
    memory: { available: 98304, reclaim: 0, required: 24064, fits: true } }; // MiB: 96 GiB free, 23.5 GiB needed
  window.__plans = {
    // OpenCode is off for Live, a protection needs review and Nano runs another profile.
    consent: { ...base, loaded: false, off: true, warnings: ['memory-guard'], profile: ['128k', 'shared'],
      traffic: { requests: 2, proxy: 1 } },
    // Nano is ready but the Spark lacks memory. Nothing may start.
    memory: { ...base, memory: { available: 8192, reclaim: 4096, required: 24064, fits: false } },
  };
  window.fetch = async (url, opts = {}) => {
    const method = (opts.method || 'GET').toUpperCase(), path = new URL(String(url), location.href).pathname;
    if (path === '/api/state') return new Promise(() => {});
    if (method === 'GET' || method === 'HEAD') return pass(url, opts);
    if (path === '/api/csrf') return Response.json({ token: 'fixture' });
    if (path !== '/api/live') return Response.json({ error: 'fixture' }, { status: 404 });
    const body = JSON.parse(opts.body || '{}');
    mock.ops.push(body.op);
    if (mock.down) return Response.json({ error: 'unavailable' }, { status: 503 });
    const reply = {
      info: () => ({ account: 'fixture', port: 32142, status: mock.status }),
      status: () => mock.status,
      plan: () => mock.plan,
      restore: () => {
        mock.restore = body;
        mock.status = { active: false, stage: 'restored' };
        return { session: 'fixture-2' };
      },
      history: () => ({ sessions: [], more: false }),
      // Record the request, then stay in "checking": the room never becomes ready, so no microphone opens.
      start: () => {
        mock.start = body;
        mock.status = { active: true, session: 'fixture-1', voice: body.voice, stage: 'checking' };
        return { session: 'fixture-1' };
      },
    }[body.op];
    return reply ? Response.json(reply()) : Response.json({ error: 'fixture_' + body.op }, { status: 409 });
  };
  const root = () => document.getElementById('live-host')?.shadowRoot;
  window.__lq = s => root()?.querySelector(s);
  window.__lt = s => (window.__lq(s)?.textContent ?? '').replace(/[\u00a0\u202f]/g, ' ');
  window.__focus = s => !!root() && root().activeElement === window.__lq(s);
  window.__pick = (s, v) => { const e = window.__lq(s); e.value = v; e.dispatchEvent(new Event('change')); return e.value === v; };
  // Live's controls sit in its shadow root, so hit tests must ask that root, not the document.
  window.__aim = s => {
    const e = window.__lq(s);
    if (!e) return null;
    e.scrollIntoView({ block: 'center', inline: 'nearest' });
    const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    const hit = root().elementFromPoint(x, y);
    return { x, y, w: r.width, h: r.height, self: !!hit && (hit === e || e.contains(hit)),
      who: hit && hit.tagName + '#' + hit.id, enabled: !e.disabled,
      inside: r.left >= -.5 && r.right <= innerWidth + .5 && r.top >= -.5 && r.bottom <= innerHeight + .5 };
  };
  // No sideways scroll on the page. The element neither clips its content nor leaves the viewport.
  window.__fits = s => {
    const e = window.__lq(s), r = e.getBoundingClientRect(), d = document.documentElement;
    return d.scrollWidth <= d.clientWidth + 1 && e.scrollWidth <= e.clientWidth + 1 && r.left >= -.5 && r.right <= innerWidth + .5;
  };
}

const sleep = ms => new Promise(r => setTimeout(r, ms));
// Rail markup is assumed here: adjust both selectors if entries use other attributes.
const entry = v => `document.querySelector('#rail [data-view="${v}"], #rail a[href="#${v}"]')`;
const LOCAL = new Set(['127.0.0.1', 'localhost', '[::1]']);

export async function checkLive({ BASE, DESKTOP, ok, events, cdp, evalJs, waitFor, device, tapXY, clickXY, key_ }) {
  const first = events.length;
  const PHONE = { name: '360x740 phone', w: 360, h: 740, dpr: 3 };
  let where = DESKTOP.name;
  const starts = `__lv.ops.filter(o => o === 'start').length`;
  const silent = `!__lv.mic && !__lv.sockets && !__lv.audio`;
  const check = async (name, cond, ms = 2500) => {
    const pass = await waitFor(cond, ms);
    ok(`live: ${where}: ${name}`, pass, pass ? '' : JSON.stringify(await evalJs(`({ view: activeView, ops: __lv.ops,
      go: __lq('#go')?.disabled, state: __lt('#state'), info: __lt('#info'), summary: __lq('#summary')?.open,
      prefs: __lq('#prefs')?.open, alert: __lt('#review-alert'), mic: __lv.mic, sockets: __lv.sockets })`).catch(String)));
  };
  // Aim until the target stops moving, then require an enabled, on-screen hit on the element itself.
  const reach = async (sel, min = 0) => {
    let p = null, last = null;
    for (let i = 0; i < 12; i++) {
      last = p; p = await evalJs(`__aim(${JSON.stringify(sel)})`);
      if (p && last && Math.abs(p.x - last.x) < .5 && Math.abs(p.y - last.y) < .5) break;
      await sleep(100);
    }
    const good = !!p?.self && p.inside && p.enabled && p.w >= min && p.h >= min;
    ok(`live: ${where}: ${sel} is visible, enabled and reachable${min ? `, at least ${min} px` : ''}`, good, JSON.stringify(p));
    return good ? p : null;
  };
  const hit = async (sel, touch, min) => {
    const p = await reach(sel, min);
    if (p) await (touch ? tapXY : clickXY)(p.x, p.y);
  };

  const added = await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `(${liveFixture})()` });
  try {
    await device(DESKTOP, false);
    await cdp('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await cdp('Page.navigate', { url: BASE + '/?live=1#live' });
    ok('live: the tab opens on the fixture page', await waitFor(`location.search === '?live=1'
      && document.readyState === 'complete' && typeof __lq === 'function' && activeView === 'live'`, 15000));
    // /api/state never answers and nothing says OpenCode is there: Live must still render and offer Start.
    await check('Live renders in its shadow root without OpenCode', `!!__lq('.surface') && !__lq('.live-body').hidden
      && __lv.ops.includes('info') && !__lq('#go').disabled`, 15000);
    ok('live: the Live entry is visible under Agent', await evalJs(`(() => {
      const a = ${entry('agent')}, l = ${entry('live')};
      return !!a && !!l && l.checkVisibility() && !!(a.compareDocumentPosition(l) & Node.DOCUMENT_POSITION_FOLLOWING);
    })()`));

    await evalJs(`__pick('#lang', 'en')`);
    await check('English labels and voices', `__lq('.surface').lang === 'en' && __lq('#go').lastElementChild.textContent === 'Start'
      && __lq('#settings').getAttribute('aria-label') === 'Audio settings' && __lt('#status') === 'Microphone off'
      && [...__lq('#speaker').options].map(o => o.textContent).join() === 'Heart · US,Michael · US,Emma · UK,George · UK'`);
    for (const sel of ['#go', '#settings', '#history', '#lang']) await reach(sel, 24);

    // Settings: the project field takes real keyboard input, Done closes, and no microphone opens.
    await hit('#settings', false, 24);
    await check('the audio settings open', `__lq('#prefs').open`);
    for (const sel of ['#speaker', '#mic-choice', '#check-mic', '#preview']) await reach(sel, 24);
    await hit('#project', false, 24);
    await check('a click focuses the project field', `__focus('#project')`);
    await cdp('Input.insertText', { text: '~/fixture-project' });
    await hit('#save-settings', false, 24);
    await check('Done keeps the project and closes', `!__lq('#prefs').open
      && __lq('#project').value === '~/fixture-project' && ${silent}`);

    // English review: profile switch, memory figures and both consents. Nothing is sent before confirmation.
    await evalJs(`(__lv.plan = __plans.consent, 1)`);
    await hit('#go', false, 24);
    await check('English review: switch, memory and consent, nothing sent', `__lq('#summary').open && !__lv.ops.includes('start')
      && __lt('#summary-title') === 'Before starting' && __lt('#confirm-start') === 'Switch and start'
      && __lq('#confirm-start').disabled && ['Mistral 5 Nano · 128K · Balanced', 'Active requests: 2',
        'Save any work in Agent', 'Available memory96 GiB', 'Estimated memory needed23.5 GiB',
        'Allow OpenCode 2 for Live only', 'Continue with the current settings.'].every(t => __lt('#review').includes(t))`);
    await key_('Escape');
    await check('Escape closes the review, sends nothing, focus returns to Start',
      `!__lq('#summary').open && !__lv.ops.includes('start') && __focus('#go')`);

    await evalJs(`__pick('#lang', 'fr')`);
    await check('French labels, a single voice and the choice remembered', `__lq('.surface').lang === 'fr'
      && __lq('#go').lastElementChild.textContent === 'Démarrer' && localStorage.getItem('alzeo.voice.language') === 'fr'
      && [...__lq('#speaker').options].map(o => o.value).join() === 'ff_siwis'`);
    await hit('#go', false, 24);
    await check('French review with French units and decimals', `__lq('#summary').open
      && __lt('#summary-title') === 'Avant de démarrer' && __lt('#confirm-start') === 'Basculer et démarrer'
      && __lq('#confirm-start').disabled && ['Requêtes en cours : 2', 'Enregistre ton travail dans Agent',
        'Mémoire disponible96 Gio', 'Mémoire nécessaire, estimée23,5 Gio', 'Autoriser OpenCode 2 pour Live uniquement']
        .every(t => __lt('#review').includes(t))`);
    await hit('#review label:nth-of-type(1)', false, 24);
    await check('one consent is not enough', `__lq('#review label:nth-of-type(1) input').checked && __lq('#confirm-start').disabled`);
    await hit('#review label:nth-of-type(2)', false, 24);
    await check('both consents enable the start', `!__lq('#confirm-start').disabled && !__lt('#review-alert')`);
    await hit('#confirm-start', false, 24);
    await check('one start carries every choice, and the tab only waits', `!__lq('#summary').open && ${starts} === 1
      && (s => s.voice === 'ff_siwis' && s.project === '~/fixture-project' && s.consent === 'fixture-consent'
        && s.switch === true && s.install === false && s.allowWarnings === true && s.allowOpenCode === true)(__lv.start)
      && __lv.ops.includes('status') && __lt('#state') === 'Vérification du Spark…' && __lq('#go').disabled && ${silent}`);
    // A reboot ends Live's ownership of the running Nano. The next stop
    // needs a new, explicit confirmation tied to that activation.
    await evalJs(`(__lv.status = { active: false, stage: 'failed', reason: 'nano_restarted',
      restore: { restarted: true, changed: true, profile: ['1m', 'shared'],
        lane: null, token: 'new-run' } }, 1)`);
    await check('a replacement Nano never stops on its own',
      `__lt('#live-notice').includes('Nano a redémarré') && __lt('#live-notice .small') === 'Arrêter Nano et restaurer'
      && !__lv.restore && !__lq('#live-notice').hidden && ${silent}`, 4000);
    await hit('#live-notice .small', false, 24);
    await check('restoring explicitly confirms this restart',
      `__lv.restore?.stopRestarted === true && __lv.restore?.token === 'new-run' && __lq('#live-notice').hidden`);
    await check('an idle Spark gives Start back', `!__lq('#go').disabled && !__lt('#state')`, 4000);

    // Not enough memory: the review explains why and no checkbox can unlock it.
    await evalJs(`(__lv.plan = __plans.memory, 1)`);
    await hit('#go', false, 24);
    await check('missing memory blocks the start and says why', `__lq('#summary').open && __lq('#confirm-start').disabled
      && __lt('#confirm-start') === 'Démarrer' && !__lq('#review input')
      && __lt('#review-alert').startsWith('La mémoire disponible ne suffit pas.')
      && ['Mémoire disponible8 Gio', 'Récupérable après arrêt, estimé+ 4 Gio', 'Mémoire nécessaire, estimée23,5 Gio']
        .every(t => __lt('#review').includes(t))`);
    await key_('Escape');
    await check('the blocked review sends nothing', `!__lq('#summary').open && ${starts} === 1`);

    // Phone: French is the longest copy, so it is the strictest layout case.
    where = PHONE.name;
    await device(PHONE, true);
    await check('no sideways scroll in Live', `__fits('.surface')`);
    for (const [sel, min] of [['#go', 44], ['#settings', 24], ['#history', 24], ['#lang', 24]]) await reach(sel, min);
    await hit('#settings', true, 24);
    await check('the audio settings fit', `__lq('#prefs').open && __fits('#prefs')`);
    for (const sel of ['#speaker', '#mic-choice', '#check-mic', '#preview']) await reach(sel, 24);
    await hit('#project', true, 24);
    await check('a tap focuses the project field', `__focus('#project')`);
    // A compact system font on the ARM runner gives the label an 18px line box.
    // The tap target must still reach 44px independently of the font metrics.
    await evalJs(`(__lq('#save-settings').style.lineHeight = '18px', 1)`);
    await hit('#save-settings', true, 44);
    await check('Done closes the settings', `!__lq('#prefs').open`);
    await evalJs(`(__lv.plan = __plans.consent, 1)`);
    await hit('#go', true, 44);
    await check('the French review fits', `__lq('#summary').open && __fits('#summary') && __fits('#review')`);
    await hit('#review label:nth-of-type(1)', true, 24);
    await hit('#review label:nth-of-type(2)', true, 24);
    await reach('#confirm-start', 44); // enabled and on screen; not pressed, one start is enough
    await hit('#review-close', true, 24);
    await check('Cancel closes the review without a second start', `!__lq('#summary').open && ${starts} === 1 && ${silent}`);

    // A disconnected input must not lock the user out of a permission request.
    // In this fixture, any attempt to open the microphone or play audio fails.
    await evalJs(`(() => {
      showView('now');
      __lv.down = true;
      __lv.mounts = __lv.ops.filter(op => op === 'info').length;
      __lv.status = { active: true, stage: 'ready', session: 'fixture-r', voice: 'ff_siwis',
        room: { permission: true, busy: true, attached: false, closing: false } };
      __lv.sent = [];
      window.WebSocket = class {
        static OPEN = 1;
        constructor(url, protocol) {
          __lv.sockets++;
          __lv.protocol = protocol;
          this.readyState = 1;
          __lv.emit = m => this.onmessage({ data: JSON.stringify(m) });
          queueMicrotask(() => {
            __lv.emit({ k: 'sync', events: [], permissions: [{ id: 'item', text: 'Example action' }] });
            __lv.emit({ k: 'ready' });
          });
        }
        send(k) { __lv.sent.push(k); }
        close() { this.readyState = 3; __lv.closed = true; }
      };
      showView('live');
      return 1;
    })()`);
    await check('a temporary outage leaves Start disabled', `__lv.ops.filter(op => op === 'info').length > __lv.mounts
      && __lq('#go').disabled && !!__lt('#info')`);
    await evalJs(`(__lv.down = false, 1)`);
    await check('the settings retry removes the obsolete error and offers review',
      `__lv.ops.filter(op => op === 'info').length > __lv.mounts + 1
        && !__lq('#review-detached').hidden && !__lt('#info') && ${silent}`, 6500);
    await hit('#review-detached', true, 24);
    await check('review shows the request without making the decision or opening audio',
      `__lt('#approval pre') === 'Example action' && !__lv.sent.length && !__lv.audio && !__lv.mic
        && __lv.protocol === 'alzeo-live.fixture-r' && __lt('#status') === 'Micro coupé'`);
    await hit('#approval button:last-child', true, 24);
    await check('one explicit approval and no automatic repeat',
      `__lv.sent.join() === 'permit:item:once' && __lq('#approval button').disabled`);
    await evalJs(`(__lv.status.room.permission = false, __lv.status.room.attached = true,
      __lv.emit({ k: 'permission_end', id: 'item', state: 'once' }), 1)`);
    await check('release in progress is not blamed on a second tab',
      `__lv.closed && __lq('#go').disabled && __lt('#state') === 'Déconnexion du micro…'`);
    await evalJs(`(__lv.status.room.attached = false, 1)`);
    await check('review leaves the conversation resumable',
      `!__lq('#go').disabled && __lq('#review-detached').hidden && __lt('#go') === 'Reprendre'
        && !__lv.ops.includes('end') && __lv.sockets === 1 && !__lv.audio && !__lv.mic`, 4500);

    // Inert contexts and a refused device exercise two consecutive click events.
    await evalJs(`(() => {
      AudioContext = class {
        constructor() { __lv.audio++; }
        async resume() {}
        async close() {}
        createAnalyser() { return { connect() {} }; }
        audioWorklet = { async addModule() {} };
      };
      navigator.mediaDevices.getUserMedia = async () => {
        __lv.mic++;
        throw new DOMException('fixture', 'NotFoundError');
      };
      for (const detail of [1, 2]) __lq('#go').dispatchEvent(new MouseEvent('click', { detail }));
      return 1;
    })()`);
    await check('a double click resumes only once and keeps the reason for the failure visible',
      `__lv.mic === 1 && __lv.audio === 2 && __lv.sockets === 1 && __lt('#info').startsWith('Micro introuvable.')
        && !__lq('#go').disabled && __lt('#go') === 'Reprendre' && !__lv.ops.includes('end')`);
    // An established transport loss is different from a second request
    // for the microphone. Exercise actual event handlers with inert devices.
    await evalJs(`(() => {
      Object.assign(AudioContext.prototype, {
        sampleRate: 16000,
        createMediaStreamSource: () => ({ connect() {} }),
        async suspend() {}
      });
      window.AudioWorkletNode = class {
        constructor() { __lv.port = this.port = {}; }
        disconnect() {}
      };
      __lv.stops = 0;
      navigator.mediaDevices.getUserMedia = async () => {
        __lv.mic++;
        const track = { getSettings: () => ({}), stop() { __lv.stops++; } };
        return { getTracks: () => [track], getAudioTracks: () => [track] };
      };
      window.WebSocket = class {
        static OPEN = 1;
        constructor() {
          __lv.sockets++;
          this.readyState = 1;
          __lv.emit = m => this.onmessage({ data: JSON.stringify(m) });
          __lv.drop = () => this.onclose();
          queueMicrotask(() => {
            __lv.emit({ k: 'sync', events: [], permissions: [], storage: true, voice: true });
            __lv.emit({ k: 'ready' });
          });
        }
        send() {}
        close() { this.readyState = 3; }
      };
      __lq('#go').click();
      return 1;
    })()`);
    await check('a working mic opens only after Resume', `__lv.mic === 2 && __lt('#state') === 'Micro ouvert'`);
    await evalJs(`(() => {
      const blank = new Int16Array(512).buffer;
      for (let i = 0; i < 390; ++i) __lv.port.onmessage({ data: blank });
      return 1;
    })()`);
    await check('a connected but silent input offers help', `__lt('#info').startsWith('Si tu parles')`);
    await evalJs(`(__lv.port.onmessage({ data: new Int16Array(512).fill(70).buffer }), 1)`);
    await check('the input hint clears on signal', `!__lt('#info')`);
    await evalJs(`(__lv.emit({ k: 'speech' }), __lv.emit({ k: 'partial', text: 'Partial example' }), __lv.emit({ k: 'ignored', listening: true }), 1)`);
    // the draft lives in the person's own bubble (the final recognition replaces it there)
    await check('a late noise decision preserves ongoing speech', `__lt('.you.draft') === 'Partial example'`);
    await evalJs(`(__lv.drop(), 1)`);
    await check('a lost turn prompts a check before repeating', `__lv.stops === 1 && __lt('#info').includes('avant de répéter')`);
    await evalJs(`(__lq('#go').dispatchEvent(new MouseEvent('click', { detail: 2 })), 1)`);
    await check('a quick tap can resume without replaying an interrupted instruction',
      `__lv.mic === 3 && __lt('#state') === 'Micro ouvert' && __lt('#events').includes('avant de répéter')
        && !__lt('#events').includes('Partial example') && !__lv.ops.includes('end')`);
  } finally {
    await evalJs(`(Object.keys(localStorage).filter(k => k.startsWith('alzeo.voice.')).forEach(k => localStorage.removeItem(k)),
      typeof showView === 'function' && showView('now'), 1)`).catch(() => {});
    const id = added?.result?.identifier;
    if (id) await cdp('Page.removeScriptToEvaluateOnNewDocument', { identifier: id });
    await cdp('Emulation.setEmulatedMedia', { features: [] });
    await device(DESKTOP, false);
  }

  const wire = events.slice(first);
  const reqs = wire.filter(e => e.method === 'Network.requestWillBeSent').map(e => e.params.request);
  const writes = reqs.filter(r => !['GET', 'HEAD'].includes(r.method)).map(r => r.method + ' ' + new URL(r.url).pathname);
  ok('live: no write left the tab', writes.length === 0, writes.join(' | '));
  ok('live: no /api/live call or WebSocket on the wire',
    !reqs.some(r => new URL(r.url).pathname.startsWith('/api/live')) && !wire.some(e => e.method === 'Network.webSocketCreated'));
  const away = reqs.map(r => new URL(r.url)).filter(u => !['data:', 'blob:'].includes(u.protocol) && !LOCAL.has(u.hostname));
  ok('live: every request stayed on localhost', away.length === 0, away.map(u => u.origin).join(' | '));
}

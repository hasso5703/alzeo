// dashboard/tests/live-reach-shots.mjs
// Alzeo Live's "microphone blocked" screen, case by case, as a browser draws it.
//
// A browser lets a page use the microphone only in a secure context: https, or http on localhost. The cockpit's own
// address on a tailnet or a LAN is neither, so Live shows a guide there instead of its controls. What that guide says
// depends on what the box has (Tailscale and its Serve rules, NVIDIA Sync, a microphone) and on how the browser came,
// so each case is drawn here once per device and written as a PNG for a person to look at.
//
// Nothing real is touched: two disposable dry-run cockpits from this checkout, a fenced PATH (no docker, systemctl,
// sudo or tailscale reach the box), a throwaway config folder, and every /api/live call answered inside the tab with
// the case's state. One cockpit listens on 127.0.0.1 (a secure context), the other on an address of this machine that
// is not loopback, under made-up names the browser maps to it (not a secure context, as on a phone): the docker
// bridge when there is one, which only this machine reaches, else the first other IPv4 address (a CI runner's own).
// Each case's text is checked too: what the guide must say, and what it must not.
//
// Usage: node dashboard/tests/live-reach-shots.mjs OUT_DIR [CASE ...]   (CHROME, LIVE_SHOTS_BIND may be set, and
// LIVE_SHOTS_LANG=en draws the English guide, where only the language of the text is checked)
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, chmodSync, existsSync, rmSync } from 'node:fs';
import { randomBytes } from 'node:crypto';
import { tmpdir, networkInterfaces } from 'node:os';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { portOf } from './localports.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const COCKPIT = join(HERE, '..', 'cockpit.py');
const CHROME = process.env.CHROME || ['/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser',
  '/snap/bin/chromium'].find(existsSync);
const v4 = name => (networkInterfaces()[name] || []).find(a => a.family === 'IPv4' && !a.internal)?.address;
// Node lists no interface that is down, and docker0 is down while no container uses it, its address still the box's
// own: asked to ip first (found 2026-12-31, when a run fell back to the LAN address), then a local bridge, then any
const docker0 = () => {
  try {
    const j = JSON.parse(execFileSync('ip', ['-j', '-4', 'addr', 'show', 'dev', 'docker0'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }));
    return j?.[0]?.addr_info?.find(a => a.family === 'inet')?.local;
  } catch { return undefined; }
};
const nets = Object.keys(networkInterfaces());
const BRIDGE = process.env.LIVE_SHOTS_BIND || docker0() || nets.filter(n => /^(docker|br-)/.test(n)).map(v4).find(Boolean)
  || nets.map(v4).find(Boolean);
// the captures go where asked, or in a folder of their own when run bare (as the touched-tests gate runs each file)
const OUT = process.argv[2] ? resolve(process.argv[2]) : mkdtempSync(join(tmpdir(), 'live-reach-shots-out-'));
const ONLY = new Set(process.argv.slice(3));
const LANG = process.env.LIVE_SHOTS_LANG === 'en' ? 'en' : 'fr';
const sleep = ms => new Promise(r => setTimeout(r, ms));
if (!CHROME) { console.error('no browser: set CHROME to a Chromium or Chrome binary'); process.exit(2); }
if (!BRIDGE) { console.error('no IPv4 address other than loopback: set LIVE_SHOTS_BIND'); process.exit(2); }

// the names a phone or a laptop would use, all mapped to the bridge address by the browser alone
const TS_NAME = 'spark-1a2b.tail1234.ts.net', LAN_NAME = 'spark-1a2b.local';
const DEVICES = {
  iphone: { w: 393, h: 852, dpr: 3, mobile: true,
    ua: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1' },
  mac: { w: 1280, h: 860, dpr: 1, mobile: false,
    ua: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36' },
  windows: { w: 1280, h: 860, dpr: 1, mobile: false,
    ua: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36' },
};
// What the box answers (reach, as live_reach.py builds it) and how the connection came, per case, with the text the
// guide must show (expect) and must not (absent), on the device named or on all of them ('*').
const ts = (more = {}) => ({ installed: true, running: true, name: TS_NAME, https: true, url: null, public: false,
  relay_cmd: null, cmd: null, future: null, ...more });
const RULE = { url: `https://${TS_NAME}:8443/`, relay_cmd: 'sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091' };
const NORULE = { cmd: 'sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090 && sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091',
  future: `https://${TS_NAME}:8443/` };
const NOSYNC = { paired: false, app: null };
// the app as this project's own box has it: on the cockpit's port, "Auto open in browser" not ticked
const SYNCAPP = { paired: true, app: { name: 'alzeo', open: false, live: false } };
const TAILNET_IN = { tailnet: true, box: false, proxied: false }, LAN_IN = { tailnet: false, box: false, proxied: false };
const BOX_IN = { tailnet: false, box: true, proxied: false };
const box = (tailscale, sync, here, more = {}) => ({ tailscale, sync, box_mic: false, here, port: 30090, ...more });
const NEEDS_APP = 'Cet appareil a aussi besoin de l’app Tailscale';
const CASES = [
  { name: 'tailscale-rule-iphone', host: 'bridge', devices: ['iphone'], why: 'Tailscale on the box with its Serve rule; an iPhone came by its tailnet address',
    reach: box(ts(RULE), NOSYNC, TAILNET_IN),
    expect: { '*': ['Ouvrir Live en HTTPS', `https://${TS_NAME}:8443/#live`, 'Tu es connecté par Tailscale', 'adresse HTTPS privée',
                    'Le lien te connecte tout seul'] },
    // a phone has this one way: no badge for a choice it does not have
    absent: { '*': ['Avec un tunnel SSH', 'Avec NVIDIA Sync', 'Use Tailscale DNS', 'Le plus simple'] } },
  { name: 'tailscale-rule-lan', host: 'lan', devices: ['mac', 'iphone'], why: 'the same box; a device came by the LAN name',
    reach: box(ts(RULE), NOSYNC, LAN_IN),
    expect: { '*': ['Ouvrir Live en HTTPS', 'Use Tailscale DNS', 'Et l’onglet Agent sur cette adresse ?'], mac: ['Avec NVIDIA Sync', 'Avec un tunnel SSH'] },
    absent: { '*': ['Tu es connecté par Tailscale'] },
    expectOpen: { mac: ['--https=8444', 'http://127.0.0.1:30091', 'Settings, puis Custom, puis Add New'] } },
  { name: 'tailscale-norule', host: 'bridge', devices: ['iphone', 'mac'], why: 'Tailscale and HTTPS on, no Serve rule yet, the device on the tailnet',
    reach: box(ts(NORULE), NOSYNC, TAILNET_IN),
    expect: { '*': ['sudo tailscale serve --bg', `Ton lien sera : https://${TS_NAME}:8443/#live`, 'En attente de la règle Tailscale'],
              iphone: ['Cet appareil n’a pas de terminal'], mac: ['Avec NVIDIA Sync', 'Avec un tunnel SSH'] },
    absent: { '*': ['HTTPS n’est pas encore activé', NEEDS_APP], mac: ['Cet appareil n’a pas de terminal'] } },
  { name: 'tailscale-norule-lan', host: 'lan', devices: ['iphone', 'mac'], why: 'Tailscale and HTTPS on, no Serve rule yet, the device came by the LAN',
    reach: box(ts(NORULE), NOSYNC, LAN_IN),
    expect: { '*': [NEEDS_APP, 'sudo tailscale serve --bg', 'En attente de la règle Tailscale'] } },
  { name: 'tailscale-nohttps', host: 'ts', devices: ['mac'], why: 'Tailscale on, HTTPS certificates not enabled on the tailnet',
    reach: box(ts({ ...NORULE, https: false }), NOSYNC, TAILNET_IN),
    expect: { '*': ['HTTPS n’est pas encore activé sur ton tailnet', 'propriétaire ou à un admin du tailnet', 'relance-la une fois HTTPS activé', 'sudo tailscale serve --bg'] } },
  { name: 'tailscale-nomagicdns', host: 'lan', devices: ['mac'], why: 'Tailscale on, MagicDNS off: no name for an https address',
    reach: box(ts({ name: null, https: false }), NOSYNC, LAN_IN),
    expect: { '*': ['Active MagicDNS et HTTPS'] } },
  { name: 'tailscale-portstaken', host: 'bridge', devices: ['mac'], why: 'Tailscale on, every port the page offers taken',
    reach: box(ts(), NOSYNC, TAILNET_IN),
    expect: { '*': ['Choisis un port libre'] } },
  { name: 'tailscale-stopped', host: 'lan', devices: ['mac', 'iphone'], why: 'Tailscale installed on the box but stopped or signed out',
    reach: box({ installed: true, running: false }, NOSYNC, LAN_IN),
    expect: { '*': ['Démarrer Tailscale sur le Spark', 'sudo tailscale up', 'En attente de Tailscale', NEEDS_APP], iphone: ['Cet appareil n’a pas de terminal'] } },
  { name: 'sync-app', host: 'lan', devices: ['mac', 'windows'], why: 'NVIDIA Sync paired, its app on the cockpit port opens no browser',
    reach: box({ installed: false }, SYNCAPP, LAN_IN),
    expect: { '*': ['modifie « alzeo »', 'coche « Auto open in browser at the following path » et écris live', 'Avec Tailscale', 'Avec un tunnel SSH',
                    'Afficher un code de connexion'] },
    absent: { '*': ['Sans rien modifier'] } },
  { name: 'sync-app-open', host: 'lan', devices: ['mac'], why: 'NVIDIA Sync paired, its app opens the cockpit, not Live',
    reach: box({ installed: false }, { paired: true, app: { name: 'alzeo', open: true, live: false } }, LAN_IN),
    expect: { '*': ['Dans NVIDIA Sync, clique sur « alzeo », puis sur Alzeo Live', 'écris live dans', 'Afficher un code de connexion'] } },
  { name: 'sync-app-live', host: 'lan', devices: ['mac'], why: 'NVIDIA Sync paired, its app opens Live',
    reach: box({ installed: false }, { paired: true, app: { name: 'Alzeo Live', open: true, live: true } }, LAN_IN),
    expect: { '*': ['Dans NVIDIA Sync, clique sur « Alzeo Live » : Live s’ouvre sur localhost'] }, absent: { '*': ['modifie'] } },
  { name: 'sync-app-hidden', host: 'lan', devices: ['mac'], why: 'NVIDIA Sync paired, its app on the cockpit port hidden from its menu',
    reach: box({ installed: false }, { paired: true, app: { name: 'alzeo', open: true, live: true, shown: false } }, LAN_IN, { relay_port: 30091 }),
    expect: { '*': ['est masquée dans le menu de NVIDIA Sync', 'Afficher un code de connexion', 'ajoute aussi une appli sur le port 30091'] },
    absent: { '*': ['clique sur « alzeo » :'] } },
  { name: 'tailscale-unread', host: 'bridge', devices: ['mac', 'iphone'], why: 'tailscale answered nothing readable: unknown, never stopped',
    reach: box({ installed: true, running: null }, NOSYNC, TAILNET_IN),
    expect: { '*': ['Je n’arrive pas à lire l’état de Tailscale sur le Spark'] }, absent: { '*': ['arrêté', 'Installe Tailscale'] } },
  { name: 'sync-noapp', host: 'lan', devices: ['mac'], why: 'NVIDIA Sync paired, no custom app for the cockpit',
    reach: box({ installed: false }, { paired: true, app: null }, LAN_IN),
    expect: { '*': ['Ce Spark est relié à NVIDIA Sync', 'Settings, puis Custom, puis Add New', 'Port : 30090', 'écris : live',
                    'Afficher un code de connexion'] },
    absent: { '*': ['Ajoute d’abord ce Spark'] } },
  { name: 'both-sync-tailscale', host: 'bridge', devices: ['mac'], why: 'NVIDIA Sync and Tailscale with a Serve rule',
    reach: box(ts(RULE), SYNCAPP, TAILNET_IN),
    expect: { '*': ['Ouvrir Live en HTTPS', 'Avec NVIDIA Sync', 'Avec un tunnel SSH'] },
    expectOpen: { mac: ['modifie « alzeo »', 'ssh -N -T -a -x'] } },
  { name: 'nothing', host: 'lan', devices: ['iphone', 'mac'], why: 'neither Tailscale nor NVIDIA Sync, the LAN alone',
    reach: box({ installed: false }, NOSYNC, LAN_IN),
    expect: { iphone: ['Parler depuis cet appareil', 'Installe Tailscale', 'Sur cet appareil : l’app Tailscale', 'sur un ordinateur'],
              mac: ['Avec un tunnel SSH', 'ssh -N -T -a -x', 'Avec NVIDIA Sync', 'Avec Tailscale'] },
    absent: { iphone: ['Avec un tunnel SSH', 'Le plus simple', 'NVIDIA Sync : le guide'] },
    expectOpen: { mac: ['Ajoute d’abord ce Spark dans NVIDIA Sync', 'Sur le Spark, avec NVIDIA Sync', 'Sur cet appareil : l’app Tailscale'] } },
  { name: 'on-the-box', host: 'lan', devices: ['mac'], why: 'the browser runs on the Spark itself, by its own LAN name',
    reach: box({ installed: false }, NOSYNC, BOX_IN),
    expect: { '*': ['Sur ce Spark', 'http://localhost:30090/#live', 'pas de micro intégré', 'Depuis un autre appareil, avec Tailscale'] },
    absent: { '*': ['Avec un tunnel SSH', 'Avec NVIDIA Sync'] },
    expectOpen: { mac: ['sur ton téléphone ou ton ordinateur'] }, absentOpen: { mac: ['Sur cet appareil : l’app Tailscale'] } },
  { name: 'on-the-box-rule', host: 'lan', devices: ['mac'], why: 'the browser runs on the Spark, which has a Serve rule and a microphone',
    reach: box(ts(RULE), NOSYNC, BOX_IN, { box_mic: true }),
    expect: { '*': ['Sur ce Spark', 'Depuis un autre appareil, avec Tailscale'] }, absent: { '*': ['pas de micro intégré'] },
    expectOpen: { mac: [`https://${TS_NAME}:8443/#live`] } },
  { name: 'redraw-keeps-work', host: 'lan', devices: ['mac'], why: 'the box answer changes while the SSH section is open and a field has the focus',
    reach: box({ installed: true, running: false }, SYNCAPP, LAN_IN),
    expect: { '*': ['Démarrer Tailscale sur le Spark'] },
    redraw: box(ts(RULE), SYNCAPP, LAN_IN) },
  { name: 'public-funnel', host: 'bridge', devices: ['mac'], why: 'the Serve rule is public through Funnel',
    reach: box(ts({ url: `https://${TS_NAME}/`, url_public: true, public: [`https://${TS_NAME}/`] }), NOSYNC, TAILNET_IN),
    expect: { '*': ['publique sur Internet', `https://${TS_NAME}/#live`] }, absent: { '*': ['privée'] } },
  { name: 'public-other', host: 'bridge', devices: ['mac'], why: 'the link is a private rule, another rule of the cockpit is public',
    reach: box(ts({ url: `https://${TS_NAME}/`, url_public: false, public: [`https://${TS_NAME}:8443/`] }), NOSYNC, TAILNET_IN),
    expect: { '*': ['le cockpit est aussi public sur Internet', `https://${TS_NAME}:8443/`, 'adresse HTTPS privée'] } },
  { name: 'in-use-elsewhere', host: 'loop', devices: ['mac', 'iphone'], why: 'a session of another browser runs, its tab lost: say so, and let this one end it',
    reach: box({ installed: false }, NOSYNC, BOX_IN), guide: false,
    status: { stage: 'in_use', active: true, since: 1798745400, started: 1798745400000, away: true, busy: false } },
  { name: 'secure-localhost', host: 'loop', devices: ['mac'], why: 'the page is already a secure context (localhost): Live itself',
    reach: box({ installed: false }, NOSYNC, BOX_IN), guide: false },
].filter(c => !ONLY.size || ONLY.has(c.name));

// The tab's side: /api/live answered from window.__reach, everything else as the cockpit serves it. No microphone,
// socket or audio is created, and the state stream never answers, as in live-browser.mjs.
function fixture(shownPort, lang) {
  if (new URLSearchParams(location.search).get('live') !== '1') return;
  try { localStorage.setItem('alzeo.voice.language', lang); } catch { /* storage refused */ }
  const pass = window.fetch.bind(window);
  window.WebSocket = class { static OPEN = 1; constructor() { throw new DOMException('fixture', 'NotAllowedError'); } };
  window.EventSource = class { close() {} };
  window.fetch = async (url, opts = {}) => {
    const method = (opts.method || 'GET').toUpperCase(), path = new URL(String(url), location.href).pathname;
    if (path === '/api/state') return new Promise(() => {});
    if (method === 'GET' || method === 'HEAD') return pass(url, opts);
    if (path === '/api/csrf') return Response.json({ token: 'fixture' });
    if (path !== '/api/live') return Response.json({ error: 'fixture' }, { status: 404 });
    const body = JSON.parse(opts.body || '{}');
    if (body.op === 'info') return Response.json({ account: 'alzeo', port: shownPort, voices: [], status: window.__status || { active: false },
      reach: window.__reach || null });
    if (body.op === 'status') return Response.json(window.__status || { active: false });
    if (body.op === 'end_other') { (window.__ops = window.__ops || []).push('end_other'); window.__status = { active: false, stage: 'cancelled' };
      return Response.json({ ok: true }); }
    if (body.op === 'reach') return Response.json(window.__reach || null);
    return Response.json({ error: 'fixture' }, { status: 409 });
  };
}

const root = mkdtempSync(join(tmpdir(), 'live-reach-shots-'));
const servers = []; let chrome = null;
process.on('exit', () => {
  try { if (chrome && chrome.exitCode === null && chrome.signalCode === null) chrome.kill('SIGKILL'); } catch { /* gone */ }
  for (const s of servers) try { if (s.exitCode === null && s.signalCode === null) process.kill(-s.pid, 'SIGTERM'); } catch { /* gone */ }
  rmSync(root, { recursive: true, force: true });
});
process.on('SIGINT', () => process.exit(130));
process.on('SIGTERM', () => process.exit(143));
const cfgDir = join(root, 'config'), fence = join(root, 'bin');
mkdirSync(cfgDir); mkdirSync(fence); mkdirSync(OUT, { recursive: true });
const key = randomBytes(24).toString('hex');
writeFileSync(join(cfgDir, 'api-key'), key + '\n', { mode: 0o600 });
for (const cmd of ['docker', 'systemctl', 'journalctl', 'nvidia-smi', 'sudo', 'git', 'curl', 'tailscale', 'opencode']) {
  writeFileSync(join(fence, cmd), '#!/bin/sh\nexit 1\n'); chmodSync(join(fence, cmd), 0o755);
}
const CLOSED = 'http://127.0.0.1:1';

async function cockpit(bind) {
  const s = spawn('python3', [COCKPIT], {
    env: { ...process.env, COCKPIT_DRY_RUN: '1', COCKPIT_PORT: '0', COCKPIT_CONFIG_DIR: cfgDir, COCKPIT_BIND: bind,
           COCKPIT_AGENT_PORT: '0', COCKPIT_AUTOHEAL: '0', COCKPIT_AUTOFIT: '0', COCKPIT_UPDATE_CHECK: '0',
           COCKPIT_ENGINE: CLOSED, COCKPIT_PROXY: CLOSED, COCKPIT_IMAGE: CLOSED, COCKPIT_IMAGE_H3: CLOSED,
           COCKPIT_VIDEO: CLOSED, COCKPIT_TRANSCRIBE: CLOSED, HOME: root, PATH: `${fence}:${process.env.PATH}` },
    stdio: ['ignore', 'ignore', 'ignore'], detached: true,
  });
  servers.push(s);
  const port = await portOf(s), base = `http://${bind}:${port}`;
  for (const t0 = Date.now(); ;) {
    try { if ((await fetch(`${base}/api/health`, { signal: AbortSignal.timeout(1500) })).ok) break; } catch { /* not yet */ }
    if (Date.now() - t0 > 25000) { console.error(`the cockpit on ${bind} never became healthy`); process.exit(2); }
    await sleep(300);
  }
  const login = await fetch(`${base}/api/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key }) });
  const cookie = (login.headers.get('set-cookie') || '').match(/cockpit=([^;]+)/)?.[1];
  if (!cookie) { console.error(`login on ${bind} failed: HTTP ${login.status}`); process.exit(2); }
  return { port, cookie };
}

const loop = await cockpit('127.0.0.1'), bridge = await cockpit(BRIDGE);
const origin = c => c.host === 'loop' ? `http://127.0.0.1:${loop.port}`
  : `http://${{ bridge: BRIDGE, lan: LAN_NAME, ts: TS_NAME }[c.host]}:${bridge.port}`;

chrome = spawn(CHROME, ['--headless=new', '--remote-debugging-pipe', '--no-first-run', '--disable-gpu', '--no-sandbox',
  `--user-data-dir=${join(root, 'chrome')}`, '--hide-scrollbars', '--window-size=1400,900',
  '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions',
  '--disable-default-apps', '--no-default-browser-check', '--disable-domain-reliability', '--no-pings',
  '--disable-client-side-phishing-detection', '--disable-features=OptimizationHints,Translate,MediaRouter',
  '--autoplay-policy=no-user-gesture-required',  // the mic case opens Live's audio without a trusted gesture
  `--host-resolver-rules=MAP ${TS_NAME} ${BRIDGE}, MAP ${LAN_NAME} ${BRIDGE}, MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE ${BRIDGE}`,
  'about:blank'], { stdio: ['ignore', 'ignore', 'ignore', 'pipe', 'pipe'] });
let id = 0; const pending = new Map(); let inbox = '';
chrome.stdio[4].on('data', d => {
  inbox += d.toString(); let cut;
  while ((cut = inbox.indexOf('\0')) >= 0) {
    const m = JSON.parse(inbox.slice(0, cut)); inbox = inbox.slice(cut + 1);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  }
});
const send = (method, params = {}, sessionId) => new Promise(r => { const i = ++id; pending.set(i, r); chrome.stdio[3].write(JSON.stringify({ id: i, method, params, sessionId }) + '\0'); });
// One tab per device: a tab keeps the touch points of an earlier emulation even once touch is turned off (measured:
// a "Mac" after an iPhone still had 5, an iPad's signature), so no device inherits another's.
let cdp = null;
async function openTab(d, dn) {
  const { result: { targetId } } = await send('Target.createTarget', { url: 'about:blank' });
  const { result: { sessionId } } = await send('Target.attachToTarget', { targetId, flatten: true });
  cdp = (m, p = {}) => send(m, p, sessionId);
  await cdp('Runtime.enable'); await cdp('Page.enable'); await cdp('Network.enable');
  await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `(${fixture})(30090, ${JSON.stringify(LANG)})` });
  await cdp('Emulation.setUserAgentOverride', { userAgent: d.ua, platform: dn === 'iphone' ? 'iPhone' : dn === 'mac' ? 'MacIntel' : 'Win32' });
  if (d.mobile) await cdp('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
  return targetId;
}
for (const [url, cookie] of [[`http://127.0.0.1:${loop.port}`, loop.cookie], [`http://${BRIDGE}:${bridge.port}`, bridge.cookie],
  [`http://${LAN_NAME}:${bridge.port}`, bridge.cookie], [`http://${TS_NAME}:${bridge.port}`, bridge.cookie]])
  await send('Storage.setCookies', { cookies: [{ name: 'cockpit', value: cookie, url, httpOnly: true, sameSite: 'Strict' }] });
const evalJs = async expression => {
  const r = await cdp('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || 'eval threw');
  return r.result.result.value;
};
const waitFor = async (expression, ms = 10000) => {
  for (const t = Date.now(); Date.now() - t < ms; await sleep(120)) { try { if (await evalJs(expression)) return true; } catch { /* navigating */ } }
  return false;
};

// Live draws itself in the open shadow root of its host element
const LIVE = `[...document.querySelectorAll('*')].map(e => e.shadowRoot).find(r => r && r.querySelector('#ssh'))`;
// What a person sees of the guide, and what can be measured of it: the rendered text with the commands of the boxes on
// screen (a box's value is no text; a box in a closed section is not on screen), each box's height against the text it
// holds and the lines it wraps to, and on a phone the touch targets under 44 CSS px (the size touch-check holds).
const SEE = `(() => { const r = ${LIVE}, s = r && r.querySelector('#ssh'); if (!s) return JSON.stringify({ guide: false, secure: window.isSecureContext });
  const shown = e => e.checkVisibility ? e.checkVisibility() : !!e.getClientRects().length;
  const boxes = [...s.querySelectorAll('textarea')].filter(shown).map(t => { const cs = getComputedStyle(t);
    const pad = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom), lh = parseFloat(cs.lineHeight);
    return { value: t.value, height: t.offsetHeight, need: t.scrollHeight, lines: Math.round((t.scrollHeight - pad) / lh), breaks: t.value.split('\\n').length }; });
  const small = [...s.querySelectorAll('button, summary, a')].filter(shown).map(e => [e.textContent.trim().slice(0, 30), Math.round(e.getBoundingClientRect().height)])
    .filter(([, h]) => h < 44);
  return JSON.stringify({ guide: !s.hidden, secure: window.isSecureContext, boxes, small, text: s.innerText + ' ' + boxes.map(b => b.value).join(' ') }); })()`;
// the cockpit scrolls inside its main column, and Live inside its shadow root: the whole page is as tall as the
// tallest scrolled element of both
const TALL = `Math.ceil(Math.max(innerHeight, ...[...document.querySelectorAll('*'), ...((${LIVE}) ? [...(${LIVE}).querySelectorAll('*')] : [])]
  .filter(e => e.scrollHeight > e.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(e).overflowY))
  .map(e => e.scrollHeight + e.getBoundingClientRect().top + 24)))`;

const report = [];
async function capture(file, d) {
  const need = await evalJs(TALL);
  await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: Math.min(need, 6000), deviceScaleFactor: Math.min(d.dpr, 2), mobile: d.mobile });
  await sleep(500);
  const shot = await cdp('Page.captureScreenshot', { format: 'png' });
  writeFileSync(file, Buffer.from(shot.result.data, 'base64'));
}
function judge(c, dn, seen, kind) {
  const text = (seen.text || '').replace(/\s+/g, ' ');
  const pick = (o) => [...(o?.['*'] || []), ...(o?.[dn] || [])];
  const want = LANG === 'en' ? (c.guide === false || kind === 'open' ? [] : ['Use this device’s microphone'])
    : kind === 'open' ? pick(c.expectOpen) : pick(c.expect);
  const not = LANG === 'en' ? ['Utiliser le micro', 'Le plus simple', 'Avec Tailscale', 'Commande'] : kind === 'open' ? pick(c.absentOpen) : pick(c.absent);
  const flat = t => t.replace(/\s+/g, ' ');
  const problems = [...want.filter(t => !text.includes(flat(t))).map(t => `missing ${JSON.stringify(t)}`),
    ...not.filter(t => text.includes(flat(t))).map(t => `extra ${JSON.stringify(t)}`)];
  // a box shows its whole text and is not much taller than it; on a phone no command wraps inside a line
  for (const b of seen.boxes || []) {
    if (b.need > b.height + 2) problems.push(`box cut: ${b.height} px for ${b.need} px of ${JSON.stringify(b.value.slice(0, 40))}`);
    if (b.height > b.need + 12) problems.push(`box too tall: ${b.height} px for ${b.need} px of ${JSON.stringify(b.value.slice(0, 40))}`);
    if (DEVICES[dn].mobile && b.lines > b.breaks && !b.value.startsWith('ssh ')) problems.push(`wraps on a phone: ${b.lines} lines for ${b.breaks} in ${JSON.stringify(b.value.slice(0, 40))}`);
  }
  if (DEVICES[dn].mobile) for (const [what, h] of seen.small || []) problems.push(`touch target ${h} px: ${JSON.stringify(what)}`);
  return { problems, text };
}

for (const [dn, d] of Object.entries(DEVICES)) {
  const shots = CASES.filter(c => c.devices.includes(dn));
  if (!shots.length) continue;
  const tab = await openTab(d, dn);
  for (const c of shots) {
    await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: d.h, deviceScaleFactor: d.dpr, mobile: d.mobile });
    const reach = await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `window.__reach = ${JSON.stringify(c.reach)};`
      + (c.status ? `window.__status = ${JSON.stringify(c.status)};` : '') });
    // a query of its own per shot: the same address with a fragment is a navigation inside the page, which kept the
    // previous case's state and device
    const url = `${origin(c)}/?live=1&shot=${c.name}-${dn}#live`;
    await cdp('Page.navigate', { url });
    const drawn = await waitFor(`(() => { const r = ${LIVE}; if (!r) return false; const s = r.querySelector('#ssh'), b = r.querySelector('.live-body');
      return (!s.hidden && s.innerText.trim().length > 40) || (window.isSecureContext && b && !b.hidden); })()`);
    await sleep(900);
    // the first screen as the device shows it, measured as it is
    const seen = JSON.parse(await evalJs(SEE));
    const fold = await cdp('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(OUT, `${c.name}-${dn}-ecran.png`), Buffer.from(fold.result.data, 'base64'));
    const file = join(OUT, `${c.name}-${dn}.png`);
    await capture(file, d);
    const first = judge(c, dn, seen, 'first');
    const guideOk = seen.guide === (c.guide !== false);
    // a redraw while a person works: the section opened stays open and the field keeps the focus (final review)
    const redraw = [];
    if (c.redraw && !d.mobile) {
      const got = JSON.parse(await evalJs(`(async () => { const r = ${LIVE};
        const ssh = () => [...r.querySelectorAll('#ssh details')].find(x => x.querySelector('summary').textContent.includes('SSH'));
        ssh().open = true; const input = ssh().querySelector('input'); input.focus(); input.value = 'bob';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        window.__reach = ${JSON.stringify(c.redraw)};
        await new Promise(z => setTimeout(z, 6000));
        const again = ssh(), focus = r.activeElement;
        return JSON.stringify({ open: !!again && again.open, focus: focus ? focus.tagName : null, value: focus && focus.value,
          link: !!r.querySelector('#ssh a.cta') }); })()`));
      if (!got.link) redraw.push('the new answer was not drawn');
      if (!got.open) redraw.push('the open SSH section closed on redraw');
      if (got.focus !== 'INPUT' || got.value !== 'bob') redraw.push(`the field lost the focus (${got.focus}, ${JSON.stringify(got.value)})`);
    }
    // a session of another browser: what this one is told, and the end it may ask, after a second press
    const elsewhere = [];
    if (c.status?.stage === 'in_use') {
      const got = JSON.parse(await evalJs(`(async () => { const r = ${LIVE}, info = () => r.querySelector('#info').textContent,
        b = r.querySelector('#end-other'), wait = ms => new Promise(z => setTimeout(z, ms));
        const before = info(), shown = !b.hidden && b.checkVisibility(), label = b.textContent, h = Math.round(b.getBoundingClientRect().height);
        b.click(); await wait(200); const confirm = info(), second = b.textContent;
        // a status poll redraws within these seconds: the question stays until the second press
        await wait(2600); const still = info();
        b.click(); await wait(1500);
        return JSON.stringify({ before, shown, label, h, confirm, still, second, after: info(), ops: window.__ops || [] }); })()`));
      const say = LANG === 'en'
        ? { where: 'In another tab or on another device, since', lost: 'The other tab or device no longer answers',
            label: 'End that session', second: 'Yes, end the other session', confirm: 'Press again to confirm' }
        : { where: 'Dans un autre onglet ou sur un autre appareil, depuis', lost: 'L’autre onglet ou appareil ne répond plus',
            label: 'Terminer cette session', second: 'Oui, terminer l’autre session', confirm: 'Appuie encore pour confirmer' };
      if (!got.shown) elsewhere.push('no button to end the other session');
      if (!got.before.includes(say.where)) elsewhere.push(`said ${JSON.stringify(got.before)}`);
      if (!got.before.includes(say.lost)) elsewhere.push('the lost tab is not said');
      if (got.label !== say.label || got.second !== say.second) elsewhere.push(`labels ${got.label} / ${got.second}`);
      if (!got.confirm.includes(say.confirm)) elsewhere.push('no confirmation asked');
      if (!got.still.includes(say.confirm)) elsewhere.push(`the question vanished on a redraw: ${JSON.stringify(got.still)}`);
      if (JSON.stringify(got.ops) !== '["end_other"]') elsewhere.push(`ops ${JSON.stringify(got.ops)}`);
      if (d.mobile && got.h < 44) elsewhere.push(`touch target ${got.h} px: the end button`);
    }
    // on a computer, every folded way opened too: what it says, and how its boxes fit once open
    let opened = { problems: [] };
    if (!d.mobile && seen.guide) {
      await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: d.h, deviceScaleFactor: d.dpr, mobile: d.mobile });
      await evalJs(`(() => { for (const x of (${LIVE}).querySelectorAll('#ssh details')) x.open = true; return true; })()`);
      await sleep(700);
      opened = judge(c, dn, JSON.parse(await evalJs(SEE)), 'open');
      await capture(join(OUT, `${c.name}-${dn}-ouvert.png`), d);
    }
    const problems = [...(drawn ? [] : ['not drawn']), ...(guideOk ? [] : [`guide=${seen.guide}`]), ...first.problems, ...redraw, ...elsewhere,
      ...opened.problems.map(x => 'open: ' + x)];
    report.push({ case: c.name, device: dn, why: c.why, drawn, secure: seen.secure, guide: seen.guide, file,
      ok: !problems.length, problems, text: first.text.slice(0, 1500) });
    await cdp('Page.removeScriptToEvaluateOnNewDocument', { identifier: reach.result.identifier });
  }
  await send('Target.closeTarget', { targetId: tab });
}
// The code a signed-in page draws, carried by the link: a browser with no session lands signed in on Live, the code out
// of the address; one already signed in drops it unused (v1.79.0). On the loopback cockpit, its own codes file.
if (!ONLY.size || ONLY.has('code-link')) {
  const base = `http://127.0.0.1:${loop.port}`, headers = { 'Content-Type': 'application/json', Cookie: `cockpit=${loop.cookie}` };
  const csrf = (await (await fetch(`${base}/api/csrf`, { method: 'POST', headers, body: '{}' })).json()).token;
  const drawn = await (await fetch(`${base}/api/live`, { method: 'POST', headers, body: JSON.stringify({ op: 'signin_code', csrf }) })).json();
  const problems = [];
  if (!/^[0-9]{8}$/.test(drawn.code || '')) problems.push(`no code drawn: ${JSON.stringify(drawn)}`);
  const { result: { browserContextId } } = await send('Target.createBrowserContext', {});
  const { result: { targetId: fresh } } = await send('Target.createTarget', { url: 'about:blank', browserContextId });
  const { result: { sessionId: fs } } = await send('Target.attachToTarget', { targetId: fresh, flatten: true });
  const tab = (m, p = {}) => send(m, p, fs);
  await tab('Runtime.enable'); await tab('Page.enable');
  await tab('Page.navigate', { url: `${base}/#live&code=${drawn.code}` });
  // the sign-in page takes the code from the link into its field, out of the address, and waits for one press
  let filled = null;
  for (const t0 = Date.now(); Date.now() - t0 < 15000; await sleep(200)) {
    const r = await tab('Runtime.evaluate', { expression: `JSON.stringify({ code: (document.getElementById('c') || {}).value, href: location.href,
      kept: !!document.getElementById('r') && !document.getElementById('r').closest('label').hidden })`, returnByValue: true });
    filled = JSON.parse(r.result?.result?.value || '{}');
    if (filled.code === drawn.code) break;
  }
  if (filled?.code !== drawn.code) problems.push(`the code was not put in its field: ${JSON.stringify(filled)}`);
  if (/code=/.test(filled?.href || '')) problems.push(`the code stayed in the address: ${filled.href}`);
  if (filled?.kept) problems.push('the 30-day checkbox is offered for a code that signs in as the session that drew it');
  // nothing went by itself: the code still signs in once pressed
  await tab('Runtime.evaluate', { expression: "document.querySelector('#f button[type=submit]').click()" });
  let landed = null;
  for (const t0 = Date.now(); Date.now() - t0 < 15000; await sleep(200)) {
    const r = await tab('Runtime.evaluate', { expression: 'JSON.stringify({ view: document.body && document.body.dataset.view, href: location.href })', returnByValue: true });
    landed = JSON.parse(r.result?.result?.value || '{}');
    if (landed.view === 'live') break;
  }
  if (landed?.view !== 'live') problems.push(`one press did not land on Live: ${JSON.stringify(landed)}`);
  await send('Target.closeTarget', { targetId: fresh });
  await send('Target.disposeBrowserContext', { browserContextId });
  const again = await fetch(`${base}/api/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: drawn.code }) });
  if (again.status !== 403) problems.push(`the code signed in twice (${again.status})`);
  // a browser already signed in: the code goes out of the address, spent, and the view is Live
  const csrf2 = (await (await fetch(`${base}/api/csrf`, { method: 'POST', headers, body: '{}' })).json()).token;
  const unused = (await (await fetch(`${base}/api/live`, { method: 'POST', headers, body: JSON.stringify({ op: 'signin_code', csrf: csrf2 }) })).json()).code;
  const tab2 = await openTab(DEVICES.mac, 'mac');
  await cdp('Page.navigate', { url: `${base}/#live&code=${unused}` });
  await waitFor(`document.body && document.body.dataset.view === 'live'`, 10000);
  const signed = JSON.parse(await evalJs(`JSON.stringify({ view: document.body.dataset.view, href: location.href })`));
  if (signed.view !== 'live' || /code=/.test(signed.href)) problems.push(`signed in already: ${JSON.stringify(signed)}`);
  await sleep(800);
  const late = await fetch(`${base}/api/login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ code: unused }) });
  if (late.status !== 403) problems.push(`the code a signed-in browser dropped still signs in (${late.status})`);
  await send('Target.closeTarget', { targetId: tab2 });
  report.push({ case: 'code-link', device: 'mac', why: 'the sign-in code carried by the link', ok: !problems.length, problems, text: '' });
  CASES.push({ name: 'code-link' });
}
// The person's own mic switch, in a running session (v1.79.0): a real Live page, its real audio worklet and a mic that
// always sounds (a tone), the link faked in the tab and counting the frames it is sent. Off, every frame is silent and
// the session stays; on again by the M key, the sound is back. On the loopback cockpit (a secure context).
function micFixture(lang) {
  if (!new URLSearchParams(location.search).has('mic')) return;
  // the page speaks the running session's language: its voice says it
  window.__status = { active: true, session: 'fixture-mic', stage: 'ready', voice: lang === 'en' ? 'af_heart' : 'ff_siwis',
    room: { attached: false, closing: false } };
  const frames = window.__frames = { loud: 0, quiet: 0 }, said = window.__said = [];
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: {
    getUserMedia: async () => {
      const ctx = new AudioContext({ sampleRate: 16000 }), tone = ctx.createOscillator(), out = ctx.createMediaStreamDestination();
      tone.frequency.value = 220; tone.connect(out); tone.start(); await ctx.resume();
      return out.stream;
    },
    enumerateDevices: async () => [{ kind: 'audioinput', deviceId: 'fixture-mic', label: 'Fixture microphone', groupId: 'g' }],
    addEventListener() {}, removeEventListener() {} } });
  window.WebSocket = class {
    static OPEN = 1;
    constructor() {
      this.readyState = 0; this.bufferedAmount = 0;
      setTimeout(() => {
        this.readyState = 1; this.onopen?.({});
        this.onmessage?.({ data: JSON.stringify({ k: 'sync', events: [], storage: true, voice: true, permissions: [] }) });
        this.onmessage?.({ data: JSON.stringify({ k: 'ready' }) });
      }, 60);
    }
    send(d) { if (typeof d === 'string') { if (d.startsWith('mic:')) said.push(d); return; }
      frames[new Int16Array(d).some(v => v !== 0) ? 'loud' : 'quiet']++; }
    close() { this.readyState = 3; }
  };
}
if (!ONLY.size || ONLY.has('mic-switch')) {
  for (const dn of ['mac', 'iphone']) {
    const d = DEVICES[dn], problems = [];
    const tab = await openTab(d, dn);
    await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `(${micFixture})(${JSON.stringify(LANG)})` });
    await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: d.h, deviceScaleFactor: d.dpr, mobile: d.mobile });
    await cdp('Page.navigate', { url: `http://127.0.0.1:${loop.port}/?live=1&mic=1&shot=mic-${dn}#live` });
    const fr = LANG === 'en'
      ? { mute: 'Mute mic', unmute: 'Turn mic on', state: 'Mic off', info: 'Live can’t hear you', said: 'Mic off. Live can’t hear you.', resume: 'Resume' }
      : { mute: 'Couper le micro', unmute: 'Rétablir le micro', state: 'Micro coupé', info: 'Live ne t’entend plus', said: 'Micro coupé. Live ne t’entend plus.', resume: 'Reprendre' };
    const R = `(${LIVE})`, q = sel => `${R}.querySelector(${JSON.stringify(sel)})`;
    if (!await waitFor(`${q('#go')}?.textContent.includes(${JSON.stringify(fr.resume)})`, 15000)) problems.push('no Resume offered');
    await evalJs(`${q('#go')}.click(), true`);
    if (!await waitFor(`!${q('#mic-toggle')}.hidden && window.__frames.loud > 15`, 15000))
      problems.push(`no running session: ${await evalJs(`JSON.stringify({ frames: window.__frames, state: ${q('#state')}.textContent, info: ${q('#info')}.textContent })`)}`);
    const look = async () => JSON.parse(await evalJs(`(() => { const b = ${q('#mic-toggle')}, r = b.getBoundingClientRect(), g = ${q('#go')}.getBoundingClientRect();
      return JSON.stringify({ label: b.lastElementChild.textContent, off: b.classList.contains('off'), h: Math.round(r.height),
        inside: r.left >= 0 && r.right <= innerWidth && g.left >= 0 && g.right <= innerWidth, state: ${q('#state')}.textContent,
        info: ${q('#info')}.textContent, said: ${q('#mic-said')}.textContent, frames: { ...window.__frames } }); })()`));
    const counted = async () => { await evalJs(`(window.__frames.loud = window.__frames.quiet = 0, true)`); await sleep(1200); return (await look()).frames; };
    let seen = await look();
    if (seen.label !== fr.mute || seen.off) problems.push(`on: ${seen.label}`);
    if (d.mobile && seen.h < 44) problems.push(`touch target ${seen.h} px: the mic switch`);
    if (!seen.inside) problems.push('the switch or End leaves the screen');
    await capture(join(OUT, `mic-switch-${dn}-on.png`), d);
    await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: d.h, deviceScaleFactor: d.dpr, mobile: d.mobile });
    // off by the button: every frame silent, the session still sending
    await evalJs(`${q('#mic-toggle')}.click(), true`); await sleep(300);
    let f = await counted(); seen = await look();
    if (f.loud !== 0 || f.quiet < 15) problems.push(`off: ${f.loud} loud and ${f.quiet} silent frames`);
    if (seen.label !== fr.unmute || !seen.off) problems.push(`off: label ${seen.label}`);
    // announced once: by the status line when Live is idle (its role is status), else by the switch's own line
    if (seen.state !== fr.state || !seen.info.includes(fr.info) || ![fr.said, ''].includes(seen.said)
        || (seen.said === '') !== (seen.state === fr.state)) problems.push(`off: ${JSON.stringify(seen)}`);
    if (d.mobile === / M\.$/.test(seen.info)) problems.push(`the M key ${d.mobile ? 'offered on a phone' : 'not said'}: ${seen.info}`);
    await capture(join(OUT, `mic-switch-${dn}-off.png`), d);
    await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: d.h, deviceScaleFactor: d.dpr, mobile: d.mobile });
    if (!d.mobile) {
      // Ctrl+M is not the switch; M is, focus anywhere but a field
      const key = async (mods) => { for (const type of ['keyDown', 'keyUp'])
        await cdp('Input.dispatchKeyEvent', { type, key: 'm', code: 'KeyM', text: type === 'keyDown' ? 'm' : undefined, modifiers: mods, windowsVirtualKeyCode: 77 }); };
      await key(2); await sleep(300);
      if (!(await look()).off) problems.push('Ctrl+M switched the mic');
      await key(0); await sleep(300);
      f = await counted(); seen = await look();
      if (seen.off || seen.label !== fr.mute || f.loud < 15) problems.push(`M: ${JSON.stringify(seen)}`);
      // never behind a window: History open, M does nothing
      await evalJs(`(${q('#archive')}.showModal(), true)`); await sleep(200);
      await key(0); await sleep(300);
      if ((await look()).off) problems.push('M switched the mic behind the History window');
      await evalJs(`(${q('#archive')}.close(), true)`);
    } else {
      await evalJs(`${q('#mic-toggle')}.click(), true`); await sleep(300);
      f = await counted();
      if (f.loud < 15) problems.push(`on again: ${f.loud} loud frames`);
    }
    // the Spark is told each change, after the "ready" that opened the session
    const told = await evalJs('JSON.stringify(window.__said)');
    const want = d.mobile ? '["mic:on","mic:off","mic:on"]' : '["mic:on","mic:off","mic:on"]';
    if (told !== want) problems.push(`told the Spark ${told}`);
    await send('Target.closeTarget', { targetId: tab });
    report.push({ case: 'mic-switch', device: dn, why: 'the person mutes and unmutes the mic in a running session', ok: !problems.length, problems, text: '' });
  }
  CASES.push({ name: 'mic-switch' });
}
report.sort((a, b) => CASES.findIndex(c => c.name === a.case) - CASES.findIndex(c => c.name === b.case));
writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 1));
for (const r of report) console.log(`${r.ok ? 'ok  ' : 'FAIL'} ${r.case}/${r.device}` + (r.problems.length ? '\n       ' + r.problems.join('\n       ') : ''));
process.exit(report.every(r => r.ok) ? 0 : 1);

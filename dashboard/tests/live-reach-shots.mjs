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
// Usage: node dashboard/tests/live-reach-shots.mjs OUT_DIR [CASE ...]   (CHROME and LIVE_SHOTS_BIND may be set)
import { spawn } from 'node:child_process';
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
const BRIDGE = process.env.LIVE_SHOTS_BIND || v4('docker0') || Object.keys(networkInterfaces()).map(v4).find(Boolean);
const OUT = process.argv[2] ? resolve(process.argv[2]) : null;
const ONLY = new Set(process.argv.slice(3));
const sleep = ms => new Promise(r => setTimeout(r, ms));
if (!OUT) { console.error('usage: live-reach-shots.mjs OUT_DIR [CASE ...]'); process.exit(2); }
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
  relay_url: null, relay_cmd: null, cmd: null, future: null, ...more });
const RULE = { url: `https://${TS_NAME}:8443/`, relay_cmd: 'sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091' };
const NORULE = { cmd: 'sudo tailscale serve --bg --https=8443 http://127.0.0.1:30090 && sudo tailscale serve --bg --https=8444 http://127.0.0.1:30091',
  future: `https://${TS_NAME}:8443/` };
const NOSYNC = { paired: false, app: null }, SYNCAPP = { paired: true, app: { name: 'alzeo', live: false } };
const TAILNET_IN = { tailnet: true, box: false, proxied: false }, LAN_IN = { tailnet: false, box: false, proxied: false };
const box = (tailscale, sync, here, more = {}) => ({ tailscale, sync, box_mic: false, here, port: 30090,
  code_cmd: '/home/alzeo/dgx-spark-qwen38/dashboard/cockpit-code.py', ...more });
const CASES = [
  { name: 'tailscale-rule-iphone', host: 'bridge', devices: ['iphone'], why: 'Tailscale on the box with its Serve rule; an iPhone came by its tailnet address',
    reach: box(ts(RULE), NOSYNC, TAILNET_IN),
    expect: { '*': ['Ouvrir Live en HTTPS', `https://${TS_NAME}:8443/#live`, 'Tu es venu par Tailscale', 'Le plus simple'] },
    absent: { '*': ['Avec un tunnel SSH', 'Avec NVIDIA Sync', 'Use Tailscale DNS'] } },
  { name: 'tailscale-rule-lan-mac', host: 'lan', devices: ['mac'], why: 'the same box; a Mac came by the LAN name',
    reach: box(ts(RULE), NOSYNC, LAN_IN),
    expect: { '*': ['Ouvrir Live en HTTPS', 'Use Tailscale DNS', 'Avec NVIDIA Sync', 'Avec un tunnel SSH', 'Et l’onglet Agent sur cette adresse ?'] },
    absent: { '*': ['Tu es venu par Tailscale'] } },
  { name: 'tailscale-norule', host: 'bridge', devices: ['iphone', 'mac'], why: 'Tailscale and HTTPS on, no Serve rule yet',
    reach: box(ts(NORULE), NOSYNC, TAILNET_IN),
    expect: { '*': [NORULE.cmd, `Ton lien sera : https://${TS_NAME}:8443/#live`, 'En attente de la règle Tailscale'],
              iphone: ['Ce téléphone n’a pas de terminal'], mac: ['Avec NVIDIA Sync', 'Avec un tunnel SSH'] },
    absent: { '*': ['HTTPS n’est pas encore activé'], mac: ['Ce téléphone'] } },
  { name: 'tailscale-nohttps', host: 'ts', devices: ['mac'], why: 'Tailscale on, HTTPS certificates not enabled on the tailnet',
    reach: box(ts({ ...NORULE, https: false }), NOSYNC, TAILNET_IN),
    expect: { '*': ['HTTPS n’est pas encore activé sur ton tailnet', 'propriétaire ou admin du tailnet', NORULE.cmd] } },
  { name: 'tailscale-nomagicdns', host: 'lan', devices: ['mac'], why: 'Tailscale on, MagicDNS off: no name for an https address',
    reach: box(ts({ name: null, https: false }), NOSYNC, LAN_IN),
    expect: { '*': ['Active MagicDNS et HTTPS'] } },
  { name: 'tailscale-stopped', host: 'lan', devices: ['mac'], why: 'Tailscale installed on the box but stopped or signed out',
    reach: box({ installed: true, running: false }, NOSYNC, LAN_IN),
    expect: { '*': ['Tailscale est arrêté sur le Spark', 'sudo tailscale up', 'En attente de Tailscale'] } },
  { name: 'sync-app', host: 'lan', devices: ['mac', 'windows'], why: 'NVIDIA Sync paired, with a custom app on the cockpit port',
    reach: box({ installed: false }, SYNCAPP, LAN_IN),
    expect: { '*': ['Dans NVIDIA Sync, clique sur « alzeo »', 'écris live', 'Avec Tailscale', 'Avec un tunnel SSH'] } },
  { name: 'sync-noapp', host: 'lan', devices: ['mac'], why: 'NVIDIA Sync paired, no custom app for the cockpit',
    reach: box({ installed: false }, { paired: true, app: null }, LAN_IN),
    expect: { '*': ['Ce Spark est relié à NVIDIA Sync', 'Settings, onglet Custom, Add New', 'Port : 30090', 'écris : live'] } },
  { name: 'both-sync-tailscale', host: 'bridge', devices: ['mac'], why: 'NVIDIA Sync and Tailscale with a Serve rule',
    reach: box(ts(RULE), SYNCAPP, TAILNET_IN),
    expect: { '*': ['Ouvrir Live en HTTPS', 'Avec NVIDIA Sync', 'Avec un tunnel SSH'] } },
  { name: 'nothing', host: 'lan', devices: ['iphone', 'mac'], why: 'neither Tailscale nor NVIDIA Sync, the LAN alone',
    reach: box({ installed: false }, NOSYNC, LAN_IN),
    expect: { iphone: ['Parler depuis ce téléphone', 'Installe Tailscale'], mac: ['Avec un tunnel SSH', 'ssh -N -T -a -x', 'Avec NVIDIA Sync', 'Avec Tailscale'] },
    absent: { iphone: ['Avec un tunnel SSH'] } },
  { name: 'on-the-box', host: 'lan', devices: ['mac'], why: 'the browser runs on the Spark itself, by its own LAN name',
    reach: box({ installed: false }, NOSYNC, { tailnet: false, box: true, proxied: false }),
    expect: { '*': ['Sur ce Spark', 'http://localhost:30090/#live', 'pas de micro intégré', 'Avec Tailscale'] },
    absent: { '*': ['Avec un tunnel SSH', 'Avec NVIDIA Sync'] } },
  { name: 'public-funnel', host: 'bridge', devices: ['mac'], why: 'the Serve rule is public through Funnel',
    reach: box(ts({ url: `https://${TS_NAME}/`, public: true }), NOSYNC, TAILNET_IN),
    expect: { '*': ['publique sur Internet', `https://${TS_NAME}/#live`] } },
  { name: 'secure-localhost', host: 'loop', devices: ['mac'], why: 'the page is already a secure context (localhost): Live itself',
    reach: box({ installed: false }, NOSYNC, { tailnet: false, box: true, proxied: false }), guide: false },
].filter(c => !ONLY.size || ONLY.has(c.name));

// The tab's side: /api/live answered from window.__reach, everything else as the cockpit serves it. No microphone,
// socket or audio is created, and the state stream never answers, as in live-browser.mjs.
function fixture(shownPort) {
  if (new URLSearchParams(location.search).get('live') !== '1') return;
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
    if (body.op === 'info') return Response.json({ account: 'alzeo', port: shownPort, voices: [], status: { active: false },
      reach: window.__reach || null });
    if (body.op === 'status') return Response.json({ active: false });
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
  await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `(${fixture})(30090)` });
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

const report = [];
for (const [dn, d] of Object.entries(DEVICES)) {
  const shots = CASES.filter(c => c.devices.includes(dn));
  if (!shots.length) continue;
  const tab = await openTab(d, dn);
  for (const c of shots) {
    await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: d.h, deviceScaleFactor: d.dpr, mobile: d.mobile });
    const reach = await cdp('Page.addScriptToEvaluateOnNewDocument', { source: `window.__reach = ${JSON.stringify(c.reach)};` });
    // a query of its own per shot: the same address with a fragment is a navigation inside the page, which kept the
    // previous case's state and device
    const url = `${origin(c)}/?live=1&shot=${c.name}-${dn}#live`;
    await cdp('Page.navigate', { url });
    // Live draws itself in the open shadow root of its host element
    const LIVE = `[...document.querySelectorAll('*')].map(e => e.shadowRoot).find(r => r && r.querySelector('#ssh'))`;
    const drawn = await waitFor(`(() => { const r = ${LIVE}; if (!r) return false; const s = r.querySelector('#ssh'), b = r.querySelector('.live-body');
      return (!s.hidden && s.innerText.trim().length > 40) || (window.isSecureContext && b && !b.hidden); })()`);
    await sleep(700);
    const facts = await evalJs(`(() => { const r = ${LIVE}, s = r && r.querySelector('#ssh');
      // what a person sees: the rendered text, and the commands in the boxes that are on screen (a box's value is no text)
      const boxes = s ? [...s.querySelectorAll('textarea')].filter(t => t.getClientRects().length).map(t => t.value) : [];
      return JSON.stringify({ secure: window.isSecureContext, host: location.host, guide: !!s && !s.hidden, touch: navigator.maxTouchPoints, platform: navigator.platform,
        text: s ? s.innerText + ' ' + boxes.join(' ') : '' }); })()`).then(JSON.parse);
    // the first screen as the device shows it, then the whole page: the cockpit scrolls inside its main column, so
    // the viewport is made as tall as the tallest scrolled column for the second capture
    const fold = await cdp('Page.captureScreenshot', { format: 'png' });
    writeFileSync(join(OUT, `${c.name}-${dn}-ecran.png`), Buffer.from(fold.result.data, 'base64'));
    const need = await evalJs(`Math.ceil(Math.max(innerHeight, ...[...document.querySelectorAll('*')]
      .filter(e => e.scrollHeight > e.clientHeight + 4 && /auto|scroll/.test(getComputedStyle(e).overflowY))
      .map(e => e.scrollHeight + e.getBoundingClientRect().top + 24)))`);
    await cdp('Emulation.setDeviceMetricsOverride', { width: d.w, height: Math.min(need, 5200), deviceScaleFactor: Math.min(d.dpr, 2), mobile: d.mobile });
    await sleep(500);
    const shot = await cdp('Page.captureScreenshot', { format: 'png' });
    const file = join(OUT, `${c.name}-${dn}.png`);
    writeFileSync(file, Buffer.from(shot.result.data, 'base64'));
    const text = facts.text.replace(/\s+/g, ' ');
    const want = [...(c.expect?.['*'] || []), ...(c.expect?.[dn] || [])], not = [...(c.absent?.['*'] || []), ...(c.absent?.[dn] || [])];
    const missing = want.filter(t => !text.includes(t)), extra = not.filter(t => text.includes(t));
    const guideOk = facts.guide === (c.guide !== false);
    report.push({ case: c.name, device: dn, why: c.why, url, drawn, secure: facts.secure, guide: facts.guide, file, touch: facts.touch, platform: facts.platform,
      ok: drawn && guideOk && !missing.length && !extra.length, missing, extra, text: text.slice(0, 1200) });
    await cdp('Page.removeScriptToEvaluateOnNewDocument', { identifier: reach.result.identifier });
  }
  await send('Target.closeTarget', { targetId: tab });
}
report.sort((a, b) => CASES.findIndex(c => c.name === a.case) - CASES.findIndex(c => c.name === b.case));
writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 1));
for (const r of report) console.log(`${r.ok ? 'ok  ' : 'FAIL'} ${r.case}/${r.device} secure=${r.secure} guide=${r.guide}`
  + (r.missing.length ? ` missing=${JSON.stringify(r.missing)}` : '') + (r.extra.length ? ` extra=${JSON.stringify(r.extra)}` : ''));
process.exit(report.every(r => r.ok) ? 0 : 1);

document.getElementById('f').addEventListener('submit', async ev => {
  ev.preventDefault();
  const e = document.getElementById('e'), k = document.getElementById('k'), c = document.getElementById('c');
  // the field a problem is about is invalid while the error under it, its description, says why (accessibility audit,
  // 2026-12-07); the code has a field of its own: its digits are read aloud, and a password manager never keeps a spent
  // one as the cockpit's password (review of v1.64.3)
  e.textContent = ''; k.removeAttribute('aria-invalid'); c.removeAttribute('aria-invalid');
  // both go when both are filled, and the server tries the key, then the code, as one attempt: the key went alone, and a
  // stale one a password manager filled (a box installed again, two boxes behind one tunnel) hid a valid code (fifth code
  // review of v1.64.3); a code alone no longer goes in the key's field
  const code = c.value.trim(), key = k.value.trim();
  if (!code && !key) { e.textContent = 'Type a sign-in code, or the API key.'; c.setAttribute('aria-invalid', 'true'); c.focus(); return; }
  try {
    const r = await fetch('/api/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      // a sign-in code, the key, or both; kept 30 days on this browser when the person asked for it (accessibility, 2026-12-07)
      body: JSON.stringify({...(key ? {key} : {}), ...(code ? {code} : {}), remember: !!(document.getElementById('r') || {}).checked})
    });
    // to the view the address named (#agent); on / itself that address is this very page, read again
    if (r.ok) { if (location.pathname === '/') location.reload(); else location.href = '/' + location.hash; return; }
    const once = 'a code works once, within 10 minutes of being given, and not after the cockpit restarts.';
    e.textContent = r.status === 429 ? 'Too many attempts, wait a minute.'
                  : r.status === 403 ? (key && code ? 'Neither the key nor the code signs in: ' + once
                                        : key ? 'Wrong key.' : 'Wrong code: ' + once)
                  : 'Login failed (' + r.status + ').';
    if (r.status === 403){ if (key) k.setAttribute('aria-invalid', 'true'); if (code) c.setAttribute('aria-invalid', 'true'); }
    // a link's code that failed: signing in another way may keep this browser 30 days again
    const box = document.getElementById('r'); if (box) box.closest('label').hidden = false;
  } catch { e.textContent = 'Cockpit unreachable.'; }
});
// A word the page left for this one (base.js, noticeForLogin): a sign-out that did not run, or one with a part that
// could not be (code review of v1.64.3). Said once the page is loaded, then the field it describes takes the focus, so
// that a screen reader reads it: a text set while the page loads may never be read (eighth code review of v1.64.3).
let notice = null;
try {
  notice = sessionStorage.getItem('cockpit.login-notice');
  sessionStorage.removeItem('cockpit.login-notice');
} catch { /* no storage in this browser: nothing came */ }
if (notice) {
  const say = () => setTimeout(() => {
    document.getElementById('e').textContent = notice;
    document.getElementById('c').focus();
  }, 0);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', say); else say();
}
// A code the link carried (Alzeo Live's guide draws one for the address it opens, v1.79.0): out of the address at once,
// so that neither the history nor a screenshot keeps it. A browser already signed in here (its cookie, SameSite=Strict,
// is not sent on the guide's jump from another address) spends it and opens the cockpit. Else it waits in its field
// for one press, never sent by itself: a page of another site could open this address with wrong codes, and lock the
// sign-in or spend the live codes (security review). The session it opens is the one that drew it, and ends with it:
// the 30-day checkbox comes back once the field holds anything else, or the code failed.
const carried = /(?:^#|&)code=([0-9]{8})(?=&|$)/.exec(location.hash);
if (carried) {
  const view = location.hash.slice(1).split('&').filter(p => !p.startsWith('code=')).join('&');
  history.replaceState(null, '', location.pathname + (view ? '#' + view : ''));
  const keep = on => { const r = document.getElementById('r'); if (r) r.closest('label').hidden = !on; };
  const fill = () => {
    const c = document.getElementById('c');
    c.value = carried[1];
    keep(false);
    c.addEventListener('input', () => keep(c.value.trim() !== carried[1]));
    document.getElementById('k').addEventListener('input', () => keep(true));
    document.getElementById('e').textContent = 'Sign-in code from the link: press Enter the cockpit.';
    document.querySelector('#f button[type=submit]').focus();
  };
  (async () => {
    try {
      const r = await fetch('/api/csrf', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
      if (r.ok) {
        const token = (await r.json()).token;
        await fetch('/api/live', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                  body: JSON.stringify({op: 'spend_code', code: carried[1], csrf: token})}).catch(() => {});
        location.replace('/' + (view ? '#' + view : ''));
        return;
      }
    } catch { /* not signed in here, or the cockpit is out of reach: the field below */ }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fill); else fill();
  })();
}

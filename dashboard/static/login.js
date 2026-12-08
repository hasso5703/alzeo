document.getElementById('f').addEventListener('submit', async ev => {
  ev.preventDefault();
  const e = document.getElementById('e'), k = document.getElementById('k'), c = document.getElementById('c');
  // the field a problem is about is invalid while the error under it, its description, says why (accessibility audit,
  // 2026-12-07); the code has a field of its own: its digits are read aloud, and a password manager never keeps a spent
  // one as the cockpit's password (review of v1.64.3)
  e.textContent = ''; k.removeAttribute('aria-invalid'); c.removeAttribute('aria-invalid');
  // the key first when its field is filled: a code refused stays in its own field, and went again ahead of the key typed
  // after it, until the limit of the address (second code review of v1.64.3)
  const code = c.value.trim(), key = k.value.trim(), field = key ? k : c;
  if (!code && !key) { e.textContent = 'Type a sign-in code, or the API key.'; c.setAttribute('aria-invalid', 'true'); c.focus(); return; }
  try {
    const r = await fetch('/api/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      // a sign-in code, or the key; kept 30 days on this browser when the person asked for it (accessibility, 2026-12-07)
      body: JSON.stringify({key: key || code, remember: !!(document.getElementById('r') || {}).checked})
    });
    // to the view the address named (#agent); on / itself that address is this very page, read again
    if (r.ok) { if (location.pathname === '/') location.reload(); else location.href = '/' + location.hash; return; }
    e.textContent = r.status === 429 ? 'Too many attempts, wait a minute.'
                  : r.status === 403 ? (key ? 'Wrong key.' : 'Wrong code: a code works once, within 10 minutes of being given.')
                  : 'Login failed (' + r.status + ').';
    if (r.status === 403) field.setAttribute('aria-invalid', 'true');
  } catch { e.textContent = 'Cockpit unreachable.'; }
});

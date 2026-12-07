document.getElementById('f').addEventListener('submit', async ev => {
  ev.preventDefault();
  const e = document.getElementById('e'), k = document.getElementById('k');
  // the key field is invalid while the error under it, its description, says why (accessibility audit, 2026-12-07)
  e.textContent = ''; k.removeAttribute('aria-invalid');
  try {
    const r = await fetch('/api/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({key: document.getElementById('k').value.trim()})
    });
    // to the view the address named (#agent); on / itself that address is this very page, read again
    if (r.ok) { if (location.pathname === '/') location.reload(); else location.href = '/' + location.hash; return; }
    e.textContent = r.status === 429 ? 'Too many attempts, wait a minute.'
                  : r.status === 403 ? 'Wrong key.'
                  : 'Login failed (' + r.status + ').';
    if (r.status === 403) k.setAttribute('aria-invalid', 'true');
  } catch { e.textContent = 'Cockpit unreachable.'; }
});

"use strict";
/* Boot: wire every view, open the one the address asks for, start the transport. */
wireShell();
wireBoot();
wireLanes();
wireOps();
wireAgent();
wireDecide();
wireImage();
wireVideo();
wireTranscribe();
wireOcr();
// a code a link carried for the sign-in page, on a browser already signed in: out of the address, and spent, so that
// it signs nothing in later (v1.79.0, security review)
{
  const carried = /(?:^#|&)code=([0-9]{8})(?=&|$)/.exec(location.hash);
  if (carried) {
    history.replaceState(null, '', location.pathname + '#' + location.hash.slice(1).split('&').filter(p => !p.startsWith('code=')).join('&'));
    // tried again when the cockpit cannot spend it yet (its codes' lock held): a code left unspent signs in later
    const spend = (tries) => postJSON('/api/live', { op: 'spend_code', code: carried[1] })
      .then((r) => { if (!r?.ok && tries > 1) setTimeout(() => spend(tries - 1), 1500); })
      .catch(() => { if (tries > 1) setTimeout(() => spend(tries - 1), 1500); });
    spend(4);
  }
}
showView(location.hash.slice(1) || 'now', false);
startTransport();

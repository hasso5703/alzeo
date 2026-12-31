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
    postJSON('/api/live', { op: 'spend_code', code: carried[1] }).catch(() => {});
  }
}
showView(location.hash.slice(1) || 'now', false);
startTransport();

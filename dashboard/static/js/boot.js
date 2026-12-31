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
// a code a link carried for the sign-in page, on a browser already signed in: out of the address, unused (v1.79.0)
if (/(?:^#|&)code=[0-9]{8}(?=&|$)/.test(location.hash))
  history.replaceState(null, '', location.pathname + '#' + location.hash.slice(1).split('&').filter(p => !p.startsWith('code=')).join('&'));
showView(location.hash.slice(1) || 'now', false);
startTransport();

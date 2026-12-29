---
name: Bug report
about: Something this stack did that it should not have done
labels: ["bug"]
---

<!--
Anything that breaks a security boundary or leaks the key goes to the
private channel in SECURITY.md first, not here.
Include the version, a minimal reproduction and just the relevant lines
from the failing service. Keep diagnostics archives private. Check the
excerpt yourself and remove credentials, private prompts and personal
data before posting. For a CUDA error, include the related kernel
messages from the same time if available.
-->

## Version
<!-- git rev-parse HEAD or the release tag; the proxy prints its version in
the journal banner, the cockpit shows its drift fingerprint. -->

## What happened, and what should have happened instead

## Reproduction
```
<!-- Smallest steps or command that reproduce the problem. Use placeholders
for credentials and a synthetic request for proxy issues. -->
```

## Evidence
```
<!-- A short, reviewed excerpt from the relevant logs. Do not attach
the full diagnostics archive. -->
```

## Your configuration
<!-- lane, target, context mode, tier, ports, anything hand-tuned in the
unit; the cockpit drift panel says what differs from the repo's recipe. -->

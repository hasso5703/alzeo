#!/usr/bin/env python3
"""A sign-in code for the cockpit: eight digits, valid once, for 10 minutes (accessibility, 2026-12-07).

A person who reads the cockpit with a screen reader copied the server's key, 48 characters, from a terminal into the
sign-in page. This gives a code to type there in its place: run it on the box (~/dgx-spark-qwen38/dashboard/cockpit-code.py), type the eight digits
it says. The code is kept hashed in the config folder (cockpit-codes, 0600), five at most, and the cockpit uses it up
when it signs someone in with it (cockpit.py, take_code). Nothing is printed but the code and how to use it.
"""
import fcntl
import hashlib
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

TTL_S = 600
KEEP = 5


def code_hash(code: str) -> str:
    """The same in cockpit.py (tests/test_cockpit_signin.py holds both equal)."""
    return hashlib.sha256(("alzeo cockpit sign-in code " + code).encode()).hexdigest()


def main() -> int:
    # as root, the code went to root's folder, which the cockpit never reads, or left a lock of root's that it cannot open
    # (second code review of v1.64.3): run as the cockpit's user, as dashboard/install-dashboard.sh is
    if os.geteuid() == 0:
        print("Run it as the user the cockpit runs as, without sudo: a code written as root signs nothing in.",
              file=sys.stderr)
        return 1
    cfg = Path(os.environ.get("COCKPIT_CONFIG_DIR") or Path.home() / ".config/qwen38")
    f, now, tmp = cfg / "cockpit-codes", time.time(), None
    code = f"{secrets.randbelow(10 ** 8):08d}"
    try:
        cfg.mkdir(parents=True, exist_ok=True)
        # the cockpit's lock (cockpit.py, codes_locked): one reader and writer of the codes at a time, so that a code it
        # uses up at this moment is not written back from a reading made before (review of v1.64.3)
        lock = os.open(cfg / "cockpit-codes.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            # a few seconds at most: the cockpit holds it some milliseconds, and a holder that hangs is said
            for _ in range(100):
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(0.05)
            else:
                raise OSError("another process holds the codes' lock (cockpit-codes.lock): try again")
            try:
                codes = json.loads(f.read_text()).get("codes", [])
            except (OSError, ValueError, AttributeError, TypeError):
                codes = []
            # entry by entry, as the cockpit reads them: one bad entry wiped every live code (second code review)
            live = []
            for c in codes if isinstance(codes, list) else []:
                try:
                    if isinstance(c, dict) and isinstance(c.get("h"), str) and float(c.get("exp", 0)) > now:
                        live.append(c)
                except (TypeError, ValueError):
                    continue
            codes = live
            codes = (codes + [{"h": code_hash(code), "exp": now + TTL_S}])[-KEEP:]
            fd, tmp = tempfile.mkstemp(prefix="cockpit-codes.", dir=cfg)
            with os.fdopen(fd, "w") as fh:
                json.dump({"codes": codes}, fh)
            os.replace(tmp, f)
            tmp = None
        finally:
            os.close(lock)
    except OSError as e:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        print(f"Could not write the code into {f}: {e}", file=sys.stderr)
        return 1
    print(f"Sign-in code for the cockpit: {code[:4]} {code[4:]}")
    print("Type it on the cockpit's sign-in page, in place of the API key. It works once, within 10 minutes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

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
import math
import os
import pwd
import re
import secrets
import sys
import tempfile
import time
from pathlib import Path

TTL_S = 600
KEEP = 5
UNIT = Path("/etc/systemd/system/qwen38-dashboard.service")

CODE_HASH = re.compile(r"[0-9a-f]{64}")


def code_entry_end(c, now: float):
    """The end of an entry of the codes file, which another hand may have written, or None when it is no live code: a
    hash of 64 hexadecimal digits (a lone surrogate in it killed every sign-in by code: seventh code review of v1.64.3)
    and an end that is a finite number to come (400 digits raised OverflowError: fifth). The same in cockpit.py and
    dashboard/cockpit-code.py (tests/test_cockpit_signin.py holds them equal)."""
    if not (isinstance(c, dict) and isinstance(c.get("h"), str) and CODE_HASH.fullmatch(c["h"])):
        return None
    exp = c.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None
    try:
        exp = float(exp)
    except OverflowError:
        return None
    return exp if math.isfinite(exp) and exp > now else None


def code_hash(code: str) -> str:
    """The same in cockpit.py (tests/test_cockpit_signin.py holds both equal)."""
    return hashlib.sha256(("alzeo cockpit sign-in code " + code).encode()).hexdigest()


def cockpit_user():
    """The user the installed cockpit runs as, its unit's User=; None without its unit."""
    try:
        m = re.search(r"(?m)^User=(\S+)\s*$", UNIT.read_text())
    except OSError:
        return None
    return m.group(1) if m else None


def folder_owner(cfg: Path):
    """The owner of the cockpit's config folder, None when there is none."""
    try:
        return cfg.stat().st_uid
    except OSError:
        return None


def main() -> int:
    named = os.environ.get("COCKPIT_CONFIG_DIR")
    cfg, me = Path(named or Path.home() / ".config/qwen38"), os.geteuid()
    # Written by the cockpit's own user, its unit's User=, in that user's folder: as root under sudo, the code went to
    # root's folder, which the cockpit never reads, or left a lock of root's in the user's, which it cannot open (second
    # code review of v1.64.3); root's folder can be there, root's own, on a box that once ran an install as root (third).
    # Root itself, on a box whose only login is root (ALLOW_ROOT=1, as dashboard/install-dashboard.sh allows), whose
    # cockpit runs as root and reads root's folder, is that user (third code review). A folder named by
    # COCKPIT_CONFIG_DIR is the caller's choice: the end of an install names the cockpit's.
    user = None if named else cockpit_user()
    try:
        name = pwd.getpwuid(me).pw_name
    except KeyError:
        name = str(me)
    if user is not None and user != name:
        print(f"Run it as {user}, the user the cockpit runs as, without sudo: a code written as {name} signs nothing in.",
              file=sys.stderr)
        return 1
    owner = folder_owner(cfg)
    if owner is None:
        print(f"No cockpit folder at {cfg}: run it on the box Alzeo is installed on, as the user the cockpit runs as.",
              file=sys.stderr)
        return 1
    if owner != me:
        print(f"Run it as the user the cockpit runs as, without sudo: {cfg} is not this user's cockpit folder, and a code"
              " written there would sign nothing in.", file=sys.stderr)
        return 1
    f, now, tmp = cfg / "cockpit-codes", time.time(), None
    code = f"{secrets.randbelow(10 ** 8):08d}"
    try:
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
            except Exception:       # any error reading it is no code (20,000 brackets deep: seventh code review of v1.64.3)
                codes = []
            # entry by entry, as the cockpit reads them: one bad entry wiped every live code (second code review)
            codes = [c for c in (codes if isinstance(codes, list) else []) if code_entry_end(c, now) is not None]
            # the five last drawn here; codes a signed-in page drew (by: page) are counted apart, and kept
            page = [c for c in codes if c.get("by") == "page"]
            codes = page + ([c for c in codes if c.get("by") != "page"] + [{"h": code_hash(code), "exp": now + TTL_S}])[-KEEP:]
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

"""One cockpit job's short reservation at its own keepalive proxy."""
from __future__ import annotations

import fcntl
import http.client
import json
import os
import re
import secrets
import stat
import time


class Gate:
    """Acquire immediately before the stop. Recheck before dispatch and release in finally."""

    def __init__(self, cp):
        self._cp = cp
        self._owner = None
        self._until = 0.0
        self._fd = None

    def _post(self, op, **args) -> int | None:
        # Direct loopback only. No environment proxy, redirection or cached operator key.
        cp = self._cp
        conn = None
        try:
            base = re.fullmatch(r"(https?)://(127\.0\.0\.1|\[::1\]|localhost):([0-9]{1,5})/?", cp.PROXY_BASE)
            if not base or not 1 <= int(base[3]) <= 65535:
                return None
            key = cp.api_key()
            if not key:
                return None
            host, port = ("::1" if base[2] == "[::1]" else "127.0.0.1"), int(base[3])
            if base[1] == "https":
                conn = http.client.HTTPSConnection(host, port, timeout=2, **cp.PROXY_TLS)
            else:
                conn = http.client.HTTPConnection(host, port, timeout=2)
            conn.request("POST", "/proxy/spark-gate", json.dumps({"op": op, **args}).encode(),
                         {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            with conn.getresponse() as r:
                if r.status != 200 or r.length is None or not 0 < r.length <= 512:
                    return None
                data = json.loads(r.read())
            if (isinstance(data, dict) and data.get("spark_gate_v1") == op and data.get("ok") is True
                    and type(data.get("busy")) is int and data["busy"] >= 0):
                return data["busy"]
        except (OSError, http.client.HTTPException, ValueError, TypeError, RecursionError):
            pass
        finally:
            if conn is not None:
                conn.close()
        return None

    def count(self) -> int | None:
        """Proxy work only, including holds, local reservations and System One branches. None if unknown."""
        return self._post("count")

    def acquire(self, expected_proxy_busy: int) -> bool:
        if self._owner is not None or type(expected_proxy_busy) is not int or expected_proxy_busy < 0:
            return False
        self._owner = secrets.token_hex(16)
        # Start our 30 s bound before the round trip, so a delayed answer cannot outlive the lease.
        self._until = time.monotonic() + 30
        busy = self._post("acquire", owner=self._owner, expected=expected_proxy_busy)
        if busy == expected_proxy_busy and time.monotonic() < self._until:
            return True
        self.release()          # the proxy might have acquired it and lost the reply
        return False

    def valid(self) -> bool:
        return (self._owner is not None and time.monotonic() < self._until
                and self._post("valid", owner=self._owner) is not None and time.monotonic() < self._until)

    def pin(self, expected: int) -> bool:
        """Turn this short reservation into a fence held through the local stop.

        The proxy must see the same locked file, the same owner and the expected
        count in one admission decision. An older or differently configured proxy
        cannot confirm the hand-off. Never unlink the inode while a peer uses it.
        """
        if self._owner is None or self._fd is not None or time.monotonic() >= self._until:
            return False
        try:
            path = self._cp.CONFIG_DIR / ".spark-stop.lock"
            flags = os.O_RDONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            self._fd = os.open(path, flags, 0o600)
            st = os.fstat(self._fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_nlink != 1:
                return False
            fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return self._post("pin", owner=self._owner, expected=expected,
                              file=[st.st_dev, st.st_ino]) == expected
        except OSError:
            return False

    def release(self) -> None:
        owner, self._owner = self._owner, None
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)
        if owner is not None:
            self._post("release", owner=owner)

"""One cockpit job's short reservation at its own keepalive proxy."""
from __future__ import annotations

import http.client
import json
import re
import secrets
import time


class Gate:
    """Acquire immediately before the stop. Recheck before dispatch and release in finally."""

    def __init__(self, cp):
        self._cp = cp
        self._owner = None
        self._until = 0.0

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

    def release(self) -> None:
        owner, self._owner = self._owner, None
        if owner is not None:
            self._post("release", owner=owner)

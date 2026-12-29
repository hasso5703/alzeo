"""One opt-in lane-control channel for each existing, directly paired Spark.

An outgoing request uses the proxy's pinned TLS client. The proxy receiving
it identifies the peer from the certificate, then forwards only this small
protocol to a same-user Linux socket. Only the local cockpit can grant
permission. There is no network listener here or change to pair.json.
"""
from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import os
from pathlib import Path
import socket
import struct
import threading
import urllib.error
import urllib.request

ROUTE = "/pair/cockpit/lanes/v1"
LIMIT = 32768
MAX_PEERS = 8


class Unavailable(Exception):
    def __init__(self, reason="offline"):
        super().__init__(reason)
        self.reason = reason


def address(path):
    # Abstract sockets disappear on exit, even if a cockpit is killed.
    tag = hashlib.sha256(os.fsencode(os.path.realpath(path))).hexdigest()[:32]
    return f"\0alzeo-pilot-1-{os.getuid()}-{tag}"


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate member")
    return result


def _number(_):
    raise ValueError("integers only")


def _decode(data):
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_number, parse_float=_number)
    if type(obj) is not dict:
        raise ValueError("expected an object")
    return obj


def _encode(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("ascii")


class Receiver:
    """Small, bounded local channel. Never started just by opening the tab."""

    def __init__(self, pair_file, handle):
        self._handle = handle
        self._limit = threading.BoundedSemaphore(12)
        self._stopped = threading.Event()
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.bind(address(pair_file))
            self._socket.listen(12)
            self._socket.settimeout(.5)
            self._thread = threading.Thread(target=self._serve, name="spark-pilot", daemon=True)
            self._thread.start()
        except BaseException:
            self._socket.close()
            raise

    def close(self):
        self._stopped.set()
        self._socket.close()
        if self._thread is not threading.current_thread():
            self._thread.join(1)

    def _serve(self):
        while not self._stopped.is_set():
            try:
                link, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            if not self._limit.acquire(False):
                link.close()
                continue
            try:
                threading.Thread(target=self._answer, args=(link,), daemon=True).start()
            except (OSError, RuntimeError):
                self._limit.release()
                link.close()

    def _answer(self, link):
        try:
            link.settimeout(3)
            _, uid, _ = struct.unpack("3i", link.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != os.getuid():
                return
            with link.makefile("rb") as stream:
                raw = stream.read(4097)
            if not raw or len(raw) > 4096 or self._stopped.is_set():
                return
            packet = _decode(raw)
            if set(packet) != {"peer", "pin", "request"}:
                return
            data = self._handle(packet["peer"], packet["pin"], packet["request"])
            answer = _encode(data)
            if len(answer) <= LIMIT:
                link.sendall(answer)
        except (OSError, ValueError, RecursionError, TypeError):
            return
        finally:
            link.close()
            self._limit.release()


def _module(source):
    # Load the repository copy, never a module chosen by a remote Spark.
    spec = importlib.util.spec_from_file_location("spark_pair_transport", source)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Links:
    def __init__(self, source, pair_file):
        self._mod = _module(source)
        self.path = Path(pair_file)
        self._mod.PAIR_FILE = str(self.path)
        self._mod.PAIR_DIR = str(self.path.parent / "pair")
        root = self.path.parent / "pair" / "identity"
        self._mod.PAIR_IDENTITY = tuple(str(root / p) for p in ("cert.pem", "key.pem"))
        self._lock = threading.Lock()
        self._stamp = self._conf = None

    def _read(self):
        # Reload on pair replacement or a certificate change. If a pair is
        # invalid, never use a previous connection as a fallback.
        with self._lock:
            try:
                def stamp(conf):
                    files = [self.path]
                    if conf and conf["peers"]:
                        files.extend(self._mod.PAIR_IDENTITY)
                        files.extend(p["cert_file"] for p in conf["peers"])
                    return tuple((s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size)
                                 for s in map(os.stat, files))

                try:
                    if self._conf and self._stamp == stamp(self._conf):
                        return self._conf
                except OSError:
                    pass
                self._conf = None
                original = stamp(None)
                if original[0][-1] > 1024 * 1024:
                    raise ValueError("large pair")
                conf = self._mod._pair_parse(self.path.read_text(encoding="utf-8"))
                before = stamp(conf)
                if conf["peers"]:
                    self._mod._pair_tls(conf)
                if before != stamp(conf) or before[:1] != original:
                    raise ValueError("pair changed")
                self._stamp, self._conf = before, conf
                return conf
            except (OSError, ValueError, TypeError, RecursionError) as e:
                self._conf = None
                raise Unavailable("unavailable") from e

    def peers(self):
        if not self.path.exists():
            return {}
        return {p["name"]: p["sha256"] for p in self._read()["peers"][:MAX_PEERS]}

    def call(self, name, pin, packet):
        peers = self._read()["peers"][:MAX_PEERS]
        peer = next((p for p in peers if p["name"] == name and p["sha256"] == pin), None)
        if peer is None:
            raise Unavailable("changed")
        data = _encode(packet)
        if len(data) > 2048:
            raise ValueError("large pilot request")
        req = urllib.request.Request(peer["proxy"].rstrip("/") + ROUTE, data=data,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with peer["list_opener"].open(req, timeout=5) as res:
                if res.status != 200 or res.headers.get_content_type() != "application/json":
                    raise Unavailable("invalid")
                answer = res.read(LIMIT + 1)
            if len(answer) > LIMIT:
                raise Unavailable("invalid")
            if self.peers().get(name) != pin:
                raise Unavailable("changed")
            return _decode(answer)
        except urllib.error.HTTPError as e:
            e.close()
            reasons = {400: "invalid", 403: "unsupported", 404: "unsupported", 409: "changed", 503: "unavailable"}
            raise Unavailable(reasons.get(e.code, "offline")) from e
        except (OSError, http.client.HTTPException, ValueError, RecursionError) as e:
            raise Unavailable() from e

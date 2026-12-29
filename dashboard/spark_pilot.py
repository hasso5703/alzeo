"""Multi-Spark beta: explicit, directional consent for existing direct pairs.

The browser talks only to its own authenticated cockpit. Neither a peer
address nor a cockpit, engine, SSH or certificate credential comes from it.
Each Spark owns its allow-list and revalidates the installed lane locally.
Consent and command receipts are in memory for this cockpit process only.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field

from spark_gate import Gate
from spark_lanes import text_units
from spark_jobs import ACTIVE, FINAL, REASONS, Halt, Jobs
from spark_transport import Links, Receiver, Unavailable

OFFER_LIFE = 300
APPROVAL_LIFE = 4 * 3600
CONTACT_LIFE = 90
FOLLOW_INTERVAL = 6
MAX_REQUESTS = 256
ID = re.compile(r"[a-f0-9]{32}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
REASON = frozenset(REASONS.values()) | {
    "no_approval", "unavailable", "failed", "timeout", "stop_failed",
    "start_failed", "cancelled", "invalid", "expired", "lost", "offline",
    "unverified", "declined",
}
STATES = {"pending", "denied", "expired", "connected"}


def _id():
    return secrets.token_hex(16)


def require(ok, reason="invalid"):
    if not ok:
        raise Halt(reason)


def token(value):
    return type(value) is str and ID.fullmatch(value) is not None


def count(value):
    return value is None or type(value) is int and 0 <= value <= 1_000_000


def keys(obj, names):
    return type(obj) is dict and obj.keys() == set(names.split())


def _request(command, units):
    require(type(command) is dict and type(command.get("op")) is str)
    op = command["op"]
    if op in ("poll", "offer", "release"):
        require(keys(command, "op"))
    elif op == "run":
        require(keys(command, "op id target revision interrupt"))
        require(type(command["target"]) is str and command["target"] in units)
        require(token(command["id"]) and token(command["revision"]))
        require(count(command["interrupt"]) and command["interrupt"] != 0)
    elif op == "cancel":
        require(keys(command, "op id") and token(command["id"]))
    else:
        raise Halt("invalid")
    return op


def _snapshot(data, cp):
    """Only transport the small, versioned set of facts this build knows."""
    require(keys(data, "version lane options job requests waiting proxy"))
    version = data["version"]
    require(type(version) is str and re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", version))
    units = text_units(cp)
    require(type(data["options"]) is list and len(data["options"]) <= len(units))
    seen = set()
    for opt in data["options"]:
        require(keys(opt, "unit target state revision reason"))
        unit, target = opt["unit"], opt["target"]
        require(type(unit) is str and unit in units and unit not in seen)
        seen.add(unit)
        require(target is None or (type(target) is str and target in cp.TARGET_PIN
                                   and cp.UNIT_OF_LANE.get(cp.target_lane(target)) == unit), "unsupported")
        require(type(opt["state"]) is str and opt["state"] in cp.lc.BUSY_STATES | {"stopped", "failed", "unknown"})
        require(opt["reason"] is None or type(opt["reason"]) is str and opt["reason"] in REASON)
        if opt["revision"] is not None:
            require(token(opt["revision"]) and opt["state"] == "stopped" and opt["reason"] is None)
    ready = {o["unit"] for o in data["options"] if o["state"] == "ready"}
    require(data["lane"] is None or (type(data["lane"]) is str and ready == {data["lane"]}))
    require(all(count(data[k]) for k in ("requests", "waiting", "proxy")))
    if data["waiting"] is not None:
        require(data["requests"] is not None and data["waiting"] <= data["requests"])
    job = data["job"]
    if job is not None:
        require(keys(job, "id target state reason elapsed interrupted stop own") and token(job["id"]))
        require(type(job["own"]) is bool)
        require(job["stop"] in (None, "accepted", "done"))
        require(type(job["target"]) is str and job["target"] in units)
        require(type(job["state"]) is str and job["state"] in ACTIVE | FINAL)
        require(job["reason"] is None or type(job["reason"]) is str and job["reason"] in REASON)
        require(count(job["elapsed"]) and job["elapsed"] is not None and count(job["interrupted"]))
    return data


@dataclass
class Access:
    nonce: str
    since: float
    state: str = "pending"
    marker: str = field(default_factory=_id)
    seen: float | None = None
    commands: dict = field(default_factory=dict)
    watch: str | None = None
    watching: bool = False

    def expire(self, now):
        if ((self.state == "pending" and now >= self.since + OFFER_LIFE)
                or (self.state == "connected" and now >= self.since + APPROVAL_LIFE)):
            self.state = "expired"

    def summary(self):
        # The nonce stays between the two cockpits. Only a short visual matching
        # code and the independent local marker enter the browser.
        return dict(state=self.state, marker=self.marker, code=self.nonce[:8].upper())


@dataclass
class Peer:
    name: str
    pin: str
    link: str = field(default_factory=_id)
    incoming: Access | None = None
    outgoing: Access | None = None
    sending: threading.Lock = field(default_factory=threading.Lock)


class Pilot:
    def __init__(self, cp, *, links=None, jobs=None, receiver=Receiver, clock=time.monotonic):
        self.cp = cp
        self.links = links
        self.jobs = jobs or Jobs(cp, Gate)
        self.receiver = receiver
        self.clock = clock
        self.lock = self.jobs.approval
        self.server = None
        self.local = None
        self.peers = {}
        self.units = text_units(cp)

    def _refresh(self):
        require(self.local is not None, "no_approval")
        try:
            direct = self.links.peers()
        except Unavailable:
            self.peers.clear()
            raise
        peers = {}
        for name, pin in direct.items():
            require(type(name) is str and NAME.fullmatch(name) and type(pin) is str
                    and re.fullmatch("[a-f0-9]{64}", pin))
            peer = self.peers.get(name)
            if not peer or peer.pin != pin:
                peer = Peer(name, pin)
            if peer.incoming:
                peer.incoming.expire(self.clock())
            # Only the receiving cockpit knows whether it approved an offer
            # while the controller tab was asleep. Let the next poll ask it.
            if peer.outgoing and peer.outgoing.state == "connected":
                peer.outgoing.expire(self.clock())
            peers[name] = peer
        self.peers = peers

    def _peer(self, name, link):
        self._refresh()
        p = self.peers.get(name)
        require(p and p.link == link, "changed")
        return p

    def _permitted(self, peer, access):
        with self.lock:
            if not self.local:
                return False
            if peer is None:
                return self.local is access
            try:
                self._refresh()
            except (Unavailable, Halt):
                return False
            return (self.peers.get(peer.name) is peer and peer.incoming is access
                    and access.state == "connected" and access.seen is not None
                    and self.clock() - access.seen < CONTACT_LIFE)

    def _operate(self, peer, access, command):
        op = command["op"]
        if op == "run":
            # Never repeat a command after an uncertain network reply. A receipt
            # lives for the full approval. On exhaustion, renew consent.
            ident = command["id"]
            prior = access.commands.get(ident)
            if prior is not None:
                require(prior == command, "conflict")
                return
            if len(access.commands) >= MAX_REQUESTS:
                # A second tab cannot expire the last accepted change mid-switch.
                require(self.jobs.active_owner() != access.marker, "busy")
                if peer:
                    access.state = "expired"
                else:
                    self.local = Access(_id(), self.clock(), "connected")
                raise Halt("expired")
            self.jobs.start(access.marker, ident, command["target"], command["revision"],
                            command["interrupt"], lambda: self._permitted(peer, access),
                            (lambda t: access.seen is not None and access.seen > t) if peer else None)
            access.commands[ident] = dict(command)
        elif op == "cancel":
            self.jobs.cancel(access.marker, command["id"], local=peer is None)

    def receive(self, name, pin, packet):
        """One message from the proxy, already labelled by the paired listener."""
        try:
            require(keys(packet, "v nonce body") and type(packet["v"]) is int and packet["v"] == 1)
            nonce = packet["nonce"]
            require(token(nonce) and type(name) is str and type(pin) is str)
            command = packet["body"]
            op = _request(command, self.units)
            with self.lock:
                self._refresh()
                peer = self.peers.get(name)
                require(peer and peer.pin == pin, "changed")
                access = peer.incoming
                if op == "offer" and (not access or access.nonce != nonce):
                    access = peer.incoming = Access(nonce, self.clock())
                if access is None or access.nonce != nonce:
                    return {"status": "expired"}
                if op == "release":
                    access.state = "denied"
                if access.state != "connected":
                    return {"status": access.state}
                access.seen = self.clock()
                self._operate(peer, access, command)
                try:
                    return {"status": "connected", "data": _snapshot(self.jobs.snapshot(access.marker), self.cp)}
                except Exception:
                    return {"error": "unverified"}
        except (Halt, Unavailable) as exc:
            return {"error": exc.reason}
        except Exception:
            return {"error": "unavailable"}

    def status(self):
        with self.lock:
            if not self.local:
                return {"enabled": False}
            try:
                self._refresh()
                error = None
            except (Halt, Unavailable) as exc:
                self.peers.clear()
                error = exc.reason
            owner = self.jobs.active_owner()
            rows = [dict(name=p.name, link=p.link,
                         incoming=dict(p.incoming.summary(), changing=owner == p.incoming.marker) if p.incoming else None,
                         outgoing=p.outgoing.summary() if p.outgoing else None) for p in self.peers.values()]
            try:
                local = _snapshot(self.jobs.snapshot(), self.cp)
            except Exception:
                local = None  # The operator must still be able to revoke consent.
            return dict(enabled=True, marker=self.local.marker, peers=rows, pair_error=error, local=local)

    def _follow(self, peer, access):
        """Keep an accepted change in contact if the operator locks the phone.

        Read only. No command is resent, even on a timeout. Losing the pair,
        a restart or withdrawal of permission still ends the contact.
        """
        while True:
            time.sleep(FOLLOW_INTERVAL)
            with self.lock:
                if (not self.local or self.peers.get(peer.name) is not peer
                        or peer.outgoing is not access or access.state != "connected"
                        or access.watch is None or access.seen is None
                        or self.clock() - access.seen >= CONTACT_LIFE):
                    access.watching = False
                    return
                if self.clock() - access.seen < FOLLOW_INTERVAL:
                    continue
            try:
                self._exchange(peer, access.marker, {"op": "poll"})
            except (Halt, Unavailable):
                pass  # The receiving cockpit enforces its own contact timeout.

    def _track(self, peer, access, job):
        access.seen = self.clock()
        if job is None or not job["own"] or job["state"] not in ACTIVE:
            access.watch = None
        else:
            # A poll can be our first receipt after a lost response. Only
            # follow a job owned by this grant and never repeat the command.
            access.watch = job["id"]
            if not access.watching:
                worker = threading.Thread(target=self._follow, args=(peer, access),
                                          name="spark-contact", daemon=True)
                worker.start()
                access.watching = True

    def _exchange(self, peer, marker, command):
        # Serialize requests for this one Spark. Network I/O never takes the
        # shared lock, so the operator can still act on the others.
        if not peer.sending.acquire(timeout=0 if command["op"] == "poll" else 5):
            raise Halt("busy")
        sent = False
        try:
            with self.lock:
                require(self._peer(peer.name, peer.link) is peer, "changed")
                if command["op"] == "offer":
                    require(peer.outgoing is None or peer.outgoing.state in ("pending", "denied", "expired"), "busy")
                    if not peer.outgoing or peer.outgoing.state != "pending":
                        peer.outgoing = Access(_id(), self.clock())
                access = peer.outgoing
                require(access and (command["op"] == "offer" or marker == access.marker), "changed")
                if command["op"] in ("run", "cancel"):
                    require(access.state == "connected", "no_approval")
                if command["op"] == "release":
                    access.state = "releasing"
                else:
                    require(access.state != "releasing", "no_approval")
            sent = command["op"] in ("run", "cancel")
            reply = self.links.call(peer.name, peer.pin, {"v": 1, "nonce": access.nonce, "body": command})
            with self.lock:
                require(self._peer(peer.name, peer.link) is peer, "changed")
                require(peer.outgoing is access, "changed")
                if keys(reply, "error"):
                    require(type(reply["error"]) is str and reply["error"] in REASON)
                    if reply["error"] == "expired":
                        access.state = "expired"
                    sent = False  # A validated refusal is definitive.
                    raise Halt(reply["error"])
                if command["op"] == "release":
                    require(reply in ({"status": "denied"}, {"status": "expired"}))
                    peer.outgoing = None
                    return {"status": "released"}
                require(type(reply) is dict and type(reply.get("status")) is str and reply["status"] in STATES)
                if reply["status"] == "connected":
                    require(keys(reply, "status data"))
                    _snapshot(reply["data"], self.cp)
                    self._track(peer, access, reply["data"]["job"])
                    if access.state == "pending":
                        access.since = self.clock()
                else:
                    require(keys(reply, "status"))
                access.state = reply["status"]
                return reply
        except Exception as exc:
            # A lost or invalid acknowledgement cannot prove that the remote
            # change was refused. Never send the command again on our own.
            if sent:
                raise Halt("unverified") from exc
            raise
        finally:
            peer.sending.release()

    def _enable(self):
        with self.lock:
            require(not self.cp.DRY_RUN, "unsupported")
            if self.local is None:
                if self.links is None:
                    self.links = Links(self.cp.REPO_DIR / "servers/keepalive-proxy.py",
                                       self.cp.CONFIG_DIR / "pair.json")
                self.server = self.receiver(self.links.path, self.receive)
                self.local = Access(_id(), self.clock(), "connected")

    def close(self):
        with self.lock:
            server = self.server
            self.server = self.local = None
            self.peers.clear()
        if server:
            server.close()

    def _handle(self, req):
        require(type(req) is dict and type(req.get("op")) is str)
        op = req["op"]
        if op == "enable":
            require(keys(req, "op"))
            self._enable()
            return {"status": "enabled"}
        if op == "disable":
            require(keys(req, "op"))
            self.close()
            return {"status": "disabled"}
        if op == "local":
            require(keys(req, "op marker body"))
            kind = _request(req["body"], self.units)
            require(kind in ("run", "cancel"))
            with self.lock:
                require(self.local and self.local.marker == req["marker"], "changed")
                self._operate(None, self.local, req["body"])
                return {"status": "local"}
        require(keys(req, "op name link marker body"))
        require(type(req["name"]) is str and token(req["link"]))
        with self.lock:
            peer = self._peer(req["name"], req["link"])
            if op in ("approve", "deny"):
                a = peer.incoming
                require(req["body"] is None and a and req["marker"] == a.marker, "changed")
                if op == "approve":
                    if a.state == "connected":
                        return {"status": a.state}
                    require(a.state == "pending", "expired")
                    a.state, a.since = "connected", self.clock()
                else:
                    a.state = "denied"
                return {"status": a.state}
            require(op == "remote")
            kind = _request(req["body"], self.units)
            require(req["marker"] is None if kind == "offer" else token(req["marker"]))
        return self._exchange(peer, req["marker"], req["body"])

    def handle(self, req):
        try:
            return self._handle(req)
        except (Halt, Unavailable) as exc:
            return {"error": exc.reason}
        except Exception:
            return {"error": "unavailable"}

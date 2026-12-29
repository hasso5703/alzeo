"""An in-memory cockpit, unit manager and queue for Multi-Spark tests."""
import hashlib
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from test_spark_lanes import cockpit, put, UNITS
from spark_jobs import Jobs
from spark_pilot import Pilot
from spark_transport import Unavailable


def pin(name):
    return hashlib.sha256(name.encode("ascii")).hexdigest()


def wait_until(check, seconds=4):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        result = check()
        if result:
            return result
        time.sleep(.005)
    raise AssertionError("timed out waiting for fixture")


def model(cp, unit):
    return next(k for k, v in cp.UNIT_OF_LANE.items() if v == unit)


def settle(cp):
    for sample in cp.STATE.values():
        sample["ts"] = time.time()


class Gate:
    def __init__(self, cp):
        self.cp = cp

    def count(self):
        return self.cp.proxy

    def acquire(self, n):
        if self.cp.proxy != n or self.cp.held or self.cp.refuse:
            return False
        self.cp.held = True
        return True

    def valid(self):
        return self.cp.held and self.cp.valid

    def pin(self, expected):
        return self.count() == expected and self.valid()

    def release(self):
        assert self.cp.held
        self.cp.held = False


def fake_counts(cp, unit, **kwargs):
    return dict(total=cp.count, running=cp.count, waiting=0 if cp.count is not None else None,
                error=None if cp.count is not None else "counts_unknown")


def machine(*names, active=None):
    cp = cockpit()
    cp.VERSION = "1.73.12"
    cp.DRY_RUN = False
    cp.JOBS_MUTEX = threading.Lock()
    cp.JOBS, cp.calls = {}, []
    cp.count = cp.proxy = 0
    cp.held = cp.refuse = False
    cp.valid = True
    cp.fail = cp.skip = cp.deny = None
    cp.after = lambda u, v: None

    def start_action(name, params, origin):
        unit, verb = params["unit"], params["verb"]
        assert name == "unit" and origin == "multi-spark"
        assert set(params) == {"unit", "verb"} and (verb == "stop") == cp.held
        if verb == cp.deny:
            return 409, {"error": "busy"}
        cp.calls.append((unit, verb))
        uid = str(len(cp.calls))
        cp.JOBS[uid] = SimpleNamespace(status="failed" if cp.fail == verb else "done")
        if cp.fail != verb and cp.skip != verb:
            if verb == "stop":
                cp.count = cp.proxy = 0
            put(cp, model(cp, unit), "stopped" if verb == "stop" else "ready")
            settle(cp)
        cp.after(unit, verb)
        return 202, {"job": uid, "argv": ["private"], "dry_run": False}

    cp.start_action = start_action
    for lane in names:
        put(cp, lane, "ready" if lane == active else "stopped")
    settle(cp)
    return cp


class Wire:
    path = None

    def __init__(self, name, all_boxes):
        self.name = name
        self.all_boxes = all_boxes
        self.direct = {}
        self.offline = False
        self.drop = False

    def peers(self):
        return self.direct.copy()

    def call(self, name, fingerprint, packet):
        if self.offline or self.direct[name] != fingerprint:
            raise Unavailable()
        receiver = self.all_boxes[name].pilot
        if not receiver.server:
            raise Unavailable("unavailable")
        result = receiver.receive(self.name, pin(self.name), packet)
        if self.drop:
            raise Unavailable()
        return result


class Box:
    def __init__(self, name, network, cp, links=None, receiver=None):
        self.cp = cp
        self.links = links or Wire(name, network)
        self.jobs = Jobs(cp, Gate, sleep=lambda _: time.sleep(.01))
        self.pilot = Pilot(cp, links=self.links, jobs=self.jobs,
                           receiver=receiver or (lambda path, fn: SimpleNamespace(close=lambda: None)))
        network[name] = self
        self.name = name

    def enable(self):
        assert self.pilot.handle({"op": "enable"}) == {"status": "enabled"}

    def peer(self, other):
        return next(v for v in self.pilot.status()["peers"] if v["name"] == other)

    def send(self, other, op="poll", **args):
        p = self.peer(other)
        out = p["outgoing"]
        return self.pilot.handle(dict(op="remote", name=other, link=p["link"],
                                      marker=out["marker"] if out and op != "offer" else None,
                                      body=dict(op=op, **args)))

    def decide(self, other, op="approve"):
        p = self.peer(other)
        return self.pilot.handle(dict(op=op, name=other, link=p["link"], marker=p["incoming"]["marker"], body=None))

    def local(self, op, **args):
        return self.pilot.handle({"op": "local", "marker": self.pilot.status()["marker"],
                                  "body": dict(op=op, **args)})

    def accept(self, worker):
        assert self.send(worker.name, "offer") == {"status": "pending"}
        assert self.peer(worker.name)["outgoing"]["code"] == worker.peer(self.name)["incoming"]["code"]
        assert worker.decide(self.name) == {"status": "connected"}
        return self.send(worker.name)["data"]

    def done(self):
        assert self.jobs.worker is not None
        self.jobs.worker.join(3)
        assert not self.jobs.worker.is_alive()
        return self.jobs.latest.summary(self.jobs.clock())

    def close(self):
        self.pilot.close()
        if self.jobs.worker:
            self.jobs.worker.join(2)


def request(data, lane, ident="a" * 32, interrupt=None):
    unit = UNITS[lane]
    row = next(r for r in data["options"] if r["unit"] == unit)
    assert row["revision"], row
    return dict(id=ident, target=unit, revision=row["revision"], interrupt=interrupt)


def mock_counts():
    return patch("spark_lanes.counts", side_effect=fake_counts)

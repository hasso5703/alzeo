"""An explicitly approved lane change on the Spark that owns the GPU.

Reuse the local cockpit's checks and its ordinary unit jobs. There is no
remote argv, target download, edit, auto-retry, or implicit stop of a
companion service. The peer API returns enums and counters only.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass

import spark_lanes as lanes

ACTIVE = {"checking", "waiting", "stopping", "starting", "verifying"}
FINAL = {"ready", "blocked", "cancelled", "expired", "failed"}
MAX_WAIT = 1800
MAX_BOOT = 3600
MAX_STOP = 180
MAX_DRAIN = 90

# Map local, potentially changing cockpit decisions to a small public set.
REASONS = {
    "engine_busy": "busy", "job_busy": "busy", "installer_busy": "busy",
    "engine_conflict": "conflict", "side_busy": "side_busy",
    "insufficient_room": "memory", "room_unknown": "memory_unknown",
    "state_stale": "stale", "state_unknown": "stale", "state_changed": "changed",
    "target_changed": "changed", "target_unknown": "unsupported",
    "unknown_unit": "not_installed", "unit_unavailable": "not_installed",
    "not_startable": "not_installed", "not_ready": "not_ready", "not_stopped": "busy",
    "unsupported_box": "unsupported", "pending_update": "pending",
    "requests_busy": "busy", "requests_changed": "changed",
    "counts_unknown": "no_metrics", "counts_stale": "no_metrics", "counts_invalid": "no_metrics",
    "engine_failed": "failed", "blocked": "blocked",
}


class Halt(Exception):
    def __init__(self, reason, state="blocked"):
        self.reason, self.state = reason, state
        super().__init__(reason)


@dataclass
class Change:
    owner: str
    id: str
    target: str
    revision: str
    interrupt: int | None
    created: float
    state: str = "checking"
    reason: str | None = None
    ended: float | None = None
    interrupted: int | None = None
    stop: str | None = None

    def summary(self, now):
        return dict(id=self.id, target=self.target, state=self.state, reason=self.reason,
                    elapsed=max(0, int((self.ended if self.ended is not None else now) - self.created)),
                    interrupted=self.interrupted, stop=self.stop)


def digest(parts):
    data = json.dumps(parts, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(data).hexdigest()[:32]


def _config(engine):
    # The raw model ID of a private checkpoint never leaves this process.
    return digest([engine.get(k) for k in ("model", "target", "nano", "muse")])


def _options(cp):
    view = lanes._View(cp, None)
    rows = [r for unit in view.lanes if (r := view.row(unit)) is not None]
    try:
        serving = view.current
        current = view.activation(serving) if serving is not None else None
    except (lanes.Refused, KeyError, TypeError, AttributeError):
        serving, current = None, False
    # A local job can prevent a switch without affecting the running model.
    can_change = current is None or any(r["unit"] == serving and r["action"] == "unit.stop" for r in rows)
    options = []
    for row in rows:
        unit = row["unit"]
        reason = REASONS.get(row["error"], "blocked") if row["error"] else None
        revision = None
        if row["available"] and can_change and unit != serving:
            revision = digest([current, unit, _config(view.engine(unit))])
            reason = None
        options.append(dict(unit=unit, target=row["target"], state=row["state"],
                            revision=revision, reason=reason))
    return serving, current, options


class Jobs:
    """One change at a time, independent of how many controllers are paired."""

    def __init__(self, cp, gate_factory, *, clock=time.monotonic, sleep=time.sleep):
        self.cp, self.gate_factory = cp, gate_factory
        self.clock, self.sleep = clock, sleep
        # Shared with the pilot. Order is approval -> lock, never the reverse.
        self.approval = threading.RLock()
        self.lock = threading.Lock()
        self.io = threading.Lock()
        self.latest = None
        self.permitted = None
        self.reading = False
        self.sample = None
        self.worker = None

    def _record(self, change, state, reason=None):
        with self.lock:
            if change.state in FINAL:
                return
            if change.stop is not None and state == "blocked":
                state = "failed"  # The previous model may already have stopped.
            change.state, change.reason = state, reason
            if state in FINAL:
                change.ended = self.clock()
                self.permitted = None

    def _check(self, change):
        with self.lock:
            if change.state in FINAL or change is not self.latest:
                raise Halt("cancelled", "cancelled")
            check = self.permitted
        # The pilot has a separate lock. Never call it while holding ours.
        if not check():
            raise Halt("no_approval", "expired")

    def _counts(self, unit, activation, gate):
        start = self.clock()
        data = lanes.counts(self.cp, unit)
        proxy = gate.count()
        if self.clock() - start > 5:
            data, proxy = {"total": None, "waiting": None}, None
        result = dict(requests=data["total"], waiting=data["waiting"], proxy=proxy)
        with self.lock:
            self.sample = (activation, start, result)
        return result

    def _sample(self, unit, activation):
        try:
            if self.io.acquire(blocking=False):
                try:
                    self._counts(unit, activation, self.gate_factory(self.cp))
                finally:
                    self.io.release()
        finally:
            with self.lock:
                self.reading = False

    def active_owner(self):
        with self.lock:
            return self.latest.owner if self.latest and self.latest.state in ACTIVE else None

    def snapshot(self, owner=None):
        serving, activation, options = _options(self.cp)
        values = dict(requests=None, waiting=None, proxy=None)
        with self.lock:
            now = self.clock()
            current = self.latest.summary(now) if self.latest else None
            if current is not None:
                current["own"] = owner is None or self.latest.owner == owner
            age = None
            if serving and self.sample and self.sample[0] == activation:
                age = now - self.sample[1]
                if age < 6:
                    values = self.sample[2]
            if serving and not self.reading and (age is None or age >= 2):
                self.reading = True
                try:
                    threading.Thread(target=self._sample, args=(serving, activation),
                                     name="spark-counts", daemon=True).start()
                except (RuntimeError, OSError):
                    self.reading = False
        return dict(version=self.cp.VERSION, lane=serving, options=options, job=current, **values)

    def start(self, owner, ident, target, revision, interrupt, permitted, contact=None):
        """The caller authenticates and de-duplicates the command before entry."""
        if self.cp.DRY_RUN:
            raise Halt("unsupported")
        if interrupt is not None and (type(interrupt) is not int or interrupt <= 0):
            raise Halt("invalid")
        with self.lock:
            if self.worker and self.worker.is_alive():
                raise Halt("busy")
            change = Change(owner, ident, target, revision, interrupt, self.clock())
            self.latest, self.permitted = change, permitted
            try:
                self.worker = threading.Thread(target=self._run, args=(change, contact),
                                               name="spark-change", daemon=True)
                self.worker.start()
            except (OSError, RuntimeError):
                self.latest, self.permitted = None, None
                raise Halt("unavailable") from None

    def cancel(self, owner, ident, *, local=False):
        with self.lock:
            c = self.latest
            if not (c and (local or c.owner == owner) and c.id == ident):
                raise Halt("changed")
            if c.state == "cancelled":
                return
            if c.state not in ("checking", "waiting"):
                raise Halt("changed")
            c.ended, c.state, c.reason = self.clock(), "cancelled", "cancelled"
            self.permitted = None

    def _commit(self, change, state):
        self._check(change)
        with self.lock:
            if change is not self.latest or change.state not in ("waiting", "checking", "stopping"):
                raise Halt("cancelled", "cancelled")
            change.state = state

    def _plan(self, change):
        serving, _, options = _options(self.cp)
        row = next((r for r in options if r["unit"] == change.target), None)
        if not row:
            raise Halt("not_installed")
        if not row["revision"] or row["revision"] != change.revision:
            raise Halt(row["reason"] or "changed")
        return serving

    def _wait_for_stop_result(self, unit):
        # A failed systemctl client can leave a stop queued or running in
        # systemd. The sampler may still predate the attempt. Read both
        # properties together, including the empty Job, before unpinning.
        # This worker holds no cockpit locks and will never start a successor.
        delay = .5
        while True:
            try:
                raw = self.cp.run(["systemctl", "show", unit, "--all", "-p", "ActiveState,Job"], timeout=3)
                props = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
                if (getattr(raw, "ok", True) and props.get("Job") == ""
                        and props.get("ActiveState") in ("inactive", "failed", "active")):
                    return
            except (OSError, UnicodeError):
                pass
            self.sleep(delay)
            delay = min(5, delay * 2)

    def _action(self, change, spec, *, stopping=False):
        # Linearize against revoke, disable and disconnect after all gate I/O.
        # Release the pilot lock as soon as the local scheduler accepts or refuses.
        with self.approval:
            self._commit(change, "stopping" if stopping else "starting")
            code, result = self.cp.start_action(**spec, origin="multi-spark")
        why = "stop_failed" if stopping else "start_failed"
        if code != 202:
            raise Halt("busy" if result.get("error") == "busy" else "blocked")
        if not result.get("job") or result.get("dry_run"):
            raise Halt(why, "failed")
        if stopping:
            with self.lock:
                change.stop = "accepted"
                change.interrupted = change.interrupt
        deadline = self.clock() + (MAX_STOP if stopping else MAX_BOOT)
        timed_out = False
        while True:
            with self.cp.JOBS_MUTEX:
                current = self.cp.JOBS.get(result["job"])
                state = current.status if current else None
            expired = timed_out or self.clock() >= deadline
            if stopping and state not in ("running", "done"):
                reason = "timeout" if expired else why
                self._record(change, "failed", reason)
                self._wait_for_stop_result(spec["params"]["unit"])
                raise Halt(reason, "failed")
            if expired:
                # A waiter timing out cannot cancel a queued unit.stop. Keep the
                # admission pin until the worker ends, but never start its successor.
                if not stopping or state != "running":
                    raise Halt("timeout", "failed")
                if not timed_out:
                    self._record(change, "failed", "timeout")
                    timed_out = True
            if state == "done":
                return
            if state != "running":
                raise Halt(why, "failed")
            self.sleep(.5)

    def _wait_for_room(self, change, old, target_config):
        deadline = self.clock() + MAX_DRAIN
        last = "not_ready"
        while self.clock() < deadline:
            self._check(change)
            view = lanes._View(self.cp, None)
            try:
                if view.current not in (old, None):
                    raise Halt("conflict")
                if view.current is None and not self.cp.JOB_LOCK.locked():
                    row = view.row(change.target)
                    if row and row["action"] == "unit.start":
                        if _config(view.engine(change.target)) != target_config:
                            raise Halt("changed")
                        return
                    if row:
                        last = REASONS.get(row["error"], "not_ready")
                        if row["error"] in ("pending_update", "not_startable", "side_busy", "engine_failed"):
                            raise Halt(last)
            except (lanes.Refused, KeyError) as exc:
                if str(exc) == "engine_conflict":
                    raise Halt("conflict", "failed") from exc
                # The lifecycle, unit and memory samplers tick independently.
            self.sleep(1)
        raise Halt(last, "failed")

    def _stop(self, change, old, target_config, contact):
        gate = self.gate_factory(self.cp)
        expected = change.interrupt or 0
        # The engine's work includes the proxy's. Never add those counts.
        deadline = change.created + (MAX_WAIT if change.interrupt is None else 20)
        waited, idle_since = False, None
        while self.clock() < deadline:
            self._check(change)
            acquired_at = None
            try:
                if self._plan(change) != old:
                    raise Halt("changed")
                activation = lanes._View(self.cp, None).activation(old)
                with self.io:
                    reading = self._counts(old, activation, gate)
                if reading["requests"] != expected or reading["proxy"] != expected:
                    if reading["requests"] is None or reading["proxy"] is None:
                        raise Halt("no_metrics")
                    raise Halt("changed" if change.interrupt else "busy")
                # After waiting, require a new poll from that controller once
                # idle. A queue must not run unattended after a lost connection.
                if waited and contact:
                    if idle_since is None:
                        idle_since = self.clock()
                    if not contact(idle_since):
                        self._record(change, "waiting")
                        self.sleep(1)
                        continue
                self._record(change, "checking")
                lanes.preflight(self.cp, change.target, replacing=old)
                if self._plan(change) != old:
                    raise Halt("changed")
                if not gate.acquire(expected):
                    raise Halt("changed" if change.interrupt else "busy")
                acquired_at = self.clock()
                with self.io:
                    stop = lanes.resolve(self.cp, old, "unit.stop", interrupt_count=change.interrupt)
                if self._plan(change) != old or self.clock() >= deadline:
                    raise Halt("changed")
            except (Halt, lanes.Refused) as exc:
                if isinstance(exc, lanes.Refused) and str(exc) not in (
                        "job_busy", "installer_busy", "room_unknown", "state_stale",
                        "requests_busy", "counts_unknown", "counts_stale"):
                    raise
                reason = exc.reason if isinstance(exc, Halt) else REASONS[str(exc)]
                if change.interrupt or reason not in ("busy", "stale", "memory_unknown", "no_metrics"):
                    raise
                waited, idle_since = True, None
                self._record(change, "waiting", reason)
            else:
                # A refusal at or after dispatch must never repeat the stop.
                if not gate.pin(expected) or self.clock() >= deadline:
                    raise Halt("changed")
                self._action(change, stop, stopping=True)
                with self.lock:
                    change.stop = "done"
                break
            finally:
                if acquired_at is not None:
                    gate.release()
            self.sleep(2 if acquired_at is None else max(0, acquired_at + 2 - self.clock()))
        else:
            raise Halt("timeout", "expired")
        self._wait_for_room(change, old, target_config)

    def _verify(self, change, target_config):
        started = self.clock()
        deadline = started + MAX_BOOT
        # The two samplers can still show the old stopped state just after
        # systemd accepted a start. Wait for fresh readings from both.
        grace = max(15, 2 * max(self.cp.PERIODS[n] for n in ("units", "lifecycle")))
        while self.clock() < deadline:
            view = lanes._View(self.cp, None)
            try:
                active = view.current
                if active and active != change.target:
                    raise Halt("conflict", "failed")
                engine = view.engine(change.target)
                if engine and engine.get("state") in ("failed", "wedged", "orphan"):
                    raise Halt("start_failed", "failed")
                if (engine and engine.get("state") == "stopped" and self.clock() - started >= grace
                        and all(view.now - view.samples[k]["ts"] < grace for k in ("units", "lifecycle"))):
                    raise Halt("start_failed", "failed")
                if active == change.target and engine and engine.get("state") == "ready":
                    activation = view.activation(change.target)
                    if _config(engine) != target_config:
                        raise Halt("changed", "failed")
                    if (self.cp.unit_invocation(active) == activation[2]
                            and lanes._View(self.cp, None).activation(active) == activation):
                        self._record(change, "ready")
                        return
            except (lanes.Refused, KeyError) as exc:
                if str(exc) == "engine_conflict":
                    raise Halt("conflict", "failed") from exc
            self.sleep(1)
        raise Halt("timeout", "failed")

    def _run(self, change, contact):
        try:
            self._check(change)
            old = self._plan(change)
            view = lanes._View(self.cp, None)
            config = _config(view.engine(change.target))
            if old:
                self._stop(change, old, config, contact)
            elif change.interrupt is not None:
                raise Halt("changed")
            start = lanes.resolve(self.cp, change.target, "unit.start")
            if _config(lanes._View(self.cp, None).engine(change.target)) != config:
                raise Halt("changed")
            if not old and self._plan(change) is not None:
                raise Halt("changed")
            self._action(change, start)
            self._record(change, "verifying")
            self._verify(change, config)
        except Halt as exc:
            self._record(change, exc.state, exc.reason)
        except lanes.Refused as exc:
            self._record(change, "blocked", REASONS.get(str(exc), "blocked"))
        except Exception:
            # No exception text, process output, host or file names over the pair.
            self._record(change, "failed", "unavailable")

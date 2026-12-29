"""Read local text lanes and resolve a single cockpit action, without running it.

Pass the already running cockpit module. Importing another cockpit would create
a second state store and could touch its configuration. Inventory uses existing
samples only. A start preflight probes just the selected installed lane. An
interrupt always asks the engine again, even after an explicit confirmation.
"""

import http.client
import ipaddress
import json
import re
import threading
import time
import urllib.parse
from decimal import Decimal
from functools import cached_property


class Refused(ValueError):
    """The first argument is a stable code. No raw collector errors cross this API."""


def _check(ok, code):
    if not ok:
        raise Refused(code)


def _engines(cp):
    # lc.TEXT_UNITS is SGLang only. Use the same families as collect_engine_metrics.
    groups = (("sglang", cp.lc.TEXT_UNITS), ("vllm", cp.VLLM_UNITS),
              ("llamacpp", cp.LLAMACPP_LANES), ("tensorfold", cp.TENSORFOLD_LANES),
              ("ds4", cp.DS4_LANES))
    return {unit: engine for engine, units in groups for unit in units
            if unit in cp.lc.ENGINE_UNITS}


def _lanes(cp):
    engines = _engines(cp)
    allowed = cp.ACTIONS["unit"]["params"]["unit"]
    lanes = {unit: lane for lane, unit in cp.UNIT_OF_LANE.items()
             if unit in engines and unit in allowed}
    first = ("27b", "mistral-5-nano")
    return dict(sorted(lanes.items(), key=lambda p: first.index(p[1]) if p[1] in first else len(first)))


def text_units(cp):
    return set(_lanes(cp))


def _recent(ts, now, limit):
    return (type(ts) in (float, int) and type(now) in (float, int)
            and ts > 0 and now >= ts and now - ts <= limit)


class _View:
    """The samplers replace wrappers atomically. Never hold a lock across I/O."""

    def __init__(self, cp, now):
        self.cp = cp
        self.lanes = _lanes(cp)
        with cp.STATE_LOCK:
            self.samples = {k: cp.STATE.get(k) for k in (
                "lifecycle", "units", "machine", "room", "lanes_startable",
                "pending", "speech", "update")}
        with cp.LIFE_LOCK:
            self.states = dict(cp.LIFE["states"])
            self.enter = dict(cp.LIFE["enter"])
            self.ready_runs = cp.LIFE.get("ready_runs", {}).copy()
        self.now = time.time() if now is None else now

    def data(self, name):
        wrap = self.samples[name]
        _check(isinstance(wrap, dict), "state_unknown")
        # Same staleness threshold as base.js. A future sample is not fresh.
        _check(_recent(wrap.get("ts"), self.now, 3 * self.cp.PERIODS[name] + 3), "state_stale")
        data = wrap.get("data")
        _check(isinstance(data, dict) and "error" not in data and data.get("node_id", "local") == "local",
               "state_unknown")
        return data

    def unit(self, unit):
        row = self.data("units")["units"].get(unit)
        _check(isinstance(row, dict) and row.get("enabled") not in (None, "?")
               and row.get("active") not in ("?", "", None), "state_unknown")
        return row

    def engine(self, unit):
        engine = self.data("lifecycle")["engines"].get(unit)
        sys = self.unit(unit)
        if sys["enabled"] == "":
            _check(sys["active"] == "inactive" and self.states.get(unit) in (None, "stopped")
                   and (engine is None or engine.get("state") == "stopped"), "state_changed")
            return None
        _check(isinstance(engine, dict), "state_unknown")
        state = engine.get("state")
        _check(state in self.cp.lc.BUSY_STATES | {"stopped", "failed"}, "state_unknown")
        _check(self.states.get(unit) == state, "state_changed")
        if state in ("ready", "stopped", "failed"):
            expected = {"ready": "active", "stopped": "inactive", "failed": "failed"}[state]
            _check(sys["active"] == expected and not engine.get("restarting"), "state_changed")
        return engine

    @cached_property
    def current(self):
        # A missing unit in LIFE can also mean the collector never finished.
        # Check the units sampler before treating a missing lane as absent.
        busy = []
        for unit in self.cp.lc.ENGINE_UNITS:
            engine = self.engine(unit)
            if engine and engine["state"] in self.cp.lc.BUSY_STATES:
                busy.append(unit)
        _check(len(busy) <= 1, "engine_conflict")
        return busy[0] if busy else None

    def activation(self, unit):
        _check(type(unit) is str and unit in self.lanes, "unknown_unit")
        _check(self.current == unit and self.states[unit] == "ready", "not_ready")
        enter = self.enter.get(unit)
        _check(isinstance(enter, str) and enter.isascii() and enter.isdecimal()
               and enter.strip("0"), "state_unknown")
        engine = self.engine(unit)
        observed = self.ready_runs.get(unit)
        _check(observed and observed[1] == enter and observed[2]
               and self.cp.LAST_RUN.get(unit) == observed[2], "state_changed")
        # LIFE publishes ready_runs just before STATE publishes the matching
        # lifecycle sample. Reject the gap even on two ticks of the same run.
        _check(observed[0] is engine, "state_stale")
        return unit, enter, observed[2]

    def side_checks(self, lane, target):
        # base.js laneJourneySteps normally adds automatic stops. A remote
        # unit.start can never include them, so require these lanes down.
        sides = ()
        if lane in ("qwen4-35b", "deepseek-v41"):
            sides = tuple(self.cp.BESIDE_LANES.values())
        elif lane in ("mistral-5-nano", "nemotron-super") or target == "kolibri":
            sides = self.cp.lc.NANO_SEPARATE
        for other in sides:
            side = self.engine(other)
            _check(side is None or side["state"] in ("stopped", "failed"), "side_busy")
        if lane == "deepseek-v41":
            speech = self.data("speech")
            _check(speech.get("installed") is False or speech.get("active") in ("inactive", "failed"),
                   "side_busy")

    def start_checks(self, unit, engine, current):
        cp, lane = self.cp, self.lanes[unit]
        target, model = engine.get("target"), engine.get("model")
        # lane_startable deliberately lets opaque paths pass. A remote start
        # requires a readable local checkpoint, and never picks a default.
        _check(isinstance(model, str) and model and not model.startswith((".", "/")), "target_unknown")
        if target is None:
            # checkpoint_27b.read also recognises custom static Hub repositories.
            _check(lane == "27b", "target_unknown")
        else:
            _check(isinstance(target, str) and target in cp.TARGET_PIN
                   and cp.target_lane(target) == lane, "target_unknown")
        _check(self.unit(unit)["enabled"] in ("enabled", "enabled-runtime", "disabled",
                                               "static", "indirect", "linked", "linked-runtime"),
               "unit_unavailable")
        box = self.data("machine")["box"]
        _check(isinstance(box.get("fits"), list) and isinstance(box.get("targets"), list), "state_unknown")
        _check(unit in box["fits"] and (target is None or target in box["targets"]), "unsupported_box")
        _check(unit not in self.data("pending"), "pending_update")
        _check(self.data("lanes_startable").get(lane) is True, "not_startable")
        self.side_checks(lane, target)
        room = self.data("room")
        _check("serving" in room and room["serving"] == current, "room_unknown")
        verdict = room["units"].get(unit)
        # Some templates (e.g. 262K 27B) have no measurement. As in Load,
        # their own start guard remains authoritative. Nano must have a share.
        if verdict is not None or lane == "mistral-5-nano":
            _check(isinstance(verdict, dict) and type(verdict.get("fits")) is bool, "room_unknown")
            _check(verdict["fits"] and verdict.get("verdict") != "no", "insufficient_room")
        states = dict(self.states)
        if current:
            _check(current in self.lanes and states[current] == "ready", "engine_conflict")
            self.activation(current)
            states[current] = "stopped"
        params = {"unit": unit, "verb": "start"}
        _check(not cp.lc.blocked_reasons("unit", params, states), "blocked")
        if current:
            _check(cp.lc.blocked_reasons("unit", params, self.states), "state_changed")
            raise Refused("engine_busy")

    def row(self, unit):
        _check(type(unit) is str and unit in self.lanes, "unknown_unit")
        out = {"lane": self.lanes[unit], "unit": unit, "target": None,
               "state": "unknown", "available": False, "action": None, "error": None}
        try:
            engine = self.engine(unit)
            if engine is None:
                return None
            out["state"] = engine["state"]
            target = engine.get("target")
            if type(target) is str and target in self.cp.TARGET_PIN and self.cp.target_lane(target) == out["lane"]:
                out["target"] = target
            _check(not self.cp.JOB_LOCK.locked(), "job_busy")
            _check(not self.data("update").get("install_running"), "installer_busy")
            verb = "stop" if engine["state"] == "ready" else "start"
            _check(verb in self.cp.ACTIONS["unit"]["params"]["verb"], "blocked")
            current = self.current
            if engine["state"] == "ready":
                self.activation(unit)
                _check(not self.cp.lc.blocked_reasons("unit", {"unit": unit, "verb": "stop"}, self.states),
                       "blocked")
                out.update(available=True, action="unit.stop")
            else:
                _check(engine["state"] != "failed", "engine_failed")
                _check(engine["state"] == "stopped", "not_stopped")
                self.start_checks(unit, engine, current)
                out.update(available=True, action="unit.start")
        except Refused as exc:
            out.update(available=str(exc) == "engine_busy", error=str(exc))
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            out["error"] = "state_unknown"
        return out

    def require(self, unit, action, replacing=None):
        row = self.row(unit)
        _check(row is not None, "not_installed")
        if replacing is not None:
            _check(row["error"] == "engine_busy", row["error"] or "state_changed")
            self.activation(replacing)
        else:
            _check(row["action"] == action, row["error"] or "state_changed")
        return self.engine(unit)


def inventory(cockpit, *, now=None):
    """Installed main text units. The target is the next start's configuration.

    An action is a candidate for resolve, never permission to execute a command.
    Only engine_busy means one ready text engine alone prevents this start.
    """
    view = _View(cockpit, now)
    return [row for unit in view.lanes if (row := view.row(unit)) is not None]


def preflight(cockpit, unit, replacing=None, *, now=None):
    """Check one start, optionally before interrupting the specified old lane.

    Returns the configured target (None for a custom 27B). A successful check
    with replacing set cannot be used to resolve a start while it still runs.
    """
    cp = cockpit
    try:
        view = _View(cp, now)
        engine = view.require(unit, "unit.start", replacing)
        _check(not cp.install_running(), "installer_busy")
        _check(not cp.pending_present(unit), "pending_update")
        _check(cp.lane_startable(view.lanes[unit]) is True, "not_startable")
        configured = cp.unit_target(unit)
        keys = ("model", "target", "nano", "muse")
        _check(all(configured.get(k) == engine.get(k) for k in keys), "target_changed")
        after = _View(cp, now)
        latest = after.require(unit, "unit.start", replacing)
        _check(all(configured.get(k) == latest.get(k) for k in keys), "target_changed")
        if replacing is not None:
            _check(after.activation(replacing) == view.activation(replacing), "state_changed")
        _check(not cp.pending_present(unit) and not cp.install_running(), "state_changed")
        return configured.get("target")
    except Refused:
        raise
    except Exception:
        raise Refused("state_unknown") from None


# Strict reads for remote interruptions. The ordinary cockpit load adapters
# default absent gauges to zero. A missing observation must veto an interrupt.
_METRICS = {
    "vllm": ("vllm:num_requests_running", "vllm:num_requests_waiting"),
    "llamacpp": ("llamacpp:requests_processing", "llamacpp:requests_deferred"),
    "tensorfold": ("tensorfold:requests_running", "tensorfold:requests_waiting"),
    "ds4": ("ds4_requests_inflight", "ds4_queue_depth"),
}
_PAYLOAD_LIMIT = 4_000_000
_FRESH_S = 3
_DISPLAY_S = 6
_SAMPLE_LOCK = threading.Lock()
_SAMPLE = None


def _integer(value):
    _check(type(value) is int and 0 <= value <= 2**53 - 1, "counts_invalid")
    return value


def _result(running, waiting):
    return {"running": _integer(running), "waiting": _integer(waiting),
            "total": _integer(running + waiting), "error": None}


def _sglang(data, legacy):
    rows = data if legacy else data.get("loads") if isinstance(data, dict) else None
    _check(isinstance(rows, list) and rows, "counts_invalid")
    ranks = set()
    running = waiting = 0
    for row in rows:
        _check(isinstance(row, dict), "counts_invalid")
        rank = _integer(row.get("dp_rank", 0 if len(rows) == 1 else None))
        _check(rank not in ranks, "counts_invalid")
        ranks.add(rank)
        queue = _integer(row.get("num_waiting_reqs"))
        # /get_load's num_reqs includes all waiting requests.
        active = (_integer(row.get("num_reqs")) - queue if legacy
                  else _integer(row.get("num_running_reqs")))
        running += _integer(active)
        waiting += queue
    _check(ranks == set(range(len(rows))), "counts_invalid")
    return _result(running, waiting)


def _labels(raw):
    """Canonical series identity for pairing, regardless of label order."""
    if not raw or raw == "{}":
        return ()
    fields = {}
    pos = 1
    while pos < len(raw) - 1:
        field = re.compile(r'\s*(\w+)\s*=\s*"((?:[^"\\]|\\.)*)"\s*([,}])').match(raw, pos)
        _check(field and field[1] not in fields, "counts_invalid")
        _check(field[3] != "}" or field.end() == len(raw), "counts_invalid")
        fields[field[1]] = field[2]
        pos = field.end()
    return tuple(sorted(fields.items()))


def _metrics(cp, unit, engine, text):
    # Pair exact series. *_waiting_by_reason is a breakdown of the same queue.
    # parse_gauges alone skips NaNs and can silently sum an incomplete rank.
    names = _METRICS[engine]
    values = {name: {} for name in names}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(names):
            continue
        name = re.split(r"[\s{]", line, maxsplit=1)[0]
        if name not in values:
            continue
        sample = cp.em._SAMPLE.fullmatch(line)
        # A timestamped export may describe an older sample. Supported
        # engines publish their current gauges without an explicit timestamp.
        _check(sample and sample[1] == name and sample.end(3) == len(line), "counts_invalid")
        labels = _labels(sample[2])
        model = dict(labels).get("model_name")
        if engine == "vllm" and model is not None:
            expected = "kolibri-1" if unit == cp.KOLIBRI_UNIT else cp.TABLE_LANES[unit][2]
            _check(model == expected, "state_changed")
        raw = sample[3]
        _check(len(raw) <= 64 and re.fullmatch(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", raw), "counts_invalid")
        value = Decimal(raw)
        _check(value <= 2**53 - 1 and value == value.to_integral_value()
               and labels not in values[name], "counts_invalid")
        values[name][labels] = _integer(int(value))
    work, queue = (values[n] for n in names)
    _check(work and work.keys() == queue.keys(), "counts_invalid")
    waiting = sum(queue.values())
    # ds4_requests_inflight already counts the requests waiting for a turn.
    return _result(sum(work.values()) - (waiting if engine == "ds4" else 0), waiting)


def _get(cp, engine, path):
    # Fixed local engine reads only. Avoid environment proxies and redirects.
    url = urllib.parse.urlsplit(cp.ENGINE_BASE)
    host = "127.0.0.1" if url.hostname == "localhost" else url.hostname
    _check(url.scheme in ("http", "https") and host and ipaddress.ip_address(host).is_loopback
           and url.username is None and not url.query and not url.fragment
           and url.path in ("", "/"), "counts_unknown")
    client = http.client.HTTPConnection if url.scheme == "http" else http.client.HTTPSConnection
    conn = client(host, url.port, timeout=_FRESH_S)
    try:
        headers = {}
        if engine in ("sglang", "llamacpp", "tensorfold"):
            headers["Authorization"] = "Bearer " + cp.api_key()
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        if response.status == 404:
            return None
        _check(response.status == 200, "counts_unknown")
        length = response.length
        body = response.read(_PAYLOAD_LIMIT + 1)
        _check(0 < len(body) <= _PAYLOAD_LIMIT and (length is None or length == len(body)), "counts_invalid")
        return body.decode("utf-8")
    finally:
        conn.close()


def _unique_fields(pairs):
    out = dict(pairs)
    _check(len(out) == len(pairs), "counts_invalid")
    return out


def _read(cp, unit):
    engine = _engines(cp)[unit]
    if engine == "sglang":
        text = _get(cp, engine, cp.CURRENT_ROUTES["load"])
        legacy = text is None
        if legacy:
            text = _get(cp, engine, cp.LEGACY_ROUTES["load"])
        _check(text is not None, "counts_unknown")
        return _sglang(json.loads(text, object_pairs_hook=_unique_fields), legacy)
    text = _get(cp, engine, "/metrics")
    _check(text is not None, "counts_unknown")
    return _metrics(cp, unit, engine, text)


def counts(cockpit, unit, *, now=None, fresh=True):
    """Read engine requests including the cockpit canary. All counts or none.

    fresh=False returns a recent, strict sample of the same activation only.
    There is a single serving engine per cockpit. Invalidate the old sample
    before every read, so a failed refresh cannot leave a previous zero.
    """
    global _SAMPLE
    cp = cockpit
    try:
        if fresh:
            with _SAMPLE_LOCK:
                token = _SAMPLE = (cp, None, None, None)
        before = _View(cp, now)
        key = before.activation(unit)
        if not fresh:
            with _SAMPLE_LOCK:
                _check(_SAMPLE and _SAMPLE[0] is cp and _SAMPLE[1] == key
                       and _SAMPLE[3] is not None, "counts_unknown")
                _check(_recent(_SAMPLE[2], before.now, _DISPLAY_S), "counts_stale")
                return dict(_SAMPLE[3])
        begun = time.monotonic()
        result = _read(cp, unit)
        after = _View(cp, now)
        _check(time.monotonic() - begun <= _FRESH_S and _recent(before.now, after.now, _FRESH_S), "counts_stale")
        _check(after.activation(unit) == key, "state_changed")
        with _SAMPLE_LOCK:
            _check(_SAMPLE is token, "counts_stale")
            _SAMPLE = (cp, key, before.now, dict(result))
        return result
    except Refused as exc:
        error = str(exc)
    except Exception:
        error = "counts_unknown"
    return {"running": None, "waiting": None, "total": None, "error": error}


def resolve(cockpit, unit, action, *, now=None, interrupt_count=None):
    """Resolve just one unit action. The caller still owns consent and dispatch."""
    cp = cockpit
    _check(type(action) is str and action in ("unit.start", "unit.stop"), "invalid_action")
    _check(interrupt_count is None or (action == "unit.stop" and type(interrupt_count) is int
                                       and interrupt_count > 0), "invalid_interrupt_count")
    if action == "unit.start":
        preflight(cp, unit, now=now)
    else:
        try:
            before = _View(cp, now)
            before.require(unit, action)
            _check(not cp.install_running(), "installer_busy")
            key = before.activation(unit)
            invocation = key[2]
            started = time.monotonic()
            load = counts(cp, unit, now=now)
            _check(load["error"] is None, load["error"])
            if interrupt_count is None:
                _check(load["total"] == 0, "requests_busy")
            else:
                _check(load["total"] == interrupt_count, "requests_changed")
            # Catch a restart that the two-second sampler has yet to publish.
            _check(cp.unit_invocation(unit) == invocation, "state_changed")
            _check(time.monotonic() - started <= _FRESH_S, "counts_stale")
            after = _View(cp, now)
            after.require(unit, action)
            _check(after.activation(unit) == key and cp.LAST_RUN.get(unit) == invocation, "state_changed")
        except Refused:
            raise
        except Exception:
            raise Refused("state_unknown") from None
    return {"name": "unit", "params": {"unit": unit, "verb": action.split(".")[1]}}

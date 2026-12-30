"""Passive cockpit suggestions. No commands, persistent state or model traffic."""
from collections import deque
import math

GIB = 1024 ** 3


def _number(value):
    return (type(value) is int and value.bit_length() <= 63
            or type(value) is float and math.isfinite(value))


def previous_stop_at(events):
    """Time of the latest qualifying earlier stop on the same lane, if the guard held it."""
    if not isinstance(events, list) or not events or not isinstance(events[-1], dict):
        return None
    last = events[-1]
    if not (last.get("held") is True and last.get("ended") is True
            and type(last.get("at")) is int and isinstance(last.get("lane"), str)):
        return None
    return max((e["at"] for e in events[:-1]
                if isinstance(e, dict) and e.get("lane") == last["lane"] and e.get("ended") is True
                and type(e.get("at")) is int and 0 < last["at"] - e["at"] < 1800
                and type(e.get("available_mib")) is int and 0 < e["available_mib"] < 3072),
               default=None)


def _offer_cpu(cpu):
    """Offer 3 GHz only if every observed limit matches the known policy.
    Slower clusters keep their own hardware maximum. Respect manual limits.
    """
    if not isinstance(cpu, dict) or cpu.get("chosen") not in ("none", "3400") or cpu.get("policies_match") is not True:
        return False
    tops, limits = cpu.get("cores_mhz"), cpu.get("limits_mhz")
    if not all(isinstance(a, list) and a and all(type(n) is int and n > 0 for n in a) for a in (tops, limits)):
        return False
    cap = 3400 if cpu["chosen"] == "3400" else max(tops)
    return (isinstance(cpu.get("choices"), list) and "3000" in cpu["choices"] and max(limits) > 3000
            and {min(mhz, cap) for mhz in tops} == set(limits))


def _hot(gpu):
    """Driver margin is the distance to the operating limit, not a temperature."""
    clock = gpu.get("clock") or {}
    if (not isinstance(clock, dict) or clock.get("kept") != "none" or clock.get("kept_bad") is not None
            or clock.get("error") is not None or clock.get("nvidia_smi") is not True
            or clock.get("rejected_mhz") is not None or gpu.get("smi") is not None):
        return False
    # No cap requested, or the user's explicit reset has had time to settle.
    if (clock.get("set"), clock.get("tried")) != (None, None):
        if not (clock.get("set") == clock.get("tried") == "none" and clock.get("past_grace") is True):
            return False
    temp, margin = gpu.get("temp_c"), gpu.get("margin_c")
    top, mhz, use, watts = gpu.get("max_mhz"), clock.get("mhz"), gpu.get("use_pct"), gpu.get("power_w")
    limits = gpu.get("limits")
    return (all(_number(x) for x in (temp, margin, top, mhz, use, watts))
            and 70 <= temp <= 110 and -3 <= margin <= 5 and 80 <= temp + margin <= 110
            and 2400 < mhz <= top <= 4000 and 0 < use <= 100 and 0 < watts < 300
            and isinstance(limits, list) and all(
                item in ("hardware thermal slowdown", "software thermal slowdown") for item in limits)
            and isinstance(gpu.get("procs"), list) and bool(gpu["procs"])
            and all(isinstance(p, dict) and type(p.get("pid")) is int and p["pid"] > 0 for p in gpu["procs"]))


def _fresh(state, source, wall, age):
    item = state.get(source)
    if isinstance(item, dict):
        t, d = item.get("ts"), item.get("data")
        if _number(t) and 0 <= wall - t <= age and isinstance(d, dict) and d and not d.get("error"):
            return d
    return None


def _observations(state, wall):
    data = {}
    for src, age in (("machine", 4), ("box", 35), ("lifecycle", 6)):
        data[src] = _fresh(state, src, wall, age)
        if data[src] is None:
            return None
    live = data["lifecycle"].get("engines") or {}
    if not isinstance(live, dict):
        return None
    data["serving"] = {name for name, lane in live.items() if isinstance(lane, dict)
                       and lane.get("state") in ("ready", "degraded", "loading-weights", "loading-draft",
                                                 "allocating-kv", "capturing-graphs", "warming-up")}
    return data


class Heat:
    """Only the GPU publisher counts readings. Memory polls never reread or break the streak."""

    def __init__(self):
        # At the shortest accepted interval (1.5 s), nine readings span 12 s.
        self.history = deque(maxlen=9)

    def sample(self, state, wall, now, *, started=None):
        # Even with a slow driver, count only the time between the end of
        # the first sample and the start of the current one.
        if started is None:
            started = now
        data = _observations(state, wall)
        gpu = _fresh(state, "gpu", wall, 6)
        if not (data and len(data["serving"]) == 1 and gpu and _hot(gpu)):
            self.history.clear()
            return None
        at = state["gpu"]["ts"]
        limit = gpu["temp_c"] + gpu["margin_c"]
        identity = (next(iter(data["serving"])), frozenset(p["pid"] for p in gpu["procs"]))
        if self.history:
            last, stamp, _, _ = self.history[-1]
            if at <= stamp:
                self.history.clear()
                return None
            if (not 1.5 <= now - last <= 6 or at - stamp > 6 or
                    any(abs(top - limit) > 1 or prior != identity for _, _, top, prior in self.history)):
                self.history.clear()
        self.history.append((now, at, limit, identity))
        if len(self.history) < 5 or started - self.history[0][0] < 12 or at - self.history[0][1] < 12:
            return None
        box = data["box"]
        return {"kind": "gpu_heat", "temp_c": gpu["temp_c"], "margin_c": gpu["margin_c"], "gpu_at": at,
                "cpu": box.get("helper") is True and _offer_cpu(box.get("cpu"))}


class Advice:
    """One local sampler owns this short history. Never count page refreshes."""
    def __init__(self):
        self.last = None
        self.low = deque(maxlen=3)
        self.stalls = deque(maxlen=40)
        self.epoch = 0
        self.claimed = None
        self.used_stall = False
        self.failed = self.incident = self.guard = None
        self.unit = self.event = None
        self.recovered = 0

    def _gap(self):
        # A missing read must not complete a streak. Keep already confirmed
        # incidents for the next fresh recovery check within their lifetime.
        self.last = None
        self._memory_gap()

    def _memory_gap(self, reset=False):
        # GPU clocks are controlled separately from the optional box helper.
        self.failed = None
        self.recovered = 0
        self.low.clear()
        self.epoch += 1
        if reset:
            self.stalls.clear()
            self.used_stall = False
            self.claimed = None

    def sample(self, state, wall, now):
        data = _observations(state, wall)
        if not data:
            self._gap()
            return {}
        current = (now, state["machine"]["ts"])
        if self.last and (not 1.5 <= now - self.last[0] <= 6 or any(a <= b for a, b in zip(current, self.last))):
            self._gap()
        self.last = current
        return self._memory(data["machine"], data["box"], data["serving"], now, wall, state["box"]["ts"]) or {}

    def _memory(self, machine, box, serving, now, wall, box_at):
        mem = machine.get("mem")
        status = box.get("memory_guard")
        if not (isinstance(status, dict) and isinstance(mem, dict) and box.get("helper") is True):
            self._memory_gap()
            return {}
        avail, total = mem.get("MemAvailable"), mem.get("MemTotal")
        if not (_number(avail) and _number(total) and 0 < avail <= total):
            self._memory_gap()
            return {}
        mode = status.get("enabled"), status.get("active")
        if mode != self.guard:
            self.guard = mode
            self._memory_gap(reset=True)
            self.incident = self.unit = self.event = None
        gib = avail / GIB
        if mode == ("enabled", "failed"):
            if self.failed is None:
                self.failed = (now, box_at)
            if serving and now - self.failed[0] >= 15 and box_at > self.failed[1]:
                return {"kind": "repair_guard"}
            return {}

        pressure = machine.get("full_avg10")
        valid = _number(pressure) and 0 <= pressure <= 100
        stalled = valid and pressure >= 1
        if mode == ("disabled", "inactive"):
            unit = next(iter(serving)) if len(serving) == 1 else None
            # Keep the identity of the affected lane through a brief restart.
            # Never carry a pressure streak through a stop or onto another lane.
            if not unit or self.unit != unit:
                self.low.clear()
                if serving:
                    self.incident = None
                    self.unit = unit
            if unit and gib < 3:
                # A single new dip suspends the offer until recovery. Keep
                # confirmed lows until they expire or the lane changes.
                self.low.append((gib, stalled, now))
                if len(self.low) == 3:
                    values = [value for value, _, _ in self.low]
                    below = max(values) < 1.5
                    falling = values[0] > values[1] > gib and values[0] - gib >= .5
                    if below or (falling and (gib < 1.5 or stalled and self.low[-2][1])):
                        # Keep the actual dates of the qualifying readings.
                        # Overlapping windows must not renew an older minimum.
                        readings = self.incident[1] if self.incident else deque()
                        for value, _, ts in self.low:
                            if not readings or ts > readings[-1][0]:
                                readings.append((ts, value))
                        self.incident = ("memory_guard", readings)
            else:
                self.low.clear()
        elif mode == ("enabled", "active"):
            if not self._stops(box, now, wall, valid, stalled):
                return {}
        self.recovered = self.recovered + 1 if gib >= 8 else 0
        if self.incident:
            kind, readings = self.incident
            while readings and now - readings[0][0] > 600:
                readings.popleft()
            if not readings or now < readings[-1][0]:
                self.incident = None
            elif self.recovered >= 2:
                return {"kind": kind, "available_gib": round(min(value for _, value in readings), 2)}
        return {}

    def _claim(self, at):
        # Only adjacent readings can establish a burst. A missing read
        # breaks a pair but does not erase a pair already observed.
        for first, second in zip(self.stalls, list(self.stalls)[1:]):
            if (first[1] and second[1] and first[2] == second[2]
                    and abs(first[0] - at) <= 12 and abs(second[0] - at) <= 12):
                # A continuous burst belongs to one stop. A quiet reading
                # after it can separate a later burst for a different stop.
                while self.stalls and (self.stalls[0][0] <= second[0] or self.stalls[0][1]):
                    self.stalls.popleft()
                self.used_stall = not self.stalls
                self.claimed = at
                return True
        return False

    def _stops(self, box, now, wall, valid, stalled):
        """Guard events reach the slower box collector after pressure can already have subsided."""
        ttl = box.get("anti_freeze")
        if not (box.get("lru_gen") is True and isinstance(ttl, dict)
                and ttl.get("chosen") is False and type(ttl.get("ms")) is int
                and ttl["ms"] == 0 and not box.get("guard_cannot")):
            self.incident = None
            self._memory_gap(reset=True)
            return False
        if not valid:
            self._memory_gap()
            return False
        event = box.get("guard_last")
        if not isinstance(event, dict):
            event = {}
        at, mib, lane = event.get("at"), event.get("available_mib"), event.get("lane")
        identity = (at, mib, lane) if event else None
        if identity != self.event:
            self.incident = None
            self.recovered = 0
            self.event = identity
        if self.used_stall:
            self.used_stall = stalled
        else:
            self.stalls.append((self.last[1], stalled, self.epoch))
        if not (event.get("ended") is True and isinstance(lane, str) and lane.startswith("qwen38-")
                and type(at) is int and 0 <= wall - at <= 600 and type(mib) is int and 0 < mib < 3072):
            self.incident = None
            self.recovered = 0
            return False
        if not self.incident:
            # One box poll can cover two stops. Reserve a nearby earlier
            # burst before checking the later one, without using it twice.
            previous = box.get("guard_prev_at")
            if type(previous) is int and self.claimed != previous and previous < at and wall - previous <= 600:
                self._claim(previous)
            if self._claim(at):
                self.incident = ("anti_freeze", deque([(now, mib / 1024)]))
        # A first completed stop also owns its pressure readings, even
        # though the kernel suggestion needs a confirmed repeated stop.
        if stalled or box.get("guard_repeat") is not True or event.get("held") is not True:
            self.recovered = 0
            return False
        return True

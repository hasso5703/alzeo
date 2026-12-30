"""Suggestions require fresh evidence independent of the page's refresh rate."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from advice import Advice, Heat, previous_stop_at  # noqa: E402

LANE = "qwen38-sglang"
GIB = 1024 ** 3


class Readings:
    """Feed both workers the same frame and check the offers in display order."""
    def __init__(self):
        self.memory = Advice()
        self.heat = Heat()

    def sample(self, state, wall, now):
        memory = self.memory.sample(state, wall, now)
        heat = self.heat.sample(state, wall, now)
        if not heat:
            return memory
        assert heat.pop("gpu_at") == state["gpu"]["ts"]
        return dict(memory, alternative=heat) if memory else heat


def frame(at, free=18):
    readings = {
        "machine": {"mem": {"MemTotal": 121 * GIB, "MemAvailable": int(free * GIB)}, "full_avg10": 0.0},
        "lifecycle": {"engines": {LANE + ".service": {"state": "ready"}}},
        "box": {"helper": True, "cpu": {"chosen": "none", "limits_mhz": [3900, 2808],
                 "cores_mhz": [3900, 2808], "choices": ["3400", "3000", "2600"], "policies_match": True},
                "memory_guard": {"active": "inactive", "enabled": "disabled"},
                "anti_freeze": {"chosen": False, "ms": 0}, "lru_gen": True, "guard_cannot": None},
        "gpu": {"temp_c": 91.0, "margin_c": 4.0, "max_mhz": 3003, "use_pct": 96, "power_w": 68.5,
                "clock": {"set": None, "kept": "none", "kept_bad": None, "error": None, "tried": None,
                          "mhz": 2511, "nvidia_smi": True, "past_grace": False},
                "limits": [], "smi": None, "procs": [{"pid": 237}]},
    }
    return {name: {"ts": at, "data": data} for name, data in readings.items()}


def read(policy, i, update=None, free=18):
    now = 1000 + 3 * i
    state = frame(now, free)
    if update:
        update(state)
    before = copy.deepcopy(state)
    result = policy.sample(state, now, now - 900)
    assert state == before
    return result


def quiet(state):
    state["gpu"]["data"]["clock"].update(kept="2200", set="2200", mhz=2190)


def pressure(state):
    quiet(state)
    state["machine"]["data"]["full_avg10"] = 3
    state["box"]["data"].update(memory_guard={"active": "active", "enabled": "enabled"}, guard_repeat=True,
        guard_last={"at": 999, "lane": LANE, "available_mib": 1024, "held": True, "ended": True})


class Thermal(unittest.TestCase):
    def test_require_five_readings_and_twelve_seconds_despite_sampler_jitter(self):
        for step in (1.5, 2, 2.95, 3.0, 4):
            with self.subTest(step=step):
                a = Readings()
                for i in range(16):
                    elapsed = i * step
                    t = 1000 + elapsed
                    result = a.sample(frame(t), t, elapsed)
                    self.assertEqual(result.get("kind"), "gpu_heat" if i >= 4 and elapsed >= 12 else None)

    def test_repeated_gpu_reading_breaks_only_the_heat_streak(self):
        a = Readings()
        for i in range(10):
            def replay(s):
                if i == 4:
                    s["gpu"]["ts"] -= 3
            self.assertEqual(read(a, i, replay).get("kind"), "gpu_heat" if i == 9 else None)

    def test_five_fresh_but_bunched_gpu_samples_do_not_confirm_sustained_heat(self):
        a = Readings()
        for i in range(5):
            self.assertFalse(read(a, i, lambda s: s["gpu"].update(ts=1000 + i * 2)))
    def test_gpu_control_is_separate_from_the_optional_box_helper(self):
        a = Readings()
        for i in range(5):
            card = read(a, i, lambda s: s["box"]["data"].update(helper=False), 1)
        self.assertEqual(card, {"kind": "gpu_heat", "temp_c": 91.0, "margin_c": 4.0, "cpu": False})
        self.assertEqual(read(a, 5, quiet), {})
        self.assertEqual(read(a, 6, quiet), {})

    def test_hot_gpu_can_still_be_reported_alongside_a_memory_incident(self):
        a = Readings()
        for i, gib in enumerate((1, 1, 1, 12, 12)):
            card = read(a, i, free=gib)
        self.assertEqual(card, {"kind": "memory_guard", "available_gib": 1,
                                "alternative": {"kind": "gpu_heat", "temp_c": 91, "margin_c": 4, "cpu": True}})
        # A stale or capped GPU must lose the alternative on that very frame.
        self.assertEqual(read(a, 5, quiet), {"kind": "memory_guard", "available_gib": 1})
        self.assertEqual(read(a, 6), {"kind": "memory_guard", "available_gib": 1})

    def test_sustained_heat_and_immediate_clear(self):
        a = Readings()
        for i in range(4):
            self.assertEqual(read(a, i), {})
        self.assertEqual(read(a, 4), {"kind": "gpu_heat", "temp_c": 91.0, "margin_c": 4.0, "cpu": True})
        self.assertEqual(read(a, 5, quiet), {})
        self.assertEqual(read(a, 6), {})

    def test_non_actions_and_uncertain_clocks(self):
        for extra in ({"set": "2400"}, {"kept": "2200"}, {"kept": "2000"}, {"kept_bad": "unreadable"},
                      {"tried": "2000"}, {"error": "timeout"}, {"rejected_mhz": 53917}, {"mhz": 2400},
                      {"mhz": 0}, {"mhz": 3120}, {"mhz": None}, {"nvidia_smi": False}, {"set": "none", "tried": "none"}):
            with self.subTest(extra=extra):
                a = Readings()
                for i in range(7):
                    self.assertFalse(read(a, i, lambda s: s["gpu"]["data"]["clock"].update(extra)))
        for extra in ({"max_mhz": None}, {"temp_c": -1}, {"temp_c": 191}, {"temp_c": 48}, {"margin_c": None},
                      {"temp_c": float("inf")}, {"margin_c": 6}, {"margin_c": -96}, {"use_pct": 0},
                      {"procs": []}, {"power_w": 0}, {"limits": ["applications clocks setting"]},
                      {"smi": "no response"}, {"limits": None}, {"procs": None}):
            with self.subTest(extra=extra):
                a = Readings()
                for i in range(7):
                    self.assertFalse(read(a, i, lambda s: s["gpu"]["data"].update(extra)))

    def test_never_raise_a_cpu_ceiling(self):
        a = Readings()
        for i in range(5):
            card = read(a, i, lambda s: s["box"]["data"]["cpu"].update(policies_match=False))
        self.assertIs(card["cpu"], False)
        for chosen, limits, offer in (("2600", [2600], False), ("3000", [3000, 2808], False),
                                      ("none", [3300, 2200], False), ("3400", [3400, 2808], True),
                                      ("none", [2808], False), ("2600", [3900, 2808], False)):
            with self.subTest(chosen=chosen, limits=limits):
                a = Readings()
                for i in range(5):
                    card = read(a, i, lambda s: s["box"]["data"]["cpu"].update(chosen=chosen, limits_mhz=limits))
                self.assertIs(card["cpu"], offer)

    def test_a_replay_gap_or_error_breaks_the_streak(self):
        for src in frame(0):
            with self.subTest(src=src):
                for change in (lambda s: s.pop(src), lambda s: s[src].update(ts=0),
                               lambda s: s[src].update(ts=2000), lambda s: s[src]["data"].update(error="fail")):
                    a = Readings()
                    for i in range(4):
                        read(a, i)
                    self.assertFalse(read(a, 4, change))
                    self.assertFalse(read(a, 5))
        a = Readings()
        for i in [0] * 10 + [1, 2, 3, 10, 11, 12, 13]:
            self.assertFalse(read(a, i))
        self.assertEqual(read(a, 14)["kind"], "gpu_heat")

    def test_bad_values_and_switching_engines_do_not_accumulate(self):
        for extra in ({"clock": {}}, {"max_mhz": 53917}, {"use_pct": 101}, {"procs": [None]},
                      {"limits": ["idle"]}, {"limits": ["display clock setting"]}):
            with self.subTest(extra=extra):
                a = Readings()
                for i in range(6):
                    self.assertFalse(read(a, i, lambda s: s["gpu"]["data"].update(extra)))
        a = Readings()
        for i in range(5):
            self.assertFalse(read(a, i, lambda s: s["lifecycle"]["data"].update(
                engines={f"qwen38-{i}.service": {"state": "ready"}})))

    def test_a_power_cap_or_an_unknown_driver_limit_is_not_a_thermal_signal(self):
        for reason in ("software power cap", "hardware power brake", "a reason with no name known (0x800)"):
            with self.subTest(reason=reason):
                a = Readings()
                for i in range(5):
                    self.assertFalse(read(a, i, lambda s: s["gpu"]["data"].update(limits=[reason])))
        a = Readings()
        for i in range(5):
            card = read(a, i, lambda s: s["gpu"]["data"].update(limits=["hardware thermal slowdown"]))
        self.assertEqual(card["kind"], "gpu_heat")

    def test_driver_limit_needs_to_stay_consistent(self):
        a = Readings()
        for i in range(8):
            self.assertFalse(read(a, i, lambda s: s["gpu"]["data"].update(temp_c=91 + 5 * (i % 2))))

    def test_ready_after_the_driver_reset_grace_period(self):
        a = Readings()
        for i in range(5):
            card = read(a, i, lambda s: s["gpu"]["data"]["clock"].update(set="none", tried="none", past_grace=True))
        self.assertEqual(card["kind"], "gpu_heat")

    def test_hot_samples_do_not_cross_a_process_restart(self):
        a = Readings()
        for i in range(10):
            self.assertFalse(read(a, i, lambda s: s["gpu"]["data"].update(procs=[{"pid": i + 1}])))

    def test_bad_samples_do_not_break_collection_or_make_an_offer(self):
        for field, value in (("procs", 1), ("clock", True), ("max_mhz", 10 ** 600), ("limits", [{}])):
            a = Readings()
            for i in range(5):
                self.assertFalse(read(a, i, lambda s: s["gpu"]["data"].update({field: value})))


class Memory(unittest.TestCase):
    def test_repeat_means_two_finished_stops_on_the_same_lane(self):
        earlier = {"lane": LANE, "ended": True, "at": 500, "available_mib": 1300}
        last = dict(earlier, held=True, at=2200)
        self.assertEqual(previous_stop_at([earlier, last]), 500)
        self.assertEqual(previous_stop_at([dict(earlier, at=1000), earlier, last]), 1000)
        for changes in ({"lane": "qwen38-other"}, {"at": 400}, {"at": 2200}, {"at": 2201},
                        {"at": True}, {"available_mib": -1}, {"ended": False}):
            self.assertIsNone(previous_stop_at([dict(earlier, **changes), last]))
        for records in (None, {}, [last], [earlier, last, None], [earlier, dict(last, held=False)]):
            self.assertIsNone(previous_stop_at(records))

    def test_delayed_event_without_actual_repeat_cannot_trigger(self):
        a = Readings()
        for i in range(7):
            def no_repeat(s):
                pressure(s)
                s["box"]["data"]["guard_repeat"] = False
                if i > 1:
                    s["machine"]["data"]["full_avg10"] = 0
            self.assertFalse(read(a, i, no_repeat))

    def test_measured_minimum_survives_the_end_of_an_episode_and_a_gpu_gap(self):
        a = Readings()
        for i, free in enumerate([1.2, 0.5, 1, 1.4, 1.3, 10]):
            update = quiet if i != 5 else lambda s: s["gpu"].update(ts=0)
            self.assertFalse(read(a, i, update, free))
        self.assertEqual(read(a, 6, quiet, 12), {"kind": "memory_guard", "available_gib": .5})
        self.assertEqual(read(a, 7, quiet, 11), {"kind": "memory_guard", "available_gib": .5})
        self.assertFalse(read(a, 220, quiet, 10))
        self.assertFalse(read(a, 221, quiet, 10))

    def test_bad_gpu_does_not_cancel_memory_or_service_advice(self):
        for mode, expected in (("low", "memory_guard"), ("stops", "anti_freeze"), ("failed", "repair_guard")):
            for gap in ("missing", "error", "replay"):
                with self.subTest(mode=mode, gap=gap):
                    a = Readings()
                    for i in range(7):
                        def update(s):
                            if mode == "stops":
                                pressure(s)
                                if i >= 2:
                                    s["machine"]["data"]["full_avg10"] = 0
                            elif mode == "failed":
                                s["box"]["data"]["memory_guard"].update(active="failed", enabled="enabled")
                            if gap == "missing":
                                del s["gpu"]
                            elif gap == "error":
                                s["gpu"]["data"] = {"error": "timeout"}
                            else:
                                s["gpu"]["ts"] = 1000 + 6 * (i // 2)
                        result = read(a, i, update, 1 if i < 3 else 10)
                    self.assertEqual(result.get("kind"), expected)

    def test_one_unconfirmed_dip_cannot_erase_or_renew_a_confirmed_low(self):
        a = Readings()
        for i, free in enumerate([1.2, .5, 1, 10, 10, 2.9, 10, 10]):
            result = read(a, i, quiet, free)
            if i in (4, 7):
                self.assertEqual(result, {"kind": "memory_guard", "available_gib": .5})
            else:
                self.assertFalse(result)
        for i in range(8, 204):
            result = read(a, i, quiet, 12)
        self.assertFalse(result)

    def test_repeated_lows_do_not_renew_a_stale_minimum(self):
        for recent in (1.1, 1.4):
            with self.subTest(recent=recent):
                a = Readings()
                # No full recovery in between. The initial dip expires while
                # newer episodes still qualify, including the 1.1 GiB dip.
                for i in range(205):
                    free = .5 if i == 1 else recent if i == 60 else 5 if i % 8 == 7 else 1.4
                    self.assertFalse(read(a, i, quiet, free))
                self.assertFalse(read(a, 205, quiet, 10))
                self.assertEqual(read(a, 206, quiet, 12), {"kind": "memory_guard", "available_gib": recent})

    def test_expiring_a_minimum_while_recovered_keeps_the_rest_of_the_window(self):
        a = Readings()
        for i, free in enumerate([.5, 1, 1.25, 10, 10]):
            result = read(a, i, quiet, free)
        self.assertEqual(result["available_gib"], .5)
        for i in range(5, 201):
            read(a, i, quiet)
        self.assertEqual(read(a, 201, quiet), {"kind": "memory_guard", "available_gib": 1})
        self.assertEqual(read(a, 202, quiet), {"kind": "memory_guard", "available_gib": 1.25})
        self.assertFalse(read(a, 203, quiet))

    def test_gradual_drop_above_the_floor_needs_stalls_too(self):
        for psi, expect in (([0, 0, 0], False), ([0, 1.3, 0], False), ([0, 2, 1.3], True)):
            a = Readings()
            for i, free in enumerate([2.9, 2.4, 2.3, 10, 10]):
                def update(s):
                    quiet(s)
                    s["lifecycle"]["data"]["engines"][LANE + ".service"]["state"] = "loading-weights"
                    s["machine"]["data"]["full_avg10"] = psi[i] if i < 3 else 0
                result = read(a, i, update, free)
                self.assertEqual(bool(result), expect and i == 4)

    def test_the_guard_can_report_repeated_stops_after_pressure_has_subsided(self):
        for history in (False, True):
            a = Readings()
            for i in range(7):
                def update(s):
                    pressure(s)
                    if i < 5:
                        s["box"]["data"]["guard_last"] = None
                    s["box"]["data"]["guard_repeat"] = history
                    if i >= 2:
                        s["machine"]["data"]["full_avg10"] = 0
                result = read(a, i, update, 12 if i >= 2 else 1)
                self.assertEqual(bool(result), history and i == 6)

    def test_a_delayed_second_stop_keeps_its_own_stalls_only(self):
        for at, report, busy in ((1030, 18, (9, 10)), (1009, 8, (3, 4)), (1009, 8, ()), (1009, 8, (4,))):
            with self.subTest(at=at, busy=busy):
                a = Readings()
                for i in range(report + 2):
                    def update(s):
                        pressure(s)
                        if i >= report:
                            s["box"]["data"]["guard_last"].update(at=at, available_mib=512)
                        if i >= 2 and i not in busy:
                            s["machine"]["data"]["full_avg10"] = 0
                    card = read(a, i, update)
                    if i == report:
                        self.assertFalse(card)
                self.assertEqual(card, {"kind": "anti_freeze", "available_gib": .5} if len(busy) == 2 else {})

    def test_a_first_stop_cannot_lend_its_stalls_to_a_nearby_repeat(self):
        a = Readings()
        for i in range(8):
            def update(s):
                pressure(s)
                box = s["box"]["data"]
                if i < 4:
                    box["guard_repeat"] = box["guard_last"]["held"] = False
                else:
                    box["guard_last"].update(at=1009, available_mib=512)
                if i >= 2:
                    s["machine"]["data"]["full_avg10"] = 0
            self.assertFalse(read(a, i, update))

    def test_slow_box_poll_does_not_assign_first_stalls_to_latest_stop(self):
        for later in ((), (3,), (3, 4)):
            with self.subTest(later=later):
                a = Readings()
                for i in range(7):
                    def update(s):
                        pressure(s)
                        box = s["box"]["data"]
                        if i < 5:
                            box["guard_last"] = None
                            box["guard_repeat"] = False
                        else:
                            box["guard_prev_at"] = 999
                            box["guard_last"].update(at=1009, available_mib=512)
                        if i >= 2 and i not in later:
                            s["machine"]["data"]["full_avg10"] = 0
                    card = read(a, i, update)
                    if i < 6:
                        self.assertFalse(card)
                self.assertEqual(card, {"kind": "anti_freeze", "available_gib": .5} if len(later) == 2 else {})

    def test_only_completed_pairs_survive_a_gap_before_the_box_poll(self):
        for busy in ((0, 1), (0,), (0, 3), (1, 3)):
            with self.subTest(busy=busy):
                a = Readings()
                for i in range(6):
                    def update(s):
                        pressure(s)
                        if i == 2:
                            # An invalid lifecycle separates the readings either side.
                            s["lifecycle"]["ts"] -= 9
                        if i not in busy:
                            s["machine"]["data"]["full_avg10"] = 0
                        if i < 4:
                            s["box"]["data"]["guard_last"] = None
                    card = read(a, i, update)
                self.assertEqual(card, {"kind": "anti_freeze", "available_gib": 1.0} if busy == (0, 1) else {})

    def test_a_missing_psi_read_cannot_release_an_already_used_burst(self):
        a = Readings()
        for i in range(8):
            def update(s):
                pressure(s)
                box = s["box"]["data"]
                if i < 5:
                    box["guard_repeat"] = box["guard_last"]["held"] = False
                else:
                    box["guard_prev_at"] = 999
                    box["guard_last"].update(at=1010, available_mib=512)
                if i == 3:
                    s["machine"]["data"]["full_avg10"] = None
                if i >= 6:
                    s["machine"]["data"]["full_avg10"] = 0
            self.assertFalse(read(a, i, update))

    def test_a_missing_psi_read_keeps_a_completed_burst_before_an_event(self):
        a = Readings()
        for i in range(5):
            def update(s):
                pressure(s)
                if i < 3:
                    s["box"]["data"]["guard_last"] = None
                if i >= 2:
                    s["machine"]["data"]["full_avg10"] = None if i == 2 else 0
            card = read(a, i, update)
            if i < 4:
                self.assertFalse(card)
        self.assertEqual(card, {"kind": "anti_freeze", "available_gib": 1.0})

    def test_unrelated_stalls_after_a_guard_stop_do_not_qualify(self):
        a = Readings()
        for i in range(12):
            def later(s):
                pressure(s)
                if i not in (7, 8):
                    s["machine"]["data"]["full_avg10"] = 0
            self.assertFalse(read(a, i, later))

    def test_a_single_failed_status_cached_for_30s_is_not_confirmation(self):
        def replay(s):
            quiet(s)
            s["box"]["ts"] = 1000
            s["box"]["data"]["memory_guard"].update(active="failed", enabled="enabled")
        a = Readings()
        for i in range(10):
            self.assertFalse(read(a, i, replay))

    def test_do_not_mix_incidents_or_models(self):
        a = Readings()
        for i, free in enumerate([2.7, 2, 1.25, 12, 12]):
            self.assertFalse(read(a, i, lambda s: (quiet(s), s["lifecycle"]["data"].update(
                engines={f"qwen38-{i}.service": {"state": "ready"}})), free))
        a = Readings()
        for i in range(5):
            def switch(s):
                pressure(s)
                if i > 1:
                    s["machine"]["data"]["full_avg10"] = 0
                    s["box"]["data"]["guard_last"]["at"] = 1001
            self.assertFalse(read(a, i, switch))

    def test_active_guards_need_no_reminder(self):
        a = Readings()
        for i, free in enumerate([4, 2, 1, 1, 12, 12, 12]):
            self.assertFalse(read(a, i, lambda s: (pressure(s), s["box"]["data"]["anti_freeze"].update(ms=1000)), free))

    def test_a_restart_can_confirm_recovery_but_another_lane_cannot(self):
        for new in (LANE, "qwen38-other"):
            with self.subTest(new=new):
                a = Readings()
                for i in range(3):
                    self.assertFalse(read(a, i, quiet, 1))
                self.assertFalse(read(a, 3, lambda s: (quiet(s), s["lifecycle"]["data"].update(engines={})), 11))
                def restart(s):
                    quiet(s)
                    s["lifecycle"]["data"]["engines"] = {new + ".service": {"state": "warming-up"}}
                self.assertEqual(read(a, 4, restart, 12),
                                 {"kind": "memory_guard", "available_gib": 1.0} if new == LANE else {})

    def test_low_cache_only_a_dip_or_no_lane_is_not_enough(self):
        for seq in ([8] * 6, [1, 7, 5, 1, 9], [2.8] * 5):
            a = Readings()
            for i, free in enumerate([*seq, 12, 12, 12]):
                self.assertFalse(read(a, i, quiet, free))
        a = Readings()
        for i, free in enumerate([4, 2, 1, 1, 12, 12, 12]):
            self.assertFalse(read(a, i, lambda s: (quiet(s), s["lifecycle"]["data"].update(engines={})), free))

    def test_recommend_after_recovery_then_clear(self):
        a = Readings()
        for i, free in enumerate([4, 2.7, 2, 1.25, 12]):
            self.assertFalse(read(a, i, quiet, free))
        self.assertEqual(read(a, 5, quiet), {"kind": "memory_guard", "available_gib": 1.25})
        self.assertFalse(read(a, 6, pressure))
        self.assertFalse(read(a, 7, quiet))

    def test_a_deliberate_stop_is_not_a_failure(self):
        for status in ("inactive", "activating", "unknown", "failed"):
            a = Readings()
            for i in range(7):
                card = read(a, i, lambda s: (quiet(s), s["box"]["data"]["memory_guard"].update(active=status, enabled="enabled")))
                self.assertEqual(card, {"kind": "repair_guard"} if status == "failed" and i >= 5 else {})

    def test_linux_requires_corroboration_and_recovery(self):
        for blocked in ("lru", "already", "guard", "old", "spike", "single", "no_psi", "invalid", "none"):
            with self.subTest(blocked=blocked):
                def configure(s):
                    pressure(s)
                    box = s["box"]["data"]
                    if blocked == "lru":
                        box["lru_gen"] = False
                    if blocked == "already":
                        box["anti_freeze"]["ms"] = 500
                    if blocked == "guard":
                        box["guard_cannot"] = "unavailable"
                    if blocked == "old":
                        box["guard_last"]["at"] = 100
                    if blocked == "single":
                        box["guard_last"]["held"] = False
                    if blocked == "invalid":
                        box["guard_last"]["available_mib"] = -1
                    if blocked == "no_psi" or i >= (1 if blocked == "spike" else 2):
                        s["machine"]["data"]["full_avg10"] = 0
                a = Readings()
                for i, free in enumerate([6, 8, 10, 12]):
                    result = read(a, i, configure, free)
                    if i < 3 or blocked != "none":
                        self.assertFalse(result)
                if blocked == "none":
                    self.assertEqual(result, {"kind": "anti_freeze", "available_gib": 1.0})


if __name__ == "__main__":
    unittest.main()

"""Synthetic telemetry and unit state for lane selection in the cockpit."""

import copy
import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "dashboard"), str(ROOT / "lanes")]
import engine_metrics
import lane_registry
import lifecycle
import spark_lanes as sl


NOW = 1000
LANES = lane_registry.LANES
UNITS = {lane: spec["unit"] for lane, spec in LANES.items()}
TEXT = {lane: spec["unit"] for lane, spec in LANES.items() if spec["kind"] == "text"}
Q, N = UNITS["27b"], UNITS["mistral-5-nano"]
PERIODS = dict(lifecycle=2, units=5, machine=1, room=5, lanes_startable=30, pending=30, speech=5, update=30)


def members(engine):
    return tuple(s["unit"] for s in LANES.values() if s["kind"] == "text" and s["engine"] == engine)


def cockpit():
    units = {unit: {"enabled": "", "active": "inactive"} for unit in UNITS.values()}
    targets = {target: lane for lane, spec in LANES.items() for target in spec["targets"]}
    data = {"lifecycle": {"engines": {}}, "units": {"units": units},
            "machine": {"box": {"fits": list(TEXT.values()), "targets": list(targets)}},
            "room": {"serving": None, "units": {}}, "lanes_startable": {}, "pending": {},
            "speech": {"installed": False}, "update": {}}
    cp = SimpleNamespace(
        lc=lifecycle, em=engine_metrics, UNIT_OF_LANE=UNITS, TARGET_PIN=targets,
        BESIDE_LANES={l: UNITS[l] for l in ("embeddings", "clipstral", "ocr")},
        VLLM_UNITS=members("vllm"), LLAMACPP_LANES=members("llamacpp"),
        KOLIBRI_UNIT=UNITS["kolibri"],
        TABLE_LANES={s["unit"]: (None, lane, s["served"]) for lane, s in LANES.items()
                     if s["engine"] == "vllm" and lane != "kolibri"},
        TENSORFOLD_LANES=members("tensorfold"), DS4_LANES=members("ds4"),
        ACTIONS={"unit": {"params": {"unit": list(UNITS.values()), "verb": ["start", "stop"]}}},
        PERIODS=PERIODS, JOB_LOCK=threading.Lock(), LIFE_LOCK=threading.Lock(),
        STATE_LOCK=threading.Lock(), LIFE={"states": {}, "enter": {}},
        LAST_RUN={}, unit_invocation=mock.Mock(return_value="invocation"),
        STATE={key: {"data": value, "ts": NOW} for key, value in data.items()},
        target_lane=targets.get, install_running=mock.Mock(return_value=None),
        pending_present=mock.Mock(return_value=False), lane_startable=mock.Mock(return_value=True),
        unit_target=mock.Mock(), api_key=mock.Mock(return_value="synthetic"),
        ENGINE_BASE="http://127.0.0.1:31000", CURRENT_ROUTES={"load": "/v1/loads?include=core"},
        LEGACY_ROUTES={"load": "/get_load"}, d=data)
    cp.unit_target.side_effect = lambda unit: copy.deepcopy(data["lifecycle"]["engines"][unit])
    return cp


def put(cp, lane, state="stopped"):
    unit = UNITS[lane]
    cp.d["units"]["units"][unit] = {"enabled": "disabled", "active": {
        "stopped": "inactive", "failed": "failed", "orphan": "inactive"}.get(state, "active")}
    target = next(iter(LANES[lane]["targets"]), None)
    engine = {"state": state, "target": target, "model": "Test/Configured",
              "detail": "private text", "held": None}
    cp.d["lifecycle"]["engines"][unit] = engine
    cp.LIFE["states"][unit] = state
    cp.LIFE["enter"][unit] = "12345" if state == "ready" else "0"
    cp.LAST_RUN[unit] = "invocation"
    runs = cp.LIFE.setdefault("ready_runs", {})
    if state == "ready":
        runs[unit] = (engine, cp.LIFE["enter"][unit], cp.LAST_RUN[unit])
    else:
        runs.pop(unit, None)
    cp.d["lanes_startable"][lane] = True
    cp.d["room"]["units"][unit] = {"fits": True, "verdict": "fits"}
    if state in lifecycle.BUSY_STATES and unit in lifecycle.ENGINE_UNITS:
        cp.d["room"]["serving"] = unit
    elif cp.d["room"]["serving"] == unit:
        cp.d["room"]["serving"] = None
    return engine


class Isolated(unittest.TestCase):
    def setUp(self):
        for path in ("socket.socket", "subprocess.Popen", "os.system"):
            patch = mock.patch(path, side_effect=AssertionError(path))
            guard = patch.start()
            self.addCleanup(patch.stop)
            self.addCleanup(guard.assert_not_called)
        self.cp = cockpit()
        patch = mock.patch("spark_lanes.http.client.HTTPConnection")
        self.connect = patch.start()
        self.addCleanup(patch.stop)
        self.http = self.connect.return_value

    def reply(self, body, status=200):
        if not isinstance(body, str):
            body = json.dumps(body)
        data = body.encode()
        return SimpleNamespace(status=status, length=len(data), read=mock.Mock(return_value=data))

    def serve(self, *bodies):
        self.http.getresponse.side_effect = [self.reply(b) if not isinstance(b, SimpleNamespace) else b
                                             for b in bodies]

    def rows(self):
        return {r["unit"]: r for r in sl.inventory(self.cp, now=NOW)}

    def read(self, unit=Q, **k):
        return sl.counts(self.cp, unit, now=k.pop("now", NOW), **k)

    def stop(self, **kw):
        return sl.resolve(self.cp, Q, "unit.stop", now=NOW, **kw)

    def refused(self, code, fn, *args, **kw):
        with self.assertRaises(sl.Refused) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.args, (code,))


class Inventory(Isolated):
    def test_exact_main_text_set_and_priority(self):
        for lane in LANES:
            put(self.cp, lane)
        rows = self.rows()
        self.assertEqual(len(rows), 17)
        self.assertEqual(set(rows), set(TEXT.values()))
        self.assertEqual(list(rows)[:2], [Q, N])
        self.assertTrue(all(r["action"] == "unit.start" for r in rows.values()))
        for lane, unit in TEXT.items():
            self.assertEqual(sl.resolve(self.cp, unit, "unit.start", now=NOW),
                             {"name": "unit", "params": {"verb": "start", "unit": unit}}, lane)
        self.connect.assert_not_called()

    def test_no_installed_lane_and_no_controller_io(self):
        self.assertEqual(self.rows(), {})
        put(self.cp, "27b").update(target="uncensored-fp8")
        r = self.rows()[Q]
        self.assertEqual(r["target"], "uncensored-fp8")
        self.assertNotIn("private", json.dumps(r))
        self.assertNotIn("Test/", json.dumps(r))
        for reader in (self.cp.unit_target, self.cp.lane_startable, self.cp.install_running, self.cp.pending_present):
            reader.assert_not_called()
        self.connect.assert_not_called()

    def test_custom_27b_is_never_relabelled_stock(self):
        e = put(self.cp, "27b")
        e.update(target=None)
        self.assertIsNone(self.rows()[Q]["target"])
        self.assertIsNone(sl.preflight(self.cp, Q, now=NOW))
        for unknown in ("", None, "/local/path", "./file"):
            e.update(model=unknown)
            self.assertEqual(self.rows()[Q]["error"], "target_unknown")

    def test_preserve_nano_and_muse_choices_without_switch(self):
        for lane, key, options in (("mistral-5-nano", "nano", {"window": "1m", "budget": "compact"}),
                                   ("muse-glimmer", "muse", {"window": "512k", "memory": "shared"})):
            unit = TEXT[lane]
            put(self.cp, lane)[key] = options
            before = copy.deepcopy(self.cp.STATE)
            cmd = sl.resolve(self.cp, unit, "unit.start", now=NOW)
            self.assertEqual(cmd, {"name": "unit", "params": {"unit": unit, "verb": "start"}})
            self.assertEqual(self.cp.STATE, before)
            self.cp.unit_target.side_effect = lambda u: {**self.cp.d["lifecycle"]["engines"][u], key: {}}
            self.refused("target_changed", sl.preflight, self.cp, unit, now=NOW)
            self.cp.unit_target.side_effect = lambda u: copy.deepcopy(self.cp.d["lifecycle"]["engines"][u])

    def test_only_exact_unit_and_two_verbs(self):
        put(self.cp, "27b")
        for unit in ("27b", "qwen38-sglang", Q + " ", None, [], {}, UNITS["image"], UNITS["transcribe"],
                     UNITS["ocr"], UNITS["embeddings"], UNITS["speech"]):
            self.refused("unknown_unit", sl.resolve, self.cp, unit, "unit.start", now=NOW)
        for action in (None, {}, "unit.restart", "unit.enable", "switch", "load", "unit.start "):
            self.refused("invalid_action", sl.resolve, self.cp, Q, action, now=NOW)
        self.refused("not_installed", sl.resolve, self.cp, N, "unit.start", now=NOW)
        self.cp.lane_startable.assert_not_called()

    def test_unknown_stale_invalid_and_nonlocal_snapshots(self):
        put(self.cp, "27b")
        for name in ("machine", "units", "lifecycle", "pending", "room", "update", "lanes_startable"):
            original = self.cp.STATE[name]
            for sample in ({}, {"ts": NOW, "data": {"error": "private"}},
                           dict(original, ts=NOW + 1), dict(original, ts=NOW - 120),
                           dict(original, ts=float("nan")), dict(original, ts=True),
                           dict(original, data=dict(original["data"], node_id="another"))):
                self.cp.STATE[name] = sample
                r = self.rows()[Q]
                self.assertIsNone(r["action"], (name, sample))
                self.assertIn(r["error"], ("state_unknown", "state_stale"))
                self.assertNotIn("private", json.dumps(r))
            self.cp.STATE[name] = original

    def test_only_ready_previous_engine_can_be_replaced(self):
        put(self.cp, "27b", "ready")
        put(self.cp, "mistral-5-nano")
        r = self.rows()
        self.assertEqual(r[Q]["action"], "unit.stop")
        self.assertTrue(r[N]["available"])
        self.assertIsNone(r[N]["action"])
        self.assertEqual(r[N]["error"], "engine_busy")
        self.assertEqual(sl.preflight(self.cp, N, replacing=Q, now=NOW), "mistral-5-nano")
        self.refused("engine_busy", sl.resolve, self.cp, N, "unit.start", now=NOW)
        self.refused("not_ready", sl.preflight, self.cp, N, replacing=N, now=NOW)
        for state in ("starting", "loading-weights", "wedged", "degraded", "stopping", "orphan"):
            put(self.cp, "27b", state)
            self.assertEqual(self.rows()[N]["error"], "engine_conflict")
        put(self.cp, "27b")
        put(self.cp, "image", "ready")
        self.assertEqual(self.rows()[N]["error"], "engine_conflict")

    def test_check_target_before_interruption(self):
        cp = self.cp
        put(cp, "27b", "ready")
        put(cp, "mistral-5-nano")
        def verify(error):
            self.assertEqual(self.rows()[N]["error"], error)
            self.refused(error, sl.preflight, cp, N, replacing=Q, now=NOW)
        cp.d["pending"][N] = []
        verify("pending_update")
        cp.d["pending"].clear()
        for value in (False, None, 1):
            cp.d["lanes_startable"]["mistral-5-nano"] = value
            verify("not_startable")
        cp.d["lanes_startable"]["mistral-5-nano"] = True
        cp.d["room"]["units"][N].update(fits=False)
        verify("insufficient_room")
        cp.d["room"]["units"].pop(N)
        verify("room_unknown")
        cp.d["room"]["units"][N] = {"fits": True}
        cp.d["machine"]["box"]["fits"].remove(N)
        verify("unsupported_box")
        self.connect.assert_not_called()

    def test_side_services_are_never_stopped(self):
        for lane, side in (("mistral-5-nano", "ocr"), ("mistral-5-nano", "clipstral"),
                           ("deepseek-v41", "embeddings"), ("qwen4-35b", "ocr"),
                           ("nemotron-super", "clipstral"), ("kolibri", "ocr")):
            self.cp = cockpit()
            put(self.cp, lane)
            put(self.cp, side, "ready")
            self.assertEqual(self.rows()[TEXT[lane]]["error"], "side_busy")
        self.cp = cockpit()
        put(self.cp, "deepseek-v41")
        self.cp.d["speech"].update(installed=True, active="active")
        self.assertEqual(self.rows()[TEXT["deepseek-v41"]]["error"], "side_busy")

    def test_start_rechecks_real_gates_and_state(self):
        cp = self.cp
        put(cp, "27b")
        with cp.JOB_LOCK:
            self.refused("job_busy", sl.preflight, cp, Q, now=NOW)
        cp.install_running.return_value = {"started": 1}
        self.refused("installer_busy", sl.preflight, cp, Q, now=NOW)
        cp.install_running.return_value = None
        cp.pending_present.return_value = True
        self.refused("pending_update", sl.preflight, cp, Q, now=NOW)
        cp.pending_present.return_value = False
        cp.lane_startable.return_value = False
        self.refused("not_startable", sl.preflight, cp, Q, now=NOW)
        cp.lane_startable.side_effect = lambda lane: bool(put(cp, "flash", "ready"))
        self.refused("engine_busy", sl.preflight, cp, Q, now=NOW)



def loads(running, waiting):
    return {"loads": [{"dp_rank": 0, "num_running_reqs": running, "num_waiting_reqs": waiting}]}


class Counts(Isolated):
    def setUp(self):
        super().setUp()
        put(self.cp, "27b", "ready")

    def test_strict_modern_and_legacy_load(self):
        self.serve(loads(2, 3), self.reply("", 404), [{"num_reqs": 5, "num_waiting_reqs": 3}])
        for _ in range(2):
            self.assertEqual(self.read(), dict(running=2, waiting=3, total=5, error=None))
        calls = self.http.request.call_args_list
        self.assertEqual([c.args[1] for c in calls], ["/v1/loads?include=core"] * 2 + ["/get_load"])
        self.assertTrue(all(c.args[0] == "GET" for c in calls))
        self.assertEqual(self.http.close.call_count, 3)

    def test_multiple_schedulers_and_invalid_rank_sets(self):
        a = dict(dp_rank=1, num_running_reqs=2, num_waiting_reqs=3)
        b = dict(dp_rank=0, num_running_reqs=1, num_waiting_reqs=1)
        self.serve({"loads": [a, b]}, {"loads": [a, a]}, {"loads": [a]},
                   {"loads": [b, dict(a, dp_rank=2)]}, {"loads": [a, dict(b, num_running_reqs=-1)]})
        self.assertEqual(self.read(), dict(running=3, waiting=4, total=7, error=None))
        for _ in range(4):
            self.assertEqual(self.read()["error"], "counts_invalid")

    def test_unreliable_measurement_is_never_zero(self):
        for body in ([], {}, {"loads": []}, {"loads": [{}]}, {"loads": [{"num_running_reqs": 0}]},
                     loads(0, None), loads(-1, 0), loads("0", 0), loads(0.0, 0), loads(0, False),
                     loads(0, 2**65), loads(float("nan"), 0), self.reply("", 403),
                     self.reply("", 302), self.reply(""), "broken"):
            self.serve(body)
            row = self.read()
            self.assertIsNotNone(row["error"], body)
            for k in ("running", "waiting", "total"):
                self.assertIsNone(row[k])
        self.serve(self.reply("", 404), [{"num_reqs": 1, "num_waiting_reqs": 2}])
        self.assertIsNone(self.read()["total"])

    def test_paired_prometheus_gauges_for_every_non_sglang_backend(self):
        pages = {
            "mistral-5-nano": (
                'vllm:num_requests_running{engine="0",model_name="mistral-5-nano"} 2.0\n'
                'vllm:num_requests_waiting{model_name="mistral-5-nano",engine="0"} 3.0\n'
                'vllm:num_requests_waiting_by_reason{reason="capacity"} 3.0\n'),
            "flash-unsloth": "llamacpp:requests_processing 2\nllamacpp:requests_deferred 3\n",
            "deepseek-v41": "ds4_requests_inflight 5\nds4_queue_depth 3\n",
            "qwen4-35b-fp8": "tensorfold:requests_running 2\ntensorfold:requests_waiting 3\n",
        }
        for lane, page in pages.items():
            self.cp = cockpit()
            put(self.cp, lane, "ready")
            self.serve(page)
            self.assertEqual(self.read(TEXT[lane]), dict(running=2, waiting=3, total=5, error=None))
            self.assertEqual(self.http.request.call_args.args, ("GET", "/metrics"))
            if lane == "deepseek-v41":
                self.cp.api_key.assert_not_called()
                self.assertEqual(self.http.request.call_args.kwargs["headers"], {})

    def test_no_assumption_on_missing_or_inconsistent_gauges(self):
        put(self.cp, "27b")
        put(self.cp, "mistral-5-nano", "ready")
        r = 'vllm:num_requests_running{engine="0"} '
        q = 'vllm:num_requests_waiting{engine="0"} '
        valid = r + "1\n" + q + "3\n"
        second = valid.replace('engine="0"', 'engine="1"')
        self.serve(valid + second)
        self.assertEqual(self.read(N), dict(running=2, waiting=6, total=8, error=None))
        for page in ("# HELP vllm:num_requests_running\n", r + "0", q + "0", valid + valid,
                     valid + second.splitlines()[1], r + "0\n" + q.replace('"0"', '"1"') + "0",
                     r + "0\n" + q + "-1", r + "0\n" + q + "0.5",
                     valid + second.replace(" 1\n", " NaN\n"), valid + r + "bad\n",
                     r + "0\n" + q + "1e-500", r + "0\n" + q + "0 1",
                     "ds4_requests_inflight 0\nds4_queue_depth 0\n"):
            self.serve(page)
            self.assertEqual(self.read(N)["error"], "counts_invalid", page)

    def test_vllm_model_mismatch_cannot_clear_a_different_lane(self):
        put(self.cp, "27b")
        put(self.cp, "mistral-5-nano", "ready")
        self.serve('vllm:num_requests_running{model_name="kolibri-1"} 0\n'
                   'vllm:num_requests_waiting{model_name="kolibri-1"} 0\n')
        self.assertEqual(self.read(N)["error"], "state_changed")

    def test_display_cache_only_for_same_cockpit_and_activation(self):
        self.cp.STATE["engine_fast"] = {"data": {"load": [{"num_reqs": 0, "num_waiting_reqs": 0}]}, "ts": NOW}
        self.assertIsNone(self.read(fresh=False)["total"])
        self.connect.assert_not_called()
        self.serve(loads(1, 3))
        row = self.read()
        row["total"] = 0
        self.assertEqual(self.read(fresh=False, now=NOW + 3)["total"], 4)
        self.cp.STATE["machine"]["ts"] = NOW + 7
        self.assertEqual(self.read(fresh=False, now=NOW + 7)["error"], "counts_stale")
        self.cp.LIFE["enter"][Q] = "12346"
        self.assertIsNone(self.read(fresh=False)["total"])
        self.cp = cockpit()
        put(self.cp, "27b", "ready")
        self.assertIsNone(self.read(fresh=False)["total"])
        self.assertEqual(self.connect.call_count, 1)

    def test_no_stale_zero_after_error_or_overlap(self):
        self.serve(loads(0, 0))
        self.assertEqual(self.read()["total"], 0)
        self.http.getresponse.side_effect = TimeoutError("private")
        row = self.read()
        self.assertIsNone(row["total"])
        self.assertNotIn("private", json.dumps(row))
        self.assertIsNone(self.read(fresh=False)["total"])
        def changed():
            self.cp.LIFE["enter"][Q] = "777"
            return self.reply(loads(0, 0))
        self.http.getresponse.side_effect = changed
        self.assertEqual(self.read()["error"], "state_changed")
        self.assertIsNone(self.read(fresh=False)["total"])

    def test_slow_truncated_and_overlong_reads(self):
        truncated = self.reply(loads(0, 0))
        truncated.length += 5
        self.serve(loads(0, 0), truncated, " " * (sl._PAYLOAD_LIMIT + 1))
        with mock.patch.object(sl.time, "monotonic", side_effect=[100, 104]):
            self.assertEqual(self.read()["error"], "counts_stale")
        self.assertEqual(self.read()["error"], "counts_invalid")
        self.assertEqual(self.read()["error"], "counts_invalid")

    def test_out_of_order_reads_cannot_replace_the_latest(self):
        def finish_after_new_read():
            self.serve(loads(2, 1))
            self.assertEqual(self.read()["total"], 3)
            return self.reply(loads(0, 0))
        self.http.getresponse.side_effect = finish_after_new_read
        self.assertEqual(self.read()["error"], "counts_stale")
        self.assertEqual(self.read(fresh=False)["total"], 3)

    def test_stale_lifecycle_invalidates_previous_display_even_on_recovery(self):
        self.serve(loads(0, 0))
        self.assertEqual(self.read()["total"], 0)
        self.cp.STATE["lifecycle"]["ts"] = NOW - 60
        self.assertEqual(self.read()["error"], "state_stale")
        self.cp.STATE["lifecycle"]["ts"] = NOW
        self.assertIsNone(self.read(fresh=False)["total"])

    def test_stop_refuses_a_half_published_new_invocation(self):
        self.cp.LAST_RUN[Q] = "new"
        self.cp.unit_invocation.return_value = "new"
        self.refused("state_changed", self.stop)
        self.connect.assert_not_called()

    def test_stop_rejects_an_activation_change_before_sampler_catches_up(self):
        self.serve(loads(0, 0), loads(1, 0))
        self.cp.unit_invocation.return_value = "other"
        self.refused("state_changed", self.stop)
        self.cp.unit_invocation.return_value = None
        self.refused("state_changed", self.stop, interrupt_count=1)

    def test_duplicate_json_field_cannot_override_a_positive_count(self):
        self.serve('{"loads":[{"num_running_reqs":2,"num_running_reqs":0,"num_waiting_reqs":0}]}')
        self.refused("counts_invalid", self.stop)

    def test_unknown_unit_foreign_engine_and_wrong_activation_do_not_probe(self):
        for unit in (N, "27b", "no", UNITS["image"], None):
            self.assertIsNone(self.read(unit)["total"])
        for url in ("http://192.0.2.1:31000", "http://example.invalid", "http://127.0.0.1:31000/path"):
            self.cp.ENGINE_BASE = url
            self.assertIsNone(self.read()["total"])
        self.cp.api_key.assert_not_called()
        self.connect.assert_not_called()

    def test_stop_recounts_even_after_zero_and_explicit_confirmation(self):
        self.serve(loads(0, 0), loads(1, 2), loads(0, 0), loads(3, 1), loads(1, 2), loads(0, 0))
        self.assertEqual(self.read()["total"], 0)
        self.refused("requests_busy", self.stop)
        self.refused("requests_changed", self.stop, interrupt_count=3)
        self.refused("requests_changed", self.stop, interrupt_count=3)
        expected = {"name": "unit", "params": {"unit": Q, "verb": "stop"}}
        self.assertEqual(self.stop(interrupt_count=3), expected)
        self.assertEqual(self.stop(), expected)
        self.assertEqual(self.connect.call_count, 6)

    def test_confirmation_must_be_an_exact_positive_integer_on_stop(self):
        for value in (True, False, 0, -1, 1.0, "1", [1], {}):
            self.refused("invalid_interrupt_count", self.stop, interrupt_count=value)
        self.refused("invalid_interrupt_count", sl.resolve, self.cp, N, "unit.start",
                     now=NOW, interrupt_count=2)
        self.connect.assert_not_called()
        self.serve(loads(None, 1), loads(1, 0))
        self.refused("counts_invalid", self.stop, interrupt_count=1)
        self.refused("requests_busy", self.stop)


if __name__ == "__main__":
    unittest.main()

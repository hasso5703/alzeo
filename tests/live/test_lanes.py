"""Test Live preflight and lane changes with isolated cockpit fixtures."""

import importlib
import itertools
import runpy
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dashboard"))

NANO = "qwen38-mistral-5-nano.service"
OLD = "qwen38-27b.service"
SIDE = "qwen38-side.service"


class LanesRefused(ValueError):
    pass


def _recent(ts, now, limit):
    return (
        type(ts) in (float, int)
        and type(now) in (float, int)
        and ts > 0
        and now >= ts
        and now - ts <= limit
    )


lanes_stub = types.ModuleType("spark_lanes")
lanes_stub.Refused = LanesRefused
lanes_stub._recent = _recent
lanes_stub._View = lambda cp, now: cp.view
lanes_stub.counts = lambda cp, unit: cp.counts
lanes_stub.resolve = lambda cp, unit, action: cp.resolve(unit, action)
lanes_stub._get = lambda cp, engine, path: cp.metrics
lanes_stub.text_units = lambda cp: set(cp.view.lanes)
lanes_stub.preflight = lambda cp, unit, replacing=None: cp.preflight(unit, replacing)
gate_stub = types.ModuleType("spark_gate")
gate_stub.Gate = lambda cp: cp.gate

with mock.patch.dict(sys.modules, {"spark_lanes": lanes_stub, "spark_gate": gate_stub}):
    for _name in ("live_plan", "live_lanes"):
        sys.modules.pop(_name, None)
    plan = importlib.import_module("live_plan")
    live = importlib.import_module("live_lanes")

Refused = plan.Refused
OLD_STATE = {
    "unit": OLD,
    "activation": (OLD, "1", "r"),
    "lane": "27b",
    "old_stamp": "a",
    "profile": ("128k", "fast"),
    "nano_stamp": "n",
    "off": None,
}
PUBLIC = {
    "loaded": False,
    "warnings": [],
    "nano": {"install": False, "fits": True, "build": 0},
}
RECORD = {
    "lane": "27b",
    "unit": OLD,
    "profile": ("128k", "fast"),
    "old_stamp": "a",
    "nano_stamp": "n",
    "off": "n",
    "activation": (NANO, "1", "run-1"),
    "changed": True,
}


class View:
    def __init__(self):
        self.current = None
        self.lanes = {OLD: "27b", NANO: "mistral-5-nano"}
        self.states, self.sides = {}, {}
        self.act = (NANO, "1", "run-1")

    def activation(self, unit):
        return self.act

    def engine(self, unit):
        return self.sides.get(unit)


def make_cp(tmp):
    tmp = Path(tmp)
    meminfo = tmp / "meminfo"
    meminfo.write_text("MemTotal: 131072000 kB\nMemAvailable: 104857600 kB\n")
    return types.SimpleNamespace(
        MISTRAL_5_NANO_UNIT=NANO,
        MISTRAL_5_NANO_UNIT_PATH=tmp / NANO,
        CONFIG_DIR=tmp,
        REPO_DIR=tmp,
        ROOM_MEMINFO=meminfo,
        DRY_RUN=False,
        PROXY_BASE="http://127.0.0.1:8080",
        STATE_LOCK=threading.Lock(),
        STATE={},
        PERIODS={"gpu": 2},
        JOB_LOCK=threading.Lock(),
        JOBS_MUTEX=threading.Lock(),
        JOBS={},
        UNIT_PATHS={},
        on_demand_unit_path=lambda unit: tmp / unit,
        view=View(),
        lc=types.SimpleNamespace(NANO_SEPARATE=(SIDE,)),
        gate=mock.Mock(),
        preflight=mock.Mock(),
        counts={"total": 0},
        install_running=mock.Mock(return_value=False),
        pending_present=mock.Mock(return_value=False),
        lane_startable=mock.Mock(return_value=True),
        start_action=mock.Mock(side_effect=AssertionError("action interdite")),
        resolve=mock.Mock(side_effect=AssertionError("resolve interdit")),
        unit_target=mock.Mock(
            return_value={
                "target": plan.TARGET,
                "nano": {"window": "256k", "budget": "compact"},
            }
        ),
        room_table=mock.Mock(
            return_value={
                "units": {
                    NANO: {"kind": "share", "extra_mib": 1000, "images_mib": 5000}
                }
            }
        ),
        _NANO_OPTIONS={"256k": {"memory": {"compact": 0.75}}},
        lane_holds_mib=mock.Mock(return_value=(50000,)),
        en=types.SimpleNamespace(ENGINES={NANO: {"unit_image": "img"}}),
        nano_recipe_image_id=mock.Mock(return_value="sha256:abc"),
        load_plan=mock.Mock(
            return_value={
                "state": "complete",
                "need_bytes": 10**10,
                "free": 10**12,
                "docker_free": 10**12,
                "shared_disk": True,
            }
        ),
    )


class Base(unittest.TestCase):
    def setUp(self):
        for name in ("run", "check_output", "Popen", "call"):
            patcher = mock.patch.object(
                subprocess, name, side_effect=AssertionError("no real processes")
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cp = make_cp(self.tmp)

    def refused(self, reason, fn, *args, **kw):
        with self.assertRaises(Refused) as ctx:
            fn(*args, **kw)
        self.assertEqual(str(ctx.exception), reason)


class PlanTests(Base):
    def test_digest_and_stamp(self):
        self.assertEqual(plan.digest({"a": 1, "b": 2}), plan.digest({"b": 2, "a": 1}))
        f = self.tmp / "x"
        self.assertIsNone(plan.stamp(f))
        f.write_text("a")
        first = plan.stamp(f)
        f.write_text("ab")
        self.assertNotEqual(first, plan.stamp(f))

    def test_missing_or_unrecognized_profile(self):
        self.assertIsNone(plan.profile(self.cp))
        self.cp.MISTRAL_5_NANO_UNIT_PATH.write_text("")
        self.assertEqual(plan.profile(self.cp), plan.PROFILE)
        for target in (
            {"target": "autre", "nano": {"window": "256k", "budget": "compact"}},
            {"target": plan.TARGET, "nano": {"window": "256k"}},
        ):
            self.cp.unit_target.return_value = target
            self.refused("unknown_profile", plan.profile, self.cp)

    def test_memory_unreadable(self):
        for text in (
            "MemTotal: 1024 kB\nMemAvailable: 4096 kB\n",
            "MemAvailable: 4096 kB\n",
        ):
            self.cp.ROOM_MEMINFO.write_text(text)
            self.refused("memory_unknown", plan.memory, self.cp, loaded=True)
        self.cp.ROOM_MEMINFO.write_text(
            "MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n"
        )
        self.cp.room_table.return_value = {"units": {NANO: {"kind": "fixed"}}}
        self.refused("memory_unknown", plan.memory, self.cp, loaded=False)

    def test_ignore_stale_memory_reclaim(self):
        self.cp.STATE["gpu"] = {"ts": 1.0, "data": {"procs": []}}
        ram = plan.memory(self.cp, loaded=False, replacing=OLD)
        self.assertEqual(
            (ram["reclaim"], ram["required"], ram["fits"]), (0, 112360, None)
        )
        self.cp.lane_holds_mib.assert_not_called()
        self.cp.STATE["gpu"]["ts"] = time.time()
        self.assertTrue(plan.memory(self.cp, loaded=False, replacing=OLD)["fits"])

    def test_temporary_profile_refuses_to_replace_custom_service(self):
        unit = self.cp.MISTRAL_5_NANO_UNIT_PATH
        unit.write_bytes(b"custom")
        with mock.patch.object(plan, "render_unit", return_value=b"managed"):
            self.refused(
                "custom_profile", plan.profile_files, self.cp, ("1m", "dedicated")
            )
        self.assertEqual(unit.read_bytes(), b"custom")

    def test_disk(self):
        self.cp.MISTRAL_5_NANO_UNIT_PATH.touch()
        self.cp.nano_recipe_image_id.return_value = None
        self.cp.load_plan.return_value["docker_free"] = 10**9
        d = plan.disk(self.cp)
        self.assertEqual(
            (d["build"], d["fits"], d["install"]), (plan.BUILD_BYTES, False, True)
        )
        self.cp.load_plan.return_value["need_bytes"] = None
        self.assertIsNone(plan.disk(self.cp)["fits"])

    def test_snapshot_refused(self):
        self.cp.install_running.return_value = True
        self.refused("installer_busy", plan.snapshot, self.cp)
        self.cp.install_running.return_value = False
        self.cp.pending_present.side_effect = lambda u: u == NANO
        self.refused("pending_update", plan.snapshot, self.cp)
        self.cp.pending_present.side_effect = lambda u: u == OLD
        self.cp.view.current = OLD
        self.refused("pending_update", plan.snapshot, self.cp)
        self.cp.view.current = "qwen38-other.service"
        self.refused("other_engine", plan.snapshot, self.cp)

    def test_non_loopback_proxy(self):
        for base in (
            "http://10.0.0.1:80",
            "http://u@127.0.0.1:80",
            "http://127.0.0.1:80/x",
            "http://127.0.0.1",
            "ftp://localhost:21",
            "http://localhost:80?q",
        ):
            self.cp.PROXY_BASE = base
            self.refused("proxy_unavailable", plan.port, self.cp)
        self.cp.PROXY_BASE = "http://localhost:8080/"
        self.assertEqual(plan.port(self.cp).port, 8080)

    def test_changes_or_repair_during_plan(self):
        state = {"unit": None, "profile": None, "lane": None, "off": None}
        engine = mock.Mock()
        common = {
            "installation": mock.Mock(return_value={"ready": True}),
            "guards": mock.Mock(return_value=[]),
            "traffic": mock.Mock(),
            "memory": mock.Mock(),
            "port": mock.Mock(),
            "engine": engine,
        }
        with mock.patch.multiple(
            plan,
            snapshot=mock.Mock(side_effect=[state, dict(state, off="x")]),
            disk=mock.Mock(return_value={"install": False, "build": 0}),
            **common,
        ):
            self.refused("state_changed", plan.make, self.cp, self.tmp)
        loaded = dict(state, unit=NANO, profile=plan.PROFILE)
        with mock.patch.multiple(
            plan,
            snapshot=mock.Mock(return_value=loaded),
            disk=mock.Mock(return_value={"install": True}),
            **common,
        ):
            self.refused("nano_repair", plan.make, self.cp, self.tmp)
        engine.assert_not_called()


class SwitchTests(Base):
    def setUp(self):
        super().setUp()
        self.fresh()

    def fresh(self):
        self.cp = make_cp(self.tmp)
        self.stages, self.saves, self.mocks = [], [], {}
        ticks = itertools.count(0, 10)
        self.sw = live.Switch(
            self.cp,
            lambda name, **kw: self.stages.append(name),
            self.saves.append,
            lambda: False,
            clock=lambda: next(ticks),
            sleep=lambda s: None,
        )
        self.sw.stop, self.sw.set_profile, self.sw.start = (
            mock.Mock(),
            mock.Mock(),
            mock.Mock(),
        )
        self.patch_plan()

    def patch_plan(self, **values):
        defaults = {
            "snapshot": dict(OLD_STATE),
            "guards": [],
            "memory": {"fits": True},
            "stamp": "n",
            "profile_files": ["previous", "temporary"],
            "lane_stamp": "a",
            "engine": ("engine",),
        }
        for name, value in dict(defaults, **values).items():
            kw = {"side_effect": value} if callable(value) else {"return_value": value}
            patcher = mock.patch.object(plan, name, **kw)
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def assert_rien(self):
        self.sw.stop.assert_not_called()
        self.sw.set_profile.assert_not_called()
        self.sw.start.assert_not_called()
        self.assertEqual(self.saves, [])

    def test_recovery_is_persisted_before_the_first_stop(self):
        self.sw.stop.side_effect = lambda *a: self.assertEqual(
            self.saves[0]["old_activation"], OLD_STATE["activation"]
        )
        self.sw.use(dict(OLD_STATE), PUBLIC)
        self.sw.stop.assert_called_once()

    def test_refused_wait_clears_record(self):
        self.sw.stop.side_effect = Refused("counts_unknown")
        self.refused("counts_unknown", self.sw.use, dict(OLD_STATE), PUBLIC)
        self.assertIsNone(self.saves[-1])
        self.sw.set_profile.assert_not_called()

    def test_cancelled_before_stop_leaves_no_restore(self):
        self.sw.stop.side_effect = Refused("cancelled")
        self.refused("cancelled", self.sw.use, dict(OLD_STATE), PUBLIC)
        self.assertIsNone(self.saves[-1])

    def test_memory_taken_during_drain_does_not_stop_the_live_engine(self):
        for unit in (NANO, OLD):
            with self.subTest(unit=unit):
                self.fresh()
                del self.sw.stop  # exercise the real drain and gate
                lane = "mistral-5-nano" if unit == NANO else "27b"
                record = dict(RECORD, unit=unit, lane=lane)
                self.patch_plan(
                    snapshot=dict(OLD_STATE, unit=NANO, activation=record["activation"]),
                    traffic={"requests": 0, "proxy": 0},
                )
                self.mocks["traffic"].side_effect = [
                    {"requests": 2, "proxy": 1},
                    {"requests": 0, "proxy": 0},
                ]

                def consume(_):
                    self.mocks["memory"].return_value = {"fits": False}
                    self.cp.preflight.side_effect = LanesRefused("insufficient_room")

                self.sw.sleep = consume
                with self.assertRaisesRegex((Refused, LanesRefused), "memory|insufficient_room"):
                    self.sw.restore(record)
                self.assertEqual(self.mocks["traffic"].call_count, 2)
                if unit == NANO:
                    self.mocks["memory"].assert_called_with(
                        self.cp,
                        loaded=False,
                        replacing=NANO,
                        profile_key=record["profile"],
                        audio=False,
                    )
                self.cp.gate.acquire.assert_not_called()
                self.cp.start_action.assert_not_called()
                self.assertNotIn(None, self.saves)

    def test_restore_retries_a_stale_gpu_sample_before_entering_the_gate(self):
        self.sw.clock = itertools.count().__next__
        record = dict(RECORD, unit=NANO, lane="mistral-5-nano")
        self.patch_plan(
            snapshot=dict(OLD_STATE, unit=NANO, activation=record["activation"]),
            memory=mock.Mock(side_effect=[{"fits": None}, {"fits": True}]),
        )
        self.sw.restore(record)
        self.assertEqual(self.mocks["memory"].call_count, 2)
        self.sw.stop.assert_called_once()
        self.sw.start.assert_called_once()

    def test_previous_nano_no_longer_fits_before_restore(self):
        self.patch_plan(
            snapshot=dict(OLD_STATE, unit=NANO, activation=RECORD["activation"]),
            memory={"fits": False},
        )
        record = dict(RECORD, unit=NANO, lane="mistral-5-nano")
        self.refused("memory", self.sw.restore, record)
        self.assert_rien()

    def test_no_previous_lane_needs_no_start_memory_to_restore(self):
        self.patch_plan(
            snapshot=dict(OLD_STATE, unit=NANO, activation=RECORD["activation"]),
            memory={"fits": False},
        )
        record = dict(RECORD, unit=None, lane=None, changed=False)
        self.sw.restore(record)
        self.sw.stop.assert_called_once()
        self.mocks["memory"].assert_not_called()
        self.assertIsNone(self.saves[-1])

    def test_memory_not_released_keeps_the_original_profile(self):
        def low_memory(cp, *, loaded, replacing=None, **kw):
            return {"fits": bool(replacing)}

        self.patch_plan(memory=low_memory)
        self.refused("memory", self.sw.use, dict(OLD_STATE), PUBLIC)
        self.sw.stop.assert_called_once()
        self.sw.set_profile.assert_not_called()
        self.sw.start.assert_not_called()
        self.assertFalse(self.saves[-1]["changed"])
        self.assertEqual(self.saves[-1]["unit"], OLD)

    def test_wait_for_new_counts_before_stop(self):
        self.patch_plan(traffic={"requests": None, "proxy": 0})
        self.refused(
            "counts_unknown", live.Switch.stop, self.sw, dict(OLD_STATE), mock.Mock()
        )
        self.assertGreater(self.mocks["traffic"].call_count, 1)
        self.cp.gate.acquire.assert_not_called()

    def test_stop_dispatch_rechecks_cancellation(self):
        self.cp.resolve.side_effect = None
        self.cp.resolve.return_value = {
            "name": "unit",
            "params": {"unit": OLD, "verb": "stop"},
        }
        self.patch_plan(traffic={"requests": 0, "proxy": 0})

        def pinned(*_):
            self.sw.cancelled = lambda: True
            return True

        self.cp.gate.pin.side_effect = pinned
        self.refused(
            "cancelled", live.Switch.stop, self.sw, dict(OLD_STATE), mock.Mock()
        )
        self.cp.gate.release.assert_called_once()
        self.cp.start_action.assert_not_called()

    def test_keep_previous_lane_running_if_restoring_inactive_profile_fails(self):
        self.patch_plan(snapshot=dict(OLD_STATE, unit=None, activation=None))
        self.sw.set_profile.side_effect = Refused("profile_changed")
        previous = dict(RECORD)
        self.refused("profile_changed", self.sw.restore, previous)
        self.sw.start.assert_called_once_with(OLD, mock.ANY)
        self.assertNotIn(None, self.saves)
        self.patch_plan(snapshot=dict(OLD_STATE))
        self.sw.set_profile.side_effect = None
        self.sw.restore(previous)
        self.sw.start.assert_called_once()
        self.assertEqual(self.sw.set_profile.call_count, 2)
        self.assertEqual(self.saves[-1], None)

    def test_never_start_nano_before_its_previous_profile_is_in_place(self):
        self.patch_plan(snapshot=dict(OLD_STATE, unit=None, activation=None))
        self.sw.set_profile.side_effect = Refused("profile_changed")
        rec = dict(RECORD, unit=NANO, lane="mistral-5-nano")
        self.refused("profile_changed", self.sw.restore, rec)
        self.sw.start.assert_not_called()
        self.assertNotIn(None, self.saves)

    def test_already_running_previous_lane_does_not_restart(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.fresh()
                record = dict(RECORD, old_activation=(OLD, "2", "old"), changed=changed)
                self.sw.restore(record)
                self.sw.stop.assert_not_called()
                self.sw.start.assert_not_called()
                self.assertEqual(self.sw.set_profile.call_count, int(changed))
                self.assertEqual(self.saves, [None])

    def test_confirmed_activation_gets_longer_than_a_missing_bus(self):
        self.cp.run = mock.Mock(
            side_effect=["ActiveState=activating\nJob=45\n"] * 21
            + ["ActiveState=active\nJob=\n"]
        )
        self.sw.wait_unit_job(NANO, "start")
        self.assertEqual(self.cp.run.call_count, 22)

    def test_missing_invocation_does_not_adopt_a_stale_run(self):
        cp, old, new = self.cp, "b" * 32, "a" * 32
        cp.view.act = (NANO, "1", new)
        cp.resolve = mock.Mock(
            return_value={"name": "unit", "params": {"unit": NANO, "verb": "start"}}
        )
        cp.start_action.side_effect = None
        cp.start_action.return_value = (202, {"job": "s"})
        job = cp.JOBS["s"] = types.SimpleNamespace(status="running")
        observed = iter([None, old])
        cp.unit_invocation = mock.Mock(
            side_effect=lambda u: (
                new
                if job.status == "done"
                else old
                if cp.start_action.called
                else next(observed)
            )
        )

        def advance(_):
            if cp.start_action.called:
                job.status = "done"

        self.sw.sleep = advance
        live.Switch.start(self.sw, NANO, mock.Mock(), {"activation": None})
        self.assertEqual([x.get("invocation") for x in self.saves], [new])

    def test_unavailable_invocation_does_not_start_a_temporary_profile(self):
        cp = self.cp
        cp.resolve = mock.Mock(
            return_value={"name": "unit", "params": {"unit": NANO, "verb": "start"}}
        )
        cp.unit_invocation = mock.Mock(return_value=None)
        self.refused(
            "state_unknown",
            live.Switch.start,
            self.sw,
            NANO,
            mock.Mock(),
            {"activation": None},
        )
        cp.start_action.assert_not_called()

    def test_failed_start_waits_for_systemd_before_releasing_client_lock(self):
        cp = self.cp
        cp.start_action.side_effect = None
        cp.start_action.return_value = (202, {"job": "request"})
        cp.JOBS["request"] = types.SimpleNamespace(status="failed")
        cp.run = mock.Mock(
            side_effect=[
                "ActiveState=activating\nJob=45\n",
                "ActiveState=active\nJob=\n",
            ]
        )
        self.refused(
            "start_failed", self.sw.action, "unit", {"unit": NANO, "verb": "start"}
        )
        self.assertEqual(cp.run.call_count, 2)

    def test_restore_delayed_start_by_invocation(self):
        mine = dict(OLD_STATE, unit=NANO, activation=(NANO, "2", "run-2"))
        self.patch_plan(snapshot=mine)
        self.sw.restore(dict(RECORD, activation=None, invocation="run-2"))
        self.cp.preflight.assert_called_once_with(OLD, NANO)
        self.sw.stop.assert_called_once()
        self.sw.set_profile.assert_called_once()
        self.sw.start.assert_called_once()
        self.assertIsNone(self.saves[-1])

    def test_recognize_our_change_after_an_incomplete_switch_only(self):
        import hashlib

        known = [hashlib.sha256(t).hexdigest() for t in (b"old", b"new")]
        record = dict(RECORD, changed=False, profiles=known)
        self.cp.MISTRAL_5_NANO_UNIT_PATH.write_bytes(b"new")
        self.patch_plan(stamp="file2")
        self.sw.reconcile(record)
        self.assertTrue(record["changed"])
        self.assertEqual(self.saves[-1]["nano_stamp"], "file2")
        self.cp.MISTRAL_5_NANO_UNIT_PATH.write_bytes(b"other")
        self.patch_plan(stamp="file3")
        self.refused("state_changed", self.sw.reconcile, record)
        self.assertEqual(len(self.saves), 1)

    def test_block_if_fresh_systemd_state_is_unavailable(self):
        self.cp.run = mock.Mock(return_value="")
        self.refused("stop_unknown", self.sw.wait_unit_job, NANO, "stop")
        self.cp.run.return_value = "ActiveState=inactive\nJob=\n"
        self.sw.wait_unit_job(NANO, "stop")

    def test_refuse_before_any_stop(self):
        cases = {
            "memory": lambda: self.patch_plan(memory={"fits": False}),
            "protections": lambda: self.patch_plan(guards=["anti-freeze"]),
            "pending_update": lambda: setattr(
                self.cp.pending_present, "return_value", True
            ),
            "not_startable": lambda: setattr(
                self.cp.lane_startable, "return_value", "yes"
            ),
            "side_busy": lambda: self.cp.view.sides.update(
                {SIDE: {"state": "loading"}}
            ),
            "state_changed": lambda: self.patch_plan(snapshot=dict(OLD_STATE, off="x")),
        }
        for reason, arrange in cases.items():
            with self.subTest(reason):
                self.fresh()
                arrange()
                self.refused(reason, self.sw.use, dict(OLD_STATE), PUBLIC)
                self.assert_rien()

    def test_nano_unit_changed_after_stop(self):
        self.patch_plan(stamp="autre")
        self.refused("state_changed", self.sw.use, dict(OLD_STATE), PUBLIC)
        self.sw.stop.assert_called_once()
        self.sw.set_profile.assert_not_called()
        self.sw.start.assert_not_called()
        self.assertEqual(len(self.saves), 1)

    def test_skip_set_profile_if_matching(self):
        old = dict(OLD_STATE, unit=None, profile=plan.PROFILE)
        self.patch_plan(snapshot=dict(old))
        self.sw.use(old, PUBLIC)
        self.sw.stop.assert_not_called()
        self.sw.set_profile.assert_not_called()
        self.sw.start.assert_called_once()

    def test_loaded_profile_changed(self):
        self.patch_plan(snapshot=dict(OLD_STATE, off="x"))
        self.refused(
            "state_changed", self.sw.use, dict(OLD_STATE), dict(PUBLIC, loaded=True)
        )
        self.mocks["engine"].assert_not_called()
        self.assert_rien()

    def test_preparation_refused(self):
        nano = {"install": True, "fits": True, "build": 0}
        self.refused(
            "nano_repair",
            self.sw.prepare,
            dict(OLD_STATE),
            dict(PUBLIC, loaded=True, nano=nano),
        )
        self.refused(
            "disk",
            self.sw.prepare,
            dict(OLD_STATE),
            dict(PUBLIC, nano=dict(nano, fits=None)),
        )
        self.assertEqual(self.stages, [])
        self.cp.start_action.assert_not_called()

    def test_action_refused(self):
        self.cp.DRY_RUN = True
        self.refused("dry", self.sw.action, "fetch", {})
        self.cp.start_action.assert_not_called()
        self.cp.DRY_RUN = False
        self.cp.start_action.side_effect = None
        for result, reason in (
            ((409, {"error": "busy"}), "job_busy"),
            ((202, {"job": "j", "dry_run": True}), "blocked"),
            ((202, {}), "blocked"),
        ):
            self.cp.start_action.return_value = result
            self.refused(reason, self.sw.action, "fetch", {})
        self.cp.start_action.return_value = (202, {"job": "j"})
        self.cp.JOBS["j"] = types.SimpleNamespace(status="failed")
        self.refused("switch_failed", self.sw.action, "switch", {})

    def test_private_launch_skips_an_existing_client_marker_only_during_start(self):
        path = Path(__file__).resolve().parents[2] / "clients/oc-on-start.py"
        sync = runpy.run_path(str(path))["synchronize"]
        cfg = self.cp.CONFIG_DIR
        mark = cfg / "nano-client-on-start"
        mark.write_text(str(path.parents[1]) + "\n1\n")
        call = mock.Mock()
        with mock.patch.dict(sync.__globals__, {"CFG": cfg, "MARK": mark, "run": call}):
            with live.private_start(self.cp, NANO):
                sync(NANO)
                call.assert_not_called()
                self.assertTrue(mark.exists())
                with (
                    self.assertRaisesRegex(Refused, "job_busy"),
                    live.private_start(self.cp, NANO),
                ):
                    self.fail("overlapping starts")
            sync(NANO)
            call.assert_called_once()
            self.assertIn("--select", call.call_args.args)

    def test_disagreeing_samples_can_settle_but_another_lane_wins(self):
        # The samplers can straddle two ticks. A coherent, different lane
        # is a user decision, not a transient condition to keep retrying.
        callback = mock.Mock(side_effect=[LanesRefused("state_changed"), "ready"])
        self.assertEqual(self.sw.wait(callback, 90, "not_ready"), "ready")
        self.cp.view.current = OLD
        self.refused("state_changed", live.Switch.start, self.sw, NANO, mock.Mock())
        self.cp.resolve.assert_not_called()

    def test_nano_start_waits_for_the_sample_after_a_profile_switch(self):
        cp = self.cp
        spec = {"name": "unit", "params": {"unit": NANO, "verb": "start"}}
        cp.resolve.side_effect = [LanesRefused("target_changed"), spec]
        validate = mock.Mock()
        self.sw.action = mock.Mock()
        self.assertEqual(live.Switch.start(self.sw, NANO, validate), cp.view.act)
        self.assertEqual(cp.resolve.call_count, 2)
        validate.assert_called_once_with()
        self.sw.action.assert_called_once_with(**spec, observe=None)

    def test_nano_start_revalidates_a_concurrent_profile_edit(self):
        cp = self.cp
        cp.resolve.side_effect = [LanesRefused("target_changed"), {"name": "unit", "params": {}}]
        validate = mock.Mock(side_effect=Refused("profile_changed"))
        self.refused("profile_changed", live.Switch.start, self.sw, NANO, validate)
        cp.start_action.assert_not_called()

    def test_nano_start_cannot_ignore_persistent_disagreement(self):
        self.cp.resolve.side_effect = LanesRefused("target_changed")
        self.refused("not_startable", live.Switch.start, self.sw, NANO, mock.Mock())
        self.cp.start_action.assert_not_called()
        with self.assertRaisesRegex(LanesRefused, "target_changed"):
            live.Switch.start(self.sw, OLD, mock.Mock())

    def test_start_persists_invocation_while_job_is_still_running(self):
        cp, run = self.cp, "a" * 32
        cp.view.act = (NANO, "1", run)
        cp.resolve = mock.Mock(
            return_value={"name": "unit", "params": {"unit": NANO, "verb": "start"}}
        )
        cp.start_action.side_effect = None
        cp.start_action.return_value = (202, {"job": "s"})
        job = cp.JOBS["s"] = types.SimpleNamespace(status="running")
        previous = "b" * 32
        cp.unit_invocation = mock.Mock(return_value=previous)
        seen = []

        def tick(_):
            seen.append(any(s and s.get("invocation") == run for s in self.saves))
            if len(seen) == 1:
                cp.unit_invocation.return_value = run
            elif len(seen) == 2:
                job.status = "done"

        self.sw.sleep = tick
        live.Switch.start(self.sw, NANO, mock.Mock(), {"activation": None})
        self.assertEqual(seen, [False, True])
        self.assertEqual([x.get("invocation") for x in self.saves], [run])

    def test_record_write_failure_during_start_still_waits_for_the_job(self):
        cp, run = self.cp, "a" * 32
        cp.view.act = (NANO, "1", run)
        cp.resolve = mock.Mock(
            return_value={"name": "unit", "params": {"unit": NANO, "verb": "start"}}
        )
        cp.start_action.side_effect = None
        cp.start_action.return_value = (202, {"job": "s"})
        job = cp.JOBS["s"] = types.SimpleNamespace(status="running")
        cp.unit_invocation = mock.Mock(
            side_effect=lambda u: run if cp.start_action.called else ""
        )
        self.sw.save = mock.Mock(side_effect=OSError("disk full"))
        self.sw.sleep = lambda _: setattr(job, "status", "done")
        with self.assertRaises(OSError):
            live.Switch.start(self.sw, NANO, mock.Mock(), {"activation": None})
        self.assertEqual(job.status, "done")

    def test_start_exits_if_a_different_lane_takes_over(self):
        self.cp.resolve = mock.Mock(return_value={"name": "unit", "params": {}})
        self.sw.action = mock.Mock(
            side_effect=lambda **kw: setattr(self.cp.view, "current", OLD)
        )
        self.refused("state_changed", live.Switch.start, self.sw, NANO, mock.Mock())
        self.sw.action.assert_called_once()

    def test_a_stale_failed_sample_does_not_skip_an_active_restart(self):
        cp = self.cp
        cp.resolve = mock.Mock(return_value={"name": "unit", "params": {}})
        cp.view.states[NANO] = "failed"
        cp.run = mock.Mock(return_value="ActiveState=activating\nJob=31\n")
        started = (NANO, "1", "f" * 32)
        cp.view.activation = mock.Mock(side_effect=[LanesRefused("not_ready"), started])
        self.sw.action = mock.Mock()
        self.sw.sleep = lambda _: cp.view.states.update({NANO: "ready"})
        self.assertEqual(live.Switch.start(self.sw, NANO, mock.Mock()), started)
        cp.run.assert_called_once()

    def test_clean_stop_while_starting_frees_the_client_marker(self):
        cp = self.cp
        cp.resolve = mock.Mock(return_value={"name": "unit", "params": {}})
        cp.view.states[NANO] = "stopped"
        cp.view.activation = mock.Mock(side_effect=LanesRefused("not_ready"))
        cp.run = mock.Mock(
            side_effect=[
                "ActiveState=inactive\nJob=1\n",
                "ActiveState=inactive\nJob=\n",
            ]
        )
        self.sw.action = mock.Mock()
        self.refused("start_failed", live.Switch.start, self.sw, NANO, mock.Mock())
        self.assertEqual(cp.run.call_count, 2)
        with live.private_start(cp, NANO):
            pass

    def test_cannot_restore_an_unknown_run_after_an_external_restart(self):
        changed = dict(OLD_STATE, unit=NANO, activation=(NANO, "9", "new"))
        self.patch_plan(snapshot=changed)
        self.refused("state_changed", self.sw.restore, dict(RECORD))
        self.sw.stop.assert_not_called()
        self.sw.set_profile.assert_not_called()

    def test_stop_of_a_restarted_live_profile_needs_fresh_consent_for_that_run(self):
        record = dict(RECORD, profiles=["original", "live"], token="token")
        (self.cp.CONFIG_DIR / ".live-profile").write_text("live 128k fast\n")
        for run in ("new", "newer"):
            changed = dict(OLD_STATE, unit=NANO, activation=(NANO, "9", run))
            self.patch_plan(snapshot=changed)
            self.refused("nano_restarted", self.sw.restore, dict(record))
            self.sw.stop.assert_not_called()
            self.sw.start.assert_not_called()
            self.sw.set_profile.assert_not_called()
            record = self.saves[-1]
            self.assertEqual(record["review_run"], changed["activation"])
            shown = live.public_restore(record)
            self.assertTrue(shown["restarted"])
            self.assertNotIn("review_run", shown)
        self.sw.restore(dict(record))
        self.sw.stop.assert_called_once()
        self.sw.start.assert_called_once()
        self.sw.set_profile.assert_called_once()
        self.assertIsNone(self.saves[-1])

    def test_a_manual_nano_choice_with_the_same_profile_wins(self):
        record = dict(RECORD, profiles=["original", "live"])
        self.patch_plan(
            snapshot=dict(OLD_STATE, unit=NANO, activation=record["activation"])
        )
        self.refused("state_changed", self.sw.restore, dict(record))
        self.sw.stop.assert_not_called()
        (self.cp.CONFIG_DIR / ".live-profile").write_text("other 128k fast\n")
        self.refused("state_changed", self.sw.restore, dict(record))
        self.sw.stop.assert_not_called()

    def test_unit_can_be_restored_while_the_temporary_nano_is_still_running(self):
        record = dict(
            RECORD,
            unit=NANO,
            lane="mistral-5-nano",
            changed=False,
            profiles=["original", "live"],
        )
        (self.cp.CONFIG_DIR / ".live-profile").write_text("live 128k fast\n")
        self.patch_plan(
            snapshot=dict(OLD_STATE, unit=NANO, activation=record["activation"])
        )
        self.sw.restore(record)
        self.sw.stop.assert_called_once()
        self.sw.start.assert_called_once()
        self.sw.set_profile.assert_not_called()
        self.assertIsNone(self.saves[-1])

    def test_restarted_run_under_review_survives_file_only_rollback(self):
        record = dict(
            RECORD,
            unit=NANO,
            lane="mistral-5-nano",
            changed=False,
            review_run=(NANO, "9", "restarted"),
            profiles=["original", "live"],
        )
        (self.cp.CONFIG_DIR / ".live-profile").write_text("live 128k fast\n")
        self.patch_plan(
            snapshot=dict(OLD_STATE, unit=NANO, activation=record["review_run"])
        )
        self.sw.restore(record)
        self.sw.stop.assert_called_once()
        self.sw.start.assert_called_once()
        self.sw.set_profile.assert_not_called()
        self.assertIsNone(self.saves[-1])

    def test_restore_does_not_depend_on_the_regular_opencode_installation(self):
        self.patch_plan(snapshot=dict(OLD_STATE, off="changed"))
        # No client writes on restore, even when the owner disabled Agent.
        self.sw.restore(dict(RECORD, off="changed"))
        self.sw.set_profile.assert_called_once()
        self.assertIsNone(self.saves[-1])

    def test_wait(self):
        self.refused(
            "t", self.sw.wait, mock.Mock(side_effect=LanesRefused("not_ready")), 60, "t"
        )
        with self.assertRaises(LanesRefused):
            self.sw.wait(
                mock.Mock(side_effect=LanesRefused("engine_conflict")), 60, "t"
            )
        self.sw.cancelled = lambda: True
        self.refused("cancelled", self.sw.wait, mock.Mock(return_value=1), 60, "t")

    def test_stop_without_gate(self):
        self.patch_plan(traffic={"requests": None, "proxy": 0})
        self.refused(
            "counts_unknown", live.Switch.stop, self.sw, dict(OLD_STATE), mock.Mock()
        )
        self.patch_plan(snapshot=dict(OLD_STATE, old_stamp="b"))
        self.refused(
            "state_changed", live.Switch.stop, self.sw, dict(OLD_STATE), mock.Mock()
        )
        self.cp.gate.acquire.assert_not_called()

    def test_restore_conflict_before_stopping(self):
        nano_other = dict(OLD_STATE, unit=NANO, activation=(NANO, "2", "run-2"))
        cases = [
            ("lane", RECORD, {"lane_stamp": "b"}),
            (
                "other_engine",
                RECORD,
                {"snapshot": dict(OLD_STATE, unit="third.service")},
            ),
            ("activation", RECORD, {"snapshot": nano_other}),
        ]
        for label, record, values in cases:
            with self.subTest(label):
                self.fresh()
                self.patch_plan(**values)
                self.refused("state_changed", self.sw.restore, dict(record))
                self.assert_rien()
        self.fresh()
        self.cp.lane_startable.return_value = False
        self.refused("not_startable", self.sw.restore, dict(RECORD))
        self.assert_rien()


class InstallUnitTests(Base):
    UNIT = Path("/etc/systemd/system/qwen38-mistral-5-nano.service")

    def fixed(self, home):
        self.cp.MISTRAL_5_NANO_UNIT_PATH = self.UNIT
        self.cp.CONFIG_DIR = home / ".config/qwen38"

    def test_dry_run_and_unexpected_path(self):
        self.cp.DRY_RUN = True
        self.refused("dry", live.install_unit, self.cp)
        self.cp.DRY_RUN = False
        self.refused("install_unit", live.install_unit, self.cp)
        self.assertFalse(self.cp.JOB_LOCK.locked())

    def test_lock_busy(self):
        self.fixed(Path.home())
        self.cp.JOB_LOCK.acquire()
        self.addCleanup(self.cp.JOB_LOCK.release)
        self.refused("job_busy", live.install_unit, self.cp)

    def test_unit_already_installed(self):
        self.fixed(Path.home())
        with mock.patch.object(live.os.path, "lexists", return_value=True):
            self.refused("state_changed", live.install_unit, self.cp)
        self.assertFalse(self.cp.JOB_LOCK.locked())

    def test_reject_unexpected_staged_profile(self):
        with mock.patch.object(Path, "home", return_value=self.tmp):
            self.fixed(self.tmp)
            stage = self.cp.CONFIG_DIR / (NANO + ".switch-stage")
            stage.parent.mkdir(parents=True)
            stage.write_text("[Service]\n")
            self.cp.nano_settings = mock.Mock(
                return_value={"window": "128k", "budget": "compact"}
            )
            with (
                mock.patch.object(live.os.path, "lexists", return_value=False),
                mock.patch.object(subprocess, "run") as run,
            ):
                self.refused("state_changed", live.install_unit, self.cp)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.args[0][0], "bash")
        self.assertTrue(stage.exists())
        self.assertFalse(self.cp.JOB_LOCK.locked())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""A start the cockpit follows: the stage it keeps, how far it is, when it barely moves, and what it leaves behind.

On 2026-11-29 the Inkling 2 Mini lane, under NVIDIA driver 615.71.09, sat in its weights for 7 min 33 s, then for
6 min 41 s: no log line, 3 MiB/s of memory, the GPU at rest, and the page said "starting, about 0 s left". The
collector is run here with every read a table's (cockpit.run), its files in a directory of this test's own (cgroup,
meminfo, the driver's version), and the box's clock a test's.
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
REPO = HERE.parents[2]
FIX = HERE.parent / "fixtures"
CLOSED = "http://127.0.0.1:1"
ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


def fixture(name: str) -> list[str]:
    return (FIX / name).read_text().splitlines()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = Path(tempfile.mkdtemp(prefix="cockpit-boot-"))
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.box), COCKPIT_REPO_DIR=str(REPO),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0", HOME=str(cls.box),
                          COCKPIT_SYSTEMD_DIR=str(cls.box / "units"), COCKPIT_ENGINE=CLOSED, COCKPIT_PROXY=CLOSED,
                          COCKPIT_IMAGE=CLOSED, COCKPIT_IMAGE_H3=CLOSED, COCKPIT_TRANSCRIBE=CLOSED, COCKPIT_VIDEO=CLOSED)
        (cls.box / "units").mkdir()
        (cls.box / "api-key").write_text("test-key-of-no-box\n")
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_boot_watch_under_test", DASH / "cockpit.py")
        cls.ck = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ck)
        cls.real_run = staticmethod(cls.ck.run)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.box, ignore_errors=True)

    def setUp(self):
        self.ck.run = type(self).real_run


class WeightCacheRoots(Base):
    """The cache root often points to an external SSD. Only this root may be an alias."""

    def test_explicit_hf_root_link_and_retarget(self):
        from unittest.mock import patch

        ck, w = self.ck, self.ck.weight_cache
        rev = "7" * 40
        model, pin = "demo/CacheModel", "CACHE_MODEL_REV"
        with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
            parent = Path(d).resolve()
            first, other, link = parent / "ssd", parent / "other", parent / "mounted"
            for root in (first, other):
                repo = root / "hub" / "models--demo--CacheModel"
                blob = repo / "blobs" / ("b" * 64)
                snapshot = repo / "snapshots" / rev
                blob.parent.mkdir(parents=True)
                snapshot.mkdir(parents=True)
                with blob.open("wb") as file:
                    file.truncate(20 << 20)
                (snapshot / "weights.safetensors").symlink_to("../../blobs/" + blob.name)
            link.symlink_to(first, target_is_directory=True)
            stack.enter_context(patch.object(ck.rg, "PIN_MODELS", {pin: model}))
            pins = {"missed": [], "pins_lost": False, "pins": {pin: rev}}
            stack.enter_context(patch.object(ck, "read_pins", return_value=pins))
            stack.enter_context(patch.object(ck, "CONFIG_DIR", parent))
            stack.enter_context(patch.object(ck, "lane_caches", return_value=[str(link)]))
            a, b = [w.Snapshot(str(root), model, rev) for root in (first, other)]
            self.assertEqual(list(ck._weight_sources()), [a])
            link.unlink()
            link.symlink_to(other, target_is_directory=True)
            self.assertEqual(list(ck._weight_sources()), [b])
            (parent / "library-keep").write_text(model + "  # force keep\n")
            self.assertEqual(list(ck._weight_sources()), [])
            (parent / "library-keep").unlink()
            link.unlink()
            link.symlink_to(link)
            self.assertRaises(w.Unavailable, list, ck._weight_sources())


    def test_docker_mounts_detect_container_with_root_and_ignore_siblings(self):
        from unittest.mock import patch

        ck = self.ck
        for parent, blocked in [("/", True), ("/home/test", True), ("/home/test/hub", True),
                                ("/home/test/hub/subfolder", True), ("/home/test/hub2", False)]:
            for strict in (True, False):
                with self.subTest(root=parent, strict=strict):
                    mounts = json.dumps([{"Source": parent}])
                    with patch.object(ck, "run", side_effect=["id", "/box " + mounts]):
                        state = ck.containers_mounting(["/home/test/hub"], require_answer=strict)
                    self.assertEqual(bool(state), blocked)

class ReviewCachedWeights(Base):
    """Use a private box stub. Never consult a real process or a user's disk."""

    def setUp(self):
        super().setUp()
        from unittest.mock import patch

        ck, w = self.ck, self.ck.weight_cache
        self.w = w
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stub = lambda key, **options: self.stack.enter_context(patch.object(ck, key, **options))
        self.now = 2000
        self.repo = "demo/Model"
        self.src = w.Snapshot("/home/test/cache", self.repo, "a" * 40)
        self.plan = w.Preview(self.src, (("hidden", (1,)),), (12 << 30,), w.time.monotonic())
        self.states = [{"Id": u, "LoadState": "loaded", "ActiveState": "inactive",
                        "SubState": "dead", "Job": ""} for u in ck._WEIGHT_UNITS]
        self.snapshot = {
            "gpu": {"procs": []},
            "lifecycle": {"engines": {u: {"state": "stopped"} for u in ck._WEIGHT_UNITS}, "orphans": []},
            "update": {"checked": False},
            "box": {"guard_last": {"ended": True, "at": self.now - 45, "available_mib": 1024}},
            "machine": {"mem": {"MemTotal": 128 << 30, "MemAvailable": 100 << 30,
                                "MemFree": 16 << 30, "Cached": 80 << 30, "Dirty": 700}},
        }
        ck.STATE = {k: {"data": v, "ts": self.now - 1} for k, v in self.snapshot.items()}
        self.stack.enter_context(patch.object(ck.time, "time", return_value=self.now))
        self.stub("_WEIGHT_REVIEWS", new=w.Reviews())
        self.reader = self.stub("repo_readers", return_value=[])
        self.mounted = self.stub("containers_mounting", return_value=[])
        self.install = self.stub("install_running", return_value=None)
        self.sources = self.stub("_weight_sources", return_value=[self.src])
        self.stub("run", side_effect=self.systemd)
        self.probe = self.stack.enter_context(patch.object(w, "preview", return_value=self.plan))
        self.action = self.stack.enter_context(patch.object(w, "release", side_effect=self.release))
        self.stub("_ADVICE", new=ck.advice.Advice())

    def systemd(self, args, **_):
        self.assertEqual(args[:2], ["systemctl", "show"])
        return "\n\n".join("\n".join(f"{k}={v}" for k, v in row.items()) for row in self.states)

    def release(self, plan, idle):
        self.assertIs(plan, self.plan)
        self.assertTrue(idle())
        self.assertTrue(self.ck.JOB_LOCK.locked())
        return self.w.Outcome(1, 1, 12 << 30, 0, False)

    def preview(self):
        value = self.ck.review_weight_cache()
        self.assertEqual(value["state"], "ready")
        self.assertEqual(value["repo"], self.repo)
        self.assertNotIn("/home", str(value))
        self.assertNotIn("hidden", str(value))
        self.action.assert_not_called()
        return SimpleNamespace(params={"preview": value["preview"]})

    def test_cpu_embeddings_and_gpu_transcription_block_cache_review_and_release(self):
        from unittest.mock import patch
        ck = self.ck
        self.assertNotIn(ck.SPEECH_UNIT, ck._WEIGHT_UNITS)
        for unit in (ck.EMBED_UNIT, ck.CLIPSTRAL_UNIT, ck.TRANSCRIBE_UNIT):
            with self.subTest(unit=unit):
                job = self.preview()
                row = next(s for s in self.states if s["Id"] == unit)
                with patch.dict(row, ActiveState="active", SubState="running"):
                    self.assertEqual(ck.review_weight_cache()["state"], "busy")
                    with ck.JOB_LOCK:
                        ok, _, result = ck.job_release_weights(job)
                    self.assertFalse(ok)
                    self.assertEqual(result, {"state": "changed"})
                    self.action.assert_not_called()

    def test_idle_without_optional_cards_still_checks_every_service(self):
        ck = self.ck
        engines = self.snapshot["lifecycle"]["engines"]
        optional = ck.lc.ENGINE_UNITS[-1]
        self.stub("on_demand_lanes", return_value={optional: "test"})
        missing = self.box / "inactive.service"
        self.stub("beside_path", return_value=missing)
        self.stub("on_demand_unit_path", return_value=missing)
        for unit in (*ck.BESIDE_LANES.values(), optional):
            self.assertIsNotNone(engines.pop(unit))
        self.assertEqual(ck.collect_weight_hint()["cached"], 12 << 30)
        job = self.preview()
        entry = next(s for s in self.states if s["Id"] == optional)
        entry["ActiveState"] = "activating"
        self.assertEqual(ck.review_weight_cache()["state"], "busy")
        with ck.JOB_LOCK:
            self.assertFalse(ck.job_release_weights(job)[0])
        entry["ActiveState"] = "inactive"
        missing.write_text("now installed")
        self.assertEqual(ck.review_weight_cache()["state"], "busy")
        self.assertFalse(ck.collect_weight_hint())
        self.action.assert_not_called()

    def test_missing_mandatory_card_is_not_an_idle_box(self):
        self.stub("on_demand_lanes", return_value={})
        self.snapshot["lifecycle"]["engines"].pop(self.ck.lc.ENGINE_UNITS[0])
        self.assertEqual(self.ck.review_weight_cache(), {"state": "busy"})
        self.assertFalse(self.ck.collect_weight_hint())
        self.probe.assert_not_called()

    def test_preview_choice_is_used_once(self):
        job = self.preview()
        with self.ck.JOB_LOCK:
            ok, lines, result = self.ck.job_release_weights(job)
            self.assertTrue(ok)
            self.assertEqual((result["before"], result["after"]), (12 << 30, 0))
            self.assertNotIn("hidden", str(lines))
            self.assertFalse(self.ck.job_release_weights(job)[0])
        self.action.assert_called_once()

    def test_release_refused_if_work_or_version_changed(self):
        for mock, new in ((self.reader, ["in use"]), (self.mounted, ["mounted"]),
                          (self.install, {"started": self.now}), (self.sources, [])):
            job, previous = self.preview(), mock.return_value
            mock.return_value = new
            with self.ck.JOB_LOCK:
                self.assertFalse(self.ck.job_release_weights(job)[0])
            self.action.assert_not_called()
            mock.return_value = previous
        job = self.preview()
        self.states[-1]["Job"] = "33"
        with self.ck.JOB_LOCK:
            self.assertFalse(self.ck.job_release_weights(job)[0])
        self.action.assert_not_called()

    def test_cannot_inject_or_replay_a_choice(self):
        job = self.preview()
        for params in ({"path": "/tmp"}, {"preview": []}, {}, {"preview": self.repo},
                       {**job.params, "path": "/tmp"}, {"preview": "/etc"}):
            self.assertIn(self.ck.start_action("release_weights", params)[0], (400, 409))
        self.assertEqual(self.ck.start_action("release_weights", job.params, origin="boot")[0], 400)
        with self.ck.JOB_LOCK:
            self.assertEqual(self.ck.start_action("release_weights", job.params)[0], 409)
            self.assertEqual(self.ck.review_weight_cache(), {"state": "busy"})
        self.action.assert_not_called()

    def test_incomplete_or_busy_checks_never_show_a_choice(self):
        self.mounted.return_value = [self.ck.DOCKER_SILENT]
        self.assertEqual(self.ck.review_weight_cache()["state"], "unknown")
        self.mounted.return_value = ["a container"]
        self.assertEqual(self.ck.review_weight_cache()["state"], "occupied")
        self.mounted.return_value = []
        self.probe.side_effect = self.w.Shared
        self.assertEqual(self.ck.review_weight_cache()["state"], "shared")
        self.probe.side_effect = OSError("private name")
        self.assertEqual(self.ck.review_weight_cache(), {"state": "unknown"})
        self.probe.side_effect = None
        self.states[0]["ActiveState"] = "activating"
        self.assertEqual(self.ck.review_weight_cache()["state"], "busy")
        self.assertFalse(self.ck._WEIGHT_REVIEWS.keys())

    def test_confirm_waits_for_a_short_passive_scan(self):
        ck = self.ck
        job = self.preview()
        gate = ck._WEIGHT_SCAN
        gate.acquire()
        finish = ck.threading.Timer(0.1, gate.release)
        finish.start()
        try:
            with ck.JOB_LOCK:
                self.assertTrue(ck.job_release_weights(job)[0])
        finally:
            finish.join()
        self.assertNotIn(job.params["preview"], ck._WEIGHT_REVIEWS.keys())
        self.action.assert_called_once()

    def test_passive_scan_collision_does_not_consume_or_expire_a_choice(self):
        ck = self.ck
        job = self.preview()
        with ck._WEIGHT_SCAN:
            self.assertEqual(ck.review_weight_cache()["state"], "retry")
            with ck.JOB_LOCK:
                self.assertEqual(ck.job_release_weights(job)[2]["state"], "retry")
        self.assertIn(job.params["preview"], ck._WEIGHT_REVIEWS.keys())
        self.action.assert_not_called()
        with ck.JOB_LOCK:
            self.assertTrue(ck.job_release_weights(job)[0])
        self.action.assert_called_once()

    def test_expired_review_gives_a_reason_in_the_standard_conflict_message(self):
        code, result = self.ck.start_action("release_weights", {"preview": "a" * 24})
        self.assertEqual(code, 409)
        self.assertIn("Machine", result["message"])

    def _suggest_cache(self):
        ck = self.ck
        ck.STATE["weight_hint"] = {"data": ck.collect_weight_hint(), "ts": self.now}
        ck.STATE["advice"] = {"data": ck.collect_advice(), "ts": self.now}
        self.assertEqual(ck.STATE["advice"]["data"]["kind"], "weight_cache")

    def test_memory_advice_keeps_a_separately_confirmed_cache_offer_until_release(self):
        ck = self.ck
        self._suggest_cache()
        first = {"kind": "anti_freeze", "available_gib": 1}
        self.stub("_ADVICE").sample.return_value = first.copy()
        card = ck.collect_advice()
        self.assertEqual(card, dict(first, alternative=ck.STATE["advice"]["data"]))
        self.assertEqual(ck._ADVICE.sample.return_value, first)
        ck.STATE["advice"] = {"data": card, "ts": self.now}
        self.snapshot["gpu"]["procs"] = [{"pid": 42}]
        self.assertEqual(ck.collect_advice(), first)
        self.snapshot["gpu"]["procs"] = []
        ck._forget_weight_hint()
        self.assertEqual(ck.STATE["advice"], {"data": first, "ts": self.now})
        self.assertEqual(ck.collect_advice(), first)

    def test_a_delayed_alternative_cannot_bring_back_a_consumed_cache_offer(self):
        from unittest.mock import patch

        ck = self.ck
        self._suggest_cache()
        first = {"kind": "anti_freeze", "available_gib": 1}
        old = dict(first, alternative=ck.STATE["advice"]["data"])

        def delayed():
            ck._forget_weight_hint()
            return old

        with patch.object(ck.time, "sleep", side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                ck.sampler(60, {"advice": delayed})
        self.assertEqual(ck.STATE["advice"]["data"], first)
        self.assertIn("alternative", old)

    def test_release_invalidates_the_measured_offer_until_another_scan(self):
        ck = self.ck
        self._suggest_cache()
        job = self.preview()
        with ck.JOB_LOCK:
            self.assertTrue(ck.job_release_weights(job)[0])
        self.assertFalse(ck.collect_advice())
        self.assertFalse(ck.STATE.get("weight_hint", {}).get("data"))
        self.assertFalse(ck.STATE.get("advice", {}).get("data"))
        # A later measurement may find eligible pages again, even for the same event.
        self._suggest_cache()

    def test_release_keeps_other_advice_even_after_a_partial_result(self):
        ck = self.ck
        self._suggest_cache()
        ck.STATE["advice"]["data"] = {"kind": "gpu_heat"}
        job = self.preview()
        self.action.side_effect = None
        self.action.return_value = self.w.Outcome(1, 1, 12 << 30, 2 << 30, True)
        with ck.JOB_LOCK:
            self.assertEqual(ck.job_release_weights(job)[2]["state"], "partial")
        self.assertEqual(ck.STATE["advice"]["data"]["kind"], "gpu_heat")
        self.assertFalse(ck.STATE.get("weight_hint", {}).get("data"))

    def test_slow_driver_does_not_delay_memory_advice(self):
        ck = self.ck
        tiers = [(period, methods) for period, methods in ck.TIERS if "advice" in methods]
        self.assertEqual(tiers, [(3.0, {"advice": ck.collect_advice})])

    def test_a_fresh_retraction_survives_a_simultaneous_cache_release(self):
        from unittest.mock import patch

        ck = self.ck
        self._suggest_cache()
        proposal = ck.STATE["advice"]["data"]
        # The previous condition has cleared. Only a cache alternative
        # remains, but that measurement is revoked before publication.
        old = {"kind": "anti_freeze", "available_gib": 1, "alternative": proposal}
        ck.STATE["advice"] = {"data": old, "ts": self.now - 3}

        def delayed():
            ck._forget_weight_hint()
            return proposal

        with patch.object(ck.time, "sleep", side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                ck.sampler(3, {"advice": delayed})
        self.assertEqual(ck.STATE["advice"]["data"], {})
        self.assertEqual(old["alternative"], proposal)

    def test_a_late_sampler_cannot_restore_an_old_cache_offer(self):
        from unittest.mock import patch

        ck = self.ck
        for key in ("weight_hint", "advice"):
            with self.subTest(key=key):
                self.action.reset_mock()
                self._suggest_cache()
                job = self.preview()
                outcomes = []

                def delayed():
                    old = ck.STATE[key]["data"]
                    with ck.JOB_LOCK:
                        outcomes.append(ck.job_release_weights(job)[0])
                    return old

                # End the sampler after a single real write cycle.
                with patch.object(ck.time, "sleep", side_effect=StopIteration):
                    with self.assertRaises(StopIteration):
                        ck.sampler(60, {key: delayed})
                self.assertEqual(outcomes, [True])
                self.assertFalse(ck.STATE.get(key, {}).get("data"))

    def test_suggestion_only_after_matched_recent_stop_never_acts(self):
        ck = self.ck
        ck.STATE["weight_hint"] = {"data": ck.collect_weight_hint(), "ts": self.now - 1}
        self.assertEqual(ck.collect_advice()["kind"], "weight_cache")
        self.assertFalse(ck._WEIGHT_REVIEWS.keys())
        self.snapshot["box"]["guard_last"]["at"] -= 1
        self.assertFalse(ck.collect_advice())
        self.snapshot["gpu"]["procs"] = [{"pid": 45}]
        self.assertFalse(ck.collect_weight_hint())
        self.snapshot["box"]["guard_last"] = {}
        self.snapshot["gpu"]["procs"] = []
        self.assertFalse(ck.collect_weight_hint())
        self.probe.assert_called_once()
        self.action.assert_not_called()


class IndependentThermalAdvice(Base):
    def setUp(self):
        super().setUp()
        self.ck._HEAT = self.ck.advice.Heat()

    def test_hot_reading_collected_during_a_job_or_blocked_too_long_is_not_evidence(self):
        ck = self.ck
        ck.STATE = {}
        ck.time = SimpleNamespace(time=lambda: self.at, sleep=self.stop)
        ck.mono = lambda: self.at - 900
        gpu = {"temp_c": 91, "margin_c": 4, "max_mhz": 3003, "use_pct": 96, "power_w": 68.5,
               "clock": {"set": None, "kept": "none", "mhz": 2511, "nvidia_smi": True},
               "limits": [], "smi": None, "procs": [{"pid": 237}]}

        def read(i, delay=0):
            self.at = 1000 + 3 * i
            for name, value in (("lifecycle", {"engines": {"nano": {"state": "ready"}}}),
                                ("box", {"helper": False}),
                                ("machine", {"mem": {"MemTotal": 128 << 30, "MemAvailable": 100 << 30}})):
                ck.STATE[name] = {"ts": self.at, "data": value}

            def collect():
                self.at += delay
                return gpu.copy()
            with self.assertRaises(StopIteration):
                ck.sampler(3, {"gpu": collect})
            return ck.STATE["gpu"]["data"]

        for i in range(5):
            data = read(i)
        self.assertTrue(data["heat"])
        with ck.JOB_LOCK:
            self.assertIsNone(read(5)["heat"])
        for i in range(6, 10):
            data = read(i)
            self.assertIsNone(data["heat"])
            self.assertIs(data["heat_pending"], True)
        lag = read(10, 3.1)
        self.assertEqual(lag["temp_c"], 91)
        self.assertIsNone(lag["heat"])
        self.assertFalse(read(12)["heat"])
        for i in range(13, 17):
            data = read(i)
        self.assertTrue(data["heat"])
        self.assertIs(data["heat_pending"], False)
        gpu["clock"]["mhz"] = 2197
        cool = read(17)
        self.assertIsNone(cool["heat"])
        self.assertIs(cool["heat_pending"], False)

    def test_driver_updates_publish_their_own_decision_between_memory_polls(self):
        ck = self.ck
        ck.STATE = {}
        ck.time = SimpleNamespace(time=lambda: self.at, sleep=self.stop)
        ck.mono = lambda: self.at - 900
        gpu = {"temp_c": 91.0, "margin_c": 4.0, "max_mhz": 3003, "use_pct": 96, "power_w": 68.5,
               "clock": {"set": None, "kept": "none", "mhz": 2511, "nvidia_smi": True},
               "limits": [], "smi": None, "procs": [{"pid": 237}]}

        def poll(name, fn):
            with self.assertRaises(StopIteration):
                ck.sampler(3, {name: fn})

        sent = {}
        for i in range(10):
            self.at = 1000 + 3 * i
            for name, value in (("lifecycle", {"engines": {"nano": {"state": "ready"}}}),
                                ("box", {"helper": False}),
                                ("machine", {"mem": {"MemTotal": 128 << 30, "MemAvailable": 100 << 30}})):
                ck.STATE[name] = {"ts": self.at, "data": value}
            if i == 7:
                gpu["clock"]["mhz"] = 53917
            poll("gpu", lambda: {**gpu, "clock": gpu["clock"].copy()})
            frame = ck.state_changes(ck.STATE, sent)
            self.assertIn("gpu", frame)
            card = ck.STATE["gpu"]["data"].get("heat")
            self.assertEqual(bool(card), 4 <= i < 7)
            if card:
                self.assertEqual(card["gpu_at"], self.at)
                self.assertEqual(card["kind"], "gpu_heat")
            # Advancing the other worker, even twice, cannot reset a valid streak.
            for delay in ([0.1, 0.3] if i == 3 else [1.0]):
                self.at += delay
                poll("advice", ck.collect_advice)
                self.assertNotIn("gpu", ck.state_changes(ck.STATE, sent))
                self.assertFalse(ck.STATE["advice"]["data"].get("kind"))
            self.assertNotIn("heat", gpu)

    @staticmethod
    def stop(_):
        raise StopIteration


class AdviceFromBoxEvents(Base):
    """Use the same event file, box states and slow poll as the cockpit."""

    def setUp(self):
        super().setUp()
        ck = self.ck
        ck.GUARD_EVENTS = self.box / "events.json"
        ck.BOX_SETTING = __file__
        ck._BOX_SETTING = SimpleNamespace(
            LRU=self.box, state=lambda: {"memory_guard": {"enabled": "enabled", "active": "active"},
                                        "anti_freeze": {"chosen": False, "ms": 0}})
        (self.box / "enabled").write_text("0x0007\n")
        ck.STATE = {}
        ck.time = SimpleNamespace(time=lambda: self.at)
        ck.mono = lambda: self.at - 900
        ck._ADVICE = ck.advice.Advice()
        self.first = dict(at=999, ended=True, lane="qwen38-sglang", held=False, available_mib=1024)
        self.last = dict(self.first, at=1009, held=True, available_mib=512)

    def poll(self, events):
        self.ck.GUARD_EVENTS.write_text(json.dumps(dict(events=events, cannot=None)))
        return self.ck.collect_box()

    def test_only_a_preceding_stop_on_the_same_lane_counts(self):
        for events in ([self.last], [dict(self.first, lane="qwen38-flash"), self.last],
                       [dict(self.first, ended=False), self.last], [dict(self.first, at=True), self.last],
                       [self.first, dict(self.last, held=False)], [self.first, self.last, None]):
            with self.subTest(events=events):
                box = self.poll(events)
                self.assertIsNone(box["guard_prev_at"])
                self.assertFalse(box["guard_repeat"])
        for bad in ("null", "[]", "{}", "{"):
            self.ck.GUARD_EVENTS.write_text(bad)
            self.assertFalse(self.ck.collect_box()["guard_repeat"])

    def test_two_distinct_pressure_bursts_can_reach_one_box_poll(self):
        state = self.ck.STATE
        for i in range(7):
            self.at = 1000 + i * 3
            if i in (0, 5):
                box = self.poll([self.first, self.last] if i else [])
                state["box"] = {"data": box, "ts": self.at}
            machine = {"mem": {"MemAvailable": 12 << 30, "MemTotal": 120 << 30},
                       "full_avg10": 3.0 if i in (0, 1, 3, 4) else 0.0}
            state["machine"] = {"data": machine, "ts": self.at}
            state["lifecycle"] = {"data": {"engines": {}}, "ts": self.at}
            # The GPU sampler can be missing while the memory guard is active.
            result = self.ck.collect_advice()
            if i < 6:
                self.assertEqual(result, {})
        self.assertEqual(box["guard_prev_at"], self.first["at"])
        self.assertEqual(box["guard_last"], self.last)
        self.assertEqual(result, {"kind": "anti_freeze", "available_gib": .5})
        (self.box / "enabled").write_text("0x0006\n")
        self.at += 3
        state["box"] = {"data": self.ck.collect_box(), "ts": self.at}
        self.assertIs(state["box"]["data"]["lru_gen"], False)
        self.assertEqual(self.ck.collect_advice(), {})


class TheStageIsKeptOnEveryLane(Base):
    """Within one activation a boot does not go back to "starting". The SGLang text lanes and the video lane kept the
    last stage their log proved; the others read the last 300 lines alone, and 13 of the Bolt lane's boots went from
    "allocating the KV pool" back to "starting" under its compile (the reference box's timeline, 2026-10-15 to
    2026-11-23), as the image lane's went back twice under the cockpit's own /health lines (2026-09-22)."""
    FLOOD = ["(EngineCore pid=170) INFO 11-23 14:54:00 [plugin.py:1] a line that names no stage"] * 300

    def lanes(self):
        ck = self.ck
        vllm = lambda u: (lambda lines, key: self.state(ck.nemotron_engine_state, u, key, "_nemotron_log", lines))
        return {
            "kolibri": (lambda lines, key: self.state(ck.kolibri_engine_state, ck.KOLIBRI_UNIT, key, "_kolibri_log", lines),
                        fixture("kolibri-boot.log"), "Loading weights took", "allocating-kv"),
            "nemotron": (vllm(ck.NEMOTRON_UNIT), fixture("nemotron-boot.log"), "Model loading took", "allocating-kv"),
            "nemotron-super": (vllm(ck.NEMOTRON_SUPER_UNIT), fixture("nemotron-super-boot.log"), "Model loading took",
                               "allocating-kv"),
            "flash-local": (vllm(ck.FLASH_LOCAL_UNIT), fixture("flash-local-boot.log"), "Model loading took", "allocating-kv"),
            "ornith": (vllm(ck.ORNITH_UNIT), fixture("ornith-boot.log"), "Model loading took", "allocating-kv"),
            "flash-unsloth": (lambda lines, key: self.state(ck.llamacpp_engine_state, ck.FLASH_UNSLOTH_UNIT, key,
                                                            "_llamacpp_log", lines),
                              fixture("flash-unsloth-boot.log"), "loading draft model", "loading-draft"),
            "transcribe": (lambda lines, key: self.state(ck.transcribe_engine_state, ck.TRANSCRIBE_UNIT, key,
                                                         "_llamacpp_log", lines),
                           fixture("flash-unsloth-boot.log"), "load_model: loading model", "loading-weights"),
            "image": (lambda lines, key: self.state(ck.image_engine_state, ck.IMAGE_UNIT, key, "_image_journal", lines),
                      fixture("image-boot.log"), "Starting FastAPI server", "warming-up"),
            "image-h3": (lambda lines, key: self.state(ck.image_engine_state, ck.IMAGE_H3_UNIT, key, "_image_journal", lines),
                         fixture("image-h3-boot.log"), "Starting FastAPI server", "warming-up"),
        }

    def state(self, read, unit, key, log, lines):
        ck = self.ck
        ck.run = lambda argv, **kw: "abc\n" if argv[:2] == ["docker", "ps"] else ""
        ck.kolibri_healthy = ck.transcribe_healthy = lambda: False
        ck.image_healthy = lambda unit=None: False
        setattr(ck, log, lambda *a: list(lines))
        st, _, _ = read(unit, active="active", sub="running", prev_state="starting", enter_key=key)
        return st["state"]

    def test_a_flood_inside_one_boot_keeps_the_stage_it_had_reached(self):
        for lane, (read, lines, needle, stage) in self.lanes().items():
            upto = next(i for i, ln in enumerate(lines) if needle in ln) + 1
            with self.subTest(lane=lane):
                self.assertEqual(read(lines[:upto], "7000"), stage)
                self.assertEqual(read(self.FLOOD, "7000"), stage, "back to starting under a log that names no stage")
                self.assertEqual(read(self.FLOOD, "7000"), stage)

    def test_a_new_activation_starts_from_what_its_own_log_says(self):
        for lane, (read, lines, needle, stage) in self.lanes().items():
            upto = next(i for i, ln in enumerate(lines) if needle in ln) + 1
            with self.subTest(lane=lane):
                self.assertEqual(read(lines[:upto], "8000"), stage)
                self.assertEqual(read(self.FLOOD, "9000"), "starting")

    def test_evidence_always_wins_over_what_was_seen(self):
        for lane, (read, lines, needle, stage) in self.lanes().items():
            upto = next(i for i, ln in enumerate(lines) if needle in ln) + 1
            with self.subTest(lane=lane):
                self.assertEqual(read(lines[:upto], "10000"), stage)
                self.assertEqual(read(lines, "10000"), "warming-up")

    def test_an_activation_systemd_does_not_date_keeps_nothing(self):
        # a unit that is not active yet reads 0: what one start said is not another's
        read, lines, needle, stage = self.lanes()["kolibri"]
        upto = next(i for i, ln in enumerate(lines) if needle in ln) + 1
        self.assertEqual(read(lines[:upto], "0"), stage)
        self.assertEqual(read(self.FLOOD, "0"), "starting")


INKLING = "qwen38-inkling.service"


class FollowedStart(Base):
    """The Inkling 2 Mini lane's start, tick by tick on a clock of the test's own."""
    STILL = fixture("inkling-615-boot.log")
    SERVED = fixture("inkling-boot.log")

    def setUp(self):
        super().setUp()
        ck = self.ck
        self.saved = {k: getattr(ck, k) for k in ("mono", "monotonic_now", "CGROUP_DIR", "INKLING_UNIT_PATH", "mem_available_gib",
                                                  "engine_server_info", "NVIDIA_MODULE_VERSION")}
        for d in (ck.BOOT_WATCH, ck.NOTED_READY, ck.LOG_LINE, ck.BOOT_SEEN, ck.BOOT_HEAD_READ, ck.UNHEALTHY_TICKS, ck.CONTAINER_ID,
                  getattr(ck, "HELD_UNTIL", {})):
            d.clear()
        ck.KERNEL_SEEN.update(refused=[], xid=[])
        ck.EVENTS.clear()
        ck.LIFE.update(states={}, enter={}, witnessed={}, boot_target={})
        (self.box / ck.HISTORY_FILE_NAME).unlink(missing_ok=True)
        ck.INKLING_UNIT_PATH = ck.UNIT_PATHS[INKLING] = self.box / INKLING
        ck.INKLING_UNIT_PATH.write_text("ExecStart=docker run --model-path thinkingmachines/Inkling-2-Mini\n")
        self.cg = Path(tempfile.mkdtemp(prefix="cg-", dir=self.box))
        self.scope = self.cg / "system.slice" / "docker-c0ffee0123.scope"
        self.scope.mkdir(parents=True)
        ck.CGROUP_DIR = self.cg
        self.t = 0.0
        ck.mono = lambda: 5000.0 + self.t
        ck.monotonic_now = lambda: 9000.0 + self.t
        ck.mem_available_gib = lambda: 97.0
        ck.engine_server_info = lambda timeout: {"max_total_num_tokens": 0}
        self.unit = {"ActiveState": "active", "SubState": "running", "Result": "success"}
        self.run_id, self.log, self.healthy = "run-1", self.STILL, False
        self.guard, self.container = "", True         # the start guard's last word in the journal, and docker's
        self.gpu = {"power_w": 5.0, "use_pct": 1, "procs": [{"pid": -1, "mem": "19900 MiB", "name": "sglang"}],
                    "driver": "615.71.09", "smi": None, "held": None}
        self.disk, self.own = 0, 2 * 10**9
        ck.run = self.answer

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(self.ck, k, v)
        self.ck.UNIT_PATHS[INKLING] = self.saved["INKLING_UNIT_PATH"]

    def answer(self, argv, timeout=5.0, merge_err=False, **kw):
        line = " ".join(argv)
        if line.startswith(f"systemctl show {INKLING}"):
            up = self.unit["ActiveState"] == "active"
            return "".join(f"{k}={v}\n" for k, v in self.unit.items()) + \
                f"InvocationID={self.run_id}\nActiveEnterTimestampMonotonic={9000 * 10**6 if up or self.t else 0}\n"
        if line == "docker ps -q -f name=^qwen38-inkling$":
            return "c0ffee0123\n" if self.unit["ActiveState"] == "active" and self.container else ""
        if line.startswith(f"journalctl -u {INKLING}"):
            return self.guard + "\n"
        if line == "docker logs --tail 300 qwen38-inkling":
            return "\n".join(self.log) + "\n"
        return ""

    def tick(self, dt=2.0):
        ck = self.ck
        self.t += dt
        (self.scope / "io.stat").write_text(f"8:0 rbytes={self.disk} wbytes=0 rios=1 wios=0\n259:0 rbytes=4096 wbytes=0\n")
        (self.scope / "memory.current").write_text(f"{self.own}\n")
        with ck.STATE_LOCK:
            ck.STATE["engine_fast"] = {"data": {"healthy": self.healthy, "load": [{"num_reqs": 0}]}, "ts": ck.time.time()}
            ck.STATE["gpu"] = {"data": dict(self.gpu), "ts": ck.time.time()}
        out = ck.collect_lifecycle()
        self.assertNotIn("error", out)
        return out["engines"][INKLING]

    def held(self):
        self.gpu["held"] = {"unit": INKLING, "doing": "loading", "mhz": 942, "max_mhz": 3003, "watts": 5.1, "reasons": 0x400}

    def said(self, kind="boot"):
        return [e["msg"] for e in self.ck.EVENTS if e["kind"] == kind]

    def past(self, seconds):
        e = None
        while self.t < seconds:
            e = self.tick()
        return e


class AStartThatBarelyMoves(FollowedStart):
    def test_watch_counts_all_starts_even_when_only_five_are_drawn(self):
        history = self.box / self.ck.HISTORY_FILE_NAME
        starts = [1440, 1260, 108, 110, 180, 190, 200, 210]
        history.write_text(json.dumps({INKLING: starts}))
        engine = self.tick()
        self.assertEqual(engine["boots"], starts[-5:])
        self.assertEqual(engine["boot_count"], 8)
        self.assertEqual(engine["usual"]["n"], 6)
        self.assertEqual(engine["usual"]["s"], 185)
        self.assertEqual(engine["eta"], 195)

    def test_slow_initial_start_and_rate_drift_produce_one_warning(self):
        history = self.box / self.ck.HISTORY_FILE_NAME
        history.write_text(json.dumps({INKLING: [377.0]}))
        for _ in range(150):
            self.own += 8_600_000
            engine = self.tick()
        self.assertEqual(engine["usual"], {"s": 180.0, "n": 0, "long": 300.0})
        self.assertEqual(engine["watch"]["level"], "normal")
        self.own += 8_600_000
        self.assertEqual(self.tick()["watch"]["level"], "still")
        for _ in range(50):
            self.own += 9_200_000
            self.assertEqual(self.tick()["watch"]["level"], "still")
        self.own += 170_000_000
        self.assertEqual(self.tick()["watch"]["level"], "long")
        self.assertEqual(len(self.said()), 1)
        self.assertEqual(json.loads(history.read_text())[INKLING], [377.0])

    def test_under_615_it_is_said_with_its_facts_and_what_to_do(self):
        (self.box / self.ck.HISTORY_FILE_NAME).write_text(json.dumps({
            INKLING: [232.0], f"{INKLING}:starts": [{"run": "run-0", "at": 1795535000, "driver": "580.178.04",
                                                     "kernel": os.uname().release, "took": 84 * 2**30}]}))
        e = self.past(20)
        self.assertEqual((e["state"], e["watch"]["level"]), ("loading-weights", "normal"))
        self.assertEqual(e["usual"], {"s": 232.0, "n": 1, "long": 290.0})
        self.held()
        e = self.past(80)
        w = e["watch"]
        self.assertEqual(w["level"], "still")
        self.assertGreaterEqual(w["still_s"], 60)
        self.assertEqual(w["causes"], [
            "The GPU's clock is held at 942 MHz of 3,003, 5 W, while this lane loads; the driver says what limits it: "
            "reliability policy (0x400).",
            "The NVIDIA driver is 615.71.09; this lane last started under 580.178.04, on 2026-11-24."])
        self.assertIn("go back to NVIDIA driver 580.178.04: the one thing read here that changed", " ".join(w["todo"]))
        self.assertIn("cut its power for a minute", " ".join(w["todo"]))
        self.assertEqual((w["read"], w["took"], w["line_least"]), (4096, 84 * 2**30, False))
        self.assertTrue(w["line"].startswith("[2026-11-29 02:34:53 PID135] Found local HF snapshot"))
        self.past(120)
        self.assertEqual(len(self.said()), 1, "said once for one start")
        self.assertIn("qwen38-inkling: it barely moves while loading its weights; The GPU's clock is held", self.said()[0])

    def test_one_whose_memory_moves_is_normal_and_its_rate_is_said(self):
        self.held()
        while self.t < 200:
            self.own = 2 * 10**9 + int(168e6 * (self.t % 60))
            e = self.tick()
            self.assertEqual(e["watch"]["level"], "normal")
        self.assertAlmostEqual(e["watch"]["mem_rate"] / 1e6, 168, delta=20)
        self.assertEqual(self.said(), [])

    def test_one_whose_disk_moves_is_normal(self):
        self.held()
        while self.t < 200:
            self.disk = int(155e6 * self.t)
            e = self.tick()
            self.assertEqual(e["watch"]["level"], "normal")
        self.assertAlmostEqual(e["watch"]["read_rate"] / 1e6, 155, delta=1)

    def test_a_box_whose_cgroups_cannot_be_read_is_never_said_to_barely_move(self):
        self.ck.CGROUP_DIR = self.box / "no-such-cgroup"
        self.held()
        levels = set()
        while self.t < 500:
            levels.add(self.tick()["watch"]["level"])
        self.assertEqual(levels, {"normal", "long"}, "longer than usual is all that is known")

    def test_nvidia_smi_silent_is_said_and_never_taken_for_still(self):
        self.gpu = {"power_w": None, "use_pct": None, "procs": None, "driver": None,
                    "smi": "Failed to initialize NVML: Driver/library version mismatch", "held": None}
        e = self.past(500)
        self.assertEqual(e["watch"]["level"], "long")
        self.assertIn("nvidia-smi does not answer: Failed to initialize NVML: Driver/library version mismatch.", e["watch"]["causes"])

    def test_another_programs_gpu_memory_is_named(self):
        self.gpu["procs"].append({"pid": os.getpid(), "mem": "24000 MiB", "name": "python3"})
        e = self.past(500)
        mine = [c for c in e["watch"]["causes"] if "GPU memory" in c]
        self.assertEqual(mine, [f"python3 (pid {os.getpid()}) holds 25.2 GB of GPU memory and is not this lane's."])

    def test_the_kernels_xid_since_this_start_is_a_fault(self):
        now = self.ck.time.time()
        self.ck.KERNEL_SEEN.update(xid=[(now - 4000, "13, an older start's"), (now + 10, "79, GPU has fallen off the bus.")])
        e = self.past(80)
        self.assertEqual(e["watch"]["level"], "still")
        self.assertEqual(e["watch"]["causes"], ["The GPU driver logged 1 Xid error since this start, the last: 79, GPU has fallen off the bus."])

    def test_the_line_shown_holds_no_secret(self):
        self.log = self.STILL + ["[2026-11-29 02:34:53] server_args api_key='test-key-of-no-box', hf_token=hf_abcdefghijklmnopqrstuvwxyz, port=1"]
        line = self.past(6)["watch"]["line"]
        for secret in ("test-key-of-no-box", "hf_abcdefgh"):
            self.assertNotIn(secret, line)
        self.assertIn("port=1", line)

    def test_a_cockpit_that_came_in_the_middle_says_at_least(self):
        self.t = 100.0
        e = self.tick()
        self.assertTrue(e["watch"]["line_least"])
        self.assertIsNone(e["watch"]["taken"], "what the box had at its beginning is not known")
        self.log = self.STILL + ["[2026-11-29 02:36:00 PID135] another line"]
        self.assertFalse(self.tick()["watch"]["line_least"])

    def test_a_line_of_the_start_before_is_not_this_ones(self):
        self.ck.LOG_LINE[INKLING] = ("a line of yesterday's boot", -80000.0)
        self.log = []
        self.assertIsNone(self.tick()["watch"]["line"])


class ItsCheckpointsSize(FollowedStart):
    def test_the_weight_files_of_the_snapshot_its_unit_names(self):
        ck, hf = self.ck, Path(tempfile.mkdtemp(prefix="hf-", dir=self.box))
        snap = hf / "hub" / "models--thinkingmachines--Inkling-2-Mini" / "snapshots" / ("b" * 40)
        snap.mkdir(parents=True)
        (snap / "model-00001-of-00001.safetensors").write_bytes(b"x" * 1000)
        (snap / "mtp.safetensors").write_bytes(b"x" * 24)
        (snap / "tokenizer.json").write_bytes(b"x" * 500)
        ck.INKLING_UNIT_PATH.write_text(f"ExecStart=docker run -v {hf}:/root/.cache/huggingface img --model-path "
                                        f"thinkingmachines/Inkling-2-Mini --revision {'b' * 40}\n")
        ck.UNIT_TARGET_CACHE.clear()
        self.assertEqual(ck.checkpoint_bytes(INKLING), 1024)

    def test_none_for_a_lane_that_loads_a_part_of_its_repository_or_a_checkpoint_not_found(self):
        ck = self.ck
        for unit in (ck.VIDEO_UNIT, ck.IMAGE_H3_UNIT, ck.TRANSCRIBE_UNIT, ck.FLASH_UNSLOTH_UNIT, ck.KOLIBRI_UNIT):
            self.assertIsNone(ck.checkpoint_bytes(unit), unit)
        ck.INKLING_UNIT_PATH.write_text("ExecStart=docker run --model-path /models/mine\n")
        ck.UNIT_TARGET_CACHE.clear()
        self.assertIsNone(ck.checkpoint_bytes(INKLING))


class WhatAStartLeavesBehind(FollowedStart):
    def history(self):
        return json.loads((self.box / self.ck.HISTORY_FILE_NAME).read_text())

    def stop(self, **unit):
        self.unit = {"ActiveState": "inactive", "SubState": "dead", "Result": "success", **unit}
        return self.tick()

    def test_one_stopped_before_it_was_ready_leaves_a_trace(self):
        self.held()
        self.past(452)
        e = self.stop()
        self.assertEqual(e["cut"], "stopped after 7 min 34 s while loading its weights, barely moving, NVIDIA driver 615.71.09")
        self.assertEqual(self.said()[-1], "qwen38-inkling: start " + e["cut"] + ", before it was ready")
        cut = self.history()[f"{INKLING}:cuts"][-1]
        self.assertEqual((cut["how"], cut["stage"], cut["driver"], cut["run"]), ("stopped", "loading-weights", "615.71.09", "run-1"))
        for _ in range(3):
            self.assertEqual(self.tick()["cut"], e["cut"], "its card says it until a start serves")
        self.assertEqual(len(self.history()[f"{INKLING}:cuts"]), 1)

    def test_a_start_that_serves_takes_the_trace_off_and_is_recorded(self):
        self.past(60)
        self.stop()
        self.run_id, self.t, self.log, self.gpu["driver"] = "run-2", 0.0, self.SERVED, "595.99.02"
        self.unit = {"ActiveState": "active", "SubState": "running", "Result": "success"}
        self.ck.mem_available_gib = lambda: 117.0
        self.ck.LIFE["enter"][INKLING] = "1"          # the cockpit saw it stopped: this is a new activation
        self.past(40)
        self.ck.mem_available_gib = lambda: 33.0
        self.healthy = True
        e = self.tick()
        self.assertEqual((e["state"], e["watch"], e["cut"]), ("ready", None, None))
        start = self.history()[f"{INKLING}:starts"][-1]
        self.assertEqual((start["run"], start["driver"], start["took"], start["s"]), ("run-2", "595.99.02", 84 * 2**30, 42.0))
        self.assertEqual(start["kernel"], os.uname().release)
        self.stop()
        self.assertIsNone(self.tick()["cut"])

    def test_a_lane_met_serving_is_recorded_once_with_no_duration(self):
        # the lane that starts with the box: no cockpit saw it begin, and its driver is the one to compare the next with
        self.t, self.healthy = 4000.0, True
        wrote, save = [], self.ck.save_history
        self.addCleanup(setattr, self.ck, "save_history", save)
        self.ck.save_history = lambda h: (wrote.append(1), save(h))
        for _ in range(5):
            self.tick()
        self.assertEqual(len(wrote), 1, "the history is written once, not at every tick of a lane that serves")
        self.ck.NOTED_READY.clear()                    # the cockpit restarted
        self.tick()
        starts = self.history()[f"{INKLING}:starts"]
        self.assertEqual([(x["run"], x["s"], x["driver"]) for x in starts], [("run-1", None, "615.71.09")])
        self.assertNotIn(INKLING, self.history(), "its duration is no boot this cockpit watched")

    def test_a_crash_loop_says_itself_once(self):
        for k in range(4):
            self.run_id, self.t = f"run-{k}", 0.0
            self.unit = {"ActiveState": "active", "SubState": "running", "Result": "success"}
            self.past(20)
            self.stop(ActiveState="activating", SubState="auto-restart")
        self.assertEqual(len(self.history()[f"{INKLING}:cuts"]), 4)
        self.assertEqual(len(self.said()), 1, self.said())
        self.assertIn("start failed after 22 s while loading its weights", self.said()[0])

    def test_one_the_guard_held_leaves_none(self):
        self.unit = {"ActiveState": "activating", "SubState": "start-pre", "Result": "success"}
        self.past(30)
        self.assertIsNone(self.stop()["cut"])
        self.assertEqual(self.said(), [])

    WAITS = ("preflight: qwen38-inkling.service waits for room: its engine needs 101.0 GiB available to start and the box has "
             "71.2 GiB, waited 0 s of 600. The largest other holders: python3 30.1 GiB.")

    def wait_for_room(self, seconds):
        """The guard's wait inside the unit's ExecStart, the unit active: no container yet."""
        self.guard, self.container, self.log = self.WAITS, False, []
        self.ck.LIFE["enter"][INKLING] = "1"          # the cockpit saw it stopped: this is a new activation
        return self.past(seconds)

    def test_the_wait_for_room_is_no_part_of_the_start(self):
        """Up to 10 minutes inside ExecStart (v1.70.2), counted as the engine's: a start said "longer than usual" from its
        first second, and the usual time of this lane's starts learned with the wait in it (third code review)."""
        (self.box / self.ck.HISTORY_FILE_NAME).write_text(json.dumps({INKLING: [232.0], f"{INKLING}:boot:inkling": [232.0]}))
        e = self.wait_for_room(400)
        self.assertEqual((e["state"], e["elapsed"], e["watch"]), ("starting", None, None))
        self.assertIn("its engine needs 101.0 GiB", e["held"])
        self.ck.mem_available_gib = lambda: 117.0      # the other program closed: what this start takes counts from here
        self.guard = ("preflight: qwen38-inkling.service starts: room for its engine, 117.0 GiB available for the 101.0 GiB it "
                      "needs (its lowest point)")
        self.container, self.log = True, self.SERVED
        e = self.past(440)
        self.assertEqual((e["held"], e["elapsed"], e["watch"]["level"]), (None, 40.0, "normal"))
        self.ck.mem_available_gib = lambda: 33.0
        self.healthy = True
        e = self.tick()
        self.assertEqual(e["state"], "ready")
        start = self.history()[f"{INKLING}:starts"][-1]
        self.assertEqual((start["s"], start["took"]), (42.0, 84 * 2**30))
        self.assertEqual(self.history()[INKLING][-1], 42.0, "the time its starts take, the wait left out")

    LACKS = ("preflight: qwen38-inkling.service lacks room: its engine needs 101.0 GiB available to start (its lowest "
             "point) and the box has 71.2 GiB. Close what is not needed")

    def test_one_refused_for_room_leaves_no_trace_of_a_start_cut(self):
        """Refused after its wait, or at once (more than the box can ever have): the guard stays a second after its word, the
        unit still active, and a tick in that second followed a start that never ran its engine (fourth code review)."""
        for waited, seen in ((600, False), (600, True), (0, True)):
            with self.subTest(waited=waited, tick_before_it_exits=seen):
                self.setUp()
                if waited:
                    self.wait_for_room(waited)
                else:
                    self.guard, self.container, self.log = "", False, []
                    self.tick()                # its guard has not said a word yet
                self.guard = self.LACKS
                if seen:
                    self.assertEqual(self.tick()["state"], "starting")
                e = self.stop(ActiveState="failed", SubState="failed", Result="exit-code")
                self.assertIsNone(e["cut"])
                self.assertIn("the box has 71.2 GiB", e["room"])
                self.assertEqual(self.said(), [])

    def test_one_its_head_stopped_leaves_none_either(self):
        """The head of ExecStart stops a start that cannot succeed (its engine stopped twice in a row, its port taken): the
        starts before it are told as cut, this one ran no engine and its card says why."""
        self.guard, self.container, self.log = "", False, []
        self.tick()
        self.guard = "preflight: qwen38-inkling.service gave up: port 30000 is already taken by another program (python3, pid 7)"
        self.tick()
        e = self.stop(ActiveState="failed", SubState="failed", Result="exit-code")
        self.assertIsNone(e["cut"])
        self.assertIn("port 30000 is already taken", e["gaveup"])
        self.assertEqual(self.said(), [])

    def test_the_history_an_older_cockpit_wrote_and_one_edited_by_hand_are_read(self):
        lc = self.ck.lc
        old = {INKLING: [377.0, 232.9], f"{INKLING}:boot:inkling": [377.0, 232.9], f"{INKLING}:pool:inkling": [496256]}
        self.assertIsNone(lc.last_start(old, INKLING))
        self.assertIsNone(lc.cut_since(old, INKLING))
        new = lc.record_cut(lc.record_start(dict(old), INKLING, {"run": "a", "at": 10}), INKLING, {"run": "b", "at": 20, "s": 5})
        self.assertEqual({k: new[k] for k in old}, old, "an older cockpit reads its own keys as they were")
        self.assertEqual(lc.boots_for(new, INKLING, "inkling"), [377.0, 232.9])
        for junk in ("x", 5, None, {"a": 1}, [None, "x", {"run": "no date"}, {"at": "10"}]):
            h = {f"{INKLING}:starts": junk, f"{INKLING}:cuts": junk}
            self.assertEqual((lc.last_start(h, INKLING), lc.last_cut(h, INKLING), lc.cut_since(h, INKLING)), (None, None, None))
            lc.record_start(h, INKLING, {"run": "a", "at": 10})
            self.assertEqual(lc.last_start(h, INKLING)["run"], "a")

    def test_the_series_are_bounded(self):
        lc, h = self.ck.lc, {}
        for k in range(40):
            lc.record_start(h, INKLING, {"run": str(k), "at": k})
            lc.record_cut(h, INKLING, {"run": str(k), "at": k})
        self.assertEqual((len(h[f"{INKLING}:starts"]), len(h[f"{INKLING}:cuts"])), (12, 6))


class TheGpuReads(FollowedStart):
    """One nvidia-smi query, its fields after the four, and whatever it answers."""

    def query(self, *answers):
        calls, left = [], list(answers)

        def run(argv, timeout=5.0, merge_err=False, **kw):
            if argv[0] != "nvidia-smi" or not argv[1].startswith("--query-gpu="):
                return ""
            calls.append(argv[1])
            text, ok = left.pop(0) if len(left) > 1 else left[0]
            r = self.ck.Ran(text)
            r.ok = ok
            return r
        self.ck.run = run
        self.ck.GPU_QUERY.update(more=True, margin=True)
        self.ck.GPU_READS.clear()
        return calls

    def test_the_limits_and_the_driver_ride_the_same_query(self):
        calls = self.query(("5.01, 49, 942, 1, 0x0000000000000400, 615.71.09, 3003\n", True))
        d = self.ck.collect_gpu()
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("--query-gpu=power.draw,temperature.gpu,clocks.current.graphics,utilization.gpu,"))
        self.assertEqual((d["power_w"], d["temp_c"], d["use_pct"], d["clock"]["mhz"]), (5.01, 49.0, 0, 942))
        self.assertEqual((d["driver"], d["max_mhz"], d["limits"], d["kernel"]),
                         ("615.71.09", 3003, ["reliability policy (0x400)"], os.uname().release))

    def test_an_nvidia_smi_without_those_fields_still_gives_the_four(self):
        calls = self.query(('Field "clocks_event_reasons.active" is not a valid field to query.\n', False), ("10.6, 46, 2411, 2\n", True))
        self.ck.NVIDIA_MODULE_VERSION = self.box / "module-version"
        self.ck.NVIDIA_MODULE_VERSION.write_text("570.11.22\n")
        d = self.ck.collect_gpu()
        self.assertEqual((d["power_w"], d["clock"]["mhz"], d["limits"], d["driver"]), (10.6, 2411, None, "570.11.22"))
        self.ck.collect_gpu()
        self.assertEqual([c.count(",") for c in calls], [7, 3, 3], "refused once, the four are asked alone after")

    def test_driver_margin_or_only_the_existing_fields(self):
        readings = "51.15, 91, 2502, 88, 0x0000000000000000, 580.196.07, 3003"
        calls = self.query((readings + ", 4\n", True))
        self.assertEqual(self.ck.collect_gpu()["margin_c"], 4)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].endswith(",temperature.gpu.tlimit"))
        calls = self.query(('Field "temperature.gpu.tlimit" is not a valid field to query.\n', False), (readings + "\n", True))
        for _ in range(2):
            d = self.ck.collect_gpu()
            self.assertIsNone(d["margin_c"])
            self.assertEqual((d["temp_c"], d["driver"], d["max_mhz"]), (91, "580.196.07", 3003))
        self.assertEqual([c.count(",") for c in calls], [7, 6, 6])

    def test_unknown_process_row_does_not_discard_telemetry_or_imply_an_idle_gpu(self):
        self.query(("71.15, 91, 2502, 88, 0x0000000000000000, 580.196.07, 3003, 4\n", True))
        regular = self.ck.run
        for row in ("[N/A], 42 MiB", "unknown", "0, 4", "-1, 4", "23, 4\n?, 4", "23, 88, 3", "7" * 5000 + ", 5"):
            with self.subTest(row=row[:14]):
                self.ck.run = lambda argv, *a, **k: row if argv[1].startswith("--query-compute-apps") else regular(argv, *a, **k)
                d = self.ck.collect_gpu()
                self.assertIsNone(d["procs"])
                self.assertEqual((d["temp_c"], d["power_w"], d["use_pct"]), (91, 71.15, 88))
                self.assertFalse(self.ck.advice._hot(d))

    def test_thermal_margin_never_uses_an_ambiguous_device_or_invalid_number(self):
        readings = "71.15, 91, 2502, 88, 0x0000000000000000, 580.196.07, 3003"
        for extra in ("", ", [N/A]", ", nan", ", 4, 1", ", 4\n" + readings + ", 4"):
            self.query((readings + extra + "\n", True))
            self.assertIsNone(self.ck.collect_gpu()["margin_c"])

    def test_what_is_not_read_is_none_and_the_panel_stays(self):
        for text, ok in (("[N/A], [N/A], [N/A], [N/A], [N/A], [N/A], [N/A]\n", True), ("", False), ("", True), ("garbage", True),
                         ("Failed to initialize NVML: Driver/library version mismatch\nNVML library version: 615.71\n", False)):
            with self.subTest(answer=text[:30], ok=ok):
                self.query((text, ok))
                self.ck.NVIDIA_MODULE_VERSION = self.box / "absent"
                d = self.ck.collect_gpu()
                self.assertNotIn("error", d)
                self.assertEqual((d["power_w"], d["temp_c"], d["use_pct"], d["limits"], d["held"], d["driver"]), (None,) * 6)
                self.assertEqual(d["smi"], None if ok else text.split("\n")[0] or "no answer")

    def test_the_clock_held_low_while_a_lane_loads_and_not_while_it_starts(self):
        self.query(("5.01, 49, 942, 1, 0x0000000000000400, 615.71.09, 3003\n", True))
        for state, want in (("starting", None), ("loading-weights", "loading"), ("stopped", None)):
            with self.subTest(state=state):
                self.ck.GPU_READS.clear()
                self.ck.GPU_BUSY.update(unit=None, what=None, since=None)
                self.ck.LIFE["states"] = {INKLING: state}
                held = []
                for _ in range(16):
                    self.t += 3
                    held.append(self.ck.collect_gpu()["held"])
                self.assertEqual((held[-1] or {}).get("doing"), want)
                if want:
                    self.assertEqual((held[-1]["unit"], held[-1]["mhz"], held[-1]["limits"]), (INKLING, 942, ["reliability policy (0x400)"]))
                    self.assertLessEqual(next(i for i, h in enumerate(held) if h) * 3, 33, "said within half a minute")

    def test_at_rest_idle_and_the_power_cap_are_no_limit(self):
        self.ck.LIFE["states"] = {}
        self.query(("3.85, 47, 208, 0, 0x0000000000000004, 595.99.02, 3003\n", True))
        self.assertEqual(self.ck.collect_gpu()["limits"], [])


class TheKernelsXid(FollowedStart):
    def test_its_lines_are_kept_with_their_time(self):
        out = ("2026-11-30T03:40:01+0100 gx10 kernel: NVRM: Xid (PCI:000f:01:00): 79, pid=4242, GPU has fallen off the bus.\n"
               "2026-11-30T03:40:02+0100 gx10 kernel: NVRM: alloc NV_ERR_NO_MEMORY\nnot a kernel line\n")
        self.ck.run = lambda argv, **kw: out
        self.ck.KERNEL_LAST.clear()
        self.ck.KERNEL_LAST["count"] = None
        d = self.ck.collect_kernel()
        self.assertEqual((d["xid_1h"], d["xid_last"], d["nvrm_oom_1h"]), (1, "79, pid=4242, GPU has fallen off the bus.", 1))
        at = self.ck.KERNEL_SEEN["xid"][0][0]
        self.assertEqual(self.ck.time.strftime("%Y-%m-%dT%H:%M:%S", self.ck.time.gmtime(at)), "2026-11-30T02:40:01")
        self.assertEqual(len(self.ck.KERNEL_SEEN["refused"]), 1)


if __name__ == "__main__":
    unittest.main()

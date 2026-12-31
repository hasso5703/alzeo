"""Live plan estimates with isolated disk, GPU, and engine state."""

import importlib
import json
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

NANO, OLD, REV = "qwen38-mistral-5-nano.service", "qwen38-27b.service", "a" * 40
CKPT = "/checkpoint/snapshots/" + REV
lanes_stub = types.ModuleType("spark_lanes")
lanes_stub._recent = lambda ts, now, lim: type(ts) is float and 0 <= now - ts <= lim
lanes_stub._View = lambda cp, now: cp.view
lanes_stub.counts = lambda cp, unit: cp.counts
lanes_stub._get = lambda cp, name, path: cp.metrics
gate_stub = types.ModuleType("spark_gate")
gate_stub.Gate = lambda cp: cp.gate
with mock.patch.dict(sys.modules, {"spark_lanes": lanes_stub, "spark_gate": gate_stub}):
    sys.modules.pop("live_plan", None)
    plan = importlib.import_module("live_plan")

ARGS = [
    "/opt/alzeo/start.pyc",
    CKPT,
    "--revision",
    REV,
    "--served-model-name",
    plan.TARGET,
    "--max-model-len",
    "262144",
    "--gpu-memory-utilization",
    "0.62",
    "--kv-cache-dtype",
    "fp8_ds_mla",
]
METRICS = "".join(
    f'vllm:spec_decode_num_verified_tokens_per_pos_total{{position="{i}"}} 1\n'
    for i in range(3)
)
SOUND = {"ready": True, "download": 0, "required": 0, "gpu": "cuda", "missing": []}
P128 = {"target": plan.TARGET, "nano": {"window": "128k", "budget": "fast"}}


class View:
    def __init__(self):
        self.current = OLD
        self.lanes = {OLD: "27b", NANO: "mistral-5-nano"}

    def activation(self, unit):
        return (unit, "1", "run-1")


def make_cp(tmp):
    (tmp / "meminfo").write_text("MemTotal: 131072000 kB\nMemAvailable: 104857600 kB\n")
    (tmp / NANO).write_text("")
    M = lambda value: mock.Mock(return_value=value)
    return types.SimpleNamespace(
        DRY_RUN=False,
        _NANO=types.SimpleNamespace(service_values=lambda *args: (262144, "0.62")),
        MISTRAL_5_NANO_UNIT=NANO,
        MISTRAL_5_NANO_UNIT_PATH=tmp / NANO,
        CONFIG_DIR=tmp,
        ROOM_MEMINFO=tmp / "meminfo",
        REPO_DIR=tmp,
        PROXY_BASE="http://127.0.0.1:8080",
        ENGINE_BASE="http://moteur",
        STATE_LOCK=threading.Lock(),
        STATE={},
        PERIODS={"gpu": 2},
        UNIT_PATHS={},
        on_demand_unit_path=lambda u: tmp / u,
        view=View(),
        counts={"total": 0},
        gate=mock.Mock(**{"count.return_value": 0}),
        metrics=METRICS,
        install_running=M(False),
        pending_present=M(False),
        lane_startable=M(True),
        nano_recipe_image_id=M("sha256:abc"),
        unit_target=M(
            {"target": plan.TARGET, "nano": {"window": "256k", "budget": "compact"}}
        ),
        room_table=M(
            {"units": {NANO: {"kind": "share", "extra_mib": 1000, "images_mib": 5000}}}
        ),
        _NANO_OPTIONS={
            "256k": {"memory": {"compact": 0.75}},
            "128k": {"memory": {"fast": 0.5}},
        },
        lane_holds_mib=M((50000,)),
        en=types.SimpleNamespace(ENGINES={NANO: {"unit_image": "i"}}),
        load_plan=M(
            {
                "state": "complete",
                "need_bytes": 10**10,
                "free": 10**12,
                "docker_free": 10**12,
                "shared_disk": True,
            }
        ),
        collect_box=M(
            {
                "memory_guard": {"active": "active"},
                "anti_freeze": {"ms": 1000},
                "lru_gen": True,
            }
        ),
        run=M("sha256:abc|" + json.dumps(ARGS)),
        unit_invocation=M("run-1"),
        read_pins=M({"pins": {"MISTRAL_5_NANO_REV": REV}}),
        http_json=M(
            {"data": [{"id": plan.TARGET, "root": CKPT, "max_model_len": plan.TOKENS}]}
        ),
    )


class PlanTests(unittest.TestCase):
    def setUp(self):
        for name in ("run", "check_output", "Popen"):
            patcher = mock.patch.object(
                subprocess, name, side_effect=AssertionError(name)
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cp = make_cp(self.tmp)

    def refused(self, reason, fn, *args, **kw):
        with self.assertRaises(plan.Refused) as ctx:
            fn(*args, **kw)
        self.assertEqual(str(ctx.exception), reason)

    def make(self, **sound):
        with mock.patch.object(plan, "installation", return_value={**SOUND, **sound}):
            return plan.make(self.cp, self.tmp)[1]

    def test_profile(self):
        self.assertEqual(plan.profile(self.cp), plan.PROFILE)
        for bad in (
            {**P128, "target": "autre"},
            {"target": plan.TARGET, "nano": {"window": "256k"}},
        ):
            self.cp.unit_target.return_value = bad
            self.refused("unknown_profile", plan.profile, self.cp)
        self.cp.MISTRAL_5_NANO_UNIT_PATH.unlink()
        self.assertIsNone(plan.profile(self.cp))

    def test_engine_parameters(self):
        self.assertEqual(plan.engine(self.cp), (NANO, "1", "run-1"))
        self.assertEqual(self.cp.run.call_args.args[0][-1], "qwen38-mistral-5-nano")
        swap = lambda i, v: ARGS[:i] + [v] + ARGS[i + 1 :]
        for args in (
            swap(1, CKPT[:-1] + "b"),
            swap(7, "131072"),
            swap(9, "0.9"),
            ARGS[:8] + ARGS[10:],
            ARGS + ["--max-model-len=262144"],
            ARGS[:6] + ["--max-model-len=262144"] + ARGS[8:],
        ):
            self.cp.run.return_value = "sha256:abc|" + json.dumps(args)
            self.refused("wrong_engine", plan.engine, self.cp)
        self.cp.run.return_value = "sha256:old|" + json.dumps(ARGS)
        self.refused("wrong_engine", plan.engine, self.cp)

    def test_engine_unknown_state(self):
        for reason, name, value in (
            ("profile_changed", "unit_target", P128),
            ("wrong_engine", "nano_recipe_image_id", None),
            ("unknown_revision", "read_pins", {"pins": {"MISTRAL_5_NANO_REV": "main"}}),
            (
                "wrong_engine",
                "http_json",
                {"data": [{"id": plan.TARGET, "root": CKPT}]},
            ),
            ("state_changed", "unit_invocation", "run-2"),
        ):
            cp = make_cp(self.tmp)
            getattr(cp, name).return_value = value
            self.refused(reason, plan.engine, cp)
        for metrics in (None, METRICS.replace('"2"', '"3"')):
            self.cp.metrics = metrics
            self.refused("mtp_unavailable", plan.engine, self.cp)

    def test_memory_insufficient_and_options(self):
        ram = plan.memory(self.cp, loaded=False)
        self.assertEqual(
            [ram[k] for k in ("total", "available", "cold", "required", "fits")],
            [128000, 102400, 102000, 112360, False],
        )
        loaded = plan.memory(self.cp, loaded=True)
        self.assertEqual((loaded["required"], loaded["fits"]), (plan.AUDIO_MIB, True))
        small = plan.memory(self.cp, loaded=False, profile_key=("128k", "fast"))
        self.assertEqual((small["required"], small["fits"]), (80360, True))
        self.cp.room_table.return_value["units"][NANO]["images_mib"] = 20000
        self.assertEqual(plan.memory(self.cp, loaded=False)["required"], 121096)

    def test_prior_profile_reserves_room_for_images_and_the_box_without_live_audio(self):
        room = plan.memory(self.cp, loaded=False, profile_key=("128k", "fast"), audio=False)
        self.assertEqual(room["required"], 64000 + 1000 + 5000 + 4096)
        self.cp.MEM_FLOOR_GIB = 5
        self.assertEqual(plan.memory(self.cp, loaded=False, audio=False)["required"], 102000 + 6144)
        self.assertFalse(plan.memory(self.cp, loaded=False, audio=False)["fits"])

    def test_warm_audio_budget_keeps_the_cockpit_floor_and_start_margin(self):
        self.cp.ROOM_MEMINFO.write_text("MemTotal: 131072000 kB\nMemAvailable: 14680064 kB")
        room = plan.memory(self.cp, loaded=True)
        self.assertEqual(room["required"], (11 + 4) * 1024)
        self.assertFalse(room["fits"])

    def test_memory_real_gpu(self):
        self.cp.STATE["gpu"] = {"ts": time.time(), "data": {"procs": ["p"]}}
        ram = plan.memory(self.cp, loaded=False, replacing=OLD)
        self.cp.lane_holds_mib.assert_called_once_with(OLD, ["p"], "ready")
        self.assertEqual((ram["reclaim"], ram["fits"]), (50000, True))
        self.cp._NANO_OPTIONS["256k"]["memory"]["compact"] = 1.0
        self.assertFalse(plan.memory(self.cp, loaded=False, replacing=OLD)["fits"])
        self.cp.lane_holds_mib.return_value = (None,)
        self.assertEqual(
            plan.memory(self.cp, loaded=False, replacing=OLD)["reclaim"], 0
        )
        self.cp.STATE["gpu"]["ts"] -= 60
        self.cp.lane_holds_mib.reset_mock()
        self.assertEqual(
            plan.memory(self.cp, loaded=False, replacing=OLD)["reclaim"], 0
        )
        self.cp.lane_holds_mib.assert_not_called()

    def test_build_must_fit_before_a_lane_can_be_unloaded(self):
        self.cp.ROOM_MEMINFO.write_text(
            "MemTotal: 131072000 kB\nMemAvailable: 6291456 kB"
        )
        self.cp.STATE["gpu"] = {"ts": time.time(), "data": {"procs": ["p"]}}
        self.cp.lane_holds_mib.return_value = (109000,)
        plan.require_room(plan.memory(self.cp, loaded=False, replacing=OLD))
        ram = plan.memory(self.cp, loaded=False, replacing=OLD, building=True)
        self.assertEqual(ram["beforeSwitch"], 8192)
        self.assertFalse(ram["fits"])
        self.refused("build_memory", plan.require_room, ram)
        self.cp.MEM_FLOOR_GIB = 6
        self.assertEqual(plan.build_reserve(self.cp), 11264)

    def test_memory_unknown(self):
        for text in ("MemTotal: 1024 kB\nMemAvailable: 4096 kB", "MemTotal: 4096 kB"):
            self.cp.ROOM_MEMINFO.write_text(text)
            self.refused("memory_unknown", plan.memory, self.cp, loaded=True)
        self.cp.ROOM_MEMINFO.write_text(
            "MemTotal: 2048000 kB\nMemAvailable: 1024000 kB"
        )
        for table in (None, {"units": {NANO: {"kind": "fixed"}}}):
            self.cp.room_table.return_value = table
            self.refused("memory_unknown", plan.memory, self.cp, loaded=False)

    def test_missing_gpu_data_is_not_a_known_shortfall(self):
        room = plan.memory(self.cp, loaded=False, replacing=OLD)
        self.assertIsNone(room["fits"])
        self.refused("room_unknown", plan.require_room, room)
        self.refused("memory", plan.require_room, plan.memory(self.cp, loaded=False))

    def test_bad_preflight_tables(self):
        for field in ("extra_mib", "images_mib", "kind"):
            table = self.cp.room_table.return_value["units"][NANO]
            value = table.pop(field)
            self.refused("memory_unknown", plan.memory, self.cp, loaded=False)
            table[field] = value
        for invalid in (0, -1, None, 1.05, True):
            self.cp._NANO_OPTIONS["256k"]["memory"]["compact"] = invalid
            self.refused("memory_unknown", plan.memory, self.cp, loaded=False)

    def test_preserve_owner_memory_floor(self):
        self.cp.MEM_FLOOR_GIB = 7.5
        self.assertEqual(
            plan.memory(self.cp, loaded=True)["required"], plan.AUDIO_MIB + 4608
        )

    def test_combined_space_is_checked_before_downloading(self):
        self.cp.nano_recipe_image_id.return_value = None
        lp = self.cp.load_plan.return_value
        lp.update(free=plan.BUILD_BYTES + 10_500_000_000, mount=str(self.tmp))
        home = self.tmp / "new" / "live"
        self.assertTrue(plan.disk(self.cp)["fits"])
        self.assertFalse(plan.disk(self.cp, home=home, reserve=1)["fits"])
        lp["shared_disk"] = False
        self.cp.rg = types.SimpleNamespace(mount_of=lambda root: str(self.tmp))
        self.cp.run.return_value = "/var/lib/docker"
        lp["docker_free"] = plan.BUILD_BYTES
        with mock.patch.object(plan, "same_volume", side_effect=[False, True]):
            self.assertFalse(plan.disk(self.cp, home=home, reserve=1)["fits"])
        with mock.patch.object(plan, "same_volume", return_value=False):
            self.assertTrue(plan.disk(self.cp, home=home, reserve=1)["fits"])
        lp.pop("shared_disk")
        self.assertIsNone(plan.disk(self.cp)["fits"])

    def test_disk_quote(self):
        lp = self.cp.load_plan.return_value
        d = plan.disk(self.cp)
        self.assertEqual(
            [d[k] for k in ("newUnit", "weights", "build", "install", "fits")],
            [False, 10**10, 0, False, True],
        )
        self.cp.lane_startable.return_value = False
        self.assertTrue(plan.disk(self.cp)["install"])
        lp["free"] = 10**10 + 5 * 10**8 - 1
        self.assertFalse(plan.disk(self.cp)["fits"])
        lp.update(need_bytes=10**11, free=10**11 + 10**9)
        self.assertTrue(plan.disk(self.cp)["fits"])
        self.cp.nano_recipe_image_id.return_value = None
        d = plan.disk(self.cp)
        self.assertEqual(
            (d["build"], d["install"], d["fits"]), (plan.BUILD_BYTES, True, False)
        )
        lp["shared_disk"] = False
        self.assertTrue(plan.disk(self.cp)["fits"])
        lp["docker_free"] = plan.BUILD_BYTES - 1
        self.assertFalse(plan.disk(self.cp)["fits"])
        for key in ("docker_free", "need_bytes"):
            lp[key] = None
            self.assertIsNone(plan.disk(self.cp)["fits"])

    def test_install_unless_strictly_startable(self):
        self.cp.lane_startable.return_value = "missing_weights"
        self.assertTrue(plan.disk(self.cp)["install"])

    def test_first_install_disk(self):
        self.cp.MISTRAL_5_NANO_UNIT_PATH.unlink()
        root = self.tmp / "cache/hub/models--org--nano"

        def stage(args, **kw):
            self.assertEqual(
                args[2:3] + args[4:], ["--stage", "--profile", *plan.PROFILE]
            )
            Path(args[3]).write_text("CacheDir=x\n")

        self.cp._real_unit_lines = str.splitlines
        self.cp.nano_load_space = mock.Mock(
            side_effect=lambda r, *_: r.update(state="absent", need_bytes=1)
        )
        self.cp.rg = types.SimpleNamespace(
            cache_dirs=mock.Mock(return_value=[str(self.tmp / "cache")]),
            PIN_MODELS={"MISTRAL_5_NANO_REV": "org/nano"},
            mount_of=mock.Mock(return_value=str(self.tmp)),
        )
        with mock.patch.object(subprocess, "run", side_effect=stage):
            d = plan.disk(self.cp)
            self.cp.rg.cache_dirs.return_value = []
            self.refused("install_unit", plan.disk, self.cp)
        self.cp.load_plan.assert_not_called()
        self.cp.rg.mount_of.assert_called_once_with(root)
        self.assertEqual(self.cp.nano_load_space.call_args.args[1:], (root, REV))
        self.assertTrue(d["newUnit"] and d["install"])

    def test_make_opencode_off_and_consent(self):
        public = self.make()
        self.assertEqual(
            [public[k] for k in ("loaded", "off", "warnings", "traffic")],
            [False, False, [], {"requests": 0, "proxy": 0}],
        )
        self.assertFalse(public["memory"]["fits"])
        (self.tmp / "opencode.off").touch()
        off = self.make()
        self.assertTrue(off["off"])
        self.assertNotEqual(off["consent"], public["consent"])
        self.cp.ROOM_MEMINFO.write_text(
            "MemTotal: 131072000 kB\nMemAvailable: 1024000 kB"
        )
        self.cp.load_plan.return_value["free"] = 1
        self.assertEqual(self.make()["consent"], off["consent"])
        self.assertNotEqual(self.make(gpu="cpu")["consent"], off["consent"])
        self.assertNotEqual(self.make(required=1)["consent"], off["consent"])
        self.cp.load_plan.return_value["need_bytes"] += 1
        self.assertNotEqual(self.make()["consent"], off["consent"])
        self.cp.collect_box.return_value = {}
        self.assertEqual(self.make()["warnings"], ["memory-guard", "anti-freeze"])

    def test_custom_profile_detected_before_installing_speech_or_nano(self):
        self.cp.unit_target.return_value = P128
        with (
            mock.patch.object(plan, "render_unit", return_value=b"unmodified unit"),
            mock.patch.object(plan, "installation") as audio,
        ):
            self.refused("custom_profile", plan.make, self.cp, self.tmp)
        audio.assert_not_called()
        self.cp.load_plan.assert_not_called()

    def test_setup_errors_have_specific_recovery_instructions(self):
        for exc in (
            subprocess.CalledProcessError(1, "private"),
            subprocess.TimeoutExpired("private", 12),
            FileNotFoundError(),
        ):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(subprocess, "run", side_effect=exc):
                    self.refused(
                        "install_unit", plan.render_unit, self.cp, plan.PROFILE
                    )
                with (
                    mock.patch.object(plan, "command", return_value=["check"]),
                    mock.patch.object(subprocess, "check_output", side_effect=exc),
                ):
                    self.refused("install_failed", plan.installation, self.cp, self.tmp)

    def test_make_loaded_engine(self):
        self.cp.view.current = NANO
        public = self.make()
        self.assertTrue(public["loaded"])
        self.assertEqual(public["memory"]["required"], plan.AUDIO_MIB)
        self.cp.run.assert_called_once()
        self.cp.unit_invocation.return_value = "run-2"
        self.refused("state_changed", self.make)
        self.cp.load_plan.return_value["state"] = "partial"
        self.cp.run.reset_mock()
        self.refused("nano_repair", self.make)
        self.cp.run.assert_not_called()
        self.cp.unit_target.return_value = P128
        self.cp.STATE["gpu"] = {"ts": time.time(), "data": {"procs": []}}
        with mock.patch.object(plan, "render_unit", return_value=b""):
            self.assertFalse(self.make()["loaded"])
        self.cp.lane_holds_mib.assert_called_once_with(NANO, [], "ready")


if __name__ == "__main__":
    unittest.main()

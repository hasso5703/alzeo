"""Stdlib CPU tests: the Live Nano switch versus the startup client hook, under a temporary HOME."""

import functools
import importlib
import json
import os
import runpy
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = next(
    p
    for p in Path(__file__).resolve().parents
    if (p / "clients/oc-on-start.py").is_file()
)
HOOK = ROOT / "clients/oc-on-start.py"
NANO, OLD = "qwen38-mistral-5-nano.service", "qwen38-sglang.service"
_lanes, _gate = types.ModuleType("spark_lanes"), types.ModuleType("spark_gate")
_lanes.__dict__.update(
    Refused=type("LanesRefused", (ValueError,), {}),
    _recent=lambda *a: False,
    _get=lambda *a: None,
    _View=lambda cp, now: cp.view,
    counts=lambda *a: {},
    text_units=lambda cp: set(),
    preflight=lambda *a, **k: None,
    resolve=lambda cp, unit, action: {
        "name": "unit",
        "params": {"unit": unit, "verb": action[5:]},
    },
)
_gate.Gate = lambda cp: cp.gate
with (
    mock.patch.object(sys, "path", [str(ROOT / "dashboard"), *sys.path]),
    mock.patch.dict(sys.modules, {"spark_lanes": _lanes, "spark_gate": _gate}),
):
    for _name in ("live_plan", "live_lanes"):
        sys.modules.pop(_name, None)
    live = importlib.import_module("live_lanes")


class HookTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        guards = [
            mock.patch.object(subprocess, n, side_effect=AssertionError("real process"))
            for n in ("run", "Popen", "call", "check_call", "check_output")
        ]
        guards += [
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch.dict(os.environ, {"HOME": str(self.home)}, clear=True),
        ]
        for patcher in guards:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.g, self.calls, self.merged = (
            runpy.run_path(str(HOOK))["synchronize"].__globals__,
            [],
            [],
        )
        self.web_active, self.merge_result, self.available = True, None, True
        self.cfg, self.oc = self.g["CFG"], self.home / ".config/opencode"
        self.assertEqual(self.cfg, self.home / ".config/qwen38")  # never the real HOME
        self.cfg.mkdir(parents=True)
        self.oc.mkdir(parents=True)
        self.mark, self.box, self.web = self.g["MARK"], self.g["BOX"], self.g["WEB"]
        ocm = types.SimpleNamespace(  # the slice of oc-point-default.py the hook uses
            OURS=("qwen38", "27b", "flashnext", "mistral-5-nano", "lfm3"),
            _dig=lambda doc, *keys: functools.reduce(
                lambda d, k: d.get(k) if isinstance(d, dict) else None, keys, doc
            ),
            read=lambda p: Path(p).read_text(),
            load=json.loads,
            manages_selection=lambda p, cfg: "qwen38" in cfg.get("provider", {}),
            nano_available=lambda p, cfg: self.available,
            merge_compaction=lambda p, keep, expected: self.merge(
                "v1", p, keep, expected
            ),
            merge_compaction_v2=lambda p, keep, expected: self.merge(
                "v2", p, keep, expected
            ),
        )
        mods = {
            "oc-point-default.py": {"ocm": ocm, "point": self.point},
            "oc-fit-limits.py": {
                "v2_shape": lambda c, i: True,
                "safe_prompt": lambda c, i, o: c - o,
            },
        }
        self.g["runpy"] = types.SimpleNamespace(run_path=lambda p: mods[Path(p).name])
        self.g["subprocess"] = types.SimpleNamespace(
            run=self.fake_run, DEVNULL=subprocess.DEVNULL
        )
        self.sync = self.g["synchronize"]

    def merge(self, tag, path, keep, expected):
        self.merged.append((tag, Path(path).name, keep, expected))
        return self.merge_result  # truthy means failure, as oc-on-start.py reads it

    def point(self, path, lane, *_):
        doc = json.loads(Path(path).read_text())
        doc["model"] = "qwen38/" + lane
        doc["provider"]["qwen38"]["models"] = {
            lane: {"limit": {"context": 131072, "output": 8192}}
        }
        Path(path).write_text(json.dumps(doc))

    def fake_run(self, args, **kw):
        self.calls.append(" ".join(map(str, args)))
        code = (
            3
            if self.calls[-1].startswith("systemctl is-active") and not self.web_active
            else 0
        )
        return subprocess.CompletedProcess(
            args, code, "4096\n" if "oc-limits" in self.calls[-1] else ""
        )

    def marker(self, boot, repo=ROOT):
        self.mark.write_text(f"{repo}\n{boot}\n")

    def config(
        self, path=None, model="mistral-5-nano/mistral-5-nano", provider="qwen38"
    ):
        (path := path or self.box).write_text(
            json.dumps({"model": model, "provider": {provider: {}}})
        )
        return path.read_bytes()

    def model(self, path=None):
        return json.loads((path or self.box).read_text())["model"]

    def test_regular_start_points_every_client_back_and_consumes_the_marker(self):
        self.marker(0)
        (self.cfg / "opencode.major").write_text("2\n")
        (self.cfg / "pi").mkdir()
        self.config(user := self.oc / "opencode.jsonc")
        self.config()
        self.sync(OLD)
        self.assertEqual({self.model(), self.model(user)}, {"qwen38/27b"})
        self.assertEqual(
            self.merged,
            [
                ("v2", n, 4096, "qwen38/27b")
                for n in ("opencode.json", "opencode.jsonc")
            ],
        )
        self.assertIn(f"{ROOT}/clients/oc-limits.sh --preserve 122880", self.calls)
        self.assertTrue(any("pi-gen.py --config" in c for c in self.calls))
        self.assertEqual(
            self.calls[-1], "sudo -n systemctl restart opencode-web.service"
        )
        self.assertFalse(self.mark.exists() or self.web.exists())

    def test_client_default_model_is_kept_unless_it_is_the_managed_nano_choice(self):
        cases = {
            "own": {"model": "qwen38/lfm3"},
            "unmanaged": {"provider": "x"},
            "nano unavailable": {},
        }
        for label, kw in cases.items():
            with self.subTest(label):
                self.available = label != "nano unavailable"
                self.marker(0)
                before = self.config(**kw)
                self.sync(OLD)
                self.assertEqual(
                    (
                        self.box.read_bytes(),
                        self.calls,
                        self.merged,
                        self.mark.exists(),
                    ),
                    (before, [], [], False),
                )

    def test_without_opencode_or_without_any_client_file(self):
        self.marker(1)
        (self.cfg / "opencode.off").touch()
        before = self.config()
        for unit in (NANO, OLD):
            self.sync(unit)
        self.assertEqual(
            (self.box.read_bytes(), self.calls, self.mark.exists()), (before, [], True)
        )
        (self.cfg / "opencode.off").unlink()
        self.box.unlink()
        self.marker(0)
        self.sync(OLD)
        self.assertEqual((self.calls, self.mark.exists()), ([], False))

    def test_startup_selection_markers_and_side_units(self):
        for text in ("/elsewhere\n0\n", f"{ROOT}\n2\n", "pending choice\n"):
            self.mark.write_text(text)
            self.assertRaises(ValueError, self.sync, OLD)
        self.marker(0)
        before = self.config()
        for unit in (
            NANO,
            "qwen38-qwen38.service",
            "qwen38-flashnext.service",
            "qwen38-image.service",
        ):
            self.sync(unit)
        self.assertEqual(
            (self.box.read_bytes(), self.calls, self.mark.exists()), (before, [], True)
        )
        self.marker(1)
        self.web_active = False
        self.sync(
            OLD
        )  # Nano is the boot lane: another engine borrows the clients, the marker stays
        self.assertEqual(
            (self.model(), self.mark.exists(), self.web.exists()),
            ("qwen38/27b", True, False),
        )
        self.assertFalse(any(c.startswith("sudo") for c in self.calls))

    def test_live_restart_of_the_old_lane_keeps_a_queued_selection(self):
        self.marker(0)
        before = self.config()
        cp = types.SimpleNamespace(CONFIG_DIR=self.cfg)
        with live.private_start(cp, OLD):
            self.sync(OLD)
            self.assertEqual(
                (self.box.read_bytes(), self.mark.exists()), (before, True)
            )
        with live.private_start(cp, NANO):  # one lock per unit
            self.sync(OLD)
        self.assertEqual((self.model(), self.mark.exists()), ("qwen38/27b", False))
        for unit in ("", "../" + OLD, "x/" + OLD):
            self.assertFalse(self.g["live_start"](unit))

    def test_switch_start_hides_only_its_own_nano_launch_from_the_hook(self):
        seen, jobs, ticks, held = [], {}, iter(range(0, 10**7, 5)), self.g["live_start"]

        def start_action(name, params, origin):
            seen.append((name, params["verb"], origin, held(NANO), held(OLD)))
            jobs["j"] = types.SimpleNamespace(status="done")
            return 202, {"job": "j"}

        view = types.SimpleNamespace(
            current=None, states={}, activation=lambda u: (u, "1", "f" * 32)
        )
        cp = types.SimpleNamespace(
            MISTRAL_5_NANO_UNIT=NANO,
            CONFIG_DIR=self.cfg,
            DRY_RUN=False,
            view=view,
            JOBS=jobs,
            JOBS_MUTEX=threading.Lock(),
            install_running=lambda: False,
            start_action=start_action,
        )
        sw = live.Switch(
            cp,
            lambda *a, **k: None,
            lambda record: None,
            lambda: False,
            clock=lambda: next(ticks),
            sleep=lambda s: None,
        )
        self.assertEqual(sw.start(NANO, mock.Mock()), (NANO, "1", "f" * 32))
        self.assertEqual(seen, [("unit", "start", "live", True, False)])
        self.assertFalse(held(NANO))

    def test_a_failed_compaction_is_retried_on_the_next_start(self):
        self.marker(0)
        self.config()
        self.merge_result = 1
        self.assertRaises(RuntimeError, self.sync, OLD)
        self.assertTrue(self.mark.exists() and self.web.exists())
        self.merge_result, self.merged = None, []
        self.sync(OLD)
        self.assertEqual(len(self.merged), 1)

    def test_partial_compaction_never_overrides_an_edited_file(self):
        self.marker(0)
        self.config()
        self.merge_result = 1
        self.assertRaises(RuntimeError, self.sync, OLD)
        edited = self.box.read_text() + "\n"
        self.box.write_text(edited)
        self.merge_result, self.merged = None, []
        self.sync(OLD)
        self.assertEqual(self.box.read_text(), edited)
        self.assertFalse(self.merged)
        self.assertFalse(list(self.cfg.glob(".nano-retention-*")))

    def test_repair_does_not_transfer_to_another_lane(self):
        self.marker(0)
        self.config()
        self.merge_result = 1
        self.assertRaises(RuntimeError, self.sync, OLD)
        current = self.box.read_bytes()
        self.merge_result, self.merged = None, []
        self.sync("qwen38-flash.service")
        self.assertEqual(self.box.read_bytes(), current)
        self.assertFalse(self.merged)


if __name__ == "__main__":
    unittest.main()

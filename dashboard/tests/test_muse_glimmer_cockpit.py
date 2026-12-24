#!/usr/bin/env python3
"""The cockpit and the Muse Glimmer 1.5 30B lane: its Start asks for its DFlash assistant in the unit's mounted HF cache, and
System One is said unavailable on it."""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
REPO = HERE.parents[2]
UNIT = "qwen38-muse-glimmer.service"
INSTALLER = REPO / "lanes/install-muse-glimmer.sh"
PINS = {key: value.strip('"') for key, value in
        (line.split("=", 1) for line in INSTALLER.read_text().splitlines()
         if line.startswith("MUSE_") and "=" in line)}
ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


class MuseGlimmerStartable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = Path(tempfile.mkdtemp(prefix="cockpit-muse-glimmer-"))
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.box), COCKPIT_REPO_DIR=str(REPO),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0",
                          COCKPIT_ENGINE="http://127.0.0.1:1", COCKPIT_PROXY="http://127.0.0.1:1")
        (cls.box / "api-key").write_text("test-key\n")
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_muse_glimmer_under_test", DASH / "cockpit.py")
        cls.ck = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ck)
        cls.hf = cls.box / "host-hf-cache"
        cls.unit_path = cls.box / UNIT
        home = cls.box / "home"
        (home / ".config" / "qwen38").mkdir(parents=True)
        result = subprocess.run(
            ["bash", str(INSTALLER), "--stage", str(cls.unit_path)], capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin", "HOME": str(home), "HF_CACHE": str(cls.hf),
                 "LANES_UNIT_DIR": str(cls.box / "units"), "QWEN38_MEMORY_CLASS": "128"},
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        cls.ck.MUSE_GLIMMER_UNIT_PATH = cls.unit_path
        cls.ck.UNIT_PATHS[UNIT] = cls.unit_path

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.box, ignore_errors=True)

    def setUp(self):
        self.ck.UNIT_TARGET_CACHE.clear()
        self.ck.lane_prepared = lambda lane: lane == "muse-glimmer"
        self.cache = self.hf / "hub"
        shutil.rmtree(self.cache, ignore_errors=True)

    def snapshot(self, repo, revision, complete=True):
        snap = self.cache / ("models--" + repo.replace("/", "--")) / "snapshots" / revision
        snap.mkdir(parents=True)
        (snap / "config.json").write_text("{}")
        (snap / "model.safetensors.index.json").write_text(
            json.dumps({"weight_map": {"weight": "model.safetensors"}}))
        if complete:
            (snap / "model.safetensors").write_bytes(b"weights")
        return snap

    def test_start_requires_the_complete_dflash_assistant_in_the_units_host_cache(self):
        self.snapshot(PINS["MUSE_REPO"], PINS["MUSE_REV"])
        draft = self.snapshot(PINS["MUSE_DRAFT_REPO"], PINS["MUSE_DRAFT_REV"])

        self.assertTrue(self.ck.lane_startable("muse-glimmer"))
        (draft / "model.safetensors").unlink()
        self.assertFalse(self.ck.lane_startable("muse-glimmer"))
        (draft / "model.safetensors").write_bytes(b"weights")
        self.assertTrue(self.ck.lane_startable("muse-glimmer"))

    def test_start_fails_closed_when_the_unit_has_no_dflash_draft_path(self):
        self.snapshot(PINS["MUSE_REPO"], PINS["MUSE_REV"])
        self.snapshot(PINS["MUSE_DRAFT_REPO"], PINS["MUSE_DRAFT_REV"])
        text = self.unit_path.read_text()
        draft_arg = (f"--speculative-draft-model-path /root/.cache/huggingface/hub/"
                     f"models--{PINS['MUSE_DRAFT_REPO'].replace('/', '--')}/snapshots/{PINS['MUSE_DRAFT_REV']}")
        self.assertIn(draft_arg, text)
        self.addCleanup(self.unit_path.write_text, text)
        text = text.replace(draft_arg, "")
        self.assertNotIn("--speculative-draft-model-path", text)
        self.unit_path.write_text(text)

        self.assertFalse(self.ck.lane_startable("muse-glimmer"))

    def test_its_two_checkpoints_are_one_lanes_and_each_is_read_from_the_unit(self):
        """Blackfrost AI's DERISKED build: a switch target of this lane, told from Meta Models' by the unit's --model-path."""
        self.addCleanup(self.unit_path.write_text, self.unit_path.read_text())
        for target, var in (("muse-glimmer", "MUSE"), ("muse-glimmer-derisked", "MUSE_DERISKED")):
            with self.subTest(target=target):
                self.assertIn(target, self.ck.ACTIONS["switch"]["params"]["target"])
                self.assertEqual((self.ck.target_lane(target), self.ck.target_unit(target)), ("muse-glimmer", self.unit_path))
                self.unit_path.write_text(re.sub(r"--model-path \S+ --revision [0-9a-f]{40}",
                                                 f"--model-path {PINS[var + '_REPO']} --revision {PINS[var + '_REV']}",
                                                 self.unit_path.read_text()))
                self.ck.UNIT_TARGET_CACHE.clear()
                self.assertEqual(self.ck.unit_target(UNIT), {"model": PINS[var + "_REPO"], "target": target})

    def test_system_one_is_said_unavailable_without_asking_the_proxy(self):
        """The proxy refuses it on this lane (v6.77), and answers the cockpit's probe at its schema before it reads the lane:
        the Decide view would have offered it."""
        asked = []
        saved = self.ck.urllib.request.urlopen, dict(self.ck.LIFE.get("states", {}))
        self.ck.urllib.request.urlopen = lambda *a, **kw: asked.append(a)
        self.ck.LIFE["states"] = {UNIT: "ready"}
        self.ck.SYSTEMONE_CACHE.update(data=None, ts=0, key=None)
        try:
            out = self.ck.systemone_available(max_age=0)
        finally:
            self.ck.urllib.request.urlopen, self.ck.LIFE["states"] = saved
            self.ck.SYSTEMONE_CACHE.update(data=None, ts=0, key=None)
        self.assertEqual((out["available"], asked), (False, []))
        self.assertIn("the Muse Glimmer 1.5 30B lane is serving", out["reason"])
        self.assertIn("it reasons before every answer, at any effort", out["reason"])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The cockpit follows the Mistral 5 Nano lane as a vLLM lane read from the table of the b12x family's (TABLE_LANES):
the same routes, /metrics and engine panel, its own name, its own refusals, its drafter its checkpoint's own MTP head,
and its boot read from vLLM's own lines with the family's markers (the drafter named as the family's are). Its engine is
built on this box, so its unit names a tag and no digest, and it mounts no key's middleware. The module is imported with
its environment pointed at a throwaway box.
"""
import importlib.util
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
U = "qwen38-mistral-5-nano.service"
INSTALLER = (REPO / "lanes/install-mistral-5-nano.sh").read_text()
PIN = {k: re.search(rf'^{k}="([^"]+)"', INSTALLER, re.M).group(1)
       for k in ("MISTRAL_5_NANO_IMAGE", "MISTRAL_5_NANO_REPO", "MISTRAL_5_NANO_REV", "MISTRAL_5_NANO_ENGINE",
                 "MISTRAL_5_NANO_FORK_COMMIT", "MISTRAL_5_NANO_PATCH_SHA256")}
# the tag the installer builds and the unit names, from the pins the installer holds
ENGINE_IMAGE = f"{PIN['MISTRAL_5_NANO_ENGINE']}:{PIN['MISTRAL_5_NANO_FORK_COMMIT'][:12]}-{PIN['MISTRAL_5_NANO_PATCH_SHA256'][:12]}"
# the lines of a boot of this lane that the stages read, as a fixture: vLLM writes them all, and the order is a boot
# with an MTP head's (the checkpoint's shards, their "Loading weights took", the head's shard, its own "Loading weights
# took", then the memory line, the cache's line, the graphs, the warmup's line, the API's). Of its figures two are this
# box's own, from its first run at the lane's shape (docs/mistral-5-nano-lane.md, "What this box recorded of its own
# boot", 2026-12-20): the KV cache line (8,335,245 tokens and "Maximum concurrency for 524,288 tokens per request:
# 15.90x", kv_cache_utils.py:1200) and the weights' 54.63 GiB. The timestamps, the seconds and the counts of shards and
# graphs are the fixture's, and no assertion reads them: what is asserted is which stage each line puts the boot in
BOOT = [
    "(EngineCore pid=301) INFO 12-20 09:00:02 [core.py:153] Initializing a V1 LLM engine (vLLM, Mistral's own fork) with config: ...",
    "Loading safetensors checkpoint shards:   0% Completed | 0/4 [00:00<?, ?it/s]",
    "Loading safetensors checkpoint shards: 100% Completed | 4/4 [00:49<00:00,  1.24s/it]",
    "(EngineCore pid=301) INFO 12-20 09:00:52 [default_loader.py:539] Loading weights took 49.66 seconds",
    "Loading safetensors checkpoint shards:   0% Completed | 0/1 [00:00<?, ?it/s]",
    "Loading safetensors checkpoint shards: 100% Completed | 1/1 [00:01<00:00,  1.02s/it]",
    "(EngineCore pid=301) INFO 12-20 09:00:54 [default_loader.py:539] Loading weights took 1.02 seconds",
    "(EngineCore pid=301) INFO 12-20 09:00:55 [gpu_model_runner.py:3275] Model loading took 54.63 GiB memory and 52.8 s",
    "(EngineCore pid=301) INFO 12-20 09:03:20 [kv_cache_utils.py:1200] GPU KV cache size: 8,335,245 tokens, Maximum concurrency for 524,288 tokens per request: 15.90x",
    "Capturing CUDA graphs (PIECEWISE):   0%|          | 0/51 [00:00<?, ?it/s]",
    "(EngineCore pid=301) INFO 12-20 09:03:31 [core.py:436] init engine (profile, create kv cache, warmup model) took 106.22 s (compilation: 12.4 s)",
    "INFO:     Application startup complete.",
]
ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = Path(tempfile.mkdtemp(prefix="cockpit-mistral-5-nano-"))
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.box), COCKPIT_REPO_DIR=str(REPO),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0",
                          COCKPIT_ENGINE="http://127.0.0.1:1", COCKPIT_PROXY="http://127.0.0.1:1")
        (cls.box / "api-key").write_text("test-key\n")
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_mistral_5_nano_under_test", DASH / "cockpit.py")
        cls.ck = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ck)
        # its unit as its installer renders it (--stage)
        cls.hf = cls.box / "hf"
        cls.unit = cls.box / U
        home = cls.box / "home"
        (home / ".config" / "qwen38").mkdir(parents=True)
        r = subprocess.run(["bash", str(REPO / "lanes/install-mistral-5-nano.sh"), "--stage", str(cls.unit)],
                           capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(home), "HF_CACHE": str(cls.hf),
                                "LANES_UNIT_DIR": str(cls.box / "units"), "QWEN38_MEMORY_CLASS": "128"}, timeout=120)
        assert r.returncode == 0, r.stdout + r.stderr
        cls.ck.MISTRAL_5_NANO_UNIT_PATH = cls.unit
        cls.real_run = cls.ck.run

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.box, ignore_errors=True)

    def setUp(self):
        self.ck.run = self.real_run
        self.ck.UNIT_TARGET_CACHE.clear()

    def lane_serving(self, state="ready"):
        with self.ck.LIFE_LOCK:
            saved = dict(self.ck.LIFE.get("states") or {})
            self.ck.LIFE["states"] = {U: state}
        self.addCleanup(lambda: self.ck.LIFE.__setitem__("states", saved))


class ItsPlace(Base):
    def test_a_vllm_lane_of_the_table_that_drafts_with_its_checkpoints_own_head(self):
        lc = self.ck.lc
        self.assertIn(U, lc.ENGINE_UNITS)
        self.assertNotIn(U, lc.TEXT_UNITS, "the canary, the pool guard and the autoheal are SGLang's")
        self.assertEqual(lc.LANE_PROVIDER[U], "mistral-5-nano")
        self.assertEqual(self.ck.TABLE_LANES[U], ("qwen38-mistral-5-nano", "mistral-5-nano", "mistral-5-nano", "int4"))
        self.assertNotIn(U, self.ck.NEMOTRON_LANES, "no b12x")
        self.assertNotIn(U, self.ck.B12X_SPEC, "the family's list holds the family's drafters alone")
        self.assertEqual(self.ck.TABLE_SPEC[U], "MTP", "its checkpoint carries the head")
        self.assertIn(U, self.ck.VLLM_UNITS, "its start reads the vLLM lanes' key middleware")
        self.assertIn(U, self.ck.OTHER_TEXT_UNITS)
        self.assertEqual(self.ck.nemotron_unit_serving([{"id": "mistral-5-nano"}]), U)
        self.assertEqual(self.ck.nemotron_unit_path(U), self.unit)
        self.assertTrue(lc.blocked_reasons("unit", {"unit": U, "verb": "start"}, {"qwen38-sglang.service": "ready"}))

    def test_it_mounts_no_key_of_its_own_so_a_key_file_changed_owes_it_no_restart(self):
        # its engine authenticates through the proxy: the vLLM key middleware is in no lane's container that
        # does not mount it, and an update of that folder owes this lane no restart. Asked of the collector
        # with the middleware newer than every unit, a lane that mounts it is owed one and this lane is not
        self.assertIn(U, self.ck.AUTHLESS_UNITS)
        (self.box / "vllm-auth").mkdir(parents=True, exist_ok=True)
        (self.box / "vllm-auth" / "vllm_engine_auth.py").write_text("# newer than the units\n")
        asked = {}

        class FakeInputs:
            def running(self, path, config, hf, files, extra=None, timeout=None):
                asked[Path(path).name] = extra or []
                return []

        saved = self.ck.UNIT_DIR, self.ck._engine_inputs
        self.ck.UNIT_DIR = self.box / "units"
        self.ck.UNIT_DIR.mkdir(exist_ok=True)
        shutil.copy(self.unit, self.ck.UNIT_DIR / U)
        shutil.copy(self.unit, self.ck.UNIT_DIR / "qwen38-lfm3.service")   # a lane of the table that does mount it
        self.ck._engine_inputs = lambda: FakeInputs()
        try:
            self.assertEqual(self.ck.stale_engines(), {})          # nothing changed that a unit reads
            self.assertEqual(asked[U], [], "its container mounts no vllm-auth to be newer than")
            self.assertEqual(asked["qwen38-lfm3.service"], [str(self.ck.CONFIG_DIR / "vllm-auth/vllm_engine_auth.py")])
        finally:
            self.ck.UNIT_DIR, self.ck._engine_inputs = saved

    def test_it_is_a_switch_target_a_unit_the_page_may_drive_and_a_lane_it_prepares(self):
        self.assertIn("mistral-5-nano", self.ck.ACTIONS["switch"]["params"]["target"])
        self.assertIn(U, self.ck.SERVING_UNITS)
        self.assertIn(U, self.ck.JOURNAL_UNITS)
        self.assertIn("qwen38-mistral-5-nano", self.ck.CONTAINERS)
        self.assertEqual(self.ck.target_lane("mistral-5-nano"), "mistral-5-nano")
        self.assertEqual(self.ck.target_unit("mistral-5-nano"), self.ck.MISTRAL_5_NANO_UNIT_PATH)
        self.assertEqual(self.ck.ACTIONS["prepare"]["argv"]({"target": "mistral-5-nano"})[-1], "mistral-5-nano")
        self.assertEqual(self.ck.TARGET_PIN["mistral-5-nano"], "MISTRAL_5_NANO_REV")
        self.assertEqual(self.ck.rg.PIN_MODELS["MISTRAL_5_NANO_REV"], PIN["MISTRAL_5_NANO_REPO"])
        # its engine is built here: the panel pins the base image the Dockerfile starts from
        self.assertEqual(self.ck.en.ENGINES[U]["pin"], PIN["MISTRAL_5_NANO_IMAGE"])
        self.assertEqual(self.ck.en.ENGINES[U]["unit_image"], ENGINE_IMAGE)

    def test_its_journal_goes_in_the_diagnostics_bundle(self):
        src = (DASH / "cockpit.py").read_text()
        self.assertIn('(tdp / "journal-mistral-5-nano.txt").write_text(run(["journalctl", "-u", MISTRAL_5_NANO_UNIT', src)

    def test_its_target_is_read_from_its_unit(self):
        self.assertEqual(self.ck.unit_target(U), {"model": PIN["MISTRAL_5_NANO_REPO"], "target": "mistral-5-nano"})

    def test_it_is_prepared_once_the_image_its_unit_names_is_here(self):
        # its unit names the tag the installer builds, and no digest: the digest of a published image would never be there
        self.assertIn(ENGINE_IMAGE, self.unit.read_text())
        self.ck.run = lambda argv, **kw: "sha256:abc\n" if argv[:3] == ["docker", "image", "inspect"] and argv[-1] == ENGINE_IMAGE else ""
        self.assertTrue(self.ck.lane_prepared("mistral-5-nano"))
        self.ck.run = lambda argv, **kw: ""
        self.assertFalse(self.ck.lane_prepared("mistral-5-nano"))


    def test_the_page_reads_it_as_a_lane_of_the_table_as_the_server_does(self):
        # the page's own reading of the table (base.js isVllmTable) is the list of lanes the belts that cannot act,
        # the /metrics panel and the canary's skip are about. It is made of calls and comparisons, so the guard that
        # holds a list of lanes whole cannot see it: read here, so a lane the server takes from the table cannot be
        # left out of the page's reading of it
        js = (DASH / "static" / "js" / "base.js").read_text()
        consts = dict(re.findall(r"\b([A-Z][A-Z0-9_]*) = '(qwen38-[a-z0-9-]+\.service)'", js))

        def named(line):
            return {consts[c] for c in re.findall(r"\b([A-Z][A-Z0-9_]*_UNIT)\b", line) if c in consts}

        of = lambda start: next(l for l in js.splitlines() if l.startswith(start))
        table = (named(of("const isVllmTable")) | named(of("const isB12x"))
                 | named(of("const isNemotron")))
        self.assertEqual(table, set(self.ck.TABLE_LANES),
                         "the page's table and cockpit.TABLE_LANES name different lanes")
        self.assertIn(U, named(of("const isVllmTable")))


class ItsBoot(Base):
    def test_each_stage_of_its_boot_is_named_for_what_it_does(self):
        lc = self.ck.lc
        want = [("init", "starting vLLM"), ("loading-weights", "shard 0 of 4 (0 %)"),
                ("loading-weights", "shard 4 of 4 (100 %)"), ("loading-weights", "preparing the weights, then the drafter"),
                ("loading-weights", "the drafter, shard 0 of 1 (0 %)"), ("loading-weights", "the drafter, shard 1 of 1 (100 %)"),
                ("loading-weights", "preparing the weights, then the drafter"),
                ("allocating-kv", "compiling the model and measuring its memory"),
                ("capturing-graphs", "capturing the CUDA graphs"), ("capturing-graphs", "capturing the CUDA graphs"),
                ("warming-up", "starting the API"), ("warming-up", "ready")]
        for n, (stage, detail) in enumerate(want, 1):
            with self.subTest(line=n):
                b = lc.parse_nemotron_boot_log(BOOT[:n])
                self.assertEqual((b["stage"], b["detail"]), (stage, detail))
        self.assertTrue(lc.parse_nemotron_boot_log(BOOT)["fired_up"])
        # the family's markers, not LFM3's: it has a drafter, and the head's load is named as one
        self.assertIn("drafter", " ".join(d for _, _, d in lc.NEMOTRON_MARKERS))

    def test_its_state_reads_its_own_container_with_the_families_markers(self):
        seen = []
        self.ck.run = lambda argv, **kw: "abc\n" if argv[:2] == ["docker", "ps"] and "name=^qwen38-mistral-5-nano$" in argv else ""
        saved = self.ck._nemotron_log, self.ck.kolibri_healthy
        self.ck._nemotron_log = lambda container="": (seen.append(container), BOOT[:8])[1]
        self.ck.kolibri_healthy = lambda: False
        try:
            st, boot, running = self.ck.nemotron_engine_state(U, active="active", sub="running", prev_state="starting",
                                                              enter_key="7")
        finally:
            self.ck._nemotron_log, self.ck.kolibri_healthy = saved
        self.assertTrue(running)
        self.assertEqual(seen, ["qwen38-mistral-5-nano"])
        self.assertEqual((boot["stage"], boot["detail"]), ("allocating-kv", "compiling the model and measuring its memory"))


class WhatItCannotDo(Base):
    def test_its_refusals_are_its_own_and_say_its_name(self):
        self.lane_serving()
        self.assertTrue(self.ck.nemotron_serving())
        self.assertEqual(self.ck.b12x_lane_name(), "the Mistral 5 Nano lane")
        self.assertIsNone(self.ck.b12x_cannot("abort_all"), "the proxy stops its generations")
        for action in ("flush_cache", "fit_opencode"):
            with self.subTest(action):
                self.assertEqual(self.ck.b12x_cannot(action), self.ck.MISTRAL_5_NANO_CANNOT[action])
                self.assertTrue(self.ck.MISTRAL_5_NANO_CANNOT[action].startswith("The Mistral 5 Nano lane"))

    def test_the_canary_leaves_it_to_its_own_health(self):
        self.lane_serving()
        out = self.ck.collect_canary()
        self.assertTrue(out["skipped"])
        self.assertEqual(out["why"], "the Mistral 5 Nano lane is checked by vLLM's own /health, not by a generation")

    def test_system_one_is_said_unavailable_without_asking_the_proxy(self):
        self.lane_serving()
        asked = []
        saved = self.ck.urllib.request.urlopen
        self.ck.urllib.request.urlopen = lambda req, timeout=None: asked.append(req.full_url)
        self.ck.SYSTEMONE_CACHE.update(data=None, ts=0.0, key=None)
        try:
            out = self.ck.systemone_available(max_age=0)
        finally:
            self.ck.urllib.request.urlopen = saved
        self.assertFalse(out["available"])
        self.assertIn("the Mistral 5 Nano lane is serving", out["reason"])
        self.assertEqual(asked, [])

    def test_with_no_engine_info_its_name_is_its_own(self):
        self.lane_serving()
        with self.ck.STATE_LOCK:
            saved = self.ck.STATE.pop("engine_info", None)
        try:
            self.assertEqual(self.ck.served_model_name(), "mistral-5-nano")
        finally:
            if saved is not None:
                with self.ck.STATE_LOCK:
                    self.ck.STATE["engine_info"] = saved


if __name__ == "__main__":
    unittest.main()

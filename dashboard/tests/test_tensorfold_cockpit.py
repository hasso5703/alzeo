#!/usr/bin/env python3
"""The cockpit follows the two TensorFold lanes on their own facts (v1.65.0): Qwen4 35B-A3B FP8 and Cyber-Frost 35B FP8,
on TensorFold as MiaAI-Lab's recipe builds it.

Its engine answers as TensorFold's source writes its answers (zig/src/server at the recipe's commit: status_routes.zig's
/v1/models, owned_by "tensorfold" and max_model_len; load_metrics.zig and metrics.zig's tensorfold:* page; ollama.zig's
/api/version), its /health open and every other route behind the box's key (auth.zig). Its boot is the log of the lane's
start in the study of 2026-12-07 on the reference box (fixtures/tensorfold-boot.log). The module is imported with its
environment pointed at a throwaway box.
"""
import http.server
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
REPO = HERE.parents[2]
U = "qwen38-qwen4-35b-fp8.service"
CF = "qwen38-cyber-frost-35b.service"
SERVED = "qwen4-35b-a3b-fp8"
MODELS = {"object": "list", "data": [{"id": SERVED, "object": "model", "created": 1, "owned_by": "tensorfold",
                                       "context_length": 524288, "max_model_len": 524288}]}
METRICS = ("# TYPE tensorfold:requests_running gauge\ntensorfold:requests_running 2\n"
           "# TYPE tensorfold:requests_waiting gauge\ntensorfold:requests_waiting 1\n"
           "# TYPE tensorfold:generation_tokens_total counter\ntensorfold:generation_tokens_total 4000\n"
           "# TYPE tensorfold:decode_rounds_total counter\ntensorfold:decode_rounds_total 1000\n"
           "# TYPE tensorfold:spec_decode_num_draft_tokens_total counter\ntensorfold:spec_decode_num_draft_tokens_total 5000\n"
           "# TYPE tensorfold:spec_decode_num_accepted_tokens_total counter\ntensorfold:spec_decode_num_accepted_tokens_total 2500\n"
           "# TYPE tensorfold:lanes gauge\ntensorfold:lanes 16\n"
           '# TYPE tensorfold:kv_pool_capacity_tokens gauge\ntensorfold:kv_pool_capacity_tokens{pool="main"} 3485952\n')
# its start, as TensorFold logged it on the reference box (2026-12-07): the study's own launcher ran MiaAI-Lab's image with
# the recipe's settings, which the lane's unit runs, before the lane had a unit; from its first line to the one that says
# it serves and how it reasons
BOOT = (HERE.parent / "fixtures" / "tensorfold-boot.log").read_text().splitlines()
ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


class Engine(http.server.BaseHTTPRequestHandler):
    """tensorfold-native serve as the cockpit meets it: the key on every route but /health."""
    asked: list = []

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        out = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        path = self.path.split("?")[0]
        Engine.asked.append(path)
        if path == "/health":
            return self._send(200, '{"status":"ok"}')
        if self.headers.get("Authorization") != "Bearer test-key":
            return self._send(401, '{"error":{"message":"invalid API key","type":"authentication_error"}}')
        if path == "/v1/models":
            self._send(200, json.dumps(MODELS))
        elif path == "/metrics":
            self._send(200, METRICS, "text/plain; version=0.0.4")
        elif path == "/api/version":
            self._send(200, '{"version":"1.3.8"}')
        else:
            self._send(404, '{"error":{"message":"not found"}}')


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.box = Path(tempfile.mkdtemp(prefix="cockpit-tensorfold-"))
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Engine)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.box), COCKPIT_REPO_DIR=str(REPO),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0",
                          COCKPIT_ENGINE=f"http://127.0.0.1:{cls.engine.server_port}",
                          COCKPIT_PROXY="http://127.0.0.1:1")
        (cls.box / "api-key").write_text("test-key\n")
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_tensorfold_under_test", DASH / "cockpit.py")
        cls.ck = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.ck)
        # its unit as its installer renders it, and the view its Load made, its links to files of this box
        cls.view = cls.box / "qwen4-35b-fp8-view"
        cls.blobs = cls.box / "blobs"
        cls.blobs.mkdir()
        for part in ("model", "drafter"):
            (cls.view / part).mkdir(parents=True)
            for name in ("config.json", "model.safetensors"):
                blob = cls.blobs / f"{part}-{name}"
                blob.write_text("x")
                (cls.view / part / name).symlink_to(blob)
        cls.check = cls.box / "tensorfold-files.sh"
        cls.check.write_text("#!/bin/bash\nexit 0\n")
        rev = "a" * 40
        cls.unit = cls.box / U
        cls.unit.write_text(
            f"ExecStart=/bin/bash -c 'check={cls.check}; [ -f \"$$check\" ] || exit 78; \\\n"
            f"  bash \"$$check\" {U} qwen4-35b-fp8 {cls.view} || exit $$?; \\\n"
            "  exec /usr/bin/docker run --rm --name qwen38-qwen4-35b-fp8 --gpus all \\\n"
            f"  --mount type=bind,source={cls.view}/model,target=/model/models--Qwen--Qwen4-35B-A3B-FP8/snapshots/{rev},readonly \\\n"
            "  --entrypoint tensorfold-native ghcr.io/hasso5703/tensorfold-miaai@sha256:unpublished \\\n"
            f"  serve /model/models--Qwen--Qwen4-35B-A3B-FP8/snapshots/{rev} \\\n"
            f"    --name {SERVED} \\\n"
            "    --context 524288 --kv-cache fp8 --parallel 16 \\\n"
            "    --drafter /drafter/models--RadixArk--Qwen4-35B-A3B-Dflash2/snapshots/" + "b" * 40 + " \\\n"
            "    --api-key-file /run/alzeo/api-key --host 127.0.0.1 --port 30000'\n")
        cls.ck.QWEN4_35B_FP8_UNIT_PATH = cls.unit
        cls.ck.CYBER_FROST_35B_UNIT_PATH = cls.box / "absent-cyber.service"

    @classmethod
    def tearDownClass(cls):
        cls.engine.shutdown()
        cls.engine.server_close()
        shutil.rmtree(cls.box, ignore_errors=True)

    def serving(self, unit):
        with self.ck.LIFE_LOCK:
            saved = dict(self.ck.LIFE.get("states") or {})
            self.ck.LIFE["states"] = {unit: "ready"}
        self.addCleanup(lambda: self.ck.LIFE.__setitem__("states", saved))


class TheirFacts(Base):
    def test_its_counters_with_the_key_and_its_drafts_acceptance(self):
        f = self.ck.tensorfold_metrics_facts(self.ck.tensorfold_metrics_text(3))
        self.assertEqual((f["running"], f["waiting"], f["gen"], f["lanes"], f["pool"]), (2, 1, 4000.0, 16, 3485952))
        # each decode round keeps its draft's tokens and one of its own: 1 + kept over rounds
        self.assertEqual((f["spec_accepted"], f["spec_drafts"]), (2500.0, 1000.0))
        load = self.ck.tensorfold_load(3)[0]
        self.assertEqual((load["num_reqs"], load["num_waiting_reqs"]), (3, 1))

    def test_its_engine_panel_reads_its_window_pool_lanes_and_version(self):
        info = self.ck.tensorfold_engine_info()
        i = info["info"]
        self.assertEqual((i["served_model_name"], i["context_length"], i["max_total_num_tokens"], i["max_running_requests"]),
                         (SERVED, 524288, 3485952, 16))
        self.assertEqual((i["kv_cache_dtype"], i["speculative_algorithm"], i["version"]), ("fp8", "DFlash2", "1.3.8"))
        self.assertEqual(i["model_path"], "Qwen/Qwen4-35B-A3B-FP8")
        self.assertEqual(info["served_target"], "qwen4-35b-fp8")
        self.assertNotIn("/server_info", Engine.asked)

    def test_its_boot_read_in_its_log(self):
        lc = self.ck.lc
        at = {needle: next(i for i, ln in enumerate(BOOT) if needle in ln)
              for needle in ("loaded layer 1/40", "DFlash2 drafter", "KV page groups", "[tensorfold] serving ")}
        self.assertEqual(lc.parse_tensorfold_boot_log(BOOT[:1])["stage"], "init")
        self.assertEqual(lc.parse_tensorfold_boot_log(BOOT[:at["loaded layer 1/40"] + 1])["stage"], "loading-weights")
        self.assertEqual(lc.parse_tensorfold_boot_log(BOOT[:at["DFlash2 drafter"] + 1])["stage"], "loading-draft")
        # the lines of its load after its draft's say "info: flashnext:" too, and are no new start
        self.assertEqual(lc.parse_tensorfold_boot_log(BOOT[:at["KV page groups"]])["stage"], "loading-draft")
        self.assertEqual(lc.parse_tensorfold_boot_log(BOOT[:at["KV page groups"] + 1])["stage"], "allocating-kv")
        self.assertFalse(lc.parse_tensorfold_boot_log(BOOT[:at["[tensorfold] serving "]])["fired_up"])
        done = lc.parse_tensorfold_boot_log(BOOT)
        self.assertTrue(done["fired_up"])
        self.assertEqual(done["done"], list(lc.TENSORFOLD_STAGES))
        self.assertIn(U, lc.ENGINE_UNITS)
        self.assertNotIn(U, lc.TEXT_UNITS)            # none of SGLang's belts reads it
        self.assertEqual(lc.LANE_PROVIDER[CF], "cyber-frost-35b")

    def test_its_unit_says_its_checkpoint_target_and_window(self):
        self.assertEqual(self.ck.unit_target(U), {"model": "Qwen/Qwen4-35B-A3B-FP8", "target": "qwen4-35b-fp8"})
        self.assertEqual(self.ck.tensorfold_window(self.unit.read_text()), 524288)
        self.assertIsNone(self.ck.checkpoint_bytes(U))

    def test_it_is_startable_when_its_view_is_whole_and_not_otherwise(self):
        run = self.ck.run
        self.ck.run = lambda argv, **kw: "sha256:" + "0" * 64 if argv[:3] == ["docker", "image", "inspect"] else ""
        self.addCleanup(setattr, self.ck, "run", run)
        orig = self.ck.lane_prepared
        self.ck.lane_prepared = lambda lane: True
        self.addCleanup(setattr, self.ck, "lane_prepared", orig)
        self.assertTrue(self.ck.lane_startable("qwen4-35b-fp8"))
        blob = self.blobs / "drafter-model.safetensors"
        blob.unlink()
        self.addCleanup(blob.write_text, "x")
        self.assertFalse(self.ck.lane_startable("qwen4-35b-fp8"))

    def test_its_placeholder_image_is_no_prepared_lane(self):
        # the unit names the placeholder, which names no digest: its Load prepares it, and the preparation says why it stops
        self.assertFalse(self.ck.lane_prepared("qwen4-35b-fp8"))

    def test_the_image_its_unit_names_by_digest_on_the_box_is_a_prepared_lane(self):
        digest = "ghcr.io/hasso5703/tensorfold-miaai@sha256:" + "e" * 64
        text = self.unit.read_text()
        self.addCleanup(self.unit.write_text, text)
        self.unit.write_text(text.replace("ghcr.io/hasso5703/tensorfold-miaai@sha256:unpublished", digest))
        asked = []
        run = self.ck.run

        def docker(argv, **kw):
            asked.append(argv)
            return "sha256:" + "1" * 64 if argv[:3] == ["docker", "image", "inspect"] and argv[-1] == digest else ""
        self.ck.run = docker
        self.addCleanup(setattr, self.ck, "run", run)
        self.assertTrue(self.ck.lane_prepared("qwen4-35b-fp8"))
        self.assertEqual(asked[-1][-1], digest)


class WhatItCannotDo(Base):
    def test_its_refusals_are_in_its_own_name(self):
        for unit, title in ((U, "Qwen4 35B-A3B FP8"), (CF, "Cyber-Frost 35B FP8")):
            with self.subTest(unit=unit):
                self.serving(unit)
                for action in ("flush_cache", "fit_opencode"):
                    self.assertTrue(self.ck.tensorfold_cannot(action).startswith(f"The {title} lane"))
                self.assertIsNone(self.ck.tensorfold_cannot("smoke"))
                ok, lines, data = self.ck.job_flush_cache(None)
                self.assertFalse(ok)
                self.assertEqual(data["reason"], "unsupported")
                self.assertIn("TensorFold", lines[0])

    def test_the_canary_leaves_it_to_its_own_health(self):
        self.serving(U)
        with self.ck.LIFE_LOCK:
            self.ck.LIFE["states"] = {U: "ready"}
        d = self.ck.collect_canary()
        self.assertTrue(d.get("skipped"), d)
        self.assertIn("checked by TensorFold's own /health", d["why"])


if __name__ == "__main__":
    unittest.main()

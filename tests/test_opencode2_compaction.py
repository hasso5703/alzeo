#!/usr/bin/env python3
"""OpenCode 2 compacts the Qwen4 35B-A3B lane's sessions as high as its window lets it (2026-12-06:
as high as possible, never at 600,000 or 700,000).

OpenCode 2 compacts at I - max(15 % of I, 16,000), I = min(limit.input, limit.context), and bounds each answer itself by
limit.context (session/compaction.ts and session/model-request.ts of 2.4.3). The lane's pair, 823,000 for both, the one
opencode 1.x needs, put that point at 699,550. On a box that serves OpenCode 2 the lane's limits carry limit.context 1 %
under the window and limit.input the compaction's (oc-fit-limits.py, v2_limits): the point at 827,050. Every tool that
writes them writes the same, and every client that asks its whole answer on top of a prompt (Claude Code, pi) keeps the
prompt the pair gave it."""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
WINDOW = 1_048_576


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, REPO / where(file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FIT = load("oc_fit_limits_v2", "oc-fit-limits.py")
Q4 = load("oc_qwen4_35b_v2", "oc-qwen4-35b.py")


def preserve(prompt):
    """What oc-limits.sh keeps verbatim at a compaction sized from this prompt."""
    r = subprocess.run([str(REPO / "clients/oc-limits.sh"), "--preserve", str(prompt)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.strip().isdigit(), r.stderr
    return int(r.stdout)


def tmpdir(test):
    d = pathlib.Path(tempfile.mkdtemp(prefix="oc2-compaction-"))
    test.addCleanup(shutil.rmtree, d, True)
    return d


class TheRule(unittest.TestCase):
    """OpenCode 2.4.3's own constants and formulas, as this repo reads them."""

    def test_opencode_2s_ceiling(self):
        self.assertEqual((FIT.V2_RESERVE_SHARE, FIT.V2_RESERVE_MIN, FIT.V2_HEADROOM), (0.15, 16_000, 0.01))
        self.assertEqual(FIT.v2_ceiling(823_000, 823_000), 699_550)       # the pair, on OpenCode 2
        self.assertEqual(FIT.v2_ceiling(1_038_000, 973_000), 827_050)     # min(input, context)
        self.assertEqual(FIT.v2_ceiling(20_000), 17_000)                  # a window under 32,000 keeps 15 % alone
        self.assertEqual(FIT.v2_ceiling(0), 0)

    def test_the_qwen4_lanes_limits_on_opencode_2(self):
        lim = FIT.v2_limits("qwen4-35b-a3b", 823_000, 200_000)
        self.assertEqual(lim, {"context": 1_038_000, "input": 973_000, "output": 200_000})
        ceiling = FIT.v2_ceiling(lim["context"], lim["input"])
        self.assertGreater(ceiling, 800_000, "never at 600,000 or 700,000 (2026-12-06)")
        self.assertGreater(ceiling, FIT.v2_ceiling(823_000, 823_000) + 120_000)
        # the whole answer at the compaction point, under the 1 % opencode leaves a main request
        self.assertLessEqual(ceiling + 200_000, int(lim["context"] * 0.99))
        # and no request, its compaction request included, reaches the engine's window
        self.assertLessEqual(lim["context"], WINDOW * 0.99)
        # the largest input that does: 1,000 more and the whole answer no longer fits
        self.assertGreater(FIT.v2_ceiling(lim["context"], lim["input"] + 1_000) + 200_000, int(lim["context"] * 0.99))
        self.assertTrue(FIT.v2_shape(lim["context"], lim["input"]))

    def test_every_other_lane_keeps_its_pair(self):
        for served in ("qwen3.8-27b", "qwen3.8-flash-next", "inkling-2-mini", "lfm2.5-24b-a2b", ""):
            with self.subTest(served=served):
                self.assertEqual(FIT.v2_limits(served, 680_000, 200_000),
                                 {"context": 680_000, "input": 680_000, "output": 200_000})
        self.assertFalse(FIT.v2_shape(823_000, 823_000))
        self.assertFalse(FIT.v2_shape(823_000, None))

    def test_a_client_that_asks_its_whole_answer_keeps_the_pairs_prompt(self):
        # Claude Code and pi: the window (limit.context / 0.99 at most) less the answer and the step margin
        self.assertEqual(FIT.safe_prompt(1_038_000, 973_000, 200_000), 823_484)
        self.assertLessEqual(FIT.safe_prompt(1_038_000, 973_000, 200_000) + 200_000 + FIT.CEILING_MARGIN, WINDOW)
        self.assertEqual(FIT.safe_prompt(823_000, 823_000, 200_000), 823_000)
        self.assertEqual(FIT.safe_prompt(205_000, None, 32_000), 205_000)


class TheFitToThePool(unittest.TestCase):
    def test_on_the_pools_the_lane_measured(self):
        for pool, want in ((1_262_784, (1_038_000, 973_000)), (1_302_976, (1_038_000, 973_000)),
                           (1_249_280, (1_034_000, 969_000))):
            with self.subTest(pool=pool):
                v = FIT.v2_fit(pool, 0, WINDOW, 200_000)
                self.assertEqual((v["context"], v["input"], v["output"]), (*want, 200_000))
                budget = int(pool * FIT.USABLE * (1 - FIT.BOOT_MARGIN))
                self.assertLessEqual(v["context"], budget, "opencode's compaction request stops at limit.context")

    def test_a_prompt_ceiling_it_cannot_hold_gives_none(self):
        self.assertIsNone(FIT.v2_fit(1_262_784, 500_000, WINDOW, 200_000))
        self.assertIsNotNone(FIT.v2_fit(1_262_784, 900_000, WINDOW, 200_000))


class TheFitTool(unittest.TestCase):
    """oc-fit-limits.py, the cockpit's Settings button and its fit after a boot, writes the v2 block on a box that serves
    OpenCode 2, the pair on 1.x, into the generated config and the user's, against an engine that says its pool."""

    def run_fit(self, major, pool=1_262_784, engine=None):
        """The tool's run against an engine that says its pool: engine_info stubbed, or with `engine` a fake engine's
        address, read over HTTP as on a box."""
        d = tmpdir(self)
        cfg, home = d / "cfg", d / "home"
        (home / ".config/opencode").mkdir(parents=True)
        cfg.mkdir()
        (cfg / "api-key").write_text("k\n")
        (cfg / "opencode.major").write_text(f"{major}\n# test\n")
        block = {"provider": {"qwen4-35b": {"models": {"qwen4-35b-a3b": {"limit": {
            "context": 823_000, "input": 823_000, "output": 200_000}}}}}}
        for f in (cfg / "opencode.json", home / ".config/opencode/opencode.json"):
            f.write_text(json.dumps(block, indent=2) + "\n")
        saved = {k: os.environ.get(k) for k in ("CONFIG_DIR", "HOME")}
        os.environ.update(CONFIG_DIR=str(cfg), HOME=str(home))
        try:
            m = load("oc_fit_limits_run", "oc-fit-limits.py")
            if engine is None:
                m.engine_info = lambda base: {"max_total_num_tokens": pool, "served_model_name": "qwen4-35b-a3b",
                                              "context_length": WINDOW, "model_path": "RadixArk/Qwen4-35B-A3B-NVFP4"}
            real = subprocess.run
            # m.subprocess IS the process's subprocess module: patched for this call only, or every later test of the
            # same process (the CI's one-process pass) gets an empty answer from systemctl (CI of v1.63, 2026-12-07)
            fake = lambda argv, **kw: (subprocess.CompletedProcess(argv, 0, "", "") if argv[0] == "systemctl"
                                       else real(argv, **kw))
            with mock.patch.object(m.subprocess, "run", fake), contextlib.redirect_stdout(io.StringIO()) as said:
                rc = m.main(["oc-fit-limits.py", "--engine", engine or "http://127.0.0.1:9"])
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        self.assertEqual(rc, 0, said.getvalue())
        self.assertIs(subprocess.run, real, "the process's subprocess.run is left patched")
        docs = [json.loads(f.read_text()) for f in (cfg / "opencode.json", home / ".config/opencode/opencode.json")]
        self.compactions = [d.get("compaction") for d in docs]
        return [d["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["limit"] for d in docs]

    def test_opencode_2_gets_the_v2_block(self):
        for lim in self.run_fit("2"):
            self.assertEqual(lim, {"context": 1_038_000, "input": 973_000, "output": 200_000})

    def test_opencode_1x_keeps_the_pair(self):
        for lim in self.run_fit("1"):
            self.assertEqual(lim, {"context": 823_000, "input": 823_000, "output": 200_000})

    def test_the_compaction_goes_with_the_v2_block(self):
        """On a pool too small for the bounds the fit writes a lower v2 block, which install.sh keeps, sizing the
        compaction from its safe_prompt as vllm-lane.sh does (TheFitIsKept). Sized from the pair's context the fit
        computed (628,000 on a pool of 1,000,000), the tool kept 152,000 tokens where they keep 147,000."""
        lim = self.run_fit("2", pool=1_000_000)[0]
        self.assertEqual(lim, FIT.v2_fit(1_000_000, 0, WINDOW, 200_000))
        want = preserve(FIT.safe_prompt(lim["context"], lim["input"], lim["output"]))
        self.assertEqual(want, 147_000)
        for comp in self.compactions:
            self.assertEqual(comp, {"keep": {"tokens": want}, "background": True})
        self.run_fit("2")
        for comp in self.compactions:
            self.assertEqual(comp, {"keep": {"tokens": preserve(823_000)}, "background": True},
                             "the bounds keep what install.sh keeps from the lane's pair")

    def engine(self, says_window, models=None):
        """A fake SGLang engine on a free port with the reference box's Qwen4 pool (07/12/2026): /server_info gives its
        window only when it says one, as SGLang does when the unit passes --context-length; /v1/models always."""
        info = {"max_total_num_tokens": 1_310_720, "served_model_name": "qwen4-35b-a3b",
                "model_path": "RadixArk/Qwen4-35B-A3B-NVFP4", "context_length": WINDOW if says_window else None}
        routes = {"/server_info": info,
                  "/v1/models": {"object": "list", "data": models or [{"id": "qwen4-35b-a3b", "max_model_len": WINDOW}]}}
        asked = []

        class Engine(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append((self.path, self.headers.get("Authorization")))
                body = json.dumps(routes[self.path]).encode() if self.path in routes else None
                self.send_response(200 if body else 404)
                self.send_header("Content-Length", str(len(body or b"")))
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Engine)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}", asked

    def test_the_window_comes_from_v1_models_when_server_info_has_none(self):
        """The unit of the Qwen4 lane passes no --context-length, and SGLang's /server_info then says no window: the tool
        fitted the pool alone, 885,000 + 200,000 on this pool, past the 1,048,576-token window, and its compaction kept
        216,000, where the cockpit, which reads /v1/models, fitted 823,000 (seen on the reference box, 07/12/2026)."""
        base, asked = self.engine(says_window=False)
        for lim in self.run_fit("1", engine=base):
            self.assertEqual(lim, {"context": 823_000, "input": 823_000, "output": 200_000})
        for comp in self.compactions:
            self.assertEqual(comp, {"preserve_recent_tokens": preserve(823_000), "prune": False})
        self.assertIn(("/v1/models", "Bearer k"), asked)
        self.run_fit("2", engine=base)
        for comp in self.compactions:
            self.assertEqual(comp, {"keep": {"tokens": preserve(823_000)}, "background": True})

    def test_the_window_is_the_served_models_whatever_comes_first(self):
        """An adapter listed first on /v1/models has a window of its own (code review of v1.63.3)."""
        base, _ = self.engine(says_window=False, models=[{"id": "an-adapter", "max_model_len": 4_096},
                                                         {"id": "qwen4-35b-a3b", "max_model_len": WINDOW}])
        for lim in self.run_fit("1", engine=base):
            self.assertEqual(lim, {"context": 823_000, "input": 823_000, "output": 200_000})

    def test_a_window_in_server_info_is_read_there(self):
        base, asked = self.engine(says_window=True)
        for lim in self.run_fit("1", engine=base):
            self.assertEqual(lim, {"context": 823_000, "input": 823_000, "output": 200_000})
        self.assertNotIn("/v1/models", [path for path, _ in asked])

    def test_opencode_1x_compaction_goes_with_its_pair(self):
        lim = self.run_fit("1")[0]
        for comp in self.compactions:
            self.assertEqual(comp, {"preserve_recent_tokens": preserve(lim["context"]), "prune": False})


class TheProvider(unittest.TestCase):
    def provider(self, major):
        env = {**os.environ, "OC_MAJOR": major} if major else {k: v for k, v in os.environ.items() if k != "OC_MAJOR"}
        r = subprocess.run([sys.executable, str(REPO / "clients/oc-qwen4-35b.py"), "http://127.0.0.1:30001/v1", "/k", "823000",
                            "200000", "Qwen4"], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["limit"]

    def test_opencode_2_gets_the_window_and_1x_the_pair(self):
        self.assertEqual(self.provider("2"), {"context": 1_038_000, "input": 973_000, "output": 200_000})
        for major in ("1", None):
            with self.subTest(major=major):
                self.assertEqual(self.provider(major), {"context": 823_000, "input": 823_000, "output": 200_000})

    def test_the_limits_alone(self):
        for major, want in (("2", "1038000 973000 200000"), ("1", "823000 823000 200000")):
            with self.subTest(major=major):
                r = subprocess.run([sys.executable, str(REPO / "clients/oc-qwen4-35b.py"), "--limits", "823000", "200000"],
                                   capture_output=True, text=True, env={**os.environ, "OC_MAJOR": major}, timeout=30)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, want), r.stderr)

    def test_the_function_and_the_command_agree(self):
        self.assertEqual(Q4.provider("u", "/k", 823_000, 200_000, "n", major="2")["models"]["qwen4-35b-a3b"]["limit"],
                         FIT.v2_limits("qwen4-35b-a3b", 823_000, 200_000))


class TheMerge(unittest.TestCase):
    """oc-merge-limits.py <file> <provider> <model> <context> <output> --input <n>: a config that holds the lane already
    (--add-providers never rewrites it) takes the v2 block, and gives it back."""

    def merge(self, path, *args):
        r = subprocess.run([sys.executable, str(REPO / "clients/oc-merge-limits.py"), str(path), "qwen4-35b", "qwen4-35b-a3b",
                            *args], capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout + r.stderr

    def limit(self, path):
        text = re.sub(r"^\s*//.*$", "", path.read_text(), flags=re.M)
        return json.loads(text)["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["limit"]

    def test_there_and_back_its_comments_kept(self):
        path = tmpdir(self) / "opencode.json"
        path.write_text('{\n  // mine\n  "provider": {"qwen4-35b": {"models": {"qwen4-35b-a3b": {"limit": '
                        '{"context": 823000, "input": 823000, "output": 200000}}}}}\n}\n')
        rc, out = self.merge(path, "1038000", "200000", "--input", "973000")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.limit(path), {"context": 1_038_000, "input": 973_000, "output": 200_000})
        rc, out = self.merge(path, "1038000", "200000", "--input", "973000")
        self.assertEqual(rc, 0, out)
        self.assertIn("unchanged", out)
        self.assertIn("// mine", path.read_text())
        rc, out = self.merge(path, "823000", "200000")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.limit(path), {"context": 823_000, "input": 823_000, "output": 200_000})

    def test_keep_lower_holds_no_v2_block_back(self):
        # --keep-lower keeps a fit under the table's bounds; a v2 block is the lane's own and goes in
        path = tmpdir(self) / "opencode.json"
        path.write_text('{"provider": {"qwen4-35b": {"models": {"qwen4-35b-a3b": {"limit": '
                        '{"context": 823000, "input": 823000, "output": 200000}}}}}}\n')
        rc, out = self.merge(path, "1038000", "200000", "--keep-lower", "--input", "973000")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.limit(path)["input"], 973_000)

    def test_a_bad_input_is_refused(self):
        path = tmpdir(self) / "opencode.json"
        path.write_text('{"provider": {}}\n')
        rc, out = self.merge(path, "1038000", "200000", "--input", "many")
        self.assertEqual(rc, 2)

    def test_an_input_out_of_its_bounds_is_refused_and_writes_nothing(self):
        # 0 made OpenCode 2 compact on every turn, and an input above the context means nothing to it: v2_input can give 0
        # when the answer takes the whole window (code review of v1.63.0, 2026-12-07)
        path = tmpdir(self) / "opencode.json"
        before = ('{"provider": {"qwen4-35b": {"models": {"qwen4-35b-a3b": {"limit": '
                  '{"context": 823000, "input": 823000, "output": 200000}}}}}}\n')
        path.write_text(before)
        for bad in ("0", "-5", "1038001"):
            with self.subTest(bad):
                rc, out = self.merge(path, "1038000", "200000", "--input", bad)
                self.assertEqual(rc, 2, out)
                self.assertIn("limit.input", out)
                self.assertEqual(path.read_text(), before)


class TheClients(unittest.TestCase):
    """Claude Code (claude-local) and pi (pi-gen) ask their whole answer on top of any prompt: under the v2 shape their
    window is oc-fit-limits.py's safe_prompt, the same rule written three times (they run alone, python3 -I)."""
    CASES = ((1_038_000, 973_000, 200_000), (1_034_000, 969_000, 200_000), (823_000, 823_000, 200_000),
             (205_000, None, 32_000), (700_000, 650_000, 64_000))

    def test_claude_local(self):
        cl = load("claude_local_v2", "claude-local.py")
        for ctx, inp, out in self.CASES:
            with self.subTest(ctx=ctx, inp=inp):
                lim = {"context": ctx, "output": out, **({"input": inp} if inp else {})}
                got = cl.opencode_limits({"provider": {"p": {"models": {"m": {"limit": lim}}}}}, "m")
                self.assertEqual(got, (FIT.safe_prompt(ctx, inp, out), out))
        self.assertEqual(cl.STEP_MARGIN, FIT.CEILING_MARGIN)
        self.assertEqual(cl.V2_HEADROOM, FIT.V2_HEADROOM)
        # Claude Code's window on the Qwen4 lane: the prompt and its block, as with the pair, to a few hundred tokens
        self.assertEqual(cl.claude_pair(cl.opencode_limits({"provider": {"p": {"models": {"m": {"limit": {
            "context": 1_038_000, "input": 973_000, "output": 200_000}}}}}}, "m"), WINDOW, 32_000)[:2], (846_484, 200_000))

    def test_pi(self):
        pg = load("pi_gen_v2", "pi-gen.py")
        for ctx, inp, out in self.CASES:
            with self.subTest(ctx=ctx, inp=inp):
                lim = {"context": ctx, "output": out, **({"input": inp} if inp else {})}
                self.assertEqual(pg.context_window(lim), FIT.safe_prompt(ctx, inp, out))
        self.assertEqual((pg.STEP_MARGIN, pg.V2_HEADROOM), (FIT.CEILING_MARGIN, FIT.V2_HEADROOM))

    def test_a_window_too_small_for_its_answer_gives_no_window(self):
        # a v2 block written by hand whose answer the window cannot hold (output 120,000 on a context of 100,000): the
        # rule gave -43,990, a negative window to Claude Code and to pi; limit.input instead let Claude Code ask more than
        # the engine's window (code reviews of v1.63.0 and v1.63.1). Neither: Claude Code takes the pair that fits every
        # lane, bounded by the engine's window, and pi leaves the model out, both said on stderr.
        lim = {"context": 100_000, "input": 90_000, "output": 120_000}
        self.assertLessEqual(FIT.safe_prompt(100_000, 90_000, 120_000), 0)
        cl = load("claude_local_small", "claude-local.py")
        got = cl.opencode_limits({"provider": {"p": {"models": {"m": {"limit": lim}}}}}, "m")
        self.assertEqual(got, cl.NO_ROOM)
        ctx, out, why = cl.claude_pair(got, 131_072, 32_000)
        self.assertIn("leave no room for a prompt beside its answer", why)
        self.assertGreater(ctx, 0)
        self.assertLessEqual(ctx - (min(32_000, 20_000) + 3_000) + out, 131_072)
        pg = load("pi_gen_small", "pi-gen.py")
        self.assertIs(pg.context_window(lim), pg.NO_ROOM)
        art = {"model": "qwen4-35b/qwen4-35b-a3b", "provider": {"qwen4-35b": {
            "options": {"baseURL": "http://127.0.0.1:30001/v1", "apiKey": "x"},
            "models": {"qwen4-35b-a3b": {"limit": lim}}}}}
        models_doc, settings = pg.build(art)[:2]
        self.assertNotIn("qwen4-35b", json.dumps(models_doc))
        self.assertNotIn("defaultProvider", settings)
        # a block with no limit.context is no window too small: its model and its default stay, as before (review of
        # v1.63.2: "no room" took every missing window for one)
        art = {"model": "qwen38/qwen3.8-27b", "provider": {"qwen38": {
            "options": {"baseURL": "http://127.0.0.1:30001/v1", "apiKey": "x"},
            "models": {"qwen3.8-27b": {"limit": {"output": 32_000}}}}}}
        models_doc, settings = pg.build(art)[:2]
        self.assertIn("qwen38", models_doc["providers"])
        self.assertEqual(settings.get("defaultProvider"), "qwen38")
        # nor one whose limit.context is 0, written by hand: kept as before (second review of v1.63.2)
        art["provider"]["qwen38"]["models"]["qwen3.8-27b"]["limit"] = {"context": 0, "output": 32_000}
        self.assertIn("qwen38", pg.build(art)[0]["providers"])


class TheV2Input(unittest.TestCase):
    def test_limit_input_stays_under_limit_context_whatever_the_answer(self):
        # an answer under about 14 % of the window gave an input above limit.context, and the block lost its v2 shape
        # (code review of v1.63.1)
        for out in (1_000, 10_000, 64_000, 145_000, 200_000):
            with self.subTest(out=out):
                lim = FIT.v2_limits("qwen4-35b-a3b", 0, out)
                self.assertTrue(FIT.v2_shape(lim["context"], lim["input"]), lim)
                self.assertLessEqual(FIT.v2_ceiling(lim["context"], lim["input"]) + out, int(lim["context"] / (1 - FIT.V2_HEADROOM)))
        self.assertEqual(FIT.v2_limits("qwen4-35b-a3b", 0, 200_000), {"context": 1_038_000, "input": 973_000, "output": 200_000})


class TheVllmUninstall(unittest.TestCase):
    """vllm-lane.sh, a vLLM lane uninstalled while opencode's default: the default goes back to the boot lane and the
    compaction is sized from it. Under OpenCode 2's shape the Qwen4 lane's limit.context is the window (1,038,000:
    254,000 kept) where install.sh and switch-model.sh size it from the pair (823,000: 200,000), and the global block then
    hung on which tool wrote it last (code review of v1.63.0, 2026-12-07): it is sized from safe_prompt now."""

    def context_of(self, limit):
        text = (REPO / "lanes/vllm-lane.sh").read_text()
        start = text.index("\n", text.index("<<'PYCTX'")) + 1     # the line goes on with || true
        snippet = text[start:text.index("\nPYCTX\n", start)]
        cfg = tmpdir(self) / "opencode.json"
        cfg.write_text(json.dumps({"model": "qwen4-35b/qwen4-35b-a3b",
                                   "provider": {"qwen4-35b": {"models": {"qwen4-35b-a3b": {"limit": limit}}}}}))
        r = subprocess.run([sys.executable, "-", str(REPO / "clients/oc-merge-limits.py"), str(cfg), str(REPO / "clients/oc-fit-limits.py")],
                           input=snippet, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_the_v2_shape_keeps_what_the_pair_keeps(self):
        got = self.context_of({"context": 1_038_000, "input": 973_000, "output": 200_000})
        self.assertEqual(got, str(FIT.safe_prompt(1_038_000, 973_000, 200_000)))
        keep = subprocess.run([str(REPO / "clients/oc-limits.sh"), "--preserve", got], capture_output=True, text=True).stdout.strip()
        pair = subprocess.run([str(REPO / "clients/oc-limits.sh"), "--preserve", "823000"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(keep, pair)

    def test_a_pair_keeps_its_context(self):
        self.assertEqual(self.context_of({"context": 823_000, "input": 823_000, "output": 200_000}), "823000")
        self.assertEqual(self.context_of({"context": 559_000, "output": 186_000}), "559000")


class TheFitIsKept(unittest.TestCase):
    """An update keeps the lane's v2 limits that a fit to the box's pool lowered, when both configs hold them, and the
    compaction goes with them, as the 27B's fitted() keeps its pair: install.sh wrote the bounds over them at every
    update, and the fit lowered them again (code review of v1.63.0); a fit kept in the generated config alone left the
    user's at the bounds (that of v1.63.1). oc-qwen4-35b.py --kept says what to keep; install.sh's lines run here."""

    BOUNDS = FIT.v2_limits("qwen4-35b-a3b", 823_000, 200_000)
    FITTED = FIT.v2_fit(1_000_000, 0, WINDOW, 200_000)          # a pool too small for the bounds

    def configs(self, *limits):
        d = tmpdir(self)
        paths = []
        for n, lim in enumerate(limits):
            f = d / f"opencode-{n}.json"
            f.write_text(json.dumps({"provider": {"qwen4-35b": {"models": {"qwen4-35b-a3b": {"limit": lim}}}},
                                     "compaction": {"keep": {"tokens": 150_000}, "background": True}}, indent=2) + "\n")
            paths.append(str(f))
        return paths

    def test_the_fit_is_under_the_bounds(self):
        self.assertTrue(self.FITTED)
        self.assertLess(self.FITTED["context"], self.BOUNDS["context"])
        self.assertLess(self.FITTED["input"], self.BOUNDS["input"])

    def test_a_fit_in_both_configs_is_kept(self):
        self.assertEqual(Q4.kept(self.configs(self.FITTED, self.FITTED), 823_000, 200_000, "2"), self.FITTED)

    def test_a_config_with_comments_is_read_as_opencode_reads_it(self):
        paths = self.configs(self.FITTED, self.FITTED)
        f = pathlib.Path(paths[1])
        f.write_text("// the user's own note\n" + f.read_text())
        self.assertEqual(Q4.kept(paths, 823_000, 200_000, "2"), self.FITTED)

    def test_what_is_not_kept(self):
        fitted = self.FITTED
        cases = {
            "a fit in one config alone": (fitted, self.BOUNDS),
            "two fits that differ": (fitted, dict(fitted, input=fitted["input"] - 1000)),
            "the bounds themselves": (self.BOUNDS, self.BOUNDS),
            "a context above the bounds": (dict(self.BOUNDS, context=self.BOUNDS["context"] + 1000),) * 2,
            "an answer above its bound": (dict(fitted, output=200_001),) * 2,
            "the pair, no v2 shape": ({"context": 700_000, "input": 700_000, "output": 200_000},) * 2,
            "no limit.input": ({"context": fitted["context"], "output": 200_000},) * 2,
            "a number written as text": (dict(fitted, context=str(fitted["context"])),) * 2,
            "a boolean": (dict(fitted, output=True),) * 2,
            # under the bounds and of the v2 shape, but its compaction point (586,500) and its answer run past the 693,000
            # opencode 2 bounds a request by: written by hand, or by an older formula
            "a block that cuts its answers": ({"context": 700_000, "input": 690_000, "output": 200_000},) * 2,
            # whole in itself, and no room for a prompt beside its answer and the step margin: install.sh died on it
            "no room for a prompt": ({"context": 25_000, "input": 20_000, "output": 5_000},) * 2,
        }
        for why, limits in cases.items():
            with self.subTest(why):
                self.assertIsNone(Q4.kept(self.configs(*limits), 823_000, 200_000, "2"))
        with self.subTest("OpenCode 1.x"):
            self.assertIsNone(Q4.kept(self.configs(fitted, fitted), 823_000, 200_000, "1"))
        with self.subTest("a config missing"):
            paths = self.configs(fitted)
            self.assertIsNone(Q4.kept(paths + [paths[0] + ".gone"], 823_000, 200_000, "2"))
        with self.subTest("a config that is no JSON"):
            paths = self.configs(fitted, fitted)
            pathlib.Path(paths[1]).write_text("{ not json")
            self.assertIsNone(Q4.kept(paths, 823_000, 200_000, "2"))
        with self.subTest("a config with no entry for the lane"):
            paths = self.configs(fitted, fitted)
            pathlib.Path(paths[1]).write_text('{"provider": {"qwen38": {}}}')
            self.assertIsNone(Q4.kept(paths, 823_000, 200_000, "2"))

    def kept_line(self, *limits):
        r = subprocess.run([sys.executable, str(REPO / "clients/oc-qwen4-35b.py"), "--kept", "823000", "200000",
                            *self.configs(*limits)], capture_output=True, text=True,
                           env={**os.environ, "OC_MAJOR": "2"}, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_the_command(self):
        c, i, o = (self.FITTED[k] for k in ("context", "input", "output"))
        self.assertEqual(self.kept_line(self.FITTED, self.FITTED).split(),
                         [str(c), str(i), str(o), str(FIT.safe_prompt(c, i, o))])
        # nothing to keep: nothing said, and a 0 all the same (install.sh reads an empty line as "write the bounds")
        self.assertEqual(self.kept_line(self.BOUNDS, self.FITTED), "")

    # install.sh's own lines, run with bash
    def section(self, start, end):
        text = (REPO / "install.sh").read_text()
        a = text.index(start)
        return text[a:text.index(end, a) + len(end)]

    def keep_after(self, *limits, boot=1, major=2):
        """OC_KEEP as install.sh resolves it, for these two configs, on a box that boots the lane (or not)."""
        d = tmpdir(self)
        (d / "home/.config/opencode").mkdir(parents=True)
        (d / "cfg").mkdir()
        for src, dst in zip(self.configs(*limits), (d / "cfg/opencode.json", d / "home/.config/opencode/opencode.json")):
            shutil.copy(src, dst)
        script = ('die(){ echo "DIE $*"; exit 1; }\n'
                  f'REPO_DIR="{REPO}"\nCONFIG_DIR="{d}/cfg"\nHOME="{d}/home"\nOC_SERVE_MAJOR={major}\nOC_QWEN4_35B=1\n'
                  f'OC_QWEN4_35B_CTX=823000\nOC_QWEN4_35B_OUT=200000\nQWEN4_35B_BOOT={boot}\nOC_KEEP=1\n'
                  + self.section('OC_QWEN4_35B_KEPT=""\n', "\nfi\n")
                  + self.section('if [ "$QWEN4_35B_BOOT" -eq 1 ] && [ "$OC_QWEN4_35B" -eq 1 ] && [ -n "$OC_QWEN4_35B_CTX" ]; then',
                                 "\nfi\n")
                  + 'echo "KEPT=$OC_QWEN4_35B_KEPT"\necho "KEEP=$OC_KEEP"\n')
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        said = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
        return said["KEPT"], int(said["KEEP"])

    def test_install_sh_sizes_the_compaction_from_the_kept_block(self):
        c, i, o = (self.FITTED[k] for k in ("context", "input", "output"))
        kept, keep = self.keep_after(self.FITTED, self.FITTED)
        self.assertEqual(kept, f"{c} {i} {o} {FIT.safe_prompt(c, i, o)}")
        self.assertEqual(keep, preserve(FIT.safe_prompt(c, i, o)))
        self.assertLess(keep, preserve(823_000))
        for limits in ((self.BOUNDS, self.BOUNDS), (self.FITTED, self.BOUNDS)):
            with self.subTest(limits=limits):
                self.assertEqual(self.keep_after(*limits), ("", preserve(823_000)))
        # on a box that does not boot the lane nothing fits it again at the end of the run: nothing is kept (the 27B's
        # block keeps the compaction, OC_KEEP as it was)
        self.assertEqual(self.keep_after(self.FITTED, self.FITTED, boot=0), ("", 1))
        # OpenCode 1.x reads the pair: no v2 block is kept there (install.sh asks oc-qwen4-35b.py --kept only on 2)
        self.assertEqual(self.keep_after(self.FITTED, self.FITTED, major=1), ("", preserve(823_000)))

    def test_a_kept_block_that_gives_no_compaction_gets_the_bounds(self):
        """Whole in itself and with a prompt beside its answer, but too little of one for any compaction: oc-limits.sh
        --preserve gives 0, which install.sh wrote as keep.tokens (review of v1.63.3). It gets the bounds."""
        small = {"context": 30_000, "input": 20_000, "output": 5_000}
        self.assertEqual(Q4.kept(self.configs(small, small), 823_000, 200_000, "2"), small)
        self.assertEqual(preserve(FIT.safe_prompt(30_000, 20_000, 5_000)), 0)
        self.assertEqual(self.keep_after(small, small), ("", preserve(823_000)))

    def test_the_run_fits_them_again_at_its_end(self):
        """Kept with nothing after, a block lowered by one boot's smaller pool stayed low on every later boot whose pool
        held more: the cockpit's automatic fit only lowers (code review of v1.63.3). A box that boots the lane fits them
        to the pool of this boot at the end of the run, as a 1m box fits the 27B's, restarting the Agent tab's server
        only for a limit that came down."""
        text = (REPO / "install.sh").read_text()
        side = text[text.index('  if [ "$WANT_QWEN4_35B" -eq 1 ]; then'):text.index("  record_install side-boot")]
        refit = side.index('  if [ "$QWEN4_35B_BOOT" -eq 1 ] && [ "$OPENCODE" -eq 1 ]; then\n'
                           '    case "$(systemctl is-active qwen38-qwen4-35b.service')
        # after every other side lane's install, which its wait held up (review of v1.63.3)
        for before in ("prove_text_lane qwen38-qwen4-35b.service", 'if [ "$WANT_OCR" -eq 1 ]; then', "speech_step beside"):
            self.assertLess(side.index(before), refit, before)
        block = side[refit:side.index("\n  fi\n", refit)]
        # waited for while it loads, and no longer once it fails or restarts (unit_answers, TheEndOfRunWait)
        self.assertLess(block.index("if unit_answers qwen38-qwen4-35b.service $((QWEN4_START_MIN * 60)); then"),
                        block.index('python3 "$REPO_DIR/clients/oc-fit-limits.py" --engine "http://127.0.0.1:$PORT" '
                                    '--restart-agent-if-lowered'))
        self.assertIn("NOTE: the Qwen4 35B-A3B lane does not run", block)
        self.assertLess(text.index("unit_answers() {"), text.index('  if [ "$WANT_QWEN4_35B" -eq 1 ]; then'))
        kept = text[text.index('OC_QWEN4_35B_KEPT=""\n'):]
        self.assertIn('[ "$QWEN4_35B_BOOT" -eq 1 ]', kept[:kept.index("\nfi\n")])

    def generated(self, kept):
        text = (REPO / "install.sh").read_text()
        start = text.index("OC_CONFIG_DIR=\"$CONFIG_DIR\" python3 - <<'PYEOF'")
        body = text[text.index("\n", start) + 1:text.index("\nPYEOF\n", start)]
        d = tmpdir(self)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OC_")}
        env.update(OC_CONFIG_DIR=str(d), OC_LANE="27b", OC_PORT="30001", OC_27B="0", OC_FLASH="0", OC_KEEP="190000",
                   OC_MAJOR="2", OC_REPO_DIR=str(REPO), OC_QWEN4_35B="1", OC_QWEN4_35B_CTX="823000",
                   OC_QWEN4_35B_OUT="200000", OC_QWEN4_35B_NAME="Qwen4", OC_QWEN4_35B_BOOT="1", OC_QWEN4_35B_KEPT=kept)
        r = subprocess.run([sys.executable, "-c", body], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads((d / "opencode.json").read_text())
        return doc["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["limit"], doc["compaction"]

    def test_the_generated_config_keeps_the_fit(self):
        c, i, o = (self.FITTED[k] for k in ("context", "input", "output"))
        self.assertEqual(self.generated(f"{c} {i} {o} {FIT.safe_prompt(c, i, o)}"),
                         (self.FITTED, {"keep": {"tokens": 190_000}, "background": True}))
        self.assertEqual(self.generated("")[0], self.BOUNDS)

    def user_merge(self, kept, limit):
        """install.sh's merge of the lane's limits into the user's config, run on one that holds this limit."""
        cfg = pathlib.Path(self.configs(limit)[0])
        before = cfg.read_text()
        script = (f'REPO_DIR="{REPO}"\nOC_USER_CFG="{cfg}"\nOC_SERVE_MAJOR=2\nOC_QWEN4_35B=1\nOC_QWEN4_35B_CTX=823000\n'
                  f'OC_QWEN4_35B_OUT=200000\nOC_QWEN4_35B_KEPT="{kept}"\n'
                  + self.section('  if [ "${OC_QWEN4_35B:-0}" -eq 1 ] && [ -n "${OC_QWEN4_35B_CTX:-}" ]; then', "\n  fi\n"))
        r = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        after = cfg.read_text()
        return after == before, json.loads(after)["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["limit"]

    def test_the_users_config_keeps_the_fit(self):
        c, i, o = (self.FITTED[k] for k in ("context", "input", "output"))
        self.assertEqual(self.user_merge(f"{c} {i} {o} {FIT.safe_prompt(c, i, o)}", self.FITTED), (True, self.FITTED))
        # with nothing kept, the bounds, as before
        self.assertEqual(self.user_merge("", self.FITTED), (False, self.BOUNDS))


class TheEndOfRunWait(unittest.TestCase):
    """install.sh's unit_answers, which the fit at the end of the run waits on: until the lane answers, and no longer
    once its unit fails, stops or restarts. Polling /health alone made a crash-looping lane hold every update for the
    whole 25 minutes (review of v1.63.3). Run with a curl, a systemctl and a sleep of the test's own."""

    def wait(self, health_at=0, state="active", r0=2, r_later=2, seconds=1500):
        text = (REPO / "install.sh").read_text()
        start = text.index("unit_answers() {")
        helper = text[start:text.index("\n}\n", start) + 3]
        d = tmpdir(self)
        stubs = {
            # the n-th probe of /health answers from health_at on (0: never)
            "curl": f'#!/bin/sh\nn=$(($(cat "{d}/probes" 2>/dev/null || echo 0) + 1)); echo $n > "{d}/probes"\n'
                    f'[ {health_at} -gt 0 ] && [ $n -ge {health_at} ]\n',
            # NRestarts r0 at the first look, r_later after; is-active says `state`
            "systemctl": f'#!/bin/sh\ncase "$1" in\n  show) if [ -e "{d}/shown" ]; then echo {r_later}; else : > "{d}/shown"; '
                         f'echo {r0}; fi ;;\n  is-active) echo {state}; [ {state} = active ] ;;\nesac\n',
            "sleep": "#!/bin/sh\nexit 0\n",
        }
        (d / "bin").mkdir()
        for name, body in stubs.items():
            (d / "bin" / name).write_text(body)
            (d / "bin" / name).chmod(0o755)
        script = f"set -euo pipefail\nPORT=30000\n{helper}\nrc=0; unit_answers qwen38-qwen4-35b.service {seconds} || rc=$?\n" \
                 f'echo "rc=$rc probes=$(cat {d}/probes 2>/dev/null || echo 0)"\n'
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PATH": f"{d}/bin:/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.split()[-2:]

    def test_a_lane_that_answers(self):
        self.assertEqual(self.wait(health_at=3), ["rc=0", "probes=3"])

    def test_a_lane_that_loads_is_waited_for(self):
        self.assertEqual(self.wait(health_at=40, state="activating"), ["rc=0", "probes=40"])

    def test_a_failed_unit_is_not_waited_for(self):
        self.assertEqual(self.wait(state="failed"), ["rc=1", "probes=1"])
        self.assertEqual(self.wait(state="inactive"), ["rc=1", "probes=1"])

    def test_a_unit_that_restarts_is_not_waited_for(self):
        self.assertEqual(self.wait(r0=2, r_later=3), ["rc=1", "probes=1"])

    def test_a_lane_that_never_answers_is_waited_for_its_whole_time_and_no_more(self):
        self.assertEqual(self.wait(seconds=1500), ["rc=1", "probes=150"])


class TheRunsWriteIt(unittest.TestCase):
    """install.sh and switch-model.sh write the lane's limits into a config that holds it already, for the OpenCode
    the box serves; the generated config takes them from oc-qwen4-35b.py's provider, under OC_MAJOR."""

    def test_install_sh(self):
        text = (REPO / "install.sh").read_text()
        self.assertIn('OC_MAJOR="${OC_SERVE_MAJOR:-${OPENCODE_MAJOR:-1}}" python3 "$REPO_DIR/clients/oc-qwen4-35b.py" --limits '
                      '"$OC_QWEN4_35B_CTX" "$OC_QWEN4_35B_OUT"', text)
        self.assertIn('oc-merge-limits.py" "$OC_USER_CFG" qwen4-35b qwen4-35b-a3b "$_q4c" "$_q4o" --input "$_q4i"', text)
        # the generator's environment names the OpenCode it writes for
        gen = text[text.index('OC_QWEN4_35B="$OC_QWEN4_35B" OC_QWEN4_35B_CTX='):text.index("PYEOF", text.index('OC_QWEN4_35B="$OC_QWEN4_35B"'))]
        self.assertIn('OC_MAJOR="${OC_SERVE_MAJOR:-${OPENCODE_MAJOR:-1}}"', gen)

    def test_switch_model_sh(self):
        text = (REPO / "switch-model.sh").read_text()
        block = text[text.index('--add-providers "$QWEN4_35B_SRC"'):]
        block = block[:block.index("done")]
        self.assertIn('python3 "$REPO_DIR/clients/oc-qwen4-35b.py" --limits', block)
        self.assertIn('qwen4-35b qwen4-35b-a3b "$QWEN4_35B_LC" "$QWEN4_35B_LO" --input "$QWEN4_35B_LI"', block)
        self.assertRegex(text, r'\nexport OC_MAJOR\n')


if __name__ == "__main__":
    unittest.main()

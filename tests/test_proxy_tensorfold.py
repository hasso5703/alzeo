#!/usr/bin/env python3
"""The two TensorFold lanes (v1.65.0) behind this proxy (v6.71): TensorFold is not SGLang, and the proxy took it for
SGLang, since it names itself "tensorfold" on /v1/models. Each test here is one difference, read in TensorFold's source
at the commit the lanes' image is built from (MiaAI-Lab's recipe, its TensorFold/zig/src/server), and the fake engine
below answers as that source says it does:
  - no /server_info and no /get_server_info (404): its window is the max_model_len of /v1/models, its pool the page pool
    its /metrics publishes with the key (tensorfold:kv_pool_capacity_tokens{pool="main"}), never less than one window,
    or a window for each of its lanes (tensorfold:lanes) when it publishes none; unmeasured, every prompt past 262,144
    tokens was held as "not measured yet";
  - a prompt is counted by its /tokenize, vLLM's shape (messages and tools, or a prompt), which answers {"count": n};
  - a request whose connection closes is cancelled (chat_generation.zig), and there is no /abort_request: closing is
    the abort, where the proxy drained it as on SGLang;
  - a reasoning_effort outside none, minimal, low, medium, high, xhigh and max is refused (fields.zig, a 400), the
    top-level one read before the copy in chat_template_kwargs, and its template (Qwen's for Qwen4) refuses a level beside
    enable_thinking false: the box's Qwen4 mapping reaches it in its words, on both lanes;
  - its sampling is its unit's for a request that sets none: the Qwen4 card's set without the reasoning stays SGLang's;
  - System One is not measured there, and the Anthropic thinking.display is not read there;
  - the pair reads the lane's unit as it reads the others': TensorFold's --name and --parallel after its serve, never
    docker's --name, and the revision of the folder it serves.
"""
import http.server
import io
import json
import os
import select
import socket
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_proxy_vllm_lane import KEY, _keep_env, load_proxy  # noqa: E402

QWEN4_FP8 = "qwen4-35b-a3b-fp8"
CYBER = "cyber-frost-35b-fp8"
CHAT = "/v1/chat/completions"
WINDOW = 524288


class FakeTensorFold(http.server.BaseHTTPRequestHandler):
    """tensorfold-native serve, as far as this proxy meets it: /health open, every other route asks the key."""
    protocol_version = "HTTP/1.1"
    served = QWEN4_FP8
    pool = 3485952          # 13,617 pages of 256 rows, the start line of the reference box's run; None: not published
    lanes = 16
    info_hits = []
    counted = []
    bodies = []
    aborts = []
    closed_at = {}
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        out = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def refused(self, path):
        if path == "/health":
            return False
        if self.headers.get("Authorization") == f"Bearer {KEY}":
            return False
        self._json(401, {"error": {"message": "invalid API key", "type": "authentication_error"}})
        return True

    def do_GET(self):
        path = self.path.split("?")[0]
        if self.refused(path):
            return
        if path == "/metrics":
            lines = [f"tensorfold:lanes {FakeTensorFold.lanes}", "tensorfold:requests_running 0"]
            if FakeTensorFold.pool is not None:
                lines += ["# TYPE tensorfold:kv_pool_capacity_tokens gauge",
                          f'tensorfold:kv_pool_capacity_tokens{{pool="main"}} {FakeTensorFold.pool}',
                          'tensorfold:kv_pool_available_tokens{pool="main"} 1000']
            out = ("\n".join(lines) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        elif path == "/v1/models":
            self._json(200, {"object": "list", "data": [{"id": FakeTensorFold.served, "object": "model",
                                                        "owned_by": "tensorfold", "context_length": WINDOW,
                                                        "max_model_len": WINDOW}]})
        elif path in ("/server_info", "/get_server_info"):
            with FakeTensorFold.lock:
                FakeTensorFold.info_hits.append(path)
            self._json(404, {"error": {"message": "not found"}})
        else:
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        path = self.path.split("?")[0]
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.refused(path):
            return
        if path == "/abort_request":
            with FakeTensorFold.lock:
                FakeTensorFold.aborts.append(raw)
            self._json(404, {"error": {"message": "not found"}})
            return
        body = json.loads(raw)
        if path == "/tokenize":
            # vLLM's /tokenize: the messages rendered (here a word a token), or a prompt
            text = " ".join(m.get("content") for m in body.get("messages") or () if isinstance(m.get("content"), str))
            n = len((text or body.get("prompt") or "").split())
            with FakeTensorFold.lock:
                FakeTensorFold.counted.append(("messages" in body, n))
            self._json(200, {"count": n, "max_model_len": WINDOW, "tokens": []})
            return
        with FakeTensorFold.lock:
            FakeTensorFold.bodies.append(body)
        prompt = body["messages"][0]["content"]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.flush()
        n = 200 if prompt.startswith("slow") else 2
        try:
            for i in range(n):
                ev = {"id": "chatcmpl-0123456789abcdef", "object": "chat.completion.chunk",
                      "model": FakeTensorFold.served, "choices": [{"index": 0, "delta": {"content": f"t{i} "}}]}
                self.wfile.write(b"data: " + json.dumps(ev).encode() + b"\n\n")
                self.wfile.flush()
                if n > 2:
                    r, _, _ = select.select([self.connection], [], [], 0.05)
                    if r and not self.connection.recv(1, socket.MSG_PEEK):
                        raise OSError("the client is gone")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except OSError:
            with FakeTensorFold.lock:
                FakeTensorFold.closed_at[prompt] = time.time()


class ThePureParts(unittest.TestCase):
    """What needs no engine: its pool read off its page, its effort, its sampling, System One, the pair's readers."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.mod = load_proxy("kproxy_tensorfold_pure")

    def setUp(self):
        self.mod._SERVED.update(names=(QWEN4_FP8,), engine="tensorfold", ts=time.time())

    def rows(self, window=WINDOW):
        return [{"id": QWEN4_FP8, "owned_by": "tensorfold", "max_model_len": window}]

    def test_its_pool_is_its_page_pool_and_never_less_than_one_window(self):
        page = 'tensorfold:lanes 16\ntensorfold:kv_pool_capacity_tokens{pool="main"} 3485952\n'
        self.assertEqual(self.mod.tensorfold_pool_facts(page, self.rows()), (3485952, WINDOW))
        small = 'tensorfold:kv_pool_capacity_tokens{pool="main"} 4096\n'
        self.assertEqual(self.mod.tensorfold_pool_facts(small, self.rows()), (WINDOW, WINDOW))

    def test_without_a_pool_published_a_window_for_each_lane(self):
        self.assertEqual(self.mod.tensorfold_pool_facts("tensorfold:lanes 16\n", self.rows()), (16 * WINDOW, WINDOW))
        self.assertEqual(self.mod.tensorfold_pool_facts("", self.rows()), (WINDOW, WINDOW))
        # another pool's label, a zero pool, and lanes past reason are no measure
        self.assertEqual(self.mod.tensorfold_pool_facts('tensorfold:kv_pool_capacity_tokens{pool="draft"} 9\n'
                                                        'tensorfold:lanes 999999\n', self.rows()), (WINDOW, WINDOW))

    def test_closing_is_its_abort(self):
        self.assertIn("tensorfold", self.mod.CLOSE_ABORTS)

    def effort(self, body, names=(QWEN4_FP8,)):
        self.mod._SERVED.update(names=names, engine="tensorfold")
        raw = json.dumps(body).encode()
        out, level = self.mod.qwen4_effort(raw, CHAT)
        if level is None:
            return (json.loads(out) if out != raw else None), None
        return json.loads(out), level           # a level already in its place comes back as it was: that is a body too

    def test_every_level_reaches_tensorfold_as_one_it_and_the_template_take(self):
        # TensorFold's own levels (fields.zig): none, minimal, low, medium, high, xhigh, max; the template's: xhigh, high,
        # low and off. The box's mapping, written at the top, where TensorFold reads first.
        want = {"none": "none", "off": "none", "minimal": "low", "low": "low", "medium": "high", "high": "high",
                "xhigh": "xhigh", "max": "xhigh", "ultra": "xhigh"}
        for names in ((QWEN4_FP8,), (CYBER,)):
            for level, said in want.items():
                for where in ("top", "kwargs"):
                    with self.subTest(names=names, level=level, where=where):
                        body = {"model": names[0], "messages": []}
                        if where == "top":
                            body["reasoning_effort"] = level
                        else:
                            body["chat_template_kwargs"] = {"reasoning_effort": level}
                        out, got = self.effort(body, names)
                        self.assertEqual(got, level)
                        self.assertEqual(out["reasoning_effort"], said)
                        self.assertNotIn("reasoning_effort", out.get("chat_template_kwargs") or {})
                        if said == "none":
                            self.assertIs(out["chat_template_kwargs"]["enable_thinking"], False)
                        elif where == "top":
                            self.assertNotIn("chat_template_kwargs", out)

    def test_the_top_level_wins_there_as_tensorfold_reads_it(self):
        out, level = self.effort({"messages": [], "reasoning_effort": "low",
                                  "chat_template_kwargs": {"reasoning_effort": "ultra"}})
        self.assertEqual((level, out["reasoning_effort"], out["chat_template_kwargs"]), ("low", "low", {}))

    def test_a_level_beside_enable_thinking_false_goes_since_the_template_refuses_the_two(self):
        for level in ("high", "medium", "xhigh"):
            with self.subTest(level=level):
                out, _ = self.effort({"messages": [], "reasoning_effort": level,
                                      "chat_template_kwargs": {"enable_thinking": False}})
                self.assertNotIn("reasoning_effort", out)
                self.assertEqual(out["chat_template_kwargs"], {"enable_thinking": False})

    def test_an_off_level_wins_over_the_requests_enable_thinking(self):
        out, _ = self.effort({"messages": [], "chat_template_kwargs": {"reasoning_effort": "off", "enable_thinking": True}})
        self.assertEqual((out["reasoning_effort"], out["chat_template_kwargs"]), ("none", {"enable_thinking": False}))

    def test_another_lane_route_or_shape_goes_as_it_came(self):
        body = {"messages": [], "reasoning_effort": "off"}
        self.assertEqual(self.effort(body, ("some-other-model",)), (None, None))
        self.mod._SERVED.update(names=(QWEN4_FP8,), engine="tensorfold")
        raw = json.dumps(body).encode()
        for path in ("/v1/completions", "/v1/messages", "/v1/responses"):
            with self.subTest(path=path):
                self.assertEqual(self.mod.qwen4_effort(raw, path), (raw, None))
        for odd in ({"messages": [], "reasoning_effort": "turbo"}, {"messages": [], "reasoning_effort": 3},
                    {"messages": [], "reasoning_effort": "off", "chat_template_kwargs": "x"}):
            with self.subTest(odd=odd):
                self.assertEqual(self.effort(odd), (None, None))

    def test_on_sglang_the_qwen4_lane_keeps_its_own_form(self):
        self.mod._SERVED.update(names=("qwen4-35b-a3b",), engine="sglang")
        out, _ = self.mod.qwen4_effort(json.dumps({"messages": [], "reasoning_effort": "off"}).encode(), CHAT)
        out = json.loads(out)
        self.assertNotIn("reasoning_effort", out)
        self.assertEqual(out["chat_template_kwargs"], {"enable_thinking": False, "reasoning_effort": "off"})

    def test_what_the_journal_says_each_level_becomes_is_what_was_written(self):
        self.mod._SERVED.update(engine="tensorfold")
        self.assertEqual([self.mod.qwen4_written(x) for x in ("off", "none", "medium", "ultra")],
                         ["none", "none", "high", "xhigh"])
        self.mod._SERVED.update(engine="sglang")
        self.assertEqual([self.mod.qwen4_written(x) for x in ("off", "none")], ["off", "off"])

    def test_their_sampling_is_their_units_with_or_without_the_reasoning(self):
        for names in ((QWEN4_FP8,), (CYBER,)):
            with self.subTest(names=names):
                self.mod._SERVED.update(names=names, engine="tensorfold")
                raw = json.dumps({"messages": [], "chat_template_kwargs": {"enable_thinking": False}}).encode()
                self.assertEqual(self.mod.qwen4_sampling(raw, CHAT), (raw, False))
        # and the SGLang Qwen4 lane still gets the card's set
        self.mod._SERVED.update(names=("qwen4-35b-a3b",), engine="sglang")
        out, filled = self.mod.qwen4_sampling(
            json.dumps({"messages": [], "chat_template_kwargs": {"enable_thinking": False}}).encode(), CHAT)
        self.assertTrue(filled)

    def test_both_lanes_are_qwen4_lanes_and_lanes_of_the_pair(self):
        self.assertTrue(self.mod.qwen4_lane((QWEN4_FP8,)))
        self.assertTrue(self.mod.qwen4_lane((CYBER,)))
        self.assertFalse(self.mod.qwen4_lane(("cyber-frost-35b",)))
        self.assertLessEqual({QWEN4_FP8, CYBER}, self.mod.LANE_NAMES)

    def test_the_anthropic_thinking_display_goes_as_it_came(self):
        self.mod._SERVED.update(engine="tensorfold")
        raw = json.dumps({"model": QWEN4_FP8, "max_tokens": 9, "messages": [],
                          "thinking": {"type": "enabled", "budget_tokens": 4, "display": "updates"}}).encode()
        self.assertEqual(self.mod.thinking_display(raw, "/v1/messages"), (raw, False))

    def test_system_one_is_refused_on_both_lanes(self):
        saved = self.mod.served_models
        self.addCleanup(setattr, self.mod, "served_models", saved)
        for served in (QWEN4_FP8, CYBER):
            self.mod.served_models = lambda s=served: (s,)
            self.mod._SERVED.update(names=(served,), engine="tensorfold")
            for asked in ("jev-latest", served):
                with self.subTest(served=served, asked=asked):
                    with self.assertRaises(self.mod.SystemOneUsage) as e:
                        self.mod.systemone_model(asked)
                    self.assertIn(f"this box serves {served} on TensorFold now", str(e.exception))

    # the command a TensorFold lane's unit runs (systemd/qwen38-qwen4-35b-fp8.service.template), as /proc says it
    CMD = ("/usr/bin/docker run --rm --name qwen38-qwen4-35b-fp8 --gpus all --memory 110g --network host "
           "--mount type=bind,source=/h/.config/qwen38/qwen4-35b-fp8-view/model,"
           "target=/model/models--Qwen--Qwen4-35B-A3B-FP8/snapshots/aeea6b313e3ce2b4df043194bcb0aa3a5a25ec9c,readonly "
           "--entrypoint tensorfold-native ghcr.io/hasso5703/tensorfold-miaai@sha256:" + "0" * 64 + " "
           "serve /model/models--Qwen--Qwen4-35B-A3B-FP8/snapshots/aeea6b313e3ce2b4df043194bcb0aa3a5a25ec9c "
           "--name qwen4-35b-a3b-fp8 --host 127.0.0.1 --port 30000 --context 524288 --kv-cache fp8 --parallel 16 "
           "--drafter /drafter/models--RadixArk--Qwen4-35B-A3B-Dflash2/snapshots/cb9d9b21871526620506c9a6fb4d3f5ffff1bdc7 "
           "--api-key-file /run/alzeo/api-key")

    def test_the_pair_reads_its_name_slots_and_checkpoint_in_tensorfolds_words(self):
        texts = [self.CMD]
        self.assertEqual(self.mod.names_in(texts), frozenset({QWEN4_FP8}))   # docker's --name is the container's
        self.assertEqual(self.mod.slots_in(texts), 16)
        self.assertEqual(self.mod.revision_in(texts), "aeea6b313e3ce2b4df043194bcb0aa3a5a25ec9c")
        # without tensorfold-native, none of its words is read
        other = self.CMD.replace("--entrypoint tensorfold-native ", "")
        self.assertEqual((self.mod.names_in([other]), self.mod.slots_in([other]), self.mod.revision_in([other])),
                         (frozenset(), None, None))


class TheLane(unittest.TestCase):
    """The proxy in front of the fake engine."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeTensorFold)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ["UPSTREAM"] = f"http://127.0.0.1:{cls.engine.server_port}"
        for k in ("QWEN38_CLIENT_KEYS_FILE", "QWEN38_UPSTREAM_API_KEY", "PROXY_HOLD_UNITS",
                  "PROMPT_CEILING_TOKENS", "FLASH_PROMPT_CEILING_TOKENS"):
            os.environ.pop(k, None)
        cls.mod = load_proxy("kproxy_tensorfold_lane")
        cls.mod._api_key = lambda: KEY
        cls.lines = []
        cls.mod.log = lambda msg: cls.lines.append(f"[proxy] {msg}")
        cls.err = redirect_stderr(io.StringIO())
        cls.err.__enter__()
        cls.proxy = cls.mod.Server(("127.0.0.1", 0), cls.mod.H)
        threading.Thread(target=cls.proxy.serve_forever, daemon=True).start()
        cls.port = cls.proxy.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.err.__exit__(None, None, None)
        cls.proxy.shutdown()
        cls.proxy.server_close()
        cls.engine.shutdown()
        cls.engine.server_close()

    def setUp(self):
        FakeTensorFold.served, FakeTensorFold.pool, FakeTensorFold.lanes = QWEN4_FP8, 3485952, 16
        with FakeTensorFold.lock:
            for x in (FakeTensorFold.info_hits, FakeTensorFold.counted, FakeTensorFold.bodies, FakeTensorFold.aborts):
                x.clear()
            FakeTensorFold.closed_at.clear()
        self.mod.FLASH_PROMPT_CEILING_TOKENS = 0
        self.mod.invalidate_pool()

    def post(self, body, read_all=True):
        raw = json.dumps(body).encode()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=30)
        s.sendall(f"POST {CHAT} HTTP/1.1\r\nHost: p\r\nAuthorization: Bearer {KEY}\r\n"
                  f"Content-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n".encode() + raw)
        if not read_all:
            return s
        s.settimeout(30)
        got = b""
        while True:
            c = s.recv(65536)
            if not c:
                break
            got += c
        s.close()
        return got

    def test_its_pool_and_window_are_read_off_its_metrics_and_models_with_the_key(self):
        pool = self.mod.pool_tokens()
        self.assertEqual((pool, self.mod._POOL["window"]), (3485952, WINDOW))
        self.assertEqual((self.mod._SERVED["names"], self.mod._SERVED["engine"]), ((QWEN4_FP8,), "tensorfold"))
        self.assertFalse(self.mod.wedge_possible(pool))
        # SGLang's routes asked once, both 404, then never again for this engine
        self.mod._POOL.update(ts=0.0)
        self.mod.pool_tokens()
        self.assertEqual(FakeTensorFold.info_hits, ["/server_info", "/get_server_info"])

    def test_a_long_prompt_is_counted_by_its_tokenize_and_judged_by_that_count(self):
        # one lane, no pool published: the pool is one window, and a prompt the bytes' average nominates is counted
        FakeTensorFold.pool, FakeTensorFold.lanes = None, 1
        limit = int(WINDOW * (1.0 - self.mod.OVERSIZE_MARGIN_FRAC))
        # 2 MB of 400,000 words: past the limit by its bytes, under it by the engine's count, relayed
        got = self.post({"model": QWEN4_FP8, "stream": True, "messages": [{"role": "user", "content": "word " * 400000}]})
        self.assertTrue(got.startswith(b"HTTP/1.1 200"), got[:200])
        self.assertIn(b"[DONE]", got)
        self.assertEqual(FakeTensorFold.counted, [(True, 400000)])
        # 600,000 words: past it by the count, refused as a context overflow the clients recognise
        got = self.post({"model": QWEN4_FP8, "stream": True, "messages": [{"role": "user", "content": "word " * 600000}]})
        self.assertTrue(got.startswith(b"HTTP/1.1 400"), got[:200])
        self.assertIn(b"context_length_exceeded", got)
        self.assertIn(b"600000 prompt tokens (counted by the engine)", got)
        self.assertEqual(len(FakeTensorFold.bodies), 1)
        self.assertLess(limit, 600000)

    def test_a_client_that_leaves_ends_the_generation_by_closing_never_by_an_abort_route(self):
        s = self.post({"model": QWEN4_FP8, "stream": True, "messages": [{"role": "user", "content": "slow essay"}]},
                      read_all=False)
        s.settimeout(10)
        s.recv(4096)
        t0 = time.time()
        s.close()
        end = time.time() + 5
        while time.time() < end and "slow essay" not in FakeTensorFold.closed_at:
            time.sleep(0.05)
        self.assertIn("slow essay", FakeTensorFold.closed_at, "the engine never saw its connection close")
        self.assertLess(FakeTensorFold.closed_at["slow essay"] - t0, 2.0)
        self.assertEqual(FakeTensorFold.aborts, [])
        # the proxy logs that line from its own thread, after the engine saw the close: under load (CI runs
        # several suites side by side) it can land after the assert read self.lines, and the test failed at
        # random there (12/12, v1.66.2's CI) ; wait for it, like the engine's close above, not an immediate read
        end = time.time() + 5
        while time.time() < end and "closing the upstream: TensorFold stops what it generates" not in "\n".join(self.lines):
            time.sleep(0.05)
        self.assertIn("closing the upstream: TensorFold stops what it generates", "\n".join(self.lines))

    def test_an_off_level_reaches_it_as_none(self):
        FakeTensorFold.served = CYBER
        got = self.post({"model": CYBER, "stream": True, "reasoning_effort": "off",
                         "messages": [{"role": "user", "content": "hi"}]})
        self.assertTrue(got.startswith(b"HTTP/1.1 200"), got[:200])
        sent = FakeTensorFold.bodies[-1]
        self.assertEqual((sent["reasoning_effort"], sent["chat_template_kwargs"]), ("none", {"enable_thinking": False}))
        for k in ("temperature", "top_p", "presence_penalty"):
            self.assertNotIn(k, sent)


if __name__ == "__main__":
    unittest.main()

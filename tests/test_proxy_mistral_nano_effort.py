#!/usr/bin/env python3
"""The Mistral 5 Nano lane (2026-12-20): its engine is Mistral's own fork of vLLM, which reads a chat request's reasoning
effort at its top (its entrypoints/openai/chat_completion/protocol.py, a ReasoningEffort of none, minimal, low, medium,
high, xhigh or max) and hands chat_template_kwargs to tekken's apply_chat_template as it came (its renderers/mistral.py,
with renderers/params.py's get_apply_chat_template_kwargs), where an unknown keyword is refused. So the level where every
lane of this box carries it, in chat_template_kwargs, is a 400 on this engine, and the proxy moves it to the top, as it
does on ds4-dfm-rs (ds4_effort). What the model's tekken.json settings allow is low, high and max alone, mistral_common
refusing the rest (its protocol/instruct/validator.py), so the reasoning cannot be switched off: the recipe says so,
"Reasoning cannot be switched off", and its checks.py expects a 400 for none. The house's levels therefore land on those
three, none and minimal on the lowest of them, and a name of neither on the model's own default, high; what the client put
at the top itself goes as it came, and the engine's 400 says what the model does not take. Any other lane, route or shape,
any doubt: the body as it came. The same fork refuses the PRESENCE of both chat_template and chat_template_kwargs before
it reads anything (validate_request_params, vllm/tokenizers/mistral.py:177 at our pin), so the second pass here takes the
keys away once their meaning has been read: vllm#75417, with vllm#75632 open as a draft to do the same in the engine."""
import http.server
import io
import json
import os
import socket
import sys
import threading
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_proxy_vllm_lane import KEY, FakeVllm, _keep_env, load_proxy  # noqa: E402

M5N = "mistral-5-nano"
CHAT = "/v1/chat/completions"


class TheTranslation(unittest.TestCase):
    """mistral_nano_effort alone: what each level becomes, and what it leaves alone."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.mod = load_proxy("kproxy_m5n_effort_pure")

    def setUp(self):
        self.mod._SERVED.update(names=(M5N,), engine="vllm", ts=time.time())

    def go(self, body, path=CHAT):
        raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
        out, level = self.mod.mistral_nano_effort(raw, path)
        if level is None:
            return (json.loads(out) if out != raw else None), None
        return json.loads(out), level

    def test_every_level_a_client_sends_reaches_the_top_as_one_the_model_takes(self):
        want = {"none": "low", "minimal": "low", "low": "low", "medium": "high", "high": "high",
                "xhigh": "max", "max": "max", "turbo": "high", "lean": "high"}
        for level, sent_level in want.items():
            with self.subTest(level=level):
                body = {"model": M5N, "messages": [{"role": "user", "content": "hi"}],
                        "chat_template_kwargs": {"reasoning_effort": level}}
                sent, got = self.go(body)
                self.assertIsNotNone(sent, f"{level} left the proxy untouched")
                self.assertEqual(got, level if sent_level == level else f"{level} as {sent_level}")
                self.assertEqual(sent["reasoning_effort"], sent_level)
                self.assertNotIn("chat_template_kwargs", sent)
                self.assertIn(sent_level, ("low", "high", "max"))

    def test_a_level_at_the_top_goes_as_it_came_whatever_it_names(self):
        # the client's own ask: the fork reads it there, and its 400 says what the model does not take (none among them)
        for level in ("low", "high", "max", "none", "lean"):
            with self.subTest(level=level):
                self.assertEqual(self.go({"model": M5N, "messages": [], "reasoning_effort": level}), (None, None))

    def test_a_block_that_held_a_second_keyword_keeps_it(self):
        # the effort pass moves the level and only the level; what is left of the block is the next pass's to take,
        # which the engine refuses by presence (mistral_nano_template, below)
        sent, got = self.go({"model": M5N, "messages": [],
                             "chat_template_kwargs": {"reasoning_effort": "medium", "max_tokens": 4}})
        self.assertEqual(got, "medium as high")
        self.assertEqual(sent["reasoning_effort"], "high")
        self.assertEqual(sent["chat_template_kwargs"], {"max_tokens": 4})

    def test_the_clients_own_top_level_stays_and_the_copy_goes(self):
        sent, got = self.go({"model": M5N, "reasoning_effort": "low", "messages": [],
                             "chat_template_kwargs": {"reasoning_effort": "max"}})
        self.assertEqual(got, "low")
        self.assertEqual(sent["reasoning_effort"], "low")
        self.assertNotIn("chat_template_kwargs", sent)

    def test_another_lane_route_or_shape_goes_as_it_came(self):
        # another lane's request: it names its own model, and what the engine serves names no Mistral lane either
        body = {"model": "qwen3.8-flash-next-fp4", "messages": [], "chat_template_kwargs": {"reasoning_effort": "medium"}}
        for names in (("qwen3.8-27b",), ("deepseek-v4.1-flash",), ("mistral-multimodal-embed-1b",)):
            with self.subTest(names=names):
                self.mod._SERVED.update(names=names)
                out, level = self.mod.mistral_nano_effort(json.dumps(body).encode(), CHAT)
                self.assertIsNone(level)
                self.assertEqual(json.loads(out), body)
        self.mod._SERVED.update(names=(M5N,), engine="vllm")

    def test_a_stale_read_of_what_the_engine_serves_still_relayes_the_level(self):
        # the names are read off /v1/models and kept 600 s, and one failed read leaves them empty with the pool kept
        # (found in review, 2026-10-14, read at route_model_name). Empty names must not be what lets chat_template
        # through to the one engine that refuses it by its presence, so the request's own name answers when there are
        # none. Names of another lane that ARE known decide against it (test_another_lane_route_or_shape_goes_as_it_came
        # and the template pass's twin): route_model_name renames such a request to what is served, and the other
        # lanes read these keys. A switch's stale names are follow_engine_restarts's to drop, not this fallback's.
        body = {"model": M5N, "messages": [], "chat_template_kwargs": {"reasoning_effort": "xhigh"}}
        for names in ((), None, []):
            with self.subTest(names=names):
                self.mod._SERVED.update(names=names)
                out, level = self.mod.mistral_nano_effort(json.dumps(body).encode(), CHAT)
                self.assertEqual(level, "xhigh as max")
                self.assertEqual(json.loads(out)["reasoning_effort"], "max")
        for names in (("qwen3.8-27b",), ("deepseek-v4.1-flash",)):
            with self.subTest(names=names, request="names this lane while another is served"):
                self.mod._SERVED.update(names=names)
                out, level = self.mod.mistral_nano_effort(json.dumps(body).encode(), CHAT)
                self.assertIsNone(level)
                self.assertEqual(json.loads(out), body)
        self.mod._SERVED.update(names=(M5N,), engine="vllm")
        for path in ("/v1/completions", "/v1/messages", "/v1/responses", "/generate"):
            with self.subTest(path=path):
                self.assertEqual(self.go(body, path), (None, None))
        for body in ({"model": M5N, "messages": []},                  # nothing asked
                     {"model": M5N, "messages": [], "chat_template_kwargs": "x"},
                     {"model": M5N, "messages": [], "chat_template_kwargs": {}},
                     {"model": M5N, "messages": [], "chat_template_kwargs": {"enable_thinking": "yes"}},
                     {"model": M5N, "messages": [], "chat_template_kwargs": {"reasoning_effort": 3}}):
            with self.subTest(body=body):
                self.assertEqual(self.go(body), (None, None))
        for raw in (b"not json", b"[1]", b'{"chat_template_kwargs": {"reasoning_effort": "low"}'):
            with self.subTest(raw=raw):
                out, level = self.mod.mistral_nano_effort(raw, CHAT)
                self.assertIsNone(level)
                self.assertEqual(out, raw)

    # the switch alone is how a client that knows no other door asks for less reasoning. The model cannot stop
    # reasoning (the recipe's words, and checks.py expects a 400 for none), so its lowest level is the answer;
    # vllm#75632, the upstream patch for #75417, maps enable_thinking the same way.
    def test_the_switch_on_its_own_becomes_a_level(self):
        for switch, want in ((False, "low"), (True, "high")):
            with self.subTest(enable_thinking=switch):
                sent, got = self.go({"model": M5N, "messages": [],
                                     "chat_template_kwargs": {"enable_thinking": switch}})
                self.assertEqual(got, f"enable_thinking={switch} as {want}")
                self.assertEqual(sent["reasoning_effort"], want)
                self.assertNotIn("chat_template_kwargs", sent)


class TheTemplateKeysTheEngineCannotRead(unittest.TestCase):
    """The same file's validate_request_params (vllm/tokenizers/mistral.py:177 at our pin) refuses the PRESENCE of
    chat_template and chat_template_kwargs, an empty object included, before anything is read: "chat_template is not
    supported for Mistral tokenizers", parameter=chat_template. A client that sends one on every request, which is
    what opencode does with its variants and what the SDKs do with the template, therefore 400s on this lane and
    nowhere else on the box. Upstream knows (vllm#75417, 2026-12-18, against a NemoChonk preview checkpoint) and has
    a draft fix (vllm#75632) that is unmerged and CPU-tested only, so until a fork carries it the keys come off here,
    once the level and the switch have been read by mistral_nano_effort."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.mod = load_proxy("kproxy_m5n_template_pure")

    def setUp(self):
        self.mod._SERVED.update(names=(M5N,), engine="vllm", ts=time.time())

    def go(self, body, path=CHAT):
        raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
        out, gone = self.mod.mistral_nano_template(raw, path)
        if gone is None:
            return (json.loads(out) if out != raw else None), None
        return json.loads(out), gone

    def test_either_key_alone_goes(self):
        for key, value in (("chat_template_kwargs", {}), ("chat_template_kwargs", {"add_generation_prompt": True}),
                           ("chat_template", "{{ messages }}")):
            with self.subTest(key=key):
                sent, gone = self.go({"model": M5N, "messages": [], key: value})
                self.assertIn(key, gone)
                self.assertNotIn(key, sent)

    def test_both_at_once_is_said_as_both(self):
        sent, gone = self.go({"model": M5N, "messages": [], "chat_template": "x",
                              "chat_template_kwargs": {"enable_thinking": True}})
        self.assertEqual(gone, "chat_template+chat_template_kwargs")
        self.assertNotIn("chat_template", sent)
        self.assertNotIn("chat_template_kwargs", sent)

    # the two passes in the order the proxy runs them: one opencode request, one clean line out
    def test_what_a_variant_sends_leaves_with_its_level_at_the_top(self):
        raw = json.dumps({"model": M5N, "messages": [{"role": "user", "content": "hi"}],
                          "chat_template_kwargs": {"reasoning_effort": "max"}}).encode()
        first, level = self.mod.mistral_nano_effort(raw, CHAT)
        second, gone = self.mod.mistral_nano_template(first, CHAT)
        self.assertEqual(level, "max")
        self.assertIsNone(gone)                      # the effort pass already took the emptied block away
        out = json.loads(second)
        self.assertEqual(out["reasoning_effort"], "max")
        self.assertNotIn("chat_template_kwargs", out)

    def test_nothing_else_about_the_request_moves(self):
        body = {"model": M5N, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 8,
                "temperature": 0.6, "tools": [{"type": "function"}], "chat_template_kwargs": {}}
        sent, _ = self.go(body)
        self.assertEqual({k: v for k, v in sent.items() if k != "chat_template_kwargs"},
                         {k: v for k, v in body.items() if k != "chat_template_kwargs"})

    def test_another_lane_or_route_keeps_its_keys(self):
        body = {"model": M5N, "messages": [], "chat_template_kwargs": {}}
        for names in (("qwen3.8-27b",), ("deepseek-v4.1-flash",), ("mistral-multimodal-embed-1b",)):
            with self.subTest(names=names):
                self.mod._SERVED.update(names=names)
                out, gone = self.mod.mistral_nano_template(json.dumps(body).encode(), CHAT)
                self.assertIsNone(gone)
                self.assertEqual(json.loads(out), body)
        self.mod._SERVED.update(names=(M5N,), engine="vllm")
        for path in ("/v1/completions", "/v1/messages", "/v1/responses", "/generate"):
            with self.subTest(path=path):
                self.assertEqual(self.go(body, path), (None, None))

    def test_a_request_that_sends_neither_costs_no_parse(self):
        raw = b'{"model": "mistral-5-nano", "messages": [{"role": "user", "content": "hi"}]}'
        self.assertIs(self.mod.mistral_nano_template(raw, CHAT)[0], raw)


class WhenTheProxyHoldsNoNames(unittest.TestCase):
    """The names are read off /v1/models and kept 600 s, and one failed read leaves them empty while the rest is kept
    (found in review, 2026-10-14, read at route_model_name). An empty list must not be what lets chat_template through
    to the one engine that refuses it by its presence: the request's own model name stands in, and only then. Known
    names of another lane decide against it (the two tests above): route_model_name renames such a request to what is
    served, and the other lanes read these keys."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.mod = load_proxy("kproxy_m5n_no_names")

    def setUp(self):
        self.mod._SERVED.update(names=(), engine="vllm", ts=time.time())

    def both(self, body, path=CHAT):
        raw = json.dumps(body).encode()
        first, level = self.mod.mistral_nano_effort(raw, path)
        second, gone = self.mod.mistral_nano_template(first, path)
        return json.loads(second), level, gone

    def test_a_request_that_names_the_lane_is_read_as_the_lane(self):
        for model in (M5N, "nemochonk-nano", "mistralai/NemoChonk-Nano-95B-A7B-Preview", "Mistral-5-Nano",
                      "MISTRALAI/NEMOCHONK-NANO-95B-A7B-PREVIEW"):
            for names in ((), None, []):
                with self.subTest(model=model, names=names):
                    self.mod._SERVED.update(names=names)
                    sent, level, gone = self.both({"model": model, "messages": [], "chat_template": "{{ m }}",
                                                   "chat_template_kwargs": {"reasoning_effort": "max"}})
                    self.assertEqual(level, "max")
                    self.assertEqual(sent["reasoning_effort"], "max")
                    self.assertEqual(gone, "chat_template")     # the block went with its level; the template key is left
                    self.assertNotIn("chat_template", sent)
                    self.assertNotIn("chat_template_kwargs", sent)

    def test_a_request_that_names_another_model_goes_as_it_came(self):
        body = {"model": "qwen3.8-27b", "messages": [], "chat_template": "{{ m }}",
                "chat_template_kwargs": {"reasoning_effort": "medium"}}
        sent, level, gone = self.both(body)
        self.assertEqual((level, gone), (None, None))
        self.assertEqual(sent, body)

    def test_a_request_that_names_no_model_goes_as_it_came(self):
        for model in (None, "", 7, ["mistral-5-nano"]):
            with self.subTest(model=model):
                body = {"messages": [], "chat_template_kwargs": {"reasoning_effort": "medium"}}
                if model is not None:
                    body["model"] = model
                sent, level, gone = self.both(body)
                self.assertEqual((level, gone), (None, None))
                self.assertEqual(sent, body)

    def test_the_route_is_still_the_one_the_fork_refuses_it_on(self):
        body = {"model": M5N, "messages": [], "chat_template_kwargs": {"reasoning_effort": "medium"}}
        for path in ("/v1/completions", "/v1/messages", "/v1/responses", "/generate"):
            with self.subTest(path=path):
                self.assertEqual(self.both(body, path), (body, None, None))

    def test_a_body_that_is_not_an_object_is_never_a_crash(self):
        # a list that holds the key's name, with the names known and with them gone
        for names in ((M5N,), ()):
            for raw in (b'["chat_template_kwargs"]', b'"chat_template_kwargs"', b'[{"chat_template": 1}]', b'7'):
                with self.subTest(names=names, raw=raw):
                    self.mod._SERVED.update(names=names)
                    self.assertEqual(self.mod.mistral_nano_effort(raw, CHAT), (raw, None))
                    self.assertEqual(self.mod.mistral_nano_template(raw, CHAT), (raw, None))

    def test_known_names_decide_against_the_requests_own(self):
        # the lane is up: a client that names another model is still this lane's request (route_model_name renames it)
        self.mod._SERVED.update(names=(M5N,))
        sent, level, gone = self.both({"model": "qwen3.8-27b", "messages": [],
                                       "chat_template_kwargs": {"reasoning_effort": "low"}})
        self.assertEqual(level, "low")
        self.assertNotIn("chat_template_kwargs", sent)
        # ...and the capitals of a name the engine reports do not matter either
        self.mod._SERVED.update(names=("Mistral-5-Nano",))
        sent, level, gone = self.both({"model": "x", "messages": [], "chat_template_kwargs": {"reasoning_effort": "low"}})
        self.assertEqual(level, "low")


class ThroughTheProxy(unittest.TestCase):
    """A fake vLLM serving mistral-5-nano behind the real proxy: the level opencode's variants write reaches it at the
    top of the request, where the fork reads it, and never inside chat_template_kwargs, which its tekken template
    refuses; the move is said once in the proxy's journal."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeVllm)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", KEEPALIVE_S="0.4",
                          CLIENT_IO_S="5", PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.mod = load_proxy("kproxy_m5n_through")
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
        FakeVllm.served, FakeVllm.owner = "kolibri-1", "vllm"

    def setUp(self):
        FakeVllm.served, FakeVllm.owner = M5N, "vllm"
        with FakeVllm.lock:
            FakeVllm.bodies.clear()
        self.mod.invalidate_pool()
        self.mod.served_models()
        del self.lines[:]

    def post(self, body):
        raw = json.dumps(body).encode()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        s.sendall(f"POST {CHAT} HTTP/1.1\r\nHost: p\r\nAuthorization: Bearer {KEY}\r\n"
                  f"Content-Type: application/json\r\nContent-Length: {len(raw)}\r\n\r\n".encode() + raw)
        s.settimeout(20)
        got = b""
        while True:
            c = s.recv(65536)
            if not c:
                break
            got += c
        s.close()
        self.assertTrue(got.startswith(b"HTTP/1.1 200"), got[:300])
        return FakeVllm.bodies[-1]

    def test_a_variants_level_reaches_the_engine_at_the_top(self):
        # what opencode sends for this lane (clients/oc-mistral-5-nano.py, LEVELS), in the house's shape
        sent = self.post({"model": M5N, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}],
                          "chat_template_kwargs": {"reasoning_effort": "high"}})
        self.assertEqual(sent["reasoning_effort"], "high")
        self.assertNotIn("chat_template_kwargs", sent)
        self.assertTrue(any("relayed at the top of the request" in ln for ln in self.lines), self.lines[-5:])

    def test_the_move_is_said_once_however_often_the_level_comes(self):
        for _ in range(3):
            self.post({"model": M5N, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}],
                       "chat_template_kwargs": {"reasoning_effort": "low"}})
        said = [ln for ln in self.lines if "relayed at the top of the request" in ln]
        self.assertEqual(len(said), 1, self.lines[-8:])

    def test_a_level_of_the_boxes_names_asks_for_the_models_lowest(self):
        # pi's off (clients/pi-gen.py maps it itself, an SDK does not): none is not a thing this model does
        sent = self.post({"model": M5N, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}],
                          "chat_template_kwargs": {"reasoning_effort": "none"}})
        self.assertEqual(sent["reasoning_effort"], "low")
        self.assertNotIn("chat_template_kwargs", sent)

    def test_a_level_the_enum_does_not_know_is_the_models_default(self):
        # route_reasoning_effort put it in the block (SGLang's doors); tekken would refuse the block, so it comes back
        # at the top, as the model's own default
        sent = self.post({"model": M5N, "max_tokens": 8, "reasoning_effort": "lean",
                          "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(sent["reasoning_effort"], "high")
        self.assertNotIn("chat_template_kwargs", sent)

    # the case that made this a bug rather than a detail: a client that sends the block on every request, holding
    # something other than a level. The engine refuses the key by presence, so it has to leave.
    def test_a_client_that_always_sends_the_block_still_gets_an_answer(self):
        sent = self.post({"model": M5N, "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}],
                          "chat_template_kwargs": {"add_generation_prompt": True}, "chat_template": "{{ m }}"})
        self.assertNotIn("chat_template_kwargs", sent)
        self.assertNotIn("chat_template", sent)
        self.assertTrue(any("cannot read them" in ln or "refuses chat_template" in ln for ln in self.lines),
                        self.lines[-5:])


if __name__ == "__main__":
    unittest.main()

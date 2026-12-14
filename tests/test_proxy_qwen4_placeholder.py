#!/usr/bin/env python3
"""The Qwen4 35B-A3B lane on SGLang and the native placeholder spelled out in a message's text (2026-12-14).

sgl-project/sglang#57308: the engine's Qwen-VL processor decodes the prompt and counts the image placeholders
with its own regex, so the placeholder the chat template wrote and the same characters a message's text
carries are one text. A request that carries an image and whose text holds <|image_pad|> (the bare token, or
the whole <|vision_start|><|image_pad|><|vision_end|> an agent reads in SGLang's or Qwen's code) is refused:
"Prompt has 2 image placeholders but 1 image inputs were provided". A text-only request never runs the
processor, so it is fine, and the template's own placeholders are written after this proxy.

The fix: on the SGLang Qwen4 lane alone, when the request carries an image, escape the "<" of every
<|image_pad|> in the text with a zero-width space (U+200B) before the engine renders the template. The model
reads the same characters, the processor reads text. Every other lane, engine, route, body without an image,
or doubt goes as it came, byte for byte.
"""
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

QWEN4 = "qwen4-35b-a3b"
CHAT = "/v1/chat/completions"
MESSAGES = "/v1/messages"
PAD = "<|image_pad|>"
WRAP = "<|vision_start|><|image_pad|><|vision_end|>"
ESCAPED_PAD = "<\u200b|image_pad|>"

IMAGE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}
ANTHROPIC_IMAGE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}


def chat(text, image=True):
    content = [{"type": "text", "text": text}]
    if image:
        content.append(IMAGE)
    return {"model": QWEN4, "messages": [{"role": "user", "content": content}], "max_tokens": 8}


class TheEscape(unittest.TestCase):
    """escape_native_placeholder alone: what it changes, and everything it leaves alone."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.mod = load_proxy("kproxy_qwen4_placeholder_pure")

    def setUp(self):
        self.mod._SERVED.update(names=(QWEN4,), engine="sglang", ts=time.time())

    def go(self, body, path=CHAT):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.mod.escape_native_placeholder(raw, path)

    def test_an_image_and_the_native_placeholder_in_the_text_are_escaped(self):
        for text in (f"code: {PAD} is the token", f"the wrapper {WRAP}"):
            with self.subTest(text=text):
                raw = json.dumps(chat(text)).encode()
                out, n = self.go(raw)
                self.assertEqual(n, 1)
                self.assertIn(ESCAPED_PAD.encode(), out)
                self.assertNotIn(PAD.encode(), out)
                j = json.loads(out)
                self.assertIn(ESCAPED_PAD, j["messages"][0]["content"][0]["text"])
                self.assertEqual(j["model"], QWEN4)
                self.assertEqual(j["messages"][0]["content"][1], IMAGE)

    def test_the_anthropic_shape_is_escaped_too(self):
        raw = json.dumps({"model": QWEN4, "max_tokens": 8,
                          "system": [{"type": "text", "text": f"sys {PAD}"}],
                          "messages": [{"role": "user", "content": [{"type": "text", "text": f"user {PAD}"},
                                                                    ANTHROPIC_IMAGE]}]}).encode()
        out, n = self.go(raw, MESSAGES)
        self.assertEqual(n, 2)
        j = json.loads(out)
        self.assertEqual(j["system"][0]["text"], "sys " + ESCAPED_PAD)
        self.assertEqual(j["messages"][0]["content"][0]["text"], "user " + ESCAPED_PAD)
        self.assertEqual(j["messages"][0]["content"][1], ANTHROPIC_IMAGE)

    def test_every_occurrence_is_escaped(self):
        raw = json.dumps(chat(f"{PAD} and {PAD} and {WRAP}")).encode()
        out, n = self.go(raw)
        self.assertEqual(n, 3)
        self.assertEqual(out.count(ESCAPED_PAD.encode()), 3)
        self.assertNotIn(PAD.encode(), out)

    def test_a_video_pad_in_the_text_is_escaped_too(self):
        # Qwen4's video token is <|video_pad|>; the processor counts it like the image pad, so a
        # video request whose text carries it was refused the same way.
        raw = json.dumps({"model": QWEN4, "max_tokens": 8, "messages": [{"role": "user", "content": [
            {"type": "text", "text": "code: <|video_pad|>"},
            {"type": "video_url", "video_url": {"url": "data:video/mp4;base64,AAAA"}}]}]}).encode()
        out, n = self.go(raw)
        self.assertEqual(n, 1)
        self.assertIn("<\u200b|video_pad|>", json.loads(out)["messages"][0]["content"][0]["text"])

    def test_the_same_body_without_an_image_goes_as_it_came(self):
        raw = json.dumps(chat(f"code: {PAD}", image=False)).encode()
        self.assertEqual(self.go(raw), (raw, 0))

    def test_a_text_that_quotes_the_image_word_without_an_image_goes_as_it_came(self):
        raw = json.dumps(chat(f'code: {PAD} and "image_url"', image=False)).encode()
        self.assertEqual(self.go(raw), (raw, 0))

    def test_another_lane_engine_or_route_goes_as_it_came(self):
        raw = json.dumps(chat(f"code: {PAD}")).encode()
        for names, engine in ((("qwen3.8-27b",), "sglang"), (("qwen3.8-flash-next",), "sglang"),
                              (("qwen4-35b-a3b-fp8",), "tensorfold"), (("cyber-frost-35b-fp8",), "tensorfold"),
                              (("qwen4-35b-a3b",), "vllm"), (("qwen4-35b-a3b",), "llamacpp"),
                              ((), "")):
            with self.subTest(names=names, engine=engine):
                self.mod._SERVED.update(names=names, engine=engine)
                self.assertEqual(self.go(raw), (raw, 0))
        self.mod._SERVED.update(names=(QWEN4,), engine="sglang")
        for path in ("/v1/completions", "/generate", "/v1/embeddings"):
            with self.subTest(path=path):
                self.assertEqual(self.go(raw, path), (raw, 0))

    def test_a_body_that_is_not_json_or_has_no_placeholder_goes_as_it_came(self):
        raw = b'{"model": "qwen4-35b-a3b", "messages": [{"role": "user", "content": "<|image_pad|>"}'
        self.assertEqual(self.go(raw), (raw, 0))
        raw = json.dumps(chat("hi")).encode()
        self.assertEqual(self.go(raw), (raw, 0))


    def test_an_image_inside_a_tool_result_is_found(self):
        raw = json.dumps({"model": QWEN4, "max_tokens": 8,
                          "messages": [{"role": "user", "content": [
                              {"type": "tool_result", "tool_use_id": "t1", "content": [
                                  {"type": "text", "text": f"read {PAD}"}, ANTHROPIC_IMAGE]}]}]}).encode()
        out, n = self.go(raw, MESSAGES)
        self.assertEqual(n, 1)
        j = json.loads(out)
        self.assertEqual(j["messages"][0]["content"][0]["content"][0]["text"], "read " + ESCAPED_PAD)

    def test_a_tool_schema_that_says_image_is_not_an_image(self):
        raw = json.dumps({"model": QWEN4, "max_tokens": 8,
                          "messages": [{"role": "user", "content": f"code: {PAD}"}],
                          "tools": [{"type": "function", "function": {"name": "x", "parameters": {
                              "type": "object", "properties": {"kind": {"type": "image"}}}}}]}).encode()
        self.assertEqual(self.go(raw), (raw, 0))


    def test_a_responses_input_image_is_escaped(self):
        raw = json.dumps({"model": QWEN4, "max_output_tokens": 8, "input": [
            {"role": "user", "content": [
                {"type": "input_text", "text": f"code: {PAD}"},
                {"type": "input_image", "image_url": "data:image/png;base64,iVBORw0KGgo="}]}]}).encode()
        out, n = self.go(raw, "/v1/responses")
        self.assertEqual(n, 1)
        self.assertIn(ESCAPED_PAD, json.loads(out)["input"][0]["content"][0]["text"])

    def test_a_video_alone_is_escaped(self):
        raw = json.dumps({"model": QWEN4, "max_tokens": 8, "messages": [{"role": "user", "content": [
            {"type": "text", "text": f"code: {PAD}"},
            {"type": "video_url", "video_url": {"url": "data:video/mp4;base64,AAAA"}}]}]}).encode()
        out, n = self.go(raw)
        self.assertEqual(n, 1)
        self.assertIn(ESCAPED_PAD, json.loads(out)["messages"][0]["content"][0]["text"])

    def test_the_escaped_json_spelling_is_escaped_too(self):
        raw = ('{"model": "qwen4-35b-a3b", "max_tokens": 8, "messages": [{"role": "user", "content": ['
               '{"type": "text", "text": "code: \\u003c|vision_start|\\u003e\\u003c|image_pad|\\u003e\\u003c|vision_end|\\u003e"},'
               '{"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}]}').encode()
        out, n = self.go(raw)
        self.assertEqual(n, 1)
        self.assertIn(ESCAPED_PAD, json.loads(out)["messages"][0]["content"][0]["text"])


class ThroughTheProxy(unittest.TestCase):
    """A fake SGLang serving qwen4-35b-a3b behind the real proxy: the escaped body reaches it and the client
    gets 200; a lane that is not the SGLang Qwen4 one gets the very bytes it sent."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeVllm)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", KEEPALIVE_S="0.4",
                          CLIENT_IO_S="5", PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.mod = load_proxy("kproxy_qwen4_placeholder_through")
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
        FakeVllm.served, FakeVllm.owner = QWEN4, "sglang"
        with FakeVllm.lock:
            FakeVllm.bodies.clear()
        self.mod.invalidate_pool()
        self.mod.served_models()
        self.mod._native_escaped_logged._seen.clear()

    def test_a_cold_proxy_reads_the_lane_before_the_gate(self):
        # A fresh proxy, or one whose lane facts a switch dropped: the first request carrying media
        # and a native pad used to go unescaped, because the gate read _SERVED before _open filled it.
        self.mod._SERVED.update(names=(), engine="", window=0, ts=0.0)
        raw = json.dumps(chat(f"code: {PAD}")).encode()
        out, n = self.mod.escape_native_placeholder(raw, CHAT)
        self.assertEqual(n, 1)
        self.assertIn(ESCAPED_PAD.encode(), out)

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

    def test_the_escaped_placeholder_reaches_the_engine(self):
        sent = self.post(chat(f"code: {WRAP}. One word colour?"))
        self.assertIn(ESCAPED_PAD, sent["messages"][0]["content"][0]["text"])
        self.assertNotIn(PAD, sent["messages"][0]["content"][0]["text"])
        self.assertEqual(sent["messages"][0]["content"][1], IMAGE)
        self.assertTrue(any("sglang#57308" in ln for ln in self.lines), self.lines[-5:])

    def test_another_lane_gets_the_bytes_it_sent(self):
        FakeVllm.served, FakeVllm.owner = "qwen3.8-27b", "sglang"
        self.mod.invalidate_pool()
        self.mod.served_models()
        body = chat(f"code: {WRAP}")
        body["model"] = "qwen3.8-27b"
        sent = self.post(body)
        self.assertEqual(sent["messages"][0]["content"][0]["text"], f"code: {WRAP}")


if __name__ == "__main__":
    unittest.main()

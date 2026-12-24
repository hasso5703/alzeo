"""Mistral 5 Nano: a user message that ends on a word, a digit or a comma gets a final newline at the proxy (v1.70.2).

The preview's weights, at a very long context (most of the time around 500K tokens), continue the user's last sentence
when it ends without punctuation on a clause they can continue (", tout doit bien s'afficher" became " everything must
... everything everything everything"), instead of starting their turn with [THINK]: 12 of 20 replies collapsed on
Mistral's own API with the same request, 11 of 20 behind this proxy. The same request with a final newline, sent to the
engine's chat route, renders one token more and gives [THINK] at 1.0 instead of 0.23 (2026-12-24). The newline goes to
every user message of the conversation that ends so, its history too: the prompt the engine renders stays the same
from one turn to the next, and its prefix cache with it. Nothing else changes, on no other lane."""

import http.server
import io
import json
import os
import socket
import sys
import threading
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_proxy_vllm_lane import KEY, FakeVllm, _keep_env, load_proxy  # noqa: E402

NAME = "mistral-5-nano"
CHAT = "/v1/chat/completions"
OPEN = "les données lidar sont plus précises, quand je zoom, tout doit bien s'afficher"


class NanoTurnEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.proxy = load_proxy("kproxy_nano_turn_end")

    def setUp(self):
        self.proxy._SERVED.update(names=(NAME,), engine="vllm")

    def end(self, obj, path=CHAT):
        data = json.dumps(obj, ensure_ascii=False).encode()
        out, n = self.proxy.nano_turn_end(data, path)
        again, m = self.proxy.nano_turn_end(out, path)
        self.assertIs(again, out, "once is enough")
        self.assertEqual(m, 0)
        if n == 0:
            self.assertIs(out, data, "a body it does not change goes as it came")
        return json.loads(out), n

    def test_a_message_that_ends_on_a_word_a_digit_or_a_comma_gets_a_newline(self):
        for text in (OPEN, "le rendu de la tuile 12", "regarde ça, puis", "toujours pareil  ", "一切都应该正常显示"):
            with self.subTest(text=text):
                doc, n = self.end({"model": NAME, "messages": [{"role": "user", "content": text}]})
                self.assertEqual((doc["messages"][0]["content"], n), (text + "\n", 1))

    def test_a_role_written_with_an_escape_is_the_same_role(self):
        """JSON may write any letter as \\uXXXX: the body's quick look for "user" missed that one (review of v1.70.2)."""
        body = b'{"model": "mistral-5-nano", "messages": [{"role": "\\u0075ser", "content": "dis bonjour"}]}'
        out, n = self.proxy.nano_turn_end(body, CHAT)
        self.assertEqual((n, json.loads(out)["messages"][0]["content"]), (1, "dis bonjour\n"))
        # no user message at all, and an escape elsewhere: read, and left as it came
        body = b'{"model": "mistral-5-nano", "messages": [{"role": "system", "content": "caf\\u00e9"}]}'
        self.assertEqual(self.proxy.nano_turn_end(body, CHAT), (body, 0))

    def test_a_message_that_ends_otherwise_is_left_as_it_is(self):
        for text in (OPEN + ".", "et maintenant ?", "vas-y !", "```\nprint(1)\n```", "(voir la capture)", "« fini »",
                     "merci 🙂", OPEN + "\n", "", "   "):
            with self.subTest(text=text):
                doc, n = self.end({"model": NAME, "messages": [{"role": "user", "content": text}]})
                self.assertEqual((doc["messages"][0]["content"], n), (text, 0))

    def test_every_user_message_of_the_conversation_and_nothing_else(self):
        msgs = [{"role": "system", "content": "You are opencode, the best coding agent"},
                {"role": "user", "content": "lis le fichier carte.py"},
                {"role": "assistant", "content": "Je le lis", "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "read", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": "def carte(): pass"},
                {"role": "assistant", "content": "Voilà ce qu'il fait"},
                {"role": "user", "content": OPEN}]
        doc, n = self.end({"model": NAME, "messages": msgs})
        self.assertEqual(n, 2)
        self.assertEqual([m["content"] for m in doc["messages"]],
                         [msgs[0]["content"], "lis le fichier carte.py\n", "Je le lis", "def carte(): pass",
                          "Voilà ce qu'il fait", OPEN + "\n"])

    def test_the_prompt_of_a_turn_is_the_start_of_the_next_ones(self):
        """The engine's prefix cache: what this proxy sent at one turn is what it sends again at the next, as the
        client sends the history back as it wrote it (without the newline)."""
        first = [{"role": "system", "content": "s"}, {"role": "user", "content": OPEN}]
        then = first + [{"role": "assistant", "content": "Je regarde"}, {"role": "user", "content": "et la tuile 7"}]
        a, _ = self.end({"model": NAME, "messages": first})
        b, _ = self.end({"model": NAME, "messages": then})
        self.assertEqual(b["messages"][:2], a["messages"])

    def test_in_parts_only_a_last_part_of_text(self):
        img = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
        doc, n = self.end({"model": NAME, "messages": [{"role": "user", "content": [img, {"type": "text", "text": OPEN}]}]})
        self.assertEqual((doc["messages"][0]["content"][1]["text"], n), (OPEN + "\n", 1))
        doc, n = self.end({"model": NAME, "messages": [{"role": "user", "content": [{"type": "text", "text": OPEN}, img]}]})
        self.assertEqual(n, 0, "a message that ends on an image ends on no sentence")

    def test_messages_and_their_counts_and_the_tokenizer(self):
        tool = {"type": "tool_result", "tool_use_id": "t1", "content": "ok"}
        for path in ("/v1/messages", "/v1/messages?beta=true", "/v1/messages/count_tokens", "/tokenize", "/v1/tokenize",
                     CHAT + "?stream=1"):
            with self.subTest(path=path):
                doc, n = self.end({"model": NAME, "messages": [
                    {"role": "user", "content": OPEN},
                    {"role": "assistant", "content": [{"type": "text", "text": "Je lis"}]},
                    {"role": "user", "content": [tool, {"type": "text", "text": "continue"}]}]}, path)
                self.assertEqual(n, 2)
                self.assertEqual(doc["messages"][0]["content"], OPEN + "\n")
                self.assertEqual(doc["messages"][2]["content"][1]["text"], "continue\n")
                self.assertEqual(doc["messages"][1]["content"][0]["text"], "Je lis", "not the model's own turn")
                doc, n = self.end({"model": NAME, "messages": [{"role": "user", "content": [tool]}]}, path)
                self.assertEqual(n, 0, "a tool result is no sentence of the user")

    def test_no_other_lane_and_no_other_route(self):
        body = {"model": NAME, "messages": [{"role": "user", "content": OPEN}]}
        for path in ("/v1/completions", CHAT + "/intro", "/v1/responses"):
            self.assertEqual(self.end(body, path)[1], 0, path)
        self.proxy._SERVED.update(names=("qwen3.8-27b",), engine="sglang")
        self.assertEqual(self.end(body)[1], 0)
        self.proxy._SERVED.update(names=(), engine="")
        self.assertEqual(self.end(body)[1], 1, "the lane unread: the model it names")
        self.assertEqual(self.end({"model": "other", "messages": body["messages"]})[1], 0)

    def test_what_it_cannot_read_goes_as_it_came(self):
        for obj in ([42], {"messages": "x"}, {"messages": [None, 3, {"role": "user"}, {"role": "user", "content": None},
                                                            {"role": "user", "content": [None, {"type": "text"}]}]}):
            with self.subTest(obj=obj):
                self.assertEqual(self.end(obj)[1], 0)
        for raw in (b"{", b'{"messages": [{"role": "user", "content": "a\xff"}]}', b""):
            self.assertEqual(self.proxy.nano_turn_end(raw, CHAT), (raw, 0))


class NanoTurnEndThroughTheProxy(unittest.TestCase):
    """The real proxy before a fake Nano engine: what the engine gets, and the proxy's one line about it."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeVllm)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", KEEPALIVE_S="0.4",
                          CLIENT_IO_S="5", PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.mod = load_proxy("kproxy_nano_turn_end_http")
        cls.mod._api_key = lambda: KEY
        cls.lines = []
        cls.mod.log = lambda msg: cls.lines.append(msg)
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
        FakeVllm.served, FakeVllm.owner, FakeVllm.metrics_fail = NAME, "vllm", False
        with FakeVllm.lock:
            FakeVllm.bodies.clear()
        self.mod.invalidate_pool()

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
        return got

    def test_the_engine_gets_the_newline_and_the_proxy_says_it_once(self):
        for _ in range(2):
            got = self.post({"model": NAME, "stream": True, "messages": [{"role": "user", "content": OPEN}]})
            self.assertTrue(got.startswith(b"HTTP/1.1 200"), got[:120])
        with FakeVllm.lock:
            sent = [b["messages"][-1]["content"] for b in FakeVllm.bodies
                    if b.get("messages") and str(b["messages"][-1].get("content")).startswith(OPEN[:20])]
        self.assertEqual(sent, [OPEN + "\n", OPEN + "\n"])
        said = [ln for ln in self.lines if "final newline" in ln]
        self.assertEqual(len(said), 1, self.lines)
        self.assertIn("mistral/Mistral5-NemoChonk-Preview#41", said[0])


if __name__ == "__main__":
    unittest.main()

"""Mistral 5 Nano: the results of a turn's tools go right after the calls, before what the user wrote (issue #116, v1.73.1).

Claude Code can send two user messages in a row, the first with a tool's result and a text, the second with another result.
Anthropic's API reads them as one turn. The engine makes a message of each block, and Mistral's own tokenizer refuses a
tool message after a user message ("Unexpected role 'tool' after role 'user'"): a 400, and one at every turn after it, since
the client sends the conversation again. The proxy puts the results first, in their order, and what the user wrote after them.
Nothing else moves, on no other lane."""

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
CHAT, MESSAGES = "/v1/chat/completions", "/v1/messages"


def use(i):
    return {"type": "tool_use", "id": f"t{i}", "name": "read", "input": {}}


def result(i):
    return {"type": "tool_result", "tool_use_id": f"t{i}", "content": f"file {i}"}


def text(t):
    return {"type": "text", "text": t}


def call(*ids):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": f"t{i}", "type": "function", "function": {"name": "read", "arguments": "{}"}} for i in ids]}


def tool(i):
    return {"role": "tool", "tool_call_id": f"t{i}", "content": f"file {i}"}


def roles(messages):
    """The roles the engine makes of a request, a message a block, as vLLM's Anthropic route does: within one message the results
    first. What Mistral's tokenizer refuses in them, or None."""
    said = []
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], list):
            kinds = [b.get("type") for b in m["content"]]
            said += ["tool"] * kinds.count("tool_result") + ["user"] * (len(kinds) > kinds.count("tool_result"))
        else:
            said.append(m["role"])
    for before, after in zip(said, said[1:]):
        if after == "tool" and before not in ("assistant", "tool"):
            return f"Unexpected role 'tool' after role '{before}'"
    return None


class NanoToolOrder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.proxy = load_proxy("kproxy_nano_tool_order")

    def setUp(self):
        self.proxy._SERVED.update(names=(NAME,), engine="vllm")

    def order(self, messages, path=MESSAGES, model=NAME):
        data = json.dumps({"model": model, "messages": messages}, ensure_ascii=False).encode()
        out, n = self.proxy.nano_tool_order(data, path)
        again, m = self.proxy.nano_tool_order(out, path)
        self.assertIs(again, out, "once is enough")
        self.assertEqual(m, 0)
        if n == 0:
            self.assertIs(out, data, "a body it does not change goes as it came")
        return json.loads(out)["messages"], n

    def test_the_request_of_the_issue(self):
        asked = {"role": "user", "content": "read a and b"}
        calls = {"role": "assistant", "content": [text("I read both"), use(1), use(2)]}
        before = [asked, calls, {"role": "user", "content": [result(1), text("be brief")]}, {"role": "user", "content": [result(2)]}]
        self.assertIsNotNone(roles(before), "what the engine refused")
        after, n = self.order(before)
        self.assertEqual(n, 1)
        self.assertIsNone(roles(after))
        self.assertEqual(after, [asked, calls, {"role": "user", "content": [result(1), result(2), text("be brief")]}])

    def test_what_the_user_wrote_stays_in_its_order_and_its_messages(self):
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
        after, n = self.order([{"role": "assistant", "content": [use(1), use(2), use(3)]},
                               {"role": "user", "content": "wait"},
                               {"role": "user", "content": [result(1), text("one"), image]},
                               {"role": "user", "content": [result(2), result(3), text("two")]}])
        self.assertEqual(n, 3)
        self.assertEqual(after[1:], [{"role": "user", "content": [result(1), result(2), result(3), text("wait")]},
                                     {"role": "user", "content": [text("one"), image]}, {"role": "user", "content": [text("two")]}])
        self.assertIsNone(roles(after))

    def test_a_chat_request(self):
        user = {"role": "user", "content": "be brief"}
        after, n = self.order([call(1, 2), tool(1), user, tool(2), {"role": "assistant", "content": "done"}], CHAT)
        self.assertEqual((after, n), ([call(1, 2), tool(1), tool(2), user, {"role": "assistant", "content": "done"}], 1))
        after, n = self.order([call(1), user, tool(1)], CHAT)
        self.assertEqual((after, n), ([call(1), tool(1), user], 1))

    def test_what_the_engine_takes_goes_as_it_came(self):
        for messages in ([{"role": "assistant", "content": [use(1), use(2)]}, {"role": "user", "content": [result(1), result(2), text("go")]}],
                         [{"role": "assistant", "content": [use(1)]}, {"role": "user", "content": [text("go"), result(1)]}],
                         [{"role": "assistant", "content": [use(1), use(2)]}, {"role": "user", "content": [result(1)]},
                          {"role": "user", "content": [result(2), text("go")]}, {"role": "user", "content": "and then"}],
                         [call(1, 2), tool(1), tool(2), {"role": "user", "content": "go"}],
                         [{"role": "user", "content": "a"}, {"role": "user", "content": "b"}]):
            with self.subTest(messages=messages):
                self.assertIsNone(roles(messages))
                self.assertEqual(self.order(messages, CHAT if messages[0].get("tool_calls") else MESSAGES), (messages, 0))

    def test_a_result_no_call_asked_for_stays_where_it_is(self):
        """Its place says nothing: the engine answers what is wrong with it."""
        for messages in ([{"role": "user", "content": "a"}, {"role": "user", "content": [result(1)]}],
                         [{"role": "assistant", "content": "no call"}, {"role": "user", "content": "a"}, {"role": "user", "content": [result(1)]}],
                         [{"role": "assistant", "content": "no call"}, {"role": "user", "content": "a"}, tool(1)]):
            with self.subTest(messages=messages):
                self.assertEqual(self.order(messages, CHAT)[1], 0)

    def test_the_next_turn_starts_with_the_same_prompt(self):
        """The engine's prefix cache: the client sends the conversation back as it wrote it, and it is put in the same order."""
        first = [{"role": "assistant", "content": [use(1), use(2)]}, {"role": "user", "content": [result(1), text("be brief")]},
                 {"role": "user", "content": [result(2)]}]
        a, _ = self.order(first)
        b, _ = self.order(first + [{"role": "assistant", "content": "done"}, {"role": "user", "content": "thanks"}])
        self.assertEqual(b[:len(a)], a)

    def test_no_other_lane_and_no_other_route(self):
        messages = [{"role": "assistant", "content": [use(1), use(2)]}, {"role": "user", "content": [result(1), text("x")]},
                    {"role": "user", "content": [result(2)]}]
        for path in ("/v1/messages?beta=true", "/v1/messages/count_tokens", "/tokenize", CHAT + "?stream=1"):
            self.assertEqual(self.order(messages, path)[1], 1, path)
        for path in ("/v1/completions", "/v1/responses", MESSAGES + "/x"):
            self.assertEqual(self.order(messages, path)[1], 0, path)
        self.proxy._SERVED.update(names=("qwen3.8-27b",), engine="sglang")
        self.assertEqual(self.order(messages)[1], 0)
        self.proxy._SERVED.update(names=(), engine="")
        self.assertEqual(self.order(messages)[1], 1, "the lane unread: the model it names")
        self.assertEqual(self.order(messages, model="other")[1], 0)

    def test_what_it_cannot_read_goes_as_it_came(self):
        for obj in ([42], {"messages": "tool_result"}, {"messages": [None, 3, {"role": "assistant"}, {"role": "user"},
                                                                    {"role": "user", "content": [None, {"type": "tool_result"}]}]},
                    {"messages": [{"role": "assistant", "content": [use(1)]}, {"role": "user", "content": None},
                                  {"role": "user", "content": [7, result(1)]}]}):
            with self.subTest(obj=obj):
                raw = json.dumps(obj).encode()
                self.assertEqual(self.proxy.nano_tool_order(raw, MESSAGES), (raw, 0))
        for raw in (b"{", b'"tool_result"', b'{"messages": [{"role": "tool\xff"}]}', b""):
            self.assertEqual(self.proxy.nano_tool_order(raw, MESSAGES), (raw, 0))


class MistralsOrder(FakeVllm):
    """A fake Nano engine that refuses what Mistral's tokenizer refuses."""
    seen = []

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        doc = json.loads(raw)
        wrong = roles(doc.get("messages") or [])
        if self.path.startswith((MESSAGES, CHAT)):
            type(self).seen.append((self.path, wrong))
        body = json.dumps({"type": "error", "error": {"type": "invalid_request_error", "message": wrong}} if wrong else
                          {"id": "m", "type": "message", "role": "assistant", "content": [text("ok")], "input_tokens": 9, "count": 9,
                           "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 1}}).encode()
        self.send_response(400 if wrong else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class NanoToolOrderThroughTheProxy(unittest.TestCase):
    """The real proxy before that engine: the conversation of the issue is answered, and the proxy says so once."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MistralsOrder)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", KEEPALIVE_S="0.4",
                          CLIENT_IO_S="5", PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.mod = load_proxy("kproxy_nano_tool_order_http")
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

    def post(self, body):
        raw = json.dumps(body).encode()
        s = socket.create_connection(("127.0.0.1", self.port), timeout=20)
        s.sendall(f"POST {MESSAGES}?beta=true HTTP/1.1\r\nHost: p\r\nAuthorization: Bearer {KEY}\r\nanthropic-version: 2023-06-01\r\n"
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

    def test_the_conversation_of_the_issue_is_answered(self):
        FakeVllm.served, FakeVllm.owner, FakeVllm.metrics_fail = NAME, "vllm", False
        self.mod.invalidate_pool()
        MistralsOrder.seen.clear()
        body = {"model": NAME, "max_tokens": 8, "messages": [
            {"role": "user", "content": "read a and b"}, {"role": "assistant", "content": [use(1), use(2)]},
            {"role": "user", "content": [result(1), text("be brief")]}, {"role": "user", "content": [result(2)]}]}
        for _ in range(2):
            got = self.post(body)
            self.assertTrue(got.startswith(b"HTTP/1.1 200"), got[:300])
        self.assertTrue(MistralsOrder.seen)
        self.assertEqual({w for _, w in MistralsOrder.seen}, {None}, MistralsOrder.seen)
        self.assertEqual(len([ln for ln in self.lines if "results of its tools" in ln]), 1, self.lines)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The definitions of the tools Claude Code's ToolSearch loads reach the model, on every lane (proxy v6.76).

Claude Code answers a ToolSearch call with tool_reference blocks, and from then on names each tool it loaded in `tools`, with
defer_loading: Anthropic's API expands them. The Mistral 5 Nano lane's engine answered 400, "'tool_reference' is not a valid
ChunkTypes", five times in a row, and Claude Code gave its search up for the session and sent every tool whole (2.1.352, with
a real MCP server of 31 tools, captured on 2026-12-24: SEARCHED below is that request, shortened). TensorFold writes the
definition in the result but keeps the tool out of the prompt's list: on its two lanes the model ran shell commands in circles
in its place, or searched again, for as long as the session was left to run. The name alone in the result was not enough on the
Nano, nor on the 27B, whose template writes it there: ToolSearch's description, in the same request, tells the model that a
tool is callable once its schema appears in that result, and it called the tool with no argument, guessed one, or searched
again."""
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
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_proxy_vllm_lane import KEY, FakeVllm, _keep_env, load_proxy  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
NAME = "mistral-5-nano"
MESSAGES, COUNT = "/v1/messages", "/v1/messages/count_tokens"
PRESS, DIAL = "mcp__panel__press", "mcp__panel__dial_1"


def tool(name, **more):
    return {"name": name, "description": f"{name}, of the control panel", "input_schema": {
        "type": "object", "properties": {"ref": {"type": "string"}}}, **more}


def written(*names, unlisted=()):
    """The result the model reads: what ToolSearch's description promises, word for word in its order."""
    lines = [json.dumps({"description": f"{n}, of the control panel", "name": n, "parameters": tool(n)["input_schema"]}, ensure_ascii=False)
             for n in names]
    return "\n".join([*(["<functions>", *(f"<function>{x}</function>" for x in lines), "</functions>"] if names else []),
                      *(f"[tool available: {n}]" for n in unlisted)])


PLACEHOLDER = tool("DeferredToolPlaceholder", defer_loading=True)     # in every request of Claude Code's: nothing ever names it


def searched(*results, tools=None):
    turns = [{"role": "user", "content": [{"type": "text", "text": "Press the green button."}]}, {"role": "system", "content": "The deferred tools: ..."}]
    for i, content in enumerate(results):
        turns += [{"role": "assistant", "content": [{"type": "tool_use", "id": f"aN1TGafB{i}", "name": "ToolSearch", "input": {"query": "select:x"}}]},
                  {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"aN1TGafB{i}", "content": content,
                                                "cache_control": {"type": "ephemeral"}}]}]
    return {"model": NAME, "max_tokens": 64000, "stream": True, "thinking": {"type": "adaptive", "display": "omitted"},
            "output_config": {"effort": "xhigh"}, "messages": turns,
            "tools": [tool("ToolSearch"), tool(DIAL, defer_loading=True), PLACEHOLDER, tool(PRESS, defer_loading=True)] if tools is None else tools}


def ref(name, key="tool_name"):
    return {"type": "tool_reference", key: name}


SEARCHED = searched([ref(PRESS), ref(DIAL)])


class TheToolsASearchLoaded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.proxy = load_proxy("kproxy_tool_search")

    def setUp(self):
        self.proxy._SERVED.update(names=(NAME,), engine="vllm")

    def loaded(self, body, path=MESSAGES):
        raw = json.dumps(body, ensure_ascii=False).encode()
        out, n = self.proxy.loaded_tools(raw, path)
        self.assertEqual(self.proxy.loaded_tools(out, path), (out, 0), "once is enough")
        if not n:
            self.assertIs(out, raw, "a body it does not change goes as it came")
        return json.loads(out), n

    def test_the_searchs_result_holds_the_definitions_it_promises(self):
        for path in (MESSAGES, COUNT, MESSAGES + "?beta=true"):
            with self.subTest(path=path):
                got, n = self.loaded(SEARCHED, path)
                self.assertEqual(n, 2)
                self.assertEqual(got["messages"][3]["content"][0], {**SEARCHED["messages"][3]["content"][0],
                                                                    "content": [{"type": "text", "text": written(PRESS, DIAL)}]})
                self.assertEqual(got["tools"], [tool("ToolSearch"), tool(DIAL), PLACEHOLDER, tool(PRESS)], "one nothing names stays deferred")
                same = lambda d: {k: v for k, v in d.items() if k not in ("messages", "tools")}
                self.assertEqual((same(got), got["messages"][:3]), (same(SEARCHED), SEARCHED["messages"][:3]))

    def test_every_search_of_the_conversation_counts_and_the_text_beside_a_reference_stays(self):
        got, n = self.loaded(searched([ref(PRESS)], [{"type": "text", "text": "1 match"}, ref(DIAL, "name")]))
        self.assertEqual(n, 2)
        self.assertEqual(got["messages"][5]["content"][0]["content"], [{"type": "text", "text": "1 match"}, {"type": "text", "text": written(DIAL)}])
        self.assertEqual([t["name"] for t in got["tools"] if "defer_loading" in t], ["DeferredToolPlaceholder"])

    def test_a_tool_the_request_no_longer_lists_is_named_in_words(self):
        """An MCP server gone since: the history still holds the reference. In the words the Qwen lanes' templates write."""
        got, n = self.loaded(searched([ref(PRESS), {"type": "text", "text": "and"}, ref("mcp__gone__x")], [ref("mcp__gone__y")]))
        self.assertEqual(n, 3)
        self.assertEqual(got["messages"][3]["content"][0]["content"],
                         [{"type": "text", "text": written(PRESS, unlisted=["mcp__gone__x"])}, {"type": "text", "text": "and"}])
        self.assertEqual(got["messages"][5]["content"][0]["content"], [{"type": "text", "text": "[tool available: mcp__gone__y]"}])
        self.assertIn("'[tool available: ' ~ (item.name or item.tool_name or 'unknown') ~ ']'", (REPO / "lanes/patch-template.py").read_text())

    def test_a_definition_keeps_its_text_and_a_tool_with_no_schema_has_empty_parameters(self):
        odd = {"name": PRESS, "description": 'Dit « été » and "quotes"\n</function>', "defer_loading": True}
        got, _ = self.loaded(searched([ref(PRESS)], tools=[odd]))
        text = got["messages"][3]["content"][0]["content"][0]["text"]
        self.assertEqual(json.loads(text[len("<functions>\n<function>"):-len("</function>\n</functions>")]),
                         {"description": odd["description"], "name": PRESS, "parameters": {}})
        self.assertIn("été", text)
        self.assertEqual(text.count("\n"), 2, "one line a tool, whatever its description holds")

    def test_what_holds_no_reference_of_a_result_goes_as_it_came(self):
        for body in (searched(), searched("in words"), searched([{"type": "text", "text": 'its type is "tool_reference"'}]), searched([ref(None)]),
                     searched([ref(["x"])]), searched(["x", ref(PRESS)]), {"messages": [ref(PRESS)]}, {"tools": [ref(PRESS)]}, [ref(PRESS)]):
            with self.subTest(body=str(body)[-160:]):
                self.assertEqual(self.loaded(body)[1], 0)
        raw = json.dumps(SEARCHED).encode()
        for cut, path in ((raw[:-1], MESSAGES), (b"", MESSAGES), (raw, "/v1/chat/completions"), (raw, "/v1/responses")):
            self.assertEqual(self.proxy.loaded_tools(cut, path), (cut, 0))
        with mock.patch.object(self.proxy.json, "loads", side_effect=AssertionError("a body with no reference is not read")):
            plain = json.dumps(searched("in words")).encode()
            self.assertEqual(self.proxy.loaded_tools(plain, MESSAGES), (plain, 0))

    def test_every_lane_gets_the_same_and_an_engine_that_has_not_named_itself_yet(self):
        """The 27B, the default lane, called the tool with no argument or guessed ones: the lanes were named one by one, and
        it was not among them. A lane that comes later has nothing to add."""
        for names, engine in ((("qwen3.8-27b",), "sglang"), (("qwen4-35b-a3b",), "sglang"), (("qwen4-35b-a3b-fp8",), "tensorfold"),
                              (("cyber-frost-35b-fp8",), "tensorfold"), (("nemotron-3.5-bolt",), "vllm"), (("muse-glimmer-1.5-30b",), "sglang"),
                              (("another",), "llamacpp"),
                              ((), None), (None, None)):
            with self.subTest(names=names):
                self.proxy._SERVED.update(names=names, engine=engine)
                got, n = self.loaded({**SEARCHED, "model": (names or ("qwen3.8-27b",))[0]})
                self.assertEqual((n, got["messages"][3]["content"][0]["content"][0]["text"]), (2, written(PRESS, DIAL)))
                self.assertEqual(got["tools"], [tool("ToolSearch"), tool(DIAL), PLACEHOLDER, tool(PRESS)])

    def test_a_lane_whose_template_loads_them_by_itself_is_left_to_it(self):
        """LFM3 writes a referenced tool's definition in place and keeps a deferred one out of the list at the prompt's head,
        where writing it moves every token after it: the turn after a search read the whole conversation again."""
        lfm3 = {**SEARCHED, "model": "lfm3-1.7b"}
        for names, engine in ((("lfm3-1.7b",), "vllm"), ((), None), (None, None)):
            with self.subTest(names=names):
                self.proxy._SERVED.update(names=names, engine=engine)
                self.assertEqual(self.loaded(lfm3)[1], 0)

    def test_a_body_made_for_it_stays_within_bounds(self):
        """One definition of 200 KB named again and again: once in a result, and never more than the bound in a request."""
        big = {**tool(PRESS, defer_loading=True), "description": "x" * 200_000}
        got, n = self.loaded(searched([ref(PRESS)] * 300, tools=[big]))
        self.assertEqual((n, len(got["messages"][3]["content"][0]["content"])), (1, 1))
        self.assertLess(len(json.dumps(got)), 500_000)
        raw = json.dumps(searched(*[[ref(PRESS)]] * 120, tools=[big])).encode()
        self.assertEqual(self.proxy.loaded_tools(raw, MESSAGES), (raw, 0))


class TheEngineNeverSeesAReference(unittest.TestCase):
    """The real proxy before a fake Nano engine: what the engine gets, and the proxy's one line about it."""

    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeVllm)
        cls.engine.daemon_threads = True
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", KEEPALIVE_S="0.4",
                          CLIENT_IO_S="5", PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.mod = load_proxy("kproxy_tool_search_http")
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
        with socket.create_connection(("127.0.0.1", self.port), timeout=20) as s:
            s.sendall(f"POST {MESSAGES} HTTP/1.1\r\nHost: p\r\nAuthorization: Bearer {KEY}\r\nContent-Type: application/json\r\n"
                      f"Content-Length: {len(raw)}\r\nConnection: close\r\n\r\n".encode() + raw)
            while s.recv(65536):
                pass

    def test_the_definitions_go_through_and_the_proxy_says_it_once(self):
        FakeVllm.served, FakeVllm.owner, FakeVllm.metrics_fail = NAME, "vllm", False
        with FakeVllm.lock:
            FakeVllm.bodies.clear()
        self.mod.invalidate_pool()
        for _ in range(2):
            self.post(SEARCHED)
        with FakeVllm.lock:
            sent = [json.dumps(b) for b in FakeVllm.bodies if b.get("tools")]
        self.assertGreaterEqual(len(sent), 2)
        for body in sent:
            self.assertNotIn("tool_reference", body)
            self.assertIn(json.dumps(written(PRESS, DIAL))[1:-1], body)
        said = [ln for ln in self.lines if "ToolSearch" in ln]
        self.assertEqual(len(said), 1, self.lines)
        self.assertNotIn(PRESS, said[0], "never what the request holds")


if __name__ == "__main__":
    unittest.main()

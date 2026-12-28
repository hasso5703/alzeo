"""Nano's Responses input must keep the original text, instruction roles and complete tool turns."""

import http.client
import http.server
import json
import os
import runpy
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_proxy_vllm_lane import KEY, FakeVllm, _keep_env, load_proxy  # noqa: E402

NAME = "mistral-5-nano"
ROUTE = "/v1/responses"
TOOL = {"type": "function", "name": "ls", "description": "List files",
        "parameters": {"type": "object", "properties": {}}}


def msg(role, content):
    return {"role": role, "content": content}


def parts(*strings):
    return [{"type": "input_text", "text": text} for text in strings]


def call(which):
    return {"type": "function_call", "call_id": which, "name": "ls", "arguments": "{}"}


def result(which):
    return {"type": "function_call_output", "call_id": which, "output": "a.txt"}


def assistant(*strings):
    return {"role": "assistant", "type": "message", "id": "m", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []} for text in strings]}


A, B = "abc123def", "ghi456jkl"
USER = msg("user", "List files.")
DEV = msg("developer", "Be brief.")
BRIDGE = msg("user", "")
TURN = [USER, call(A), result(A)]


class NanoResponses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.p = load_proxy("proxy_nano_responses")

    def setUp(self):
        self.p._SERVED.update(engine="vllm", names=(NAME,))

    def changed(self, items, expected, **kwargs):
        doc = {"model": NAME, "input": items, **kwargs}
        raw = json.dumps(doc).encode()
        out = self.p.nano_responses(raw, ROUTE + "?stream=true")
        self.assertEqual(json.loads(out), {**doc, "input": expected})
        self.assertIs(self.p.nano_responses(out, ROUTE), out)

    def untouched(self, items, **kwargs):
        raw = json.dumps({"model": NAME, "input": items, **kwargs}, separators=(",", ":")).encode()
        self.assertIs(self.p.nano_responses(raw, ROUTE), raw)

    def test_text_only_preserves_the_native_join_and_message_fields(self):
        for role in ("user", "developer", "system"):
            item = {"type": "message", "id": "m", "status": "completed", **msg(role, parts("dé", "jà\n", "", "  漢", "字"))}
            self.changed([item, USER], [{**item, "content": "déjà\n  漢字"}, USER], instructions="Hello", stream=True,
                         metadata={"content": parts("untouched")}, tools=[TOOL], reasoning={"effort": "high"})
        self.changed([msg("user", parts("Say hi."))], [msg("user", "Say hi.")])
        escaped = b'{"model":"mistral-5-nano","input":[{"role":"user","content":[{"type":"input_\\u0074ext","text":"ok"}]}]}'
        self.assertEqual(json.loads(self.p.nano_responses(escaped, ROUTE))["input"], [msg("user", "ok")])

    def test_shortcut_and_other_blocks_survive(self):
        for items in ("Say hi.", [USER], [msg("user", [])], [msg("assistant", parts("hello"))],
                      [msg("assistant", [{"type": "output_text", "text": "hello", "annotations": []}])],
                      [msg("user", parts("hello") + [{"type": "input_image", "image_url": "file-id"}])],
                      [msg("user", [dict(parts("hello")[0], extension=True)])],
                      [{"type": "other", **msg("developer", parts("no"))}], [result(A)]):
            self.untouched(items)
        self.untouched([USER], metadata={"input": [msg("user", parts("nested"))]})

    def test_complete_tool_outputs_before_developer(self):
        self.changed(TURN + [DEV], TURN + [BRIDGE, DEV], tools=[TOOL])
        for outputs in ([result(B), result(A)], [result(A), result(B)]):
            prefix = [USER, call(A), call(B), *outputs]
            self.changed(prefix + [DEV, DEV, USER], prefix + [BRIDGE, DEV, DEV, USER],
                         tools=[TOOL], instructions="Preserve the order.")
        self.changed(TURN + [msg("developer", parts("Be ", "brief.")), *TURN, DEV],
                     TURN + [BRIDGE, DEV, *TURN, BRIDGE, DEV])
        assistant = {"role": "assistant", "type": "message", "content": [{"type": "output_text", "text": "ok"}]}
        self.changed(TURN + [DEV, assistant, USER], TURN + [BRIDGE, DEV, assistant, USER])
        self.untouched(TURN + [BRIDGE, DEV])
        self.untouched(TURN + [USER, DEV])
        self.untouched(TURN + [msg("system", "Different process.")])

    def test_custom_calls_match_by_kind_and_keep_earlier_turns(self):
        custom = [{"type": "custom_tool_call", "name": "ls", "input": "", "call_id": B},
                  {"type": "custom_tool_call_output", "call_id": B, "output": "b.txt"}]
        completed = TURN + [DEV, assistant("a.txt"), USER]
        adapted = TURN + [BRIDGE, DEV, assistant("a.txt"), USER]
        self.changed(completed + custom, adapted + custom, tools=[TOOL])
        self.changed(completed + custom + [DEV], adapted + custom + [BRIDGE, DEV])
        self.changed(completed + custom + TURN + [DEV], adapted + custom + TURN + [BRIDGE, DEV])
        self.changed([USER, *custom, DEV], [USER, *custom, BRIDGE, DEV])
        for pair in ([result(A), custom[1]], [custom[1], result(A)]):
            batch = [USER, call(A), custom[0], *pair]
            self.changed(batch + [DEV], batch + [BRIDGE, DEV])
        self.untouched([USER, call(B), *custom, result(B), DEV])
        self.untouched([USER, custom[0], {**custom[1], "status": "in_progress"}, DEV])
        for later in ([call(B)], [call(B), {**result(B), "status": "in_progress"}],
                      [call(B), result(A)], [{"type": "item_reference", "id": "ref"}],
                      custom[:1], custom[1:], [call(B), custom[1]], [custom[0], result(B)],
                      [custom[0], {**custom[1], "call_id": A}], [*custom, call(A)],
                      [{**custom[0], "input": {}}, custom[1]], [custom[0], {**custom[1], "output": []}]):
            self.untouched(completed + later, tools=[TOOL])
            self.untouched(completed + later + [DEV])
        self.changed(completed + [call(B), result(B), DEV] + custom,
                     adapted + [call(B), result(B), BRIDGE, DEV] + custom)
        self.changed(completed + [call(B), result(B), DEV, USER] + custom,
                     adapted + [call(B), result(B), BRIDGE, DEV, USER] + custom)
        self.untouched(custom + completed + TURN + [DEV])
        self.untouched(completed + custom, previous_response_id="resp_1")

    def test_custom_tool_results_are_text_only(self):
        invoke = {"type": "custom_tool_call", "name": "ls", "input": "list", "call_id": B}
        output = {"type": "custom_tool_call_output", "call_id": B, "id": "result", "output": parts("b.", "txt")}
        tools = [{"type": "custom", "name": "ls", "format": {"type": "text"}}]
        self.changed([USER, invoke, output, DEV],
                     [USER, invoke, {**output, "output": "b.txt"}, BRIDGE, DEV], tools=tools)
        self.changed([USER, invoke, output], [USER, invoke, {**output, "output": "b.txt"}])
        for value in (parts("x") + [{"type": "input_image", "image_url": "file-id"}],
                      [{"type": "input_text", "text": "x", "extra": True}], [], None):
            self.untouched([USER, invoke, {**output, "output": value}, DEV])

    def test_text_tool_results_and_assistant_history_keep_all_parts(self):
        pieces = ("De\u0301jà  ", "漢字 👩\u200d💻", "\r\n\t", "نهاية")
        for texts in (pieces, ("", "suite"), ("a.txt",), ('{ "cost": ', '42 }'), ("", "  ", "")):
            text = "".join(texts)
            output = {**result(A), "output": parts(*texts), "id": "result", "status": "completed"}
            native = {**output, "output": text}
            self.changed([USER, call(A), output], [USER, call(A), native])
            self.changed([USER, call(A), output, DEV], [USER, call(A), native, BRIDGE, DEV])
            self.changed([USER, assistant(*texts), USER], [USER, assistant(text), USER])
            if len(texts) > 1:
                self.changed([USER, msg("assistant", parts(*texts)), USER],
                             [USER, msg("assistant", parts(text)), USER])
        self.untouched([USER, assistant("already one"), USER])
        for extra in ({"annotations": [{"type": "file_citation"}]}, {"logprobs": [{"token": "two"}]},
                      {"logprobs": False}, {"logprobs": {}}, {"annotations": None}, {"extra": True}):
            item = assistant("one", "two")
            item["content"][1].update(extra)
            self.untouched([USER, item, USER])
        mixed = parts("text") + [{"type": "input_image", "image_url": "file-id"}]
        for out in (mixed, [], [None], [dict(parts("test")[0], extra=True)], {"type": "input_text"}):
            self.untouched([USER, call(A), {**result(A), "output": out}, DEV])
        self.untouched([USER, msg("assistant", mixed), USER])
        self.untouched([USER, msg("assistant", parts("text") + assistant("two")["content"]), USER])

    def test_roundtrip_empty_output_metadata(self):
        for first in ({}, {"logprobs": None}, {"logprobs": []}):
            for second in ({}, {"logprobs": None}, {"logprobs": []}):
                item, expect = assistant("one", "\ntwo"), assistant("one\ntwo")
                item["content"][0].update(first)
                item["content"][1].update(second)
                expect["content"][0].update(first)
                self.changed([USER, item, USER], [USER, expect, USER])
                self.untouched([USER, expect, USER])
        for value in (None, []):
            item = assistant("one", "two")
            for part in item["content"]:
                del part["annotations"]
                part["logprobs"] = value
            expected = {**item, "content": [{**item["content"][0], "text": "onetwo"}]}
            self.changed([USER, item, USER], [USER, expected, USER])
            self.untouched([msg("user", [dict(parts("test")[0], logprobs=value)])])

    def test_assistant_items_do_not_split_tool_batches(self):
        reason = {"type": "reasoning", "id": "reason", "summary": []}
        for middle in ([reason], [assistant("notes")], [reason, assistant("notes")]):
            calls = [USER, call(A), *middle, call(B)]
            self.untouched(calls + [result(B), DEV])
            self.untouched(calls + [result(A), DEV])
            for outputs in ([result(B), result(A)], [result(A), result(B)]):
                group = calls + outputs
                self.changed(group + [DEV], group + [BRIDGE, DEV])
        for unknown in ({"type": "custom_tool_call", "call_id": "custom"},
                        {"type": "item_reference", "id": "ref"}, {"type": "tool_search_call"}):
            self.untouched([USER, unknown, call(B), result(B), DEV])
        self.untouched([USER, call(A), call(B), result(A), call("another"), result("another"), DEV])
        self.untouched([USER, call(A), result(A), DEV, DEV, result(B)])
        self.untouched([USER, call(A), {**result(A), "status": "in_progress"}, DEV])
        self.untouched([USER, {**call(A), "status": "incomplete"}, result(A), DEV])
        self.untouched([USER, call(A), reason, call(B), result(A), reason, result(B), DEV])

    def test_never_invent_an_input_turn_for_unpaired_or_opaque_output(self):
        for prefix in ([USER, result(A)], [call(A), result(A)], [USER, call(A), result(B)],
                       [USER, call(A), call(B), result(A)], [USER, call(A), call(A), result(A)],
                       [USER, call(A), result(A), result(A)], [USER, call(A), result(A), result(B)],
                       [USER, call(""), result("")], [USER, call(None), result(None)], [USER, call(A), USER, result(A)],
                       [USER, call(A), {"type": "item_reference", "id": "ref"}, result(A)],
                       [USER, call(A), result(A), {"type": "reasoning", "summary": []}],
                       [USER, call(A), {"type": "function_call_output", "call_id": A}]):
            self.untouched([*prefix, DEV])
        for options in ({"previous_response_id": "resp_1"}, {"previous_input_messages": [USER]},
                        {"conversation": "conv_1"}):
            self.untouched(TURN + [DEV], **options)
        self.untouched(TURN + [DEV, result(B)])
        self.untouched(TURN + [msg("developer", [])])

    def test_route_and_lane(self):
        raw = json.dumps({"model": NAME, "input": [msg("user", parts("hello")), *TURN, DEV]}).encode()
        for path in ("/v1/chat/completions", "/v1/messages", "/responses", "/v1/responses/resp_1", "/tokenize"):
            self.assertIs(self.p.nano_responses(raw, path), raw)
        for engine, names in (("vllm", ("another",)), ("sglang", (NAME,)), ("tensorfold", (NAME,))):
            self.p._SERVED.update(engine=engine, names=names)
            self.assertIs(self.p.nano_responses(raw, ROUTE), raw)
        self.p._SERVED.update(engine="", names=())
        self.assertNotEqual(self.p.nano_responses(raw, ROUTE), raw)
        self.untouched([msg("user", parts("hi"))], model="another")

    def test_registered_text_lanes_keep_their_own_responses_history(self):
        """Check model and history rewrites through the proxy, independently of native engine support."""
        registry = runpy.run_path(str(Path(__file__).resolve().parents[1] / "lanes/lane_registry.py"))
        user = msg("user", parts("Keep ", "this."))
        custom = {"type": "custom_tool_call", "name": "find", "input": "a", "call_id": B}
        cited = assistant("part one", "part two")
        cited["content"][1]["annotations"] = [{"type": "url_citation", "start_index": 0, "end_index": 4}]
        histories = (
            ([user], [msg("user", "Keep this.")]),
            ([USER, assistant("a", "b"), USER], [USER, assistant("ab"), USER]),
            ([USER, cited, USER], [USER, cited, USER]),
            ([msg("user", parts("List ", "files")), call(A), result(A), DEV],
             [msg("user", "List files"), call(A), result(A), BRIDGE, DEV]),
            ([USER, call(A), {**result(A), "output": parts("a.", "txt")}, DEV], [*TURN, BRIDGE, DEV]),
            ([USER, custom, {"type": "custom_tool_call_output", "call_id": B, "output": parts("b.", "txt")}, DEV],
             [USER, custom, {"type": "custom_tool_call_output", "call_id": B, "output": "b.txt"}, BRIDGE, DEV]),
            ([USER, call(A), result(B), DEV], [USER, call(A), result(B), DEV]),
        )
        handler = SimpleNamespace(path=ROUTE + "?stream=true", _peer="test")
        # A Codex profile can keep an earlier model name across a lane switch.
        # vLLM alone gets the new served name. Only Nano needs the extra turn.
        owners = {"ds4": self.p.DS4_ENGINE, "vllm": "vllm", "sglang": "sglang",
                  "tensorfold": "tensorfold", "llamacpp": "llamacpp"}
        with patch.object(self.p, "follow_engine_restarts"), patch.object(self.p, "log"), patch.dict(self.p._SERVED):
            for lane in registry["lanes"](kind="text"):
                spec = registry["LANES"][lane]
                name = spec["served"]
                engine = owners[spec["engine"]]
                self.assertEqual(name == NAME, lane == NAME)
                self.p._SERVED.update(engine=engine, names=(name,))
                for asked in (name, "previous" if name == NAME else NAME):
                    for items, adapted in histories:
                        with self.subTest(lane=lane, asked=asked, history=items):
                            doc = {"model": asked, "input": items, "stream": True, "store": False,
                                   "instructions": "Use the tool if needed."}
                            raw = json.dumps(doc).encode()
                            want = dict(doc, model=name if engine == "vllm" else asked,
                                        input=adapted if name == NAME else items)
                            got = self.p.H._served_name(handler, raw)
                            self.assertEqual(json.loads(got), want)
                            if want == doc:
                                self.assertEqual(got, raw)
                            self.assertEqual(self.p.H._served_name(handler, got), got)

    def test_invalid_or_ambiguous_json_passes_through(self):
        valid = b'{"model":"mistral-5-nano","input":[{"role":"user","content":[{"type":"input_text","text":"ok"}]}]}'
        for raw in (None, b"", b"[", b'{"input":"input_text"', b'"\xffinput_text"', b'["input_text"]',
                    valid.replace(b'"user"', b'"tool","role":"user"'), valid.replace(b'"ok"', b'false'),
                    valid.replace(b'"ok"', b'1e400'), valid.replace(b'"ok"', b'NaN'),
                    valid.replace(b'"user"', b'[]'), valid.replace(b'"input":[', b'"input":[null,')):
            self.assertIs(self.p.nano_responses(raw, ROUTE), raw)


class Recorder(FakeVllm):
    seen = []

    def do_POST(self):
        if self.refused(self.path):
            return
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.partition("?")[0] == ROUTE:
            self.seen.append(data)
        self._json(200, {"id": "resp_1", "object": "response", "status": "completed", "output": []})


class ThroughProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
        cls.addClassCleanup(cls.engine.server_close)
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.engine.shutdown)
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", CLIENT_IO_S="5",
                          PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.mod = load_proxy("proxy_nano_responses_http")
        cls.mod._api_key = lambda: KEY
        cls.lines = []
        cls.mod.log = cls.lines.append
        cls.server = cls.mod.Server(("127.0.0.1", 0), cls.mod.H)
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def test_first_post_and_next_turn(self):
        Recorder.seen.clear()
        before = FakeVllm.served, FakeVllm.owner, FakeVllm.metrics_fail
        FakeVllm.served, FakeVllm.owner, FakeVllm.metrics_fail = NAME, "vllm", False
        self.addCleanup(setattr, FakeVllm, "served", before[0])
        self.addCleanup(setattr, FakeVllm, "owner", before[1])
        self.addCleanup(setattr, FakeVllm, "metrics_fail", before[2])
        self.mod.invalidate_pool()
        prefix = {"type": "message", **msg("user", parts("Keep this ", "PRIVATE_TEST_PHRASE."))}
        expected = {**prefix, "content": "Keep this PRIVATE_TEST_PHRASE."}
        mcp = {**result(A), "output": parts("PRIVATE_TEST_PHRASE.", "第二")}
        for items, want in (([prefix], [expected]),
                            ([prefix, call(A), mcp, DEV], [expected, call(A),
                             {**result(A), "output": "PRIVATE_TEST_PHRASE.第二"}, BRIDGE, DEV]),
                            ([prefix, *TURN[1:], msg("developer", parts("Be brief."))], [expected, *TURN[1:], BRIDGE, DEV])):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
            try:
                conn.request("POST", ROUTE, json.dumps({"model": NAME, "input": items, "tools": [TOOL]}),
                             {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 200)
            finally:
                conn.close()
            self.assertEqual(Recorder.seen[-1]["input"], want)
        self.assertEqual(len(Recorder.seen), 3)
        self.assertNotIn("PRIVATE_TEST_PHRASE", str(self.lines))


if __name__ == "__main__":
    unittest.main()

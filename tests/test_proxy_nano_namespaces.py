"""Wire contract for Nano's 64-character tool name limit in Responses (#151)."""

import concurrent.futures
import http.client
import http.server
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_proxy_vllm_lane import KEY, FakeVllm, _keep_env, load_proxy

MODEL = "mistral-5-nano"
ROUTE = "/v1/responses"
NS, NAME = "n" * 30, "f" * 33
SCHEMA = {"type": "object", "properties": {"name": {"type": "string", "default": NAME}}}


def func(name):
    return {"type": "function", "name": name, "parameters": SCHEMA, "description": NAME}


def group(ns=NS, name=NAME, *others):
    return {"type": "namespace", "name": ns, "description": ns, "tools": [func(name), *others]}


def request(*groups, **kwargs):
    return {"model": MODEL, "input": "Say hi.", "tools": list(groups), **kwargs}


def raw(doc):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()


def pair(tool, index=0):
    return tool["name"], tool["tools"][index]["name"]


def item(ns, name):
    return {"type": "function_call", "name": name, "namespace": ns, "call_id": "abc123def",
            "arguments": raw({"name": name, "namespace": ns}).decode(), "id": "fc_id"}


class Names(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        os.environ["UPSTREAM"] = "http://127.0.0.1:9"
        cls.p = load_proxy("proxy_nano_namespaces")

    def setUp(self):
        self.p._SERVED.update(engine="vllm", names=(MODEL,))

    def untouched(self, data, path=ROUTE):
        out, aliases = self.p.nano_namespace_names(data, path)
        self.assertIs(out, data)
        self.assertIsNone(aliases)

    def convert(self, doc):
        data = raw(doc)
        out, aliases = self.p.nano_namespace_names(data, ROUTE + "?k=1")
        self.assertIsNotNone(aliases)
        self.assertNotEqual(data, out)
        self.untouched(out)
        return json.loads(out), aliases

    def test_exact_limit_and_other_lanes_unchanged(self):
        for size in (1, 30, 32):
            self.untouched(raw(request(group(NS, NAME[:size]))))
        doc = request(group())
        for data in (raw({**doc, "model": "inkling"}), raw(request(func("f"*65))),
                     raw(request(group(NS, "dot." + NAME))), raw(request(group("?" + NS))),
                     raw(request(tools=None)), raw(request(group(), input=[]))[:-1],
                     b'{"tools":[],' + raw(doc)[1:], raw(doc)[:-1] + b',"x":1e400}',
                     raw(request(input=[{"type": "message", "content": [group()]}]))):
            self.untouched(data)
        for route in ("/v1/responses/id", "/v1/responses/compact", "/v1/messages", "/v1/chat/completions"):
            self.untouched(raw(doc), route)
        for engine, names in (("vllm", ("qwen4",)), ("sglang", (MODEL,)), ("", ())):
            self.p._SERVED.update(engine=engine, names=names)
            self.untouched(raw(doc))

    def test_boundaries_stability_and_schema(self):
        for n, f in ((30, 33), (30, 40), (1, 64), (64, 1), (64, 64), (42, 21)):
            ns, name = "n"*n, "f"*f
            tool = group(ns, name, func("x"))
            a, aliases = self.convert(request(tool, metadata={"name": name, "namespace": ns}))
            b, _ = self.convert(request(func("other"), tool))
            self.assertEqual(a["tools"][0], b["tools"][1])
            ns2, name2 = pair(a["tools"][0])
            self.assertRegex(ns2 + "__" + name2, r"^[A-Za-z0-9_-]{1,64}$")
            self.assertLessEqual(len(ns2 + "__x"), 64)
            self.assertEqual(a["metadata"], {"name": name, "namespace": ns})
            self.assertEqual(a["tools"][0]["tools"][0], func(name2))
            self.assertEqual(a["tools"][0]["description"], ns)
            self.assertEqual(a["tools"][0]["tools"][1], func("x"))
            answer = {"tools": a["tools"], "output": [item(ns2, name2)], "metadata": a["metadata"]}
            self.assertEqual(json.loads(aliases.answer(raw(answer))),
                             {**answer, "tools": [tool], "output": [{**item(ns2, name2), "name": name, "namespace": ns}]})
        data = raw(request(group())).replace(b'"namespace"', b'"name\\u0073pace"')
        self.assertIsNotNone(self.p.nano_namespace_names(data, ROUTE)[1])

    def test_history_custom_and_loaded_tools(self):
        custom = {"type": "custom", "name": NAME + "c", "description": NS, "format": {"type": "text"}}
        tool = group(NS, NAME, custom)
        hist = [item(NS, NAME), {"type": "custom_tool_call", "namespace": NS, "name": NAME + "c",
                                "input": NAME, "call_id": "def123abc"},
                {"type": "function_call", "name": NS + "__" + NAME, "arguments": NAME, "call_id": "b"}]
        for kind in ("additional_tools", "tool_search_output"):
            extra = {"type": kind, "tools": [tool], "role": "developer"} if kind == "additional_tools" else {
                "type": kind, "tools": [tool], "call_id": "search", "status": "completed", "execution": "client"}
            a, aliases = self.convert(request(input=[extra, *hist]))
            x = a["input"][0]["tools"][0]
            s, f = pair(x)
            _, c = pair(x, 1)
            self.assertEqual(a["input"][1:], [{**hist[0], "namespace": s, "name": f},
                                              {**hist[1], "namespace": s, "name": c},
                                              {**hist[2], "name": s + "__" + f}])
            self.assertEqual(json.loads(aliases.answer(raw({"output": a["input"][1:3]})))["output"], hist[:2])
            self.assertEqual(x, self.convert(request(tool))[0]["tools"][0])
        history, _ = self.convert(request(input=hist[:1]))
        self.assertEqual(history["input"][0], {**hist[0], "namespace": s, "name": f})

    def test_short_choice_in_an_adapted_request_retains_its_group(self):
        choice = {"type": "function", "name": "local", "namespace": "short"}
        a, aliases = self.convert(request(group(), group("short", "local"), tool_choice=choice))
        self.assertEqual(a["tool_choice"], {"type": "function", "name": "short__local"})
        response = {"tool_choice": a["tool_choice"], "output": [item("short", "local")]}
        self.assertEqual(json.loads(aliases.answer(raw(response))), {**response, "tool_choice": choice})

    def test_a_completed_envelope_cannot_confirm_an_unfinished_action(self):
        doc, aliases = self.convert(request(group()))
        call = item(*pair(doc["tools"][0]))
        for envelope in ({"status": "completed"}, {}):
            for state in ("in_progress", "incomplete"):
                with self.subTest(envelope=envelope, state=state), self.assertRaises(self.p.NanoToolError):
                    aliases.answer(raw({**envelope, "output": [{**call, "status": state}]}))
        for state in ("in_progress", "queued"):
            with self.subTest(state=state), self.assertRaises(self.p.NanoToolError):
                aliases.answer(raw({"status": state, "output": [call]}))
        for state in ("failed", "incomplete", "cancelled"):
            result = json.loads(aliases.answer(raw({"status": state, "output": [call]})))
            self.assertEqual(result, {"status": state, "output": []})

    def test_whole_answer_requires_distinct_confirmed_client_calls(self):
        doc, aliases = self.convert(request(group()))
        call = item(*pair(doc["tools"][0]))
        for second in ({**call, "id": "fc_2"}, {**call, "id": None, "call_id": ""}):
            with self.subTest(second=second), self.assertRaises(self.p.NanoToolError):
                aliases.answer(raw({"status": "completed", "output": [call, second]}))
        # A failed server-side search is context, not an instruction to the client.
        search = {"type": "web_search_call", "status": "failed", "id": "ws_1"}
        result = json.loads(aliases.answer(raw({"status": "completed", "output": [search, call]})))
        self.assertEqual(result["output"][0], search)
        self.assertEqual(result["output"][1]["name"], NAME)

    def test_choices_keep_exact_precedence(self):
        for choice in ({"type": "function", "name": NAME}, {"type": "function", "name": NS + "__" + NAME},
                       {"type": "function", "namespace": NS, "name": NAME}):
            a, aliases = self.convert(request(group(), tool_choice=choice))
            flat = "__".join(pair(a["tools"][0]))
            self.assertEqual(a["tool_choice"]["name"], flat)
            restored = aliases.answer(raw({"tool_choice": a["tool_choice"]}))
            self.assertEqual(json.loads(restored)["tool_choice"], choice)
        choice = {"type": "function", "name": NAME}
        a, _ = self.convert(request(group(), func(NAME), tool_choice=choice))
        self.assertEqual(a["tool_choice"], choice)
        other = group("other")
        self.convert(request(group(), other))
        with self.assertRaises(self.p.NanoNameConflict):
            self.convert(request(group(), other, tool_choice=choice))

    def test_collisions_rejected_before_forwarding(self):
        aliased, _ = self.convert(request(group()))
        ns, name = pair(aliased["tools"][0])
        tools = [group(), group(NS, NAME + "g")]
        self.assertEqual(len({pair(t) for t in self.convert(request(*tools))[0]["tools"]}), 2)
        for doc in (request(group(), func(ns + "__" + name)), request(group(), group(ns, name)),
                    request(group(), group("a__b", "c"), group("a", "b__c")),
                    request(group(), input=[{"type": "tool_search_output", "tools": [func(ns + "__" + name)]}]),
                    request(group(), tool_choice={"type": "function", "name": ns + "__" + name})):
            with self.assertRaises(self.p.NanoNameConflict):
                self.convert(doc)

    def test_identical_names_of_different_tool_types_do_not_merge(self):
        custom = {"type": "custom", "name": NAME, "description": NS, "format": {"type": "text"}}
        choice = {"type": "function", "name": NAME}
        for doc in (request(group(NS, NAME, custom), tool_choice=choice),
                    request(group(NS, NAME, custom)),
                    request(group(NS, NAME, func(NAME)), tool_choice=choice),
                    request(group(), group(), tool_choice=choice),
                    request(group(), input=[{"type": "additional_tools", "role": "developer",
                                             "tools": [{**group(), "tools": [custom]}]}])):
            with self.assertRaises(self.p.NanoNameConflict):
                self.convert(doc)
        extra = {"type": "additional_tools", "role": "developer", "tools": [group()]}
        self.convert(request(group(), input=[extra, extra], tool_choice=choice))

    def test_history_does_not_reactivate_a_removed_tool(self):
        out, aliases = self.convert(request(input=[item(NS, NAME)]))
        history = out["input"][0]
        flat = history["namespace"] + "__" + history["name"]
        call = {**history, "namespace": None, "name": flat}
        for emitted in (call, history, {**call, "type": "custom_tool_call"}):
            with self.assertRaises(self.p.NanoToolError):
                aliases.answer(raw({"output": [emitted]}))
            for kind in ("response.output_item.added", "response.output_item.done"):
                record = b"data: " + raw({"type": kind, "item": emitted})
                with self.assertRaises(self.p.NanoToolError):
                    aliases.event(record)
        done = {"type": "response.function_call_arguments.done", "name": flat, "item_id": "fc_id",
                "arguments": call["arguments"]}
        with self.assertRaises(self.p.NanoToolError):
            aliases.event(b"data: " + raw(done))
        with self.assertRaises(self.p.NanoNameConflict):
            self.convert(request(input=[item(NS, NAME), {**call, "call_id": "new"}]))

    def test_current_flat_tool_with_unchanged_namespaced_history(self):
        old = item("mcp__srv", "tool")
        flat = "mcp__srv__tool"
        choice = {"type": "function", "name": flat}
        doc = request(group(), func(flat), input=[old], tool_choice=choice)
        out, aliases = self.convert(doc)
        self.assertEqual(out["input"], [old])
        self.assertEqual(out["tools"][1], func(flat))
        self.assertEqual(out["tool_choice"], choice)
        call = {**old, "name": flat, "namespace": None}
        self.assertEqual(json.loads(aliases.answer(raw({"output": [call]})))["output"], [call])
        # A previously used name cannot become an alias.
        a, b = pair(out["tools"][0])
        with self.assertRaises(self.p.NanoNameConflict):
            self.convert(request(group(), input=[item(a, b)]))

    def test_aliased_calls_must_use_the_current_tool_type(self):
        custom = {"type": "custom", "name": NAME, "format": {"type": "text"}}
        for tool, wrong in ((group(), "custom_tool_call"), ({**group(), "tools": [custom]}, "function_call")):
            out, aliases = self.convert(request(tool))
            call = {**item(*pair(out["tools"][0])), "type": wrong}
            with self.assertRaises(self.p.NanoToolError):
                aliases.answer(raw({"output": [call]}))
            with self.assertRaises(self.p.NanoToolError):
                aliases.event(b"data: " + raw({"type": "response.output_item.done", "item": call}))

    def test_different_pairs_with_equal_member_names_remain_distinct(self):
        tools = [group("a" * 50, NAME), group("b" * 50, NAME)]
        a, aliases = self.convert(request(*tools))
        calls = [{**item(*pair(g)), "call_id": f"call_{i}", "id": f"fc_{i}"} for i, g in enumerate(a["tools"])]
        self.assertEqual(len({c["namespace"] for c in calls}), 2)
        result = json.loads(aliases.answer(raw({"output": calls})))
        self.assertEqual([c["name"] for c in result["output"]], [NAME, NAME])
        self.assertEqual([c["namespace"] for c in result["output"]], [g["name"] for g in tools])

    def test_search_does_not_shadow_an_exact_original(self):
        declared = func("a__x")
        extra = {"type": "tool_search_output", "tools": [group("a", "x")], "execution": "client",
                 "status": "completed", "call_id": "id"}
        choice = {"type": "function", "name": declared["name"]}
        a, _ = self.convert(request(group(), declared, input=[extra], tool_choice=choice))
        self.assertEqual(a["tool_choice"], choice)
        self.assertEqual(a["tools"][1], declared)
        self.assertEqual(a["input"], [extra])
        x = group()
        search = {**extra, "tools": [x]}
        parent = group("a" * 50, NAME)
        a, _ = self.convert(request(parent, input=[search]))
        self.assertEqual(a["input"][0]["tools"], self.convert(request(group()))[0]["tools"])

    def test_empty_namespace_retains_its_identity_when_populated(self):
        ns = "m" * 44
        empty = {**group(ns), "tools": []}
        tool = group(ns, NAME)
        extra = {"type": "additional_tools", "role": "developer", "tools": [tool]}
        a, aliases = self.convert(request(empty, input=[extra]))
        self.assertEqual(a["tools"][0]["name"], a["input"][0]["tools"][0]["name"])
        self.assertEqual(json.loads(aliases.answer(raw({"tools": a["tools"]})))["tools"], [empty])

    def test_no_aliases_for_stored_history_or_background(self):
        for docs in ({"background": True, "store": True}, {"previous_response_id": "resp_prior"}):
            self.untouched(raw(request(group(), **docs)))

    def test_enabled_connectors_keep_their_unchanged_tools_only(self):
        flat = func("list_files")
        custom = {"type": "custom", "name": "patch", "format": {"type": "text"}}
        search = {"type": "tool_search", "execution": "client"}
        loaded = {"type": "tool_search_output", "execution": "client", "call_id": "tsc",
                  "tools": [func("fetch"), func("tool_search"), {**custom, "name": "list_files"}]}
        _, aliases = self.convert(request(group(), flat, custom, search, group("docs", "get"), input=[loaded]))
        find = {"type": "tool_search_call", "execution": "client", "arguments": {}, "call_id": "tsc"}
        for call in (item(None, "list_files"), item(None, "fetch"), item("docs", "get"), find,
                     {"type": "custom_tool_call", "name": "patch", "input": "a", "call_id": "c1"}):
            self.assertEqual(json.loads(aliases.answer(raw({"output": [call]})))["output"], [call])
        for call in (item(None, "no_such_tool"), item(None, "get"), item("docs", "list_files"),
                     item(None, "patch"), item(None, "tool_search"), {**find, "execution": "server"},
                     {"type": "custom_tool_call", "name": "list_files", "input": "a", "call_id": "c2"}):
            with self.subTest(call=call), self.assertRaises(self.p.NanoToolError):
                aliases.answer(raw({"output": [call]}))
        _, no_search = self.convert(request(group()))
        with self.assertRaises(self.p.NanoToolError):
            no_search.answer(raw({"output": [find]}))

    def test_explicit_choice_also_blocks_unnamed_tool_calls(self):
        search = {"type": "tool_search", "execution": "client"}
        other = {"type": "tool_search_call", "execution": "client", "arguments": {}, "call_id": "tsc_1"}
        for choice in ("none", {"type": "function", "name": NAME}, "auto"):
            _, aliases = self.convert(request(group(), search, tool_choice=choice))
            reply = raw({"output": [other]})
            stream = b"data: " + raw({"type": "response.output_item.added", "item": other}) + b"\n\n"
            if choice == "auto":
                self.assertEqual(json.loads(aliases.answer(reply)), json.loads(reply))
                self.assertEqual(aliases.event(stream), stream)
                continue
            with self.assertRaises(self.p.NanoToolError):
                aliases.answer(reply)
            with self.assertRaises(self.p.NanoToolError):
                aliases.event(stream)

    def test_metadata_sse_is_not_json(self):
        _, aliases = self.convert(request(group()))
        for record in (b': "name"\ndata: [DONE]\n\n', b'id: \\user\ndata: [DONE]\r\n\r\n',
                       b'data: [DONE]\n: \\u006eame\n\n'):
            self.assertEqual(aliases.event(record), record)

    def test_events_only_restore_protocol_fields(self):
        out, aliases = self.convert(request(group()))
        ns, name = pair(out["tools"][0])
        call = item(ns, name)
        expected = {**call, "name": NAME, "namespace": NS}
        for ending in (b"\n", b"\r\n"):
            for kind in ("response.output_item.added", "response.output_item.done"):
                first = b": keep" + ending + b"id: 42" + ending + b"event: " + kind.encode() + ending
                prefix = first + b'data: {"type":"' + kind.encode() + b'",' + ending + b'data: "item":'
                record = prefix + raw(call) + b"}" + 2 * ending
                result = aliases.event(record)
                self.assertTrue(result.startswith(first))
                self.assertTrue(result.endswith(2 * ending))
                self.assertEqual(json.loads(result[len(first):].removeprefix(b"data: ")), {"type": kind, "item": expected})
        for kind in ("created", "in_progress", "completed", "failed", "incomplete"):
            event = {"type": "response." + kind, "response": {"output": [call], "tools": out["tools"]}}
            result = aliases.event(b"data: " + raw(event))
            output = [] if kind in ("failed", "incomplete") else [expected]
            self.assertEqual(json.loads(result[6:]), {**event, "response": {"output": output, "tools": [group()]}})
        done = {"type": "response.function_call_arguments.done", "name": name, "item_id": "fc_id",
                "arguments": call["arguments"]}
        self.assertEqual(json.loads(aliases.event(b"data: " + raw(done))[6:]), {**done, "name": NAME})
        for record in (b"data: [DONE]\n\n", b": ping\n\n", b"data: {}\n\n",
                       b"data: " + raw({"type": "response.output_text.delta", "delta": raw(call).decode()}) + b"\n\n",
                       b"data: " + raw({"type": "response.function_call_arguments.delta", "delta": name}) + b"\n\n",
                       b"data: " + raw({"type": "response.output_item.done", "item": {**call, "type": "message"}})):
            self.assertEqual(aliases.event(record), record)


class Reflect(FakeVllm):
    hits: ClassVar[list] = []
    confirm = threading.Event()

    def do_POST(self):
        if self.refused(self.path):
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.hits.append((body, self.headers.get("Accept-Encoding")))
        if self.path.partition("?")[0] != ROUTE:
            self._json(400, {"error": "route"})
            return
        ns, name = pair(body["tools"][0])
        if len(ns + "__" + name) > 64:
            self._json(400, {"error": {"message": "Function name too long"}})
            return
        call = item(ns, name)
        custom = body.get("metadata", {}).get("custom")
        if custom:
            call.pop("arguments")
            call.update(type="custom_tool_call", input="private text about aliyuncs.com")
        answer = {"id": "resp_1", "object": "response", "status": "completed", "output": [call],
                  "usage": {"output_tokens": 23}, "tools": body["tools"]}
        if body.get("metadata", {}).get("cut"):
            self.send_response(200)
            sse = body.get("stream")
            self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
            self.send_header("Content-Length", "4096")
            self.send_header("Connection", "close")
            self.end_headers()
            if sse:
                prefix = b'data: {"type":"response.output_item.added","item":{"type":"function_call",'
                tail = b'"name":"abc' if body['metadata']['cut'] == 'after' else b''
                self.wfile.write(prefix + tail)
            else:
                self.wfile.write(b'{"id":"resp_1","output":[')
            self.close_connection = True
            return
        if body.get("metadata", {}).get("partial"):
            # At max_output_tokens the model can have emitted only a prefix
            # of the name. The API reports an incomplete call, not a choice.
            call.update(namespace=None, name=(ns + "__" + name)[:43], status="incomplete")
            answer.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
        if not body.get("stream"):
            self._json(200, answer)
            return
        events = [{"type": "response.output_item.added", "item": call},
                  {"type": "response.function_call_arguments.done", "name": name, "item_id": "fc_id"},
                  {"type": "response.output_item.done", "item": call},
                  {"type": "response.completed", "response": answer}]
        if custom:
            events[0]["item"] = {**call, "input": ""}
            events.pop(1)
            if custom == "pieces":
                events[1:1] = [{"type": "response.custom_tool_call_input.delta", "delta": part, "output_index": 0}
                               for part in ("private text about ali", "yuncs.com")]
            if custom == "done":
                events.insert(1, {"type": "response.custom_tool_call_input.done", "input": call["input"],
                                  "output_index": 0})
            for event in events[:-1]:
                event["output_index"] = 0
        if body.get("metadata", {}).get("partial"):
            events[0]["item"] = {**call, "status": "in_progress"}
            events[1]["name"] = call["name"]
            events[-1]["type"] = "response.incomplete"
        batch = body.get("metadata", {}).get("batch")
        if batch:
            second = {**call, "call_id": "id2", "id": "fc_2"}
            if batch == "wrong":
                second["type"] = "custom_tool_call"
            if batch == "unknown":
                second.update(namespace=None, name="no_such_tool")
            if batch == "expired":
                old = body["input"][0]
                second.update(namespace=None, name=old["namespace"] + "__" + old["name"])
            if batch == "duplicate":
                second["call_id"] = call["call_id"]
            answer["output"].append(second)
            events[-1:-1] = [{"type": "response.output_item.added", "item": second},
                              {"type": "response.output_item.done", "item": second}]
            if batch == "expired":
                events.insert(-2, {"type": "response.function_call_arguments.done", "name": second["name"],
                                   "item_id": "fc_2"})
                answer.update(status="incomplete", incomplete_details={"reason": "max_output_tokens"})
                events[-1]["type"] = "response.incomplete"
            if batch == "missing":
                events.pop()
            if batch in ("incomplete", "failed"):
                events[-1]["type"] = "response." + batch
                answer["status"] = batch
            if batch == "different":
                answer["output"][1] = {**second, "arguments": "{}"}
            if batch == "metadata":
                answer["output"][1] = {**second, "status": "completed", "caller": None}
            events.insert(0, {"type": "response.reasoning_text.delta", "delta": "Before any tool"})
        payload = b"".join(b"event: " + e["type"].encode() + b"\r\ndata: " + raw(e) + b"\r\n\r\n" for e in events)
        if body.get("metadata", {}).get("bad"):
            payload = b'event: response.output_item.added\ndata: {"type":"response.output_item.added","name":}\n\n'
        if body.get("metadata", {}).get("tail"):
            payload = payload.rstrip(b"\r\n")
            if body["metadata"]["tail"] == "one":
                payload += b"\r\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if batch == "pause":
            end = payload.index(b"event: response.completed")
            self.wfile.write(payload[:end])
            self.wfile.flush()
            if not self.confirm.wait(8):
                self.close_connection = True
                return
            payload = payload[end:]
        for i in range(0, len(payload), 17):
            self.wfile.write(payload[i:i+17])
            self.wfile.flush()


class ThroughProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _keep_env(cls)
        for key, value in (("served", MODEL), ("owner", "vllm"), ("metrics_fail", False)):
            cls.addClassCleanup(setattr, FakeVllm, key, getattr(FakeVllm, key))
            setattr(FakeVllm, key, value)
        cls.engine = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Reflect)
        cls.addClassCleanup(cls.engine.server_close)
        threading.Thread(target=cls.engine.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.engine.shutdown)
        os.environ.update(UPSTREAM=f"http://127.0.0.1:{cls.engine.server_port}", CLIENT_IO_S="5",
                          PROMPT_CEILING_TOKENS="0", FLASH_PROMPT_CEILING_TOKENS="0")
        cls.p = load_proxy("proxy_nano_namespace_http")
        cls.p._api_key = lambda: KEY
        cls.lines = []
        cls.p.log = cls.lines.append
        cls.server = cls.p.Server(("127.0.0.1", 0), cls.p.H)
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        Reflect.hits.clear()
        self.p.invalidate_pool()

    def post(self, doc):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            conn.request("POST", ROUTE, raw(doc), {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json",
                                                    "Accept-Encoding": "gzip, deflate"})
            resp = conn.getresponse()
            return resp.status, resp.read()
        finally:
            conn.close()

    def test_codex_history_and_stream(self):
        for stream, tail in ((False, False), (True, False), (True, True)):
            with self.subTest(stream=stream, tail=tail):
                doc = request(group(), stream=stream, metadata={"tail": str(int(tail)) if tail else ""},
                              input=[{"role": "user", "content": [{"type": "input_text", "text": "Hi"}]},
                                     item(NS, NAME), {"type": "function_call_output", "call_id": "abc123def", "output": "OK"},
                                     {"role": "developer", "content": "Go."}])
                status, data = self.post(doc)
                self.assertEqual(status, 200)
                lowered, encoding = Reflect.hits[-1]
                self.assertEqual(encoding, "identity")
                s, f = pair(lowered["tools"][0])
                self.assertLessEqual(len(s + "__" + f), 64)
                self.assertEqual(lowered["input"][0]["content"], "Hi")
                self.assertEqual(lowered["input"][1], {**item(NS, NAME), "name": f, "namespace": s})
                self.assertEqual(lowered["input"][-2:], [{"role": "user", "content": ""}, doc["input"][-1]])
                want = {**item(s, f), "name": NAME, "namespace": NS}
                if stream:
                    events = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: {")]
                    self.assertEqual(len(events), 4)
                    self.assertEqual(events[0]["item"], want)
                    self.assertEqual(events[1]["name"], NAME)
                    self.assertEqual(events[2]["item"], want)
                    result = events[-1]["response"]
                else:
                    result = json.loads(data)
                self.assertEqual(result["output"], [want])
                self.assertEqual(result["tools"], doc["tools"])
                self.assertEqual(result["usage"], {"output_tokens": 23})
        self.assertNotIn(NAME, str(self.lines))

    def test_missing_pool_does_not_skip_the_first_request(self):
        def unknown_pool():
            self.p.invalidate_pool()
        with patch.object(self.p, "pool_tokens", side_effect=unknown_pool):
            status, data = self.post(request(group()))
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data)["tools"], [group()])
        self.assertEqual(len(Reflect.hits), 1)
        self.assertLessEqual(len("__".join(pair(Reflect.hits[0][0]["tools"][0]))), 64)

    def test_ambiguous_request_local_error_and_too_big_answer(self):
        status, data = self.post(request(group(), group("other"), tool_choice={"type": "function", "name": NAME}))
        self.assertEqual(status, 400)
        self.assertNotIn(NAME, data.decode())
        self.assertEqual(len(Reflect.hits), 0)
        with patch.object(self.p, "PAIR_ANSWER_MAX", 64):
            status, data = self.post(request(group()))
            self.assertEqual(status, 502)
            self.assertNotIn(NAME, data.decode())

    def test_named_choice_cannot_dispatch_another_tool(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                doc = request(group(NS, NAME, func("alternate")), stream=stream,
                              tool_choice={"type": "function", "name": "alternate"})
                if stream:
                    with self.assertRaises(http.client.IncompleteRead) as cut:
                        self.post(doc)
                    data = cut.exception.partial
                else:
                    status, data = self.post(doc)
                    self.assertEqual(status, 502)
                self.assertIn(b"different tool", data)
                self.assertNotIn(b"function_call", data)
                self.assertNotIn(NAME.encode(), data)

    def test_a_rejected_late_call_does_not_expose_the_first_one_to_retries(self):
        for batch in ("wrong", "duplicate", "missing", "different", "unknown"):
            with self.subTest(batch=batch), patch.object(self.p.H, "_engine_end") as died:
                with self.assertRaises(http.client.IncompleteRead) as cut:
                    self.post(request(group(), stream=True, metadata={"batch": batch}))
                died.assert_not_called()
                self.assertIn(b"Before any tool", cut.exception.partial)
                self.assertNotIn(b"function_call", cut.exception.partial)
                self.assertNotIn(b"abc123def", cut.exception.partial)
                self.assertNotIn(NAME.encode(), cut.exception.partial)

    def test_incomplete_or_failed_response_preserves_the_reason_without_dispatch(self):
        for batch in ("incomplete", "failed"):
            status, data = self.post(request(group(), stream=True, metadata={"batch": batch}))
            self.assertEqual(status, 200)
            events = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: {")]
            self.assertEqual([e["type"] for e in events], ["response.reasoning_text.delta", "response." + batch])
            self.assertEqual(events[-1]["response"]["status"], batch)
            self.assertEqual(events[-1]["response"]["output"], [])
            self.assertNotIn(b"abc123def", data)

    def test_truncated_batch_can_end_with_a_stale_flat_name(self):
        old = item("older_" + NS, NAME)
        status, data = self.post(request(group(), input=[old], stream=True, metadata={"batch": "expired"}))
        self.assertEqual(status, 200)
        events = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: {")]
        self.assertEqual([e["type"] for e in events], ["response.reasoning_text.delta", "response.incomplete"])
        result = events[-1]["response"]
        self.assertEqual(result["incomplete_details"]["reason"], "max_output_tokens")
        self.assertEqual(result["usage"], {"output_tokens": 23})
        self.assertEqual(result["output"], [])

    def test_truncation_in_a_name_is_not_a_different_tool(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                status, data = self.post(request(group(), stream=stream, metadata={"partial": "1"},
                                                 tool_choice={"name": NAME, "type": "function"}))
                self.assertEqual(status, 200)
                if stream:
                    events = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: {")]
                    self.assertEqual([e["type"] for e in events], ["response.incomplete"])
                    result = events[-1]["response"]
                else:
                    result = json.loads(data)
                self.assertEqual(result["status"], "incomplete")
                self.assertEqual(result["incomplete_details"]["reason"], "max_output_tokens")
                self.assertEqual(result["usage"], {"output_tokens": 23})
                self.assertEqual(result["output"], [])
                self.assertEqual(result["tools"], [group()])
                self.assertNotIn(b"abc123def", data)

    def test_normalized_status_fields_do_not_change_the_action(self):
        status, data = self.post(request(group(), stream=True, metadata={"batch": "metadata"}))
        self.assertEqual(status, 200)
        events = [json.loads(line[6:]) for line in data.splitlines() if line.startswith(b"data: {")]
        self.assertEqual(events[-1]["type"], "response.completed")
        self.assertEqual(len(events[-1]["response"]["output"]), 2)

    def test_only_complete_batches_of_calls_are_released_in_original_order(self):
        for tail in (False, True, "one"):
            status, data = self.post(request(group(), stream=True, metadata={"batch": "both", "tail": tail}))
            self.assertEqual(status, 200)
            # An SSE reader discards an unfinished record at end of file.
            records = data.replace(b"\r\n", b"\n").split(b"\n\n")
            self.assertEqual(records[-1], b"")
            events = [json.loads(line[6:]) for rec in records[:-1] for line in rec.splitlines()
                      if line.startswith(b"data: {")]
            self.assertEqual(events[0]["delta"], "Before any tool")
            calls = [e["item"] for e in events if e["type"] == "response.output_item.done"]
            self.assertEqual([x["call_id"] for x in calls], ["abc123def", "id2"])
            self.assertEqual([x["name"] for x in calls], [NAME, NAME])
            self.assertEqual(calls, events[-1]["response"]["output"])

    def test_prefix_reaches_the_client_while_the_engine_waits_to_confirm_the_batch(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(conn.close)
        with patch.object(Reflect, "confirm", threading.Event()) as confirm:
            try:
                body = raw(request(group(), stream=True, metadata={"batch": "pause"}))
                conn.request("POST", ROUTE, body, {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
                resp = conn.getresponse()
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.readline().strip(), b"event: response.reasoning_text.delta")
                self.assertIn(b"Before any tool", resp.readline())
                self.assertIn(resp.readline(), (b"\n", b"\r\n"))
            finally:
                confirm.set()
            rest = resp.read()
            self.assertIn(b"event: response.completed", rest)
            self.assertEqual(rest.count(b"event: response.output_item.done"), 2)

    def test_custom_tool_target_uses_the_restored_name_without_logging_input(self):
        for mode in ("whole", "pieces", "done", "item"):
            with self.subTest(mode=mode):
                self.lines.clear()
                target = group()
                target["tools"] = [{"type": "custom", "name": NAME, "format": {"type": "text"}}]
                status, data = self.post(request(target, stream=mode != "whole", metadata={"custom": mode}))
                self.assertEqual(status, 200)
                self.assertIn(b"private text about aliyuncs.com", data)
                for _ in range(50):
                    if any("TOOL TARGET" in line for line in self.lines):
                        break
                    threading.Event().wait(0.01)
                hits = [line for line in self.lines if "TOOL TARGET" in line]
                self.assertEqual(len(hits), 1)
                self.assertIn(f"TOOL TARGET aliyuncs.com in a {NAME} call", hits[0])
                self.assertNotIn("private text", str(self.lines))

    def test_tool_buffer_overflow_never_releases_an_action(self):
        with patch.object(self.p, "PAIR_ANSWER_MAX", 128), self.assertRaises(http.client.IncompleteRead) as cut:
            self.post(request(group(), stream=True, metadata={"batch": "both"}))
        self.assertIn(b"Before any tool", cut.exception.partial)
        self.assertNotIn(b"function_call", cut.exception.partial)

    def test_network_cut_remains_an_engine_cut(self):
        for definition in (group("short", "ok"), group()):
            with self.subTest(ns=definition["name"]), patch.object(self.p.H, "_engine_cut") as cut:
                with self.assertRaises(http.client.IncompleteRead) as caught:
                    self.post(request(definition, metadata={"cut": "1"}))
                cut.assert_called_once()
                self.assertNotIn(b"Cannot restore", caught.exception.partial)

    def test_cut_sse_with_content_length_is_never_an_alias_error(self):
        for where in ("before", "after"):
            with self.subTest(where=where), patch.object(self.p.H, "_engine_end") as died:
                with self.assertRaises(http.client.IncompleteRead) as cut:
                    self.post(request(group(), stream=True, metadata={"cut": where}))
                self.assertEqual(cut.exception.partial, b"")
                died.assert_called_once()

    def test_unreadable_tool_event_does_not_mark_the_local_engine_dead(self):
        with patch.object(self.p.H, "_engine_end") as died:
            with self.assertRaises(http.client.IncompleteRead):
                self.post(request(group(), stream=True, metadata={"bad": "1"}))
            died.assert_not_called()
        self.assertEqual(self.post(request(group()))[0], 200)

    def test_concurrent_requests_have_separate_names(self):
        docs = [request(group(NS + str(i), NAME + str(i))) for i in range(6)]
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for doc, (status, data) in zip(docs, pool.map(self.post, docs)):
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(data)["tools"], doc["tools"])


if __name__ == "__main__":
    unittest.main()

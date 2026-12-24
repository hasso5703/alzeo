#!/usr/bin/env python3
"""The proxy and the Muse Glimmer 1.5 30B lane (keepalive-proxy v6.76): its served name is a lane of the pair's routes, a
request's reasoning level reaches its chat template as one of the four it takes, the tools Claude Code's ToolSearch loads
reach it in words, and System One is refused on it.

What the engine does with each level, read in SGLang at the image's commit (871b8b40) and in the checkpoint's
chat_template.jinja: the template takes low, medium, high and xhigh, raises on any other (SGLang answers 400), and
renders xhigh when none is named. SGLang's Anthropic route writes max for an xhigh, and refuses thinking disabled."""
import importlib.util
import json
import pathlib
import time
import unittest
from unittest import mock
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
SERVED = "muse-glimmer-1.5-30b"
CHAT, RESPONSES = "/v1/chat/completions", "/v1/responses"
MESSAGES, COUNT = "/v1/messages", "/v1/messages/count_tokens"
TAKEN = ("low", "medium", "high", "xhigh")
# what each level the template refuses becomes
BECOMES = {"none": "low", "off": "low", "minimal": "low", "max": "xhigh", "ultra": "xhigh"}


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, REPO / where(rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kp = load("kproxy_muse_glimmer", "keepalive-proxy.py")

    def setUp(self):
        self.serving((SERVED,))

    def serving(self, names, engine="sglang"):
        saved = self.kp.served_models, dict(self.kp._SERVED)
        self.kp.served_models = lambda: names
        self.kp._SERVED.update(names=names, engine=engine, ts=time.time())
        self.addCleanup(lambda: (setattr(self.kp, "served_models", saved[0]), self.kp._SERVED.clear(),
                                 self.kp._SERVED.update(saved[1])))


class TheLevels(Base):
    """Through the proxy's whole chain of translations (_served_name), as a request goes."""

    def relayed(self, body, path=CHAT):
        """What the engine receives for this body."""
        handler = mock.Mock(path=path, _peer="test")
        with mock.patch.object(self.kp, "follow_engine_restarts"), mock.patch.object(self.kp, "log") as said:
            out = self.kp.H._served_name(handler, json.dumps(body).encode())
        self.said = [c.args[0] for c in said.call_args_list]
        return json.loads(out)

    def body(self, **more):
        return {"model": SERVED, "max_tokens": 64, "messages": [{"role": "user", "content": "hi"}], **more}

    def test_a_chat_level_becomes_one_the_template_takes_wherever_it_is_named(self):
        for asked, sent in {**BECOMES, **{level: level for level in TAKEN}}.items():
            with self.subTest(level=asked):
                got = self.relayed(self.body(reasoning_effort=asked))
                # "off" and "ultra" are not in SGLang's own list: the proxy moves them where the template reads them
                self.assertEqual(got.get("reasoning_effort") or got["chat_template_kwargs"]["reasoning_effort"], sent)
                self.assertNotIn("enable_thinking", got.get("chat_template_kwargs") or {},
                                 "the template does not read it: none came out as the highest level")
                got = self.relayed(self.body(chat_template_kwargs={"reasoning_effort": asked}))
                self.assertEqual(got["chat_template_kwargs"], {"reasoning_effort": sent})
                got = self.relayed(self.body(reasoning={"effort": asked}))
                self.assertEqual(got["reasoning"], {"effort": sent})

    def test_a_chat_that_turns_the_reasoning_off_gets_the_lowest_level(self):
        """enable_thinking false (the Qwen lanes' way, and the cockpit's smoke generation) or a thinking disabled: this
        template reads neither, and reasoned at its highest. It wins over a level beside it."""
        for asked in ({"chat_template_kwargs": {"enable_thinking": False}}, {"thinking": {"type": "disabled"}},
                      {"chat_template_kwargs": {"enable_thinking": False, "reasoning_effort": "high"}},
                      {"thinking": {"type": "disabled"}, "chat_template_kwargs": {"enable_thinking": False}},
                      {"thinking": {"type": "disabled"}, "reasoning_effort": "max"}):
            with self.subTest(asked=asked):
                got = self.relayed(self.body(**asked))
                self.assertEqual(got["chat_template_kwargs"], {"reasoning_effort": "low"}, "SGLang takes this one first")
                self.assertNotIn("thinking", got)

    def test_a_responses_level_too(self):
        for asked, sent in BECOMES.items():
            with self.subTest(level=asked):
                got = self.relayed({"model": SERVED, "input": "hi", "reasoning": {"effort": asked, "summary": "auto"}},
                                   RESPONSES)
                self.assertEqual(got["reasoning"], {"effort": sent, "summary": "auto"})

    def test_a_chat_level_named_where_only_sglang_reads_it_too(self):
        """Its ChatCompletionRequest also takes a level from thinking.effort and from reasoning.reasoning_effort (protocol.py):
        max or none written there was a 400 all the same."""
        for asked, sent in {**BECOMES, **{level: level for level in TAKEN}}.items():
            with self.subTest(level=asked):
                got = self.relayed(self.body(thinking={"type": "enabled", "effort": asked}))
                self.assertEqual(got["thinking"], {"type": "enabled", "effort": sent})
                got = self.relayed(self.body(reasoning={"reasoning_effort": asked}))
                self.assertEqual(got["reasoning"], {"reasoning_effort": sent})

    def test_on_messages_the_highest_level_is_said_by_naming_none(self):
        """Claude Code at xhigh or max: SGLang writes max for an xhigh, so an xhigh written there was refused as well."""
        for path in (MESSAGES, COUNT):
            for asked in ("xhigh", "max", "ultra"):
                with self.subTest(path=path, level=asked):
                    got = self.relayed(self.body(output_config={"effort": asked, "format": None},
                                                 thinking={"type": "adaptive"}), path)
                    self.assertEqual(got["output_config"], {"format": None})
                    self.assertEqual(got["thinking"], {"type": "adaptive"})
            for asked, sent in (("minimal", "low"), ("none", "low"), ("low", "low"), ("medium", "medium"), ("high", "high")):
                with self.subTest(path=path, level=asked):
                    for thinking in ({"type": "adaptive", "display": "omitted"}, {"type": "enabled", "budget_tokens": 1024}):
                        got = self.relayed(self.body(output_config={"effort": asked}, thinking=thinking), path)
                        self.assertEqual((got["output_config"], got["thinking"]), ({"effort": sent}, thinking))

    def test_on_messages_a_thinking_turned_off_becomes_the_lowest_level(self):
        """Claude Code with its thinking off sends no thinking field and its effort still (MAX_THINKING_TOKENS=0 or
        CLAUDE_CODE_DISABLE_THINKING=1, captured on 2026-12-17: tests/test_deepseek_lane.py): the model reasoned at that
        level, and at its highest when none was named. Off as the Messages API means it, so low, over a level beside it. A
        client that writes disabled, which SGLang refuses ("always-on and cannot be disabled"), gets the same."""
        for path in (MESSAGES, COUNT):
            for off in ({}, {"thinking": None}, {"thinking": {"type": "disabled"}}):
                for more in ({}, {"output_config": {"effort": "high"}}, {"output_config": {"effort": "xhigh"}},
                             {"output_config": {"effort": "max", "format": None}}, {"output_config": None}):
                    with self.subTest(path=path, off=off, more=more):
                        got = self.relayed(self.body(**off, **more), path)
                        self.assertIsNone(got.get("thinking"))
                        self.assertEqual(got["output_config"], {**(more.get("output_config") or {}), "effort": "low"})

    def test_the_journal_says_it_once_a_level_and_never_the_request(self):
        self.kp._effort_move_logged._seen.clear()
        self.relayed(self.body(reasoning_effort="max"))
        self.assertEqual(self.said, ["test reasoning asked as max, which Muse Glimmer does not take as it is: relayed as its "
                                     "highest level, xhigh"])
        self.relayed(self.body(reasoning_effort="max"))
        self.assertEqual(self.said, [])
        self.relayed(self.body(thinking={"type": "disabled"}), MESSAGES)
        self.assertEqual(self.said, ["test reasoning asked as off (thinking disabled), which Muse Glimmer does not take as it "
                                     "is: relayed as its lowest, low (it always reasons)"])
        self.relayed(self.body(), MESSAGES)
        self.assertEqual(self.said, ["test reasoning asked as off (no thinking field), which Muse Glimmer does not take as it "
                                     "is: relayed as its lowest, low (it always reasons)"])

    def test_what_it_does_not_translate_goes_as_it_came(self):
        for path, more in ((CHAT, {}), (CHAT, {"reasoning_effort": "high"}), (CHAT, {"reasoning_effort": 0.5}),
                           (CHAT, {"chat_template_kwargs": {"enable_thinking": True}}), (CHAT, {"chat_template_kwargs": "x"}),
                           (MESSAGES, {"thinking": {"type": "enabled", "budget_tokens": 1024}}),
                           (MESSAGES, {"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}}),
                           (MESSAGES, {"thinking": {"type": "adaptive"}}), (MESSAGES, {"output_config": {"effort": "low"}}),
                           (MESSAGES, {"output_config": "max"}), ("/v1/completions", {"reasoning_effort": "max"})):
            with self.subTest(path=path, more=more):
                raw = json.dumps(self.body(**more)).encode()
                self.assertEqual(self.kp.muse_effort(raw, path), (raw, None))
        for raw in (b'{"reasoning_effort": "max"', b'["reasoning_effort"]', b"[]", b""):
            for path in (CHAT, MESSAGES):
                self.assertEqual(self.kp.muse_effort(raw, path), (raw, None))

    def test_another_lane_is_left_alone(self):
        self.serving(("inkling-2-mini",))
        for path, more in ((CHAT, {"reasoning_effort": "max"}), (MESSAGES, {"output_config": {"effort": "xhigh"}}),
                           (MESSAGES, {"thinking": {"type": "disabled"}})):
            raw = json.dumps(self.body(**more)).encode()
            self.assertEqual(self.kp.muse_effort(raw, path), (raw, None))


class TheToolsASearchLoaded(Base):
    """Claude Code's ToolSearch (its search for the tools of MCP servers) answers a call with tool_reference blocks, and the
    tools it can load carry defer_loading in every request. SGLang hands both to the chat template, which writes nothing for
    such a block and "[deferred: use tool_search to load full schema]" in the place of such a tool's parameters: the model
    read an empty result, and never saw how to call the tool it had just loaded, without a word in any journal."""

    CLICK, FILL = "mcp__chrome-devtools__click", "mcp__chrome-devtools__fill"

    def body(self, *results, tools=()):
        deferred = [{"name": n, "description": n, "input_schema": {"type": "object", "properties": {"uid": {"type": "string"}}},
                     "defer_loading": True} for n in (self.CLICK, self.FILL)]
        search = {"name": "ToolSearch", "description": "Loads tools", "input_schema": {"type": "object", "properties": {}}}
        turns = [{"role": "user", "content": "click on it"}]
        for i, content in enumerate(results):
            turns += [{"role": "assistant", "content": [{"type": "tool_use", "id": f"t{i}", "name": "ToolSearch", "input": {}}]},
                      {"role": "user", "content": [{"type": "tool_result", "tool_use_id": f"t{i}", "content": content}]}]
        return {"model": SERVED, "max_tokens": 64, "thinking": {"type": "adaptive"}, "messages": turns,
                "tools": [search, *deferred, *tools]}

    def ref(self, name, key="tool_name"):
        return {"type": "tool_reference", key: name}

    def relayed(self, body, path=MESSAGES):
        handler = mock.Mock(path=path, _peer="test")
        with mock.patch.object(self.kp, "follow_engine_restarts"), mock.patch.object(self.kp, "log") as said:
            out = self.kp.H._served_name(handler, json.dumps(body).encode())
        self.said = [c.args[0] for c in said.call_args_list]
        return json.loads(out)

    def test_a_loaded_tool_is_named_in_words_and_shown_with_its_parameters(self):
        self.kp._effort_move_logged._seen.clear()
        for path in (MESSAGES, COUNT):
            with self.subTest(path):
                asked = self.body([self.ref(self.CLICK)])
                got = self.relayed(asked, path)
                self.assertEqual(got["messages"][2]["content"][0], {
                    "type": "tool_result", "tool_use_id": "t0",
                    "content": [{"type": "text", "text": f"[tool available: {self.CLICK}]"}]})
                loaded, other = got["tools"][1:]
                self.assertEqual(loaded, {k: v for k, v in asked["tools"][1].items() if k != "defer_loading"})
                self.assertEqual(other, asked["tools"][2], "a tool nothing names stays deferred")
                self.assertEqual((got["messages"][:2], got["tools"][0]), (asked["messages"][:2], asked["tools"][0]))
                self.assertEqual(len(self.said), 1 if path == MESSAGES else 0, "said once")
                self.assertNotIn(self.CLICK, "".join(self.said), "never what the request holds")

    def test_every_search_of_the_conversation_counts_and_the_text_beside_a_reference_stays(self):
        got = self.relayed(self.body([self.ref(self.CLICK)], [{"type": "text", "text": "1 match"}, self.ref(self.FILL, "name")]))
        self.assertEqual(got["messages"][4]["content"][0]["content"],
                         [{"type": "text", "text": "1 match"}, {"type": "text", "text": f"[tool available: {self.FILL}]"}])
        self.assertFalse([t for t in got["tools"] if "defer_loading" in t])

    def test_the_text_is_the_one_the_qwen_lanes_templates_write(self):
        self.assertIn("'[tool available: ' ~ (item.name or item.tool_name or 'unknown') ~ ']'",
                      (REPO / "lanes/patch-template.py").read_text())

    def test_what_holds_no_reference_of_a_result_goes_as_it_came(self):
        spoken = self.body("a tool_result in words")
        for body in (self.body(), spoken, self.body([{"type": "text", "text": 'its type is "tool_reference"'}]),
                     self.body([{"type": "tool_reference"}]), self.body([self.ref(["x"])]), self.body(["x", self.ref(self.CLICK)]),
                     {"messages": [self.ref(self.CLICK)]}, {"tools": [self.ref(self.CLICK)]}, [self.ref(self.CLICK)]):
            raw = json.dumps(body).encode()
            with self.subTest(body=raw[:80]):
                self.assertEqual(self.kp.muse_tool_search(raw, MESSAGES), (raw, False))
        raw = json.dumps(self.body([self.ref(self.CLICK)])).encode()
        for cut, path in ((raw[:-1], MESSAGES), (b"", MESSAGES), (raw, CHAT), (raw, "/v1/completions")):
            self.assertEqual(self.kp.muse_tool_search(cut, path), (cut, False))
        with mock.patch.object(self.kp.json, "loads", side_effect=AssertionError("a body with no reference is not parsed")):
            plain = json.dumps(spoken).encode()
            self.assertEqual(self.kp.muse_tool_search(plain, MESSAGES), (plain, False))

    def test_another_lane_is_left_alone(self):
        raw = json.dumps(self.body([self.ref(self.CLICK)])).encode()
        self.serving(("qwen4-35b",))
        self.assertEqual(self.kp.muse_tool_search(raw, MESSAGES), (raw, False))


class TheLane(Base):
    def test_its_name_is_a_lane_of_the_pair(self):
        self.assertIn(SERVED, self.kp.LANE_NAMES)

    def test_system_one_is_refused_on_it_with_the_lanes_it_serves_on_named(self):
        """The model writes the channel of its message first: the one token System One reads is never an option's label."""
        for asked in ("jev-latest", SERVED):
            with self.subTest(model=asked), self.assertRaises(self.kp.SystemOneUsage) as e:
                self.kp.systemone_model(asked)
            self.assertIn(f"this box serves {SERVED} now, which begins every answer with its reasoning", str(e.exception))
            self.assertIn("the 27B and the flash lanes", str(e.exception))
        self.serving(("qwen3.8-27b",))
        self.assertEqual(self.kp.systemone_model("jev-latest"), "qwen3.8-27b")

    def test_its_vocabulary_is_no_smaller_than_the_floor(self):
        """An id under UNKNOWN_VOCAB_FLOOR is relayed before the served vocabulary is learned: every lane's vocabulary
        must hold it, and Muse Glimmer's is 202,048 (its config.json at the pinned revision)."""
        self.assertLessEqual(self.kp.UNKNOWN_VOCAB_FLOOR, 202048)


if __name__ == "__main__":
    unittest.main()

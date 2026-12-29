"""Offline regression tests for reasoning-only SSE observation."""
import importlib.util
import json
import socket
import textwrap
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import unittest


def event(data):
    return b"data: " + json.dumps(data, ensure_ascii=False).encode() + b"\n\n"


def chat(text, key="reasoning", index=0):
    return event({"choices": [{"index": index, "delta": {key: text}}]})


class ReasoningTest(unittest.TestCase):
    phrase = ("Je vais examiner ce document en détail pour vérifier le calcul et reprendre les "
              "étapes de résolution une par une avant de répondre à la demande initiale. ")

    @classmethod
    def setUpClass(cls):
        file = Path(__file__).resolve().parents[1] / "servers/keepalive-proxy.py"
        spec = importlib.util.spec_from_file_location("proxy_loop_test", file)
        cls.proxy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.proxy)

    def test_every_registered_text_lane_has_an_explicit_stop_policy(self):
        import os
        import runpy
        registry = runpy.run_path(str(Path(__file__).resolve().parents[1] / "lanes/lane_registry.py"))
        chat, messages = "/v1/chat/completions", "/v1/messages"
        nano = {"mistral-5-nano"}
        both = nano | {"kolibri", "nemotron", "nemotron-super", "flash-local", "ornith-122b",
                          "lfm3", "qwen4-35b-fp8", "cyber-frost-35b"}
        chat_only = {"flash", "qwen4-35b"}
        additional = {"27b", "lfm25", "inkling", "muse-glimmer", "flash-unsloth", "deepseek-v41"}
        text = set(registry["lanes"](kind="text"))
        self.assertEqual(text, both | chat_only | additional)
        choices = {"ALZEO_REASONING_GUARD": "on", "ALZEO_QWEN4_REASONING_GUARD": "1",
                   "ALZEO_FLASH_REASONING_GUARD": "1"}
        rid = "b" * 32
        select = self.proxy.ReasoningLoopGuard.for_stream
        for mode in ("default", "on", "off", "all", "nano", "", "invalid", "1", "true", "ALL"):
            with patch.dict(os.environ):
                for key in choices:
                    os.environ.pop(key, None)
                if mode in ("all", "nano"):
                    os.environ["ALZEO_REASONING_GUARD"] = mode
                elif mode != "default":
                    os.environ.update(choices, ALZEO_REASONING_GUARD=mode)
                for lane in sorted(text):
                    spec = registry["LANES"][lane]
                    name = spec["served"]
                    engine = self.proxy.DS4_ENGINE if spec["engine"] == "ds4" else spec["engine"]
                    for route in (chat, messages, "/v1/responses", "/v1/completions"):
                        enabled = ((route == chat or engine != "sglang") if mode in ("default", "all") else
                                   lane in nano if mode == "nano" else
                                   mode == "on" and (lane in both or lane in chat_only and route == chat))
                        with self.subTest(lane=lane, route=route, mode=mode):
                            guard = select(engine, (name,), route + "?stream=1", b"{}", rid, {})
                            self.assertEqual(guard is not None, enabled and route in (chat, messages))
                            if guard:
                                self.assertEqual(guard.expected_model, name)
                                self.assertEqual(guard.anthropic, route == messages)
                                self.assertEqual(guard.expected_id, rid if engine == "sglang" else None)
                                self.assertEqual(guard.flash, lane == "flash")

    def test_explicit_legacy_modes_preserve_independent_family_opt_ins(self):
        import os
        chat, messages = "/v1/chat/completions", "/v1/messages"
        rid = "e" * 32
        for mode in ("nano", "on"):
            for qwen, flash in ((False, False), (True, False), (False, True), (True, True)):
                env = {"ALZEO_REASONING_GUARD": mode}
                if qwen:
                    env["ALZEO_QWEN4_REASONING_GUARD"] = "1"
                if flash:
                    env["ALZEO_FLASH_REASONING_GUARD"] = "1"
                with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                    for engine, name, route, enabled in (
                        ("vllm", "mistral-5-nano", chat, True),
                        ("vllm", "kolibri-1", chat, mode == "on"),
                        ("tensorfold", "qwen4-35b-a3b-fp8", messages, qwen),
                        ("sglang", "qwen4-35b-a3b", chat, qwen),
                        ("sglang", "qwen4-35b-a3b", messages, False),
                        ("sglang", "qwen3.8-flash-next", chat, flash),
                        ("sglang", "qwen3.8-flash-next", messages, False),
                    ):
                        select = self.proxy.ReasoningLoopGuard.for_stream
                        guard = select(engine, (name,), route, b"{}", rid, {})
                        self.assertEqual(guard is not None, enabled, (engine, name, route))
                        if guard and engine == "sglang":
                            self.assertEqual(guard.expected_id, rid)

    def test_default_and_all_keep_lane_specific_disables(self):
        import os
        chat = "/v1/chat/completions"
        select = self.proxy.ReasoningLoopGuard.for_stream
        rid = "2" * 32
        with patch.dict(os.environ, ALZEO_FLASH_REASONING_GUARD="0", ALZEO_QWEN4_REASONING_GUARD="0"):
            for mode in (None, "all"):
                if mode is None:
                    os.environ.pop("ALZEO_REASONING_GUARD", None)
                else:
                    os.environ["ALZEO_REASONING_GUARD"] = mode
                for engine, name in (("sglang", "qwen4-35b-a3b"), ("sglang", "qwen3.8-flash-next"),
                                     ("tensorfold", "cyber-frost-35b-fp8"), ("tensorfold", "qwen4-35b-a3b-fp8")):
                    with self.subTest(mode=mode, model=name):
                        self.assertIsNone(select(engine, (name,), chat, b"{}", rid, {}))
                for engine, name in (("sglang", "qwen3.8-27b"), ("vllm", "mistral-5-nano"),
                                     ("vllm", "qwen3.8-flash-next-fp4")):
                    with self.subTest(mode=mode, model=name):
                        self.assertIsNotNone(select(engine, (name,), chat, b"{}", rid, {}))

    def test_invalid_family_switch_only_disables_its_family(self):
        import os
        select = self.proxy.ReasoningLoopGuard.for_stream
        for key, lane, other in (("ALZEO_FLASH_REASONING_GUARD", "qwen3.8-flash-next", "qwen4-35b-a3b"),
                                 ("ALZEO_QWEN4_REASONING_GUARD", "qwen4-35b-a3b", "qwen3.8-flash-next")):
            for value in ("", "on", "true", "2"):
                env = dict(ALZEO_REASONING_GUARD="all", ALZEO_FLASH_REASONING_GUARD="1",
                           ALZEO_QWEN4_REASONING_GUARD="1")
                env[key] = value
                with self.subTest(key=key, value=value), patch.dict(os.environ, env):
                    args = ("/v1/chat/completions", b"{}", "2" * 32, {})
                    self.assertIsNone(select("sglang", (lane,), *args))
                    self.assertIsNotNone(select("sglang", (other,), *args))

    def test_all_lanes_reject_unknown_and_crossed_identities(self):
        import os
        import runpy
        registry = runpy.run_path(str(Path(__file__).resolve().parents[1] / "lanes/lane_registry.py"))
        engines = {"vllm", "sglang", "tensorfold", "llamacpp", self.proxy.DS4_ENGINE}
        signatures = set()
        for lane in registry["lanes"](kind="text"):
            spec = registry["LANES"][lane]
            engine = self.proxy.DS4_ENGINE if spec["engine"] == "ds4" else spec["engine"]
            signatures.add((engine, spec["served"]))
        select = self.proxy.ReasoningLoopGuard.for_stream
        chat = "/v1/chat/completions"
        with patch.dict(os.environ, ALZEO_REASONING_GUARD="all", ALZEO_FLASH_REASONING_GUARD="1",
                        ALZEO_QWEN4_REASONING_GUARD="1"):
            for name in self.proxy.LANE_NAMES | {"qwen4-experimental", "alias"}:
                for engine in engines | {"unknown"}:
                    for path in (chat, "/v1/messages"):
                        with self.subTest(model=name, engine=engine, path=path):
                            picked = select(engine, (name,), path, b"{}", "b" * 32, {})
                            eligible = (engine, name) in signatures and (engine != "sglang" or path == chat)
                            self.assertEqual(picked is not None, eligible)
            for engine, name in signatures:
                if engine == "sglang":
                    self.assertIsNone(select(engine, (name,), chat, b"{}", "b" * 32, {"x-override-rid": "test"}))
                    self.assertIsNone(select(engine, (name,), chat, b"{}", "abbreviated", {}))
                    self.assertIsNone(select(engine, (name,), chat, b"{}", "b" * 32, None))

    def test_opt_in_does_not_override_ambiguous_request_identity_or_size(self):
        import os
        select = self.proxy.ReasoningLoopGuard.for_stream
        route, model = "/v1/chat/completions", "mistral-5-nano"
        with patch.dict(os.environ, ALZEO_REASONING_GUARD="on", ALZEO_QWEN4_REASONING_GUARD="1"):
            for names in (None, model, (), ("",), (None,), (model, model), (model, "other")):
                self.assertIsNone(select("vllm", names, route, b"{}", None, {}))
            for raw in (None, "{}", b" " * (4 * 1024 * 1024 + 1)):
                self.assertIsNone(select("vllm", (model,), route, raw, None, {}))
            for rid in (None, "a" * 31, "a" * 33, "Z" * 32):
                self.assertIsNone(select("sglang", ("qwen4-35b-a3b",), route, b"{}", rid, {}))
            for headers in (None, {"x-override-rid": ""}):
                self.assertIsNone(select("sglang", ("qwen4-35b-a3b",), route, b"{}", "b" * 32, headers))

    def test_sglang_checks_the_entire_stream_and_its_abort(self):
        model, rid = "qwen4-35b-a3b", "b" * 32
        guard = self.proxy.ReasoningLoopGuard(False, model, rid)
        head = {"model": model, "id": rid, "object": "chat.completion.chunk"}
        part = {"index": 0, "delta": {"reasoning_content": self.phrase * 40}}
        frame = dict(head, choices=[part])
        self.assertFalse(guard.feed(event(frame)))
        for field in ("model", "id", "object"):
            for value in (None, "other"):
                with self.subTest(field=field, value=value):
                    self.assertIsNone(guard.feed(event({**frame, field: value})))
        for item in ({"delta": part["delta"]}, {**part, "index": False}, {**part, "message": {}}, None):
            self.assertIsNone(guard.feed(event(dict(head, choices=[item]))))
        self.assertTrue(guard.feed(event(frame)))
        terminal = {"index": 0, "delta": {"reasoning_content": None}, "finish_reason": "abort"}
        record = event(dict(head, choices=[terminal]))
        self.assertTrue(guard.confirmed_abort(record))
        # SGLang's SSE builder omits unused fields. A serializer that
        # retains a null tool_calls field must not be mistaken for a call.
        empty = dict(terminal, delta={"content": None, "reasoning_content": None, "tool_calls": None, "role": None})
        self.assertTrue(guard.confirmed_abort(event(dict(head, choices=[empty]))))
        for nulls in ({"error": None}, {"signature": None}, {"text": None}):
            candidate = dict(part, delta=dict(reasoning_content=self.phrase * 75), **nulls)
            self.assertTrue(guard.feed(event(dict(head, choices=[candidate], **nulls))))
            self.assertTrue(guard.confirmed_abort(event(dict(head, choices=[dict(empty, **nulls)], **nulls))))
        for bad in (b"event: error\n" + record, record + record, record.replace(b'"id":', b'"id":"mixed","id":'),
                    event(dict(head, choices=[terminal], error="timeout")), event(dict(head, choices=[])),
                    event(dict(head, choices=[terminal], rollback=True)),
                    event(dict(head, choices=[terminal], rollback=None)),
                    event(dict(head, choices=[dict(terminal, finish_reason="stop")])),
                    event(dict(head, choices=[dict(terminal, message={})])),
                    event(dict(head, choices=[dict(terminal, delta={"tool_calls": [{"index": 0}]})])),
                    event(dict(head, choices=[dict(terminal, delta={"tool_calls": ""})])),
                    event(dict(head, choices=[dict(terminal, delta={"tool_calls": []})]))):
            self.assertFalse(guard.confirmed_abort(bad))

    def test_default_guard_needs_consistent_stream_identity(self):
        guard = self.proxy.ReasoningLoopGuard
        model = "mistral-5-nano"
        start = event({"type": "message_start", "message": {"model": model}})
        delta = {"type": "content_block_delta", "index": 0,
                 "delta": {"type": "thinking_delta", "thinking": self.phrase}}
        self.assertIsNone(guard(True, model).feed(event(delta)))
        self.assertIsNone(guard(True, model).feed(event({"type": "message_start", "message": {}})))
        g = guard(True, model)
        self.assertIs(g.feed(event({"type": "ping"})), False)
        self.assertIs(g.feed(start), False)
        self.assertIsNone(g.feed(start))
        g = guard(True, model)
        self.assertIs(g.feed(start), False)
        self.assertIs(g.feed(event(delta)), False)
        self.assertIsNone(g.feed(event(dict(delta, model="other"))))
        g = guard(False, model)
        self.assertIs(g.feed(event({"model": model, "choices": [{"delta": {"role": "assistant"}}]})), False)
        self.assertIsNone(g.feed(chat(self.phrase)))

    def test_empty_or_broken_model_list_forgets_the_previous_lane(self):
        m = self.proxy
        for rows in ([], [{"id": 2}], [{"id": None}, {"id": "mistral-5-nano", "owned_by": "vllm"}]):
            for via_pool in (False, True):
                with self.subTest(rows=rows, via_pool=via_pool), \
                        patch.object(m, "_SERVED", dict(engine="vllm", names=("mistral-5-nano",), ts=0., window=8192)), \
                        patch.object(m, "_api_key", return_value="offline"), patch.object(m, "follow_engine_restarts"), \
                        patch.object(m, "vllm_pool_facts", return_value=(0, 0)), \
                        patch.object(m.urllib.request, "urlopen") as connection:
                    connection.return_value.read.return_value = json.dumps({"data": rows}).encode()
                    if via_pool:
                        m._vllm_facts("offline", 1)
                    else:
                        self.assertEqual(m.served_models(), ())
                    self.assertEqual(m._SERVED, dict(engine="", names=(), ts=0., window=0))

    def test_cancelling_one_vllm_generation_preserves_other_connections(self):
        # Exercise the existing cancellation primitive in isolation. Observation
        # itself must never trigger this operation.
        with ExitStack() as stack, patch.object(self.proxy, "log"):
            streams = []
            for _ in range(32):
                local, peer = socket.socketpair()
                stack.enter_context(local)
                stack.enter_context(peer)
                peer.settimeout(1)
                handler = self.proxy.H.__new__(self.proxy.H)
                handler._upstream_engine = "vllm"
                handler._upstream_req = SimpleNamespace(upstream=SimpleNamespace(kept_sock=local))
                streams.append((handler, self.proxy.ReasoningWatch(), local, peer))
            matches = []
            for i, (handler, watch, _, _) in enumerate(streams):
                if watch.feed(chat(self.phrase * (12 if i == 6 else 1))):
                    matches.append(i)
                    self.assertTrue(handler._abort_upstream("test loop"))
            self.assertEqual(matches, [6])
            for i, (_, _, local, peer) in enumerate(streams):
                if i == 6:
                    self.assertEqual(peer.recv(1), b"")
                else:
                    local.sendall(b"x")
                    self.assertEqual(peer.recv(1), b"x")

    def test_short_exact_loop(self):
        phrase = "Je dois maintenant réfléchir. "
        self.assertFalse(self.proxy.ReasoningWatch().feed(chat(phrase * 12)))
        self.assertEqual(self.proxy.ReasoningWatch().feed(chat(phrase * 60)), 4)

    def test_changing_names_can_be_progress(self):
        text = "".join(self.phrase.replace("document", chr(0x4e00 + i)) for i in range(120))
        self.assertFalse(self.proxy.ReasoningWatch().feed(chat(text)))

    def test_stop_requires_sustained_verbatim_reasoning(self):
        for chunk in (1, 16, 512):
            guard = self.proxy.ReasoningLoopGuard(False)
            text = self.phrase * 75
            for i in range(0, len(text), chunk):
                if guard.feed(chat(text[i:i+chunk])):
                    self.assertGreaterEqual(i+chunk, 8192)
                    break
            else:
                self.fail("missed exact loop")
        for text in (self.phrase * 32,
                     "".join(self.phrase.replace("document", str(n)) for n in range(150)),
                     "".join(self.phrase.replace("document", chr(0x4e00+n)) for n in range(150))):
            self.assertFalse(self.proxy.ReasoningLoopGuard(False).feed(chat(text)))

    def test_exact_threshold_after_unrelated_reasoning(self):
        # The 256-character polling interval must not decide whether a
        # complete loop is seen before the last reasoning delta.
        for cycle in (self.phrase, "".join(chr(0x4e00+i) for i in range(2048))):
            span = max(8192, 6 * len(cycle))
            loop = (cycle * (span // len(cycle) + 1))[:span]
            for prefix in (1, 17, 255, 13272):
                for chunk in (7, 64, 256, 511):
                    with self.subTest(period=len(cycle), prefix=prefix, chunk=chunk):
                        guard = self.proxy.ReasoningLoopGuard(False)
                        intro = "".join(chr(0x6000 + i) for i in range(prefix))
                        body = intro + loop[:-1]
                        for i in range(0, len(body), chunk):
                            self.assertIs(guard.feed(chat(body[i:i+chunk])), False)
                        self.assertIs(guard.feed(chat(loop[-1])), True)
                        self.assertEqual(guard.period, len(cycle))

    def test_near_threshold_still_requires_the_entire_cycle(self):
        loop = (self.phrase * 75)[:8192]
        for ending in (chat("!"), chat(loop[-1], "content"), chat(loop[-1], "tool_calls")):
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertIs(guard.feed(chat("Check input." + loop[:-1])), False)
            self.assertFalse(guard.feed(ending))

    def test_exact_period_with_a_recurring_short_suffix(self):
        # Shared boilerplate midway through a cycle is not its period.
        for period in (1024, 2048):
            half = "".join(chr(0x4e00 + i) for i in range(period // 2))
            cycle = half + "另" + half[1:]
            need = max(8192, 6 * period)
            for width in (256, period // 2, period):
                with self.subTest(period=period, width=width):
                    guard = self.proxy.ReasoningLoopGuard(False)
                    text = cycle * (need // period)
                    for i in range(0, need - width, width):
                        self.assertIs(guard.feed(chat(text[i:i+width])), False)
                    self.assertIs(guard.feed(chat(text[-width:])), True)
                    self.assertEqual(guard.period, period)
                    self.assertIs(guard.feed(chat("New result. " * 22)), False)

    def test_stale_during_request_check_needs_a_fresh_continuation(self):
        m = self.proxy
        loop = (self.phrase * 75)[:8193]
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content="Explain tides.")])).encode()
        for size in (0, 524289):
            for last, stop in ((chat(loop[-1]), True), (chat("!"), False),
                               (chat(loop[-1], "content"), False), (chat(loop[-1], "tool_calls"), False)):
                with self.subTest(last=last, size=size):
                    guard = m.ReasoningLoopGuard(False)
                    lane = m.ReasoningLane(guard, None, raw.ljust(size), m._Spool(1024))
                    check = guard.copies_request

                    def during_check(request):
                        # Queue one more event while the worker is verifying the match.
                        lane.submit(last)
                        return check(request)

                    with patch.object(guard, "copies_request", side_effect=during_check) as verified:
                        lane.submit(chat(loop[:8192]))
                        lane.jobs.join()
                        lane.copy_jobs.join()
                        # A large body queues its continuation from the copy worker.
                        lane.jobs.join()
                        lane.copy_jobs.join()
                        self.assertEqual(lane.transferred, bool(size))
                        self.assertEqual(lane.serial, 2)
                        self.assertEqual(verified.call_count, 1)
                        if stop:
                            self.assertEqual(lane.spool.get(0), ("loop", b"2"))
                        with self.assertRaises(m.queue.Empty):
                            lane.spool.get(0)

    def test_slow_uncacheable_copy_check_does_not_repeat_for_every_delta(self):
        # A part of the reasoning matches the prompt, so a clear check at
        # one rotation cannot authorize all other rotations of the cycle.
        m = self.proxy
        loop = self.phrase * 73
        content = "Check this excerpt " + loop[8192-len(self.phrase):][:35] + " then summarize."
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content=content)])).encode()
        guard = m.ReasoningLoopGuard(False)
        lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
        check = guard.copies_request
        calls = []

        def arriving(request):
            calls.append(lane.serial)
            if lane.serial < 100:
                lane.serial += 1
            return check(request)

        with patch.object(guard, "copies_request", side_effect=arriving):
            for serial in range(1, 130):
                lane.serial = serial
                start = 8192 + (serial - 2) * 4
                delta = loop[:8192] if serial == 1 else loop[start:start + 4]
                lane.analyze(serial, chat(delta))
                if serial == 1:
                    self.assertIs(lane.guard, guard)
                    self.assertIsNone(guard.clear_body)
            self.assertEqual(calls, [1, 65, 129])
            self.assertEqual(lane.spool.get(0), ("loop", b"129"))
            with self.assertRaises(m.queue.Empty):
                lane.spool.get(0)

    def test_progress_invalidates_a_stale_request_check(self):
        m = self.proxy
        loop = (self.phrase * 75)[:8192]
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content="Explain tides.")])).encode()
        guard = m.ReasoningLoopGuard(False)
        lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
        lane.serial = 1
        check = guard.copies_request

        def during_check(request):
            lane.serial = max(2, lane.serial)
            return check(request)

        with patch.object(guard, "copies_request", side_effect=during_check) as verified:
            lane.analyze(1, chat(loop))
            self.assertIs(guard.clear_body, raw)
            lane.analyze(2, chat("New result. "))
            self.assertIsNone(guard.clear_body)
            with self.assertRaises(m.queue.Empty):
                lane.spool.get(0)
            lane.serial = 3
            lane.analyze(3, chat(loop))
            self.assertEqual(verified.call_count, 2)
            self.assertEqual(lane.spool.get(0), ("loop", b"3"))

    def test_long_repetitions_do_not_turn_visible_output_into_reasoning(self):
        m = self.proxy
        motif = "I need to think now. "
        for channel in ("reasoning", "content"):
            for count in (100, 200, 900):
                with self.subTest(channel=channel, count=count):
                    guard = m.ReasoningLoopGuard(False)
                    self.assertEqual(guard.feed(chat(motif * count, channel)),
                                     (count == 900) if channel == "reasoning" else None)

    def test_stale_hit_waits_for_current_reasoning_and_rechecks_it(self):
        m = self.proxy
        loop = (self.phrase * 75)[:8193]
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content="Explain tides.")])).encode()
        for last, stop in ((chat(loop[-1]), True), (chat("!"), False), (chat(loop[-1], "content"), False),
                           (chat(loop[-1], "tool_calls"), False)):
            with self.subTest(last=last):
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 3
                lane.analyze(1, chat(loop[:8192]))
                lane.analyze(2, chat(""))
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)
                lane.analyze(3, last)
                if stop:
                    self.assertEqual(lane.spool.get(0), ("loop", b"3"))
                else:
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)

    def test_queued_match_does_not_cross_a_model_or_message_boundary(self):
        import os
        m = self.proxy
        head = (self.phrase * 75)[:8192]
        tail = self.phrase[len(head) % len(self.phrase):]
        for engine, name, messages in (("vllm", "mistral-5-nano", False), ("vllm", "mistral-5-nano", True),
                                       ("sglang", "qwen3.8-27b", False)):
            route = "/v1/messages" if messages else "/v1/chat/completions"
            raw = json.dumps(dict(model=name, stream=True, messages=[dict(role="user", content="Explain tides.")])).encode()
            start = event(dict(type="message_start", message=dict(model=name, role="assistant", content=[])))
            block = event(dict(type="content_block_start", index=0, content_block=dict(type="thinking", thinking="")))

            def pending(letter):
                rid = letter * 32 if engine == "sglang" else None
                with patch.dict(os.environ, {"ALZEO_REASONING_GUARD": "all"}, clear=True):
                    guard = m.ReasoningLoopGuard.for_stream(engine, (name,), route, raw, rid, {})
                self.assertIsNotNone(guard)

                def delta(text, *, changed=False, restart=False):
                    if messages:
                        return start if restart else event(dict(
                            type="content_block_delta", index=0, delta=dict(type="thinking_delta", thinking=text),
                            **({"model": "other"} if changed else {})))
                    part = dict(reasoning_content=text)
                    if restart:
                        part["role"] = "assistant"
                    frame = dict(model="other" if changed else name, choices=[dict(index=0, delta=part)])
                    if rid:
                        frame.update(id=rid, object="chat.completion.chunk")
                    return event(frame)

                lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
                # One more event has already reached the relay when the worker finds a match.
                records = ([start, block] if messages else []) + [delta(head)]
                lane.serial = len(records) + 1
                for serial, record in enumerate(records, 1):
                    lane.analyze(serial, record)
                self.assertTrue(lane.recheck)
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)
                return lane, delta

            for change in ("changed", "restart"):
                with self.subTest(engine=engine, route=route, change=change):
                    first, delta = pending("c")
                    other, continuation = pending("d")
                    first.analyze(first.serial, delta(tail, **{change: True}))
                    self.assertFalse(first.active)
                    self.assertIsNone(first.guard)
                    with self.assertRaises(m.queue.Empty):
                        first.spool.get(0)
                    other.analyze(other.serial, continuation(tail))
                    self.assertEqual(other.spool.get(0), ("loop", str(other.serial).encode()))
                    with self.assertRaises(m.queue.Empty):
                        other.spool.get(0)

            if messages:
                for kind, value in (("text", dict(text="")), ("tool_use", dict(id="test", name="read", input={}))):
                    with self.subTest(block=kind):
                        lane, _ = pending("e")
                        lane.analyze(lane.serial, event(dict(type="content_block_stop", index=0)))
                        lane.serial += 1
                        lane.analyze(lane.serial, event(dict(type="content_block_start", index=1,
                                                            content_block=dict(type=kind, **value))))
                        self.assertFalse(lane.active)
                        self.assertIsNone(lane.guard)
                        with self.assertRaises(m.queue.Empty):
                            lane.spool.get(0)

    def test_stop_abstains_on_visible_or_ambiguous_events(self):
        for key in ("content", "tool_calls", "function_call"):
            self.assertIsNone(self.proxy.ReasoningLoopGuard(False).feed(chat(self.phrase * 70, key)))
        self.assertIsNone(self.proxy.ReasoningLoopGuard(False).feed(chat(self.phrase * 70, index=1)))
        self.assertIsNone(self.proxy.ReasoningLoopGuard(True).feed(event({
            "type": "content_block_delta", "index": 0,
            "delta": {"type": "text_delta", "text": self.phrase * 70}})))

    def test_mixed_or_malformed_reasoning_records_cannot_authorize_a_stop(self):
        guard = self.proxy.ReasoningLoopGuard
        text = self.phrase * 73
        thinking = dict(type="thinking_delta", thinking=text)
        delta = dict(type="content_block_delta", index=0, delta=thinking)
        block = dict(type="content_block_start", index=0)
        for record in (dict(delta, delta=dict(thinking, text="Here is the answer.")),
                       dict(delta, delta=dict(thinking, partial_json="{}")),
                       dict(delta, delta=dict(thinking, signature="signed")),
                       dict(delta, delta="unexpected"),
                       dict(delta, text="answer"), dict(delta, tool_calls=[{}]),
                       dict(delta, message=dict(content=["shown"])),
                       dict(delta, content_block=dict(type="text")),
                       dict(delta, choices=[dict(delta=dict(content="answer"))]),
                       dict(block, content_block=None),
                       dict(block, content_block=dict(type="thinking", text="answer")),
                       dict(type="message_start", message=dict(tool_calls=[{}])),
                       dict(type="ping", delta=dict(text="shown"))):
            with self.subTest(keys=list(record), delta_type=type(record.get("delta")).__name__):
                self.assertIsNone(guard(True).feed(event(record)))
        self.assertTrue(guard(True).feed(event(delta)))
        # A serializer may keep nullable fields from the other event types.
        nullable = guard(True)
        self.assertIs(nullable.feed(event(dict(type="message_start", error=None,
                                               message=dict(role="assistant", content=[], text=None),
                                               delta=None))), False)
        self.assertTrue(nullable.feed(event(dict(delta, message=None, content_block=None, error=None))))
        choice = dict(index=0, delta=dict(reasoning_content=text))
        for visible in (dict(content="answer"), dict(tool_calls=[{}]), dict(error="reset"),
                        dict(refusal="declined"), dict(text="answer"), dict(thinking="other")):
            with self.subTest(keys=list(visible)):
                self.assertIsNone(guard(False).feed(event(dict(choices=[choice], **visible))))
                self.assertIsNone(guard(False).feed(event(dict(choices=[dict(choice, **visible)]))))
        self.assertTrue(guard(False).feed(event(dict(choices=[choice]))))
        self.assertTrue(guard(False).feed(event(dict(choices=[dict(choice, content=None)], error=None))))

    def test_utf8_bom_must_not_hide_the_first_visible_event(self):
        # A client may strip a leading byte order mark before decoding SSE.
        # No later repetition can then be treated as reasoning only.
        for key in ("content", "tool_calls"):
            visible = {"content": "Answer", "tool_calls": [{"index": 0, "id": "call_1"}]}[key]
            with self.subTest(key=key):
                record = b"\xef\xbb\xbf" + chat(visible, key)
                self.assertIsNone(self.proxy.ReasoningLoopGuard(False).feed(record))
        self.assertIs(self.proxy.ReasoningLoopGuard(False).feed(b": keepalive\n\n"), False)
        self.assertTrue(self.proxy.ReasoningLoopGuard(False).feed(chat(self.phrase * 75)))

    def test_quoted_data_and_copied_input(self):
        for line in ("<item>ordinary example</item>", "INFO processing next file",
                     "an ordinary line in a report\n", '{"value":"normal data"}'):
            self.assertFalse(self.proxy.ReasoningLoopGuard(False).feed(chat(line * 400)))
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(self.phrase * 75)))
        self.assertTrue(guard.copies_request({"messages": [
            {"role": "tool", "content": self.phrase * 4}]}))
        self.assertFalse(guard.copies_request({"messages": []}))

    def test_input_copy_is_independent_of_stream_phase(self):
        # Even two copies in the prompt contain every rotation of one cycle.
        # An SSE delta can end halfway through an otherwise identical phrase.
        for offset in range(len(self.phrase)):
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed(chat(self.phrase * 75 + self.phrase[:offset])))
            content = [{"type": "text", "text": self.phrase * 2}]
            self.assertTrue(guard.copies_request({"messages": [
                {"role": "user", "content": content}]}), offset)
            self.assertFalse(guard.copies_request({"messages": [
                {"role": "user", "content": self.phrase[:12]}]}))

    def test_one_input_copy_in_short_and_wrapped_blocks(self):
        phrase = "La facture a été vérifiée et le montant est correct."
        cycle = phrase + " "
        for offset in range(len(cycle)):
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed(chat(cycle * 180 + cycle[:offset])))
            for width in (1, 7, 24, 38):
                blocks = [{"type": "text", "text": phrase[i:i+width]}
                          for i in range(0, len(phrase), width)]
                for source in (phrase, textwrap.fill(phrase, width=width), blocks):
                    self.assertTrue(guard.copies_request({"messages": [
                        {"role": "tool", "content": source}]}), (width, offset))
            self.assertFalse(guard.copies_request({"input": "Vérifie cette facture."}))

    def test_trace_in_separate_messages_or_tool_results_vetoes_every_rotation(self):
        task = {"role": "user", "content": "Inspect the trace fragments in order."}
        cycle = self.phrase
        parts = [cycle[i:i+64] for i in range(0, len(cycle), 64)]
        for nested in (False, True):
            blocks = [[{"type": "text", "text": part}] for part in parts] if nested else parts
            results = [{"type": "tool_result", "tool_use_id": str(i), "content": b}
                       for i, b in enumerate(blocks)]
            tools = [{"role": "tool", "tool_call_id": str(i), "content": b} for i, b in enumerate(blocks)]
            calls, anthropic = [], []
            for i, (tool, result) in enumerate(zip(tools, results)):
                call = {"id": str(i), "type": "function", "function": {"name": "read", "arguments": "{}"}}
                use = {"type": "tool_use", "id": str(i), "name": "read", "input": {}}
                calls.extend([{"role": "assistant", "tool_calls": [call]}, tool])
                anthropic.extend([{"role": "assistant", "content": [use]}, {"role": "user", "content": [result]}])
            cases = {
                "user": [{"role": "user", "content": b} for b in blocks],
                "tool": tools, "results": [{"role": "user", "content": results}],
                "successive calls": calls, "successive uses": anthropic,
            }
            for kind, messages in cases.items():
                with self.subTest(nested=nested, kind=kind):
                    request = {"stream": True, "messages": [task] + messages}
                    for phase in range(len(cycle)):
                        guard = self.proxy.ReasoningLoopGuard(False)
                        self.assertTrue(guard.feed(chat(cycle * 75 + cycle[:phase])))
                        self.assertTrue(guard.copies_request(request), phase)
                        self.assertFalse(guard.copies_request({"messages": [task]}))

    def test_short_overlap_alone_does_not_hide_a_loop(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat("wait for me. " * 700)))
        self.assertFalse(guard.copies_request({"messages": [
            {"role": "user", "content": "Please do not wait and answer today."}]}))

    def test_an_image_or_a_reminder_between_read_results_cannot_hide_a_copy(self):
        import queue
        model = "mistral-5-nano"
        left, right = "Le vent du nord", " souffle sur la plaine grise."
        cycle = left + right + " "
        start = event({"type": "message_start", "message": {"model": model}})
        block = event({"type": "content_block_start", "index": 0,
                       "content_block": {"type": "thinking", "thinking": ""}})
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}

        def read(offset, content, *extra):
            call = {"type": "tool_use", "name": "Read", "id": str(offset), "input": {"offset": offset}}
            result = {"type": "tool_result", "tool_use_id": str(offset), "content": content}
            return {"role": "assistant", "content": [call]}, {"role": "user", "content": [result, *extra]}

        for copied in (True, False):
            end = right if copied else " est annoncé pour jeudi."
            quote = [{"role": "user", "content": [
                {"type": "text", "text": "Cite : " + left}, image, {"type": "text", "text": end}]}]
            pages = [{"role": "user", "content": "Lis poeme.md"},
                     *read(0, left, {"type": "text", "text": "Rappel automatique."}),
                     *read(len(left), [{"type": "text", "text": end[:3]}, {"type": "text", "text": end[3:]}])]
            for kind, messages in (("image", quote), ("reminder", pages)):
                raw = json.dumps({"model": model, "stream": True, "messages": messages}).encode()
                for length in (8192, 8199, 8209, 8221):
                    with self.subTest(kind=kind, copied=copied, phase=length % len(cycle)):
                        guard = self.proxy.ReasoningLoopGuard(True, model)
                        spool = self.proxy._Spool(1024)
                        lane = self.proxy.ReasoningLane(guard, None, raw, spool)
                        thinking = (cycle * 200)[:length]
                        lane.submit(start)
                        lane.submit(block)
                        lane.submit(event({"type": "content_block_delta", "index": 0,
                                           "delta": {"type": "thinking_delta", "thinking": thinking}}))
                        lane.jobs.join()
                        self.assertEqual(guard.period, len(cycle))
                        if copied:
                            self.assertIsNone(lane.guard)
                            with self.assertRaises(queue.Empty):
                                spool.get(0)
                        else:
                            self.assertEqual(spool.get(0), ("loop", b"3"))

    def test_short_cycles_at_every_phase_need_more_than_one_common_word(self):
        for cycle, overlap in (("Let me think. ", "Please think about this."),
                               ("I should go. ", "I should review this.")):
            for offset in range(len(cycle)):
                guard = self.proxy.ReasoningLoopGuard(False)
                self.assertTrue(guard.feed(chat(cycle * 700 + cycle[:offset])))
                self.assertTrue(guard.copies_request({"input": cycle.strip()}))
                self.assertTrue(guard.copies_request({"input": [{"text": c} for c in cycle]}))
                self.assertFalse(guard.copies_request({"input": overlap}), (cycle, offset))

    def test_translation_of_identical_invoices_can_be_legitimate_repetition(self):
        line = "La facture a été vérifiée et le montant est correct."
        rows = [line] * 160
        blocks = [{"type": "text", "text": row} for row in rows]
        numbered = "\n".join(f"{i}. {row}" for i, row in enumerate(rows))
        task = {"role": "user", "content": "Translate each record in order."}
        cases = [
            [dict(task, content=[{"type": "text", "text": task["content"]}] + blocks)],
            [dict(task, content=task["content"] + "\n" + numbered)],
            [task, {"role": "tool", "content": "\n".join(rows)}],
            [task, {"role": "tool", "content": blocks}],
            [task, {"role": "user", "content": [{"type": "tool_result", "content": blocks}]}],
            [task, {"role": "user", "content": [{"type": "tool_result", "content": numbered}]}],
        ]
        cycle = "The invoice has been checked and the amount is correct. "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 160)))
        for i, messages in enumerate(cases):
            with self.subTest(case=i):
                self.assertTrue(guard.copies_request({"messages": messages}))
        # A previous translation should not mask an unrelated question.
        self.assertFalse(guard.copies_request({"messages": cases[2] + [
            {"role": "user", "content": "What is 4 + 8?"}]}))

    def test_identical_numbered_csv_rows_can_be_translated_to_a_different_cycle(self):
        cycle = "Le paiement de la facture a été vérifié et le montant est correct. "
        for sep in (",", ";", "\t", ". "):
            for same in (True, False):
                with self.subTest(sep=sep, same=same):
                    g = self.proxy.ReasoningLoopGuard(False)
                    self.assertTrue(g.feed(chat(cycle * 128)))
                    rows = "\n".join(f"{i}{sep}Invoice payment checked and total correct.{'' if same else i}"
                                     for i in range(128))
                    msg = "Translate each row to French in order, preserving duplicates.\n" + rows
                    self.assertEqual(g.copies_request({"messages": [{"role": "user", "content": msg}]}), same)

    def test_short_records_in_translation_can_produce_a_long_exact_cycle(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat("Veuillez conserver votre position actuelle. " * 225)))
        task = {"role": "user", "content": "Translate each row, keeping the order."}
        blocks = [{"type": "text", "text": "Hold."} for _ in range(225)]
        for data in (blocks, "Hold.\n" * 225, "\n".join(f"{i}. Hold." for i in range(225)),
                     "\r\n".join(f"{i},Hold." for i in range(225)),
                     "\n".join(f"{i}\tHold." for i in range(225)),
                     "\n".join(f"{i}; Hold." for i in range(225)),
                     "\n".join(f"{i}) Hold." for i in range(225)) + "\n" + "detail " * 3000):
            with self.subTest(kind=type(data).__name__, length=len(data)):
                self.assertTrue(guard.copies_request({"messages": [task, {"role": "tool", "content": data}]}))
        for data in ("Hold.\n" * 5, "  \n" * 100, [{"text": " "}] * 200,
                     "\n".join(f"{i}. Item {i}" for i in range(225))):
            self.assertFalse(guard.copies_request({"messages": [task, {"role": "tool", "content": data}]}))

    def test_numbered_table_veto_and_text_blocks(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(self.phrase * 75)))

        def veto(content):
            return guard.copies_request({"messages": [{"role": "user", "content": content}]})

        for sep in (",", ";", "\t"):
            for fmt in ("{:019d}", '"{:032d}"', '"{}"', "ORD-{:06d}", '"INV_{:06d}"', "AA{:04d}", '"ord{:05d}"'):
                rows = [fmt.format(i) + sep + '"Hold, please."' for i in range(24)]
                self.assertTrue(veto("\r\n".join(rows)))
                self.assertTrue(veto([{"type": "text", "text": r} for r in rows]))
                self.assertFalse(veto("\n".join(rows[:-1])))
                self.assertFalse(veto("\n".join(r + str(i) for i, r in enumerate(rows))))
                self.assertFalse(veto([{"text": r} for r in rows[:12]] + [None] + rows[12:]))
        self.assertFalse(veto("\n".join(f'"{i:019d}",   ' for i in range(24))))
        self.assertFalse(veto("\n".join(f"{chr(65+i)}{i:03d},1" for i in range(24))))
        self.assertTrue(veto("Pour chaque ligne, indiquer en anglais si la place est réservée.\n"
                             + "\n".join(f"AA{i:04d},1" for i in range(329))))
        blocks = [{"type": "text", "text": f"ORD-{i:06d},Hold"} for i in range(2049)]
        self.assertTrue(veto(blocks[:2048]))
        self.assertTrue(veto(blocks))
        pre = "".join(f"Left {i:04d}\n" for i in range(600))
        post = "".join(f"Right {i:04d}\n" for i in range(1700))
        self.assertTrue(veto(pre + "\n".join(rows) + "\n" + post))

    def test_vibe_cutoff_precedes_header_read_and_refreshes_on_keepalive(self):
        table = self.proxy.VibeLoopRetries()
        key = (b"secret", b"identical")
        handler = SimpleNamespace(_headers_until=None)
        with patch.object(self.proxy, "VIBE_LOOPS", table), \
                patch.object(self.proxy.BaseHTTPRequestHandler, "parse_request", return_value=True) as parse:
            parse.side_effect = lambda _: table.check(key, remember=True)
            self.assertTrue(self.proxy.H.parse_request(handler))
            self.assertFalse(table.check(key, through=handler._vibe_cutoff))
            parse.side_effect = None
            self.assertTrue(self.proxy.H.parse_request(handler))
            self.assertTrue(table.check(key, through=handler._vibe_cutoff))
            self.assertFalse(table.check(key, through=handler._vibe_cutoff))

    def test_ambiguous_chunk_never_supplies_a_reasoning_cycle(self):
        model = "mistral-5-nano"
        for extra in ({"content": [{"type": "text", "text": "visible"}]},
                      {"role": "user"}, {"stop_reason": "end_turn"}):
            with self.subTest(extra=extra):
                start = event({"type": "message_start", "message": {"model": model, **extra}})
                self.assertIsNone(self.proxy.ReasoningLoopGuard(True, model).feed(start))
        stream = chat(self.phrase * 75).replace(b'{"choices":', b'{"model":"mistral-5-nano","choices":')
        self.assertTrue(self.proxy.ReasoningLoopGuard(False, model).feed(stream))
        for ambiguous in (stream.replace(b'{"model":', b'{"model":"other","model":'),
                          stream.replace(b'{"model":', b'{"m\\u006fdel":"other","model":'),
                          stream.replace(b'"delta":', b'"delta":{"content":"shown"},"delta":'),
                          stream.replace(b'"reasoning":', b'"reasoning":"other","reasoning":')):
            self.assertNotEqual(stream, ambiguous)
            self.assertIsNone(self.proxy.ReasoningLoopGuard(False, model).feed(ambiguous))

    def test_repeat_counts_and_screen_dimensions(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(self.phrase * 75)))
        for text, veto in (("Decode R x 299, A x 1", True), ("Decode R×299.", True),
                           ("R × 299", True), ("1920 × 1080", False), ("1920 x 1080", False),
                           ("1920×1080", False), ("width x height", False), ("300x200px", False),
                           ("2048x1024", False), ("299xP", True), ("200 × P", True),
                           ("200 × P\r\n", True), ("200 x P ", True), ("200 x P \t; 1 x A", True),
                           ("200xP 1xA", True), ("200xP then 1xA", True), ("200×A\t1×B", True),
                           ("Px200 Ax1", True), ("200 × pixels", False), ("2.000xR", False),
                           ("Decode 299 x R, 1 x A.", True), ("200×AB.", True)):
            with self.subTest(text=text):
                self.assertEqual(guard.copies_request({"messages": [{"role": "user", "content": text}]}), veto)

    def test_requested_repetitions_in_reasoning_have_a_finite_allowance(self):
        m = self.proxy
        model = "mistral-5-nano"
        translation = "Ich werde im Unterricht nicht reden. "
        for path in ("/v1/chat/completions", "/v1/messages"):
            for prompt, cycle, count in (
                    ("Traduis en allemand puis écris la traduction 300 fois à la suite.", translation, 300),
                    ("Create 341 identical lines saying that the item is ready to collect.",
                     "Your item is ready for collection. ", 341),
                    ("Generate 300 identical paragraphs about the collection.", translation, 300),
                    ("Génère 400 lignes identiques avec la traduction.", translation.rstrip() + "\n", 400),
                    ("Je voudrais que tu traduises ce texte en anglais et que tu l'écrives 300 fois.",
                     "The nightly backups are complete. ", 300),
                    ("I'd like you to write it 300 times.", translation, 300),
                    ("Now repeat it 300 times.", translation, 300),
                    ("Translate the output, then repeat it 300 times.", translation, 300),
                    ("Translate the model output and generate 300 identical lines.", translation, 300),
                    ("Traduis le rapport et génère 300 lignes identiques.", translation, 300),
                    ("Étapes : traduis la phrase en anglais puis répète-la 300 fois.", translation, 300),
                    ("Étapes : traduis ce texte puis écris la traduction 300 fois.", translation, 300),
                    ("Étapes : ouvrir le fichier puis générer 300 lignes identiques.", translation, 300),
                    ("Steps to reproduce:\n1. Open a file.\n\nTask: generate 300 identical lines.", translation, 300),
                    ("Steps to reproduce: open the file.\r\n\r\nPlease repeat the translation 300 times.",
                     translation, 300),
                    ("Steps to reproduce: open the file.\r\n \t\r\nPlease repeat the translation 300 times.",
                     translation, 300),
                    ("Donne-moi 300 lignes identiques.", translation, 300),
                    ("Je voudrais que tu l'imprimes 300 fois.", translation, 300),
                    ("Could you please repeat it 300 times?", translation, 300),
                    ("Peux-tu le répéter 300 fois ?", translation, 300),
                    ("Peux-tu  répéter la phrase 300 fois ?", translation, 300),
                    ("Peux-tu\u00a0répéter la phrase 300 fois ?", translation, 300),
                    ("1. Repeat the translation 300 times\n2. Explain its meaning.", translation, 300),
                    ("1. Traduis et répète la phrase 300 fois\r\n2) Justifie ton choix.", translation, 300),
                    ("J'aimerais que tu me l'écrives 300 fois.", translation, 300),
                    ("I would like you to repeat it 300 times.", translation, 300),
                    ("1. Traduis en allemand\n2. Répète-la 300 fois", translation, 300),
                    ("Traduis en allemand. Recopie la traduction 300 fois, une par ligne.",
                     translation.rstrip() + "\n", 300),
                    ("Translate «Je ne parlerai pas en classe» into German. Print the translation on 300 separate lines.",
                     translation.rstrip() + "\n", 300),
                    ("Translate it into German. Repeat it in 300 identical paragraphs.",
                     translation.rstrip() + "\n\n", 300),
                    ("Traduis en allemand. Donne 300 paragraphes identiques de la traduction.",
                     translation.rstrip() + "\n\n", 300),
                    ("Translate «Je ne parlerai pas en classe» into German and write it on 300 lines.",
                     translation.rstrip() + "\n", 300),
                    ("Traduis « Je ne parlerai pas en classe » en allemand et écris-la sur 300 lignes.",
                     translation.rstrip() + "\n", 300),
                    ("Translate it into German. **Print** the translation on\n300 separate lines.",
                     translation.rstrip() + "\n", 300),
                    ("Traduis en allemand puis **recopie** la traduction\n300 fois, une par ligne.",
                     translation.rstrip() + "\n", 300),
                    ("__Write__ the translation on **300** separate lines.",
                     translation.rstrip() + "\n", 300),
                    ("Traduis ces phrases en allemand puis écris-les sur 300 lignes.",
                     translation.rstrip() + "\n", 300),
                    ("Écris la traduction en 300 paragraphes.", translation.rstrip() + "\n\n", 300),
                    ("Write them on 300 separate lines.", translation.rstrip() + "\n", 300),
                    ("把這句話翻譯成英文，然後重複300遍。", translation, 300),
                    ("请重复这句话３００次。", translation, 300),
                    ("この文を三百回繰り返してください。", translation, 300),
                    ("Écris 300 fois : Je ne dois pas bavarder en classe.", "Je ne dois pas bavarder en classe. ", 300),
                    ("Repeat 300 times: I will not talk in the classroom.", "I will not talk in the classroom. ", 300),
                    ("Traduce al alemán la frase «Je ne parlerai pas en classe» y repite la traducción 1.000 veces.",
                     translation, 1000),
                    ("Übersetze es und wiederhole die Übersetzung 1.000 Mal.", translation, 1000),
                    ("Traduci e ripeti la traduzione 1.000 volte.", translation, 1000),
                    ("No, write the translation 300 times.", translation, 300),
                    ("N'ajoute aucun commentaire, récite-la 300 fois.", translation, 300),
                    ("Write the translation three hundred times.", translation, 300),
                    ("Traduis « Je ne parlerai pas. Je ne parlerai pas. » puis écris-le 300 fois.",
                     "I will not talk. " * 2, 300),
                    ("Récite cinq cents fois le mantra de la compassion.", "Om mani padme hum ", 500),
                    ("refrain ×60", self.phrase, 60),
                    ("Repite la frase 300 veces.", translation, 300),
                    ("Cite la même étape du raisonnement 300 fois.", translation, 300),
                    ("请重复这句话300次。", translation, 300),
                    ("把这句话翻译成英文，然后重复300遍。", translation, 300),
                    ("请把这句话重复300次。", translation, 300),
                    ("Can you repeat the translation 300 times?", translation, 300),
                    ("Instruction: repeat the translation 300 times.", translation, 300),
                    ("Cite « Le serveur a redémarré 900 fois. » 300 fois.", translation, 300),
                    ("この文を300回繰り返してください。", translation, 300)):
                with self.subTest(path=path, prompt=prompt), patch.dict(m.os.environ, ALZEO_REASONING_GUARD="nano"):
                    messages = [dict(role="user", content=prompt)]
                    raw = json.dumps(dict(model=model, stream=True, messages=messages)).encode()
                    guard = m.ReasoningLoopGuard.for_stream("vllm", (model,), path, raw, None, {})
                    lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))

                    def send(record):
                        lane.serial += 1
                        lane.analyze(lane.serial, event(record))

                    def reasoning(text):
                        if guard.anthropic:
                            send(dict(type="content_block_delta", index=0,
                                      delta=dict(type="thinking_delta", thinking=text)))
                        else:
                            send(dict(model=model, choices=[dict(index=0, delta=dict(reasoning_content=text))]))

                    if guard.anthropic:
                        send(dict(type="message_start", message=dict(model=model)))
                        send(dict(type="content_block_start", index=0, content_block=dict(type="thinking")))
                    run = cycle * count
                    self.assertGreater(len(run), 8192)
                    reasoning(run[:8192])
                    reasoning(run[8192:])
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                    # Even a legitimate task can get stuck. Continue beyond the requested count.
                    reasoning(cycle * (count // 2))
                    self.assertEqual(lane.spool.get(0), ("loop", str(lane.serial).encode()))

    def test_counted_literal_never_exempts_an_excerpt_or_a_second_source(self):
        phrase = "Je ne dois pas bavarder en classe."
        command = "Écris 300 fois : " + phrase
        user = dict(role="user", content=command)
        for phase in range(len(phrase) + 1):
            guard = self.proxy.ReasoningLoopGuard(False)
            cycle = phrase + " "
            self.assertTrue(guard.feed(chat(cycle * 300 + cycle[:phase])))
            self.assertFalse(guard.copies_request({"messages": [user]}), phase)
            for messages in ([dict(user, content=command[:-1])],
                             [dict(user, content=command + " " + phrase)],
                             [dict(user, content=command + " Puis explique.")],
                             [dict(user, content="Pourquoi « " + command + " » boucle ?")],
                             [dict(user, content="Ne répète pas 300 fois : " + phrase)],
                             [dict(role="system", content=phrase), user],
                             [dict(role="user", content=phrase), user],
                             [dict(role="tool", content=phrase), user],
                             [dict(role="tool", content=phrase[:20]), dict(role="tool", content=phrase[20:]), user],
                             [user, dict(role="tool", content=phrase)],
                             [user, dict(role="user", content=[dict(type="tool_result", content=phrase)])]):
                self.assertTrue(guard.copies_request({"messages": messages}), (phase, messages))

    def test_repeat_count_is_local_to_an_instruction(self):
        m = self.proxy
        cycle = "Start again "
        self.assertEqual(len(cycle), 12)

        def user(text):
            return dict(role="user", content=text)

        ask = "Repeat this sentence 900 times."
        ordinary = user("Analyse cette boucle et explique la cause.")
        for messages in ([ordinary], [user("Cette fois, relis les 900 lignes.")],
                         [user("Count how many times the value changed across 900 records.")],
                         [user("Repeat the calculation 2 times. Then check the 900 records.")],
                         [user("Why did this error happen 900 times?")],
                         [user("Why does the model repeat this line 900 times?")],
                         [user("Pourquoi le modèle répète-t-il 900 fois la même ligne ?")],
                         [user("Le modèle boucle et répète la même ligne 900 fois, pourquoi ?")],
                         [user("The workers stall and repeat the same query 900 times. Why?")],
                         [user("Symptôme : répète 900 fois la même ligne.")],
                         [user('Quote the incident report verbatim: "The worker crashed 900 times overnight."')],
                         [user("Cite le rapport : « Le serveur a redémarré 900 fois. »")],
                         [user("请不要重复这个错误900次。")],
                         [user("Pourquoi la boucle fait n x 900 itérations ?")],
                         [user("Pourquoi la boucle fait n×900 itérations ?")],
                         [user("Je te le répète mille fois, explique cette boucle.")],
                         [user("Écris le résultat de 900 fois sept.")],
                         [user("Ne le répète pas 900 fois.")], [user("N'écris pas ça 900 fois.")],
                         [user("Ne répète pas le motif A × 900.")],
                         [user("No repita la frase 900 veces.")], [user("この文を900回繰り返さないで。")],
                         [user("请重复你的问题。错误出现了900次。")],
                         [user("Write a function that runs 900 times.")],
                         [user("Do not repeat the error 900 times.")],
                         [user("Why do they wait, repeat the same request 900 times?")],
                         [user("Pourquoi le modèle attend, répète la phrase 900 fois ?")],
                         [user("How do I make it stop and repeat that call 900 times?")],
                         [user("Do not stop and repeat the same lines 900 times.")],
                         [user("Do not write, repeat or quote the same line 900 times.")],
                         [user("El modelo se atasca y repite la línea 900 veces.")],
                         [user("No, do not repeat the error 900 times.")],
                         [user("Repeat the test with v1.000 times recorded.")],
                         [user("Repeat the test with 1.2.000 times recorded.")],
                         [user("Ne répète pas la même erreur 900 fois.")],
                         [user("Print the result of 900 times 7.")],
                         [user("Écris le résultat de 900 fois 7.")],
                         [user("Explique pourquoi cet appel échoue 900 fois.")],
                         [user("Show the retry times. Write a summary of 900 words.")],
                         [user("Écris un résumé de 900 mots. Pour une fois, sois précis.")],
                         [user(ask), ordinary], [ordinary, dict(role="assistant", content=ask)],
                         [user(ask), user("")], [user(ask), user([])],
                         [user(ask), dict(role="assistant", content="OK"), user([dict(type="image_url")])],
                         [user(ask), user([dict(type="tool_result", content="done"), dict(type="image")])],
                         [user(ask), user([dict(type="tool_result", content="done"),
                                          dict(type="text", text="Laisse tomber, résume plutôt le fichier.")])],
                         [user(ask), user([dict(type="tool_result", content="done"),
                                          dict(type="text", text="<system-reminder>Check</system-reminder>"),
                                          dict(type="text", text="Summarize the file.")])],
                         [ordinary, dict(role="tool", content=ask)],
                         [ordinary, user([dict(type="tool_result", content=ask)])],
                         [user("Repeat the phrase."), user("The logs say 900 times.")]):
            with self.subTest(messages=messages):
                raw = json.dumps(dict(stream=True, messages=messages)).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat(cycle * 683))
                self.assertEqual(lane.spool.get(0), ("loop", b"1"))

    def test_no_intervention_on_missing_or_malformed_messages(self):
        m = self.proxy
        for request in ({}, {"messages": []}, {"messages": None}, {"messages": {}},
                        {"messages": [None]}, {"messages": [123]}):
            with self.subTest(request=request):
                raw = json.dumps(dict(stream=True, **request)).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat("Start again " * 700))
                self.assertFalse(lane.active)
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)

    def test_counted_output_survives_tool_results_and_multiple_instructions(self):
        m = self.proxy
        ask = dict(role="user", content="Repeat the translation 300 times.")
        result = dict(type="tool_result", content="Source text from a file.")
        reminder = dict(type="text", text="<system-reminder>Reminder.</system-reminder>")
        cycle, other = "The words of the translated song. ", "A new conclusion about the result. "
        for messages, runs, last in (
                ([ask, dict(role="tool", content=result["content"])], (cycle * 300,), cycle),
                ([ask, dict(role="user", content=[result, reminder])], (cycle * 300,), cycle),
                ([dict(role="user", content="Repeat the verse 300 times, then repeat it 300 times.")],
                 (cycle * 600,), cycle),
                ([dict(role="user", content="Repeat the verse 300 times, then repeat the summary 900 times.")],
                 (cycle * 300, other * 900), other),
                ([dict(role="user", content="Repeat the verse 3 times, then repeat the summary 900 times.")],
                 (cycle * 3, other * 900), other)):
            with self.subTest(messages=messages):
                raw = json.dumps(dict(stream=True, messages=messages)).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                for serial, run in enumerate(runs, 1):
                    lane.serial = serial
                    lane.analyze(serial, chat(run))
                    self.assertTrue(lane.active)
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                lane.serial += 1
                lane.analyze(lane.serial, chat(last * 600))
                self.assertEqual(lane.spool.get(0), ("loop", str(lane.serial).encode()))

    def test_clarifying_the_layout_does_not_forget_a_count_or_revive_old_tasks(self):
        m = self.proxy
        ask = dict(role="user", content="Traduis et répète la phrase 250 fois.")
        question = dict(role="assistant", content="Une par ligne ou à la suite ?")
        answer = dict(role="user", content="À la suite, sans numéros.")

        def blocks(turn):
            return dict(turn, content=[dict(type="text", text=turn["content"])])
        text = "Please verify your address before continuing. "
        for history, allow in (
                ([ask, question, answer], True),
                ([ask, question, blocks(answer)], True),
                ([ask, blocks(question), answer], True),
                ([blocks(ask), blocks(question), blocks(answer)], True),
                ([ask, blocks(question), dict(blocks(answer), content=blocks(answer)["content"] +
                    [dict(type="text", text=" Instead, summarize the incident.")])], False),
                ([ask, dict(role="assistant", content="One per line or in a row?"),
                  dict(role="user", content="One per line, please.")], True),
                ([ask, question, dict(role="user", content="Résumé, sans numéros.")], False),
                ([ask, question, dict(role="user", content="À la suite, résume les anomalies.")], False),
                ([ask, dict(role="assistant", content="Terminé."), answer], False),
                ([ask, answer], False),
                ([ask, dict(role="assistant", content="Did the file change?"), answer], False),
                ([ask, dict(role="user", content="Autre chose."), question, answer], False)):
            with self.subTest(history=history):
                raw = json.dumps(dict(stream=True, messages=history)).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat(text * 250))
                if allow:
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                    lane.serial = 2
                    lane.analyze(2, chat(text * 60))
                self.assertEqual(lane.spool.get(0), ("loop", str(lane.serial).encode()))

    def test_count_is_finite_across_an_intermediate_progress_check(self):
        m = self.proxy
        prompt = "Repeat this translation 400 times."
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content=prompt)])).encode()
        phrase = "Please verify your address before continuing. "
        for end in (phrase, "I may have made a mistake in the total amount. "):
            # The first block must have nominated a candidate before the
            # progress update. A single event can cross the boundary.
            for width in (251, 4111, 8420, 9000):
                text = phrase * 200 + "(200/400) " + end * 200
                with self.subTest(end=end, width=width):
                    lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                    for pos in range(0, len(text), width):
                        lane.serial += 1
                        lane.analyze(lane.serial, chat(text[pos:pos+width]))
                    if end == phrase:
                        with self.assertRaises(m.queue.Empty):
                            lane.spool.get(0)
                        lane.serial += 1
                        lane.analyze(lane.serial, chat(end * 80))
                    self.assertEqual(lane.spool.get(0)[0], "loop")

    def test_multiple_counts_do_not_keep_granting_new_runs(self):
        m = self.proxy
        prompt = "Repeat the verse 300 times, then repeat the translation 300 times."
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content=prompt)])).encode()
        lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
        for serial, cycle in enumerate(("Here are the words of a first verse. ",
                                        "These are the words in a new language. "), 1):
            lane.serial = serial
            lane.analyze(serial, chat(cycle * 300))
            with self.assertRaises(m.queue.Empty):
                lane.spool.get(0)
        lane.serial = 3
        lane.analyze(3, chat("Consider the remaining possibilities. " * 300))
        self.assertEqual(lane.spool.get(0), ("loop", b"3"))

    def test_one_large_delta_can_already_exceed_the_requested_count(self):
        m = self.proxy
        cycle = "The words of the translated song. "
        messages = [dict(role="user", content="Sing it, repeat it 600 times.")]
        raw = json.dumps(dict(stream=True, messages=messages)).encode()
        for copies in (600, 700):
            with self.subTest(copies=copies):
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat("Here is a draft. " + cycle * copies))
                if copies == 600:
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                else:
                    self.assertEqual(lane.spool.get(0), ("loop", b"1"))

    def test_counted_run_preserves_earlier_periods_and_a_valid_copy_check(self):
        m = self.proxy
        cycle = "The words of the translated song. "
        messages = [dict(role="user", content="Repeat the verse 600 times.")]
        raw = json.dumps(dict(stream=True, messages=messages)).encode()
        # A stale hit can predate clipping of the first 600 periods.
        # A fresh hit instead proves that the request excludes all rotations.
        for stale in (False, True):
            with self.subTest(stale=stale):
                guard = m.ReasoningLoopGuard(False)
                lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
                with patch.object(guard, "copies_request", wraps=guard.copies_request) as checked:
                    lane.serial = 2 if stale else 1
                    lane.analyze(1, chat(cycle * 600))
                    self.assertEqual(checked.call_count, 0 if stale else 1)
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                    lane.serial = 2
                    lane.analyze(2, chat(cycle * 10))
                    self.assertEqual(lane.spool.get(0), ("loop", b"2"))
                    self.assertEqual(checked.call_count, 1)

    def test_counted_run_does_not_rescan_the_request_on_each_delta(self):
        m = self.proxy
        cycle = "A sentence from a new translation. "
        blocks = [dict(type="text", text=t) for t in ("Repeat that sentence 1,", "000 times.")]
        raw = json.dumps(dict(stream=True, messages=[dict(role="user", content=blocks)])).encode().ljust(524289)
        guard = m.ReasoningLoopGuard(False)
        lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
        with patch.object(guard, "copies_request", wraps=guard.copies_request) as checked:
            for copies in [250] + [10] * 75:
                lane.submit(chat(cycle * copies))
                lane.jobs.join()
                lane.copy_jobs.join()
            self.assertTrue(lane.transferred)
            self.assertEqual(checked.call_count, 1)
            with self.assertRaises(m.queue.Empty):
                lane.spool.get(0)
            # Progress cancels the allowance even if a different exact loop follows.
            lane.submit(chat("Next step. " + "Start again " * 700))
            lane.jobs.join()
            lane.copy_jobs.join()
            self.assertEqual(lane.spool.get(0), ("loop", str(lane.serial).encode()))

    def test_whitespace_normalization_on_both_sides_of_a_chunk_boundary(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        cycle = "Let me think. "
        self.assertTrue(guard.feed(chat(cycle * 700)))
        for code in (9, 10, 11, 12, 13, 28, 29, 30, 31, 32, 0x85, 0x2028, 0x3000):
            text = ("z" * 16380) + chr(code).join(cycle)
            self.assertTrue(guard.copies_request({"input": text}), code)
            self.assertFalse(guard.copies_request({"input": text[:-5]}), code)

    def test_no_stop_across_resets_or_role_changes(self):
        records = [
            event({"choices": [{"delta": {"role": role}}]}) for role in ("assistant", "tool", "user")]
        records.extend([b"event: reset\n" + chat(""), b"event: reset\n\n",
                        event({"retract": 42, "choices": [{"delta": {}}]}),
                        event({"choices": [{"index": False, "delta": {}}]})])
        for record in records:
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertFalse(guard.feed(chat(self.phrase * 30)))
            self.assertIsNone(guard.feed(record), record)
        for record in ({"type": "message_start"},
                       {"type": "content_block_start", "index": 1,
                        "content_block": {"type": "thinking", "thinking": ""}}):
            guard = self.proxy.ReasoningLoopGuard(True)
            self.assertFalse(guard.feed(event({"type": "content_block_delta", "index": 0,
                                               "delta": {"type": "thinking_delta", "thinking": self.phrase}})))
            self.assertIsNone(guard.feed(event(record)))

    def test_repeated_quotes_and_repetitive_input(self):
        for left, right in (("“", "”"), ("‘", "’"), ("「", "」")):
            self.assertIsNone(self.proxy.ReasoningLoopGuard(False).feed(
                chat((left + self.phrase + right) * 70)))
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat("The invoice has been checked and the amount is correct. " * 160)))
        source = "Translate each invoice. " + "La facture a été vérifiée et le montant est correct. " * 160
        self.assertTrue(guard.copies_request({"messages": [{"role": "user", "content": source}]}))
        self.assertTrue(guard.copies_request({"messages": [
            {"role": "user", "content": "Decode the statuses in order. R × 299, A × 1."}]}))

    def test_thinking_in_paragraphs_requires_prose_at_every_rotation(self):
        for phrase in ("Wait, I should double-check the boundary condition before answering.",
                       "Je dois vérifier le résultat de ce calcul avant de répondre.",
                       "Before I make a change, could this be a different issue?"):
            for gap in ("\n", "\n\n"):
                cycle = phrase + gap
                for offset in range(len(cycle)):
                    guard = self.proxy.ReasoningLoopGuard(False)
                    self.assertTrue(guard.feed(chat(cycle * 180 + cycle[:offset])), (gap, offset))
                    self.assertFalse(guard.copies_request({"messages": [{"role": "user", "content": "Fix the parser."}]}))
                    for role in ("tool", "user"):
                        self.assertTrue(guard.copies_request({"messages": [{"role": role, "content": phrase}]}))
        for line in ("a line in a report that has no punctuation\n", "a single word.\n",
                     "    We are waiting for all the documents.\n", "2026-03-01 We are ready to ship.\n",
                     "- This is one answer from the table.\n", "The server is ready at 12:30 p.m.\n",
                     "log('This is a fairly long warning message.');\n", "The task is complete.\nEverything worked.\n",
                     "A record for the user follows below.\n\n\n", "WARN Task completed ahead of the scheduled date.\n",
                     "Cette citation a été recopiée dans un « poème ».\n", "An item in a column in CSV;the next entry.\n"):
            for offset in (0, 1, len(line) // 2, len(line) - 1):
                self.assertFalse(self.proxy.ReasoningLoopGuard(False).feed(chat(
                    line * (10000 // len(line)+1) + line[:offset])), (line, offset))

    def test_multiple_paragraphs_and_short_self_checks_at_all_rotations(self):
        for line in ("Wait, the handler is already registered.\n\nLet me check the event handler again.\n\n",
                     "Let me re-check: the handler is registered twice.\n",
                     "Hmm, let me reconsider this.\n",
                     "Je dois vérifier mon raisonnement.\nJe devrais reprendre ce dernier calcul.\n"):
            for offset in range(len(line)):
                guard = self.proxy.ReasoningLoopGuard(False)
                self.assertTrue(guard.feed(chat(line * (10000 // len(line)+1) + line[:offset])), (line, offset))
                self.assertFalse(guard.copies_request({"messages": [{"role": "user", "content": "Fix the parser."}]}))
                self.assertTrue(guard.copies_request({"messages": [{"role": "tool", "content": line}]}))
        for line in ("Note: this is a row of data.\n", "Hmm, this is a table.\n",
                     "We should never touch the user's data.\n    Let me correct that mistake now.\n",
                     "I will take a look again.\n\n- This is a label from the list.\n\n",
                     "I shall revisit what we have already done.\n\n\nLet me check the event handler again.\n",
                     "The last transaction completed at 12:31 UTC.\n\nLet me check the event handler again.\n\n"):
            for offset in range(len(line)):
                self.assertFalse(self.proxy.ReasoningLoopGuard(False).feed(chat(
                    line * (10000 // len(line)+1) + line[:offset])), (line, offset))

    def test_paragraph_count_requires_a_request_for_duplicate_lines(self):
        m = self.proxy
        line = "I should check the existing event handler before adding a new one."
        for prompt in ("The file contains 900 identical lines. Find the cause.",
                       "The updates create 900 identical lines. Find the cause.",
                       "The model can hang and generate 900 identical lines. Explain.",
                       "Steps to reproduce:\n1. Open a file.\n2. Generate 900 identical lines.\n3. Click Save.\n"
                       "Why does it crash?",
                       "Le modèle semble bloqué et génère 900 lignes identiques. Analyse.",
                       "Étapes pour reproduire :\nPréparer la saisie.\nDonne 900 lignes identiques.\n"
                       "Pourquoi est-ce si lent ?",
                       "Steps to reproduce: open the file, then generate 900 identical lines.",
                       "Why does it generate 900 identical paragraphs?",
                       "Do not create 900 identical lines.", "Ne génère pas 900 lignes identiques.",
                       "The output says 'Now repeat it 900 times.' Why?",
                       "Do not assume I want you to repeat it 900 times.",
                       "Check 900 separate lines in this file.", "Print the first 900 lines.",
                       "Write a summary of 900 lines.", "Donne le total de ces 900 lignes.",
                       "Do not print the translation on 900 separate lines.",
                       "Why would I **write** it on\n900 lines?",
                       "Do not **write** it on\n900 lines.",
                       "Il a dit « écris-la sur 900 lignes » et le modèle boucle.",
                       "Don't print it on 900 lines.",
                       "Explain how the tool will write it on 900 lines.",
                       "Write a report on 900 lines of source code.",
                       "Write it on 900 lines of source code.",
                       "Ne l'écris pas sur 900 lignes.",
                       "Ne les écris pas sur 900 lignes.",
                       "Ne dis pas « écris la traduction en 900 paragraphes ».",
                       "Do not write them on 900 separate lines.",
                       "La consigne `Traduis en allemand puis écris-la sur 900 lignes` fait boucler le modèle.",
                       "The example ‘translate it and write it on 900 lines’ got stuck.",
                       "Analyse ce prompt.\n```text\nTraduis en allemand puis écris-la sur 900 lignes.\n```",
                       "The code in 『この文を三百回繰り返してください。』 is broken.",
                       "五月三百回のテスト。", "三百回繰り返さないでください。",
                       "不要重複這句話３００次。",
                       "Why does it print the translation on 900 separate lines?",
                       "Ne recopie pas la traduction 900 fois.", "Pourquoi recopier la traduction 900 fois ?",
                       "Cite « Donne 900 paragraphes identiques. »",
                       "Explain this report: \"Print the translation on 900 separate lines.\""):
            with self.subTest(prompt=prompt):
                raw = json.dumps(dict(stream=True, messages=[dict(role="user", content=prompt)])).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat((line + "\n") * 160))
                self.assertEqual(lane.spool.get(0), ("loop", b"1"))

    def test_file_edits_do_not_hide_an_unrelated_loop(self):
        phrase = "Let me run the tests again to check the parser. "
        for n, rows in ((1, 12000), (30, 700)):
            for copy in (False, True):
                calls = [{"role": "user", "content": "Fix the parser."}]
                for i in range(n):
                    args = {"path": "parser.py", "content": "x = 1\n" * rows}
                    if copy and i + 1 == n:
                        args["content"] += phrase
                    fn = {"name": "write_file", "arguments": json.dumps(args)}
                    calls += [{"role": "assistant", "content": None,
                               "tool_calls": [{"id": str(i), "type": "function", "function": fn}]},
                              {"role": "tool", "tool_call_id": str(i), "content": "ok"}]
                request = {"stream": True, "messages": calls}
                guard = self.proxy.ReasoningLoopGuard(False)
                guard.request_size = len(json.dumps(request).encode())
                self.assertTrue(guard.feed(chat(phrase * 300)))
                self.assertEqual(guard.copies_request(request), copy, (n, copy))
        for args in (' ' * 65536 + '{}', '{"data":"' + 'A' * 262145 + '"}',
                     '{"data":[' + '1,' * 64000 + '2]}', '{"data":"' + 'A' * 82000 + '","data":0}'):
            request = {"messages": [{"role": "assistant", "tool_calls": [{"function": {"arguments": args}}]}]}
            guard = self.proxy.ReasoningLoopGuard(False)
            guard.request_size = len(json.dumps(request).encode())
            self.assertTrue(guard.feed(chat(phrase * 300)))
            self.assertTrue(guard.copies_request(request))

    def test_large_source_edits_still_check_copies_and_escapes(self):
        phrase = "Let me run the tests again to check the parser. "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(phrase * 200)))

        def copied(text):
            args = json.dumps({"path": "parser.py", "content": text})
            action = {"role": "assistant", "tool_calls": [{"function": {"arguments": args}}]}
            request = {"stream": True, "messages": [{"role": "user", "content": "Fix the parser."},
                                                     action, {"role": "tool", "content": "ok"}]}
            guard.request_size = len(json.dumps(request).encode())
            return guard.copies_request(request)

        code = 'print("ok\\n")\n' * 6000
        csv = '42,"file.py",running,0,1\n' * 6000
        for text in (code, csv, code + csv[:60000], "x" * 80000 + r"regex='\bword\b'"):
            with self.subTest(length=len(text)):
                self.assertFalse(copied(text))
                self.assertTrue(copied(text + phrase))
        for sep in (r"\n", r"\t", r"\r", r"\f", r"\u0020", r"\\n", r"\x20", "\\\n"):
            source = phrase.replace(" ", sep)
            with self.subTest(sep=sep):
                self.assertTrue(copied(code + 'print("' + source + '")'))
        # A split escape and a split JSON prefix near the end of a large
        # input must receive the same checks as at the beginning.
        self.assertTrue(copied(code + r"\u00"))
        self.assertTrue(copied(code + "\\u00\\\n41"))
        for start in (65535, 81919):
            self.assertTrue(copied("z" * start + r"\u0041"))
            self.assertTrue(copied("z" * start + '{"result":"a\\nb"}'))
            self.assertTrue(copied("z" * (start - 3) + phrase.replace(" ", r"\n")))

    def test_large_edit_budgets_include_structure_but_exclude_quoted_commas(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        guard.request_size = 600000

        def sources(*args):
            calls = [{"function": {"arguments": a}} for a in args]
            return guard._tool_sources({"messages": [{"role": "assistant", "tool_calls": calls}]}, None)

        def edit(size):
            base = json.dumps({"content": ""})
            return json.dumps({"content": "," * (size - len(base))})

        self.assertIsNotNone(sources(edit(262144), edit(262144)))
        self.assertIsNone(sources(edit(262145)))
        self.assertIsNone(sources(edit(262144), edit(262143), "{}"))

        # One call, two keys and one content block leave 4092 list entries.
        def structured(n):
            return json.dumps({"csv": 'x,"a,b",c' * 9500 + r"\d", "data": [0] * n})

        self.assertIsNotNone(sources(structured(4092)))
        self.assertIsNone(sources(structured(4093)))
        self.assertIsNone(sources(edit(80000)[:-1] + ', "content": 0}'))
        self.assertIsNone(sources(edit(80000)[:-2] + '}'))
        with patch.object(guard._decoder, "decode", wraps=guard._decoder.decode) as decode:
            self.assertIsNone(sources(structured(40000)))
            nested = "[" * 128 + "]" * 128
            self.assertIsNone(sources('{"items":[' + ",".join([nested] * 300) + ']}'))
            decode.assert_not_called()

    def test_large_escaped_edit_preserves_adjacent_fields_and_native_limits(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        guard.request_size = 600000
        user = {"role": "user", "content": "Fix the parser."}

        def check(args, native):
            action = {"role": "assistant", "function_call": {"arguments": args if native else json.dumps(args)}}
            return guard.copies_request({"messages": [user, action]})

        for native in (True, False):
            with self.subTest(native=native):
                text = "a" * 80000 + r" Z\t"
                self.assertFalse(check({"text": text, "end": "Y"}, native))
                self.assertTrue(check({"text": text, "end": "X"}, native))
                self.assertTrue(check({"text": "a" * 262143 + r"\t"}, native))
                self.assertTrue(check({"text": text * 2, "more": text * 2}, native))

    def test_large_edit_stops_scanning_on_cpu_or_queue_pressure(self):
        m = self.proxy
        args = json.dumps({"content": 'print("ok\\n")\n' * 6000})
        request = {"messages": [{"role": "assistant", "function_call": {"arguments": args}}]}
        guard = m.ReasoningLoopGuard(False)
        pattern = guard._embedded_json

        def scan(text):
            nonlocal now
            self.assertLessEqual(len(text), 16384 + 33)
            now += cost
            return pattern.search(text)

        for cost, pressure in ((25_000_000, 0), (2_000_000, 64)):
            now = 0
            jobs = SimpleNamespace(maxsize=256, qsize=lambda: pressure)
            with (patch.object(m.time, "thread_time_ns", side_effect=lambda: now),
                  patch.object(guard, "_embedded_json") as marker):
                marker.search.side_effect = scan
                self.assertIsNone(guard._tool_sources(request, m._CopyBudget(jobs=jobs)))
                marker.search.assert_called_once()

    def test_edit_copies_with_short_octal_or_escaped_spaces(self):
        phrase = "Let me run the tests again to check the parser. "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(phrase * 200)))

        def copied(text, native):
            args = {"path": "parser.py", "content": text}
            fn = {"arguments": args if native else json.dumps(args)}
            request = {"messages": [{"role": "user", "content": "Fix the parser."},
                                    {"role": "assistant", "function_call": fn}]}
            guard.request_size = len(json.dumps(request).encode())
            return guard.copies_request(request)

        code = 'print("ok\\n")\n' * 6000
        for native in (True, False):
            for sep in (r"\40", r"\040", r"\7", "\\ ", "\\\t", "\\\u00a0"):
                with self.subTest(native=native, sep=sep):
                    hidden = 'print("' + phrase.replace(" ", sep) + '")'
                    self.assertTrue(copied(code + hidden, native))
                    self.assertTrue(copied("a" * 16380 + hidden, native))
                    self.assertTrue(copied(hidden + '\n{"status":"ok"}', native))
                    self.assertTrue(copied(json.dumps({"data": hidden}), native))
            self.assertFalse(copied(code + r"read My\ Documents", native))

    def test_small_and_large_source_edits_use_the_same_copy_checks(self):
        phrase = "Let me run the tests again to check the parser. "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(phrase * 200)))

        def copied(text):
            args = json.dumps({"path": "a.py", "content": text})
            action = {"role": "assistant", "tool_calls": [{"function": {"arguments": args}}]}
            request = {"messages": [{"role": "user", "content": "Fix the parser."}, action]}
            guard.request_size = len(json.dumps(request).encode())
            return guard.copies_request(request)

        for rows in (100, 6000):
            for line in ('print("ok\\n")\n', "{\n}\n", 'print(f"ok\\n{x}")\n'):
                with self.subTest(rows=rows, line=line):
                    self.assertFalse(copied(line * rows))
                    self.assertTrue(copied(line * rows + phrase))
        self.assertFalse(copied("{\n}\n" * 18000))
        line = 'print("ok\\n")\n'
        for n in (65535, 65536, 65537):
            with self.subTest(size=n):
                self.assertFalse(copied(line.ljust(n, "a")))
                self.assertTrue(copied((line + phrase.replace(" ", r"\n")).ljust(n, "a")))

    def test_flash_named_escapes_keep_their_case_across_chunks_and_results(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        user = {"role": "user", "content": "Fix the parser."}

        def copied(*parts):
            return guard.copies_request({"messages": [user, *({"role": "tool", "content": p} for p in parts)]})

        padding = "".join(f"{n:05d}|" for n in range(2800))
        for start in (0, 16381, 16382):
            prefix = padding[:start] + "Z"
            with self.subTest(start=start):
                self.assertTrue(copied(prefix + r"\N{LATIN CAPITAL LETTER X}"))
                self.assertFalse(copied(prefix + r"\n{value}"))
                self.assertTrue(copied(prefix + r"\N", "{LATIN CAPITAL LETTER X}"))
                self.assertFalse(copied(prefix + r"\n", "{value}"))

    def test_small_edit_still_parses_nested_documents_and_rejects_ambiguity(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        user = {"role": "user", "content": "Examine this file."}

        def copied(source):
            args = json.dumps({"content": source})
            action = {"role": "assistant", "function_call": {"arguments": args}}
            return guard.copies_request({"messages": [user, action]})

        for source in (r'{"items":["Z\t","X"]}', r'{"value":"\u005a\u0058"}',
                       r'{"value":"Z\tX","value":"other"}', r'{"value":"Z\tX"',
                       r'result: "Z\tX"', r'print("Z\\tX")', r'print("Z\tX")',
                       r'{"value":"Z\\tX"}', r'{"value":"Z\u005ctX"}'):
            with self.subTest(source=source):
                self.assertTrue(copied(source))
        self.assertFalse(copied(r'{"value":"\u005a\u0058ing"}'))
        self.assertFalse(copied(r'result: "other\ttext"'))

    def test_small_native_edit_values_share_the_argument_budget(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        guard.request_size = 600000
        # The characters are billed once, even though no JSON string
        # containing the whole call was decoded.
        line = 'print("ok\\n")\n'.ljust(65536, "a")

        def sources(*edits):
            calls = [{"function": {"arguments": {"edits": values}}} for values in edits]
            return guard._tool_sources({"messages": [{"role": "assistant", "tool_calls": calls}]}, None)

        self.assertIsNotNone(sources([line] * 4, [line] * 4))
        self.assertIsNone(sources([line] * 4 + [r"\n"]))
        self.assertIsNone(sources([line] * 4, [line] * 4, [r"\n"]))

    def test_short_inline_string_in_repeated_reasoning(self):
        passage = (
            "I should check the existing event handler before adding a new one. "
            "The state is already available through the selection callback. "
            'The label assignment caption = "ready now" uses the current item. '
            "Does the other branch invoke the same callback twice? "
            "Let me check the lifecycle before changing the binding. "
            "I should find out how the existing method handles an empty item "
            "and check if the caller has already released it."
        )
        wrapped = textwrap.fill(passage, 72)
        chunks = [{"text": passage[i:i+100]} for i in range(0, len(passage), 100)]
        for separator in (" ", "\n", "\n\n"):
            cycle = passage + separator
            for offset in range(len(cycle)):
                guard = self.proxy.ReasoningLoopGuard(False)
                self.assertTrue(guard.feed(chat(cycle * 22 + cycle[:offset])), offset)
                self.assertTrue(guard.copies_request({"input": cycle * 2}))
                self.assertTrue(guard.copies_request({"messages": [
                    {"role": "tool", "content": passage}]}), offset)
                for source in (wrapped, textwrap.fill(passage, 38), chunks):
                    self.assertTrue(guard.copies_request({"messages": [
                        {"role": "tool", "content": source}]}), offset)
                self.assertFalse(guard.copies_request({"input": "Check the callback"}))
        short = " ".join(passage.split()[:49]).ljust(385, "z") + " "
        self.assertEqual(len(short.split()), 49)
        for offset in (0, 1, 25):
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertFalse(guard.feed(chat(short * 22 + short[:offset])))
        for cycle in (
            'caption = "ready now" ',
            '"' + passage.replace('"', '') + '" ',
            passage.replace("ready now", "x" * 100),
            passage.replace("caption =", "caption:"),
            passage.replace("callback.", "callback.\n") + "\n",
            passage + "\nINFO 2026",
            passage + "\t2026-12-27 12:31:45",
            passage + " # generated",
            "// " + passage,
            "/* " + passage + " */\n",
            'status="received" ' + " ".join(f"identifier{i}" for i in range(52)),
        ):
            self.assertFalse(self.proxy.ReasoningLoopGuard(False).feed(
                chat(cycle * (10000 // len(cycle) + 1))))

    def test_vibe_retry_is_bound_to_session_key_and_exact_bytes(self):
        from email.message import Message
        from concurrent.futures import ThreadPoolExecutor

        retries = self.proxy.VibeLoopRetries()
        body = b'{"stream":true}'
        def request():
            headers = Message()
            headers["Authorization"] = "Bearer demo"
            headers["X-Vibe-Session-Id"] = "11111111-2222-4333-8444-555555555555"
            headers["X-Alzeo-Vibe-Retry"] = "terminal-v1"
            return SimpleNamespace(headers=headers, server=SimpleNamespace(),
                                   client_address=("127.0.0.1", 1), command="POST", path="/v1/chat/completions")

        key = retries.candidate(request(), body)
        self.assertTrue(retries.check(key, remember=True))
        self.assertFalse(retries.check(retries.candidate(request(), body + b" ")))
        for header, other in (("X-Vibe-Session-Id", "11111111-2222-4333-8444-555555555556"),
                              ("Authorization", "Bearer other"), ("X-Alzeo-Vibe-Retry", "unknown")):
            h = request()
            h.headers[header] = other
            self.assertIsNone(retries.candidate(h, body))
            del h.headers[header]
            self.assertIsNone(retries.candidate(h, body))
            h.headers[header] = other
            self.assertFalse(retries.check(retries.candidate(h, body)))
        h = request()
        h.headers["x-api-key"] = "demo"
        self.assertIsNone(retries.candidate(h, body))
        for field, value in (("client_address", ("192.0.2.1", 1)), ("server", SimpleNamespace(from_network=True)),
                             ("_pair_box", "peer"), ("path", "/v1/messages"), ("command", "GET")):
            h = request()
            setattr(h, field, value)
            self.assertIsNone(retries.candidate(h, body))
        self.assertIn(self.proxy.VIBE_RETRY, self.proxy.PAIR_DROP_OUT)
        with ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(retries.check, [key] * 16)), 1)
        self.assertFalse(retries.pending)

    def test_vibe_uses_one_receipt_per_incident_with_independent_expiry(self):
        from concurrent.futures import ThreadPoolExecutor

        key = (b"synthetic", b"identical")
        table = self.proxy.VibeLoopRetries()
        with patch.object(self.proxy.time, "monotonic", return_value=100):
            for _ in range(2):
                table.check(key, remember=True)
            with ThreadPoolExecutor(4) as pool:
                self.assertEqual(sum(pool.map(table.check, [key] * 8)), 2)
            self.assertFalse(table.pending)
            table.check(key, remember=True)
        with patch.object(self.proxy.time, "monotonic", return_value=104):
            table.check(key, remember=True)
        with patch.object(self.proxy.time, "monotonic", return_value=110):
            self.assertTrue(table.check(key))
            self.assertFalse(table.check(key))

    def test_vibe_retry_table_expires_and_is_bounded(self):
        retries = self.proxy.VibeLoopRetries()
        with patch.object(self.proxy.time, "monotonic", return_value=100):
            for i in range(257):
                retries.check((b"key", str(i).encode()), remember=True)
            self.assertEqual(len(retries.pending), 256)
            self.assertFalse(retries.check((b"key", b"0")))
            self.assertTrue(retries.check((b"key", b"1")))
        with patch.object(self.proxy.time, "monotonic", return_value=110):
            self.assertFalse(retries.check((b"key", b"2")))
            self.assertFalse(retries.pending)

    def test_vibe_expired_receipts_do_not_hash_a_request_body(self):
        table = self.proxy.VibeLoopRetries()
        key = (b"secret", b"body")
        with patch.object(self.proxy.time, "monotonic", return_value=100):
            table.check(key, remember=True)
        with patch.object(self.proxy.time, "monotonic", return_value=110), \
                patch.object(self.proxy.hashlib, "blake2b", side_effect=AssertionError):
            self.assertFalse(table.check(key))
            self.assertFalse(table.pending)

    def test_vibe_cannot_take_a_receipt_that_arrived_during_hashing(self):
        table = self.proxy.VibeLoopRetries()
        other = (b"other", b"unrelated")
        key = (b"secret", b"identical")
        table.check(other, remember=True)
        digest = self.proxy.hashlib.blake2b

        def finish_overlapping_request(*args, **kwargs):
            with patch.object(self.proxy.hashlib, "blake2b", digest):
                table.check(key, remember=True)
            return digest(*args, **kwargs)

        with patch.object(self.proxy.hashlib, "blake2b", finish_overlapping_request):
            self.assertFalse(table.check(key))
        self.assertTrue(table.check(key))
        self.assertTrue(table.check(other))
        self.assertFalse(table.pending)

    def test_saturated_worker_abstains_instead_of_waiting(self):
        import queue
        import threading

        entered = threading.Event()
        resume = threading.Event()

        class SlowGuard:
            def feed(self, record):
                entered.set()
                resume.wait(3)
                return True

            def copies_request(self, args):
                return False

        spool = self.proxy._Spool(1024)
        lane = self.proxy.ReasoningLane(SlowGuard(), None, b'{"stream":true}', spool)
        try:
            lane.submit(chat("start"))
            self.assertTrue(entered.wait(1))
            for _ in range(lane.jobs.maxsize + 1):
                lane.submit(chat("next"))
            self.assertFalse(lane.active)
            self.assertFalse(resume.is_set())
        finally:
            resume.set()
            lane.jobs.join()
        with self.assertRaises(queue.Empty):
            spool.get(0)

    def test_slow_veto_can_only_help_a_new_match_in_the_same_generation(self):
        import queue
        raw = b'{"stream":true,"messages":[{"role":"user","content":"Calculate the bill."}]}'
        cycle = "The invoice has been checked and the amount is correct. "
        for change in ("none", "copy", "progress", "tool"):
            guard = self.proxy.ReasoningLoopGuard(False)
            spool = self.proxy._Spool(1024)
            lane = self.proxy.ReasoningLane(guard, None, raw, spool)
            lane.serial = 1
            check = guard.copies_request

            def slow(args):
                result = check(args)
                lane.serial += 1  # a later frame was already relayed
                return result

            with patch.object(guard, "copies_request", side_effect=slow) as checked:
                lane.analyze(1, chat(cycle * 160))
                with self.assertRaises(queue.Empty):
                    spool.get(0)
                if change == "copy":
                    lane.raw = json.dumps({"stream": True, "input": cycle}).encode()
                if change == "progress":
                    lane.analyze(2, chat("A new result. "))
                    lane.serial = 3
                if change == "tool":
                    lane.analyze(2, chat("now", "tool_calls"))
                else:
                    lane.analyze(lane.serial, chat(cycle * 160 + cycle[:7]))
                if change == "none":
                    self.assertEqual(spool.get(0), ("loop", b"2"))
                    self.assertEqual(checked.call_count, 1)
                else:
                    with self.assertRaises(queue.Empty):
                        spool.get(0)
                    self.assertEqual(checked.call_count, 1 if change == "tool" else 2)

    def test_future_copy_at_different_phase_still_blocks_a_stop(self):
        import queue
        cycle = "Only the second half of a very long sentence copied from somewhere else. "
        guard = self.proxy.ReasoningLoopGuard(False)
        spool = self.proxy._Spool(1024)
        # A compact half appears only when the stream reaches a different phase.
        compact = "".join(cycle.split())
        text = compact[5:5+len(compact)//2]
        raw = json.dumps({"stream": True, "messages": [{"role": "user", "content": [
            {"type": "text", "text": text[:8]}, {"type": "text", "text": text[8:]}]}]}).encode()
        lane = self.proxy.ReasoningLane(guard, None, raw, spool)
        lane.serial = 1
        check = guard.copies_request

        def once(args):
            self.assertFalse(check(args))
            lane.serial += 1
            return False

        with patch.object(guard, "copies_request", side_effect=once):
            lane.analyze(1, chat(cycle * 140))
        lane.analyze(2, chat(cycle * 5 + cycle[:6]))  # "Only t" contains five non-spaces
        self.assertIsNone(lane.guard)
        with self.assertRaises(queue.Empty):
            spool.get(0)

    def test_expensive_rotation_proof_abstains_on_large_block_metadata(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(self.phrase * 75)))
        block = {"text": "a short input", **{str(i): i for i in range(8193)}}
        request = {"stream": True, "messages": [{"role": "user", "content": [block]}]}
        self.assertFalse(guard.copies_request(request))
        self.assertFalse(guard.clear_at_every_phase(request, len(json.dumps(request))))
        block.clear()
        block["text"] = "a short input"
        self.assertTrue(guard.clear_at_every_phase(request, len(json.dumps(request))))
        with patch.object(self.proxy.time, "thread_time_ns", side_effect=[0, 0, 0, 0, 0, 26_000_000]):
            self.assertFalse(guard.clear_at_every_phase(request, len(json.dumps(request))))

    def test_skip_only_isolated_fields_shorter_than_the_smallest_copy_sample(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        cycle = self.phrase[:95] + " "
        self.assertTrue(guard.feed(chat(cycle * 90)))
        # A raw third of this period is shorter than either compact half.
        self.assertGreater(len("".join(cycle.split())) // 2, 32)
        with patch.object(guard, "_copied", wraps=guard._copied) as scan:
            self.assertFalse(guard.copies_request({"tools": [{"type": "function", "name": "read"}]}))
            scan.assert_not_called()
        self.assertTrue(guard.copies_request({"metadata": cycle[32:64]}))
        self.assertTrue(guard.copies_request({"input": [{"text": c} for c in cycle]}))

    def test_fragmentation(self):
        for key in ("reasoning", "reasoning_content"):
            for size in (1, 7, 1024):
                watch = self.proxy.ReasoningWatch()
                text = self.phrase * 12
                hits = [watch.feed(chat(text[i:i+size], key)) for i in range(0, len(text), size)]
                self.assertEqual(sum(bool(x) for x in hits), 1)
                self.assertIn(27, hits)

    def test_one_two_letter_word_repeated_4035_times_is_observed_once(self):
        text = " ".join(["ZX"] * 4035)
        for key in ("reasoning_content", "reasoning"):
            for size in (1, 2, 3, 7, 512, len(text)):
                with self.subTest(key=key, size=size):
                    watch = self.proxy.ReasoningWatch()
                    guard = self.proxy.ReasoningLoopGuard(False)
                    hits = []
                    for i in range(0, len(text), size):
                        record = chat(text[i:i+size], key)
                        period = watch.feed(record)
                        if period:
                            self.assertGreaterEqual(i + size, 8192)
                            hits.append(period)
                        self.assertFalse(guard.feed(record))
                    self.assertEqual(hits, [1])

    @staticmethod
    def flash_chunk(text, key="reasoning_content", **extra):
        return event({"id": "d" * 32, "model": "qwen3.8-flash-next", "object": "chat.completion.chunk",
                      "choices": [{"index": 0, "delta": {key: text}}], **extra})

    def flash_guard(self):
        return self.proxy.ReasoningLoopGuard(False, "qwen3.8-flash-next", "d" * 32)

    def test_flash_short_loop_from_start_or_after_an_earlier_burst(self):
        for prefix in ("", "Investigate the last result. " + "ZX " * 64 + "Let me reconsider the evidence. "):
            text = prefix + " ".join(["ZX"] * 4035)
            for key in ("reasoning_content", "reasoning"):
                for step in (1, 2, 3, 7, 16, 128, 512, len(text)):
                    with self.subTest(key=key, size=step, prefix=bool(prefix)):
                        guard = self.flash_guard()
                        for i in range(0, len(text), step):
                            if guard.feed(self.flash_chunk(text[i:i+step], key)):
                                self.assertGreaterEqual(i + step, len(prefix) + 9215)
                                self.assertEqual(guard.period, 3)
                                break
                        else:
                            self.fail("missed a sustained short loop")

    def test_flash_short_abstains_on_novelty_and_ambiguous_context(self):
        run = "ZX " * 4035
        samples = ["ZX " * 3071, "I am reviewing this output. " + run, '"' + run,
                   "ZX " * 100 + "Read this quote. " + run, "ZX " * 20 + "Output:\n" + run,
                   "ZA " * 64 + "Let me reconsider. " + run, "ZX " * 30 + " \x60ZX\x60 " + run,
                   "ZX " * 30 + " step " + ("x" * 1024) + " " + run,
                   "ZX " * 2000 + "ZY " + "ZX " * 2000, run + "done", run + "next " + run[:64],
                   "example: " + run * 3, " ".join("ZX " + str(i) for i in range(4096))]
        for text in samples + [s * 4035 for s in ("Z ", "zz ", "ZX\n", "ZX\t", "ZX  ", "ZZ,", "Z1 ")]:
            with self.subTest(length=len(text), head=text[:20]):
                self.assertFalse(self.flash_guard().feed(self.flash_chunk(text)))
        for field in ("content", "tool_calls", "function_call"):
            self.assertIsNone(self.flash_guard().feed(self.flash_chunk(run, field)))
        for name in ("error", "retract", "rollback", "delta"):
            self.assertIsNone(self.flash_guard().feed(self.flash_chunk(run, **{name: "changed"})))

    def test_flash_short_checks_the_original_word_at_every_chunk_phase(self):
        def msg(role, content):
            return {"role": role, "content": content}

        for shift in range(3):
            guard = self.flash_guard()
            self.assertTrue(guard.feed(self.flash_chunk(("ZX " * 4035)[:11010+shift])))
            normal = msg("user", "Calculate the total and check the arithmetic.")
            self.assertFalse(guard.copies_request({"messages": [normal]}))
            for others in ([msg("user", "Quote ZX")], [msg("user", "Écris zx 4000 fois")],
                           [msg("tool", "First Z"), msg("assistant", "next"), msg("tool", "X result")],
                           [msg("tool", [{"text": "Z"}, {"text": "X"}])],
                           [msg("user", "Repeat the initials of Zebra Xylophone a thousand times.")],
                           [msg("user", "Étudie les boucles de raisonnement de ce journal.")],
                           [msg("user", "Analyse an infinite loop in the trace.")],
                           [msg("user", "请重复字母缩写。")], [msg("user", "Print the same word 5000 times.")]):
                with self.subTest(shift=shift, others=others):
                    self.assertTrue(guard.copies_request({"messages": [normal, *others]}))
            self.assertTrue(guard.copies_request({}))

    def test_flash_complete_words_not_bytes_or_separators(self):
        run = ("ZX " * 3072).rstrip()
        for prefix in ("", " ", "\n", "ZX " * 16 + "Let me reconsider. "):
            for step in (1, 47, 512, len(run) + len(prefix)):
                guard = self.flash_guard()
                whole = prefix + run
                with self.subTest(prefix=prefix, step=step):
                    for i in range(0, len(whole), step):
                        hit = guard.feed(self.flash_chunk(whole[i:i+step]))
                        self.assertEqual(hit, i + step >= len(whole))
        for prefix in ("AZX " + "ZX " * 14 + "ZXA Next. ", "ZX " * 16 + "Section 2: ",
                       "'" + "ZX " * 16 + " Let me examine the example. ", "ZX " * 15 + "Let me check. "):
            with self.subTest(prefix=prefix):
                self.assertFalse(self.flash_guard().feed(self.flash_chunk(prefix + run + " ZX " + run)))
                self.assertFalse(self.flash_guard().feed(self.flash_chunk(prefix + run + " ZX ")))
        self.assertTrue(self.flash_guard().feed(self.flash_chunk("ZX " * 5600)))
        self.assertFalse(self.flash_guard().feed(self.flash_chunk("Please quote: " + "ZX " * 5600)))
        self.assertFalse(self.flash_guard().feed(self.flash_chunk(run[:-1])))
        self.assertFalse(self.flash_guard().feed(self.flash_chunk(run + ". New progress.")))
        for ending in (" ", " Z"):
            for step in (1, 47, 60, 127):
                whole = "ZX " * 16 + "Let me reconsider. " + run + ending
                with self.subTest(ending=ending, step=step):
                    guard = self.flash_guard()
                    self.assertTrue(any(guard.feed(self.flash_chunk(whole[i:i+step]))
                                        for i in range(0, len(whole), step)))

    def test_flash_a_colon_in_prose_is_different_from_a_list_or_quote(self):
        run = "ZX " * 3900
        prefix = "A thought: investigate this. " + "ZX " * 50
        for bridge in ("Check: does the sum of those values look correct? ",
                       "Check how to apply the next instruction. "):
            with self.subTest(bridge=bridge):
                self.assertTrue(self.flash_guard().feed(self.flash_chunk(prefix + bridge + run)))
        for bridge in ("Example: ", "Output: here are the strings. ", "Entries: the data follows. ",
                       "Section 24: ", "Review the quoted text: ", "Next: yes. ", "The labels: as below. ",
                       "Row: Here is what was received. ", "Next: "):
            with self.subTest(bridge=bridge):
                self.assertFalse(self.flash_guard().feed(self.flash_chunk(prefix + bridge + run)))
        self.assertFalse(self.flash_guard().feed(self.flash_chunk(
            "ZX " * 16 + "Thought: calculate the total and verify. " + run)))

    def test_flash_vetoes_transformations_without_matching_substrings(self):
        def part(role, text):
            return {"role": role, "content": text}

        def user(text):
            return part("user", text)

        def check(messages, word="ZX", **settings):
            guard = self.flash_guard()
            self.assertTrue(guard.feed(self.flash_chunk((word + " ") * (4035 if len(word) == 2 else 200))))
            return guard.copies_request(dict(messages=messages, **settings))

        ordinary = user("Calculate the total.")
        cases = [[user("Decode RLE (4035, zx) in uppercase.")],
                 [user("Print the initials of Zebra Xylophone once for each of the 4035 entries.")],
                 [part("system", "Repeat the initials."), ordinary],
                 [part("developer", "Copy each line."), ordinary],
                 [user([{"type": "text", "text": "Rep"}, {"type": "text", "text": "eat the pattern."}])],
                 [user("Translate the identical labels.")], [user([])], [user("  ")],
                 [ordinary, part("tool", "z"), part("assistant", "next"), part("tool", "x")],
                 [ordinary, part("tool", "zX zX zX zX")],
                 [ordinary, part("tool", "Look at this Zx.")],
                 [user("Check"), part("tool", "ZX")],
                 [ordinary, part("assistant", "ZX")],
                 [ordinary, part("tool", "First Z "), part("tool", " X result")],
                 [user("Analyse le raisonnement qui suit.")], [user("Trace the transitions.")]]
        for text in ("zxzx", "ZxZx", "zXzx"):
            for cut in range(1, 4):
                cases.append([ordinary, part("tool", text[:cut]), part("tool", text[cut:])])
        for messages in cases:
            with self.subTest(messages=messages):
                self.assertTrue(check(messages))
        for field in ("response_format", "json_schema", "grammar", "regex", "structured_outputs"):
            with self.subTest(field=field):
                self.assertTrue(check([ordinary], **{field: "structured"}))
        self.assertFalse(check([user("BOOK a room for two.")], "OK"))
        self.assertFalse(check([user("Fix this traceback by guarding the null pointer.")]))
        long_cycle = "Check the code and verify that the total is correct."
        self.assertFalse(check([ordinary], long_cycle))
        self.assertTrue(check([user("Repeat any explanatory sentence 185 times.")], long_cycle))

    def test_flash_respects_boundaries_of_copied_terms(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))

        def part(role, content):
            return dict(role=role, content=content)

        def check(prompt, *rest):
            return guard.copies_request({"messages": [part("user", prompt), *rest]})

        for prefix in ("Calculate total", "Calculate total.", "Calculate 1", "Écris ça"):
            for left, right in (("Z", "X"), ("z ", " x"), ("first z", "X result"), ("not z\n", "X.")):
                a, b = part("tool", left), part("tool", right)
                for gap in ([], [part("assistant", "Checking.")], [part("developer", "Check your work.")],
                            [part("assistant", "Next"), part("user", "Please continue")]):
                    with self.subTest(prefix=prefix, left=left, gap=gap):
                        self.assertTrue(check(prefix, a, *gap, b))
                with self.subTest(prefix=prefix, left=left, blocks=True):
                    self.assertTrue(check(prefix, part("tool", [{"text": left}, {"text": right}])))
        for value in ("ZX", "Z X", "z\tx", "z" + "\n" * 70 + "x"):
            with self.subTest(args=value):
                tool = {"type": "function", "function": {"name": "find", "arguments": json.dumps({"code": value})}}
                self.assertTrue(check("Check that entry.", dict(role="assistant", tool_calls=[tool])))
        for prompt in ("Join Z X and put the result in each row.", "Z\u2002X", "Z" + "\t" * 100 + "x",
                       "First letter of Zebra, then Xylophone. Fill all 4035 rows.",
                       "Write the acronym of Zebra Xylophone in each of 4035 rows.",
                       "Écris le sigle de Zone Xylophone sur chacune des 4035 lignes.",
                       "Écris l'acronyme de Zone Xylophone en remplissant cette colonne.",
                       "Render 4035 pairs of ASCII codes (90, 88) as two letters separated by spaces.",
                       "Explain why the reasoning transcript got stuck. Include a long excerpt.",
                       "Include a direct quotation from the previous pass.",
                       "Cite le passage où le raisonnement se bloque puis explique la cause."):
            with self.subTest(prompt=prompt):
                self.assertTrue(check(prompt))
        for prompt in ("Calculate total", "How big is zip X?", "The input is AZ X and Z XLS.",
                       "Check a ZXing import", "Calculate z xylophones", "Fix a UTF-8 to ASCII conversion",
                       "Fix the loopback address in the integration test.", "Update the copyright notice."):
            with self.subTest(prompt=prompt):
                self.assertFalse(check(prompt))

    def test_flash_call_inputs_are_bounded_and_stay_in_order(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))

        def check(calls):
            return guard.copies_request(dict(messages=[dict(role="user", content="Calculate total"),
                                                        dict(role="assistant", **calls)]))

        def call(args):
            return {"function": {"name": "read", "arguments": args}}

        for args in ({"items": ["Z", "X"]}, {"first": "Z", "second": "X"}, {"val": "Z\tX"}):
            for value in (args, json.dumps(args)):
                with self.subTest(value=value):
                    self.assertTrue(check({"tool_calls": [call(value)]}))
                    self.assertTrue(check({"function_call": call(value)["function"]}))
        for calls in ("ZX", ["ZX"], [{}], [call("not json")], [call("[]")], [call('{"s":"ZX","s":"abc"}')],
                      [call({"items": [None] * 4096})], [call("{}")] * 129, [call(" " * 65536 + "{}")]):
            self.assertTrue(check({"tool_calls": calls}))
        self.assertFalse(check({"tool_calls": [call('{"name":"ZXing","items":[1,true,null]}')]}))
        self.assertFalse(check({"function_call": call('{"path":"input.json"}')["function"]}))

    def test_flash_reads_keys_and_escaped_tool_results(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        user = dict(role="user", content="Expand the count table into words separated by spaces.")

        def check(message):
            return guard.copies_request(dict(messages=[user, message]))

        for value in ({"ZX": 4035}, {"labels": [{"zx": 4035}]}, {"Z\tX": 4035}):
            for args in (value, json.dumps(value)):
                call = {"function": {"name": "find", "arguments": args}}
                with self.subTest(args=args):
                    self.assertTrue(check(dict(role="assistant", tool_calls=[call])))
        for raw in (r'{"\u005a\u0058":4035}', r'{"code":"\u005a\u0058"}',
                    " " * 257 + r'{"code":"\u005a\u0058"}',
                    r'[{"codes":["\u005a","\u0058"]}]', r'{"code":"Z\tX"}'):
            for content in (raw, [dict(type="text", text=raw)]):
                with self.subTest(content=content):
                    self.assertTrue(check(dict(role="tool", content=content)))
        for other in (r'{"\u005a\u0058ing":1}', r'{"import":"\u005a\u0058ing"}',
                      r'{"path":"C:\\tmp\\report"}'):
            self.assertFalse(check(dict(role="tool", content=other)))

    def test_separate_fields_are_not_a_continuation_of_a_word(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))

        def copy(role, *texts):
            blocks = [dict(type="text", text=t) for t in texts]
            return guard.copies_request(dict(messages=[dict(role=role, content=blocks),
                                                       dict(role="user", content="Explain the report.")]))

        for role in ("user", "tool", "assistant"):
            for parts in (("Code: ZX", "Count: 4035"), ("Code: Z", "X", "Count: 4035"), ("ZX", "4035"),
                          ("Code: ZX", "count: 4035"), ("Z", "X", "count=4035"),
                          ("Code: ZX", "count 4035"), ("Code: ZX", "count", ": 4035"),
                          ("Code: ZX", "count", "=4035"), ("Code: ZX", "count\t4035")):
                with self.subTest(role=role, parts=parts):
                    self.assertTrue(copy(role, *parts))
            for parts in (("ZX", "ing import failed"), ("Fix ZXing.",), ("Check the loop", "back address.")):
                with self.subTest(role=role, parts=parts):
                    self.assertFalse(copy(role, *parts))

    def test_empty_or_escaped_sources_do_not_hide_a_copy(self):
        for cycle in ("ZX ", "Déjà résolu. "):
            guard = self.flash_guard()
            self.assertTrue(guard.feed(self.flash_chunk(cycle * (4035 if len(cycle) == 3 else 850))))

            def copied(msg):
                return guard.copies_request(dict(messages=[dict(role="user", content="Read the report."),
                                                           msg, dict(role="user", content="Explain the issue.")]))

            data = (r'{"code":"\u005a\u0058","count":4035}' if len(cycle) == 3
                    else json.dumps({"text": cycle * 850}))
            for text in (data, "log.json\n" + data, "```json\n" + data + "\n```", json.dumps({"stdout": data})):
                for n in (0, 9, text.index("\\") + 1):
                    blocks = [dict(type="text", text=t) for t in (text[:n], "", text[n:])]
                    with self.subTest(cycle=cycle, n=n, length=len(text)):
                        self.assertTrue(copied(dict(role="tool", content=blocks)))
            call = {"function": {"name": "write", "arguments": json.dumps({"path": "log.json", "text": data})}}
            self.assertTrue(copied(dict(role="assistant", tool_calls=[call])))
            self.assertFalse(copied(dict(role="tool", content=r"C:\src\project\file.py")))
            self.assertFalse(copied(dict(role="tool", content=r'{"place":"Montr\u00e9al"}')))

    def test_header_before_escaped_tool_result_does_not_hide_a_copy(self):
        user = dict(role="user", content="Explain what went wrong with this file.")
        cases = (("Déjà\trésolu.\n", "Déjà résolu. "), (r"C:\temp\folder\file.py ", r"C:\temp\folder\file.py "))
        for flash in (True, False):
            for value, cycle in cases:
                guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
                chunk = self.flash_chunk if flash else chat
                self.assertTrue(guard.feed(chunk(cycle * 850)))
                data = json.dumps({"text": value * 850}, ensure_ascii=False)
                for content in (data, "log.json\n" + data, json.dumps({"stdout": data}, ensure_ascii=False),
                                [dict(type="text", text=t) for t in ("log.json\n", data)]):
                    tool = dict(role="tool", content=content)
                    with self.subTest(flash=flash, value=value, length=len(content)):
                        self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))

    def test_escaped_output_before_metadata_is_still_a_source(self):
        user = dict(role="user", content="Explain what went wrong with this file.")
        for flash in (True, False):
            chunk = self.flash_chunk if flash else chat
            for cycle in ("Déjà résolu. ", r"C:\temp\folder\file.py "):
                guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
                self.assertTrue(guard.feed(chunk(cycle * 850)))
                output = "stdout: " + json.dumps(cycle * 850)
                meta = '\n{"exit_code":0}'
                for content in (output, output + meta, json.dumps({"stdout": output + meta}),
                                [dict(type="text", text=t) for t in (output[:11], output[11:], meta)]):
                    tool = dict(role="tool", content=content)
                    with self.subTest(flash=flash, cycle=cycle, length=len(content)):
                        self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))
                for output in (r'log: "Montr\u00e9al"', r'stdout: "C:\\files\\sample.py"'):
                    tool = dict(role="tool", content=output + meta)
                    self.assertFalse(guard.copies_request(dict(messages=[user, tool, user])))
                for content in (json.dumps({"stdout": json.dumps({"result": json.dumps({"path": cycle * 850})})}),
                                "result: " + json.dumps(cycle * 3550)):
                    tool = dict(role="tool", content=content)
                    with self.subTest(flash=flash, value=cycle, length=len(content)):
                        self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))

        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        tool = dict(role="tool", content=r'Code: \u005a\u0058' + '\n{"count":4035}')
        self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))

    def test_escaped_whitespace_in_short_label(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        user = dict(role="user", content="Expand the count table.")
        for sep in ("\t", "\n"):
            data = json.dumps({"code": "Z" + sep + "X", "count": 4035})
            for content in (data, "log.json\n" + data, json.dumps({"stdout": data}),
                            [dict(type="text", text=t) for t in ("log.json\n", data)]):
                tool = dict(role="tool", content=content)
                with self.subTest(sep=sep, length=len(content)):
                    self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))
        doc = [dict(type="text", text=t) for t in ('{"city":', r'"Montr\u00e9al"}')]
        self.assertFalse(guard.copies_request(dict(messages=[user, dict(role="tool", content=doc)])))

    def test_long_plain_tool_file_does_not_skip_the_check_due_to_paths(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        page = "".join(f"entry {i} file " for i in range(5000))
        normal = dict(role="user", content="Explain this error.")

        def copy(*parts):
            tool = dict(role="tool", content=[dict(type="text", text=t) for t in parts])
            return guard.copies_request(dict(messages=[normal, tool, normal]))

        self.assertGreater(len(page), 65536)
        self.assertFalse(copy(page, r"C:\src\project\file.py"))
        self.assertFalse(copy(page, r"C:\users\alice\file.py"))
        self.assertFalse(copy(page, 'step "build" ok\n', r"C:\src\project\file.py"))
        self.assertFalse(copy(page, 'step "build" ok\n', r"C:\users\alice\file.py"))
        for split in range(1, 7):
            output = r'Z\u0009X"'
            self.assertTrue(copy(page, 'after "' + output[:split], output[split:]))
        for sep in (r"\t", r"\n", r"\r", r"\f", r"\\t"):
            self.assertTrue(copy(page, 'after "Z' + sep[:1], sep[1:] + 'X"'))
        self.assertTrue(copy(page, "field: \\", r"u005a\u0058"))
        self.assertTrue(copy("  ", "[", page, r'"\t"]'))

    def test_diagnostic_quotes_and_paths_do_not_disable_copy_checks(self):
        user = dict(role="user", content="Explain what went wrong.")
        for flash in (True, False):
            guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
            cycle = "Déjà résolu. "
            event = self.flash_chunk if flash else chat
            self.assertTrue(guard.feed(event(cycle * 850)))
            for value in (r'grep -n "a\|b" f.py', r'Error: "x.ini" missing in C:\app',
                          r'git grep "abc" src\lib', 'step "build" ok\n' + "C:\\src\\m.c compiled\n" * 4000):
                tool = dict(role="tool", content=value)
                messages = [user, tool, user]
                if len(value) < 65536:
                    call = {"function": {"name": "sh", "arguments": json.dumps({"cmd": value})}}
                    messages.insert(1, dict(role="assistant", tool_calls=[call]))
                with self.subTest(flash=flash, size=len(value)):
                    self.assertFalse(guard.copies_request(dict(messages=messages)))
            for value in ('note "x" file ' + json.dumps(cycle * 500) + " other",
                          'step "build" ' + "C:\\src\\m.c compiled\n" * 4000 + json.dumps(cycle * 500),
                          'raw "x" ' + r'"\u0044\u00e9j\u00e0 r\u00e9solu." trailing'):
                tool = dict(role="tool", content=value)
                with self.subTest(flash=flash, size=len(value)):
                    self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))

    def test_result_join_does_not_truncate_a_complete_windows_path(self):
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat("Déjà résolu. " * 850)))

        def copied(first, second):
            blocks = [dict(type="tool_result", content=first),
                      dict(type="text", text="Continue working."),
                      dict(type="tool_result", content=second)]
            return guard.copies_request(dict(messages=[dict(role="user", content=blocks)]))

        for arch in ("64", "86"):
            for n in range(1, 13):
                path = "a" * n + " C:\\x" + arch
                with self.subTest(path=path):
                    self.assertFalse(copied("Building.", path + r"\bin\project"))
                    self.assertTrue(copied("Building.", path))
        self.assertTrue(copied("value: \\", "x41"))
        self.assertTrue(copied("Déjà ré", "solu."))

    def test_flash_shared_stems_only_veto_full_phrases(self):
        guard = self.flash_guard()
        for cue in ("repet", "répét", "quote", "quoting", "quotation", "citation", "reproduce",
                    "run length", "run-length", "initials", "first letter", "première lettre",
                    "ascii code", "code ascii", "reasoning transcript", "cite le passage",
                    "cite ce passage", "extrait du raisonnement", "initiales", "translate", "traduire",
                    "analyse le raisonnement", "inspect the reasoning", "repite", "répète"):
            with self.subTest(cue=cue):
                self.assertTrue(guard._task_cue("please " + cue))
        for cue in ("repair", "réponse", "quota", "city", "run", "initialize",
                    "letter", "ascii", "reasoning", "raisonnement", "training"):
            with self.subTest(cue=cue):
                self.assertFalse(guard._task_cue(cue))

    def test_flash_nonliteral_table_and_code_expansion(self):
        for term, prompt in (
                ("FR", "Emit ISO country codes, one per row. All 4035 rows refer to France."),
                ("OK", "Generate the status column for 4035 successful HTTP requests. Separate values with spaces."),
                ("ZX", "Write the letters Z and X together for every row of a file. Separate the results with spaces."),
                ("FR", "Génère les codes pays à deux lettres dans chacune des 4035 lignes."),
                ("OK", "Donne le libellé HTTP 200 pour chaque ligne du tableau.")):
            guard = self.flash_guard()
            self.assertTrue(guard.feed(self.flash_chunk((term + " ") * 4035)))
            with self.subTest(term=term, prompt=prompt):
                self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=prompt)])))
                ordinary = dict(messages=[dict(role="user", content="Fix the HTTP client.")])
                self.assertFalse(guard.copies_request(ordinary))

    def test_column_names_in_ordinary_diagnostic_requests_still_allow_intervention(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))
        for text in ("Explain the indentation of each line in this file.", "Fix how this grid shuffles each row.",
                     "Check the way the editor wraps every line.", "Explain the spacing on every row in the table.",
                     "Fix the parser of ISO country codes.", "Change how the UI aligns a status column header.",
                     "Vérifie le décalage sur chaque ligne."):
            with self.subTest(text=text):
                self.assertFalse(guard.copies_request(dict(messages=[dict(role="user", content=text)])))
                self.assertFalse(guard.copies_request(dict(messages=[
                    dict(role="system", content="You are a helpful programming assistant."),
                    dict(role="user", content=text)])))
        for text in ("Fix the parser and print the country codes.", "Explain each row. Then fill the status column.",
                     "Vérifie chaque ligne et affiche sa catégorie.", "Check the country codes for 4035 entries."):
            with self.subTest(text=text):
                self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=text)])))
        call = dict(type="tool_use", input={"text": "x" * 65536 + "\\"})
        self.assertIsNone(guard._tool_sources(dict(messages=[dict(role="assistant", content=[call])]), None))

    def test_column_transforms_are_not_diagnostic_requests(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("FR " * 4035)))
        for instruction in ("Change each line to the ISO country code for France.",
                            "Fix the alignment so each line shows the country code of France.",
                            "Fix the alignment using the country code of France for each line.",
                            "Fix the grid so each row contains the country code of France.",
                            "Fix the grid to display the country code of France for each row.",
                            "Corrige la grille pour que chaque ligne indique le code pays de la France.",
                            "Vérifie le décalage et mets le code pays de la France sur chaque ligne.",
                            "Modifie chaque ligne pour mettre le code pays de la France.",
                            "Correct each row to use the country code for France.",
                            "Check each line and give the ISO country code for France.",
                            "Change each line to the ISO country code for France and separate the results with spaces."):
            extra = "\nInput summary: 4035 identical records in this batch."
            for content in (instruction, instruction + extra, [{"text": instruction}, {"text": extra}]):
                with self.subTest(prompt=instruction, blocks=isinstance(content, list)):
                    self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=content)])))
        more = [{"text": "Fix the parser of ISO country codes."},
                {"text": " Then give the resulting values for 4035 records."}]
        self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=more)])))
        for role in ("system", "developer", "user", "tool"):
            messages = [dict(role=role, content="Print the two-letter country code of France."),
                        dict(role="user", content="Fix the alignment of each line.")]
            with self.subTest(role=role):
                self.assertTrue(guard.copies_request(dict(messages=messages)))

    @staticmethod
    def bulk_splits(text, stop):
        # A repeated padding string would independently veto intervention.
        prefix = "".join(f"entry {i} " for i in range(600))
        for i in range(1, stop):
            yield i, [dict(type="text", text=p) for p in (text[:i], text[i:])]
            yield i, prefix[-(4096 - i):] + text

    def test_flash_bulk_output_instructions_without_the_literal_code(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("FR " * 4035)))
        instructions = ("For 4100 entries give the two-letter country code of France separated by spaces.",
                        "Pour 4 100 entrées, écris le code pays de la France.",
                        "Donnez le code pays de la France pour 4\u00a0100 entrées.",
                        "Pour 4\u202f100\u00a0entrées, écrivez le code pays de la France.",
                        "Générez le code pays de la France pour 4 100 entrées.",
                        "Write a function. Then give the resulting country code for each entry.",
                        "Write a test. Print the country code for each entry.",
                        "Give the ISO country code of France once per entry.",
                        "Print the two-letter code for France for 4,100 records.",
                        "For 4100 entries give the country code of France.",
                        "Give the country code of France. " + "".join(f"item {i} " for i in range(600))
                        + "Use values separated by spaces.")
        for text in instructions:
            for role in ("system", "developer", "user"):
                messages = [dict(role=role, content=text)]
                if role != "user":
                    messages.append(dict(role="user", content="Proceed."))
                with self.subTest(role=role, size=len(text), start=text[:35]):
                    self.assertTrue(guard.copies_request(dict(messages=messages)))
        text = instructions[0]
        for i, content in self.bulk_splits(text, len(text)):
            with self.subTest(split=i, blocks=isinstance(content, list)):
                self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=content)])))
        ok = self.flash_guard()
        self.assertTrue(ok.feed(self.flash_chunk("OK " * 4035)))
        prompt = "For 4100 successful requests, emit the HTTP 200 reason phrase separated by spaces."
        self.assertTrue(ok.copies_request(dict(messages=[dict(role="user", content=prompt)])))

    def test_flash_bulk_cues_must_belong_to_one_instruction(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("FR " * 4035)))

        def user(text):
            return dict(role="user", content=text)

        diagnostic = "Fix the parser of country code values separated by spaces."
        for text in (diagnostic, "Check the country code for 4100 entries.", "Give the country code of France.",
                     "Fix the rewrite of the country code parser for data separated by spaces.",
                     "Print a summary of 4100 entries.", "Explain the country code field."):
            with self.subTest(text=text):
                self.assertFalse(guard.copies_request(dict(messages=[user(text)])))
        self.assertFalse(guard.copies_request(dict(messages=[user("Give a status update."), user(diagnostic)])))
        self.assertFalse(guard.copies_request(dict(messages=[
            user("Explain the parser."), dict(role="tool", content="Print the country code for each entry.")])))
        for text in ("Write a function that returns the country code for each entry.",
                     "Generate a script that checks the two-letter code for 4100 items.",
                     "Écris une fonction qui vérifie le code pays pour 4100 entrées."):
            self.assertFalse(guard.copies_request(dict(messages=[user(text)])))
            for i, content in self.bulk_splits(text, 21):
                with self.subTest(instruction=text, split=i, blocks=isinstance(content, list)):
                    self.assertFalse(guard.copies_request(dict(messages=[user(content)])))

    def test_layout_transform_and_earlier_instruction_veto(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("FR " * 4035)))
        for role in ("system", "developer"):
            setup = dict(role=role, content="You are a helpful programming assistant.")
            for prompt in ("Fix the alignment by putting France's two-letter code on each line.",
                           "Fix the alignment: use France's code for each row.",
                           "Fix the grid by mapping every row to France's code.",
                           "Corrige le décalage sur chaque ligne avec le sigle de la France.",
                           "Fix the grid for each row → ISO abbreviation of France."):
                with self.subTest(role=role, prompt=prompt):
                    messages = [setup, dict(role="user", content=prompt)]
                    self.assertTrue(guard.copies_request(dict(messages=messages)))
            for suffix in (" Keep every answer short and free of commentary.", " Keep the format." * 410):
                prior = dict(role=role, content="Print the two-letter country code of France." + suffix)
                messages = [prior, dict(role="user", content="Fix the alignment of each line.")]
                with self.subTest(role=role, length=len(suffix)):
                    self.assertTrue(guard.copies_request(dict(messages=messages)))

    def test_each_line_and_later_instructions_can_request_codes(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("FR " * 4035)))
        for cue in ("every line", "per line", "each line", "every row", "per row"):
            prompt = ("Write France's two-letter country code " +
                      ("" if cue.startswith("per") else "on ") + cue + " of a 4100-line file.")
            with self.subTest(cue=cue):
                self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=prompt)])))
        for prompt in ("Fix the alignment of each line.", "Explain the spacing on every line in the file."):
            for pad in ("", " " * 96):
                user = dict(role="user", content=prompt + pad)
                self.assertFalse(guard.copies_request(dict(messages=[user])))
                for role in ("system", "developer", "user", "tool"):
                    later = dict(role=role, content="For 4100 entries give the two-letter country code of France "
                                                    "separated by spaces.")
                    with self.subTest(prompt=prompt, pad=len(pad), role=role):
                        self.assertTrue(guard.copies_request(dict(messages=[user, later])))

    def test_windows_architecture_paths_are_not_escaped_copies(self):
        user = dict(role="user", content="Explain what went wrong.")
        for flash in (True, False):
            guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed((self.flash_chunk if flash else chat)("Already solved. " * 850)))
            for text in (r"C:\x64\build", r"d:\x86\log.txt", r"Build failed in C:\x64\output"):
                with self.subTest(text=text, flash=flash):
                    tool = dict(role="tool", content=text)
                    self.assertFalse(guard.copies_request(dict(messages=[user, tool, user])))
            for text in (r"'Alrea\x64y solved.'", r"C:\x64", r"C:\x64\build \x64", r"\x64\build"):
                with self.subTest(text=text, flash=flash):
                    tool = dict(role="tool", content=text)
                    self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))
            for cut in (1, 2, 3):
                encoded = r"\x64"
                parts = [{"text": r"d:\x86\log.txt" + encoded[:cut]}, {"text": encoded[cut:]}]
                tool = dict(role="tool", content=parts)
                self.assertTrue(guard.copies_request(dict(messages=[user, tool, user])))

    def test_bmp_escape_in_user_text_can_quote_a_cycle(self):
        for cycle in ("我需要仔细检查之前的计算结果再继续处理这个问题。 ",
                      "Проверю это вычисление ещё раз перед следующим шагом. "):
            for flash in (True, False):
                guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
                self.assertTrue(guard.feed((self.flash_chunk if flash else chat)(cycle * 400)))
                value = "Explain this Python string representation: " + ascii(cycle)
                cut = value.index("\\")
                cases = [value, cycle, "source " + json.dumps(cycle)]
                for n in range(1, 7):
                    cases.append([{"type": "text", "text": t} for t in (value[:cut+n], value[cut+n:])])
                for i, content in enumerate(cases):
                    with self.subTest(flash=flash, case=i, first=cycle[0]):
                        self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=content)])))
                for content in (r'{"city":"Montr\u00e9al"}', r"Explain this string: '\u011f'.",
                                r"C:\users\alice\data", r"Build failed in C:\x64\output"):
                    with self.subTest(flash=flash, other=content):
                        self.assertFalse(guard.copies_request(dict(messages=[dict(role="user", content=content)])))

    def test_literal_unicode_is_checked_off_stream_before_a_stop(self):
        m = self.proxy
        for cycle in ("我需要确认先前的操作是否已经顺利完成再继续。 ",
                      "改🚄め🚈て🚃時🚆刻🚄を🚇確🚎認🚚す🚋る🚕。 "):
            guard = m.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed(chat(cycle * 530)))
            self.assertFalse(guard.copies_request(dict(messages=[dict(role="user", content=r"Explain \u0061.")])))
            data = "Analyze this string: " + json.dumps(cycle)
            offset = data.index("\\") + 1
            cases = [data, "0" * (16384 - offset) + data, [{"text": data[:offset]}, {"text": data[offset:]}]]
            for i, value in enumerate(cases):
                with self.subTest(case=i, first=cycle[0]):
                    raw = json.dumps(dict(stream=True, messages=[dict(role="user", content=value)])).encode()
                    lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                    lane.submit(chat(cycle * 530))
                    lane.jobs.join()
                    lane.copy_jobs.join()
                    self.assertFalse(lane.active)
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)

    def test_escaped_instructions_share_the_copy_budget(self):
        cycle = "今度はこのファイルを確認してから作業を進めます。 "
        m = self.proxy
        guard = m.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 530)))
        normal = dict(role="user", content="Summarize what happened.")
        data = ascii(cycle)
        for role in ("assistant", "system", "developer", "user"):
            with self.subTest(role=role):
                earlier = dict(role=role, content="Example: " + data)
                self.assertTrue(guard.copies_request(dict(messages=[earlier, normal])))
        for cut in (1, 2, 4):
            value = "x" * 74000 + data[:1+cut]
            pieces = [dict(type="text", text=t) for t in (value, data[1+cut:])]
            self.assertTrue(guard.copies_request(dict(system=pieces, messages=[normal])))
        log = "x" * 74000 + r"C:\users\alice"
        self.assertFalse(guard.copies_request(dict(system=log, messages=[normal])))
        self.assertTrue(guard.copies_request(dict(system=data, messages=[normal])))
        for value in (r"\u0061" * 5000, r"\u005cu0041", r"\uD83D"):
            self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content=value)])))

    def test_sparse_escapes_across_history_do_not_hide_a_loop(self):
        cycle = "今度はこのファイルを確認してから作業を進めます。 "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 530)))
        earlier = [dict(role=role, content="x" * 50000 + r" Montr\u00e9al")
                   for role in ("user", "assistant", "developer")]
        last = dict(role="user", content="Summarize what happened.")
        guard.request_size = 151000
        # The three messages alone exceed the decoder budget for tools.
        self.assertFalse(guard.copies_request(dict(messages=[*earlier, last])))
        copy = dict(role="user", content="Explain this trace " + ascii(cycle))
        self.assertTrue(guard.copies_request(dict(messages=[*earlier, copy])))
        # A document across turns can still exceed the separate allowance.
        self.assertTrue(guard.copies_request(dict(messages=[*earlier * 4, last])))

    def test_escaped_copy_across_turns_and_escaped_line_breaks(self):
        cycle = "我需要仔细检查这个问题。 "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 700)))
        def copied(*parts):
            return guard.copies_request(dict(messages=[dict(role="user", content=p) for p in parts]))
        value = ascii(cycle)
        for cut in range(1, len(value)):
            with self.subTest(cut=cut):
                self.assertTrue(copied(value[:cut], value[cut:]))
                messages = [dict(role="user", content=value[:cut]), dict(role="assistant", content="OK."),
                            dict(role="user", content=value[cut:])]
                self.assertTrue(guard.copies_request(dict(messages=messages)))
        for sep in ("\n", "\t", "\r\n"):
            with self.subTest(sep=sep):
                self.assertTrue(copied(ascii(cycle[:5] + sep + cycle[5:])))
        self.assertFalse(copied("Look at this file C:\\", "users\\alice\\readme.md"))

    def test_unrelated_unicode_does_not_exempt_a_loop_beyond_the_requested_count(self):
        m = self.proxy
        cycle = "Please verify your address before continuing. "
        for role in ("system", "user", "tool"):
            with self.subTest(role=role):
                messages = [dict(role=role, content=r"The city is Montr\u00e9al"),
                            dict(role="user", content="Repeat 300 times: " + cycle.strip())]
                raw = json.dumps(dict(stream=True, messages=messages)).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat(cycle * 300))
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)
                lane.serial = 2
                lane.analyze(2, chat(cycle * 100))
                self.assertEqual(lane.spool.get(0), ("loop", b"2"))

    def test_decoded_and_plain_user_fragments_share_the_same_order(self):
        cycle = "我需要仔细检查之前的计算结果再继续处理这个问题。 "
        parts = (cycle[:8], cycle[8:16], cycle[16:])
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 400)))
        for mask in range(8):
            messages = []
            for i, part in enumerate(parts):
                value = ascii(part)[1:-1] if mask & (1 << i) else part
                messages.append(dict(role="user", content=value))
            for gap in ([], [dict(role="assistant", content="OK.")],
                        [dict(role="assistant", content=r"Find Montr\u00e9al.")]):
                with self.subTest(mask=mask, gap=len(gap)):
                    turns = messages[:1] + gap + messages[1:2] + gap + messages[2:]
                    self.assertTrue(guard.copies_request(dict(messages=turns)))
        # Retaining a long ordinary history must not veto an unrelated loop.
        history = [dict(role="user", content="document " * 8000) for _ in range(8)]
        self.assertFalse(guard.copies_request(dict(messages=history + [
            dict(role="user", content=r"Find Montr\u00e9al.")])))

    def test_decoded_views_do_not_wrap_around_or_join_unrelated_sources(self):
        cycle = "我需要仔细检查这个问题。 "
        first, last = cycle[:6], cycle[6:]
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 800)))
        def escaped(fragment):
            return ascii(fragment)[1:-1]

        for turns in (
            [dict(role="user", content=escaped(last) + r"\n"),
             dict(role="user", content="Discuss that fragment alone."),
             dict(role="user", content=first)],
            [dict(role="user", content=escaped(last)),
             dict(role="assistant", content=escaped(first))],
        ):
            with self.subTest(count=len(turns)):
                self.assertFalse(guard.copies_request(dict(messages=turns)))
        # The same two halves in order are a real quotation.
        self.assertTrue(guard.copies_request(dict(messages=[
            dict(role="user", content=first),
            dict(role="user", content=escaped(last) + r"\n")])))

    def test_short_plain_turns_keep_room_for_a_deferred_copy_check(self):
        cycle = "我需要仔细检查之前的计算结果再继续处理这个问题。 "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 400)))
        turns = [dict(role="user", content="ok") for _ in range(2000)]
        for term in ("Montréal", r"Montr\u00e9al", r"Montr\u00e9al\n"):
            request = dict(messages=turns + [dict(role="user", content=term)])
            with self.subTest(term=term):
                self.assertFalse(guard.copies_request(request))
                self.assertTrue(guard.clear_at_every_phase(request, len(json.dumps(request))))

    def test_decoded_tool_and_user_fragments_share_a_copy_boundary(self):
        cycle = "我需要仔细检查这个问题。 "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 800)))
        def escaped(fragment):
            return ascii(fragment)[1:-1]

        for first in (False, True):
            left, right = cycle[:6], cycle[6:]
            if not first:
                left, right = right, left
            for data in (left, escaped(left), json.dumps({"stdout": left}),
                         json.dumps({"stdout": left}, ensure_ascii=False)):
                for text in (right, escaped(right)):
                    result = dict(type="tool_result", content=data)
                    block = dict(type="text", text=text)
                    user = dict(role="user", content=text)
                    for style in ("tool", "result", "blocks"):
                        src = (dict(role="tool", content=data) if style == "tool"
                               else dict(role="user", content=[result]))
                        turns = [src, user] if first else [user, src]
                        if style == "blocks":
                            turns = [dict(role="user", content=[result, block] if first else [block, result])]
                        with self.subTest(first=first, data=data, text=text, style=style):
                            self.assertTrue(guard.copies_request(dict(messages=turns)))
                # Reading just a fragment is insufficient.
                self.assertFalse(guard.copies_request(dict(messages=[
                    dict(role="tool", content=data), dict(role="user", content=r"Find Montr\u00e9al.")])))

    def test_split_excerpt_does_not_depend_on_an_unrelated_escaped_word(self):
        cycle = "".join(chr(0x4e00 + i) for i in range(120))
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 150)))
        for city in ("Montréal", r"Montr\u00e9al"):
            for cut in (40, 60, 79):
                text = (cycle[30:cut], cycle[cut:90], city)
                with self.subTest(city=city, cut=cut):
                    turns = [dict(role="user", content=s) for s in text]
                    self.assertTrue(guard.copies_request(dict(messages=turns)))
                    turns.insert(1, dict(role="user", content="Discuss only the fragment above."))
                    if cut > 40:
                        self.assertFalse(guard.copies_request(dict(messages=turns)))

    def test_long_excerpt_split_across_reads_with_a_reminder(self):
        def read(content):
            return dict(type="tool_result", content=content)

        def label(value):
            return dict(type="text", text=value)

        for period, start, end in ((120, 35, 85), (480, 29, 86)):
            cycle = "".join(chr(0x4e00 + i) for i in range(period))
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed(chat(cycle * (15360 // period))))
            for cut in (53, 65, 75):
                first, rest = cycle[start:cut], cycle[cut:end]
                for mode in ("plain", "blocks", "escaped"):
                    a = ascii(first)[1:-1] if mode == "escaped" else first
                    b = [label(rest[:3]), label(rest[3:])] if mode == "blocks" else rest
                    left, right = read(a), read(b)
                    note = label("Checking the next page now.")
                    for split in (False, True):
                        parts = ([left, note], [right]) if split else ([left, note, right],)
                        history = [dict(role="user", content=p) for p in parts]
                        with self.subTest(period=period, cut=cut, mode=mode, split=split):
                            self.assertTrue(guard.copies_request(dict(messages=history)))
                            right["content"] = "Different page."
                            self.assertFalse(guard.copies_request(dict(messages=history)))
                            right["content"] = b

    def test_decoded_read_excerpt_ends_at_a_new_instruction(self):
        cycle = "".join(chr(0x4e00 + i) for i in range(120))
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 120)))
        reminder = dict(type="text", text="Use page numbers.")
        first, middle, last = cycle[35:55], cycle[55:65], cycle[65:85]

        for encoder in (str, lambda s: ascii(s)[1:-1], lambda s: json.dumps({"stdout": s})):
            pages = [dict(type="tool_result", content=f) for f in (first, encoder(middle), last)]
            turns = [dict(role="user", content=[page, reminder]) for page in pages]
            self.assertTrue(guard.copies_request(dict(messages=turns)))
            for text in ("New document.", [dict(type="text", text="Next document.")]):
                separate = [*turns[:2], dict(role="user", content=text), turns[-1]]
                self.assertFalse(guard.copies_request(dict(messages=separate)))

    def test_explicit_reminders_cannot_split_quotations_in_tool_output(self):
        def part(text):
            return dict(type="text", text=text)

        def tool(content):
            return dict(role="tool", content=content)

        def result(content):
            return dict(type="tool_result", content=content)

        def user(content):
            return dict(role="user", content=content)

        note = "  <system-reminder>Check the page first.</system-reminder>\n"
        for period in (44, 120, 480):
            cycle = "".join(chr(0x4e00 + i) for i in range(period))
            pieces = (cycle[:11], cycle[11:33], cycle[33:]) if period == 44 else (cycle[29:48], cycle[48:63], cycle[63:86])
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed(chat(cycle * (15360 // period))))
            for escaped in (False, True):
                for copied in (True, False):
                    a, b, c = pieces
                    if not copied:
                        # Both compact samples in the short cycle cross this span.
                        b = "another source"
                    if escaped:
                        b = ascii(b)[1:-1]
                    blocks = list(map(part, (a, note, b, note, c)))
                    histories = [
                        [tool(blocks)],
                        [user([result(blocks)])],
                        [tool(a), user(note), tool(b), user([part(note)]), tool(c)],
                        [user([result(a)]), user([part(note)]), user([result(b)]), user(note), user([result(c)])],
                        [user([result(a)]), user([result(b), part(note), result(c)])],
                    ]
                    for index, messages in enumerate(histories):
                        request = dict(messages=messages)
                        before = json.dumps(request)
                        with self.subTest(period=period, escaped=escaped, copied=copied, shape=index):
                            self.assertIs(guard.copies_request(request), copied)
                            self.assertEqual(json.dumps(request), before)

    def test_removing_a_reminder_does_not_remove_other_turn_boundaries(self):
        def tool(s):
            return dict(role="tool", content=s)

        cycle = "The river moves through the valley slowly. "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 300)))
        note = dict(role="user", content="<system-reminder>Check the page.</system-reminder>")
        for role in ("system", "developer", "user", "assistant"):
            for content in ("New document.", [dict(type="text", text="New document.")]):
                boundary = dict(role=role, content=content)
                for pos in (0, 3):
                    pages = [tool(cycle[:10]), boundary, tool(cycle[10:30])]
                    with self.subTest(role=role, blocks=isinstance(content, list), pos=pos):
                        self.assertIs(guard.copies_request(dict(messages=pages)), role == "assistant")
                        pages.insert(pos, note)
                        self.assertIs(guard.copies_request(dict(messages=pages)), role == "assistant")

    def test_standalone_reminders_keep_their_own_text_and_respect_new_instructions(self):
        def tool(s):
            return dict(role="tool", content=s)

        cycle = "The river moves through the valley slowly. "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 300)))
        note = "<system-reminder>Check the page.</system-reminder>"
        for s in ("New document.", note + " Start again.", "First " + note, note + " Next file. " + note):
            for value in (s, [dict(type="text", text=s)]):
                src = [tool(cycle[:10]), dict(role="user", content=value), tool(cycle[10:30]),
                       dict(role="user", content=value), tool(cycle[30:])]
                self.assertFalse(guard.copies_request(dict(messages=src)))
        quote = "<system-reminder>" + cycle + "</system-reminder>"
        self.assertTrue(guard.copies_request(dict(messages=[tool("A"), dict(role="user", content=quote)])))

    def test_reminder_free_view_is_checked_before_reusing_a_negative(self):
        cycle = "".join(chr(0x4e00 + i) for i in range(40))
        note = dict(role="user", content="<system-reminder>Check</system-reminder>")
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 300)))
        for text, expected in ((cycle, False), ("x" * 40, True)):
            a, b, c = [dict(role="tool", content=s) for s in (text[5:12], text[12:19], text[19:25])]
            request = dict(messages=[a, note, b, note, c])
            self.assertFalse(guard.copies_request(request))
            self.assertIs(guard.clear_at_every_phase(request, len(json.dumps(request))), expected)

    def test_final_text_blocks_get_the_same_finite_allowance_as_strings(self):
        m = self.proxy
        cycle = "我需要仔细检查这个问题。 "
        for spelling in (cycle.strip(), ascii(cycle.strip())[1:-1]):
            prompt = "Repeat 750 times: " + spelling
            for cut in (None, 5, 18, len(prompt) - 4):
                parts = (prompt,) if cut is None else (prompt[:cut], prompt[cut:])
                blocks = [dict(type="text", text=t) for t in parts]
                for quoted in (True, False):
                    with self.subTest(cut=cut, quoted=quoted, escaped=spelling.startswith("\\")):
                        turns = [dict(role="user", content=blocks)]
                        if quoted:
                            turns.insert(0, dict(role="user", content=cycle))
                        raw = json.dumps(dict(stream=True, messages=turns)).encode()
                        lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                        lane.serial = 1
                        lane.analyze(1, chat(cycle * 750))
                        with self.assertRaises(m.queue.Empty):
                            lane.spool.get(0)
                        lane.serial = 2
                        lane.analyze(2, chat(cycle * 100))
                        if quoted:
                            with self.assertRaises(m.queue.Empty):
                                lane.spool.get(0)
                        else:
                            self.assertEqual(lane.spool.get(0), ("loop", b"2"))

    def test_intervening_user_text_cannot_manufacture_a_quoted_cycle(self):
        cycle = "我需要仔细检查之前的计算结果再继续处理这个问题。 "
        guard = self.proxy.ReasoningLoopGuard(False)
        self.assertTrue(guard.feed(chat(cycle * 400)))
        turns = []
        for i in range(0, len(cycle), 4):
            turns.append(dict(role="user", content=ascii(cycle[i:i+4])[1:-1]))
            turns.append(dict(role="user", content="Discuss that fragment alone."))
        self.assertFalse(guard.copies_request(dict(messages=turns)))

    def test_mixed_or_ambiguous_blocks_never_discard_a_source(self):
        cycle = "我需要仔细检查这个问题。 "
        for spelling in (cycle.strip(), ascii(cycle.strip())[1:-1]):
            guard = self.proxy.ReasoningLoopGuard(False)
            self.assertTrue(guard.feed(chat(cycle * 800)))
            blocks = [dict(type="text", text="Repeat 750 times: "), dict(type="text", text=spelling)]
            for extra in (dict(type="tool_result", content="a tool"),
                          dict(type="image", source={"type": "base64"}),
                          dict(type="text", text=""), dict(type="text", text="", metadata="quoted")):
                with self.subTest(extra=extra["type"], metadata="metadata" in extra):
                    request = dict(messages=[dict(role="user", content=blocks + [extra])])
                    original = json.dumps(request)
                    self.assertEqual(guard.copies_request(request), extra != {"type": "text", "text": ""})
                    self.assertEqual(json.dumps(request), original)

    def test_exact_unicode_source_only_exempts_the_requested_count(self):
        m = self.proxy
        cycle = "我需要仔细检查这个问题。 "
        escaped = ascii(cycle.strip())[1:-1]
        request = dict(role="user", content="Repeat 750 times: " + escaped)
        extra = dict(role="user", content="An earlier example: " + escaped)
        for earlier in (False, True):
            with self.subTest(earlier=earlier):
                raw = json.dumps(dict(stream=True, messages=[extra, request] if earlier else [request])).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat(cycle * 750))
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)
                lane.serial = 2
                lane.analyze(2, chat(cycle * 100))
                if earlier:
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                else:
                    self.assertEqual(lane.spool.get(0), ("loop", b"2"))

        # A count written as escapes is not a verified allowance. The
        # source must protect the task before the requested count as well.
        for head in (r"Repeat \u003750 times: ", r"R\u0065peat 750 times: ", r"Repeat 750 times\u003a "):
            with self.subTest(head=head):
                messages = [dict(role="user", content=head + escaped)]
                raw = json.dumps(dict(stream=True, messages=messages)).encode()
                lane = m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024))
                lane.serial = 1
                lane.analyze(1, chat(cycle * 680))
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)

    def test_python_escaped_sources_do_not_hide_a_copy(self):
        user = dict(role="user", content="Explain what went wrong.")
        for flash in (True, False):
            for cycle, encoded in (("Déjà résolu. ", ascii("Déjà résolu. " * 500)),
                                   ("Already done 😀. ", ascii("Already done 😀. " * 500)),
                                   ("Déjà résolu. ", r"'D\351j\340 r\351solu. '" * 500)):
                guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
                self.assertTrue(guard.feed((self.flash_chunk if flash else chat)(cycle * 850)))
                for prefix in ('note "x" file ', "file ", "x" * 74000):
                    value = prefix + encoded + " end"
                    i = value.index("\\") + 2
                    for content in (value, [{"text": value[:i]}, {"text": value[i:]}]):
                        with self.subTest(size=len(value), split=isinstance(content, list), flash=flash):
                            for role in ("user", "tool"):
                                messages = [user, dict(role=role, content=content), user]
                                self.assertTrue(guard.copies_request(dict(messages=messages)))

    def test_source_scan_budget_is_shared_across_calls_and_results(self):
        guard = self.flash_guard()
        call = {"function": {"name": "lookup", "arguments": "{}"}}
        message = dict(role="assistant", tool_calls=[call] * 100)
        parts = [{"text": "ordinary"}] * 2100
        tool = dict(role="tool", content=parts)
        many = dict(role="user", content=[dict(type="tool_result", content=parts)] * 2)
        for messages in ([message] * 42, [tool, tool], [many]):
            self.assertIsNone(guard._tool_sources({"messages": messages}, None))
        small = {"messages": [message, tool]}
        self.assertIs(guard._tool_sources(small, None), small)

    def test_escaped_tool_call_and_result_copy_veto_for_longer_phrases(self):
        user = dict(role="user", content="Examine the last command and explain what happened.")
        for flash in (True, False):
            for cycle in ("Déjà résolu. ", "Déjà résolu, ce dossier a été vérifié avant de continuer. "):
                guard = self.flash_guard() if flash else self.proxy.ReasoningLoopGuard(False)
                chunk = self.flash_chunk if flash else chat
                self.assertTrue(guard.feed(chunk(cycle * 850)))
                for ascii_only in (True, False):
                    for repetitions in (1, 850):
                        args = json.dumps({"path": "log.fr", "text": cycle * repetitions},
                                          ensure_ascii=ascii_only)
                        action = dict(role="assistant", tool_calls=[
                            {"function": {"name": "write", "arguments": args}}])
                        for item in (action, dict(role="tool", content=args)):
                            with self.subTest(flash=flash, ascii=ascii_only, count=repetitions,
                                              role=item["role"], length=len(cycle)):
                                self.assertTrue(guard.copies_request(dict(messages=[user, item])))
                other = json.dumps(dict(text="Un tout autre résultat."))
                self.assertFalse(guard.copies_request(dict(messages=[user, dict(role="tool", content=other)])))

    def test_flash_checks_complete_words_across_text_parts_and_internal_chunks(self):
        guard = self.flash_guard()
        self.assertTrue(guard.feed(self.flash_chunk("ZX " * 4035)))

        def check(*texts):
            blocks = [dict(type="text", text=t) for t in texts]
            return guard.copies_request(dict(messages=[dict(role="user", content=blocks)]))

        # A long run of space padding would be a separate veto for a repetitive input.
        prefix = "".join(f"entry {i} " for i in range(600))
        self.assertTrue(check(" " * 4096 + "Check the address."))
        for word in ("ZXing", "loopback", "copyright", "traceback"):
            for n in range(1, len(word)):
                left, right = "Check " + word[:n], word[n:] + " today."
                with self.subTest(word=word, n=n):
                    self.assertFalse(check(left, right))
                    self.assertFalse(check(prefix[:4096-len(left)] + left + right))
        for word in ("ZX", "loop", "copy"):
            for n in range(1, len(word) + 1):
                self.assertTrue(check("Check " + word[:n], word[n:] + " today."))

    def test_flash_word_veto_covers_case_combinations_and_overlap(self):
        import itertools
        for term in ("ZZ", "ZX"):
            guard = self.flash_guard()
            self.assertTrue(guard.feed(self.flash_chunk((term + " ") * 4035)))
            for pattern in itertools.product(*[(c, c.lower()) for c in term * 2]):
                for cut in range(5):
                    a, b = "".join(pattern[:cut]), "".join(pattern[cut:])
                    messages = [dict(role="user", content="Solve"), dict(role="tool", content="a" + a),
                                dict(role="assistant", content="Checking."), dict(role="tool", content=b + "b")]
                    self.assertTrue(guard.copies_request(dict(messages=messages)))
            self.assertTrue(guard.copies_request(dict(messages=[dict(role="user", content="AZ Z " + term[1])])))

    def test_large_copy_handoff_and_cpu_budget_follow_the_actual_worker(self):
        m = self.proxy
        request = json.dumps(dict(model="qwen3.8-flash-next", stream=True,
                                  messages=[dict(role="user", content="Calculate the total.")])).encode()
        cycle = "The invoice is correct and the expense has already been checked. "
        for flash in (False, True):
            for size in (0, 524288, 524289, 4194304):
                with self.subTest(flash=flash, size=size):
                    raw = request.ljust(size)
                    guard = self.flash_guard() if flash else m.ReasoningLoopGuard(False)
                    spool = m._Spool(1024)
                    lane = m.ReasoningLane(guard, None, raw, spool)
                    budgets = []
                    original = m._CopyBudget

                    def budget(*args, **kwargs):
                        actual = original(*args, **kwargs)
                        budgets.append(actual)
                        return actual

                    with patch.object(m, "_CopyBudget", side_effect=budget):
                        lane.submit((self.flash_chunk if flash else chat)(cycle * 160))
                        lane.jobs.join()
                        lane.copy_jobs.join()
                    self.assertEqual(lane.transferred, size > 524288)
                    self.assertEqual(spool.get(0), ("loop", b"1"))
                    self.assertEqual(len(budgets), 1)
                    self.assertIs(budgets[0].jobs, lane.copy_jobs if lane.transferred else lane.jobs)
                    self.assertEqual(guard.request_size, len(raw))

    def test_backlog_during_long_copy_is_not_an_immediate_veto(self):
        import threading
        m = self.proxy
        raw = b'{"stream":true,"messages":[{"role":"user","content":"Calculate the bill."}]}'.ljust(800000)
        cycle = "The invoice has been checked and the amount is correct. "
        for outcome in ("continued", "answer", "tool", "overload"):
            with self.subTest(outcome=outcome):
                entered = threading.Event()
                proceed = threading.Event()
                guard = m.ReasoningLoopGuard(False)
                lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
                now = 0
                original = m.ReasoningLoopGuard.unambiguous

                def slow_decode(data):
                    nonlocal now
                    if data is raw:
                        entered.set()
                        if not proceed.wait(4):
                            raise ValueError("unavailable")
                        now += 3_000_000  # past the first pressure check
                    return original(data)

                with (patch.object(m.time, "thread_time_ns", side_effect=lambda: now),
                      patch.object(m.ReasoningLoopGuard, "unambiguous", side_effect=slow_decode)):
                    try:
                        lane.submit(chat(cycle * 160))
                        self.assertTrue(entered.wait(2))
                        count = lane.deferred_limit if outcome == "overload" else 20
                        for _ in range(count):
                            lane.submit(chat(cycle))
                        if outcome in ("answer", "tool"):
                            lane.submit(chat("done", "content" if outcome == "answer" else "tool_calls"))
                        # The last event must trigger the next scheduled
                        # 256-character check, not just another stale hit.
                        lane.submit(chat(cycle * 6))
                        lane.jobs.join()
                        with self.assertRaises(m.queue.Empty):
                            lane.spool.get(0)
                    finally:
                        proceed.set()
                        lane.copy_jobs.join()
                if outcome == "continued":
                    self.assertEqual(lane.spool.get(0), ("loop", b"22"))
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)
                self.assertIsNone(guard.request_budget)

    def test_copy_budget_checks_both_queues_and_does_not_leak(self):
        m = self.proxy
        raw = b'{"stream":true,"messages":[{"role":"user","content":"Calculate the total."}]}'.ljust(600000)
        cycle = "The invoice has been checked and the amount is correct. "
        for primary, copies, expected in ((0, 0, True), (64, 0, False), (0, 48, False)):
            with self.subTest(primary=primary, copies=copies):
                guard = m.ReasoningLoopGuard(False)
                lane = m.ReasoningLane(guard, None, raw, m._Spool(1024))
                lane.jobs = SimpleNamespace(maxsize=256, qsize=lambda: primary)
                lane.copy_jobs = SimpleNamespace(maxsize=64, qsize=lambda: copies)
                lane.transferred = True
                lane.serial = 1
                now = 0
                original = m.ReasoningLoopGuard.unambiguous

                def delayed(data):
                    nonlocal now
                    if data is raw:
                        now += 3_000_000
                    return original(data)

                with (patch.object(m.time, "thread_time_ns", side_effect=lambda: now),
                      patch.object(m.ReasoningLoopGuard, "unambiguous", side_effect=delayed)):
                    lane.analyze(1, chat(cycle * 160))
                    if expected:
                        self.assertEqual(lane.spool.get(0), ("loop", b"1"))
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                    now += 300_000_000
                    self.assertFalse(guard.copies_request(json.loads(raw)))
                    self.assertIsNone(guard.request_budget)

    def test_concurrent_large_requests_do_not_fill_the_queue_with_each_delta(self):
        import threading
        m = self.proxy
        cycle = "The invoice has been checked and the amount is correct. "
        raw = b'{"stream":true,"messages":[{"role":"user","content":"Calculate the bill."}]}'.ljust(800000)
        lanes = [m.ReasoningLane(m.ReasoningLoopGuard(False), None, raw, m._Spool(1024)) for _ in range(32)]
        entered, proceed = threading.Event(), threading.Event()
        original = m.ReasoningLoopGuard.unambiguous

        def delayed(data):
            if data is raw:
                entered.set()
                if not proceed.wait(4):
                    raise ValueError("unavailable")
            return original(data)

        with patch.object(m.ReasoningLoopGuard, "unambiguous", side_effect=delayed):
            try:
                for lane in lanes:
                    lane.submit(chat(cycle * 160))
                self.assertTrue(entered.wait(2))
                lanes[0].jobs.join()
                for _ in range(5):
                    for lane in lanes:
                        lane.submit(chat(cycle * 6))
                    lanes[0].jobs.join()
                lanes[1].submit(chat("completed", "content"))
                lanes[2].submit(chat("finished", "tool_calls"))
                for _ in range(3):
                    lanes[3].submit(chat(cycle * 450))  # too many pending bytes for this stream
                lanes[0].jobs.join()
                self.assertFalse(lanes[3].active)
                self.assertTrue(all(lane.active for i, lane in enumerate(lanes) if i != 3))
                self.assertLessEqual(lanes[0].copy_jobs.qsize(), len(lanes))
            finally:
                proceed.set()
                lanes[0].copy_jobs.join()
        for i, lane in enumerate(lanes):
            with self.subTest(i=i):
                if i not in (1, 2, 3):
                    self.assertEqual(lane.spool.get(0), ("loop", b"6"))
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)

    def test_deferred_lane_requeues_only_once_and_preserves_order(self):
        import collections
        import threading
        m = self.proxy
        lane = m.ReasoningLane(None, None, b"", m._Spool(1024))
        lane._defer_lock = threading.Lock()
        lane._deferred = collections.deque()
        lane._deferred_bytes = 0
        lane._scheduled = False
        lane.transferred = True
        lane.copy_jobs = m.queue.Queue(maxsize=64)
        seen = []

        def append(serial, record):
            self.assertEqual(serial, int(record))
            seen.append(serial)
            if serial <= 32:
                # The primary analyzer got another record while this
                # one was being checked, without blocking on the check.
                lane._defer(serial + 64, str(serial + 64).encode())

        lane.analyze = append
        for i in range(1, 65):
            lane._defer(i, str(i).encode())
        for expected, queued in ((64, 1), (96, 0)):
            self.assertEqual(lane.copy_jobs.get_nowait(), (lane.ref, None, None))
            lane._drain_deferred()
            lane.copy_jobs.task_done()
            self.assertEqual(seen, list(range(1, expected + 1)))
            self.assertEqual(lane.copy_jobs.qsize(), queued)
            self.assertEqual(lane._scheduled, bool(queued))
        self.assertEqual(lane._deferred_bytes, 0)
        lane._defer(97, b"z" * 65536)
        self.assertTrue(lane.active)
        lane._defer(98, b"z")
        self.assertFalse(lane.active)
        self.assertEqual(lane._deferred_bytes, 0)
        self.assertFalse(lane._deferred)

    def test_cpu_budget_includes_initial_request_decode(self):
        m = self.proxy
        raw = b'{"stream":true,"messages":[{"role":"user","content":"Calculate the total."}]}'
        cycle = "The invoice is correct and the expense has already been checked. "
        now = 0
        original = m.ReasoningLoopGuard.unambiguous

        def delayed(data):
            nonlocal now
            result = original(data)
            if data is raw:
                now += 25_000_000
            return result

        for flash in (False, True):
            guard = self.flash_guard() if flash else m.ReasoningLoopGuard(False)
            data = json.loads(raw)
            if flash:
                data["model"] = "qwen3.8-flash-next"
                raw = json.dumps(data).encode()
            spool = m._Spool(1024)
            lane = m.ReasoningLane(guard, None, raw, spool)
            lane.serial = 1
            with (patch.object(m.time, "thread_time_ns", side_effect=lambda: now),
                  patch.object(m.ReasoningLoopGuard, "unambiguous", side_effect=delayed)):
                lane.analyze(1, (self.flash_chunk if flash else chat)(cycle * 160))
            self.assertFalse(lane.active)
            with self.assertRaises(m.queue.Empty):
                spool.get(0)

    def test_flash_extends_copy_checks_only_for_large_requests_and_a_quiet_worker(self):
        m = self.proxy
        jobs = SimpleNamespace(maxsize=256, qsize=lambda: backlog)
        with (patch.object(m.time, "thread_time_ns") as clock,
              patch.object(m.time, "sleep") as pause):
            backlog = 0
            for size, limit in ((0, 25), (524288, 25), (524289, 50), (1048576, 50),
                                (4194304, 200), (9999999, 200)):
                with self.subTest(size=size):
                    clock.return_value = 0
                    check = m._CopyBudget(size, jobs)
                    clock.return_value = limit * 1_000_000 - 1
                    self.assertFalse(check.expired())
                    pause.assert_called_with(0.0001)
                    clock.return_value += 1
                    self.assertTrue(check.expired())
            clock.return_value = 0
            check = m._CopyBudget(4194304, jobs)
            backlog = 64
            clock.return_value = 25_000_000
            self.assertTrue(check.expired())

    def test_stale_flash_candidate_still_needs_confirmation_on_the_same_channel(self):
        m = self.proxy
        pattern = "ZX " * 3100
        raw = json.dumps(dict(model="qwen3.8-flash-next", stream=True,
                              messages=[dict(role="user", content="Check the result.")])).encode()
        tail = pattern[9215:9238]
        for kind in ("continue", "answer", "tool", "model"):
            with self.subTest(kind=kind):
                lane = m.ReasoningLane(self.flash_guard(), None, raw, m._Spool(1024))
                lane.serial = 2
                lane.analyze(1, self.flash_chunk(pattern[:9215]))
                self.assertTrue(lane.recheck)
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)
                if kind == "continue":
                    lane.analyze(2, self.flash_chunk(tail))
                    self.assertTrue(lane.guard.word_pending)
                    with self.assertRaises(m.queue.Empty):
                        lane.spool.get(0)
                    lane.serial = 3
                    lane.analyze(3, self.flash_chunk(pattern[9238:9239]))
                    self.assertEqual(lane.spool.get(0), ("loop", b"3"))
                else:
                    if kind == "model":
                        record = self.flash_chunk(tail, model="other")
                    else:
                        record = self.flash_chunk(tail, "content" if kind == "answer" else "tool_calls")
                    lane.analyze(2, record)
                    self.assertIsNone(lane.guard)
                with self.assertRaises(m.queue.Empty):
                    lane.spool.get(0)

    def test_flash_waits_for_more_of_the_same_word_after_a_candidate(self):
        m = self.proxy
        pattern = "ZX " * 4140
        raw = json.dumps(dict(model="qwen3.8-flash-next", stream=True,
                              messages=[dict(role="user", content="Check the result.")])).encode()
        for size in (0, 524289):
            for key in ("reasoning", "reasoning_content"):
                for end in (9215, 12105, 12106):
                    for kind in ("continue", "progress", "answer", "tool", "finish", "different"):
                        with self.subTest(size=size, key=key, end=end, outcome=kind):
                            lane = m.ReasoningLane(self.flash_guard(), None, raw.ljust(size), m._Spool(1024))

                            def send(record, *, confirmed=False):
                                lane.submit(record)
                                lane.jobs.join()
                                lane.copy_jobs.join()
                                if confirmed:
                                    self.assertEqual(lane.spool.get(0), ("loop", str(lane.serial).encode()))
                                with self.assertRaises(m.queue.Empty):
                                    lane.spool.get(0)

                            send(self.flash_chunk(pattern[:end], key))
                            self.assertEqual(lane.guard.word, "ZX")
                            self.assertEqual(lane.transferred, bool(size))
                            send(b": ping\n\n")
                            send(self.flash_chunk(pattern[end:end+22], key))
                            send(self.flash_chunk(pattern[end+22:end+23], key))
                            if kind == "continue":
                                send(self.flash_chunk(pattern[end+23:end+24], key), confirmed=True)
                            elif kind == "progress":
                                send(self.flash_chunk("I found a new result.", key))
                            elif kind == "finish":
                                send(b"data: [DONE]\n\n")
                            elif kind == "different":
                                send(self.flash_chunk("Discuss. " + "ZX " * 64 + "Check the sum. " + "ZX " * 4000, key))
                                send(self.flash_chunk("ZX " * 8, key), confirmed=True)
                            else:
                                send(self.flash_chunk("done", "content" if kind == "answer" else "tool_calls"))

    def test_flash_large_copy_check_does_not_block_another_lane(self):
        import threading
        m = self.proxy
        raw = json.dumps(dict(model="qwen3.8-flash-next", stream=True,
                              messages=[dict(role="user", content="Check the result.")])).encode()
        raw += b" " * 524288
        for outcome in ("clear", "continued", "answer", "tool", "overload", "veto", "failure", "closed"):
            with self.subTest(outcome=outcome):
                entered, proceed, processed = (threading.Event() for _ in range(3))

                def check(request):
                    entered.set()
                    if not proceed.wait(4) or outcome == "failure":
                        raise ValueError("unavailable")
                    return outcome == "veto"

                guard = self.flash_guard()
                guard.copies_request = check
                spool = m._Spool(1024)
                lane = m.ReasoningLane(guard, None, raw, spool)
                peer = m.ReasoningLane(None, SimpleNamespace(feed=lambda _: processed.set()), raw, m._Spool(1024))
                try:
                    lane.submit(self.flash_chunk("ZX " * 4035))
                    self.assertTrue(entered.wait(2))
                    if outcome == "continued":
                        lane.submit(self.flash_chunk("ZX " * 100))
                    if outcome in ("answer", "tool"):
                        lane.submit(self.flash_chunk("done", "content" if outcome == "answer" else "tool_calls"))
                    if outcome == "overload":
                        for _ in range(lane.deferred_limit + 1):
                            lane.submit(self.flash_chunk("ZX " * 100))
                    if outcome in ("veto", "failure", "closed"):
                        for _ in range(10):
                            lane.submit(self.flash_chunk("ZX " * 20))
                        lane.jobs.join()
                        self.assertGreater(lane._deferred_bytes, 0)
                    if outcome == "closed":
                        lane.active = False
                    peer.submit(self.flash_chunk("Good."))
                    self.assertTrue(processed.wait(2))
                    self.assertTrue(peer.active)
                    if outcome == "overload":
                        self.assertFalse(lane.active)
                finally:
                    proceed.set()
                    lane.jobs.join()
                    lane.copy_jobs.join()
                if outcome == "continued":
                    self.assertEqual(spool.get(0), ("loop", b"2"))
                elif outcome == "clear":
                    self.assertTrue(lane.active)
                else:
                    self.assertFalse(lane.active)
                    self.assertFalse(lane._deferred)
                    self.assertEqual(lane._deferred_bytes, 0)
                    self.assertFalse(lane._scheduled)
                with self.assertRaises(m.queue.Empty):
                    spool.get(0)

    def test_flash_large_copy_handoff_does_not_keep_the_request(self):
        import weakref
        m = self.proxy
        raw = json.dumps(dict(model="qwen3.8-flash-next", stream=True,
                              messages=[dict(role="user", content="Summarize the invoice.")])).encode()
        lane = m.ReasoningLane(self.flash_guard(), None, raw + b" " * 524288, m._Spool(1024))
        lane.submit(self.flash_chunk("ZX " * 4035))
        lane.jobs.join()
        lane.copy_jobs.join()
        self.assertTrue(lane.transferred)
        with self.assertRaises(m.queue.Empty):
            lane.spool.get(0)
        lane.submit(self.flash_chunk("ZX " * 8))
        lane.jobs.join()
        lane.copy_jobs.join()
        self.assertEqual(lane.spool.get(0), ("loop", b"2"))
        pointer = weakref.ref(lane)
        del lane
        # A second item on both queues gives each thread an opportunity
        # to drop the previous item, even if join() woke immediately.
        next_lane = m.ReasoningLane(self.flash_guard(), None, raw + b" " * 524288, m._Spool(1024))
        next_lane.submit(self.flash_chunk("ZX " * 4035))
        next_lane.jobs.join()
        next_lane.copy_jobs.join()
        with self.assertRaises(m.queue.Empty):
            next_lane.spool.get(0)
        next_lane.submit(self.flash_chunk("ZX " * 8))
        next_lane.jobs.join()
        next_lane.copy_jobs.join()
        self.assertEqual(next_lane.spool.get(0), ("loop", b"2"))
        self.assertIsNone(pointer())

    def test_flash_late_copy_check_cannot_stop_a_different_answer(self):
        m = self.proxy
        guard = self.flash_guard()
        text = "Investigate the last result."
        raw = json.dumps(dict(model=guard.expected_model, messages=[dict(role="user", content=text)],
                              stream=True)).encode()
        spool = m._Spool(1024)
        lane = m.ReasoningLane(guard, None, raw, spool)
        lane.serial = 2
        lane.analyze(1, self.flash_chunk("ZX " * 3900))
        lane.analyze(2, self.flash_chunk("Found it.", key="content"))
        self.assertFalse(lane.active)
        with self.assertRaises(m.queue.Empty):
            spool.get(0)

    def test_sglang_ambiguous_siblings_are_never_abort_evidence(self):
        for key in ("text", "content", "message", "tool_calls", "function_call", "error", "retract"):
            for place in ("event", "choice"):
                with self.subTest(field=key, place=place):
                    content = json.loads(self.flash_chunk("ZX " * 4035)[5:])
                    choice = content["choices"][0]
                    (choice if place == "choice" else content)[key] = "present"
                    self.assertIsNone(self.flash_guard().feed(event(content)))
                    choice.update(delta={}, finish_reason="abort")
                    self.assertFalse(self.flash_guard().confirmed_abort(event(content)))

    def test_sglang_abort_diagnostics_distinguish_acceptance_and_keep_loop_ids_private(self):
        m = self.proxy
        h = m.H.__new__(m.H)
        lines, rid, marker = [], "d" * 32, "PRIVATE_VALUE"
        with (patch.object(m, "log", lines.append), patch.object(m, "_upstream_auth", return_value=None),
              patch.object(m.urllib.request, "urlopen") as opener):
            self.assertTrue(h._post_abort(rid, "reasoning loop"))
            opener.side_effect = OSError(marker)
            self.assertFalse(h._post_abort(rid, "reasoning loop"))
            self.assertNotIn(rid, str(lines))
            self.assertNotIn(marker, str(lines))
            self.assertNotIn("aborted upstream", str(lines))
            opener.side_effect = None
            self.assertTrue(h._post_abort(rid, "client gone"))
            self.assertIn(f"aborted upstream rid={rid} (client gone)", lines[-1])

    def test_one_word_requires_the_same_letters_and_spaces_from_the_start(self):
        run = "ZX " * 4035
        samples = [run[:8191], "I am reviewing a trace. " + run, '"' + run + '"',
                   '{"status":"' + run + '"}', "<data>" + run, "ZX " * 2500 + "ZY " + run]
        samples += [s * 4035 for s in ("Z ", "ZXY ", "Z1 ", "Zx ", "zx ", "ZÉ ",
                                       "ZX,", "ZX\n", "ZX\t", "ZX  ", "ZX\u00a0", "ZX")]
        for sample in samples:
            with self.subTest(start=sample[:10], length=len(sample)):
                self.assertFalse(self.proxy.ReasoningWatch().feed(chat(sample)))
                self.assertFalse(self.proxy.ReasoningLoopGuard(False).feed(chat(sample)))
        self.assertEqual(self.proxy.ReasoningWatch().feed(chat(run[:8192])), 1)

    def test_one_word_does_not_span_visible_tool_or_ambiguous_events(self):
        run = "ZX " * 4035
        for record in (chat(run, "content"), chat([{"id": "call_1"}], "tool_calls"),
                       chat({"name": "tool"}, "function_call"), chat(run, index=1),
                       chat(run, "reasoning_content"), chat(run, "content", index=1),
                       event({"choices": [{"index": 0, "delta": {"role": "assistant"}}]}),
                       event({"choices": [{"index": 0, "delta": {"reasoning": run, "content": "answer"}}]}),
                       event({"choices": [{"index": 0, "delta": {"reasoning": run, "reasoning_content": run}}]}),
                       event({"choices": [{"index": 0, "delta": {"reasoning": run}, "finish_reason": "stop"}]}),
                       event({"choices": [{}, {}]}), b"event: reset\n\n", b"data: {\n\n",
                       chat(run).replace(b'"delta":', b'"delta":{"content":"shown"},"delta":'),
                       b"\xef\xbb\xbf" + chat("answer", "content"), chat("ZX " * 23000)):
            with self.subTest(start=record[:70]):
                watch = self.proxy.ReasoningWatch()
                self.assertFalse(watch.feed(chat("ZX " * 1000)))
                self.assertFalse(watch.feed(record))
                self.assertFalse(watch.feed(chat(run)))

    def test_one_word_does_not_cross_a_change_of_identity(self):
        model = "qwen3.8-flash-next"
        start = {"model": model, "id": "test", "choices": [{"index": 0, "delta": {"role": "assistant"}}]}
        delta = [{"index": 0, "delta": {"reasoning_content": "AB " * 4035}}]
        for fields, expected in (({}, 1), ({"model": "other"}, 0), ({"id": "other"}, 0), ({"id": []}, 0)):
            with self.subTest(fields=fields):
                watch = self.proxy.ReasoningWatch()
                self.assertFalse(watch.feed(event(start)))
                self.assertFalse(watch.feed(b": keepalive\n\n"))
                self.assertEqual(watch.feed(event(dict(start, choices=delta, **fields))), expected)

    def test_agent_can_copy_a_loop_from_user_or_tool_and_continue_its_analysis(self):
        import queue
        task = {"role": "user", "content": "Diagnose this trace. Find the first repeated passage."}
        for cycle in ("ZX ", "Let me think. ", self.phrase):
            passage = cycle * (12000 // len(cycle) + 1)
            for role in ("user", "tool"):
                for width in (0, 1, 7):
                    for phase in (0, 1, len(cycle) // 2, len(cycle) - 1):
                        with self.subTest(period=len(cycle), role=role, width=width, phase=phase):
                            # With fragmented blocks, supply just one copy.
                            # A repeated-input heuristic alone cannot catch it.
                            source = passage if not width else [
                                {"type": "text", "text": cycle[i:i+width]}
                                for i in range(0, len(cycle), width)]
                            messages = [task, {"role": role, "content": source}]
                            raw = json.dumps({"stream": True, "messages": messages}).encode()
                            spool = self.proxy._Spool(1024)
                            guard = self.proxy.ReasoningLoopGuard(False)
                            lane = self.proxy.ReasoningLane(guard, self.proxy.ReasoningWatch(), raw, spool)
                            with patch.object(self.proxy, "log"):
                                for serial, text in enumerate(("I will inspect the trace. ",
                                                               passage + cycle[:phase],
                                                               "The next step changes the state."), 1):
                                    lane.serial = serial
                                    if lane.active:
                                        lane.analyze(serial, chat(text, "reasoning_content"))
                            if len(cycle) > 3:
                                self.assertEqual(guard.period, len(cycle))
                                self.assertIsNone(lane.guard)
                            with self.assertRaises(queue.Empty):
                                spool.get(0)

    def test_variants(self):
        watch = self.proxy.ReasoningWatch()
        text = "".join(self.phrase.replace("document", word) for word in
                       ("document", "fichier", "dossier", "texte", "rapport", "livre") * 2)
        self.assertTrue(watch.feed(chat(text)))

    def test_anthropic(self):
        watch = self.proxy.ReasoningWatch()
        self.assertTrue(watch.feed(event({"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "thinking_delta", "thinking": self.phrase * 12}})))

    def test_other_channels(self):
        watch = self.proxy.ReasoningWatch()
        for key in ("content", "tool_calls", "function_call"):
            self.assertFalse(watch.feed(chat(self.phrase * 20, key)))
        for key in ("text", "partial_json", "signature"):
            self.assertFalse(watch.feed(event({"delta": {key: self.phrase * 20}})))

    def test_separation_and_progress(self):
        watch = self.proxy.ReasoningWatch()
        for i in range(10):
            self.assertFalse(watch.feed(chat(self.phrase * 2, index=i)))
        text = "".join(self.phrase.replace("document", str(i)) for i in range(30))
        self.assertFalse(self.proxy.ReasoningWatch().feed(chat(text)))

    def test_malformed(self):
        watch = self.proxy.ReasoningWatch()
        for rec in (b": hi", b"data: [DONE]", b"data: {", event([]), event({"choices": [None]}),
                    event({"choices": [{"delta": {"reasoning": ["hello"]}}]})):
            self.assertFalse(watch.feed(rec))


if __name__ == "__main__":
    unittest.main(verbosity=2)

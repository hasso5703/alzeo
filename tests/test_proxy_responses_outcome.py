"""Responses SSE outcomes on the local and paired proxy. No socket or service."""
import importlib.util
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch


class Stream:
    status = 200
    headers = {"Content-Type": "text/event-stream; charset=utf-8"}

    def __init__(self, data, stride, cut):
        self.parts = iter(data[i:i + stride] for i in range(0, len(data), stride))
        self.cut = cut

    def read1(self, size):
        chunk = next(self.parts, b"")
        if not chunk and self.cut:
            raise OSError("TEST_PRIVATE_IO")
        return chunk

    def close(self):
        pass


class Outcomes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "servers/keepalive-proxy.py"
        spec = importlib.util.spec_from_file_location("responses_terminal", source)
        cls.m = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"UPSTREAM": "http://127.0.0.1:9"}, clear=True), patch.object(sys, "argv", [source.name]):
            spec.loader.exec_module(cls.m)

    def relay(self, body, outcome, peer=False, stride=1, cut=False, path="/v1/responses?stream=yes", transitions=None,
              retry=None):
        m = self.m
        chunks, logs, counts, finishing, bindings = [], [], [], [], []
        h = object.__new__(m.H)
        h.path, h.command, h.headers = path, "POST", {}
        h._vibe_retry = retry
        h._peer = "test"
        h._first, h._bytes, h._t0 = None, 0, time.monotonic()
        h._begin = lambda *_: None
        h._chunk = chunks.append
        h._finish = lambda: None
        h._client_left = lambda: False
        h._engine_end = lambda *_: None
        h._bind_killer = bindings.append
        h._ds4_admission = lambda *_: None
        h._generates_no_more = lambda finishing=False: record(finishing)

        def record(value):
            m.H._generates_no_more(h, value)
            finishing.append(h in m._FINISHING)

        resp = Stream(body, stride, cut)
        with patch.object(m, "log", logs.append), patch.object(m, "pair_spread_count", lambda *c: counts.append(c)):
            if peer:
                opener = type("Fake", (), {"open": lambda *_: resp})()
                upstream = {"proxy": "https://example.invalid", "opener": opener, "name": "other"}
                h._pair_count = ("other", "sent")
                h._forward_peer_inner(b"{}", upstream, "nano", {}, (), False)
            else:
                h._pair_here_count = ("other", "failover")
                m._GENERATIONS.add(h)
                h._relay_inner(resp)
        self.assertEqual(b"".join(chunks), body)
        self.assertEqual([x.split(" in ", 1)[0] for x in logs if " POST " in x],
                         ["test POST " + path.partition("?")[0] + " " + outcome])
        self.assertNotIn("TEST_PRIVATE", str(logs))
        self.assertNotIn(h, m._GENERATIONS | m._FINISHING)
        self.assertEqual(bindings, ["other"] if cut and peer else [])
        if peer:
            self.assertEqual(counts, [("other", "sent")])  # assignment, including upstream errors
        else:
            self.assertEqual(counts, [("other", "failover")] if outcome == "ok" else [])
            if transitions is not None:
                self.assertEqual(finishing, transitions)
            elif not cut:
                self.assertEqual(set(finishing), {outcome == "ok"})
        return chunks

    def test_pair_displays_a_guard_refusal_and_remembers_one_local_vibe_retry(self):
        m = self.m
        err = m.sse_error_openai(m.LOOP_MESSAGE, "invalid_request_error", "reasoning_loop")
        for data, stride in ((err, 1), (err.replace(b"\n", b"\r\n"), 17), (err + err, 65536)):
            with self.subTest(stride=stride), patch.object(m, "VIBE_LOOPS", m.VibeLoopRetries()) as table:
                token = b"q" * 32, b'{"stream":true}'
                self.relay(data + b"data: [DONE]\n\n", "REFUSED reasoning loop pair", peer=True,
                           stride=stride, path="/v1/chat/completions", retry=token)
                self.assertFalse(table.check((token[0], b"other")))
                self.assertTrue(table.check(token))
                self.assertFalse(table.check(token))

    def test_pair_never_interprets_a_quote_or_an_unfinished_guard_record_as_a_refusal(self):
        m = self.m
        chat = "/v1/chat/completions"
        err = m.sse_error_openai(m.LOOP_MESSAGE, "invalid_request_error", "reasoning_loop")
        msg = m.sse_error(m.LOOP_MESSAGE, "invalid_request_error")
        for data, path in ((b'event: delta\n' + err, chat), (err[:-1], chat), (msg, chat),
                           (err.replace(b"422", b"500"), chat), (err, "/v1/messages"),
                           (b'data: {"choices":[' + err[6:-2] + b']}\n\n', chat),
                           (err, "/v1/completions")):
            with self.subTest(path=path, prefix=data[:20]), patch.object(m, "VIBE_LOOPS", m.VibeLoopRetries()) as table:
                self.relay(data, "ok pair", peer=True, path=path, retry=(b"q" * 32, b"body"))
                self.assertFalse(table.pending)
        self.relay(msg, "REFUSED reasoning loop pair", peer=True, path="/v1/messages?beta=true")

    def test_data_only(self):
        for peer in (False, True):
            suffix = " pair" if peer else ""
            self.relay(b'data: {"type":"response.failed"}\n\n', "RESPONSE FAILED" + suffix, peer,
                       path="/responses/?query=ignored")
            for body, result in (
                (b'data: {"response":{"incomplete_details":{"reason":"max_output_tokens"}},\n'
                 b'data: "type":"response.incomplete"}\n\n', "RESPONSE INCOMPLETE"),
                (b'data: {"type":"response.failed","response":{"error":"TEST_PRIVATE"}}\r\n\r\n',
                 "RESPONSE FAILED"),
                (b'data: {"type":"response.completed"}\n\n', "ok"),
                (b'data: {"other":{"type":"response.failed"},"delta":"response.incomplete"}\n\n', "ok"),
                (b'data: {"type":"response.failed"\n\n', "ok"),
                (b'data: {"type":"response.failed"}\n', "ok"),
                (b'data: {"type":"response.\\u0066ailed"}\n\n', "RESPONSE FAILED"),
            ):
                with self.subTest(peer=peer, body=body[:36]):
                    self.relay(body, result + suffix, peer, stride=3)

    def test_large_data_and_typed_event_precedence(self):
        for peer in (False, True):
            suffix = " pair" if peer else ""
            data = b'data: {"type":"response.failed"}' + b" " * 65536 + b'invalid\n\n'
            self.relay(data, "ok" + suffix, peer, stride=4096)
            larger = b'data: {"type":"response.failed","text":"' + b"x" * 66500 + b'"}\n\n'
            self.relay(larger, "ok" + suffix, peer, stride=4096)
            self.relay(b"event: response.failed\n" + larger, "RESPONSE FAILED" + suffix, peer, stride=4096)
            # A peer keeps up to 256 KiB for structured engine errors, but
            # its status classifier must use the same bounds as the local one.
            raw = b'data: {"type":"response.failed"}'
            for size, name in ((65536, "RESPONSE FAILED"), (65537, "ok"), (65541, "ok")):
                body = raw.ljust(size, b" ") + b"\n\n"
                with self.subTest(peer=peer, size=size):
                    self.relay(body, name + suffix, peer, stride=89)
            self.relay(b"event: response.incomplete\n" + data, "RESPONSE INCOMPLETE" + suffix, peer, stride=4096)
            self.relay(b'event: response.completed\ndata: {"type":"response.failed"}\n\n',
                       "ok" + suffix, peer)

    def test_fragmented_fields(self):
        error = b'event: error\ndata: {"message":"TEST_PRIVATE"}\n\n'
        for peer in (False, True):
            for body, label in (
                (b'\xef\xbb\xbfevent: response.failed\r\ndata: {}\r\n\r\n', "RESPONSE FAILED"),
                (b'event: response.incomplete\rdata: {}\r\r', "RESPONSE INCOMPLETE"),
                (b'event: response.failed\nevent\ndata: {}\n\n', "ok"),
                (b'event: response.failed\ndata\n\n', "RESPONSE FAILED"),
                (b'data: {"type":"response.completed","type":"response.failed"}\n\n', "ok"),
                (b'data: {"type":"response.failed","value":NaN}\n\n', "ok"),
                (b'data: {"type":"response.failed","value":1e400}\n\n', "ok"),
                (b'data: {"type":"error","message":"TEST_PRIVATE"}\n\n', "RESPONSE FAILED"),
                (error, "RESPONSE FAILED"),
                (error + b'event: response.completed\ndata: {}\n\n', "ok"),
                (error + b'event: response.incomplete\ndata: {}\n\n', "RESPONSE INCOMPLETE"),
            ):
                with self.subTest(peer=peer, body=body[:58]):
                    self.relay(body, label + (" pair" if peer else ""), peer, stride=1)

    def test_openai_error_from_a_held_stream(self):
        # A proxy can open SSE before it gets the upstream status.
        # Its peer sees that status as a single OpenAI error object.
        handler = object.__new__(self.m.H)
        handler._held_sse = True
        handler.path = "/v1/responses"
        writes = []
        handler._chunk = writes.append
        handler._finish = lambda: None
        handler._answer(503, {}, b'{"error":{"code":"engine_warming","type":"engine_warming","message":"TEST_PRIVATE"}}')
        self.assertEqual(len(writes), 1)
        self.assertIn(b"TEST_PRIVATE", writes[0])
        for peer in (False, True):
            for body, label in (
                (writes[0], "RESPONSE FAILED"),
                (writes[0] + b"event: response.completed\ndata: {}\n\n", "ok"),
                (writes[0] + b"event: response.incomplete\ndata: {}\n\n", "RESPONSE INCOMPLETE"),
                (b'data: {"response":{"error":{"message":"TEST_PRIVATE"}}}\n\n', "ok"),
                (b'data: {"error":null}\n\n', "ok"),
                (b'data: {"error":{}}\n\n', "ok"),
                (b'data: {"error":{"message":"TEST_PRIVATE"},"type":"response.output_text.delta"}\n\n', "ok"),
                (b'data: {"error":{},"error":{"message":"TEST_PRIVATE"}}\n\n', "ok"),
            ):
                with self.subTest(peer=peer, body=body[:58]):
                    self.relay(body, label + (" pair" if peer else ""), peer=peer, stride=3)

    def test_error_alone_does_not_remove_a_stop_target(self):
        obs = self.m._ResponsesEnd()
        self.assertFalse(obs.feed(b'event: error\ndata: {}\n\n'))
        self.assertTrue(obs.feed(b'event: response.failed\ndata: {}\n\n'))
        self.assertEqual(obs.outcome, "failed")

    def test_mixed_delimiters_are_relayed_before_eof(self):
        first = b'data: {"type":"response.created"}\r\n\r\n'
        second = b'event: response.failed\ndata: {}\n\r\n'
        for stride in (1, 3, 4096):
            chunks = self.relay(first + second, "RESPONSE FAILED", stride=stride)
            self.assertEqual(chunks, [first, second])

    def test_oversized_lines_and_empty_fields_are_bounded(self):
        obs = self.m._ResponsesEnd()
        obs.feed(b"data:" + b"A" * (4 * obs.LIMIT))
        self.assertLessEqual(len(obs.line), obs.LIMIT + 1)
        obs.feed(b"\n\n" + b"data\n" * (obs.LIMIT + 10))
        self.assertTrue(obs.overflow)
        self.assertLessEqual(len(obs.data), obs.LIMIT)
        self.assertTrue(obs.feed(b"\ndata:" + b'{"type":"response.failed"}\n\n'))
        self.assertEqual(obs.outcome, "failed")

    def test_terminal_status(self):
        for kind, label in (("completed", "ok"), ("failed", "RESPONSE FAILED"), ("incomplete", "RESPONSE INCOMPLETE")):
            for peer in (False, True):
                for ending, step in ((b"\n", 1), (b"\r\n", 7), (b"\n", 8192)):
                    with self.subTest(kind=kind, peer=peer, ending=ending, stride=step):
                        data = ('event: response.created\ndata: {}\n\n'
                                f'event: response.{kind}\ndata: {{"type":"response.{kind}","detail":"TEST_PRIVATE"}}\n\n'
                                'data: [DONE]\n\n').encode().replace(b"\n", ending)
                        self.relay(data, label + (" pair" if peer else ""), peer, step)

    def test_do_not_read_status_from_text_or_a_similar_event(self):
        data = (b': event: response.failed\n\nevent: response.output_text.delta\n'
                b'data: {"delta":"event: response.failed"}\n\nevent: response.failed_extended\ndata: {}\n\n'
                b'event: response.completed\ndata: {}\n\n')
        for peer in (False, True):
            self.relay(data, "ok pair" if peer else "ok", peer)
            self.relay(b"event: response.failed\ndata: {}\n\n", "ok pair" if peer else "ok",
                       peer, path="/v1/chat/completions")

    def test_failure_is_sticky_and_cut_has_priority(self):
        data = (b'id: 22\nevent:response.failed\ndata: {}\n\n'
                b'event: response.incomplete\ndata: {}\n\nevent: response.completed\ndata: {}\n\n')
        for peer in (False, True):
            self.relay(data, "RESPONSE FAILED pair" if peer else "RESPONSE FAILED", peer)
            self.relay(data, "UPSTREAM CUT pair" if peer else "UPSTREAM CUT", peer, cut=True)

    def test_a_late_failure_revokes_finishing(self):
        body = b'event: response.completed\ndata: {}\n\nevent: response.failed\ndata: {}\n\n'
        self.relay(body, "RESPONSE FAILED", transitions=[True, False, False])


if __name__ == "__main__":
    unittest.main()

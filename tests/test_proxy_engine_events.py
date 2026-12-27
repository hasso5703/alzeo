"""Engine-death decisions on synthetic streams only. No listener or real upstream."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch


class Stream:
    status = 200
    headers = {"Content-Type": "text/event-stream"}

    def __init__(self, *parts):
        self.parts = iter(parts)

    def read1(self, size):
        part = next(self.parts, b"")
        if isinstance(part, BaseException):
            raise part
        return part

    def close(self):
        pass


def data(obj):
    return b"data: " + json.dumps(obj).encode() + b"\n\n"


class EngineEvents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "servers/keepalive-proxy.py"
        spec = importlib.util.spec_from_file_location("engine_events", source)
        cls.m = m = importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, {"UPSTREAM": "http://127.0.0.1:9"}, clear=True), patch.object(sys, "argv", [source.name]):
            spec.loader.exec_module(m)
        cls.msg = "EngineCore encountered an issue. See stack trace (above) for the root cause."
        cls.err = {"message": cls.msg, "type": "InternalServerError", "code": 500, "param": None}
        cls.hop = {"message": "keepalive-proxy: " + m.HOP_CLOSED}
        cls.confirmed = (
            data({"error": cls.err}),
            b'event: response.failed\n' + data({"type": "response.failed", "response": {"error": cls.err}}),
            m.sse_error(cls.msg), m.sse_error_openai(cls.msg, "InternalServerError"),
            m.sse_error(m.HOP_CLOSED), m.sse_error_openai(m.HOP_CLOSED, "upstream_closed"),
        )
        # A generic vLLM client error is a failure, without evidence of engine loss.
        cls.generic = data({"error": dict(cls.err, message="The server had an error while processing your request.")})
        cls.negative = (
            b'event: response.completed\n' + data({"type": "response.completed", "response": {"metadata": cls.err}}),
            cls.generic,
            data({"type": "response.completed", "response": {"metadata": cls.hop}}),
            data({"type": "content_block_start", "content_block": {"type": "tool_use", "input": cls.err}}),
            data({"choices": [{"delta": {"metadata": cls.err}}]}),
            data({"choices": [{"delta": {"content": json.dumps(cls.err)}}]}),
            data({"error": {"inner": cls.err}}),
            data({"type": "response.failed", "response": {"metadata": cls.err}}),
        )

    def setUp(self):
        self.h = object.__new__(self.m.H)

    def test_leg_and_all_client_loss_splits(self):
        for body in self.confirmed + self.negative:
            expected = body in self.confirmed
            self.assertEqual(self.m.engine_died_in(body), body in self.confirmed[:4])
            for i in range(len(body)):
                self.assertEqual(self.h._end_after(Stream(body[i:]), None, body[:i]), (expected, False), i)
            for sep in (b"\r\n", b"\n", b"\r"):
                obs = self.m._SSEDeath()
                for byte in body.replace(b"\n", sep):
                    obs.feed(bytes([byte]))
                self.assertEqual(obs.eof(), expected)

    def test_health_probe_order(self):
        body = b'event: error\n' + data({"type": "error", "error": {
            "message": "1 validation error for ChatCompletionStreamResponse"}})
        for health in (False, True):
            seen = []
            with patch.object(self.m, "engine_answers", lambda p: seen.append(p) or health):
                self.assertEqual(self.m.engine_died_in(body, lambda: seen.append("removed")), not health)
                self.assertEqual(seen, ["removed", "/health"])
                self.assertFalse(self.m.engine_died_in(body.replace(b'"error":', b'"metadata":')))
                self.assertEqual(len(seen), 2)

    def test_eof_and_invalid_or_torn_events(self):
        m = self.m
        for body in self.confirmed:
            self.assertEqual(self.h._end_after(Stream(body.rstrip()), None), (True, False))
            self.assertEqual(self.h._end_after(Stream(body.rstrip()[:-1]), None), (False, False))
        for bad in (b'data: {"error":null,' + self.confirmed[0][7:],
                    b'data: {"bad":NaN,' + self.confirmed[0][7:],
                    b': ' + self.confirmed[0], b'event: response.completed\n' + self.confirmed[0]):
            self.assertFalse(m.engine_died_in(bad))
            self.assertEqual(self.h._end_after(Stream(bad), None), (False, False))
        self.assertTrue(m.engine_died_in(b'\xef\xbb\xbfdata: {"error":\r\ndata: ' + json.dumps(self.err).encode() + b'}\n\n'))

    def test_large_event_and_handoff(self):
        m = self.m
        obs = m._SSEDeath()
        body = data({"filler": "x"*10000, "error": self.err})
        i = len(body)-12
        self.assertFalse(obs.feed(body[:i]))
        self.assertEqual(self.h._end_after(Stream(body[i:]), None, body[i-4096:i], True, None, obs), (True, False))
        obs = m._SSEDeath()
        obs.feed(b'data: {"x":"' + b'a' * (obs.LIMIT+13))
        self.assertLessEqual(len(obs.line), obs.LIMIT+1)
        self.assertFalse(obs.feed(b'", "error":' + json.dumps(self.err).encode() + b'}\n\n'))
        self.assertTrue(obs.feed(self.confirmed[0]))
        obs = m._SSEDeath()
        for _ in range(6):
            obs.feed(b"data: " + b" " * 64000 + b"\n")
        self.assertTrue(obs.overflow)
        self.assertLessEqual(len(obs.data), obs.LIMIT)

    def test_explicit_failure_survives_the_engine_inspection_limit(self):
        body = b'event: response.failed\n' + data({
            "type": "response.failed", "response": {"error": self.err, "output": "x" * (256 * 1024)}})
        obs = self.m._SSEDeath(track_responses=True)
        self.assertFalse(obs.feed(body))
        self.assertEqual(obs.outcome, "failed")
        self.assertFalse(self.m.engine_died_in(body))
        self.assertTrue(obs.feed(self.confirmed[0]))

    def test_orders_ndjson_and_cuts(self):
        m, h = self.m, self.h
        for order in (m.HOP_ENDED_OPENAI, m.HOP_ENDED_ANTHROPIC):
            for i in range(len(order)):
                self.assertTrue(h._end_after(Stream(order[i:]), None, order[:i])[1])
            self.assertTrue(h._end_after(Stream(self.confirmed[0], order), None)[1])
        self.assertEqual(h._end_after(Stream(OSError()), None), (True, False))
        self.assertEqual(h._end_after(Stream(TimeoutError()), None), (False, False))
        stopped = threading.Event()
        stopped.set()
        self.assertEqual(h._end_after(Stream(OSError()), None, shut=stopped), (False, False))
        self.assertEqual(h._end_after(Stream(m.HOP_ENDED_NDJSON), None, sse=False), (False, True))
        for obj, death in (({"error": self.err}, True), ({"arguments": {"error": self.err}}, False)):
            self.assertEqual(h._end_after(Stream(json.dumps(obj).encode()+b"\n"), None, sse=False), (death, False))

    def test_http_envelopes(self):
        kind = self.m._engine_error_kind
        for obj, expected in (({"error": self.err}, "core"), ({"error": self.hop}, "closed"),
                              ({"metadata": self.err}, None), ({"metadata": self.hop}, None)):
            self.assertEqual(kind(json.dumps(obj).encode()), expected)

    def test_local_relay_eof_crlf_and_anthropic_hop(self):
        m = self.m
        validation = b'event: error\n' + data({"type": "error", "error": {
            "message": "1 validation error for ChatCompletionStreamResponse"}})
        death = ["death", "late", "502 upstream"]
        for body, expected, hop in (
            (self.confirmed[0].rstrip(), death, False),
            (self.confirmed[1].replace(b"\n", b"\r\n"), death, False),
            (self.negative[0].replace(b"\n", b"\r\n"), ["ok"], False),
            (self.generic, ["RESPONSE FAILED"], False),
            (self.confirmed[0].rstrip()[:-1], ["ok"], False),
            (validation, death, True),
        ):
            h = object.__new__(m.H)
            h.path = "/v1/messages" if hop else "/v1/responses"
            h.command, h.headers, h._peer = "POST", {}, "test"
            h._first, h._bytes, h._t0 = None, 0, time.monotonic()
            h._begin = lambda *_: None
            h._finish = lambda: None
            h._pair_box = "peer" if hop else None
            h._client_left = lambda: False
            h._ds4_admission = lambda *_: None
            calls, chunks = [], []
            h._engine_end = lambda *_: calls.append("death")
            h._engine_end_late = lambda *_: calls.append("late")
            h._chunk = chunks.append
            h._done = calls.append
            with patch.object(m, "engine_answers", lambda *_: False):
                h._relay_inner(Stream(*(body[i:i+1] for i in range(len(body)))))
            self.assertEqual(calls, expected)
            self.assertEqual(b"".join(chunks), m.sse_error(m.HOP_CLOSED) if hop else body)
            m._gen_discard(h)

    def test_pair_observes_before_delivery_and_cancels_on_order(self):
        m = self.m
        death = self.confirmed[0]
        real = ["other", "other"]
        for parts, expected in (((death,), real), ((death.rstrip(),), ["other"]),
                                ((self.negative[0],), []), ((self.generic,), []),
                                ((death, m.HOP_ENDED_OPENAI), ["other", "-other"]),
                                ((m.HOP_ENDED_OPENAI, death), []),
                                ((m.HOP_ENDED_OPENAI + death + b":" + b"a"*8192 + b"\n\n",), [])):
            h = object.__new__(m.H)
            h.path, h.command, h.headers = "/v1/responses", "POST", {}
            h._peer = "test"
            h._first, h._bytes, h._t0 = None, 0, time.monotonic()
            h._begin = lambda *_: None
            h._finish = lambda: None
            h._client_left = lambda: False
            bindings, chunks = [], []
            h._bind_killer = bindings.append
            h._unbind_killer = lambda p: bindings.append("-" + p)
            h._chunk = lambda b: chunks.append((b, list(bindings)))
            response = Stream(*parts)
            peer = {"name": "other", "proxy": "https://example.invalid",
                    "opener": type("Double", (), {"open": lambda *_: response})()}
            with patch.object(m, "log", lambda *_: None):
                h._forward_peer_inner(b"{}", peer, "nano", {}, (), False)
            self.assertEqual([x[0] for x in chunks], list(parts))
            self.assertEqual(bindings, expected)
            if parts[0] == death:
                self.assertEqual(chunks[0][1], ["other"])


if __name__ == "__main__":
    unittest.main()

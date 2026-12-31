"""Spoken delivery across barge-in, transport cuts and duplicate acks; session event replay."""

import asyncio
import contextlib
import importlib
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
with (
    patch.object(sys, "path", [str(ROOT / "servers/live"), *sys.path]),
    patch.dict(sys.modules, {"aiohttp": NS(ClientTimeout=lambda **kw: kw)}),
):
    for name in ("playback", "voiceevents"):
        sys.modules.pop(name, None)
    pb = importlib.import_module("playback")
    ev = importlib.import_module("voiceevents")


class PlaybackTest(unittest.TestCase):
    def setUp(self):
        self.p = pb.Playback()

    def answer(self, turn, text="", serial=None):
        x = self.p.begin(turn)
        x.text = text
        if serial is not None:
            self.p.sent(serial, pb.Segment(text, x))
        return x

    def test_only_segments_of_open_unstarted_passages_are_tracked(self):
        x, y = self.p.begin(1), self.p.begin(1)
        s = pb.Segment(" Hi ", x)
        self.assertEqual(
            (s, s.passage, x == y, list(self.p.open)), (" Hi ", x, False, [x, y])
        )
        others = (
            (1, "plain"),
            (2, s.strip()),
            (3, pb.Segment("Hi", pb.Passage(9))),
            (4, s),
        )
        for serial, text in others:
            self.p.sent(serial, text)
        self.assertEqual(self.p.serials, {4: x})

    def test_first_ack_starts_passage_and_repeated_acks_are_noops(self):
        x, y = self.answer(1, "s", 1), self.answer(2, "s", 3)
        self.p.sent(2, pb.Segment("t", x))
        self.p.played(2)
        self.assertEqual(
            (x.started, list(self.p.open), self.p.serials), (True, [y], {3: y})
        )
        for serial in (2, 1, 99):
            self.p.played(serial)
        self.p.sent(4, pb.Segment("next sentence", x))
        self.assertEqual(
            (list(self.p.open), self.p.serials, y.started), ([y], {3: y}, False)
        )

    def test_microphone_barge_in_discards_open_and_preserved_answers(self):
        self.answer(1, "Complete answer.", 1)
        self.p.interrupt(True)
        self.answer(2, "Another.", 2)
        self.p.interrupt(False)
        self.assertFalse(self.p.ready())
        self.assertEqual(
            (self.p.open, self.p.serials, list(self.p.resume())), ({}, {}, [])
        )

    def test_cut_keeps_complete_unheard_answers_in_order(self):
        decoded = self.answer(1, "Decoded, never heard.", 1)
        self.answer(2, "")  # still streaming, or nothing to say
        self.answer(3, " \n")
        self.answer(4, "Heard.", 2)
        self.p.played(2)
        self.p.interrupt(True)
        self.assertEqual((self.p.ready(), list(self.p.waiting)), (True, [decoded]))
        self.assertEqual((self.p.open, self.p.serials), ({}, {}))

    def test_deferred_reply_obeys_a_late_browser_ack_and_a_second_cut(self):
        x = self.answer(1, "", 71)
        self.p.interrupt(True)
        self.p.interrupt(True)
        self.assertFalse(self.p.ready())
        self.p.played(71)
        x.text = "The full answer."
        self.p.defer(x)
        self.assertTrue(x.started)
        self.assertFalse(self.p.ready())
        self.assertFalse(self.p.finishing)

    def test_explicit_stop_while_the_worker_is_writing_retires_the_draft(self):
        x = self.answer(1, "", 72)
        self.p.interrupt(True)
        self.p.interrupt(False)
        x.text = "Visible only."
        self.p.defer(x)
        self.assertFalse(self.p.ready())
        self.assertFalse(self.p.finishing)
        self.assertFalse(self.p.pending_ack)

    def test_late_playback_receipt_before_resume_avoids_a_repeat(self):
        x = self.answer(1, "Already spoken.", 7)
        self.p.interrupt(True)
        self.p.played(7)
        self.assertTrue(x.started)
        self.assertFalse(self.p.ready())
        self.assertEqual(list(self.p.resume()), [])

    def test_discard_only_superseded_passage(self):
        one = self.answer(1, "Unrelated.", 1)
        two = self.answer(2, "Draft.", 2)
        self.assertNotEqual(one.token, two.token)
        self.p.interrupt(True)
        self.p.discard(two)
        self.assertEqual(list(self.p.resume()), [one])
        self.assertTrue(two.obsolete)
        self.assertFalse(one.obsolete)

    def test_resume_reopens_for_new_serials_and_ignores_stale_ack(self):
        x = self.answer(1, "Again.", 7)
        self.p.interrupt(True)
        self.assertEqual(list(self.p.resume()), [x])
        self.assertEqual((self.p.ready(), list(self.p.open)), (False, [x]))
        self.p.played(7)
        self.assertFalse(x.started)
        self.p.sent(8, pb.Segment("Again.", x))
        self.p.played(8)
        self.assertEqual((x.started, self.p.open), (True, {}))

    def test_resume_is_lazy_skips_started_and_survives_a_second_cut(self):
        a, b, c = self.answer(1, "A."), self.answer(2, "B."), self.answer(3, "C.")
        self.p.interrupt(True)
        gen = self.p.resume()
        self.assertTrue(self.p.ready())  # nothing happens until iterated
        b.started = True  # unreachable through the public API
        self.assertIs(next(gen), a)
        self.p.interrupt(True)  # cut again while resuming
        self.assertEqual(list(self.p.waiting), [b, c, a])
        self.assertEqual((list(gen), list(self.p.open)), ([c, a], [c, a]))
        self.assertFalse(self.p.ready())


def sse(kind, **data):
    event = {"type": "session." + kind, "data": {"sessionID": "ses_1", **data}}
    return b"data: " + json.dumps(event).encode() + b"\n"


def block(n, **kw):
    return {"assistantMessageID": "m1", "ordinal": n, **kw}


def stream(chunks, status=200):
    async def iter_chunked(size):
        for chunk in chunks:
            await asyncio.sleep(0)
            yield chunk

    @contextlib.asynccontextmanager
    async def get(url, **kw):
        yield NS(status=status, content=NS(iter_chunked=iter_chunked))

    return NS(get=get)


class Agent:
    sess, base, test, oc = "/session/ses_1", "http://local", False, None

    def __init__(self):
        self.messages, self.limits = [], []

    async def recent(self, limit):
        self.limits.append(limit)
        return self.messages


class EventsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ag, self.log = Agent(), []

        async def emit(kind, value):
            self.log.append((kind, value))

        self.ev = ev.Events(self.ag, emit)

    async def feed(self, *events):
        for kind, data in events:
            await self.ev.receive("session." + kind, data)

    async def test_phase_notifications_carry_no_private_content(self):
        await self.feed(
            ("step.started", {"assistantMessageID": "m1"}),
            ("inbox.delivered", {"inboxID": "i"}),
            ("reasoning.started", {"assistantMessageID": "m1", "text": "secret"}),
            ("compaction.started", {}),
            ("compaction.failed", {}),
            ("unknown", {"text": "x"}),
        )
        self.assertEqual(
            self.log,
            [
                ("step", None),
                ("delivery", "i"),
                ("thinking", None),
                ("compaction", "started"),
                ("compaction", "failed"),
            ],
        )
        self.assertEqual((self.ev.session, self.ev.current), ("ses_1", {"m1"}))

    async def test_lifecycle_is_silent_and_clean_finish_reads_short_history(self):
        await self.feed(("execution.started", {}), ("execution.interrupted", {}))
        self.assertEqual(
            (self.ev.finished.is_set(), self.ev.outcome), (True, "interrupted")
        )
        await self.feed(("execution.started", {}))
        self.assertEqual((self.ev.finished.is_set(), self.ev.outcome), (False, None))
        await self.feed(("execution.succeeded", {}))
        await self.ev.settle(set())
        self.assertEqual((self.ag.limits, self.ev.lost, self.log), ([10], False, []))

    async def test_text_blocks_complete_once(self):
        await self.feed(
            ("text.delta", block(0, delta="Hel")),
            ("text.delta", block(0, delta="")),
            ("text.ended", block(0, text="Hello")),
            ("text.ended", block(0, text="Hello")),
            ("text.delta", block(0, delta="late")),
            ("text.delta", block(1, delta="Same")),
            ("text.ended", block(1, text="Same")),
            ("text.delta", block(2, delta="Draft")),
            ("text.ended", block(2, text="Final")),
            ("text.ended", block(3, text="")),
            ("text.delta", block(4, delta="Gone")),
            ("text.ended", block(4, text="")),
        )
        self.assertEqual(
            self.log,
            [
                ("part", "Hel"),
                ("part", "lo"),
                ("visible", ("m1", 0, "Hello")),
                ("part", "Same"),
                ("visible", ("m1", 1, "Same")),
                ("part", "Draft"),
                ("replace", "Final"),
                ("visible", ("m1", 2, "Final")),
                ("part", "Gone"),
                ("replace", ""),
            ],
        )
        self.assertEqual(self.ev.pending, {})

    async def test_tool_outcome_is_reported_once(self):
        t, u = (
            {"assistantMessageID": "m1", "id": "t1"},
            {"assistantMessageID": "m2", "id": "t9"},
        )
        await self.feed(
            ("tool.input.started", {**t, "name": "read"}),
            ("tool.called", {**t, "input": {"p": 1}}),
            ("tool.success", {**t, "content": ["c"]}),
            ("tool.failed", {**t, "error": "late"}),
            ("tool.success", t),
            ("tool.called", u),
            ("tool.failed", {**u, "error": "HTTP 500", "content": ["c"]}),
        )
        self.assertEqual(
            self.log,
            [
                ("tool", ("read", "t1")),
                ("started", ("read", "t1", {"p": 1})),
                ("result", ("read", "t1", True, ["c"])),
                ("started", ("outil", "t9", {})),
                ("result", ("outil", "t9", False, [])),
            ],
        )

    async def test_stream_reassembles_lines_filters_session_and_marks_cut(self):
        mine = sse("inbox.delivered", inboxID="in1")
        self.ag.oc = stream(
            [
                b'data: {"type":"server.connected"}\n',
                sse("inbox.delivered", sessionID="x"),
                mine[:25],
                mine[25:],
                b": keepalive\ndata: {broken\n",
                sse("inbox.delivered", inboxID="tail")[:-1],
            ]
        )
        await self.ev.listen()
        self.assertEqual((self.ev.ready.is_set(), self.ev.lost), (True, True))
        self.assertEqual(self.log, [("delivery", "in1")])

    async def test_refused_stream_fails_open(self):
        self.ag.oc = stream([], status=503)
        with self.assertRaisesRegex(RuntimeError, "event connection"):
            await self.ev.open()
        self.assertTrue(self.ev.lost)

    async def test_settle_after_cut_replays_only_missing_output_once(self):
        self.ag.oc = stream(
            [
                b'data: {"type":"server.connected"}\n',
                sse("text.delta", assistantMessageID="m1", ordinal=0, delta="Hel"),
                sse("tool.success", assistantMessageID="m1", id="t1", content=["c"]),
            ]
        )
        await self.ev.listen()  # the transport drops before the end of the turn
        txt = [{"type": "text", "text": s} for s in ("Earlier", "Hello", "Bye")]
        tools = [
            {"type": "tool", "id": i, "name": "read", "state": {"status": s}}
            for i, s in (("t1", "completed"), ("t2", "running"))
        ]
        self.ag.messages = [
            {"id": "old", "type": "assistant", "content": txt[:1]},
            {"id": "u1", "type": "user"},
            {"id": "m1", "type": "assistant", "content": [txt[1], *tools, txt[2]]},
            {"type": "idle", "outcome": "succeeded"},
        ]
        self.log.clear()
        for _ in range(2):  # a second reconciliation must stay silent
            await self.ev.settle({"u1"})
        self.assertEqual((self.ag.limits, self.ev.outcome), ([48, 48], "succeeded"))
        self.assertEqual(
            self.log,
            [
                ("part", "lo"),
                ("visible", ("m1", 0, "Hello")),
                ("part", "Bye"),
                ("visible", ("m1", 1, "Bye")),
            ],
        )

    async def test_settle_waits_briefly_then_reports_failure_without_url(self):
        await self.feed(("step.started", {"assistantMessageID": "m0"}))
        state = {"status": "error", "error": "GET https://private.example/x status 502"}
        tool = {"type": "tool", "id": "w", "name": "webfetch", "state": state}
        self.ag.messages = [
            {"id": "m0", "type": "assistant", "content": [tool]},
            {"id": "u1", "type": "user"},
            {"type": "idle", "outcome": "failed"},
        ]
        self.log.clear()
        with self.assertRaisesRegex(RuntimeError, "execution failed"):
            await self.ev.settle({"u1"})
        self.assertEqual((self.ev.lost, self.ag.limits), (True, [48]))
        status = [{"type": "http_status", "value": "HTTP 502"}]
        self.assertEqual(self.log, [("result", ("webfetch", "w", False, status))])

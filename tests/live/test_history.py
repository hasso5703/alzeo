"""Synthetic tests for Live history and approvals. No real tools or data."""

import asyncio
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from dashboard import live_history as lh
from servers.live import approvals as ap

CID = "a" * 32
NOTE = {"k": "note"}
REAL_WAIT = asyncio.wait_for


def fast(aw, timeout):
    return REAL_WAIT(aw, min(timeout, 0.01))


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "live"
        self.h = lh.History(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_store(self):
        self.assertEqual(self.h.list(), {"sessions": [], "more": False})
        with self.assertRaises(FileNotFoundError):
            self.h.page(CID)
        self.h.write(CID, 1, "v", [])
        self.assertFalse(self.home.exists())

    def test_file_mode_and_symlink_rejected(self):
        self.h.write(CID, 1, "v", [NOTE])
        self.assertEqual(stat.S_IMODE(os.stat(self.h.path).st_mode) & 0o077, 0)
        os.replace(self.h.path, self.home / "real")
        os.symlink(self.home / "real", self.h.path)
        with self.assertRaises(FileNotFoundError):
            self.h.list()

    def test_entry_pagination(self):
        self.h.write(CID, 1, "v", [{"k": "note", "text": str(i)} for i in range(151)])
        first = self.h.page(CID)
        self.assertEqual(len(first["entries"]), 150)
        self.assertEqual(
            self.h.page(CID, first["next"]),
            {"entries": [{"k": "note", "text": "150"}], "next": None},
        )

    def test_exact_page_has_no_next(self):
        self.h.write(CID, 1, "v", [NOTE] * 150)
        self.assertIsNone(self.h.page(CID)["next"])

    def test_session_pagination_and_idempotent_insert(self):
        for i in range(51):
            self.h.write(f"{i:032x}", i, "v", [NOTE])
        self.h.write(f"{0:032x}", 999, "other", [NOTE])
        top = self.h.list()
        self.assertTrue(top["more"])
        self.assertEqual(top["sessions"][0]["started"], 50)
        self.assertEqual(
            self.h.list(50),
            {
                "sessions": [{"id": f"{0:032x}", "started": 0, "voice": "v"}],
                "more": False,
            },
        )
        self.assertEqual(len(self.h.page(f"{0:032x}")["entries"]), 2)

    def test_rejects_invalid_arguments(self):
        self.h.write(CID, 1, "v", [NOTE])
        for bad in (-1, True, "1", 10**8):
            with self.assertRaises(ValueError):
                self.h.list(bad)
        for ident, after in (
            ("A" * 32, 0),
            (CID[:-1], 0),
            (None, 0),
            (CID, -1),
            (CID, True),
            (CID, 2**63),
        ):
            with self.assertRaises(ValueError):
                self.h.page(ident, after)
        with self.assertRaises(ValueError):
            self.h.forget("../x")

    def test_forget_cascades_and_is_idempotent(self):
        self.h.write(CID, 1, "v", [NOTE])
        self.assertEqual(self.h.forget(CID), {"deleted": True})
        self.assertEqual(self.h.page(CID)["entries"], [])
        self.assertEqual(self.h.forget(CID), {"deleted": False})
        self.assertEqual(self.h.list()["sessions"], [])


class ProjectionTests(unittest.TestCase):
    def test_a_sentence_that_completes_an_unfinished_one_takes_its_bubble(self):
        # the live page completes the first bubble; a restored page shows the same: one bubble, the whole sentence
        from collections import deque

        for rows in ([], deque(maxlen=200)):  # the saved history, and the session channel's recent rows
            for event in ({"k": "user", "id": 3, "text": "Crée un fichier qui s’appelle"},
                          {"k": "receipt", "id": 3, "text": "J’écoute la suite…"},
                          {"k": "user", "id": 4, "text": "Crée un fichier qui s’appelle notes.txt.", "replaces": 3}):
                lh.append(rows, lh.visible(event))
            with self.subTest(rows=type(rows).__name__):
                self.assertEqual([r["text"] for r in rows if r["k"] == "user"], ["Crée un fichier qui s’appelle notes.txt."])
                self.assertEqual(rows[-1]["replaces"], 3)

    def test_visible_filters(self):
        self.assertIsNone(lh.visible({"k": "audio"}))
        out = lh.visible(
            {
                "k": "tool",
                "text": "x" * 9000,
                "ok": True,
                "input": {"a": 1},
                "prompt": "p",
                "ref": 1.5,
            }
        )
        self.assertEqual(set(out), {"k", "text", "ok"})
        self.assertEqual(len(out["text"]), 8192)

    def test_append_coalesces_bounded(self):
        rows = []
        for role, text in (("a", "he"), ("a", "y"), ("u", "!"), ("u", "x" * 8192)):
            lh.append(rows, {"k": "part", "id": "t", "role": role, "text": text})
        self.assertEqual([r["text"][:3] for r in rows], ["hey", "!", "xxx"])


class WriterTests(unittest.IsolatedAsyncioTestCase):
    async def test_bound_and_flush(self):
        with tempfile.TemporaryDirectory() as d:
            w = lh.Writer(Path(d), "v")
            self.assertRegex(w.id, r"^[0-9a-f]{32}$")
            w.add(NOTE)
            await w.flush()
            await w.flush()
            self.assertFalse(w.failed)
            self.assertEqual(len(w.history.page(w.id)["entries"]), 1)
            for _ in range(513):
                w.add(NOTE)
            self.assertTrue(w.failed)
            self.assertEqual(len(w.pending), 512)

    async def test_flush_failure_is_flagged(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = Path(d) / "file"
            blocker.write_text("")
            w = lh.Writer(blocker, "v")
            w.add(NOTE)
            await w.flush()
            self.assertTrue(w.failed)
            self.assertEqual(w.pending, [])


class Screen:
    dead = False

    def __init__(self):
        self.said = []

    async def say(self, kind, **kw):
        self.said.append((kind, kw))


class Agent:
    def __init__(self, screen=None, error=None, delay=0, warming=False):
        self.sess, self.owner, self.screen = "/s/ses1", object(), screen
        self.stopping, self.warming = False, warming
        self.delivery = asyncio.Lock()
        self.calls, self.error, self.delay = [], error, delay

    def redact(self, text):
        return text.replace("secret", "***")

    async def rpc(self, path, body):
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        self.calls.append((path, body))


REQ = {"id": "perA1", "sessionID": "ses1", "time": 1, "tool": "edit", "note": "secret"}


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


class ApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def run_one(self, ag, answer=None, req=REQ):
        a = ap.Approvals()
        await a.poll(ag, ag.owner, [req])
        await settle()
        if answer:
            self.assertTrue(a.choose(f"permit:{req['id']}:{answer}"))
        await a.tasks[req["id"]]

    async def test_once_redacted(self):
        ag = Agent(Screen())
        await self.run_one(ag, "once")
        self.assertEqual(ag.calls, [("/s/ses1/permission/perA1/reply", {"decision": "once"})])
        kind, kw = ag.screen.said[0]
        self.assertEqual(kind, "permission")
        self.assertIn("***", kw["text"])
        self.assertNotIn("secret", kw["text"])
        self.assertNotIn("sessionID", kw["text"])
        self.assertEqual(ag.screen.said[-1], ("permission_end", {"id": "perA1", "state": "once"}))

    async def test_explicit_reject(self):
        ag = Agent(Screen())
        await self.run_one(ag, "reject")
        self.assertEqual(ag.calls[0][1]["decision"], "reject")

    async def test_timeout_rejects(self):
        ag = Agent(Screen())
        with mock.patch.object(ap.asyncio, "wait_for", fast):
            await self.run_one(ag)
        self.assertEqual(ag.calls[0][1]["decision"], "reject")
        self.assertEqual(ag.screen.said[-1][1]["state"], "reject")

    async def test_without_prompt_rejects(self):
        for ag, req in (
            (Agent(), REQ),
            (Agent(Screen(), warming=True), REQ),
            (Agent(Screen()), {**REQ, "note": "x" * (ap.MAX_DETAIL + 1)}),
        ):
            await asyncio.wait_for(self.run_one(ag, None, req), 2)
            self.assertEqual(ag.calls[0][1]["decision"], "reject")
            said = ag.screen.said if ag.screen else []
            self.assertNotIn("permission", [k for k, _ in said])

    async def test_poll_filters_and_dedupes(self):
        ag, a = Agent(), ap.Approvals()
        bad = [{"id": "xyz"}, {"id": 5}, {**REQ, "id": "perB", "sessionID": "other"}]
        await a.poll(ag, ag.owner, bad + [REQ, REQ])
        self.assertEqual(list(a.tasks), ["perA1"])
        await a.tasks["perA1"]
        await a.poll(ag, ag.owner, [REQ])
        self.assertEqual((len(ag.calls), a.tasks), (1, {}))
        self.assertFalse(a.choose("permit:perA1:always"))
        self.assertTrue(a.choose("permit:perZZ:once"))

    async def test_stopping_skips_reply(self):
        ag, a = Agent(Screen(), warming=True), ap.Approvals()
        await a.poll(ag, ag.owner, [REQ])
        ag.stopping = True
        await a.tasks["perA1"]
        self.assertEqual(ag.calls, [])
        self.assertEqual(ag.screen.said[-1][1]["state"], "unconfirmed")

    async def test_rpc_errors_and_delay(self):
        ag = Agent(Screen(), RuntimeError("OpenCode 404"), warming=True)
        await self.run_one(ag)
        self.assertEqual(ag.screen.said[-1][1]["state"], "unconfirmed")
        ag = Agent(Screen(), RuntimeError("OpenCode 500"), warming=True)
        # Delivery failure leaves the worker alive and the choice unconfirmed.
        await self.run_one(ag)
        self.assertEqual(ag.screen.said[-1][1]["state"], "unconfirmed")
        ag = Agent(Screen(), delay=1, warming=True)
        with mock.patch.object(ap.asyncio, "wait_for", fast):
            await self.run_one(ag)
        self.assertEqual(ag.screen.said[-1][1]["state"], "unconfirmed")

    async def test_restore_and_finish(self):
        s, a = Screen(), ap.Approvals()
        ag = Agent(s)
        await a.poll(ag, ag.owner, [REQ])
        await settle()
        s2 = Screen()
        await a.restore(s2)
        self.assertEqual(s2.said[0][1]["id"], "perA1")
        await a.finish()
        self.assertEqual((a.tasks, a.open, ag.calls), ({}, {}, []))
        self.assertEqual(s.said[-1][1]["state"], "unconfirmed")


if __name__ == "__main__":
    unittest.main()

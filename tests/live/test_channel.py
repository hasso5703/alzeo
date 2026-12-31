"""One microphone, live status and reconnects with a synthetic browser transport."""

import asyncio
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "servers/live"), str(ROOT / "dashboard")]


class Conflict(Exception):
    pass


class Unavailable(Exception):
    pass


web = NS(WebSocketResponse=None, HTTPConflict=Conflict, HTTPServiceUnavailable=Unavailable)
WSMsgType = NS(TEXT=1, BINARY=2, ERROR=3)
with patch.dict(sys.modules, {"aiohttp": NS(WSMsgType=WSMsgType, web=web)}):
    chan = importlib.import_module("channel")


async def until(pred, t=2.0):
    async with asyncio.timeout(t):
        while not pred():
            await asyncio.sleep(0.01)


class FakeWS:
    """Stands in for aiohttp.web.WebSocketResponse."""

    def __init__(self):
        self.inbox, self.sent, self.closed = asyncio.Queue(), [], False

    async def prepare(self, req):
        return self

    async def send_json(self, data):
        if self.closed:
            raise ConnectionResetError
        self.sent.append(data)

    async def send_bytes(self, data):
        await self.send_json(data)

    async def close(self):
        self.drop()

    def drop(self):
        self.closed = True
        self.inbox.put_nowait(None)

    def feed(self, kind, data):
        self.inbox.put_nowait(NS(type=kind, data=data))

    def __aiter__(self):
        return self

    async def __anext__(self):
        msg = await self.inbox.get()
        if msg is None:
            raise StopAsyncIteration
        return msg


class FakeRoom:
    def __init__(self, ch):
        self.ch, self.busy, self.want, self.form = ch, False, True, None
        self.admitting, self.sides, self.speaking = False, set(), False
        self.pending, self.inbound = asyncio.Queue(), asyncio.Queue()
        self.ag = NS(owner=None, approvals=NS(open={}, restore=AsyncMock()))
        self.listener = NS(clear=AsyncMock())
        self.audio_allowed, self.gate = asyncio.Event(), asyncio.Event()
        self.gate.set()
        self.echo_frames, self.recognizing, self.cuts = 0, False, 0
        self.finals = NS(waiting=0)

    def release_mic(self):
        self.recognizing = False
        self.audio_allowed.set()

    async def cut(self):
        self.cuts += 1

    def dropguess(self):
        pass

    async def live(self):
        await self.ch.send_json({"k": "ready"})
        async for m in self.ch:
            await self.gate.wait()
            if m.type not in (WSMsgType.TEXT, WSMsgType.BINARY):
                break


class ChannelTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ch = chan.Channel(Path(self.tmp.name), "test", grace=0.3)
        self.room = FakeRoom(self.ch)
        self.runner = asyncio.create_task(self.ch.run(self.room))
        await self.ch.ready.wait()
        self.attached = []

    async def asyncTearDown(self):
        self.room.gate.set()
        await self.ch.close()
        await asyncio.wait_for(asyncio.gather(self.runner, return_exceptions=True), 3)
        await asyncio.gather(*self.attached)
        self.tmp.cleanup()

    async def attach(self):
        ws = FakeWS()
        with patch.object(chan.web, "WebSocketResponse", lambda **kw: ws):
            task = asyncio.create_task(self.ch.attach(None))
            self.attached.append(task)
            await until(lambda: any(m.get("k") == "ready" for m in ws.sent))
        return ws, task

    async def test_reattach_syncs_display_only(self):
        ws1, t1 = await self.attach()
        await self.ch.send_json({"k": "part", "id": 1, "text": "Hel", "role": "work"})
        ws1.drop()
        await t1
        await self.ch.send_json({"k": "part", "id": 1, "text": "lo", "role": "work"})
        await self.ch.send_json({"k": "sound", "id": 1, "serial": 3})
        await self.ch.send_bytes(b"\0" * 64)
        ws2, _ = await self.attach()
        self.assertEqual([e["text"] for e in ws2.sent[0]["events"]], ["Hello"])
        self.assertEqual([m["k"] for m in ws2.sent], ["sync", "ready"])

    async def test_turn_waiting_for_its_transcript_keeps_the_room(self):
        await self.attach()
        self.room.finals.waiting = 1
        self.assertTrue(self.ch.busy())
        self.assertFalse(self.ch.try_end())
        self.room.finals.waiting = 0
        self.assertTrue(self.ch.try_end())

    async def test_single_page(self):
        await self.attach()
        with self.assertRaises(web.HTTPConflict):
            await self.ch.attach(None)

    async def test_disconnect_detaches_and_releases_audio(self):
        ws, t = await self.attach()
        self.room.speaking = True
        self.room.audio_allowed.clear()
        ws.drop()
        await t
        await until(lambda: self.room.cuts == 1)
        self.assertTrue(self.room.audio_allowed.is_set())
        self.assertFalse(self.room.speaking)

    async def test_transport_error_detaches_without_ending(self):
        self.room.busy = True
        ws, _ = await self.attach()
        ws.feed(WSMsgType.ERROR, None)
        await until(lambda: self.ch.closed and self.room.cuts == 1)
        await asyncio.sleep(0.5)
        self.assertFalse(self.runner.done())

    async def test_incomplete_frame_detaches_the_microphone_and_keeps_the_job(self):
        self.room.busy = True
        ws, _ = await self.attach()
        ws.feed(WSMsgType.BINARY, b"truncated")
        await until(lambda: self.ch.closed and self.room.cuts == 1)
        self.assertFalse(self.runner.done())
        new, _ = await self.attach()
        self.assertTrue(new.sent[0]["busy"])

    async def test_close_releases_reader_blocked_on_full_pipe(self):
        ws, t = await self.attach()
        self.room.gate.clear()
        for _ in range(40):
            ws.feed(WSMsgType.BINARY, b"\0" * 1024)
        await asyncio.sleep(0.2)
        await self.ch.close()
        await asyncio.wait_for(t, 1)

    async def test_reconnect_bounds_the_first_frame_and_keeps_recent_text(self):
        for i in range(65):
            self.ch.recent.append({"k": "part", "id": i, "text": "é" * 8100})
        ws, _ = await self.attach()
        sync = ws.sent[0]
        self.assertTrue(sync["earlier"])
        self.assertEqual(sync["events"][-1]["id"], 64)
        self.assertGreater(len(sync["events"]), 0)
        self.assertLess(len(sync["events"]), 5)
        self.assertEqual(len(self.ch.recent), 65)

    async def test_grace_includes_time_to_return_after_a_long_task(self):
        self.ch.detached_at = 10
        self.room.busy = True
        self.assertFalse(self.ch.expired(900))
        self.room.busy = False
        self.assertFalse(self.ch.expired(900.1))
        self.assertTrue(self.ch.expired(901))

    async def test_finished_room_cannot_be_resumed_for_an_old_permission(self):
        self.room.ag.approvals.open["perX"] = (
            asyncio.get_running_loop().create_future(),
            "Read",
        )
        await self.ch.close()
        snapshot = self.ch.snapshot()
        self.assertTrue(snapshot["closing"])
        self.assertFalse(snapshot["permission"])

    async def test_detached_channel_expires(self):
        ws, _ = await self.attach()
        ws.drop()
        await asyncio.wait_for(self.runner, 2)

    async def test_idle_end_with_microphone_open(self):
        await self.attach()
        self.assertFalse(self.ch.attaching)
        self.assertFalse(self.ch.busy())
        self.assertTrue(self.ch.try_end())

    async def test_busy_or_connecting_requires_explicit_choice(self):
        self.ch.attaching = True
        self.assertFalse(self.ch.try_end())
        self.ch.attaching = False
        await self.attach()
        self.room.busy = True
        self.assertFalse(self.ch.try_end())
        self.assertFalse(self.ch.closing)

    async def test_rejoin_to_answer_an_approval_only(self):
        self.room.busy = True
        self.ch.closing = True
        with self.assertRaises(web.HTTPConflict):
            await self.ch.attach(None)
        waiting = asyncio.get_running_loop().create_future()
        self.room.ag.approvals.open["perX"] = (waiting, "Read sample")
        ws, _ = await self.attach()
        self.assertEqual(ws.sent[0]["permissions"], [{"id": "perX", "text": "Read sample"}])
        self.assertFalse(self.ch.closing)

    async def test_attach_before_run_is_refused(self):
        idle = chan.Channel(Path(self.tmp.name), "test")
        with self.assertRaises(web.HTTPServiceUnavailable):
            await idle.attach(None)
        await idle.close()

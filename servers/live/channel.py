"""Keep a running OpenCode turn alive when the browser loses its transport."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections import deque

from aiohttp import WSMsgType, web
from live_history import Writer, append, visible


class Channel:
    """One room, at most one mic. Only display messages can cross a reconnect."""

    def __init__(self, home, voice, *, grace=180):
        self.voice = voice
        self.writer = Writer(home, voice)
        self.recent = deque(maxlen=200)
        self.ws = None
        self.room = None
        self.pipe = asyncio.Queue(24)
        self.attaching = False
        self.done = False
        self.closing = False
        self.started = False
        self.detached_at = None
        self.grace = grace
        self.ready = asyncio.Event()
        self.output = asyncio.Lock()
        self.warned = False
        self.ending = asyncio.Event()
        self.reset = asyncio.Event()
        self.reset.set()

    @property
    def closed(self):
        return self.ws is None or self.ws.closed

    def busy(self):
        r = self.room
        return bool(
            r
            and (
                r.busy
                or r.ag.owner
                or not r.pending.empty()
                or r.admitting
                or r.finals.waiting
                or (r.inbound and not r.inbound.empty())
                or any(not t.done() for t in r.sides)
            )
        )

    def needs_input(self):
        r = self.room
        return bool(r and (r.form or r.ag.approvals.open))

    def try_end(self):
        if self.busy() or self.attaching:
            return False
        self.closing = True
        return True

    def snapshot(self):
        return {
            "busy": self.busy(),
            "attached": not self.closed,
            "started": self.started,
            "closing": self.closing or self.done,
            "permission": not self.done and bool(self.room and self.room.ag.approvals.open),
            "question": not self.done and bool(self.room and self.room.form),
            "writer_error": self.writer.failed,
            "history": self.writer.id,
        }

    async def direct(self, ws, fn, payload):
        try:
            async with asyncio.timeout(3):
                await fn(payload)
        except (ConnectionError, TimeoutError, RuntimeError):
            await self.disconnect(ws)

    @staticmethod
    async def disconnect(ws):
        with contextlib.suppress(OSError, RuntimeError, TimeoutError):
            async with asyncio.timeout(0.6):
                await ws.close()

    async def send_json(self, event):
        async with self.output:
            item = visible(event)
            if item is not None:
                self.writer.add(item)
                append(self.recent, item)
            if event["k"] == "ready":
                self.ready.set()
                return
            if not self.closed:
                await self.direct(self.ws, self.ws.send_json, event)

    async def send_bytes(self, data):
        async with self.output:
            if not self.closed:
                await self.direct(self.ws, self.ws.send_bytes, data)

    def recent_events(self):
        # A long answer can fill many history rows. Bound the initial frame
        # on slow links, without truncating the history saved on this Spark.
        left = 96 * 1024
        events = []
        for item in reversed(self.recent):
            left -= len(json.dumps(item)) + 2
            if left < 0:
                break
            events.append(item)
        events.reverse()
        return events

    async def attach(self, req):
        if not self.ready.is_set() or self.room is None:
            raise web.HTTPServiceUnavailable()
        if (
            self.done
            or self.attaching
            or self.ws is not None
            or (self.closing and not self.needs_input())
        ):
            raise web.HTTPConflict()
        self.attaching = True
        # The mic supplies data every 32 ms. If that path goes silent, check
        # the link promptly so the user can reconnect to the same worker.
        ws = web.WebSocketResponse(max_msg_size=4096, heartbeat=6, compress=False)
        try:
            async with asyncio.timeout(4):
                await self.reset.wait()
                if self.done or (self.closing and not self.needs_input()):
                    raise web.HTTPConflict()
                await ws.prepare(req)
                async with self.output:
                    if self.done or (self.closing and not self.needs_input()):
                        await self.disconnect(ws)
                        return ws
                    # A user can explicitly rejoin to answer a pending approval
                    # even after asking the worker to finish without the mic.
                    self.closing = False
                    self.ws = ws
                    self.started = True
                    self.detached_at = None
                    # The output lock orders this snapshot with updates during sync.
                    pending = [
                        {"id": rid, "text": info}
                        for rid, (choice, info) in self.room.ag.approvals.open.items()
                        if not choice.done()
                    ]
                    events = self.recent_events()
                    await ws.send_json(
                        {
                            "k": "sync",
                            "events": events,
                            "earlier": len(events) < len(self.recent)
                            or len(self.recent) == self.recent.maxlen,
                            "busy": self.busy(),
                            "voice": self.room.want,
                            "worker": bool(self.room.busy),
                            "permissions": pending,
                            "storage": not self.writer.failed,
                        }
                    )
                    await ws.send_json({"k": "ready"})
            # The handshake is complete. self.ws owns this connection until
            # cleanup. An idle /end must not prompt to cancel a nonexistent job.
            self.attaching = False
            async for msg in ws:
                if self.done or msg.type not in (WSMsgType.BINARY, WSMsgType.TEXT):
                    break
                if msg.type == WSMsgType.BINARY and len(msg.data) != 1024:
                    # Do not stitch the two halves of an incomplete utterance
                    # together. Reset the mic and let the existing job finish.
                    await self.disconnect(ws)
                    break
                async with asyncio.timeout(3):
                    await self.pipe.put(msg)
                if msg.type == WSMsgType.TEXT and msg.data in (
                    "bye",
                    "cancel-and-close",
                    "micfail",
                ):
                    await self.ending.wait()
                    break
        except (OSError, ConnectionError, TimeoutError):
            await self.disconnect(ws)
        finally:
            if self.ws is ws:
                self.ws = None
                if not self.done:
                    # Do not let a full queue keep a disconnected microphone alive.
                    # Control decisions stay in order. Discard partial mic input.
                    self.reset.clear()
                    self.detached_at = time.monotonic()
                    self.drop_audio()
            self.attaching = False
        return ws

    def drop_audio(self):
        decisions = []
        while not self.pipe.empty():
            msg = self.pipe.get_nowait()
            if msg.type == WSMsgType.TEXT and (
                msg.data.startswith("permit:") or msg.data in ("bye", "cancel-and-close", "micfail")
            ):
                decisions.append(msg)
        for msg in decisions:
            self.pipe.put_nowait(msg)

    async def close(self):
        self.done = True
        self.ending.set()
        self.reset.set()
        while not self.pipe.empty():
            self.pipe.get_nowait()
        if not self.closed:
            await self.disconnect(self.ws)

    async def background(self):
        while not self.done:
            await asyncio.sleep(0.35)
            await self.writer.flush()
            if self.writer.failed and not self.warned:
                self.warned = True
                await self.send_json({"k": "storage_error"})

    async def detach(self):
        """Drop partial input and stop speaking, without cancelling accepted work."""
        r = self.room
        await r.cut()
        r.dropguess()
        r.speaking = False
        r.release_mic()
        r.echo_frames = 0
        await r.listener.clear()
        if hasattr(r.listener, "noise"):
            r.listener.noise.clear()
        self.detached_at = time.monotonic()
        self.reset.set()

    def __aiter__(self):
        return self.frames()

    def expired(self, now):
        if not self.closed or self.attaching or self.detached_at is None:
            return False
        if self.busy():
            # A background task can outlive the reconnect window. Give the
            # speaker time to rejoin after completion. Explicit End still wins.
            self.detached_at = now
            return False
        return now - self.detached_at > self.grace

    async def frames(self):
        while not self.done:
            if not self.reset.is_set():
                await self.detach()
            if self.closing and not self.busy():
                return
            if self.expired(time.monotonic()):
                return
            try:
                msg = await asyncio.wait_for(self.pipe.get(), 0.35)
            except TimeoutError:
                continue
            if not self.reset.is_set() and msg.type == WSMsgType.BINARY:
                continue
            if msg.type == WSMsgType.TEXT and msg.data in ("bye", "micfail"):
                await self.finish_mic()
                continue
            if self.closing and not (msg.type == WSMsgType.TEXT and msg.data == "cancel-and-close"):
                continue
            yield msg

    async def finish_mic(self):
        self.closing = True
        await self.detach()
        self.ending.set()
        if not self.closed:
            await self.disconnect(self.ws)

    async def run(self, room):
        self.room = room
        saver = asyncio.create_task(self.background())
        try:
            await room.live()
        finally:
            await self.close()
            await asyncio.gather(saver, return_exceptions=True)
            await self.writer.flush()

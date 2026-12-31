"""Finalize speech in order without blocking the WebSocket reader."""

from __future__ import annotations

import asyncio
import contextvars
from dataclasses import dataclass, field


@dataclass(eq=False)
class Turn:
    data: dict
    asr: asyncio.Future
    deadline: float
    spoken: tuple = ()
    started: float = 0.0
    ctx: contextvars.Context = field(default_factory=contextvars.copy_context)

    def futures(self):
        yield self.asr
        for part in self.data.get("parts") or ():
            yield part.result


def release(turn):
    for fut in turn.futures():
        if not fut.done():
            fut.cancel()
        elif not fut.cancelled():
            fut.exception()  # Observe even a failed segment of an abandoned turn.


async def settle(fut, deadline):
    """Never turn an incomplete prediction into work. Propagate caller cancellation."""
    if not fut.done():
        left = deadline - asyncio.get_running_loop().time()
        if left > 0:
            await asyncio.wait({fut}, timeout=left)
    if not fut.done() or fut.cancelled() or fut.exception() is not None:
        return None
    return fut.result()


class TurnQueue:
    """One reader and one consumer on the same event loop.

    Each turn owns its prediction after handover. The next sentence may
    replace its own tentative transcript without cancelling the previous
    one. Stop abandons all unfinished work, including long speech segments.
    """

    def __init__(self, handle, gate, size=4, changed=None):
        self.handle = handle
        self.gate = gate
        self.size = size
        self.changed = changed
        self.queue = asyncio.Queue(maxsize=size)
        self.hearing = False
        self.waiting = 0
        self.closed = False
        self.worker = None

    @property
    def recognizing(self):
        return self.hearing or self.waiting > 0

    def regate(self):
        if self.recognizing:
            self.gate.clear()
        else:
            self.gate.set()
        if self.changed:
            self.changed()

    def hear(self, on):
        self.hearing = on
        self.regate()

    def hand_over(self, turn):
        """Transfer ownership without briefly resuming playback."""
        self.hearing = False
        accepted = not self.closed and self.waiting < self.size
        if accepted:
            self.queue.put_nowait(turn)
            self.waiting += 1
        else:
            release(turn)
        self.regate()
        return accepted

    def start(self):
        if self.worker is None and not self.closed:
            self.worker = asyncio.create_task(self.run())

    async def run(self):
        while True:
            turn = await self.queue.get()
            try:
                await asyncio.create_task(self.handle(turn), context=turn.ctx)
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
            except Exception:
                # The room reports transcription errors. Keep the next turn.
                pass
            finally:
                release(turn)
                self.queue.task_done()
                self.waiting -= 1
                self.regate()

    async def stop(self):
        self.closed = True
        self.hearing = False
        if self.worker is not None:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        while not self.queue.empty():
            release(self.queue.get_nowait())
            self.queue.task_done()
            self.waiting -= 1
        self.regate()

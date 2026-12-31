"""Un tour terminé attend sa transcription sans bloquer le lecteur WebSocket."""

import asyncio
import contextvars
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[2]
from unittest import mock

with mock.patch.object(sys, "path", [str(ROOT / "servers/live"), *sys.path]):
    from turnqueue import Turn, TurnQueue, settle

LANG = contextvars.ContextVar("lang", default="fr")


async def later(value, delay):
    await asyncio.sleep(delay)
    return value


async def until(pred, t=2.0):
    async with asyncio.timeout(t):
        while not pred():
            await asyncio.sleep(0.005)


def turn(asr, delay=5.0, parts=(), **data):
    data.setdefault("text", "")
    if parts:
        data["parts"] = [NS(result=p) for p in parts]
    return Turn(data, asr, asyncio.get_running_loop().time() + delay)


class SettleTest(unittest.IsolatedAsyncioTestCase):
    async def test_result(self):
        task = asyncio.create_task(later("bonjour", 0.01))
        deadline = asyncio.get_running_loop().time() + 1
        self.assertEqual(await settle(task, deadline), "bonjour")

    async def test_deadline_returns_none_and_leaves_the_task_to_its_owner(self):
        task = asyncio.create_task(later("tard", 5))
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        self.assertIsNone(await settle(task, t0 + 0.05))
        self.assertLess(loop.time() - t0, 0.5)
        self.assertFalse(task.done())
        task.cancel()

    async def test_finished_result_survives_a_past_deadline(self):
        task = asyncio.create_task(later("prêt", 0))
        await asyncio.sleep(0.01)
        self.assertEqual(await settle(task, 0.0), "prêt")

    async def test_recognizer_error_or_cancel_is_none(self):
        async def boom():
            raise ConnectionResetError

        failed = asyncio.create_task(boom())
        cancelled = asyncio.create_task(later("x", 5))
        cancelled.cancel()
        deadline = asyncio.get_running_loop().time() + 1
        self.assertIsNone(await settle(failed, deadline))
        self.assertIsNone(await settle(cancelled, deadline))

    async def test_cancelling_the_caller_propagates(self):
        task = asyncio.create_task(later("x", 5))
        waiter = asyncio.create_task(settle(task, asyncio.get_running_loop().time() + 5))
        await asyncio.sleep(0.01)
        waiter.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await waiter
        self.assertFalse(task.done())
        task.cancel()


class TurnQueueTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.order, self.langs, self.flags = [], [], []
        self.gate = asyncio.Event()
        self.gate.set()
        self.q = TurnQueue(self.handle, self.gate, size=3, changed=self.changed)
        self.q.start()

    async def asyncTearDown(self):
        await self.q.stop()

    async def handle(self, t):
        self.order.append(await settle(t.asr, t.deadline))
        self.langs.append(LANG.get())

    def changed(self):
        self.flags.append(self.q.recognizing)

    async def settled(self):
        await until(lambda: not self.q.waiting)

    async def test_spoken_order_wins_over_recognition_speed(self):
        slow = asyncio.create_task(later("ouvre le fichier", 0.15))
        fast = asyncio.create_task(later("stop", 0.01))
        self.assertTrue(self.q.hand_over(turn(slow)))
        self.assertTrue(self.q.hand_over(turn(fast)))
        await self.settled()
        self.assertEqual(self.order, ["ouvre le fichier", "stop"])

    async def test_reader_keeps_draining_while_the_final_runs(self):
        # Avec l'ancien comportement (await dans le lecteur), browser() échoue
        # par TimeoutError, comme Channel.attach en production.
        pipe = asyncio.Queue(24)  # Channel.pipe, 24 trames ≈ 0,77 s
        asr = asyncio.create_task(later("long", 0.6))

        async def browser():  # put() sous délai : 3 s en production
            for _ in range(100):
                async with asyncio.timeout(0.1):
                    await pipe.put(b"\0" * 1024)
                await asyncio.sleep(0.002)

        async def reader():  # Room.live → listener.frame → mic("utterance")
            for n in range(100):
                await pipe.get()
                if n == 5:
                    self.q.hand_over(turn(asr))

        await asyncio.gather(browser(), reader())
        self.assertFalse(asr.done())  # tout a été lu pendant la reconnaissance
        await self.settled()
        self.assertEqual(self.order, ["long"])

    async def test_gate_never_opens_between_the_end_of_speech_and_its_turn(self):
        asr = asyncio.create_task(later("oui", 0.05))
        self.q.hear(True)
        player = asyncio.create_task(self.gate.wait())  # Room.player
        await asyncio.sleep(0)
        self.assertTrue(self.q.hand_over(turn(asr)))
        await asyncio.sleep(0.01)
        self.assertFalse(player.done())
        await self.settled()
        await asyncio.wait_for(player, 1)
        self.assertFalse(self.flags[-1])

    async def test_next_utterance_keeps_the_player_paused(self):
        first = asyncio.create_task(later("un", 0.03))
        self.q.hear(True)
        self.q.hand_over(turn(first))
        self.q.hear(True)  # la personne reprend aussitôt
        await asyncio.sleep(0.08)
        self.assertEqual(self.order, ["un"])
        self.assertEqual(self.q.waiting, 0)
        self.assertFalse(self.gate.is_set())  # l'ancien finally l'aurait levé
        self.q.hear(False)  # lost, ignored ou detach
        self.assertTrue(self.gate.is_set())

    async def test_head_of_line_wait_is_the_latest_deadline_not_the_sum(self):
        stuck = [asyncio.create_task(later(i, 10)) for i in range(3)]
        # Use the same absolute deadline. Only the first unresolved turn
        # can sleep. Do not rely on the CI machine meeting a timing margin.
        deadline = asyncio.get_running_loop().time() + 0.1
        pending = [Turn({}, task, deadline) for task in stuck]
        with mock.patch.object(asyncio, "wait", wraps=asyncio.wait) as waits:
            for one in pending:
                self.q.hand_over(one)
            await self.settled()
        self.assertLessEqual(waits.await_count, 1)
        self.assertEqual(self.order, [None, None, None])
        await asyncio.gather(*stuck, return_exceptions=True)
        self.assertTrue(all(t.cancelled() for t in stuck))

    async def test_unsettled_parts_are_cancelled_with_their_turn(self):
        part = asyncio.create_task(later("début", 10))
        self.q.hand_over(turn(asyncio.create_task(later("fin", 0)), parts=[part]))
        await self.settled()
        await asyncio.gather(part, return_exceptions=True)
        self.assertTrue(part.cancelled())

    async def test_turn_keeps_the_context_of_its_utterance(self):
        LANG.set("en")
        self.q.hand_over(turn(asyncio.create_task(later("hello", 0.03))))
        LANG.set("fr")
        await self.settled()
        self.assertEqual(self.langs, ["en"])

    async def test_stop_cancels_the_current_and_queued_recognitions(self):
        asrs = [asyncio.create_task(later(i, 5)) for i in range(3)]
        for task in asrs[:2]:
            self.q.hand_over(turn(task))
        await asyncio.sleep(0.01)
        await self.q.stop()
        self.assertFalse(self.q.hand_over(turn(asrs[2])))
        await asyncio.gather(*asrs, return_exceptions=True)
        self.assertTrue(all(t.cancelled() for t in asrs))
        self.assertEqual((self.q.waiting, self.order), (0, []))
        self.assertTrue(self.gate.is_set())


class BoundsTest(unittest.IsolatedAsyncioTestCase):
    async def test_at_most_size_turns_then_refused_and_cancelled(self):
        hold = asyncio.Event()

        async def stuck(t):
            await hold.wait()

        q = TurnQueue(stuck, asyncio.Event(), size=2)
        q.start()
        asrs = [asyncio.create_task(later(i, 5)) for i in range(3)]
        self.assertTrue(q.hand_over(turn(asrs[0])))
        self.assertTrue(q.hand_over(turn(asrs[1])))
        self.assertFalse(q.hand_over(turn(asrs[2])))
        self.assertEqual(q.waiting, 2)
        await asyncio.gather(asrs[2], return_exceptions=True)
        self.assertTrue(asrs[2].cancelled())
        self.assertFalse(asrs[0].done())
        hold.set()
        await until(lambda: not q.waiting)
        await q.stop()

    async def test_a_failing_turn_does_not_stop_the_next_one(self):
        seen = []

        async def handle(t):
            if t.data["text"] == "boom":
                raise ValueError("bogue")
            seen.append(t.data["text"])

        q = TurnQueue(handle, asyncio.Event())
        q.start()
        for text in ("boom", "suite"):
            q.hand_over(turn(asyncio.create_task(later(text, 0)), text=text))
        await until(lambda: not q.waiting)
        self.assertEqual(seen, ["suite"])
        await q.stop()


if __name__ == "__main__":
    unittest.main()

"""Verify lifecycle boundaries without a running model or a microphone."""

import asyncio
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
with mock.patch.object(sys, "path", [str(ROOT), *sys.path]), mock.patch.dict(sys.modules):
    import warmup


class Preheat(unittest.IsolatedAsyncioTestCase):
    def test_auxiliary_calls_do_not_mask_or_impersonate_worker(self):
        full = dict(call=3, http=200, input_effort="high", text_ms=50, tools=["parole_mode", "read"])
        title = dict(full, call=4, tools=[])
        self.assertIs(warmup.worker_response([full, title], 2), full)
        self.assertIsNone(warmup.worker_response([full, title], 3))
        for bad in (dict(full, tools=["read"]), dict(full, http=503), dict(full, input_effort="low")):
            self.assertIsNone(warmup.worker_response([bad], 2))

    async def test_cancel_during_preparation_joins_outstanding_work(self):
        started, stopped, released = (asyncio.Event() for _ in range(3))

        async def running():
            try:
                started.set()
                await asyncio.Future()
            finally:
                await asyncio.sleep(0)
                released.set()

        work = asyncio.create_task(
            warmup.prepare_until_stopped(warmup.checks((81, running())), stopped)
        )
        await asyncio.wait_for(started.wait(), 1)
        stopped.set()
        self.assertFalse(await asyncio.wait_for(work, 1))
        self.assertTrue(released.is_set())

    async def test_failed_warmup_does_not_leave_other_checks_running(self):
        released = asyncio.Event()

        async def starting():
            try:
                await asyncio.Future()
            finally:
                released.set()

        async def failed():
            raise ValueError("private content")

        with self.assertRaises(warmup.CheckFailed) as err:
            await asyncio.wait_for(warmup.checks((81, starting()), (82, failed())), 1)
        self.assertEqual(err.exception.code, 82)
        self.assertEqual(str(err.exception), "warm_audio")
        self.assertTrue(released.is_set())

    async def test_ready_and_unexpected_failure(self):
        self.assertTrue(
            await warmup.prepare_until_stopped(
                warmup.checks((81, asyncio.sleep(0))), asyncio.Event()
            )
        )
        with self.assertRaisesRegex(RuntimeError, "opening real room"):

            async def fail():
                raise RuntimeError("opening real room")

            await warmup.prepare_until_stopped(fail(), asyncio.Event())

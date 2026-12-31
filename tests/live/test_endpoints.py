"""Drive endpoint decisions while a previous recognition is slow."""

import asyncio
import sys
import unittest
from unittest import mock
from pathlib import Path
from types import SimpleNamespace as NS


root = Path(__file__).resolve().parents[2] / "servers/live"
with (
    mock.patch.object(sys, "path", [str(root), *sys.path]),
    mock.patch.dict(
        sys.modules,
        {
            "numpy": mock.Mock(),
            "turn": NS(),
            "asr": NS(Vad=lambda: lambda _: 0.0, Tiny=None),
        },
    ),
):
    sys.modules.pop("voiceaudio", None)
    import voiceaudio as audio


class Endpoints(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        audio.np.frombuffer.return_value.astype.return_value = 0.0
        self.event = mock.AsyncMock()
        self.listener = l = audio.Listener(self.event)
        l.active = True
        l.decided = l.audible = True
        l.said = 42
        l.tail = 16
        l.wait = 18
        l.draft = mock.AsyncMock()
        l.segment = mock.AsyncMock()
        l.finish = mock.AsyncMock()
        l.estimate = asyncio.get_running_loop().create_future()

    async def test_slow_decoder_does_not_merge_new_sentence(self):
        l = self.listener
        l.parts = [NS(result=asyncio.get_running_loop().create_future())]
        await l.frame(b"", False)
        l.finish.assert_not_awaited()
        await l.frame(b"", False)
        l.finish.assert_awaited_once()
        self.assertFalse(l.estimate.done())
        self.assertFalse(l.parts[0].result.done())

    async def test_continuation_during_a_short_pause_stays_in_command(self):
        l = self.listener
        await l.frame(b"", False)
        l.vad = lambda _: 0.9
        await l.frame(b"", False)
        self.event.assert_awaited_once_with("resumed")
        self.assertEqual(l.tail, 0)
        self.assertFalse(l.decided)
        self.assertIsNone(l.estimate)
        l.finish.assert_not_awaited()

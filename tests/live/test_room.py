"""Run the real Live socket loop using fake audio and no OpenCode process."""

import asyncio
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
TYPES = NS(TEXT=1, BINARY=2)
with (
    mock.patch.object(sys, "path", [str(ROOT), *sys.path]),
    mock.patch.dict(sys.modules),
):
    for name in ("live", "recognition", "segments", "turnqueue"):
        sys.modules.pop(name, None)
    import speechlang as sl
    from playback import Playback

    for name in "asr turn cues hints synth quick spoken quickmic numpy".split():
        sys.modules[name] = NS()
    sys.modules.update(
        voiceaudio=NS(
            Listener=lambda _: NS(clear=mock.AsyncMock()),
            norm=sl.normalized,
            on_audio=None,
        ),
        voiceagent=NS(Agent=None, ms=lambda t: round((time.monotonic() - t) * 1000)),
        conduct=NS(Conduct=object),
        narration=NS(clean=str, split=None),
        aiohttp=NS(web=None, WSMsgType=TYPES, ClientSession=None, TCPConnector=None),
    )
    import live


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False

    def send(self, data):
        kind = TYPES.BINARY if isinstance(data, bytes) else TYPES.TEXT
        self.incoming.put_nowait(NS(data=data, type=kind))

    async def send_json(self, d):
        self.sent.append(d)

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.incoming.get()

    async def close(self):
        self.closed = True


class Room(live.Room):
    def setup(self):
        self.recognizing = False
        self.cues = NS(pulse=mock.AsyncMock(), forget=lambda: None)
        self.mem = NS(close=mock.AsyncMock())
        self.playback = Playback()
        self.end_controls = mock.AsyncMock()
        self.cancel_job = mock.AsyncMock(return_value="Stopped")
        self.submit = mock.AsyncMock()
        self.frame_calls = []

    async def run_agent(self):
        await asyncio.Event().wait()


async def wait_for(pred):
    async with asyncio.timeout(3):
        while not pred():
            await asyncio.sleep(0.002)


class SocketTurns(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.socket = Socket()
        self.choose = mock.Mock(return_value=False)
        self.room = Room(
            NS(approvals=NS(choose=self.choose, reject_open=mock.Mock())), None, self.socket
        )
        self.worker = asyncio.create_task(self.room.live())
        self.addAsyncCleanup(self.finish)
        await wait_for(lambda: self.socket.sent)

    async def finish(self):
        if not self.worker.done():
            self.socket.send("bye")
        await asyncio.wait_for(self.worker, 3)
        self.assertTrue(self.socket.closed)

    async def complete(self, text, **kw):
        q = self.room
        await q.mic("speech", play=False)
        q.guess = asyncio.create_task(text)
        await q.mic("utterance", text="draft", metrics={"speech": 612}, during=False, **kw)

    async def test_a_status_question_has_audio_during_the_tool_after_a_spoken_preamble(self):
        room = self.room
        room.talking = lambda sid: sid == 3
        room.cancel = 0
        room.job = job = NS(
            running=True,
            spoke=True,
            phase="running",
            current={"id": "shell"},
            state=lambda: "Running",
            cancel=0,
        )
        room.progress = {3: (job, "Running")}
        self.assertTrue(room.fresh("progress", 3))
        self.assertFalse(room.fresh("pulse", 3))
        # Neither an older status nor a stale utterance may cover the answer.
        job.current.clear()
        job.phase = "visible"
        self.assertFalse(room.fresh("progress", 3))

    async def test_speech_resuming_while_audio_wakes_keeps_the_speaker_quiet(self):
        q = self.room
        q.talking = lambda sid: True
        q.fresh = lambda *args: True
        q.endpoints = {}
        self.socket.send_bytes = mock.AsyncMock()

        async def synthesize(*args):
            q.finals.hear(True)
            return b"sound"

        with mock.patch.object(live, "speak", side_effect=synthesize) as synth:
            q.play.put_nowait((q.epoch, 1, "Hello", time.monotonic(), "answer"))
            await wait_for(lambda: synth.await_count == 1 and not q.audio_allowed.is_set())
            q.finals.hear(False)
            q.finals.hear(True)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            self.socket.send_bytes.assert_not_awaited()
            self.assertFalse(any(x["k"] == "sound" for x in self.socket.sent))
            q.finals.hear(False)
            await wait_for(lambda: self.socket.send_bytes.await_count == 1)
            self.socket.send_bytes.assert_awaited_once_with(b"sound")

    async def test_question_audio_waits_for_a_silence_request_in_triage(self):
        q = self.room
        request, release = asyncio.Event(), asyncio.Event()
        q.talking = lambda sid: True
        q.fresh = lambda *args: True
        q.endpoints = {}
        self.socket.send_bytes = mock.AsyncMock()

        async def route(*args):
            q.play.put_nowait((q.epoch, 1, "Which one?", time.monotonic(), "answer"))
            request.set()
            await release.wait()
            await q.cut()

        with mock.patch.object(live, "speak", mock.AsyncMock(return_value=b"sound")):
            q.submit.side_effect = route
            q.inbound.put_nowait(("Please go quiet", {}))
            await asyncio.wait_for(request.wait(), 1)
            await wait_for(lambda: q.play.empty())
            for _ in range(10):
                await asyncio.sleep(0)
            release.set()
            await asyncio.wait_for(q.inbound.join(), 1)
            self.socket.send_bytes.assert_not_awaited()
            q.play.put_nowait((q.epoch, 2, "Ready", time.monotonic(), "answer"))
            await wait_for(lambda: self.socket.send_bytes.await_count == 1)

    async def test_unknown_text_control_does_not_end_the_session(self):
        self.socket.send("extra-screen-notification")
        self.socket.send("playing")
        await wait_for(lambda: self.worker.done() or self.room.speaking)
        self.assertFalse(self.worker.done())
        self.assertTrue(self.room.speaking)

    async def test_the_mic_switch_drops_a_cut_sentence_and_learns_no_silence(self):
        # the page's switch: a sentence it cut is never sent half said, and its silent frames reach no detector
        frames = []

        async def frame(data, playing):
            frames.append(data)

        self.room.listener.frame = frame
        self.room.listener.clear = mock.AsyncMock()
        self.socket.send(b"\x01" * 1024)
        await wait_for(lambda: len(frames) == 1)
        await self.room.mic("speech", play=False)   # a sentence begins: the turn holds Live's speech
        self.room.listener.active = True
        self.socket.send("mic:off")
        await wait_for(lambda: self.room.mic_off)
        self.room.listener.clear.assert_awaited_once()
        # its turn freed, as a detach frees it: Live may speak again, and the page clears the draft
        self.assertFalse(self.room.finals.hearing)
        self.assertEqual(self.socket.sent[-1]["k"], "ignored")
        self.assertIs(self.socket.sent[-1].get("listening"), False)
        self.socket.send(b"\x00" * 1024)
        self.socket.send("mic:on")
        await wait_for(lambda: not self.room.mic_off)
        self.socket.send(b"\x02" * 1024)
        await wait_for(lambda: len(frames) == 2)
        self.assertEqual(frames, [b"\x01" * 1024, b"\x02" * 1024])

    async def test_the_page_timing_reaches_the_room(self):
        # the log itself is written by Conduct.note_timing (tests/live/test_address.py): here, the message routes to it
        self.room.note_timing = mock.Mock()
        self.socket.send("timing:7:1830:240")
        await wait_for(lambda: self.room.note_timing.called)
        self.room.note_timing.assert_called_once_with(7, 1830, 240, None)
        self.socket.send("timing:8:420:150:echo")      # the page names what sounded first
        await wait_for(lambda: self.room.note_timing.call_count == 2)
        self.room.note_timing.assert_called_with(8, 420, 150, "echo")
        self.socket.send("timing:7:not-a-number")      # anything else is ignored, the session goes on
        self.socket.send("playing")
        await wait_for(lambda: self.room.speaking)
        self.assertFalse(self.worker.done())

    async def test_the_test_trace_keeps_the_events_only_while_asked(self):
        import json, os, stat, tempfile

        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"ALZEO_LIVE_HOME": home}):
            trace = Path(home) / "trace.jsonl"
            self.socket.send("playing")
            await wait_for(lambda: self.room.speaking)
            self.assertFalse(trace.exists())                  # no trace.on: nothing written
            (Path(home) / "trace.on").touch()
            self.room.note_timing = mock.Mock()   # the real one is Conduct's (tests/live/test_address.py)
            self.socket.send("timing:9:400:120:echo")
            await wait_for(lambda: self.room.note_timing.called)
            await self.room.say("sound", id=9, tag="echo", tts=120, total=400, audio=b"\x00" * 64)
            await self.room.mic("partial", text="Crée un fichier", pcm=b"\x01" * 64)
            rows = [json.loads(line) for line in trace.read_text().splitlines()]
            self.assertEqual([(r["dir"], r.get("k"), r.get("m")) for r in rows][-4:],
                             [("in", None, "timing:9:400:120:echo"), ("out", "sound", None), ("mic", "partial", None),
                              ("out", "partial", None)])
            self.assertEqual(rows[-3]["tag"], "echo")
            self.assertEqual(rows[-2]["text"], "Crée un fichier")
            self.assertFalse(any("audio" in r or "pcm" in r for r in rows))   # never the sound itself
            self.assertEqual(stat.S_IMODE(trace.stat().st_mode), 0o600)
            (Path(home) / "trace.on").unlink()
            before = trace.read_text()
            await self.room.say("sound", id=10, tag="answer")
            self.assertEqual(trace.read_text(), before)      # turned off mid-session: nothing more
            # on again: a task that fails with nobody awaiting it, and a logged error, are in the trace
            (Path(home) / "trace.on").touch()
            loop = asyncio.get_running_loop()
            with mock.patch.object(loop, "default_exception_handler"):
                live.trace_exception(loop, {"message": "Task exception was never retrieved", "exception": KeyError("fr")})
            live.TraceErrors(live.logging.WARNING).handle(live.logging.makeLogRecord(
                {"levelname": "ERROR", "levelno": 40, "msg": "agent stream broke"}))
            tail = [json.loads(line) for line in trace.read_text().splitlines()][-2:]
            self.assertEqual([r["dir"] for r in tail], ["crash", "log"])
            self.assertIn("KeyError: 'fr'", tail[0]["text"])
            self.assertEqual((tail[1]["level"], tail[1]["text"]), ("ERROR", "agent stream broke"))
        self.assertFalse(self.worker.done())

    async def test_confirmation_and_audio_controls_during_slow_final(self):
        ready = asyncio.Event()

        async def first():
            await ready.wait()
            return "one"

        await self.complete(first())
        await self.complete(asyncio.sleep(0, result="two"))
        self.room.stamps[9] = "answer"
        self.socket.send("heard:9")
        self.socket.send("played:123")
        self.socket.send("permit:per_test:reject")
        self.choose.side_effect = lambda v: v.startswith("permit:")
        await wait_for(lambda: self.choose.call_count >= 3)
        self.assertNotIn(9, self.room.stamps)
        self.assertGreater(self.room.echo_frames, 0)
        self.assertTrue(self.room.recognizing)
        self.assertFalse(self.room.audio_allowed.is_set())
        self.room.submit.assert_not_awaited()
        ready.set()
        await wait_for(lambda: self.room.submit.await_count == 2)
        self.assertEqual([x.args[0] for x in self.room.submit.await_args_list], ["one", "two"])
        self.assertTrue(self.room.audio_allowed.is_set())

    async def test_late_noise_does_not_resume_playback_during_the_next_phrase(self):
        q = self.room
        release = asyncio.get_running_loop().create_future()
        await self.complete(asyncio.wait_for(release, 2))
        await q.mic("speech", play=False)
        await q.mic("partial", text="New request")
        release.set_result("")
        await wait_for(lambda: not q.finals.waiting)
        self.assertEqual(self.socket.sent[-1]["k"], "ignored")
        self.assertIs(self.socket.sent[-1].get("listening"), True)
        self.assertFalse(q.audio_allowed.is_set())
        q.guess = asyncio.create_task(asyncio.sleep(0, result=""))
        await q.mic("utterance", text="", metrics={"speech": 352}, during=False)
        await wait_for(lambda: not q.finals.waiting)
        self.assertIs(self.socket.sent[-1].get("listening"), False)
        self.assertTrue(q.audio_allowed.is_set())

    async def test_interrupt_discards_unconfirmed_work(self):
        await self.complete(asyncio.Event().wait())
        self.socket.send("cancel-and-close")
        await asyncio.wait_for(self.worker, 2)
        self.room.cancel_job.assert_awaited_once()
        self.room.ag.approvals.reject_open.assert_called_once()
        self.room.submit.assert_not_awaited()
        self.assertEqual(self.room.finals.waiting, 0)

    async def test_lost_segment_never_promotes_a_suffix(self):
        failed = asyncio.get_running_loop().create_future()
        failed.set_exception(ValueError())
        await self.complete(
            asyncio.sleep(0, result="the rest"), parts=[live.segments.Part(123, failed)]
        )
        await self.complete(asyncio.sleep(0, result="ok"))
        await wait_for(lambda: self.room.submit.await_count)
        self.assertEqual(self.room.submit.await_args.args[0], "ok")
        self.assertTrue(any(x["k"] == "ignored" for x in self.socket.sent))

    async def test_short_turn_uses_a_second_audio_decode_only_for_an_unconfirmed_foreign_word(self):
        q = self.room
        signal = object()
        pad = mock.Mock(return_value="padded")
        retry = mock.AsyncMock(side_effect=["Oui !", "non", None, "Oui."])
        with (
            sl.use("ff_siwis"),
            mock.patch.object(live.np, "pad", pad, create=True),
            mock.patch.object(live.quickmic, "transcribe", retry, create=True),
        ):
            for draft, result, duration in [
                ("oui", "嗯。", 448),  # confirmed
                ("oui", "嗯。", 512),  # disagrees
                ("oui", "嗯。", 384),  # incomplete
                ("", "嗯。", 352),  # no second source
                ("ok", "嗯。", 128),  # too short
                ("euh", "", 512),  # no speech is final
                ("oui", "嗯。", 416),  # confirmed
                ("oui", None, 448),  # malformed
                ("oui", "", 2300),  # too long
                ("bonjour", "Bonjour.", 640),  # unambiguous
            ]:
                q.guess = asyncio.create_task(asyncio.sleep(0, result=result))
                await q.mic(
                    "utterance", text=draft, during=False, metrics={"speech": duration}, pcm=signal
                )
                await wait_for(lambda: not q.finals.waiting)
            await wait_for(lambda: q.submit.await_count >= 3)
            self.assertEqual(
                [x.args[0] for x in q.submit.await_args_list], ["Oui !", "Oui.", "Bonjour."]
            )
            self.assertEqual(sum(m["k"] == "note" for m in self.socket.sent), 3)
            self.assertEqual(pad.call_count, 4)
            pad.assert_called_with(signal, 2560)
            self.assertEqual(retry.await_count, 4)
            retry.assert_awaited_with("padded", "", live.decode_asr)

    async def test_short_turn_retry_never_brings_back_an_echo(self):
        q = self.room
        q.lastspoken = ["bonjour"]
        q.guess = asyncio.create_task(asyncio.sleep(0, result="嗯。"))
        with (
            sl.use("ff_siwis"),
            mock.patch.object(live.np, "pad", return_value=None, create=True),
            mock.patch.object(
                live.quickmic, "transcribe", mock.AsyncMock(return_value="Bonjour."), create=True
            ),
        ):
            await q.mic(
                "utterance", text="Bonjour", during=True, metrics={"speech": 550}, pcm=object()
            )
            await wait_for(lambda: not q.finals.waiting)
            q.submit.assert_not_awaited()
            live.quickmic.transcribe.assert_awaited_once()

    async def test_cut_protects_the_speaker_tail_but_keeps_new_speech(self):
        q = self.room
        q.speaking = True
        q.lastspoken = ["No tool is running."]
        await q.cut(preserve=True)
        self.assertFalse(q.speaking)
        self.assertGreater(q.echo_frames, 0)
        for text in ("No tool is running.", "No, read it again."):
            q.guess = asyncio.create_task(asyncio.sleep(0, result=text))
            await q.mic("utterance", text=text, during=True, metrics={"speech": 850})
        await wait_for(lambda: q.submit.await_count)
        q.submit.assert_awaited_once()
        self.assertEqual(q.submit.await_args.args[0], "No, read it again.")

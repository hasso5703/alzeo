from pathlib import Path
import asyncio as a, sys, os, time, io, wave, re, signal, contextlib, logging, json
from aiohttp import web, WSMsgType, ClientSession
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2] / "dashboard"))
from voiceaudio import Listener, norm, on_audio
from recognition import decode_asr, is_echo, unconfirmed_noise
from turnqueue import Turn, TurnQueue, settle
from voiceagent import Agent, ms
import asr, turn, cues, synth, quick, quickmic
import speechlang as sl
import segments
import warmup
from speechlang import tr
from aiohttp import TCPConnector
from conduct import Conduct
import address
from narration import clean, split

HERE = Path(__file__).resolve().parent


async def speak(h, txt):
    return await synth.synth(synth.SOCKET, txt)


async def preheat(agent, h):
    t = time.monotonic()

    async def warm_mic():
        with wave.open(io.BytesIO(await speak(h, "Bonjour, je suis ici."))) as src:
            if (src.getframerate(), src.getnchannels(), src.getsampwidth()) != (
                24000,
                1,
                2,
            ):
                raise RuntimeError("warm audio")
            y = np.frombuffer(src.readframes(src.getnframes()), "<i2").astype("f") / 32768
        x = np.interp(np.arange(0, len(y), 1.5), np.arange(len(y)), y).astype("f")
        v = asr.Vad()
        for i in range(0, len(x) - 511, 512):
            v(x[i : i + 512])
        d = asr.Tiny()
        await on_audio(d.feed, x)
        await on_audio(d.end)
        await on_audio(turn.score, x)
        # No draft here. A verifier that merely echoed a partial transcript
        # must not pass the audio round trip.
        fast = await quickmic.transcribe(x, "", decode_asr)
        if "bonjour" not in norm(fast or ""):
            raise RuntimeError("ASR verification")

    async def warm_agent():
        await agent.start()
        for i in range(3):
            agent.language = "en" if i == 0 else "fr"
            await agent.new()
            since = agent.calls
            got = []

            async def collect(k, v, parts=got):
                if k == "part":
                    parts.append(v)

            with sl.use("af_heart" if i == 0 else "ff_siwis"):
                await agent.ask(
                    "Only say hello. Do not use any tool."
                    if i == 0
                    else "Réponds uniquement bonjour sans utiliser d’outil.",
                    collect,
                )
            report = warmup.worker_response(agent.trace, since)
            if not got or report is None:
                raise RuntimeError("agent")
            print(
                "warm",
                i,
                report.get("tokens"),
                report.get("cached"),
                report.get("text_ms"),
                flush=True,
            )
            await agent.rpc(agent.sess, method="DELETE")
            agent.sess = None

    async def warm_side():
        ready = await quick.decider.warm(h)
        if not ready:
            raise RuntimeError("Voice decisions unavailable")
        if ready:
            import router

            await cues.allow_audio(h, "Read the project notes and summarize them.")
            for who, text in [
                ("af_heart", "How does the voice assistant work?"),
                ("ff_siwis", "Qui te parle et quel est ton rôle ?"),
            ]:
                with sl.use(who):
                    label, _ = await router.route(h, text, [], router.IDLE)
                    await router.answer(h, *router.prompt(sl.lang(), [], router.IDLE, text),
                                        label if label in router.SAYS else "TALK")
        print("fast choice", ready, flush=True)

    await warmup.checks(
        (81, warm_agent()),
        (82, warm_mic()),
        (82, cues.prepare(speak, h)),
        (83, warm_side()),
    )
    # Only open the selected work directory after all synthetic checks.
    # No automatic retry from this point on.
    agent.warming = False
    agent.language = sl.VOICES[os.environ["ALZEO_LIVE_VOICE"]]
    await agent.new()
    if await agent.rpc(agent.sess + "/message"):
        raise RuntimeError("history")
    print("synthesis ready", flush=True)
    print("warm ready", ms(t), flush=True)


def trace(**row):
    """The test trace, while the Live home holds trace.on: every event with its time, to see what happens when. It is
    the person's own record, next to the history, and never holds audio or a key."""
    home = os.environ.get("ALZEO_LIVE_HOME")
    if not home or not os.path.exists(os.path.join(home, "trace.on")):
        return
    with contextlib.suppress(Exception):
        path = os.path.join(home, "trace.jsonl")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as out:
            out.write(json.dumps({"t": round(time.time(), 3), **row}, ensure_ascii=False, default=str) + "\n")
            if out.tell() > 32 << 20:
                os.replace(path, path + ".1")


class TraceErrors(logging.Handler):
    """The dialog worker's stderr goes nowhere: while the trace is on, its warnings and errors are written to it."""

    def emit(self, record):
        with contextlib.suppress(Exception):
            trace(dir="log", level=record.levelname, text=self.format(record)[-4000:])


def trace_exception(loop, context):
    """A task that failed with nobody awaiting it: written to the trace, then reported as asyncio does."""
    error = context.get("exception")
    text = context.get("message", "")
    if error is not None:
        import traceback

        text += "\n" + "".join(traceback.format_exception(error))[-4000:]
    trace(dir="crash", text=text)
    loop.default_exception_handler(context)


# what the test trace keeps of an event: never audio, a key or a file's content
TRACED = {"id", "text", "draft", "role", "tag", "serial", "tts", "total", "listening", "stats", "piece", "running",
          "queued", "voice", "value", "name", "label", "ref", "ok", "code", "state", "busy", "unconfirmed", "play",
          "during", "dropped", "metrics", "left", "reason", "replaces"}


class Room(Conduct):
    split = staticmethod(split)

    def __init__(self, ag, h, ws):
        self.ag = ag
        self.h = h
        self.ws = ws
        self.setup()
        ag.screen = self
        self.admitting = False
        self.listener = Listener(self.mic)
        self.pending = a.Queue(maxsize=8)
        self.play = a.Queue()
        self.want = True
        self.speaking = False
        self.mic_off = False  # the person's mic switch, as the page says it after each attach
        self.echo_until = 0
        self.busy = False
        self.seq = 0
        self.epoch = 0
        self.cancel = 0
        self.asr_tasks = set()
        self.guess = None
        self.lastspoken = []
        self.last = 0
        self.modechange = False
        self.stamps = {}
        self.audio_serial = 0
        self.audio_at = 0
        self.inbound = None
        self.task = None
        self.dead = False
        self.audio_allowed = a.Event()
        self.audio_allowed.set()
        self.finals = TurnQueue(self.settle_turn, self.audio_allowed, changed=self.sync_recognizing)
        self.echo_frames = 0

    def trace_row(self, **row):
        trace(**row)

    async def say(self, k, **data):
        kept = {x: (v[:240] if isinstance(v, str) else v) for x, v in data.items() if x in TRACED}
        if k == "permission":
            kept.pop("text", None)  # the request itself (a file's content, a command): shown on screen, never kept
        self.trace_row(dir="out", k=k, **kept)
        if not self.dead:
            with contextlib.suppress(ConnectionError):
                # A late result for a cough must not clear the following
                # phrase or resume the speaker while that phrase is decoded.
                if k == "ignored":
                    data["listening"] = self.finals.hearing or self.finals.waiting > 1
                await self.ws.send_json(dict(k=k, **data))

    def dropguess(self):
        # An obsolete request must never occupy a slot needed by the last
        # words of a turn. Closing its response cancels upstream decoding.
        g = self.guess
        self.guess = None
        if g is not None and not g.done():
            self.asr_tasks.discard(g)
            g.cancel()

    def start_asr(self, pcm, draft=""):
        task = a.create_task(quickmic.transcribe(pcm, draft, decode_asr))
        self.asr_tasks.add(task)
        task.add_done_callback(self.asr_tasks.discard)
        return task

    def prepare_asr(self, pcm, draft=""):
        self.dropguess()
        self.guess = self.start_asr(pcm, draft)

    def sync_recognizing(self):
        self.recognizing = self.finals.recognizing

    def release_mic(self):
        self.finals.hear(False)

    async def cut(self, preserve=False):
        self.playback.interrupt(preserve and self.want)
        self.cues.forget()
        if self.stamps:
            self.last_audio = {
                "state": "interrupted",
                "clip": next(iter(self.stamps.values())),
            }
            self.stamps.clear()
        self.epoch += 1
        if self.speaking:
            # Account for the speaker tail already on its way from the
            # browser. Keep accepting a different utterance immediately.
            self.echo_frames = max(self.echo_frames, 10)
        self.speaking = False
        while not self.play.empty():
            self.play.get_nowait()
        await self.say("cut")

    async def mic(self, k, **data):
        self.trace_row(dir="mic", k=k, **{x: (v[:240] if isinstance(v, str) else v) for x, v in data.items() if x in TRACED})
        # When a user speaks, reserve the GPU for the final recognition.
        # If it was just a noise, resume from the very same audio segment.
        if k == "speech":
            self.finals.hear(True)
        elif k in ("lost", "ignored"):
            self.finals.hear(False)
        elif k == "segment":
            return self.start_asr(data["audio"], data["draft"])
        if k == "prepare":
            self.prepare_asr(data["audio"], data.get("draft", ""))
            return self.guess
        elif k == "resumed":
            self.dropguess()
        elif k == "utterance":
            await self.end_turn(data)
        elif k == "lost":
            self.dropguess()
            await self.say("ignored")
            await self.say("error", text=data["reason"])
        else:
            await self.say(k, **data)

    async def end_turn(self, data):
        # No await before the transfer. Each completed turn owns its ASR
        # and a snapshot of speech that could have echoed on the microphone.
        guess, self.guess = self.guess, None
        pcm = data.pop("pcm", None)
        if guess is None and pcm is not None:
            guess = self.start_asr(pcm)
        if guess is None:
            self.finals.hear(False)
            await self.say("ignored")
            if norm(data["text"]):
                await self.say("note", text=tr("Micro occupé. Peux-tu répéter ?"))
            return
        # A clipped word can become a filler in a tentative decode. Hold only
        # that turn's final samples, in memory, until the decision below.
        if (
            pcm is not None
            and not data.get("parts")
            and not data.get("dropped")
            and 256 <= data["metrics"]["speech"] <= 1250
            and sl.lang() in ("fr", "en")
            and norm(data["text"])
        ):
            data["retry_audio"] = pcm
        limit = min(35.0, 6.0 + data["metrics"]["speech"] / 1000.0)
        turn = Turn(
            data,
            guess,
            a.get_running_loop().time() + limit,
            spoken=tuple(self.lastspoken),
            started=time.monotonic(),
        )
        if not self.finals.hand_over(turn):
            await self.say("ignored")
            await self.say(
                "error",
                text=tr("Trop de demandes en attente. Cette phrase n’a pas été envoyée."),
            )

    async def settle_turn(self, turn):
        try:
            await self.accept(turn)
        except Exception:
            await self.say("ignored")
            await self.say("note", text=tr("Transcription non confirmée. Peux-tu répéter ?"))

    async def accept(self, turn):
        data, stats = turn.data, turn.data["metrics"]
        x = data["text"]
        dropped = data.get("dropped")
        y = None if dropped else await settle(turn.asr, turn.deadline)
        if data.get("parts") and not dropped:
            stats["segments"] = len(data["parts"]) + 1
            try:
                async with a.timeout_at(turn.deadline + 2.0):
                    y = await segments.join(data["parts"], y)
            except TimeoutError:
                y = None
        pcm = data.pop("retry_audio", None)
        if pcm is not None and y is not None and unconfirmed_noise(y, x, stats):
            # A fresh decode of the completed sound, with quiet edges and no
            # text prompt. Keep Qwen's answer only if both recognizers agree.
            started = time.monotonic()
            try:
                async with a.timeout_at(turn.deadline):
                    y = await quickmic.transcribe(np.pad(pcm, 2560), "", decode_asr)
            except TimeoutError:
                y = None
            stats["retry_ms"] = ms(started)
            if y is not None:
                if not re.search("[a-z0-9]", norm(y)):
                    y = ""
                elif norm(y) != norm(x):
                    # Recognizable speech, but no agreement. Ask instead of
                    # silently discarding an instruction or guessing its words.
                    y = None
        stats["extra"] = ms(turn.started)
        if y is None:
            await self.say("ignored")
            if norm(x) or data.get("parts") or dropped:
                await self.say("note", text=tr("Transcription non confirmée. Peux-tu répéter ?"))
            return
        if unconfirmed_noise(y, x, stats):
            await self.say("ignored")
            return
        x = y if norm(x) or stats["speech"] >= 256 else ""
        if not norm(x) or data["during"] and is_echo(x, turn.spoken):
            await self.say("ignored")
            return
        if self.inbound.full():
            await self.say("ignored")
            await self.say(
                "error",
                text=tr("Trop de demandes en attente. Cette phrase n’a pas été envoyée."),
            )
        else:
            if self.admitting and address.stop_words(x):
                await self.cut()  # a stop behind a sentence still being read: the voice stops now, the work in turn
            self.inbound.put_nowait((x, stats))

    async def admit(self):
        while True:
            x, stats = await self.inbound.get()
            self.admitting = True
            try:
                await self.submit(x, stats)
            except Exception as error:
                import traceback

                trace(dir="crash", text="submit: " + "".join(traceback.format_exception(error))[-4000:])
                await self.say(
                    "error",
                    text=tr("Je n’ai pas pu traiter ta phrase. Regarde à l’écran si elle a été prise en charge avant de la redire."),
                )
            finally:
                self.admitting = False
                self.inbound.task_done()

    def fresh(self, tag, sid):
        if tag == "milestone":
            return bool(
                self.job
                and self.job.running
                and not self.job.spoke
                and self.job.voice == sid
                and not self.form
            )
        if tag not in ("progress", "update", "pulse"):
            return True
        j, last = self.progress.get(sid, (None, None))
        return (
            j is self.job
            and j is not None
            and j.running
            # A spoken introduction to a tool can outlive that sentence.
            # An explicit status question deserves an answer during the tool.
            and (not j.spoke or (tag in ("progress", "update") and j.current))
            and self.talking(sid)
            and last == j.state()
        )

    async def refresh_progress(self, tag, sid, t):
        if tag != "progress" or not self.talking(sid):
            return
        j, old = self.progress.get(sid, (None, None))
        if (
            j is None
            or j is not self.job
            or not j.running
            or (j.spoke and not j.current)
            or j.cancel != self.cancel
        ):
            return
        line = j.state()
        if line == old:
            return
        self.progress[sid] = (j, line)
        await self.say("updated", id=sid, text=line)
        self.queue_speech(sid, line, t, "update")

    async def wait_to_speak(self):
        # A waiting task wakes on set() even if another utterance has already
        # cleared the event before it gets CPU time.
        # A question can arrive while a mute request is being classified.
        # Wait for the routing decision, never for the background job.
        while self.admitting or not self.inbound.empty() or not self.audio_allowed.is_set():
            await self.inbound.join()
            await self.audio_allowed.wait()

    async def player(self):
        while True:
            epoch, sid, txt, t, tag = await self.play.get()
            await self.wait_to_speak()
            passage = getattr(txt, "passage", None)
            if epoch != self.epoch or not self.talking(sid) or (passage and passage.obsolete):
                self.trace_row(dir="drop", id=sid, tag=tag, why="overtaken", text=str(txt)[:120])
                continue
            if not self.fresh(tag, sid):
                self.trace_row(dir="drop", id=sid, tag=tag, why="stale", text=str(txt)[:120])
                await self.refresh_progress(tag, sid, t)
                continue
            t0 = time.monotonic()
            self.synthesizing = True
            try:
                b = cues.bank()[txt] if tag == "ack" else await speak(self.h, clean(txt))

            except Exception:
                if self.want and epoch == self.epoch:
                    await self.say(
                        "error",
                        text=tr("Voix momentanément indisponible. La réponse reste à l’écran."),
                    )
                continue
            finally:
                self.synthesizing = False
            await self.wait_to_speak()
            if passage and passage.obsolete:
                continue
            if epoch == self.epoch and self.talking(sid) and not self.ws.closed:
                if not self.fresh(tag, sid):
                    await self.refresh_progress(tag, sid, t)
                    continue
                self.lastspoken = (self.lastspoken + [clean(tr(txt) if tag == "ack" else txt)])[
                    -16:
                ]
                self.audio_serial += 1
                self.audio_at = time.monotonic()
                self.playback.sent(self.audio_serial, txt)
                self.stamps[self.audio_serial] = self.lastspoken[-1][:260]
                self.stamps.pop(self.audio_serial - 32, None)
                self.trace_row(dir="speak", id=sid, tag=tag, serial=self.audio_serial, tts=ms(t0),
                               text=self.lastspoken[-1][:240])
                await self.say(
                    "sound",
                    id=sid,
                    piece=passage.token if passage else None,
                    serial=self.audio_serial,
                    tts=ms(t0),
                    total=ms(self.endpoints.get(sid, t)),
                    tag=tag,
                )
                await self.wait_to_speak()
                if (
                    epoch == self.epoch
                    and self.want
                    and not self.ws.closed
                    and not (passage and passage.obsolete)
                ):
                    await self.ws.send_bytes(b)

    async def live(self):
        self.task = a.create_task(self.run_agent())
        self.inbound = a.Queue(12)
        admission = a.create_task(self.admit())
        self.finals.start()
        pulse = a.create_task(self.cues.pulse(self))
        player = a.create_task(self.player())
        self.mic_off = False  # a page of this version says its switch right after "ready"
        await self.say("ready")
        try:
            async for m in self.ws:
                if m.type == WSMsgType.BINARY and len(m.data) == 1024:
                    playing = self.speaking or self.echo_frames > 0
                    if self.echo_frames:
                        self.echo_frames -= 1
                    # the person's mic switch is off: its silent frames keep the link, and teach the detector nothing
                    # (a long digital silence sank its noise floor, and the room after it passed for speech)
                    if not self.mic_off:
                        await self.listener.frame(m.data, playing)
                elif m.type == WSMsgType.TEXT:
                    self.trace_row(dir="in", m=m.data[:80])
                    if self.ag.approvals.choose(m.data):
                        continue
                    if m.data == "playing":
                        self.speaking = True
                    elif re.fullmatch(r"began:[0-9]{1,10}", m.data):
                        self.playback.played(int(m.data[6:]))
                    elif re.fullmatch(r"heard:[0-9]{1,10}", m.data):
                        self.playback.played(int(m.data[6:]))
                        clip = self.stamps.pop(int(m.data[6:]), None)
                        if clip:
                            self.last_audio = {
                                "state": "browser playback complete",
                                "clip": clip,
                            }
                    elif m.data == "played" or re.fullmatch(r"played:[0-9]{1,4}", m.data):
                        latency = min(int(m.data.split(":")[1]), 600) if ":" in m.data else 50
                        self.speaking = False
                        self.echo_frames = (250 + latency + 31) // 32
                        self.lastspoken = self.lastspoken[-4:]
                    elif m.data == "cancel-and-close":
                        self.want = False
                        admission.cancel()
                        await self.finals.stop()
                        await a.gather(admission, return_exceptions=True)
                        message = await self.cancel_job(self.seq, time.monotonic())
                        await self.say("ended", text=message)
                        break
                    elif re.fullmatch(r"timing:[0-9]{1,10}:[0-9]{1,6}:[0-9]{1,6}(?::[a-z]{1,12})?", m.data):
                        parts = m.data.split(":")[1:]
                        self.note_timing(int(parts[0]), int(parts[1]), int(parts[2]), parts[3] if len(parts) > 3 else None)
                    elif m.data in ("mic:off", "mic:on"):
                        self.mic_off = m.data == "mic:off"
                        if self.mic_off and self.listener.active:
                            # a sentence the switch cut is dropped, never sent half said, and its turn freed as a
                            # detach frees it: Live speaks again (it stayed silent, waiting for words to come)
                            self.dropguess()
                            self.release_mic()
                            await self.listener.clear()
                            await self.say("ignored")
                    elif m.data == "bye":
                        break
                    elif m.data == "micfail":
                        break
                    else:
                        # Ignore controls from a different page version. Only
                        # explicit end commands may retire the worker here.
                        continue
                else:
                    break
        finally:
            # A transport disconnect can still reconnect to Channel. By
            # this point the room itself can no longer receive decisions.
            self.dead = True
            self.ag.approvals.reject_open()
            admission.cancel()
            pulse.cancel()
            await self.finals.stop()
            await a.gather(admission, pulse, return_exceptions=True)
            await self.end_controls()
            self.dropguess()
            player.cancel()
            await a.gather(player, return_exceptions=True)
            await self.listener.clear()
            if not self.busy:
                self.task.cancel()
            await self.ws.close()
            await a.gather(self.task, *tuple(self.asr_tasks), return_exceptions=True)
            await self.mem.close()
            self.ag.screen = None


async def serve():
    import socket
    from types import SimpleNamespace
    from channel import Channel
    from locations import RUN, RELEASE

    os.umask(0o077)
    # Access logging would retain request context. No microphone or model
    # content belongs in a service log. The supervisor reports the failed stage.
    logging.getLogger("aiohttp.server").disabled = True
    errors = TraceErrors(logging.WARNING)
    logging.getLogger().addHandler(errors)
    a.get_running_loop().set_exception_handler(trace_exception)
    agent = Agent()
    selected = os.environ["ALZEO_LIVE_VOICE"]
    line = Channel(RELEASE.parent, selected)
    room_task = None
    runner = None
    stopped = a.Event()
    assets_ready = time.monotonic()
    h = ClientSession(connector=TCPConnector(force_close=True))
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            a.get_running_loop().add_signal_handler(sig, stopped.set)
        if not await warmup.prepare_until_stopped(preheat(agent, h), stopped):
            return
        with sl.use(selected):
            agent.language = sl.lang()
            await on_audio(asr.model, sl.lang())
            greeting = await speak(h, sl.profile().hello)
            if not cues.bank():
                await cues.prepare(speak, h)
            room = Room(agent, h, line)
            room_task = a.create_task(line.run(room))
            await a.wait_for(line.ready.wait(), 8)
            assets_ready = time.monotonic()

        async def handler(req):
            if req.query_string or req.transport.get_extra_info("socket").family != socket.AF_UNIX:
                raise web.HTTPForbidden()
            if req.path == "/stream" and req.method == "GET":
                return await line.attach(req)
            if req.path == "/greeting" and req.method == "GET":
                return web.Response(body=greeting, content_type="audio/wav")
            if req.path == "/status" and req.method == "GET":
                return web.json_response(line.snapshot())
            if req.path in ("/end", "/interrupt", "/leave") and req.method == "POST":
                if req.path == "/end" and not line.try_end():
                    if line.attaching:
                        raise web.HTTPServiceUnavailable()
                    raise web.HTTPConflict()
                await line.pipe.put(
                    SimpleNamespace(
                        type=WSMsgType.TEXT,
                        data="cancel-and-close" if req.path == "/interrupt" else "bye",
                    )
                )
                return web.json_response({"ending": True})
            raise web.HTTPNotFound()

        app = web.Application(client_max_size=4096)
        app.router.add_route("*", "/{tail:.*}", handler)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=3)
        await runner.setup()
        sock = RUN / "stream.sock"
        if sock.exists():
            raise RuntimeError("Live in use")
        await web.UnixSite(runner, str(sock)).start()
        print("listening", flush=True)
        while not stopped.is_set() and not room_task.done():
            if not line.started and not line.attaching and time.monotonic() - assets_ready > 300:
                break
            await a.sleep(0.2)
        if room_task.done():
            await room_task
    finally:
        if room_task and not room_task.done():
            room_task.cancel()
            await a.gather(room_task, return_exceptions=True)
        if runner:
            await runner.cleanup()
        await agent.close()
        await h.close()


if __name__ == "__main__":
    try:
        a.run(serve())
    except warmup.CheckFailed as error:
        sys.exit(error.code)

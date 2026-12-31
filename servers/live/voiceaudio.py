import speechlang as sl
import segments
from collections import deque
import asyncio, time, re, unicodedata
import numpy as np
from asr import Tiny, Vad
import turn
from concurrent.futures import ThreadPoolExecutor

_POOL = ThreadPoolExecutor(1, thread_name_prefix="tiny")


async def on_audio(fn, *a):
    return await asyncio.get_running_loop().run_in_executor(_POOL, fn, *a)


def words(txt):
    return re.findall(
        r"[a-z0-9]+",
        unicodedata.normalize("NFKD", txt.lower().replace("’", "'"))
        .encode("ascii", "ignore")
        .decode("ascii"),
    )


def norm(txt):
    return sl.normalized(txt)


def unfinished(txt):
    s = norm(txt)
    if sl.lang() in sl.ENDINGS:
        return bool(re.search(r"(?:^| )(?:" + sl.ENDINGS[sl.lang()] + r")$", s))
    return bool(
        re.search(
            r"\b(euh|heu|et puis|et donc|ou bien|genre|j aimerais|c est a dire|combien (?:font|fait)|est ce que|je veux que|je voudrais|parce que|est ce|donc|avec|euh ben|de la|dans le|pour que|en fait je|mais|le|la|des|du|un|une|les|ce|que|qui|je|quand|et|de|au|tu|il|sur|pour|en|a)$",
            s,
        )
    ) and s not in ("oui", "non", "ok")


def action(txt):
    if sl.lang() in sl.CANCEL:
        return "cancel" if re.fullmatch(sl.CANCEL[sl.lang()], norm(txt)) else "ask"
    s = re.sub(r"^(?:(?:non|attends|alors|stop|ok|bon|alzeo|s il te plait) )+", "", norm(txt))
    s = re.sub(r" (?:s il te plait|merci)$", "", s)
    if re.fullmatch(
        r"(?:arrete|annule|interromps|stoppe|stop|annuler|arreter) (?:la|le|cette|ce|ton|ta|l) (?:tache|travail|operation|commande|outil|execution|action|mission|processus)(?: en cours)?",
        s,
    ):
        return "cancel"
    return "ask"


class Listener:
    def __init__(self, event):
        self.event = event
        self.noise = deque(maxlen=65)
        self.reset()

    def reset(self):
        self.vad = Vad()
        self.prev = deque(maxlen=11)
        self.hit = deque(maxlen=6)
        self.active = False
        self.parts = []
        self.offset = 0
        self.chunks = []
        self.dropped = False
        self.frames = []
        self.d = None
        self.feeding = None
        self.mark = 0
        self.tail = 0
        self.estimate = None
        self.audible = False

    async def clear(self):
        for part in self.parts:
            if not part.result.done():
                part.result.cancel()
        if self.parts:
            await asyncio.gather(*(p.result for p in self.parts), return_exceptions=True)
        if self.feeding is not None:
            await asyncio.gather(self.feeding, return_exceptions=True)
        if self.d:
            await on_audio(self.d.close)
        self.reset()

    async def draft(self, force=False):
        if self.feeding is not None:
            if not force and not self.feeding.done():
                return
            self.partial = await self.feeding
            self.feeding = None
        n = len(self.frames)
        if n > self.last_feed and (force or n - self.last_feed >= 3):
            block = np.concatenate(self.frames[self.last_feed : n])
            self.last_feed = n
            # At most one feed. If the CPU is busy, the next batch includes
            # every accumulated sample. The microphone keeps draining meanwhile.
            self.feeding = asyncio.create_task(on_audio(self.d.feed, block))
            if force:
                self.partial = await self.feeding
                self.feeding = None
        if self.partial != self.tr:
            self.tr = self.partial
            if self.audible:
                await self.event("partial", text=self.tr)

    async def segment(self):
        # The ASR snapshot must be stable. A new draft may still be running,
        # but committed words are only ever appended by the streaming model.
        if len(self.frames) < segments.TARGET:
            return
        words = tuple(getattr(self.d, "words", ()))
        cut = segments.boundary(self.frames, words, self.offset)
        if not cut or self.last_feed < cut:
            return
        # A failed part invalidates the entire utterance, never its tail alone.
        if any(
            f.result.done()
            and (f.result.cancelled() or f.result.exception() is not None or not f.result.result())
            for f in self.parts
        ):
            self.dropped = True
        if not self.dropped:
            draft = segments.proposal(words, self.offset, self.offset + cut)
            x = segments.pack(self.frames[:cut], left=self.offset > 0, right=True)
            task = await self.event("segment", audio=x, draft=draft)
            if not isinstance(task, asyncio.Future):
                self.dropped = True
            else:
                self.parts.append(segments.Part(cut, task))
        self.frames = self.frames[cut:]
        self.last_feed -= cut
        self.offset += cut

    async def frame(self, raw, playing):
        a = np.frombuffer(raw, "<i2").astype("f") / 32768.0
        p = self.vad(a)
        if not self.active:
            self.prev.append(a)
            self.hit.append(p)
            if playing and p < 0.10:
                self.noise.append(float(np.mean(a * a)))
            need = 4 if playing else 3
            if (
                len(self.hit) < need
                or sum(x > (0.63 if playing else 0.48) for x in list(self.hit)[-need - 1 :]) < need
            ):
                return
            self.active = True
            self.startplay = playing
            self.mark = time.monotonic()
            # Residual loudspeaker audio can score highly as speech. Keep
            # the full ASR input even for a whisper, but don't pause on a
            # faint onset while playing. Escalate as soon as the voice rises.
            floor = sorted(self.noise)[int(0.8 * len(self.noise))] if len(self.noise) >= 16 else 0
            self.threshold = min(3.0e-5, max(4.0e-6, 5 * floor))
            self.audible = (
                not playing
                or sum(float(np.mean(f * f)) > self.threshold for f in list(self.prev)[-5:]) >= 2
            )
            if self.audible:
                await self.event("speech", play=playing)
            self.frames = list(self.prev)
            self.said = need
            self.wait = 0
            self.tr = ""
            self.d = await on_audio(Tiny) if sl.lang() == "fr" else await on_audio(Tiny, sl.lang())
            self.partial = ""
            self.last_feed = 0
            await self.draft()
            self.decided = False
            return
        self.frames.append(a)
        if p > 0.32:
            if self.estimate is not None:
                # The tentative endpoint was mid-sentence. Supersede its
                # prediction, without closing Tiny or dropping the new audio.
                self.estimate = None
                await self.event("resumed")
            if not self.audible and (not playing or float(np.mean(a * a)) > self.threshold):
                self.audible = True
                await self.event("speech", play=self.startplay)
            self.said += 1
            self.tail = 0
            self.decided = False
        else:
            self.tail += 1
        await self.draft(force=self.tail == 9)
        if not self.tail and self.estimate is None:
            await self.segment()
        # Start a tentative decode after a short quiet interval. It cannot
        # cause an action until the complete end-of-turn check below.
        if self.tail == (4 if self.said <= 128 else 6) and self.said >= 3:
            words = tuple(getattr(self.d, "words", ())) + tuple(getattr(self.d, "tail", ()))
            tail = segments.proposal(words, self.offset) if self.offset else self.tr
            self.estimate = await self.event(
                "prepare", audio=segments.pack(self.frames, left=self.offset > 0), draft=tail
            )
        if self.tail >= 9 and not self.decided:
            self.decided = True
            prob = await on_audio(turn.score, np.concatenate(self.frames[-250:]))
            self.wait = 13 if prob > 0.72 else (17 if prob > 0.38 else 23)
            if self.d.p is not None and self.d.p > 0.7:
                self.wait = min(self.wait, 14)
            if unfinished(self.tr):
                self.wait = 36
            # A brief mid-sentence pause should not create a second request.
            # Let quick, complete replies through sooner.
            if self.said < 7:
                self.wait = max(self.wait, 17)
            if self.said >= 36:
                self.wait = max(self.wait, 18 if self.said < 120 else 22)
            if prob <= 0.38 and self.said > 20:
                self.wait = max(self.wait, 30)
            if norm(self.tr) in (
                "oui",
                "non",
                "ok",
                "merci",
                "bonjour",
                "stop",
                "yes",
                "no",
                "thanks",
                "hello",
                "si",
                "hola",
                "sim",
                "ciao",
            ):
                self.wait = 14
        if self.decided and self.tail >= self.wait:
            # A slow recognizer must not decide how long a pause lasts.
            # Transfer the predictions to the ordered finalizer and start
            # listening for the next turn now.
            await self.finish()

    async def finish(self):
        if not self.active:
            return
        t = time.monotonic()
        if self.feeding is not None:
            self.partial = await self.feeding
        if self.said >= 8 and self.estimate is not None and norm(self.partial):
            # The authorized final transcript is Qwen's. Tiny is a draft,
            # finishing it twice would only add latency for a confirmed turn.
            text = self.partial
            await on_audio(self.d.close)
        else:
            if self.last_feed < len(self.frames):
                await on_audio(self.d.feed, np.concatenate(self.frames[self.last_feed :]))
            text = await on_audio(self.d.end)
        metrics = dict(
            silence=self.tail * 32,
            final=round((time.monotonic() - t) * 1000),
            speech=self.said * 32,
        )
        audio = segments.pack(self.frames, left=self.offset > 0)
        parts = self.parts
        dropped = self.dropped
        ok = self.said >= 3 and norm(text)
        during = self.startplay
        self.reset()
        await self.event(
            "utterance",
            text=text if ok else "",
            during=during,
            metrics=metrics,
            pcm=audio,
            parts=parts,
            dropped=dropped,
        )

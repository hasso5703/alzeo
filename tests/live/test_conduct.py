"""Offline tests for the live voice routing in conduct.py, in French and English.

No model, GPU, network or audio: every collaborator of Conduct is a stub.
Run with: python -m unittest tests.live.test_conduct
"""

import asyncio
import contextlib
import json
import re
import sys
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
with (
    mock.patch.object(sys, "path", [str(ROOT), *sys.path]),
    mock.patch.dict(sys.modules),
):
    import speechlang as sl

DONE = "Page prête."
PHRASES = {
    "fr": dict(
        task="Crée la page d’accueil.",
        question="Pourquoi un formulaire ?",
        answer="Parce que tu l’as demandé.",
        fix="Non, mets plutôt du bleu.",
        status="Tu en es où ?",
        mute="Continue sans le son.",
        mute_fix="Chut, et retire la date.",
        later="Ensuite, écris un résumé.",
        stop="Arrête le travail.",
        unmute="Tu peux reparler.",
        yes="oui",
        no="non",
    ),
    "en": dict(
        task="Build the home page.",
        question="Why a form?",
        answer="Because you asked for it.",
        fix="No, use blue instead.",
        status="Where are you at?",
        mute="Keep going without sound.",
        mute_fix="Quiet, and remove the date.",
        later="Afterwards, write a summary.",
        stop="Stop the work.",
        unmute="You can talk again.",
        yes="yes",
        no="no",
    ),
}
# The label the stubbed model gives each utterance (router.LETTERS); anything else is a task.
LABELS = dict(
    question="TALK",
    fix="ADD",
    status="STATUS",
    mute="MUTE",
    mute_fix="ADD",
    later="WORK",
    stop="STOP",
    unmute="UNMUTE",
)
# A sentence cut before its end, and the same sentence with its rest said next, as the model reads them.
FRAGMENT = dict(
    start=("UNFINISHED", "Et ajoute aussi…", "And also add…"),
    joined=("ADD", "Et ajoute aussi la date en bas.", "And also add the date at the bottom."),
)
REST = {"fr": "la date en bas.", "en": "the date at the bottom."}
ROUTED = []


class Decider:
    """The constrained single-token read on the model: the test's label for the sentence the router's prompt ends with."""

    alpha = True

    async def infer(self, h, prefix, mapping, *, timeout=2.2):
        import json as _json

        text = _json.loads(prefix.rsplit("\nPerson: ", 1)[1].splitlines()[0])
        p = PHRASES[sl.lang()]
        key = next((k for k, v in p.items() if v == text), None)
        label = LABELS.get(key, "WORK")
        return label, 0.99


async def compose(h, text, obs, kind, metric=None):
    ROUTED.append((text, obs))
    p = PHRASES[sl.lang()]
    await obs["reading"]()  # composing is read-only: it releases the turn order first, like side.compose
    if kind == "QUESTION":
        return kind, p["answer"]
    if kind == "MEM":
        return await recall(h, text, obs, metric)
    return kind, ""  # the state of the work: the code's own account


async def recall(h, text, obs, metric=None):
    return "INCONNU", ""


async def no_hint(text):
    return "answer"


async def no_reply(room, kind, text, said=None):
    return None


async def never(*args, **kwargs):
    return False


class Ledger:
    def __init__(self):
        self.serial = 0

    def start(self, name, ident, inputs):
        self.serial += 1
        return True

    def finish(self, name, ident, ok):
        return True

    def pending(self):
        return ""

    def info(self):
        return {}


class Memory:
    def __init__(self):
        self.log, self.oral, self.compactions = [], [], 0

    def add(self, kind, text):
        self.log.append((kind, text))
        if kind == "oral":
            self.oral.append(text)

    async def context(self, text, deep):
        return []


class Cues:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


def module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


STUBS = {
    "speechlang": sl,
    "ledger": module("ledger", Ledger=Ledger),
    "memory": module(
        "memory",
        Memory=Memory,
        TOOLS={},
        clip=lambda s, n: s[:n],
        safe=lambda s: s,
        brief_content=lambda parts: "",
        norm=sl.normalized,
        tool_label=lambda name, inputs: "terminal" if name == "shell" else name,
    ),
    "voiceaudio": module("voiceaudio", action=lambda text: None),
    "literal": module("literal", literal=lambda text: text),
    "voiceagent": module("voiceagent", ms=lambda t: 0),
    "side": module("side", compose=compose, recall=recall, hint=no_hint),
    "front": module("front", reply=no_reply, device=lambda: "Alzeo Live on this DGX Spark."),
    "quick": module("quick", decider=Decider()),
    "cues": module("cues", Cues=Cues, THINK_AFTER=1.08, may_announce=never),
}

with (
    mock.patch.object(sys, "path", [str(ROOT), *sys.path]),
    mock.patch.dict(sys.modules, STUBS),
):
    sys.modules.pop("conduct", None)
    sys.modules.pop("router", None)
    import conduct
conduct.tr = lambda phrase: phrase  # assertions use catalog keys in both languages


class Agent:
    test, sess = False, "/session"

    def __init__(self):
        self.asked, self.steered, self.gates, self.steer_ok, self.stopped = (
            [],
            [],
            [],
            True,
            0,
        )

    async def ask(self, text, emit, job):
        self.asked.append(text)
        self.emit = emit
        gate = asyncio.Event()
        self.gates.append(gate)
        await emit("receipt", None)
        await emit("started", ("shell", "t1", {}))
        await gate.wait()  # the shell tool stays in progress until the test releases it
        await emit("result", ("shell", "t1", True, []))
        if hasattr(self, "rewrite"):
            for kind, data in self.rewrite:
                await emit(kind, data)
            return
        await emit("part", DONE)
        await emit("visible", [DONE])

    async def steer(self, text, job):
        self.steered.append((text, job))
        return self.steer_ok

    async def stop(self):
        self.stopped += 1
        for gate in self.gates:
            gate.set()
        return {"interrupted": True}

    async def rpc(self, *args, **kwargs):
        pass

    async def answer(self, *args):
        return True


class Room(conduct.Conduct):
    def __init__(self):
        self.setup()
        self.seq = self.epoch = self.cancel = 0
        self.want, self.dead, self.busy, self.speaking, self.audio_at = (
            True,
            False,
            False,
            False,
            0.0,
        )
        self.ws, self.listener = (
            SimpleNamespace(closed=False),
            SimpleNamespace(active=False),
        )
        self.h, self.ag = object(), Agent()
        self.play, self.pending, self.events = (
            asyncio.Queue(),
            asyncio.Queue(maxsize=3),
            [],
        )

    async def say(self, kind, **data):
        self.events.append((kind, data))

    def trace_row(self, **row):  # the test trace of live.Room: every routing test walks through its points
        self.__dict__.setdefault("traced", []).append(row)

    async def cut(self, preserve=False):
        pass

    def split(self, text, final=False):
        parts = re.findall(r"[^.!?]+[.!?]+\s*", text)
        rest = text[len("".join(parts)) :]
        return parts + ([rest] if final and rest.strip() else [])


async def settle():
    for _ in range(50):
        await asyncio.sleep(0)


async def finish(room):
    room.ag.gates[-1].set()
    await settle()


def receipts(room, sid):
    return [d["text"] for k, d in room.events if k == "receipt" and d["id"] == sid]


def spoken(room):
    out = []
    while not room.play.empty():
        out.append(str(room.play.get_nowait()[2]))
    return out


@contextlib.contextmanager
def phrases(**entries):
    """More sentences for the stubbed model, in both languages: key=(label, French, English)."""
    labels = {key: label for key, (label, _, _) in entries.items()}
    assert set(labels.values()) <= set(conduct.router.LETTERS.values()), labels
    with (
        mock.patch.dict(LABELS, labels),
        mock.patch.dict(PHRASES["fr"], {key: fr for key, (_, fr, _) in entries.items()}),
        mock.patch.dict(PHRASES["en"], {key: en for key, (_, _, en) in entries.items()}),
    ):
        yield


def seen_state(log, card, notes=(), seen=None):
    """What the relay is shown besides the sentence, as one text: the session log, the state card, the notes."""
    return "\n".join([*log, card, *notes])


def watch_router(seen=None, slow=(), gate=None):
    """router.route as the stubbed model reads it, noting (sentence, state line); it waits for the gate on the
    sentences in slow: the model is still reading them."""
    route = conduct.router.route

    async def reading(h, text, *state):
        if seen is not None:
            seen.append((text, seen_state(*state)))
        if text in slow:
            await gate.wait()
        return await route(h, text, *state)

    return mock.patch.object(conduct.router, "route", reading)


def slow_voice(slow, gate):
    """side.compose waits for the gate on these sentences once the turn order is released: the voice composes."""

    async def composing(h, text, obs, kind, metric=None):
        if text in slow:
            await obs["reading"]()
            await gate.wait()
        return await compose(h, text, obs, kind, metric)

    return mock.patch.object(conduct.side, "compose", composing)


@contextlib.contextmanager
def waiting_for_the_rest(room, gate):
    """An unfinished sentence waits until the test opens the gate, not HOLD_S of real time: what the test does in
    between is never raced by the clock (5 s at most, so that a failing test still ends)."""
    release = room.release

    async def waited(sid, txt, held):
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(gate.wait(), 5)
        await release(sid, txt, held)

    room.release = waited
    with mock.patch.object(conduct, "HOLD_S", 0):
        yield


class ConductRoutingTest(unittest.TestCase):
    def both(self, scenario):
        for voice in ("ff_siwis", "af_heart"):
            with (
                self.subTest(voice=voice),
                mock.patch.dict(sys.modules, STUBS),
                mock.patch.object(sl, "_dictionary", {}),
                sl.use(voice),
            ):
                asyncio.run(self.session(scenario))

    async def session(self, scenario):
        room = Room()
        p = PHRASES[sl.lang()]
        room.worker = worker = asyncio.create_task(room.run_agent())
        try:
            await room.submit(p["task"], {})
            await settle()
            self.assertTrue(room.busy)
            self.assertIn("t1", room.job.current)
            await scenario(room, p)
        finally:
            room.dead = True
            worker.cancel()
            await asyncio.gather(worker, *room.sides, return_exceptions=True)

    def test_text_rewrite_keeps_unrelated_audio_and_splits_final_result(self):
        async def scenario(room, p):
            old = room.playback.begin(0)
            old.text = "Earlier."
            room.ag.rewrite = [
                ("part", "Draft. Pending"),
                ("replace", "Final. Second."),
                ("visible", ["Final. Second."]),
            ]
            await finish(room)
            first, final, second = [room.play.get_nowait()[2] for _ in range(3)]
            self.assertTrue(first.passage.obsolete)
            self.assertEqual((final, second), ("Final. ", "Second."))
            self.assertIs(final.passage, second.passage)
            self.assertFalse(final.passage.obsolete)
            self.assertIn(old, room.playback.open)
            self.assertIn(("withdraw", {"piece": first.passage.token}), room.events)

        self.both(scenario)

    def test_only_the_unspoken_tail_changes(self):
        async def scenario(room, p):
            room.ag.rewrite = [
                ("part", "Same. Pending"),
                ("replace", "Same. Changed."),
                ("visible", ["Same. Changed."]),
            ]
            await finish(room)
            self.assertEqual(spoken(room), ["Same. ", "Changed."])
            self.assertFalse(any(k == "withdraw" for k, _ in room.events))

        self.both(scenario)

    def test_question_then_correction_carries_reference(self):
        async def scenario(room, p):
            job = room.job
            await room.submit(p["question"], {})
            await settle()
            self.assertEqual(receipts(room, 2)[-1], "Répondu")
            self.assertIn(("part", {"id": 2, "text": p["answer"], "role": "voice"}), room.events)
            self.assertEqual(room.ag.steered, [])
            await room.submit(p["fix"], {})
            await settle()
            text, owner = room.ag.steered[-1]
            lead = "Échanges vocaux récents" if sl.lang() == "fr" else "Recent voice exchanges"
            self.assertTrue(text.startswith(lead))
            self.assertIn(p["question"], text)
            self.assertTrue(text.endswith(p["fix"]))
            self.assertIs(owner, job)
            self.assertEqual(list(job.corrections), [p["fix"]])
            self.assertEqual(room.recent_side, [])
            self.assertEqual(receipts(room, 3)[-1], "Pris en charge")
            self.assertTrue(room.pending.empty())
            await room.submit(p["status"], {})
            await settle()  # next route sees the newest instruction
            self.assertEqual(ROUTED[-1][1]["travail"]["later instructions"], [p["fix"]])

        self.both(scenario)

    def test_an_unfinished_sentence_sends_nothing_and_joins_the_next_one(self):
        # "Et ajoute aussi…" stops before its end: nothing is sent or said, and the rest is read with it
        async def working(room, p):
            job, seen, gate = room.job, [], asyncio.Event()
            with watch_router(seen), waiting_for_the_rest(room, gate):
                sid = room.seq + 1
                await room.submit(p["start"], {})
                await settle()
                self.assertEqual(receipts(room, sid), ["J’écoute la suite…"])
                self.assertEqual((room.ag.steered, room.ag.asked, spoken(room)), ([], [p["task"]], []))
                self.assertTrue(room.pending.empty() and job.running)
                self.assertEqual((room.recent_side, room.reference_questions), ([], []))
                await room.submit(REST[sl.lang()], {})
                await settle()
                self.assertEqual([text for text, _ in seen], [p["start"], p["joined"]])
                self.assertEqual([text for text, _ in room.ag.steered], [p["joined"]])
                self.assertEqual(list(job.corrections), [p["joined"]])
                self.assertEqual(receipts(room, sid + 1)[-1], "Pris en charge")
                # on the page, the joined sentence completes the unfinished one's bubble instead of adding one
                users = [data for kind, data in room.events if kind == "user"]
                self.assertEqual([(u["id"], u.get("replaces")) for u in users][-2:], [(sid, None), (sid + 1, sid)])
                gate.set()  # the wait is over: a fragment already joined is not read again
                await settle()
            self.assertEqual(len(seen), 2)
            self.assertIsNone(room.held)

        async def idle(room, p):
            await finish(room)
            gate = asyncio.Event()
            with waiting_for_the_rest(room, gate):
                await room.submit(p["start"], {})
                await settle()
                self.assertEqual(room.ag.asked, [p["task"]])
                await room.submit(REST[sl.lang()], {})
                await settle()
                gate.set()
                await settle()
            self.assertEqual(room.ag.asked, [p["task"], p["joined"]])

        with phrases(**FRAGMENT):
            self.both(working)
            self.both(idle)

    def test_a_sentence_left_unfinished_is_read_again_once_the_person_stops(self):
        # nothing follows: on the same turn, the model reads it again knowing the person stopped there; a request it
        # first took for a fragment is not lost, and a fragment again is nothing to act on
        stopped = "\nThe person stopped speaking after this sentence."

        cases = (
            ({"fr": "Alors euh, crée le fichier notes.txt", "en": "So um, make the file notes.txt"}, "WORK"),
            ({"fr": "Je voudrais que tu", "en": "I'd like you to"}, "UNFINISHED"),
        )

        async def scenario(room, p):
            await finish(room)
            for said, again in cases:
                text, states = said[sl.lang()], []

                async def route(h, sentence, *state):
                    states.append(seen_state(*state))
                    return ("UNFINISHED" if len(states) == 1 else again), 0.9

                gate = asyncio.Event()
                with mock.patch.object(conduct.router, "route", route), waiting_for_the_rest(room, gate):
                    sid = room.seq + 1
                    await room.submit(text, {})
                    await settle()
                    self.assertEqual(receipts(room, sid), ["J’écoute la suite…"])
                    self.assertEqual(len(states), 1)
                    gate.set()  # nothing followed
                    await settle()
                self.assertEqual(room.seq, sid)  # the same turn, and one bubble for it
                self.assertEqual([d["id"] for k, d in room.events if k == "user"].count(sid), 1)
                self.assertEqual(len(states), 2)
                self.assertFalse(states[0].endswith(stopped))
                self.assertEqual(states[1], states[0] + stopped)
                self.assertIsNone(room.held)
                if again == "WORK":
                    self.assertEqual(room.ag.asked[-1], text)
                    self.assertIn("Prise en charge…", receipts(room, sid))
                else:
                    self.assertEqual(receipts(room, sid)[-1], "Vu")
                    self.assertEqual(len(room.ag.asked), 2)  # the task, then the request read again
                    self.assertEqual(room.ag.steered, [])

        self.both(scenario)

    def test_an_unfinished_sentence_waits_while_the_person_still_speaks(self):
        # the microphone hears the person again: the fragment keeps waiting and what follows joins it, within 12 s
        async def scenario(room, p):
            for late in (False, True):
                seen, gate = [], asyncio.Event()
                with watch_router(seen), waiting_for_the_rest(room, gate):
                    room.listener.active = True
                    await room.submit(p["start"], {})
                    await settle()
                    gate.set()  # the wait is over while the person speaks
                    await settle()
                    self.assertIsNotNone(room.held)
                    self.assertEqual(len(seen), 1)
                    room.listener.active = False
                    clock = SimpleNamespace(monotonic=lambda: time.monotonic() + (30 if late else 0),
                                            localtime=time.localtime)
                    with mock.patch.object(conduct, "time", clock):
                        await room.submit(p["rest"], {})
                        await settle()
                self.assertEqual([text for text, _ in seen], [p["start"], p["rest"] if late else p["joined"]])
                self.assertEqual(room.ag.steered[-1][0], p["rest"] if late else p["joined"])
                self.assertIsNone(room.held)

        with phrases(**FRAGMENT, rest=("ADD", REST["fr"], REST["en"])):
            self.both(scenario)

    def test_silence_keeps_work_running_and_mutes_final_answer(self):
        async def scenario(room, p):
            await room.submit(p["mute"], {})
            await settle()
            self.assertFalse(room.want)
            self.assertIn(("mode", {"voice": False}), room.events)
            self.assertEqual(receipts(room, 2)[-1], "Silence")
            self.assertEqual(room.ag.steered, [])
            self.assertTrue(room.job.running)
            await room.submit(p["mute_fix"], {})
            await settle()  # silence plus a work instruction
            self.assertEqual(room.ag.steered[-1][0], p["mute_fix"])
            self.assertEqual(list(room.job.corrections), [p["mute_fix"]])
            await finish(room)
            self.assertEqual(spoken(room), [])
            self.assertIn(("part", {"id": 1, "text": DONE, "role": "work"}), room.events)

        self.both(scenario)

    def test_status_reports_running_tool_then_speaks_final_answer(self):
        async def scenario(room, p):
            running = "La commande est toujours en cours. J’attends son résultat."
            await room.submit(p["status"], {})
            await settle()
            self.assertIn(("part", {"id": 2, "text": running, "role": "voice"}), room.events)
            self.assertEqual(room.progress[2], (room.job, running))
            self.assertEqual(room.ag.steered, [])
            await finish(room)
            self.assertEqual(spoken(room), [running, DONE])
            self.assertEqual(room.job.state(), "J’ai terminé.")
            self.assertFalse(room.busy)
            self.assertTrue(
                any(k == "done" and d["id"] == 1 and "agent" in d for k, d in room.events)
            )

        self.both(scenario)

    def test_new_request_waits_and_correction_after_end_is_new_job(self):
        async def scenario(room, p):
            first = room.job
            await room.submit(p["later"], {})
            await settle()
            self.assertEqual(receipts(room, 2)[-1], "En attente")
            self.assertEqual(room.pending.qsize(), 1)
            self.assertEqual(room.ag.steered, [])
            await finish(room)
            self.assertTrue(first.success)
            self.assertFalse(first.running)
            self.assertEqual(room.recent_work["result"], DONE)
            self.assertEqual(room.ag.asked, [p["task"], p["later"]])
            await finish(room)
            routed = len(ROUTED)
            await room.submit(p["fix"], {})
            await settle()  # never steered into a finished job
            self.assertEqual(len(ROUTED), routed)
            self.assertEqual(room.ag.steered, [])
            self.assertEqual(room.ag.asked[-1], p["fix"])
            self.assertIn("Prise en charge…", receipts(room, 3))

        self.both(scenario)

    def test_unconfirmed_correction_is_queued_not_lost(self):
        async def scenario(room, p):
            room.ag.steer_ok = False
            await room.submit(p["fix"], {})
            await settle()
            self.assertEqual(list(room.job.corrections), [])
            self.assertEqual(receipts(room, 2)[-1], "En attente")
            self.assertEqual(room.pending.get_nowait().text, p["fix"])

        self.both(scenario)

    def test_pre_dispatch_cancel_and_lost_receipt_are_distinct(self):
        async def scenario(started):
            room = Room()
            release = asyncio.Event()
            entered = asyncio.Event()

            async def waiting(text, emit, job):
                if started:
                    await emit("dispatch", None)
                entered.set()
                await release.wait()

            room.ag.ask = waiting
            room.ag.stop = mock.AsyncMock(return_value=None)
            await room.submit(PHRASES["fr"]["task"], {})
            job = room.pending.get_nowait()
            task = asyncio.create_task(room.run_one(job))
            try:
                await asyncio.wait_for(entered.wait(), 1)
                msg = await room.cancel_job(room.seq, job.start)
                if started:
                    room.ag.stop.assert_awaited_once()
                    self.assertFalse(job.aborted)
                    self.assertEqual(msg, "Aucune interruption confirmée.")
                else:
                    room.ag.stop.assert_not_awaited()
                    self.assertTrue(job.aborted)
                    self.assertEqual(msg, "D’accord, j’arrête.")  # what the person hears
                    self.assertEqual(receipts(room, job.id)[-1], "Annulé avant envoi")  # what happened to the task
            finally:
                release.set()
                await asyncio.wait_for(task, 1)
            if not started:
                self.assertFalse(job.success)
                self.assertEqual(job.state(), "Annulé avant envoi")

        for started in (True, False):
            with (
                self.subTest(started=started),
                mock.patch.dict(sys.modules, STUBS),
                mock.patch.object(sl, "_dictionary", {}),
                sl.use("ff_siwis"),
            ):
                asyncio.run(scenario(started))

    def test_stop_while_working_stops_everything_at_once_without_a_question(self):
        # the voice, the running task and the task waiting after it stop now, without a confirmation question
        async def scenario(room, p):
            job = room.job
            await room.submit(p["later"], {})
            await settle()
            waiting = room.seq
            self.assertEqual(receipts(room, waiting)[-1], "En attente")
            spoken(room)
            sid = room.seq + 1
            await room.submit(p["stop"], {})
            await settle()
            self.assertEqual(room.ag.stopped, 1)
            self.assertTrue(job.aborted)
            self.assertFalse(job.running or job.success or room.busy)
            self.assertEqual(job.state(), "D’accord, j’arrête.")
            self.assertEqual(receipts(room, waiting)[-1], "Annulé avant envoi")
            self.assertTrue(room.pending.empty())
            self.assertEqual(spoken(room), ["D’accord, j’arrête."])
            said = [d["text"] for k, d in room.events if k == "part" and d["id"] == sid]
            self.assertEqual(said, ["D’accord, j’arrête."])  # no question
            self.assertEqual(room.ag.asked, [p["task"]])
            # the relay is told what was stopped: the queued request and the running task, both
            card = room.state_card()
            self.assertIn("Working: no, nothing is running now.", card)
            for stopped in (p["later"], p["task"]):
                self.assertIn("Stopped at the person's request: " + json.dumps(stopped, ensure_ascii=False) + ".", card)

        self.both(scenario)

    def test_stop_when_nothing_runs_silences_and_says_so(self):
        async def scenario(room, p):
            preserving_cut(room)
            await finish(room)
            spoken(room)
            room.playback.begin(0).text = EARLIER  # an answer not heard yet
            sid = room.seq + 1
            await room.submit(p["stop"], {})
            await settle()
            self.assertEqual(receipts(room, sid), ["Arrêté"])
            self.assertEqual(spoken(room), ["D’accord, j’arrête."])
            self.assertFalse(room.playback.ready())
            self.assertEqual((room.ag.stopped, room.ag.asked), (0, [p["task"]]))
            self.assertIn(("event", "D’accord, j’arrête."), room.mem.log)

        self.both(scenario)

    def test_a_change_of_voice_or_a_stop_is_done_at_once_without_a_cue(self):
        # no "one moment" cue before them: the code acts on the label itself
        async def scenario(room, p):
            names = []

            class Recorder(Cues):
                def schedule(self, room_, job, name, *args, **kwargs):
                    names.append(name)

            room.cues = Recorder()
            for key in ("mute", "unmute", "stop"):
                await room.submit(p[key], {})
                await settle()
            self.assertEqual(names, [])
            self.assertEqual(room.ag.stopped, 1)

        self.both(scenario)

    def test_nothing_to_act_on_is_seen_and_sends_nothing(self):
        # words said to someone else: "Vu" under them, nothing sent, nothing said, whether Live works or not
        aside = dict(aside=("NOTHING", "Chérie, tu as vu mes clés ?", "Honey, have you seen my keys?"))

        async def working(room, p):
            sid = room.seq + 1
            await room.submit(p["aside"], {})
            await settle()
            self.assertEqual(receipts(room, sid), ["Vu"])
            self.assertEqual((room.ag.steered, room.ag.asked, spoken(room)), ([], [p["task"]], []))
            self.assertTrue(room.pending.empty())
            await finish(room)
            self.assertEqual(spoken(room), [DONE])  # the answer on its way is still heard, on this turn

        async def idle(room, p):
            await finish(room)
            spoken(room)
            sid = room.seq + 1
            await room.submit(p["aside"], {})
            await settle()
            self.assertEqual(receipts(room, sid), ["Vu"])
            self.assertEqual((room.ag.asked, spoken(room)), ([p["task"]], []))
            self.assertTrue(room.pending.empty())

        with phrases(**aside):
            self.both(working)
            self.both(idle)

    def test_a_request_to_be_told_is_promised_and_answered(self):
        notify = dict(notify=("NOTIFY", "Préviens-moi quand c’est fini.", "Let me know when it's done."))

        async def scenario(room, p):
            promise = {"fr": "D’accord, je te préviens dès que c’est fini.", "en": "Sure, I'll tell you when it's done."}

            async def answering(h, text, obs, kind, metric=None):
                ROUTED.append((text, obs))
                await obs["reading"]()
                return kind, promise[sl.lang()]

            with mock.patch.object(conduct.side, "compose", answering):
                sid = room.seq + 1
                await room.submit(p["notify"], {})
                await settle()
            text, obs = ROUTED[-1]
            self.assertEqual((text, obs["front"]), (p["notify"], "NOTIFY"))
            self.assertTrue(room.job.promised)
            self.assertIn("Promise: tell the person when this task is finished.", room.state_card())
            self.assertEqual(receipts(room, sid)[-1], "Répondu")
            self.assertEqual(spoken(room), [promise[sl.lang()]])
            self.assertEqual((room.ag.steered, room.ag.asked), ([], [p["task"]]))

        with phrases(**notify):
            self.both(scenario)

    def test_a_long_answer_is_read_up_to_two_sentences_unless_all_is_asked(self):
        long = "One. Two. Three. Four."

        async def cut(room, p):
            room.ag.rewrite = [("part", long), ("visible", [long])]
            await finish(room)
            self.assertEqual(spoken(room), ["One. ", "Two. ", "La suite est à l’écran."])
            self.assertIn(("part", {"id": 1, "text": long, "role": "work"}), room.events)  # the screen keeps it all
            sid = room.seq + 1
            await room.submit(p["read"], {})  # nothing runs: the last answer is read in full
            await settle()
            self.assertEqual(receipts(room, sid), ["Répondu"])
            self.assertEqual("".join(spoken(room)), long)
            self.assertEqual(room.ag.asked, [p["task"]])

        async def whole(room, p):
            room.ag.rewrite = [("part", long), ("visible", [long])]
            sid = room.seq + 1
            await room.submit(p["read"], {})  # while it works: the answer on its way is read in full, on this turn
            await settle()
            self.assertEqual((receipts(room, sid), room.job.voice), (["Répondu"], sid))
            await finish(room)
            # nothing said yet: Live says it will read it all, then reads it all
            self.assertEqual("".join(spoken(room)), "D’accord, je te lirai tout dès que c’est prêt." + long)
            self.assertEqual((room.ag.steered, room.ag.asked), ([], [p["task"]]))

        with phrases(read=("READ", "Lis-moi tout.", "Read it all.")):
            self.both(cut)
            self.both(whole)

    def test_an_idle_status_or_promise_without_an_answer_is_never_sent(self):
        # "a status question: answered, nothing is sent"; here the voice had no answer (a timeout, UNKNOWN)
        async def scenario(room, p):
            await finish(room)
            for key in ("status", "notify"):
                with self.subTest(said=p[key]):
                    await room.submit(p[key], {})
                    await settle()
                    self.assertEqual(room.ag.asked, [p["task"]])

        with phrases(notify=("NOTIFY", "Préviens-moi quand c’est fini.", "Let me know when it's done.")):
            self.both(scenario)


class Speakable(unittest.TestCase):
    def test_path_rules_stay_linear_on_long_paths_and_tokens(self):
        # each rule matches a path one way only: a long folder path, a code line or a long token never freezes the
        # event loop (a backtracking rule took 11 s, 6 s and 45 s on these)
        import base64, time
        for text in ("Regarde dans documentation/architecture/composants/interfaces/utilisateurs/preferences/affichage maintenant",
                     "cd documentation/architecture/composants/interfaces/utilisateurs/preferences/affichage",
                     base64.b64encode(bytes(range(256)) + bytes(range(44))).decode()):
            started = time.perf_counter()
            conduct.speakable(text)
            self.assertLess(time.perf_counter() - started, 0.05, text[:40])

    def test_a_folder_is_said_by_its_name(self):
        for text, said in (("Saved in /srv/data/reports/.", "Saved in reports."),
                           ("Look in src/components/ now.", "Look in components now."),
                           ("Le fichier est dans /home/u/projet/notes.txt.", "Le fichier est dans notes.txt."),
                           ("Il roule à 50 km/h.", "Il roule à 50 km/h."),
                           ("Le fichier date du 31/12/2026.", "Le fichier date du 31/12/2026."),
                           ("10/2.5 font 4.", "10/2.5 font 4."),
                           ("Le ratio 1/2/3 tient.", "Le ratio 1/2/3 tient."),
                           ("Ouvre site/affiche.html.", "Ouvre affiche.html."),
                           ("Voir backups/2026-12-31/dump.sql.", "Voir dump.sql."),
                           ("Voir logs/2026/12/app.log.", "Voir app.log."),
                           ("Réponds oui/non/peut-être.", "Réponds oui/non/peut-être."),
                           ("Le lundi/mardi/mercredi.", "Le lundi/mardi/mercredi."),
                           ("Ouvre `/home/u/Alzeo Live/affiche.html`.", "Ouvre affiche.html.")):  # a space: in quotes
            with self.subTest(text=text):
                self.assertEqual(str(conduct.speakable(text)), said)

    """What the voice says of a link or a path: the screen shows them, the voice never spells them."""

    def test_links_and_paths_are_never_spoken(self):
        for text, said in (
            ("Voici le lien https://example.org/page?x=1.", "Voici le lien, à l’écran."),
            ("Regarde https://example.org, c’est prêt.", "Regarde le lien affiché, c’est prêt."),
            ("Va sur www.example.org !", "Va sur le lien affiché !"),
            ("Le fichier `/home/x/Alzeo Live/notes.txt` est prêt.", "Le fichier notes.txt est prêt."),
            ("Dans ~/docs/plan.md tu verras.", "Dans plan.md tu verras."),
        ):
            with self.subTest(text=text):
                self.assertEqual(conduct.speakable(text), said)
        plain = "Aucun lien ici. 3/4 des tests passent."
        self.assertIs(conduct.speakable(plain), plain)
        passage = object()
        out = conduct.speakable(conduct.Segment("Voir https://example.org.", passage))
        self.assertEqual((str(out), out.passage), ("Voir le lien affiché.", passage))  # still the same answer

    def test_a_path_that_ends_the_sentence_keeps_its_full_stop(self):
        self.assertEqual(conduct.speakable("J’ai écrit /home/u/projet/notes.txt."), "J’ai écrit notes.txt.")


FIRST, SECOND = "First sentence. ", "Second sentence."
ANSWER = FIRST + SECOND
EARLIER = "Earlier answer."
# Accord flou et consigne utile qui commencent tous deux par « oui ».
VAGUE = {"fr": "Oui, vas-y.", "en": "Yes, go ahead."}
USEFUL = {"fr": "Oui, mets violet.", "en": "Yes, use purple."}
# What the voice says from the state card, when nothing runs or while the answer is written.
IDLE_STATUS = "Je suis disponible, rien en cours."
WRITING = "Je rédige ma réponse."


def draft():
    """Réponse OpenCode en deux morceaux, puis texte final."""
    return [("part", FIRST), ("part", SECOND), ("visible", [ANSWER])]


def hold(room, kind, **match):
    """Fige le premier say() correspondant jusqu'à libération : le flux s'arrête en pleine rédaction."""
    reached, release = asyncio.Event(), asyncio.Event()
    original = room.say

    async def say(k, **data):
        await original(k, **data)
        if k == kind and not reached.is_set() and all(data.get(n) == v for n, v in match.items()):
            reached.set()
            await release.wait()

    room.say = say
    return reached, release


def preserving_cut(room):
    """Modèle minimal de cut() : un passage complet jamais commencé survit à une prise de parole."""

    async def cut(preserve=False):
        room.playback.interrupt(preserve)

    room.cut = cut


def drain(room):
    """Vide la file audio et renvoie [(sid, segment)]."""
    out = []
    while not room.play.empty():
        _, sid, text, _, _ = room.play.get_nowait()
        out.append((sid, text))
    return out


def open_permission(room, rid="per_test1"):
    """Faux pont d'autorisations : Conduct ne lit que `approvals.open`."""
    choice = asyncio.get_running_loop().create_future()
    room.ag.approvals = SimpleNamespace(open={rid: (choice, "{}")})
    return choice


def close_permission(room, choice, decision):
    """L'écran tranche, puis le pont retire la demande (comme Approvals._respond)."""
    choice.set_result(decision)
    room.ag.approvals.open.clear()


def record_rpc(room):
    calls = []

    async def rpc(*args, **kwargs):
        calls.append((args, kwargs))

    room.ag.rpc = rpc
    return calls


def voice_says(answer):
    """side.compose as the model answers from the state card: this answer, whatever the kind."""

    async def composing(h, text, obs, kind, metric=None):
        ROUTED.append((text, obs))
        await obs["reading"]()
        return kind, answer

    return mock.patch.object(conduct.side, "compose", composing)


async def defer_via_queue(room, p):
    """The model still reads a second instruction when the first result completes: that result waits to be heard."""
    routing = asyncio.Event()
    with watch_router(slow={p["later"]}, gate=routing):
        submitting = asyncio.create_task(room.submit(p["later"], {}))
        try:
            await settle()
            await finish(room)
        finally:
            routing.set()
            await submitting
            await settle()


class ConductInterruptionTest(unittest.TestCase):
    def test_reply_completing_during_spoken_resume_is_delivered_once(self):
        # "Tu peux reparler." while the answer is still written: the answer completes while the model reads the sentence
        def scenario_for(heard):
            async def scenario(room, p):
                preserving_cut(room)
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                await finish(room)
                self.assertTrue(reached.is_set())
                queued = drain(room)
                room.playback.sent(9, queued[0][1])
                if heard == "before":
                    room.playback.played(9)
                routed = asyncio.Event()
                with watch_router(slow={p["unmute"]}, gate=routed):
                    submitting = asyncio.create_task(room.submit(p["unmute"], {}))
                    try:
                        await settle()
                        self.assertTrue(room.busy)
                        release.set()
                        await settle()
                        self.assertFalse(room.busy)
                        if heard == "during":
                            room.playback.played(9)
                    finally:
                        release.set()
                        routed.set()
                        await submitting
                        await settle()
                reply = "".join(str(x) for _, x in drain(room))
                self.assertEqual(reply.count(ANSWER), 0 if heard else 1, reply)
                self.assert_nothing_forwarded(room, p, [])
                self.assertFalse(room.playback.ready())

            return scenario

        for heard in ("before", "during", None):
            with self.subTest(heard=heard):
                self.both(scenario_for(heard))

    def test_resume_while_drafting_after_a_form_closes(self):
        # muted, then unmuted while the answer is still written, just after a question closed: the final answer is
        # read in full on the unmute turn, unless its first sentence was heard before the mute
        def scenario_for(heard):
            async def scenario(room, p):
                preserving_cut(room)
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                await finish(room)
                self.assertTrue(reached.is_set())
                queued = drain(room)
                room.playback.sent(9, queued[0][1])
                if heard:
                    room.playback.played(9)
                # Recently closed forms route speech controls directly.
                room.expired_field = (float("inf"), ())
                try:
                    await room.submit(p["mute"], {})
                    await settle()
                    self.assertFalse(room.want)
                    self.assertTrue(room.busy)
                    self.assertEqual(drain(room), [])
                    await room.submit(p["unmute"], {})
                    await settle()
                    self.assertTrue(room.want)
                    self.assertEqual(room.job.voice, room.seq)  # the final answer belongs to the unmute turn
                finally:
                    release.set()
                await settle()
                self.assertFalse(room.busy)
                reply = "".join(str(x) for sid, x in drain(room) if sid == room.seq)
                self.assertEqual(reply.count(ANSWER), 0 if heard else 1, reply)
                self.assert_nothing_forwarded(room, p, [])
                self.assertFalse(room.playback.ready())

            return scenario

        for heard in (False, True):
            with self.subTest(heard=heard):
                self.both(scenario_for(heard))

    def test_later_voice_enable_does_not_revive_a_stale_reply(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.playback.begin(0).text = EARLIER
            await room.submit(p["mute"], {})
            await settle()
            await room.submit(p["status"], {})
            await settle()
            await finish(room)
            drain(room)
            await room.submit(p["unmute"], {})
            await settle()
            self.assertNotIn(EARLIER, "".join(str(x) for _, x in drain(room)))
            self.assert_nothing_forwarded(room, p, [])

        self.both(scenario)

    def test_resume_with_another_voice_request_in_flight_reads_the_result_once(self):
        # the final answer was queued but never played; "Tu peux reparler." while another question is in flight
        async def scenario(room, p):
            preserving_cut(room)
            await finish(room)
            drain(room)
            room.side_ids.add(2)
            await room.submit(p["unmute"], {})
            await settle()
            room.side_ids.discard(2)
            heard = "".join(str(x) for _, x in drain(room))
            self.assertEqual(heard.count(DONE), 1, heard)
            self.assertFalse(room.playback.ready())
            self.assert_nothing_forwarded(room, p, [])

        self.both(scenario)

    def test_spoken_yes_during_permission_while_drafting_reads_once(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.ag.rewrite = draft()
            _, release = hold(room, "part", role="work", text=SECOND)
            await finish(room)
            drain(room)
            choice = open_permission(room)
            await room.submit(p["yes"], {})
            await settle()
            close_permission(room, choice, "once")
            release.set()
            await settle()
            heard = "".join(str(x) for sid, x in drain(room) if sid == room.seq)
            self.assertEqual((heard.count(FIRST), heard.count(SECOND)), (1, 1), heard)
            self.assertFalse(room.playback.ready())

        self.both(scenario)

    def test_explicit_silence_drops_a_result_deferred_by_queue(self):
        def scenario_for(key):
            async def scenario(room, p):
                preserving_cut(room)
                await defer_via_queue(room, p)
                self.assertTrue(room.playback.ready())
                await room.submit(p[key], {})
                await settle()
                with mock.patch.object(conduct.front, "reply", mock.AsyncMock(return_value=IDLE_STATUS)):
                    await room.submit(p["status"], {})
                    await settle()
                self.assertNotIn(DONE, "".join(str(x) for _, x in drain(room)))
                self.assertFalse(room.playback.ready())

            return scenario

        for key in ("mute", "stop"):
            with self.subTest(silence=key):
                self.both(scenario_for(key))

    def test_queue_result_announced_once_then_never_replayed(self):
        async def scenario(room, p):
            preserving_cut(room)
            await defer_via_queue(room, p)

            async def always(*args, **kwargs):
                return True

            with mock.patch.object(STUBS["cues"], "may_announce", always):
                await room.submit(p["later"], {})
                await settle()
            replay = [x for _, x in drain(room) if getattr(x, "passage", None)]
            self.assertEqual("".join(replay).count(DONE), 1, replay)
            room.playback.sent(7, replay[0])
            room.playback.played(7)
            await room.submit(p["status"], {})
            await settle()
            self.assertNotIn(DONE, "".join(str(x) for _, x in drain(room)))

        self.both(scenario)

    both = ConductRoutingTest.both
    session = ConductRoutingTest.session

    def assert_nothing_forwarded(self, room, p, calls):
        # Ni nouvelle tâche, ni consigne, ni réponse de permission envoyée par Conduct.
        self.assertEqual(room.ag.asked, [p["task"]])
        self.assertEqual(room.ag.steered, [])
        self.assertFalse(any("/permission/" in str(args) for args, _ in calls), calls)

    # --- Question de progression pendant la rédaction ---

    def test_recall_without_evidence_does_not_run_the_tool_again(self):
        async def scenario(room, p):
            await finish(room)
            self.assertFalse(room.busy)
            await room.submit(p["question"], {})
            await settle()
            self.assertFalse(room.busy)
            self.assertEqual(room.ag.asked, [p["task"]])
            self.assertEqual(receipts(room, room.seq)[-1], "Répondu")

        with mock.patch.dict(LABELS, question="RECALL"):
            self.both(scenario)

    def test_status_while_drafting_hands_the_whole_answer_to_the_new_turn(self):
        async def scenario(room, p):
            room.ag.rewrite = draft()
            reached, release = hold(room, "part", role="work", text=SECOND)
            await finish(room)
            self.assertTrue(reached.is_set())
            self.assertEqual([(sid, str(x)) for sid, x in drain(room)], [(1, FIRST)])
            with voice_says(WRITING):
                await room.submit(p["status"], {})
                await settle()
            release.set()
            await settle()
            self.assertFalse(room.busy)
            self.assertEqual(room.job.visible, ANSWER)
            heard = [str(x) for sid, x in drain(room) if sid == room.seq]
            self.assertEqual("".join(heard), WRITING + ANSWER)

        self.both(scenario)

    def test_status_after_a_heard_sentence_still_gets_an_audible_reply(self):
        async def scenario(room, p):
            room.ag.rewrite = draft()
            reached, release = hold(room, "part", role="work", text=SECOND)
            await finish(room)
            [(_, first)] = drain(room)
            room.playback.sent(1, first)
            room.playback.played(1)  # le navigateur a réellement joué la première phrase
            self.assertTrue(first.passage.started)
            await room.submit(p["status"], {})
            await settle()
            release.set()
            await settle()
            heard = [str(x) for sid, x in drain(room) if sid == room.seq]
            self.assertTrue(heard, "la question de progression reste sans réponse audible")

        self.both(scenario)

    def test_final_answer_during_status_routing_is_spoken_once(self):
        # the final answer arrives while the model reads the status question, or while the voice composes its answer
        def scenario_for(stage):
            async def scenario(room, p):
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                routing, submitting = asyncio.Event(), None
                slow = (watch_router(slow={p["status"]}, gate=routing) if stage == "router"
                        else slow_voice({p["status"]}, routing))
                with slow:
                    try:
                        await finish(room)
                        drain(room)
                        submitting = asyncio.create_task(room.submit(p["status"], {}))
                        await settle()  # la question est encore en cours de routage
                        release.set()
                        await settle()  # la réponse finale arrive pendant ce routage
                        self.assertFalse(room.busy)
                    finally:
                        routing.set()  # sinon la fixture attendrait la tâche secondaire indéfiniment
                        if submitting:
                            await submitting
                        await settle()
                heard = "".join(str(x) for sid, x in drain(room) if sid == room.seq)
                self.assertEqual((heard.count(FIRST), heard.count(SECOND)), (1, 1), "réponse absente ou doublée: " + heard)

            return scenario

        for stage in ("router", "voice"):
            with self.subTest(stage=stage):
                self.both(scenario_for(stage))

    # --- Interruption explicite : pas de relance du même passage ---

    def test_unheard_final_survives_another_question_before_the_first_status(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.ag.rewrite = draft()
            writing, release = hold(room, "part", role="work", text=SECOND)
            routing = asyncio.Event()
            entered = asyncio.Event()

            async def composing(h, text, obs, kind, metric=None):
                if text == p["status"] and not entered.is_set():
                    entered.set()
                    await obs["reading"]()
                    await routing.wait()
                return await compose(h, text, obs, kind, metric)

            with mock.patch.object(conduct.side, "compose", composing):
                try:
                    await finish(room)
                    self.assertTrue(writing.is_set())
                    drain(room)
                    await room.submit(p["status"], {})
                    await settle()
                    self.assertTrue(entered.is_set())
                    release.set()
                    await settle()
                    self.assertFalse(room.busy)
                    await room.submit(p["status"], {})
                finally:
                    routing.set()
                    await settle()
            heard = "".join(str(x) for sid, x in drain(room) if sid == room.seq)
            self.assertEqual(heard.count(FIRST), 1, heard)
            self.assertEqual(heard.count(SECOND), 1, heard)
            self.assertFalse(room.playback.ready())
            self.assertEqual(room.ag.asked, [p["task"]])

        self.both(scenario)

    def test_barge_in_replays_an_unstarted_answer_once(self):
        # Témoin : sans interruption explicite, le mécanisme de reprise fonctionne.
        async def scenario(room, p):
            preserving_cut(room)
            room.playback.begin(0).text = EARLIER
            await room.submit(p["status"], {})
            await settle()
            heard = [str(x) for sid, x in drain(room) if sid == room.seq]
            self.assertEqual(sum(EARLIER in h for h in heard), 1, heard)
            self.assertFalse(room.playback.ready())

        self.both(scenario)

    def test_explicit_interruption_drops_the_preserved_passage(self):
        # a stop drops the answer kept for later, and stops the work with it
        async def scenario(room, p):
            preserving_cut(room)
            room.playback.begin(0).text = EARLIER
            job = room.job
            await room.submit(p["stop"], {})
            await settle()
            with mock.patch.object(conduct.front, "reply", mock.AsyncMock(return_value=IDLE_STATUS)):
                await room.submit(p["status"], {})
                await settle()
            heard = [str(x) for _, x in drain(room)]
            self.assertFalse(any(EARLIER in h for h in heard), heard)
            self.assertEqual(heard, ["D’accord, j’arrête.", IDLE_STATUS])
            self.assertFalse(room.playback.ready())
            self.assertEqual(room.ag.stopped, 1)
            self.assertTrue(job.aborted)

        self.both(scenario)

    def test_explicit_interruption_while_drafting_does_not_restart_the_answer(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.ag.rewrite = draft()
            reached, release = hold(room, "part", role="work", text=SECOND)
            await finish(room)
            self.assertTrue(reached.is_set())
            self.assertEqual([str(x) for _, x in drain(room)], [FIRST])
            job = room.job
            await room.submit(p["stop"], {})
            await settle()
            release.set()
            await settle()
            self.assertFalse(room.busy)
            self.assertTrue(job.aborted)
            self.assertEqual([str(x) for _, x in drain(room)], ["D’accord, j’arrête."])
            self.assertFalse(room.playback.ready())
            # what was written before the stop stays on screen
            self.assertIn(("part", {"id": 1, "text": FIRST, "role": "work"}), room.events)
            self.assertFalse(any(k == "withdraw" for k, _ in room.events))

        self.both(scenario)

    # --- Requêtes de permission ---

    def test_spoken_yes_or_no_during_permission_is_never_consent(self):
        async def scenario(room, p):
            calls, choice, job = record_rpc(room), open_permission(room), room.job
            for word in (p["yes"], p["no"]):
                sid = room.seq + 1
                await room.submit(word, {})
                await settle()
                self.assertEqual(receipts(room, sid)[-1], "Rien lancé")
            self.assertFalse(choice.done())
            # « ... must not reach the model as consent for this or any other action »
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running and not job.aborted)
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_unconfirmed_stop_keeps_accepted_work_visible_but_cancels_the_queue(self):
        async def scenario(room, p):
            job = room.job
            await room.submit(p["later"], {})
            await settle()
            queue_id = room.seq
            self.assertEqual(receipts(room, queue_id)[-1], "En attente")
            await room.submit(p["stop"], {})  # done at once: no question to confirm it
            await settle()
            self.assertFalse(job.aborted)
            self.assertEqual(receipts(room, queue_id)[-1], "Annulé avant envoi")
            await room.submit(p["fix"], {})
            await settle()
            self.assertEqual([x[0] for x in room.ag.steered], [p["fix"]])
            await finish(room)
            self.assertTrue(job.success)
            self.assertEqual(job.visible, DONE)
            self.assertEqual(room.ag.asked, [p["task"]])
            self.assertTrue(room.pending.empty())

        for result in ({"interrupted": False}, TimeoutError()):
            with (
                self.subTest(result=result),
                mock.patch.object(Agent, "stop", side_effect=[result, result]),
            ):
                self.both(scenario)

    def test_unconfirmed_stop_does_not_dismiss_an_open_question(self):
        async def scenario(room, p):
            form = {
                "id": "frm_color",
                "fields": [
                    {
                        "key": "color",
                        "type": "select",
                        "title": "Color?",
                        "options": [
                            {"label": "violet", "value": "violet"},
                            {"label": "orange", "value": "orange"},
                        ],
                    }
                ],
            }
            calls, job = record_rpc(room), room.job
            room.ag.answer = mock.AsyncMock(return_value=True)
            await room.ag.emit("form", form)
            await settle()
            with mock.patch.object(conduct, "action", return_value="cancel"):
                await room.submit(p["stop"], {})
            await settle()
            self.assertFalse(any("/form/" in str(args) for args, _ in calls))
            await room.submit("violet", {})
            await settle()
            room.ag.answer.assert_awaited_once_with(form["id"], {"color": "violet"}, job)
            await finish(room)
            self.assertTrue(job.success)

        with mock.patch.object(Agent, "stop", return_value={"interrupted": False}):
            self.both(scenario)

    def test_unconfirmed_stop_keeps_the_permission_on_screen(self):
        async def scenario(room, p):
            choice, job = open_permission(room), room.job
            await room.submit(p["stop"], {})
            await settle()
            await room.submit(p["yes"], {})
            await settle()
            self.assertFalse(choice.done())
            self.assertFalse(job.aborted)
            close_permission(room, choice, "reject")
            await finish(room)
            self.assertTrue(job.success)

        with mock.patch.object(Agent, "stop", return_value={"interrupted": False}):
            self.both(scenario)

    def test_end_during_an_active_job_does_not_wait_for_another_prompt(self):
        async def scenario(room, p):
            room.dead = True
            await finish(room)
            self.assertFalse(room.busy)
            self.assertTrue(room.worker.done())
            self.assertFalse(room.worker.cancelled())

        self.both(scenario)

    def test_stop_during_permission_never_grants_it(self):
        async def scenario(room, p):
            calls, choice, job = record_rpc(room), open_permission(room), room.job
            await room.submit(p["stop"], {})
            await settle()
            self.assertEqual(room.ag.stopped, 1)  # at once, without a question
            await room.submit(p["yes"], {})  # la boîte est toujours à l'écran
            await settle()
            self.assertFalse(choice.done())
            close_permission(room, choice, "reject")
            self.assertEqual(room.ag.stopped, 1)
            self.assertTrue(job.aborted)
            self.assertFalse(job.running or job.success)
            self.assertEqual(choice.result(), "reject")
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_direct_cancel_during_permission_leaves_it_unanswered(self):
        async def scenario(room, p):
            calls, choice, job = record_rpc(room), open_permission(room), room.job

            def cancel(text):
                return "cancel" if text == p["stop"] else None

            with mock.patch.object(conduct, "action", cancel):
                await room.submit(p["stop"], {})
                await settle()
                self.assertEqual(room.ag.stopped, 1)
                self.assertTrue(job.aborted)
                self.assertFalse(room.busy)
                await room.submit(p["yes"], {})  # la boîte est toujours à l'écran
                await settle()
            self.assertFalse(choice.done())
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_final_answer_during_front_routing_is_not_lost(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.ag.rewrite = draft()
            writing, release = hold(room, "part", role="work", text=SECOND)
            choosing = asyncio.Event()

            async def failing(h, text, *state):  # the model answers late, and without a label
                if text == p["later"]:
                    await choosing.wait()
                return None, 0.0

            await finish(room)
            self.assertTrue(writing.is_set())
            drain(room)
            with mock.patch.object(conduct.router, "route", failing):
                pending = asyncio.create_task(room.submit(p["later"], {}))
                await settle()
                release.set()
                await settle()
                self.assertFalse(room.busy)
                choosing.set()
                await pending
                await settle()
            await room.submit(p["status"], {})
            await settle()
            heard = "".join(str(x) for sid, x in drain(room) if sid == room.seq)
            self.assertEqual((heard.count(FIRST), heard.count(SECOND)), (1, 1), heard)

        self.both(scenario)

    def test_final_answer_during_queue_routing_is_not_destroyed(self):
        async def scenario(room, p):
            preserving_cut(room)
            await defer_via_queue(room, p)
            drain(room)
            await room.submit(p["status"], {})
            await settle()
            heard = "".join(str(x) for sid, x in drain(room) if sid == room.seq)
            self.assertEqual(heard.count(DONE), 1, heard)

        self.both(scenario)

    def test_spoken_yes_during_permission_keeps_the_final_answer_audible(self):
        async def scenario(room, p):
            choice = open_permission(room)
            await room.submit(p["yes"], {})
            await settle()
            close_permission(room, choice, "once")
            spoken(room)
            await finish(room)
            self.assertEqual(spoken(room), [DONE])

        self.both(scenario)

    # --- Accords flous : ni consentement, ni nouveau travail ---

    def with_vague(self, scenario):
        # Pire cas : le routeur classerait ces phrases comme consigne à transmettre.
        with (
            mock.patch.dict(LABELS, vague="ADD", useful="ADD"),
            mock.patch.dict(PHRASES["fr"], vague=VAGUE["fr"], useful=USEFUL["fr"]),
            mock.patch.dict(PHRASES["en"], vague=VAGUE["en"], useful=USEFUL["en"]),
        ):
            self.both(scenario)

    def test_assent_covers_only_a_bare_or_barely_completed_yes(self):
        cases = {
            "ff_siwis": (
                ("oui", "Oui, vas-y !", "Oui, c’est bon.", "je confirme", "Vas-y, je confirme."),
                (
                    "Oui, ajoute des tests.",
                    "Oui, pourquoi ?",
                    "Oui, mets violet.",
                    "Non, mets du bleu.",
                ),
            ),
            "af_heart": (
                ("yes", "Yes, go ahead.", "yes I confirm", "Go ahead."),
                ("Yes, add some tests.", "Yes, why?", "Yes, use purple.", "No, use blue."),
            ),
        }
        for voice, (vague, other) in cases.items():
            with sl.use(voice):
                for text in vague + other:
                    with self.subTest(voice=voice, text=text):
                        self.assertEqual(conduct.assent(text), text in vague)

    def test_vague_yes_during_permission_is_neither_consent_nor_work(self):
        async def scenario(room, p):
            calls, choice = record_rpc(room), open_permission(room)
            await room.submit(p["vague"], {})
            await settle()
            self.assertEqual(receipts(room, room.seq)[-1], "Rien lancé")
            self.assertFalse(choice.done())
            self.assertTrue(room.job.running)
            self.assert_nothing_forwarded(room, p, calls)

        self.with_vague(scenario)

    def test_instructions_during_permission_still_reach_the_running_job(self):
        async def scenario(room, p):
            calls, choice, job = record_rpc(room), open_permission(room), room.job
            for key in ("useful", "fix"):
                await room.submit(p[key], {})
                await settle()
            self.assertEqual([text for text, _ in room.ag.steered], [p["useful"], p["fix"]])
            self.assertEqual(list(job.corrections), [p["useful"], p["fix"]])
            self.assertFalse(choice.done())
            self.assertFalse(any("/permission/" in str(args) for args, _ in calls), calls)

        self.with_vague(scenario)


if __name__ == "__main__":
    unittest.main()

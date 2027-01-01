"""Offline tests for the live voice routing in conduct.py, in French and English.

No model, GPU, network or audio: every collaborator of Conduct is a stub.
Run with: python -m unittest tests.live.test_conduct
"""

import asyncio
import re
import sys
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
        yes="yes",
        no="no",
    ),
}
# Label returned by the stubbed model router for each utterance.
LABELS = dict(
    question="QUESTION",
    fix="STEER",
    status="INFO",
    mute="MUET",
    mute_fix="MUET+STEER",
    later="QUEUE",
    stop="ARRET",
)
ROUTED = []


async def route(h, text, obs, metric=None):
    ROUTED.append((text, obs))
    p = PHRASES[sl.lang()]
    kind = LABELS[next(k for k, v in p.items() if v == text)]
    if kind == "QUESTION":
        await obs["reading"]()  # read-only answers release the turn order, like side.route
    return kind, p["answer"] if kind == "QUESTION" else ""


async def recall(h, text, obs, metric=None):
    return "INCONNU", ""


async def no_hint(text):
    return "answer"


async def no_choice(h, text):
    return None, 0.0


async def no_reply(room, kind, text):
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
    "side": module("side", route=route, recall=recall, hint=no_hint),
    "front": module(
        "front",
        decider=SimpleNamespace(alpha=True),
        choose=no_choice,
        destination=lambda k, p: k,
        reply=no_reply,
    ),
    "cues": module("cues", Cues=Cues, THINK_AFTER=1.08, may_announce=never),
}

with (
    mock.patch.object(sys, "path", [str(ROOT), *sys.path]),
    mock.patch.dict(sys.modules, STUBS),
):
    sys.modules.pop("conduct", None)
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
            self.assertEqual(receipts(room, 2)[-1], "Répondu, rien lancé")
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

    def test_clarification_does_not_send_an_ambiguous_fragment_on_a_later_turn(self):
        async def scenario(room, p):
            response = "Peux-tu reformuler ?"
            with mock.patch.object(
                sys.modules["side"], "route", return_value=("CLARIFY", response)
            ):
                await room.submit(p["question"], {})
                await settle()
            self.assertEqual(receipts(room, 2)[-1], "Rien lancé")
            self.assertEqual(spoken(room), [response])
            self.assertEqual(room.ag.steered, [])
            self.assertFalse(room.recent_side)
            self.assertFalse(room.reference_questions)
            self.assertTrue(room.job.running)
            await room.submit(p["fix"], {})
            await settle()
            self.assertEqual(room.ag.steered[-1][0], p["fix"])
            await finish(room)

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
                    self.assertEqual(msg, "Annulé avant envoi")
                    self.assertEqual(receipts(room, job.id)[-1], msg)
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

    def test_stop_needs_confirmation_and_only_yes_cancels(self):
        async def scenario(room, p):
            job = room.job
            await room.submit(p["stop"], {})
            await settle()
            self.assertEqual(receipts(room, 2)[-1], "À confirmer")
            self.assertIsNotNone(room.confirm)
            await room.submit(p["no"], {})
            await settle()
            self.assertIn(("note", {"text": "Le travail continue"}), room.events)
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running)
            await room.submit(p["stop"], {})
            await settle()
            await room.submit(p["yes"], {})
            await settle()
            self.assertEqual(room.ag.stopped, 1)
            self.assertTrue(job.aborted)
            self.assertFalse(job.running or job.success)
            self.assertEqual(
                job.state(),
                "Interruption confirmée. Les actions déjà faites restent en place.",
            )

        self.both(scenario)


FIRST, SECOND = "First sentence. ", "Second sentence."
ANSWER = FIRST + SECOND
EARLIER = "Earlier answer."
# Accord flou et consigne utile qui commencent tous deux par « oui ».
VAGUE = {"fr": "Oui, vas-y.", "en": "Yes, go ahead."}
USEFUL = {"fr": "Oui, mets violet.", "en": "Yes, use purple."}
ASK = "Dois-je interrompre le travail ? Dis oui ou non."
PAUSE = {"fr": "Attends, tais-toi.", "en": "Hold on, be quiet."}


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


async def defer_via_queue(room, p):
    """Delay routing a second instruction until the first result is complete."""
    routing = asyncio.Event()

    async def slow_route(h, text, obs, metric=None):
        if text == p["later"]:
            await routing.wait()
        return await route(h, text, obs, metric)

    with mock.patch.object(conduct.side, "route", slow_route):
        try:
            await room.submit(p["later"], {})
            await settle()
            await finish(room)
        finally:
            routing.set()
            await settle()


class ConductInterruptionTest(unittest.TestCase):
    def test_reply_completing_during_spoken_resume_is_delivered_once(self):
        def scenario_for(heard):
            async def scenario(room, p):
                preserving_cut(room)
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                await finish(room)
                self.assertTrue(reached.is_set())
                queued = drain(room)
                room.playback.sent(9, queued[0][1])
                await room.submit(p["pause"], {})
                await settle()
                if heard == "before":
                    room.playback.played(9)
                routed = asyncio.Event()

                async def unmute(h, text, obs, metric=None):
                    await routed.wait()
                    return "VOIX", ""

                with (
                    mock.patch.object(conduct.front, "destination", return_value="VOIX"),
                    mock.patch.object(conduct.side, "route", unmute),
                ):
                    try:
                        await room.submit(
                            "Tu peux reparler." if sl.lang() == "fr" else "You can talk again.", {}
                        )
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
                        await settle()
                reply = "".join(str(x) for _, x in drain(room))
                self.assertEqual(reply.count(ANSWER), 0 if heard else 1, reply)
                self.assert_nothing_forwarded(room, p, [])
                self.assertFalse(room.playback.ready())

            return scenario

        for heard in ("before", "during", None):
            with self.subTest(heard=heard):
                self.with_pause(scenario_for(heard))

    def test_explicit_resume_can_recover_an_unheard_reply_during_a_pause(self):
        def scenario_for(stage, heard=False):
            async def scenario(room, p):
                preserving_cut(room)
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                await finish(room)
                self.assertTrue(reached.is_set())
                queued = drain(room)
                self.assertEqual(len(queued), 1)
                room.playback.sent(9, queued[0][1])
                routed = asyncio.Event()

                async def pause(h, text, obs, metric=None):
                    await routed.wait()
                    return "PAUSE", ""

                with mock.patch.object(conduct.side, "route", pause):
                    try:
                        await room.submit(p["pause"], {})
                        await settle()
                        gates = (release, routed) if stage == "routing" else (routed, release)
                        for gate in gates:
                            gate.set()
                            await settle()
                    finally:
                        release.set()
                        routed.set()
                self.assertFalse(room.busy)
                self.assertEqual(drain(room), [])
                self.assertFalse(room.playback.ready())
                if heard:
                    room.playback.played(9)  # late browser receipt, after the pause
                with mock.patch.object(conduct.front, "destination", return_value="VOIX"):
                    await room.submit(
                        "Tu peux reparler." if sl.lang() == "fr" else "You can talk again.", {}
                    )
                    await settle()
                reply = "".join(str(x) for _, x in drain(room))
                self.assertEqual(reply.count(ANSWER), 0 if heard else 1, reply)
                self.assert_nothing_forwarded(room, p, [])
                self.assertFalse(room.playback.ready())

            return scenario

        for stage in ("routing", "drafting"):
            for heard in (False, True):
                with self.subTest(stage=stage, heard=heard):
                    self.with_pause(scenario_for(stage, heard))

    def test_resume_while_drafting_after_a_form_closes(self):
        def scenario_for(heard):
            async def scenario(room, p):
                preserving_cut(room)
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                await finish(room)
                self.assertTrue(reached.is_set())
                queued = drain(room)
                room.playback.sent(9, queued[0][1])
                # Recently closed forms route speech controls directly.
                room.expired_field = (float("inf"), ())
                try:
                    with mock.patch.object(conduct.front, "destination", return_value="PAUSE"):
                        await room.submit(p["pause"], {})
                    await settle()
                    self.assertTrue(room.busy)
                    self.assertEqual(drain(room), [])
                    if heard:
                        room.playback.played(9)
                    with mock.patch.object(conduct.front, "destination", return_value="VOIX"):
                        await room.submit(
                            "Tu peux reparler." if sl.lang() == "fr" else "You can talk again.", {}
                        )
                    await settle()
                finally:
                    release.set()
                await settle()
                self.assertFalse(room.busy)
                reply = "".join(str(x) for _, x in drain(room))
                self.assertEqual(reply.count(ANSWER), 0 if heard else 1, reply)
                self.assert_nothing_forwarded(room, p, [])
                self.assertFalse(room.playback.ready())

            return scenario

        for heard in (False, True):
            with self.subTest(heard=heard):
                self.with_pause(scenario_for(heard))

    def test_later_voice_enable_does_not_revive_a_stale_paused_reply(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.playback.begin(0).text = EARLIER
            await room.submit(p["pause"], {})
            await settle()
            await room.submit(p["status"], {})
            await settle()
            await finish(room)
            drain(room)
            with mock.patch.object(conduct.front, "destination", return_value="VOIX"):
                await room.submit(
                    "Tu peux reparler." if sl.lang() == "fr" else "You can talk again.", {}
                )
                await settle()
            self.assertNotIn(EARLIER, "".join(str(x) for _, x in drain(room)))
            self.assert_nothing_forwarded(room, p, [])

        self.with_pause(scenario)

    def test_resume_with_another_voice_request_in_flight_reads_the_result_once(self):
        async def scenario(room, p):
            preserving_cut(room)
            await room.submit(p["pause"], {})
            await settle()
            await finish(room)
            self.assertTrue(room.playback.ready())
            drain(room)
            room.side_ids.add(2)
            resume = "Tu peux reparler." if sl.lang() == "fr" else "You can talk again."
            with (
                mock.patch.object(conduct.front, "destination", return_value="VOIX"),
                mock.patch.object(conduct.side, "route", return_value=("VOIX", "")),
            ):
                await room.submit(resume, {})
                await settle()
            room.side_ids.discard(2)
            heard = "".join(str(x) for _, x in drain(room))
            self.assertEqual(heard.count(DONE), 1, heard)
            self.assertFalse(room.playback.ready())
            self.assert_nothing_forwarded(room, p, [])

        self.with_pause(scenario)

    def test_resume_after_pause_keeps_the_unheard_final_answer(self):
        async def scenario(room, p):
            preserving_cut(room)
            await room.submit(p["pause"], {})
            await settle()
            await finish(room)
            self.assertFalse(room.busy)
            self.assertTrue(room.playback.ready())
            drain(room)
            resume = "Tu peux reparler." if sl.lang() == "fr" else "You can talk again."
            with mock.patch.object(conduct.front, "destination", return_value="VOIX"):
                await room.submit(resume, {})
                await settle()
            heard = "".join(str(x) for _, x in drain(room))
            self.assertEqual(heard.count(DONE), 1, heard)
            self.assertFalse(room.playback.ready())
            self.assert_nothing_forwarded(room, p, [])

        self.with_pause(scenario)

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
                await room.submit(p["status"], {})
                await settle()
                self.assertNotIn(DONE, "".join(str(x) for _, x in drain(room)))
                self.assertFalse(room.playback.ready())

            return scenario

        for key in ("pause", "mute"):
            with self.subTest(silence=key):
                self.with_pause(scenario_for(key))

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

    def with_pause(self, scenario):
        with (
            mock.patch.dict(LABELS, pause="PAUSE"),
            mock.patch.dict(PHRASES["fr"], pause=PAUSE["fr"]),
            mock.patch.dict(PHRASES["en"], pause=PAUSE["en"]),
        ):
            self.both(scenario)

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
            with mock.patch.object(conduct.front, "destination", return_value="REMEMBER"):
                await room.submit(p["question"], {})
                await settle()
            self.assertFalse(room.busy)
            self.assertEqual(room.ag.asked, [p["task"]])
            self.assertEqual(receipts(room, room.seq)[-1], "Répondu, rien lancé")

        self.both(scenario)

    def test_status_while_drafting_hands_the_whole_answer_to_the_new_turn(self):
        async def scenario(room, p):
            room.ag.rewrite = draft()
            reached, release = hold(room, "part", role="work", text=SECOND)
            await finish(room)
            self.assertTrue(reached.is_set())
            self.assertEqual([(sid, str(x)) for sid, x in drain(room)], [(1, FIRST)])
            await room.submit(p["status"], {})
            await settle()
            release.set()
            await settle()
            self.assertFalse(room.busy)
            self.assertEqual(room.job.visible, ANSWER)
            heard = [str(x) for sid, x in drain(room) if sid == room.seq]
            self.assertEqual("".join(heard), "Je rédige ma réponse." + ANSWER)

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
        async def scenario(room, p):
            room.ag.rewrite = draft()
            reached, release = hold(room, "part", role="work", text=SECOND)
            routing = asyncio.Event()

            async def slow_route(h, text, obs, metric=None):
                if text == p["status"]:
                    await routing.wait()
                return await route(h, text, obs, metric)

            with mock.patch.object(conduct.side, "route", slow_route):
                try:
                    await finish(room)
                    drain(room)
                    await room.submit(p["status"], {})
                    await settle()  # la question est encore en cours de routage
                    release.set()
                    await settle()  # la réponse finale arrive pendant ce routage
                    self.assertFalse(room.busy)
                finally:
                    routing.set()  # sinon la fixture attendrait la tâche secondaire indéfiniment
                    await settle()
            heard = [str(x) for sid, x in drain(room) if sid == room.seq]
            self.assertEqual("".join(heard), ANSWER, "réponse absente ou doublée")

        self.both(scenario)

    # --- Interruption explicite : pas de relance du même passage ---

    def test_unheard_final_survives_another_question_before_the_first_status(self):
        async def scenario(room, p):
            preserving_cut(room)
            room.ag.rewrite = draft()
            writing, release = hold(room, "part", role="work", text=SECOND)
            routing = asyncio.Event()
            entered = asyncio.Event()

            async def slow_route(h, text, obs, metric=None):
                if text == p["status"] and not entered.is_set():
                    entered.set()
                    await routing.wait()
                return await route(h, text, obs, metric)

            with mock.patch.object(conduct.side, "route", slow_route):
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
        def scenario_for(key):
            async def scenario(room, p):
                preserving_cut(room)
                room.playback.begin(0).text = EARLIER
                await room.submit(p[key], {})
                await settle()
                await room.submit(p["status"], {})
                await settle()
                heard = [str(x) for _, x in drain(room)]
                self.assertFalse(any(EARLIER in h for h in heard), heard)
                self.assertFalse(room.playback.ready())
                self.assertEqual(room.ag.stopped, 0)
                self.assertTrue(room.job.running)

            return scenario

        for key in ("pause", "stop"):
            with self.subTest(interruption=key):
                self.with_pause(scenario_for(key))

    def test_explicit_interruption_while_drafting_does_not_restart_the_answer(self):
        def scenario_for(key):
            async def scenario(room, p):
                preserving_cut(room)
                room.ag.rewrite = draft()
                reached, release = hold(room, "part", role="work", text=SECOND)
                await finish(room)
                self.assertTrue(reached.is_set())
                self.assertEqual([str(x) for _, x in drain(room)], [FIRST])
                await room.submit(p[key], {})
                await settle()
                release.set()
                await settle()
                self.assertFalse(room.busy)
                self.assertEqual(room.job.visible, ANSWER)  # le texte reste affiché
                heard = [str(x) for _, x in drain(room)]
                self.assertFalse(
                    any(FIRST.strip() in h or SECOND.strip() in h for h in heard), heard
                )
                self.assertFalse(room.playback.ready())

            return scenario

        for key in ("pause", "stop"):
            with self.subTest(interruption=key):
                self.with_pause(scenario_for(key))

    # --- Requêtes de permission ---

    def test_spoken_yes_or_no_during_permission_is_never_consent(self):
        async def scenario(room, p):
            calls, choice, job = record_rpc(room), open_permission(room), room.job
            self.assertIsNone(room.confirm)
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
            await room.submit(p["stop"], {})
            await settle()
            await room.submit(p["yes"], {})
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

    def test_confirmed_cancel_during_permission_never_grants_it(self):
        async def scenario(room, p):
            calls, choice, job = record_rpc(room), open_permission(room), room.job
            await room.submit(p["stop"], {})
            await settle()
            await room.submit(p["yes"], {})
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

            async def slow_choose(h, text):
                if text == p["later"]:
                    await choosing.wait()
                return None, 0.0

            await finish(room)
            self.assertTrue(writing.is_set())
            drain(room)
            with mock.patch.object(conduct.front, "choose", slow_choose):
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
            routing = asyncio.Event()

            async def slow_route(h, text, obs, metric=None):
                if text == p["later"]:
                    await routing.wait()
                return await route(h, text, obs, metric)

            with mock.patch.object(conduct.side, "route", slow_route):
                try:
                    await room.submit(p["later"], {})
                    await settle()
                    await finish(room)
                    routing.set()
                    await settle()
                finally:
                    routing.set()
                    await settle()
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
            mock.patch.dict(LABELS, vague="STEER", useful="STEER"),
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

    def test_vague_yes_to_the_cancel_question_asks_again_and_sends_nothing(self):
        async def scenario(room, p):
            calls, job = record_rpc(room), room.job
            await room.submit(p["stop"], {})
            await settle()
            await room.submit(p["vague"], {})
            await settle()
            self.assertEqual(receipts(room, room.seq)[-1], "À confirmer")
            self.assertIn(("part", {"id": room.seq, "text": ASK, "role": "voice"}), room.events)
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running and not job.aborted)
            self.assert_nothing_forwarded(room, p, calls)
            await room.submit(p["yes"], {})  # la question reste armée jusqu’à son échéance
            await settle()
            self.assertEqual(room.ag.stopped, 1)
            self.assertTrue(job.aborted)
            self.assert_nothing_forwarded(room, p, calls)

        self.with_vague(scenario)

    def test_vague_yes_after_the_task_ended_starts_no_new_job(self):
        async def scenario(room, p):
            await room.submit(p["stop"], {})
            await settle()
            await finish(room)  # la tâche se termine pendant que la question attend
            self.assertFalse(room.busy)
            await room.submit(p["vague"], {})
            await settle()
            self.assertEqual(receipts(room, room.seq)[-1], "Rien lancé")
            self.assertEqual(room.ag.asked, [p["task"]])
            self.assertTrue(room.pending.empty())

        self.with_vague(scenario)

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

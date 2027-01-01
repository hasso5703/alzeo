"""Contrats des commandes vocales d’Alzeo Live, en simulation hors ligne.

1. Une commande explicite de silence (MUTE, ou STOP : « Attends, tais-toi. »)
   ne devient jamais une réponse à un formulaire, ouvert ou tout juste fermé,
   ni une requête OpenCode pendant une réponse directe. STOP arrête aussi le
   travail et retire sa question, sans rien demander.
2. Un « oui » oral ne donne jamais une autorisation, et rien ne propose plus
   d’arrêt à confirmer : un arrêt est fait tout de suite.

Aucun modèle, GPU, réseau ni audio, aucune dépendance nouvelle : on réutilise
les doubles de test_conduct (Room, Agent, Decider, open_permission, record_rpc).
Lancer : python -m unittest tests.live.test_conduct_contracts
"""

import asyncio
import unittest
from unittest import mock

try:
    from . import test_conduct as base
except ImportError:  # exécution directe depuis tests/live
    import test_conduct as base

conduct, sl = base.conduct, base.sl
settle, receipts, spoken = base.settle, base.receipts, base.spoken

EXTRA = {
    "fr": dict(
        wait="Attends, tais-toi.",
        hush="Chut, silence.",
        chat="Explique-moi comment marche ta voix.",
        audio="Je n’entends rien, tu as parlé ?",
    ),
    "en": dict(
        wait="Hold on, be quiet.",
        hush="Quiet, please.",
        chat="Explain how your voice works.",
        audio="I heard nothing, did you speak?",
    ),
}
# Le label que le routeur donne à ces phrases (router.LETTERS) ; « attends » est un arrêt.
LABELS = dict(wait="STOP", hush="MUTE", chat="TALK", audio="TALK")
SILENCES = ("mute", "wait")
STOPPED = "D’accord, j’arrête."


def held_reply(release, p):
    """Réponse directe (front.reply) qui reste en cours jusqu’à libération."""

    async def reply(room, kind, text, said=None):
        await release.wait()
        return p["answer"]

    return reply


def choice_form():
    return {
        "id": "form_1",
        "fields": [
            {
                "key": "choice",
                "type": "select",
                "title": "Quelle option ?",
                "options": [
                    {"label": "Alpha", "value": "alpha"},
                    {"label": "Beta", "value": "beta"},
                ],
            }
        ],
    }


def free_form():
    return {"id": "form_2", "fields": [{"key": "name", "type": "text", "title": "Quel nom ?"}]}


class ContractAgent(base.Agent):
    """Agent de test_conduct qui garde emit (pour poser une question) et les réponses de formulaire."""

    def __init__(self):
        super().__init__()
        self.emits, self.answers = [], []

    async def ask(self, text, emit, job):
        self.emits.append(emit)
        await super().ask(text, emit, job)

    async def answer(self, form_id, values, owner):
        self.answers.append((form_id, dict(values)))
        return True


async def ask_form(room, form):
    """OpenCode pose une question pendant que l’outil shell tourne encore."""
    await room.ag.emits[-1]("form", form)
    await settle()


class ContractCase(unittest.TestCase):
    session = base.ConductRoutingTest.session
    run_both = base.ConductRoutingTest.both
    assert_nothing_forwarded = base.ConductInterruptionTest.assert_nothing_forwarded

    def both(self, scenario):
        with (
            mock.patch.object(base, "Agent", ContractAgent),
            mock.patch.dict(base.LABELS, LABELS),
            mock.patch.dict(base.PHRASES["fr"], EXTRA["fr"]),
            mock.patch.dict(base.PHRASES["en"], EXTRA["en"]),
        ):
            self.run_both(scenario)


class SilenceContractTest(ContractCase):
    def each_silence(self, scenario_for):
        for key in SILENCES:
            with self.subTest(silence=key):
                self.both(scenario_for(key))

    def expect_silence(self, room, key, sid, job):
        """Muted, the work goes on in text; stopped, the work stops too, without a question."""
        if key == "mute":
            self.assertFalse(room.want)
            self.assertEqual(receipts(room, sid)[-1], "Silence")
            self.assertTrue(job.running)
        else:
            self.assertTrue(room.want)
            self.assertEqual(room.ag.stopped, 1)
            self.assertTrue(job.aborted)
            said = [d["text"] for k, d in room.events if k == "part" and d["id"] == sid and d["role"] == "voice"]
            self.assertEqual(said, [STOPPED])

    def expect_withdrawn(self, room, calls, form_id):
        """A stopped task's question is withdrawn, never answered."""
        self.assertIsNone(room.form)
        self.assertIn(
            ((room.ag.sess + "/form/" + form_id + "?message=Cancelled",), {"method": "DELETE"}), calls
        )

    def test_silence_during_open_form_is_not_an_answer(self):
        def scenario_for(key):
            async def scenario(room, p):
                job, calls = room.job, base.record_rpc(room)
                await ask_form(room, choice_form())
                sid = room.seq + 1
                await room.submit(p[key], {})
                await settle()
                self.assertEqual(room.ag.answers, [], "silence envoyé comme réponse")
                self.expect_silence(room, key, sid, job)
                self.assert_nothing_forwarded(room, p, calls)
                if key != "mute":
                    self.expect_withdrawn(room, calls, "form_1")
                    return
                self.assertIsNotNone(room.form, "question consommée par le silence")
                form, index, values, owner = room.form
                self.assertEqual((form["id"], index, values), ("form_1", 0, {}))
                self.assertIs(owner, job)
                # La question reste ouverte : un vrai choix y répond toujours.
                await room.submit("Alpha", {})
                await settle()
                self.assertEqual(room.ag.answers, [("form_1", {"choice": "alpha"})])

            return scenario

        self.each_silence(scenario_for)

    def test_option_label_still_answers_open_form(self):
        # Témoin : le chemin normal du formulaire.
        async def scenario(room, p):
            await ask_form(room, choice_form())
            sid = room.seq + 1
            await room.submit("Alpha", {})
            await settle()
            self.assertEqual(room.ag.answers, [("form_1", {"choice": "alpha"})])
            self.assertIsNone(room.form)
            self.assertEqual(receipts(room, sid)[-1], "Réponse prise en compte")
            self.assertTrue(room.want)
            self.assert_nothing_forwarded(room, p, [])

        self.both(scenario)

    def test_silence_right_after_a_closed_question_is_still_silence(self):
        async def scenario(room, p):
            await ask_form(room, free_form())
            await room.ag.emits[-1]("form_closed", "form_2")
            await settle()
            self.assertIsNone(room.form)
            self.assertIsNotNone(room.expired_field)
            sid = room.seq + 1
            await room.submit(p["hush"], {})  # court, sans « ? » : ressemble à une réponse tardive
            await settle()
            self.assertFalse(room.want, "silence pris pour une réponse à la question close")
            self.assertEqual(receipts(room, sid)[-1], "Silence")
            self.assertEqual(room.ag.answers, [])
            self.assert_nothing_forwarded(room, p, [])

        self.both(scenario)

    def test_silence_during_direct_reply_sends_nothing_to_opencode(self):
        def scenario_for(key):
            async def scenario(room, p):
                await base.finish(room)
                self.assertFalse(room.busy)
                spoken(room)
                replying = asyncio.Event()
                with mock.patch.object(conduct.front, "reply", held_reply(replying, p)):
                    try:
                        await room.submit(p["chat"], {})
                        await settle()
                        direct = room.seq
                        self.assertTrue(room.sides, "réponse directe attendue en cours")
                        sid = room.seq + 1
                        await room.submit(p[key], {})
                        await settle()
                        self.assertEqual(room.ag.asked, [p["task"]], "silence envoyé à OpenCode")
                        self.assertFalse(room.busy)
                        self.assertTrue(room.pending.empty())
                        if key == "mute":
                            self.assertFalse(room.want)
                            self.assertEqual(receipts(room, sid)[-1], "Silence")
                        else:  # nothing runs: the stop silences and says so
                            self.assertTrue(room.want)
                            self.assertEqual(receipts(room, sid), ["Arrêté"])
                    finally:
                        replying.set()  # sinon la fixture attendrait la réponse directe
                        await settle()
                # La réponse directe reste affichée mais n’est plus lue.
                self.assertIn(
                    ("part", {"id": direct, "text": p["answer"], "role": "voice"}), room.events
                )
                self.assertEqual(spoken(room), [] if key == "mute" else [STOPPED])
                self.assertEqual(room.ag.asked, [p["task"]])

            return scenario

        self.each_silence(scenario_for)

    def test_silence_during_direct_reply_while_working_stays_local(self):
        # Témoin : pendant un travail, la voix compose sa réponse ; le silence est lu par le routeur et reste local.
        async def scenario(room, p):
            job = room.job
            replying = asyncio.Event()
            with base.slow_voice({p["audio"]}, replying):
                try:
                    await room.submit(p["audio"], {})
                    await settle()
                    self.assertTrue(room.sides)
                    sid = room.seq + 1
                    await room.submit(p["mute"], {})
                    await settle()
                    self.assertFalse(room.want)
                    self.assertEqual(receipts(room, sid)[-1], "Silence")
                    self.assertTrue(job.running)
                    self.assertTrue(room.pending.empty())
                    self.assert_nothing_forwarded(room, p, [])
                finally:
                    replying.set()
                    await settle()
            self.assertEqual(spoken(room), [])

        self.both(scenario)

    def question_during_triage(self, key):
        """OpenCode asks a question while the model still reads the silence: (room, p, sid, job, calls) after it."""

        async def scenario(room, p):
            job, gate = room.job, asyncio.Event()

            async def cut(preserve=False):
                room.playback.interrupt(preserve)
                spoken(room)

            room.cut = cut
            calls = base.record_rpc(room)
            sid = room.seq + 1
            with base.watch_router(slow={p[key]}, gate=gate):
                submitting = asyncio.create_task(room.submit(p[key], {}))
                try:
                    await settle()
                    await ask_form(room, choice_form())
                finally:
                    gate.set()
                    await submitting
                    await settle()
            return room, p, sid, job, calls

        return scenario

    def test_silence_while_a_question_opens_during_triage(self):
        def scenario_for(key):
            async def scenario(room, p):
                room, p, sid, job, calls = await self.question_during_triage(key)(room, p)
                self.expect_silence(room, key, sid, job)
                self.assert_nothing_forwarded(room, p, calls)
                if key != "mute":
                    self.expect_withdrawn(room, calls, "form_1")
                    return
                self.assertEqual(spoken(room), [])
                form, index, values, owner = room.form
                self.assertEqual((form["id"], index, values), ("form_1", 0, {}))
                self.assertIs(owner, job)

            return scenario

        self.each_silence(scenario_for)

    def test_a_stop_while_a_question_opens_reads_nothing_more(self):
        # silence now: the question withdrawn with the task is not read out after "Attends, tais-toi."
        async def scenario(room, p):
            room, p, sid, job, calls = await self.question_during_triage("wait")(room, p)
            self.assertTrue(job.aborted)
            self.assertEqual(spoken(room), [STOPPED])

        self.both(scenario)

    def test_silence_after_a_final_answer_arrived_during_triage(self):
        def scenario_for(key):
            async def scenario(room, p):
                base.preserving_cut(room)
                room.ag.rewrite = base.draft()
                _, release = base.hold(room, "part", role="work", text=base.SECOND)
                gate = asyncio.Event()
                await base.finish(room)
                spoken(room)
                with base.watch_router(slow={p[key]}, gate=gate):
                    submitting = asyncio.create_task(room.submit(p[key], {}))
                    try:
                        await settle()
                        release.set()
                        await settle()
                        self.assertFalse(room.busy)
                        self.assertTrue(room.playback.ready())
                    finally:
                        gate.set()
                        await submitting
                        await settle()
                self.assertEqual(spoken(room), [] if key == "mute" else [STOPPED])
                self.assertFalse(room.playback.ready())
                self.assertEqual(room.ag.asked, [p["task"]])

            return scenario

        self.each_silence(scenario_for)


class ConfirmationContractTest(ContractCase):
    def test_a_stop_while_a_permission_is_shown_is_done_at_once(self):
        async def scenario(room, p):
            calls, choice, job = base.record_rpc(room), base.open_permission(room), room.job
            sid = room.seq + 1
            await room.submit(p["stop"], {})
            await settle()
            self.assertEqual(room.ag.stopped, 1, "l’arrêt attend encore une confirmation")
            self.assertTrue(job.aborted)
            self.assertFalse(job.running or job.success)
            self.assertEqual([d["text"] for k, d in room.events if k == "part" and d["id"] == sid], [STOPPED])
            self.assertFalse(choice.done(), "l’autorisation a été tranchée hors de l’écran")
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_yes_or_no_during_permission_is_never_forwarded(self):
        async def scenario(room, p):
            calls, choice, job = base.record_rpc(room), base.open_permission(room), room.job
            for word in (p["yes"], p["no"]):
                sid = room.seq + 1
                await room.submit(word, {})
                await settle()
                self.assertEqual(receipts(room, sid)[-1], "Rien lancé")
            self.assertFalse(choice.done())
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running and not job.aborted)
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_yes_routed_while_a_permission_opens_is_not_steered(self):
        async def scenario(room, p):
            calls, job, choice = base.record_rpc(room), room.job, None
            routing = asyncio.Event()

            with (
                base.watch_router(slow={p["yes"]}, gate=routing),
                mock.patch.dict(base.LABELS, yes="ADD"),  # le routeur y verrait un feu vert
                # the race under test is in the routing: a bare yes is not taken for an acknowledgement here
                mock.patch.object(conduct.address, "backchannel", return_value=False),
            ):
                sid = room.seq + 1
                # aucune autorisation ouverte à cet instant
                submitting = asyncio.create_task(room.submit(p["yes"], {}))
                try:
                    await settle()
                    choice = base.open_permission(room)  # elle s’ouvre pendant le routage
                    routing.set()
                    await settle()
                finally:
                    routing.set()
                    await submitting
                    await settle()
            self.assertEqual(room.ag.steered, [], "oui transmis au modèle pendant l’autorisation")
            self.assertFalse(choice.done())
            self.assertEqual(receipts(room, sid)[-1], "Rien lancé")
            self.assertTrue(job.running)
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)


if __name__ == "__main__":
    unittest.main()

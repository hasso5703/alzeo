"""Contrats des commandes vocales d’Alzeo Live, en simulation hors ligne.

1. Une commande explicite de silence (MUET, PAUSE) ne devient jamais une réponse
   à un formulaire, ouvert ou tout juste fermé, ni une requête OpenCode pendant
   une réponse directe.
2. Un « oui » oral ne donne jamais une autorisation ; il peut confirmer l’arrêt
   que la voix vient de proposer.

Aucun modèle, GPU, réseau ni audio, aucune dépendance nouvelle : on réutilise
les doubles de test_conduct (Room, Agent, route, open_permission, record_rpc).
Lancer : python -m unittest tests.live.test_conduct_contracts
"""

import asyncio
import time
import types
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
        pause="Attends, tais-toi.",
        hush="Chut, silence.",
        chat="Explique-moi comment marche ta voix.",
        audio="Je n’entends rien, tu as parlé ?",
    ),
    "en": dict(
        pause="Hold on, be quiet.",
        hush="Quiet, please.",
        chat="Explain how your voice works.",
        audio="I heard nothing, did you speak?",
    ),
}
# Classe donnée par le routeur frontal (front.choose). Toute autre phrase : aucune.
FRONT = dict(mute="MUET", pause="PAUSE", hush="MUET", chat="CHAT", audio="AUDIO")
SILENCES = ("mute", "pause")


async def front_choose(h, text):
    p = base.PHRASES[sl.lang()]
    kind = next((kind for key, kind in FRONT.items() if p.get(key) == text), None)
    return kind, (0.99 if kind else 0.0)


def held_reply(release, p):
    """Réponse directe (front.reply) qui reste en cours jusqu’à libération."""

    async def reply(room, kind, text):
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
            mock.patch.object(conduct.front, "choose", front_choose),
            mock.patch.dict(base.LABELS, pause="PAUSE", hush="MUET"),
            mock.patch.dict(base.PHRASES["fr"], EXTRA["fr"]),
            mock.patch.dict(base.PHRASES["en"], EXTRA["en"]),
        ):
            self.run_both(scenario)


class SilenceContractTest(ContractCase):
    def each_silence(self, scenario_for):
        for key in SILENCES:
            with self.subTest(silence=key):
                self.both(scenario_for(key))

    def expect_silence(self, room, key, sid):
        if FRONT[key] == "PAUSE":
            self.assertTrue(room.want)
            self.assertEqual(receipts(room, sid)[-1], "Voix · sans nouvel ordre")
        else:
            self.assertFalse(room.want)
            self.assertEqual(receipts(room, sid)[-1], "Voix · silence")

    def test_silence_during_open_form_is_not_an_answer(self):
        def scenario_for(key):
            async def scenario(room, p):
                job = room.job
                await ask_form(room, choice_form())
                sid = room.seq + 1
                await room.submit(p[key], {})
                await settle()
                self.assertEqual(room.ag.answers, [], "silence envoyé comme réponse")
                self.assertIsNotNone(room.form, "question consommée par le silence")
                form, index, values, owner = room.form
                self.assertEqual((form["id"], index, values), ("form_1", 0, {}))
                self.assertIs(owner, job)
                self.expect_silence(room, key, sid)
                self.assert_nothing_forwarded(room, p, [])
                self.assertTrue(job.running)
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
            self.assertEqual(receipts(room, sid)[-1], "OpenCode · réponse reçue")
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
            self.assertEqual(receipts(room, sid)[-1], "Voix · silence")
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
                        self.expect_silence(room, key, sid)
                    finally:
                        replying.set()  # sinon la fixture attendrait la réponse directe
                        await settle()
                # La réponse directe reste affichée mais n’est plus lue.
                self.assertIn(
                    ("part", {"id": direct, "text": p["answer"], "role": "voice"}), room.events
                )
                self.assertEqual(spoken(room), [])
                self.assertEqual(room.ag.asked, [p["task"]])

            return scenario

        self.each_silence(scenario_for)

    def test_silence_during_direct_reply_while_working_stays_local(self):
        # Témoin : pendant un travail, le silence passe par side.route et reste local.
        async def scenario(room, p):
            job = room.job
            replying = asyncio.Event()
            with mock.patch.object(conduct.front, "reply", held_reply(replying, p)):
                try:
                    await room.submit(p["audio"], {})
                    await settle()
                    self.assertTrue(room.sides)
                    sid = room.seq + 1
                    await room.submit(p["mute"], {})
                    await settle()
                    self.assertFalse(room.want)
                    self.assertEqual(receipts(room, sid)[-1], "Voix · silence")
                    self.assertTrue(job.running)
                    self.assertTrue(room.pending.empty())
                    self.assert_nothing_forwarded(room, p, [])
                finally:
                    replying.set()
                    await settle()
            self.assertEqual(spoken(room), [])

        self.both(scenario)

    def test_silence_while_a_question_opens_during_triage(self):
        def scenario_for(key):
            async def scenario(room, p):
                job, gate = room.job, asyncio.Event()

                async def cut(preserve=False):
                    room.playback.interrupt(preserve)
                    spoken(room)

                room.cut = cut

                async def slow_choose(h, text):
                    if text == p[key]:
                        await gate.wait()
                    return await front_choose(h, text)

                sid = room.seq + 1
                with mock.patch.object(conduct.front, "choose", slow_choose):
                    submitting = asyncio.create_task(room.submit(p[key], {}))
                    try:
                        await settle()
                        await ask_form(room, choice_form())
                    finally:
                        gate.set()
                        await submitting
                        await settle()
                self.assertEqual(spoken(room), [])
                self.expect_silence(room, key, sid)
                form, index, values, owner = room.form
                self.assertEqual((form["id"], index, values), ("form_1", 0, {}))
                self.assertIs(owner, job)
                self.assert_nothing_forwarded(room, p, [])

            return scenario

        self.each_silence(scenario_for)

    def test_silence_after_a_final_answer_arrived_during_triage(self):
        def scenario_for(key):
            async def scenario(room, p):
                base.preserving_cut(room)
                room.ag.rewrite = base.draft()
                _, release = base.hold(room, "part", role="work", text=base.SECOND)
                gate = asyncio.Event()

                async def slow_choose(h, text):
                    if text == p[key]:
                        await gate.wait()
                    return await front_choose(h, text)

                await base.finish(room)
                spoken(room)
                with mock.patch.object(conduct.front, "choose", slow_choose):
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
                self.assertEqual(spoken(room), [])
                self.assertFalse(room.playback.ready())
                self.assertEqual(room.ag.asked, [p["task"]])

            return scenario

        self.each_silence(scenario_for)


class ConfirmationContractTest(ContractCase):
    async def propose_stop(self, room, p):
        await room.submit(p["stop"], {})
        await settle()
        self.assertEqual(receipts(room, room.seq)[-1], "À confirmer")
        self.assertIsNotNone(room.confirm)

    def test_yes_confirms_a_stop_proposed_while_a_permission_is_shown(self):
        async def scenario(room, p):
            calls, choice, job = base.record_rpc(room), base.open_permission(room), room.job
            await self.propose_stop(room, p)
            await room.submit(p["yes"], {})
            await settle()
            self.assertEqual(room.ag.stopped, 1, "l’arrêt proposé n’a pas été confirmé")
            self.assertTrue(job.aborted)
            self.assertFalse(job.running or job.success)
            self.assertFalse(choice.done(), "l’autorisation a été tranchée hors de l’écran")
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_yes_or_no_without_proposal_during_permission_is_never_forwarded(self):
        async def scenario(room, p):
            calls, choice, job = base.record_rpc(room), base.open_permission(room), room.job
            for word in (p["yes"], p["no"]):
                sid = room.seq + 1
                await room.submit(word, {})
                await settle()
                self.assertEqual(receipts(room, sid)[-1], "Voix · sans envoi")
            self.assertFalse(choice.done())
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running and not job.aborted)
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_no_to_a_proposed_stop_keeps_work_and_permission(self):
        async def scenario(room, p):
            calls, choice, job = base.record_rpc(room), base.open_permission(room), room.job
            await self.propose_stop(room, p)
            await room.submit(p["no"], {})
            await settle()
            self.assertIsNone(room.confirm)
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running and not job.aborted)
            self.assertFalse(choice.done())
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)

    def test_yes_after_the_proposal_expired_stops_nothing(self):
        async def scenario(room, p):
            job = room.job
            await self.propose_stop(room, p)
            sid = room.seq + 1
            # Horloge de conduct seulement (+30 s) ; celle de la boucle asyncio reste intacte.
            later = types.SimpleNamespace(monotonic=lambda: time.monotonic() + 30)
            with mock.patch.object(conduct, "time", later):
                await room.submit(p["yes"], {})
            await settle()
            self.assertEqual(room.ag.stopped, 0)
            self.assertTrue(job.running)
            self.assertIsNone(room.confirm)
            self.assertEqual(receipts(room, sid)[-1], "Voix · sans envoi")
            self.assert_nothing_forwarded(room, p, [])

        self.both(scenario)

    def test_yes_routed_while_a_permission_opens_is_not_steered(self):
        async def scenario(room, p):
            calls, job, choice = base.record_rpc(room), room.job, None
            routing = asyncio.Event()

            async def slow_route(h, text, obs, metric=None):
                if text == p["yes"]:
                    await routing.wait()
                return await base.route(h, text, obs, metric)

            with (
                mock.patch.object(conduct.side, "route", slow_route),
                mock.patch.dict(base.LABELS, yes="STEER"),  # le routeur y verrait un feu vert
                # the race under test is in the routing: a bare yes is not taken for an acknowledgement here
                mock.patch.object(conduct.address, "backchannel", return_value=False),
            ):
                try:
                    sid = room.seq + 1
                    await room.submit(p["yes"], {})  # aucune autorisation ouverte à cet instant
                    await settle()
                    choice = base.open_permission(room)  # elle s’ouvre pendant le routage
                    routing.set()
                    await settle()
                finally:
                    routing.set()
                    await settle()
            self.assertEqual(room.ag.steered, [], "oui transmis au modèle pendant l’autorisation")
            self.assertFalse(choice.done())
            self.assertEqual(receipts(room, sid)[-1], "Voix · sans envoi")
            self.assertTrue(job.running)
            self.assert_nothing_forwarded(room, p, calls)

        self.both(scenario)


if __name__ == "__main__":
    unittest.main()

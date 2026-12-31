"""Which voice a sentence names, and what Live does with it, in French and English, offline.

A sentence that names OpenCode reaches it as said; one said to the relay, or asking not to pass it on, is answered by
the relay and never reaches OpenCode; a hesitation, or "ouais" while OpenCode works, gets no made-up answer; the relay's
memory keeps what it said and what OpenCode received.
"""

import asyncio
import time
import unittest
from unittest import mock

try:
    from . import test_conduct as base
except ImportError:  # run from tests/live
    import test_conduct as base

conduct, sl = base.conduct, base.sl
settle, receipts, spoken = base.settle, base.receipts, base.spoken
address = conduct.address

AGENT = {"fr": "OpenCode, regarde aussi le pied de page.", "en": "OpenCode, check the footer too."}
RELAY = {"fr": "Relais, tu fais quoi exactement ?", "en": "Relay, what are you doing exactly?"}
KEEP = {"fr": "Réponds-moi sans le transmettre à OpenCode.", "en": "Answer me without passing it to OpenCode."}
ACK = {"fr": "ouais", "en": "yeah"}
UNSURE = "Je n’ai pas de réponse sûre à ça."
SEEN = "Vu par la voix · aucun envoi"


class Names(unittest.TestCase):
    def test_who_a_sentence_names(self):
        cases = [
            ("fr", "Je m’adresse à toi OpenCode, est-ce que tu vois ce que le relais me répond ?", "agent"),
            ("fr", "Non, je parle à Open Code, il faut que tu le lui renvoies.", "agent"),
            ("fr", "Renvoie à Open Code et dis-lui que j’avais parlé au relais avant.", "agent"),
            ("fr", "Avant ça j’avais parlé au relais, tu ne l’as pas vu, c’est bien ça, Open Code ?", "agent"),
            ("fr", "Relais, tu peux dire à OpenCode de vérifier ?", "agent"),
            ("fr", "OpenCode, fais un résumé sans l’envoyer par mail.", "agent"),
            ("fr", "Toi tu es le relais qui me répond, n’est-ce pas ?", "relay"),
            ("fr", "Non, je m’adressais à toi le relais, tu ne dois pas le transférer à Open Code.", "relay"),
            ("fr", "Alors le relais, tu me réponds sans le transmettre à OpenCode ?", "relay"),
            ("fr", "Réponds uniquement en tant que relais vocal, sans renvoyer des choses à OpenCord.", "relay"),
            ("fr", "Ne dis rien à OpenCode, c’est entre nous.", "relay"),
            ("fr", "Tu ne dois pas le transférer.", "relay"),
            ("fr", "C’est OpenCode qui a répondu ou c’est le relais ?", None),
            ("fr", "OpenCode est-il en train de travailler ?", None),
            ("fr", "Fais un script sans envoyer de mail.", None),
            ("fr", "Il ne faut pas envoyer de mail aux clients.", None),
            ("fr", "Ne l’envoie pas encore.", None),
            ("fr", "Mets le relais électrique dans le schéma.", None),
            ("en", "OpenCode, check the logs.", "agent"),
            ("en", "Tell OpenCode to stop reading files.", "agent"),
            ("en", "Relay, what time is it?", "relay"),
            ("en", "Don't tell OpenCode about this.", "relay"),
            ("en", "Is OpenCode still working?", None),
            ("en", "Write a script that doesn't send email.", None),
            ("es", "OpenCode, mira esto.", "agent"),
            ("es", "Mira esto, OpenCode.", None),
        ]
        for lang, text, who in cases:
            with self.subTest(text=text):
                self.assertEqual(address.addressee(text, lang), who)

    def test_what_asks_for_nothing(self):
        for text, working, lang, expect in [
            ("Hmm.", False, "fr", True),
            ("Euh, euh...", False, "fr", True),
            ("Yeah.", True, "fr", True),
            ("Merci.", True, "fr", True),
            ("Yeah.", False, "fr", False),  # idle, "yeah" may answer OpenCode's last question
            ("Bon, continue.", True, "fr", False),
            ("Ouais, mets du bleu.", True, "fr", False),
            ("Got it.", True, "en", True),
            ("Um.", False, "en", True),
        ]:
            with self.subTest(text=text, working=working):
                self.assertIs(address.backchannel(text, working, lang), expect)


async def idle_session(self, scenario):
    room = base.Room()
    p = base.PHRASES[sl.lang()]
    room.worker = worker = asyncio.create_task(room.run_agent())
    try:
        await scenario(room, p)
    finally:
        room.dead = True
        worker.cancel()
        await asyncio.gather(worker, *room.sides, return_exceptions=True)


class Routing(unittest.TestCase):
    session = base.ConductRoutingTest.session
    both = base.ConductRoutingTest.both

    def both_idle(self, scenario):
        with mock.patch.object(type(self), "session", idle_session):
            self.both(scenario)

    def test_opencode_named_while_it_works_gets_the_sentence_as_said(self):
        async def scenario(room, p):
            router = mock.AsyncMock(side_effect=AssertionError("classified"))
            with mock.patch.object(conduct.side, "route", router):
                sid = room.seq + 1
                await room.submit(AGENT[sl.lang()], {})
                await settle()
            self.assertEqual([text for text, _ in room.ag.steered], [AGENT[sl.lang()]])
            self.assertEqual(receipts(room, sid)[-1], "OpenCode · reçu")
            router.assert_not_called()

        self.both(scenario)

    def test_relay_named_while_opencode_works_never_reaches_it(self):
        async def scenario(room, p):
            seen = []

            async def router(h, text, obs, metric=None):  # a router that would pass it on
                seen.append(obs.get("relay"))
                return "STEER", ""

            for text in (RELAY[sl.lang()], KEEP[sl.lang()]):
                with mock.patch.object(conduct.side, "route", router):
                    await room.submit(text, {})
                    await settle()
            self.assertEqual(room.ag.steered, [])
            self.assertEqual(seen, [True, True])
            self.assertEqual(spoken(room).count(UNSURE), 2)
            self.assertTrue(room.job.running)

        self.both(scenario)

    def test_relay_named_when_idle_answers_and_never_hands_over(self):
        async def scenario(room, p):
            for reply, said in ((None, UNSURE), ("Je réponds moi-même.", "Je réponds moi-même.")):
                with (
                    mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=("WORK", 0.99))),
                    mock.patch.object(conduct.front, "reply", mock.AsyncMock(return_value=reply)),
                ):
                    sid = room.seq + 1
                    await room.submit(RELAY[sl.lang()], {})
                    await settle()
                self.assertIn(said, spoken(room))
                self.assertNotIn("Envoi à OpenCode…", receipts(room, sid))
            self.assertEqual(room.ag.asked, [])

        self.both_idle(scenario)

    def test_opencode_named_when_idle_goes_to_it_even_as_chat(self):
        async def scenario(room, p):
            reply = mock.AsyncMock(return_value="Une réponse de la voix.")
            with (
                mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=("CHAT", 0.99))),
                mock.patch.object(conduct.front, "reply", reply),
            ):
                await room.submit(AGENT[sl.lang()], {})
                await settle()
            self.assertEqual(len(room.ag.asked), 1)
            self.assertTrue(room.ag.asked[0].endswith(AGENT[sl.lang()]))
            reply.assert_not_called()

        self.both_idle(scenario)

    def test_a_hesitation_or_an_acknowledgement_gets_no_answer(self):
        async def scenario(room, p):
            router = mock.AsyncMock(side_effect=AssertionError("classified"))
            with mock.patch.object(conduct.side, "route", router):
                for text in ("Hmm.", ACK[sl.lang()]):
                    sid = room.seq + 1
                    await room.submit(text, {})
                    await settle()
                    self.assertEqual(receipts(room, sid), [SEEN])
            self.assertEqual((room.ag.steered, spoken(room)), ([], []))
            router.assert_not_called()

        self.both(scenario)

    def test_a_hesitation_when_idle_reaches_no_model(self):
        async def scenario(room, p):
            choose = mock.AsyncMock(side_effect=AssertionError("classified"))
            with mock.patch.object(conduct.front, "choose", choose):
                await room.submit("Euh...", {})
                await settle()
            self.assertEqual((room.ag.asked, spoken(room)), ([], []))
            choose.assert_not_called()

        self.both_idle(scenario)

    def test_a_yes_still_answers_what_opencode_just_asked(self):
        async def scenario(room, p):
            room.job.visible = "J’ajoute aussi le pied de page ?"
            seen = []

            async def router(h, text, obs, metric=None):
                seen.append(text)
                return "STEER", ""

            with mock.patch.object(conduct.side, "route", router):
                await room.submit(ACK[sl.lang()], {})
                await settle()
            self.assertEqual(seen, [ACK[sl.lang()]])
            self.assertEqual([text for text, _ in room.ag.steered], [ACK[sl.lang()]])

        self.both(scenario)

    def test_a_hesitation_keeps_the_stop_question_open(self):
        async def scenario(room, p):
            room.confirm = pending = (room.job, time.monotonic() + 14)
            await room.submit("Euh...", {})
            await settle()
            self.assertIs(room.confirm, pending)

        self.both(scenario)


class Memory(unittest.TestCase):
    session = Routing.session
    both = Routing.both
    both_idle = Routing.both_idle

    def test_the_relay_remembers_an_answer_overtaken_by_a_newer_sentence(self):
        async def scenario(room, p):
            gate = asyncio.Event()

            async def reply(room_, kind, text):
                if text == "Première question ?":
                    await gate.wait()
                return "Réponse à " + text

            with (
                mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=("CHAT", 0.99))),
                mock.patch.object(conduct.front, "destination", lambda k, p_: k),
                mock.patch.object(conduct.front, "reply", reply),
            ):
                await room.submit("Première question ?", {})
                await settle()
                await room.submit("Deuxième question ?", {})
                await settle()
                gate.set()
                await settle()
            oral = " | ".join(room.mem.oral)
            self.assertIn("Réponse à Première question ?", oral)
            self.assertIn("Réponse à Deuxième question ?", oral)
            # only the latest exchange binds OpenCode's next request
            self.assertNotIn("Première question", " ".join(room.recent_side))

        self.both_idle(scenario)

    def test_the_relay_knows_what_opencode_received(self):
        async def scenario(room, p):
            story = "Il était une fois un petit robot."
            with (
                mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=("CHAT", 0.99))),
                mock.patch.object(conduct.front, "destination", lambda k, p_: k),
                mock.patch.object(conduct.front, "reply", mock.AsyncMock(return_value=story)),
            ):
                await room.submit("Raconte-moi une histoire.", {})
                await settle()
            with mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=("WORK", 0.99))):
                await room.submit("Une autre histoire.", {})
                await settle()
            self.assertIn(story, room.ag.asked[-1])
            shared = [text for kind, text in room.mem.log if kind == "shared"]
            self.assertEqual(len(shared), 1)
            self.assertIn("Raconte-moi une histoire.", shared[0])
            self.assertIn(story, shared[0])

        self.both_idle(scenario)


if __name__ == "__main__":
    unittest.main()

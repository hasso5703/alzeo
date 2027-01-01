"""Which voice a sentence names, and what Live does with it, in French and English, offline.

A sentence that names OpenCode reaches it as said; one said to the relay, or asking not to pass it on, is answered by
the relay and never reaches OpenCode; a hesitation, or "ouais" while OpenCode works, gets no made-up answer; the relay's
memory keeps what it said and what OpenCode received.
"""

import asyncio
from pathlib import Path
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
NOT_SENT = conduct.NOT_SENT
SEEN = "Vu par la voix · aucun envoi"


class Names(unittest.TestCase):
    def test_who_a_sentence_names(self):
        # every sentence the reviews of v1.79.0 raised: keeping one with the relay is the costly mistake
        cases = [
            # named openings, with or without their comma
            ("fr", "Je m’adresse à toi OpenCode, est-ce que tu vois ce que le relais me répond ?", "agent"),
            ("fr", "Non, je parle à Open Code, il faut que tu le lui renvoies.", "agent"),
            ("fr", "Renvoie à Open Code et dis-lui que j’avais parlé au relais avant.", "agent"),
            ("fr", "Avant ça j’avais parlé au relais, tu ne l’as pas vu, c’est bien ça, Open Code ?", "agent"),
            ("fr", "OpenCode, fais un résumé sans l’envoyer par mail.", "agent"),
            ("fr", "OpenCode peux-tu lancer les tests ?", "agent"),
            ("en", "OpenCode could you check the footer?", "agent"),
            ("fr", "Salut OpenCode, regarde le pied de page.", "agent"),
            ("fr", "Open Cod, lis le fichier.", "agent"),
            ("fr", "Non, OpenCode, arrête la tâche.", "agent"),
            ("en", "OpenCode, check the logs.", "agent"),
            ("fr", "Toi tu es le relais qui me répond, n’est-ce pas ?", "relay"),
            ("fr", "Relais, quelle heure est-il ?", "relay"),
            ("fr", "Relais tu peux me dire l’heure ?", "relay"),
            ("en", "Relay, what time is it?", "relay"),
            ("en", "I'm talking to the relay, not OpenCode.", "relay"),
            # not to involve OpenCode, named
            ("fr", "Non, je m’adressais à toi le relais, tu ne dois pas le transférer à Open Code.", "relay"),
            ("fr", "Alors le relais, tu me réponds sans le transmettre à OpenCode ?", "relay"),
            ("fr", "Réponds uniquement en tant que relais vocal, sans renvoyer des choses à OpenCord.", "relay"),
            ("fr", "Ne dis rien à OpenCode, c’est entre nous.", "relay"),
            ("fr", "Ne dis pas à OpenCode de tester.", "relay"),
            ("fr", "Réponds sans demander à OpenCode.", "relay"),
            ("fr", "Réponds sans le dire à OpenCode.", "relay"),
            ("en", "Don't ask OpenCode, just answer me.", "relay"),
            ("en", "Don't tell OpenCode about this.", "relay"),
            # passing it on reaches OpenCode, however it is asked
            ("fr", "Relais, tu peux dire à OpenCode de vérifier ?", "agent"),
            ("fr", "Relais, c’est bon, dis à OpenCode de lancer les tests.", "agent"),
            ("fr", "Relais, préviens OpenCode que j’arrive.", "agent"),
            ("fr", "Relais, transmets-le-lui.", "agent"),
            ("fr", "Relais, dis-lui de mettre du bleu.", "agent"),
            ("fr", "Relais, maintenant dis-lui de continuer.", "agent"),
            ("fr", "Relais, du coup dis-lui de tester.", "agent"),
            ("fr", "Relais, fais-lui suivre.", "agent"),
            ("fr", "Envoyez ça à OpenCode.", "agent"),
            ("fr", "Faites suivre à OpenCode.", "agent"),
            ("fr", "transfere ca a OpenCode", "agent"),
            ("fr", "N’oublie pas de transmettre ça à OpenCode.", "agent"),
            ("fr", "Il ne faut pas oublier d’envoyer ça à OpenCode.", "agent"),
            ("fr", "Sans oublier de transmettre à OpenCode le fichier.", "agent"),
            ("en", "Relay, pass it on.", "agent"),
            ("en", "Relay, forward that.", "agent"),
            ("en", "Relay, could you pass it on?", "agent"),
            ("en", "Relay, can you tell him to run the tests?", "agent"),
            ("en", "Relay, then tell him to commit.", "agent"),
            ("en", "Relay, let OpenCode know I'm back.", "agent"),
            ("en", "Relay, let OpenCode handle it.", "agent"),
            ("en", "Just relay this to OpenCode.", "agent"),
            ("en", "Tell OpenCode to stop reading files.", "agent"),
            ("en", "Don't forget to tell OpenCode to run the tests.", "agent"),
            ("en", "Don't send it yet, tell OpenCode to run the tests first.", "agent"),
            # a negation, a question about what was done, or the person's own plan is no request
            ("fr", "Relais, ne dis-lui rien.", "relay"),
            ("fr", "Relais, dis-lui rien.", "relay"),
            ("en", "Relay, don't pass it on.", "relay"),
            ("en", "Relay, never forward this.", "relay"),
            ("en", "Relay, did you tell him?", "relay"),
            ("en", "Relay, what should I tell them?", "relay"),
            ("en", "Relay, did you pass it on to OpenCode?", "relay"),
            ("en", "Relay, let OpenCode finish.", "relay"),
            ("fr", "Qu’est-ce que j’ai demandé à OpenCode tout à l’heure ?", None),
            ("fr", "Tu l’as envoyé à OpenCode ?", None),
            ("fr", "Tu l’as transfere a OpenCode ?", None),
            ("en", "What did you send to OpenCode?", None),
            ("en", "I'll tell them tomorrow.", None),
            # neither voice named: the classifiers decide, as before
            ("fr", "C’est OpenCode qui a répondu ou c’est le relais ?", None),
            ("fr", "OpenCode est-il en train de travailler ?", None),
            ("fr", "Tu ne dois pas le transférer.", None),
            ("fr", "Fais un script sans envoyer de mail.", None),
            ("fr", "Il ne faut pas envoyer de mail aux clients.", None),
            ("fr", "Ne l’envoie pas encore.", None),
            ("fr", "Mets le relais électrique dans le schéma.", None),
            ("fr", "Le relais, mets-le sur la broche quatre.", None),
            ("fr", "Le relais tu l’as branché où ?", None),
            ("en", "Don't send that email yet.", None),
            ("en", "Never send this to production.", None),
            ("en", "Don't forward it, just tell me.", None),
            ("en", "Only relay errors to Sentry, not warnings.", None),
            ("en", "The relay you added is wrong, fix it.", None),
            ("en", "Is OpenCode still working?", None),
            ("en", "Write a script that doesn't send email.", None),
            # a request wins over a negation in another clause; a description is no instruction; hardware relays
            ("en", "Don't ask OpenCode to test, tell OpenCode to commit.", "agent"),
            ("fr", "Ne dis pas à OpenCode de tester, dis-lui de commiter.", "agent"),
            ("en", "Don't tell OpenCode about the colors, just tell him to fix the bug.", "agent"),
            ("fr", "Relais, tu peux lui dire de lancer les tests ?", "agent"),
            ("fr", "Relais, tu peux le lui transmettre ?", "agent"),
            ("fr", "Relais, va lui dire de tester.", "agent"),
            ("en", "Relay, can you ask him to run the tests?", "agent"),
            ("fr", "Mais tu es bête, le relais.", "relay"),
            ("en", "Relay, let OpenCode cook.", "relay"),
            ("en", "Relay, did you really tell him?", "relay"),
            ("en", "The script never asks OpenCode for the key, fix it.", None),
            ("fr", "Le script ne demande plus la clé à OpenCode, regarde pourquoi.", None),
            ("fr", "Le proxy n’envoie plus rien à OpenCode, regarde pourquoi.", None),
            ("fr", "Le relais, tu le mets sur la broche cinq.", None),
            ("fr", "Ajoute le capteur, le moteur, le relais.", None),
            ("en", "I'm talking to the relay board over I2C, fix the driver.", None),
            ("en", "Did you already tell OpenCode?", None),
            ("en", "Did you remember to tell OpenCode to run the tests?", None),
            ("fr", "Est-ce que tu as pensé à dire à OpenCode de tester ?", None),
            # other languages: only "OpenCode," at the start
            ("es", "OpenCode, mira esto.", "agent"),
            ("es", "Mira esto, OpenCode.", None),
        ]
        for lang, text, who in cases:
            with self.subTest(text=text):
                self.assertEqual(address.addressee(text, lang), who)

    def test_a_long_sentence_is_read_in_time(self):
        import time
        for text in ("n dis lui " * 400, "ne " * 1500, "sans oublier de " * 300, "relais, " * 500):
            t0 = time.perf_counter()
            for lang in ("fr", "en"):
                address.addressee(text, lang)
                address.correction(text)
            self.assertLess(time.perf_counter() - t0, 1.0, text[:20])

    def test_which_stops_are_corrections(self):
        for text, fix in [
            ("OpenCode, arrête de toucher au CSS.", True), ("OpenCode, stop touching the CSS.", True),
            ("OpenCode, arrête, et regarde le footer.", True), ("OpenCode, arrête ce que tu fais.", False),
            ("OpenCode, stop everything.", False), ("OpenCode, arrête de travailler.", False),
            ("OpenCode, stop, right now.", False), ("OpenCode, arrête.", False),
            ("OpenCode, arrête, continue pas.", False), ("OpenCode, arrête et fais plus rien.", False),
        ]:
            with self.subTest(text=text):
                self.assertIs(address.correction(text), fix)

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
            ("Hein ?", False, "fr", False),  # asks to hear it again
            ("Ok ?", True, "fr", False),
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
            seen = []

            async def router(h, text, obs, metric=None):  # a router that would answer it itself
                seen.append(obs.get("agent"))
                return "QUESTION", "Une réponse du relais."

            with mock.patch.object(conduct.side, "route", router):
                sid = room.seq + 1
                await room.submit(AGENT[sl.lang()], {})
                await settle()
            self.assertEqual([text for text, _ in room.ag.steered], [AGENT[sl.lang()]])
            self.assertEqual(receipts(room, sid)[-1], "OpenCode · reçu")
            self.assertEqual(seen, [True])
            self.assertNotIn("Une réponse du relais.", spoken(room))

        self.both(scenario)

    def test_opencode_named_still_stops_or_goes_quiet(self):
        # "OpenCode, arrête la tâche" cancels as the same words unnamed do; a silence the router hears is kept
        async def scenario(room, p):
            stop = {"fr": "OpenCode, arrête la tâche.", "en": "OpenCode, stop the task."}[sl.lang()]
            heard = []

            def action(text):  # the real one (voiceaudio) needs the audio runtime: it is given the words alone
                heard.append(text)
                return "cancel" if text == stop.split(", ", 1)[1] else "ask"

            with mock.patch.object(conduct, "action", action):
                await room.submit(stop, {})
                await settle()
            self.assertEqual(heard, [stop.split(", ", 1)[1]])
            self.assertGreaterEqual(room.ag.stopped, 1)
            self.assertEqual(room.ag.steered, [])

        self.both(scenario)

        async def quiet(room, p):
            async def router(h, text, obs, metric=None):
                return "MUET", ""

            with mock.patch.object(conduct.side, "route", router):
                await room.submit({"fr": "OpenCode, tais-toi.", "en": "OpenCode, be quiet."}[sl.lang()], {})
                await settle()
            self.assertFalse(room.want)
            self.assertEqual(room.ag.steered, [])

        self.both(quiet)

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
            # work said to the relay is never passed on, and the person is told how to give it to OpenCode
            self.assertEqual(spoken(room).count(NOT_SENT), 2)
            self.assertTrue(room.job.running)

        self.both(scenario)

    def test_relay_named_when_idle_answers_and_never_hands_over(self):
        async def scenario(room, p):
            for hint, reply, said in (
                ("WORK", "jamais dit", NOT_SENT),
                ("CHAT", None, UNSURE),
                ("CHAT", "Je réponds moi-même.", "Je réponds moi-même."),
            ):
                with (
                    mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=(hint, 0.99))),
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
                    turn = room.seq
                    await room.submit(text, {})
                    await settle()
                    self.assertEqual(room.seq, turn, "a hesitation took the turn")
                    self.assertEqual(room.events[-1], ("ignored", {}))
            self.assertEqual((room.ag.steered, spoken(room)), ([], []))
            router.assert_not_called()

        self.both(scenario)

    def test_a_hesitation_never_silences_the_answer_on_its_way(self):
        async def scenario(room, p):
            gate = asyncio.Event()

            async def reply(room_, kind, text):
                await gate.wait()
                return "Trois fichiers."

            with (
                mock.patch.object(conduct.front, "choose", mock.AsyncMock(return_value=("CHAT", 0.99))),
                mock.patch.object(conduct.front, "destination", lambda k, p_: k),
                mock.patch.object(conduct.front, "reply", reply),
            ):
                await room.submit("Combien de fichiers ?", {})
                await settle()
                await room.submit("Euh...", {})
                await settle()
                gate.set()
                await settle()
            self.assertIn("Trois fichiers.", spoken(room))

        self.both_idle(scenario)

    def test_a_one_word_question_is_answered(self):
        async def scenario(room, p):
            choose = mock.AsyncMock(return_value=("CHAT", 0.99))
            with (
                mock.patch.object(conduct.front, "choose", choose),
                mock.patch.object(conduct.front, "destination", lambda k, p_: k),
                mock.patch.object(conduct.front, "reply", mock.AsyncMock(return_value="Je disais : trois fichiers.")),
            ):
                await room.submit("Hein ?", {})
                await settle()
            choose.assert_awaited()
            self.assertIn("Je disais : trois fichiers.", spoken(room))

        self.both_idle(scenario)

    def test_a_yes_answers_the_relay_or_the_task_before(self):
        async def scenario(room, p):
            seen = []

            async def router(h, text, obs, metric=None):
                seen.append(text)
                return "STEER", ""

            with mock.patch.object(conduct.side, "route", router):
                # the relay's question, in its answer to the turn before
                room.remember("Tu fais quoi ?", "Je regarde. Tu veux le détail ?")
                await room.submit(ACK[sl.lang()], {})
                await settle()
                # the task before ended on a question, no turn since
                room.asked_seq = -1
                room.last_visible, room.last_visible_seq = "J’ai fini la page. J’ajoute des tests ?", room.seq
                await room.submit(ACK[sl.lang()], {})
                await settle()
            self.assertEqual(seen, [ACK[sl.lang()]] * 2)

        self.both(scenario)

    def test_a_question_mark_in_a_link_or_an_older_question_asks_nothing(self):
        async def scenario(room, p):
            router = mock.AsyncMock(side_effect=AssertionError("classified"))
            with mock.patch.object(conduct.side, "route", router):
                room.job.visible = "Je lis https://example.org/page?debug=1 en ce moment"
                room.remember("Tu fais quoi ?", "Je regarde. Tu veux le détail ?")
                room.asked_seq = room.seq - 1   # a turn went by since that question
                room.last_visible, room.last_visible_seq = "On ajoute des tests ?", room.seq - 1
                await room.submit(ACK[sl.lang()], {})
                await settle()
            router.assert_not_called()
            self.assertEqual(room.events[-1], ("ignored", {}))

        self.both(scenario)

    def test_a_long_named_stop_is_a_correction_for_opencode(self):
        async def scenario(room, p):
            async def router(h, text, obs, metric=None):
                return "ARRET", ""

            long = {"fr": "OpenCode, arrête de toucher au CSS.", "en": "OpenCode, stop touching the CSS."}[sl.lang()]
            with mock.patch.object(conduct.side, "route", router):
                await room.submit(long, {})
                await settle()
                self.assertEqual([text for text, _ in room.ag.steered], [long])
                self.assertIsNone(room.confirm)
                # "stop what you're doing" ends the work: it asks to confirm, as unnamed
                await room.submit({"fr": "OpenCode, arrête ce que tu fais.", "en": "OpenCode, stop what you're doing."}[sl.lang()], {})
                await settle()
            self.assertIsNotNone(room.confirm, "a named stop asks to confirm")

        self.both(scenario)

    def test_a_named_cancel_after_an_opening_word_cancels(self):
        # "Non, OpenCode, arrête la tâche": the stop words are read without the name and the "non" before it
        async def scenario(room, p):
            heard = []

            def action(text):
                heard.append(text)
                return "cancel" if text in ("arrête la tâche.", "stop the task.") else "ask"

            said = {"fr": "Non, OpenCode, arrête la tâche.", "en": "No, OpenCode, stop the task."}[sl.lang()]
            with mock.patch.object(conduct, "action", action):
                await room.submit(said, {})
                await settle()
            self.assertEqual(heard, [said.split(", ", 2)[2]])
            self.assertGreaterEqual(room.ag.stopped, 1)

        self.both(scenario)

    def test_a_sentence_named_for_opencode_survives_a_router_failure(self):
        async def scenario(room, p):
            router = mock.AsyncMock(side_effect=ValueError("voice mode"))
            with mock.patch.object(conduct.side, "route", router):
                await room.submit(AGENT[sl.lang()], {})
                await settle()
            self.assertEqual([text for text, _ in room.ag.steered], [AGENT[sl.lang()]])

        self.both(scenario)

        self.both(scenario)

    def test_a_named_yes_during_a_permission_is_told_to_use_the_screen(self):
        async def scenario(room, p):
            base.open_permission(room)
            sid = room.seq + 1
            await room.submit({"fr": "OpenCode, oui.", "en": "OpenCode, yes."}[sl.lang()], {})
            await settle()
            self.assertEqual(room.ag.steered, [])
            self.assertEqual(receipts(room, sid)[-1], "Voix · sans envoi")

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


class Timing(unittest.TestCase):
    def test_an_answered_turn_is_logged_without_words(self):
        import json
        import os
        import tempfile
        room = base.Room()
        room.turn_stats = {7: {"speech": 1200, "silence": 480}}
        room.labels = {7: "Voix · réponse directe"}
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"ALZEO_LIVE_HOME": home}):
            room.note_timing(7, 1830, 240)
            log = Path(home) / "timing.jsonl"
            row = json.loads(log.read_text().splitlines()[-1])
            self.assertEqual((row["id"], row["delay_ms"], row["tts_ms"], row["speech"]), (7, 1830, 240, 1200))
            self.assertEqual(row["receipt"], "Voix · réponse directe")
            self.assertEqual(oct(log.stat().st_mode & 0o777), "0o600")
        with mock.patch.dict(os.environ, {"ALZEO_LIVE_HOME": "/nonexistent/live"}):
            room.note_timing(8, 900, 100)    # an unwritable home never raises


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

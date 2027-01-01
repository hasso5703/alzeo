"""What Live reads in code before any model, and what it does with it, offline.

Only a name at the very start is read in code: "OpenCode, ..." reaches the agent as said, "Relais, ..." is answered by
the quick voice and never starts work; anything else is for the classifiers. A hesitation, or "ouais" while the work
runs, gets no made-up answer; the quick voice's memory keeps what it said and what the agent received.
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
ACK = {"fr": "ouais", "en": "yeah"}
UNSURE = "Je n’ai pas de réponse sûre à ça."
NOT_SENT = conduct.NOT_SENT
SEEN = "Vu"


class Names(unittest.TestCase):
    def test_only_a_name_at_the_very_start_is_read_in_code(self):
        # anything else, a name inside the sentence or a way of saying "keep it between us", is the classifiers'
        cases = [
            ("fr", "OpenCode, regarde le pied de page.", "agent"),
            ("fr", "OpenCode peux-tu lancer les tests ?", "agent"),
            ("en", "OpenCode could you check the footer?", "agent"),
            ("fr", "Salut OpenCode, regarde le pied de page.", "agent"),
            ("fr", "Non, OpenCode, arrête la tâche.", "agent"),
            ("fr", "Open Cod, lis le fichier.", "agent"),
            ("fr", "OpenCord : lis le fichier.", "agent"),
            ("es", "OpenCode, mira esto.", "agent"),
            ("it", "Ciao OpenCode, guarda qui.", "agent"),
            ("pt", "Oi OpenCode, olha isso.", "agent"),
            ("fr", "Relais, quelle heure est-il ?", "relay"),
            ("fr", "Bon, relais vocal : tu m’entends ?", "relay"),
            ("en", "Relay, what time is it?", "relay"),
            ("fr", "Je m’adresse à toi OpenCode, tu vois ?", None),
            ("fr", "Réponds-moi sans le transmettre à OpenCode.", None),
            ("fr", "Demande à OpenCode de lancer les tests.", None),
            ("fr", "Toi tu es le relais qui me répond, n’est-ce pas ?", None),
            ("fr", "OpenCode est lent aujourd’hui.", None),
            ("fr", "Opencoder c’est un métier.", None),
            ("en", "Tell OpenCode to run the tests.", None),
            ("es", "Mira esto, OpenCode.", None),
            ("fr", "Crée un fichier test.txt avec le mot orange.", None),
            ("fr", "", None),
        ]
        for lang, text, who in cases:
            with self.subTest(text=text):
                self.assertEqual(address.addressee(text, lang), who)

    def test_a_long_sentence_is_read_in_time(self):
        for text in ("OpenCode, " * 400, "euh " * 1500, "relais, " * 500, "ouais " * 900):
            t0 = time.perf_counter()
            for lang in ("fr", "en", "hi"):
                address.addressee(text, lang)
                address.backchannel(text, True, lang)
                address.bare(text)
            self.assertLess(time.perf_counter() - t0, 1.0, text[:20])

    def test_the_name_before_the_words_is_left_out(self):
        for text, rest in [("OpenCode, oui.", "oui."), ("Non, OpenCode, arrête.", "arrête."), ("Relais : stop.", "stop."),
                           ("Oui.", "Oui."), ("OpenCode", "OpenCode")]:
            with self.subTest(text=text):
                self.assertEqual(address.bare(text), rest)

    def test_what_asks_for_nothing(self):
        for text, working, lang, expect in [
            ("Hmm.", False, "fr", True),
            ("Euh, euh...", False, "fr", True),
            ("Yeah.", True, "fr", True),
            ("Merci.", True, "fr", True),
            ("Très bien.", True, "fr", True),
            ("Yeah.", False, "fr", False),  # idle, "yeah" may answer the last question
            ("Bon, continue.", True, "fr", False),
            ("Ouais, mets du bleu.", True, "fr", False),
            ("Got it.", True, "en", True),
            ("Um.", False, "en", True),
            ("Vale.", True, "es", True),
            ("Sí, claro.", True, "es", False),  # two acknowledgements in one sentence: the classifiers read it
            ("Va bene.", True, "it", True),
            ("Beleza.", True, "pt", True),
            ("Tá.", True, "pt", True),
            ("ठीक है।", True, "hi", True),
            ("नीला जोड़ो।", True, "hi", False),
            ("Hein ?", False, "fr", False),  # asks to hear it again
            ("Ok ?", True, "fr", False),
        ]:
            with self.subTest(text=text, working=working, lang=lang):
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
            self.assertEqual(receipts(room, sid)[-1], "Pris en charge")
            self.assertEqual(seen, [True])
            # the test trace says how it went: named for the agent while it works, then read by the router
            self.assertIn({"dir": "route", "id": sid, "front": None, "to": "agent", "busy": True}, room.traced)
            self.assertIn({"dir": "side", "id": sid, "label": "QUESTION", "kind": "STEER", "to": "agent"}, room.traced)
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

            with mock.patch.object(conduct.side, "route", router):
                await room.submit(RELAY[sl.lang()], {})
                await settle()
            self.assertEqual(room.ag.steered, [])
            self.assertEqual(seen, [True])
            # work said to the relay is never passed on, and the person is told how to have it done
            self.assertEqual(spoken(room).count(NOT_SENT), 1)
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
                self.assertNotIn("Prise en charge…", receipts(room, sid))
                front = [r for r in room.traced if r["dir"] == "front" and r["id"] == sid]
                self.assertEqual([(r["letter"], r["p"]) for r in front], [(hint, 0.99)])   # the classifier, traced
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

    def test_a_named_stop_follows_the_classifier(self):
        # "OpenCode, arrête de toucher au CSS" is a precision for the work, "OpenCode, arrête ce que tu fais" a stop:
        # the classifier reads which, the code does not guess it from the words
        async def scenario(room, p):
            labels = iter(["STEER", "ARRET"])

            async def router(h, text, obs, metric=None):
                return next(labels), ""

            long = {"fr": "OpenCode, arrête de toucher au CSS.", "en": "OpenCode, stop touching the CSS."}[sl.lang()]
            with mock.patch.object(conduct.side, "route", router):
                await room.submit(long, {})
                await settle()
                self.assertEqual([text for text, _ in room.ag.steered], [long])
                self.assertIsNone(room.confirm)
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
            self.assertEqual(receipts(room, sid)[-1], "Rien lancé")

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
        room.labels = {7: "Répondu"}
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"ALZEO_LIVE_HOME": home}):
            room.note_timing(7, 1830, 240)
            log = Path(home) / "timing.jsonl"
            row = json.loads(log.read_text().splitlines()[-1])
            self.assertEqual((row["id"], row["delay_ms"], row["tts_ms"], row["speech"]), (7, 1830, 240, 1200))
            self.assertEqual(row["receipt"], "Répondu")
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

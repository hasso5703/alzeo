"""The relay's session: what it is shown, in what order, and the paths a review found broken (each test fails on the
code before it). Reuses the conductor's harness (test_conduct)."""

import asyncio
import json
import unittest
from unittest import mock

try:
    from . import test_conduct as base
    from . import test_address as named
except ImportError:  # run from tests/live
    import test_conduct as base
    import test_address as named

conduct, sl = base.conduct, base.sl
settle, receipts = base.settle, base.receipts


class Session(unittest.TestCase):
    session = base.ConductRoutingTest.session
    both = base.ConductRoutingTest.both

    def both_idle(self, scenario):
        with mock.patch.object(type(self), "session", named.idle_session):
            self.both(scenario)

    def test_the_relay_is_shown_the_log_the_card_and_the_notes_and_never_its_own_sentence_twice(self):
        async def scenario(room, p):
            shown = []

            async def route(h, text, log, card, notes=(), seen=None):
                shown.append((text, list(log), card, list(notes)))
                return "TALK", 0.99

            async def answer(h, full, real, label, metric=None):
                shown.append(("answer", real, label))
                return "Parce que tu l’as demandé."

            async def compose(h, text, obs, kind, metric=None):  # the real path: the relay's own answer
                await obs["reading"]()
                return kind, await obs["say"](metric)

            with (
                mock.patch.object(conduct.router, "route", route),
                mock.patch.object(conduct.router, "answer", answer),
                mock.patch.object(conduct.side, "compose", compose),
            ):
                await room.submit(p["question"], {})
                await settle()
            text, log, card, notes = shown[0]
            self.assertEqual(text, p["question"])
            self.assertIn("Person (a request for work): " + json.dumps(p["task"], ensure_ascii=False), log)
            self.assertNotIn(json.dumps(p["question"], ensure_ascii=False), "\n".join(log))  # it is the sentence
            self.assertIn("Working: yes", card)
            _, real, label = shown[1]
            self.assertEqual(label, "TALK")
            said = "Person: " + json.dumps(p["question"], ensure_ascii=False)
            self.assertTrue(real.endswith(said + "\n"))
            self.assertEqual(real.count(json.dumps(p["question"], ensure_ascii=False)), 1)  # its answer sees it once
            # then the log says it, in the order things happened: the sentence when heard, the answer when said
            lines = room.log_lines()
            asked = lines.index("Person: " + json.dumps(p["question"], ensure_ascii=False))
            self.assertEqual(lines[asked + 1], 'You: "Parce que tu l’as demandé."')

        self.both(scenario)

    def test_a_queued_task_a_stop_drops_gets_its_line_in_the_log(self):
        async def scenario(room, p):
            with named.router("WORK", "STOP"):
                await room.submit(p["later"], {})
                await settle()
                await room.submit(p["stop"], {})
                await settle()
            log = "\n".join(room.log_lines())
            self.assertIn("Person (a stop): " + json.dumps(p["stop"], ensure_ascii=False), log)
            self.assertIn("Stopped at the person's request: " + json.dumps(p["later"], ensure_ascii=False), log)

        self.both(scenario)

    def test_a_named_fragment_waits_for_the_rest(self):
        # "OpenCode, et ajoute aussi" is not finished: it waits like any other fragment, nothing reaches the agent
        async def scenario(room, p):
            text = {"fr": "OpenCode, et ajoute aussi", "en": "OpenCode, and also add"}[sl.lang()]
            gate = asyncio.Event()
            with named.router("UNFINISHED"), base.waiting_for_the_rest(room, gate):
                await room.submit(text, {})
                await settle()
                self.assertEqual(room.ag.steered, [])
                self.assertIsNotNone(room.held)
                gate.set()
                await settle()

        self.both(scenario)

    def test_a_stop_said_after_an_unfinished_sentence_is_a_stop_never_its_end(self):
        async def scenario(room, p):
            fragment = {"fr": "Crée un fichier qui s’appelle", "en": "Make a file called"}[sl.lang()]
            stop = {"fr": "Stop, laisse tomber.", "en": "Stop, never mind."}[sl.lang()]
            seen, gate = [], asyncio.Event()
            with named.router("UNFINISHED", "STOP", seen=seen), base.waiting_for_the_rest(room, gate):
                await room.submit(fragment, {})
                await settle()
                await room.submit(stop, {})
                await settle()
                gate.set()
                await settle()
            self.assertEqual(seen, [fragment])  # never joined to it, and only stops: at once, without the model
            self.assertEqual(room.ag.stopped, 1)

        self.both(scenario)

    def test_a_fragment_while_the_agent_asks_waits_for_the_rest(self):
        async def scenario(room, p):
            room.form = ({"id": "f1", "fields": [{"label": "Nom ?", "options": []}]}, 0)
            answered = []

            async def on_form(sid, text, t):
                answered.append(text)

            gate = asyncio.Event()
            text = {"fr": "Appelle-le euh", "en": "Call it um"}[sl.lang()]
            with named.router("UNFINISHED"), mock.patch.object(room, "on_form", on_form), \
                    base.waiting_for_the_rest(room, gate):
                await room.submit(text, {})
                await settle()
                self.assertEqual(answered, [])  # not sent as the answer yet
                self.assertIsNotNone(room.held)
                gate.set()
                await settle()

        self.both(scenario)

    def test_a_failed_write_is_not_a_file_of_the_session(self):
        async def scenario(room, p):
            room.ag.rewrite = [("started", ("write", "w1", {})), ("result", ("write", "w1", False, [])),
                               ("started", ("write", "w2", {})), ("result", ("write", "w2", True, [])),
                               ("part", base.DONE), ("visible", [base.DONE])]
            names = iter(["écrit · notes.txt", "écrit · page.html"])
            with mock.patch.object(conduct, "tool_label", lambda name, inputs: next(names)):
                await base.finish(room)
            self.assertEqual(list(room.files), ["page.html"])
            self.assertNotIn("notes.txt", room.state_card())

        self.both(scenario)


class AgentAsks(unittest.TestCase):
    """The agent asked a question on screen: the relay sees it, and only an answer goes to it."""

    session = base.ConductRoutingTest.session
    both = base.ConductRoutingTest.both

    def form(self, room):
        room.form = ({"id": "f1", "fields": [{"description": "Quel nom pour le fichier ?", "options": []}]}, 0, {}, room.job)

    def test_the_question_is_in_the_log_and_the_relay_is_told_it_waits(self):
        async def scenario(room, p):
            self.form(room)
            await room.prompt_field(room.job)
            await settle()
            self.assertIn('You (the agent\'s question, on screen): "Quel nom pour le fichier ?"', room.log_lines())
            self.assertIn("The agent asks, on screen, and waits for the answer: «Quel nom pour le fichier ?»",
                          room.relay_notes("", "agent"))

        self.both(scenario)

    def test_only_an_answer_goes_to_the_agent(self):
        async def scenario(room, p):
            self.form(room)
            answered, asked_again = [], []

            async def on_form(sid, text, t):
                answered.append(text)

            async def prompt_field(job):
                asked_again.append(job)

            with mock.patch.object(room, "on_form", on_form), mock.patch.object(room, "prompt_field", prompt_field):
                for label, text in (("NOTHING", "Chérie, tu as vu mes clés ?"), ("READ", "Répète la question."),
                                    ("ADD", "notes.txt")):
                    with named.router(label):
                        await room.submit(text, {})
                        await settle()
            self.assertEqual(answered, ["notes.txt"])  # what was said to someone else never answers the agent
            self.assertEqual(asked_again, [room.job])  # "repeat the question" repeats it

        self.both(scenario)


class AgentAsksMore(unittest.TestCase):
    session = base.ConductRoutingTest.session
    both = base.ConductRoutingTest.both

    def form(self, room):
        room.form = ({"id": "f1", "fields": [{"description": "Quel nom ?", "options": []}]}, 0, {}, room.job)

    def test_a_talk_without_a_question_mark_answers_the_agent_and_a_question_is_for_the_relay(self):
        async def scenario(room, p):
            self.form(room)
            answered = []

            async def on_form(sid, text, t):
                answered.append(text)

            with mock.patch.object(room, "on_form", on_form):
                with named.router("TALK"):
                    await room.submit("Choisis toi-même.", {})
                    await settle()
                    await room.submit("Pourquoi tu me demandes ça ?", {})
                    await settle()
            self.assertEqual(answered, ["Choisis toi-même."])

        self.both(scenario)

    def test_read_it_all_reads_what_was_cut_before_the_question(self):
        async def scenario(room, p):
            self.form(room)
            room.cut_full = "Un. Deux. Trois. Quatre."
            asked_again = []

            async def prompt_field(job):
                asked_again.append(job)

            with mock.patch.object(room, "prompt_field", prompt_field), named.router("READ"):
                await room.submit({"fr": "Lis-moi tout.", "en": "Read it all."}[sl.lang()], {})
                await settle()
            self.assertEqual(asked_again, [])
            said = [d["text"] for k, d in room.events if k == "part" and d.get("role") == "voice"]
            self.assertEqual(said[-1], "Un. Deux. Trois. Quatre.")

        self.both(scenario)

    def test_nothing_for_the_agent_still_lets_a_waiting_answer_be_said(self):
        async def scenario(room, p):
            self.form(room)
            delivered = []
            with mock.patch.object(room, "deliver_deferred", lambda sid, t: delivered.append(sid)), named.router("NOTHING"):
                await room.submit("Chérie, tu as vu mes clés ?", {})
                await settle()
            self.assertEqual(delivered, [room.seq])
            self.assertEqual(room.job.voice, room.seq)

        self.both(scenario)


class AfterTheWork(unittest.TestCase):
    session = base.ConductRoutingTest.session
    both = base.ConductRoutingTest.both

    def test_a_promise_is_kept_when_the_task_fails(self):
        async def scenario(room, p):
            room.job.promised = True
            room.ag.rewrite = [("part", ""), ("visible", [""])]  # no answer: the task ends without a sure result
            await base.finish(room)
            await asyncio.sleep(0.35)  # the promise waits for a quiet moment: 0.3 s when nobody speaks
            await settle()
            said = [d["text"] for k, d in room.events if k == "part" and d.get("role") == "voice"]
            self.assertIn("La tâche s’est arrêtée sans résultat sûr. Les détails sont à l’écran.", said)

        self.both(scenario)

    def test_a_promise_waiting_for_quiet_is_dropped_by_a_stop(self):
        async def scenario(room, p):
            job = room.job
            job.promised, job.success = True, False
            room.listener.active = True  # the person speaks: the promise waits for quiet
            keeping = asyncio.ensure_future(room.keep_promise(job))
            await asyncio.sleep(0.35)
            room.stop_seq = job.id + 1  # then says stop
            room.listener.active = False
            await asyncio.sleep(0.35)
            await keeping
            said = [d["text"] for k, d in room.events if k == "part" and d.get("role") == "voice"]
            self.assertNotIn("La tâche s’est arrêtée sans résultat sûr. Les détails sont à l’écran.", said)

        self.both(scenario)

    def test_a_question_right_after_a_stop_is_answered_never_sent_as_a_task(self):
        async def scenario(room, p):
            job = room.job
            job.cancel = room.cancel - 1  # the task was stopped; a question's turn still holds it
            answered = mock.AsyncMock(return_value="Oui, j’ai tout arrêté.")
            with mock.patch.object(conduct.front, "reply", answered):
                await room.secondary(job, room.seq + 1, "Tu as bien arrêté ?", 0.0, room.cancel, "QUESTION", None)
                await settle()
            self.assertEqual(room.ag.asked, [p["task"]])  # nothing new sent to the agent
            answered.assert_awaited()

        self.both(scenario)

    def test_the_card_says_an_approval_waits(self):
        async def scenario(room, p):
            pending = asyncio.get_running_loop().create_future()
            room.ag.approvals = type("Approvals", (), {"open": {"r1": (pending, "supprimer le dossier photos")}})()
            card = room.state_card()
            self.assertIn("Waiting: the agent needs the person's approval on screen before it goes on.", card)
            self.assertNotIn("supprimer le dossier photos", card)  # the request itself stays on screen
            pending.set_result(True)
            self.assertNotIn("approval on screen", room.state_card())

        self.both(scenario)

    def test_a_yes_right_after_the_relay_offered_is_read(self):
        # "Je peux t’en chercher un sur le web, si tu veux." has no question mark: the yes goes to the relay
        async def scenario(room, p):
            room.remember("Tu connais un bon restaurant ?", "Je peux t’en chercher un sur le web après, si tu veux.")
            seen = []
            with named.router("WORK", seen=seen):
                await room.submit({"fr": "Oui.", "en": "Yes."}[sl.lang()], {})
                await settle()
            self.assertEqual(seen, [{"fr": "Oui.", "en": "Yes."}[sl.lang()]])

        self.both(scenario)

    def test_a_hesitation_after_the_relay_spoke_is_still_nothing_to_act_on(self):
        async def scenario(room, p):
            room.remember("Tu connais un bon restaurant ?", "Je peux t’en chercher un sur le web après, si tu veux.")
            never = mock.AsyncMock(side_effect=AssertionError("the model was asked"))
            seq = room.seq
            with mock.patch.object(conduct.router, "route", never):
                await room.submit("Hmm.", {})
                await settle()
            never.assert_not_awaited()
            self.assertEqual(room.seq, seq)  # nothing cut, no turn: the answer goes on
            self.assertEqual(room.events[-1], ("ignored", {}))

        self.both(scenario)

    def test_what_the_stopped_work_deferred_is_never_said_later(self):
        async def scenario(room, p):
            passage = room.playback.begin(room.job.id)
            passage.text = "Voici la moitié du travail."
            room.playback.defer(passage)
            self.assertTrue(room.playback.ready())
            with named.router("STOP"):
                await room.submit(p["stop"], {})
                await settle()
            self.assertFalse(room.playback.ready())  # the next status question replayed it with "Voici ma réponse."

        self.both(scenario)

    def test_a_relay_named_question_about_opencode_is_answered_not_sent(self):
        async def idle(room, p):
            text = {"fr": "Relais, c’est quoi OpenCode ?", "en": "Relay, what is OpenCode?"}
            with named.router("TALK"):
                await room.submit(text[sl.lang()], {})
                await settle()
            self.assertEqual(room.ag.asked, [])

        with mock.patch.object(type(self), "session", named.idle_session):
            self.both(idle)

    def test_an_unread_sentence_is_never_the_agent_s_answer(self):
        async def scenario(room, p):
            room.form = ({"id": "f1", "fields": [{"description": "Quel nom ?", "options": []}]}, 0, {}, room.job)
            answered = []

            async def on_form(sid, text, t):
                answered.append(text)

            failing = mock.patch.object(conduct.router.decider, "infer", mock.AsyncMock(side_effect=ValueError("read")))
            with mock.patch.object(room, "on_form", on_form), failing:
                await room.submit("Appelle-le notes.", {})
                await settle()
            self.assertEqual(answered, [])
            self.assertEqual(receipts(room, room.seq), ["Rien lancé"])

        self.both(scenario)

    def test_a_relay_named_request_to_pass_work_on_reaches_opencode(self):
        async def idle(room, p):
            text = {"fr": "Relais, dis à OpenCode de créer notes.txt.", "en": "Relay, tell OpenCode to create notes.txt."}
            with named.router("WORK"):
                await room.submit(text[sl.lang()], {})
                await settle()
            self.assertEqual(room.ag.asked, [text[sl.lang()]])

        with mock.patch.object(type(self), "session", named.idle_session):
            self.both(idle)

    def test_a_pure_stop_never_waits_for_the_model(self):
        async def scenario(room, p):
            never = mock.AsyncMock(side_effect=AssertionError("the model was asked"))
            with mock.patch.object(conduct.router, "route", never):
                await room.submit({"fr": "Stop !", "en": "Stop!"}[sl.lang()], {})
                await settle()
            never.assert_not_awaited()
            self.assertEqual(room.ag.stopped, 1)

        self.both(scenario)


class ReadItAll(unittest.TestCase):
    session = base.ConductRoutingTest.session
    both = base.ConductRoutingTest.both

    def test_idle_it_reads_the_latest_cut_answer(self):
        async def scenario(room, p):
            room.last_full = "Réponse courte."
            for chunk in room.capped("Un. Deux. Trois. Quatre."):
                pass
            self.assertEqual(room.cut_full, "Un. Deux. Trois. Quatre.")
            for chunk in room.capped("Cinq. Six. Sept."):
                pass
            with named.router("READ"):
                await room.submit({"fr": "Lis-moi tout.", "en": "Read it all."}[sl.lang()], {})
                await settle()
            said = [d["text"] for k, d in room.events if k == "part" and d.get("role") == "voice"]
            self.assertEqual(said[-1], "Cinq. Six. Sept.")  # the newer cut, not an older one

        with mock.patch.object(type(self), "session", named.idle_session):
            self.both(scenario)

    def test_while_the_answer_streams_the_rest_is_said_on_the_turn_that_asked(self):
        async def scenario(room, p):
            middle = asyncio.Event()

            async def ask(text, emit, job):
                room.ag.asked.append(text)
                await emit("receipt", None)
                await emit("part", "Un. Deux. Trois. ")
                await middle.wait()
                await emit("part", "Quatre. Cinq.")
                await emit("visible", ["Un. Deux. Trois. Quatre. Cinq."])

            room.ag.ask = ask
            with named.router("WORK"):
                await room.submit(p["task"], {})
                await settle()
            first = base.spoken(room)
            self.assertEqual(first, ["Un. ", "Deux. ", "La suite est à l’écran."])
            with named.router("READ"):
                await room.submit({"fr": "Lis-moi tout.", "en": "Read it all."}[sl.lang()], {})
                await settle()
            self.assertEqual(base.spoken(room), ["Trois. "])  # what the cut left unsaid
            middle.set()
            await settle()
            self.assertEqual(base.spoken(room), ["Quatre. ", "Cinq."])  # the rest, on the turn that asked, once

        with mock.patch.object(type(self), "session", named.idle_session):
            self.both(scenario)

    def test_a_new_passage_of_the_same_task_ends_the_older_cut(self):
        async def scenario(room, p):
            job = room.job
            first, second = room.playback.begin(job.id), room.playback.begin(job.id)
            for seg in ("Un. ", "Deux. ", "Trois. "):
                room.say_part(room.seq, seg, first, job)
            self.assertEqual((room.cut_job, room.cut_rest), (job, ["Trois. "]))
            room.say_part(room.seq, "Nouveau. ", second, job)
            self.assertEqual((room.cut_job, room.cut_rest), (None, []))

        self.both(scenario)

    def test_a_promise_to_read_it_all_is_kept_when_the_task_fails(self):
        async def scenario(room, p):
            with named.router("READ"):
                await room.submit({"fr": "Lis-moi tout.", "en": "Read it all."}[sl.lang()], {})
                await settle()
            self.assertTrue(room.job.promised)  # "I'll read it all when it's ready": kept, or its failure said

        self.both(scenario)

    def test_an_answer_said_in_full_is_not_overridden_by_an_older_cut_one(self):
        async def scenario(room, p):
            room.cut_full = "Une vieille réponse. Deux. Trois."
            room.ag.rewrite = [("part", "Fait."), ("visible", ["Fait."])]
            await base.finish(room)
            self.assertEqual((room.cut_full, room.last_full), ("", "Fait."))

        self.both(scenario)

    def test_while_a_new_answer_is_said_an_older_cut_one_is_not_read(self):
        async def scenario(room, p):
            room.cut_full = "Une ancienne réponse coupée. Deux. Trois."
            middle = asyncio.Event()

            async def ask(text, emit, job):
                await emit("receipt", None)
                await emit("part", "Un. ")
                await middle.wait()
                await emit("part", "Deux. Trois.")
                await emit("visible", ["Un. Deux. Trois."])

            room.ag.ask = ask
            with named.router("WORK"):
                await room.submit(p["task"], {})
                await settle()
            self.assertEqual(base.spoken(room), ["Un. "])
            with named.router("READ"):
                await room.submit({"fr": "Lis-moi tout.", "en": "Read it all."}[sl.lang()], {})
                await settle()
            middle.set()
            await settle()
            said = base.spoken(room)
            self.assertNotIn("Une ancienne réponse coupée.", "".join(said))
            self.assertEqual(said, ["Deux. ", "Trois."])

        with mock.patch.object(type(self), "session", named.idle_session):
            self.both(scenario)


class Log(unittest.TestCase):
    def test_a_very_long_log_gives_way_in_one_step_and_keeps_its_new_beginning(self):
        room = base.Room()
        room.log = [f"Person: \"phrase {n} " + "x" * 80 + '"' for n in range(400)]
        first = room.log_lines()
        self.assertLessEqual(sum(len(x) + 1 for x in first), conduct.LOG_MAX * 2 // 3)
        self.assertEqual(room.log, first)  # what gave way is not kept in memory either
        room.log.append('You: "Et une de plus."')
        again = room.log_lines()
        self.assertEqual(again[0], first[0])  # the same beginning: the engine's cache still holds it
        self.assertEqual(again[-1], 'You: "Et une de plus."')


class Hindi(unittest.TestCase):
    def test_a_hindi_answer_is_cut_after_two_sentences_too(self):
        import re as _re
        room = base.Room()
        room.split = lambda text, final=False: _re.findall(r"[^.!?।]+[.!?।]+\s*", text)  # as narration.split reads Hindi
        self.assertEqual(room.capped("एक। दो। तीन।")[-1], "La suite est à l’écran.")


class Paths(unittest.TestCase):
    def test_the_default_work_folder_is_never_said(self):
        for text in ("J’ai écrit /home/u/Alzeo Live/fichier.txt.", "J’ai écrit ~/Alzeo Live/fichier.txt."):
            with self.subTest(text=text):
                self.assertEqual(str(conduct.speakable(text)), "J’ai écrit fichier.txt.")


class StopWords(unittest.TestCase):
    def test_a_sentence_made_only_of_stops_is_a_stop(self):
        for lang, text, expect in (("fr", "Stop, laisse tomber.", True), ("fr", "Non, laisse tomber, arrête tout.", True),
                                   ("fr", "Ok, arrête tout.", True), ("fr", "Stop two.", False),
                                   ("fr", "Arrête de toucher au CSS.", False), ("en", "Stop, never mind.", True),
                                   ("en", "Stop adding stars.", False), ("fr", "", False)):
            with self.subTest(text=text):
                self.assertIs(conduct.address.stop_words(text, lang), expect)


if __name__ == "__main__":
    unittest.main()

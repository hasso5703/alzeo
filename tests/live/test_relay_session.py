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
            self.assertTrue(real.endswith("Person: " + json.dumps(p["question"], ensure_ascii=False) + "\n"))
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
            self.assertEqual(seen, [fragment, stop])  # read alone, never joined to the fragment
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

"""Exercise the actual voice router with deterministic model responses."""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
with (
    mock.patch.object(sys, "path", [str(ROOT), *sys.path]),
    mock.patch.dict(sys.modules),
):
    for name in ("speechlang", "side", "quick", "literal", "briefing"):
        sys.modules.pop(name, None)
    sys.modules["voiceagent"] = SimpleNamespace(
        PROXY_SSL=False, key=lambda: "local", BASE="unused", MODEL="local"
    )
    sys.modules["hints"] = SimpleNamespace(hint=None)
    sys.modules["spoken"] = SimpleNamespace()
    sys.modules["aiohttp"] = SimpleNamespace(ClientError=OSError)
    import side
    import quick


class Route(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_synthetic_probe_can_wait_for_first_prefill(self):
        decider = quick.Decider()
        with (
            mock.patch.object(quick, "ids", return_value={1: "A", 2: "B"}),
            mock.patch.object(
                decider, "infer", side_effect=[("INFO", 1), ("STEER", 1), ("INFO", 1)]
            ) as infer,
        ):
            self.assertTrue(await decider.warm(None))
            self.assertEqual(await decider.label(None, "Où en es-tu ?", ""), "INFO")
            self.assertEqual([x.kwargs["timeout"] for x in infer.await_args_list], [12, 12, 2.2])

    async def test_second_read_cannot_turn_a_question_into_a_task(self):
        for first, second, result in [
            (("QUESTION", 0.4), ("STEER", 0.99), "CLARIFY"),
            (("STEER", 0.57), ("INFO", 0.96), None),
            (("STEER", 0.57), ("STEER", 0.93), "STEER"),
            (("STEER", 0.57), ("STEER", 0.51), None),
            (("QUESTION", 0.39), ("QUESTION", 0.70), "QUESTION"),
            (("MUET", 0.31), ("VOIX+STEER", 0.98), "CLARIFY"),
            (("QUESTION", 0.32), ("ARRET", 0.99), None),
        ]:
            with self.subTest(first=first, second=second):
                client = quick.Decider()
                with (
                    mock.patch.object(client, "choose", return_value=first),
                    mock.patch.object(client, "infer", return_value=second) as infer,
                    mock.patch.object(quick.sl, "lang", return_value="en"),
                ):
                    self.assertEqual(await client.label(None, "my words", "my task"), result)
                    self.assertIn("my words", infer.await_args.args[1])
                    self.assertIn("my task", infer.await_args.args[1])

    async def test_an_unclear_fragment_does_not_create_a_new_instruction(self):
        for first, second in [
            (("INFO", 0.46), ("QUESTION", 0.62)),
            (("INFO", 0.39), ("STEER", 0.66)),
            (("QUEUE", 0.43), ("INFO", 0.54)),
        ]:
            with (
                self.subTest(first=first, second=second),
                mock.patch.object(quick.decider, "choose", return_value=first),
                mock.patch.object(quick.decider, "infer", return_value=second),
                mock.patch.object(quick.sl, "lang", return_value="fr"),
                mock.patch.object(side, "query") as fallback,
            ):
                kind, answer = await side.route(None, "En travaillant sur le...", {})
                self.assertEqual(kind, "CLARIFY")
                # it says how to name the voice the sentence is for
                self.assertIn("Commence par « OpenCode »", answer)
                self.assertIn("« Relais »", answer)
                fallback.assert_not_called()

    async def test_said_to_the_relay_it_answers_and_passes_nothing_on(self):
        # work said to the relay is told how to reach OpenCode; an unclear sentence is answered
        not_sent = "Je ne transmets pas ce qu’on me dit à moi. Pour qu’OpenCode le fasse, commence ta phrase par « OpenCode »."
        for first, second, want in [
            (("STEER", 0.9), ("STEER", 0.9), not_sent),
            (("QUEUE", 0.9), ("QUEUE", 0.9), not_sent),
            (("BOTH", 0.95), ("BOTH", 0.95), not_sent),
            (("INFO", 0.46), ("QUESTION", 0.62), "Je réponds moi-même."),  # unclear: CLARIFY without the name
        ]:
            with (
                self.subTest(first=first),
                mock.patch.object(quick.decider, "choose", return_value=first),
                mock.patch.object(quick.decider, "infer", return_value=second),
                mock.patch.object(quick.sl, "lang", return_value="fr"),
                mock.patch.object(side, "query", return_value="Je réponds moi-même."),
            ):
                kind, answer = await side.route(None, "Relais, tu fais quoi ?", {"relay": True})
                self.assertEqual((kind, answer), ("QUESTION", want))

    async def test_said_to_opencode_only_a_stop_or_a_silence_keeps_its_handling(self):
        for first, want in [
            (("ARRET", 0.95), "ARRET"), (("PAUSE", 0.95), "PAUSE"), (("MUET", 0.95), "MUET"),
            (("QUEUE", 0.95), "QUEUE"), (("INFO", 0.95), "STEER"), (("QUESTION", 0.95), "STEER"),
            (("INFO", 0.46), "STEER"),  # unclear: CLARIFY without the name
        ]:
            with (
                self.subTest(first=first),
                mock.patch.object(quick.decider, "choose", return_value=first),
                mock.patch.object(quick.decider, "infer", return_value=("QUESTION", 0.62)),
                mock.patch.object(quick.sl, "lang", return_value="fr"),
                mock.patch.object(side, "query", side_effect=AssertionError("composed")),
            ):
                self.assertEqual(await side.route(None, "OpenCode, regarde.", {"agent": True}), (want, ""))

    async def test_status_question_without_a_change(self):
        with (
            mock.patch.object(quick.decider, "choose", return_value=("BOTH", 0.72)),
            mock.patch.object(quick.decider, "infer", return_value=("INFO", 0.91)),
            mock.patch.object(quick.sl, "lang", return_value="en"),
        ):
            self.assertEqual(await side.route(None, "Is that part done?", {}), ("INFO", ""))

    async def test_mode_check_can_only_change_audio_in_an_already_recognized_mixed_task(self):
        client = quick.Decider()
        for mode, expected in [
            (("MUET+STEER", 0.94), "MUET+STEER"),
            (("MUET+STEER", 0.72), "VOIX+STEER"),
            (TimeoutError(), "VOIX+STEER"),
        ]:
            with (
                self.subTest(mode=mode),
                mock.patch.object(client, "choose", return_value=("VOIX+STEER", 0.72)),
                mock.patch.object(client, "infer", side_effect=[mode]) as infer,
                mock.patch.object(quick.sl, "lang", return_value="fr"),
            ):
                self.assertEqual(await client.label(None, "une demande", "tâche"), expected)
                self.assertEqual(
                    set(infer.await_args.args[2].values()), {"MUET+STEER", "VOIX+STEER"}
                )

    async def test_clear_labels_need_one_decision(self):
        client = quick.Decider()
        with (
            mock.patch.object(client, "choose", return_value=("MUET+STEER", 0.98)),
            mock.patch.object(client, "infer") as infer,
        ):
            self.assertEqual(await client.label(None, "abc", "task"), "MUET+STEER")
            infer.assert_not_awaited()

    async def test_optional_ack_can_cover_a_slow_decision_without_confirming_delivery(self):
        for result, label in (("ETAT", "INFO"), ("PRECISION", "STEER")):
            with self.subTest(result=result):
                steps = []

                async def reply(*args):
                    steps.append("fallback")
                    return result

                obs = {"aside": lambda: steps.append("consider_ack")}
                with (
                    mock.patch.object(quick.decider, "label", return_value=None),
                    mock.patch.object(side, "query", reply),
                ):
                    self.assertEqual(await side.route(None, "phrase", obs), (label, ""))
                self.assertEqual(steps, ["consider_ack", "fallback"])

    async def test_fast_mode_switch_has_no_ack(self):
        obs = {"aside": mock.Mock()}
        for action in ("PAUSE", "MUET", "ARRET", "VOIX"):
            with mock.patch.object(quick.decider, "label", return_value=action):
                self.assertEqual(await side.route(None, "phrase", obs), (action, ""))
        obs["aside"].assert_not_called()

    async def test_fallback_instruction_never_replaces_the_original_words(self):
        phrase = "Actually, add the second name too."
        with (
            mock.patch.object(quick.decider, "label", return_value=None),
            mock.patch.object(side, "query", side_effect=["Not a label", "PRECISION"]) as choose,
        ):
            self.assertEqual(await side.route(None, phrase, {}), ("STEER", ""))
        self.assertEqual([x.args[3] for x in choose.await_args_list], [phrase, phrase])

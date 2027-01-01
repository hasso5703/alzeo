"""The recognizer must confirm real words before sending a request."""

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [str(ROOT), *sys.path]):
    sys.modules.pop("recognition", None)
    import recognition as rx


def read(raw, finish="stop"):
    return rx.decode_asr({"choices": [{"finish_reason": finish, "message": {"content": raw}}]})


class Recognition(unittest.TestCase):
    def test_instruction_in_silence_is_not_a_command(self):
        for label in ("None", "no speech", "UNKNOWN", ""):
            with self.subTest(label=label):
                self.assertEqual(
                    read(f"language {label}<asr_text>Transcrire audio à texte (langue: fr)."), ""
                )
        self.assertEqual(read("language French<asr_text>Lis nom . txt."), "Lis nom.txt.")
        self.assertEqual(read("language French<asr_text>Oui."), "Oui.")
        self.assertIsNone(read("language French<asr_text>Lance le", "length"))
        self.assertIsNone(read("language French<asr_text>Lis<asr_text>nom.txt"))
        self.assertIsNone(read("Transcribe to English."))

    def test_a_reading_in_another_language_is_not_confirmed(self):
        # Seen in a French conversation: "Oui." came back as English "We.", a hum as "嗯。".
        with rx.sl.use("ff_siwis"):
            for raw in (
                "language English<asr_text>We.",
                "language English<asr_text>Stop two.",
                "language Chinese<asr_text>嗯。",
            ):
                with self.subTest(raw=raw):
                    self.assertIsNone(read(raw))
            self.assertEqual(read("language French<asr_text>Oui."), "Oui.")
            self.assertEqual(read("language None<asr_text>"), "")
        with rx.sl.use("af_heart"):
            self.assertEqual(read("language English<asr_text>Yes."), "Yes.")
            self.assertIsNone(read("language French<asr_text>Oui."))
        self.assertTrue(rx.foreign("language English<asr_text>We.", "French"))
        for raw in ("language French<asr_text>Oui.", "language None<asr_text>", "We."):
            self.assertFalse(rx.foreign(raw, "French"))

    def test_unconfirmed_filler_in_short_noise(self):
        with rx.sl.use("ff_siwis"):
            self.assertTrue(rx.unconfirmed_noise("嗯。", "", {"speech": 352}))
            for val in ("À toi", "2", "Non", "Stop", "Oui.", "en fait", "Zürich"):
                self.assertFalse(rx.unconfirmed_noise(val, "", {"speech": 352}))
            self.assertTrue(rx.unconfirmed_noise("嗯。", "draft", {"speech": 352}))
            self.assertFalse(rx.unconfirmed_noise("嗯。", "嗯", {"speech": 352}))
            self.assertFalse(rx.unconfirmed_noise("真的？", "", {"speech": 2304}))
            self.assertFalse(rx.unconfirmed_noise("嗯。", "", {"speech": 352, "segments": 2}))

    def test_an_echo_can_begin_like_a_correction(self):
        cases = [
            (
                "No tool is currently running.",
                ["OpenCode is working out the next step. No tool is currently running."],
            ),
            ("Non, le fichier n'existe pas.", ["Non, le fichier n’existe pas !"]),
            ("Please choose a project", ["please choose", "a project."]),
            ("Sí, la tarea está terminada", ["Sí, la tarea está terminada."]),
        ]
        for heard, spoken in cases:
            with self.subTest(heard=heard):
                self.assertTrue(rx.is_echo(heard, spoken))

    def test_user_can_still_interrupt(self):
        with rx.sl.use("ff_siwis"):
            for heard in [
                "stop",
                "non",
                "attends",
                "Non, je veux le texte en violet",
                "Coupe le son",
            ]:
                self.assertFalse(rx.is_echo(heard, ["Non, le texte est en jaune."]))
            self.assertFalse(rx.is_echo("Non.", ["Non."]))
            self.assertFalse(rx.is_echo("le text", ["le texte en jaune."]))
            self.assertFalse(rx.is_echo("lance le travail", []))

#!/usr/bin/env python3
"""Run with the speech lane's pinned wheels. No model or network required."""
import importlib.util
import pathlib
import unittest
from unittest.mock import patch

from kokoro_onnx.tokenizer import Tokenizer

REPO = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("speech_server", REPO / "servers/speech-server.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)


def espeak_mappings():
    # A new backend loads a fresh copy of the library, even after garbage collection.
    return sum("libespeak" in line and "r-xp" in line
               for line in pathlib.Path("/proc/self/maps").read_text().splitlines())


class FrenchPhonemes(unittest.TestCase):
    def test_real_phonemes_and_stable_library_count(self):
        tokenizer = Tokenizer()
        spoken = []

        def create(text, *, voice, speed, lang, is_phonemes):
            spoken.append(text if is_phonemes else tokenizer.phonemize(text, lang))
            return [0.0], 24000

        with patch("onnxruntime.InferenceSession"), patch("kokoro_onnx.Kokoro.from_session") as load:
            engine = load.return_value
            engine.get_voices.return_value = ["af_heart", "ff_siwis"]
            engine.create.side_effect = create
            tts = ss.KokoroTTS("model", "voices", 1)

        def french():
            tts.synth("Kokoro, eSpeak, Qwen3 ASR, WhatsApp, Hermes.", "ff_siwis", 1.0, "fr-fr")
            args, kwargs = engine.create.call_args
            self.assertTrue(kwargs["is_phonemes"])
            self.assertNotIn("(en)", args[0])
            self.assertNotIn("(fr)", args[0])
            self.assertIn("spˈiːk", tokenizer.known(args[0]))
            return args[0]

        def english():
            tts.synth("Hello", "af_heart", 1.0, "en-us")
            self.assertFalse(engine.create.call_args.kwargs["is_phonemes"])
            self.assertTrue(spoken[-1])
            return spoken[-1]

        expected = french()
        expected_english = english()
        initial = espeak_mappings()
        self.assertGreater(initial, 0)
        for _ in range(10):
            self.assertEqual(french(), expected)
            self.assertEqual(english(), expected_english)
        self.assertEqual(espeak_mappings(), initial)


if __name__ == "__main__":
    unittest.main()

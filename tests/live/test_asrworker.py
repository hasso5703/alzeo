"""The verifier reads a sound in the conversation's language and never promotes a draft alone."""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", [str(ROOT), *sys.path]):
    for name in ("asrworker", "recognition"):
        sys.modules.pop(name, None)
    sys.modules.update(
        numpy=types.SimpleNamespace(),
        locations=types.SimpleNamespace(RUN=None),
        verify=types.SimpleNamespace(Model=None),
    )
    import asrworker
    import recognition

TAG = "language French<asr_text>"


class Qwen:
    """The readings the native verifier gives, in order, and what it was asked."""

    def __init__(self, *readings):
        self.readings = list(readings)
        self.calls = []

    def __call__(self, x, draft, block=16, peer=-1, prefix=""):
        self.calls.append((draft, prefix))
        return self.readings.pop(0), [0] * 6


def transcript(qwen, draft, language="fr"):
    return asrworker.transcript(qwen, "audio", language, draft, 16, 7)


def final(raw, voice="ff_siwis"):
    with recognition.sl.use(voice):
        return recognition.decode_asr({"choices": [{"finish_reason": "stop", "message": {"content": raw}}]})


class Verify(unittest.TestCase):
    def test_the_conversation_language_or_silence_takes_one_reading(self):
        for raw in (TAG + "Oui.", "language None<asr_text>", "Transcribe to English."):
            with self.subTest(raw=raw):
                qwen = Qwen(raw)
                self.assertEqual(transcript(qwen, "Oui."), raw)
                self.assertEqual(qwen.calls, [(TAG + "Oui.", "")])

    def test_a_reading_in_another_language_gives_way_to_the_draft_of_this_language(self):
        cases = [
            # draft of this conversation's recognizer, Qwen's reading, final
            ("Oui.", "language English<asr_text>We.", "Oui."),
            ("Ouais.", "language Chinese<asr_text>吴畏。", "Ouais."),
            ("Stop tout.", "language English<asr_text>Stop two.", "Stop tout."),
            ("", "language Chinese<asr_text>嗯。", None),  # a hum: nothing in the draft, not confirmed
        ]
        for draft, first, want in cases:
            with self.subTest(first=first):
                qwen = Qwen(first)
                out = transcript(qwen, draft)
                self.assertEqual(qwen.calls, [(TAG + draft, "")])  # one reading, never a second one
                self.assertEqual(final(out), want)
        # in an English conversation, the same rule
        qwen = Qwen("language French<asr_text>Oui.")
        self.assertEqual(final(transcript(qwen, "We.", "en"), "af_heart"), "We.")

    def test_a_long_draft_the_verifier_did_not_confirm_stays_unconfirmed(self):
        # a word or two heard in another language, and a whole instruction in the draft: they disagree
        qwen = Qwen("language English<asr_text>We.")
        self.assertIsNone(final(transcript(qwen, "Crée un fichier test maintenant")))

    def test_a_whole_sentence_in_another_language_is_kept(self):
        # a bilingual person says a sentence in English in a French conversation: Qwen's reading is what was said,
        # never this conversation's draft of it
        qwen = Qwen("language English<asr_text>Can you make the title blue please?")
        out = transcript(qwen, "Quand tu me que le titre bleu")
        self.assertEqual(final(out), "Can you make the title blue please?")


if __name__ == "__main__":
    unittest.main()

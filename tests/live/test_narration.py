"""Spoken renderings should be independent of OpenCode chunk boundaries."""

import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "servers/live"
with patch.object(sys, "path", [str(SRC), *sys.path]), patch.dict(sys.modules):
    for name in ("narration", "speechlang"):
        sys.modules.pop(name, None)
    audio = importlib.import_module("narration")


def render(chunks):
    pending = ""
    outputs = []
    for part in chunks:
        pending += part
        for sent in audio.split(pending):
            outputs.append(sent)
            pending = pending[len(sent) :]
    outputs.extend(audio.split(pending, True))
    assert "".join(outputs) == "".join(chunks)
    return " ".join(filter(None, map(audio.clean, outputs)))


class NarrationTests(unittest.TestCase):
    def variations(self, text):
        for i in range(len(text) + 1):
            yield render((text[:i], text[i:]))
        yield render(list(text))

    def test_a_path_with_an_identifier_folder_is_said_by_its_file_name(self):
        with patch.object(audio, "tr", lambda s: s):
            self.assertEqual(audio.clean("Voir /home/01a2b49d-64f5-79e1-908c-093620bf952c/notes.txt").strip(), "Voir notes.txt")

    def test_code_and_query_are_never_split_into_spoken_sentences(self):
        fence = chr(96) * 3
        text = (
            "I checked. Here is the file.\n"
            + fence
            + "python\nprint('Alpha. Beta!')\n"
            + "debug " * 37
            + "\n"
            + fence
            + "\nUse https://example.com/path?selection=indigo&"
            + "line=1&" * 22
            + "filter=work. Then continue."
        )
        with audio.sl.use("af_heart"):
            for result in self.variations(text):
                self.assertIn("I checked.", result)
                self.assertIn("Then continue.", result)
                self.assertEqual(result.count(audio.tr("Bloc de code à l’écran.")), 1)
                self.assertEqual(result.count(audio.tr("lien à l’écran")), 1)
                for word in (
                    "Alpha",
                    "Beta",
                    "debug",
                    "indigo",
                    "selection",
                    "filter",
                    "line=",
                    "path",
                ):
                    self.assertNotIn(word, result)

    def test_unclosed_code_waits_and_is_replaced_once(self):
        text = "Voici " + chr(96) * 3 + "js\n" + "exemple. " * 21
        with audio.sl.use("ff_siwis"):
            for result in self.variations(text):
                self.assertEqual(result, "Voici Bloc de code à l’écran.")

    def test_prefix_spoken_without_waiting_for_a_long_url(self):
        text = "C’est prêt. https://example.org/article?" + "query=" * 26
        self.assertEqual(list(audio.split(text)), ["C’est prêt."])

    def test_identifiers_and_paths_are_not_read_character_by_character(self):
        # 31/12/2026: a 40-character commit hash and whole paths reached the voice as they came
        cases = {
            "Le commit 5b7262f1489bd064f2db05981f0e9e1f9be9869d est actif.": "Le commit un identifiant à l’écran est actif.",
            "Session 01a2b49d-64f5-79e1-908c-093620bf952c ouverte.": "Session un identifiant à l’écran ouverte.",
            "J'ai trouvé /home/alex/alzeo-speech-french-g2p ici.": "J'ai trouvé alzeo-speech-french-g2p ici.",
            "Le fichier ~/notes/colour.txt est prêt.": "Le fichier colour.txt est prêt.",
            "Regarde ./servers/live/conduct.py, puis la suite.": "Regarde conduct.py, puis la suite.",
        }
        for text, want in cases.items():
            self.assertEqual(audio.clean(text), want, text)

    def test_numbers_words_and_fractions_stay_what_they_are(self):
        for text in ("Il reste 30090 octets.", "Une façade, un café, une décennie.", "La moitié, soit 1/2.",
                     "Le modèle fp8 et la version 1.78.", "Choisis et/ou garde."):
            out = audio.clean(text)
            self.assertNotIn("identifiant", out, text)
        self.assertNotIn("identifiant", audio.clean("Le mot deadbeef seul."))

    def test_plain_sentences_keep_their_order(self):
        with audio.sl.use("ff_siwis"):
            self.assertEqual(
                render(["C’est", " bon. Je ", "continue !"]), "C’est bon. Je continue !"
            )


if __name__ == "__main__":
    unittest.main()

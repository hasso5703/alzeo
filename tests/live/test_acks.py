"""The reflex acknowledgement: an echo of how the person ended, then what is really happening, varied, in every language."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "servers/live"))
import acks  # noqa: E402


class Echo(unittest.TestCase):
    def test_the_sentences_of_the_reference_call(self):
        a = acks.Acks(seed=1)
        self.assertTrue(a.phrase("…il faut penser à tout ça aussi. Tu vois ?", "ajout", "fr").startswith(("Oui, je vois, ", "Je vois, ")))
        self.assertTrue(a.phrase("…parfait et intelligent, tu comprends ?", "ajout", "fr").startswith("Oui, je comprends, "))
        self.assertTrue(a.phrase("Lance une recherche sur les girafes. Vas-y.", "nouvelle", "fr").startswith(("C’est parti, ", "Allez, ")))
        # "vas-y" on an addition is no "c'est parti": a neutral start
        self.assertFalse(a.phrase("Ajoute le bleu, vas-y.", "ajout", "fr").startswith(("C’est parti", "Allez")))
        self.assertTrue(a.phrase("You see what I mean?", "ajout", "en").startswith(("Yes, I see, ", "I see, ")))

    def test_an_ending_it_does_not_know_gets_a_neutral_start(self):
        a = acks.Acks(seed=4)
        for lang in acks.ACTIONS:
            with self.subTest(lang=lang):
                said = a.phrase("Une phrase dite autrement, sans formule connue.", "ajout", lang)
                self.assertIn(said.rstrip(".").rsplit(", ", 1)[0], acks.NEUTRAL[lang])
                self.assertIn(said.rstrip(".").rsplit(", ", 1)[1], acks.ACTIONS[lang]["ajout"])

    def test_every_language_has_its_echoes_and_actions(self):
        a = acks.Acks(seed=5)
        for lang, text, start in [("es", "Añade también el azul, ¿ves?", ("Sí, lo veo", "Ya veo")),
                                  ("it", "Aggiungi anche il blu, capisci?", ("Sì, capisco", "Capito")),
                                  ("pt", "Adiciona o azul também, entende?", ("Sim, entendo", "Entendi")),
                                  ("hi", "नीला भी जोड़ दो, समझे?", ("हाँ, समझ गया",))]:
            with self.subTest(lang=lang):
                said = a.phrase(text, "ajout", lang)
                self.assertTrue(said.startswith(tuple(s + ", " for s in start)), said)
        self.assertIsNone(a.phrase("Crea un archivo.", "nouvelle", "xx"))

    def test_five_additions_in_a_row_never_repeat_the_last_one(self):
        a = acks.Acks(seed=3)
        said = [a.phrase("Et aussi ça, tu vois ?", "ajout", "fr") for _ in range(5)]
        self.assertTrue(all(x != y for x, y in zip(said, said[1:])), said)


if __name__ == "__main__":
    unittest.main()

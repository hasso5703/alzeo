"""How the voice speaks numbers, using each language's actual profile."""

import unittest
from pathlib import Path
import sys
from unittest.mock import patch

SRC = Path(__file__).resolve().parents[2] / "servers/live"
with patch.object(sys, "path", [str(SRC), *sys.path]), patch.dict(sys.modules):
    from spoken_numbers import speak_numbers
    from speechlang import PROFILES


def say(lang, text):
    return speak_numbers(text, lang, PROFILES[lang])


class French(unittest.TestCase):
    def test_amount_with_narrow_space(self):
        self.assertEqual(say("fr", "1\u202f234,56 €"), "1234 virgule 56 €")

    def test_regular_space_before_unit_or_decimal(self):
        self.assertEqual(say("fr", "16 384 Mo"), "16384 Mo")
        self.assertEqual(say("fr", "2 500,75"), "2500 virgule 75")

    def test_regular_space_alone_is_kept(self):
        self.assertEqual(say("fr", "80 443"), "80 443")

    def test_single_separator_stays_decimal(self):
        self.assertEqual(say("fr", "12.5 ms"), "12 virgule cinq ms")
        self.assertEqual(say("fr", "1,234"), "un virgule deux trois quatre")

    def test_repeated_separator_is_integer(self):
        self.assertEqual(say("fr", "1,234,567 octets"), "1234567 octets")

    def test_fraction_reading_is_unchanged(self):
        self.assertEqual(say("fr", "3,14"), "trois virgule 14")
        self.assertEqual(say("fr", "0,05"), "zéro virgule zéro cinq")

    def test_sign_and_attached_unit(self):
        self.assertEqual(say("fr", "\u22121,5 Go"), "moins un virgule cinq Go")
        self.assertEqual(say("fr", "12,5ms"), "12 virgule cinq ms")


class English(unittest.TestCase):
    def test_comma_groups_thousands(self):
        self.assertEqual(say("en", "1,234 ms"), "1,234 ms")
        self.assertEqual(say("en", "$1,234.56"), "$1,234 point 56")

    def test_decimals(self):
        self.assertEqual(say("en", "0.25 ms"), "zero point 25 ms")
        self.assertEqual(say("en", "-2.5"), "minus two point five")
        self.assertEqual(say("en", "1,5"), "one point five")

    def test_spaced_and_idempotent(self):
        self.assertEqual(say("en", "16\u202f384 MiB"), "16,384 MiB")
        once = say("en", "$1,234.56")
        self.assertEqual(say("en", once), once)


class Spanish(unittest.TestCase):
    def test_amount(self):
        self.assertEqual(say("es", "1.234,56 €"), "1234 coma 56 €")
        self.assertEqual(say("es", "1.234.567"), "1234567")

    def test_memory_uses_thousands(self):
        self.assertEqual(say("es", "16.384 MB"), "16384 MB")

    def test_latency_keeps_technical_decimal(self):
        self.assertEqual(say("es", "1.234 ms"), "uno coma dos tres cuatro ms")
        self.assertEqual(say("es", "0.153 s"), "cero coma uno cinco tres s")

    def test_table_row(self):
        self.assertEqual(say("es", "| 1.234,56 | 12,5 % |"), "| 1234 coma 56 | 12 coma cinco % |")


class Portuguese(unittest.TestCase):
    def test_values(self):
        self.assertEqual(say("pt", "R$ 1.234,56"), "R$ 1234 vírgula 56")
        self.assertEqual(say("pt", "2.048 MB"), "2048 MB")
        self.assertEqual(say("pt", "0,8 ms"), "zero vírgula oito ms")


class Italian(unittest.TestCase):
    def test_values(self):
        self.assertEqual(say("it", "1.500 €"), "1500 €")
        self.assertEqual(say("it", "+0,25"), "più zero virgola 25")
        self.assertEqual(say("it", "2,5 GB"), "due virgola cinque GB")


class Hindi(unittest.TestCase):
    def test_values(self):
        self.assertEqual(say("hi", "₹12,34,567.50"), "₹1234567 दशमलव 50")
        self.assertEqual(say("hi", "1,250 ms"), "1250 ms")
        self.assertEqual(say("hi", "0.5 GB"), "शून्य दशमलव पाँच GB")


class Untouched(unittest.TestCase):
    CASES = (
        "version 3.12",
        "3.12.1",
        "192.168.1.20",
        "192.168.100.200",
        "10.0.0.1:8080",
        "31.12.2026",
        "2026-12-31",
        "8 Go",
    )

    def test_versions_addresses_dates(self):
        for lang in PROFILES:
            for text in self.CASES:
                with self.subTest(lang=lang, text=text):
                    self.assertEqual(say(lang, text), text)


if __name__ == "__main__":
    unittest.main()

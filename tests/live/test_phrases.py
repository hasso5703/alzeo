"""Every phrase Live says through tr() has its translation in every voice language: a missing one raises a KeyError
in the middle of an English or Spanish conversation (the other tests replace tr() by the French key)."""

import json
import re
import unittest
from pathlib import Path

LIVE = Path(__file__).resolve().parents[2] / "servers" / "live"
LANGS = {"en", "es", "hi", "it", "pt"}
CALL = re.compile(r"\btr\(\s*((?:\"[^\"\n]*\"\s*)+)\)")


class PhraseCatalog(unittest.TestCase):
    def test_every_static_phrase_is_translated(self):
        catalog = json.loads((LIVE / "phrases.json").read_text(encoding="utf-8"))
        seen, missing = 0, []
        for source in sorted(LIVE.glob("*.py")):
            for m in CALL.finditer(source.read_text(encoding="utf-8")):
                key = "".join(re.findall(r"\"([^\"\n]*)\"", m.group(1)))
                seen += 1
                langs = set(catalog.get(key, {}))
                if not LANGS <= langs:
                    missing.append(f"{source.name}: {key!r} lacks {sorted(LANGS - langs)}")
        self.assertGreater(seen, 100, "the scan found the tr() calls")
        self.assertEqual(missing, [])

    def test_translations_are_not_empty(self):
        catalog = json.loads((LIVE / "phrases.json").read_text(encoding="utf-8"))
        empty = [k for k, v in catalog.items() for lang in LANGS if not str(v.get(lang, "")).strip()]
        self.assertEqual(empty, [])


if __name__ == "__main__":
    unittest.main()

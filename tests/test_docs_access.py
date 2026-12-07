#!/usr/bin/env python3
"""The README and the pages of docs/ stay readable with a screen reader (v1.64.0, docs/accessibility.md).

A user of the project reads it with a screen reader. The audit of the pages found what such a reader trips on, and
v1.64.0 fixed it: about 35 tables whose first header cell was empty (a screen reader says nothing for the column that
names each row), an emoji in a heading (said aloud, and part of the anchor), links named by a number alone ("#55",
"sglang#37068"), and a drawing of the stack with no text before it. Each is held here, for the README and every page
under docs/: a page that brings one back fails, with the file and the line.

Run: python3 tests/test_docs_access.py
"""
import pathlib
import re
import unicodedata
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.*)$")
MD_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]*)\)")
HTML_IMG = re.compile(r"<img\b[^>]*>", re.I)
NUMBER_LINK = re.compile(r"\[\s*[\w.-]*#\d+\s*\]\(")
DRAWING = re.compile(r"^\s*\+-{5,}|[┌┐└┘│─]")


def pages():
    return [REPO / "README.md", *sorted((REPO / "docs").rglob("*.md"))]


def blocks(text):
    """(number, line, in_fence) of every line of a page."""
    out, fence = [], None
    for n, line in enumerate(text.splitlines(), 1):
        m = FENCE.match(line)
        if m:
            if fence is None:
                fence = m.group(1)[0]
                out.append((n, line, True))
                continue
            if m.group(1)[0] == fence:
                fence = None
                out.append((n, line, True))
                continue
        out.append((n, line, fence is not None))
    return out


def empty_header_cells(text):
    """The header rows (number, row) of the tables with a header cell that says nothing."""
    found, lines = [], blocks(text)
    for i in range(1, len(lines)):
        n, line, code = lines[i]
        if code or not SEPARATOR.match(line):
            continue
        hn, head, hcode = lines[i - 1]
        if hcode or "|" not in head:
            continue
        cells = [c.strip() for c in head.strip().strip("|").split("|")]
        if any(not c for c in cells):
            found.append((hn, head))
    return found


def is_emoji(ch):
    return unicodedata.category(ch) == "So" or ch == "️" or 0x1F000 <= ord(ch) <= 0x1FAFF


class ThePagesReadAloud(unittest.TestCase):
    def test_every_table_names_its_header_cells(self):
        bad = [f"{p.relative_to(REPO)}:{n}: {row.strip()[:80]}" for p in pages()
               for n, row in empty_header_cells(p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])

    def test_every_image_says_what_it_shows(self):
        bad, seen = [], 0
        for p in pages():
            for n, line, code in blocks(p.read_text(encoding="utf-8")):
                if code:
                    continue
                for alt, src in MD_IMAGE.findall(line):
                    seen += 1
                    if not alt.strip():
                        bad.append(f"{p.relative_to(REPO)}:{n}: {src}")
                for tag in HTML_IMG.findall(line):
                    seen += 1
                    m = re.search(r'\balt\s*=\s*"([^"]*)"', tag)
                    if not m or not m.group(1).strip():
                        bad.append(f"{p.relative_to(REPO)}:{n}: {tag[:80]}")
        self.assertGreater(seen, 5, "the images came back nearly empty: fix the patterns")
        self.assertEqual(bad, [])

    def test_no_heading_carries_an_emoji(self):
        bad = [f"{p.relative_to(REPO)}:{n}: {line.strip()}" for p in pages()
               for n, line, code in blocks(p.read_text(encoding="utf-8"))
               if not code and HEADING.match(line) and any(is_emoji(ch) for ch in line)]
        self.assertEqual(bad, [])

    def test_no_link_is_named_by_a_number_alone(self):
        bad = [f"{p.relative_to(REPO)}:{n}: {m.group(0)}" for p in pages()
               for n, line, code in blocks(p.read_text(encoding="utf-8")) if not code
               for m in NUMBER_LINK.finditer(re.sub(r"`[^`]*`", "", line))]
        self.assertEqual(bad, [])

    def test_a_drawing_comes_after_its_text(self):
        """A drawing in a code block (the stack's boxes and arrows) is read character by character: its section says
        what it draws first, in a passage that opens with "In words"."""
        drawings = 0
        for p in pages():
            lines = blocks(p.read_text(encoding="utf-8"))
            counted = set()
            for i, (n, line, code) in enumerate(lines):
                if not code or FENCE.match(line) or not DRAWING.search(line):
                    continue
                start = i
                while start > 0 and not FENCE.match(lines[start][1]):
                    start -= 1
                if start in counted:
                    continue                                  # the same drawing, already read
                counted.add(start)
                drawings += 1
                before = []
                for _, prev, prev_code in reversed(lines[:start]):
                    if HEADING.match(prev) and not prev_code:
                        break
                    before.append(prev)
                with self.subTest(page=str(p.relative_to(REPO)), line=n):
                    self.assertTrue(any(b.startswith("In words") for b in before),
                                    "a drawing with no text before it in its section")
        self.assertGreaterEqual(drawings, 1, "no drawing found: this check reads nothing")

    def test_the_readmes_tour_has_a_still_and_its_scenes_in_words(self):
        text = (REPO / "README.md").read_text(encoding="utf-8")
        pic = re.search(r"<picture>(.*?)</picture>", text, re.S)
        self.assertIsNotNone(pic, "the animated tour is no longer in a <picture>")
        still = re.search(r'<source media="\(prefers-reduced-motion: reduce\)" srcset="([^"]+)">', pic.group(1))
        self.assertIsNotNone(still, "no still for a reader who asks for reduced motion")
        self.assertTrue((REPO / still.group(1)).is_file(), still.group(1))
        self.assertRegex(text, r"<summary>What the tour shows, scene by scene</summary>")

    def test_the_check_sees_each_barrier(self):
        self.assertEqual(len(empty_header_cells("| | a |\n|---|---|\n| x | y |\n")), 1)
        self.assertEqual(empty_header_cells("```\n| | a |\n|---|---|\n```\n"), [])
        self.assertTrue(NUMBER_LINK.search("see [#55](https://x/pull/55)"))
        self.assertTrue(NUMBER_LINK.search("see [sglang#37068](https://x/pull/37068)"))
        self.assertFalse(NUMBER_LINK.search("see [pull request #55](https://x/pull/55)"))
        self.assertTrue(any(is_emoji(ch) for ch in "## ⚠️ The trap"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

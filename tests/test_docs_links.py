#!/usr/bin/env python3
"""Every relative link of the README and of docs/ lands, and every anchor the README had still does.

v1.64.0 made the README short and moved its long sections to docs/ (docs/README.md lists them). A link to one of
the README's old headings, from another site, a forum post or a page of this repo, must still land: each of the 32
anchors the README's headings had at v1.63.5 is kept, as a heading or as an invisible `<a id="...">` where its content
is pointed to now. And a relative link of README.md or of a page under docs/ must point to a file that is there and,
when it names one, to an anchor that file has.

The anchors are GitHub's: the heading's text, lower case, every character that is not a letter, a mark, a digit, an
underscore, a space or a hyphen dropped, then each space a hyphen (a second heading of the same text gets -1). The
frozen list below is what GitHub itself gave the README's headings, read in its rendering on 2026-12-07.

Run: python3 tests/test_docs_links.py
"""
import pathlib
import re
import unicodedata
import unittest
import urllib.parse

REPO = pathlib.Path(__file__).resolve().parents[1]

# (heading as the README wrote it at v1.63.5, the anchor GitHub gave it)
OLD_HEADINGS = (
    ("Alzeo: one command turns a DGX Spark into a private AI server", "alzeo-one-command-turns-a-dgx-spark-into-a-private-ai-server"),
    ("See it in 49 seconds", "see-it-in-49-seconds"),
    ("In detail", "in-detail"),
    ("Where everything is", "where-everything-is"),
    ("The whole stack at a glance", "the-whole-stack-at-a-glance"),
    ("Quickstart", "quickstart"),
    ("On a 64 GB DGX Spark", "on-a-64-gb-dgx-spark"),
    ("Your choices, and how they combine", "your-choices-and-how-they-combine"),
    ("What speed and quality to expect", "what-speed-and-quality-to-expect"),
    ("⚠️ The GB10 unified-memory trap (read this before changing anything)",
     "️-the-gb10-unified-memory-trap-read-this-before-changing-anything"),
    ("Typed decisions: a System One endpoint", "typed-decisions-a-system-one-endpoint"),
    ("Images: Qwen-Image 2.1 on the same box", "images-qwen-image-21-on-the-same-box"),
    ("Videos: MiniMax-H3 on the same box", "videos-minimax-h3-on-the-same-box"),
    ("Kolibri-1: Aleph Alpha's German and English model on the same box",
     "kolibri-1-aleph-alphas-german-and-english-model-on-the-same-box"),
    ("Nemotron 3.5 Bolt: NVIDIA's 74B that reads images and video, in 24 GB",
     "nemotron-35-bolt-nvidias-74b-that-reads-images-and-video-in-24-gb"),
    ("Nemotron 3.5 Super VL: NVIDIA's 120B with vision and a 1M-token window",
     "nemotron-35-super-vl-nvidias-120b-with-vision-and-a-1m-token-window"),
    ("Qwen3.8 Flash-Next FP4-Local: NVIDIA's FP4 build of the flash model, on vLLM",
     "qwen38-flash-next-fp4-local-nvidias-fp4-build-of-the-flash-model-on-vllm"),
    ("Ornith 1.5 122B: Ornith AI's 122B with vision and a 1M-token window",
     "ornith-15-122b-ornith-ais-122b-with-vision-and-a-1m-token-window"),
    ("Qwen3.8 Flash-Next Unsloth GGUF: the flash model on llama.cpp", "qwen38-flash-next-unsloth-gguf-the-flash-model-on-llamacpp"),
    ("The Liquid AI lanes: LFM2.5 24B-A2B on SGLang and LFM3 1.7B on vLLM",
     "the-liquid-ai-lanes-lfm25-24b-a2b-on-sglang-and-lfm3-17b-on-vllm"),
    ("Inkling 2 Mini: a looped mixture of experts and its 1M window, on SGLang",
     "inkling-2-mini-a-looped-mixture-of-experts-and-its-1m-window-on-sglang"),
    ("Qwen4 35B-A3B: Qwen's first Qwen4, with a DFlash2 draft, on SGLang",
     "qwen4-35b-a3b-qwens-first-qwen4-with-a-dflash2-draft-on-sglang"),
    ("Speech: Qwen3-ASR and Kokoro, on the CPU, beside any lane", "speech-qwen3-asr-and-kokoro-on-the-cpu-beside-any-lane"),
    ("The 1M context mode", "the-1m-context-mode"),
    ("The flash lane: Qwen3.8 Flash-Next (176B) on one Spark", "the-flash-lane-qwen38-flash-next-176b-on-one-spark"),
    ("opencode integration", "opencode-integration"),
    ("The nine targets of the Qwen lanes, and switching between them",
     "the-nine-targets-of-the-qwen-lanes-and-switching-between-them"),
    ("Four tools worth knowing about", "four-tools-worth-knowing-about"),
    ("Operations", "operations"),
    ("The cockpit (installed by default)", "the-cockpit-installed-by-default"),
    ("Credits", "credits"),
    ("License", "license"),
)
OLD_ANCHORS = tuple(a for _, a in OLD_HEADINGS)

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
HTML_ID = re.compile(r"""<[a-zA-Z][^>]*?\s(?:id|name)\s*=\s*["']([^"']+)["']""")
MD_LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
HTML_LINK = re.compile(r"""<(?:a|img|source)\b[^>]*?\s(?:href|src|srcset)\s*=\s*["']([^"']+)["']""")
CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")


def slug(heading):
    """The anchor GitHub gives a heading: its rendered text in lower case, every character that is not a letter, a
    mark, a digit, an underscore, a space or a hyphen dropped, each space then a hyphen."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)   # a link or an image: its text
    text = re.sub(r"<[^>]+>", "", text)                          # inline HTML
    text = text.replace("`", "").replace("*", "")                 # code spans and emphasis
    kept = []
    for ch in text.lower():
        cat = unicodedata.category(ch)
        if ch in " -" or cat[0] in "LMN" or cat == "Pc":
            kept.append(ch)
    return "".join(kept).replace(" ", "-")


def prose_lines(text):
    """(number, line) of the lines outside fenced code blocks."""
    out, fence = [], None
    for n, line in enumerate(text.splitlines(), 1):
        m = FENCE.match(line)
        if m:
            if fence is None:
                fence = m.group(1)[0]
            elif m.group(1)[0] == fence:
                fence = None
            continue
        if fence is None:
            out.append((n, line))
    return out


def anchors(path):
    """Every anchor a page has: its headings' (GitHub's numbering of a repeated one) and its HTML ids and names."""
    found, seen = set(), {}
    for _, line in prose_lines(path.read_text(encoding="utf-8")):
        m = HEADING.match(line)
        if m:
            base = slug(m.group(2))
            k = seen.get(base, 0)
            seen[base] = k + 1
            found.add(base if k == 0 else f"{base}-{k}")
        found.update(HTML_ID.findall(line))
    return found


def links(path):
    """(line number, target) of every link and image of a page, outside code."""
    out = []
    for n, line in prose_lines(path.read_text(encoding="utf-8")):
        line = CODE_SPAN.sub("", line)
        for target in MD_LINK.findall(line) + HTML_LINK.findall(line):
            out.append((n, target))
    return out


def broken(page):
    """What does not land among a page's relative links: a file that is not there, an anchor its target lacks."""
    problems = []
    for n, target in links(page):
        if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", target) or target.startswith("//"):
            continue                                              # another site, mailto:, the attachments' URLs
        path, _, frag = target.partition("#")
        dest = (page.parent / urllib.parse.unquote(path)).resolve() if path else page
        rel = page.relative_to(REPO)
        if not dest.exists():
            problems.append(f"{rel}:{n}: {target}: no such file")
            continue
        if frag and dest.suffix == ".md":
            if urllib.parse.unquote(frag) not in anchors(dest):
                problems.append(f"{rel}:{n}: {target}: {dest.relative_to(REPO)} has no anchor {urllib.parse.unquote(frag)!r}")
    return problems


def pages():
    return [REPO / "README.md", *sorted((REPO / "docs").rglob("*.md"))]


class TheReadmesOldAnchorsLand(unittest.TestCase):
    def test_the_slug_is_githubs(self):
        # the frozen anchors are GitHub's own; the function that finds them in the pages must give them
        for heading, anchor in OLD_HEADINGS:
            with self.subTest(heading=heading):
                self.assertEqual(slug(heading), anchor)
        self.assertEqual(len(set(OLD_ANCHORS)), 32)

    def test_every_old_anchor_is_in_the_readme(self):
        have = anchors(REPO / "README.md")
        self.assertEqual([a for a in OLD_ANCHORS if a not in have], [])


class EveryRelativeLinkLands(unittest.TestCase):
    def test_the_readme_and_every_page_of_docs(self):
        read = pages()
        self.assertGreater(len(read), 40, "the pages came back nearly empty")
        self.assertGreater(sum(len(links(p)) for p in read), 500, "the links came back nearly empty: fix the patterns")
        self.assertEqual([x for p in read for x in broken(p)], [])

    def test_the_check_sees_a_missing_file_and_a_missing_anchor(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            a, b = pathlib.Path(d, "a.md"), pathlib.Path(d, "b.md")
            b.write_text("# Title\n\n## A part\n\n<a id=\"kept\"></a>\n\n```\n## not a heading\n```\n")
            a.write_text("[ok](b.md#a-part) [kept](b.md#kept) [gone](c.md) [no anchor](b.md#not-a-heading) "
                         "`[in code](d.md)` [web](https://example.com/x)\n")
            global REPO
            saved, REPO = REPO, pathlib.Path(d)
            try:
                found = broken(a)
            finally:
                REPO = saved
        self.assertEqual(len(found), 2, found)
        self.assertIn("c.md: no such file", found[0])
        self.assertIn("no anchor 'not-a-heading'", found[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)

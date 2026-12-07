#!/usr/bin/env python3
"""The cockpit for a blind user who reads it with a screen reader and works it with the keyboard alone (a user of the
project asked for it on its forum, 2026-12-07). Each barrier the accessibility audit found is held here once fixed: the
markup in index.html and the page as it runs in Chrome (same harness as test_page_behaviour.py)."""
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_page_behaviour import run  # noqa: E402

STATIC = pathlib.Path(__file__).resolve().parents[1] / "static"
HTML = (STATIC / "index.html").read_text()
CSS = (STATIC / "css" / "cockpit.css").read_text()


class EveryFileInputCanBeReached(unittest.TestCase):
    """Transcription, OCR and Image's edit mode took their files through inputs marked hidden: the keyboard could not
    reach them, and those tasks could not be done at all without a mouse. Each file input is in the tab order now,
    says what it takes, and its zone or button shows the focus."""

    INPUTS = re.findall(r'<input type="file"[^>]*>', HTML)

    def test_none_is_hidden_and_each_says_what_it_takes(self):
        self.assertGreaterEqual(len(self.INPUTS), 6)
        for tag in self.INPUTS:
            name = re.search(r'id="([^"]+)"', tag).group(1)
            with self.subTest(input=name):
                self.assertNotRegex(tag, r"\shidden(\s|>|=)", "out of the tab order")
                labelled = ("aria-label=" in tag
                            or re.search(r'<label[^>]*\bfor="%s"' % re.escape(name), HTML)
                            or re.search(r"<label[^>]*>(?:(?!</label>).)*%s" % re.escape(tag), HTML, re.S))
                self.assertTrue(labelled, "no label says what it takes")

    def test_the_video_keyframes_say_which_frame(self):
        for frame, word in (("vid-first", "First frame"), ("vid-last", "Last frame")):
            with self.subTest(frame=frame):
                self.assertRegex(HTML, r'<input type="file" id="%s"[^>]*aria-label="%s: pick an image"' % (frame, word))

    def test_its_zone_or_button_shows_the_focus(self):
        rule = re.search(r"([^{}]*:has\(input:focus-visible\)[^{}]*)\{([^}]*)\}", CSS)
        self.assertTrue(rule, "no rule shows the focus of a file input on its zone")
        self.assertIn(".dropzone:has(input:focus-visible)", rule.group(1))
        self.assertIn("label.btn:has(input:focus-visible)", rule.group(1))
        self.assertIn("outline:2px solid var(--brand-hi)", rule.group(2))
        # on a desk the camera's button is not shown, nor its input: no tab stop that opens nothing anyone sees
        self.assertRegex(CSS, r"@media \(hover: hover\) and \(pointer: fine\)\{ \.ocr-camera-btn, \.ocr-camera-btn \+ input\{display:none\} \}")

    def test_transcriptions_and_ocrs_take_the_focus_in_the_page(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const got = {};
        for (const [view, id] of [['transcribe', 'tcr-file'], ['ocr', 'ocr-file']]){
          showView(view); await __settle();
          const el = $(id); el.focus();
          got[id] = {focused: document.activeElement === el, hidden: !!el.hidden};
        }
        report(got);
        """)
        # the page's harness is a DOM of its own (no computed style there): the focus, here; the rest is the markup's
        for id_, got in r.items():
            with self.subTest(input=id_):
                self.assertEqual(got, {"focused": True, "hidden": False})



class ASwitchOfViewIsSaid(unittest.TestCase):
    """A switch of view left the focus on the rail and said nothing, and the page's title named the serving lane on every
    view (accessibility audit, 2026-12-07): the focus goes to the view's heading, and the title names the view first."""

    def test_the_focus_goes_to_the_views_heading_and_the_title_names_it(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('now'); await __settle();
        const out = {};
        for (const v of ['library', 'transcribe', 'logs']){
          showView(v); await __settle();
          out[v] = {focused: document.activeElement === $('h-' + v), title: document.title};
        }
        report(out);
        """)
        for view, got in r.items():
            with self.subTest(view=view):
                self.assertTrue(got["focused"], got)
                heading = {"library": "Library", "transcribe": "Transcription", "logs": "Logs"}[view]
                self.assertTrue(got["title"].startswith(heading + " · "), got)

    def test_each_rail_button_reads_its_badge(self):
        """Its aria-label covered the badge: "Lanes" where the page showed "Lanes, failed"."""
        buttons = re.findall(r'<button class="nav" data-view="([a-z]+)"[^>]*>', HTML)
        self.assertEqual(len(buttons), 13)
        for view in buttons:
            with self.subTest(view=view):
                self.assertRegex(HTML, r'<button class="nav" data-view="%s"[^>]*aria-describedby="bdg-%s"' % (view, view))
                self.assertIn('id="bdg-%s"' % view, HTML)


if __name__ == "__main__":
    unittest.main()

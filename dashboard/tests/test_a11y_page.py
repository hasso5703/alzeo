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



class TheSheetIsReadAndSafe(unittest.TestCase):
    """The confirmation sheet read its title alone, opened on its confirming button even for a Delete or a Stop (one
    Enter confirmed what nobody heard), and left the page behind it readable (accessibility audit, 2026-12-07)."""

    def test_it_is_described_by_what_it_explains_warns_and_runs(self):
        self.assertIn('<div class="sheet" id="sheet" role="dialog" aria-modal="true" aria-labelledby="sh-title" '
                      'aria-describedby="sh-lede sh-warns sh-cmd-lbl sh-cmd">', HTML)

    def test_what_cannot_be_undone_opens_on_cancel_and_the_page_behind_is_inert(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('library'); await __settle();
        const shell = document.querySelector('.shell'), focus = () => document.activeElement && document.activeElement.id;
        askAction('delete_repo', {repo: 'a/b', cache: '/c', lose: 'no'}, [], {danger: true}); await __settle(); await __advance(10);
        const danger = {focus: focus(), inert: shell.inert, open: !$('scrim').hidden};
        closeSheet(); await __settle();
        const after = {inert: shell.inert, open: !$('scrim').hidden};
        askAction('fetch', {target: 'stock'}); await __settle(); await __advance(10);
        const safe = {focus: focus(), danger: $('sh-go').classList.contains('danger')};
        closeSheet(); await __settle();
        report({danger, after, safe});
        """)
        self.assertEqual(r["danger"], {"focus": "sh-cancel", "inert": True, "open": True})
        self.assertEqual(r["after"], {"inert": False, "open": False})
        self.assertEqual(r["safe"], {"focus": "sh-go", "danger": False})

    def test_each_dialog_makes_the_page_behind_inert_and_the_announcer_speaks_over_it(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('now'); await __settle();
        // an element is inert under an inert ancestor (the page's harness reflects no inert attribute: its ancestors' own)
        const inertUp = n => { for (; n; n = n.parentElement) if (n.inert) return true; return false; };
        const behind = () => ['spine', 'rail', 'stage'].map(id => inertUp(document.getElementById(id)));
        const speaks = () => !inertUp($('sayer')) && !inertUp($('toasts'));
        const out = {};
        askAction('fetch', {target: 'stock'}); await __settle(); await __advance(10);
        out.sheet = {behind: behind(), speaks: speaks()}; closeSheet(); await __settle();
        openMenu(); await __settle(); await __advance(10);
        out.menu = {behind: behind(), speaks: speaks()}; closeMenu(); await __settle();
        openViewer('data:,', 8, 8, 'x.png'); await __settle(); await __advance(10);
        out.viewer = {behind: behind(), speaks: speaks()}; closeViewer(); await __settle();
        out.none = {behind: behind(), speaks: speaks()};
        report(out);
        """)
        for dialog in ("sheet", "menu", "viewer"):
            with self.subTest(dialog=dialog):
                self.assertEqual(r[dialog], {"behind": [True, True, True], "speaks": True})
        self.assertEqual(r["none"], {"behind": [False, False, False], "speaks": True})


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The cockpit for a blind user who reads it with a screen reader and works it with the keyboard alone (a user of the
project asked for it on its forum, 2026-12-07). Each barrier the accessibility audit found is held here once fixed: the
markup in index.html and the page as it runs in Chrome (same harness as test_page_behaviour.py)."""
import json
import pathlib
import re
import subprocess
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
        self.assertEqual(len(buttons), 14)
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

    def test_a_loads_sheet_is_not_described_by_the_command_of_the_sheet_before(self):
        """A Load's sheet hid the command fields of the sheet before it, but they stayed in its description, which a
        screen reader reads hidden or not: "The exact command" and another command than the Load's (review of v1.64.0)."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('lanes'); await __settle();
        const said = () => ($('sheet').getAttribute('aria-describedby') || '').split(' ').filter(Boolean)
          .map(id => document.getElementById(id)).filter(e => e).map(e => e.textContent).join(' | ');
        askAction('fetch', {target: 'stock'}); await __settle(); await __advance(10);
        const cmd = $('sh-cmd').textContent, before = said(); closeSheet(); await __settle();
        askJourney('flash'); await __settle(); await __advance(10);   // a lane installed and not serving
        report({cmd, before, load: said(), open: !$('scrim').hidden});
        """)
        self.assertTrue(r["open"])
        self.assertTrue(r["cmd"])
        self.assertIn(r["cmd"], r["before"])
        self.assertNotIn(r["cmd"], r["load"])
        self.assertNotIn("The exact command", r["load"])
        self.assertIn("The page runs these steps", r["load"])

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



class EveryControlSaysWhatItIsAndWhatItActsOn(unittest.TestCase):
    """Now's lane cards read as list items, not buttons; a job's state was its lamp's colour alone; and twenty Journal, a
    Log per job, a Remove per question and a Download .csv per table read the same (accessibility audit, 2026-12-07)."""

    def test_the_lane_cards_are_buttons(self):
        self.assertIn('<div class="rack" id="rack" role="group" aria-label="The lanes"></div>', HTML)
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('now'); await __settle();
        const bays = [...$('rack').children];
        report({n: bays.length, roles: [...new Set(bays.map(b => b.tagName + ':' + (b.getAttribute('role') || '')))]});
        """)
        self.assertGreater(r["n"], 10)
        self.assertEqual(r["roles"], ["BUTTON:"])

    def test_a_jobs_state_is_in_words_and_its_log_says_whose(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const job = (id, status, rc) => ({id, action: 'smoke', params: {}, status, rc, started: Date.now() / 1000 - 60, elapsed: 30, lines: []});
        feed({job: {current: job('j3', 'running', null), recent: [job('j2', 'failed', 1), job('j1', 'done', 0)]}});
        showView('logs'); await __settle();
        const rows = [...$('job-hist').children].filter(x => x.children.length === 4);
        report(rows.map(x => ({what: x.children[1].textContent, when: x.children[2].textContent, log: x.children[3].getAttribute('aria-label')})));
        """)
        self.assertEqual([x["when"].split(",")[0] for x in r], ["running", "failed", "done"])
        for x in r:
            with self.subTest(job=x["when"]):
                self.assertTrue(x["log"].startswith("Log of %s, %s, started " % (x["what"], x["when"].split(",")[0])), x)

    def test_each_lanes_journal_and_boot_button_say_which_lane(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('lanes'); await __settle();
        const list = $('lanes-list');
        report({logs: [...list.querySelectorAll('.l-logs')].map(b => b.getAttribute('aria-label')),
                boot: [...list.querySelectorAll('.l-boot')].filter(b => !b.hidden).map(b => [b.textContent, b.getAttribute('aria-label')])});
        """)
        self.assertGreater(len(r["logs"]), 10)
        self.assertTrue(all(n and n.startswith("Journal of ") for n in r["logs"]), r["logs"])
        self.assertEqual(len(set(r["logs"])), len(r["logs"]), "one name per lane")
        self.assertTrue(r["boot"])
        for text, name in r["boot"]:
            self.assertTrue(name.startswith(text + ": "), (text, name))

    def test_decides_questions_are_groups_and_their_controls_say_which(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('decide'); await __settle();
        s1Questions = [{id: 'a', type: 'noul', instructions: 'x'}, {id: 'b', type: 'choice', instructions: 'y', criteria: [['red', ''], ['blue', '']]}];
        s1Render(); await __settle();
        const cards = [...$('s1-questions').children].filter(c => c.getAttribute('role') === 'group');
        const names = (c, s) => [...c.querySelectorAll(s)].map(x => x.getAttribute('aria-label'));
        report(cards.map(c => ({name: c.getAttribute('aria-label'), buttons: names(c, 'button'), inputs: names(c, 'input')})));
        """)
        self.assertEqual([c["name"] for c in r], ["Question 1, Yes or no", "Question 2, Choice"])
        self.assertEqual(r[0]["buttons"], ["Remove question 1"])
        self.assertEqual(r[1]["buttons"][0], "Remove question 2")
        self.assertEqual([x for x in r[1]["buttons"] if x and x.startswith("Remove option")],
                         ["Remove option 1 of question 2", "Remove option 2 of question 2"])
        self.assertEqual([x for x in r[1]["inputs"] if x and x.startswith("Option")],
                         ["Option 1 name, question 2", "Option 1 description, question 2", "Option 2 name, question 2",
                          "Option 2 description, question 2"])

    def test_each_ocr_tables_csv_says_which_table(self):
        r = run(self, r"""
        OCR.page = 1;
        const f = ocrMarkdown('| a | b |\n|---|---|\n| 1 | 2 |\n\ntext\n\n<table><tr><td>3</td></tr></table>');
        report(f.filter(x => x.className === 'ocr-tablebox').map(x => x.querySelector('button').getAttribute('aria-label')));
        """)
        self.assertEqual(r, ["Download .csv of table 1, page 2", "Download .csv of table 2, page 2"])

    def test_each_table_of_a_page_drawn_in_blocks_has_its_own_number(self):
        """Blocks are drawn one by one, each by its own markdown, so each counted its tables from one: a page of three
        tables in its blocks said "table 1" three times, with the same focus key (review of v1.64.0)."""
        r = run(self, r"""
        const t = k => ({type: 'table', category: 'table', content: `<table><tr><td>${k}</td></tr></table>`, bbox: [0, 0, 1, 1]});
        const d = {id: 9, name: 'd.pdf', size: 1, mime: 'application/pdf', state: 'done', pages: {}, order: [0], of: 1, errors: [], took: 1};
        d.pages[0] = {page: {index: 0, markdown: '', blocks: [t(1), t(2), t(3)]}};
        OCR.docs = [d]; OCR.current = 9; OCR.page = 0; OCR.view = 'text'; ocrList(); ocrStage();
        const bs = [...$('ocr-screen').querySelectorAll('.ocr-tablebox button')];
        report({labels: bs.map(b => b.getAttribute('aria-label')), keys: bs.map(b => b.dataset.fk)});
        """)
        self.assertEqual(r["labels"], ["Download .csv of table 1, page 1", "Download .csv of table 2, page 1",
                                       "Download .csv of table 3, page 1"])
        self.assertEqual(len(set(r["keys"])), 3, r["keys"])

    def test_a_page_shows_one_of_its_views_alone(self):
        """The Markdown view shows the page's source, the JSON view its data, and neither draws the page's blocks under
        them (a chain of views, one at a time: held when the table count moved, review of v1.64.0)."""
        r = run(self, r"""
        const d = {id: 9, name: 'd.pdf', size: 1, mime: 'application/pdf', state: 'done', pages: {}, order: [0], of: 1, errors: [], took: 1};
        d.pages[0] = {page: {index: 0, markdown: '<table><tr><td>1</td></tr></table>',
                             blocks: [{type: 'table', category: 'table', content: '<table><tr><td>1</td></tr></table>', bbox: [0, 0, 1, 1]}]}};
        const out = {};
        for (const v of ['text', 'markdown', 'json']){
          OCR.docs = [d]; OCR.current = 9; OCR.page = 0; OCR.view = v; OCR.drawn = null; ocrList(); ocrStage();
          out[v] = {src: $('ocr-screen').querySelectorAll('.ocr-src').length, boxes: $('ocr-screen').querySelectorAll('.ocr-tablebox').length};
        }
        report(out);
        """)
        self.assertEqual(r, {"text": {"src": 0, "boxes": 1}, "markdown": {"src": 1, "boxes": 0}, "json": {"src": 1, "boxes": 0}})

    def test_a_reading_updates_the_list_of_documents_in_place(self):
        """Every event of a reading drew the list of documents again, and the focus went to the new copy of its button:
        a screen reader said that button again at each page, about forty times for twenty pages (review of v1.64.0).
        The same documents: their words change in place, the focused button stays the one it was."""
        r = run(self, r"""
        const d = {id: 5, name: 'a.pdf', size: 1, mime: 'application/pdf', state: 'reading', pages: {}, order: [], of: 3, errors: [], took: null};
        OCR.docs = [d]; OCR.current = 5; OCR.page = null; OCR.view = 'text'; ocrList();
        const b0 = $('ocr-docs').querySelector('.ocr-doc-open'); b0.focus();
        const words = [];
        for (const i of [0, 1, 2]){ d.pages[i] = {page: {index: i, markdown: 'p', blocks: []}}; d.order.push(i); ocrList(); words.push($('ocr-docs').querySelector('.ocr-doc-open').textContent); }
        const same = document.activeElement === b0 && $('ocr-docs').querySelector('.ocr-doc-open') === b0;
        d.state = 'done'; d.took = 2; ocrList();
        const two = {id: 6, name: 'b.pdf', size: 1, mime: 'application/pdf', state: 'waiting', pages: {}, order: [], of: null, errors: [], took: null};
        OCR.docs.push(two); ocrList();
        report({same, words, after: [...$('ocr-docs').querySelectorAll('.ocr-doc-open')].map(b => b.textContent), focus: document.activeElement && document.activeElement.dataset.fk});
        """)
        self.assertTrue(r["same"], "the focused button was replaced by a copy")
        self.assertEqual([w.split("·")[-1].strip() for w in r["words"]], ["page 1 of 3", "page 2 of 3", "page 3 of 3"])
        self.assertEqual(len(r["after"]), 2, "a new document draws the list again")
        self.assertEqual(r["focus"], "doc-5", "and the focus comes back to the document it was on")

    def test_a_page_drawn_again_gives_the_focus_back_to_its_table_download(self):
        r = run(self, r"""
        const t = k => ({type: 'table', category: 'table', content: `<table><tr><td>${k}</td></tr></table>`, bbox: [0, 0, 1, 1]});
        const d = {id: 9, name: 'd.pdf', size: 1, mime: 'application/pdf', state: 'done', pages: {}, order: [0], of: 1, errors: [], took: 1};
        d.pages[0] = {page: {index: 0, markdown: '', blocks: [t(1), t(2)]}};
        OCR.docs = [d]; OCR.current = 9; OCR.page = 0; OCR.view = 'text'; ocrList(); ocrStage();
        const b = $('ocr-screen').querySelectorAll('.ocr-tablebox button')[1]; b.focus();
        d.pages[0] = {page: {index: 0, markdown: '', blocks: [t(1), t(2)]}}; OCR.drawn = null; ocrStage();
        const a = document.activeElement;
        report({fk: a && a.dataset && a.dataset.fk, fresh: a !== b, label: a && a.getAttribute('aria-label')});
        """)
        self.assertEqual(r, {"fk": "csv-2", "fresh": True, "label": "Download .csv of table 2, page 1"})

    def test_a_button_that_cannot_run_does_not_light_up_or_move(self):
        """Off by aria-disabled since v1.64.0, a button kept the hover colour and the press of one that runs (second
        review of v1.64.0)."""
        for sel in (r"\.btn", r"\.btn\.primary", r"\.btn\.danger", r"\.btn\.ghost"):
            with self.subTest(rule=sel):
                self.assertRegex(CSS, sel + r':hover:not\(:disabled\):not\(\[aria-disabled="true"\]\)\{')
        self.assertRegex(CSS, r'\.btn:active:not\(:disabled\):not\(\[aria-disabled="true"\]\)\{')

    def test_the_seeds_dice_says_what_it_picks(self):
        self.assertIn('<button class="btn" id="vid-dice" type="button" aria-label="Pick one, a random seed">Pick one</button>', HTML)

    def test_a_video_frames_remove_says_which_frame(self):
        """The first frame's Remove and the last frame's read "Remove" alike (found after v1.64.0 was out: the audit read
        the view before a frame was picked). Its name begins with the word it shows."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        VS.frames.first = {name: 'dawn.png', dataUrl: 'data:,', cut: 0};
        VS.frames.last = {name: 'dusk.png', dataUrl: 'data:,', cut: 0};
        vidDrawFrames();
        report(['first', 'last'].map(t => [...$(`vid-${t}-drop`).querySelectorAll('button')].map(b => [b.textContent, b.getAttribute('aria-label')])));
        """)
        self.assertEqual(r, [[["Remove", "Remove the first frame, dawn.png"]], [["Remove", "Remove the last frame, dusk.png"]]])

    def test_an_images_edit_and_download_say_which_image(self):
        """Of several images made, Edit this one takes the first and did not say so, as Enlarge does; one image's Download
        and Enlarge said "Download" and "Enlarge" and not what (found after v1.64.0 was out, the second in its review).
        Each name begins with the words it shows."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const named = () => [...$('img-meta').querySelectorAll('button')].map(b => [b.textContent, b.getAttribute('aria-label')]);
        imgShow({data: [{b64_json: 'AAAA'}, {b64_json: 'AAAA'}], prompt: 'a red fox in the snow'}, 'png');
        const two = named();
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'a red fox in the snow'}, 'png');
        report({two, one: named()});
        """)
        self.assertEqual(r["two"], [["Download 2 images", "Download 2 images"], ["Enlarge", "Enlarge image 1 of 2"],
                                    ["Edit this one", "Edit this one, image 1 of 2"]])
        self.assertEqual(r["one"], [["Download", "Download the image"], ["Enlarge", "Enlarge the image"], ["Edit this one", None]])

    def test_librarys_header_buttons_say_what_they_act_on(self):
        """Library had two buttons read "Scan", the checkpoints' and the inventory's (found after v1.64.0 was out), and its
        Recipes' Load and Pins' Check did not say what they load or check, and read "Retry" both after a failure (review
        of v1.64.1). Each is named by its own words and its table's heading, so "Scanning…" or "Retry" is said too."""
        for btn, head, words, shown in (("reg-btn", "h-reg", "Checkpoints on disk", "Scan"),
                                        ("inv-btn", "h-inv", "What this repo installed", "Scan"),
                                        ("rcp-btn", "h-rcp", "Recipes", "Load"), ("up-btn", "h-up", "Pins against upstream", "Check")):
            with self.subTest(button=btn):
                self.assertIn('<h2 id="%s">%s</h2>' % (head, words), HTML)
                self.assertRegex(HTML, r'<button [^>]*id="%s"[^>]*aria-labelledby="%s %s">%s</button>' % (btn, btn, head, shown))

    def test_decides_add_says_which_question(self):
        """Two choice questions had each an "Add an option", read the same (review of v1.64.1)."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('decide'); await __settle();
        s1Questions = [{id: 'a', type: 'score', instructions: 'x', levels: ['low', 'high']},
                       {id: 'b', type: 'choice', instructions: 'y', criteria: [['red', '']]},
                       {id: 'c', type: 'choice', instructions: 'z', criteria: [['blue', '']]}];
        s1Render(); await __settle();
        report([...$('s1-questions').querySelectorAll('button')].filter(b => b.textContent.startsWith('Add ')).map(b => [b.textContent, b.getAttribute('aria-label')]));
        """)
        self.assertEqual(r, [["Add a level", "Add a level to question 1"], ["Add an option", "Add an option to question 2"],
                             ["Add an option", "Add an option to question 3"]])

    def test_a_video_frames_remove_gives_the_focus_to_its_picker(self):
        """Pressed, a frame's Remove went with its frame and the focus fell to the page's top (review of v1.64.1)."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        VS.frames.first = {name: 'dawn.png', dataUrl: 'data:,', cut: 0}; vidDrawFrames();
        const x = $('vid-first-drop').querySelector('button'); x.focus(); x.click(); await __settle();
        report({frame: VS.frames.first, focus: document.activeElement && document.activeElement.id, left: $('vid-first-drop').querySelectorAll('button').length});
        """)
        self.assertEqual(r, {"frame": None, "focus": "vid-first", "left": 0})

    def test_show_again_moves_the_image_to_the_front_keeps_the_focus_and_each_reads_its_place(self):
        """Show again added the image to the history once more at each press, two images made from one prompt read the
        same, and the history drawn again left the focus nowhere (reviews of v1.64.1). The image shown again moves to the
        front with the focus; each image reads its place in the history."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'a red fox'}, 'png');
        imgShow({data: [{b64_json: 'BBBB'}], prompt: 'a red fox'}, 'png');
        imgShow({data: [{b64_json: 'CCCC'}], prompt: 'a grey wolf'}, 'png');
        const names = () => [...$('img-history').querySelectorAll('button')].map(b => b.getAttribute('aria-label'));
        const three = names();
        const oldest = $('img-history').querySelectorAll('button')[2]; oldest.focus(); oldest.click(); await __settle();
        const f = document.activeElement;
        report({three, again: names(), order: IS.history.map(h => h.b64), focus: f && f.getAttribute('aria-label'),
                inList: f !== oldest && $('img-history').contains(f)});
        """)
        self.assertEqual(r["three"], ["Show again, history 1 of 3: a grey wolf", "Show again, history 2 of 3: a red fox",
                                      "Show again, history 3 of 3: a red fox"])
        self.assertEqual(r["order"], ["AAAA", "CCCC", "BBBB"])
        self.assertEqual(r["again"], ["Show again, history 1 of 3: a red fox", "Show again, history 2 of 3: a grey wolf",
                                      "Show again, history 3 of 3: a red fox"])
        self.assertEqual((r["focus"], r["inList"]), ("Show again, history 1 of 3: a red fox", True))

    def test_videos_history_reads_each_place_and_keeps_the_focus(self):
        """Two videos made from one prompt read "Play <prompt>" both, the words a history button shows were not in its
        name, and the history drawn again (a press, a thumbnail ready) left the focus nowhere (reviews of v1.64.1)."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        VS.history = [{id: 'v2', took: 1, req: {prompt: 'a red fox', seconds: 4}, thumb: null},
                      {id: 'v1', took: 1, req: {prompt: 'a red fox', seconds: 6}, thumb: null}];
        vidHistory();
        const names = [...$('vid-history').querySelectorAll('button')].map(b => [b.textContent, b.getAttribute('aria-label')]);
        const old = $('vid-history').querySelectorAll('button')[1]; old.focus(); vidHistory();
        const f = document.activeElement;
        report({names, focus: f && f.getAttribute('aria-label'), inList: f !== old && $('vid-history').contains(f)});
        """)
        self.assertEqual(r["names"], [["4 s", "Play 4 s, history 1 of 2: a red fox"], ["6 s", "Play 6 s, history 2 of 2: a red fox"]])
        # the page's DOM keeps a removed button as the focus: the new one, in the list, must hold it (third review)
        self.assertEqual((r["focus"], r["inList"]), ("Play 6 s, history 2 of 2: a red fox", True))

    def test_a_references_remove_gives_the_focus_to_the_next(self):
        """Pressed, a reference's Remove went with it and the focus fell to the page's top (review of v1.64.1): the next
        reference's Remove takes it, else the one before, else Add images."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        IS.mode = 'edit'; imgSync();
        IS.refs = [{name: 'a.jpg', dataUrl: 'data:,', w: 1, h: 1}, {name: 'b.jpg', dataUrl: 'data:,', w: 1, h: 1}]; imgDrawRefs();
        const press = () => { document.activeElement.click(); const f = document.activeElement; return f && (f.getAttribute('aria-label') || f.id); };
        $('img-refs').querySelector('button').focus();
        report([press(), press()]);
        """)
        self.assertEqual(r, ["Remove b.jpg, Picture 1", "img-reffile"])

    def test_an_answer_with_no_image_is_said_and_the_image_before_stays(self):
        """The lane answering with no image in it said "Image ready" and drew a Download of nothing (review of v1.64.1)."""
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? __response(200, {image: {data: []}, seconds: 1, seed: 1})
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'a red fox'}, 'png');
        $('img-prompt').value = 'a cat'; imgSync();
        await imgRun(); await __settle();
        report({toast: toastText(), shown: [...$('img-screen').querySelectorAll('img')].map(i => i.getAttribute('aria-label')),
                buttons: [...$('img-meta').querySelectorAll('button')].map(b => b.getAttribute('aria-label') || b.textContent)});
        """)
        self.assertIn("The lane answered with no image in it.", r["toast"])
        self.assertNotIn("ready", r["toast"])
        self.assertEqual(r["shown"], ["The image, made from: a red fox. Open it at full size"])
        self.assertEqual(r["buttons"], ["Download the image", "Enlarge the image", "Edit this one"])

    def test_a_repository_in_two_caches_says_which_cache(self):
        """A repository in two caches had a Delete in each, read the same, and two rows alike (reviews of v1.64.1): each
        says its cache, to the eye and to a screen reader, and one in a single cache reads as before."""
        r = run(self, r"""
        const rev = (rev, status) => ({rev, bytes: 1e9, status, pin: null, delete: null});
        __fetch = url => url.startsWith('/api/registry') ? __response(200, {disks: [], runtimes: [], other_models: [
            {repo_id: 'org/Small', cache: '/c/one', disk_bytes: 1e9}, {repo_id: 'toString', cache: '/c/one', disk_bytes: 1e9}],
          models: [{repo_id: 'org/Big', cache: '/c/one', disk_bytes: 1e9, revisions: [rev('aaaaaaaaaaaa', 'pinned')]},
                   {repo_id: 'org/Big', cache: '/c/two', disk_bytes: 1e9, revisions: [rev('aaaaaaaaaaaa', 'pinned')]}]})
          : url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        await scanRegistry(); await __settle();
        report({names: [...document.querySelectorAll('#reg-models button, #reg-other button')].map(b => b.getAttribute('aria-label')).filter(Boolean),
                rows: [...$('reg-models').tBodies[0].rows, ...$('reg-other').tBodies[0].rows].map(r => r.cells[0].textContent)});
        """)
        self.assertEqual(r["names"], ["Delete org/Big from the cache in /c/one", "Delete org/Big from the cache in /c/two",
                                      "Delete org/Small from the cache", "Delete toString from the cache"])
        self.assertEqual(r["rows"], ["Big in /c/one", "Big in /c/two", "org/Small", "toString"])


def _skip_string(s, i):
    """The index after the string literal that begins at s[i] (a template's ${...} skipped whole)."""
    q, i = s[i], i + 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if q == "`" and s.startswith("${", i):
            depth, i = 1, i + 2
            while i < len(s) and depth:
                j = _skip_comment(s, i)
                if j != i:
                    i = j
                    continue
                if s[i] in "'\"`":
                    i = _skip_string(s, i)
                    continue
                if s[i] == "/" and _regex_starts(s, i):   # a regular expression in ${...}: its quotes are no string
                    i = _skip_regex(s, i)
                    continue
                depth += (s[i] == "{") - (s[i] == "}")
                i += 1
            continue
        if s[i] == q:
            return i + 1
        i += 1
    return i


def _skip_comment(s, i):
    """The index after the comment that begins at s[i], or i when none begins there."""
    if s.startswith("//", i):
        j = s.find("\n", i)
        return len(s) if j < 0 else j
    if s.startswith("/*", i):
        j = s.find("*/", i + 2)
        return len(s) if j < 0 else j + 2
    return i


def _regex_starts(s, i):
    """Whether the "/" at s[i] begins a regular expression: after an operator, an opening bracket, a comma, a semicolon,
    a return or nothing (else it divides)."""
    before = s[:i].rstrip()
    if before.endswith(("++", "--")):
        return False   # i++ / 2 divides (eighth review)
    return (not before or before[-1] in "(,=:[!&|?{};+-*%<>~^"
            or bool(re.search(r"(?<![.\w])(return|typeof|case|in|of)$", before)))


def _skip_regex(s, i):
    """The index after the regular expression literal that begins at s[i] ("/"), its classes and flags with it."""
    j, klass = i + 1, False
    while j < len(s) and s[j] != "\n":
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == "[":
            klass = True
        elif s[j] == "]":
            klass = False
        elif s[j] == "/" and not klass:
            j += 1
            while j < len(s) and s[j].isalpha():
                j += 1
            return j
        j += 1
    return i + 1


def _walk(s, i=0):
    """Each (index, character) of s from i outside strings, regular expressions and comments, with its bracket depth
    before it. A "/" after an operator, an opening bracket, a comma, a semicolon or a return begins a regular expression
    (seventh review of v1.64.1: a quote or a bracket in one threw the count off)."""
    depth = 0
    while i < len(s):
        j = _skip_comment(s, i)
        if j != i:
            i = j
            continue
        c = s[i]
        if c == "/" and _regex_starts(s, i):
            yield i, c, depth
            i = _skip_regex(s, i)
            continue
        if c in "'\"`":
            yield i, c, depth
            i = _skip_string(s, i)
            continue
        yield i, c, depth
        depth += (c in "([{") - (c in ")]}")
        i += 1


def _args(s, i):
    """The top-level arguments of the call whose "(" is at s[i], and the index after its ")"."""
    args, start = [], i + 1
    for j, c, depth in _walk(s, i):
        if depth == 1 and c == ",":
            args.append(s[start:j])
            start = j + 1
        elif depth == 1 and c == ")":
            return [re.sub(r"/\*.*?\*/|//[^\n]*", "", a, flags=re.S).strip() for a in args + [s[start:j]]], j + 1
    return args, len(s)


def _words(expr):
    """The fixed words a button's words can be: a literal, or each branch of a ternary of them, or what follows ??; []
    when they are made at run time (a variable, a call, a template with ${...})."""
    expr = expr.strip()
    while expr.startswith("(") and next((j for j, c, d in _walk(expr) if d == 1 and c == ")"), -1) == len(expr) - 1:
        expr = expr[1:-1].strip()
    ops = []
    for j, c, depth in _walk(expr):
        if depth or c not in "?:":
            continue
        if c == "?" and expr.startswith("?.", j) and not expr[j + 2:j + 3].isdigit():
            continue
        if c == "?" and (expr.startswith("??", j) or expr[j - 1:j] == "?"):
            if expr.startswith("??", j):
                ops.append((j, "??"))
            continue
        ops.append((j, c))
    first = next(((j, op) for j, op in ops if op in ("?", "??")), None)
    if first and first[1] == "??":
        return _words(expr[first[0] + 2:])
    if first:
        nest = 0
        for j, op in ops[ops.index(first) + 1:]:
            if op == "?":
                nest += 1
            elif op == ":":
                if not nest:
                    return _words(expr[first[0] + 1:j]) + _words(expr[j + 1:])
                nest -= 1
        return []
    m = re.fullmatch(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"|`((?:[^`$\\]|\\.)*)`", expr, re.S)
    return [next(g for g in m.groups() if g is not None)] if m else []


def _depth_at(s, end):
    """The bracket depth of s at index end, and the lowest it went before, both counted from 0 at its start."""
    low = 0
    for j, c, depth in _walk(s):
        if j >= end:
            return depth, low
        low = min(low, depth + (c in "([{") - (c in ")]}"))
    return 0, low


def _uncomment(s):
    """s with its comments blanked out, its strings kept."""
    out, i = [], 0
    while i < len(s):
        j = _skip_comment(s, i)
        if j != i:
            out.append(" " * (j - i))
            i = j
            continue
        if s[i] in "'\"`":
            j = _skip_string(s, i)
            out.append(s[i:j])
            i = j
            continue
        if s[i] == "/" and _regex_starts(s, i):   # its quotes open no string (eighth review)
            j = _skip_regex(s, i)
            out.append(s[i:j])
            i = j
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


def _flat(s, end):
    """The code of s before end at the depth it starts at: what is in brackets and in strings left out."""
    return "".join(c if depth == 0 and c not in "'\"`" else " " for j, c, depth in _walk(s) if j < end)


def _function_end(src, at):
    """The index after the body of the top-level function that holds src[at], or None when none holds it."""
    starts = [m for m in re.finditer(r"(?m)^(?:async\s+)?function\s+\w+\s*\(", src) if m.start() < at]
    if not starts:
        return None
    _, params_end = _args(src, src.index("(", starts[-1].start()))
    body = src.index("{", params_end)
    for j, c, depth in _walk(src, body):
        if c == "}" and depth == 1:
            return j + 1 if j + 1 > at else None
    return None


def _named_where_made(after, var, later=None):
    """Whether the code after a button's making names it in every state. Its first naming, <var>.setAttribute of
    aria-label or aria-labelledby (either quote), outside comments, sits at the depth of the making: not in a block, a
    loop, a callback or past the making's own block, with no if, else, return, for, while, do, ?, &&, || or => between
    the making and it. That naming and every later one in `later` (the rest of the making's function; `after` when none
    is given) gives a value with no blank branch, no || '' or ?? '', and no && outside a template; and nothing in it takes
    the name away (removeAttribute, toggleAttribute, ariaLabel =). Its limits: it reads the source, not a run."""
    code, v = _uncomment(after), re.escape(var)
    naming = r"\b%s\.setAttribute\(\s*['\"]aria-label(?:ledby)?['\"]\s*," % v
    assign = r"\b%s\.ariaLabel\s*=(?!=)\s*" % v
    s = re.search(naming, code)
    if not s:
        return False
    depth, low = _depth_at(code, s.start())
    if depth or low or re.search(r"\b(if|else|return|for|while|do)\b|\?|&&|\|\||=>", _flat(code, s.start())):
        return False
    rest = _uncomment(later if later is not None else after)
    values = [(_args(rest, rest.index("(", m.start()))[0] + ["", ""])[1] for m in re.finditer(naming, rest)]
    # an ariaLabel assignment names it too, and is checked as one (eighth review): its value runs to the end of its statement
    values += [_args("(" + rest[m.end():] + ")", 0)[0][0].split(";")[0].split("\n")[0] for m in re.finditer(assign, rest)]
    for value in values:
        if (not value.strip() or any(not w.strip() for w in _words(value)) or re.search(r"(\|\||\?\?)\s*(''|\"\"|``)", value)
                or any(value.startswith("&&", j) for j, c, d in _walk(value)) or re.fullmatch(r"\s*(null|undefined)\s*", value)):
            return False
    return not re.search(r"\b%s\.(?:removeAttribute|toggleAttribute)\(\s*['\"]aria-label" % v, rest)


def _has_literal(expr):
    """Whether expr holds a string written out (not a template with ${...}): words a reading of the source should see."""
    for j, c, _ in _walk(expr):
        if c in "'\"" or (c == "`" and "${" not in expr[j:_skip_string(expr, j)]):
            return True
    return False


def _text_of(html, ident):
    """The words of the element of index.html with this id, its tags taken out."""
    m = re.search(r'<(\w+)\b[^>]*\bid="%s"[^>]*>(.*?)</\1>' % re.escape(ident), html, re.S)
    return " ".join(re.sub(r"<[^>]+>", " ", m.group(2)).split()) if m else ""


class NoTwoControlsOfAViewReadTheSame(unittest.TestCase):
    """Library's two Scan, a Remove per video frame, Edit this one of several images: each read the same words wherever it
    was, and the audit, which read each view as it first shows, did not see the last two (they appear once a frame is
    picked or several images are made; found after v1.64.0 was out); the reviews of v1.64.1 found more pairs in states
    drawn later. Held here: a button the script makes with fixed words is named where it is made, whatever the state, or
    its words say what it acts on and are listed here with why; words the reading cannot read fail, not pass; no two
    buttons of a view (with the header and the rail beside it) or of a dialog of index.html read the same; and none in
    the states the reviews found them in. What a screen reader says of a button is its name and its description."""

    # fixed words that say what they act on, each with why
    SAYS_IT = {
        "All notifications": "leads to the Notifications page, the only one",
        "Load MiniMax-H3": "names its lane",
        "Load MiniMax-H3-Image": "names its lane",
        "Load Qwen-Image": "names its lane",
        "Start Speech": "names its lane",
        "Stop Speech": "names its lane",
        "Play the video that just finished": "says which video",
        "Edit this one": "one image made: the image shown, its only one; of several, it is named by which (image 1 of N)",
        "Log": "made once per job and named by its job at each drawing of its row, past its making's block (ops.js); "
               "held by test_a_jobs_state_is_in_words_and_its_log_says_whose",
    }
    # two buttons that read the same on purpose, and why
    PAIRS = {
        ("view-lanes", "Video"): "the rail's Video and the Lanes view's filter of the video lanes: the filter is a toggle "
                                 "button in the group \"Lanes shown\", which a screen reader says with it",
    }

    def test_a_button_made_with_fixed_words_is_named_where_it_is_made_or_says_what_it_acts_on(self):
        unnamed, unread, seen = [], [], set()
        for f in sorted((STATIC / "js").glob("*.js")):
            src = f.read_text()
            for m in re.finditer(r"\bel\('button',", src):
                args, end = _args(src, m.start() + 2)
                at = f"{f.name}:{src.count(chr(10), 0, m.start()) + 1}"
                words = _words(args[2]) if len(args) > 2 else []
                if not words:
                    if len(args) > 2 and _has_literal(args[2]):
                        unread.append(f"{at} {args[2][:60]}")
                    continue
                before = src[src.rfind("\n", 0, m.start()) + 1:m.start()]
                var = re.search(r"\b(\w+)\s*=\s*$", before)
                nxt = src.find("el('button',", end)
                after = src[end:min(end + 1500, nxt if nxt >= 0 else len(src))]
                # on the very button (its variable), and in every state; later namings and removals looked for in the
                # rest of its function, past the next button's making too (sixth review)
                fe = _function_end(src, m.start())
                later = src[end:fe] if fe else None
                if later is not None and var:   # up to where its name is declared again at its own depth (seventh and
                    plain = _uncomment(later)     # eighth reviews: a nested block's own variable is another element)
                    again = next((a for a in re.finditer(r"\b(?:const|let|var)\s+%s\b" % re.escape(var.group(1)), plain)
                                  if _depth_at(plain, a.start()) == (0, 0)), None)
                    later = later[:again.start()] if again else later
                named = bool(var) and _named_where_made(after, var.group(1), later)
                for w in words:
                    seen.add(w)
                    if not named and w not in self.SAYS_IT:
                        unnamed.append(f"{at} {w}")
        self.assertGreater(len(seen), 20, "the reading still finds the buttons the script makes")
        self.assertEqual(unread, [], "a button's words hold a string the reading cannot read: teach it, or name the button")
        self.assertEqual(unnamed, [], "a button made with fixed words says neither what it acts on nor why its words do")
        self.assertEqual(sorted(set(self.SAYS_IT) - seen), [], "a listed button is no longer made: take it off the list")

    def test_the_reading_of_words_and_names_is_right(self):
        self.assertEqual(_words("'Remove'"), ["Remove"])
        self.assertEqual(_words("n > 1 ? 'Delete all' : 'Delete'"), ["Delete all", "Delete"])
        self.assertEqual(_words("(n > 1 ? 'Delete all' : 'Delete')"), ["Delete all", "Delete"])
        self.assertEqual(_words("q.type === 'choice' ? 'Add an option' : 'Add a level'"), ["Add an option", "Add a level"])
        self.assertEqual(_words("n > 1 ? `Download ${n} images` : 'Download'"), ["Download"])
        self.assertEqual(_words("a ? 'x' : b ? 'y' : 'z'"), ["x", "y", "z"])
        self.assertEqual(_words("x ?? 'Open'"), ["Open"])
        self.assertEqual(_words("a?.b ? 'x' : 'y'"), ["x", "y"])
        self.assertEqual(_words("'it\\'s'"), ["it\\'s"])
        self.assertEqual(_words("words"), [])
        self.assertEqual(_args("el('button', 'btn', f(a, 'b'), [1, 2])", 2)[0], ["'button'", "'btn'", "f(a, 'b')", "[1, 2]"])
        self.assertEqual(_args("el('button', 'btn', /* it's */ 'Go')", 2)[0], ["'button'", "'btn'", "'Go'"])
        self.assertTrue(_has_literal("['a', 'b'][i]"))
        self.assertFalse(_has_literal("cap1(words)"))
        self.assertFalse(_has_literal("`Download ${n} images`"))
        self.assertEqual(_args("el('button', 'btn', s.replace(/[\"']/g, ''))", 2)[0], ["'button'", "'btn'", "s.replace(/[\"']/g, '')"])
        self.assertTrue(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it'); if (x.ariaLabel === 'Remove it') y();", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it'); if (n) x.ariaLabel = '';", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it'); x.ariaLabel = n ? 'Remove it' : '';", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it'); x.ariaLabel = label || '';", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it'); x.ariaLabel = null;", "x"))
        self.assertTrue(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it'); x.ariaLabel = 'Remove the frame';", "x"))
        self.assertTrue("b.setAttribute" not in _uncomment("x = s.replace(/'/g, ''); // b.setAttribute('aria-label', 'Hi')\n"))
        self.assertIn("'http://a'", _uncomment("x = s.replace(/'/g, '');\ny = 'http://a';"))
        self.assertEqual([c for j, c, d in _walk("x = i++ / 2; y = a / 3;") if c == "/"], ["/", "/"])
        self.assertTrue(_named_where_made("; x.type = 'button';\n  x.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertFalse(_named_where_made(";\n  if (n > 1) x.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertFalse(_named_where_made(";\n  if (n > 64){\n    x.setAttribute('aria-label', 'Remove it');\n  }", "x"))
        self.assertFalse(_named_where_made(";\n  x.addEventListener('click', () => { x.setAttribute('aria-label', 'y'); });", "x"))
        self.assertFalse(_named_where_made(";\n}\nx.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', n > 1 ? 'Remove all' : '');", "x"))
        self.assertFalse(_named_where_made(";\n  if (n > 1)\n    x.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertFalse(_named_where_made(";\n  if (n) y();\n  else x.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertFalse(_named_where_made(";\n  if (!n) return x;\n  x.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', name || '');", "x"))
        self.assertFalse(_named_where_made(";\n  // x.setAttribute('aria-label', 'Remove it');", "x"))
        self.assertTrue(_named_where_made("; x.dataset.fk = `q${i}`; x.setAttribute('aria-label', `Remove ${a ? 'b' : 'c'} ${i}`);", "x"))
        self.assertFalse(_named_where_made(";\n  x.setAttribute('aria-label', 'Remove it');", "x",
                                           ";\n  x.setAttribute('aria-label', 'Remove it');\n  const y = el('button', 'b', 'Y');\n"
                                           "  if (n) x.removeAttribute('aria-label');"))
        for form in (";\n  x.setAttribute('aria-label', (n && 'Remove it'));",
                     ";\n  x.setAttribute('aria-label', n ? 'Remove it' : (m && 'b'));",
                     ";\n  x.setAttribute('aria-label', n ? 'Remove it' : ' ');",
                     ";\n  x.setAttribute('aria-label', 'Remove it'); if (n) x.removeAttribute(\"aria-label\");",
                     ";\n  x.setAttribute('aria-label', 'Remove it'); if (n) x.setAttribute(\"aria-label\", '');",
                     ";\n  x.setAttribute('aria-label', 'Remove it'); if (n) x.ariaLabel = '';",
                     ";\n  x.setAttribute('aria-label', 'Remove it'); x.toggleAttribute('aria-label', n);",
                     ";\n  for (const k of ks) x.setAttribute('aria-label', 'Remove it');",
                     ";\n  while (n--) x.setAttribute('aria-label', 'Remove it');",
                     ";\n  const later = () => x.setAttribute('aria-label', 'Remove it');",
                     ";\n  x.setAttribute('aria-label', n && 'Remove it');",
                     ";\n  x.setAttribute('aria-label', 'Remove it');\n  if (n) x.setAttribute('aria-label', '');",
                     ";\n  x.setAttribute('aria-label', 'Remove it');\n  if (n) x.removeAttribute('aria-label');"):
            with self.subTest(form=form):
                self.assertFalse(_named_where_made(form, "x"))

    def test_the_reading_finds_where_each_function_of_the_cockpit_ends(self):
        """The guard reads later namings in the rest of a button's function: a quote or a bracket in a regular expression,
        in a template's ${...} too, threw the count off, and five functions ended elsewhere (seventh review of v1.64.1).
        Node itself says where each top-level function of the cockpit's scripts ends: its own source text, read in a
        context of its own where the script's declarations are made before it runs (and stops at the page it lacks)."""
        js = r"""
        const vm = require('vm'), fs = require('fs'), src = fs.readFileSync(process.argv[1], 'utf8'), ctx = vm.createContext({});
        try { vm.runInContext(src, ctx, {timeout: 5000}); } catch (e) { /* the page it lacks: its declarations are made already */ }
        const out = {};
        for (const m of src.matchAll(/^(?:async\s+)?function\s+(\w+)\s*\(/gm)) if (typeof ctx[m[1]] === 'function') out[m[1]] = [...ctx[m[1]].toString()].length;
        console.log(JSON.stringify(out));
        """
        wrong, n = [], 0
        for f in sorted((STATIC / "js").glob("*.js")):
            src = f.read_text()
            told = json.loads(subprocess.run(["node", "-e", js, str(f)], capture_output=True, text=True, check=True, timeout=60).stdout)
            starts = list(re.finditer(r"(?m)^(?:async\s+)?function\s+(\w+)\s*\(", src))
            names = [m.group(1) for m in starts]
            for m in starts:
                if names.count(m.group(1)) > 1:
                    continue    # declared twice: the last one wins
                if m.group(1) not in told:   # a line that reads like a start in a comment or a template: the reading errs
                    wrong.append(f"{f.name} {m.group(1)} (no such function for node)")
                    continue
                _, params_end = _args(src, src.index("(", m.start()))
                n += 1
                if _function_end(src, src.index("{", params_end) + 1) != m.start() + told[m.group(1)]:
                    wrong.append(f"{f.name} {m.group(1)}")
        self.assertGreater(n, 250, "node and the reading still find the cockpit's functions (297 on 2026-12-08)")
        self.assertEqual(wrong, [])

    def test_no_two_buttons_of_a_view_or_a_dialog_read_the_same(self):
        main_at = HTML.index("</main>")
        main, rest = HTML[:main_at], HTML[main_at:]
        starts = [m.start() for m in re.finditer(r'<section class="view" id="view-', main)]
        groups = [(re.match(r'<section class="view" id="([\w-]+)"', main[a:]).group(1), main[a:b])
                  for a, b in zip(starts, starts[1:] + [len(main)])]
        # the dock (the action running now) shows beside every view, as the header and the rail do (third review)
        dock = re.search(r'<aside class="dock"[\s\S]*?</aside>', rest)
        self.assertTrue(dock, "the dock")
        rest = rest.replace(dock.group(0), "")
        tops = [m.start() for m in re.finditer(r"(?m)^<div\b", rest)]
        dialogs = [("after main, block %d" % k, rest[a:b]) for k, (a, b) in enumerate(zip(tops, tops[1:] + [len(rest)]))]

        def said(chunk):
            out = []
            for attrs, inner in re.findall(r"<button\b([^>]*)>(.*?)</button>", chunk, re.S):
                by, label, desc = (re.search(r'%s="([^"]*)"' % a, attrs) for a in ("aria-labelledby", "aria-label", "aria-describedby"))
                words = " ".join(re.sub(r"<[^>]+>", " ", inner).split())
                name = " ".join(_text_of(HTML, i) for i in by.group(1).split()) if by else label.group(1) if label else words
                more = " ".join(_text_of(HTML, i) for i in desc.group(1).split()).strip() if desc else ""
                if name != "…":   # words the page writes before it shows the button (the job's pip, the proxy's Start or Stop)
                    out.append(name + (" | " + more if more else ""))
            return out
        rail = said(main[:starts[0]]) + said(dock.group(0))
        self.assertGreater(len(rail), 15, "the header, the rail and the dock")
        checked = [("the header, the rail and the dock", rail)] + [(n, rail + said(c)) for n, c in groups] + [(n, said(c)) for n, c in dialogs]
        self.assertGreater(len(checked), 17)
        for name, s in checked:
            twice = sorted({x for x in s if x and s.count(x) > 1 and (name, x) not in self.PAIRS})
            with self.subTest(group=name):
                self.assertEqual(twice, [], "two buttons read the same")
        for (name, x) in self.PAIRS:
            self.assertGreater(dict(checked)[name].count(x), 1, f"{name}: {x} no longer read twice: take it off the list")

    def test_no_two_buttons_read_the_same_in_the_states_the_reviews_found_pairs_in(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const text = id => { const e = document.getElementById(id); return e ? e.textContent.trim().replace(/\s+/g, ' ') : ''; };
        const said = b => { const by = b.getAttribute('aria-labelledby'), desc = b.getAttribute('aria-describedby');
          const name = by ? by.split(/\s+/).map(text).join(' ') : b.getAttribute('aria-label') || b.textContent.trim().replace(/\s+/g, ' ');
          const more = desc ? desc.split(/\s+/).map(text).join(' ').trim() : '';
          return name + (more ? ' | ' + more : ''); };
        const shown = e => { for (let x = e; x; x = x.parentElement) if (x.hidden) return false; return true; };
        const twice = view => { const n = [...$(view).querySelectorAll('button')].filter(shown).map(said).filter(Boolean);
          return {n: n.length, twice: [...new Set(n.filter((x, i) => n.indexOf(x) !== i))]}; };
        const out = {};
        // Library: every request fails, its four header buttons read "Retry"
        __fetch = url => url === '/api/csrf' ? __response(200, {token: 't'}) : __response(500, {});
        await loadRecipes(); await checkUpstream(); await scanRegistry(); await scanInventory(); await __settle();
        out.library = twice('view-library');
        out.retries = ['rcp-btn', 'reg-btn', 'up-btn', 'inv-btn'].map(id => said($(id)));
        // Image: two images of one prompt, the older shown again
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'a red fox'}, 'png'); imgShow({data: [{b64_json: 'BBBB'}], prompt: 'a red fox'}, 'png');
        $('img-history').querySelectorAll('button')[1].click(); await __settle();
        out.image = twice('view-image');
        // Video: two videos of one prompt, both frames picked
        VS.history = [{id: 'v2', took: 1, req: {prompt: 'a red fox', seconds: 4}, thumb: null}, {id: 'v1', took: 1, req: {prompt: 'a red fox', seconds: 4}, thumb: null}];
        vidHistory(); VS.mode = 'fl2v'; VS.frames.first = {name: 'a.png', dataUrl: 'data:,', cut: 0}; VS.frames.last = {name: 'b.png', dataUrl: 'data:,', cut: 0};
        vidDrawFrames(); vidSync(); await __settle();
        out.video = twice('view-video');
        // Decide: two choice questions
        s1Questions = [{id: 'b', type: 'choice', instructions: 'y', criteria: [['red', '']]}, {id: 'c', type: 'choice', instructions: 'z', criteria: [['blue', '']]}];
        s1Render(); await __settle();
        out.decide = twice('view-decide');
        report(out);
        """)
        self.assertEqual(r["retries"], ["Retry Recipes", "Retry Checkpoints on disk", "Retry Pins against upstream", "Retry What this repo installed"])
        for view in ("library", "image", "video", "decide"):
            with self.subTest(view=view):
                self.assertGreater(r[view]["n"], 2)
                self.assertEqual(r[view]["twice"], [], "two buttons read the same")


class AResultIsReachedAndSaid(unittest.TestCase):
    """A task's button disabled itself as the task ran and Chrome gave its focus to the page's top; the transcript and the
    OCR page were live regions read whole at every event; Decide's answers came with nothing said; and the lists drawn
    again destroyed the control that held the focus (accessibility audit, 2026-12-07)."""

    def test_each_result_place_is_a_named_region_the_script_can_focus_and_none_is_live(self):
        for id_, name in (("img-screen", 'aria-label="Image result"'), ("vid-screen", 'aria-label="Video result"'),
                          ("tcr-screen", 'aria-label="Transcript"'), ("s1-answers", 'aria-label="Answers"'),
                          ("ocr-screen", 'aria-labelledby="ocr-title"')):
            with self.subTest(place=id_):
                tag = re.search(r'<div[^>]*id="%s"[^>]*>' % id_, HTML).group(0)
                for want in ('tabindex="-1"', 'role="region"', name):
                    self.assertIn(want, tag)
                self.assertNotIn("aria-live", tag)
                self.assertNotIn('role="status"', tag)

    def test_an_image_run_from_its_button_gives_the_focus_to_the_result_and_says_what_is_ready(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? __response(200, {image: {data: [{b64_json: 'AAAA'}, {b64_json: 'AAAA'}]}, seconds: 7.5, seed: 1})
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        $('img-prompt').value = 'a cat'; imgSync();
        $('img-run').focus();
        const going = imgRun(); const during = document.activeElement && document.activeElement.id, said = $('sayer').textContent;
        await going;
        report({during, said, after: document.activeElement && document.activeElement.id, toast: toastText()});
        """)
        self.assertEqual((r["during"], r["said"], r["after"]), ("img-screen", "Making the image", "img-screen"))
        self.assertRegex(r["toast"], r"2 images ready, \d+ by \d+, in 7\.5 s\.")

    def test_a_transcription_says_how_many_words_are_ready(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/transcribe' ? __response(200, {text: 'one two three', seconds: 1.2}) : new Promise(() => {});
        TRS.available = true; TRS.audio = {dataUrl: 'data:audio/wav;base64,AAAA', name: 'a.wav', size: 4};
        $('tcr-run').focus();
        const going = trRun(); const during = document.activeElement && document.activeElement.id, said = $('sayer').textContent;
        await going;
        report({during, said, toast: toastText()});
        """)
        self.assertEqual((r["during"], r["said"]), ("tcr-screen", "Transcribing"))
        self.assertIn("Transcription ready, 3 words, in 1.2 s.", r["toast"])

    def test_decides_answers_are_said(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/systemone' ? __response(200, {answer: {answers: {q: {type: 'noul', noul: 0.8}}}, seconds: 2.1, headers: {}})
          : new Promise(() => {});
        s1Questions = [{id: 'q', type: 'noul', instructions: 'a'}]; $('s1-state').value = 'x';
        $('s1-run').focus();
        const going = s1Run(); const during = document.activeElement && document.activeElement.id, said = $('sayer').textContent;
        await going;
        report({during, said, after: $('sayer').textContent.trim()});
        """)
        self.assertEqual((r["during"], r["said"]), ("s1-answers", "Asking"))
        self.assertEqual(r["after"], "1 answer ready, in 2.1 s.")

    def test_decides_questions_drawn_again_keep_the_focus_where_it_belongs(self):
        r = run(self, r"""
        s1Questions = [{id: 'a', type: 'choice', instructions: '', criteria: [['x', ''], ['y', '']]}]; s1Render();
        const fk = () => document.activeElement && (document.activeElement.dataset.fk || document.activeElement.dataset.addq || document.activeElement.id);
        const press = k => { const b = document.querySelector(`#s1-questions [data-fk="${k}"]`); b.focus(); b.click(); return fk(); };
        report({removeLast: press('q0-o1-x'), add: press('q0-add'), removeFirst: press('q0-o0-x'), removeQuestion: press('q0-del')});
        """)
        # the last option's remove gives it to Add; Add to the new option's name; a remove to the next one's; the last
        # question's remove to the first button that adds one
        self.assertEqual(r, {"removeLast": "q0-add", "add": "q0-o1-n", "removeFirst": "q0-o0-x", "removeQuestion": "noul"})

    def test_ocrs_list_drawn_again_keeps_the_focus_and_its_page_is_drawn_only_when_it_changes(self):
        r = run(self, r"""
        const doc = (id, name) => ({id, name, size: 1000, mime: 'application/pdf', state: 'reading', pages: {}, order: [], of: 2, errors: [], took: null});
        OCR.docs = [doc(1, 'a.pdf'), doc(2, 'b.pdf')]; OCR.current = 2; OCR.page = null; OCR.view = 'text';
        ocrList(); document.querySelector('#ocr-docs [data-fk="doc-2"]').focus();
        ocrList();
        const kept = document.activeElement && document.activeElement.dataset.fk;
        const d = OCR.docs[1];
        ocrEvent(d, {type: 'page', page: {index: 0, markdown: 'hello', blocks: [{type: 'text', content: 'hello'}]}});
        const first = $('ocr-screen').firstChild;
        ocrList(); ocrStage();
        const same = $('ocr-screen').firstChild === first;
        ocrEvent(d, {type: 'page', page: {index: 1, markdown: 'two', blocks: [{type: 'text', content: 'two'}]}});
        const stillSame = $('ocr-screen').firstChild === first;
        report({kept, same, stillSame, said: $('sayer').textContent.trim()});
        """)
        self.assertEqual(r["kept"], "doc-2")
        self.assertTrue(r["same"], "drawn again with nothing changed")
        self.assertTrue(r["stillSame"], "a page read elsewhere changed nothing on the one shown")
        self.assertEqual(r["said"], "b.pdf: page 1 of 2 read")

    def test_ocrs_last_page_gives_the_focus_to_the_other_page_button_and_says_the_page(self):
        r = run(self, r"""
        const d = {id: 7, name: 'c.pdf', size: 1, mime: 'application/pdf', state: 'done', pages: {}, order: [], of: 2, errors: [], took: 1};
        [0, 1].forEach(i => { d.pages[i] = {page: {index: i, markdown: 'p' + i, blocks: []}}; d.order.push(i); });
        OCR.docs = [d]; OCR.current = 7; OCR.page = 0; OCR.view = 'text'; ocrList(); ocrStage();
        $('ocr-next').focus(); $('ocr-next').click();
        report({focus: document.activeElement && document.activeElement.id, nextOff: $('ocr-next').disabled, said: $('sayer').textContent.trim()});
        """)
        self.assertEqual(r, {"focus": "ocr-prev", "nextOff": True, "said": "Page 2 of 2"})



class AMainButtonOffSaysWhy(unittest.TestCase):
    """Generate, Generate video, Transcribe and Ask, disabled when they could not run, left the Tab order, and the reason
    written under them was tied to nothing (accessibility audit, 2026-12-07): off, each stays in the Tab order, its reason
    is its description, and a press says the reason instead of running."""

    def test_each_is_described_by_its_reason(self):
        for run_, why in (("img-run", "img-why"), ("vid-run", "vid-why"), ("tcr-run", "tcr-why"), ("s1-run", "s1-why")):
            with self.subTest(button=run_):
                self.assertRegex(HTML, r'<button[^>]*id="%s"[^>]*aria-describedby="%s"' % (run_, why))

    def test_off_it_keeps_the_focus_and_a_press_says_why_and_runs_nothing(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('image'); await __settle();
        $('img-prompt').value = ''; imgSync();
        const b = $('img-run'); b.focus();
        const off = {disabled: b.disabled, aria: b.getAttribute('aria-disabled'), focused: document.activeElement === b, why: txt('img-why')};
        b.click(); await __settle();
        report({off, toast: toastText(), sent: __fetches.filter(f => f.url.startsWith('/api/image/')).length});
        """)
        self.assertEqual((r["off"]["disabled"], r["off"]["aria"], r["off"]["focused"]), (False, "true", True))
        self.assertTrue(r["off"]["why"], "a reason is written under it")
        self.assertIn(r["off"]["why"], r["toast"])
        self.assertEqual(r["sent"], 0)



class AFormProblemIsTiedToItsField(unittest.TestCase):
    """The problem lines under Image, Video, Transcription and OCR were tied to no field, and two error spans of Video were
    never filled (accessibility audit, 2026-12-07): the field a problem is about is aria-invalid now, described by it."""

    def test_the_two_spans_nothing_filled_are_gone(self):
        self.assertNotIn('id="vid-prompt-err"', HTML)
        self.assertNotIn('id="vid-seed-err"', HTML)

    def test_each_view_marks_the_field_its_problem_is_about_and_unmarks_it_once_fixed(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const mark = id => [$(id).getAttribute('aria-invalid'), $(id).getAttribute('aria-describedby')];
        const out = {};
        // Image: a custom size off the grid of 32
        $('img-prompt').value = 'a cat'; $('img-size').value = 'custom'; $('img-w').value = '1000'; $('img-h').value = '1024'; IS.touched = true; imgSync();
        out.img = {w: mark('img-w'), seed: mark('img-seed')};
        $('img-w').value = '1024'; imgSync(); out.imgFixed = mark('img-w');
        // Video: a seed that is no number
        $('vid-prompt').value = 'a fox'; $('vid-seed').value = 'abc'; VS.touched = true; vidSync();
        out.vid = {seed: mark('vid-seed'), prompt: mark('vid-prompt')};
        $('vid-seed').value = ''; vidSync(); out.vidFixed = mark('vid-seed');
        // Transcription: no audio, once touched
        TRS.audio = null; TRS.touched = true; trSync(); out.tcr = mark('tcr-file');
        // OCR: pages that are no range
        $('ocr-pages').value = 'x'; ocrSync(); out.ocr = mark('ocr-pages');
        $('ocr-pages').value = '1-3'; ocrSync(); out.ocrFixed = mark('ocr-pages');
        report(out);
        """)
        self.assertEqual(r["img"]["w"], ["true", "img-problem"])
        self.assertEqual(r["img"]["seed"], [None, None], "a field the problem is not about stays as it was")
        self.assertEqual(r["imgFixed"], [None, None])
        self.assertEqual(r["vid"]["seed"], ["true", "vid-problem"])
        self.assertEqual(r["vid"]["prompt"], [None, None])
        self.assertEqual(r["vidFixed"], [None, None])
        self.assertEqual(r["tcr"][0], "true")
        self.assertIn("tcr-problem", r["tcr"][1])
        self.assertEqual(r["ocr"], ["true", "ocr-problem"])
        self.assertEqual(r["ocrFixed"], [None, None])



class ARadioGroupAnswersTheArrows(unittest.TestCase):
    """Image's mode and Video's mode, size and speed were a Tab stop per button that the arrow keys did not move, where a
    radio group is one Tab stop whose arrows move the choice (accessibility audit, 2026-12-07)."""

    def test_one_tab_stop_on_the_choice_and_the_arrows_move_it(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const tabs = id => [...$(id).querySelectorAll('[role="radio"]')].map(b => b.tabIndex);
        const key = (id, k) => $(id).dispatchEvent({type: 'keydown', key: k, preventDefault(){}});
        imgSync(); vidSync();
        const before = {img: tabs('img-mode'), mode: tabs('vid-mode'), size: tabs('vid-size')};
        $('img-mode').querySelector('[aria-checked="true"]').focus(); key('img-mode', 'ArrowRight');
        const img = {mode: IS.mode, focus: document.activeElement.dataset.mode, tabs: tabs('img-mode')};
        key('img-mode', 'ArrowLeft');
        const back = IS.mode;
        $('vid-size').querySelector('[aria-checked="true"]').focus(); key('vid-size', 'ArrowDown');
        report({before, img, back, size: VS.size, sizeTabs: tabs('vid-size')});
        """)
        for group, got in r["before"].items():
            with self.subTest(group=group):
                self.assertEqual(sorted(got), [-1] * (len(got) - 1) + [0], "one Tab stop")
        self.assertEqual((r["img"]["mode"], r["img"]["focus"], r["img"]["tabs"]), ("edit", "edit", [-1, 0]))
        self.assertEqual(r["back"], "t2i")
        self.assertEqual(r["size"], "1280x720", "ArrowDown moved the size from 480p to 720p")
        self.assertEqual(sorted(r["sizeTabs"]), [-1] * (len(r["sizeTabs"]) - 1) + [0])



class AnImageSaysWhatItShowsAndOpensFromTheKeyboard(unittest.TestCase):
    """The images made took the mouse alone and their alt said "click" and not what they were made from; Enlarge opened
    the first of several without saying so; the session's thumbnails were empty buttons; and a reference's thumbnail,
    read "holiday.jpg Picture 1", removed it when pressed (accessibility audit, 2026-12-07)."""

    def test_results_thumbnails_and_references(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        imgShow({data: [{b64_json: 'AAAA'}, {b64_json: 'AAAA'}], prompt: 'a red fox in the snow'}, 'png');
        const imgs = [...$('img-screen').querySelectorAll('img')];
        const res = imgs.map(im => [im.tabIndex, im.getAttribute('role'), im.getAttribute('aria-label')]);
        imgs[1].dispatchEvent({type: 'keydown', key: 'Enter', preventDefault(){}});
        const opened = !$('viewer').hidden; closeViewer();
        const enlarge = [...$('img-meta').querySelectorAll('button')].find(b => b.textContent === 'Enlarge');
        const history = [...$('img-history').querySelectorAll('button')].map(b => b.getAttribute('aria-label'));
        IS.refs = [{name: 'holiday.jpg', dataUrl: 'data:,', w: 1, h: 1}]; imgDrawRefs();
        const ref = $('img-refs').querySelector('button');
        report({res, opened, enlarge: enlarge.getAttribute('aria-label'), history, ref: [ref.getAttribute('aria-label'), ref.querySelector('img').alt]});
        """)
        self.assertEqual(r["res"], [[0, "button", "Image 1 of 2, made from: a red fox in the snow. Open it at full size"],
                                    [0, "button", "Image 2 of 2, made from: a red fox in the snow. Open it at full size"]])
        self.assertTrue(r["opened"], "Enter on an image opens it at full size")
        self.assertEqual(r["enlarge"], "Enlarge image 1 of 2")
        self.assertEqual(r["history"], ["Show again, history 1 of 1: a red fox in the snow"])
        self.assertEqual(r["ref"], ["Remove holiday.jpg, Picture 1", ""])



class TheAgentsFullscreenHidesThePageFromTheKeyboardToo(unittest.TestCase):
    """The agent's fullscreen covered the page, which stayed in the Tab order behind it (the head, the rail, the agent's
    bar); its frame was named "opencode" alone; and nothing said the way back, Escape reaching the page only from the page
    (accessibility audit, 2026-12-07)."""

    def test_the_page_behind_is_inert_the_agent_and_its_way_back_are_not_and_the_way_back_is_said(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('agent'); await __settle();
        const inertUp = n => { for (; n; n = n.parentElement) if (n.inert) return true; return false; };
        const look = () => ({spine: inertUp($('spine')), rail: inertUp($('rail')), bar: inertUp(document.querySelector('.agentbar')),
                             frame: inertUp($('ag-frame')), exit: inertUp($('ag-exit'))});
        setAgentMax(true); const on = look(), said = $('sayer').textContent;
        setAgentMax(false); const off = look();
        report({on, off, said});
        """)
        self.assertEqual(r["on"], {"spine": True, "rail": True, "bar": True, "frame": False, "exit": False})
        self.assertEqual(r["off"], {"spine": False, "rail": False, "bar": False, "frame": False, "exit": False})
        self.assertIn("Back to the cockpit is just before it", r["said"])

    def test_its_frame_says_what_it_holds(self):
        self.assertIn("f.title = 'opencode, the coding agent on this box'", (STATIC / "js" / "agent.js").read_text())



class TheSmallBarriersAreGone(unittest.TestCase):
    """The audit's minor barriers (2026-12-07): an error read twice, each lane state said twice, headings that skipped a
    level, drawings read as graphics, tables with no name, an empty first cell, column names gone on a phone."""

    def test_a_toast_is_said_once_an_error_at_once(self):
        self.assertIn('<div class="toasts" id="toasts"></div>', HTML, "the stack is no live region")
        self.assertIn('<p class="sr" id="alerter" role="alert"></p>', HTML)
        self.assertIn('<p class="sr" id="toast-say" aria-live="polite"></p>', HTML)
        r = run(self, r"""
        toast('it broke', 'err'); toast('done', 'ok');
        report({alert: $('alerter').textContent.trim(), polite: $('toast-say').textContent.trim(), role: $('toasts').children[0].getAttribute('role')});
        """)
        self.assertEqual(r, {"alert": "it broke", "polite": "done", "role": None})

    def test_the_timelines_are_no_live_region(self):
        for i in ("now-timeline", "log-events"):
            with self.subTest(timeline=i):
                tag = re.search(r'<ol[^>]*id="%s"[^>]*>' % i, HTML).group(0)
                self.assertNotIn('role="log"', tag)
                self.assertIn('aria-label=', tag)

    def test_no_view_skips_a_heading_level(self):
        for view in re.findall(r'<section class="view" id="(view-[a-z]+)"', HTML):
            body = HTML[HTML.index('id="%s"' % view):]
            nxt = re.search(r'<section class="view" id="view-', body[10:])
            body = body[:nxt.start() + 10] if nxt else body
            levels = [int(x) for x in re.findall(r"<h([1-6])\b", body)]
            with self.subTest(view=view):
                self.assertEqual(levels[:1], [1])
                for a, b in zip(levels, levels[1:]):
                    self.assertLessEqual(b - a, 1, (view, levels))
        self.assertIn("wrap.append(el('h3', null, id));", (STATIC / "js" / "decide.js").read_text(), "an answer under the h2 Answers")

    def test_drawings_are_hidden_and_tables_named(self):
        for tag in re.findall(r"<svg\b[^>]*>", HTML):
            with self.subTest(svg=tag[:60]):
                self.assertRegex(tag, r'aria-hidden="true"|aria-label|role=|aria-labelledby')
        for tag in re.findall(r"<table\b[^>]*>", HTML):
            with self.subTest(table=tag[:60]):
                self.assertIn("aria-label=", tag)

    def test_a_phone_keeps_the_column_names_for_a_screen_reader(self):
        self.assertNotRegex(CSS, r"\.tbl\.(stack|feed) thead\{display:none\}")
        self.assertRegex(CSS, r"\.tbl\.stack thead\{position:absolute; width:1px; height:1px; overflow:hidden")

    def test_a_revision_after_the_first_says_its_model(self):
        r = run(self, r"""
        __fetch = async url => url.startsWith('/api/registry') ? __response(200, {models: [{repo_id: 'org/Model-A', cache: '/c', disk_bytes: 2e9,
            revisions: [{rev: 'a'.repeat(40), bytes: 1e9, status: 'pinned'}, {rev: 'b'.repeat(40), bytes: 1e9, status: 'stray'}]}]})
          : url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        await scanRegistry();
        report([...$('reg-models').tBodies[0].rows].map(tr => tr.cells[0].textContent));
        """)
        self.assertEqual(r, ["Model-A", "Model-A, another revision"])



class ALibraryButtonAtWorkKeepsTheFocus(unittest.TestCase):
    """Library's Scan, Check, Load and each Delete's "Checking…" disabled their button while they worked: the focus went to
    the page's top, and a Delete's sheet, opened from nowhere, gave it back to nowhere (accessibility audit, 2026-12-07)."""

    def test_scan_keeps_the_focus_says_it_works_and_comes_back(self):
        r = run(self, r"""
        let answer; __fetch = url => url.startsWith('/api/registry') ? new Promise(res => { answer = () => res(__response(200, {models: []})); })
          : url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        const b = $('reg-btn'); b.focus();
        const going = scanRegistry(); await __settle();
        const during = {aria: b.getAttribute('aria-disabled'), disabled: b.disabled, focused: document.activeElement === b, text: b.textContent};
        b.click(); await __settle(); const toast = toastText();
        answer(); await going; await __settle();
        report({during, toast, after: {aria: b.getAttribute('aria-disabled'), focused: document.activeElement === b}});
        """)
        self.assertEqual(r["during"], {"aria": "true", "disabled": False, "focused": True, "text": "Scanning…"})
        self.assertIn("Scanning: wait for it to finish.", r["toast"])
        self.assertEqual(r["after"], {"aria": None, "focused": True})

    def test_the_tables_drawn_again_give_the_focus_back_or_to_the_scan(self):
        """A Delete done, Library reads its tables again and draws them anew: the focus, which the sheet gives back to the
        Delete, fell to the page's top (review of v1.64.1). The same button takes it back, or the Scan once its row is
        gone; a hidden "Delete the stray revisions" gives it to the Scan too."""
        r = run(self, r"""
        const rev = (rev, status) => ({rev, bytes: 1e9, status, pin: null, delete: null});
        let models = [{repo_id: 'org/Big', cache: '/c', disk_bytes: 1e9, revisions: [rev('aaaaaaaaaaaa', 'pinned')]},
                      {repo_id: 'org/Other', cache: '/c', disk_bytes: 1e9, revisions: [rev('bbbbbbbbbbbb', 'pinned')]}];
        __fetch = url => url.startsWith('/api/registry') ? __response(200, {disks: [], runtimes: [], other_models: [], models})
          : url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        await scanRegistry(); await __settle();
        const del = repo => [...$('reg-models').querySelectorAll('button')].find(b => b.getAttribute('aria-label') === `Delete ${repo} from the cache`);
        const old = del('org/Other'); old.focus();
        await scanRegistry(); await __settle();
        const kept = document.activeElement !== old && document.activeElement && document.activeElement.getAttribute('aria-label');
        models = models.slice(0, 1);     // org/Other deleted
        await scanRegistry(); await __settle();
        const gone = document.activeElement && document.activeElement.id;
        $('reg-del').hidden = false; $('reg-del').focus(); $('reg-del').hidden = true;
        await scanRegistry(); await __settle();
        report({kept, gone, strays: document.activeElement && document.activeElement.id});
        """)
        self.assertEqual(r, {"kept": "Delete org/Other from the cache", "gone": "reg-btn", "strays": "reg-btn"})

    def test_a_focus_moved_during_a_scan_stays_and_the_scan_takes_it_once_idle(self):
        """The key was read before the scan's answer, so a focus moved meanwhile was pulled back to the old Delete; and the
        Scan took the focus while it still read "Scanning…" and busy (third review of v1.64.1)."""
        r = run(self, r"""
        const rev = (rev, status) => ({rev, bytes: 1e9, status, pin: null, delete: null});
        let models = [{repo_id: 'org/Big', cache: '/c', disk_bytes: 1e9, revisions: [rev('aaaaaaaaaaaa', 'pinned')]}], answer;
        const reply = () => __response(200, {disks: [], runtimes: [], other_models: [], models});
        __fetch = url => url.startsWith('/api/registry') ? (answer ? new Promise(res => { answer = () => res(reply()); }) : reply())
          : url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        await scanRegistry(); await __settle();
        [...$('reg-models').querySelectorAll('button')][0].focus();
        answer = true; const going = scanRegistry(); await __settle();
        $('rcp-btn').focus(); answer(); await going; await __settle();
        const moved = document.activeElement && document.activeElement.id;
        [...$('reg-models').querySelectorAll('button')][0].focus(); models = [];
        const b = $('reg-btn'), was = b.focus.bind(b), states = [];
        b.focus = o => { states.push([b.textContent, b.getAttribute('aria-disabled')]); was(o); };
        answer = undefined; await scanRegistry(); await __settle();
        report({moved, states, at: document.activeElement && document.activeElement.id});
        """)
        self.assertEqual(r["moved"], "rcp-btn")
        self.assertEqual((r["states"], r["at"]), ([["Rescan", None]], "reg-btn"))

    def test_the_dock_and_ocr_stop_say_what_they_stop(self):
        """The dock's Stop of a download and OCR's Stop read "Stop" both, shown together (third review of v1.64.1)."""
        self.assertIn('id="ocr-stop" type="button" aria-label="Stop reading">Stop</button>', HTML)
        self.assertRegex(HTML, r'id="dock-stop" type="button" hidden aria-label="Stop the download" title="Ends this download')

    def test_a_lanes_more_says_less_in_its_name_once_open(self):
        """Open, a lane's More shows "Less" and its name kept "More about ..." (third review of v1.64.1)."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('lanes'); await __settle();
        const m = $('lanes-list').querySelector('.l-more'), read = () => [m.textContent, m.getAttribute('aria-label'), m.getAttribute('aria-expanded')];
        const shut = read(); m.click(); await __settle(); const open = read(); m.click(); await __settle();
        report({shut, open, again: read()});
        """)
        self.assertTrue(r["shut"][1].startswith("More about "), r)
        lane = r["shut"][1][len("More about "):]
        self.assertEqual(r["open"], ["Less", "Less about " + lane, "true"])
        self.assertEqual(r["again"], r["shut"])

    def test_a_run_that_ends_with_no_image_gives_the_screen_back_as_it_was(self):
        """Refused, timed out, crashed, cancelled or unreachable, a run emptied the screen while the image before kept its
        buttons (third review of v1.64.1); an answer whose entries hold no data said "Image ready"."""
        r = run(self, r"""
        const ends = {refused: () => __response(500, {error: 'boom'}), crash: () => __response(500, {crashed: true, error: 'x'}),
                      empty: () => __response(200, {image: {data: [{}]}, seconds: 1, seed: 1}), gone: () => Promise.reject(new Error('down'))};
        const out = {};
        for (const [k, answer] of Object.entries(ends)){
          __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
            : url === '/api/image/generate' ? answer()
            : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
          feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
          imgShow({data: [{b64_json: 'AAAA'}], prompt: 'a red fox'}, 'png');
          $('img-prompt').value = 'a cat'; imgSync(); clear($('toasts'));
          await imgRun(); await __settle();
          out[k] = {shown: [...$('img-screen').querySelectorAll('img')].map(i => i.getAttribute('aria-label')),
                    meta: [...$('img-meta').querySelectorAll('button')].map(b => b.getAttribute('aria-label') || b.textContent),
                    ready: /ready/.test(toastText())};
        }
        report(out);
        """)
        for k in ("refused", "crash", "empty", "gone"):
            with self.subTest(end=k):
                self.assertEqual(r[k]["shown"], ["The image, made from: a red fox. Open it at full size"])
                self.assertEqual(r[k]["meta"], ["Download the image", "Enlarge the image", "Edit this one"])
                self.assertFalse(r[k]["ready"])

    def test_what_a_run_gives_back_is_the_last_image_shown_or_the_empty_screen(self):
        """Given back as the nodes the screen held before it, a run could bring back a frozen ring, or an image under the
        buttons of another shown from the history meanwhile; a sample that failed gave nothing back (fourth review of
        v1.64.1). A run that ends with no image shows again the last image shown, with its buttons, or the empty screen."""
        r = run(self, r"""
        let answer;
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? (answer ? new Promise(res => { answer = () => res(__response(500, {error: 'boom'})); }) : __response(500, {error: 'boom'}))
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        const read = () => ({mode: $('img-screen').dataset.mode, text: $('img-screen').textContent.trim(), svg: $('img-screen').querySelectorAll('svg').length,
          shown: [...$('img-screen').querySelectorAll('img')].map(i => i.getAttribute('aria-label')),
          meta: [...$('img-meta').querySelectorAll('button')].map(b => b.getAttribute('aria-label') || b.textContent)});
        const out = {};
        imgWorking('Sending the request'); $('img-prompt').value = 'a cat'; imgSync();   // a ring left, no image shown yet
        await imgRun(); await __settle(); out.ring = read();
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'an ant'}, 'png'); imgShow({data: [{b64_json: 'HHHH'}], prompt: 'a hen'}, 'png');
        imgShow(IS.history[1].out, IS.history[1].fmt);   // the ant again
        answer = true; const going = imgRun(); await __settle();
        $('img-history').querySelectorAll('button')[1].click(); await __settle();   // the hen, during the run
        imgWorking('denoising'); answer(); await going; await __settle(); out.during = read();
        answer = undefined; imgShow({data: [{b64_json: 'FFFF'}], prompt: 'a fox'}, 'png');
        await imgSample(); await __settle(); out.sample = read();
        report(out);
        """)
        # the empty screen the page began with, its picture and its hint with it (fifth review)
        self.assertEqual(r["ring"], {"mode": "", "text": "Your image appears herePick an example or write a prompt, then generate.",
                                     "svg": 1, "shown": [], "meta": []})
        buttons = ["Download the image", "Enlarge the image", "Edit this one"]
        self.assertEqual(r["during"], {"mode": "show", "text": "", "svg": 0, "shown": ["The image, made from: a hen. Open it at full size"], "meta": buttons})
        self.assertEqual(r["sample"], {"mode": "show", "text": "", "svg": 0, "shown": ["The image, made from: a fox. Open it at full size"], "meta": buttons})

    def test_a_history_entry_pushed_out_gives_the_focus_to_the_last(self):
        """Its entry pushed out of the twelve places by a new image or video, the focus fell to the page's top (fourth
        review of v1.64.1): the last entry takes it."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        for (let i = 0; i < 12; i++) imgShow({data: [{b64_json: 'A' + i}], prompt: 'image ' + i}, 'png');
        const oldest = $('img-history').querySelectorAll('button')[11]; oldest.focus();
        imgShow({data: [{b64_json: 'NEW'}], prompt: 'the thirteenth'}, 'png');
        const f = document.activeElement;
        const img = {inList: f !== oldest && $('img-history').contains(f), name: f && f.getAttribute('aria-label')};
        VS.history = Array.from({length: 12}, (_, i) => ({id: 'v' + (12 - i), took: 1, req: {prompt: 'video ' + (12 - i), seconds: 4}, thumb: null}));
        vidHistory();
        const vold = $('vid-history').querySelectorAll('button')[11]; vold.focus();
        VS.history = [{id: 'v13', took: 1, req: {prompt: 'video 13', seconds: 4}, thumb: null}].concat(VS.history).slice(0, 12);
        vidHistory();
        const g = document.activeElement;
        report({img, vid: {inList: g !== vold && $('vid-history').contains(g), name: g && g.getAttribute('aria-label')}});
        """)
        self.assertEqual(r["img"], {"inList": True, "name": "Show again, history 12 of 12: image 1"})
        self.assertEqual(r["vid"], {"inList": True, "name": "Play 4 s, history 12 of 12: video 2"})

    def test_the_seeds_are_claimed_only_while_the_images_kept_are_the_first(self):
        """With an entry of no data left out before another, the seeds no longer run on from the first: "seeds 10 to 11"
        described images of seeds 10 and 12 (fourth review of v1.64.1); left out at the end, the images kept are the first
        ones and their seeds still run on (fifth review)."""
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? __response(200, {image: {data: [{b64_json: 'AAAA'}, {}, {b64_json: 'CCCC'}]}, seconds: 1, seed: 10})
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        $('img-prompt').value = 'a cat'; imgSync();
        await imgRun(); await __settle();
        const gap = {tags: [...$('img-meta').querySelectorAll('.tag')].map(t => t.textContent), shown: $('img-screen').querySelectorAll('img').length};
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? __response(200, {image: {data: [{b64_json: 'AAAA'}, {b64_json: 'BBBB'}, {}]}, seconds: 1, seed: 10})
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
        await imgRun(); await __settle();
        report({gap, tail: [...$('img-meta').querySelectorAll('.tag')].map(t => t.textContent)});
        """)
        self.assertEqual(r["gap"]["shown"], 2)
        self.assertEqual([t for t in r["gap"]["tags"] if t.startswith("seed")], [], r["gap"]["tags"])
        # the images kept are the first ones: their seeds still run on from the first (fifth review)
        self.assertIn("seeds 10 to 11", r["tail"])

    def test_a_result_button_focused_during_a_run_keeps_the_focus_when_it_ends_with_no_image(self):
        """Shown again with its buttons, the last image's Download, Enlarge or Edit this one, focused during the run, went
        with the redraw (fifth review of v1.64.1; each of the three since the sixth): the one kept, or its new copy, holds
        the focus."""
        r = run(self, r"""
        const out = [];
        for (const i of [0, 1, 2]){
          let answer = true;
          __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
            : url === '/api/image/generate' ? new Promise(res => { answer = () => res(__response(409, {error: 'busy'})); })
            : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
          feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
          imgShow({data: [{b64_json: 'AAAA'}], prompt: 'an ant'}, 'png');
          $('img-prompt').value = 'a cat'; imgSync();
          const going = imgRun(); await __settle();
          [...$('img-meta').querySelectorAll('button')][i].focus();
          answer(); await going; await __settle();
          const f = document.activeElement;
          out.push({name: f && (f.getAttribute('aria-label') || f.textContent), inMeta: $('img-meta').contains(f)});
        }
        report(out);
        """)
        # a button in the row, the one kept or its new copy (the page's DOM keeps a removed one as the focus, outside it)
        self.assertEqual(r, [{"name": "Download the image", "inMeta": True}, {"name": "Enlarge the image", "inMeta": True},
                             {"name": "Edit this one", "inMeta": True}])

    def test_the_viewer_gives_the_focus_back_to_its_opener_drawn_again(self):
        """The viewer's opener (Enlarge, or the image itself) drawn again while it was open (a ring behind it, the image
        given back) was left detached, and closing the viewer put the focus nowhere; waiting for the viewer to shut before
        giving the image back left the ring for good (sixth and seventh reviews of v1.64.1). Driven by the lane's polls
        (imgLane): the opener drawn again is found by its key, else the result's place takes the focus."""
        r = run(self, r"""
        let progress = {};
        __fetch = async url => url === '/api/image' ? __response(200, {available: true, installed: true, progress}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        showView('image'); await __settle();
        const who = () => { const f = document.activeElement; return f ? (f.getAttribute('aria-label') || f.id) : null; };
        const place = () => { const f = document.activeElement; return f && ($('img-meta').contains(f) ? 'meta' : $('img-screen').contains(f) ? 'screen' : f.id); };
        const someone = async () => { progress = {kind: 'stage', stage: 'denoising', label: 'denoising'}; await imgLane(); await __settle(); };
        const idle = async () => { progress = {}; await imgLane(); await imgLane(); await __settle(); };   // idle two polls in a row
        const out = {};
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'an ant'}, 'png');
        const big = [...$('img-meta').querySelectorAll('button')][1]; big.focus(); big.click(); await __settle();
        await someone(); await idle();                     // a ring behind the viewer, then the image given back
        closeViewer(); await __settle();
        out.enlarge = {focus: who(), at: place(), mode: $('img-screen').dataset.mode, watching: !!IS.watching};
        const shot = $('img-screen').querySelector('img'); shot.focus();
        shot.dispatchEvent({type: 'keydown', key: 'Enter', preventDefault(){}}); await __settle();
        await someone(); await idle();
        closeViewer(); await __settle();
        out.image = {focus: who(), at: place()};
        const shot2 = $('img-screen').querySelector('img'); shot2.focus();
        shot2.dispatchEvent({type: 'keydown', key: 'Enter', preventDefault(){}}); await __settle();
        await someone();                                     // the ring still there when the viewer shuts
        closeViewer(); await __settle();
        out.ring = {focus: who(), mode: $('img-screen').dataset.mode};
        await idle();
        const big2 = [...$('img-meta').querySelectorAll('button')][1]; big2.focus(); big2.click(); await __settle();
        await someone(); await idle();
        [...$('img-meta').querySelectorAll('button')][1].disabled = true;   // a copy that cannot take the focus
        closeViewer(); await __settle();
        out.disabled = {focus: who()};
        report(out);
        """)
        self.assertEqual(r["enlarge"], {"focus": "Enlarge the image", "at": "meta", "mode": "show", "watching": False})
        self.assertEqual(r["image"], {"focus": "The image, made from: an ant. Open it at full size", "at": "screen"})
        self.assertEqual(r["ring"], {"focus": "Image result", "mode": "work"})   # the result's place, the region named so
        self.assertEqual(r["disabled"], {"focus": "Image result"})   # the place, where a copy cannot take it (eighth review)

    def test_a_ring_put_back_after_a_run_gives_way_once_the_lane_is_idle(self):
        """After a 504 or a 409 the engine goes on, a poll puts the ring back, and once the lane was idle nothing gave the
        image back (fifth review of v1.64.1); asked to wait for a second idle poll, it waited for good, the first idle
        answer stopping the polling (seventh review). Driven by the lane's polls (imgLane)."""
        r = run(self, r"""
        let progress = {};
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? __response(504, {error: 'timed out'})
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        showView('image'); await __settle();
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'an ant'}, 'png');
        $('img-prompt').value = 'a cat'; imgSync();
        progress = {kind: 'stage', stage: 'denoising', label: 'denoising'};   // the engine goes on after the 504
        await imgRun(); await __settle(); await imgLane(); await __settle();
        const during = {mode: $('img-screen').dataset.mode, watching: !!IS.watching};
        progress = {}; await imgLane(); await __settle();                     // idle once: the ring stays, polled on
        const once = {mode: $('img-screen').dataset.mode, watching: !!IS.watching};
        await imgLane(); await __settle();                                    // idle twice: the image back, polls stop
        report({during, once, after: $('img-screen').dataset.mode, watching: !!IS.watching,
                shown: [...$('img-screen').querySelectorAll('img')].map(i => i.getAttribute('aria-label'))});
        """)
        self.assertEqual(r["during"], {"mode": "work", "watching": True})
        self.assertEqual(r["once"], {"mode": "work", "watching": True})
        self.assertEqual((r["after"], r["watching"], r["shown"]), ("show", False, ["The image, made from: an ant. Open it at full size"]))

    def test_one_empty_answer_amid_someone_elses_image_keeps_the_ring_and_the_polls(self):
        """One empty progress answer amid someone else's image (a journal read too slow) gave the last image back and
        stopped the polls for good, the lane said ready while the image went on (eighth review of v1.64.1)."""
        r = run(self, r"""
        let progress = {};
        __fetch = async url => url === '/api/image' ? __response(200, {available: true, installed: true, progress}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        showView('image'); await __settle();
        imgShow({data: [{b64_json: 'AAAA'}], prompt: 'an ant'}, 'png');
        const poll = async p => { progress = p; await imgLane(); await __settle(); return [$('img-screen').dataset.mode, !!IS.watching]; };
        const stage = {kind: 'stage', stage: 'denoising', label: 'denoising'};
        report([await poll(stage), await poll({}), await poll(stage), await poll({}), await poll({})]);
        """)
        self.assertEqual(r, [["work", True], ["work", True], ["work", True], ["work", True], ["show", False]])

    def test_a_samples_entries_with_no_data_are_no_image(self):
        """The sample reference took the answer's first entry and drew every entry, an empty one too (fifth review of
        v1.64.1)."""
        r = run(self, r"""
        const out = {};
        for (const [k, data] of [['first', [{b64_json: 'XXXX'}, {}]], ['second', [{}, {b64_json: 'YYYY'}]]]){
          __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
            : url === '/api/image/generate' ? __response(200, {image: {data}, seed: 42})
            : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
          feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
          IS.refs = []; clear($('toasts'));
          await imgSample(); await __settle();
          out[k] = {shown: $('img-screen').querySelectorAll('img').length, tags: [...$('img-meta').querySelectorAll('.tag')].map(t => t.textContent),
                    refs: IS.refs.map(r => r.dataUrl.slice(-4)), toast: toastText()};
        }
        report(out);
        """)
        self.assertEqual((r["first"]["shown"], r["first"]["refs"]), (1, ["XXXX"]))
        self.assertIn("seed 42", r["first"]["tags"])
        self.assertEqual((r["second"]["shown"], r["second"]["refs"]), (1, ["YYYY"]))
        self.assertEqual([x for x in r["second"]["tags"] if x.startswith("seed")], [])
        self.assertNotIn("no image", r["second"]["toast"])

    def test_a_repositorys_other_revisions_in_two_caches_say_their_cache(self):
        """The rows after the first of a repository in two caches read alike (third review of v1.64.1); a key with a quote
        in its cache's path broke the focus's return and the scan with it."""
        r = run(self, r"""
        const rev = (rev, status) => ({rev, bytes: 1e9, status, pin: null, delete: null});
        __fetch = url => url.startsWith('/api/registry') ? __response(200, {disks: [], runtimes: [], other_models: [],
          models: [{repo_id: 'org/Big', cache: '/c/"one"', disk_bytes: 2e9, revisions: [rev('aaaaaaaaaaaa', 'pinned'), rev('bbbbbbbbbbbb', 'stray')]},
                   {repo_id: 'org/Big', cache: '/c/two', disk_bytes: 2e9, revisions: [rev('aaaaaaaaaaaa', 'pinned'), rev('bbbbbbbbbbbb', 'stray')]}]})
          : url === '/api/csrf' ? __response(200, {token: 't'}) : new Promise(() => {});
        await scanRegistry(); await __settle();
        $('reg-models').querySelector('button').focus();
        await scanRegistry(); await __settle();
        report({srs: [...$('reg-models').tBodies[0].querySelectorAll('.sr')].map(s => s.textContent), age: $('reg-age').textContent,
                at: document.activeElement && document.activeElement.getAttribute('aria-label')});
        """)
        self.assertEqual(r["srs"], ['Big, another revision, in /c/"one"', "Big, another revision, in /c/two"])
        self.assertNotIn("failed", r["age"])
        self.assertEqual(r["at"], 'Delete all 2 revisions of org/Big from the cache in /c/"one"')



class WhatIsDrawnOrInAnotherTongueIsSaid(unittest.TestCase):
    """The charts said their readings by drawing and colour alone, and a transcript in French was read by the page's English
    voice (accessibility audit, 2026-12-07)."""

    def test_the_charts_say_their_readings(self):
        r = run(self, r"""
        SERIES.cpu = [10, 50, 30]; drawSpark($('cpu-spark'), 'cpu', 'red', 100, {what: 'CPU', unit: v => `${Math.round(v)} %`});
        SERIES.none = []; const c = document.createElement('canvas'); drawSpark(c, 'none', 'red', 1, {what: 'GPU power', empty: 'no reading'});
        report({cpu: [$('cpu-spark').getAttribute('role'), $('cpu-spark').getAttribute('aria-label'), $('cpu-spark').getAttribute('aria-hidden')],
                none: c.getAttribute('aria-label')});
        """)
        # its words reach a screen reader: the canvas was aria-hidden in the page, which hid its label too (review of v1.64.0)
        self.assertEqual(r["cpu"], ["img", "CPU, the last 3 readings: now 30 %, from 10 % to 50 %", None])
        self.assertEqual(r["none"], "GPU power: no reading")
        src = (STATIC / "js" / "ops.js").read_text()
        self.assertIn("box.setAttribute('aria-label', vs.length ? `Each core's load: the busiest,", src)

    def test_a_transcript_has_its_language(self):
        r = run(self, r"""
        const lang = () => $('tcr-screen').querySelector('pre').getAttribute('lang');
        $('tcr-lang').value = 'fr'; trShow({text: 'Bonjour', seconds: 1}); const chosen = lang();
        $('tcr-lang').value = ''; trShow({text: 'Hallo', seconds: 1, language: 'de'}); const given = lang();
        trShow({text: 'Hello', seconds: 1}); const none = lang();
        report({chosen, given, none});
        """)
        self.assertEqual(r, {"chosen": "fr", "given": "de", "none": None})



class TheNotificationsKeepEveryNotice(unittest.TestCase):
    """A page in Maintain, above Library, for every notice the line at the top has shown: when, what it said, whether it
    still holds; read or unread, starred, pinned; the unread count on its rail entry; reached from the notices too
    (discussion #86, a user of the project who reads the cockpit with a screen reader)."""

    def test_an_install_holds_the_notices_it_hides(self):
        """While install.sh runs, the banners that wait for it are not drawn: their notices went missing for the whole
        install, gone after a minute, and came back unread when it ended (third review of v1.64.0)."""
        r = run(self, r"""
        noteNotices([['orange', 'An update waits for the flash lane\'s Load.', 'x']]);
        ntList()[0].read = true; ntList()[0].pin = true;
        for (let i = 0; i < 36; i++){ await __advance(5000); noteNotices([['info', 'Installing v9.', 'y']], true); }   // 3 min
        const during = ntList().find(n => n.strong.startsWith('An update')).on;
        await __advance(5000); noteNotices([['orange', 'An update waits for the flash lane\'s Load.', 'x']]);
        const n = ntList().find(n => n.strong.startsWith('An update'));
        report({during, on: n.on, read: n.read, pin: n.pin});
        """)
        self.assertEqual(r, {"during": True, "on": True, "read": True, "pin": True})
        self.assertIn("noteNotices(want, !!run)", (STATIC / "js" / "base.js").read_text())

    def test_a_notice_missing_while_nobody_watched_is_new_again(self):
        """A notice went missing, the tab was closed within the minute, and the notice came back the next day: its old
        missing mark, saved, made it a blink, kept read and counted nowhere (third review of v1.64.0)."""
        r = run(self, r"""
        noteNotices([['err', 'Qwen3.8 27B keeps crashing.', 'x']]); ntList()[0].read = true;
        await __advance(5000); noteNotices([]);                       // missing, then the tab closed
        await __advance(24 * 3600 * 1000); noteNotices([['err', 'Qwen3.8 27B keeps crashing.', 'x']]);
        report({read: ntList()[0].read, on: ntList()[0].on});
        """)
        self.assertEqual(r, {"read": False, "on": True})

    def test_another_tab_shares_its_marks_not_what_it_sees(self):
        """A tab adopted the other tab's whole list, the notices that tab no longer showed marked gone with it: this tab
        saw them still, brought them back unread, and the two undid each other every minute (third review of v1.64.0)."""
        r = run(self, r"""
        noteNotices([['warn', 'Connection lost.', 'x']]);
        const other = JSON.parse(localStorage.getItem('cockpit.notices.v1'));
        other.list.forEach(n => { n.on = false; n.gone = Date.now(); n.read = true; n.star = true; });
        localStorage.setItem('cockpit.notices.v1', JSON.stringify(other));
        (window._listeners.storage || []).forEach(f => f({type: 'storage', key: 'cockpit.notices.v1'}));
        const here = ntList()[0];
        noteNotices([['warn', 'Connection lost.', 'x']]);
        report({on: here.on, read: ntList()[0].read, star: ntList()[0].star});
        """)
        self.assertEqual(r, {"on": True, "read": True, "star": True})

    def test_what_another_tab_marks_is_kept_here(self):
        """Two tabs of the same cockpit kept their own copy of the notices and saved all of it at any change: one tab's
        Read, Star and Pin went the moment the other saved its stale copy (review of v1.64.0)."""
        r = run(self, r"""
        noteNotices([['warn', 'Disk', 'almost full']]); ntRender();
        const other = JSON.parse(localStorage.getItem('cockpit.notices.v1'));
        other.list.forEach(n => { n.read = true; n.star = true; });            // the other tab marks it
        localStorage.setItem('cockpit.notices.v1', JSON.stringify(other));
        (window._listeners.storage || []).forEach(f => f({type: 'storage', key: 'cockpit.notices.v1'}));   // as the browser tells this tab
        noteNotices([['warn', 'Disk', 'almost full'], ['err', 'Engine', 'down']]);   // this tab saves next
        const kept = JSON.parse(localStorage.getItem('cockpit.notices.v1')).list.find(n => n.strong === 'Disk');
        report({read: kept.read, star: kept.star, n: JSON.parse(localStorage.getItem('cockpit.notices.v1')).list.length});
        """)
        self.assertEqual(r, {"read": True, "star": True, "n": 2})

    def test_its_place_in_the_rail(self):
        rail = re.findall(r'<button class="nav" data-view="([a-z]+)"', HTML)
        self.assertEqual(rail[rail.index("notifications") + 1], "library", "above Library")
        self.assertIn('<h1 id="h-notifications">Notifications</h1>', HTML)

    def test_a_notice_is_kept_read_starred_pinned_gone_and_back(self):
        r = run(self, r"""
        const dry = on => feed({config: Object.assign({}, CONFIG, {dry_run: on}), units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const items = () => [...$('nt-list').querySelectorAll('li.nt')].map(li => ({h: li.querySelector('h3').textContent,
          when: li.querySelector('.nt-when').textContent, pressed: [...li.querySelectorAll('button')].map(b => b.textContent + ':' + b.getAttribute('aria-pressed'))}));
        dry(true); await __settle();
        const first = {items: items(), badge: txt('bdg-notifications')};
        const b = f => [...$('nt-list').querySelector('li.nt').querySelectorAll('button')].find(x => x.textContent === f);
        b('Read').focus(); b('Read').click(); b('Star').click(); b('Pin').click();
        const marked = {items: items(), badge: txt('bdg-notifications'), focus: document.activeElement && document.activeElement.textContent};
        dry(false); await __settle(); const blink = items();          // absent from one state: a cockpit that restarts
        // the states go on coming (a state every 5 s for a minute: without any, the page says it lost the cockpit, a
        // notice of its own); 30 s missing is not yet gone, a minute is
        for (let i = 0; i < 6; i++){ await __advance(5000); dry(false); await __settle(); }
        const half = items();
        for (let i = 0; i < 7; i++){ await __advance(5000); dry(false); await __settle(); }
        const gone = items();
        dry(true); await __settle(); const back = {items: items(), badge: txt('bdg-notifications')};
        $('notice').click(); await __settle();
        const link = [...$('banners').querySelectorAll('button')].find(x => x.textContent === 'All notifications');
        link.click(); await __settle();
        report({first, marked, blink, half, gone, back, view: activeView});
        """)
        self.assertEqual(r["first"]["items"][0]["h"], "Dry run.")
        self.assertTrue(r["first"]["items"][0]["when"].startswith("Note, unread, first seen "), r["first"])
        self.assertTrue(r["first"]["items"][0]["when"].endswith(", still showing"))
        self.assertEqual(r["first"]["badge"], "1 unread")
        self.assertEqual(r["marked"]["items"][0]["pressed"], ["Read:true", "Star:true", "Pin:true"])
        self.assertEqual((r["marked"]["badge"], r["marked"]["focus"]), ("", "Read"), "drawn again, the list gives the focus back to Read")
        # absent from one state only (the first states of a cockpit that restarts, at every update): still showing, still
        # read (review of v1.64.0: it came back unread a moment later, the person's marks lost)
        self.assertTrue(r["blink"][0]["when"].endswith(", still showing"), r["blink"])
        self.assertNotIn("unread", r["blink"][0]["when"])
        self.assertTrue(r["half"][0]["when"].endswith(", still showing"), "missing 30 s: not yet gone (the 30 s tier)")
        self.assertIn(", gone since ", r["gone"][0]["when"])
        self.assertTrue(r["back"]["items"][0]["when"].startswith("Note, unread, pinned, starred, first seen "), "back: unread again")
        self.assertEqual(r["back"]["badge"], "1 unread")
        self.assertEqual(r["view"], "notifications")


if __name__ == "__main__":
    unittest.main()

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
        self.assertEqual([x for x in r[1]["buttons"] if x and x.startswith("Remove option")], ["Remove option 1", "Remove option 2"])
        self.assertEqual([x for x in r[1]["inputs"] if x and x.startswith("Option")],
                         ["Option 1 name", "Option 1 description", "Option 2 name", "Option 2 description"])

    def test_each_ocr_tables_csv_says_which_table(self):
        r = run(self, r"""
        OCR.page = 1;
        const f = ocrMarkdown('| a | b |\n|---|---|\n| 1 | 2 |\n\ntext\n\n<table><tr><td>3</td></tr></table>');
        report(f.filter(x => x.className === 'ocr-tablebox').map(x => x.querySelector('button').getAttribute('aria-label')));
        """)
        self.assertEqual(r, ["Download .csv of table 1, page 2", "Download .csv of table 2, page 2"])

    def test_the_seeds_dice_says_what_it_picks(self):
        self.assertIn('<button class="btn" id="vid-dice" type="button" aria-label="Pick one, a random seed">Pick one</button>', HTML)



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


if __name__ == "__main__":
    unittest.main()

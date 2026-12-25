#!/usr/bin/env python3
"""What a newer release changes, where the page says one is out (discussion #97).

The notice named two versions and a command, the Updates view a version, and what the update brought was a link in
Settings to GitHub. Held here, run in the page's own scripts: the notice, the Updates view and Settings' line say the
release's title and link its notes; the Updates view lists each release this box does not run yet with its notes,
folded behind a button that says whose they are; and those notes, which are GitHub's words on a page that starts and
stops engines, are drawn as text and nothing else. Same harness as test_page_behaviour.py."""
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pagejs  # noqa: E402
from test_page_behaviour import HELPERS, css_rules  # noqa: E402

RELEASES = "https://github.com/hasso5703/alzeo/releases"
BEHIND = "{installed: 'v1.68.0', latest: 'v1.70.0', behind: true, latest_title: 'Nano on a single box'}"
# what the page's tests answer /api/release-notes with, and the reading of the Updates view each of them needs
NEWS = r"""
const rel = (tag, body, more) => Object.assign({tag, title: 'the title of ' + tag, at: '2026-12-22T18:58:49Z', body, cut: false}, more || {});
const notes = (releases, more) => Object.assign({installed: 'v1.68.0', latest: 'v1.70.0', behind: true, releases}, more || {});
const answer = d => { __fetch = url => url === '/api/release-notes' ? __response(200, d) : new Promise(() => {}); };
const open = async d => { answer(d); showView('updates'); await __settle(); };
const items = () => [...$('upd-new').children];
const tags = e => [...new Set(e.querySelectorAll('*').map(x => x.localName))].sort();
"""
LONG = ("The first paragraph, wrapped\\nover two lines.\\n\\n- one item\\n  that goes on\\n- a second item\\n- a third\\n"
        "- a fourth\\n\\nA last paragraph.")


def run(test, body, **kw):
    return pagejs.run(test, HELPERS + NEWS + body, **kw)


class TheNoticeSaysWhatIsOut(unittest.TestCase):
    def notice(self, update=BEHIND):
        return run(self, r"""
        feed({config: CONFIG, update: %s});
        const b = [...$('banners').querySelectorAll('.banner')].find(e => /is out; this box runs/.test(e.textContent));
        const a = b && b.querySelector('a'), act = b && b.querySelector('.bacts button');
        report(b ? {strong: b.querySelector('b').textContent.trim(), text: b.querySelector('.t').textContent,
                    link: a && [a.textContent, a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel'), a.title],
                    button: act && act.textContent, cmd: !!b.querySelector('.bcmd .cmd'), box: a && a.className} : null);
        """ % update)

    def test_it_names_the_release_by_its_title_and_links_its_notes(self):
        r = self.notice()
        self.assertEqual(r["strong"], "Version v1.70.0 is out; this box runs v1.68.0.")
        self.assertTrue(r["text"].startswith("v1.70.0: Nano on a single box. The update keeps your choices"), r["text"])
        self.assertEqual(r["link"], ["The notes of v1.70.0 on GitHub", RELEASES + "/tag/v1.70.0", "_blank", "noopener",
                                     "Opens on GitHub, in a new tab"])
        self.assertEqual(r["button"], "What the update changes")
        self.assertTrue(r["cmd"], "the command that updates is still there")
        # beside a button, the link has a button's box: under a finger it is aimed at like one, and a bare link in
        # that row is 21 px high (the phone check counts every link that is not inline in a sentence)
        self.assertEqual(r["box"], "btn sm ghost")

    def test_a_release_with_no_title_is_said_as_before_with_its_link(self):
        r = self.notice("{installed: 'v1.68.0', latest: 'v1.70.0', behind: true}")
        self.assertTrue(r["text"].startswith("The update keeps your choices"), r["text"])
        self.assertEqual(r["link"][:2], ["The notes of v1.70.0 on GitHub", RELEASES + "/tag/v1.70.0"])

    def test_a_title_keeps_its_own_last_mark(self):
        r = self.notice("{installed: 'v1.68.0', latest: 'v1.70.0', behind: true, latest_title: 'Is it faster?'}")
        self.assertTrue(r["text"].startswith("v1.70.0: Is it faster? The update"), r["text"])

    def test_a_latest_that_is_no_version_makes_no_address(self):
        for latest in ("v1.70.0/../../../evil", "javascript:alert(1)", "v1.70.0?x=<script>", "//evil.example"):
            with self.subTest(latest=latest):
                r = self.notice("{installed: 'v1.68.0', latest: %r, behind: true}" % latest)
                self.assertEqual(r["link"][1], RELEASES)

    def test_no_notice_no_link_when_the_box_is_not_behind_or_an_install_runs(self):
        for update in ("{installed: 'v1.70.0', latest: 'v1.70.0', behind: false, latest_title: 'Nano'}",
                       "{installed: 'v1.68.0', latest: 'v1.70.0', behind: true, latest_title: 'Nano', install_running: {started: 1, to: 'v1.70.0'}}"):
            with self.subTest(update=update):
                self.assertIsNone(self.notice(update))

    def test_its_button_opens_updates_on_whats_new_and_reads_the_notes(self):
        r = run(self, r"""
        answer(notes([rel('v1.70.0', 'It serves Nano.')]));
        feed({config: CONFIG, update: %s});
        setNotices(true);
        [...$('banners').querySelectorAll('.bacts button')].find(b => b.textContent === 'What the update changes').click();
        await __settle();
        report({view: activeView, focus: document.activeElement && document.activeElement.id, tab: $('h-upd-new').tabIndex,
                open: $('notices').classList.contains('open'), asked: __fetches.filter(f => f.url === '/api/release-notes').length,
                drawn: items().length});
        """ % BEHIND)
        self.assertEqual(r, {"view": "updates", "focus": "h-upd-new", "tab": -1, "open": False, "asked": 1, "drawn": 1})

    def test_a_title_that_changes_is_written_in_place_and_the_button_stays(self):
        """The notices are drawn again only when one comes or goes: a button drawn again at each reading is one nobody
        presses. A title that arrives a frame after its release (or is corrected) changes the words, not the nodes."""
        r = run(self, r"""
        feed({config: CONFIG, update: {installed: 'v1.68.0', latest: 'v1.70.0', behind: true}});
        const find = () => [...$('banners').querySelectorAll('.banner')].find(e => /is out; this box runs/.test(e.textContent));
        const b = find().querySelector('.bacts button'), a = find().querySelector('a');
        feed({config: CONFIG, update: %s});
        report({same: b === find().querySelector('.bacts button') && a === find().querySelector('a'), text: find().querySelector('.t').textContent});
        """ % BEHIND)
        self.assertTrue(r["same"])
        self.assertTrue(r["text"].startswith("v1.70.0: Nano on a single box."), r["text"])


class SettingsSaysWhatIsOut(unittest.TestCase):
    def row(self, update, version="'1.68.0'"):
        return run(self, r"""
        feed({config: Object.assign({}, CONFIG, {version: %s}), update: %s});
        report({text: txt('rp-new'), links: [...$('rp-new').querySelectorAll('a')].map(a => [a.textContent, a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel')])});
        """ % (version, update))

    def test_the_release_that_is_out_comes_first_with_its_title(self):
        r = self.row(BEHIND)
        self.assertEqual(r["text"], "The notes of v1.70.0, which is out: Nano on a single box. The notes of v1.68.0, "
                                    "which this box runs. If Alzeo serves you well, a star on GitHub helps other owners find it.")
        self.assertEqual(r["links"][:2], [["The notes of v1.70.0", RELEASES + "/tag/v1.70.0", "_blank", "noopener"],
                                          ["The notes of v1.68.0", RELEASES + "/tag/v1.68.0", "_blank", "noopener"]])
        self.assertEqual(len(r["links"]), 3)

    def test_without_a_title_and_with_a_version_it_cannot_link(self):
        r = self.row("{installed: 'v1.68.0', latest: 'v1.70.0', behind: true}", "'dev'")
        self.assertEqual(r["text"], "The notes of v1.70.0, which is out. The release notes. If Alzeo serves you well, "
                                    "a star on GitHub helps other owners find it.")

    def test_a_box_that_is_not_behind_reads_as_before(self):
        for update in ("{installed: 'v1.68.0', latest: 'v1.68.0', latest_title: 'Nano'}", "{installed: 'v1.68.0', latest: null}",
                       "{installed: 'v1.68.0', checked: false}", "{}"):
            with self.subTest(update=update):
                r = self.row(update)
                self.assertEqual(len(r["links"]), 2)
                self.assertTrue(r["text"].startswith("The "), r["text"])
                self.assertNotIn("which", r["text"])

    def test_its_link_stays_the_same_node_while_the_release_is_out_and_goes_with_it(self):
        r = run(self, r"""
        const state = {config: Object.assign({}, CONFIG, {version: '1.68.0'}), update: %s};
        feed(state);
        const a = $('rp-out-notes'); let writes = 0; const set = a.setAttribute.bind(a); a.setAttribute = (...x) => { writes++; set(...x); };
        feed(state); feed(state);
        const same = a === $('rp-out-notes'), kids = $('rp-new').childNodes.length;
        feed({update: {installed: 'v1.70.0', latest: 'v1.70.0', behind: false}});
        report({same, writes, gone: !$('rp-out-notes'), kids: $('rp-new').childNodes.length === kids, text: txt('rp-new')});
        """ % BEHIND)
        self.assertEqual((r["same"], r["writes"], r["gone"], r["kids"]), (True, 0, True, True))
        self.assertTrue(r["text"].startswith("The notes of v1.68.0. If Alzeo"), r["text"])


class TheUpdatesViewSaysWhatEachReleaseChanges(unittest.TestCase):
    def test_each_release_has_its_heading_its_date_its_link_and_its_notes(self):
        r = run(self, r"""
        await open(notes([rel('v1.70.0', 'It serves Nano.'), rel('v1.69.0', 'A lane in beta.', {title: '', at: null})]));
        const read = li => ({h: li.querySelector('h3').textContent, meta: li.querySelector('p').textContent,
                             link: [...li.querySelectorAll('a')].map(a => [a.textContent, a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel')]),
                             notes: li.querySelector('.md').textContent, buttons: li.querySelectorAll('button').length});
        report({line: txt('upd-new-line'), hidden: $('upd-new').hidden, list: $('upd-new').localName, label: $('upd-new').getAttribute('aria-label'),
                all: [$('upd-new-all').textContent, $('upd-new-all').getAttribute('href')], items: items().map(read)});
        """)
        self.assertEqual(r["line"], "2 releases since v1.68.0, the newest first: what the update brings.")
        self.assertEqual((r["hidden"], r["list"]), (False, "ol"))
        self.assertIn("newest first", r["label"])
        self.assertEqual(r["all"], ["Every release on GitHub", RELEASES])
        first, second = r["items"]
        self.assertEqual(first["h"], "v1.70.0: the title of v1.70.0")
        self.assertRegex(first["meta"], r"^Published .*2026.*\. The notes of v1\.70\.0 on GitHub$")
        self.assertEqual(first["link"], [["The notes of v1.70.0 on GitHub", RELEASES + "/tag/v1.70.0", "_blank", "noopener"]])
        self.assertEqual((first["notes"], first["buttons"]), ("It serves Nano.", 0))
        self.assertEqual((second["h"], second["meta"]), ("v1.69.0", "The notes of v1.69.0 on GitHub"))

    def test_the_panels_own_links_are_never_broken_over_two_lines(self):
        """A link broken over two lines has its middle outside its own text, and the touch check then finds the finger on
        the paragraph: "Every release on GitHub" on an iPhone 15 Pro Max, with the sentence the check off gives it
        (2026-12-23). Short links of the page's own, moved whole to the next line, as Settings' What's new row has them."""
        whole = [d for sel, media, d in css_rules() if not media and "#upd-new-all" in sel and ".relnote > .muted a" in sel]
        self.assertTrue(whole and "white-space:nowrap" in whole[0].replace(" ", ""), whole)

    def test_the_versions_table_points_at_it(self):
        r = run(self, r"""
        feed({config: CONFIG, update: %s});
        report([...$('upd-table').tBodies[0].rows][0].cells[3].textContent);
        """ % BEHIND)
        self.assertIn("v1.70.0 is out: What’s new, under this table, says what it changes", r)

    def test_long_notes_fold_behind_a_button_that_says_whose_and_is_a_real_disclosure(self):
        r = run(self, r"""
        await open(notes([rel('v1.70.0', "%s"), rel('v1.69.0', "%s")]));
        const li = items()[0], b = li.querySelector('button'), rest = $(b.getAttribute('aria-controls'));
        const state = () => ({words: b.textContent, expanded: b.getAttribute('aria-expanded'), hidden: rest.hidden, rest: rest.textContent,
                              lists: [...li.querySelectorAll('ul')].map(u => u.children.length)});
        const closed = state(), head = li.querySelector('.md').textContent;
        const order = [...li.children].map(x => x === b ? 'button' : x === rest ? 'rest' : x.localName);
        b.click(); const opened = state();
        b.click(); const again = state();
        report({closed, opened, again, head, order, type: b.type, tag: b.localName, names: items().map(x => x.querySelector('button').textContent)});
        """ % (LONG, LONG))
        self.assertEqual(r["closed"], {"words": "Show the rest of v1.70.0’s notes", "expanded": "false", "hidden": True,
                                       "rest": "", "lists": [2]})
        self.assertEqual(r["head"], "The first paragraph, wrapped over two lines.one item that goes ona second item")
        self.assertEqual(r["opened"], {"words": "Hide the rest of v1.70.0’s notes", "expanded": "true", "hidden": False,
                                       "rest": "a thirda fourthA last paragraph.", "lists": [2, 2]})
        self.assertEqual((r["again"]["expanded"], r["again"]["hidden"]), ("false", True))
        # the button comes before what it opens, so a reader meets the rest right after it
        self.assertEqual(r["order"], ["h3", "p", "div", "button", "rest"])
        self.assertEqual((r["tag"], r["type"]), ("button", "button"))
        self.assertEqual(r["names"], ["Show the rest of v1.70.0’s notes", "Show the rest of v1.69.0’s notes"])

    def test_notes_read_again_keep_what_was_open_and_the_focus(self):
        r = run(self, r"""
        const one = [rel('v1.70.0', "%s")];
        await open(notes(one));
        const b = items()[0].querySelector('button'); b.click(); b.focus();
        await readNews(); await __settle();
        const same = items()[0].querySelector('button') === b;
        answer(notes([rel('v1.71.0', 'Newer.')].concat(one), {latest: 'v1.71.0'}));
        await readNews(); await __settle();
        const again = items()[1].querySelector('button');
        report({same, n: items().length, expanded: again.getAttribute('aria-expanded'), focus: document.activeElement === again,
                shown: !$(again.getAttribute('aria-controls')).hidden});
        """ % LONG)
        self.assertEqual(r, {"same": True, "n": 2, "expanded": "true", "focus": True, "shown": True})

    def test_what_the_notes_hold_is_shown_as_text_and_never_made(self):
        """The notes are GitHub's words. A tag, a script address, an image, a link with a password or to a plain http
        site: each stays the characters it is, and only an https address written whole becomes a link, its host said
        when it is not GitHub."""
        hostile = ("<script>alert(1)</script> <img src=x onerror=alert(2)> [click](javascript:alert(3)) [js](javascript:void0) "
                   "[data](data:text/html,<script>alert(4)</script>) [plain](http://plain.example/) "
                   "[pw](https://user:pw@evil.example/) ![pic](https://evil.example/t.gif) "
                   "[guide](https://github.com/hasso5703/alzeo/blob/v1.70.0/docs/x.md) [far](https://Mia-AI.net/page) "
                   "[rel](docs/x.md) **bold `code`** <iframe src=//evil.example></iframe>")
        r = run(self, r"""
        await open(notes([rel('v1.70.0', %r, {title: '<b onclick=alert(5)>T</b>'})]));
        const li = items()[0];
        report({tags: tags(li), h: li.querySelector('h3').textContent, text: li.querySelector('.md').textContent,
                links: [...li.querySelector('.md').querySelectorAll('a')].map(a => [a.textContent, a.getAttribute('href'), a.getAttribute('target'), a.getAttribute('rel'), a.title]),
                attrs: [...new Set(li.querySelectorAll('*').flatMap(x => x.attributes.map(a => a.name)))].sort(),
                bold: li.querySelector('.md b').textContent, code: li.querySelector('.md code').textContent});
        """ % hostile)
        self.assertEqual(r["tags"], ["a", "b", "code", "div", "h3", "p"])
        self.assertEqual(r["h"], "v1.70.0: <b onclick=alert(5)>T</b>")
        self.assertEqual(r["text"], "<script>alert(1)</script> <img src=x onerror=alert(2)> [click](javascript:alert(3)) js "
                                    "[data](data:text/html,<script>alert(4)</script>) plain pw pic guide far (mia-ai.net) "
                                    "rel bold code <iframe src=//evil.example></iframe>")
        self.assertEqual(r["links"], [
            ["guide", "https://github.com/hasso5703/alzeo/blob/v1.70.0/docs/x.md", "_blank", "noopener", "Opens on GitHub, in a new tab"],
            ["far", "https://Mia-AI.net/page", "_blank", "noopener", "Opens on mia-ai.net, in a new tab"]])
        # no attribute of the notes' own reaches an element: these are the ones the page sets
        self.assertEqual(r["attrs"], ["class", "data-fk", "href", "rel", "target", "title"])
        self.assertEqual((r["bold"], r["code"]), ("bold code", "code"))

    def test_only_a_whole_https_address_is_a_link(self):
        r = run(self, r"""
        report(['https://github.com/a/b', 'https://github.com', 'https://sub.example.org:8443/p?q=1#f', 'HTTPS://GitHub.com/x',
                'http://github.com/', 'https://user@github.com/', 'https://user:pw@github.com/', 'https:github.com', 'https:///x',
                'https://exa mple.org/', 'javascript:alert(1)', 'JaVaScRiPt:alert(1)', 'data:text/html,x', '//github.com/x', '/x', 'x',
                'https://github.com/x"onmouseover="y', 'https://github.com/<x>', 'https://-bad.example/', '', null, undefined,
                'vbscript:x', 'file:///etc/passwd', 'https://github.com\\@evil.example/'].map(mdHref));
        """)
        self.assertEqual(r, ["github.com", "github.com", "sub.example.org", "github.com"] + [""] * 21)

    def test_the_markdown_these_notes_are_written_with(self):
        body = ("# A heading #\\nA paragraph\\nwrapped. In 2026\\n2026. was the year.\\n\\n1. first\\n2. second\\n   goes on\\n3. third\\n4. fourth\\n\\n"
                "```\\n./install.sh --flag\\n  <b>kept</b>\\n```\\n| a | b |\\n|---|---|\\n---\\n* star item\\n+ plus item\\n\\n![a picture](https://x.example/p.png)")
        r = run(self, r"""
        const units = mdUnits("%s");
        const box = el('div'); mdDraw(box, units);
        const start = el('div'); mdDraw(start, units.slice(4));
        report({units: units.map(u => [u.k, u.n == null ? null : u.n, u.text]), drawn: [...box.children].map(x => [x.localName, x.children.length, x.className]),
                pre: box.querySelector('pre').textContent, start: start.querySelector('ol').getAttribute('start'), fold: mdFold(units),
                foldShort: mdFold([{k: 'p', text: 'x'.repeat(500)}, {k: 'p', text: 'y'}]), empty: mdUnits('').length + mdUnits(null).length});
        """ % body)
        self.assertEqual(r["units"], [["h", None, "A heading"], ["p", None, "A paragraph wrapped. In 2026 2026. was the year."],
                                      ["li", 1, "first"], ["li", 2, "second goes on"], ["li", 3, "third"], ["li", 4, "fourth"],
                                      ["pre", None, "./install.sh --flag\n  <b>kept</b>"], ["pre", None, "| a | b |\n|---|---|"],
                                      ["li", None, "star item"], ["li", None, "plus item"], ["p", None, "![a picture](https://x.example/p.png)"]])
        self.assertEqual(r["drawn"], [["h4", 0, ""], ["p", 0, ""], ["ol", 4, ""], ["pre", 0, "cmd"], ["pre", 0, "cmd"], ["ul", 2, ""], ["p", 0, ""]])
        self.assertEqual(r["pre"], "./install.sh --flag\n  <b>kept</b>")
        self.assertEqual((r["start"], r["fold"], r["foldShort"], r["empty"]), ("3", 3, 1, 0))

    def test_notes_of_any_shape_are_drawn_in_time_linear_in_their_length(self):
        """A line of notes is read in one pass. Searched again from each '[' to the line's end, 40 000 of them took 1.7 s
        (review, 2026-12-23), a heading with a run of spaces as long, and one with a U+2028 in it (a line end to
        JavaScript's '.', no line end to the notes) grew with the cube of its length: 4 000 characters, 2.8 s. These are
        40 000 characters each, the most the cockpit keeps of a release's notes, and none is lost on the way."""
        r = run(self, r"""
        const N = 40000, lines = {
          'brackets': '['.repeat(N), 'pictures': '!['.repeat(N / 2), 'unclosed links': '[a'.repeat(N / 2),
          'closed brackets': '[a]'.repeat(N / 3), 'heading and spaces': '# a' + ' '.repeat(N - 4) + 'b',
          'heading, spaces and hashes': '# a' + ' '.repeat(N / 2) + '#'.repeat(N / 2 - 4) + 'b',
          'heading and a U+2028': '#' + ' '.repeat(2000) + 'a\u2028' + 'b'.repeat(2000),
          'item and a U+2028': '-' + ' '.repeat(N / 2) + 'a\u2028' + 'b'.repeat(N / 2 - 3),
          'numbered item and a U+2028': '1.' + ' '.repeat(N / 2) + 'a\u2028' + 'b'.repeat(N / 2 - 4)};
        const took = {}, kept = {};
        for (const [k, s] of Object.entries(lines)){
          const box = el('div'), t = __wall();
          mdDraw(box, mdUnits(s));
          took[k] = __wall() - t;
          kept[k] = box.textContent.replace(/\s+/g, '') === s.replace(/^(#|-|1\.)/, '').replace(/\s+/g, '');
        }
        report({took, kept});
        """)
        self.assertEqual({k: round(ms) for k, ms in r["took"].items() if ms > 250}, {}, r["took"])
        self.assertEqual([k for k, ok in r["kept"].items() if not ok], [])

    def test_what_is_not_known_is_said_as_it_is(self):
        r = run(self, r"""
        const line = async d => { answer(d); await readNews(); await __settle(); return [txt('upd-new-line'), $('upd-new').hidden, items().length]; };
        const out = {};
        out.before = [txt('upd-new-line'), $('upd-new').hidden];
        out.off = await line({checked: false, releases: []});
        out.unknown = await line({installed: 'v1.68.0', latest: null, behind: false, releases: []});
        out.level = await line({installed: 'v1.70.0', latest: 'v1.70.0', behind: false, releases: []});
        out.one = await line(notes([rel('v1.70.0', 'x')], {installed: 'v1.69.0'}));
        out.norecord = await line(notes([rel('v1.70.0', 'x'), rel('v1.69.0', 'y')], {installed: 'before v1.36.0'}));
        out.older = await line(notes([rel('v1.70.0', 'x'), rel('v1.69.0', 'y')], {older: true}));
        out.partial = await line(notes([rel('v1.70.0', 'x')], {partial: 'no answer'}));
        out.limit = await line(notes([rel('v1.70.0', 'x')], {partial: 'limit'}));
        out.nothing = await line(notes([], {partial: 'no answer'}));
        out.bare = await line(notes([]));
        out.cut = await line(notes([rel('v1.70.0', 'short', {cut: true}), rel('v1.69.0', '')]));
        out.cutText = items().map(x => x.textContent);
        __fetch = url => url === '/api/release-notes' ? __response(500, {error: 'x'}) : new Promise(() => {});
        await readNews(); await __settle();
        out.failedAfter = [txt('upd-new-line'), items().length];
        report(out);
        """)
        self.assertEqual(r["before"], ["Read when this page opens.", True])
        self.assertEqual(r["off"], ["The update check is off (COCKPIT_UPDATE_CHECK=0): this cockpit asks GitHub nothing, and reads no release notes.", True, 0])
        self.assertEqual(r["unknown"], ["Not known: GitHub did not answer the update check. The cockpit asks again by itself.", True, 0])
        self.assertEqual(r["level"], ["Nothing newer than what this box runs: v1.70.0 is the latest release.", True, 0])
        self.assertEqual(r["one"], ["One release since v1.69.0: what the update brings.", False, 1])
        self.assertEqual(r["norecord"][0], "2 releases newer than what this box runs, the newest first: what the update brings.")
        self.assertEqual(r["older"][0], "The 2 newest releases since v1.68.0, the newest first: what the update brings. Older ones are not listed here.")
        self.assertEqual(r["partial"], ["v1.70.0 is out. Its notes are below. The list of the releases before it could not be read "
                                        "(GitHub did not answer): the cockpit asks again later.", False, 1])
        self.assertIn("(GitHub’s limit of requests for this address is reached)", r["limit"][0])
        self.assertEqual(r["nothing"], ["v1.70.0 is out. Its notes could not be read (GitHub did not answer): the cockpit asks again later.", True, 0])
        self.assertEqual(r["bare"], ["v1.70.0 is out, and GitHub gave no notes for it.", True, 0])
        self.assertIn("These notes are longer than the cockpit keeps: they go on on GitHub.", r["cutText"][0])
        self.assertIn("This release has no notes.", r["cutText"][1])
        # a read that fails leaves what was read before on the page
        self.assertEqual(r["failedAfter"][1], 2)

    LINE = r"""
    const line = async d => { answer(d); await readNews(); await __settle(); return txt('upd-new-line'); };
    """

    def test_a_list_cut_at_one_answer_of_github_says_it_holds_the_newest_only(self):
        """A box further behind than GitHub's hundred releases was told "100 releases since vX" (review, 2026-12-23)."""
        r = run(self, self.LINE + r"""
        report([await line(notes([rel('v1.70.0', 'x'), rel('v1.69.0', 'y')], {older: true})),
                await line(notes([rel('v1.70.0', 'x')], {older: true})),
                await line(notes([rel('v1.70.0', 'x'), rel('v1.69.0', 'y')], {older: true, installed: 'before v1.36.0'}))]);
        """)
        self.assertEqual(r, ["The 2 newest releases since v1.68.0, the newest first: what the update brings. "
                             "Older ones are not listed here.",
                             "The newest release since v1.68.0: what the update brings. Older ones are not listed here.",
                             "The 2 newest releases newer than what this box runs, the newest first: what the update "
                             "brings. Older ones are not listed here."])

    def test_a_box_whose_release_is_not_known_is_not_called_up_to_date(self):
        """installed.json unreadable is "unknown", which no release is newer than: the view said nothing was newer than
        what this box runs (review, 2026-12-23)."""
        r = run(self, self.LINE + r"""
        report([await line({installed: 'unknown', latest: 'v1.70.0', behind: false, releases: []}),
                await line({latest: 'v1.70.0', behind: false, releases: []}),
                await line({installed: 'v1.70.0', latest: 'v1.70.0', behind: false, releases: []})]);
        """)
        unknown = ("v1.70.0 is the latest release. Which release this box runs is not known, so whether that one is newer "
                   "is not said here.")
        self.assertEqual(r, [unknown, unknown, "Nothing newer than what this box runs: v1.70.0 is the latest release."])

    def test_before_the_checks_first_answer_it_says_none_came_yet(self):
        """The view said GitHub did not answer before anything was asked of it (review, 2026-12-23): the server says what
        the check knows (cockpit.py, release_notes: check), and the view reads again once the check's answer comes."""
        r = run(self, self.LINE + r"""
        const none = check => ({installed: 'v1.68.0', latest: null, behind: false, releases: [], check});
        const out = [await line(none('pending')), await line(none('no version')), await line(none('no answer'))];
        answer(none('pending')); showView('updates'); await __settle();
        answer(notes([rel('v1.70.0', 'x')]));
        feed({config: CONFIG, update: %s}); await __settle();
        out.push(txt('upd-new-line'));
        report(out);
        """ % BEHIND)
        self.assertEqual(r, ["Not known yet: the update check has not heard from GitHub yet. This view reads its answer as soon "
                             "as it comes.",
                             "Not known: GitHub’s latest release is tagged with no version number.",
                             "Not known: GitHub did not answer the update check. The cockpit asks again by itself.",
                             "One release since v1.68.0: what the update brings."])

    def test_on_the_edge_channel_it_says_the_update_installs_main(self):
        """get.sh installs origin/main on the edge channel: past the latest release, what main holds is in no notes
        (review, 2026-12-23)."""
        r = run(self, self.LINE + r"""
        const out = {};
        for (const channel of ['edge', 'stable', undefined]){
          feed({config: Object.assign({}, CONFIG, {channel})});
          out[String(channel)] = [await line(notes([rel('v1.70.0', 'x')])), await line(notes([rel('v1.70.0', 'x')], {partial: 'no answer'})),
                                  await line({installed: 'v1.70.0', latest: 'v1.70.0', behind: false, releases: []})];
        }
        report(out);
        """)
        main = (" This box follows main (the edge channel): its update installs main, which also holds whatever came after "
                "v1.70.0 and is in no release notes yet.")
        stable = r["stable"]
        self.assertEqual(r["edge"], [stable[0] + main, stable[1] + main, stable[2]])
        self.assertEqual(r["undefined"], stable)
        self.assertNotIn("main", " ".join(stable))

    def test_a_reading_that_fails_after_one_that_worked_says_so(self):
        """The notes read before stay on the page when a reading fails, and that they are from before is said
        (review, 2026-12-23)."""
        r = run(self, self.LINE + r"""
        const out = [await line(notes([rel('v1.70.0', 'x')]))];
        __fetch = url => url === '/api/release-notes' ? __response(500, {error: 'x'}) : new Promise(() => {});
        await readNews(); await __settle();
        out.push(txt('upd-new-line'), items().length);
        out.push(await line(notes([rel('v1.70.0', 'x')])));
        report(out);
        """)
        self.assertEqual(r, ["One release since v1.68.0: what the update brings.",
                             "One release since v1.68.0: what the update brings. The notes could not be read again from "
                             "this cockpit (HTTP 500): this is what the reading before said.", 1,
                             "One release since v1.68.0: what the update brings."])

    def test_a_first_read_that_fails_says_so(self):
        r = run(self, r"""
        __fetch = url => url === '/api/release-notes' ? __response(500, {error: 'x'}) : new Promise(() => {});
        showView('updates'); await __settle();
        report(txt('upd-new-line'));
        """)
        self.assertEqual(r, "The notes could not be read from this cockpit: HTTP 500.")

    def test_the_view_reads_when_it_opens_and_when_the_checks_answer_changes_not_at_each_frame(self):
        r = run(self, r"""
        answer(notes([rel('v1.70.0', 'x')]));
        const asked = () => __fetches.filter(f => f.url === '/api/release-notes').length, out = [];
        feed({config: CONFIG, update: %s}); await __settle(); out.push(asked());       // another view shows: nothing is read
        showView('updates'); await __settle(); out.push(asked());
        for (let i = 0; i < 5; i++) feed({config: CONFIG, update: %s});
        await __settle(); out.push(asked());
        feed({config: CONFIG, update: {installed: 'v1.68.0', latest: 'v1.71.0', behind: true}}); await __settle(); out.push(asked());
        report(out);
        """ % (BEHIND, BEHIND))
        self.assertEqual(r, [0, 1, 1, 2])

    def test_no_two_of_its_buttons_read_the_same_and_its_headings_follow(self):
        r = run(self, r"""
        await open(notes([rel('v1.70.0', "%s"), rel('v1.69.0', "%s"), rel('v1.68.1', "%s\n\n## What an update does\n\nIt runs.")]));
        items().forEach(li => li.querySelector('button').click());
        const names = [...$('view-updates').querySelectorAll('button')].map(b => b.getAttribute('aria-labelledby') ? 'labelled' + b.id : b.getAttribute('aria-label') || b.textContent.trim());
        const levels = [...$('view-updates').querySelectorAll('h1, h2, h3, h4')].map(h => [Number(h.localName[1]), h.textContent]);
        const panel = $('h-upd-new').parentElement.parentElement;
        report({names, twice: names.filter((x, i) => names.indexOf(x) !== i), panel: [...panel.querySelectorAll('h2, h3, h4')].map(h => h.localName)});
        """ % (LONG, LONG, LONG))
        self.assertEqual(r["twice"], [])
        self.assertEqual(r["panel"], ["h2", "h3", "h3", "h3", "h4"])


class ThePageMakesNoHtmlOfAString(unittest.TestCase):
    """The page's renderers write text nodes only (base.js says so at its top), and the release notes are the first text
    on it that neither the box nor its user wrote. Held for every script of the page: none hands a string to the
    browser's parser."""

    def test_no_script_of_the_page_parses_a_string_as_html(self):
        for name in pagejs.SCRIPTS:
            code = (pagejs.STATIC / name).read_text()
            code = re.sub(r"/\*.*?\*/", "", code, flags=re.S)
            code = "\n".join(ln for ln in code.splitlines() if not ln.lstrip().startswith("//"))
            for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "DOMParser", "createContextualFragment",
                         "srcdoc", "eval(", "new Function"):
                with self.subTest(script=name, sink=sink):
                    self.assertNotIn(sink, code)


if __name__ == "__main__":
    unittest.main(verbosity=2)

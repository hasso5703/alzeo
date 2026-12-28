#!/usr/bin/env python3
"""What the page says it does, and does: the promises an audit of 2026-11-30 found not kept.

Each class is one of them, reproduced before it was fixed. The page's scripts run in node on a DOM
built from the page's own markup (pagejs.py); what needs the two halves reads the other from its
source.
"""
import pathlib
import re
import sys
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[2] / 'tests'))
from layout import where  # noqa: E402  (v1.64.2: each file in its role's folder)

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pagejs  # noqa: E402
from test_page_behaviour import css_rules, run  # noqa: E402

REPO = pagejs.DASH.parent
HTML = (pagejs.STATIC / "index.html").read_text()


class ThePortsOfTheBox(unittest.TestCase):
    """PORT= and PROXY_PORT= are options of the installer: the page said :30000 and :30001 on every box, next to a
    "Connect a client" that named the real one."""

    def test_the_page_says_the_ports_the_cockpit_read(self):
        r = run(self, r"""
        feed({config: Object.assign({}, CONFIG, {ports: {engine: 31000, proxy: 31001}}), units: UNITS,
              lifecycle: life({'qwen38-sglang.service': eng('ready')}), feed: {rows: []}});
        const text = [$('view-lanes').textContent, $('view-traffic').textContent].join(' ');
        LCARDS.get('qwen38-sglang.service').stop.click();
        const stop = txt('sh-warns'); closeSheet();
        askAction('unit', {verb: 'stop', unit: PROXY_UNIT}, []);
        report({text, stop, proxy: txt('sh-lede'), empty: txt('feed-empty')});
        """)
        for said in (r["text"], r["stop"], r["proxy"], r["empty"]):
            self.assertIn(":31001", said)
        self.assertIn(":31000", r["text"])
        self.assertNotRegex(" ".join(r.values()), r"3000[01]")


class TheLoadSheetSaysItsDownload(unittest.TestCase):
    """A Load of a version this box does not have said "about 13 min in all" over 133 GB of download, its step "Verifies the
    checkpoint", and four lanes' notes named no size at all. The server knows what is here, as Library does, and the room
    on its disk: the sheet says both, before the first click."""

    SHEET = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    const plan = %s;
    __fetch = async url => String(url).startsWith('/api/load-plan') ? (window.__asked = String(url), plan ? __response(200, plan) : __response(500, {error: 'x'})) : new Promise(() => {});
    feed({config: CONFIG, units: U, machine: {mem: {}, disks: {docker: {free: 128e9, total: 1e12}}}, lanes_ready: {flash: true}, lanes_startable: {flash: true},
          lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}), 'qwen38-flash.service': eng('stopped', {target: 'flash'})})});
    askJourney('flash-nvda');
    const before = {status: txt('sh-status'), step: $('sh-journey').children[0].querySelector('.d').textContent};
    await __settle(); await __settle();
    report({before, asked: window.__asked, status: txt('sh-status'), step: $('sh-journey').children[0].querySelector('.d').textContent, warns: txt('sh-warns'),
            note: txt('sh-lede')});
    """

    def sheet(self, plan):
        return run(self, self.SHEET % plan)

    def test_before_the_server_answers_it_promises_no_time_in_all(self):
        r = self.sheet("null")
        self.assertNotIn("in all", r["before"]["status"])
        self.assertIn("what this box lacks of its checkpoint downloads first", r["before"]["status"])
        self.assertIn("downloads what this box lacks of it", r["before"]["step"])
        self.assertEqual(r["asked"], "/api/load-plan?target=flash-nvda")
        self.assertEqual((r["status"], r["step"]), (r["before"]["status"], r["before"]["step"]))      # no answer: these words stay

    def test_a_checkpoint_not_here_is_said_with_its_size_and_the_room(self):
        r = self.sheet("{target: 'flash-nvda', state: 'absent', mount: '/mnt/ssd', free: 200e9}")
        self.assertRegex(r["status"], r"^\d+ steps: about 133 GB to download first, then it answers in about .+\. Free now: 200\.0 GB on /mnt/ssd")
        self.assertIn("Downloads the checkpoint (about 133 GB)", r["step"])
        self.assertNotIn("Free some room", r["warns"])

    def test_one_begun_says_the_rest(self):
        r = self.sheet("{target: 'flash-nvda', state: 'incomplete', mount: '/mnt/ssd', free: 200e9}")
        self.assertIn("the rest of about 133 GB to download first", r["status"])
        self.assertIn("Downloads the rest of the checkpoint", r["step"])

    def test_one_here_is_said_here_and_timed(self):
        r = self.sheet("{target: 'flash-nvda', state: 'complete', mount: '/mnt/ssd', free: 2e9}")
        self.assertRegex(r["status"], r"^\d+ steps, about .+ in all$")
        self.assertIn("already on this box", r["step"])
        self.assertNotIn("Free some room", r["warns"])

    def test_a_disk_too_full_is_said_before_the_first_click(self):
        # the scripts refuse it, once the Load has begun: nothing said it before (visual audit, 2026-11-30)
        r = self.sheet("{target: 'flash-nvda', state: 'absent', mount: '/mnt/ssd', free: 2e9}")
        self.assertIn("Its checkpoint takes about 133 GB, and /mnt/ssd has 2.0 GB free", r["warns"])

    def nano_sheet(self, plan, prepare=False):
        sheet = self.SHEET.replace("flash-nvda", "mistral-5-nano").replace("lifecycle: life({", """
          lifecycle: life({[MISTRAL_5_NANO_UNIT]: eng('stopped', {
            target:'mistral-5-nano', nano:{window:'1m', budget:'dedicated', windows:{
              '1m':{tokens:1048576, compaction:1040000, memory:{dedicated:0.82}}}}}),
        """)
        if prepare:
            sheet = sheet.replace("lanes_ready: {flash: true}", "lanes_ready: {'mistral-5-nano': false}")
        return run(self, sheet % plan)

    def test_nano_load_warns_before_a_checkpoint_that_will_not_fit(self):
        r = self.nano_sheet("{target: 'mistral-5-nano', state: 'absent', mount: '/mnt/ssd', free: 48e9}")
        self.assertEqual(r["asked"], "/api/load-plan?target=mistral-5-nano")
        self.assertIn("Its checkpoint takes about 64 GB, and /mnt/ssd has 48.0 GB free", r["warns"])
        self.assertIn("about 64 GB to download first", r["status"])
        self.assertIn("64 GB of weights", r["note"])
        self.assertIn("Keeps the current startup settings", r["step"])
        self.assertNotIn("enabled at boot", r["step"])

    def test_a_budget_that_does_not_fit_keeps_its_reason_once_the_plan_is_read(self):
        """Load is off for the memory, and the time and the disk took the place of the reason a moment later (review of
        v1.71.0)."""
        room = """room: {serving: 'qwen38-sglang.service', avail_mib: 16384, mem_total_mib: 124546, keep_mib: 4096, holders: [], others: [],
          units: {'qwen38-mistral-5-nano.service': {fits: false, verdict: 'no', kind: 'share', extra_mib: 4096, need_mib: 106224,
                                                    free_after_mib: %d, short_mib: 0}}}, lanes_ready: {flash: true}"""
        plan = "{target:'mistral-5-nano', state:'absent', need_bytes:63.4e9, mount:'/mnt/ssd', free:200e9, docker_free:80e9, shared_disk:false}"
        whole = self.SHEET
        self.addCleanup(setattr, type(self), "SHEET", whole)
        said = {}
        for free in (60000, 118000):
            type(self).SHEET = whole.replace("lanes_ready: {flash: true}", room % free)
            said[free] = self.nano_sheet(plan)
        self.assertIn("Too little memory for", said[60000]["before"]["status"])
        self.assertEqual(said[60000]["status"], said[60000]["before"]["status"])
        self.assertIn("of weights to download", said[118000]["status"])

    def test_nano_load_counts_the_runtime_once_on_the_right_disk(self):
        plan = """{target:'mistral-5-nano', state:'absent', need_bytes:63.4e9,
                    mount:'/mnt/ssd', free:80e9, docker_free:80e9, shared_disk:true}"""
        self.assertIn("on the same disk", self.nano_sheet(plan, prepare=True)["warns"])
        self.assertNotIn("on the same disk", self.nano_sheet(plan)["warns"])
        split = plan.replace("shared_disk:true", "shared_disk:false")
        self.assertNotIn("on the same disk", self.nano_sheet(split, prepare=True)["warns"])
        tight = split.replace("docker_free:80e9", "docker_free:24e9")
        self.assertIn("Docker has 24.0 GB free", self.nano_sheet(tight, prepare=True)["warns"])

    def test_nano_load_counts_missing_files_after_an_interrupted_download(self):
        plan = """{target:'mistral-5-nano', state:'incomplete', need_bytes:2e9,
                    mount:'/mnt/ssd', free:1e9, docker_free:80e9, shared_disk:false}"""
        r = self.nano_sheet(plan)
        # the missing files and the Hub's download reserve, 5 % of them up to 1 GB, as install-mistral-5-nano.sh
        # (nano_disk_room) counts them before it fetches
        self.assertIn("Nano needs 2.1 GB for weights and the download reserve", r["warns"])
        self.assertIn("2.0 GB", r["step"])
        self.assertIn("Keeps the current startup settings", r["step"])
        self.assertNotIn("Nano needs", self.nano_sheet(plan.replace("free:1e9", "free:3e9"))["warns"])
        # room for the files alone is not room for the download: the reserve counts
        self.assertIn("Nano needs 2.1 GB", self.nano_sheet(plan.replace("free:1e9", "free:2.05e9"))["warns"])

    def test_nano_bad_index_is_not_reported_as_a_missing_download(self):
        plan = "{target:'mistral-5-nano', state:'incomplete', need_bytes:0, mount:'/', free:10e9}"
        r = self.nano_sheet(plan)
        self.assertIn("index looks incomplete", r["warns"])
        self.assertIn("verify files first", r["status"])

    def test_a_missing_nano_profile_cannot_fall_back_to_switching_the_boot_lane(self):
        r = run(self, """
          feed({config: CONFIG, units: UNITS, lifecycle: life({
            [MISTRAL_5_NANO_UNIT]: eng('stopped', {target:'mistral-5-nano'})})});
          askJourney('mistral-5-nano');
          report({closed: $('scrim').hidden, steps: SHEET && SHEET.steps});
        """)
        self.assertTrue(r["closed"])
        self.assertFalse(r.get("steps"))

    def test_nano_size_survives_a_reworded_note(self):
        r = run(self, "TARGET_NOTE['mistral-5-nano'] = 'Nano'; report(targetGB('mistral-5-nano'));")
        self.assertEqual(r, 64)

    def test_every_version_names_what_its_first_switch_downloads(self):
        r = run(self, "report(Object.fromEntries(Object.values(LANE_TARGETS).flat().map(t => [t, targetGB(t)])));")
        self.assertEqual([t for t, gb in r.items() if not gb], [], "no size in the note")
        # the sizes the installers ask room for, where they name one in GB (the Flash-Next FP4-Local's is rounded up)
        for script, var, target in (("install-kolibri.sh", "KOLIBRI_FP8_GB", "kolibri"), ("install-kolibri.sh", "KOLIBRI_NVFP4_GB", "kolibri-nvfp4"),
                                    ("install-nemotron.sh", "NEMOTRON_BOLT_GB", "nemotron"), ("install-nemotron-super.sh", "NEMOTRON_SUPER_GB", "nemotron-super"),
                                    ("install-ornith-122b.sh", "ORNITH_122B_GB", "ornith-122b"), ("install-flash-unsloth.sh", "FLASH_UNSLOTH_GB", "flash-unsloth"),
                                    ("install-flash-unsloth.sh", "FLASH_UNSLOTH_IQ3_GB", "flash-unsloth-iq3"), ("install-transcribe.sh", "TRANSCRIBE_GB", "transcribe"),
                                    ("install-lfm25.sh", "LFM25_GB", "lfm25"), ("install-lfm3.sh", "LFM3_GB", "lfm3"), ("install-inkling.sh", "INKLING_GB", "inkling"),
                                    ("install-ocr.sh", "OCR_GB", "ocr"), ("install-deepseek-v41.sh", "DEEPSEEK_V41_GB", "deepseek-v41"),
                                    ("install-mistral-5-nano.sh", "MISTRAL_5_NANO_GB", "mistral-5-nano"),
                                    ("install-muse-glimmer.sh", "MUSE_GB", "muse-glimmer")):
            m = re.search(rf'^{var}="(\d+)"', (REPO / where(script)).read_text(), re.M)
            self.assertEqual(r[target], int(m.group(1)), target)


class DecideLoadsTheVersionItsLaneIsSetTo(unittest.TestCase):
    """The note's button loaded Qwen3.8 Flash-Next's default version on every box: one whose flash lane is on another version
    had its boot pointed elsewhere and 136 GB downloaded, under a button that named neither."""

    BODY = r"""
    const U = JSON.parse(JSON.stringify(UNITS)); %s
    __fetch = async url => url === '/api/systemone' ? __response(200, {available: false, reason: 'no text lane is serving'}) : new Promise(() => {});
    feed({config: CONFIG, units: U, lifecycle: life(%s)});
    showView('decide'); await __settle();
    report($('s1-note').querySelector('button').textContent);
    """

    def test_the_flash_lanes_own_version(self):
        r = run(self, self.BODY % ("", "{'qwen38-flash.service': eng('stopped', {target: 'flash-uncensored'}), 'qwen38-sglang.service': eng('stopped')}"))
        self.assertEqual(r, "Load Qwen3.8 Flash-Next abliterated NVFP4 · dealignai")

    def test_the_27b_on_a_box_without_the_flash_lane(self):
        r = run(self, self.BODY % ("U.units['qwen38-flash.service'] = {active: 'inactive', enabled: ''};", "{'qwen38-sglang.service': eng('stopped', {target: 'fp8'})}"))
        self.assertEqual(r, "Load Qwen3.8 27B FP8 · Qwen")


class LogsWithNothingServing(unittest.TestCase):
    """With nothing serving, Logs opened on the 27B's container, which is gone with its lane: docker's own error in red, on
    the first screen of whoever wanted to know why their lane was down."""

    BODY = r"""
    const U = JSON.parse(JSON.stringify(UNITS)); U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    const asked = [];
    __fetch = async url => { asked.push(String(url)); return String(url) === '/api/logs/qwen38-sglang' ? __response(200, {lines: ['Error response from daemon: No such container: qwen38-sglang']}) : __response(200, {lines: ['a line', 'error: another']}); };
    const L = life({'qwen38-sglang.service': eng('stopped'), 'qwen38-inkling.service': eng('stopped'), 'qwen38-flash.service': eng('stopped')},
                   {events: [{ts: 1, kind: 'state', msg: 'qwen38-flash ready \u2192 stopping'}, {ts: 2, kind: 'state', msg: 'qwen38-inkling stopping \u2192 stopped'}, {ts: 3, kind: 'job', msg: 'stop qwen38-flash: done'}]});
    """

    def test_it_opens_on_the_journal_of_the_lane_that_stopped_last(self):
        r = run(self, self.BODY + r"""
        feed({config: CONFIG, units: U, lifecycle: L});
        showView('logs'); await __settle();
        report({src: $('log-src').value, asked, view: txt('log-view')});
        """)
        self.assertEqual((r["src"], r["asked"]), ("qwen38-inkling.service", ["/api/logs/qwen38-inkling.service"]))
        self.assertIn("a line", r["view"])

    def test_a_container_gone_with_its_lane_is_said_in_words_and_not_in_red(self):
        r = run(self, self.BODY + r"""
        feed({config: CONFIG, units: U, lifecycle: L});
        showView('logs'); await __settle();
        $('log-src').value = 'qwen38-sglang'; await tailLog(); await __settle();
        const gone = {text: txt('log-view'), red: $('log-view').querySelectorAll('.l-err').length};
        $('log-src').value = 'qwen38-sglang.service'; await tailLog(); await __settle();
        report({gone, red: $('log-view').querySelectorAll('.l-err').length});
        """)
        self.assertEqual(r["gone"]["red"], 0)
        self.assertNotIn("Error response", r["gone"]["text"])
        self.assertIn("Qwen3.8 27B is not running, and its container went with it. Its last lines are in its journal", r["gone"]["text"])
        self.assertEqual(r["red"], 1)      # an error of the journal's own stays red

    def test_opened_before_the_first_state_it_picks_its_source_again(self):
        r = run(self, self.BODY + r"""
        showView('logs'); await __settle();
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'}), 'qwen38-sglang.service': eng('stopped')})});
        await __settle();
        const at = $('log-src').value;
        feed({lifecycle: L}); await __settle();
        report({at, later: $('log-src').value, n: asked.length});
        """)
        self.assertEqual((r["at"], r["later"], r["n"]), ("qwen38-flash", "qwen38-flash", 2))


class TheLaneTheBoxStarts(unittest.TestCase):
    """Which lane starts with the box was a step of a Load, which stops the lane that serves, and no lane at all could not
    be chosen: the capsule said "no lane starts at boot; load one from Lanes" and the card "manual start", with no verb.
    Then its verb was a button under More: out of sight on every card, and out of a screen reader's reach, on a page whose
    every Load gives the boot to the lane it loads (2026-12-17: a lane taken out of the boot by hand, twice). It is a
    switch on the card, in sight, that says whether the lane starts with the box and changes it."""

    BODY = r"""
    feed({config: CONFIG, units: UNITS, lanes_ready: {flash: %s}, lanes_startable: {flash: %s},
          lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}), 'qwen38-flash.service': eng('stopped', {target: 'flash-nvda'})})});
    const FC = LCARDS.get('qwen38-flash.service'), SC = LCARDS.get('qwen38-sglang.service'), F1 = FC.atBoot, S1 = SC.atBoot;
    // a click as the browser gives it (fakedom ticks the box first, and gives it back its state when the page kept it):
    // whether the page kept the box as it was
    const press = b => { const was = b.checked; b.click(); return b.checked === was; };
    const keys = dl => [...dl.children].filter(n => n.localName === 'dt').map(n => n.textContent);
    """

    def test_each_card_has_a_switch_in_sight_that_says_whether_its_lane_starts_with_the_box(self):
        r = run(self, self.BODY % ("true", "true") + r"""
        report({control: [S1.localName, S1.type, SC.bootRow.localName, SC.bootRow.className], on: [S1.checked, F1.checked],
                label: [SC.bootRow.textContent.trim(), FC.bootRow.textContent.trim()], names: [S1.getAttribute('aria-label'), F1.getAttribute('aria-label')],
                shown: [SC.bootRow.hidden, FC.bootRow.hidden], under_more: SC.rest.contains(SC.bootRow), in_card: SC.root.contains(SC.bootRow),
                facts: keys(SC.main)});
        """)
        self.assertEqual(r["control"], ["input", "checkbox", "label", "switch l-boot"])
        self.assertEqual(r["on"], [True, False], "the 27B starts with the box, the flash lane does not")
        self.assertEqual(r["label"], ["Start at boot", "Start at boot"], "one name whatever its state: the state is the switch's")
        self.assertEqual(r["names"], ["Start at boot: Qwen3.8 27B", "Start at boot: Qwen3.8 Flash-Next"])
        self.assertEqual((r["shown"], r["under_more"], r["in_card"]), ([False, False], False, True))
        # the fact it replaces is not said twice in sight
        self.assertEqual(r["facts"], ["Engine", "Boot takes"])
        # and no rule puts it away on a card that is not open, as one did
        away = [(s, m) for s, m, d in css_rules() if ".l-boot" in s and "display:none" in d.replace(" ", "")]
        self.assertEqual(away, [])

    def test_another_lane_is_made_the_boot_lane_by_the_switch_alone(self):
        r = run(self, self.BODY % ("true", "true") + r"""
        const kept = press(F1);
        report({kept, on: F1.checked, cmd: txt('sh-cmd'), title: txt('sh-title'), steps: !$('sh-journey').hidden, warns: txt('sh-warns'), boot: txt('sh-lede')});
        """)
        self.assertEqual((r["kept"], r["on"]), (True, False), "it says the box as it is until the box changes")
        # the switch up to the boot and no further: it pointed opencode at the boot lane while another served, and
        # restarted its web server, under a sheet that said it never restarted anything (code review, 2026-12-23)
        self.assertEqual((r["cmd"], r["steps"]), ("bash switch-model.sh flash-nvda --boot-only", False))
        self.assertIn("goes on serving until the next boot", r["warns"])
        # one lane at most starts with the box: the one that loses the boot is named before the click
        self.assertIn("Qwen3.8 27B no longer starts at boot: the box starts one lane at most.", r["warns"])
        self.assertIn("It stops there: no engine starts or stops, no service restarts, and opencode, the Agent and the other "
                      "clients keep the model of the lane that serves now. After the next boot they still name it: Settings says so, "
                      "under OpenCode.", r["boot"])
        self.assertNotIn("opencode's default model", r["boot"])

    def test_the_boot_goes_to_the_version_its_unit_is_set_to_whatever_the_card_picks(self):
        # the card's versions are its Load's: Start at boot took the one picked there, maybe never loaded, and its switch
        # pointed the lane's unit at it while it moved the boot (code review, 2026-12-23). The boot moves to the lane as its
        # unit is, and the sheet names that version
        r = run(self, self.BODY % ("true", "true") + r"""
        FC.opts.find(b => b.dataset.target === 'flash').click();
        const picked = FC.target;
        press(F1);
        report({picked, cmd: txt('sh-cmd'), title: txt('sh-title'), name: TARGET_NAME['flash-nvda']});
        """)
        self.assertEqual(r["picked"], "flash")
        self.assertEqual(r["cmd"], "bash switch-model.sh flash-nvda --boot-only")
        self.assertEqual(r["title"], f"Point the boot at {r['name']}")

    def test_the_boot_lane_can_be_no_lane(self):
        r = run(self, self.BODY % ("true", "true") + r"""
        const kept = press(S1);
        report({kept, on: S1.checked, cmd: txt('sh-cmd'), title: txt('sh-title'), lede: txt('sh-lede'), verb: $('sh-go').textContent});
        """)
        self.assertEqual((r["kept"], r["on"]), (True, True))
        self.assertEqual(r["cmd"], "sudo -n /usr/bin/systemctl disable qwen38-sglang.service")
        self.assertEqual(r["title"], "No longer start Qwen3.8 27B with the box")
        self.assertIn("no lane serves until one is loaded", r["lede"])
        self.assertIn("A Load gives the boot back to the lane it loads (Mistral 5 Nano's asks first).", r["lede"])

    def test_a_lane_not_prepared_offers_its_load_and_not_this(self):
        for ready, startable in (("false", "true"), ("true", "false")):
            r = run(self, self.BODY % (ready, startable) + "report({f: FC.bootRow.hidden, s: SC.bootRow.hidden, facts: keys(FC.main)});")
            self.assertEqual((r["f"], r["s"]), (True, False), (ready, startable))
            self.assertEqual(r["facts"], ["Engine", "Boot takes", "At boot"], "what it does at boot is still said")

    def test_a_lane_beside_starts_with_the_box_or_not_by_its_own_switch(self):
        r = run(self, r"""
        const U = JSON.parse(JSON.stringify(UNITS)); U.units['qwen38-ocr.service'].enabled = 'enabled';
        feed({config: CONFIG, units: U, lanes_ready: {}, lanes_startable: {}, lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'})})});
        const O = LCARDS.get('qwen38-ocr.service'), E = LCARDS.get('qwen38-embed.service');
        const said = {label: [O.bootRow.textContent.trim(), O.atBoot.getAttribute('aria-label')], on: [O.atBoot.checked, E.atBoot.checked]};
        O.atBoot.click(); const off = txt('sh-cmd'); closeSheet();
        E.atBoot.click();
        report({said, off, on: txt('sh-cmd'), warns: txt('sh-warns'), after: [O.atBoot.checked, E.atBoot.checked]});
        """)
        self.assertEqual(r["said"], {"label": ["Start with the box", "Start with the box: OvisOCR3"], "on": [True, False]})
        self.assertEqual(r["after"], [True, False], "each says the box as it is after a press: systemd has changed nothing yet")
        self.assertEqual(r["off"], "sudo -n /usr/bin/systemctl disable qwen38-ocr.service")
        self.assertEqual(r["on"], "sudo -n /usr/bin/systemctl enable qwen38-embed.service")
        self.assertEqual(r["warns"], "", "a lane beside takes the boot from none")

    def test_a_lane_that_never_runs_beside_nano_is_not_given_the_boot_beside_it(self):
        # switch-model.sh takes OvisOCR3 and Clipstral off the boot when Nano gets it: left there, they failed after it at
        # every boot. The page offered to put them back
        r = run(self, r"""
        const U = JSON.parse(JSON.stringify(UNITS)), N = 'qwen38-mistral-5-nano.service';
        U.units['qwen38-sglang.service'].enabled = 'disabled'; U.units[N].enabled = 'enabled'; U.units['qwen38-clipstral.service'].enabled = 'enabled';
        feed({config: CONFIG, units: U, lifecycle: life({[N]: eng('ready', {target: 'mistral-5-nano'})})});
        const of = u => { const c = LCARDS.get(u); return [c.atBoot.checked, c.atBoot.disabled, c.atBoot.title]; };
        report({ocr: of('qwen38-ocr.service'), clipstral: of('qwen38-clipstral.service'), embed: of('qwen38-embed.service')});
        """)
        self.assertEqual(r["ocr"], [False, True, "OvisOCR3 never runs beside Mistral 5 Nano, the boot lane: it would fail after it at every boot."])
        self.assertEqual(r["clipstral"], [True, False, ""], "one that is there can always be taken off")
        self.assertEqual(r["embed"], [False, False, ""], "the embeddings lane runs beside every lane")

    def test_the_servers_command_is_one_its_sudoers_already_allow_for_every_lane(self):
        lines = (pagejs.DASH / "sudoers-cockpit.template").read_text().splitlines()
        units = re.search(r"^ENGINE_UNITS = \((.*?)\)", (pagejs.DASH / "lifecycle.py").read_text(), re.M | re.S).group(1)
        for unit in re.findall(r'"([^"]+)"', units):
            self.assertIn(f"__USER__ ALL=(root) NOPASSWD: /usr/bin/systemctl disable {unit}", lines)


class AClickTicksABoxAsABrowserDoes(unittest.TestCase):
    """fakedom gave a click to a checkbox's listeners and never ticked it: a switch read after a click said what it was
    before, whatever the page did, and the tests of the boot's switches, which the page keeps as the box is by
    preventDefault, proved nothing of their state (code review, 2026-12-23). It ticks the box before the listeners, and
    gives it back its state after them when one called preventDefault, as a browser does."""

    def test_a_box_is_ticked_by_a_click_and_given_back_when_its_page_keeps_it(self):
        r = run(self, r"""
        const free = el('input'); free.type = 'checkbox';
        free.click(); const once = free.checked; free.click();
        const kept = el('input'); kept.type = 'checkbox'; kept.checked = true;
        let seen = null; kept.addEventListener('click', ev => { seen = kept.checked; ev.preventDefault(); });
        kept.click();
        const off = el('input'); off.type = 'checkbox'; off.disabled = true; off.click();
        report({once, twice: free.checked, seen, after: kept.checked, off: off.checked});
        """)
        self.assertEqual(r, {"once": True, "twice": False, "seen": False, "after": True, "off": False})


class WhatStartsWithTheBoxOnNow(unittest.TestCase):
    """Now said "starts at boot" or "manual start" on each lane's bay, in words a screen reader was not given (a bay's
    name is its lane, its state and its verb), and changed neither: the lane the box starts was chosen in Lanes, under
    More. One panel under the lanes says it and changes it: the lanes of the GPU's turn as one choice, one at most, or none; and a switch
    for each lane beside, which start with the box or not each on its own."""

    BODY = r"""
    const U = JSON.parse(JSON.stringify(UNITS)), SG = 'qwen38-sglang.service', FL = 'qwen38-flash.service', KO = 'qwen38-kolibri.service';
    U.units[KO].enabled = '';                                    // not installed
    const put = (extra) => feed(Object.assign({config: CONFIG, units: U, lanes_ready: {'flash-local': false}, lanes_startable: {inkling: false},
          lifecycle: life({[SG]: eng('ready', {target: 'stock'}), [FL]: eng('stopped', {target: 'flash-nvda'})})}, extra || {}));
    const radios = () => [...$('boot-pick').querySelectorAll('[role="radio"]')];
    const of = name => radios().find(b => b.textContent === name);
    const lit = () => radios().filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.textContent);
    """

    def test_the_panel_is_in_the_page_with_a_group_that_has_a_name(self):
        self.assertIn('<section class="panel" data-src="units,speech" id="now-boot">', HTML)
        self.assertIn('<div class="pick" role="radiogroup" aria-labelledby="boot-label" id="boot-pick"></div>', HTML)
        self.assertIn('<p class="pick-label" id="boot-label">The lane this box starts, one at most</p>', HTML)
        self.assertIn('<div class="boot-sides" role="group" aria-labelledby="boot-sides-label" id="boot-sides"></div>', HTML)
        # under the lanes it chooses among, before the column beside them; and after them where the view is one column
        self.assertLess(HTML.index('id="rack"'), HTML.index('id="now-boot"'))
        self.assertLess(HTML.index('id="now-boot"'), HTML.index('class="now-side"'))
        narrow = {s: d.replace(" ", "") for s, m, d in css_rules() if any("max-width:1240px" in c.replace(" ", "") for c in m)}
        self.assertIn("order:2", narrow[".rack"])
        self.assertIn("order:3", narrow["#now-boot"])

    def test_the_last_row_of_its_choices_is_filled_whatever_their_number(self):
        # how many lanes can take the boot is the box's, from none to twenty: in columns of one width, ten choices in rows
        # of four left the last two squeezed to one side, and five the last one alone (the rule of every row of choices,
        # mobile-check.mjs). The choices of a row share its width instead, the last row's too.
        rules = {s: d.replace(" ", "") for s, m, d in css_rules() if not m}
        self.assertIn("display:flex", rules["#boot-pick"])
        self.assertIn("flex:11240px", rules["#boot-pick .opt"])

    def test_it_says_the_lane_the_box_starts_among_those_that_can_and_none(self):
        r = run(self, self.BODY + r"""
        put(); showView('now'); await __settle();
        const rs = radios();
        report({names: rs.map(b => b.textContent), lit: lit(), stops: rs.filter(b => b.tabIndex === 0).map(b => b.textContent),
                tags: [...new Set(rs.map(b => b.localName + ':' + b.type))], line: txt('boot-line'), takes: readyIn(SG)});
        """)
        self.assertEqual(r["names"][:2], ["No lane", "Mistral 5 Nano"], "none first, then the lanes in the rack's order")
        self.assertEqual(len(r["names"]), 1 + 21 - 3, "every lane of the GPU's turn but the three that cannot take the boot here")
        for out in ("Kolibri-1", "Qwen3.8 Flash-Next FP4-Local", "Inkling 2 Mini", "OvisOCR3", "pplx-embed v1 0.6B"):
            self.assertNotIn(out, r["names"])   # not installed, not built, not startable; and the lanes beside are no choice of it
        self.assertEqual((r["lit"], r["stops"]), (["Qwen3.8 27B"], ["Qwen3.8 27B"]), "one Tab stop, on the choice")
        self.assertEqual(r["tags"], ["button:button"])
        # how long its start takes, as its card says it (this box's own starts, else the reference box's)
        self.assertEqual((r["line"], r["takes"]), ("Qwen3.8 27B starts with the box, and answers about 9 min 00 after it.", "about 9 min 00"))

    def test_another_lane_is_given_the_boot_by_its_switch_alone_and_the_one_that_loses_it_is_named(self):
        r = run(self, self.BODY + r"""
        put(); showView('now'); await __settle();
        of('Qwen3.8 Flash-Next').click();
        const flash = {cmd: txt('sh-cmd'), warns: txt('sh-warns'), lit: lit()}; closeSheet();
        of('Mistral 5 Nano').click();
        const nano = txt('sh-cmd'); closeSheet();
        of('Qwen3.8 27B').click();
        report({flash, nano, same: $('scrim').hidden});
        """)
        # the version its unit is set to: the boot moves, the checkpoint does not change
        self.assertEqual(r["flash"]["cmd"], "bash switch-model.sh flash-nvda --boot-only")
        self.assertIn("Qwen3.8 27B no longer starts at boot: the box starts one lane at most.", r["flash"]["warns"])
        self.assertIn("Nothing stops: Qwen3.8 27B NVFP4 · RadixArk goes on serving until the next boot, or a Load.", r["flash"]["warns"])
        self.assertEqual(r["flash"]["lit"], ["Qwen3.8 27B"], "the choice says the box as it is until the box changes")
        self.assertEqual(r["nano"], "bash switch-model.sh mistral-5-nano --nano-boot-only")
        self.assertTrue(r["same"], "the lane that has the boot asks nothing")

    def test_no_lane_is_a_choice_and_a_state(self):
        r = run(self, self.BODY + r"""
        put(); showView('now'); await __settle();
        of('No lane').click();
        const off = {cmd: txt('sh-cmd'), title: txt('sh-title')}; closeSheet();
        U.units[SG].enabled = 'disabled'; put(); await __settle();
        const none = {lit: lit(), line: txt('boot-line')};
        of('No lane').click();
        report({off, none, same: $('scrim').hidden});
        """)
        self.assertEqual(r["off"], {"cmd": "sudo -n /usr/bin/systemctl disable qwen38-sglang.service", "title": "No longer start Qwen3.8 27B with the box"})
        # and how long it stays so: a Load gives the boot to the lane it loads, which the line did not say (code review,
        # 2026-12-23)
        self.assertEqual(r["none"], {"lit": ["No lane"], "line": "No lane starts with the box: after a boot none serves until one is loaded here, "
                                                                  "or started on the box. A Load gives the boot back to the lane it loads (Mistral 5 Nano's asks first)."})
        self.assertTrue(r["same"])

    def test_a_boot_lane_that_cannot_start_is_not_said_to_start(self):
        # "Qwen3.8 27B starts with the box, and answers ... after it" was said of a lane a file of which was missing, or its
        # runtime: its unit fails at every boot until its Load brings them back (code review, 2026-12-23)
        r = run(self, self.BODY + r"""
        const said = async extra => { put(extra); await __settle(); return [txt('boot-line'), $('boot-line').classList.contains('warn-t'), lit()]; };
        showView('now');
        const file = await said({lanes_startable: {'27b': false}}), runtime = await said({lanes_ready: {'27b': false}}), whole = await said();
        // the flash lane on a GPU outside its ATS addressing mode (issue #54): its start fails, said by the lifecycle
        U.units[SG].enabled = 'disabled'; U.units[FL].enabled = 'enabled';
        const gpu = await said({lifecycle: life({[SG]: eng('ready', {target: 'stock'}), [FL]: eng('failed', {target: 'flash-nvda', cannot: 'its addressing mode is not ATS'})})});
        report({file, runtime, whole, gpu});
        """)
        self.assertEqual(r["file"], ["Qwen3.8 27B is set to start with the box, and cannot start as it is installed: a file it reads is "
                                     "missing, which its Load brings back.", True, ["Qwen3.8 27B"]])
        self.assertEqual(r["runtime"], ["Qwen3.8 27B is set to start with the box, and cannot start as it is installed: its runtime is "
                                        "not built, which its Load does.", True, ["Qwen3.8 27B"]])
        self.assertEqual(r["whole"][:2], ["Qwen3.8 27B starts with the box, and answers about 9 min 00 after it.", False])
        self.assertEqual(r["gpu"], ["Qwen3.8 Flash-Next is set to start with the box, and this GPU cannot start it: its addressing mode "
                                    "is not ATS.", True, ["Qwen3.8 Flash-Next"]])

    def test_the_arrows_move_over_the_choices_and_ask_nothing(self):
        # a change of what the box starts asks first: the arrows of a radio group would have asked at each press
        r = run(self, self.BODY + r"""
        put(); showView('now'); await __settle();
        const rs = radios(), at = rs.indexOf(of('Qwen3.8 27B')); rs[at].focus();
        const key = k => $('boot-pick').dispatchEvent({type: 'keydown', key: k, preventDefault(){}});
        key('ArrowDown'); const down = document.activeElement === rs[at + 1];
        key('ArrowUp'); key('ArrowUp'); const up = document.activeElement === rs[at - 1];
        report({down, up, asked: !$('scrim').hidden, lit: lit()});
        """)
        self.assertEqual(r, {"down": True, "up": True, "asked": False, "lit": ["Qwen3.8 27B"]})

    def test_the_tab_stop_follows_the_focus_the_arrows_moved_through_every_frame(self):
        # the arrows moved the focus and left the group's one Tab stop on the choice lit, and every frame put it back there:
        # Tab and Shift+Tab then left the group from a choice the focus was not on (code review, 2026-12-23; the GPU
        # clock's caps, ops.js, keep theirs on the cap lit the same way)
        r = run(self, self.BODY + r"""
        put(); showView('now'); await __settle();
        const rs = radios(), at = rs.indexOf(of('Qwen3.8 27B')); rs[at].focus();
        const stops = () => radios().filter(b => b.tabIndex === 0).map(b => b.textContent);
        $('boot-pick').dispatchEvent({type: 'keydown', key: 'ArrowDown', preventDefault(){}});
        const moved = {focus: document.activeElement.textContent, stops: stops()};
        put(); await __settle();
        const frame = {focus: document.activeElement.textContent, stops: stops()};
        $('sh-cancel').focus(); put(); await __settle();
        report({next: rs[at + 1].textContent, moved, frame, left: stops()});
        """)
        self.assertEqual(r["moved"], {"focus": r["next"], "stops": [r["next"]]})
        self.assertEqual(r["frame"], {"focus": r["next"], "stops": [r["next"]]}, "a frame leaves the stop where the focus is")
        self.assertEqual(r["left"], ["Qwen3.8 27B"], "once the focus has left the group, its stop is the choice lit again")

    def test_a_systemd_that_did_not_answer_is_no_choice_of_none(self):
        r = run(self, self.BODY + r"""
        Object.values(U.units).forEach(u => { u.enabled = '?'; }); put(); showView('now'); await __settle();
        report({names: radios().map(b => b.textContent), lit: lit(), off: radios().map(b => b.disabled), line: txt('boot-line')});
        """)
        self.assertEqual((r["names"], r["lit"], r["off"]), (["No lane"], [], [True]))
        self.assertEqual(r["line"], "systemd did not say which lane starts with the box.")

    def test_before_the_first_state_it_claims_nothing(self):
        # a page just opened has read nothing yet: it said that systemd had not answered
        r = run(self, self.BODY + r"""
        feed({config: CONFIG}); showView('now'); await __settle();
        const first = {line: txt('boot-line'), why: radios().map(b => b.title), off: radios().map(b => b.disabled)};
        put(); await __settle();
        report({first, then: txt('boot-line')});
        """)
        self.assertEqual(r["first"], {"line": "", "why": [""], "off": [True]})
        self.assertTrue(r["then"].startswith("Qwen3.8 27B starts with the box"))

    def test_the_group_keeps_a_tab_stop_on_a_choice_that_can_be_pressed(self):
        # systemd answered for some lanes and not for all: No lane, which has nothing to take the boot from, is off, and it
        # held the group's one Tab stop, so the keyboard reached none of the lanes that can take the boot
        r = run(self, self.BODY + r"""
        U.units[SG].enabled = 'disabled'; U.units['qwen38-video.service'].enabled = '?'; put(); showView('now'); await __settle();
        const rs = radios(), stops = rs.filter(b => b.tabIndex === 0);
        report({none: [rs[0].textContent, rs[0].disabled], stops: stops.map(b => [b.textContent, b.disabled]), lit: lit()});
        """)
        self.assertEqual(r, {"none": ["No lane", True], "stops": [["Mistral 5 Nano", False]], "lit": []})

    def test_two_lanes_left_at_boot_are_said_and_either_choice_settles_it(self):
        r = run(self, self.BODY + r"""
        U.units[FL].enabled = 'enabled'; put(); showView('now'); await __settle();
        const said = {lit: lit(), line: txt('boot-line'), warn: $('boot-line').classList.contains('warn-t')};
        of('Qwen3.8 27B').click(); const keep = {cmd: txt('sh-cmd'), warns: txt('sh-warns')}; closeSheet();
        of('No lane').click();
        report({said, keep, none: txt('sh-cmd')});
        """)
        self.assertEqual(r["said"]["lit"], [], "neither is the one lane the box starts")
        self.assertEqual(r["said"]["line"], "Qwen3.8 Flash-Next and Qwen3.8 27B are both set to start with the box, which starts one lane at most: "
                                            "choose the one to keep, or No lane, which takes them off one at a time.")
        self.assertTrue(r["said"]["warn"])
        self.assertEqual(r["keep"]["cmd"], "bash switch-model.sh stock --boot-only")
        self.assertIn("Qwen3.8 Flash-Next no longer starts at boot: the box starts one lane at most.", r["keep"]["warns"])
        self.assertEqual(r["none"], "sudo -n /usr/bin/systemctl disable qwen38-flash.service")

    def test_each_lane_beside_has_its_switch_and_speech_too(self):
        r = run(self, self.BODY + r"""
        U.units['qwen38-ocr.service'].enabled = 'enabled';
        const speech = {installed: true, active: 'inactive', boot: false, host: '127.0.0.1', port: 30024};
        put({lanes_ready: {'flash-local': false, clipstral: false}, speech}); showView('now'); await __settle();
        const box = $('boot-sides'), rows = () => [...box.querySelectorAll('label.switch')].map(l => { const i = l.querySelector('input');
          return [l.textContent.trim(), i.type, i.getAttribute('aria-label'), i.checked]; });
        const first = rows(), input = n => [...box.querySelectorAll('input')].find(i => i.getAttribute('aria-label').endsWith(': ' + n));
        // pressed as a browser presses it (fakedom ticks the box first): each stays as the box is until systemd has changed
        input('OvisOCR3').click(); const ocr = {cmd: txt('sh-cmd'), on: input('OvisOCR3').checked}; closeSheet();
        input('pplx-embed v1 0.6B').click(); const embed = txt('sh-cmd'), embedOn = input('pplx-embed v1 0.6B').checked; closeSheet();
        input('Speech').click(); const sp = txt('sh-cmd'), spOn = input('Speech').checked; closeSheet();
        put({lanes_ready: {'flash-local': false, clipstral: false}, speech: Object.assign({}, speech, {installed: false})}); await __settle();
        report({first, ocr, embed, sp, on: [embedOn, spOn], label: txt('boot-sides-label'), later: rows().map(r => r[0]), hidden: $('boot-sides').hidden});
        """)
        self.assertEqual(r["first"], [["pplx-embed v1 0.6B", "checkbox", "Start with the box: pplx-embed v1 0.6B", False],
                                      ["OvisOCR3", "checkbox", "Start with the box: OvisOCR3", True],
                                      ["Speech", "checkbox", "Start with the box: Speech", False]], "Clipstral, never loaded, is its Load's")
        self.assertEqual(r["ocr"], {"cmd": "sudo -n /usr/bin/systemctl disable qwen38-ocr.service", "on": True})
        self.assertEqual(r["on"], [False, False], "the switches turned on by a press stay off until systemd says so")
        self.assertEqual(r["embed"], "sudo -n /usr/bin/systemctl enable qwen38-embed.service")
        self.assertEqual(r["sp"], "sudo -n /usr/bin/systemctl enable qwen38-speech.service")
        self.assertEqual(r["label"], "Beside it, with the box")
        self.assertEqual((r["later"], r["hidden"]), (["pplx-embed v1 0.6B", "OvisOCR3"], False))

    def test_while_an_action_runs_nothing_of_it_can_be_pressed_and_it_says_why(self):
        r = run(self, self.BODY + r"""
        U.units['qwen38-ocr.service'].enabled = 'enabled';
        put({job: {current: {id: 'j', action: 'smoke', params: {}, status: 'running', started: Date.now() / 1000 - 5, elapsed: 5, lines: []}, recent: []}});
        showView('now'); await __settle();
        const all = radios().concat([...$('boot-sides').querySelectorAll('input')]);
        report({n: all.length, off: all.every(b => b.disabled), why: [...new Set(all.map(b => b.title))]});
        """)
        self.assertGreater(r["n"], 10)
        self.assertTrue(r["off"])
        self.assertEqual(r["why"], ["Another action is running (run a smoke generation). Wait for it to finish."])

    def test_every_lane_has_the_two_lines_its_boot_needs_in_the_sudoers_file(self):
        # lane by lane, from the page's own list: a lane's boot is its unit's enable (its switch's for a lane of the GPU's
        # turn, the page's own for a lane beside) and its disable, each an exact line, none with a wildcard
        lines = (pagejs.DASH / "sudoers-cockpit.template").read_text().splitlines()
        units = run(self, "report(LANE_UNITS.concat([SPEECH_UNIT]));")
        self.assertEqual(len(units), 25)
        for unit in units:
            for verb in ("enable", "disable"):
                self.assertIn(f"__USER__ ALL=(root) NOPASSWD: /usr/bin/systemctl {verb} {unit}", lines)
        self.assertFalse([ln for ln in lines if "systemctl" in ln and not ln.startswith("#") and ("*" in ln or "?" in ln)])

    def test_the_choice_keeps_the_focus_when_the_lanes_that_can_take_the_boot_change(self):
        # the radios are built again when a lane is prepared or removed: the focus stays on the lane it was on
        r = run(self, self.BODY + r"""
        put(); showView('now'); await __settle();
        of('Qwen3.8 Flash-Next').focus();
        put({lanes_ready: {}}); await __settle();
        report({n: radios().length, focus: document.activeElement === of('Qwen3.8 Flash-Next'), name: document.activeElement.textContent});
        """)
        self.assertEqual((r["n"], r["focus"], r["name"]), (20, True, "Qwen3.8 Flash-Next"))


class TheVideoView(unittest.TestCase):
    """The Video view offered a value its engine refuses, stretched a portrait photo without a word, and named sizes,
    lengths and a measure that were not the lane's."""

    # a picture with a size, a canvas that records what is drawn on it
    PICTURE = r"""
    const drawn = [];
    const make = document.createElement.bind(document);
    document.createElement = t => t !== 'canvas' ? make(t) : {width: 0, height: 0, getContext: () => ({drawImage: (...a) => drawn.push(a.slice(1))}),
                                                              toDataURL(){ return `data:image/png;base64,${this.width}x${this.height}`; }};
    window.Image = class { set src(v){ [this.width, this.height] = v.split(',')[1].split('x').map(Number); queueMicrotask(() => this.onload()); } };
    window.FileReader = class { readAsDataURL(f){ this.result = 'data:image/png;base64,' + f.size_; queueMicrotask(() => this.onload()); } };
    """

    def test_one_step_is_refused_here_and_on_the_server(self):
        # 1 point of schedule, 0 steps: the engine fails ("sigma schedules must be equal-length lists")
        r = run(self, r"""
        $('vid-prompt').value = 'x'; $('vid-steps').value = '1'; const one = vidProblem(); $('vid-steps').value = '2';
        report({one, two: vidProblem()});
        """)
        self.assertEqual((r["one"], r["two"]), ("Steps run from 2 to 100.", ""))
        self.assertIn('id="vid-steps" min="2"', HTML)
        self.assertIn("<span>2, a quick look</span>", HTML)
        self.assertIn("not 2 <= steps <= 100", (pagejs.DASH / "cockpit.py").read_text())

    def test_a_portrait_picture_is_cropped_to_the_videos_shape_and_said(self):
        r = run(self, self.PICTURE + r"""
        vidReadFile('first', {name: 'phone.jpg', size_: '720x1280'}); await __settle();
        const at480 = {drawn: drawn.slice(-1)[0], url: VS.frames.first.dataUrl, said: txt('vid-first-cut')};
        vidReadFile('last', {name: 'wide.png', size_: '1800x1000'}); await __settle();
        const wide = {drawn: drawn.slice(-1)[0], said: txt('vid-last-cut')};
        document.querySelector('#vid-size [data-size="1280x720"]').click();
        report({at480, wide, at720: VS.frames.first.dataUrl, gone: (VS.frames.first = null, vidDrawFrames(), txt('vid-first-cut'))});
        """)
        # 720 x 1280 in 864 x 480 (1.8): the middle 720 x 400 of it, whole width, nothing stretched
        self.assertEqual(r["at480"]["drawn"], [0, 440, 720, 400, 0, 0, 720, 400])
        self.assertEqual(r["at480"]["url"], "data:image/png;base64,720x400")
        self.assertIn("69 % of it is left out", r["at480"]["said"])
        self.assertEqual(r["wide"]["drawn"], [0, 0, 1800, 1000, 0, 0, 1280, 711])      # its own shape: whole, capped at 1280
        self.assertEqual(r["wide"]["said"], "")
        self.assertEqual(r["at720"], "data:image/png;base64,720x396")                  # cropped again for the other size
        self.assertEqual(r["gone"], "")
        self.assertIn("cropped to the video's, around its middle", HTML)

    def test_the_sizes_and_the_measures_are_the_lanes(self):
        self.assertIn("720p<small>1280 × 704</small>", HTML)            # what it renders (ffprobe of a real one)
        self.assertNotIn("being measured", HTML)
        self.assertIn("4 s makes 4.5", HTML)                            # 107 frames at 24 a second
        self.assertIn("2,830 s", (REPO / "docs" / "video-lane.md").read_text())
        self.assertNotIn("not yet timed", (REPO / "docs" / "video-lane.md").read_text())

    def test_reset_resets_the_mode_and_the_prompt_too(self):
        r = run(self, r"""
        document.querySelector('#vid-examples button').click();
        document.querySelector('#vid-mode [data-mode=fl2v]').click();
        $('vid-reset').click();
        report({mode: VS.mode, prompt: $('vid-prompt').value, pressed: document.querySelectorAll('#vid-examples button[aria-pressed="true"]').length, toast: toastText()});
        """)
        self.assertEqual((r["mode"], r["prompt"], r["pressed"]), ("t2v", "", 0))
        self.assertIn("from a prompt", r["toast"])

    def test_the_session_says_where_its_videos_stay(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/video' ? __response(200, {port: 30022, installed: true, outputs: '/home/me/.local/share/qwen38-video/outputs'}) : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-video.service': eng('ready', {target: 'video'})})});
        await vidLane(); await __settle(); report(txt('vid-history-where'));
        """)
        self.assertIn("The files stay on the box, in /home/me/.local/share/qwen38-video/outputs", r)
        self.assertNotIn('<h2>This session</h2></header>\n            <div class="gallery" id="vid-history"></div>\n          </section>', HTML)


class TheImageView(unittest.TestCase):
    """Two settings that changed nothing of any picture, a result too big to edit, an estimate that forgot the CFG's second
    pass, and limits of the cockpit's given as the model's."""

    def test_the_two_settings_with_no_effect_are_gone(self):
        # background: read by the engine only when no output_format is given, and the page always gives one; flow_shift:
        # read by nothing for Qwen-Image 2.1, whose shift comes from the size
        for gone in ("img-bg", "img-shift", "Flow shift", ">Background<"):
            self.assertNotIn(gone, HTML)
        r = run(self, r"""
        imgLoadExample('Transparent cutout');
        const p = imgPayload(); IS.mode = 'edit';
        report({p: Object.keys(p), prompt: p.prompt, edit: Object.keys(imgPayload()), curl: (imgCurl(), txt('img-curl'))});
        """)
        for said in (r["p"], r["edit"], r["curl"]):
            self.assertNotIn("background", said if isinstance(said, list) else re.findall(r'"?background"?[=:]', said))
            self.assertNotIn("flow_shift", said)
        self.assertIn("The image has an alpha channel and the background is transparent", r["prompt"])    # the prompt does the work
        # what the view leaves in place: every other control of "More controls"
        for kept in ("img-seed", "img-fmt", "img-dev", "img-cfg", "img-neg"):
            self.assertIn(f'id="{kept}"', HTML)

    def test_a_result_to_edit_is_reduced_as_a_picked_file_is(self):
        # a stored PNG of 4096 x 4096 is 67 MB in base64, over the 40 MiB the cockpit reads: "Refused (413): body too large"
        r = run(self, TheVideoView.PICTURE + r"""
        window.Image = class { set src(v){ window.__src = v; [this.width, this.height] = [4096, 2048]; queueMicrotask(() => this.onload()); } };
        imgShow({data: [{b64_json: 'QUJD'}]}, 'webp');
        [...$('img-meta').querySelectorAll('button')].find(b => b.textContent === 'Edit this one').click();
        await __settle();
        report({refs: IS.refs, mode: IS.mode, src: window.__src, toast: toastText()});
        """)
        self.assertEqual(r["refs"], [{"name": "previous-output.png", "dataUrl": "data:image/png;base64,1280x640", "w": 1280, "h": 640}])
        self.assertEqual((r["mode"], r["src"]), ("edit", "data:image/webp;base64,QUJD"))      # read as what it is
        self.assertIn("Added as Picture 1", r["toast"])
        self.assertIn("is reduced to 1280 on its long side", HTML)                            # and the view says so
        self.assertIn(">webp (with loss)<", HTML)

    def test_the_estimate_counts_the_second_pass_of_a_cfg(self):
        r = run(self, r"""
        const at = (cfg, neg) => { $('img-cfg').value = cfg; $('img-neg').value = neg; return imgEstimate(); };
        report({off: at('', ''), alone: at('4', ''), on: at('4', 'blur')});
        """)
        self.assertEqual(r["off"], r["alone"])
        self.assertGreater(r["on"] / r["off"], 1.9)      # 88.9 s against 45.4, docs/image-lane.md

    def test_the_limits_are_said_as_whose_they_are(self):
        body = r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({%s: eng('ready', {target: %s})})});
        imgSync(); $('img-size').value = 'custom'; $('img-w').value = '1000'; $('img-h').value = '1000';
        IS.refs = Array.from({length: 10}, () => ({name: 'x', dataUrl: 'data:,', w: 1, h: 1}));
        imgAddFiles([{name: 'a.png'}]);
        report({problem: imgProblem(), toast: toastText()});
        """
        h3 = run(self, body % ("'qwen38-image-h3.service'", "'image-h3'"))
        qwen = run(self, body % ("'qwen38-image.service'", "'image'"))
        self.assertIn("which is what this cockpit sends", h3["problem"])          # H3's engine takes 1000 x 1000
        self.assertIn("the most this cockpit sends", h3["toast"])                 # and more than ten references
        self.assertIn("the engine refuses it", qwen["problem"])
        self.assertIn("the model’s maximum", qwen["toast"])

    def test_reset_releases_the_example(self):
        r = run(self, r"""
        imgLoadExample('Transparent cutout'); $('img-reset').click();
        report(document.querySelectorAll('#img-examples button[aria-pressed="true"]').length);
        """)
        self.assertEqual(r, 0)


class SettingsSaysItsLauncher(unittest.TestCase):
    """"Launcher: oc, output cap ?" and "the launcher lifts the output cap" on every box of OpenCode 2, the default since
    v1.56.0, whose launcher lifts none and says so."""

    def test_each_launcher_by_what_it_does(self):
        body = r"""
        feed({config: CONFIG, units: UNITS, opencode: {enabled: true, real: {present: true, default: 'qwen38/qwen3.8-27b', limits: {}}, launcher: %s, follows: true, why: '', fit: null}});
        report([txt('oc-launcher'), txt('oc-note')]);
        """
        two = run(self, body % "{present: true, ours: true, cap: null, major: 2}")
        self.assertEqual(two[0], "oc, OpenCode 2: an answer goes up to the model’s own output limit")
        self.assertIn("starts OpenCode 2 and approves every tool call no rule denies", two[1])
        one = run(self, body % "{present: true, ours: true, cap: 200000, major: 1}")
        self.assertEqual(one[0], "oc, output cap 200,000")
        self.assertIn("lifts the output cap", one[1])

    def test_no_command_or_auto_approval_claim_for_a_personal_or_missing_oc(self):
        for present in ("true", "false"):
            with self.subTest(present=present):
                r = run(self, r"""
                feed({opencode: {enabled: true, real: {present: true, limits: {}},
                     launcher: {present: true, ours: true, major: 2}, fit: null}});
                const first = [$('oc-cmd').hidden, txt('oc-cmd')];
                feed({opencode: {enabled: true, real: {present: true, limits: {}},
                     launcher: {present: %s, ours: false, major: null}, fit: null}});
                report([first, $('oc-cmd').hidden, txt('oc-note')]);
                """ % present)
                self.assertEqual(r[0], [False, "~/.local/bin/oc"])
                self.assertTrue(r[1])
                self.assertNotIn("approv", r[2])


class TheSheetShowsACommandWhenThereIsOne(unittest.TestCase):
    """"Every action shows the exact command it will run": a job of the cockpit's own runs none, and the sheet showed
    "cockpit diag_bundle", which is not a command."""

    def test_the_fits_command_and_the_jobs_with_none(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const out = {};
        for (const a of ['fit_opencode', 'diag_bundle', 'smoke', 'flush_cache', 'abort_all', 'delete_strays']){
          askAction(a, {}, []); out[a] = [txt('sh-cmd-lbl'), txt('sh-cmd'), $('sh-cmd').hidden]; closeSheet(); }
        askAction('unit', {verb: 'stop', unit: U27}, []);
        report({out, unit: [txt('sh-cmd-lbl'), txt('sh-cmd'), $('sh-cmd').hidden], smoke: EXPLAIN.smoke()});
        """)
        self.assertEqual(r["out"].pop("fit_opencode"), ["The exact command", "python3 clients/oc-fit-limits.py --restart-agent", False])
        for name, said in r["out"].items():
            self.assertEqual(said, ["A job of this cockpit, which runs no command of its own", "", True], name)
        self.assertEqual(r["unit"], ["The exact command", "sudo -n /usr/bin/systemctl stop qwen38-sglang.service", False])
        self.assertIn("up to 2,048 tokens", r["smoke"])          # what job_smoke asks (cockpit.py)
        self.assertIn("up to 2048 tokens", (pagejs.DASH / "cockpit.py").read_text())


class TheCapTheClockDoesNotFollow(unittest.TestCase):
    """A cap whose call was taken and has no effect read "set at 10:00" for good, over the clock read beside it."""

    BODY = r"""
    const now = Date.now() / 1000;
    const clock = o => ({gpu: {power_w: 40, temp_c: 60, procs: [], clock: Object.assign({nvidia_smi: true, mhz: 2990, kept: '2400', set: '2400', at: now - 300, origin: 'ui', tried: '2400', error: null}, o)}});
    feed(Object.assign({config: CONFIG, units: UNITS}, clock(%s))); report(txt('gc-state'));
    """

    def test_it_reports_an_excursion_without_inferring_duration_from_one_sample(self):
        state = run(self, self.BODY % "{}")
        self.assertIn("The current reading of 2,990 MHz is above the cap", state)
        self.assertNotIn("stays above", state)
        self.assertIn("above the cap", run(self, self.BODY % "{mhz: 2473}"))
        for ok in ("{mhz: 2392}", "{mhz: 2460}", "{mhz: 2472}", "{mhz: 208}", "{at: now - 60}",
                   "{mhz: null}", "{set: 'none', kept: 'none'}", "{error:'timeout'}"):
            self.assertNotIn("above the cap", run(self, self.BODY % ok), ok)


class SmallWordsThatWereNotTrue(unittest.TestCase):
    def test_the_zombie_banner_names_verbs_the_lanes_view_has(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready', {zombie: true})})});
        report({banner: txt('banners'), verbs: [...document.querySelectorAll('#lanes-list button')].map(b => b.textContent).filter(t => /Restart/.test(t))});
        """)
        self.assertIn("Stop it and start it again from Lanes", r["banner"])
        self.assertNotIn("Restart it from Lanes", r["banner"])

    def test_a_copied_test_call_leaves_room_to_reason(self):
        now = (pagejs.STATIC / "js" / "now.js").read_text()
        self.assertIn('"max_tokens":2048', now)      # 8 were spent on the reasoning: an empty answer

    def test_decides_copied_call_goes_where_the_proxy_is(self):
        api = r"""
        feed({config: CONFIG, units: UNITS, api: {known: true, port: 31001, bind: '0.0.0.0', tls: %s, client_keys: %s, key_file: '/home/me/.config/qwen38/api-key', addresses: []}});
        report(txt('s1-curl'));
        """
        plain = run(self, api % ("false", "false"))
        self.assertIn('"$(cat /home/me/.config/qwen38/api-key)" | curl -s http://127.0.0.1:31001/v1/systemone', plain)
        tls = run(self, api % ("true", "true"))
        self.assertIn('"$YOUR_CLIENT_KEY" | curl -s https://127.0.0.1:31001/v1/systemone', tls)
        self.assertNotIn("api-key", tls)

    def test_a_copied_call_says_its_files_are_not_on_the_box(self):
        r = run(self, r"""
        const before = (trCurl(), txt('tcr-curl'));
        trAcceptAudio('recording-1.wav', 10, 'audio/wav', 'data:audio/wav;base64,AAAA', 1, true);
        IS.mode = 'edit'; IS.refs = [{name: 'previous-output.png', dataUrl: 'data:,', w: 1, h: 1}]; imgCurl();
        report({before, rec: txt('tcr-curl'), img: txt('img-curl')});
        """)
        self.assertNotIn("copy it to the box first", r["before"])
        self.assertIn("copy it to the box first", r["rec"])
        self.assertIn("save them on the box first", r["img"])

    def test_the_transcription_texts_agree_and_its_reset_resets_the_language(self):
        r = run(self, r"""
        $('tcr-lang').value = 'fr'; $('tcr-reset').click();
        TRS.audio = {name: 'a.wav', size: 80 * 1048576, type: 'audio/wav', dataUrl: 'x'}; 
        report({lang: $('tcr-lang').value, problem: trProblem()});
        """)
        self.assertEqual(r["lang"], "")
        self.assertIn("80.0 MiB and the cap is 64 MiB", r["problem"])
        self.assertIn("/ 2 ** 20:.0f} MiB", (pagejs.DASH / "cockpit.py").read_text())     # the server's, the same 64 MiB
        self.assertIn("2.7 of image", (pagejs.STATIC / "js" / "transcribe.js").read_text())

    def test_the_lanes_view_says_what_a_stopped_transcription_loses_and_no_container_is_none(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, containers: {containers: {}}, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'}), 'qwen38-sglang.service': eng('stopped')})});
        LCARDS.get('qwen38-transcribe.service').stop.click(); const stop = txt('sh-warns'); closeSheet();
        const step = laneJourneySteps('stock').find(s => s.params.verb === 'stop').desc;
        feed({containers: {containers: {}}, lifecycle: life({'qwen38-sglang.service': eng('stopped')})}); feed({containers: {containers: {}}});
        report({stop, step, none: txt('px-cont')});
        """)
        self.assertEqual((r["stop"], r["step"]), ("A transcription being made right now is lost.", "A transcription in flight is lost."))
        self.assertEqual(r["none"], "none")

    def test_the_pool_guard_says_the_mamba_slots_on_the_flash_lane_alone(self):
        body = r"""
        feed({config: CONFIG, units: UNITS, decode: {usage: {tokens: 0.2, mamba: 0.31}, lane: 'x'}, lifecycle: life({%s: eng('ready')}, {pool_guard: {enabled: true, threshold: 0.6, mamba_threshold: 0.5, fails: 0, flushes: 0}})});
        feed({lifecycle: life({%s: eng('ready')}, {pool_guard: {enabled: true, threshold: 0.6, mamba_threshold: 0.5, fails: 0, flushes: 0}})});
        report(txt('mm-guard'));
        """
        flash = run(self, body % (("'qwen38-flash.service'",) * 2))
        self.assertEqual(flash, "armed at 60 % held, or 50 % of the Mamba state slots (31 % now), never fired")
        self.assertEqual(run(self, body % (("'qwen38-sglang.service'",) * 2)), "armed at 60 % held, never fired")

    def test_the_cockpits_own_journal_is_a_source_and_the_docs_are_the_pages(self):
        self.assertIn('<option value="qwen38-dashboard.service" id="log-opt-cockpit">', HTML)
        r = run(self, "feed({config: CONFIG, units: UNITS}); report(document.getElementById('log-opt-cockpit').disabled);")
        self.assertFalse(r)
        # the README's table of views, in docs/cockpit.md since v1.64.0
        self.assertIn("the last 40 events", (REPO / "docs" / "cockpit.md").read_text())
        self.assertIn("renderEvents($('log-events'), 40)", (pagejs.STATIC / "js" / "ops.js").read_text())
        for doc in ("image-h3-lane.md", "transcribe-lane.md", "cockpit.md", "video-lane.md"):
            self.assertNotIn("TODO(", (REPO / "docs" / doc).read_text(), doc)
        cockpit = (REPO / "docs" / "cockpit.md").read_text()
        self.assertNotIn("which is not a lane yet", cockpit)
        self.assertNotIn("- **the measured comparison against the hosted Jev**", cockpit)


if __name__ == "__main__":
    unittest.main(verbosity=2)

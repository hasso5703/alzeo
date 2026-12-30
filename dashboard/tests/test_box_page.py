#!/usr/bin/env python3
"""The Machine view's panel « The box itself » (v1.73.0), and the banner of a lane the memory guard stopped: the page's scripts
run in node on a DOM built from its own markup, the state delivered as the server's stream does (test_page_behaviour.py).

What is held: each setting shows what the box has now and never what was asked; each asks first, with its exact command and
what it costs; what a box cannot do says why; the external disk is shown only when the models are on one; a lane the guard
stopped is said, with what was left and who held it, until it serves again, and longer when it stays down; and the words of
the settings are the same on the server and on the page."""
import importlib.util
import json
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_page_behaviour import run  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[2]
COCKPIT = (REPO / "dashboard" / "cockpit.py").read_text()
SAYS = eval(re.search(r"^BOX_SETTING_SAYS = (\{.*?\n +\"models-disk on\".*?\})$", COCKPIT, re.M | re.S)[1])  # noqa: S307 (this repository's own table)
ARGV = {s: ["sudo", "-n", "/usr/bin/python3", "-I", "/usr/local/lib/qwen38/box-setting.py", *s.split(" ")] for s in SAYS}

SETUP = r"""
const BOX = {cpu: {chosen: 'none', choices: ['3400', '3000', '2600'], cores_mhz: [3900, 2808], limits_mhz: [3900, 2808]},
  anti_freeze: {chosen: false, ms: 0}, memory_guard: {active: 'active', enabled: 'enabled'}, models_disk: null, helper: true, guard_last: null, guard_cannot: null};
const DISK = {mount: '/mnt/ssd', source: '/dev/sda1', uuid: 'u', type: 'ext4', label: 'models', size: '1.8T', auto: false, boot: false, now: false};
const box = o => feed({box: Object.assign({}, BOX, o || {})});
const lit = id => [...$('bx-' + id).querySelectorAll('button')].filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.set);
const all = () => ({guard: lit('guard'), freeze: lit('freeze'), cpu: lit('cpu'), disk: $('bx-disk-box').hidden ? null : lit('disk'),
  cap: txt('bx-cap'), last: txt('bx-guard-last'), cpuLine: txt('bx-cpu-line'), diskLine: txt('bx-disk-line'), why: $('bx-why').hidden ? null : txt('bx-why'),
  off: [...$('bx-panel').querySelectorAll('button')].filter(b => b.disabled).map(b => b.dataset.set)});
const opt = set => $('bx-panel').querySelector(`button[data-set="${set}"]`);
feed({config: Object.assign({}, CONFIG, {box_setting_argv: %s}), units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
showView('machine');
""" % json.dumps(ARGV)


def page(test, body):
    return run(test, SETUP + body)


class EachSettingShowsWhatTheBoxHas(unittest.TestCase):
    def test_a_new_box_is_guarded_and_the_rest_is_the_factorys(self):
        r = page(self, "box(); report(all());")
        self.assertEqual((r["guard"], r["freeze"], r["cpu"], r["disk"]), (["memory-guard on"], ["anti-freeze off"], ["cpu-max none"], None))
        self.assertEqual((r["cap"], r["last"], r["why"], r["off"]), ("guarded", "It has stopped nothing yet.", None, []))
        self.assertIn("No limit, the factory setting: its cores go up to 3,900 and 2,808 MHz.", r["cpuLine"])

    def test_it_follows_what_the_box_says_not_what_was_asked(self):
        # a limit another tool set, or one this chose and that is gone, is what the cores have
        r = page(self, """box({cpu: {chosen: 'none', choices: [], cores_mhz: [3900, 2808], limits_mhz: [3000, 2808]}, anti_freeze: {chosen: true, ms: 1000},
                               memory_guard: {active: 'inactive', enabled: 'disabled'}, models_disk: Object.assign({}, DISK, {auto: true, boot: true, now: true})});
                          const a = all(); box({anti_freeze: {chosen: true, ms: 0}, models_disk: DISK}); report({a, b: all()});""")
        a, b = r["a"], r["b"]
        self.assertEqual((a["guard"], a["freeze"], a["cpu"], a["disk"], a["cap"]),
                         (["memory-guard off"], ["anti-freeze on"], ["cpu-max 3000"], ["models-disk on"], "not guarded"))
        self.assertIn("Limited to 3,000 MHz: its cores go up to 3,000 and 2,808 MHz.", a["cpuLine"])
        self.assertIn("models, 1.8T, on /mnt/ssd: the system mounts it at boot and each time it is plugged in", a["diskLine"])
        # chosen, and not in force in the kernel: off is what is true
        self.assertEqual((b["freeze"], b["disk"]), (["anti-freeze off"], ["models-disk off"]))

    def test_the_disk_is_said_as_the_system_has_it(self):
        """A disk that is mounted already cannot be waited for by systemd before a restart: "each time it is plugged in" was said of
        a box where it was not true yet (review of v1.73.0)."""
        r = page(self, """const out = [];
        for (const d of [{auto: true, boot: true}, {boot: true}, {}]){ box({models_disk: Object.assign({}, DISK, d)}); out.push(txt('bx-disk-line')); }
        report(out);""")
        self.assertIn("from the next restart of the box, the system mounts it at boot and each time it is plugged in", r[0])
        self.assertIn("the system mounts it at boot alone. On, it is mounted each time it is plugged in too", r[1])
        self.assertIn("nothing mounts it at boot. On,", r[2])

    def test_a_guard_that_cannot_stop_the_lane_says_so(self):
        """Its service ran, the panel said "guarded", and it could not stop the engine (review of v1.73.0)."""
        r = page(self, """box({guard_cannot: 'docker does not answer it'}); const a = all();
                          box({guard_cannot: 'docker does not answer it', memory_guard: {active: 'inactive', enabled: 'disabled'}}); report({a, b: all()});""")
        self.assertEqual((r["a"]["cap"], r["a"]["last"]), ("cannot guard", "It cannot guard now: docker does not answer it. It has stopped nothing yet."))
        self.assertEqual((r["b"]["cap"], r["b"]["last"]), ("not guarded", "It has stopped nothing yet."))

    def test_what_a_box_cannot_do_is_off_with_why(self):
        r = page(self, """box({anti_freeze: null, cpu: null}); const a = all(); box({helper: false}); report({a, b: all(), title: opt('cpu-max 3000').title});""")
        self.assertEqual(sorted(r["a"]["off"]), sorted(["anti-freeze on", "anti-freeze off"] + [s for s in SAYS if s.startswith("cpu-max")]))
        self.assertEqual((len(r["b"]["off"]), r["b"]["cap"]), (len(SAYS), "not installed"))
        self.assertIn("run ./dashboard/install-dashboard.sh", r["b"]["why"])


class EachAsksFirst(unittest.TestCase):
    def test_the_sheet_says_the_command_and_what_it_costs(self):
        r = page(self, r"""
        box({models_disk: DISK});
        const seen = {};
        for (const s of Object.keys(F.config.box_setting_argv)){
          opt(s).click();
          seen[s] = {open: !$('scrim').hidden, title: txt('sh-title'), lede: txt('sh-lede'), cmd: txt('sh-cmd'), go: txt('sh-go')};
          $('sh-cancel').click();
        }
        report({seen, fetched: __fetches.map(f => f.url)});
        """)
        for s, says in SAYS.items():
            with self.subTest(setting=s):
                said = r["seen"][s]
                self.assertTrue(said["open"])
                self.assertEqual(said["title"].lower().replace("’", "'"), says.lower())
                self.assertEqual(said["cmd"], " ".join(ARGV[s]))
                self.assertGreater(len(said["lede"]), 60)
                self.assertNotIn("undefined", said["lede"] + said["go"])
        self.assertIn("Unsaved work may be lost", r["seen"]["anti-freeze on"]["lede"])
        self.assertIn("even outside Alzeo", r["seen"]["anti-freeze on"]["lede"])
        self.assertIn("interrupting requests", r["seen"]["memory-guard on"]["lede"])
        self.assertIn("The file as it was is kept", r["seen"]["models-disk on"]["lede"])
        self.assertIn("begins at the next restart of the box", r["seen"]["models-disk on"]["lede"])
        self.assertIn("/mnt/ssd", r["seen"]["models-disk on"]["lede"])
        self.assertNotIn("/api/action", r["fetched"])

    def test_it_sends_the_setting_and_nothing_else(self):
        r = page(self, r"""
        __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/action' ? __response(202, {job: 'j1', argv: null, warnings: [], dry_run: false}) : new Promise(() => {});
        box(); opt('cpu-max 3000').click(); $('sh-go').click();
        await __settle(); await __settle();
        report({sent: __fetches.filter(f => f.url === '/api/action').map(f => JSON.parse(f.init.body))});
        """)
        self.assertEqual(r["sent"], [{"name": "box_setting", "params": {"set": "cpu-max 3000"}, "csrf": "t"}])

    def test_the_arrows_move_the_focus_and_never_ask(self):
        r = page(self, r"""
        box(); opt('cpu-max none').focus(); const went = [];
        for (const k of ['ArrowRight', 'ArrowRight', 'ArrowLeft', 'ArrowLeft', 'ArrowLeft']){
          document.activeElement.dispatchEvent({type: 'keydown', key: k, bubbles: true}); went.push(document.activeElement.dataset.set); }
        report({went, open: !$('scrim').hidden, tabs: [...$('bx-cpu').querySelectorAll('button')].map(b => b.tabIndex)});
        """)
        self.assertEqual(r["went"], ["cpu-max 3400", "cpu-max 3000", "cpu-max 3400", "cpu-max none", "cpu-max 2600"])
        self.assertEqual((r["open"], r["tabs"]), (False, [0, -1, -1, -1]))


class ALaneTheGuardStopped(unittest.TestCase):
    STOP = "const stop = (o, state) => { feed({lifecycle: life({'qwen38-sglang.service': eng(state || 'starting')})}); box({guard_last: Object.assign(" \
           "{at: Date.now() / 1000 - 120, lane: 'qwen38-sglang', available_mib: 1434, others: ['cc1plus 41.2 GiB (12 processes)'], held: false}, o || {})}); " \
           "return txt('banners').includes('freezing') ? txt('banners') : ''; };"

    def test_it_is_said_with_what_was_left_and_who_held_it(self):
        r = page(self, self.STOP + "report({said: stop(), last: txt('bx-guard-last')});")
        for words in ("was stopped to keep the box from freezing", "1.4 GiB of memory left", "cc1plus 41.2 GiB (12 processes)", "If automatic restart is enabled, it can start again once there is room"):
            self.assertIn(words, r["said"])
        self.assertIn("with 1.4 GiB left. The largest other programs then: cc1plus 41.2 GiB (12 processes).", r["last"])

    def test_it_is_said_while_it_is_true_and_no_longer(self):
        """It stayed a day on a lane that served again, or behind another lane (review of v1.73.0)."""
        r = page(self, self.STOP + """
        const other = (state, o) => { feed({lifecycle: life({'qwen38-sglang.service': eng(state), 'qwen38-image.service': eng('ready')})});
          box({guard_last: Object.assign({at: Date.now() / 1000 - 120, lane: 'qwen38-sglang', available_mib: 1434, others: [], held: false, ended: true}, o || {})});
          return txt('banners').includes('freezing') ? txt('banners') : ''; };
        report({served: stop({}, 'ready'), old: stop({at: Date.now() / 1000 - 90000}), stoppedByHand: stop({}, 'stopped'), gone: other('stopped'),
          held: stop({held: true}, 'stopped'), heldLoads: stop({held: true}, 'loading-weights'), heldServes: stop({held: true}, 'ready'), heldGone: other('stopped', {held: true}),
          none: stop({others: []}), stuck: stop({ended: false})});""")
        for said in ("served", "old", "stoppedByHand", "gone", "heldLoads", "heldServes", "heldGone"):
            with self.subTest(said=said):
                self.assertEqual(r[said], "")
        self.assertIn("It was the second time in 30 minutes, so it stays down until you Load it again", r["held"])
        self.assertIn("memory left. If automatic restart is enabled, it can start again once there is room", r["none"])
        self.assertIn("It had not ended a few seconds after it was told to.", r["stuck"])

    def test_the_speech_lane_has_its_banner_too(self):
        r = page(self, """
        const said = (active, o) => { feed({speech: {installed: true, active}}); box({guard_last: Object.assign({at: Date.now() / 1000 - 120, lane: 'qwen38-speech',
          available_mib: 1434, others: [], held: false, ended: true}, o || {})}); return txt('banners').includes('freezing') ? txt('banners') : ''; };
        report({starting: said('failed'), serves: said('active'), held: said('inactive', {held: true})});""")
        self.assertIn("the speech lane was stopped to keep the box from freezing", r["starting"].lower())
        self.assertEqual(r["serves"], "")
        self.assertIn("stays down until you Load it again", r["held"])


class TheSameWordsOnBothSides(unittest.TestCase):
    def test_the_page_and_the_timeline_name_a_setting_the_same_way(self):
        r = page(self, "report(Object.fromEntries(Object.keys(F.config.box_setting_argv).map(s => [s, actionPhrase('box_setting', {set: s})])));")
        self.assertEqual({s: p.replace("’", "'") for s, p in r.items()}, SAYS)

    def test_the_server_takes_the_helpers_own_choices(self):
        spec = importlib.util.spec_from_file_location("box_setting_page_test", REPO / "dashboard" / "box-setting.py")
        helper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(helper)
        self.assertEqual({s.split(" ")[1] for s in SAYS if s.startswith("cpu-max")}, {*helper.CPU_MAX, "none"})


if __name__ == "__main__":
    unittest.main(verbosity=2)

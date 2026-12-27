#!/usr/bin/env python3
"""The Load of the Muse Glimmer 1.5 30B lane opens on two choices, the window of a request and the memory of the cache its
requests share, in the window the Mistral 5 Nano's Load opens: what its steps run, what it says of each choice, and what it
does when the box has too little memory for one."""
import importlib.util
import pathlib
import unittest

from test_page_behaviour import run  # noqa: E402  (the page and its stand-ins, one place)

REPO = pathlib.Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("oc_muse_for_page_test", REPO / "clients/oc-muse-glimmer.py")
MUSE = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MUSE)

PAGE = r"""
    const unit = MUSE_GLIMMER_UNIT, target = 'muse-glimmer', now = Date.now() / 1000;
    const WINDOWS = """ + __import__("json").dumps(MUSE.window_options()) + r""";
    const muse = (window, memory) => ({window, memory, windows: WINDOWS});
    const units = (serving, at_boot = serving) => { const u = JSON.parse(JSON.stringify(UNITS));
      for (const k of ['qwen38-sglang.service', unit]) u.units[k] = {active: k === serving ? 'active' : 'inactive', enabled: k === at_boot ? 'enabled' : 'disabled'};
      return u; };
    // the lane serving with these settings, its engine saying the same of itself
    const serves = (window, memory, extra = {}, t = target) => { const own = WINDOWS[window].memory[memory];
      feed({config: CONFIG, units: units(unit), lifecycle: life({[unit]: eng('ready', {target: t, muse: muse(window, memory)})}),
            engine_info: {served_target: t, info: {version: '0.0.0.dev1+g871b8b40b', context_length: WINDOWS[window].tokens,
              mem_fraction_static: own.share, max_total_num_tokens: own.pool || 2000000, ...extra}}}); };
    const run_ = s => s.map(x => x.name === 'unit' ? x.params.verb + ' ' + x.params.unit : x.name);
    const NEED = {'muse-glimmer 256k compact': {need_mib: 40000}, 'muse-glimmer 256k shared': {need_mib: 72000}, 'muse-glimmer 1m shared': {need_mib: 72000},
                  'muse-glimmer 256k dedicated': {need_mib: 100000, min_need_mib: 80000}, 'muse-glimmer 1m dedicated': {need_mib: 100000, min_need_mib: 80000}};
    const room = (free, serving = null) => ({serving, avail_mib: free, free_after_mib: free, holders: ['python3 25.0 GiB'], mem_total_mib: 124546,
                  keep_mib: 4096, units: {}, profiles: {[unit]: NEED}});
"""


class WhatItsLoadRuns(unittest.TestCase):
    def test_the_choice_in_force_loads_nothing_and_another_sets_it_and_restarts(self):
        r = run(self, PAGE + r"""
        serves('1m', 'shared');
        const same = laneJourneySteps(target, {muse_window: '1m', muse_memory: 'shared'});
        const plan = laneJourneySteps(target, {muse_window: '256k', muse_memory: 'compact'});
        report({same, run: run_(plan), titles: plan.map(s => s.title), cmd: argvFor(plan[0].name, plan[0].params)});
        """)
        self.assertEqual(r["same"], [])
        self.assertEqual(r["run"], ["switch", "restart qwen38-muse-glimmer.service"])
        self.assertEqual(r["titles"][0], "Set Muse Glimmer 1.5 30B to 256K · Compact")
        self.assertIn("with these settings", r["titles"][1])
        self.assertEqual(r["cmd"], ["bash", "switch-model.sh", "muse-glimmer", "--profile", "256k", "compact"])

    def test_from_another_lane_the_choice_goes_with_the_switch_that_points_the_boot(self):
        r = run(self, PAGE + r"""
        feed({config: CONFIG, units: units('qwen38-sglang.service'), lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')})})});
        const kept = laneJourneySteps(target, {muse_window: '1m', muse_memory: 'shared'});
        const other = laneJourneySteps('muse-glimmer-derisked', {muse_window: '512k', muse_memory: 'dedicated'});
        report({kept: run_(kept), title: kept[0].title, cmd: argvFor(kept[0].name, kept[0].params), other: argvFor(other[0].name, other[0].params)});
        """)
        self.assertEqual(r["kept"], ["switch", "stop qwen38-sglang.service", "start qwen38-muse-glimmer.service"])
        self.assertTrue(r["title"].startswith("Point the boot at"), r["title"])
        self.assertEqual(r["cmd"], ["bash", "switch-model.sh", "muse-glimmer", "--profile", "1m", "shared"])
        self.assertEqual(r["other"], ["bash", "switch-model.sh", "muse-glimmer-derisked", "--profile", "512k", "dedicated"])

    def test_settings_put_in_its_unit_while_it_served_owe_a_restart(self):
        """switch-model.sh --profile run from a terminal, or a Load that stopped after its first step: the engine still runs with
        what it started with, its window, its share or its cache. One that runs with what its unit names owes nothing, whichever
        checkpoint it serves."""
        r = run(self, PAGE + r"""
        const steps = (window, memory, t = target) => run_(laneJourneySteps(t, {muse_window: window, muse_memory: memory}));
        const out = {};
        for (const [name, extra] of Object.entries({window: {context_length: 1048576}, share: {mem_fraction_static: 0.54}, cache: {max_total_num_tokens: 1235968}})){
          serves('256k', 'compact', extra); out[name] = steps('256k', 'compact'); }
        out.same = [];
        for (const t of LANE_TARGETS[unit]) for (const [w, m] of [['1m', 'shared'], ['1m', 'dedicated'], ['256k', 'compact']]){
          serves(w, m, {}, t); out.same.push(...steps(w, m, t)); }
        report(out);
        """)
        for changed in ("window", "share", "cache"):
            with self.subTest(changed=changed):
                self.assertEqual(r[changed], ["switch", "restart qwen38-muse-glimmer.service"])
        self.assertEqual(r["same"], [])

    def test_the_card_offers_to_change_them_while_it_serves(self):
        r = run(self, PAGE + r"""
        serves('1m', 'shared');
        showView('lanes');
        const load = LCARDS.get(unit).load;
        report({text: load.textContent, hidden: load.hidden, kind: laneKind(unit)});
        """)
        self.assertEqual(r, {"text": "Change context & memory", "hidden": False, "kind": "Text, images and video, 1M context"})


class WhatItsWindowSays(unittest.TestCase):
    def test_each_setting_says_what_it_takes_and_1m_starts_at_balanced(self):
        r = run(self, PAGE + r"""
        feed({config: CONFIG, units: units('qwen38-sglang.service'), lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')})}), room: room(118000, 'qwen38-sglang.service')});
        F.ocEnabled = true; F.ocMajor = '2';
        askJourney(target);
        const seen = () => ({choices: [...$('sh-nano-budget').options].map(o => [o.textContent, o.disabled]), window: $('sh-nano-window').value,
          memory: $('sh-nano-budget').value, said: txt('sh-nano-memory'), tokens: txt('sh-nano-oc'), plan: SHEET.muse, go: $('sh-go').disabled,
          boot: $('sh-nano-boot-row').hidden, shown: !$('sh-nano').hidden});
        const out = {first: seen()};
        $('sh-nano-window').value = '256k'; $('sh-nano-budget').value = 'compact'; $('sh-nano').onchange();
        out.small = seen();
        $('sh-nano-window').value = '1m'; $('sh-nano').onchange();        // compact is not one of 1M's
        out.back = seen();
        report(out);
        """)
        first, small, back = r["first"], r["small"], r["back"]
        self.assertTrue(first["shown"] and first["boot"], "the Nano's boot choice is not this lane's")
        self.assertEqual((first["window"], first["memory"], first["go"]), ("1m", "shared", False))
        self.assertEqual(first["choices"], [["Compact · up to 512K", True], ["Balanced · 70.3 GiB", False], ["Maximum · 97.7 GiB", False]])
        self.assertIn("The box would keep about 44.9 GiB free.", first["said"])
        self.assertIn("1,048,576 tokens including the answer. OpenCode 2 normally compacts near 815,150. Shared cache · 1,235,968 tokens.", first["tokens"])
        self.assertEqual(small["choices"][0], ["Compact · 39.1 GiB", False])
        self.assertEqual(small["plan"], {"muse_window": "256k", "muse_memory": "compact"})
        self.assertIn("262,144 tokens including the answer.", small["tokens"])
        self.assertEqual((back["window"], back["memory"], back["plan"]), ("1m", "shared", {"muse_window": "1m", "muse_memory": "shared"}))

    def test_a_clock_change_needs_a_new_memory_estimate_before_a_stop(self):
        r = run(self, PAGE + r"""
        const old = 'qwen38-sglang.service', space = room(118000, old);
        feed({config: CONFIG, units: units(old), lifecycle: life({[old]: eng('ready', {target:'qwen3.8-27b'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')})}), room: space});
        askJourney(target);
        const stop = SHEET.steps.find(s => s.name === 'unit' && s.params.verb === 'stop');
        const verdict = (when, free=118000) => {
          feed({gpu:{clock:{at:321}}, room: {...room(free, old), gpu_clock_at:when}});
          return roomBeforeStop(SHEET, stop);
        };
        report([verdict(null), verdict(300), verdict(321), verdict(321, 20000)]);
        """)
        for stale in r[:2]:
            self.assertIn("clock", stale)
        self.assertIsNone(r[2])
        self.assertIn("GiB", r[3])

    def test_too_little_memory_refuses_the_load_before_anything_stops(self):
        """Compact and Balanced ask their cache whole: a Load the box has no room for stopped the lane that served, for an engine
        that stopped once its weights were read (review of v1.72.0). Maximum takes what it finds, down to its minimum."""
        r = run(self, PAGE + r"""
        feed({config: CONFIG, units: units('qwen38-sglang.service'), lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')})}), room: room(60000, 'qwen38-sglang.service')});
        askJourney(target);
        const seen = () => ({choices: [...$('sh-nano-budget').options].map(o => o.textContent), said: txt('sh-nano-memory'), go: $('sh-go').disabled,
          status: txt('sh-status')});
        const out = {short: seen()};
        $('sh-nano-window').value = '256k'; $('sh-nano-budget').value = 'compact'; $('sh-nano').onchange();
        out.compact = seen();
        feed({room: room(90000, 'qwen38-sglang.service')});       // a program closed
        $('sh-nano-window').value = '1m'; $('sh-nano-budget').value = 'dedicated'; $('sh-nano').onchange();
        out.smaller = seen();
        feed({room: room(118000, 'qwen38-sglang.service')});      // and another
        out.after = seen();
        // the box filled again while the switch downloaded: the lane that serves is not stopped for a start that would fail
        feed({room: room(60000, 'qwen38-sglang.service')});
        const stop = SHEET.steps.find(s => s.name === 'unit' && s.params.verb === 'stop');
        out.before = [roomBeforeStop(SHEET, stop), roomBeforeStop({...SHEET, muse: {muse_window: '256k', muse_memory: 'compact'}}, stop)];
        report(out);
        """)
        self.assertEqual(r["short"]["choices"][1:], ["Balanced · 70.3 GiB · does not fit now", "Maximum · 97.7 GiB · does not fit now"])
        self.assertIn("Balanced needs 70.4 GiB and 4.0 GiB beside it, and the box would have 58.5 GiB once Qwen3.8 27B NVFP4 · RadixArk stops: 15.8 GiB short."
                      " The largest other holders: python3 25.0 GiB. Choose a smaller window, or close what is not needed.", r["short"]["said"])
        self.assertTrue(r["short"]["go"])
        self.assertEqual(r["short"]["status"], "Too little memory for Balanced now: choose a smaller window, or close what is not needed. Nothing has stopped.")
        self.assertEqual((r["compact"]["go"], r["compact"]["choices"][0]), (False, "Compact · 39.1 GiB"))
        self.assertIn("The box would keep about 19.5 GiB free.", r["compact"]["said"])
        self.assertEqual(r["smaller"]["choices"][1:], ["Balanced · 70.3 GiB", "Maximum · 97.7 GiB · smaller now"])
        self.assertIn("It takes 97.7 GiB from an empty box, and this one would have 87.8 GiB once Qwen3.8 27B NVFP4 · RadixArk stops: it starts with a smaller cache.",
                      r["smaller"]["said"])
        self.assertFalse(r["smaller"]["go"])
        self.assertEqual((r["after"]["choices"][1:], r["after"]["go"]), (["Balanced · 70.3 GiB", "Maximum · 97.7 GiB"], False))
        self.assertIn("Maximum needs 78.2 GiB and 4.0 GiB beside it", r["before"][0])
        self.assertIsNone(r["before"][1])

    def test_what_to_choose_smaller_is_what_fits(self):
        """At 1M, Compact is closed: "Choose a smaller setting" led nowhere where 128K on Compact would have fitted (review of
        v1.72.0). And a room the cockpit could not read is not a checkpoint nobody measured."""
        r = run(self, PAGE + r"""
        const todo = free => { feed({config: CONFIG, units: units('qwen38-sglang.service'), lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')})}), room: free && room(free, 'qwen38-sglang.service')});
          return ['1m', '256k'].map(w => museRoomTodo(target, w, [])); };
        const out = {window: todo(60000), setting: todo(78000), none: todo(30000)};
        F.room = null; askJourney(target); out.unread = txt('sh-nano-memory');
        report(out);
        """)
        W, S, C = ("Choose a smaller window, or close what is not needed.", "Choose a smaller setting, or close what is not needed.", "Close what is not needed.")
        self.assertEqual((r["window"], r["setting"], r["none"]), ([W, S], [S, S], [C, C]))
        self.assertEqual(r["unread"], "Several long conversations at once.")

    def test_the_settings_in_force_are_said_and_a_checkpoint_not_measured_says_so(self):
        r = run(self, PAGE + r"""
        serves('1m', 'dedicated');
        feed({room: room(20000, unit)});
        lastAges.engine_info = 1;          // what the engine says is of this life of it
        askJourney(target);
        const out = {status: txt('sh-status'), go: $('sh-go').disabled, tokens: txt('sh-nano-oc'), choices: [...$('sh-nano-budget').options].map(o => o.textContent)};
        closeSheet();
        askJourney('muse-glimmer-derisked');
        out.derisked = {choices: [...$('sh-nano-budget').options].map(o => o.textContent), said: txt('sh-nano-memory')};
        report(out);
        """)
        self.assertEqual((r["status"], r["go"]), ("Muse Glimmer 1.5 30B is using these settings. Change an option to reload.", True))
        self.assertIn("Current shared cache · 2,000,000 tokens.", r["tokens"])
        self.assertEqual(r["choices"][2], "Maximum · 97.7 GiB", "it serves with it now")
        self.assertEqual(r["derisked"]["choices"], ["Compact · up to 512K", "Balanced", "Maximum"])
        self.assertIn("not measured yet", r["derisked"]["said"])

    def test_the_nanos_window_finds_every_setting_open_again(self):
        r = run(self, PAGE + r"""
        const NU = MISTRAL_5_NANO_UNIT, nano = {window: '1m', budget: 'dedicated', windows: {'1m': {tokens: 1048576, memory: {compact: 0.66, shared: 0.74, dedicated: 0.82}, compaction: 1019808}}};
        const u = units('qwen38-sglang.service'); u.units[NU] = {active: 'inactive', enabled: 'disabled'};
        feed({config: CONFIG, units: u, lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')}), [NU]: eng('stopped', {target: 'mistral-5-nano', nano})})});
        askJourney(target);
        const muse_ = [...$('sh-nano-budget').options].map(o => o.disabled);
        closeSheet();
        askJourney('mistral-5-nano');
        report({muse_, nano: [...$('sh-nano-budget').options].map(o => o.disabled), boot: $('sh-nano-boot-row').hidden, value: $('sh-nano-budget').value});
        """)
        self.assertEqual(r, {"muse_": [True, False, False], "nano": [False, False, False], "boot": False, "value": "dedicated"})


if __name__ == "__main__":
    unittest.main()

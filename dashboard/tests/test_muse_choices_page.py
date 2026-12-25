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
    const serves = (window, memory, extra = {}) => { const own = WINDOWS[window].memory[memory];
      feed({config: CONFIG, units: units(unit), lifecycle: life({[unit]: eng('ready', {target, muse: muse(window, memory)})}),
            engine_info: {served_target: target, info: {version: '0.0.0.dev1+g871b8b40b', context_length: WINDOWS[window].tokens,
              mem_fraction_static: own.share, max_total_num_tokens: own.pool || 2000000, ...extra}}}); };
    const run_ = s => s.map(x => x.name === 'unit' ? x.params.verb + ' ' + x.params.unit : x.name);
    const NEED = {'muse-glimmer 256k compact': 40000, 'muse-glimmer 256k shared': 72000, 'muse-glimmer 256k dedicated': 100000,
                  'muse-glimmer 1m shared': 72000, 'muse-glimmer 1m dedicated': 100000};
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
        what it started with."""
        r = run(self, PAGE + r"""
        serves('256k', 'compact', {context_length: 1048576, mem_fraction_static: 0.54});
        report(run_(laneJourneySteps(target, {muse_window: '256k', muse_memory: 'compact'})));
        """)
        self.assertEqual(r[-1], "restart qwen38-muse-glimmer.service")
        self.assertNotIn("stop qwen38-muse-glimmer.service", r)

    def test_the_card_offers_to_change_them_while_it_serves(self):
        r = run(self, PAGE + r"""
        serves('1m', 'shared');
        showView('lanes');
        const load = LCARDS.get(unit).load;
        report({text: load.textContent, hidden: load.hidden, kind: laneKind(unit)});
        """)
        self.assertEqual(r, {"text": "Change context & memory", "hidden": False, "kind": "Text and images, 1M context"})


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
        self.assertIn("1,048,576 tokens including the answer. OpenCode 2 normally compacts near 694,450. Shared cache · 1,064,960 tokens.", first["tokens"])
        self.assertEqual(small["choices"][0], ["Compact · 39.1 GiB", False])
        self.assertEqual(small["plan"], {"muse_window": "256k", "muse_memory": "compact"})
        self.assertIn("262,144 tokens including the answer.", small["tokens"])
        self.assertEqual((back["window"], back["memory"], back["plan"]), ("1m", "shared", {"muse_window": "1m", "muse_memory": "shared"}))

    def test_too_little_memory_is_told_with_the_numbers_and_never_refused(self):
        """An SGLang lane sizes its cache to what it finds: it starts, smaller."""
        r = run(self, PAGE + r"""
        feed({config: CONFIG, units: units('qwen38-sglang.service'), lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
              [unit]: eng('stopped', {target, muse: muse('1m', 'shared')})}), room: room(60000, 'qwen38-sglang.service')});
        askJourney(target);
        const seen = () => ({choices: [...$('sh-nano-budget').options].map(o => o.textContent), said: txt('sh-nano-memory'), go: $('sh-go').disabled});
        const out = {short: seen()};
        feed({room: room(118000, 'qwen38-sglang.service')});      // a program closed
        out.after = seen();
        report(out);
        """)
        self.assertEqual(r["short"]["choices"][1:], ["Balanced · 70.3 GiB · tight now", "Maximum · 97.7 GiB · tight now"])
        self.assertIn("Balanced takes 70.4 GiB from an empty box, and this one would have 58.5 GiB once", r["short"]["said"])
        self.assertIn("it would start with a smaller cache. The largest other holders: python3 25.0 GiB. Choose a smaller setting", r["short"]["said"])
        self.assertFalse(r["short"]["go"])
        self.assertEqual(r["after"]["choices"][1:], ["Balanced · 70.3 GiB", "Maximum · 97.7 GiB"])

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
        self.assertNotIn("tight now", r["choices"][2], "it serves with it now")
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

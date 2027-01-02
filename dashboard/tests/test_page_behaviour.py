#!/usr/bin/env python3
"""What the cockpit page does, run: its scripts in node, on a DOM built from the page's
own markup (pagejs.py, fakedom.js).

Each class is one defect found in a review of the page (v1.18.6 on 2026-09-24, the video
lane in September 2026), reproduced before it was fixed, and carried over to the page as
it was rebuilt: the page said things that were not true, kept doing work nobody asked
for, or lost a control under a person's finger. State reaches the page the way the
server's event stream delivers it: one payload through apply().
"""
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pagejs  # noqa: E402

# Shared by the bodies below: a state payload the way the server wraps it, and text reads.
HELPERS = r"""
const wrap = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, {data: v, ts: Date.now() / 1000}]));
const feed = o => apply(wrap(o));
const txt = id => ($(id) ? $(id).textContent : null);
const CONFIG = {version: '1.1.2', dry_run: false, usable_frac: 0.92, periods: {}};
const UNITS = {units: {'qwen38-sglang.service': {active: 'active', enabled: 'enabled'},
                       'qwen38-flash.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-image.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-video.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-kolibri.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-nemotron.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-nemotron-super.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-flash-local.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-ornith-122b.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-flash-unsloth.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-image-h3.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-transcribe.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-lfm25.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-lfm3.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-inkling.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-muse-glimmer.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-qwen4-35b.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-qwen4-35b-fp8.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-cyber-frost-35b.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-mistral-5-nano.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-deepseek-v41.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-embed.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-clipstral.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-ocr.service': {active: 'inactive', enabled: 'disabled'},
                       'qwen38-keepalive.service': {active: 'active', enabled: 'enabled'}}};
const life = (engines, extra) => Object.assign({engines, events: [], blocked: {}}, extra || {});
const eng = (state, extra) => Object.assign({state, target: 'stock', elapsed: 600}, extra || {});
const toastText = () => txt('toasts');
// a button off: disabled, or aria-disabled (a task's main button off stays in the Tab order, accessibility audit)
const isOff = id => !!($(id).disabled || $(id).getAttribute('aria-disabled') === 'true');
"""
SCRIPTS = pagejs.SCRIPTS


def run(test, body, **kw):
    kw.setdefault("scripts", SCRIPTS)
    return pagejs.run(test, HELPERS + body, **kw)


def css_rules(css=None):
    """(selector, [enclosing @media conditions], declarations) for every rule of the page's
    stylesheet, comments dropped."""
    css = css if css is not None else (pagejs.STATIC / "css" / "cockpit.css").read_text()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, stack, buf, i = [], [], "", 0
    while i < len(css):
        ch = css[i]
        if ch == "{":
            head = buf.strip()
            buf = ""
            if head.startswith("@media") or head.startswith("@supports"):
                stack.append(head)
            elif head.startswith("@"):
                depth, j = 1, i + 1       # @keyframes, @font-face: skip the whole block
                while depth:
                    depth += {"{": 1, "}": -1}.get(css[j], 0)
                    j += 1
                i = j - 1
            else:
                end = css.index("}", i)
                out.append((head, list(stack), css[i + 1:end].strip()))
                i = end
        elif ch == "}":
            if stack:
                stack.pop()
            buf = ""
        else:
            buf += ch
        i += 1
    return out


class AWedgeSaysWhatHappensNext(unittest.TestCase):
    """The page said "the autoheal belt restarts it after its grace period" of every wedged
    engine, and the belt is off unless COCKPIT_AUTOHEAL=1: on a default install nothing
    restarts it, and waiting for it is the wrong move."""

    BODY = r"""
    feed({config: Object.assign({}, CONFIG, %s), units: UNITS.units ? UNITS : {}, lifecycle: life({'qwen38-sglang.service': eng('wedged')})});
    report({banner: txt('banners')});
    """

    def test_off_by_default_it_does_not_promise_a_restart(self):
        r = run(self, self.BODY % "{autoheal: false}")
        self.assertNotIn("belt restarts it", r["banner"])
        self.assertIn("Nothing restarts it by itself", r["banner"])
        self.assertIn("COCKPIT_AUTOHEAL=1", r["banner"])

    def test_armed_it_says_the_belt_restarts_it(self):
        r = run(self, self.BODY % "{autoheal: true, autoheal_grace_s: 120}")
        self.assertIn("autoheal belt restarts it", r["banner"])
        self.assertIn("2 min", r["banner"])

    def test_autoheal_cannot_promise_a_retry_if_the_loader_needs_a_manual_check(self):
        body = self.BODY.replace("eng('wedged')", "eng('wedged', {manual_retry:true})")
        r = run(self, body % "{autoheal: true, autoheal_grace_s: 120}")
        self.assertNotIn("belt restarts it", r["banner"])
        self.assertIn("retry from Lanes", r["banner"])



class TheKolibriLaneIsSaidAsItIs(unittest.TestCase):
    """The Kolibri lane in the page (review of 2026-10-14): one prompt is capped by the engine's
    window as well as by the pool (a 2.2M-token pool read "about 1.8M tokens" where vLLM refuses
    past 262,144), and the actions its vLLM has no route for are refused with why, not offered
    to fail."""

    KOLIBRI = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-kolibri.service'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, units: U, lifecycle: life({'qwen38-kolibri.service': eng('ready', {target: 'kolibri'})})});
    """

    def test_one_prompt_is_capped_by_the_engines_window(self):
        r = run(self, r"""
        F.pool = 2168247; F.ceiling = 0; F.window = 262144; const kolibri = singleLimit();
        F.pool = 888000; F.window = 1010000; const q1m = singleLimit();
        F.pool = 420000; F.ceiling = 250000; F.window = 262144; const flash = singleLimit();
        report({kolibri, q1m, flash});
        """)
        self.assertEqual((r["kolibri"], r["q1m"], r["flash"]), (262144, round(888000 * 0.92), 250000))

    def test_what_its_vllm_has_no_route_for_is_refused_with_why(self):
        r = run(self, self.KOLIBRI + r"""
        askAction('flush_cache', {}, []);
        report({toast: toastText(), fit: cannotWhy('fit_opencode'),
                smoke: cannotWhy('smoke'), sheet: !$('scrim').hidden});
        """)
        self.assertIn("no cache flush route", r["toast"])
        self.assertIn("nothing to fit", r["fit"])
        self.assertEqual(r["smoke"], "", "the smoke probe works there")
        self.assertFalse(r["sheet"], "no confirmation sheet opened for an action that can only fail")

    def test_abort_all_is_offered_there_through_the_proxy(self):
        # refused "has no route that aborts its generations" since the proxy stops vLLM's too (v1.40.3), while the Machine
        # view said so of the memory floor's stop (found 2026-11-30)
        r = run(self, self.KOLIBRI + r"""
        askAction('abort_all', {}, []);
        report({sheet: !$('scrim').hidden, toast: toastText(), why: cannotWhy('abort_all'), lede: txt('sh-lede')});
        """)
        self.assertEqual((r["sheet"], r["toast"], r["why"]), (True, "", ""))
        self.assertIn("vLLM, the proxy closes each connection it relays", r["lede"])

    def test_traffic_says_kolibri_serves_and_reads_its_own_cache(self):
        r = run(self, self.KOLIBRI + r"""
        feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0, num_tokens: 2000000, num_used_tokens: 500000}]}});
        feed({metrics: {lane: null}, decode: {lane: null}});    // what the server sends on this lane
        report({verdict: txt('wm-verdict'), acc: txt('tr-acc'), kv: txt('tr-kv')});
        """)
        self.assertIn("serves on vLLM", r["verdict"])
        # its name as every other view says it (LANE_NAME): a copy said "Kolibri" and "Nemotron"
        self.assertIn("The Kolibri-1 lane serves on vLLM", r["verdict"])
        self.assertNotIn("No text engine is serving", r["verdict"])
        self.assertEqual((r["acc"], r["kv"]), ("no draft model", "25.0 %"))

    def test_the_probe_line_says_it_does_not_run_there(self):
        # the canary skips on Kolibri, and the page showed the last Qwen lane's result as its own:
        # "ok, 0.4 s" or "2 failures in a row: URLError" (found in review, 2026-10-14)
        out = {}
        for name, canary in (("ok", "{skipped: true, why: WHY, last_ok: 1700000000, latency: 0.4, fails: 0}"),
                             ("fail", "{skipped: true, why: WHY, last_ok: 1700000000, fails: 2, last_err: 'URLError'}")):
            out[name] = run(self, self.KOLIBRI + r"""
            const WHY = "the Kolibri-1 lane is checked by vLLM's own /health, not by a generation";
            feed({canary: %s});
            report({line: txt('px-probe'), last: txt('px-last')});
            """ % canary)
        for r in out.values():
            self.assertIn("not run", r["line"])
            self.assertIn("vLLM's own /health", r["line"])
            self.assertNotIn("ok, 0.4 s", r["line"])
            self.assertNotIn("failures in a row", r["line"])
            self.assertEqual(r["last"], "none on the Kolibri-1 lane")

    def test_traffic_while_it_loads_says_it_serves_nothing_yet(self):
        r = run(self, r"""
        const U = JSON.parse(JSON.stringify(UNITS));
        U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        U.units['qwen38-kolibri.service'] = {active: 'active', enabled: 'enabled'};
        feed({config: CONFIG, units: U, lifecycle: life({'qwen38-kolibri.service': eng('loading-weights', {target: 'kolibri'})})});
        feed({metrics: {lane: null}, decode: {lane: null}});
        report({verdict: txt('wm-verdict'), cap: txt('wm-cap')});
        """)
        self.assertNotIn("serves on vLLM", r["verdict"])
        self.assertIn("loading", r["verdict"])

    def test_the_pool_guard_says_it_cannot_act_there_and_the_floor_how_it_does(self):
        # since v1.40.3 the floor stops vLLM's generations through the proxy, which closes their
        # connections; the pool guard still has no flush route there
        r = run(self, self.KOLIBRI + r"""
        const L = life({'qwen38-kolibri.service': eng('ready', {target: 'kolibri'})},
                       {pool_guard: {enabled: true, threshold: 0.6, fails: 0, flushes: 0}});
        feed({lifecycle: L, engine_fast: {mem_floor: {gib: 3, aborts: 0}}});
        report({floor: txt('mm-floor'), guard: txt('mm-guard')});
        """)
        self.assertEqual(r["floor"], "stops generations under 3 GiB through the proxy (on vLLM, by closing "
                                     "their connections), never fired")
        self.assertIn("not on the Kolibri-1 lane", r["guard"])

    def test_the_floor_banner_says_what_the_stop_did_no_more(self):
        # it said every generation stopped, clients cut and new requests held whatever the proxy did,
        # where it had cut none (code review, 2026-10-26): the cockpit's floor_said is what it says
        r = run(self, r"""
        const now = Date.now() / 1000;
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'})})});
        feed({engine_fast: {mem_floor: {gib: 3, aborts: 1, last_abort: now - 30, via: 'proxy',
              said: "every generation stopped through the proxy (2 cut, their clients retry, the others ended by SGLang's abort_all), and new ones wait for memory"}}});
        const proxy = txt('banners');
        feed({engine_fast: {mem_floor: {gib: 3, aborts: 1, last_abort: now - 30, via: 'proxy',
              said: "no generation ran through the proxy, and SGLang's abort_all ended the others"}}});
        const none = txt('banners');
        feed({engine_fast: {mem_floor: {gib: 3, aborts: 1, last_abort: now - 30, via: 'engine'}}});
        report({proxy, none, engine: txt('banners'), floor: txt('mm-floor')});
        """)
        self.assertIn("To keep the box out of a livelock: every generation stopped through the proxy (2 cut, "
                      "their clients retry", r["proxy"])
        self.assertIn("new ones wait for memory.", r["proxy"])
        self.assertIn("no generation ran through the proxy, and SGLang's abort_all ended the others.", r["none"])
        self.assertNotIn("cut", r["none"])
        self.assertNotIn("wait", r["none"])
        self.assertIn("every generation was aborted", r["engine"])
        self.assertNotIn("cut", r["engine"])
        self.assertEqual(r["floor"], "stops generations under 3 GiB through the proxy, fired 1 time")

    def test_the_floor_belts_line_wraps_like_the_guards(self):
        # its line is longer than the row, and it was cut with an ellipsis on the Machine view
        # where the guard's wraps (the reference box, v1.29.0, 2026-10-14)
        r = run(self, r"""report({floor: $('mm-floor').className, guard: $('mm-guard').className});""")
        self.assertIn("wrap", r["floor"].split())
        self.assertIn("wrap", r["guard"].split())

    def test_the_engine_row_names_the_engine(self):
        r = run(self, self.KOLIBRI + r"""
        feed({engine_info: {info: {version: 'vLLM 0.29.0', served_model_name: 'kolibri-1'}}});
        const kol = txt('eng-ver');
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        feed({engine_info: {info: {version: '0.5.21+cu130'}}});
        report({kol, qwen: txt('eng-ver'), label: $('eng-ver').previousElementSibling.textContent});
        """)
        self.assertEqual((r["kol"], r["qwen"], r["label"]), ("vLLM 0.29.0", "SGLang 0.5.21", "Engine"))

    def test_the_switch_sheet_says_what_a_kolibri_switch_does(self):
        r = run(self, self.KOLIBRI + r"""
        report({kol: EXPLAIN.switch({target: 'kolibri'}), q: EXPLAIN.switch({target: 'stock'})});
        """)
        self.assertNotIn("proxy ceiling", r["kol"], "the switch to Kolibri never touches it")
        self.assertIn("makes Kolibri-1 opencode's default model", r["kol"])
        self.assertNotIn("proxy ceiling", r["q"], "nor any other, since v1.18.7")
        self.assertIn("rewrites its unit and the opencode default model", r["q"])

    def test_on_a_qwen_lane_nothing_is_refused(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        report({abort: cannotWhy('abort_all'), flush: cannotWhy('flush_cache')});
        """)
        self.assertEqual((r["abort"], r["flush"]), ("", ""))


class EachVllmLaneIsSaidByItsOwnName(unittest.TestCase):
    """The page said "the Nemotron lanes" and "The Nemotron lane" for Bolt and for Super VL, one sentence for the two,
    and "the Kolibri lane" and "the Ornith lane" beside the official names of every other view: the probe's lines, the
    request id override, the pool guard and the actions their vLLM has no route for (found 2026-11-10). Each says the
    lane that serves, by its official name (2026-11-10), and its engine: the llama.cpp lane's pool guard read
    "armed at 60 % held" while that guard cannot flush it (v1.48, found by this test)."""

    SERVES = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['%(unit)s'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, units: U, lifecycle: life({'%(unit)s': eng('ready', {target: '%(target)s'})},
                                                    {pool_guard: {enabled: true, threshold: 0.6, fails: 0, flushes: 0}})});
    feed({canary: {skipped: true, last_ok: 1700000000, latency: 0.4, fails: 0},
          reqguard: {lane: null, override: null, state: 'ok', verdict: 'no abandoned request in this window', window: '10m',
                     guard: {}, zombies: {}}});
    report({probe: txt('px-probe'), last: txt('px-last'), override: txt('zg-override'), guard: txt('mm-guard'),
            flush: cannotWhy('flush_cache'), abort: cannotWhy('abort_all'), fit: cannotWhy('fit_opencode')});
    """
    LANES = (("qwen38-kolibri.service", "kolibri", "Kolibri-1"),
             ("qwen38-nemotron.service", "nemotron", "Nemotron 3.5 Bolt"),
             ("qwen38-nemotron-super.service", "nemotron-super", "Nemotron 3.5 Super VL"),
             ("qwen38-flash-local.service", "flash-local", "Qwen3.8 Flash-Next FP4-Local"),
             ("qwen38-ornith-122b.service", "ornith-122b", "Ornith 1.5 122B"),
             ("qwen38-flash-unsloth.service", "flash-unsloth", "Qwen3.8 Flash-Next Unsloth GGUF"),
             ("qwen38-lfm3.service", "lfm3", "Liquid AI LFM3"))

    def test_each_says_the_lane_that_serves(self):
        for unit, target, name in self.LANES:
            with self.subTest(name):
                r = run(self, self.SERVES % {"unit": unit, "target": target})
                self.assertEqual(r["probe"], f"not run: the {name} lane is checked by its own /health")
                self.assertEqual(r["last"], f"none on the {name} lane")
                self.assertEqual(r["override"], f"not on the {name} lane (an SGLang setting)")
                engine, cache = ("llama.cpp", "prompt") if unit == "qwen38-flash-unsloth.service" else ("vLLM", "prefix")
                self.assertEqual(r["guard"], f"not on the {name} lane: {engine} has no cache flush route, and evicts its "
                                             f"{cache} cache by itself")
                for k in ("flush", "fit"):
                    self.assertTrue(r[k].startswith(f"The {name} lane"), r[k])
                self.assertEqual(r["abort"], "", "the proxy stops its generations")
                said = json.dumps(r)
                self.assertEqual([x for _, _, x in self.LANES if x != name and x in said], [])


class TheLfm3LaneReadsAsAVllmLane(unittest.TestCase):
    """The Liquid AI LFM3 lane runs vLLM's own nightly, no drafter: the Traffic view reads its counters as the other vLLM
    lanes', says it serves on vLLM in its own name and that it runs no draft model, and Logs opens its container."""

    SERVES = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-lfm3.service'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, units: U, lifecycle: life({'qwen38-lfm3.service': eng('ready', {target: 'lfm3'})})});
    """

    def test_traffic_says_it_serves_on_vllm_with_no_draft_model(self):
        r = run(self, self.SERVES + r"""
        feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0, num_tokens: 2000000, num_used_tokens: 500000,
                                    accept_len: 3.5}]}});
        feed({metrics: {lane: null}, decode: {lane: null}});    // what the server sends on a vLLM lane
        report({verdict: txt('wm-verdict'), cap: txt('wm-cap'), acc: txt('tr-acc'), kv: txt('tr-kv')});
        """)
        self.assertEqual(r["verdict"], "The Liquid AI LFM3 lane serves on vLLM: its counters come with the next read.")
        self.assertEqual(r["cap"], "Liquid AI LFM3: vLLM")
        self.assertEqual((r["acc"], r["kv"]), ("no draft model", "25.0 %"))

    def test_logs_opens_its_container(self):
        r = run(self, self.SERVES + r"""
        __fetch = async () => __response(200, {lines: []});
        showView('logs'); await __settle();
        report($('log-src').value);
        """)
        self.assertEqual(r, "qwen38-lfm3")

    def test_logs_offers_its_container_and_its_journal(self):
        r = run(self, r"""report([...$('log-src').options].map(o => o.value));""")
        self.assertIn("qwen38-lfm3", r)
        self.assertIn("qwen38-lfm3.service", r)


class TheTranscribeLaneServesNoText(unittest.TestCase):
    """The NVIDIA Nemotron Transcribe lane holds the GPU but serves no text, on its own port: the
    text engine's panel stays closed, Smoke, Flush and Abort are refused with the reason, and Now
    says no text lane serves. textReady() counted it before (review of 2026-11-19): the actions
    stayed allowed against the closed :30000 and Now read "reading the lane that serves…"."""

    SERVES = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-transcribe.service'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, units: U, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
    """

    WHY = "The NVIDIA Nemotron Transcribe lane is serving: this talks to the text engine, which is not running."

    def test_text_ready_is_false_the_reason_names_the_lane_and_the_traffic_caption_says_it(self):
        r = run(self, self.SERVES + r"""
        report({ready: textReady(), why: noEngineWhy(), trCap: txt('tr-cap')});
        """)
        self.assertEqual(r, {"ready": False, "why": self.WHY,
                             "trCap": "no text engine: the NVIDIA Nemotron Transcribe lane serves"})

    def test_smoke_flush_and_abort_are_disabled_with_that_reason(self):
        r = run(self, self.SERVES + r"""
        openMenu(); applyBusy();
        report([...document.querySelectorAll('#menu-list [data-act]')]
          .filter(b => ['smoke', 'flush_cache', 'abort_all'].includes(b.dataset.act))
          .map(b => [b.dataset.act, b.disabled, b.title]));
        """)
        self.assertEqual([x[0] for x in r], ["smoke", "flush_cache", "abort_all"])
        for act, disabled, title in r:
            self.assertEqual((disabled, title), (True, self.WHY), r)

    def test_the_engine_facts_panel_stays_closed_and_says_why(self):
        r = run(self, self.SERVES + r"""
        renderEngineFacts();
        report({factsHidden: $('eng-facts').hidden, down: txt('eng-down')});
        """)
        self.assertEqual(r, {"factsHidden": True,
                             "down": "The NVIDIA Nemotron Transcribe lane is serving, so there is no text engine: it answers on its own port."})

    def test_now_says_no_text_lane_serves(self):
        r = run(self, self.SERVES + r"""
        location.hostname = '127.0.0.1';
        feed({engine_info: {served_target: 'transcribe', info: {served_model_name: ''}},
              api: {known: true, port: 30001, bind: '127.0.0.1', tls: false, client_keys: false,
                    key_file: '/home/u/.config/qwen38/api-key', addresses: []}});
        report(txt('api-facts'));
        """)
        self.assertIn("Modelno text lane serves now", r)

    def test_logs_opens_its_container(self):
        """defaultLogSource() had no branch for the transcribe lane: with it serving, Logs opened
        qwen38-sglang's container (review of 2026-11-19)."""
        r = run(self, self.SERVES + r"""
        __fetch = async () => __response(200, {lines: []});
        showView('logs'); await __settle();
        report($('log-src').value);
        """)
        self.assertEqual(r, "qwen38-transcribe")



class EveryLanesLogsOpenItsContainer(unittest.TestCase):
    def test_each_lane_that_serves_opens_its_own_container(self):
        """defaultLogSource() names each lane's container by a branch of its own, and a lane added without one fell back
        to the 27B's container: the transcribe lane (review of 2026-11-19), then the Qwen4 35B-A3B lane (code review of
        v1.62.0). Every lane of the rack that runs in a container, serving alone: Logs opens that container."""
        r = run(self, r"""
        __fetch = async () => __response(200, {lines: []});
        const out = {};
        for (const u of LANE_UNITS) {
          if (isImageLane(u) || u === VIDEO_UNIT) continue;          // no container of their own: their journal
          if (BESIDE_UNITS.has(u)) continue;                         // beside the lane that serves, never it: a branch of their own
          const U = JSON.parse(JSON.stringify(UNITS));
          for (const k of Object.keys(U.units)) if (k !== 'qwen38-keepalive.service') U.units[k] = {active: 'inactive', enabled: 'disabled'};
          U.units[u] = {active: 'active', enabled: 'enabled'};
          feed({config: CONFIG, units: U, lifecycle: life({[u]: eng('ready', {target: (LANE_TARGETS[u] || ['stock'])[0]})})});
          out[u] = defaultLogSource();
        }
        report(out);
        """)
        self.assertGreaterEqual(len(r), 12, r)
        for unit, src in r.items():
            with self.subTest(unit=unit):
                self.assertEqual(src, unit[:-len(".service")])

class TheTranscribeLaneOnNow(unittest.TestCase):
    """The lane that serves speech to text was treated as a text lane by the Now view: the capsule
    said ready while the Activity panel said "Requests: 0, nothing running" and "KV pool held:
    waiting for the engine", and nothing on the screen showed the lane transcribing (review of
    v1.53.0, 2026-11-19, finding 1). The engine reads stay on the text port, which this lane's
    Conflicts= close: its own port is the one to show."""

    SERVES = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-transcribe.service'] = {active: 'active', enabled: 'enabled'};
    const api = {known: true, port: 30001, bind: '127.0.0.1', tls: false, client_keys: false,
                 key_file: '/home/u/.config/qwen38/box.key', addresses: [],
                 transcribe: {installed: true, base: 'http://127.0.0.1:30036', port: 30036}};
    feed({config: CONFIG, units: U, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})}),
          api: api, engine_info: {served_target: 'transcribe', info: {served_model_name: ''}}});
    """
    BOOT = SERVES.replace("eng('ready', {target: 'transcribe'})", "eng('loading-weights', {target: 'transcribe'})")
    DEGRADED = SERVES.replace("eng('ready', {target: 'transcribe'})", "eng('degraded', {target: 'transcribe'})")

    def test_the_activity_panel_says_speech_to_text_and_where_it_listens(self):
        r = run(self, self.SERVES + r"""
        report({title: txt('act-title'), v: txt('act-v'), k: txt('act-k'), facts: txt('act-facts')});
        """)
        self.assertEqual(r["title"], "Speech to text")
        self.assertEqual(r["v"], "on its own port")
        self.assertIn("does not relay it", r["k"])
        self.assertIn("http://127.0.0.1:30036", r["facts"])
        self.assertNotIn("waiting for the engine", r["facts"])
        self.assertNotIn("nothing running", r["facts"])

    def test_the_capsule_says_speech_to_text_not_a_kv_pool(self):
        r = run(self, self.SERVES + r"""report(txt('serving-sub'));""")
        self.assertIn("speech to text, on its own port", r)
        self.assertNotIn("KV pool", r)
        self.assertIn("up 10 min", r)

    def test_connect_a_client_offers_its_own_address_routes_and_a_copyable_test(self):
        r = run(self, self.SERVES + r"""
        let copied = null; navigator.clipboard.writeText = async t => { copied = t; };
        const icons = [...$('api-facts').querySelectorAll('.copy-icon')];
        const labels = icons.map(b => b.getAttribute('aria-label'));
        const b = icons.find(x => x.getAttribute('aria-label') === 'Copy a transcribe test');
        b.click(); await __settle();
        report({facts: txt('api-facts'), labels, copied});
        """)
        self.assertIn("http://127.0.0.1:30036", r["facts"])
        self.assertIn("/v1/audio/transcriptions", r["facts"])
        self.assertIn("does not relay this lane", r["facts"])
        self.assertIn("503", r["facts"])
        self.assertIn("Copy a transcribe test", r["labels"])
        self.assertNotIn("Copy a test", r["labels"])
        self.assertIn("curl -s http://127.0.0.1:30036/v1/audio/transcriptions -H @-", r["copied"])
        self.assertIn("-F file=@meeting.wav -F language=fr", r["copied"])
        self.assertIn("$(cat /home/u/.config/qwen38/box.key)", r["copied"])

    def test_while_a_text_lane_serves_no_transcribe_rows(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'})}),
              api: {known: true, port: 30001, bind: '127.0.0.1', tls: false, client_keys: false,
                    key_file: '/home/u/.config/qwen38/box.key', addresses: [],
                    transcribe: {installed: true, base: 'http://127.0.0.1:30036', port: 30036}},
              engine_info: {served_target: 'stock', info: {served_model_name: 'qwen3.8-27b'}}});
        const labels = [...$('api-facts').querySelectorAll('.copy-icon')].map(b => b.getAttribute('aria-label'));
        report({facts: txt('api-facts'), labels});
        """)
        self.assertNotIn("30036", r["facts"])
        self.assertNotIn("Copy a transcribe test", r["labels"])
        self.assertIn("Copy a test call", r["labels"])

    def test_while_the_lane_boots_no_transcribe_test_is_offered(self):
        """"Copy a transcribe test" was offered as soon as the lane was not stopped, so during its boot
        the copied curl failed, connection refused on its port: it is offered only at ready or degraded,
        like the capsule (second review of v1.53.0, 2026-11-19)."""
        r = run(self, self.BOOT + r"""
        const labels = [...$('api-facts').querySelectorAll('.copy-icon')].map(b => b.getAttribute('aria-label'));
        report({facts: txt('api-facts'), labels});
        """)
        self.assertNotIn("Copy a transcribe test", r["labels"])
        self.assertNotIn("30036", r["facts"])

    def test_at_degraded_the_transcribe_test_is_offered(self):
        r = run(self, self.DEGRADED + r"""
        report([...$('api-facts').querySelectorAll('.copy-icon')].map(b => b.getAttribute('aria-label')));
        """)
        self.assertIn("Copy a transcribe test", r)



class ThePoolLegendNamesNoLaneWhenNoneServes(unittest.TestCase):
    """The reservoir's legend named a "lane" segment while no lane served: its first item read
    "lane, GPU allocations: 0.0 GiB" of nothing (review of v1.53.0, 2026-11-19)."""

    def test_the_legend_says_gpu_allocations_alone(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('stopped')}),
              machine: {mem: {MemTotal: 128e9, MemAvailable: 100e9, Cached: 5e9, SwapTotal: 0, SwapFree: 0}},
              gpu: {procs: []}});
        report(txt('pool-legend'));
        """)
        self.assertIn("GPU allocations", r)
        self.assertNotIn("lane, GPU allocations", r)

    def test_a_serving_lane_keeps_its_name_in_the_legend(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')}),
              machine: {mem: {MemTotal: 128e9, MemAvailable: 100e9, Cached: 5e9, SwapTotal: 0, SwapFree: 0}},
              gpu: {procs: [{mem: '40000 MiB'}]}});
        report(txt('pool-legend'));
        """)
        self.assertIn("RadixArk, GPU allocations", r)


class TheLoadWeighsItsOwnJourney(unittest.TestCase):
    """v1.70.2 (code review and verifier): the Load's verdict is weighed for the journey it runs: the lanes beside that its
    journey stops first give their memory back (a lane that takes the box alone stops them all), and a lane whose share
    changes with its target (Kolibri: FP8 0.80, NVFP4 0.55) is weighed by the target it loads."""

    def page(self, target, unit, room, beside_up=()):
        return run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS)), args = %s;
        units.units['qwen38-sglang.service'] = {active: 'active', enabled: 'enabled'};
        units.units[args.unit] = {active: 'inactive', enabled: 'disabled'};
        const lifes = {'qwen38-sglang.service': eng('ready', {target: 'stock'}),
                       [args.unit]: eng('stopped', {target: args.installed || args.target})};
        for (const b of args.beside) { units.units[b] = {active: 'active', enabled: 'enabled'}; lifes[b] = eng('ready'); }
        const now = Date.now() / 1000;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now}, lifecycle: {data: life(lifes), ts: now},
               room: {data: args.room, ts: now}});
        showView('lanes');
        askJourney(args.target);
        report({open: !$('scrim').hidden, toast: toastText(),
                steps: [...$('sh-journey').children].map(li => li.textContent)});
        """ % json.dumps({"target": target, "unit": unit, "room": room, "beside": list(beside_up),
                          "installed": room.get("installed")}))

    def test_a_lane_that_takes_the_box_alone_counts_the_lanes_beside_it_stops(self):
        room = {"serving": "qwen38-sglang.service", "avail_mib": 4096, "keep_mib": 4096, "mem_total_mib": 124546,
                "holders": [], "side_holds_mib": {"qwen38-ocr.service": 13312, "qwen38-clipstral.service": 5120},
                "units": {"qwen38-deepseek-v41.service": {"fits": False, "verdict": "no", "free_after_mib": 102400,
                                                          "short_mib": 16384, "need_mib": 114688, "kind": "fixed"}}}
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service", room,
                      beside_up=("qwen38-ocr.service", "qwen38-clipstral.service"))
        self.assertTrue(r["open"], r["toast"])
        self.assertTrue(any("Stop" in st and "OCR" in st for st in r["steps"]), r["steps"])
        # the driver's own memory for the engines comes back too once none is left on the GPU: 116.7 GiB, 116 asked
        tight = dict(room, driver_extra_mib=700, driver_extra_sides=["qwen38-ocr.service"],
                     units={"qwen38-deepseek-v41.service": dict(room["units"]["qwen38-deepseek-v41.service"], free_after_mib=100000)})
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service", tight,
                      beside_up=("qwen38-ocr.service", "qwen38-clipstral.service"))
        self.assertTrue(r["open"], r["toast"])
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service", dict(tight, driver_extra_sides=None),
                      beside_up=("qwen38-ocr.service", "qwen38-clipstral.service"))
        self.assertFalse(r["open"], "another program stays on the GPU: that memory is not counted")
        # without those lanes beside, the same numbers do not fit
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service", dict(room, side_holds_mib={}))
        self.assertFalse(r["open"])
        self.assertIn("short.", r["toast"])

    def test_kolibri_is_weighed_by_the_target_it_loads(self):
        room = {"serving": "qwen38-sglang.service", "avail_mib": 4096, "keep_mib": 4096, "mem_total_mib": 124546,
                "holders": [], "side_holds_mib": {}, "installed": "kolibri",
                "units": {"qwen38-kolibri.service": {"fits": False, "verdict": "no", "free_after_mib": 81920,
                                                     "short_mib": 24885, "need_mib": 102709, "kind": "share", "share": 0.8,
                                                     "extra_mib": 3072, "target_shares": {"kolibri": 0.8, "kolibri-nvfp4": 0.55}}}}
        r = self.page("kolibri-nvfp4", "qwen38-kolibri.service", room)
        self.assertTrue(r["open"], "NVFP4, 0.55: 71.6 GiB and 4 beside fit in 80 " + r["toast"])
        r = self.page("kolibri", "qwen38-kolibri.service", room)
        self.assertFalse(r["open"])
        self.assertIn("short.", r["toast"])
        # the installed target with its share lowered by a drop-in, 0.60: the cockpit weighed that one, not the table's 0.80
        lowered = {**room["units"]["qwen38-kolibri.service"], "share": 0.6, "need_mib": 77800, "verdict": "fits", "fits": True, "short_mib": 0}
        r = self.page("kolibri", "qwen38-kolibri.service", dict(room, units={"qwen38-kolibri.service": lowered}))
        self.assertTrue(r["open"], r["toast"])
        # a share lane whose other target has no share in the table: no verdict, its start checks itself
        room2 = dict(room, units={"qwen38-kolibri.service": {k: x for k, x in room["units"]["qwen38-kolibri.service"].items()
                                                             if k != "target_shares"}})
        r = self.page("kolibri-nvfp4", "qwen38-kolibri.service", room2)
        self.assertTrue(r["open"], r["toast"])

    NANO = r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'512k', budget:'dedicated', windows:{
          '512k':{tokens:524288, memory:{compact:0.635, shared:0.74, dedicated:0.82}, compaction:400000}}};
        const now = Date.now() / 1000, units = JSON.parse(JSON.stringify(UNITS));
        // 107.2 GiB once it stops, where Maximum asks 107.7 to start: it serves with it all the same
        const v = {fits: false, verdict: 'no', free_after_mib: 109773, short_mib: 547, need_mib: 106224, kind: 'share', share: 0.82,
                   extra_mib: 4096};
        const room = {serving: unit, avail_mib: 7168, holders: [], mem_total_mib: 124546, keep_mib: 4096, units: {[unit]: v}};
    """

    def test_what_starts_nothing_is_never_refused_for_room(self):
        """Second code review of v1.70.2: "Set Nano at boot" is one switch step, no start: its button was greyed with "Too
        little memory". And the budget the Nano serves with now was said not to fit."""
        r = run(self, self.NANO + r"""
        units.units[unit] = {active: 'active', enabled: 'disabled'};
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               lifecycle: {data: life({[unit]: eng('ready', {target, nano})}), ts: now}, room: {data: room, ts: now}});
        F.machine = {mem: {MemTotal: 127535268 * 1024}};
        showView('lanes');
        askJourney(target);
        $('sh-nano-boot').checked = true; $('sh-nano').onchange();
        const steps = SHEET.steps.map(s => s.name === 'unit' ? s.params.verb : s.name);
        report({steps, bootOnly: nanoBootOnly(SHEET.steps), go: $('sh-go').disabled, status: txt('sh-status'),
                maxi: Array.from($('sh-nano-budget').options, o => o.textContent)[2]});
        """)
        self.assertTrue(r["bootOnly"], r)
        self.assertFalse(r["go"], r)
        self.assertNotIn("Too little memory", r["status"])
        self.assertNotIn("does not fit", r["maxi"], "it serves with that budget now")

    def test_its_window_weighs_the_nano_again_when_the_memory_moves(self):
        """The window said "Too little memory: close what is not needed", its Load greyed, and stayed so once that was done:
        only a change of an option, or opening it again, weighed it anew (third code review of v1.70.2). Drawn again when a
        budget starts or stops fitting, not at every reading: a screen reader reads its texts out."""
        r = run(self, self.NANO + r"""
        units.units['qwen38-sglang.service'] = {active: 'active', enabled: 'enabled'};
        units.units[unit] = {active: 'inactive', enabled: 'disabled'};
        const at = free => ({...room, serving: 'qwen38-sglang.service', holders: ['python3 25.0 GiB'],
                             units: {[unit]: {...v, free_after_mib: free}}});
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               lifecycle: {data: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}), [unit]: eng('stopped', {target, nano})}), ts: now},
               room: {data: at(90000), ts: now}});
        F.machine = {mem: {MemTotal: 127535268 * 1024}};
        showView('lanes');
        askJourney(target);
        const seen = () => ({go: $('sh-go').disabled, status: txt('sh-status'), memory: txt('sh-nano-memory'), window: SHEET && SHEET.nano.nano_window,
                             maxi: $('sh-nano-budget').options[2].textContent, focus: document.activeElement.id});
        $('sh-nano-budget').focus();
        const out = {before: seen()};
        feed({room: at(90100)});           // the memory moves, no verdict does: nothing is said again
        out.same = seen();
        feed({room: at(117000)});          // the program closed: Maximum fits
        out.after = seen();
        feed({room: at(90000)});           // and it does not any more
        out.back = seen();
        SHEET.running = true;              // a Load that runs is never drawn again under its steps
        feed({room: at(117000)});
        out.running = seen();
        report(out);
        """)
        self.assertTrue(r["before"]["go"])
        self.assertIn("Too little memory for Maximum now", r["before"]["status"])
        self.assertIn("does not fit now", r["before"]["maxi"])
        self.assertEqual(r["same"], r["before"])
        self.assertFalse(r["after"]["go"], r["after"])
        self.assertNotIn("Too little memory", r["after"]["status"])
        self.assertNotIn("does not fit", r["after"]["maxi"])
        self.assertNotIn("GiB short", r["after"]["memory"])
        self.assertEqual((r["after"]["focus"], r["after"]["window"]), ("sh-nano-budget", "512k"), "nothing of the choice moves")
        self.assertEqual(r["back"], r["before"])
        self.assertEqual(r["running"], r["back"])

    def test_a_lane_beside_whose_memory_cannot_be_read_refuses_nothing(self):
        """nvidia-smi did not answer, or its container was not found: what its stop frees is unknown, not zero. The start's
        own check decides then."""
        room = {"serving": None, "avail_mib": 90000, "keep_mib": 4096, "mem_total_mib": 124546, "holders": [],
                "side_holds_mib": {"qwen38-ocr.service": None},
                "units": {"qwen38-deepseek-v41.service": {"fits": False, "verdict": "no", "free_after_mib": 90000,
                                                          "short_mib": 28784, "need_mib": 114688, "kind": "fixed"}}}
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service", room, beside_up=("qwen38-ocr.service",))
        self.assertTrue(r["open"], r["toast"])
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service", dict(room, side_holds_mib={"qwen38-ocr.service": 13312}),
                      beside_up=("qwen38-ocr.service",))
        self.assertFalse(r["open"], "read, it is counted: 100.9 GiB, 116 asked")

    def test_a_lane_that_already_serves_is_said_to_and_not_refused_for_room(self):
        r = run(self, r"""
        const unit = 'qwen38-qwen4-35b-fp8.service', now = Date.now() / 1000, units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units[unit] = {active: 'active', enabled: 'enabled'};
        const room = {serving: unit, avail_mib: 2048, holders: [], keep_mib: 4096, mem_total_mib: 124546,
                      units: {[unit]: {fits: false, verdict: 'no', free_after_mib: 49152, short_mib: 2792, need_mib: 47848, kind: 'fixed'}}};
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               lifecycle: {data: life({[unit]: eng('ready', {target: 'qwen4-35b-fp8'})}), ts: now}, room: {data: room, ts: now}});
        showView('lanes');
        const steps = laneJourneySteps('qwen4-35b-fp8', null).length;
        askJourney('qwen4-35b-fp8');
        report({steps, toast: toastText()});
        """)
        if r["steps"] == 0:
            self.assertIn("already serving", r["toast"])
        self.assertNotIn("short.", r["toast"])

    def test_a_reading_of_the_room_that_fails_refuses_nothing(self):
        """The page kept the last verdict when a reading failed: with the memory freed since, it went on refusing the Load
        until a good reading or a reload (found in review of v1.70.2). The lane's own start still checks its room."""
        r = run(self, r"""
        const unit = 'qwen38-qwen4-35b-fp8.service';
        feed({room: {serving: null, avail_mib: 8192, holders: [], keep_mib: 4096, mem_total_mib: 124546,
                     units: {[unit]: {fits: false, verdict: 'no', free_after_mib: 8192, short_mib: 43752, need_mib: 47848, kind: 'fixed'}}}});
        const kept = !!F.room;
        feed({room: {error: 'the collector failed'}});
        const cleared = F.room;
        feed({room: {serving: null, avail_mib: 90000, holders: [], units: {}}});
        report({kept, cleared, back: !!F.room});
        """)
        self.assertEqual(r, {"kept": True, "cleared": None, "back": True})

    def test_the_room_is_weighed_again_right_before_the_serving_lane_stops(self):
        """Its switch can download for an hour, and the box fill meanwhile: weighed once, when the window opened, the Load
        then stopped the lane that served and its own start was refused, no lane left (second code review of v1.70.2)."""
        r = run(self, r"""
        const unit = 'qwen38-qwen4-35b-fp8.service', now = Date.now() / 1000, units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'active', enabled: 'enabled'};
        units.units[unit] = {active: 'inactive', enabled: 'disabled'};
        const v = {fits: true, verdict: 'fits', free_after_mib: 61440, short_mib: 0, need_mib: 47848, kind: 'fixed'};
        const room = {serving: 'qwen38-sglang.service', avail_mib: 8192, holders: ['python3 25.0 GiB'], keep_mib: 4096,
                      mem_total_mib: 124546, units: {[unit]: v}};
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               lifecycle: {data: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}), [unit]: eng('stopped', {target: 'qwen4-35b-fp8'})}), ts: now},
               room: {data: room, ts: now}});
        showView('lanes');
        askJourney('qwen4-35b-fp8');
        const ran = [];
        runAction = async (name, params) => { ran.push(name === 'unit' ? params.verb + ' ' + params.unit : name);
          // the box fills while the first step runs
          F.room = {...room, units: {[unit]: {...v, fits: false, verdict: 'no', free_after_mib: 40960, short_mib: 10984}}};
          return {ok: true, status: 202, out: {job: 'j'}}; };
        waitJob = async () => ({ok: true});
        waitFor = async () => true;
        await runJourney();
        report({ran, status: txt('sh-status'), label: laneLabel('qwen38-sglang.service'), plan: SHEET.steps.map(s => s.name === 'unit' ? s.params.verb + ' ' + s.params.unit : s.name)});
        """)
        self.assertIn("stop qwen38-sglang.service", r["plan"])
        self.assertTrue(r["plan"].index("stop qwen38-sglang.service") > 0, r["plan"])
        self.assertNotIn("stop qwen38-sglang.service", r["ran"], "the lane that serves is never stopped for it")
        self.assertIn("GiB short.", r["status"])
        self.assertIn(f"{r['label']} keeps serving.", r["status"])


class ThePoolShowsTheOtherPrograms(unittest.TestCase):
    """v1.70.2 (discussion #99): the pool of Now counted every GPU allocation as the serving lane's, another program's
    included, and folded another program's memory into the system's, unnamed: a box whose memory another service held
    did not look it. With the cockpit's count (collect_room), the lane is its own processes, the other programs of 1 GiB
    or more are a part of their own, named, and the system is what is left; without it, as before."""

    MEM = "machine: {mem: {MemTotal: 128e9, MemAvailable: 30e9, Cached: 5e9, SwapTotal: 0, SwapFree: 0}}"
    OTHERS = "[{name: 'python3', pid: 301, mib: 25600, gpu: false}, {name: 'ollama', pid: 302, mib: 4096, gpu: true}]"

    def pool(self, life_js, room_js):
        return run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life(%s), %s,
              gpu: {procs: [{pid: 11, mem: '60000 MiB'}, {pid: 302, mem: '4096 MiB'}]}, room: %s});
        report({legend: txt('pool-legend'), sub: txt('pool-sub'), progs: $('seg-progs').title,
                progsW: $('seg-progs').style.flexBasis, lane: $('seg-lane').title, other: $('seg-other').title,
                drawn: ['lane', 'progs', 'other', 'cache', 'free'].filter(k => !$('seg-' + k).hidden),
                aria: $('reservoir').getAttribute('aria-label')});
        """ % (life_js, self.MEM, room_js))

    def test_beside_a_serving_lane_they_are_named_and_counted_apart(self):
        r = self.pool("{'qwen38-sglang.service': eng('ready')}",
                      "{serving: 'qwen38-sglang.service', serving_holds_mib: 61440, others_mib: 29696, others: %s, units: {}}"
                      % self.OTHERS)
        self.assertIn("other programs 29 GiB", r["progs"])
        self.assertIn("Other programs (python3 25.0 GiB, ollama 4.0 GiB on the GPU) 29.0 GiB", r["legend"])
        self.assertIn("Other programs hold 29.0 GiB beside it: python3 25.0 GiB, ollama 4.0 GiB on the GPU.", r["sub"])
        self.assertIn("system 2 GiB", r["other"], "the rest of what is in use")
        self.assertIn("60 GiB", r["lane"], "its own processes, not every GPU allocation")
        self.assertIn("other programs 29.0 GiB", r["aria"])
        self.assertEqual(r["drawn"], ["lane", "progs", "other", "cache", "free"])

    def test_a_part_that_holds_nothing_is_not_drawn(self):
        """Its padding alone kept a part of 0 bytes 20 px wide: the bar showed other programs for good where there were
        none (seen on the reference box's own page, 2026-12-24), and a lane where none served."""
        r = self.pool("{'qwen38-sglang.service': eng('ready')}",
                      "{serving: 'qwen38-sglang.service', serving_holds_mib: 61440, others_mib: 0, others: [], units: {}}")
        self.assertEqual(r["drawn"], ["lane", "other", "cache", "free"])
        r = self.pool("{'qwen38-sglang.service': eng('stopped')}",
                      "{serving: null, serving_holds_mib: 0, others_mib: 0, others: [], units: {}}")
        self.assertEqual(r["drawn"], ["other", "cache", "free"])

    def test_with_no_lane_they_say_who_holds_the_memory(self):
        r = self.pool("{'qwen38-sglang.service': eng('stopped')}",
                      "{serving: null, serving_holds_mib: 0, others_mib: 29696, others: %s, units: {}}" % self.OTHERS)
        self.assertIn("No lane holds the pool, and other programs hold 29.0 GiB: python3 25.0 GiB, ollama 4.0 GiB on the "
                      "GPU. Load one from the rack below.", r["sub"])

    def test_without_the_cockpits_count_the_pool_is_as_before(self):
        r = self.pool("{'qwen38-sglang.service': eng('ready')}", "null")
        self.assertEqual(r["progsW"], "0.00%")
        self.assertNotIn("Other programs", r["legend"])
        self.assertIn("GPU allocations", r["legend"])
        # what the lane holds not read: its own engine may be among the others, so nothing of that count is used
        r = self.pool("{'qwen38-sglang.service': eng('ready')}",
                      "{serving: 'qwen38-sglang.service', serving_holds_mib: null, others_mib: 0, others: [], units: {}}")
        self.assertIn("GPU allocations", r["legend"])
        # a count of another lane than the one the page sees serve (a Load in between): not used
        r = self.pool("{'qwen38-sglang.service': eng('ready')}",
                      "{serving: 'qwen38-mistral-5-nano.service', serving_holds_mib: 61440, others_mib: 29696, others: %s, units: {}}"
                      % self.OTHERS)
        self.assertNotIn("Other programs", r["legend"])


class CopyATestIsOfferedOnlyWhenAModelIsKnown(unittest.TestCase):
    """"Copy a test" copied a curl with "model":"MODEL" while no text lane served, and the proxy
    answers 503 then (review of v1.53.0, 2026-11-19): the button was built in every case."""

    API = r"""
    const api = {known: true, port: 30001, bind: '127.0.0.1', tls: false, client_keys: false,
                 key_file: '/home/u/.config/qwen38/api-key', addresses: []};
    const buttons = () => [...$('api-facts').querySelectorAll('.copy-icon')].map(b => b.getAttribute('aria-label'));
    let copied = null; navigator.clipboard.writeText = async t => { copied = t; };
    """

    def test_nothing_serving_no_test_button(self):
        r = run(self, self.API + r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('stopped')}), api: api});
        report(buttons());
        """)
        self.assertNotIn("Copy a test call", r)
        self.assertIn("Copy the OpenAI API address", r)

    def test_a_text_lane_serving_the_test_names_its_model(self):
        r = run(self, self.API + r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'})}),
              engine_info: {served_target: 'stock', info: {served_model_name: 'qwen3.8-27b'}}, api: api});
        const labels = buttons();
        const b = [...$('api-facts').querySelectorAll('.copy-icon')].find(b => b.getAttribute('aria-label') === 'Copy a test call');
        b.click(); await __settle();
        report({labels, copied});
        """)
        self.assertIn("Copy a test call", r["labels"])
        self.assertIn('"model":"qwen3.8-27b"', r["copied"])
        self.assertNotIn("MODEL", r["copied"])
        self.assertIn("$(cat /home/u/.config/qwen38/api-key)", r["copied"])


class TestThisModel(unittest.TestCase):
    """The shortcut in Now needs a fresh target and an explicit confirmation."""

    PROBE = CopyATestIsOfferedOnlyWhenAModelIsKnown.API + r"""
    const sends = [];
    postJSON = async (url, body) => {
        sends.push([url,body]);
        return {status:202, out:{job:'probe-1',dry_run:false}};
    };
    const serve = (state='ready', name='qwen3.8-27b', target='stock', opts={}) =>
        feed({config:{...CONFIG, dry_run:!!opts.dry},units:UNITS,
              lifecycle:life({'qwen38-sglang.service':eng(state,{target:'stock'})}),
              engine_info:{served_target:target,info:{served_model_name:name}},
              api:{...api,client_keys:!!opts.keys}});
    const press = () => $('api-probe').click();
    """

    def test_only_a_ready_matching_model_offers_the_check(self):
        r = run(self, self.PROBE + r"""
        const disabled = [], hidden = [];
        for (const attrs of [['stopped'],['loading'],['degraded'],['wedged'],
                             ['ready',''],['ready','old','previous'],[],[]]){
          serve(...attrs);
          hidden.push($('api-probe').hidden);
          disabled.push(isOff('api-probe'));
        }
        await __settle();
        report({hidden, disabled, sends, closed:$('scrim').hidden});
        """)
        self.assertEqual(r, {"hidden": [True, True]+[False]*6,
                             "disabled": [False,False]+[True]*4+[False,False], "sends": [], "closed": True})

    def test_a_name_from_before_a_restart_cannot_be_tested(self):
        r = run(self, self.PROBE + r"""
        serve();
        const sample = wrap({lifecycle:life({'qwen38-sglang.service':eng('ready',{elapsed:30})}),
            engine_info:{served_target:'stock',info:{served_model_name:'old'}}});
        sample.engine_info.ts -= 60;
        apply(sample);
        press();
        const stale = [$('api-probe').getAttribute('aria-disabled'), $('scrim').hidden,
            buttons().includes('Copy a test call')];
        serve();
        report({stale, fresh:$('api-probe').getAttribute('aria-disabled'), sends});
        """)
        self.assertEqual(r, {'stale': ['true', True, False], 'fresh':'false', 'sends':[]})

    def test_a_failed_sample_cannot_offer_the_previous_name(self):
        for source in ('engine_info', 'lifecycle'):
            with self.subTest(source=source):
                r = run(self, self.PROBE + "const source=" + json.dumps(source) + ";" + r"""
                serve();
                const data = {lifecycle:life({'qwen38-sglang.service':eng('ready',{elapsed:30})}),
                    engine_info:{served_target:'stock',info:{served_model_name:'qwen3.8-27b'}}};
                feed({...data, [source]:{error:'collector unavailable'}});
                press();
                const failed=[isOff('api-probe'),$('scrim').hidden,
                    txt('api-facts').includes('qwen3.8-27b'),buttons().includes('Copy a test call')];
                serve('ready','new-name');
                press();
                report({failed, fresh:txt('sh-title').includes('new-name'), sends});
                """)
                self.assertEqual(r, {'failed':[True, True, False, False], 'fresh':True, 'sends':[]})

    def test_a_failed_read_expires_an_open_review_even_if_the_same_model_returns(self):
        r = run(self, self.PROBE + r"""
        serve();
        press();
        feed({engine_info:{error:'collector unavailable'}});
        serve();
        await sheetGo();
        report({sends, disabled:$('sh-go').disabled, notice:txt('sh-status')});
        """)
        self.assertEqual(r['sends'], [])
        self.assertTrue(r['disabled'])
        self.assertIn('Cancel', r['notice'])

    def test_calm_holds_the_figures_but_withdraws_an_unusable_model(self):
        r = run(self, self.PROBE + r"""
        const frame = d => applyCalm(wrap({config:CONFIG,units:UNITS,
            lifecycle:life({'qwen38-sglang.service':eng('ready')}),
            engine_info:d, api}));
        const sample = name => ({served_target:'stock',info:{served_model_name:name}});
        frame(sample('known'));
        setCalm(true,false);
        press();
        frame({...sample('known'), load:42});
        const held = !!CALM.pending && !$('sh-go').disabled;
        frame({error:'collector unavailable'});
        const failed = [isOff('api-probe'),$('sh-go').disabled,!!CALM.pending];
        frame(sample('replacement'));
        const restored = [isOff('api-probe'),txt('api-facts').includes('replacement'),
            $('sh-go').disabled,!!CALM.pending];
        setCalm(false,false);
        report({held,failed,restored,sends});
        """)
        self.assertEqual(r, {'held':True, 'failed':[True, True, False],
                             'restored':[False, True, True, False], 'sends':[]})

    def test_calm_reenables_the_same_name_at_its_first_post_restart_reading(self):
        r = run(self, self.PROBE + r"""
        const frame = age => {
            const snap = wrap({config:CONFIG,units:UNITS,
                lifecycle:life({'qwen38-sglang.service':eng('ready',{elapsed:10})}),
                engine_info:{served_target:'stock',info:{served_model_name:'same'}}, api});
            snap.engine_info.ts = snap.lifecycle.ts - age;
            applyCalm(snap);
            return [isOff('api-probe'), !!CALM.pending, buttons().includes('Copy a test call')];
        };
        frame(1);
        setCalm(true,false);
        const stale = frame(20), current = frame(2), next = frame(1);
        setCalm(false,false);
        report({stale,current,next,sends});
        """)
        self.assertEqual(r, {'stale':[True, False, False], 'current':[False, False, True],
                             'next':[False, True, True], 'sends':[]})

    def test_copy_the_current_name_without_sending_a_request(self):
        r = run(self, self.PROBE + r"""
        const copyName = () => [...$('api-facts').querySelectorAll('.copy-icon')]
            .find(b => b.getAttribute('aria-label') === 'Copy the model name');
        serve('ready','old','previous');
        const mismatch = !!copyName();
        serve('ready','org/Model.V2-27B');
        const button = copyName();
        if (button) button.click();
        await __settle();
        feed({engine_info:{error:'read failed'}});
        const failed = [!!copyName(), $('api-probe').title];
        serve('stopped');
        report({mismatch, copied, failed, stopped:!!copyName(), sends});
        """)
        self.assertEqual(r['copied'], 'org/Model.V2-27B')
        self.assertFalse(r['mismatch'] or r['failed'][0] or r['stopped'])
        self.assertIn('reading', r['failed'][1])
        self.assertEqual(r['sends'], [])

    def test_keyboard_focus_survives_a_changed_or_missing_name(self):
        r = run(self, self.PROBE + r"""
        const pick = label => [...$('api-facts').querySelectorAll('.copy-icon')]
            .find(b => b.getAttribute('aria-label') === label);
        const live = () => document.activeElement === pick('Copy the OpenAI API address');
        serve();
        pick('Copy the OpenAI API address').focus();
        feed({engine_info:{error:'read failed'}});
        const failed = live();
        serve();
        const restored = live();
        pick('Copy the model name').focus();
        feed({engine_info:{error:'read failed'}});
        const gone = document.activeElement === $('api-heading');
        const link = $('api-copy').children[0];
        link.focus();
        serve();
        report({failed, restored, gone, link:link === $('api-copy').children[0] &&
            document.activeElement === link, sends});
        """)
        self.assertEqual(r, {'failed':True,'restored':True,'gone':True,'link':True,'sends':[]})

    def test_a_local_check_needs_confirmation_and_pins_the_reviewed_model_without_a_key(self):
        r = run(self, self.PROBE + r"""
        serve('ready','qwen3.8-27b','stock',{keys:true});
        press();
        const opened = [txt('sh-title'), txt('sh-lede'), sends.length];
        await sheetGo();
        report({opened, sends, closed:$('scrim').hidden});
        """)
        title, note, n = r["opened"]
        self.assertIn("qwen3.8-27b", title)
        self.assertIn("COCKPIT-SMOKE-OK", note)
        self.assertIn("up to 2,048 tokens", note)
        self.assertEqual(n, 0)
        self.assertEqual(r["sends"], [["/api/action", {"name":"smoke", "params":{
            "expect_model":"qwen3.8-27b", "expect_target":"stock"}}]])
        self.assertTrue(r["closed"])

    def test_cancel_or_changed_target_never_sends(self):
        r = run(self, self.PROBE + r"""
        serve('ready','qwen3.8-27b','stock',{dry:true});
        press();
        const note=txt('sh-lede');
        closeSheet();
        serve();
        press();
        serve('ready','another');
        serve();
        await sheetGo();
        report({note, sends, blocked:$('sh-go').disabled, reason:txt('sh-status')});
        """)
        self.assertIn("Dry run", r["note"])
        self.assertTrue(r["blocked"])
        self.assertIn("changed", r["reason"])
        self.assertEqual(r["sends"], [])

    def test_going_offline_or_starting_another_job_prevents_submission(self):
        r = run(self, self.PROBE + r"""
        serve();
        offline=true; applyBusy();
        const offlineState=[isOff('api-probe'), $('api-probe').title];
        offline=false; applyBusy();
        press();
        F.job={current:{action:'smoke',params:{}}};
        await sheetGo();
        report({offlineState,sends,status:txt('sh-status')});
        """)
        self.assertTrue(r["offlineState"][0])
        self.assertIn("unreachable", r["offlineState"][1])
        self.assertIn("running", r["status"])
        self.assertEqual(r["sends"], [])

    def test_the_result_uses_model_text_and_distinguishes_a_missing_key(self):
        r = run(self, self.PROBE + r"""
        serve();
        fetchJobLines=async()=>{};
        const view=(id,result,status='failed',dry_run=false)=>{
          const job={id,action:'smoke',params:{expect_model:'qwen3.8-27b',expect_target:'stock'},status,rc:0,result,dry_run,
                     elapsed:1,ended:Date.now()/1000};
          renderJob({current:null,recent:[job]});
          return [txt('dock-last'),$('dock-last').children.length];
        };
        report([view(1,{ok:true,reply:'COCKPIT-SMOKE-OK'},'done'),
                view(2,{ok:false,reply:'<i>other text</i>'}),
                view(3,{ok:false,reason:'no client key'}),view(4,{}),
                view(5,{},'done',true),view(6,{reason:'busy'}),view(7,{reason:'model changed'})]);
        """)
        self.assertIn("Test passed", r[0][0])
        self.assertEqual(r[1], ["Expected COCKPIT-SMOKE-OK · Received <i>other text</i>", 0])
        self.assertIn("client keys", r[2][0])
        self.assertIn("Open the log", r[3][0])
        self.assertNotIn("Test passed", r[4][0])
        self.assertIn("qwen3.8-27b", r[0][0])
        self.assertIn("busy", r[5][0])
        self.assertIn("Model row", r[6][0])

    def test_busy_and_reconnected_while_confirming(self):
        r = run(self, self.PROBE + r"""
        serve();
        press();
        offline=true; applyBusy();
        const paused = [$('sh-go').disabled,txt('sh-status')];
        offline=false; applyBusy();
        const resumed = [$('sh-go').disabled,txt('sh-status')];
        postJSON=async()=>({status:409,out:{reasons:['Please review the lane.']}});
        await sheetGo();
        applyBusy();
        const blocked=txt('sh-status');
        report({paused,resumed,blocked});
        """)
        self.assertTrue(r['paused'][0])
        self.assertIn("unreachable", r['paused'][1])
        self.assertEqual(r['resumed'], [False, ''])
        self.assertIn("Please review", r['blocked'])

    def test_other_entry_points_keep_the_unbound_action(self):
        r = run(self, self.PROBE + r"""
        serve();
        askAction('smoke', {});
        const title=txt('sh-title');
        await sheetGo();
        report({sends,title});
        """)
        self.assertEqual(r['title'], 'Run a smoke generation')
        self.assertEqual(r['sends'], [['/api/action', {'name':'smoke', 'params':{}}]])

    def test_now_remembers_the_reviewed_result_only_for_that_model(self):
        r = run(self, self.PROBE + r"""
        serve();
        fetchJobLines=async()=>{};
        const j={id:'a',action:'smoke',params:{expect_model:'qwen3.8-27b',expect_target:'stock'},
          status:'done',result:{ok:true,reply:'COCKPIT-SMOKE-OK'},elapsed:1,started:Date.now()/1000-60,ended:Date.now()/1000-59};
        renderJob({current:null,recent:[j]});
        const delivered=[txt('api-probe-note'),txt('sayer'),txt('dock-what')];
        feed({lifecycle:life({'qwen38-sglang.service':eng('ready',{elapsed:5})})});
        const restarted=txt('api-probe-note');
        serve('ready','new');
        const other=txt('api-probe-note');
        serve('degraded');
        press();
        const waiting=[txt('api-probe-note'),$('scrim').hidden];
        report({delivered,other,waiting,restarted});
        """)
        for text in r['delivered'][:2]:
            self.assertIn('COCKPIT-SMOKE-OK', text)
        self.assertIn("qwen3.8-27b", r['delivered'][2])
        self.assertNotIn("SMOKE", r['other'])
        self.assertNotIn("SMOKE", r['restarted'])
        self.assertIn("ready", r['waiting'][0])
        self.assertTrue(r['waiting'][1])


class TheGpuProcsTableStacksOnAPhone(unittest.TestCase):
    """The Machine view's GPU processes table kept its three columns on a phone, where every other
    table of the page becomes cards or scrolls (review of v1.53.0, 2026-11-19): it had neither
    .stack nor a .scroll-x, and its cells carried no column name. (The Traffic view's orphan table
    is another task's, feat/traffic-hors-proxy.)"""

    def test_it_carries_the_stack_class(self):
        r = run(self, r"""report($('gpu-procs').className);""")
        self.assertIn("stack", r.split())

    def test_its_cells_carry_their_column_names(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({}),
              gpu: {procs: [{pid: 42, mem: '1024 MiB', name: 'sglang'}]}});
        report([...$('gpu-procs').tBodies[0].rows[0].cells].map(c => c.dataset.label || null));
        """)
        self.assertEqual(r, ["Process", "PID", "Memory"])



class TheFitButtonRefusesBeforeTheClick(unittest.TestCase):
    """Settings' "Fit the limits to this engine" stayed active on the lanes whose opencode limits
    are their own (LFM3, Kolibri, the vLLM and llama.cpp lanes) and learned the reason only from a
    toast after the click, where the actions menu pre-disables the same action (review of v1.53.0,
    2026-11-19)."""

    OC = r"""
    const oc = {enabled: true, real: {present: true, default: %s, limits: {}},
                launcher: {present: true, ours: true, cap: 200000}, follows: true, why: '', fit: null};
    feed({config: CONFIG, units: UNITS, opencode: oc,
          lifecycle: life(%s)});
    const b = $('oc-fitbtn');
    report({disabled: b.disabled, title: b.title});
    """

    def test_on_lfm3_the_button_is_disabled_with_the_reason(self):
        r = run(self, self.OC % ("'lfm3/lfm3-1.7b'", "{'qwen38-lfm3.service': eng('ready', {target: 'lfm3'})}"))
        self.assertTrue(r["disabled"], r)
        self.assertIn("The Liquid AI LFM3 lane's opencode limits are its own", r["title"])

    def test_on_a_qwen_lane_it_stays_active(self):
        r = run(self, self.OC % ("'qwen38/qwen3.8-27b'", "{'qwen38-sglang.service': eng('ready', {target: 'stock'})}"))
        self.assertFalse(r["disabled"], r)



class TheLogsListRefusesTheSourcesTheBoxDoesNotHave(unittest.TestCase):
    """The Logs selector offered every lane's container and journal, and choosing one the box does
    not have failed on read (review of v1.53.0, 2026-11-19). The page already knows what is
    installed (installed(), the Lanes cards use it); the absent sources are now disabled, with the
    reason as the title."""

    def test_absent_lanes_are_disabled_installed_ones_are_not(self):
        r = run(self, r"""
        const u = JSON.parse(JSON.stringify(UNITS));
        for (const n of ['qwen38-kolibri.service', 'qwen38-ornith-122b.service', 'qwen38-transcribe.service', 'qwen38-lfm3.service'])
          u.units[n] = {active: 'inactive', enabled: ''};
        feed({config: CONFIG, units: u, lifecycle: life({})});
        report([...$('log-src').options]
          .filter(o => /kolibri|transcribe|sglang/.test(o.value))
          .map(o => [o.value, o.disabled, o.title || null]));
        """)
        self.assertIn(['qwen38-kolibri', True, 'Kolibri-1 is not installed on this box'], r)
        self.assertIn(['qwen38-kolibri.service', True, 'Kolibri-1 is not installed on this box'], r)
        self.assertIn(['qwen38-transcribe', True, 'NVIDIA Nemotron Transcribe is not installed on this box'], r)
        self.assertIn(['qwen38-sglang', False, None], r)
        self.assertIn(['qwen38-sglang.service', False, None], r)

    def test_every_source_stays_offered_on_a_box_that_has_them(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), speech: {installed: true, active: 'inactive', host: '127.0.0.1', port: 30024}});
        report([...$('log-src').options].filter(o => o.disabled).length);
        """)
        self.assertEqual(r, 0)

    def test_the_speech_lanes_journal_follows_its_own_collector(self):
        """The speech lane (v1.58.0) is no unit of the units collector: its option is offered when its own
        collector says the lane is here, and refused with its reason until then."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({})});
        const o = $('log-opt-speech'), before = [o.disabled, o.title];
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), speech: {installed: true, active: 'active', host: '127.0.0.1', port: 30024}});
        report({before, after: [o.disabled, o.title || '']});
        """)
        self.assertEqual(r["before"], [True, "The speech lane is not installed on this box"])
        self.assertEqual(r["after"], [False, ""])



class TheProbeLineIsNotAStaleOk(unittest.TestCase):
    """With no text engine serving (stopped, or a diffusion lane up) the canary skips, and
    the page kept its last success on screen as "ok, 0.4 s (skipped this round: busy)"."""

    def probe(self, engines, canary):
        return run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life(%s), canary: %s});
        report({line: txt('px-probe')});
        """ % (engines, canary))

    def test_no_text_engine(self):
        r = self.probe("{'qwen38-sglang.service': eng('stopped')}",
                       "{skipped: true, why: 'no text engine is ready', last_ok: Date.now() / 1000 - 600, fails: 0, latency: 0.4}")
        self.assertFalse(r["line"].startswith("ok"), r)
        self.assertIn("no text engine", r["line"])

    def test_a_diffusion_lane_serving(self):
        for unit, target, word in (("qwen38-image.service", "image", "image"), ("qwen38-video.service", "video", "video")):
            with self.subTest(unit=unit):
                r = self.probe("{'qwen38-sglang.service': eng('stopped'), '%s': eng('ready', {target: '%s'})}" % (unit, target),
                               "{skipped: true, why: 'no text engine is ready', last_ok: Date.now() / 1000 - 600, fails: 0, latency: 0.4}")
                self.assertIn("no text engine", r["line"])
                self.assertIn(word, r["line"])
                self.assertNotIn("ok,", r["line"])

    def test_a_skip_names_its_own_reason(self):
        r = self.probe("{'qwen38-sglang.service': eng('ready')}",
                       "{skipped: true, why: 'a client was active in the last minute', last_ok: Date.now() / 1000 - 60, fails: 0, latency: 0.4}")
        self.assertTrue(r["line"].startswith("ok, 0.4 s"), r)
        self.assertIn("a client was active in the last minute", r["line"])
        self.assertNotIn("busy", r["line"])


class TheFitLineSaysTheFailingPair(unittest.TestCase):
    """The limits line said "too large for this pool" and showed prompt plus answer against
    the pool, whatever the reason: a flash limit over the proxy's 250,000 ceiling read
    "730,000 asked, 827,968 servable". The failing pair is the one the server names."""

    def fit(self, fit):
        return run(self, r"""
        feed({opencode: {enabled: true, real: {present: true, default: 'flashnext/qwen3.8-flash-next', limits: {}},
                         launcher: {present: true, ours: true, cap: 200000}, follows: true, why: 'follows', fit: %s}});
        report({line: txt('oc-fit')});
        """ % fit)

    def test_over_the_proxy_ceiling(self):
        r = self.fit("{ok: false, why: 'the prompt alone exceeds what the proxy relays', asked: 548000, limit: 250000,"
                     " worst: 730000, usable: 827968, prompt_cap: 250000, pool: 899965, window: 1048576,"
                     " context: 548000, output: 182000, served: 'qwen3.8-flash-next'}")
        self.assertIn("548,000 asked, 250,000 servable", r["line"])
        self.assertNotIn("827,968", r["line"])
        self.assertNotIn("pool", r["line"])

    def test_over_the_window(self):
        r = self.fit("{ok: false, why: \"the prompt at opencode's compaction point plus the answer exceeds the engine's window\","
                     " asked: 280863, limit: 262144, worst: 237000, usable: 519203, prompt_cap: 250000, pool: 564352,"
                     " window: 262144, context: 205000, output: 32000, served: 'qwen3.8-flash-next'}")
        self.assertIn("280,863 asked, 262,144 servable", r["line"])
        self.assertNotIn("pool", r["line"])

    def test_over_the_pool(self):
        r = self.fit("{ok: false, why: 'prompt plus answer exceeds the pool', asked: 900000, limit: 827968,"
                     " worst: 900000, usable: 827968, prompt_cap: 827968, pool: 899965, window: 1048576,"
                     " context: 700000, output: 200000, served: 'qwen3.8-27b'}")
        self.assertIn("900,000 asked, 827,968 servable", r["line"])

    def test_says_where_opencode_2_compacts_or_that_it_does_not(self):
        base = ("ok: true, why: '', asked: 1038000, limit: 1100000, worst: 1038000, usable: 1100000, prompt_cap: 1100000,"
                " pool: 1195652, window: 1048576, context: 1038000, output: 64000, served: 'mistral-5-nano', prompt: 1038000")
        self.assertIn("compacting at 1,019,808", self.fit("{%s, compacts_at: 1019808}" % base)["line"])
        line = self.fit("{%s, compacts_at: null}" % base)["line"]
        self.assertIn("automatic compaction off", line)
        self.assertNotIn("compacting at", line)
        line = self.fit("{%s}" % base)["line"]                 # opencode 1.x: no such point in the verdict
        self.assertNotIn("compact", line)


class TheCockpitsOwnFitIsANoteNotAWarning(unittest.TestCase):
    """A Load writes opencode's nominal pair (900,000 on the 1M lanes) before the engine has a
    pool, and the cockpit lowers it once the engine is ready: for those seconds the page showed
    a yellow warning that a session would break, after every Load of the 27B (second GX10,
    2026-10-22). While the cockpit's own fit runs, the page says so in a note."""

    BODY = r"""
    feed({config: CONFIG, units: UNITS, opencode: {enabled: true, fit: {ok: false,
          why: 'prompt plus answer exceeds the pool', asked: 900000, limit: 791259, worst: 900000,
          usable: 791259, pool: 860064, served: 'qwen3.8-27b', autofit: %s}}});
    report({banner: txt('banners'), warn: document.querySelectorAll('#banners .lamp.warn').length});
    """

    def test_nano_does_not_suggest_an_unavailable_fit_action(self):
        body = self.BODY.replace("served: 'qwen3.8-27b'", "served: 'mistral-5-nano'")
        temporary = run(self, body % "null, live_profile: true")
        self.assertIn("temporary Nano window", temporary["banner"])
        self.assertIn("regular OpenCode", temporary["banner"])
        self.assertIn("Restore", temporary["banner"])
        ordinary = run(self, body % "null")
        self.assertIn("Lanes", ordinary["banner"])
        self.assertNotIn("temporary Nano window", ordinary["banner"])
        for sample in (temporary, ordinary):
            self.assertNotIn("Fit the limits to this engine", sample["banner"])

    def test_while_its_own_fit_runs_the_page_says_so_calmly(self):
        for state in ("'started'", "'fitting'", "'waiting for the engine'"):
            r = run(self, self.BODY % state)
            self.assertIn("The cockpit is fitting opencode to this engine.", r["banner"], state)
            self.assertIn("this boot serves 791,259", r["banner"], state)
            self.assertNotIn("would break", r["banner"], state)
            self.assertEqual(r["warn"], 0, state)
            # while the engine still warms up, the note says the fit comes once it is ready
            self.assertEqual("as soon as the engine is ready" in r["banner"], state == "'waiting for the engine'", state)

    def test_a_lane_whose_unit_names_another_window_is_restarted_not_fitted(self):
        r = run(self, self.BODY % "'waiting for its restart'")
        self.assertIn("opencode has the limits of this lane\u2019s next start.", r["banner"])
        self.assertIn("restart it from its card in Lanes. Until then a session past 791,259 tokens is refused.", r["banner"])
        self.assertNotIn("Fit the limits", r["banner"])
        self.assertEqual(r["warn"], 0)

    def test_when_nothing_is_fitting_it_it_still_warns(self):
        for state in ("'already handled in this activation'", "'left alone: the fit would raise a declared limit'",
                      "'not needed'", "'no text engine is ready'", "null"):
            r = run(self, self.BODY % state)
            self.assertIn("opencode asks for more than this engine can hold.", r["banner"], state)
            self.assertIn('Settings has "Fit the limits to this engine".', r["banner"], state)
            self.assertNotIn("fitting opencode", r["banner"], state)
            self.assertEqual(r["warn"], 1, state)


class TheCheckpointSelectorFollowsTheLaneAgain(unittest.TestCase):
    """Touching a target selector froze it for the life of the page: a choice cancelled in
    the confirmation, or one the lane has served since, left it on that choice while the
    lanes moved under it."""

    SERVE = r"""
    const serve = (unit, target) => feed({engine_info: {served_target: target, prompt_ceiling_tokens: 0,
                     info: {served_model_name: 'x', max_total_num_tokens: 800000, context_length: 1048576}},
                   lifecycle: life({[unit]: eng('ready', {target})})});
    feed({config: CONFIG, units: UNITS});
    """

    def test_a_cancelled_choice_gives_the_selector_back(self):
        r = run(self, self.SERVE + r"""
        serve('qwen38-sglang.service', 'stock');
        const c = LCARDS.get('qwen38-sglang.service');
        c.opts.find(b => b.dataset.target === 'fp8').click();
        c.load.click();
        const asked = !$('scrim').hidden;
        $('sh-cancel').click();
        serve('qwen38-sglang.service', 'stock');
        report({asked, value: c.target});
        """)
        self.assertTrue(r["asked"], "Load opens the journey")
        self.assertEqual(r["value"], "stock")

    def test_once_the_choice_is_served_it_follows_again(self):
        r = run(self, self.SERVE + r"""
        serve('qwen38-sglang.service', 'stock');
        const c = LCARDS.get('qwen38-sglang.service');
        c.opts.find(b => b.dataset.target === 'fp8').click();
        serve('qwen38-sglang.service', 'stock');
        const kept = c.target;                        // chosen, not served yet: kept
        serve('qwen38-sglang.service', 'fp8');        // the switch, then a restart
        serve('qwen38-sglang.service', 'uncensored'); // later, another checkpoint
        report({kept, value: c.target});
        """)
        self.assertEqual(r["kept"], "fp8")
        self.assertEqual(r["value"], "uncensored")


class ControlsSurviveARefresh(unittest.TestCase):
    """The keepalive stop/start button and the job history's log buttons were rebuilt on
    every state message, up to twice a second, so a click whose press and release straddled
    a refresh landed on a node that no longer existed (25 of 40 clicks registered)."""

    def test_the_proxy_button_is_the_same_node_and_acts_on_what_it_shows(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS}); const a = $('px-btn'); const shown1 = a.textContent;
        const stopped = JSON.parse(JSON.stringify(UNITS)); stopped.units['qwen38-keepalive.service'].active = 'inactive';
        feed({units: stopped}); const b = $('px-btn');
        b.click();
        report({same: a === b, before: shown1, after: b.textContent, argv: txt('sh-cmd'), title: txt('sh-title')});
        """)
        self.assertTrue(r["same"])
        self.assertIn("Stop", r["before"])
        self.assertIn("Start", r["after"])
        self.assertIn(" start ", r["argv"] + " ")
        self.assertNotIn(" stop ", r["argv"] + " ")

    def test_the_log_buttons_are_the_same_nodes(self):
        r = run(self, r"""
        const job = (id, status, elapsed) => ({id, action: 'smoke', params: {}, status, started: Date.now() / 1000 - 100, elapsed});
        feed({job: {current: job('b', 'running', 5), recent: [job('a', 'done', 3)]}});
        const a = [...document.querySelectorAll('#job-hist button')];
        feed({job: {current: job('b', 'running', 6), recent: [job('a', 'done', 3)]}});
        const b = [...document.querySelectorAll('#job-hist button')];
        const when = [...document.querySelectorAll('#job-hist .faint')][0].textContent;
        feed({job: {current: null, recent: [job('b', 'done', 7), job('a', 'done', 3)]}});
        const c = [...document.querySelectorAll('#job-hist button')];
        report({n: [a.length, b.length, c.length], same: a.every((x, i) => x === b[i]), when, kept: c.includes(a[1])});
        """)
        self.assertEqual(r["n"], [2, 2, 2])
        self.assertTrue(r["same"])
        self.assertTrue(r["when"].endswith("6 s"), r["when"])
        self.assertTrue(r["kept"], "an unchanged job keeps its row when another one finishes")


class FullscreenCanBeLeftWithoutStorage(unittest.TestCase):
    """On a phone the Agent view opens fullscreen unless a choice to leave it was stored.
    Without localStorage (private mode) the choice was never kept, and the next state tick,
    a second later, put the frame back over the page."""

    def test_the_exit_holds_for_the_page(self):
        r = run(self, r"""
        const agent = {enabled: true, relay: {listening: true, port: 30091, bind: '127.0.0.1'},
                       server: {healthy: true, version: '1.18.32'}, unit: {active: 'active', enabled: 'enabled'},
                       unit_installed: true, pinned: '1.18.32', auto: true, auto_live: true};
        feed({agent});
        const opened = document.body.classList.contains('agentmax');
        $('ag-exit').click();
        const left = !document.body.classList.contains('agentmax');
        feed({agent}); feed({agent});
        report({opened, left, after: document.body.classList.contains('agentmax')});
        """, opts={"noStorage": True, "media": {"(max-width:980px)": True}, "location": {"hash": "#agent"}})
        self.assertTrue(r["opened"], "a phone opens the Agent view fullscreen")
        self.assertTrue(r["left"])
        self.assertFalse(r["after"], "the frame came back over the page")


class TheTimelineAnnouncesOnlyWhatIsNew(unittest.TestCase):
    """The event lists are live regions, and every lifecycle tick emptied and refilled them:
    a screen reader read the whole list again twice a second. Rows now stay; a new event is
    one addition."""

    def test_rows_are_kept_and_a_new_event_is_one_new_node(self):
        r = run(self, r"""
        const ev = (ts, msg) => ({ts, kind: 'state', msg});
        const evs = [ev(100, 'a'), ev(200, 'b'), ev(300, 'c')];
        feed({lifecycle: life({'qwen38-sglang.service': eng('ready')}, {events: evs})});
        const before = [...$('now-timeline').children];
        feed({lifecycle: life({'qwen38-sglang.service': eng('ready')}, {events: evs})});
        const same = [...$('now-timeline').children];
        feed({lifecycle: life({'qwen38-sglang.service': eng('ready')}, {events: evs.concat([ev(400, 'd')])})});
        const after = [...$('now-timeline').children];
        report({n: [before.length, same.length, after.length], unchanged: before.every((x, i) => x === same[i]),
                top: after[0].textContent, kept: before.every(x => after.includes(x)),
                order: after.map(x => x.textContent.slice(-1)).join('')});
        """)
        self.assertEqual(r["n"], [3, 3, 4])
        self.assertTrue(r["unchanged"], "an unchanged list is left alone")
        self.assertTrue(r["top"].endswith("d"))
        self.assertTrue(r["kept"], "the rows already announced stay")
        self.assertEqual(r["order"], "dcba")

    def test_a_phone_can_scroll_the_recent_events_by_keyboard(self):
        r = run(self, r"""
        const box = $('now-timeline'), states = [];
        const events = Array.from({length: 8}, (_, i) => ({ts: 100 + i, kind: 'state', msg: 'm' + i}));
        for (const [n, phone] of [[0, true], [3, true], [4, true], [8, true], [8, false], [1, true]]){
          feed({lifecycle: life({'qwen38-sglang.service': eng('ready')}, {events: events.slice(0, n)})});
          timelineFocus(phone);
          states.push(box.getAttribute('tabindex'));
        }
        report(states);
        """)
        self.assertEqual(r, [None, None, "0", "0", None, None])

    def test_now_keeps_its_last_eight_and_logs_keeps_forty(self):
        r = run(self, r"""
        const evs = Array.from({length: 50}, (_, i) => ({ts: 100 + i, kind: 'state', msg: 'm' + i}));
        feed({lifecycle: life({'qwen38-sglang.service': eng('ready')}, {events: evs})});
        showView('logs');
        report({short: $('now-timeline').children.length, top: $('now-timeline').children[0].textContent,
                long: $('log-events').children.length});
        """)
        self.assertEqual(r["short"], 8)
        self.assertTrue(r["top"].endswith("m49"))
        self.assertEqual(r["long"], 40)

    def test_driver_refusals_in_a_row_are_one_row(self):
        r = run(self, r"""
        const k = (ts, n) => ({ts, kind: 'kernel', msg: `GPU driver refused ${n} allocation(s): memory edge during a prefill`});
        const evs = [{ts: 80, kind: 'kernel', msg: 'Kernel logged 1 NV_ERR_NO_MEMORY message'},
                     {ts: 90, kind: 'state', msg: 'qwen38-video: starting → ready'}, k(100, 3),
                     {ts: 110, kind: 'kernel', msg: 'Kernel logged 20 NV_ERR_NO_MEMORY messages'},
                     {ts: 120, kind: 'kernel', msg: 'GPU driver refused 1 allocation (NV_ERR_NO_MEMORY)'},
                     {ts: 130, kind: 'state', msg: 'qwen38-video: ready → stopping'}];
        feed({lifecycle: life({'qwen38-video.service': eng('stopping', {target: 'video'})}, {events: evs})});
        report([...$('now-timeline').children].map(x => x.textContent));
        """)
        self.assertEqual(len(r), 4, r)
        self.assertIn("Kernel logged 1 NV_ERR_NO_MEMORY message", r[3])
        self.assertIn("Kernel logged 24 NV_ERR_NO_MEMORY messages", r[1])
        self.assertIn("video: ready to stopping", r[0])


class TheImagePollStops(unittest.TestCase):
    """Once the Image view had seen someone else's generation it asked /api/image every 2 s
    for the life of the page (each answer runs a journalctl on the box), whichever view was
    open and whether or not the page was visible."""

    BODY = r"""
    let busy = true;
    __fetch = async url => url === '/api/image'
      ? __response(200, {port: 30020, host: '127.0.0.1', available: true, installed: true,
                         progress: busy ? {kind: 'stage', stage: 'denoising', label: 'denoising'} : {}})
      : new Promise(() => {});
    feed({config: CONFIG, units: UNITS,
          lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
    showView('image'); await __settle();
    const count = () => __fetches.filter(f => f.url === '/api/image').length;
    """

    def test_it_stops_when_the_other_generation_ends(self):
        r = run(self, self.BODY + r"""
        await __advance(6000); const during = count();
        busy = false;
        await __advance(4000); const ended = count();
        await __advance(60000);
        report({during, ended, later: count()});
        """)
        self.assertGreaterEqual(r["during"], 3, "it follows the other generation while it runs")
        self.assertEqual(r["later"], r["ended"], "and asks nothing more once it is over")

    def test_it_does_not_run_behind_another_view(self):
        r = run(self, self.BODY + r"""
        await __advance(4000);
        showView('now'); await __settle(); const left = count();
        await __advance(30000);
        report({left, later: count()});
        """)
        self.assertEqual(r["later"], r["left"])

    def test_it_does_not_run_in_a_hidden_page(self):
        r = run(self, self.BODY + r"""
        await __advance(4000);
        document.hidden = true; const hid = count();
        await __advance(30000);
        report({hid, later: count()});
        """)
        self.assertEqual(r["later"], r["hid"])

    def test_its_own_request_is_followed_whatever_the_view(self):
        r = run(self, self.BODY + r"""
        busy = false; await __advance(3000);
        IS.inflight = Date.now(); imgWatch(true); showView('now');
        const start = count(); await __advance(6000);
        report({grew: count() - start});
        """)
        self.assertGreaterEqual(r["grew"], 3)


class TheVideoPollStops(unittest.TestCase):
    """The same rule for the video lane, whose answer also reads its journal: another
    person's video is followed on a visible Video view only, this page's own from anywhere."""

    BODY = r"""
    let busy = true;
    __fetch = async url => url === '/api/video'
      ? __response(200, {installed: true, port: 30022, state: 'ready', available: true,
                         progress: busy ? {id: 'v1', status: 'queued', progress: 0} : {},
                         run: busy ? {phase: 'denoise', step: 3, steps: 49, s_per_step: 14.8, left_s: 680, label: 'denoising'} : {}})
      : new Promise(() => {});
    feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-video.service': eng('ready', {target: 'video'})})});
    showView('video'); await __settle();
    const count = () => __fetches.filter(f => f.url === '/api/video').length;
    """

    def test_it_stops_when_the_video_ends_and_behind_another_view(self):
        r = run(self, self.BODY + r"""
        await __advance(12000); const during = count();
        showView('traffic'); await __settle(); const left = count();
        await __advance(9000); const away = count();
        showView('video'); await __settle(); busy = false; await __advance(6000); const ended = count();
        await __advance(60000);
        report({during, left, away, ended, later: count()});
        """)
        self.assertGreaterEqual(r["during"], 3)
        self.assertLessEqual(r["away"] - r["left"], 1, "at most the ten-second ask the spine makes while the lane serves")
        self.assertLessEqual(r["later"] - r["ended"], 6, "no five-second follow once it is over")


class ACrashIsNotACancel(unittest.TestCase):
    """A lane that died under a generation came back from the cockpit as interrupted, and
    the page said "Cancelled: the lane was stopped or restarted". The cockpit tells a crash
    from a stop; the page says which."""

    def test_the_image_page_says_the_lane_crashed(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/image/generate' ? __response(502, {crashed: true, error: 'the image lane crashed while this image was being made'})
          : url === '/api/image' ? __response(200, {available: true, installed: true, progress: {}}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})})});
        $('img-prompt').value = 'a cat'; imgSync();
        await imgRun();
        report(toastText());
        """)
        self.assertIn("crashed", r)
        self.assertNotIn("Cancelled", r)

    def test_the_video_page_says_the_lane_crashed(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/video/generate' ? __response(502, {crashed: true, error: 'the video lane crashed (systemd: signal)'})
          : url === '/api/video' ? __response(200, {installed: true, available: true, state: 'ready', progress: {}, run: {}}) : new Promise(() => {});
        feed({lifecycle: life({'qwen38-video.service': eng('ready', {target: 'video'})})});
        await vidLane(); $('vid-prompt').value = 'a fox'; vidSync();
        await vidRun();
        report(toastText());
        """)
        self.assertIn("crashed", r)
        self.assertNotIn("cancelled", r.lower())


class DecideFollowsTheLane(unittest.TestCase):
    """The System One view probed once per page load: after a switch, a stop or a diffusion
    lane taking the box it went on saying it was served, and a probe that once failed left
    Ask disabled for good."""

    def test_the_view_asks_again_when_the_lane_changes(self):
        r = run(self, r"""
        let answer = {available: false, lane: '', reason: 'no text lane is serving'};
        __fetch = async url => url === '/api/systemone' ? __response(200, answer) : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('stopped')})});
        showView('decide'); await __settle();
        const first = {cap: txt('s1-cap'), off: isOff('s1-run'), note: txt('s1-note')};
        answer = {available: true, lane: 'qwen3.8-27b', reason: ''};
        feed({lifecycle: life({'qwen38-sglang.service': eng('ready')})}); await __settle();
        report({first, cap: txt('s1-cap'), off: isOff('s1-run'), noteHidden: $('s1-note').hidden,
                probes: __fetches.filter(f => f.url === '/api/systemone').length});
        """)
        self.assertIn("not served", r["first"]["cap"])
        self.assertTrue(r["first"]["off"])
        self.assertIn("No text lane", r["first"]["note"])
        self.assertIn("qwen3.8-27b", r["cap"])
        self.assertFalse(r["off"])
        self.assertTrue(r["noteHidden"], "the old refusal is gone")
        self.assertEqual(r["probes"], 2)

    def test_a_revisit_asks_again(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/systemone' ? __response(200, {available: true, lane: 'qwen3.8-27b'}) : new Promise(() => {});
        showView('decide'); await __settle(); showView('now'); showView('decide'); await __settle();
        report({probes: __fetches.filter(f => f.url === '/api/systemone').length});
        """)
        self.assertEqual(r["probes"], 2)


class TheLogsViewOffersWhatThePageSendsYouTo(unittest.TestCase):
    """Five places send a person to "its journal in Logs", and the view offered containers
    and the proxy only: no unit journal, so neither a text lane that failed at start (its
    container is gone) nor a diffusion lane (it has no container)."""

    def source(self, engines):
        return run(self, r"""
        __fetch = async () => __response(200, {lines: []});
        feed({units: UNITS, lifecycle: life(%s)});
        showView('logs'); await __settle();
        report($('log-src').value);
        """ % engines)

    def test_a_diffusion_lane_serving_opens_its_journal(self):
        self.assertEqual(self.source("{'qwen38-sglang.service': eng('stopped'), 'qwen38-image.service': eng('ready', {target: 'image'})}"),
                         "qwen38-image.service")
        self.assertEqual(self.source("{'qwen38-video.service': eng('ready', {target: 'video'})}"), "qwen38-video.service")

    def test_a_failed_text_lane_opens_its_journal(self):
        self.assertEqual(self.source("{'qwen38-sglang.service': eng('failed')}"), "qwen38-sglang.service")

    def test_a_serving_text_lane_still_opens_its_container(self):
        self.assertEqual(self.source("{'qwen38-flash.service': eng('ready', {target: 'flash'})}"), "qwen38-flash")

    def test_the_journal_button_of_a_lane_opens_that_journal(self):
        r = run(self, r"""
        __fetch = async () => __response(200, {lines: []});
        feed({units: UNITS, lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'}), 'qwen38-video.service': eng('stopped', {target: 'video'})})});
        LCARDS.get('qwen38-video.service').logs.click(); await __settle();
        report({view: activeView, src: $('log-src').value});
        """)
        self.assertEqual(r, {"view": "logs", "src": "qwen38-video.service"})


class TheSessionCardDoesNotHammerADeadRelay(unittest.TestCase):
    """agent-mobile.js, the script the relay injects into opencode's page on a phone,
    fetched the session list again the moment a fetch failed: with the relay unreachable
    that is a loop, one request per failure (2,021 in 3 s in Chromium)."""

    MARKUP = ('<html><head><meta name="theme-color" content="#fff"></head>'
              '<body><div id="root"><div>opencode</div></div></body></html>')
    REFUSED = "__fetch = () => new Promise((_, no) => setTimeout(() => no(new TypeError('Failed to fetch')), 5));"
    SLOW = "__fetch = () => new Promise(ok => setTimeout(() => ok(__response(200, [])), 4000));"

    def card(self, setup, body):
        return pagejs.run(self, body, setup=setup, scripts=("agent-mobile.js",), markup=self.MARKUP,
                          opts={"media": {"(pointer: coarse)": True}})

    def test_a_failing_fetch_is_retried_later_not_at_once(self):
        r = self.card(self.REFUSED, r"""
        await __advance(3000);
        const early = __fetches.length;
        await __advance(60000);
        report({early, minute: __fetches.length});
        """)
        self.assertLessEqual(r["early"], 2, r)
        self.assertLessEqual(r["minute"], 8, r)
        self.assertGreaterEqual(r["minute"], 2, "it does try again")

    def test_a_slow_answer_is_not_asked_again_meanwhile(self):
        r = self.card(self.SLOW, r"""
        await __advance(3000);
        report({n: __fetches.length});
        """)
        self.assertEqual(r["n"], 1)


class TheEditCommandCannotRunAFileName(unittest.TestCase):
    """The curl shown for an edit put each reference's file name inside double quotes, where
    a shell still expands $(...): a reference named x$(cmd).png ran cmd for whoever pasted
    the line into a terminal."""

    def curl_for(self, name):
        return run(self, r"""
        IS.mode = 'edit'; IS.refs = [{name: NAME, dataUrl: 'data:image/png;base64,AAAA', w: 1, h: 1}];
        imgCurl();
        report(txt('img-curl'));
        """.replace("NAME", json.dumps(name)))

    def pasted(self, cmd):
        """The command as a terminal runs it, with curl replaced by a printer of its argv."""
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run(["bash", "-c", "curl(){ printf '%s\\n' \"$@\"; }\n" + cmd],
                               cwd=d, capture_output=True, text=True, timeout=20)
            made = sorted(x.name for x in pathlib.Path(d).iterdir())
        return p, made

    def test_a_command_in_a_name_is_not_run(self):
        p, made = self.pasted(self.curl_for("x$(touch PWNED)`touch PWNED2`.png"))
        self.assertEqual(made, [], "the pasted command ran something")
        args = p.stdout.splitlines()
        self.assertEqual(args[args.index("-F") + 1], 'image[]=@"x$(touch PWNED)`touch PWNED2`.png";type=image/png')

    def test_quotes_and_semicolons_stay_in_the_name(self):
        p, made = self.pasted(self.curl_for("it's \"a\"; b.png"))
        self.assertEqual((p.returncode, made), (0, []), p.stderr)
        args = p.stdout.splitlines()
        self.assertEqual(args[args.index("-F") + 1], 'image[]=@"it\'s \\"a\\"; b.png";type=image/png')


class TheCollapsedRailIsADesktopThing(unittest.TestCase):
    """A rail collapsed in a wide window stayed collapsed on a narrow one, where the rail is
    a drawer: 64 px of unlabelled icons, measured at 390 and 800 px."""

    def test_every_collapsed_rail_rule_is_scoped_above_980_px(self):
        rules = [(sel, media) for sel, media, _ in css_rules() if "body.railmin" in sel]
        self.assertTrue(rules, "the page has collapsed-rail rules")
        for sel, media in rules:
            with self.subTest(sel=sel):
                self.assertTrue(any("min-width:981px" in m.replace(" ", "") for m in media), media)



def z_index(sel, media_frag=None):
    """The z-index a selector declares, in the @media whose condition holds media_frag
    (None for a rule outside any @media), or None."""
    for s, media, decl in css_rules():
        if sel not in [x.strip() for x in s.split(",")]:
            continue
        cond = "".join(media).replace(" ", "")
        if (media_frag is None and not media) or (media_frag and media_frag.replace(" ", "") in cond):
            m = re.search(r"z-index:\s*(-?\d+)", decl)
            if m:
                return int(m.group(1))
    return None


class TheDrawerIsNotTrappedUnderItsVeil(unittest.TestCase):
    """On a phone no rail item could be tapped: .shell carried z-index:1, which made it a
    stacking context, so the drawer inside it (z-index 60) stacked as a whole at 1, under
    the veil its own opening draws (body::after, z-index 55). Every tap landed on the veil,
    whose click closes the drawer: the view never changed (2026-09-30). The same trap held
    the Agent's fullscreen frame under the head, over its own exit button. The browser
    check (touch-check.mjs) taps for real; these hold the mechanism in the stylesheet."""

    def test_the_shell_is_no_stacking_context(self):
        decl = [d for s, media, d in css_rules() if s.strip() == ".shell" and not media]
        self.assertTrue(decl, "the page has a .shell rule")
        self.assertNotRegex(decl[0], r"z-index", "a z-index here traps the drawer and the fullscreen frame")

    def test_no_view_keeps_a_filling_animation(self):
        """An animation still filling on opacity keeps the view a stacking context after it
        ends, which held the fullscreen frame under the head with .shell fixed."""
        for s, media, d in css_rules():
            if s.strip() == ".view":
                self.assertNotRegex(d, r"animation:[^;]*\b(both|forwards)\b", d)
                return
        self.fail("no .view rule")

    def test_on_a_phone_the_drawer_is_over_its_veil_and_both_over_the_dock(self):
        rail = z_index(".rail", "max-width:980px")
        veil = z_index("body.railopen::after", "max-width:980px")
        dock = z_index(".dock")
        self.assertIsNotNone(rail); self.assertIsNotNone(veil); self.assertIsNotNone(dock)
        self.assertGreater(rail, veil)
        self.assertGreater(veil, dock, "the dock is under the veil while the drawer is open")

    def test_the_fullscreen_frame_is_over_the_head_and_under_the_dialogs(self):
        frame = z_index("body.agentmax .agentframe")
        self.assertGreater(frame, z_index(".spine"))
        self.assertGreater(frame, z_index(".rail", "max-width:980px"))
        self.assertLess(frame, z_index(".scrim"))


class TheDrawerAndTheDialogsHandTheFocusBack(unittest.TestCase):
    """The drawer had no Escape and a closed dialog left the focus on the body: a keyboard
    started again from the top of the page every time."""

    def test_the_drawer_takes_the_focus_to_where_you_are_and_escape_gives_it_back(self):
        out = run(self, r"""
        showView('lanes');
        $('menubtn').click(); await __advance(10);
        const opened = document.body.classList.contains('railopen');
        const inside = document.activeElement && document.activeElement.dataset.view;
        document.dispatchEvent({type: 'keydown', key: 'Escape'});
        report({opened, inside, closed: !document.body.classList.contains('railopen'),
                back: document.activeElement === $('menubtn')});
        """)
        self.assertEqual(out, {"opened": True, "inside": "lanes", "closed": True, "back": True})

    def test_the_actions_menu_takes_the_focus_and_gives_it_back(self):
        out = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        $('actbtn').focus(); $('actbtn').click(); await __advance(10);
        const first = document.activeElement && document.activeElement.dataset.act;
        document.dispatchEvent({type: 'keydown', key: 'Escape'});
        report({first, hidden: $('menu').hidden, back: document.activeElement === $('actbtn')});
        """)
        self.assertEqual(out["hidden"], True)
        self.assertEqual(out["back"], True)
        self.assertTrue(out["first"], "the first action has the focus while the menu is open")


class TheTopBarCanEndTheSession(unittest.TestCase):
    """The login lasts as long as the cookie does. A red button at the right of the head
    asks the server to expire it and returns to /, which is the login page once it is gone."""

    def test_the_button_is_red_and_leaves_after_the_server_expired_the_cookie(self):
        r = run(self, r"""
        __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/logout' ? __response(200, {ok: true}) : new Promise(() => {});
        const b = $('logoutbtn');
        const before = {label: b.getAttribute('aria-label'), danger: b.classList.contains('danger')};
        b.click(); await __settle();
        report({before, asked: __fetches.filter(f => f.url === '/api/logout').map(f => JSON.parse(f.init.body)),
                href: location.href});
        """)
        self.assertEqual(r["before"], {"label": "Sign out", "danger": True})
        self.assertEqual(r["asked"], [{"csrf": "t"}])
        self.assertEqual(r["href"], "/")

    def test_the_button_is_disabled_while_a_load_runs_and_enabled_after(self):
        r = run(self, r"""
        __fetch = async (url) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/logout' ? __response(200, {ok: true}) : new Promise(() => {});
        const b = $('logoutbtn');
        SHEET = {mode: 'journey', target: 'stock', steps: [{name: 'switch'}], idx: 0, running: true, hidden: true};
        journeyChanged();
        const during = {disabled: b.disabled, title: b.title};
        SHEET.running = false; journeyChanged();
        const after = {disabled: b.disabled, title: b.title};
        b.click(); await __settle();
        report({during, after, asked: __fetches.filter(f => f.url === '/api/logout').length, href: location.href});
        """)
        self.assertTrue(r["during"]["disabled"], "a running load disables sign out instead of opening a toast")
        self.assertIn("A load is running", r["during"]["title"])
        self.assertFalse(r["after"]["disabled"], "the button comes back when the load ends")
        self.assertEqual(r["after"]["title"], "Sign out")
        self.assertEqual(r["asked"], 1, "a click after the load ends still signs out")
        self.assertEqual(r["href"], "/")

    def test_a_refused_or_failed_logout_stays_on_the_page_and_says_so(self):
        r = run(self, r"""
        const out = {};
        for (const [name, answer] of [['refused', () => __response(403, {error: 'csrf'})],
                                      ['down', () => { throw new Error('network down'); }]]){
          __fetch = async (url) => url === '/api/csrf' ? __response(200, {token: 't'}) : answer();
          $('logoutbtn').click(); await __settle();
          out[name] = {href: location.href, toast: [...$('toasts').children].map(t => t.textContent).pop()};
        }
        report(out);
        """)
        for name in ("refused", "down"):
            with self.subTest(answer=name):
                self.assertNotEqual(r[name]["href"], "/", "the session is still open: do not open the dashboard")
                self.assertIn("Could not sign out", r[name]["toast"])


class TheCopyIconsAreAFingerTarget(unittest.TestCase):
    """The inline copy icon (28 px) out-ranked the coarse-pointer rule of .icon-btn, so under a
    finger it stayed under the 44 px the cockpit asks for."""

    def test_every_copy_icon_is_44_px_under_a_coarse_pointer(self):
        coarse = [(s, d) for s, m, d in css_rules() if any("pointer:coarse" in c.replace(" ", "") for c in m)]
        for sel in (".copy-icon", ".copy-icon.copy-inline"):
            with self.subTest(sel=sel):
                decl = next((d for s, d in coarse if sel in [p.strip() for p in s.split(",")]
                             and "width:44px" in d and "height:44px" in d), None)
                self.assertIsNotNone(decl, sel)


class ATableCellCarriesItsColumnName(unittest.TestCase):
    """On a phone the Library's wide tables stack each row into a card, and a line without
    its column's name is a value nobody can read. A cell spanning columns has no one name."""

    def test_each_cell_is_labelled_by_its_column_and_a_span_is_not(self):
        out = run(self, r"""
        const t = $('rcp-table'), tb = t.tBodies[0];
        const a = tb.insertRow(); ['r', 'img', 'ckpt', 'drafter', 'serve', 'disk', 'lane'].forEach(v => { a.insertCell().textContent = v; });
        const b = tb.insertRow(); b.insertCell().textContent = 'bad'; const w = b.insertCell(); w.colSpan = 6; w.textContent = 'invalid';
        labelCells(t);
        report({a: [...a.cells].map(c => c.dataset.label || null), b: [...b.cells].map(c => c.dataset.label || null)});
        """)
        self.assertEqual(out["a"], ["Recipe", "Engine", "Checkpoint", "Drafter", "Serving", "On disk", "Against the lane"])
        self.assertEqual(out["b"], ["Recipe", None])


class ALongPromptIsSaidWhileItIsComputed(unittest.TestCase):
    """Issue #61 (2026-10-30): a prompt of 494,089 tokens the cache could not serve took 19 min before
    its first token on the Ornith lane, and the page said "1 running", its last five minutes "quiet",
    and showed the request "in flight" with an empty Took cell: a user took it for a hang."""

    BODY = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-ornith-122b.service'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, units: U, lifecycle: life({'qwen38-ornith-122b.service': eng('ready', {target: 'ornith-122b'})})});
    feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0, num_tokens: 1301680, num_used_tokens: 312000}], prompt: %s}});
    feed({feed: {rows: [{ts: '2026-10-30T20:17:24', peer: '127.0.0.1:58172', path: '/v1/chat/completions', bytes: 1885967,
                         secs: null, age: 760.2, kind: 'live', outcome: 'in flight', detail: null}]}});
    feed({metrics: {lane: 'qwen38-ornith-122b.service', requests: 0, watched_s: 160}});
    const row = $('feed').tBodies[0].rows[0];
    report({act: txt('act-facts'), cap: txt('tr-cap'), took: row.cells[4].textContent,
            outcome: row.cells[5].textContent, wm: txt('wm-cap')});
    """
    PROMPT = "{tokens: 494089, held: 312000, share: 0.631, elapsed: 760, left_min_s: 380}"

    def test_how_far_the_prompt_has_got_and_a_floor_of_the_time_left(self):
        r = run(self, self.BODY % self.PROMPT)
        progress = "63 % of 494,089 tokens after 12 min 40, at least 6 min left"
        said = "computing its prompt: " + progress
        # on Now, the Activity panel says it: the view's lede, which said it first, is gone (2026-11-08)
        self.assertIn("Computing its prompt" + progress, r["act"])
        self.assertEqual(r["cap"], "1 running, computing a prompt")
        self.assertEqual(r["took"], "12 min 40", "the request in flight says how long it has been so")
        self.assertIn(said, r["outcome"])
        self.assertEqual(r["wm"], "computing a prompt", "not \"quiet\"")

    def test_without_a_prompt_being_computed_the_page_says_what_it_said(self):
        r = run(self, self.BODY % "null")
        self.assertNotIn("computing", (r["act"] + r["cap"] + r["outcome"]).lower())
        self.assertEqual(r["cap"], "1 running")
        self.assertEqual(r["took"], "12 min 40")
        self.assertEqual(r["wm"], "quiet")

    def test_a_floor_is_said_rounded_down(self):
        # fmtMin rounds to the nearest minute: a floor of 150 s read "at least 3 min" (code review, 2026-10-31)
        for left, said in ((150, "at least 2 min left"), (89.9, "at least 89 s left"), (3659, "at least 1 h 00 left"),
                           (90, "at least 1 min left")):
            with self.subTest(left=left):
                r = run(self, self.BODY % f"{{tokens: 494089, held: 312000, share: 0.631, elapsed: 760, left_min_s: {left}}}")
                self.assertIn(said, r["act"])

    def test_near_its_end_no_floor_is_said(self):
        r = run(self, self.BODY % "{tokens: 494089, held: 489148, share: 0.99, elapsed: 1121, left_min_s: null}")
        self.assertIn("Computing its prompt99 % of 494,089 tokens after 18 min 41, almost done", r["act"])
        self.assertIn("computing its prompt: 99 % of 494,089 tokens after 18 min 41, almost done", r["outcome"])


class ALongPromptSentAgainIsSaid(unittest.TestCase):
    """Issue #61 (2026-10-30): Claude Code left a prompt of 500,161 tokens without an answer after 620 s,
    twice, then 300 s, twice, and the engine kept what it had computed only every other time. The
    proxy says so (v6.49), and the page with it, with what widens the client's timeout."""

    def test_the_banner_says_who_left_after_how_long_and_what_to_change(self):
        r = run(self, r"""
        const now = Date.now() / 1000;
        feed({config: CONFIG, units: UNITS, reqguard: {guard: {}, zombies: {}, state: 'ok', verdict: 'holding',
              resent: {count: 2, last: {at: now - 600, secs: 621, n: 2, who: 'claude-cli/2.1.314',
                                        advice: 'Claude Code gives up on a turn after 10 min, then 5 min without streaming: claude-local lets it wait (docs/clients.md)'}}}});
        report({banner: txt('banners')});
        """)
        self.assertIn("A client gave up on a long prompt and sent it again.", r["banner"])
        self.assertIn("2 times in the last 24 h, the last 10 min 00 ago: claude-cli/2.1.314 left it without an answer "
                      "after 10 min 21 (2 times in a row)", r["banner"])
        self.assertIn("claude-local lets it wait (docs/clients.md).", r["banner"])
        # what its prefix cache kept, if anything: on 2026-10-30 it kept nothing of the first 10 min
        self.assertIn("and the engine computed it again, from what its prefix cache had kept of it, if anything.", r["banner"])

    def test_no_banner_without_a_line(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, reqguard: {guard: {}, zombies: {}, state: 'ok', verdict: 'holding',
              resent: {count: 0, last: null}}});
        report({banner: txt('banners')});
        """)
        self.assertNotIn("sent it again", r["banner"] or "")


class TheCockpitsProbeWearsNoAlarmColour(unittest.TestCase):
    """The request log painted the cockpit's own route probe the red of a failure."""

    def test_a_probe_row_is_not_painted_as_a_failure(self):
        out = run(self, r"""
        feed({feed: {rows: [{ts: '2026-09-30T17:04:05', peer: '127.0.0.1:56836', path: '/v1/systemone', bytes: 40, secs: 0,
                             kind: 'probe', outcome: "422 as designed: the cockpit's probe"},
                            {ts: '2026-09-30T17:04:06', peer: '100.78.198.77:1', path: '/v1/chat/completions', bytes: 9, secs: 0,
                             kind: 'fail', outcome: '503 engine unreachable'}]}});
        report([...$('feed').tBodies[0].rows].map(tr => tr.cells[5].querySelector('.tag').className.trim()));
        """)
        self.assertEqual(sorted(out), ["tag", "tag err"])


class AVideoNeverGoesBackAPhase(unittest.TestCase):
    """Once the decode was done, the lane's journal named no phase while the file was
    written, and the Video view read "Reading the prompt" for the last seconds of every
    run (the reference box, 2026-09-30)."""

    def test_after_the_steps_it_reads_decoding_not_reading_the_prompt(self):
        out = run(self, r"""
        VS.inflight = Date.now(); VS.seen = null;
        VS.run = {phase: 'denoise', step: 48, steps: 49, s_per_step: 12.8, left_s: 13}; vidDrawProgress();
        const during = txt('vid-prog-lab');
        VS.run = null; vidDrawProgress();
        const after = txt('vid-prog-lab');
        VS.inflight = Date.now(); VS.seen = null; VS.run = null; vidDrawProgress();
        report({during, after, fresh: txt('vid-prog-lab')});
        """)
        self.assertTrue(out["during"].startswith("Denoising"), out)
        self.assertEqual(out["after"], "Decoding video and sound")
        self.assertEqual(out["fresh"], "Reading the prompt", "a new request starts from the prompt")


class TheServingLanesPoolIsTheLiveOne(unittest.TestCase):
    """The rack and the Lanes view read the pool from the boots this cockpit watched: one
    restarted after the serving lane booted said "KV pool this boot: 400,384 tokens" while
    the engine reported 491,136 (2026-09-30)."""

    def test_the_serving_text_lane_shows_what_its_engine_reports(self):
        out = run(self, r"""
        const flash = eng('ready', {target: 'flash', pools: {n: 3, last: 400384, min: 400384, max: 575744, spread_pct: 30.5}, boots: [650, 660, 670]});
        const u27 = eng('stopped', {pools: {n: 2, last: 926495, min: 880417, max: 926495, spread_pct: 5}, boots: [460]});
        const units = {units: Object.assign({}, UNITS.units, {'qwen38-flash.service': {active: 'active', enabled: 'enabled'},
                                                          'qwen38-sglang.service': {active: 'inactive', enabled: 'disabled'}})};
        feed({config: CONFIG, units, engine_info: {info: {max_total_num_tokens: 491136}},
              lifecycle: life({'qwen38-flash.service': flash, 'qwen38-sglang.service': u27})});
        report({flash: lanePool('qwen38-flash.service', flash), u27: lanePool('qwen38-sglang.service', u27)});
        """)
        self.assertEqual(out, {"flash": 491136, "u27": 926495})

    def test_right_after_a_switch_the_other_lanes_pool_is_not_shown_as_this_boots(self):
        """The engine read refreshes every 30 s: just after a switch it still holds the
        previous lane's pool, and says which target it read."""
        out = run(self, r"""
        const flash = eng('ready', {target: 'flash', pools: {n: 1, last: 400384}, boots: [650]});
        const units = {units: Object.assign({}, UNITS.units, {'qwen38-flash.service': {active: 'active', enabled: 'enabled'},
                                                          'qwen38-sglang.service': {active: 'inactive', enabled: 'disabled'}})};
        feed({config: CONFIG, units, engine_info: {served_target: 'uncensored', info: {max_total_num_tokens: 926495}},
              lifecycle: life({'qwen38-flash.service': flash})});
        report(lanePool('qwen38-flash.service', flash));
        """)
        self.assertEqual(out, 400384)


class RunningIsWhatTheEngineRuns(unittest.TestCase):
    """The engine's load counts a queued request in num_reqs too (the /get_load shape the
    cockpit projects: running plus waiting, the waiting ones again in num_waiting_reqs). The
    page wrote num_reqs under "Running" beside "Waiting": eight long prompts on a lane that
    ran two and queued three read "5 Running, 3 Waiting" (found live, 2026-10-01)."""

    BODY = r"""
    feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')}),
          engine_fast: {load: [{num_reqs: %d, num_waiting_reqs: %d, num_tokens: 1000, num_used_tokens: 1000}]}});
    report({run: txt('tr-run'), wait: txt('tr-wait'), cap: txt('tr-cap'),
            sub: txt('serving-sub'), act: txt('act-v'), actk: txt('act-k'), series: SERIES.req.slice(-1)[0]});
    """

    def test_running_and_waiting_add_up_to_what_the_engine_holds(self):
        r = run(self, self.BODY % (5, 3))
        self.assertEqual((r["run"], r["wait"]), ("2", "3"), r)
        self.assertEqual(r["cap"], "2 running, 3 waiting", r)
        self.assertTrue(r["sub"].startswith("2 running, 3 waiting"), r)
        self.assertEqual((r["act"], r["actk"]), ("2", "running, 3 waiting"), r)
        self.assertEqual(r["series"], 2, r)

    def test_a_queue_with_nothing_running_says_so(self):
        """Every request queued, none admitted yet: the page said "3 running"."""
        r = run(self, self.BODY % (3, 3))
        self.assertEqual((r["run"], r["wait"]), ("0", "3"), r)
        self.assertEqual(r["cap"], "3 waiting", r)
        self.assertEqual((r["act"], r["actk"]), ("0", "nothing running, 3 waiting"), r)

    def test_one_running_reads_singular_and_idle_reads_idle(self):
        r = run(self, self.BODY % (1, 0))
        self.assertEqual((r["run"], r["cap"]), ("1", "1 running"), r)
        self.assertEqual((r["act"], r["actk"]), ("1", "running, 0 waiting"), r)
        r = run(self, self.BODY % (0, 0))
        self.assertEqual((r["run"], r["wait"], r["cap"]), ("0", "0", "idle"), r)
        self.assertEqual((r["act"], r["actk"]), ("0", "nothing running"), r)



class TheNowViewStartsWithThePool(unittest.TestCase):
    """A capture of 2026-11-08 (MacBook): "Now" in 40 px over a sentence that said the capsule again (« 27B stock
    holds the box and has served for 22 h 22. No request is running. ») took 100 px above the memory pool for
    nothing: the rail already says Now, the capsule says what serves, its state, its load and how long it has been up.
    The machine vitals then moved to the top (2026-11-12): the box's own numbers answer before the pool does."""

    def test_its_title_is_for_screen_readers_and_no_sentence_repeats_the_capsule(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')}),
              engine_fast: {load: [{num_reqs: 0, num_waiting_reqs: 0, num_tokens: 1000, num_used_tokens: 0}]}});
        const v = $('view-now'), h = $('h-now');
        report({sr: h.classList.contains('sr'), labelled: v.getAttribute('aria-labelledby'), head: !!v.querySelector('.vhead'),
                lede: !!$('now-lede'), kids: v.children.map(c => c.id || c.localName), sub: txt('serving-sub')});
        """)
        self.assertTrue(r["sr"], r)
        self.assertEqual(r["labelled"], "h-now")
        self.assertFalse(r["head"], r)
        self.assertFalse(r["lede"], r)
        self.assertEqual(r["kids"][:3], ["h-now", "vitals", "pool"], "the vitals come first on screen, then the pool")
        # what the sentence said, the capsule says: idle, up 10 min
        self.assertIn("idle", r["sub"])
        self.assertIn("up 10 min", r["sub"])


class TheStreamSendsWhatChanged(unittest.TestCase):
    """The state came whole 2.6 times a second, 77 KB/s a tab left open (found in the audit of 2026-11-30). The page asks for
    what changed, and shows the same: a collector not read again keeps its data and ages, one read again with the same
    data keeps it and is fresh, and a new stream starts from its own whole state."""

    def test_what_is_not_sent_again_stays(self):
        r = run(self, r"""
        const now = Date.now() / 1000;
        connect();
        const es1 = __eventsources.at(-1), say = f => es1.onmessage({data: JSON.stringify(f)});
        const gpu = (w, ts) => ({data: {power_w: w, temp_c: 50, use_pct: 7, procs: [], clock: {mhz: 900}}, ts});
        say({config: {data: CONFIG, ts: now}, gpu: gpu(60, now), machine: {data: {cpu_pct: 5}, ts: now}});
        const first = txt('vt-gpu');
        say({machine: {data: {cpu_pct: 6}, ts: now + 60}});          // the GPU was not read again: its data stays, and ages
        const kept = txt('vt-gpu'), aged = lastAges.gpu;
        say({gpu: {ts: now + 60}});                                  // read again, the same data
        const same = txt('vt-gpu'), fresh = lastAges.gpu;
        say({gpu: gpu(90, now + 61)});
        const changed = txt('vt-gpu');
        connect();                                                   // a new stream, its own whole state
        __eventsources.at(-1).onmessage({data: JSON.stringify({gpu: gpu(5, now + 70)})});
        report({url: es1.url, first, kept, aged, same, fresh, changed, after: txt('vt-gpu'), machine: 'machine' in lastState,
                closed: es1.closed});
        """)
        self.assertEqual(r["url"], "/api/stream?changes=1")
        self.assertIn("60 W", r["first"])
        self.assertIn("60 W", r["kept"])
        self.assertAlmostEqual(r["aged"], 60, delta=0.01)
        self.assertIn("60 W", r["same"])
        self.assertEqual(r["fresh"], 0)
        self.assertIn("90 W", r["changed"])
        self.assertIn("5 W", r["after"])
        self.assertFalse(r["machine"])
        self.assertTrue(r["closed"])


class NowSaysTheGpusUse(unittest.TestCase):
    """Asked on 2026-11-30: the GPU's use in Now, in percent, with something that fills."""

    def test_the_percent_its_glyph_and_the_clock(self):
        r = run(self, r"""
        const read = () => ({v: $('vt-use').children[1].textContent, s: $('vt-use').children[2].textContent,
          h: $('vt-use-glyph').querySelector('.gauge-fill-rect').getAttribute('height'), kind: $('vt-use-glyph').dataset.kind});
        const before = read();
        feed({gpu: {power_w: 72, temp_c: 71, use_pct: 96, procs: [{pid: 1, mem: '1 MiB', name: 'x'}], clock: {mhz: 2535}}});
        const busy = read();
        feed({gpu: {power_w: 5, temp_c: 40, use_pct: 0, procs: [], clock: {mhz: 208}}});
        const idle = read();
        feed({gpu: {power_w: null, temp_c: null, use_pct: null, procs: null, clock: {mhz: null}}});
        const silent = read();
        feed({gpu: {power_w: 5, temp_c: 40, procs: []}});          // a cockpit that has not read it yet
        report({before, busy, idle, silent, none: read(), tiles: $('vitals').children.length});
        """)
        self.assertEqual(r["before"]["v"], "…")
        self.assertEqual(r["busy"], {"v": "96 %", "s": "2,535 MHz", "h": "9.6", "kind": "ok"})
        self.assertEqual(r["idle"], {"v": "0 %", "s": "208 MHz", "h": "0", "kind": "ok"})
        for k in ("silent", "none"):
            self.assertEqual((r[k]["v"], r[k]["s"], r[k]["kind"]), ("n/a", "", "none"), k)
        self.assertEqual(r["tiles"], 7)


class TheVitalsWearTheirReading(unittest.TestCase):
    """Each vital carries a glyph at the right of its value: five bars for the CPU, and a
    fill icon for power, temperature, disk, swap and driver refusals. The glyph follows
    the reading, and a collector that did not answer leaves an empty outline, never a
    plausible green."""

    def test_the_glyphs_follow_value_thresholds_and_unread_is_empty(self):
        r = run(self, r"""
        const glyph = id => { const g = $(id); return {kind: g.dataset.kind, pct: g.dataset.pct,
          lit: g.querySelectorAll('i.on').length}; };
        const clip = id => { const r = $(id).querySelector('.gauge-fill-rect');
          return {y: r.getAttribute('y'), h: r.getAttribute('height')}; };
        feed({machine: {cpu_pct: {cpu: 60}, load: [0.5], disks: {home: {total: 1000 * GIB, free: 5 * GIB}},
                        mem: {SwapTotal: 10 * GIB, SwapFree: 1 * GIB}},
              gpu: {power_w: 95, temp_c: 90, procs: []},
              kernel: {nvrm_oom_1h: 250, nvrm_last: '2026-11-12T10:00:00Z'}});
        const read = {cpu: glyph('vt-cpu-glyph'), gpu: glyph('vt-gpu-glyph'), temp: glyph('vt-temp-glyph'),
                      disk: glyph('vt-disk-glyph'), swap: glyph('vt-swap-glyph'), nvrm: glyph('vt-nvrm-glyph')};
        const cards = {temp: $('vt-temp').className, nvrm: $('vt-nvrm').className};
        feed({machine: {cpu_pct: {cpu: 60}, load: [0.5], disks: {}, mem: {}},
              gpu: {power_w: 95, temp_c: 85, procs: []}, kernel: {nvrm_oom_1h: 250, nvrm_last: null}});
        const at85 = {kind: glyph('vt-temp-glyph').kind, card: $('vt-temp').className, word: $('vt-temp').children[2].textContent};
        feed({machine: {cpu_pct: {cpu: 60}, load: [0.5], disks: {}, mem: {}},
              gpu: {power_w: 95, temp_c: 75, procs: []}, kernel: {nvrm_oom_1h: 250, nvrm_last: null}});
        const at75 = {kind: glyph('vt-temp-glyph').kind, word: $('vt-temp').children[2].textContent};
        feed({machine: {cpu_pct: {cpu: 0}, load: [], disks: {}, mem: {SwapTotal: 10 * GIB, SwapFree: 5 * GIB}},
              gpu: {}, kernel: {}});
        const half = clip('vt-swap-glyph');
        feed({machine: {cpu_pct: {cpu: 10}, load: [0], disks: {home: {total: 31 * GIB, free: 28 * GIB}},
                        mem: {SwapTotal: 8 * GIB, SwapFree: 8 * GIB}}, gpu: {}, kernel: {}});
        const small = glyph('vt-disk-glyph');
        feed({machine: {cpu_pct: {cpu: null}, load: [], disks: {}, mem: {SwapTotal: 0, SwapFree: 0}},
              gpu: {power_w: null, temp_c: null, procs: null}, kernel: {nvrm_oom_1h: null, nvrm_last: null}});
        const silent = {cpu: glyph('vt-cpu-glyph'), gpu: glyph('vt-gpu-glyph'), temp: glyph('vt-temp-glyph'),
                        disk: glyph('vt-disk-glyph'), swap: glyph('vt-swap-glyph'), nvrm: glyph('vt-nvrm-glyph')};
        report({read, cards, at85, at75, half, small, silent});
        """)
        self.assertEqual(r["read"]["cpu"], {"kind": "bars", "pct": "60", "lit": 3})
        self.assertEqual(r["read"]["gpu"], {"kind": "bad", "pct": "95", "lit": 0})
        self.assertEqual(r["read"]["temp"], {"kind": "bad", "pct": "90", "lit": 0})
        self.assertEqual(r["read"]["disk"], {"kind": "bad", "pct": "1", "lit": 0})
        self.assertEqual(r["small"], {"kind": "ok", "pct": "90", "lit": 0}, "a small volume that is 90 % free stays green")
        self.assertEqual(r["read"]["swap"], {"kind": "bad", "pct": "90", "lit": 0})
        self.assertEqual(r["read"]["nvrm"], {"kind": "bad", "pct": "100", "lit": 0})
        self.assertEqual(r["cards"], {"temp": "vital err", "nvrm": "vital err"})
        self.assertEqual(r["at85"], {"kind": "bad", "card": "vital err", "word": "hot: give it air"},
                         "the words change at the same degrees as the glyph and the card")
        self.assertEqual(r["at75"], {"kind": "warn", "word": "warm"})
        self.assertEqual(r["half"], {"y": "9", "h": "4"}, "half swap fills half of the memory stick body")
        for name in ("cpu", "gpu", "temp", "disk", "swap", "nvrm"):
            with self.subTest(glyph=name):
                self.assertEqual(r["silent"][name]["pct"], "none")
                self.assertEqual(r["silent"][name]["lit"], 0)
        for name in ("gpu", "temp", "disk", "swap", "nvrm"):
            with self.subTest(glyph=name):
                self.assertEqual(r["silent"][name]["kind"], "none")


class TheLaneCalloutKeepsItsDistance(unittest.TestCase):
    """Decide, Image and Video each say which lane they need just above their studio.
    The banner or boot card sat flush against the block below it, so the sentence that told
    someone what to load ran into the form it belonged to (2026-11-12)."""

    def test_each_callout_adds_the_same_step_below_itself(self):
        rule = next(((sel, decl) for sel, media, decl in css_rules()
                     if not media and "#s1-note:not([hidden])" in sel), None)
        self.assertIsNotNone(rule, "the lane callout spacing rule is gone")
        selectors, decl = rule
        for wanted in ("#s1-note:not([hidden])", "#img-lane:not(:empty)", "#vid-lane:not(:empty)"):
            with self.subTest(selector=wanted):
                self.assertIn(wanted, selectors)
        self.assertIn("margin-bottom:var(--s-5)", decl.replace(" ", ""))


class EachVersionIsNamedOnce(unittest.TestCase):
    """The Now view's card of a lane says the official name of the version it loads, its model said
    once: the lane's name with a version after it read "Nemotron 3.5 Bolt Bolt" on the reference box (2026-10-16),
    and the FP4-Local lane's "Flash FP4-Local (NVIDIA) FP4-Local" (2026-10-20). Who publishes the build comes after
    " · " and may share a word with the model (Ornith 1.5 122B NVFP4 · Ornith AI)."""

    def test_no_card_repeats_its_version(self):
        r = run(self, r"""
        const out = {};
        for (const [unit, targets] of Object.entries(LANE_TARGETS)) for (const t of targets) {
          const units = {units: Object.assign({}, UNITS.units, {[unit]: {active: 'active', enabled: 'enabled'}})};
          feed({config: CONFIG, units, lifecycle: life({[unit]: eng('ready', {target: t})})});
          out[t] = bay(unit).h.textContent;
        }
        report(out);
        """)
        self.assertGreaterEqual(len(r), 14, r)
        for t, title in r.items():
            with self.subTest(target=t):
                words = title.split(" · ")[0].split()
                self.assertEqual(len(words), len(set(words)), title)
        self.assertEqual((r["nemotron"], r["nemotron-super"], r["kolibri-nvfp4"], r["stock"], r["flash-local"]),
                         ("Nemotron 3.5 Bolt 24GB · NVIDIA", "Nemotron 3.5 Super VL NVFP4 · NVIDIA",
                          "Kolibri-1 NVFP4 · Quantinine", "Qwen3.8 27B NVFP4 · RadixArk", "Qwen3.8 Flash-Next FP4-Local · NVIDIA"))


class TheLanesViewCountsNoLanes(unittest.TestCase):
    def test_its_intro_names_no_number_of_lanes(self):
        # "Five lanes share one pool" stayed when the sixth came (found on the reference box,
        # 2026-10-16): the view lists them, its intro does not count them
        html = (pagejs.STATIC / "index.html").read_text()
        intro = re.search(r'<h1 id="h-lanes">Lanes</h1><p>(.*?)</p>', html, re.S).group(1)
        self.assertIn("share one pool", intro)
        self.assertNotRegex(intro, r"(?i)\b(two|three|four|five|six|seven|eight|nine|ten|\d+) lanes\b")


class TheStartGuardAndALostSchedulerAreSaidAsTheyAre(unittest.TestCase):
    """A lane the start guard held read "starting", one it refused "keeps crashing: it dies
    during startup", and a server left without its scheduler only "stopped answering",
    which says it may come back (issue #26: none of the three does by waiting)."""
    U = 'qwen38-sglang.service'
    HELD = 'what is left of an engine still holds 16 GiB of GPU memory: 1756018 sglang::stuck 16578 MiB'

    def page(self, engine, config="{}"):
        return run(self, r"""
        const units = {units: Object.assign({}, UNITS.units, {'qwen38-sglang.service': {active: 'activating', enabled: 'enabled'}})};
        feed({config: Object.assign({}, CONFIG, %s), units, lifecycle: life({'qwen38-sglang.service': %s})});
        report({banner: txt('banners'), card: laneCard('qwen38-sglang.service').state.textContent,
                boot: laneCard('qwen38-sglang.service').boot.textContent, bay: bay('qwen38-sglang.service').state.textContent,
                why: laneCard('qwen38-sglang.service').why.textContent, whyClass: laneCard('qwen38-sglang.service').why.className});
        """ % (config, engine))

    def test_a_held_start_says_what_holds_it(self):
        r = self.page("eng('starting', {held: '%s', elapsed: 20})" % self.HELD)
        self.assertIn("waits for GPU memory.", r["banner"])
        self.assertIn("What is left of an engine still holds 16 GiB", r["banner"])
        self.assertIn("It starts by itself once that memory is back", r["banner"])
        self.assertNotIn("crashing", r["banner"])
        self.assertEqual((r["card"], r["bay"]), ("waiting for GPU memory", "waiting for GPU memory"))
        self.assertIn("Waiting for GPU memory: " + self.HELD, r["boot"])

    ROOM = ("its engine needs 101.0 GiB available to start and the box has 71.2 GiB, waited 30 s of 600. The largest other "
            "holders: python3 30.1 GiB.")

    def test_a_start_that_waits_for_room_says_it_ends_and_what_to_do(self):
        """The room a start waits for (v1.70.2) is held by other programs, and that wait ends after 10 minutes: the page
        said of it what it says of the memory the driver kept, that it comes back by itself, and the freeze that is about."""
        r = self.page("eng('starting', {held: %s, held_room: true})" % json.dumps(self.ROOM))
        self.assertIn("waits for memory.", r["banner"])
        self.assertIn("Its engine needs 101.0 GiB available to start and the box has 71.2 GiB", r["banner"])
        self.assertIn("python3 30.1 GiB. It starts by itself once there is enough, and is refused after 10 minutes", r["banner"])
        self.assertNotIn("the driver kept", r["banner"])
        self.assertEqual((r["card"], r["bay"]), ("waiting for memory", "waiting for memory"))
        self.assertIn("Waiting for memory: its engine needs 101.0 GiB", r["boot"])
        self.assertNotIn("GPU memory", r["boot"])
        self.assertNotIn("..", r["banner"] + r["boot"])

    def test_a_refused_start_is_no_crash_loop(self):
        r = self.page("eng('failed', {restarting: true, restarts: 4, refused: 'the GPU driver holds 50.9 GiB that no process accounts for'})")
        self.assertIn("is not starting.", r["banner"])
        self.assertIn("The GPU driver holds 50.9 GiB that no process accounts for.", r["banner"])
        self.assertIn("systemd checks again every 15 s", r["banner"])
        self.assertNotIn("keeps crashing", r["banner"])
        self.assertEqual(r["card"], "not starting: GPU memory held")

    def test_a_gpu_that_cannot_start_it_is_no_matter_of_memory(self):
        """Issue #54: a flash lane on a GPU outside its ATS mode read "not starting: GPU memory
        held", sent after memory and a reboot that change nothing (review, 2026-10-19)."""
        r = self.page("eng('failed', {restarting: false, cannot: \"the GPU's addressing mode is None "
                      "(nvidia-smi --query-gpu=addressing_mode) and the flash lane needs ATS\"})")
        self.assertIn("cannot start on this box.", r["banner"])
        self.assertIn("The GPU's addressing mode is None", r["banner"])
        self.assertIn("Load another lane from Lanes.", r["banner"])
        for wrong in ("GPU memory", "reboot", "keeps crashing", "memory is back"):
            self.assertNotIn(wrong, r["banner"])
        self.assertEqual(r["card"], "cannot start on this GPU")

    def test_a_missing_file_says_which_and_what_brings_it_back(self):
        """The Flash FP4-Local unit's guard: a file its engine reads is missing, and the unit exited
        78. Its line was of no form the cockpit reads, so the lane said "keeps crashing", and a
        "cannot start" would have blamed the GPU's ATS mode (found in review, 2026-10-20)."""
        why = ("/home/u/flash-local-ple/2a1129b5 is missing (its checkpoint, or a copy of its n-gram table). "
               "Load the lane from the cockpit, or run ./switch-model.sh flash-local")
        r = self.page("eng('failed', {restarting: false, lacks: %s})" % json.dumps(why))
        self.assertIn("cannot start: a file it reads is missing.", r["banner"])
        self.assertIn("/home/u/flash-local-ple/2a1129b5 is missing", r["banner"])
        self.assertIn("./switch-model.sh flash-local", r["banner"])
        for wrong in ("ATS", "GPU memory", "keeps crashing"):
            self.assertNotIn(wrong, r["banner"] + r["why"])
        self.assertEqual(r["card"], "cannot start: a file is missing")
        self.assertIn("Load the lane from the cockpit", r["why"])

    def test_a_missing_files_path_breaks_inside_its_card(self):
        """The reason holds a whole path, with no space to break at, in a flex line that did not
        break: on a phone the page scrolled sideways while the lane was down (found in review,
        2026-10-20, 677 px of page for 500 on screen). The line breaks anywhere, at every width."""
        why = ("/home/u/.cache/huggingface/hub/models--nvidia--Qwen3.8-Flash-Next-FP4-Local/snapshots/"
               "b9ce18a6887e18c089fdea8509a33e63429a3300/model.safetensors.index.json is missing")
        r = self.page("eng('failed', {restarting: false, lacks: %s})" % json.dumps(why))
        self.assertIn(why, r["why"])
        cls = r["whyClass"].split()
        decls = [d for sel, media, d in css_rules() if not media
                 and any(part.strip() == "." + c for c in cls for part in sel.split(","))]
        self.assertTrue(any(re.search(r"overflow-wrap:\s*anywhere", d) and re.search(r"min-width:\s*0\b", d)
                            for d in decls), decls)

    def test_a_vllm_lane_refused_for_room_says_so_while_nothing_else_serves(self):
        """The room its engine asks (engine-preflight.sh room, v1.70.1): a lane meant to serve that its guard refused for
        too little memory got no banner at all, made for the lanes beside every lane, whose card says it. Now it does,
        once, until another lane serves; a lane beside still gets none."""
        room = ("its engine needs 100.3 GiB available to start (80% of the memory and what its own processes take first) "
                "and the box has 71.2 GiB. The largest other holders: ollama 30.0 GiB. Close what is not needed, or Load "
                "the lane with a smaller memory setting where it has one, then start it again")
        r = run(self, r"""
        const room = %s;
        const refused = eng('failed', {restarting: false, room});
        const alone = {units: Object.assign({}, UNITS.units, {'qwen38-kolibri.service': {active: 'failed', enabled: 'disabled'}})};
        feed({config: CONFIG, units: alone, lifecycle: life({'qwen38-kolibri.service': refused})});
        const first = txt('banners'), why = laneCard('qwen38-kolibri.service').why.textContent,
              card = laneCard('qwen38-kolibri.service').state.textContent;
        const served = {units: Object.assign({}, alone.units, {'qwen38-sglang.service': {active: 'active', enabled: 'enabled'}})};
        feed({config: CONFIG, units: served, lifecycle: life({'qwen38-kolibri.service': refused, 'qwen38-sglang.service': eng('ready')})});
        const then = txt('banners');
        const beside = {units: Object.assign({}, UNITS.units, {'qwen38-clipstral.service': {active: 'failed', enabled: 'disabled'}})};
        feed({config: CONFIG, units: beside, lifecycle: life({'qwen38-clipstral.service': refused})});
        report({first, why, card, then, beside: txt('banners')});
        """ % json.dumps(room))
        self.assertIn("Kolibri-1 did not start: too little memory.", r["first"])
        self.assertIn("Its engine needs 100.3 GiB available to start", r["first"])
        self.assertIn("then start it again.", r["first"])
        self.assertNotIn("again..", r["first"])
        self.assertNotIn("keeps crashing", r["first"])
        self.assertEqual(r["card"], "not started: too little memory")
        self.assertIn("Its engine needs 100.3 GiB", r["why"])
        self.assertNotIn("too little memory.", r["then"])
        self.assertNotIn("too little memory.", r["beside"])

    def test_a_lane_that_gave_up_or_needs_a_reboot_says_why_and_what_to_do(self):
        """v1.70.2: a start that cannot succeed stops with exit 78 and its head's words (lane-head.sh, the guard at two
        refusals in a row): the page says why and what to do, the reboot whatever else serves (the GPU driver serves no
        lane), the rest while no other lane serves; never "keeps crashing", which said to stop a loop that no longer runs."""
        gave = "its engine stopped twice in a row before it answered. Its journal in Logs says why; a Load starts it again"
        boot = ("the GPU driver does not answer nvidia-smi, at two starts in a row. Alzeo never reboots the box by itself: "
                "reboot it, and the lane starts at boot or with a Load")
        r = run(self, r"""
        const gave = %s, boot = %s;
        const alone = {units: Object.assign({}, UNITS.units, {'qwen38-kolibri.service': {active: 'failed', enabled: 'disabled'}})};
        feed({config: CONFIG, units: alone, lifecycle: life({'qwen38-kolibri.service': eng('failed', {restarting: false, gaveup: gave})})});
        const g = {banner: txt('banners'), why: laneCard('qwen38-kolibri.service').why.textContent,
                   card: laneCard('qwen38-kolibri.service').state.textContent};
        const served = {units: Object.assign({}, alone.units, {'qwen38-sglang.service': {active: 'active', enabled: 'enabled'}})};
        feed({config: CONFIG, units: served, lifecycle: life({'qwen38-kolibri.service': eng('failed', {restarting: false, gaveup: gave}),
                                                              'qwen38-sglang.service': eng('ready')})});
        g.then = txt('banners');
        feed({config: CONFIG, units: served, lifecycle: life({'qwen38-kolibri.service': eng('failed', {restarting: false, reboot: boot}),
                                                              'qwen38-sglang.service': eng('ready')})});
        const b = {banner: txt('banners'), why: laneCard('qwen38-kolibri.service').why.textContent,
                   card: laneCard('qwen38-kolibri.service').state.textContent};
        report({g, b});
        """ % (json.dumps(gave), json.dumps(boot)))
        g, b = r["g"], r["b"]
        self.assertIn("Kolibri-1 stopped trying to start.", g["banner"])
        self.assertIn("Its engine stopped twice in a row before it answered.", g["banner"])
        self.assertEqual(g["card"], "not starting: it stopped trying")
        self.assertIn("a Load starts it again.", g["why"])
        self.assertNotIn("stopped trying to start.", g["then"], "another lane serves: its banner goes")
        self.assertIn("Kolibri-1 needs a reboot of the box.", b["banner"], "whatever else serves")
        self.assertIn("Alzeo never reboots the box by itself", b["banner"])
        self.assertEqual(b["card"], "not starting: the box needs a reboot")
        self.assertIn("reboot it, and the lane starts at boot or with a Load.", b["why"])
        for t in (g["banner"], b["banner"]):
            self.assertNotIn("keeps crashing", t)
            self.assertNotIn("..", t)

    def test_a_main_lane_that_keeps_crashing_is_not_said_to_loop_for_good(self):
        """v1.70.2: a main lane's head stops it at its engine's second stop in a row before it answered: "keeps crashing,
        stop it to end the loop" was no longer true there. A lane beside every lane, which has no head, still loops."""
        r = run(self, r"""
        const alone = {units: Object.assign({}, UNITS.units, {'qwen38-kolibri.service': {active: 'failed', enabled: 'disabled'}})};
        feed({config: CONFIG, units: alone, lifecycle: life({'qwen38-kolibri.service': eng('failed', {restarting: true, restarts: 1})})});
        const main = txt('banners');
        const beside = {units: Object.assign({}, UNITS.units, {'qwen38-clipstral.service': {active: 'failed', enabled: 'disabled'}})};
        feed({config: CONFIG, units: beside, lifecycle: life({'qwen38-clipstral.service': eng('failed', {restarting: true, restarts: 3})})});
        report({main, beside: txt('banners')});
        """)
        self.assertIn("Kolibri-1 keeps crashing.", r["main"])
        self.assertIn("systemd starts it again 15 s later (1 so far); it stops trying by itself at its engine's second death in "
                      "a row while it loads, or after 10 minutes of deaths within seconds.", r["main"])
        self.assertNotIn("end the loop", r["main"])
        self.assertIn("keeps crashing.", r["beside"])
        self.assertIn("Stop it from Lanes to end the loop", r["beside"], "a lane beside has no head: it still loops")

    def test_its_banner_goes_once_another_lane_serves(self):
        """The banner says to load another lane, and a unit that exited 78 stays failed until a
        reboot (systemd 255 on the reference box, 2026-10-19: a Conflicts= start and a stop leave
        it so), so the banner stayed red over the lane that serves (found in review, 2026-10-19).
        Its card still says why."""
        r = run(self, r"""
        const units = {units: Object.assign({}, UNITS.units, {'qwen38-flash.service': {active: 'failed', enabled: 'disabled'},
                                                              'qwen38-sglang.service': {active: 'active', enabled: 'enabled'}})};
        const cannot = eng('failed', {cannot: "the GPU's addressing mode is None"});
        feed({config: CONFIG, units, lifecycle: life({'qwen38-flash.service': cannot})});
        const alone = txt('banners');
        feed({config: CONFIG, units, lifecycle: life({'qwen38-flash.service': cannot, 'qwen38-sglang.service': eng('ready')})});
        report({alone, served: txt('banners'), why: laneCard('qwen38-flash.service').why.textContent});
        """)
        self.assertIn("Qwen3.8 Flash-Next cannot start on this box.", r["alone"])
        self.assertNotIn("cannot start on this box.", r["served"])
        self.assertNotIn("Qwen3.8 Flash-Next failed.", r["served"])
        self.assertIn("This GPU cannot start it", r["why"])

    def test_the_card_of_a_lane_its_gpu_cannot_start_says_so_too(self):
        """The banner said the GPU cannot start it, and the card still said to read the journal
        and start it again (found in review, 2026-10-19)."""
        r = run(self, r"""
        const units = {units: Object.assign({}, UNITS.units, {'qwen38-sglang.service': {active: 'failed', enabled: 'enabled'}})};
        feed({config: CONFIG, units, lifecycle: life({'qwen38-sglang.service': eng('failed', {cannot: "the GPU's addressing mode is None"})})});
        report({why: laneCard('qwen38-sglang.service').why.textContent, hidden: laneCard('qwen38-sglang.service').why.hidden});
        """)
        self.assertFalse(r["hidden"])
        self.assertIn("This GPU cannot start it: its addressing mode is not ATS", r["why"])
        self.assertIn("Load another lane.", r["why"])
        self.assertNotIn("read its journal", r["why"])

    def test_a_crash_while_serving_is_no_crash_loop(self):
        r = self.page("eng('failed', {restarting: true, restarts: 1, crashed_serving: true})")
        self.assertIn("stopped while it was serving and is starting again.", r["banner"])
        self.assertIn("comes back by itself", r["banner"])
        self.assertNotIn("keeps crashing", r["banner"])
        self.assertEqual(r["card"], "restarting after a crash")

    def test_a_real_crash_loop_still_says_so(self):
        r = self.page("eng('failed', {restarting: true, restarts: 4})")
        self.assertIn("keeps crashing.", r["banner"])
        self.assertNotIn("not starting", r["banner"])

    def test_a_server_without_its_scheduler_says_who_restarts_it(self):
        manual = self.page("eng('degraded', {zombie: true, manual_retry: true})", "{zombie_restart: true}")
        self.assertIn("retry from Lanes", manual["banner"])
        self.assertNotIn("The cockpit restarts", manual["banner"])
        r = self.page("eng('degraded', {zombie: true, zombie_in: 90})", "{zombie_restart: true}")
        self.assertIn("lost its scheduler.", r["banner"])
        self.assertIn("would never come back by itself", r["banner"])
        self.assertIn("The cockpit restarts it in 1 min 30", r["banner"])
        self.assertNotIn("stopped answering", r["banner"])
        self.assertEqual(r["card"], "lost its scheduler")
        r = self.page("eng('degraded', {zombie: true, zombie_in: 0})", "{zombie_restart: true}")
        self.assertIn("The cockpit restarts it now.", r["banner"])
        r = self.page("eng('degraded', {zombie: true, zombie_in: 0})", "{zombie_restart: false}")
        self.assertIn("Stop it and start it again from Lanes", r["banner"])
        self.assertNotIn("The cockpit restarts it", r["banner"])

    def test_a_plain_degraded_engine_keeps_its_own_words(self):
        r = self.page("eng('degraded')")
        self.assertIn("stopped answering.", r["banner"])
        self.assertNotIn("scheduler", r["banner"])


class AnEmptyStateIsSaidNotPending(unittest.TestCase):
    """'…' is a value on its way. With no text engine serving, the Traffic counters read it
    for good; with nvidia-smi silent, so did the GPU vitals, beside a temperature called
    "cool", "0 processes" nobody had counted and "No process on the GPU" (found by the
    monkey check, 2026-10-02)."""

    def test_the_traffic_counters_say_there_is_no_engine(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('stopped')}),
              engine_fast: {load: null}, decode: {lane: null}});
        report(['tr-run', 'tr-wait', 'tr-tok', 'tr-acc', 'tr-kv', 'tr-cap'].map(txt));
        """)
        self.assertEqual(r[:5], ["none"] * 5, r)
        self.assertEqual(r[5], "no text engine", r)

    def test_a_lane_whose_launch_file_names_no_checkpoint_says_unknown(self):
        r = run(self, r"""
        const cps = () => [...document.querySelectorAll('#view-lanes dt')].filter(d => d.textContent === 'Checkpoint')
                                                                    .map(d => d.nextSibling.textContent);
        feed({config: CONFIG, units: UNITS});
        showView('lanes');
        const before = cps();
        feed({lifecycle: life({'qwen38-sglang.service': eng('stopped', {target: 'uncensored'}),
                               'qwen38-flash.service': eng('ready', {target: 'flash', model: '/models/x/Qwen3.8-Flash-NVFP4'})})});
        report({before, after: cps()});
        """)
        self.assertTrue(r["before"] and all(c == "…" for c in r["before"]), r)
        self.assertIn("unknown", r["after"], r)
        self.assertIn("Qwen3.8-Flash-NVFP4", r["after"], r)

    def test_a_box_whose_systemctl_did_not_answer_lists_what_the_lifecycle_lists(self):
        """A CI runner: systemctl answers nothing and no diffusion unit file exists, so the
        lifecycle lists the two text lanes alone. Read as installed, systemd's '?' showed the
        image and video lanes too, their checkpoint "…" for good (GitHub Actions, 2026-10-02)."""
        r = run(self, r"""
        const silent = {units: Object.fromEntries(Object.keys(UNITS.units).map(u => [u, {active: '?', enabled: '?'}]))};
        feed({config: CONFIG, units: silent, lifecycle: life({'qwen38-sglang.service': eng('stopped'),
                                                             'qwen38-flash.service': eng('stopped', {target: 'flash'})})});
        showView('lanes');
        const cps = [...document.querySelectorAll('#view-lanes dt')].filter(d => d.textContent === 'Checkpoint')
                                                                  .map(d => d.nextSibling.textContent);
        report({cps, image: installed('qwen38-image.service'), video: installed('qwen38-video.service'),
                kolibri: installed('qwen38-kolibri.service'), nemotron: installed('qwen38-nemotron.service'),
                nsuper: installed('qwen38-nemotron-super.service'), flocal: installed('qwen38-flash-local.service'),
                ornith: installed('qwen38-ornith-122b.service'),
                u27: installed('qwen38-sglang.service'), flash: installed('qwen38-flash.service'),
                embed: installed('qwen38-embed.service')});
        """)
        self.assertNotIn("…", r["cps"], r)
        self.assertEqual(sorted(r["cps"]), ["not installed"] * 22 + ["unknown"] * 2, r)
        self.assertEqual((r["image"], r["video"], r["kolibri"], r["nemotron"], r["nsuper"], r["flocal"], r["ornith"], r["u27"],
                          r["flash"], r["embed"]), (False, False, False, False, False, False, False, True, True, False), r)

    def test_a_gpu_that_did_not_answer_reads_no_reading_and_nothing_made_up(self):
        r = run(self, r"""
        const v = id => [$(id).children[1].textContent, $(id).children[2].textContent];
        const procs = () => $('gpu-procs').tBodies[0].textContent;
        feed({config: CONFIG, units: UNITS, lifecycle: life({})});
        const before = v('vt-gpu');
        feed({gpu: {node_id: 'local', power_w: null, temp_c: null, procs: null},
              kernel: {node_id: 'local', nvrm_oom_1h: null, nvrm_last: null}});
        const silent = {gpu: v('vt-gpu'), temp: v('vt-temp'), nvrm: v('vt-nvrm'), procs: procs(),
                        cap: txt('gpu-cap'), lamp: $('gpu-cap').className, dk: txt('dk-nvrm')};
        feed({gpu: {node_id: 'local', power_w: 31.4, temp_c: 52, procs: []},
              kernel: {node_id: 'local', nvrm_oom_1h: 0, nvrm_last: null}});
        const read = {gpu: v('vt-gpu'), temp: v('vt-temp'), nvrm: v('vt-nvrm'), procs: procs(), cap: txt('gpu-cap')};
        report({before, silent, read});
        """)
        self.assertEqual(r["before"][0], "…", "before the first answer the value is on its way")
        self.assertEqual(r["silent"]["gpu"], ["n/a", ""], r)
        self.assertEqual(r["silent"]["temp"], ["n/a", ""], r)
        self.assertEqual(r["silent"]["nvrm"], ["n/a", ""], r)
        self.assertEqual(r["silent"]["procs"], "No reading: nvidia-smi did not answer.", r)
        self.assertEqual((r["silent"]["cap"], r["silent"]["lamp"]), ("n/a", "cap"), r)
        self.assertTrue(r["silent"]["dk"].startswith("n/a"), r)
        self.assertEqual(r["read"]["gpu"], ["31 W", "0 processes"], r)
        self.assertEqual(r["read"]["temp"], ["52 °C", "cool"], r)
        self.assertEqual(r["read"]["nvrm"], ["0", "none"], r)
        self.assertEqual((r["read"]["procs"], r["read"]["cap"]), ("No process on the GPU.", "52 °C"), r)


class TheBootLaneIsSaidOnlyWhenOneIs(unittest.TestCase):
    """With no lane enabled at boot, the spine said "27B starts at boot" (the page's default
    for which logs to open, said as a fact), and Load left out the step that makes the lane
    the boot one (found 2026-10-02)."""

    BODY = r"""
    const units = JSON.parse(JSON.stringify(UNITS));
    for (const u of ['qwen38-sglang.service', 'qwen38-flash.service', 'qwen38-image.service', 'qwen38-video.service', 'qwen38-kolibri.service',
                     'qwen38-nemotron.service', 'qwen38-nemotron-super.service', 'qwen38-flash-local.service',
                     'qwen38-ornith-122b.service', 'qwen38-flash-unsloth.service', 'qwen38-image-h3.service',
                     'qwen38-transcribe.service', 'qwen38-lfm25.service', 'qwen38-lfm3.service', 'qwen38-inkling.service',
                     'qwen38-muse-glimmer.service',
                     'qwen38-qwen4-35b.service', 'qwen38-qwen4-35b-fp8.service', 'qwen38-cyber-frost-35b.service',
                     'qwen38-mistral-5-nano.service',
                     'qwen38-deepseek-v41.service', 'qwen38-embed.service', 'qwen38-clipstral.service', 'qwen38-ocr.service'])
      if (%s !== null) units.units[u].enabled = %s;
    feed({config: CONFIG, units, lifecycle: life({'qwen38-sglang.service': eng('stopped', {target: 'uncensored'}),
                                                 'qwen38-flash.service': eng('stopped', {target: 'flash'})})});
    askJourney('uncensored');
    const steps = [...$('sh-journey').children].map(li => li.textContent);
    closeSheet();
    showView('lanes');
    const atBoot = [...document.querySelectorAll('#view-lanes dt')].filter(d => d.textContent === 'At boot').map(d => d.nextSibling.textContent);
    const notes = [...BAYS.values()].map(b => b.note.textContent);
    const noteOf = Object.fromEntries([...BAYS].map(([u, b]) => [u, b.note.textContent]));
    report({sub: txt('serving-sub'), facts: txt('act-facts'), steps, atBoot, notes, noteOf});
    """

    def page(self, enabled):
        return run(self, self.BODY % (enabled, enabled))

    def test_no_lane_enabled_says_so_and_load_makes_the_lane_the_boot_one(self):
        r = self.page("'disabled'")
        self.assertEqual(r["sub"], "no lane starts at boot; load one from Lanes", r)
        self.assertTrue(r["atBoot"] and all(a == "manual start" for a in r["atBoot"]), r["atBoot"])
        self.assertEqual(r["notes"], ["manual start"] * 24, r["notes"])
        self.assertIn("Boot lanenone", r["facts"])
        self.assertEqual(len(r["steps"]), 2, r["steps"])
        self.assertIn("switch-model.sh uncensored", r["steps"][0])
        self.assertIn("systemctl start qwen38-sglang.service", r["steps"][1])

    def test_a_systemctl_that_did_not_answer_claims_nothing(self):
        r = self.page("'?'")
        self.assertEqual(r["sub"], "load a lane from Lanes", r)
        self.assertIn("Boot laneunknown", r["facts"])
        self.assertTrue(r["atBoot"] and all(a == "unknown" for a in r["atBoot"]), r["atBoot"])
        # the two lanes this lifecycle lists say nothing of the boot; the others say how to install them
        self.assertEqual([r["noteOf"][u] for u in ("qwen38-sglang.service", "qwen38-flash.service")], ["", ""], r["noteOf"])
        self.assertNotIn("manual start", r["notes"], r["notes"])

    def test_the_lane_enabled_at_boot_is_named_and_not_switched_to_again(self):
        r = self.page("null")
        self.assertEqual(r["sub"], "Qwen3.8 27B starts at boot; load a lane from Lanes", r)
        self.assertIn("Boot laneQwen3.8 27B", r["facts"])
        self.assertEqual(len(r["steps"]), 1, r["steps"])
        self.assertIn("systemctl start qwen38-sglang.service", r["steps"][0])


class TheLogsSayTheBoxsTimeAndDimTheBoxsOwnPolling(unittest.TestCase):
    """The cockpit asks the engine its load every second, and those lines filled the whole
    engine log while only /health was dimmed; and the engine writes its times in UTC, which
    the server now rewrites in the box's own time and the page says so (2026-10-02)."""

    BODY = r"""
    let answer = null;
    __fetch = async url => url.startsWith('/api/logs/') ? __response(200, answer) : new Promise(() => {});
    feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'})})});
    const read = async a => { answer = a; await tailLog(); await __settle();
      return {cls: [...$('log-view').children].map(c => c.className || ''), note: txt('log-note'), hidden: $('log-note').hidden}; };
    const lines = ['[2026-10-02 18:37:16] INFO:     127.0.0.1:1 - "GET /v1/loads?include=core HTTP/1.1" 200 OK',
                   '[2026-10-02 18:37:17] INFO:     127.0.0.1:2 - "GET /server_info HTTP/1.1" 200 OK',
                   '[2026-10-02 18:37:18] INFO:     127.0.0.1:3 - "POST /v1/chat/completions HTTP/1.1" 200 OK'];
    report({converted: await read({name: 'qwen38-flash', tz: 'CEST', local_stamps: 3, lines}),
            native: await read({name: 'qwen38-flash', tz: 'CEST', local_stamps: 0, lines})});
    """

    def test_the_polling_is_dimmed_and_a_conversion_is_said(self):
        r = run(self, self.BODY)
        self.assertEqual(r["converted"]["cls"], ["l-dim", "l-dim", ""], r)
        self.assertFalse(r["converted"]["hidden"], r)
        self.assertIn("local time (CEST)", r["converted"]["note"])
        self.assertIn("UTC", r["converted"]["note"])
        self.assertTrue(r["native"]["hidden"], "no line was rewritten: nothing to say")


class TheTrafficBadgeCountsEveryRequestInFlight(unittest.TestCase):
    """The badge counts the feed's rows in flight, and the server now sends every request
    still in flight, however old, beside the 25 newest: eight agents read "8 running"
    beside a badge that fell to 2 (2026-10-02)."""

    def test_an_old_request_in_flight_is_in_the_badge_and_the_table(self):
        r = run(self, r"""
        const row = (ts, peer, outcome, kind, secs) => ({ts, peer, method: 'POST', path: '/v1/chat/completions', bytes: 1000,
                                                        outcome, kind, secs, detail: null});
        const rows = [row('2026-10-02T23:16:01', '127.0.0.1:49398', 'in flight', 'live', null)];
        for (let i = 0; i < 25; i++) rows.push(row('2026-10-02T23:40:' + String(i).padStart(2, '0'), '127.0.0.1:' + (41000 + i), 'ok', 'ok', 1.0));
        rows.push(row('2026-10-02T23:41:00', '127.0.0.1:42000', 'in flight', 'live', null));
        feed({config: CONFIG, units: UNITS, feed: {rows}});
        const live = [...$('feed').tBodies[0].children].filter(tr => tr.textContent.includes('in flight')).length;
        report({badge: txt('bdg-traffic'), live, rows: $('feed').tBodies[0].children.length});
        """)
        self.assertEqual(r["badge"], "2", r)
        self.assertEqual((r["live"], r["rows"]), (2, 27), r)


class TheEngineCountsWhatTheProxyDidNotRelay(unittest.TestCase):
    """A client that talks to the engine on :30000 directly (a vllm bench serve) is counted by the
    engine's load (tr-run/tr-wait, read every second) and never appears in the Requests table,
    whose only source is the proxy's journal, read every 5 s: the table kept saying \"No request
    has gone through the proxy yet\" and the badge stayed dark while requests ran (review
    2026-11-19). The engine and the journal are read at different paces, so the gap between the
    two counts is said \"direct\" only once it outlived a journal read: never while the journal
    may simply not have been read yet (review 2026-11-19, D1)."""

    SERVES = r"""
    feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
    feed({feed: {rows: []}});
    feed({engine_fast: {load: [{num_reqs: 12, num_waiting_reqs: 4, num_tokens: 1000, num_used_tokens: 10}]}});
    feed({engine_fast: {load: [{num_reqs: 12, num_waiting_reqs: 4, num_tokens: 1000, num_used_tokens: 10}]}});
    """

    def test_an_empty_table_says_the_requests_are_on_the_engine_directly(self):
        r = run(self, self.SERVES + r"""
        feed({feed: {rows: []}});
        report({empty: txt('feed-empty'), badge: txt('bdg-traffic'), title: $('bdg-traffic').title,
                run: txt('tr-run'), wait: txt('tr-wait')});
        """)
        self.assertEqual((r["run"], r["wait"]), ("8", "4"), r)
        self.assertEqual(r["badge"], "12", "the badge follows the engine's count, not the empty table's")
        self.assertIn("12 requests are running on the engine, sent to :30000 directly, not through the proxy", r["empty"])
        self.assertIn("their details are not in this table", r["empty"])
        self.assertIn("counted by the engine on :30000", r["title"])

    def test_with_rows_present_the_note_says_how_many_went_direct(self):
        r = run(self, self.SERVES + r"""
        feed({feed: {rows: [{ts: '2026-11-19T21:00:00', peer: '127.0.0.1:50001', path: '/v1/chat/completions', bytes: 900,
                             secs: null, age: 3.0, kind: 'live', outcome: 'in flight', detail: null}]}});
        report({note: txt('feed-note'), shown: !$('feed-note').hidden, badge: txt('bdg-traffic')});
        """)
        self.assertEqual(r["badge"], "12", r)
        self.assertTrue(r["shown"], r)
        self.assertIn("11 of the 12 in flight on the engine were sent to :30000 directly, not through the proxy", r["note"])

    def test_a_proxy_request_not_yet_in_the_journal_is_not_said_direct(self):
        """Replayed (review 2026-11-19, D1): the engine counts a proxy-relayed request at once,
        its line reaches the table at the next journal read, up to 5 s later. Between the two,
        nothing may be said \"direct\"; the badge still counts the request."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        feed({feed: {rows: []}});
        feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0}]}});
        feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0}]}});
        const before = {empty: txt('feed-empty'), note: txt('feed-note'), badge: txt('bdg-traffic')};
        feed({feed: {rows: [{ts: '2026-11-19T21:00:00', peer: '127.0.0.1:50001', path: '/v1/chat/completions', bytes: 900,
                             secs: null, age: 3.0, kind: 'live', outcome: 'in flight', detail: null}]}});
        report({before, after: {empty: txt('feed-empty'), note: txt('feed-note'), badge: txt('bdg-traffic')}});
        """)
        for phase in (r["before"], r["after"]):
            self.assertNotIn("directly", phase["empty"] or "", phase)
            self.assertNotIn("directly", phase["note"] or "", phase)
        self.assertEqual(r["before"]["badge"], "1", "the badge counts the request, only the claim waits")
        self.assertEqual(r["after"]["badge"], "1", r)

    def test_direct_is_said_once_the_gap_outlived_a_journal_read(self):
        """The real direct case: the engine counts requests on every read, and a journal read
        lands while the gap is already there and does not absorb it, so they never went through
        the proxy. Before that journal read, nothing is said."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        feed({feed: {rows: []}});
        feed({engine_fast: {load: [{num_reqs: 2, num_waiting_reqs: 0}]}});
        feed({engine_fast: {load: [{num_reqs: 2, num_waiting_reqs: 0}]}});
        const early = txt('feed-empty');
        feed({feed: {rows: []}});
        report({early, empty: txt('feed-empty'), badge: txt('bdg-traffic')});
        """)
        self.assertNotIn("directly", r["early"], "no journal read has landed since the gap began")
        self.assertIn("2 requests are running on the engine, sent to :30000 directly, not through the proxy", r["empty"])
        self.assertEqual(r["badge"], "2", r)

    def test_the_cockpits_own_canary_is_not_said_direct(self):
        """The canary is a real two-token request to :30000 every 90 s, counted by the engine
        like a client's; the server says when one is in flight (canary_inflight) and the page
        takes it out of the engine's count (review 2026-11-19, D2)."""
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        feed({feed: {rows: []}});
        feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0}], canary_inflight: true}});
        feed({engine_fast: {load: [{num_reqs: 1, num_waiting_reqs: 0}], canary_inflight: true}});
        feed({feed: {rows: []}});
        report({empty: txt('feed-empty'), note: txt('feed-note'), badge: txt('bdg-traffic')});
        """)
        self.assertNotIn("directly", r["empty"], r)
        self.assertEqual(r["note"], "", r)
        self.assertEqual(r["badge"], "", "the canary is the cockpit's own probe, not traffic")

    def test_a_real_direct_request_beside_the_canary_is_still_said(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        feed({feed: {rows: []}});
        feed({engine_fast: {load: [{num_reqs: 2, num_waiting_reqs: 0}], canary_inflight: true}});
        feed({engine_fast: {load: [{num_reqs: 2, num_waiting_reqs: 0}], canary_inflight: true}});
        feed({feed: {rows: []}});
        report({empty: txt('feed-empty'), badge: txt('bdg-traffic')});
        """)
        self.assertIn("1 request is running on the engine, sent to :30000 directly, not through the proxy", r["empty"])
        self.assertEqual(r["badge"], "1", r)

    def test_an_engine_that_said_nothing_keeps_the_old_message_and_a_dark_badge(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        feed({engine_fast: {load: null}});
        feed({feed: {rows: []}});
        report({empty: txt('feed-empty'), badge: txt('bdg-traffic'), note: txt('feed-note')});
        """)
        self.assertIn("No request has gone through the proxy yet", r["empty"])
        self.assertEqual(r["badge"], "")
        self.assertEqual(r["note"], "")


class TheTranscribeLaneRequestsShowInTraffic(unittest.TestCase):
    """The lane serves on its own port, which the proxy never relays: its in-flight requests are
    read there by the cockpit (collect_transcribe: counts and port, the key server-side only) and
    shown in Traffic while it serves (review 2026-11-19)."""

    SERVES = r"""
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-transcribe.service'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, units: U, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
    feed({engine_fast: {load: null}});
    feed({feed: {rows: []}});
    """

    def test_its_running_and_waiting_are_shown_with_the_port_and_counted_in_the_badge(self):
        r = run(self, self.SERVES + r"""
        feed({transcribe: {serving: true, read: true, port: 30036, running: 2, waiting: 1}});
        report({note: txt('feed-note'), shown: !$('feed-note').hidden, badge: txt('bdg-traffic'),
                title: $('bdg-traffic').title, empty: txt('feed-empty')});
        """)
        self.assertEqual(r["badge"], "3", r)
        self.assertTrue(r["shown"], r)
        self.assertIn("2 running, 1 waiting", r["note"])
        self.assertIn("own port :30036", r["note"])
        self.assertIn("not through the proxy", r["note"])
        self.assertIn("Transcribe lane, on :30036", r["title"])
        self.assertIn("No request has gone through the proxy yet", r["empty"], "the table's own message stays true")

    def test_a_failed_read_is_said_and_no_count_is_invented(self):
        r = run(self, self.SERVES + r"""
        feed({transcribe: {serving: true, read: false, port: 30036, why: 'HTTP 503'}});
        report({note: txt('feed-note'), shown: !$('feed-note').hidden, badge: txt('bdg-traffic')});
        """)
        self.assertTrue(r["shown"], r)
        self.assertIn("serves on :30036, but its counters did not answer (HTTP 503)", r["note"])
        self.assertEqual(r["badge"], "")

    def test_not_serving_nothing_is_shown(self):
        r = run(self, self.SERVES + r"""
        feed({transcribe: {serving: false}});
        report({note: txt('feed-note'), shown: !$('feed-note').hidden, badge: txt('bdg-traffic')});
        """)
        self.assertFalse(r["shown"], r)
        self.assertEqual(r["note"], "")
        self.assertEqual(r["badge"], "")


FLASH_REPO = "RadixArk/Qwen3.8-Flash-Next-NVFP4"
FLASH_UNC_REPO = "dealignai/Qwen3.8-Flash-Next-ABLITERATED-NVFP4"


class ASwitchNotRestartedYetIsSaidAndFinished(unittest.TestCase):
    """A switch rewrites what a lane's next start loads and restarts nothing. When the restart
    after it did not run (a journey stopped after its first step, switch-model.sh from a
    terminal), Load read the unit's file alone, had no step left and said "already serving"
    of a checkpoint the engine did not serve, the lane's card named the next checkpoint as the
    one serving, and nothing said a restart was owed (found 2026-10-05: flash served while its
    unit pointed at flash-uncensored, and the switch could not be finished from the page)."""

    def page(self, served, served_repo, nxt, next_repo, info_age, ask):
        # the engine's own read is info_age seconds old, against an engine up for 600 s
        return run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-flash.service'] = {active: 'active', enabled: 'enabled'};
        const now = Date.now() / 1000, args = %s;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               engine_info: {data: {served_target: args.served, prompt_ceiling_tokens: 0,
                                    info: {model_path: args.served_repo, served_model_name: 'x',
                                           max_total_num_tokens: 800000, context_length: 262144}},
                             ts: now - args.info_age},
               lifecycle: {data: life({'qwen38-flash.service': eng('ready', {target: args.next, model: args.next_repo, elapsed: 600}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        showView('lanes');
        const dl = LCARDS.get('qwen38-flash.service').right, card = {};
        [...dl.children].forEach((n, k, a) => { if (n.tagName === 'DT') card[n.textContent] = a[k + 1].textContent; });
        const banners = txt('banners');
        askJourney(args.ask);
        report({open: !$('scrim').hidden, steps: [...$('sh-journey').children].map(li => li.textContent),
                toast: toastText(), banners, card, label: laneLabel('qwen38-flash.service')});
        """ % json.dumps({"served": served, "served_repo": served_repo, "next": nxt,
                          "next_repo": next_repo, "info_age": info_age, "ask": ask}))

    def test_load_offers_the_restart_the_switch_still_owes(self):
        r = self.page("flash", FLASH_REPO, "flash-uncensored", FLASH_UNC_REPO, 5, "flash-uncensored")
        self.assertTrue(r["open"], r)
        self.assertEqual(len(r["steps"]), 1, r["steps"])
        self.assertIn("Restart Qwen3.8 Flash-Next on the new checkpoint", r["steps"][0])
        self.assertIn("systemctl restart qwen38-flash.service", r["steps"][0])
        self.assertNotIn("already serving", r["toast"])

    def test_the_banner_and_the_card_say_what_serves_and_what_comes_next(self):
        r = self.page("flash", FLASH_REPO, "flash-uncensored", FLASH_UNC_REPO, 5, "flash-uncensored")
        self.assertIn("Qwen3.8 Flash-Next NVFP4 · RadixArk is serving, and the lane's next start loads Qwen3.8 Flash-Next abliterated NVFP4 · dealignai.", r["banners"])
        self.assertIn("clients still get Qwen3.8 Flash-Next NVFP4 · RadixArk", r["banners"])
        self.assertEqual(r["card"]["Checkpoint"], "Qwen3.8-Flash-Next-NVFP4", r["card"])
        self.assertEqual(r["card"]["Target"], "Qwen3.8 Flash-Next NVFP4 · RadixArk", r["card"])
        self.assertEqual(r["card"]["Next start loads"], "Qwen3.8 Flash-Next abliterated NVFP4 · dealignai", r["card"])
        self.assertEqual(r["label"], "Qwen3.8 Flash-Next NVFP4 · RadixArk", r)

    def test_a_lane_serving_what_its_unit_loads_owes_nothing(self):
        r = self.page("flash", FLASH_REPO, "flash", FLASH_REPO, 5, "flash")
        self.assertFalse(r["open"], r)
        self.assertIn("already serving", r["toast"])
        self.assertNotIn("next start loads", r["banners"])
        self.assertNotIn("Next start loads", r["card"])
        self.assertEqual(r["card"]["Checkpoint"], "Qwen3.8-Flash-Next-NVFP4", r["card"])

    def test_a_read_older_than_the_engine_names_nothing(self):
        # read 700 s ago, from the engine before this one (up 600 s): the unit's file is the
        # best word on what this engine loaded, and no restart is invented from the old read
        r = self.page("flash", FLASH_REPO, "flash-uncensored", FLASH_UNC_REPO, 700, "flash-uncensored")
        self.assertFalse(r["open"], r)
        self.assertIn("already serving", r["toast"])
        self.assertNotIn("next start loads", r["banners"])
        self.assertNotIn("Next start loads", r["card"])
        self.assertEqual(r["card"]["Target"], "Qwen3.8 Flash-Next abliterated NVFP4 · dealignai", r["card"])
        self.assertEqual(r["card"]["Checkpoint"], "Qwen3.8-Flash-Next-ABLITERATED-NVFP4", r["card"])

    def test_a_diffusion_lane_never_takes_the_text_engines_target(self):
        # a fresh read naming a 27B target, the image lane serving: its label and its
        # journey are its own, and no "next start" banner pairs the two lanes
        r = run(self, r"""
        const now = Date.now() / 1000;
        apply({config: {data: CONFIG, ts: now}, units: {data: UNITS, ts: now},
               engine_info: {data: {served_target: 'stock', prompt_ceiling_tokens: 0, info: {model_path: 'x/y'}}, ts: now - 5},
               lifecycle: {data: life({'qwen38-image.service': eng('ready', {target: 'image', elapsed: 600}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        report({label: laneLabel('qwen38-image.service'), served: servedTarget('qwen38-image.service'),
                lane: laneTarget('qwen38-image.service'), banners: txt('banners')});
        """)
        self.assertIsNone(r["served"], r)
        self.assertEqual(r["lane"], "image", r)
        self.assertNotIn("27B", r["label"], r)
        self.assertNotIn("next start loads", r["banners"])



class AnUpdateOwedToTheServingEngineIsSaidAndFinished(unittest.TestCase):
    """An update rewrote what the serving engine starts with and left it serving: what it
    brought applies at the next start, and only the installer's output said so (found
    2026-10-16: the prefix cache settings v1.35.0 gives Bolt's unit). The banner strip says it,
    the lane's card offers the restart, and its Load is that one restart."""

    def page(self, owed):
        return run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-nemotron.service'] = {active: 'active', enabled: 'enabled'};
        const now = Date.now() / 1000, owed = %s;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               update: {data: Object.assign({installed: 'v1.35.0'}, owed ? {stale_engines: {'qwen38-nemotron.service': 'Its unit changed (what it runs and how)'}} : {}), ts: now},
               lifecycle: {data: life({'qwen38-nemotron.service': eng('ready', {target: 'nemotron'}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        showView('lanes');
        const c = LCARDS.get('qwen38-nemotron.service');
        const out = {banners: txt('banners'), loadHidden: c.load.hidden, loadText: c.load.textContent,
                     name: LANE_NAME['qwen38-nemotron.service']};
        askJourney('nemotron');
        report(Object.assign(out, {open: !$('scrim').hidden, toast: toastText(),
                                   steps: [...$('sh-journey').children].map(li => li.textContent)}));
        """ % ("true" if owed else "false"))

    def test_the_banner_says_what_the_update_left_behind(self):
        r = self.page(True)
        self.assertIn("runs what it started with, not what the update installed.", r["banners"])
        self.assertIn("Its unit changed (what it runs and how). It applies at its next start", r["banners"])

    def test_the_card_offers_the_restart_and_its_load_is_that_restart(self):
        r = self.page(True)
        self.assertFalse(r["loadHidden"], r)
        self.assertEqual(r["loadText"], f"Restart {r['name']} to apply the update")
        self.assertTrue(r["open"], r)
        self.assertEqual(len(r["steps"]), 1, r["steps"])
        self.assertIn(f"Restart {r['name']} on what the update installed", r["steps"][0])
        self.assertIn("systemctl restart qwen38-nemotron.service", r["steps"][0])

    def test_a_switch_not_restarted_yet_is_not_an_update(self):
        # flash serves flash, its launcher was switched to flash-uncensored and not restarted:
        # the file the switch rewrote reads as changed after the start, and the restart offered
        # as "apply the update" switched it back (found in review, 2026-10-17)
        r = run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-flash.service'] = {active: 'active', enabled: 'enabled'};
        const now = Date.now() / 1000;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               update: {data: {installed: 'v1.35.0', stale_engines: {'qwen38-flash.service': 'launch-flash.sh changed (a file it reads when it starts)'}}, ts: now},
               engine_info: {data: {served_target: 'flash', prompt_ceiling_tokens: 0,
                                    info: {model_path: '%s', served_model_name: 'x',
                                           max_total_num_tokens: 800000, context_length: 262144}}, ts: now - 5},
               lifecycle: {data: life({'qwen38-flash.service': eng('ready', {target: 'flash-uncensored', model: '%s', elapsed: 600}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        showView('lanes');
        const c = LCARDS.get('qwen38-flash.service');
        report({banners: txt('banners'), loadText: c.load.textContent});
        """ % (FLASH_REPO, FLASH_UNC_REPO))
        self.assertIn("next start loads Qwen3.8 Flash-Next abliterated NVFP4 · dealignai", r["banners"])
        self.assertNotIn("not what the update installed", r["banners"])
        self.assertNotIn("to apply the update", r["loadText"])

    def test_an_engine_that_boots_owes_nothing_yet(self):
        # the tier's answer from before the restart still names the engine that now boots:
        # offering the restart again would throw that boot away (found in review, 2026-10-17)
        r = run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-nemotron.service'] = {active: 'activating', enabled: 'enabled'};
        const now = Date.now() / 1000;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               update: {data: {installed: 'v1.35.0', stale_engines: {'qwen38-nemotron.service': 'Its unit changed (what it runs and how)'}}, ts: now},
               lifecycle: {data: life({'qwen38-nemotron.service': eng('loading-weights', {target: 'nemotron'}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        showView('lanes');
        const c = LCARDS.get('qwen38-nemotron.service');
        report({banners: txt('banners'), loadText: c.load.textContent, loadHidden: c.load.hidden});
        """)
        self.assertNotIn("not what the update installed", r["banners"])
        self.assertFalse(not r["loadHidden"] and "to apply the update" in r["loadText"], r)

    def test_the_update_restart_leaves_the_boot_lane_alone(self):
        # Bolt was started as installed while the 27B stays the lane enabled at boot: the Load
        # that applies the update is the restart alone, and it does not point the boot at Bolt
        # (found in review, 2026-10-17)
        r = run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'enabled'};
        units.units['qwen38-nemotron.service'] = {active: 'active', enabled: 'disabled'};
        const now = Date.now() / 1000;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               update: {data: {installed: 'v1.35.0', stale_engines: {'qwen38-nemotron.service': 'Its unit changed (what it runs and how)'}}, ts: now},
               lifecycle: {data: life({'qwen38-nemotron.service': eng('ready', {target: 'nemotron'}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        showView('lanes');
        askJourney('nemotron');
        report({open: !$('scrim').hidden, steps: [...$('sh-journey').children].map(li => li.textContent)});
        """)
        self.assertTrue(r["open"], r)
        self.assertEqual(len(r["steps"]), 1, r["steps"])
        self.assertIn("on what the update installed", r["steps"][0])
        self.assertNotIn("Point the boot", " ".join(r["steps"]))

    def flash_page(self, state, nxt, next_repo, ask, owed=True):
        return run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-flash.service'] = {active: 'active', enabled: 'enabled'};
        const now = Date.now() / 1000, a = %s;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               update: {data: Object.assign({installed: 'v1.35.0'}, a.owed ? {stale_engines: {'qwen38-flash.service': 'Its unit changed (what it runs and how)'}} : {}), ts: now},
               engine_info: {data: {served_target: 'flash', prompt_ceiling_tokens: 0,
                                    info: {model_path: a.flash_repo, served_model_name: 'x',
                                           max_total_num_tokens: 800000, context_length: 262144}}, ts: now - 5},
               lifecycle: {data: life({'qwen38-flash.service': eng(a.state, {target: a.next, model: a.next_repo, elapsed: 600}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now}});
        showView('lanes');
        const banners = txt('banners');
        askJourney(a.ask);
        report({banners, open: !$('scrim').hidden, steps: [...$('sh-journey').children].map(li => li.textContent)});
        """ % json.dumps({"state": state, "next": nxt, "next_repo": next_repo, "ask": ask, "owed": owed,
                          "flash_repo": FLASH_REPO}))

    def test_another_target_picked_with_an_update_owed_still_switches_then_restarts(self):
        # the update's restart is the Load of the target that serves; another target picked on the
        # card keeps its own journey, the switch and then the restart (found in review, 2026-10-17)
        r = self.flash_page("ready", "flash", FLASH_REPO, "flash-uncensored")
        self.assertTrue(r["open"], r)
        self.assertEqual(len(r["steps"]), 2, r["steps"])
        self.assertIn("Point the boot at", r["steps"][0])
        self.assertIn("Restart Qwen3.8 Flash-Next", r["steps"][1])

    def test_a_degraded_engine_with_a_switch_waiting_is_said(self):
        # the update banner keeps quiet while a switch waits; the switch's banner had to say it in
        # degraded too, or nothing did (found in review, 2026-10-17)
        r = self.flash_page("degraded", "flash-uncensored", FLASH_UNC_REPO, "flash-uncensored")
        self.assertIn("next start loads Qwen3.8 Flash-Next abliterated NVFP4 · dealignai", r["banners"])
        self.assertNotIn("not what the update installed", r["banners"])

    def test_an_engine_up_to_date_owes_nothing(self):
        r = self.page(False)
        self.assertNotIn("what the update installed", r["banners"])
        self.assertTrue(r["loadHidden"], r)
        self.assertFalse(r["open"], r)
        self.assertIn("already serving", r["toast"])

class TheLoadWindowFollowsAStepToItsEnd(unittest.TestCase):
    """The window gave each step 20 min and then said "did not finish in time": a switch has
    7,200 s on the server, for a download, and the switch to flash-uncensored (135 GB) took
    22 min, finished well, and the restart after it never ran. And all that time the window
    said "Step 1 of 2" and nothing else, which read as frozen (2026-10-05)."""

    BODY = r"""
    let jobs = 0;
    __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
      : url === '/api/action' ? __response(202, {job: 'j' + (++jobs)})
      : new Promise(() => {});
    const units = JSON.parse(JSON.stringify(UNITS));
    feed({config: CONFIG, units, lifecycle: life({'qwen38-sglang.service': eng('stopped', {target: 'stock'}),
                                                  'qwen38-flash.service': eng('stopped', {target: 'flash'})})});
    askJourney('uncensored');
    const steps0 = [...$('sh-journey').children].map(li => li.textContent);
    $('sh-go').click(); await __settle(); await __advance(1000);
    const job = (current, recent) => feed({job: {current, recent: recent || []}});
    const running = (id, elapsed, line) => job({id, action: 'switch', params: {target: 'uncensored'}, elapsed, lines: [line]});
    const state = () => ({cls: [...$('sh-journey').children].map(li => li.className),
                          status: txt('sh-status'), live: [...$('sh-journey').children].map(li => (li.querySelector('.live') || {}).textContent || ''),
                          actions: __fetches.filter(f => f.url === '/api/action').map(f => JSON.parse(f.init.body).name)});
    """

    def test_a_long_step_is_followed_past_twenty_minutes_and_the_next_one_runs(self):
        r = run(self, self.BODY + r"""
        for (let s = 60; s <= 25 * 60; s += 60){
          running('j1', s, '\x1b[1;36mdownloading dealignai/x: ' + s + ' GB\x1b[0m');
          await __advance(60000);
        }
        const at25 = state();
        job(null, [{id: 'j1', action: 'switch', status: 'done', rc: 0, elapsed: 1500}]);
        await __advance(2000); await __settle(); await __advance(2000);
        report({steps0, at25, after: state()});
        """)
        self.assertEqual(len(r["steps0"]), 2, r["steps0"])
        self.assertEqual(r["at25"]["cls"][0], "run", r["at25"])
        self.assertNotIn("did not finish", r["at25"]["status"])
        self.assertIn("25 min 00 so far: downloading dealignai/x: 1500 GB", r["at25"]["live"][0])
        self.assertNotIn("\x1b", r["at25"]["live"][0])
        self.assertEqual(r["after"]["cls"][0], "done", r["after"])
        self.assertEqual(r["after"]["live"][0], "", "the live line goes once the step is done")
        self.assertEqual(r["after"]["actions"], ["switch", "unit"], "the step after the download ran")

    def test_a_failed_step_says_so_and_stops_the_chain(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading');
        await __advance(1000);
        job(null, [{id: 'j1', action: 'switch', status: 'failed', rc: 1, elapsed: 31}]);
        await __advance(2000); await __settle();
        report({after: state()});
        """)
        self.assertEqual(r["after"]["cls"][0], "fail", r["after"])
        self.assertIn("Step 1 failed with exit code 1. Its log is in the dock.", r["after"]["status"])
        self.assertEqual(r["after"]["actions"], ["switch"], "nothing ran after the failed step")

    def test_a_job_the_cockpit_forgot_is_said_unknown_not_failed(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading');
        await __advance(1000);
        job(null, []);                                 // a cockpit restarted: no history
        await __advance(30000); const at30 = state();
        await __advance(40000);
        report({at30, after: state()});
        """)
        self.assertEqual(r["at30"]["cls"][0], "run", "a minute of grace before saying anything")
        self.assertEqual(r["after"]["cls"][0], "fail", r["after"])
        self.assertIn("is no longer known to the cockpit (restarted?), so how it ended is unknown", r["after"]["status"])
        self.assertIn("The Now view and Logs say where the lane is", r["after"]["status"])
        self.assertEqual(r["after"]["actions"], ["switch"], r["after"])


class ALoadThatEndsOnARestartEndsWithIt(unittest.TestCase):
    """After a step of a unit whose verb was not "start", the Load waited for its lane to read down, the wait a
    stop needs before another lane may start: a restart brings its lane back up, so the Load that applies an
    update, one restart, stayed "running" its whole 90 s after the restart had run, every other action held
    meanwhile (code review of v1.60.0)."""

    def test_the_load_is_done_once_its_restart_ran(self):
        r = run(self, r"""
        let jobs = 0;
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/action' ? __response(202, {job: 'j' + (++jobs)})
          : new Promise(() => {});
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-nemotron.service'] = {active: 'active', enabled: 'enabled'};
        feed({config: CONFIG, units,
              update: {installed: 'v1.35.0', stale_engines: {'qwen38-nemotron.service': 'Its unit changed (what it runs and how)'}},
              lifecycle: life({'qwen38-nemotron.service': eng('ready', {target: 'nemotron'}),
                               'qwen38-sglang.service': eng('stopped', {target: 'stock'})})});
        askJourney('nemotron');
        const steps = [...$('sh-journey').children].map(li => li.textContent);
        $('sh-go').click(); await __settle(); await __advance(1000);
        feed({job: {current: null, recent: [{id: 'j1', action: 'unit', status: 'done', rc: 0, elapsed: 3}]}});
        await __advance(2000); await __settle(); await __advance(2000);
        report({steps, status: txt('sh-status'), running: loadRunning()});
        """)
        self.assertEqual(len(r["steps"]), 1, r["steps"])
        self.assertIn("Restart", r["steps"][0])
        self.assertFalse(r["running"], r)
        self.assertTrue(r["status"].startswith("Done."), r)


class TheLoadWindowCanBeHiddenWhileItsStepsRun(unittest.TestCase):
    """While a step ran, the load window could not be closed: Cancel was disabled, a click
    outside it and Escape did nothing, and a 20-minute download held the whole page until it
    was reloaded, which also stopped the chain (2026-10-12). Now Hide puts the window
    away, the steps go on, the job button brings it back, a failure brings it back on its own,
    and nothing else starts while the hidden chain runs."""

    BODY = TheLoadWindowFollowsAStepToItsEnd.BODY + r"""
    const done = (id, name) => ({id, action: name, status: 'done', rc: 0, elapsed: 31});
    """

    def test_hide_puts_the_window_away_and_the_steps_go_on(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading'); await __advance(1000);
        const during = {label: txt('sh-cancel'), disabled: $('sh-cancel').disabled};
        $('sh-cancel').click(); await __settle();
        const hidden = $('scrim').hidden;
        job(null, [done('j1', 'switch')]);
        await __advance(2000); await __settle(); await __advance(2000);
        report({during, hidden, actions: state().actions});
        """)
        self.assertEqual(r["during"], {"label": "Hide", "disabled": False}, r)
        self.assertTrue(r["hidden"], "Hide puts the window away")
        self.assertEqual(r["actions"], ["switch", "unit"], "the next step ran with the window hidden")

    def test_nothing_else_starts_while_a_hidden_load_runs(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading'); await __advance(1000);
        $('sh-cancel').click(); await __settle();
        job(null, [done('j1', 'switch')]);              // between two steps: no job runs
        await __advance(600); await __settle();
        askAction('flush_cache', {});
        report({scrim: $('scrim').hidden, toast: toastText(), mode: SHEET && SHEET.mode});
        """)
        self.assertTrue(r["scrim"], "no other window opened")
        self.assertEqual(r["mode"], "journey", "the running load keeps the window")
        self.assertIn("is still running", r["toast"])

    def test_a_hidden_load_that_ends_leaves_the_view_alone(self):
        r = run(self, self.BODY + r"""
        showView('library');
        running('j1', 30, 'downloading'); await __advance(1000);
        $('sh-cancel').click(); await __settle();
        job(null, [done('j1', 'switch')]); await __advance(2000); await __settle(); await __advance(1000);
        job(null, [done('j2', 'unit'), done('j1', 'switch')]); await __advance(2000); await __settle(); await __advance(2000);
        report({view: activeView, sheet: SHEET, scrim: $('scrim').hidden, toast: toastText(), actions: state().actions});
        """)
        self.assertEqual(r["actions"], ["switch", "unit"], r)
        self.assertEqual(r["view"], "library", "the page stays where the person went")
        self.assertIsNone(r["sheet"])
        self.assertTrue(r["scrim"])
        self.assertIn("every step done", r["toast"])

    def test_a_hidden_load_that_fails_comes_back_with_why(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading'); await __advance(1000);
        $('sh-cancel').click(); await __settle();
        const hidden = $('scrim').hidden;
        job(null, [{id: 'j1', action: 'switch', status: 'failed', rc: 1, elapsed: 31}]);
        await __advance(2000); await __settle();
        report({hidden, back: !$('scrim').hidden, status: txt('sh-status'), label: txt('sh-cancel'), go: txt('sh-go')});
        """)
        self.assertTrue(r["hidden"])
        self.assertTrue(r["back"], "a failure brings the window back")
        self.assertIn("Step 1 failed with exit code 1", r["status"])
        self.assertEqual((r["label"], r["go"]), ("Cancel", "Retry from here"))

    def test_between_two_steps_the_job_button_stays_and_brings_the_window_back(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading'); await __advance(1000);
        $('sh-cancel').click(); await __settle();
        job(null, [done('j1', 'switch')]);              // the next step is posted, its job not seen yet
        await __advance(600); await __settle();
        const between = {pip: !$('jobpip').hidden, what: txt('jobpip-what')};
        $('jobpip').click(); await __settle();
        report({between, back: !$('scrim').hidden, pipAfter: !$('jobpip').hidden});
        """)
        self.assertEqual(r["between"], {"pip": True, "what": "Load Qwen3.8 27B abliterated NVFP4 · edp1096: between steps"}, r)
        self.assertTrue(r["back"])
        self.assertFalse(r["pipAfter"], "the window is back and no job runs: the button has nothing left to bring back")

    def test_the_job_button_goes_once_a_hidden_load_has_ended(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading'); await __advance(1000);
        $('sh-cancel').click(); await __settle();
        job(null, [done('j1', 'switch')]); await __advance(2000); await __settle(); await __advance(1000);
        job(null, [done('j2', 'unit'), done('j1', 'switch')]); await __advance(2000); await __settle(); await __advance(2000);
        report({pip: !$('jobpip').hidden, sheet: SHEET});
        """)
        self.assertFalse(r["pip"], "nothing runs and no load waits: no job button")
        self.assertIsNone(r["sheet"])

    # The review of 2026-10-13 (681e25a), one test per finding.
    HIDE = r"""
    running('j1', 30, 'downloading'); await __advance(1000);
    $('sh-cancel').click(); await __settle();
    """

    def test_on_a_narrow_screen_the_way_back_still_shows(self):
        r = run(self, self.BODY + self.HIDE + r"""
        report({away: $('jobpip').classList.contains('away'), hidden: $('jobpip').hidden});
        """)
        self.assertEqual(r, {"away": True, "hidden": False})
        narrow = [(sel, decl) for sel, media, decl in css_rules() if any("max-width:1100px" in m.replace(" ", "") for m in media)]
        self.assertIn(".jobpip.away", [sel for sel, _ in narrow], "the head hides .jobpip under 1100 px: .away must undo it")
        self.assertIn("display:flex", dict(narrow)[".jobpip.away"].replace(" ", ""))
        phone = [(sel, decl) for sel, media, decl in css_rules() if any("max-width:720px" in m.replace(" ", "") for m in media)]
        self.assertIn("max-width:25vw", dict(phone).get(".jobpip.away", "").replace(" ", ""), "on a phone it must not widen the page")

    def test_no_generation_starts_while_a_load_runs(self):
        r = run(self, self.BODY + self.HIDE + r"""
        const buttons = {img: [isOff('img-run'), txt('img-why')], vid: [isOff('vid-run'), txt('vid-why')],
                         s1: [isOff('s1-run'), txt('s1-why')]};
        const toasts = [];
        for (const f of [imgRun, imgSample, vidRun, s1Run]){ clear($('toasts')); await f(); await __settle(); toasts.push(toastText()); }
        report({buttons, toasts, posts: __fetches.map(x => x.url).filter(u => /generate|systemone/.test(u))});
        """)
        self.assertEqual(r["posts"], [], "nothing was sent to a lane")
        for name, (disabled, why) in r["buttons"].items():
            self.assertTrue(disabled, name)
            self.assertIn("A load is running (Qwen3.8 27B abliterated NVFP4 · edp1096)", why, name)
        for t in r["toasts"]:
            self.assertIn("A load is running", t)

    def test_every_control_says_it_waits_for_the_load(self):
        r = run(self, self.BODY + self.HIDE + r"""
        const b = $('oc-fitbtn');
        report({disabled: b.disabled, title: b.title});
        """)
        self.assertTrue(r["disabled"])
        self.assertIn("A load is running (Qwen3.8 27B abliterated NVFP4 · edp1096)", r["title"])

    def test_a_failure_brings_the_window_back_with_the_focus_on_its_status(self):
        r = run(self, self.BODY + self.HIDE + r"""
        job(null, [{id: 'j1', action: 'switch', status: 'failed', rc: 1, elapsed: 31}]);
        await __advance(2000); await __settle(); await __advance(10);
        report({back: !$('scrim').hidden, focus: document.activeElement && document.activeElement.id});
        """)
        self.assertTrue(r["back"])
        self.assertEqual(r["focus"], "sh-status", "on no button: a key pressed elsewhere neither runs the step again nor dismisses why")

    def test_brought_back_while_it_runs_the_focus_is_on_hide(self):
        r = run(self, self.BODY + self.HIDE + r"""
        $('jobpip').click(); await __settle(); await __advance(10);
        report({focus: document.activeElement && document.activeElement.id, label: txt('sh-cancel')});
        """)
        self.assertEqual(r, {"focus": "sh-cancel", "label": "Hide"})

    def test_a_failure_comes_back_over_the_menu_and_the_viewer(self):
        r = run(self, self.BODY + self.HIDE + r"""
        $('menu').hidden = false; $('viewer').hidden = false;
        job(null, [{id: 'j1', action: 'switch', status: 'failed', rc: 1, elapsed: 31}]);
        await __advance(2000); await __settle();
        report({menu: $('menu').hidden, viewer: $('viewer').hidden, back: !$('scrim').hidden, away: loadAway(),
                status: txt('sh-status'), go: txt('sh-go'), pip: $('jobpip').hidden});
        """)
        self.assertTrue(r["menu"] and r["viewer"], "what was open over the page is closed first")
        self.assertTrue(r["back"])
        self.assertFalse(r["away"], "a load is put away only while its steps run")
        self.assertIn("Step 1 failed with exit code 1", r["status"])
        self.assertEqual(r["go"], "Retry from here")
        self.assertTrue(r["pip"], "nothing runs and nothing waits: no job button")

    def test_a_failure_brought_back_keeps_its_first_second(self):
        r = run(self, self.BODY + self.HIDE + r"""
        $('viewer').hidden = false;
        job(null, [{id: 'j1', action: 'switch', status: 'failed', rc: 1, elapsed: 31}]);
        for (let k = 0; k < 80 && $('scrim').hidden; k++) await __advance(50);
        const back = !$('scrim').hidden;
        const esc = () => document.dispatchEvent({type: 'keydown', key: 'Escape'});
        esc(); $('scrim').click(); await __settle();
        const kept = !$('scrim').hidden && txt('sh-go') === 'Retry from here';
        await __advance(1000); esc(); await __settle();
        report({back, kept, closed: $('scrim').hidden});
        """)
        self.assertTrue(r["back"])
        self.assertTrue(r["kept"], "the Escape or the click aimed at what the window covered leaves the failure on screen")
        self.assertTrue(r["closed"], "a second later Escape closes it as any window")

    def test_another_job_on_the_button_opens_the_dock_not_the_load(self):
        r = run(self, self.BODY + self.HIDE + r"""
        job({id: 'auto1', action: 'unit', params: {verb: 'restart', unit: 'qwen38-keepalive.service'}, elapsed: 2, lines: []});
        await __advance(100);
        $('jobpip').click(); await __settle();
        report({scrim: $('scrim').hidden, dock: !$('dock').hidden});
        """)
        self.assertEqual(r, {"scrim": True, "dock": True})

    def test_leaving_the_page_asks_first_while_a_load_runs_away(self):
        r = run(self, self.BODY + r"""
        const leave = () => { const ev = {returnValue: undefined, prevented: false, preventDefault(){ this.prevented = true; }};
                              (window._listeners.beforeunload || []).forEach(f => f(ev)); return ev.prevented; };
        const shown = leave();
        """ + self.HIDE + r"""
        const away = leave();
        F.config.dry_run = true; const dry = leave(); F.config.dry_run = false;
        report({shown, away, dry});
        """)
        self.assertEqual(r, {"shown": False, "away": True, "dry": False})

    def test_a_wait_whose_check_throws_still_ends(self):
        r = run(self, r"""
        let n = 0, done = false;
        waitFor(() => { n++; if (n < 3) throw new Error('state not read yet'); return true; }, 90000).then(() => { done = true; });
        await __advance(2000); await __settle();
        report({done, n});
        """)
        self.assertTrue(r["done"], "a predicate that threw twice, then held, ended the wait")

    def test_a_refused_step_says_the_refusal_not_an_error(self):
        r = run(self, self.BODY + r"""
        // step 1 was posted by the body already: the next action, step 2, is refused by a gate
        __fetch = async url => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/action' ? __response(409, {reasons: ['the gate says no']})
          : new Promise(() => {});
        """ + self.HIDE + r"""
        job(null, [done('j1', 'switch')]); await __advance(2000); await __settle(); await __advance(1000);
        report({status: txt('sh-status'), back: !$('scrim').hidden});
        """)
        self.assertEqual(r["status"], "Step 2 refused: the gate says no", r)
        self.assertTrue(r["back"])

    def test_going_to_the_login_does_not_ask(self):
        r = run(self, self.BODY + self.HIDE + r"""
        const leave = () => { const ev = {prevented: false, preventDefault(){ this.prevented = true; }};
                              (window._listeners.beforeunload || []).forEach(f => f(ev)); return ev.prevented; };
        const before = leave(); login(); const after = leave();
        report({before, after});
        """)
        self.assertEqual(r, {"before": True, "after": False}, "a session that ended cannot run the chain: no prompt on the way to the login")

    def test_the_job_button_brings_a_hidden_load_back(self):
        r = run(self, self.BODY + r"""
        running('j1', 30, 'downloading'); await __advance(1000);
        $('sh-cancel').click(); await __settle();
        const hidden = $('scrim').hidden;
        running('j1', 90, 'downloading'); await __advance(500);
        $('jobpip').click(); await __settle();
        report({hidden, back: !$('scrim').hidden, live: state().live[0]});
        """)
        self.assertTrue(r["hidden"])
        self.assertTrue(r["back"], "the job button reopens the load window")
        self.assertIn("1 min 30 so far: downloading", r["live"])


class ALoadBringsBackWhatALaneLacks(unittest.TestCase):
    """A lane that cannot start as installed (its checkpoint or a copy of its table missing) gets
    its switch, which fetches and copies them, even as the boot lane: its Load started it alone
    and it failed again on the same missing file (found in review, 2026-10-20)."""

    def steps(self, startable):
        return run(self, r"""
        const U = JSON.parse(JSON.stringify(UNITS));
        U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        U.units['qwen38-flash-local.service'] = {active: 'failed', enabled: 'enabled'};
        feed({units: U, lifecycle: life({'qwen38-flash-local.service': eng('failed', {target: 'flash-local'})})});
        feed({lanes_ready: {'flash-local': true}, lanes_startable: {'flash-local': %s}});
        report(laneJourneySteps('flash-local').map(s => s.name + (s.params.verb ? ':' + s.params.verb : '')));
        """ % json.dumps(startable))

    def test_a_lane_missing_a_file_gets_its_switch(self):
        self.assertEqual(self.steps(False), ["switch", "unit:start"])

    def test_its_step_says_it_fetches_and_copies_not_that_it_verifies(self):
        # the step read "Verifies the checkpoint ... Nothing restarts." where it may fetch 102 GB or
        # copy 32 GB (found in review, 2026-10-20)
        r = run(self, r"""
        const U = JSON.parse(JSON.stringify(UNITS));
        U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        U.units['qwen38-flash-local.service'] = {active: 'failed', enabled: 'enabled'};
        feed({units: U, lifecycle: life({'qwen38-flash-local.service': eng('failed', {target: 'flash-local'})})});
        feed({lanes_ready: {'flash-local': true}, lanes_startable: {'flash-local': false}});
        const s = laneJourneySteps('flash-local')[0];
        report({title: s.title, desc: s.desc});
        """)
        self.assertEqual(r["title"], "Bring back what Qwen3.8 Flash-Next FP4-Local lacks")
        self.assertIn("Fetches what its checkpoint lacks and copies its n-gram table again", r["desc"])
        self.assertNotIn("Verifies", r["desc"])

    def test_a_whole_boot_lane_has_its_clients_set_then_is_started(self):
        # its clients follow the window its unit starts with: set first (TheLoadOfABootLaneSetsTheClientsForItsWindow)
        self.assertEqual(self.steps(True), ["switch", "unit:start"])


class TheLoadOfABootLaneSetsTheClientsForItsWindow(unittest.TestCase):
    """The FP4-Local and Unsloth GGUF lanes' clients follow the window their unit starts with (FLASH_LOCAL_CONTEXT=1m,
    FLASH_UNSLOTH_CONTEXT=1m), which switch-model.sh alone sets. The Load of such a lane as the boot lane started or
    restarted its unit alone, so a window chosen with --units-only reached the engine and not opencode, pi or
    claude-local: back from 1M they kept 830,000 tokens where the proxy refuses a prompt past 250,000 (code review of
    v1.48.0, 2026-11-12; the FP4-Local lane's since v1.45.2). Its Load sets them first; a Load that starts nothing adds
    nothing, and the other lanes' Loads are as they were."""

    def steps(self, unit, target, active, state, owed=False, sglang="stopped"):
        body = r"""
        const U = JSON.parse(JSON.stringify(UNITS));
        U.units['qwen38-sglang.service'] = {active: '@SA@', enabled: 'disabled'};
        U.units['@U@'] = {active: '@A@', enabled: 'enabled'};
        feed({units: U, lanes_ready: {'@T@': true}, lanes_startable: {'@T@': true},
              lifecycle: life({'qwen38-sglang.service': eng('@SS@'), '@U@': eng('@S@', {target: '@T@'})}),
              update: @UP@});
        report(laneJourneySteps('@T@').map(s => [s.name + (s.params.verb ? ':' + s.params.verb + ' ' + s.params.unit : ''), s.title]));
        """
        up = "{stale_engines: {'%s': 'Its unit changed (what it runs and how)'}}" % unit if owed else "{}"
        for k, v in (("@SA@", "active" if sglang == "ready" else "inactive"), ("@SS@", sglang), ("@U@", unit),
                     ("@A@", active), ("@T@", target), ("@S@", state), ("@UP@", up)):
            body = body.replace(k, v)
        return run(self, body)

    LANES = (("qwen38-flash-local.service", "flash-local", "Qwen3.8 Flash-Next FP4-Local"),
             ("qwen38-flash-unsloth.service", "flash-unsloth", "Qwen3.8 Flash-Next Unsloth GGUF"))

    def test_its_unit_changed_while_it_serves_sets_the_clients_then_restarts_it(self):
        for unit, target, name in self.LANES:
            with self.subTest(target=target):
                r = self.steps(unit, target, "active", "ready", owed=True)
                self.assertEqual([s for s, _ in r], ["switch", "unit:restart " + unit])
                self.assertEqual(r[0][1], f"Set the clients for {name}’s window")
                self.assertEqual(r[1][1], f"Restart {name} on what the update installed")

    def test_stopped_it_sets_the_clients_then_starts_it(self):
        for unit, target, _ in self.LANES:
            with self.subTest(target=target):
                self.assertEqual([s for s, _ in self.steps(unit, target, "inactive", "stopped")],
                                 ["switch", "unit:start " + unit])

    def test_another_lane_serving_is_stopped_after_the_clients_are_set(self):
        for unit, target, _ in self.LANES:
            with self.subTest(target=target):
                self.assertEqual([s for s, _ in self.steps(unit, target, "inactive", "stopped", sglang="ready")],
                                 ["switch", "unit:stop qwen38-sglang.service", "unit:start " + unit])

    def test_serving_with_nothing_owed_it_adds_nothing(self):
        # no restart for nothing: the Load of the lane that serves as installed starts no step
        for unit, target, _ in self.LANES:
            with self.subTest(target=target):
                self.assertEqual(self.steps(unit, target, "active", "ready"), [])

    def test_a_lane_whose_clients_do_not_follow_a_window_is_only_started(self):
        self.assertEqual([s for s, _ in self.steps("qwen38-kolibri.service", "kolibri", "inactive", "stopped")],
                         ["unit:start qwen38-kolibri.service"])

    def test_serving_without_being_the_boot_lane_its_clients_are_set_and_the_boot_stays(self):
        # the Load of an update never points the boot at the lane (2026-10-17), and so it set no client: a window
        # chosen with --units-only reached the engine at the restart, and opencode, pi and claude-local kept the old
        # pair (review of v1.48.0, 2026-11-13). switch-model.sh --clients sets them alone.
        for unit, target, name in self.LANES:
            with self.subTest(target=target):
                r = run(self, r"""
                const U = JSON.parse(JSON.stringify(UNITS));
                U.units['@U@'] = {active: 'active', enabled: 'disabled'};
                feed({units: U, lanes_ready: {'@T@': true}, lanes_startable: {'@T@': true},
                      lifecycle: life({'qwen38-sglang.service': eng('stopped'), '@U@': eng('ready', {target: '@T@'})}),
                      update: {stale_engines: {'@U@': 'Its unit changed (what it runs and how)'}}});
                report({boot: bootUnit(), steps: laneJourneySteps('@T@').map(s => [s.name + (s.params.verb ? ':' + s.params.verb + ' ' + s.params.unit : ''),
                                                                                    s.title, argvFor(s.name, s.params).join(' ')])});
                """.replace("@U@", unit).replace("@T@", target))
                self.assertEqual(r["boot"], "qwen38-sglang.service")
                self.assertEqual([s[0] for s in r["steps"]], ["clients", "unit:restart " + unit])
                self.assertEqual(r["steps"][0][1:], [f"Set the clients for {name}’s window",
                                                     f"bash switch-model.sh {target} --clients"])
                self.assertEqual(r["steps"][1][1], f"Restart {name} on what the update installed")


class TheLastFiveMinutesSayTheEnginesCounters(unittest.TestCase):
    """The Traffic view's last 5 minutes come from the engine's own counters, which the
    cockpit reads and windows (engine_metrics.py): what each row says, and what the box says
    when there is nothing to count, a read failed, or a canary could not be taken out."""

    FULL = {"lane": "qwen38-flash.service", "read": True, "watched_s": 300.0, "requests": 4,
            "prompt_tokens": 200000, "cached_tokens": 190000, "generated_tokens": 1000,
            "reuse": 0.95, "prefill_tps": 1998.4, "queue_s": 0.42, "decode_tps": 49.83, "ttft_s": 1.0,
            "acc_len": 3.6082, "throughput_tps": 3.333, "idle_share": 0.4, "aborted": 2,
            "pool_max": 0.62, "running_max": 8, "queued_max": 3,
            "canaries_out": 1, "approximate": False}

    def box(self, metrics):
        return run(self, r"""
        feed({config: CONFIG, units: UNITS, metrics: %s});
        const dl = $('wm-facts'), facts = {};
        [...dl.children].forEach((n, k, a) => { if (n.tagName === 'DT') facts[n.textContent] = a[k + 1].textContent; });
        report({cap: txt('wm-cap'), note: txt('wm-note'), verdict: txt('wm-verdict'), facts});
        """ % json.dumps(metrics))

    def test_the_numbers_and_the_count(self):
        r = self.box(self.FULL)
        self.assertEqual(r["facts"], {"Requests finished": "4",
                                      "Prompt tokens from the cache": "95.0 % of 200,000",
                                      "Queued before starting": "0.42 s on average",
                                      "Prefill speed": "1,998 tok/s computed",
                                      "First token after": "1.00 s on average",
                                      "Decode speed": "49.8 tok/s per request",
                                      "Accepted per draft step": "3.61 tokens per verify step",
                                      "Generated, all clients": "3.3 tok/s, 1,000 tokens",
                                      "Busiest moment": "62 % of the pool, 8 requests at once, 3 waiting",
                                      "Idle in the window": "40 % of the time",
                                      "Abandons the engine accepted": "2"}, r)
        self.assertEqual((r["cap"], r["note"]), ("watching", ""), r)
        self.assertIn("each request counted once, when it finishes", r["verdict"])

    def test_one_request_at_once_is_said_in_the_singular(self):
        # the reference box's 27B, one prompt in the window (2026-10-11): "1 requests at once"
        r = self.box(dict(self.FULL, pool_max=0.09, running_max=1, queued_max=0))
        self.assertEqual(r["facts"]["Busiest moment"], "9 % of the pool, 1 request at once")

    def test_a_young_window_says_how_long_it_watched(self):
        self.assertEqual(self.box(dict(self.FULL, watched_s=70.0))["note"], "watched 70 s")

    def test_nothing_finished_is_said_not_shown_as_zero_percent(self):
        r = self.box(dict(self.FULL, requests=0, prompt_tokens=0, reuse=None, decode_tps=None,
                          ttft_s=None, throughput_tps=0.0, prefill_tps=None, queue_s=None, acc_len=None,
                          idle_share=1.0, aborted=0, pool_max=0.0, running_max=0, queued_max=0))
        self.assertEqual(r["cap"], "quiet")
        self.assertEqual(r["facts"]["Prompt tokens from the cache"], "no request finished")
        self.assertNotIn("Decode speed", r["facts"])
        self.assertNotIn("First token after", r["facts"])
        self.assertNotIn("Accepted per draft step", r["facts"])
        self.assertNotIn("Queued before starting", r["facts"])
        self.assertNotIn("Busiest moment", r["facts"], "nothing ran: no peaks to show")
        self.assertEqual(r["facts"]["Idle in the window"], "100 % of the time")
        self.assertEqual(r["facts"]["Abandons the engine accepted"], "none")

    def test_no_text_engine(self):
        r = self.box({"lane": None})
        self.assertEqual((r["cap"], r["facts"]), ("no text engine", {}), r)

    def test_a_failed_read_and_an_approximate_window_say_so(self):
        r = self.box(dict(self.FULL, read=False, approximate=True))
        self.assertEqual(r["cap"], "approximate")
        self.assertIn("The last read of the engine’s counters failed", r["verdict"])
        self.assertIn("A canary ran beside a client request", r["verdict"])

    def test_the_first_read_on_its_way(self):
        r = self.box({"lane": "qwen38-flash.service", "read": True, "watched_s": 0.0, "requests": None})
        self.assertEqual((r["cap"], r["facts"]), ("first read", {}), r)

    def test_an_engine_that_never_answered_its_counters_says_why_it_may_be(self):
        r = self.box({"lane": "qwen38-flash.service", "read": False, "watched_s": 0.0, "requests": None})
        self.assertEqual((r["cap"], r["facts"]), ("no counters", {}), r)
        self.assertIn("--enable-metrics", r["verdict"])
        self.assertIn("a busy one answers a later read", r["verdict"])

    def test_a_vllm_lanes_counters_say_no_canary_ran(self):
        # the collector reads the vLLM lanes too, where no canary runs: "the cockpit's canary
        # taken out" would say of them a thing that never happened (found in review, 2026-10-20)
        for unit in ("qwen38-flash-local.service", "qwen38-kolibri.service", "qwen38-nemotron.service",
                     "qwen38-nemotron-super.service"):
            with self.subTest(unit=unit):
                r = self.box(dict(self.FULL, lane=unit, canaries_out=0, aborted=None))
                # vLLM counts its tokens and latencies at every step, not once a request ends: a turn
                # still decoding at the window's end is in the tokens and not in the requests
                # (vllm/v1/metrics/stats.py, found in review, 2026-10-20)
                self.assertIn("From vLLM’s own counters: its tokens and latencies as it makes them, a request, "
                              "its wait and its prefill once it finishes", r["verdict"])
                self.assertNotIn("each request counted once", r["verdict"])
                self.assertNotIn("canary", r["verdict"])
                self.assertEqual(r["facts"]["Decode speed"], "49.8 tok/s per request")
                # vLLM counts no client that left: "none" would say none left
                self.assertEqual(r["facts"]["Abandons the engine accepted"], "not counted by vLLM")
                # no prompt read in the window says so: a request may well have finished in it
                r = self.box(dict(self.FULL, lane=unit, canaries_out=0, aborted=None, prompt_tokens=0, reuse=None))
                self.assertEqual(r["facts"]["Prompt tokens from the cache"], "no prompt read")



class EveryVersionOfALaneIsInSight(unittest.TestCase):
    """A lane's versions sat behind a select that read as one line, and nobody could tell
    there was a choice (2026-10-11). They are one button each now, a radio group, and the
    choice is the card's own value: no select stays behind them (v1.27.1)."""

    SERVE = TheCheckpointSelectorFollowsTheLaneAgain.SERVE

    def test_a_click_chooses_and_the_card_says_what(self):
        r = run(self, self.SERVE + r"""
        serve('qwen38-sglang.service', 'stock');
        const c = LCARDS.get('qwen38-sglang.service'), opt = t => c.opts.find(b => b.dataset.target === t);
        const seen = () => ({checked: c.opts.filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.target),
                             tabbable: c.opts.filter(b => b.tabIndex === 0).map(b => b.dataset.target),
                             value: c.target, line: c.pickLine.textContent, load: c.load.hidden ? null : c.load.textContent});
        const before = seen(); opt('fp8').click(); const after = seen();
        // a lane that does not serve says which version its Load loads, when it has more than one
        const loads = ['qwen38-flash.service', 'qwen38-video.service'].map(u => LCARDS.get(u).load.textContent);
        serve('qwen38-sglang.service', 'stock');          // the lane still serves stock: the choice holds
        const held = seen();
        report({before, after, loads, held, names: c.opts.map(b => b.textContent), group: c.pickBox.querySelector('.pick').getAttribute('role'),
                roles: c.opts.map(b => b.getAttribute('role')), label: c.pickBox.querySelector('.pick-label').textContent,
                selects: c.root.querySelectorAll('select').length});
        """)
        self.assertEqual(r["names"], ["NVFP4 · RadixArk", "Abliterated NVFP4 · edp1096", "FP8 · Qwen", "Abliterated FP8 · edp1096",
                                      "Arete NVFP4 · atakans", "DaisyRose NVFP4 · RadixArk"])
        self.assertEqual(r["label"], "Version (6)")
        self.assertEqual((r["group"], set(r["roles"])), ("radiogroup", {"radio"}))
        self.assertEqual(r["selects"], 0, "the buttons are the control: no select behind them")
        self.assertEqual((r["before"]["checked"], r["before"]["tabbable"], r["before"]["value"]), (["stock"], ["stock"], "stock"))
        self.assertTrue(r["before"]["line"].endswith("Serving now."), r["before"]["line"])
        self.assertIsNone(r["before"]["load"], "the version that serves is not offered again")
        self.assertEqual((r["after"]["checked"], r["after"]["tabbable"], r["after"]["value"]), (["fp8"], ["fp8"], "fp8"))
        self.assertEqual(r["after"]["line"], "Qwen3.8 27B FP8 · Qwen. Qwen's own weights: the most faithful, and heavier.")
        self.assertEqual(r["after"]["load"], "Load Qwen3.8 27B FP8 · Qwen")
        self.assertEqual(r["loads"], ["Load Qwen3.8 Flash-Next NVFP4 · RadixArk", "Load MiniMax-H3"])
        self.assertEqual((r["held"]["checked"], r["held"]["value"]), (["fp8"], "fp8"), "a click holds its choice")

    def test_the_arrow_keys_move_the_choice_and_the_focus(self):
        r = run(self, self.SERVE + r"""
        serve('qwen38-sglang.service', 'stock');
        const c = LCARDS.get('qwen38-sglang.service'), pick = c.pickBox.querySelector('.pick');
        const key = k => { let held = false; c.opts.find(b => b === document.activeElement).dispatchEvent(
                             {type: 'keydown', key: k, bubbles: true, preventDefault(){ held = true; }}); return held; };
        c.opts[0].focus();
        const steps = ['ArrowRight', 'ArrowRight', 'ArrowLeft', 'ArrowLeft', 'ArrowUp', 'ArrowDown'].map(k => {
          const held = key(k); return [c.target, document.activeElement.dataset.target, held]; });
        const modified = ['altKey', 'ctrlKey', 'metaKey'].map(m => { let held = false;
          document.activeElement.dispatchEvent({type: 'keydown', key: 'ArrowLeft', [m]: true, bubbles: true, preventDefault(){ held = true; }});
          return [held, c.target]; });
        report({steps, other: key('a'), after: c.target, modified});
        """)
        self.assertEqual([s[:2] for s in r["steps"]],
                         [["uncensored", "uncensored"], ["fp8", "fp8"], ["uncensored", "uncensored"],
                          ["stock", "stock"], ["daisyrose", "daisyrose"], ["stock", "stock"]])
        self.assertTrue(all(s[2] for s in r["steps"]), "an arrow moves the choice, not the page")
        self.assertFalse(r["other"], "any other key is left to the page")
        self.assertEqual(r["after"], "stock")
        # Alt+Left is Back in a browser: with a modifier the arrows are the browser's
        self.assertEqual(r["modified"], [[False, "stock"]] * 3)

    def test_the_served_version_is_marked_on_the_lane_that_serves_only(self):
        r = run(self, self.SERVE + r"""
        serve('qwen38-sglang.service', 'stock');
        const marked = unit => LCARDS.get(unit).opts.filter(b => b.classList.contains('served')).map(b => b.dataset.target);
        // the flash lane, stopped, still has a target of its own: it is not served
        feed({lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}), 'qwen38-flash.service': eng('stopped', {target: 'flash'})})});
        const ready = {c27: marked('qwen38-sglang.service'), line: LCARDS.get('qwen38-sglang.service').pickLine.textContent};
        // while the lane boots again (and the same for a stop or a wedge) it is not serving yet
        feed({lifecycle: life({'qwen38-sglang.service': eng('capturing-graphs', {target: 'stock'})})});
        const booting = {c27: marked('qwen38-sglang.service'), line: LCARDS.get('qwen38-sglang.service').pickLine.textContent};
        report({c27: ready.c27, line: ready.line, booting, flash: marked('qwen38-flash.service'),
                capsules: [...document.querySelectorAll('.serving')].map(e => e.id)});
        """)
        self.assertEqual(r["c27"], ["stock"])
        self.assertTrue(r["line"].endswith("Serving now."), r["line"])
        self.assertEqual(r["booting"]["c27"], [], "a boot is not serving: no green dot")
        self.assertNotIn("Serving now.", r["booting"]["line"])
        self.assertEqual(r["flash"], [], "a lane that does not serve marks no version")
        # .serving is the head's capsule: a version that wore it took the capsule's rules too,
        # and on a phone the served one stretched across its row (2026-10-11)
        self.assertEqual(r["capsules"], ["serving"])


    def test_every_version_has_its_name_and_its_line(self):
        missing = run(self, r"""
        report(LANE_UNITS.flatMap(u => LANE_TARGETS[u]).filter(t => !TARGET_SHORT_NAME[t] || !TARGET_LINE[t] || !TARGET_NAME[t]));
        """)
        self.assertEqual(missing, [], "a version declared halfway reads its long name on its segment and '. .' under it")


class TheLanesGoFromTheMostCapableDown(unittest.TestCase):
    """Asked on 2026-11-30: in Now and in Lanes, the models in an order that makes sense, the most capable first
    ("Inkling 2 Mini est supérieur ou égal à Qwen3.8 27B"). It was the order the lanes came in: Inkling last of
    the text lanes, after a 1.7B model. Since 2026-12-04 the newest lane, Qwen4 35B-A3B, opens both views
    (« tout en haut »); since 2026-12-17 DeepSeek V4.1 Flash 1214 and Cyber-Frost 35B FP8 follow the two Qwen4 lanes;
    since 2026-12-25 Muse Glimmer 1.5 follows Mistral 5 Nano at the top."""

    def test_the_same_order_in_both_views_every_lane_in_it(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({})});
        report({rack: [...document.querySelectorAll('#rack .bay')].filter(b => !b.classList.contains('soon')).map(b => b.querySelector('h3').firstChild.textContent.trim()),
                lanes: [...$('lanes-list').children].map(c => c.querySelector('h2, h3')).filter(Boolean).map(h => h.textContent.trim()),
                titles: LANE_UNITS.map(u => LANE_META[u].title), units: LANE_UNITS, kinds: Object.keys(LANE_META)});
        """)
        self.assertEqual(len(r["units"]), len(set(r["units"])))
        self.assertEqual(len(r["rack"]), len(r["units"]))
        for seen in (r["rack"], r["lanes"]):
            at = [next(i for i, s in enumerate(seen) if s.startswith(t)) for t in r["titles"]]
            self.assertEqual(at, sorted(at), seen)
        text = [u.removeprefix("qwen38-").removesuffix(".service") for u in r["units"]]
        # Nano, Muse Glimmer, the two Qwen4 versions, then the DeepSeek V4.1 Flash 1214 lane,
        # in beta, and Cyber-Frost 35B FP8, a variant whose refusals were reduced (v1.65.0), before the Flash-Next builds
        self.assertEqual(text[:17], ["mistral-5-nano", "muse-glimmer", "qwen4-35b", "qwen4-35b-fp8", "deepseek-v41", "cyber-frost-35b", "flash-local", "flash",
                                     "flash-unsloth", "inkling", "sglang", "ornith-122b", "nemotron-super", "kolibri", "nemotron",
                                     "lfm25", "lfm3"])
        self.assertEqual(text[17:], ["image", "image-h3", "video", "transcribe", "embed", "clipstral", "ocr"])


class ALaneToComeFollowsTheNewLane(unittest.TestCase):
    """Only the Qwen4 27B preview remains, immediately after the two lanes that open the rack, Nano and Muse Glimmer.
    Repeated renders keep a single preview with no release date or loading action."""

    def test_the_card_follows_the_new_lane_and_loads_nothing(self):
        r = run(self, r"""
        const mem = {MemTotal: 121.6 * GIB, MemAvailable: 16 * GIB, Cached: 12 * GIB, SwapTotal: 0, SwapFree: 0};
        feed({config: CONFIG, units: UNITS, machine: {mem, cpu_pct: {}, disks: {}}, lifecycle: life({})});
        feed({lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'})})});
        feed({lifecycle: life({})});
        const rack = [...$('rack').children], soon = document.querySelectorAll('#rack .bay.soon'), card = soon[0];
        const before = __fetches.length;
        clear($('toasts')); card.click(); await __settle();
        report({n: soon.length, at: rack.indexOf(card), next: rack[rack.indexOf(card) + 1].querySelector('h3').textContent,
                lane: rack[rack.indexOf(card) + 2].querySelector('h3').textContent, before: rack.slice(0, rack.indexOf(card)).map(b => b.querySelector('h3').textContent),
                bays: rack.length, title: card.querySelector('h3').textContent, cap: card.querySelector('.cap').textContent,
                lamp: card.querySelectorAll('.cap .lamp').length, text: card.textContent, toast: toastText(),
                fetched: __fetches.slice(before).map(x => x.url), aria: card.getAttribute('aria-label'),
                room: [card.querySelector('.foot .act').style.visibility, card.querySelector('.foot .act').getAttribute('aria-hidden')]});
        """)
        self.assertEqual(r["n"], 1)
        self.assertEqual(r["at"], 2)
        self.assertEqual(r["before"][0], "Mistral 5 Nano")
        self.assertTrue(r["before"][1].startswith("Muse Glimmer 1.5 30B"), r["before"])
        self.assertTrue(r["next"].startswith("Qwen4 35B-A3B"), r["next"])
        self.assertNotIn("FP8", r["next"])
        self.assertTrue(r["lane"].startswith("Qwen4 35B-A3B FP8"), r["lane"])
        self.assertEqual(r["bays"], 25)   # twenty-four lanes and a preview
        self.assertEqual((r["title"], r["cap"], r["lamp"]), ("Qwen4 27B", "coming soon", 0))
        self.assertIn("not released yet", r["text"])
        self.assertIn("no date yet", r["text"])
        self.assertIsNone(re.search(r"\b(dense|MoE|experts|October|November|20\d\d)\b", r["text"]), r["text"])
        self.assertEqual(r["toast"], "Qwen4 27B is not released yet. It comes in an update.")
        self.assertEqual(r["fetched"], [])
        self.assertEqual(r["aria"], "Qwen4 27B: coming soon, not released yet.")
        # the foot keeps its neighbours' height with an action nobody sees or hears
        self.assertEqual(r["room"], ["hidden", "true"])


class TheNewLanesOpenBothViews(unittest.TestCase):
    """Nano opens both views, then Muse Glimmer (2026-12-25), each with its model's icon, separate from the Qwen4 artwork.
    Both views announce the same badges in the accessible names."""

    def test_first_in_both_views_with_its_pill_however_often_they_render(self):
        r = run(self, r"""
        const mem = {MemTotal: 121.6 * GIB, MemAvailable: 16 * GIB, Cached: 12 * GIB, SwapTotal: 0, SwapFree: 0};
        feed({config: CONFIG, units: UNITS, machine: {mem, cpu_pct: {}, disks: {}}, lifecycle: life({})});
        feed({lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'})})});
        feed({lifecycle: life({})});
        const rack = [...$('rack').children], cards = [...$('lanes-list').children], pill = x => (x.querySelector('.new-pill') || {}).textContent;
        const icon = x => x.className.split(' ').filter(c => c.startsWith('icon-') || c === 'with-icon').join(' ');
        report({bay: rack[0].querySelector('h3').textContent, bayPill: pill(rack[0]),
                bays: rack.slice(0, 2).map(icon), cards: cards.slice(0, 2).map(icon), icons: document.querySelectorAll('.with-icon').length,
                muse: [rack[1].querySelector('h3').textContent, pill(rack[1]), rack[1].getAttribute('aria-label'), cards[1].querySelector('h2').textContent, pill(cards[1])],
                aria: rack[0].getAttribute('aria-label'), card: cards[0].querySelector('h2').textContent,
                cardPill: pill(cards[0]),
                ariaDs: rack.find(b => b.querySelector('h3').textContent.startsWith('DeepSeek')).getAttribute('aria-label'),
                pills: [...document.querySelectorAll('.new-pill')].map(p => [p.closest('.bay, .lane-panel').querySelector('h2, h3').textContent, p.textContent]),
                fresh: document.querySelectorAll('.fresh').length});
        """)
        self.assertEqual(r["bay"], "Mistral 5 Nano")
        self.assertEqual(r["bayPill"], "New")
        # the two cards with an icon, in each view, and no other
        self.assertEqual((r["bays"], r["cards"], r["icons"]), (["with-icon icon-nano", "with-icon icon-muse"],) * 2 + (4,))
        self.assertTrue(r["muse"][0].startswith("Muse Glimmer 1.5 30B"), r["muse"])
        self.assertTrue(r["muse"][2].startswith("Muse Glimmer 1.5 30B, new: "), r["muse"])
        self.assertTrue(r["muse"][3].startswith("Muse Glimmer 1.5 30B"), r["muse"])
        self.assertEqual((r["muse"][1], r["muse"][4]), ("New", "New"))
        self.assertTrue(r["aria"].startswith("Mistral 5 Nano, new: "), r["aria"])
        self.assertEqual((r["card"], r["cardPill"]), ("Mistral 5 Nano", "New"))
        self.assertTrue(r["ariaDs"].startswith("DeepSeek V4.1 Flash 1214, new, beta: "), r["ariaDs"])
        self.assertEqual([p for p in r["pills"] if not p[0].startswith("Muse Glimmer")],
                         [["Mistral 5 Nano", "New"], ["DeepSeek V4.1 Flash 1214", "New"], ["DeepSeek V4.1 Flash 1214", "Beta"]] * 2)
        self.assertEqual([p[1] for p in r["pills"] if p[0].startswith("Muse Glimmer")], ["New"] * 2)
        self.assertEqual(r["fresh"], 2, "the art is the Qwen4 lane's alone")

    def test_one_not_installed_is_an_offer_only_on_a_box_that_can_hold_it(self):
        r = run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS)), two = [MISTRAL_5_NANO_UNIT, MUSE_GLIMMER_UNIT];
        for (const u of two) units.units[u].enabled = '';
        const box = (cls, fits) => ({mem: {MemTotal: 121.6 * GIB, MemAvailable: 20 * GIB, Cached: 2 * GIB, SwapTotal: 0, SwapFree: 0},
          box: {cls, name: 'ASUS Ascent GX10', fits, targets: Object.keys(TARGET_NAME)}, cpu_pct: {cpu: 1}, load: [0, 0, 0], disks: {}});
        const read = () => two.map(u => BAYS.get(u)).map(b => [b.root.classList.contains('offer'), b.line.querySelector('.figures').textContent, b.act.textContent, b.note.textContent]);
        feed({config: CONFIG, units, lifecycle: life({}), machine: box('128', Object.keys(units.units))});
        const large = read();
        feed({units, machine: box('64', ['qwen38-sglang.service'])});
        const small = read();
        feed({units: UNITS});
        report({large, small, there: read().map(x => x[0])});
        """)
        self.assertEqual(r["large"], [[True, "95B · 7B active · MXFP4", "Install help", ""], [True, "30B · NVFP4", "Install help", ""]])
        self.assertEqual(r["small"], [[False, "", "Not installed", "needs a 128 GB DGX Spark"]] * 2)
        self.assertEqual(r["there"], [False, False])
        # the colours of an offer are the offer's: a lane out of reach keeps the grey of every lane not installed
        css = (pagejs.STATIC / "css" / "cockpit.css").read_text(encoding="utf-8")
        self.assertIn(".bay.offer.absent .foot .act{color:var(--brand-hi)}", css)
        self.assertNotIn(".with-icon.absent", css)

    def test_setting_nano_context_restarts_it_without_switching_the_boot_lane(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'1m', budget:'dedicated'};
        feed({config: CONFIG, units: UNITS, lifecycle: life({[unit]: eng('ready', {target, elapsed:104, nano})})});
        const orig = {nano_window:'1m', nano_budget:'dedicated', nano_boot:'keep'};
        const same = laneJourneySteps(target, orig);
        const plan = laneJourneySteps(target, {...orig, nano_window:'128k', nano_budget:'compact'});
        report({same, verbs:plan.map(x=>x.name==='unit'?x.params.verb:x.name), cmd:argvFor(plan[0].name, plan[0].params)});
        """)
        self.assertEqual(r["same"], [])
        self.assertEqual(r["verbs"], ["switch", "restart"])
        self.assertEqual(r["cmd"], ["bash", "switch-model.sh", "mistral-5-nano", "--nano-load", "128k", "compact"])

    def test_nano_weights_and_build_need_room_for_the_hub_reserve(self):
        r = run(self, r"""
        const warn = (n, free, build=false) => nanoSpaceWarning({need_bytes:n, mount:'SSD', free, shared_disk:true}, build);
        const n = 63329287345, need = n + 1e9 + 32*GIB;
        report([warn(n, need-1, true), warn(n, need, true), warn(1000, 1049), warn(1000, 1050), warn(0, 0)]);
        """)
        self.assertIn("SSD", r[0])
        self.assertIn("SSD", r[2])
        self.assertEqual([r[1], r[3], r[4]], ["", "", ""])

    def test_nano_load_shows_each_memory_target_and_only_a_matching_live_pool(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'1m', budget:'dedicated', windows:{
          '1m':{tokens:1048576, memory:{compact:0.66, shared:0.74, dedicated:0.82},compaction:1019808},
          '128k':{tokens:131072, memory:{compact:0.615, shared:0.74, dedicated:0.82},compaction:119808}}};
        const info = {version:'vLLM',context_length:1048576,mem_fraction_static:0.82,max_total_num_tokens:4960518};
        feed({config: CONFIG, units: UNITS, lifecycle: life({[unit]: eng('ready',{target,elapsed:104,nano})}),
              engine_info: {served_target:target, info}});
        F.machine = {mem:{MemTotal:127535268*1024}};
        const read = () => ({text:txt('sh-nano-oc'), choices:Array.from($('sh-nano-budget').options,o=>o.textContent),
                             memory:txt('sh-nano-memory')});
        lastAges.engine_info=1;
        F.ocEnabled = true; F.ocMajor = '2';
        const data = pickNano(target,{}), selected = read();
        SHEET = {target};
        $('sh-nano-window').value='128k'; $('sh-nano-budget').value='compact';
        $('sh-nano').onchange();
        const changed = read();
        // A custom fraction has no matching reference run.
        const old = nano.windows['128k'].memory.compact;
        nano.windows['128k'].memory.compact = 0.63;
        $('sh-nano').onchange();
        const custom = read();
        nano.windows['128k'].memory.compact = old;
        SHEET=null;
        lastAges.engine_info=121;
        pickNano(target,{});
        const stale = read();
        lastAges.engine_info=1;
        F.liveEngine.share=0.74;
        pickNano(target,{});
        const other = read();
        feed({engine_info: {served_target:target, info:{...info,max_total_num_tokens:0}}});
        lastAges.engine_info=1;
        F.machine = {};
        pickNano(target,{});
        report({data,selected,changed,custom,stale,other,missing:read()});
        """)
        self.assertEqual(r["data"], {"nano_window": "1m", "nano_budget": "dedicated", "nano_boot": "keep"})
        self.assertEqual(r["selected"]["choices"], ["Compact · 80.3 GiB", "Balanced · 90.0 GiB", "Maximum · 99.7 GiB"])
        self.assertIn("4,960,518", r["selected"]["text"])
        self.assertIn("74.8 GiB", r["changed"]["choices"][0])
        self.assertIn("119,808", r["changed"]["text"])
        self.assertIn("Current shared KV pool", r["selected"]["text"])
        self.assertNotIn("GX10 reference", r["selected"]["text"])
        self.assertIn("GX10 reference", r["changed"]["text"])
        self.assertIn("653,060", r["changed"]["text"])
        self.assertNotIn("GX10 reference", r["custom"]["text"])
        for case in ("changed", "stale", "other", "missing", "custom"):
            self.assertNotIn("4,960,518", r[case]["text"], case)
            self.assertNotIn("Current shared KV pool", r[case]["text"], case)
        self.assertEqual(r["missing"]["choices"], ["Compact · 66.0%", "Balanced · 74.0%", "Maximum · 82.0%"])

    def test_nano_load_references_match_the_individual_runs_in_the_report(self):
        repo = pathlib.Path(__file__).resolve().parents[2]
        doc = (repo / "docs/mistral-5-nano-evidence.md").read_text()
        profile = doc.split("\n## Choosing a memory profile\n", 1)[1].split("\n### ", 1)[0]
        windows = {"128K": 131072, "256K": 262144, "512K": 524288, "1M": 1048576}
        settings = {"Compact", "Balanced", "Maximum"}
        choices, pools = set(), {}
        for line in profile.splitlines():
            if not line.startswith("|"):
                continue
            row = [s.strip() for s in line.strip("|").split("|")]
            if row[0] not in windows:
                continue
            size, budget, percent, pool = row[:4]
            choices.add((size, budget))
            # The report states the target to one tenth of a percentage point.
            self.assertRegex(percent, r"^\d{2}\.\d%$")
            fraction = int(percent[:-1].replace(".", "")) / 1000
            key = f"{windows[size]}/{fraction}"
            self.assertNotIn(key, pools)
            pools[key] = int(pool.replace(",", ""))
        self.assertEqual(choices, {(w, b) for w in windows for b in settings})
        self.assertEqual(run(self, "report(NANO_GX10_POOLS);"), pools)

    def test_nano_now_action_uses_agent_only_when_available(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target='mistral-5-nano';
        const s = {config: CONFIG, units: UNITS, lifecycle: life({[unit]:eng('ready',{target})})};
        const observations = [];
        for (const [enabled,up] of [[false,false],[false,true],[true,false],[true,true]]){
          F.agent = {enabled:up,relay:{listening:up},server:{healthy:up}};
          F.ocEnabled = enabled;
          feed(s);
          const b = BAYS.get(unit);
          b.root.click();
          observations.push([b.act.textContent,activeView]);
          showView('now');
        }
        report(observations);
        """)
        self.assertEqual(r, [["Details", "lanes"]] * 3 + [["Open Agent", "agent"]])

    def test_nano_facts_expire_on_a_restart_even_when_its_name_stays_the_same(self):
        r = run(self, r"""
        const u=MISTRAL_5_NANO_UNIT, target='mistral-5-nano';
        const nano={window:'128k',budget:'compact',windows:{'128k':{tokens:131072,memory:{compact:0.615}}}};
        function read(age,info) {
          const e=eng('ready',{target,elapsed:12,boots:[100],nano,pools:{last:4500000}});
          const data=wrap({config: CONFIG,units: UNITS,lifecycle:life({[u]:e}),engine_info:{served_target:target,info}});
          data.engine_info.ts-=age;
          apply(data);
          return [livePool(u,e),laneKind(u),singleLimit(),txt('eng-pool'),txt('eng-ctx'),F.maxRun,
                  txt('eng-single'),BAYS.get(u).kind.textContent,LCARDS.get(u).kind.textContent];
        }
        const full={version:'vLLM',max_total_num_tokens:4779587,context_length:1048576,
                    mem_fraction_static:0.82,max_running_requests:32};
        const first=read(0,full), stale=read(55,full);
        const partial=read(1,{version:'vLLM',context_length:131072});
        drawJourney(target, {}, {nano_window:'128k',nano_budget:'compact',nano_boot:'keep'}, false);
        const awaiting=txt('sh-status');
        closeSheet();
        const latest=read(0,{...full,context_length:131072,max_total_num_tokens:953987,mem_fraction_static:0.615});
        drawJourney(target, {}, {nano_window:'128k',nano_budget:'compact',nano_boot:'keep'}, false);
        const confirmed=txt('sh-status');
        closeSheet();
        const missing=read(0,{}), pending=laneJourneySteps(target,{nano_window:'128k',nano_budget:'compact',nano_boot:'select'});
        report({first,stale,partial,latest,awaiting,confirmed,missing,pending:pending.map(x=>x.params.nano_boot)});
        """)
        self.assertEqual(r["first"][2], 1048576)
        self.assertEqual(r["pending"], ["only"])
        for k in ("stale", "partial", "missing"):
            row = r[k]
            self.assertFalse(row[0])
            self.assertEqual([row[i] for i in [2, 3, 5, 6]], [None, "…", None, "…"])
            self.assertNotIn("1M", " ".join(row[i] for i in (1, 7, 8)))
        self.assertEqual(r["stale"][4], "…")
        self.assertIn("saved", r["stale"][1].lower())
        self.assertEqual(r["latest"][:3], [True, "Text and images, 128K context", 131072])
        self.assertIn("saved", r["awaiting"].lower())
        self.assertIn("using these settings", r["confirmed"])

    def test_nano_image_and_activity_scale_follow_the_serving_engine(self):
        r = run(self, r"""
        const u=MISTRAL_5_NANO_UNIT, target='mistral-5-nano';
        const nano={'qwen38-mistral-5-nano':{image:'nano-build'}}, text={'qwen38-embed':{image:'text-build'}};
        feed({config: CONFIG, units: UNITS,engine_info:{served_target:'stock',info:{max_running_requests:4}},
              lifecycle:life({[U27]:eng('ready')})});
        const list=[];
        for (const containers of [{...text,...nano},{...nano,...text},text]){
          feed({containers:{containers},engine_info:{served_target:target,info:{version:'vLLM'}},
                lifecycle:life({[u]:eng('ready',{target}),[EMBED_UNIT]:eng('ready')})});
          list.push([txt('eng-image'),txt('px-cont')]);
        }
        const scales = [];
        for (const key of ['act','req']) {
          SERIES[key]=[1,4,8,32]; const auto=requestScale(key);
          F.maxRun=32;
          scales.push([auto,...SERIES[key].map(x=>x/requestScale(key))]);
          F.maxRun=null;
        }
        report({list,scales});
        """)
        self.assertEqual(r["list"][:2], [["nano-build", "qwen38-mistral-5-nano"]] * 2)
        self.assertEqual(r["list"][2], ["no serving container", "none"])
        self.assertEqual(r["scales"], [[32, 1 / 32, 4 / 32, 8 / 32, 1]] * 2)

    def test_nano_load_counts_speech_alongside_embeddings_without_stopping_either(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const start = {name:'unit',params:{unit,verb:'start'}};
        const stop = u => ({name:'unit',params:{unit:u,verb:'stop'}});
        const warn = (...actions) => roomWarns(unit, target, actions).join(' ');
        feed({config: CONFIG, units: UNITS, lifecycle: life({[EMBED_UNIT]:eng('ready'),[OCR_UNIT]:eng('ready')})});
        F.speech = {installed:true,active:'active'};
        const both = warn(stop(OCR_UNIT),start), speech = warn(stop(OCR_UNIT),stop(EMBED_UNIT),start);
        const none = warn(stop(OCR_UNIT),stop(EMBED_UNIT),stop(SPEECH_UNIT),start);
        const quiet = warn(stop(OCR_UNIT)), conflict = warn(start);
        F.speech = {installed:true,active:'inactive'};
        report({both,speech,none,quiet,conflict,idle:warn(stop(OCR_UNIT),stop(EMBED_UNIT),start),
                embedding:LANE_NAME[EMBED_UNIT],ocr:LANE_NAME[OCR_UNIT]});
        """)
        self.assertIn(f'Stop {r["ocr"]} before starting Nano', r["conflict"])
        self.assertIn("Speech", r["both"])
        self.assertIn(r["embedding"], r["both"])
        self.assertNotIn(r["ocr"], r["both"])
        self.assertIn("Speech", r["speech"])
        self.assertNotIn(r["embedding"], r["speech"])
        self.assertIn("shared memory", r["speech"])
        self.assertEqual((r["none"], r["idle"], r["quiet"]), ("", "", ""))

    def test_nano_load_distinguishes_image_embeddings_from_the_tested_cpu_pair(self):
        r = run(self, r"""
        const nano = MISTRAL_5_NANO_UNIT, clip = CLIPSTRAL_UNIT;
        const start = unit => ({name:'unit',params:{unit,verb:'start'}});
        const warn = (unit, name) => roomWarns(unit, name, [start(unit)]).join(' ');
        feed({config: CONFIG, units: UNITS, lifecycle: life({[clip]:eng('ready')})});
        const active = warn(nano, 'mistral-5-nano');
        const stopping = roomWarns(nano, 'mistral-5-nano', [
            {name:'unit',params:{unit:clip,verb:'stop'}}, start(nano)]).join(' ');
        feed({lifecycle: life({[nano]:eng('ready',{target:'mistral-5-nano'})})});
        const reverse = warn(clip, 'clipstral');
        const departing = roomWarns(clip, 'clipstral', [
            {name:'unit',params:{unit:nano,verb:'stop'}}, start(clip)]).join(' ');
        const text = warn(EMBED_UNIT, 'embed');
        report({active,stopping,reverse,departing,text});
        """)
        for key in ("active", "reverse"):
            self.assertIn("Clipstral", r[key])
            self.assertIn("1M test", r[key])
        self.assertNotIn("1M test", r["departing"])
        self.assertNotIn("1M test", r["text"])
        self.assertNotIn("1M test", r["stopping"])

    def test_nano_memory_conflicts_are_disclosed_before_actions(self):
        r = run(self, r"""
        const nano = MISTRAL_5_NANO_UNIT, clip = CLIPSTRAL_UNIT, ocr = OCR_UNIT;
        const names = [nano,ocr,clip,EMBED_UNIT,U27,QWEN4_35B_UNIT,DEEPSEEK_V41_UNIT];
        function config(boot, states){
          const units = Object.fromEntries(names.map(u=>[u,{...UNITS.units[u],enabled:u===boot?'enabled':'disabled'}]));
          feed({config: CONFIG, units:{units}, lifecycle: life(states)});
        }
        const actions = steps => steps.filter(x=>x.name==='unit').map(x=>x.params.verb+' '+x.params.unit);
        config(null,{[ocr]:eng('ready'),[clip]:eng('ready'),[EMBED_UNIT]:eng('ready')});
        const steps=laneJourneySteps('mistral-5-nano',{nano_window:'128k',nano_budget:'compact',nano_boot:'keep'});
        const load=actions(steps),desc=steps.find(x=>x.params.unit===clip)?.desc;
        config(null,{[nano]:eng('ready',{target:'mistral-5-nano'})});
        const turn=actions(besideJourneySteps(ocr)),reverse=roomWarns(clip,'clipstral',besideJourneySteps(clip));
        config(nano,{[nano]:eng('stopped')});
        const after=[ocr,clip].map(x=>[actions(besideJourneySteps(x)),roomWarns(x,'',besideJourneySteps(x))]);
        const bootNotes=[QWEN4_35B_UNIT,DEEPSEEK_V41_UNIT].map(x=>{
          config(x,{[nano]:eng('ready',{target:'mistral-5-nano'})});
          return roomWarns(EMBED_UNIT,'embeddings',besideJourneySteps(EMBED_UNIT)).join(' ');
        });
        report({load,desc,turn,reverse,after,bootNotes,nano,clip,ocr});
        """)
        nano, clip, ocr = r["nano"], r["clip"], r["ocr"]
        self.assertEqual(r["load"], ["stop " + ocr, "stop " + clip, "start " + nano])
        self.assertIn("Clipstral", r["desc"])
        self.assertEqual(r["turn"], ["stop " + nano, "start " + ocr])
        self.assertIn("Stop Nano", " ".join(r["reverse"]))
        self.assertEqual(r["after"], [[["start " + ocr], []], [["start " + clip], []]])
        for msg in r["bootNotes"]:
            self.assertIn("boot lane", msg)

    def test_nano_load_distinguishes_the_site_ceiling_from_the_flash_limit(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target='mistral-5-nano';
        const nano={window:'1m',budget:'dedicated',windows:{
          '1m':{tokens:1048576,memory:{dedicated:0.82},compaction:1019808,compaction_v1:939000},
          '128k':{tokens:131072,memory:{dedicated:0.82},compaction:119808,compaction_v1:54000}}};
        feed({config: CONFIG,units: UNITS,lifecycle: life({[unit]:eng('stopped',{nano,target}),
              [UFLASH]:eng('ready',{target:'flash'})}),engine_info:{served_target:'flash',prompt_ceiling_tokens:123456}});
        const read = (cap,major,sz) => {
          F.ocEnabled = !!major; F.ocMajor=major; nano.window=sz;
          feed({api:{global_prompt_ceiling:cap}});
          pickNano(target,{});
          return txt('sh-nano-oc');
        };
        report(['1','2',null].map(v=>[read(250000,v,'1m'),read(250000,v,'128k'),read(0,v,'1m')]));
        """)
        for blocked, smaller, default in r:
            self.assertIn("250,000", blocked)
            self.assertIn("128K", blocked)
            self.assertIn("claude-local", blocked)
            self.assertNotIn("normally compacts", blocked)
            self.assertNotIn("250,000", smaller + default)
            self.assertNotIn("123,456", blocked + smaller + default)
        self.assertIn("1,019,808", r[1][2])

    def test_nano_load_respects_opencode_opt_out(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'128k', budget:'compact',
          windows:{'128k':{tokens:131072, memory:{compact:0.615},compaction:119808,compaction_v1:54000}}};
        feed({config: CONFIG, units: UNITS, lifecycle: life({[unit]: eng('ready', {target,elapsed:104,nano})})});
        function choose(enabled, major_choice){
          feed({opencode: {enabled, major_choice, real:{present:true,default:null,limits:{}},launcher:{present:false},fit:null}});
          const data = pickNano(target,{});
          const step = laneJourneySteps(target,{...data, nano_budget:'shared'}).find(x => x.name === 'switch');
          return [txt('sh-nano-oc'),step.desc,cannotWhy('fit_opencode')];
        }
        report([choose(false,'1'),choose(true,'2'),choose(true,'1')]);
        """)
        off, on, first = r
        self.assertIn("OpenCode integration is off", off[0])
        self.assertNotIn("compacts", off[0])
        self.assertNotIn("updates the local clients", off[1])
        self.assertIn("--with-opencode", off[2])
        self.assertIn("OpenCode 2 normally compacts near 119,808", on[0])
        self.assertIn("OpenCode 1 normally compacts near 54,000", first[0])
        self.assertNotIn("119,808", first[0])
        self.assertNotIn("--with-opencode", on[2])

    def test_nano_detects_a_pending_budget_change_at_the_same_window(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'1m', budget:'shared', windows:{'1m':{tokens:1048576, memory:{shared:0.74,dedicated:0.82}}}};
        feed({config: CONFIG, units: UNITS, lifecycle: life({[unit]: eng('ready', {target,elapsed:104,nano})}),
              engine_info:{served_target:target,info:{context_length:1048576,version:'vLLM 0.20.1',
                max_total_num_tokens:4765880, mem_fraction_static:0.82}}});
        function action(boot) {
          const opts = {nano_window:'1m', nano_budget:nano.budget, nano_boot:boot};
          return laneJourneySteps(target,opts).map(s=>s.name === 'unit' ? s.params.verb : s.name);
        }
        lastAges.engine_info=2;
        const mismatch=action('keep'), bootMismatch=action('select');
        lastAges.engine_info=120;
        const outdated=action('keep');
        nano.budget='dedicated';
        feed({lifecycle: life({[unit]: eng('ready',{target,elapsed:104,nano})})});
        lastAges.engine_info=2;
        report({mismatch,bootMismatch,outdated,same:action('keep'),boot:action('select')});
        """)
        self.assertEqual(r["mismatch"], ["switch", "restart"])
        self.assertEqual(r["bootMismatch"], ["switch", "restart"])
        self.assertEqual(r["outdated"], [])
        self.assertEqual(r["same"], [])
        self.assertEqual(r["boot"], ["switch"])

    def test_nano_uses_the_served_limit_and_preserves_a_warm_engine_for_a_boot_change(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'1m', budget:'dedicated', windows:{'1m':{tokens:1048576}}};
        const cfg = {nano_window:'1m', nano_budget:'dedicated', nano_boot:'keep'};
        feed({config: CONFIG, units: UNITS, lifecycle: life({[unit]: eng('ready', {target, elapsed:104, nano})})});
        function verbs(p) {
          return laneJourneySteps(target, {...cfg,...p}).map(s=>s.name === 'unit' ? s.params.verb : s.name);
        }
        F.liveEngine = {unit, window:131072, version:'0.20.1'};
        F.target = target;
        lastAges.engine_info = 1;
        const wrong = verbs({}), wrongBoot = verbs({nano_boot:'select'});
        lastAges.engine_info = 120;
        const old = verbs({});
        lastAges.engine_info = 1;
        F.liveEngine.window = 1048576;
        const boot = verbs({nano_boot:'select'}), budget = verbs({nano_boot:'select', nano_budget:'shared'});
        const only = laneJourneySteps(target, {...cfg, nano_boot:'select'});
        const timing = journeyTime(only, unit, target);
        F.nanoRefresh = true;
        const retry = verbs({});
        F.nanoRefresh = false;
        const loadNote = laneJourneySteps(target, {...cfg, nano_budget:'shared'})[0].desc;
        F.update = {stale_engines:{[unit]:'unit updated'}};
        report({wrong, wrongBoot, old, boot, budget, timing, intent:only[0].params, loadNote, retry, update:verbs({nano_boot:'select'})});
        """)
        for key in ("wrong", "wrongBoot", "budget", "update"):
            self.assertEqual(r[key], ["switch", "restart"], key)
        self.assertEqual(r["old"], [])
        self.assertEqual(r["boot"], ["switch"])
        self.assertIn("without restarting", r["timing"])
        self.assertEqual(r["intent"], {"target":"mistral-5-nano", "nano_boot":"only"})
        self.assertIn("Agent", r["loadNote"])
        self.assertEqual(r["retry"], ["switch"])

    def test_nano_name_requires_its_image_even_when_the_version_matches(self):
        r = run(self, """
        const u=MISTRAL_5_NANO_UNIT, e={engine:'vLLM', label:'Alzeo GB10 Engine abcdef12 · vLLM b12x',
          distribution:'Alzeo GB10 Engine', unit_image:'nano:tag', reports:'same'};
        F.engineTable = {[u]:e};
        F.liveEngine = {unit:u, version:'same'};
        F.containers={'qwen38-mistral-5-nano':{image:'nano:tag',nano_verified:true}};
        const values = [null, false, true].map(pin=>{
          e.pinned=pin;
          return [engineLabel(u),engineBadge(u)?.textContent || null];
        });
        F.containers['qwen38-mistral-5-nano'].nano_verified=false;
        values.push([engineLabel(u),engineBadge(u)?.textContent || null]);
        F.liveEngine.version='different';
        values.push([engineLabel(u),engineBadge(u)?.textContent || null]);
        F.liveEngine.version='same';
        F.containers={'qwen38-mistral-5-nano':{image:'older:tag'}};
        values.push([engineLabel(u),engineBadge(u)?.textContent || null]);
        F.liveEngine=null;
        F.containers={};
        F.units={[u]:{active:'inactive',enabled:''}};
        e.pinned=null;
        values.push([engineBadge(u)?.title,engineBadge(u)?.textContent]);
        report(values);
        """)
        self.assertEqual(r, [["vLLM, build unverified", None], ["vLLM, another image", None],
                             ["Alzeo GB10 Engine abcdef12 · vLLM b12x", "Alzeo GB10 Engine"],
                             ["vLLM, build unverified", None], ["vLLM different", None], ["vLLM, another image", None],
                             ["On install · Alzeo GB10 Engine abcdef12 · vLLM b12x", "Alzeo GB10 Engine"]])

    def test_phone_keeps_the_engine_build_separate_from_runtime_figures(self):
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT;
        feed({config: CONFIG, units: UNITS, engine_table: {table: {
            [unit]: {engine:'vLLM', label:'Alzeo GB10 Engine 12345678 · vLLM b12x', distribution:'Alzeo GB10 Engine', pinned:true}}},
            lifecycle: life({[unit]:eng('ready', {target:'mistral-5-nano', elapsed:104, pools:{last:4765880}})})});
        const line = BAYS.get(unit).line;
        const badge = line.querySelector('.engine-badge');
        report({label:badge.textContent, title:badge.title, action:badge.tagName,
                announced:BAYS.get(unit).root.getAttribute('aria-label'),
                lanes:document.querySelector('.lane-panel.icon-nano .main .engine-badge')?.textContent,
                figures:line.querySelector('.figures').textContent});
        """)
        self.assertEqual(r["label"], "Alzeo GB10 Engine")
        self.assertEqual(r["lanes"], r["label"])
        self.assertEqual(r["action"], "SPAN")
        self.assertIn(r["label"], r["announced"])
        self.assertEqual(r["title"], "Alzeo GB10 Engine 12345678 · vLLM b12x")
        self.assertIn("KV pool 4.77M", r["figures"])
        phone = {s: d.replace(" ", "") for s, m, d in css_rules() if "max-width:720px" in "".join(m)}
        self.assertIn("grid-area:4/1/5/4", phone[".bay .facts-line .figures"])
        self.assertIn("grid-area:5/1/6/3", phone[".bay .facts-line .build"])
        self.assertIn("grid-row:5", phone[".bay .foot .act"])

    def test_its_art_is_the_crystal_one_made_for_qwen4(self):
        ROOT = pathlib.Path(__file__).resolve().parent.parent
        css = (ROOT / "static" / "css" / "cockpit.css").read_text()
        for sel in (".bay.fresh, button.bay.fresh:hover{", ".lane-panel.fresh{"):
            block = css[css.index(sel):css.index("}", css.index(sel))]
            self.assertIn('url("/static/img/qwen4-27b.webp")', block, sel)
        self.assertTrue((ROOT / "static" / "img" / "qwen4-27b.webp").is_file())
        self.assertIn(".new-pill{", css)


class EachLaneWearsItsMakersMark(unittest.TestCase):
    """Four bays that looked alike (2026-10-11): each lane carries its maker's mark on its bay
    and its card in Lanes, the head's capsule shows the mark of what serves, and the lane's
    own hue colours its share of the pool and the head's gauge."""

    def test_marks_and_hues_follow_the_lane_that_serves(self):
        r = run(self, r"""
        const mem = {MemTotal: 121.6 * GIB, MemAvailable: 16 * GIB, Cached: 12 * GIB, SwapTotal: 0, SwapFree: 0};
        feed({config: CONFIG, units: UNITS, machine: {mem, cpu_pct: {}, disks: {}}, lifecycle: life({})});
        const logo = img => img.getAttribute('src').replace('/static/img/logos/', '');
        const now = () => ({mark: $('serving-mark').hidden ? null : logo($('serving-mark').firstChild),
                            hue: $('seg-lane').style.getPropertyValue('--hue'), gauge: $('mp-used').style.background});
        const none = now();
        feed({lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'})})});
        const flash = now();
        feed({lifecycle: life({'qwen38-video.service': eng('ready', {target: 'video'})})});
        const video = now();
        report({bays: [...document.querySelectorAll('#rack .bay')].filter(b => !b.classList.contains('soon')).map(b => logo(b.querySelector('.mark img'))),
                cards: [...document.querySelectorAll('#lanes-list .lane-panel')].map(c => logo(c.querySelector('.mark img'))),
                alts: [...document.querySelectorAll('.mark img')].map(i => i.getAttribute('alt')),
                hidden: [...document.querySelectorAll('#rack .mark, #lanes-list .mark')].map(m => m.getAttribute('aria-hidden')),
                none, flash, video});
        """)
        lanes = ["mistral.svg", "meta-models.svg", "qwen.svg", "qwen.svg", "deepseek.svg", "blackfrost.svg", "nvidia.svg", "qwen.svg", "unsloth.svg", "thinkingmachines.svg",
                 "qwen.svg", "ornith.svg", "nvidia.svg", "alephalpha.svg", "nvidia.svg", "liquid.svg", "liquid.svg", "qwen.svg", "minimax.svg",
                 "minimax.svg", "nvidia.svg", "perplexity.svg", "mistral.svg", "ovis.svg"]   # Nano, Muse Glimmer, Qwen4 35B-A3B, Qwen4 35B-A3B FP8,
        # DeepSeek V4.1 Flash 1214 (beta), Blackfrost AI's Cyber-Frost 35B FP8, Flash FP4-Local, flash, Unsloth GGUF, Inkling 2 Mini,
        # the 27B, Ornith, Super VL, Kolibri, Bolt, Liquid AI's LFM2.5 and LFM3, the two image lanes (Qwen-Image 2.1, MiniMax-H3-Image), video, NVIDIA's
        # speech recognizer (NVIDIA Nemotron Transcribe), Perplexity's embeddings model and Mistral's (both on the CPU), OvisOCR3
        self.assertEqual(r["bays"], lanes)
        self.assertEqual(r["cards"], lanes)
        # the mark is decoration beside the lane's name: no alt text to read twice
        self.assertEqual(set(r["alts"]), {""})
        self.assertEqual(set(r["hidden"]), {"true"})
        self.assertEqual(r["none"], {"mark": None, "hue": "var(--brand-lane)", "gauge": "var(--brand-lane)"})
        self.assertEqual(r["flash"], {"mark": "qwen.svg", "hue": "var(--lane-flash)", "gauge": "var(--lane-flash)"})
        self.assertEqual(r["video"], {"mark": "minimax.svg", "hue": "var(--lane-video)", "gauge": "var(--lane-video)"})

    def test_every_mark_and_hue_the_page_names_exists(self):
        names = set()
        for f in (pagejs.STATIC / "js").glob("*.js"):
            names |= set(re.findall(r"maker: '([a-z-]+)'", f.read_text()))
        self.assertEqual(names, {"qwen", "minimax", "alephalpha", "nvidia", "ornith", "unsloth", "liquid", "thinkingmachines", "perplexity",
                                 "mistral", "ovis", "blackfrost", "deepseek", "meta-models"})
        for n in names:
            self.assertTrue((pagejs.STATIC / "img" / "logos" / f"{n}.svg").is_file(), n)
        css = (pagejs.STATIC / "css" / "cockpit.css").read_text()
        # the lanes whose name holds a dash too: read without it, Super VL's and FP4-Local's hues went
        # unchecked (found when the Ornith lane came, 2026-10-21)
        lanes = set(re.findall(r"lane: '([a-z0-9-]+)'", (pagejs.STATIC / "js" / "base.js").read_text()))
        self.assertEqual(lanes, {"27b", "flash", "kolibri", "nemotron", "nemotron-super", "flash-local", "ornith-122b",
                                 "flash-unsloth", "image", "video", "image-h3", "transcribe", "lfm25", "lfm3", "inkling", "muse-glimmer", "qwen4-35b",
                                 "qwen4-35b-fp8", "mistral-5-nano", "cyber-frost-35b", "deepseek-v41", "embeddings", "clipstral", "ocr"})
        for lane in lanes:
            self.assertRegex(css, r"--lane-%s:#[0-9a-f]{6};" % lane)


class TheBackdropStepsAsideWhereItCannotDraw(unittest.TestCase):
    """The animated ground is decoration: where its shader does not compile (here, a context
    that draws nothing) the canvas goes and the CSS light under it stays, with no error."""

    COUNT = r"""
    window.__contexts = 0;
    const cv = document.getElementById('backdrop'), getContext = cv.getContext.bind(cv);
    cv.getContext = (...a) => { window.__contexts++; return getContext(...a); };
    """

    def test_no_shader_no_canvas(self):
        r = run(self, r"""
        report({canvas: !!document.getElementById('backdrop'), lit: document.documentElement.classList.contains('has-backdrop'),
                contexts: window.__contexts});
        """, setup=self.COUNT)
        self.assertEqual(r, {"canvas": False, "lit": False, "contexts": 1})

    def test_forced_colours_never_paint_it(self):
        """Windows' high contrast forces the page's colours, never a canvas's pixels: the
        indigo stayed under panels gone transparent, their forced edges at 1.9:1."""
        r = run(self, r"""
        report({canvas: !!document.getElementById('backdrop'), contexts: window.__contexts});
        """, setup=self.COUNT, opts={"media": {"(forced-colors: active)": True}})
        self.assertEqual(r, {"canvas": False, "contexts": 0})
        hidden = {s.strip() for s, media, d in css_rules() if any("forced-colors" in m for m in media) and "display:none" in d.replace(" ", "")}
        self.assertTrue({"#backdrop", "body::before"} <= {x.strip() for s in hidden for x in s.split(",")}, hidden)



class DurationsRoundTheirMinutesFirst(unittest.TestCase):
    """fmtMin, the duration of a plan (a video's estimate, a boot, the time an install has run),
    rounded the minutes after it split the hours off: 7,170 s read "1 h 60", for 30 s of every
    hour, and 3,599 s "60 min" (found in review, 2026-10-21)."""

    def test_an_hour_is_never_sixty_minutes(self):
        r = run(self, "report({out: [null, 45, 89, 90, 3569, 3599, 3600, 5400, 7170, 7199, 7230].map(fmtMin)});")
        self.assertEqual(r["out"], ["?", "45 s", "89 s", "2 min", "59 min", "1 h 00", "1 h 00", "1 h 30", "2 h 00",
                                    "2 h 00", "2 h 01"])

class TheStillBackdropIsAlwaysDrawn(unittest.TestCase):
    """Under reduced motion the backdrop draws one frame. That frame went through the 8 fps
    gate, so a first frame earlier than 125 ms after the page started was skipped and never
    asked for again: the ground stayed black (3 loads in 4 in a browser, v1.27.0)."""

    GL = r"""
    window.__draws = 0;
    window.performance = window.performance || {now: () => 0};
    const cv = document.getElementById('backdrop');
    cv.getContext = () => new Proxy({}, {get: (t, k) => k === 'drawArrays' ? () => { window.__draws++; }
      : (k === 'getShaderParameter' || k === 'getProgramParameter') ? () => true : () => ({})});
    // a first frame 16 ms into the page, as a browser gives it
    window.requestAnimationFrame = cb => setTimeout(() => cb(16), 16);
    window.cancelAnimationFrame = id => clearTimeout(id);
    """

    def test_reduced_motion_draws_its_one_frame(self):
        r = run(self, r"""
        await __advance(1000);
        report({draws: window.__draws, lit: document.documentElement.classList.contains('has-backdrop')});
        """, setup=self.GL, opts={"media": {"(prefers-reduced-motion: reduce)": True}})
        self.assertEqual(r, {"draws": 1, "lit": True})

    def test_reduced_motion_draws_it_under_the_agents_fullscreen_too(self):
        # the Agent opens fullscreen on a phone: covered or not, the one frame is drawn, or the
        # ground is black when the fullscreen is left
        r = run(self, r"""
        document.body.classList.add('agentmax');
        await __advance(1000);
        report(window.__draws);
        """, setup=self.GL, opts={"media": {"(prefers-reduced-motion: reduce)": True}})
        self.assertEqual(r, 1)


class TheStylesheetKeepsWordsAndContrast(unittest.TestCase):
    """Two defects of the redesign found in review (2026-10-11), held by the stylesheet."""

    def rule(self, selector):
        return [d for s, media, d in css_rules() if s.strip() == selector and not media]

    def test_a_booting_lanes_share_ends_on_its_hue(self):
        # the label sits at the foot of the share: a gradient that darkened the hue there put
        # "27B 40 GiB" at 3.80:1 while the lane booted
        (d,) = self.rule(".seg-m.lane.filling")
        self.assertRegex(d.replace(" ", ""), r"var\(--hue\)\)$")

    def test_capsules_keep_the_words_the_page_writes(self):
        # upper case read "16.1 GIB AVAILABLE" and "SERVED BY QWEN3.8-27B", an identifier
        (d,) = self.rule(".cap")
        self.assertNotIn("uppercase", d)


class AReadyLaneIsTheTimelinesGreen(unittest.TestCase):
    """Green is ready and serving: a lane that came up is the green dot of the timeline, the
    other steps of a boot are plain news in the brand's colour (they all read green, 2026-10-11)."""

    def test_ready_is_green_and_a_step_is_not(self):
        r = run(self, r"""
        report([['state', 'sglang: warming-up to ready'], ['state', 'sglang: loading-weights to loading-draft'],
                ['state', 'sglang: ready to failed'], ['kernel', 'GPU driver refused 1 allocation at the edge of memory'],
                ['job', 'fit the opencode limits to this engine: done']].map(([kind, msg]) => evtDot({kind, msg})));
        """)
        self.assertEqual(r, ["ok", "gold", "clay", "ember", "cool"])



class TheBoxItIs(unittest.TestCase):
    """A 64 GB DGX Spark (2026-10-23) has the lanes that fit it and no other: where a lane left out
    named the command that installs it, one it cannot hold says it needs a 128 GB box, and the page
    says which box it is (boxmem.py, through the machine panel)."""
    BODY = r"""
    const units = JSON.parse(JSON.stringify(UNITS));
    const BIG = ['qwen38-flash.service', 'qwen38-image.service', 'qwen38-video.service', 'qwen38-kolibri.service',
                 'qwen38-nemotron-super.service', 'qwen38-flash-local.service', 'qwen38-ornith-122b.service',
                 'qwen38-flash-unsloth.service', 'qwen38-qwen4-35b-fp8.service', 'qwen38-cyber-frost-35b.service',
                 'qwen38-mistral-5-nano.service',
                 'qwen38-deepseek-v41.service'];
    for (const u of BIG) units.units[u].enabled = '';
    const fits = %s === '64' ? ['qwen38-nemotron.service', 'qwen38-sglang.service', 'qwen38-embed.service'] : Object.keys(units.units);
    const targets = fits.length === 3 ? ['arete', 'daisyrose', 'nemotron', 'stock', 'uncensored'] : Object.keys(TARGET_NAME);
    feed({config: CONFIG, units, lifecycle: life({'qwen38-sglang.service': eng('ready')}),
          machine: {mem: {MemTotal: %s * GIB, MemAvailable: 20 * GIB, Cached: 2 * GIB, SwapTotal: 0, SwapFree: 0},
                    box: {cls: %s, name: 'ASUS Ascent GX10', fits, targets}, cpu_pct: {cpu: 1}, load: [0, 0, 0], disks: {}}});
    const notes = BIG.map(u => BAYS.get(u).note.textContent);
    showView('lanes');
    const install = [...document.querySelectorAll('#view-lanes dt')].filter(d => d.textContent === 'Install').map(d => d.nextSibling.textContent);
    BAYS.get('qwen38-flash.service').root.click();
    const toast = toastText();
    // the 27B card's versions, and the Image and Video views of a box without those lanes
    const versions = [...document.querySelectorAll('#view-lanes .opt')].filter(b => ['fp8', 'uncensored-fp8', 'stock'].includes(b.dataset.target))
      .map(b => `${b.dataset.target}:${b.disabled}`).filter((v, i, a) => a.indexOf(v) === i);
    showView('image'); imgRenderLane(); const image = txt('img-lane');
    showView('video'); vidRenderLane(); const video = txt('vid-lane');
    // Library's targets: a checkpoint not on the disk yet, its lane installed
    __fetch = async url => url.startsWith('/api/registry') ? __response(200, {models: [], targets: [
      {target: 'fp8', repo: 'Qwen/Qwen3.8-27B-FP8', state: 'missing', installed: true},
      {target: 'stock', repo: 'RadixArk/Qwen3.8-27B-NVFP4', state: 'missing', installed: true}]}) : new Promise(() => {});
    showView('library'); await scanRegistry(false); await __settle();
    const library = [...$('reg-targets').tBodies[0].rows].map(r => r.textContent);
    report({notes, install, pool: txt('h-pool'), box: txt('mm-box'), toast, versions, image, video, library});
    """

    def page(self, cls, gib):
        return run(self, self.BODY % (repr(cls), gib, repr(cls)))

    def test_a_64_gb_box_says_what_it_cannot_hold_and_which_box_it_is(self):
        r = self.page("64", 57.6)
        # the two TensorFold lanes among them (v1.65.0): measured on a 128 GB box only; the Mistral 5 Nano lane, whose
        # weights alone are 63.3 GB of files (its card); and the DeepSeek lane, whose weights hold 105.75 GiB on ds4-dfm-rs
        self.assertEqual(r["notes"], ["needs a 128 GB DGX Spark"] * 12, r)
        self.assertEqual(r["install"], ["needs a 128 GB DGX Spark"] * 12, r)   # the embed lane fits a 64 GB box
        self.assertEqual(r["pool"], "Unified memory of this ASUS Ascent GX10, 64 GB, shared by CPU and GPU")
        self.assertEqual(r["box"], "ASUS Ascent GX10, 64 GB: the lanes that fit it, the others say they need 128 GB")
        self.assertIn("is not installed on this box. It needs a 128 GB DGX Spark, and this box is a 64 GB one.", r["toast"])
        # the 27B's FP8 versions are shown and not to be picked, Image and Video say the box, and
        # Library downloads no FP8 checkpoint (found in review, 2026-10-23)
        self.assertEqual(sorted(r["versions"]), ["fp8:true", "stock:false", "uncensored-fp8:true"], r)
        self.assertIn("It needs a 128 GB DGX Spark, and this box is a 64 GB one.", r["image"])
        self.assertNotIn("--with-image", r["image"])
        self.assertIn("It needs a 128 GB DGX Spark, and this box is a 64 GB one.", r["video"])
        self.assertNotIn("--with-video", r["video"])
        fp8, stock = r["library"]
        self.assertIn("it needs a 128 GB DGX Spark", fp8)
        self.assertNotIn("Download", fp8)
        self.assertIn("Download", stock)

    MACHINE_64 = r"""{mem: {MemTotal: 57.6 * GIB, MemAvailable: 20 * GIB, Cached: 2 * GIB, SwapTotal: 0, SwapFree: 0},
        box: {cls: '64', name: 'ASUS Ascent GX10', fits: ['qwen38-nemotron.service', 'qwen38-sglang.service'],
              targets: ['arete', 'daisyrose', 'nemotron', 'stock', 'uncensored']}, cpu_pct: {cpu: 1}, load: [0, 0, 0], disks: {}}"""

    def test_decide_offers_the_27b_on_a_64_gb_box(self):
        # it offered Load flash 176B whatever the box, and that ended on the toast that the flash lane
        # needs a 128 GB DGX Spark (found in review, 2026-10-23)
        r = run(self, r"""
        __fetch = async url => url === '/api/systemone' ? __response(200, {available: false, lane: '', reason: 'no text lane is serving'}) : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-nemotron.service': eng('ready')}), machine: %s});
        showView('decide'); await __settle();
        const btn = $('s1-note').querySelector('button');
        report({label: btn && btn.textContent, why: txt('s1-why')});
        btn.click(); await __settle();
        report({label: btn.textContent, why: txt('s1-why'), title: txt('sh-title'), toast: toastText()});
        """ % self.MACHINE_64)
        self.assertEqual(r["label"], "Load Qwen3.8 27B NVFP4 · RadixArk")
        self.assertIn("the 27B answers it", r["why"])
        self.assertNotIn("flash", r["why"])
        self.assertEqual(r["title"], "Load Qwen3.8 27B NVFP4 · RadixArk")
        self.assertNotIn("128 GB", r["toast"])

    def test_the_versions_follow_a_machine_panel_that_comes_after_the_card(self):
        # the card was built before the box's class was known, and its FP8 versions stayed to be
        # picked until a reload; the arrow keys stopped on a version that could not take the focus
        # (found in review, 2026-10-23)
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        showView('lanes');
        const opt = t => [...document.querySelectorAll('#view-lanes .opt')].find(b => b.dataset.target === t);
        const before = opt('fp8').disabled;
        feed({machine: %s});
        const after = [opt('fp8').disabled, opt('uncensored-fp8').disabled, opt('stock').disabled];
        const unc = opt('uncensored'); unc.focus();
        unc.parentNode.dispatchEvent({type: 'keydown', key: 'ArrowRight', preventDefault(){}});
        report({before, after, focus: document.activeElement && document.activeElement.dataset.target,
                title: opt('fp8').title});
        """ % self.MACHINE_64)
        self.assertFalse(r["before"], "no class known is no refusal")
        self.assertEqual(r["after"], [True, True, False], r)
        # Arete's NVFP4, which a 64 GB box holds, is the next version after the two FP8 ones
        self.assertEqual(r["focus"], "arete", "the arrow passes over the versions this box cannot hold")
        self.assertIn("needs a 128 GB DGX Spark", r["title"])

    def test_a_version_picked_before_the_machine_panel_gives_way_to_one_the_box_holds(self):
        # picked while the box's class was unknown, FP8 stayed the card's choice once disabled: its
        # Load still named it, and ended on the switch's refusal (found in review, 2026-10-24)
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-nemotron.service': eng('ready')})});
        showView('lanes');
        const c = laneCard('qwen38-sglang.service');
        const checked = () => c.opts.filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.target);
        c.opts.find(b => b.dataset.target === 'fp8').click();
        const before = [checked(), c.load.textContent];
        feed({machine: %s});
        const after = [checked(), c.load.textContent, c.pickLine.textContent];
        c.load.click(); await __settle();
        report({before, after, title: txt('sh-title'), toast: toastText()});
        """ % self.MACHINE_64)
        self.assertEqual(r["before"][0], ["fp8"], r)
        self.assertIn("FP8", r["before"][1], r)
        self.assertEqual(r["after"][0], ["stock"], r)
        self.assertNotIn("FP8", r["after"][1] + r["after"][2], r)
        self.assertEqual(r["title"], "Load Qwen3.8 27B NVFP4 · RadixArk", r)
        self.assertNotIn("128 GB", r["toast"], r)

    def test_decide_follows_a_machine_panel_that_comes_after_its_probe(self):
        # the note's Load was chosen at the probe: one made before the box's class was known offered
        # the flash lane on a 64 GB box until the view was opened again (found in review, 2026-10-24)
        r = run(self, r"""
        __fetch = async url => url === '/api/systemone' ? __response(200, {available: false, lane: '', reason: 'no text lane is serving'}) : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-nemotron.service': eng('ready')})});
        showView('decide'); await __settle();
        const label = () => { const b = $('s1-note').querySelector('button'); return b && b.textContent; };
        const before = [label(), txt('s1-why')];
        feed({machine: %s}); await __settle();
        report({before, after: [label(), txt('s1-why')]});
        """ % self.MACHINE_64)
        self.assertEqual(r["before"][0], "Load Qwen3.8 Flash-Next NVFP4 · RadixArk", r)
        self.assertEqual(r["after"][0], "Load Qwen3.8 27B NVFP4 · RadixArk", r)
        self.assertIn("the 27B answers it", r["after"][1])
        self.assertNotIn("flash", r["after"][1])

    def test_a_128_gb_box_still_names_the_command_that_installs_a_lane_left_out(self):
        r = self.page("128", 121.6)
        self.assertIn("./install.sh --with-flash", r["notes"][0])
        self.assertTrue(all(i.startswith("./install.sh --with-") for i in r["install"]), r["install"])
        self.assertEqual(r["pool"], "Unified memory of this ASUS Ascent GX10, 128 GB, shared by CPU and GPU")
        self.assertEqual(r["box"], "ASUS Ascent GX10, 128 GB")
        self.assertIn("is not installed on this box. Install it on the box: ./install.sh --with-flash", r["toast"])
        self.assertEqual(sorted(r["versions"]), ["fp8:false", "stock:false", "uncensored-fp8:false"], r)
        self.assertIn("./install.sh --with-image", r["image"])
        self.assertIn("./install.sh --with-video", r["video"])
        self.assertTrue(all("Download" in row for row in r["library"]), r["library"])


class TheDeployedProxyIsSaidNotTheRepoCopyEvenWithoutItsVersion(unittest.TestCase):
    """The copy check compares the files themselves, and needs no version: the warning hid behind a version the cockpit
    could not read, from v1.40.7 to v1.42.0 (review, 2026-11-03)."""

    def test_the_warning_shows_with_or_without_a_version(self):
        for proxy, lanes, settings in (
                ({"version": None, "same_as_repo": False}, "version unknown, not the repo’s copy",
                 "version unknown, differs from the repo copy"),
                ({"version": "v6.51", "same_as_repo": False}, "v6.51, not the repo’s copy", "v6.51, differs from the repo copy"),
                ({"version": "v6.51", "same_as_repo": True}, "v6.51, the repo’s copy", "v6.51, the repo copy"),
                ({"version": None, "same_as_repo": None}, "version unknown", "version unknown")):
            with self.subTest(proxy=proxy):
                r = run(self, r"""
                feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')}),
                      repo: {head: 'abc', dirty: false, untracked: 0, proxy: %s}});
                report({lanes: txt('px-ver'), settings: txt('rp-proxy')});
                """ % json.dumps(proxy))
                self.assertEqual((r["lanes"], r["settings"]), (lanes, settings), r)


class AnEmptyTimelineReadsAsOneLine(unittest.TestCase):
    """The Timeline card of the Now view before any event: its one line of text was the only cell of an event's
    three-column grid, so it filled the time's 62 px column and read one word a line in a wide card (capture
    timeline-main.png, 2026-11-03)."""

    def test_the_line_is_not_laid_in_the_time_column(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const li = document.querySelector('#now-timeline li');
        report({cls: li ? li.className : null, text: li ? li.textContent : null,
                children: li ? li.children.length : null});
        """)
        self.assertEqual(r["text"], "No event yet in this cockpit session.", r)
        self.assertEqual(r["children"], 0, "its text is the grid's only cell")
        cls = r["cls"].split()
        grid = [d for sel, media, d in css_rules() if not media and ".timeline li" in [x.strip() for x in sel.split(",")]]
        self.assertTrue(any(re.search(r"display:\s*grid", d) for d in grid), grid)
        mine = [d for sel, media, d in css_rules() if not media and any(
            x.strip() in [".timeline li." + c for c in cls] for x in sel.split(","))]
        self.assertTrue(any(re.search(r"display:\s*block", d) for d in mine),
                        f"no rule takes the empty line out of the event grid: {mine}")


class MultiSparkOverview(unittest.TestCase):
    # A peer deliberately never answers. An independent change must still
    # reach its intended recipient, once, and only after an operator review.
    PILOT = """
    globalThis.performance = {now: () => Date.now()};
    crypto.getRandomValues = a => a.fill(7);
    const lane = 'qwen38-sglang.service', target = 'qwen38-mistral-5-nano.service';
    const data = {lane, requests: 2, waiting: 1, proxy: 2, job: null,
      options: [{unit: target, state:'stopped', revision:'d'.repeat(32)}]};
    const roster = {enabled: true, marker:'e'.repeat(32), local:{...data, lane:null}, peers:
      ['slow','studio'].map((name,i) => ({name, link:String(i).repeat(32),
        outgoing:{state:'connected', marker:String(i+3).repeat(32)}}))};
    const actions = [];
    let ack = {error:'unverified'}, pollReply;
    __fetch = (url, init) => {
      if (url === '/api/csrf') return __response(200, {token:'dummy'});
      if (url !== '/api/sparks') return new Promise(() => {});
      if (!init.body) return __response(200, roster);
      const req = JSON.parse(init.body).request;
      if (req.body?.op === 'poll') {
        if (req.name === 'slow') return new Promise(() => {});
        return __response(200, pollReply || {status:'connected', data: JSON.parse(JSON.stringify(data))});
      }
      actions.push(req);
      return __response(200, ack);
    };
    const tick = async (ms = 2500) => { await __advance(ms); await __settle(); };
    const find = (label, root = document) => [...root.querySelectorAll('button')].find(b => b.textContent === label);
    const choose = () => { select.value = target; select.onchange(); $('ms-review').click(); };
    feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair:{boxes:{slow:{}, studio:{}}}});
    showView('sparks'); await tick(1);
    const select = [...document.querySelectorAll('.ms-select')].find(s => s.getAttribute('aria-label')?.endsWith('studio'));
    const confirm = () => $('ms-changes').querySelector('input');
    """

    def test_interrupt_needs_matching_counts_at_review_and_dispatch(self):
        r = run(self, self.PILOT + """
        choose();
        const c = confirm(), optedIn = !!c.checked;
        c.checked = true; c.dispatchEvent({type:'change'});
        const canInterrupt = !isOff('ms-submit');
        data.requests = 1;
        await tick();
        const blocked = isOff('ms-submit');
        $('ms-submit').click(); await __settle();
        const before = actions.length;
        $('ms-back').click(); choose();
        const offered = !!confirm();
        $('ms-submit').click(); $('ms-submit').click(); await __settle();
        await tick(); await tick();
        const locked = select.disabled && !!find('I checked this Spark');
        const req = actions[0];
        data.job = {id:req.body.id, target, state:'waiting', own:true, elapsed:2};
        await tick();
        report({optedIn, canInterrupt, blocked, before, offered, locked, calls:actions.length,
                req, cancel:!!find('Cancel change'), uncertain:!!find('I checked this Spark')});
        """)
        self.assertFalse(r["optedIn"] or r["offered"] or r["uncertain"], r)
        self.assertTrue(r["canInterrupt"] and r["blocked"] and r["locked"] and r["cancel"], r)
        self.assertEqual((r["before"], r["calls"]), (0, 1), r)
        self.assertEqual((r["req"]["op"], r["req"]["name"]), ("remote", "studio"), r)
        self.assertEqual(r["req"]["body"], {"op": "run", "id": "07" * 16,
                         "target": "qwen38-mistral-5-nano.service", "revision": "d" * 32, "interrupt": None}, r)

    def test_peer_job_updates_keep_focus_on_the_same_consent_action(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1], card = select.closest('.ms-controls');
        const kept = [];
        for (const label of ['Allow control', 'Decline', 'Revoke control', 'Release control', 'Cancel change']){
          peer.incoming = {marker:'a'.repeat(32), code:'eb017bed',
                           state:label === 'Revoke control' ? 'connected' : 'pending'};
          data.job = {id:'b'.repeat(32), target, state:'waiting', own:true, elapsed:2};
          await tick();
          const button = find(label, card);
          button.focus();
          data.job.state = 'checking';
          await tick();
          if (button.isConnected && document.activeElement === button) kept.push(label);
        }
        const decline = find('Decline', card);
        decline.focus();
        data.job.state = 'stopping';
        await tick();
        report({kept, cancel:!!find('Cancel change', card), calls:actions.length,
                focused:decline.isConnected && document.activeElement === decline});
        """)
        self.assertEqual(r["kept"], ["Allow control", "Decline", "Revoke control", "Release control", "Cancel change"])
        self.assertTrue(r["focused"], r)
        self.assertFalse(r["cancel"] or r["calls"], r)

    def test_release_keeps_focus_and_uses_the_current_interrupt_warning(self):
        r = run(self, self.PILOT + """
        const card = select.closest('.ms-controls');
        const focused = button => button.isConnected && document.activeElement === button;
        const initial = find('Release control', card);
        initial.focus();
        data.job = {id:'b'.repeat(32), target, state:'waiting', own:true, elapsed:2};
        await tick();
        const waiting = focused(initial) && !!find('Cancel change', card);
        const release = find('Release control', card);
        release.focus();
        data.job.state = 'stopping';
        await tick();
        const stopping = focused(release) && !find('Cancel change', card);
        let warnings = 0;
        window.confirm = () => { warnings++; return false; };
        find('Release control', card).click(); await __settle();
        const blocked = warnings === 1 && !actions.length;
        data.job.state = 'ready';
        await tick();
        const ready = focused(release);
        find('Release control', card).click(); await __settle();
        report({waiting, stopping, ready, blocked, warnings, calls:actions.map(r => r.body.op)});
        """)
        self.assertEqual(r, {"waiting": True, "stopping": True, "ready": True, "blocked": True,
                             "warnings": 1, "calls": ["release"]})

    def test_poll_errors_keep_release_and_withdraw_focused_only_for_the_same_request(self):
        r = run(self, self.PILOT + """
        const card = select.closest('.ms-controls'), peer = roster.peers[1];
        pollReply = {error:'offline'}; await tick();
        const release = find('Release control', card);
        release.focus();
        pollReply = {error:'unverified'}; await tick();
        const offline = release.isConnected && document.activeElement === release;
        peer.outgoing = {...peer.outgoing, marker:'c'.repeat(32)};
        await tick();
        const next = find('Release control', card);
        const replaced = !release.isConnected && document.activeElement !== next;
        next.focus();
        peer.outgoing.state = 'pending';
        pollReply = {status:'pending'}; await tick();
        const withdraw = find('Withdraw request', card);
        const changed = !next.isConnected && document.activeElement !== withdraw;
        withdraw.focus();
        pollReply = {error:'offline'}; await tick();
        const retry = !!find('Retry request', card) && withdraw.isConnected && document.activeElement === withdraw;
        pollReply = {status:'pending'}; await tick();
        const pending = !find('Retry request', card) && withdraw.isConnected && document.activeElement === withdraw;
        pollReply = {status:'connected', data}; await tick();
        const approved = !find('Retry request', card) && withdraw.isConnected && document.activeElement === withdraw;
        report({offline, replaced, changed, retry, pending, approved, calls:actions.length});
        """)
        self.assertEqual(r, {"offline": True, "replaced": True, "changed": True,
                             "retry": True, "pending": True, "approved": True, "calls": 0})

    def test_only_a_resolved_release_loses_its_no_reply_warning(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1], card = select.closest('.ms-controls');
        const warning = () => card.querySelector('.ms-error').textContent;
        ack = {error:'offline'};
        find('Release control', card).click(); await __settle();
        peer.outgoing = {...peer.outgoing, state:'releasing'}; await tick();
        const pending = warning();
        peer.outgoing = null; await tick();
        const cleared = warning();
        find('Request control', card).click(); await __settle(); await tick();
        report({pending, cleared, offer:warning(), calls:actions.map(r => r.body.op)});
        """)
        self.assertIn("No reply", r["pending"], r)
        self.assertEqual(r["cleared"], "", r)
        self.assertEqual(r["offer"], r["pending"], r)
        self.assertEqual(r["calls"], ["release", "offer"], r)

    def test_denial_and_expiry_take_precedence_over_a_recent_connected_poll(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1], card = select.closest('.ms-controls'), states = [];
        for (const state of ['denied', 'expired']){
          peer.outgoing = {state:'connected', marker:state[0].repeat(32)};
          await tick();
          ack = {status:state};
          choose(); $('ms-submit').click(); await __settle();
          peer.outgoing = {...peer.outgoing, state}; await tick(1);
          states.push([card.querySelector('.ms-load').textContent, !!find('Request control', card), select.hidden]);
        }
        report({states, calls:actions.map(r => r.body.op)});
        """)
        self.assertEqual(r["states"], [["Control declined", True, True], ["Control expired", True, True]], r)
        self.assertEqual(r["calls"], ["run", "run"], r)

    def test_release_and_disable_warn_when_the_remote_job_is_unknown(self):
        r = run(self, self.PILOT + """
        roster.peers.shift();  // only studio can trigger the warning
        data.job = {id:'b'.repeat(32), target, state:'stopping', own:true, elapsed:2};
        await tick();
        const warnings = [], release = find('Release control', select.closest('.ms-controls'));
        window.confirm = text => { warnings.push(text); return false; };
        pollReply = {error:'offline'}; await tick();
        release.click(); await __settle();
        $('ms-enable').click(); await __settle();
        const offline = [warnings.length, actions.length];
        data.job = null; pollReply = null; await tick();
        choose(); $('ms-submit').click(); await __settle(); await tick();
        const uncertain = !!find('I checked this Spark');
        release.click(); await __settle();
        report({offline, uncertain, warnings, calls:actions.map(r => r.body?.op || r.op)});
        """)
        self.assertEqual(r["offline"], [2, 0], r)
        self.assertTrue(r["uncertain"], r)
        self.assertEqual((len(r["warnings"]), r["calls"]), (3, ["run"]), r)
        self.assertTrue(all("without a running model" in w for w in r["warnings"]), r)

    def test_revoke_keeps_focus_and_updates_the_warning_as_a_change_starts_and_ends(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1];
        peer.incoming = {marker:'a'.repeat(32), state:'connected', changing:false};
        await tick();
        const revoke = find('Revoke control');
        revoke.focus();
        let warnings = 0;
        window.confirm = () => { warnings++; return false; };
        const steps = [];
        for (const changing of [true, false]){
          peer.incoming = {...peer.incoming, changing};
          await tick();
          const current = find('Revoke control');
          steps.push([revoke.isConnected && document.activeElement === revoke,
                      current.parentNode.textContent.includes('without a running model')]);
          current.click(); await __settle();
          steps.at(-1).push(warnings, actions.length);
        }
        report({steps, calls:actions.map(r => r.op)});
        """)
        self.assertEqual(r, {"steps": [[True, True, 1, 0], [True, False, 1, 1]], "calls": ["deny"]})

    def test_apply_cannot_race_a_release_under_review(self):
        r = run(self, self.PILOT + """
        const fetchBefore = __fetch;
        let finish;
        __fetch = (url, init) => {
          if (url === '/api/sparks' && init.body && JSON.parse(init.body).request.body?.op === 'release')
            return new Promise(resolve => { finish = () => resolve(__response(200, {status:'released'})); });
          return fetchBefore(url, init);
        };
        choose();
        find('Release control', select.closest('.ms-controls')).click(); await __settle();
        const locked = isOff('ms-submit');
        $('ms-submit').click(); await __settle();
        const stayed = !$('ms-plan').hidden;
        finish(); await __settle();
        report({locked, stayed, after:isOff('ms-submit'), calls:actions.length, sent:txt('ms-sent')});
        """)
        self.assertEqual(r, {"locked": True, "stayed": True, "after": True, "calls": 0, "sent": ""})

    def test_disabling_discards_the_choice_even_if_the_next_read_fails(self):
        r = run(self, self.PILOT + """
        roster.peers.shift(); await tick();
        select.value = target; select.onchange();
        const fetchBefore = __fetch;
        __fetch = (url, init) => url === '/api/sparks' && !init.body ? __response(503, {}) : fetchBefore(url, init);
        ack = {status:'disabled'};
        $('ms-enable').click(); await __settle(); await tick(1);
        report({calls:actions.map(r => r.op), sent:txt('ms-sent'), closed:$('ms-plan').hidden && isOff('ms-review')});
        """)
        self.assertEqual(r["calls"], ["disable"], r)
        self.assertTrue(r["closed"], r)
        self.assertIn("Controls off", r["sent"], r)

    def test_consent_focus_does_not_transfer_to_a_new_request_or_peer(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1];
        peer.incoming = {marker:'a'.repeat(32), code:'eb017bed', state:'pending'};
        await tick();
        const old = find('Allow control');
        old.focus();
        peer.incoming = {...peer.incoming, marker:'c'.repeat(32)};
        await tick();
        const next = find('Allow control');
        const replaced = !old.isConnected && document.activeElement !== next;
        next.focus();
        peer.incoming.state = 'connected';
        await tick();
        const revoke = find('Revoke control');
        const changed = !next.isConnected && document.activeElement !== revoke;
        revoke.focus();
        peer.link = 'd'.repeat(32);
        await tick();
        const other = find('Revoke control');
        const relinked = !revoke.isConnected && document.activeElement !== other;
        other.focus();
        roster.peers.pop();
        await tick();
        report({replaced, changed, relinked, removed:!other.isConnected && !find('Revoke control'), calls:actions.length});
        """)
        self.assertEqual(r, {"replaced": True, "changed": True, "relinked": True, "removed": True, "calls": 0})

    def test_revoking_the_source_of_an_active_switch_warns_about_the_stopped_model(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1];
        peer.incoming = {marker:'a'.repeat(32), code:'eb017bed', state:'connected', changing:true};
        await tick();
        const warnings = [];
        window.confirm = text => { warnings.push(text); return warnings.length === 2; };
        find('Revoke control').click(); await __settle();
        const before = actions.length;
        find('Revoke control').click(); await __settle();
        report({warnings, before, actions});
        """)
        self.assertEqual(len(r["warnings"]), 2, r)
        self.assertIn("without a running model", r["warnings"][0])
        self.assertEqual((r["before"], len(r["actions"])), (0, 1))
        self.assertEqual(r["actions"][0]["op"], "deny")
        self.assertEqual(r["actions"][0]["name"], "studio")

    def test_refused_changes_do_not_require_lost_receipt_confirmation(self):
        r = run(self, self.PILOT + """
        const results = [];
        for (const result of [{error:'changed'}, {status:'expired'}, {status:'denied'}, {error:'busy'}]){
          ack = result;
          choose(); $('ms-submit').click(); await __settle(); await tick();
          results.push([select.disabled, !!find('I checked this Spark'), txt('ms-sent').includes('declined')]);
        }
        report({calls:actions.length, results});
        """)
        self.assertEqual(r["calls"], 4, r)
        self.assertEqual(r["results"], [[False, False, True]] * 4, r)

    def test_an_unconfirmed_stop_warns_about_paused_traffic(self):
        r = run(self, self.PILOT + """
        const card = select.closest('.ms-controls'), notes = [];
        for (const reason of ['stop_failed', 'timeout']){
          data.job = {id:'b'.repeat(32), target, state:'failed', reason, stop:'accepted', elapsed:93, own:true};
          await tick();
          notes.push(card.querySelector('.ms-progress').textContent);
        }
        data.job = {...data.job, stop:'done', reason:'start_failed'};
        await tick();
        report({notes, final:card.querySelector('.ms-progress').textContent, calls:actions.length});
        """)
        for text in r["notes"]:
            self.assertIn("New text requests may be paused.", text)
            self.assertIn("Check Lanes", text)
        self.assertIn("timed out", r["notes"][1])
        self.assertIn("previous model was stopped", r["final"])
        self.assertNotIn("paused", r["final"])
        self.assertEqual(r["calls"], 0)

    def test_consent_is_separate_and_only_the_owner_can_cancel(self):
        r = run(self, self.PILOT + """
        const peer = roster.peers[1];
        peer.incoming = {marker:'a'.repeat(32), code:'eb017bed', state:'pending'};
        data.job = {id:'b'.repeat(32), target, state:'waiting', elapsed:2, own:false};
        await tick();
        const other = !!find('Cancel change'), before = actions.length;
        const prompt = find('Allow control');
        const showsCode = prompt.parentNode.textContent.includes('eb017bed');
        ack = {status:'connected'}; prompt.click(); prompt.click(); await __settle();
        data.job.own = true;
        await tick(); await tick();  // the refresh scheduled by approval can already be in flight
        find('Cancel change').click(); await __settle();
        report({other, before, showsCode, actions});
        """)
        self.assertTrue(r["showsCode"], r)
        self.assertFalse(r["other"] or r["before"], r)
        approve, cancel = r["actions"]
        self.assertEqual(approve, {"op": "approve", "marker": "a" * 32, "link": "1" * 32,
                                   "name": "studio", "body": None})
        self.assertEqual((cancel["name"], cancel["body"]), ("studio", {"op": "cancel", "id": "b" * 32}))

    def test_trial_waits_for_a_reading_before_counting_a_connected_peer(self):
        r = run(self, self.PILOT + """
        const {summary,events} = JSON.parse(sparkReport.preview());
        const connected = events.filter(e => !e.local && e.status === 'connected');
        report({peers:summary.connectedPeers, empty:connected.some(e => !e.lane), seen:connected.length});
        """)
        self.assertEqual(r, {"peers": 1, "empty": False, "seen": 1})

    def test_new_timeline_does_not_count_completed_changes_again(self):
        r = run(self, self.PILOT + """
        const read = () => JSON.parse(sparkReport.preview());
        const clear = () => $('ms-trial-clear').click();
        data.job = {id:'a'.repeat(32), target:lane, state:'ready', elapsed:20};
        roster.local.job = {...data.job, state:'failed', reason:'start_failed'};
        await tick();
        const first = read().summary;
        clear(); await tick();
        const reset = read();
        data.job = {...data.job, id:'b'.repeat(32), state:'failed', reason:'start_failed'};
        await tick();
        const next = read().summary;
        data.job = {...data.job, id:'c'.repeat(32), state:'waiting', reason:'busy'};
        await tick(); clear(); await tick();
        const active = read().summary;
        data.job = {...data.job, state:'ready', reason:null};
        await tick();
        report({first, reset:reset.summary, old:reset.events.some(e => e.job),
                next, active, end:read().summary});
        """)
        self.assertEqual((r["first"]["attempts"], r["first"]["byOutcome"]["matchedReady"]), (2, 1))
        self.assertEqual((r["reset"]["attempts"], r["old"]), (0, False))
        self.assertEqual((r["next"]["attempts"], r["next"]["byOutcome"]["failed"]), (1, 1))
        self.assertEqual((r["active"]["attempts"], r["active"]["byOutcome"]["unresolved"]), (1, 1))
        self.assertEqual((r["end"]["attempts"], r["end"]["byOutcome"]["matchedReady"]), (1, 1))

    def test_trial_report_privacy_and_outcomes(self):
        suite = pathlib.Path(__file__).with_name("sparks-report.test.cjs")
        result = subprocess.run([pagejs.node_binary(self), "--test", str(suite)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_waiting_for_a_frame_ages_the_cards_and_the_copy_together(self):
        r = run(self, """
        const boxes = {unit1: {state: {models: ['paired-model']}}};
        const links = {status: 'partial', ports: [{port: 0, paths: [
          {domain: 2, state: 'up', observed: true, speed_mbps: 100000}]}]};
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair: {boxes}, spark_links: links});
        showView('sparks');
        $('ms-preview').click();
        $('ms-copy').focus();
        const before = txt('ms-machines'), live = txt('ms-ports');
        lastFrameAt = Date.now() - 180000;
        freshness();
        const aged = txt('ms-machines'), ports = txt('ms-ports'), disabled = isOff('ms-copy');
        const status = txt('ms-changed'), linksNote = txt('ms-links-note'), pairNote = txt('ms-overview');
        const focused = document.activeElement === $('ms-copy') && !$('ms-copy').disabled;
        $('ms-preview').click();
        report({before, live, aged, ports, disabled, focused, status, linksNote, pairNote,
                reset: txt('ms-changed'), report: txt('ms-report')});
        """)
        self.assertIn("Connected", r["before"], r)
        self.assertIn("100 Gb/s", r["live"], r)
        self.assertNotIn("Connected", r["aged"], r)
        self.assertNotIn("100 Gb/s", r["ports"], r)
        self.assertTrue(r["disabled"], r)
        self.assertTrue(r["focused"], r)
        self.assertIn("Refresh", r["status"], r)
        self.assertIn("out of date", r["linksNote"], r)
        self.assertIn("out of date", r["pairNote"], r)
        self.assertFalse(r["reset"], r)
        self.assertIn("Paired machines: unknown", r["report"], r)

    def test_a_single_box_has_no_example_peers_or_model_claims(self):
        r = run(self, """
        showView('sparks');
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair: {boxes: {}},
              spark_links: {status: 'unavailable', ports: []}});
        report({title: txt('h-sparks'), names: txt('ms-machines'), overview: txt('ms-overview'),
                links: txt('ms-links-note'), machines: $('ms-machines').children.length});
        """)
        self.assertEqual((r["title"], r["machines"]), ("Multi-Spark", 1), r)
        self.assertIn("No main lane running", r["names"], r)
        self.assertIn("No paired", r["overview"], r)
        self.assertIn("unavailable", r["links"], r)

    def test_pairing_shortcut_prepares_a_command_without_enabling_controls(self):
        r = run(self, """
        const actions = [];
        __fetch = (url, init) => {
          if (init?.body && url === '/api/sparks') actions.push('control');
          return __response(200, {enabled: false});
        };
        showView('sparks');
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair: {boxes: {}}});
        await __settle();
        $('ms-pair').click();
        const opened = $('ms-add').open, focus = document.activeElement === $('ms-add-title');
        const enter = value => {
          $('ms-ip').value = value;
          $('ms-ip').dispatchEvent({type:'input'});
        };
        enter('192.168.100.2');
        const prepared = txt('ms-cmd');
        $('ms-pair').click();
        const retained = $('ms-ip').value;
        enter('');
        await __settle();
        report({actions, opened, focus, prepared, retained, cleared: $('ms-copy-cmd').hidden,
                enabled: txt('ms-mode')});
        """)
        self.assertTrue(r["opened"] and r["focus"] and r["cleared"], r)
        self.assertEqual(r["prepared"], "python3 ~/dgx-spark-qwen38/clients/pair.py add 192.168.100.2", r)
        self.assertEqual(r["retained"], "192.168.100.2", r)
        self.assertEqual((r["actions"], r["enabled"]), ([], "Beta · Read only"), r)

    def test_from_this_spark_only_to_one_peer_and_back(self):
        r = run(self, """
        globalThis.performance = {now: () => Date.now()};
        const off = {enabled: false};
        const on = {enabled: true, marker: 'e'.repeat(32), peers: [],
          local: {lane: null, options: [], job: null, requests: 0, waiting: 0, proxy: 0}};
        let roster = off;
        const actions = [];
        __fetch = (url, init) => {
          if (url !== '/api/sparks') return __response(404, {});
          if (init?.body) actions.push(JSON.parse(init.body).request.op);
          return __response(200, roster);
        };
        const tick = async ms => { await __advance(ms); await __settle(); };
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair: {boxes: {}}});
        showView('sparks'); await tick(1);
        const initial = [txt('ms-mode'), !isOff('ms-enable')];
        roster = on; await tick(8000);
        const single = txt('ms-explain');
        const newPeer = {name: 'desk', link: 'a'.repeat(32)};
        roster = {...on, peers: [newPeer]}; await tick(2500);
        const waiting = !$('ms-missing').hidden;
        feed({pair: {boxes: {desk: {state: {models: []}}}}});
        const added = [txt('ms-overview'), txt('ms-explain'), txt('ms-machines'), $('ms-missing').hidden];
        roster = off; await tick(2500);
        report({initial, single, waiting, added, actions,
                stopped: [txt('ms-mode'), txt('ms-machines'), $('ms-missing').hidden]});
        """)
        self.assertEqual(r["initial"], ["Beta · Read only", True], r)
        self.assertIn("this Spark", r["single"], r)
        self.assertNotIn("Request control", r["single"], r)
        self.assertTrue(r["waiting"], r)
        self.assertIn("1 paired", r["added"][0], r)
        self.assertIn("Request control", r["added"][1], r)
        self.assertIn("View only", r["added"][2], r)
        self.assertIn("Request control", r["added"][2], r)
        self.assertTrue(r["added"][3], r)
        self.assertEqual(r["stopped"][0], "Beta · Read only", r)
        self.assertNotIn("Request control", r["stopped"][1], r)
        self.assertTrue(r["stopped"][2], r)
        self.assertEqual(r["actions"], [], r)

    def test_eight_sparks_are_visible_when_a_peer_drops_and_recovers(self):
        r = run(self, """
        const boxes = Object.fromEntries(Array.from({length: 7}, (_, i) =>
          ['desk' + (i + 2), {state: {models: [i === 6 ? 'last-model' : 'same-model']}}]));
        const renderPair = (pair) => feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair});
        showView('sparks');
        renderPair({boxes: {...boxes, desk4: {error: 'no answer'}}});
        const list = () => [...$('ms-machines').children].map(e => e.textContent);
        const first = list(), before = txt('ms-overview');
        $('ms-preview').click();
        const sample = txt('ms-report');
        renderPair({boxes});
        const next = list(), after = txt('ms-overview');
        const extra = {...boxes, desk9: {state: {models: ['ninth']}}};
        renderPair({boxes: extra, more: true});
        $('ms-preview').click();
        report({first, next, before, after, sample, full: txt('ms-overview'), cardCount: list().length,
                extraSummary: txt('ms-report')});
        """)
        self.assertEqual(len(r["first"]), 8, r)
        self.assertIn("No reply", r["first"][3], r)
        self.assertIn("last-model", r["first"][7], r)
        self.assertIn("6 of 7 responding", r["before"], r)
        self.assertIn("7 of 7 responding", r["after"], r)
        self.assertIn("same-model", r["next"][3], r)
        self.assertIn("Paired machines: 7", r["sample"], r)
        self.assertIn("Model lists received: 6", r["sample"], r)
        self.assertIn("Spark 4: fresh · no reply · models unknown", r["sample"], r)
        self.assertIn("Spark 8: fresh · list received · 1 model reported", r["sample"], r)
        self.assertNotIn("Spark 9:", r["sample"], r)
        self.assertNotIn("desk", r["sample"], r)
        self.assertEqual(r["cardCount"], 9, r)
        self.assertIn("first 8", r["full"], r)
        self.assertIn("first 8", r["extraSummary"], r)
        self.assertIn("Spark 9: fresh · list received · 1 model reported", r["extraSummary"], r)
        self.assertNotIn("Spark 10:", r["extraSummary"], r)
        self.assertNotIn("desk", r["extraSummary"], r)

    def test_two_peers_serving_the_same_model_have_their_own_memory(self):
        r = run(self, """
        const boxes = {p1: {state: {models: ['duplicate'], mem_total: 128 * GIB, mem_available: 0}},
                       p2: {state: {models: ['duplicate'], mem_total: 128 * GIB}}};
        const d = {config: CONFIG, units: UNITS,
                   lifecycle: life({'qwen38-sglang.service': eng('ready')}), pair: {boxes}};
        feed(d); showView('sparks');
        const rows = [...$('ms-machines').children].map(e => e.textContent);
        const meters = [...$('ms-machines').children].map(e =>
          [...e.children].find(c => c.classList.contains('ms-meter')).style.visibility);
        const first = $('ms-machines').children[0];
        feed({...d, pair: {boxes: {p2: {state: {models: ['next']}}}}});
        report({rows, meters, after: txt('ms-machines'), same: $('ms-machines').children[0] === first});
        """)
        self.assertEqual(len(r["rows"]), 3, r)
        self.assertNotIn("duplicate", r["rows"][0], r)
        self.assertIn("Qwen", r["rows"][0], r)
        for i in (1, 2):
            self.assertIn("p" + str(i), r["rows"][i], r)
            self.assertIn("duplicate", r["rows"][i], r)
        self.assertIn("128.0 GiB / 128.0 GiB", r["rows"][1], r)
        self.assertNotIn("GiB", r["rows"][2], r)
        self.assertNotEqual(r["meters"][1], "hidden", r)
        self.assertEqual(r["meters"][2], "hidden", r)
        self.assertTrue(r["same"], r)
        self.assertIn("next", r["after"], r)
        self.assertNotIn("duplicate", r["after"], r)

    def test_report_contains_only_counts_and_states_and_waits_for_a_click(self):
        r = run(self, """
        const state = {models: ['<img id="ms-unwanted">'], cockpit: 'private error'};
        const data = {config: CONFIG, units: UNITS, lifecycle: life({}),
                      pair: {boxes: {secret: {state}, private: {error:'127.0.0.1'}, broken: {state: {}}}},
                      spark_links: {status: 'partial', ports: [
                        {port: 0, paths: [{domain: 2, state: 'down', observed: true, speed_mbps: 43000},
                                          {domain: 0, state: 'up', observed: true, speed_mbps: 100000}]},
                        {port: 1, paths: [{domain: 0, state: 'invalid-private', observed: true}]}]}};
        feed(data); showView('sparks');
        const before = txt('ms-report'), overview = txt('ms-overview');
        $('ms-preview').click();
        const text = txt('ms-report'), view = txt('ms-machines'), ports = txt('ms-ports');
        const stale = wrap(data);
        stale.pair.ts -= 60; stale.spark_links.ts -= 80;
        apply(stale);
        const waiting = txt('ms-report'), old = txt('ms-machines');
        const stalePreview = isOff('ms-copy') && !$('ms-changed').hidden && !!txt('ms-changed');
        $('ms-preview').click();
        const newPreview = !isOff('ms-copy') && !txt('ms-changed');
        report({before, overview, text, view, ports, waiting, old, stalePreview, newPreview,
                updated: txt('ms-report'), bad: !!$('ms-unwanted')});
        """)
        self.assertEqual(r["before"], "", r)
        self.assertFalse(r["bad"], r)
        self.assertIn("1 of 3 responding", r["overview"], r)
        for status in ("Proxy only", "No reply", "No model list"):
            self.assertIn(status, r["view"], r)
        self.assertIn("100 Gb/s", r["ports"], r)
        self.assertNotIn("43 Gb/s", r["ports"], r)
        self.assertEqual(r["text"], r["waiting"], r)
        self.assertTrue(r["stalePreview"], r)
        self.assertTrue(r["newPreview"], r)
        self.assertEqual(r["text"].splitlines(), [
            "Alzeo Multi-Spark beta · read-only snapshot", "Local cockpit: v1.1.2",
            "Pair check: some lists missing", "Paired machines: 3", "Model lists received: 1", "",
            "Local: fresh · main lane idle · models unknown",
            "Spark 2: fresh · proxy only · 1 model reported",
            "Spark 3: fresh · no reply · models unknown",
            "Spark 4: fresh · no model list · models unknown", "", "Local links: fresh · partial",
            "Port 0 (PCI 0, 2): up, down", "Port 1 (PCI 0, 2): unknown, unknown"], r)
        self.assertIn("Stale", r["old"], r)
        self.assertNotIn("ms-unwanted", r["old"], r)
        self.assertIn("Paired machines: unknown", r["updated"], r)
        self.assertNotIn(": up", r["updated"], r)
        self.assertIn("Spark 2: stale · unknown · models unknown", r["updated"], r)
        self.assertNotIn("proxy only", r["updated"], r)

    def test_check_setup_copies_and_downloads_only_the_preview(self):
        r = run(self, """
        const boxes = {desk: {state: {models: ['secret', 'private'], version: '8.8.8'}}};
        feed({config: CONFIG, units: UNITS, lifecycle: life({}), pair: {boxes}});
        showView('sparks');
        const copies = [], files = [], clicks = [], revoked = [], writes = [];
        navigator.clipboard.writeText = async s => copies.push(s);
        window.Blob = class { constructor(parts, opts){ this.text = parts.join(''); this.type = opts.type; } };
        window.URL = {createObjectURL(blob){ files.push(blob); return 'blob:report'; },
                      revokeObjectURL(url){ revoked.push(url); }};
        const create = document.createElement.bind(document);
        document.createElement = tag => {
          const a = create(tag);
          if (tag === 'a') a.click = () => clicks.push([a.download, a.href]);
          return a;
        };
        localStorage.setItem = sessionStorage.setItem = k => writes.push(k);
        const n = __fetches.length, check = $('ms-preview'), copy = $('ms-copy'), download = $('ms-download');
        const hidden = $('ms-report').hidden && copy.hidden && download.hidden;
        copy.click(); download.click();
        check.click();
        const text = txt('ms-report'), focused = document.activeElement === $('ms-report');
        const shown = !copy.hidden && !download.hidden && !$('ms-report').hidden;
        copy.click(); download.click();
        download.focus();
        lastFrameAt = Date.now() - 60000;   // the buttons recheck even before the next timer
        download.click(); copy.click();
        const blocked = isOff('ms-copy') && isOff('ms-download') && !download.disabled;
        const kept = document.activeElement === download && txt('ms-report') === text;
        const requests = __fetches.length - n, saved = writes.length;
        await __advance(4100);
        report({text, copies, files, clicks, revoked, requests, saved, hidden, focused, shown, blocked, kept,
                label: check.textContent, controls: check.getAttribute('aria-controls'), role: $('ms-changed').getAttribute('role')});
        """)
        self.assertEqual((r["label"], r["controls"], r["role"]), ("Check setup", "ms-report", "status"), r)
        for key in ("hidden", "focused", "shown", "blocked", "kept"):
            self.assertTrue(r[key], r)
        self.assertEqual((r["requests"], r["saved"]), (0, 0), r)
        self.assertEqual(r["copies"], [r["text"]], r)
        self.assertEqual(r["files"], [{"text": r["text"], "type": "text/plain;charset=utf-8"}], r)
        self.assertEqual(r["clicks"], [["alzeo-multi-spark.txt", "blob:report"]], r)
        self.assertEqual(r["revoked"], ["blob:report"], r)
        self.assertIn("Spark 2: fresh · list received · 2 models reported", r["text"], r)
        self.assertNotRegex(r["text"], r"private|secret|desk|8\.8\.8")

    def test_the_check_changes_with_the_counts_and_freshness_not_the_clock(self):
        r = run(self, """
        const read = models => feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')}),
          engine_info: {served_target: 'stock'}, pair: {boxes: {peer: {state: {models}}}}});
        showView('sparks'); read(['private']);
        $('ms-preview').click();
        const first = txt('ms-report');
        lastFrameAt = Date.now() - 8000; freshness();
        read(['changed']);
        const kept = first === txt('ms-report') && !isOff('ms-copy') && !isOff('ms-download') && !txt('ms-changed');
        read([]);
        const changed = first === txt('ms-report') && isOff('ms-copy') && isOff('ms-download');
        $('ms-preview').click();
        const empty = txt('ms-report');
        read(Array(20).fill('private'));
        $('ms-preview').click();
        report({first, kept, changed, empty, capped: txt('ms-report'), enabled: !isOff('ms-download')});
        """)
        self.assertTrue(r["kept"] and r["changed"] and r["enabled"], r)
        self.assertIn("Local: fresh · main lane ready · 1 model reported", r["first"], r)
        self.assertIn("Spark 2: fresh · list received · 0 models reported", r["empty"], r)
        self.assertIn("Spark 2: fresh · list received · 16 models reported (list limit)", r["capped"], r)
        self.assertNotRegex(r["capped"], "private|stock|changed")

    def test_missing_and_malformed_readings_do_not_turn_into_success(self):
        r = run(self, r"""
        const check = () => { $('ms-preview').click(); return txt('ms-report'); };
        showView('sparks');
        const waiting = check();
        const data = {config: {...CONFIG, version: '1.2.3\nprivate'}, units: UNITS, lifecycle: life({}),
                      spark_links: {status: 'unavailable', ports: [{port: 0, paths: [
                        {domain: 2, state: 'up', observed: true}]}]}, pair: {boxes: {}}};
        feed(data);
        const alone = check();
        const state = {models: ['private', null], name: 'private', job: {action: 'private'}, version: '9.9.9'};
        feed({...data, pair: {boxes: {private: {state}}}});
        const broken = check();
        feed({...data, pair: {error: 'private'}, lifecycle: {error: 'private'}});
        report({waiting, alone, broken, failed: check()});
        """)
        self.assertIn("Pair check: unavailable", r["waiting"], r)
        self.assertIn("Pair check: no peers listed", r["alone"], r)
        self.assertIn("Local links: unavailable", r["alone"], r)
        self.assertNotIn(": up", r["alone"], r)
        self.assertNotIn("Spark 2:", r["alone"], r)
        self.assertIn("Spark 2: fresh · no model list · models unknown", r["broken"], r)
        self.assertIn("Paired machines: unknown", r["failed"], r)
        self.assertIn("Local: unavailable · main lane unknown", r["failed"], r)
        for text in r.values():
            self.assertNotRegex(text, r"private|9\.9\.9|Local cockpit:|ready|all listed")


class TheOtherBoxOfAPairIsShownInNow(unittest.TestCase):
    """The tile of the other box of a pair (docs/pair.md), as the captures of 2026-11-03 read
    it: hidden on a box alone, the other box's figures as this box says its own, its words as text only."""

    BODY = r"""
    feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')}), pair: %s});
    report({hidden: $('now-pair').hidden, title: txt('pair-title'),
            rows: [...document.querySelectorAll('#pair-facts dt')].map(dt => dt.textContent + ': ' + dt.nextElementSibling.textContent),
            elements: document.querySelectorAll('#pair-facts *').length});
    """
    GIB = 2 ** 30

    def test_a_box_alone_shows_no_tile(self):
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {}}))
        self.assertTrue(r["hidden"], r)

    def test_an_incomplete_memory_sample_never_says_the_box_is_full(self):
        for available in (None, -1, 129 * self.GIB, "12", True):
            state = {"mem_total": 128 * self.GIB, "mem_available": available}
            r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"peer": {"state": state}}}))
            self.assertEqual(r["rows"], ["peer: no models reported"], r)

    def test_the_other_box_is_said_with_the_figures_this_box_gives_its_own(self):
        state = {"name": "spark2", "version": "1.42.0", "models": ["qwen3.8-27b"], "mem_total": 121.6 * self.GIB,
                 "mem_available": 18.2 * self.GIB, "gpu_temp_c": 61, "gpu_power_w": 42,
                 "job": {"action": "switch to qwen3.8-flash-next-fp4", "status": "running", "elapsed": 95}}
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"state": state}}}))
        self.assertFalse(r["hidden"], r)
        self.assertEqual(r["title"], "The other box: spark2")
        self.assertEqual(r["rows"][:3], ["spark2: serves qwen3.8-27b", "memory: 103.4 GiB of 121.6 GiB in use",
                                         "GPU: 61 °C, 42 W"], r)
        self.assertIn("Alzeo: v1.42.0", r["rows"])
        self.assertTrue(any(x.startswith("job: switch to qwen3.8-flash-next-fp4, running, ") for x in r["rows"]), r)

    def test_a_box_that_does_not_answer_is_said_once(self):
        # the row read "does not answer: box spark9 does not answer: ..." (captures, 2026-11-03)
        why = "nothing listens on its pair port: its proxy is stopped, or older than this pair"
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {
            "spark9": {"error": f"box spark9 does not answer: {why}"}}}))
        self.assertEqual(r["rows"], [f"spark9: does not answer: {why}"], r)
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark9": {"error": "HTTP 401"}}}))
        self.assertEqual(r["rows"], ["spark9: does not answer: HTTP 401"], r)

    def test_a_box_whose_cockpit_does_not_answer_still_says_what_it_serves(self):
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"state": {
            "models": ["qwen3.8-27b"], "cockpit": "Connection refused", "job": None}}}}))
        self.assertEqual(r["rows"], ["spark2: serves qwen3.8-27b", "cockpit: does not answer: Connection refused"], r)

    def test_what_this_box_sent_the_other_of_a_model_both_serve_is_said(self):
        state = {"models": ["qwen3.8-27b"], "sent": {"affinity": 9, "balance": 3, "failover": 1, "rescued": 2}}
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"state": state}}}))
        self.assertIn("shared: 12 sent there (9 to stay with their conversation, 3 to even the load), 1 served here "
                      "when it did not answer, 2 sent there when this box could not serve it", r["rows"], r)
        # none sent yet, or counts that are no counts: no row
        for sent in ({"affinity": 0, "balance": 0, "failover": 0}, {"affinity": "9", "balance": None}, "lots", None):
            r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"state": {
                "models": ["qwen3.8-27b"], "sent": sent}}}}))
            self.assertEqual(r["rows"], ["spark2: serves qwen3.8-27b"], (sent, r))

    def test_what_was_shared_is_said_while_the_other_box_does_not_answer(self):
        # what this box served while the other did not answer mattered most then, and the tile said none of it
        # (review, 2026-11-03); a prompt too long for its pool is said apart
        why = "box spark2 does not answer: Connection refused"
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"error": why, "sent": {
            "affinity": 2, "balance": 1, "failover": 4, "too_long": 1, "rescued": 0}}}}))
        self.assertEqual(r["rows"], ["spark2: does not answer: Connection refused",
                                     "shared: 3 sent there (2 to stay with their conversation, 1 to even the load), 4 "
                                     "served here when it did not answer, 1 served here as too long for its pool"], r)
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"error": why, "sent": {
            "failover": 0}}}}))
        self.assertEqual(r["rows"], ["spark2: does not answer: Connection refused"], r)
        # none went there: no "0 sent there"
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"state": {
            "models": ["qwen3.8-27b"], "sent": {"failover": 2}}}}}))
        self.assertEqual(r["rows"], ["spark2: serves qwen3.8-27b", "shared: 2 served here when it did not answer"], r)

    def test_what_the_other_box_says_is_text_never_markup(self):
        hostile = '<img src=x onerror="alert(1)">'
        r = run(self, self.BODY % json.dumps({"node_id": "local", "boxes": {"spark2": {"state": {
            "models": [hostile], "version": hostile, "job": {"action": hostile}}}}}))
        self.assertIn(f"spark2: serves {hostile}", r["rows"])
        self.assertEqual(r["elements"], 2 * len(r["rows"]), "a dt and a dd per row, nothing else")


class EachLaneSaysItsEngine(unittest.TestCase):
    """Decided on 2026-11-07: the engine each lane runs, and its version, said everywhere a lane is: the
    spine's capsule, the rack's bays, the Lanes cards and the Library's recipes. The page named none of them."""

    BODY = r"""
    const PIN = 'lmsysorg/sglang@sha256:02dea624d027bf1ecd8bbab4638b7c8481f8bb90a882c5b187e609c6b7110c97';
    const engines = {'qwen38-sglang.service': {engine: 'SGLang', version: '1.0.0', label: 'SGLang 1.0.0', pin: PIN},
                     'qwen38-kolibri.service': {engine: 'vLLM', version: '0.29.0 + Aleph Alpha plugin 1.0.0',
                                                label: 'vLLM 0.29.0 + Aleph Alpha plugin 1.0.0', pin: 'vllm/vllm-openai@sha256:18'}};
    feed({config: CONFIG, engine_table: {table: engines}, units: UNITS,
          lifecycle: life({'qwen38-sglang.service': eng('ready')})});
    const tb = $('rcp-table').tBodies[0]; clear(tb);
    const recipe = image => ({recipe: {id: 'stock', lane: '27b', builtin: true, engine: {image},
                                       model: {repo: 'RadixArk/Qwen3.8-27B-NVFP4', revision: '0123456789abcdef'},
                                       drafter: {algorithm: 'none'}, serve: {}}, installed: true, presence: {}, drift: []});
    recipeRow(tb, recipe(PIN)); recipeRow(tb, recipe('example.org/my-sglang@sha256:' + 'f'.repeat(64)));
    report({sub: txt('serving-sub'), card27: LCARDS.get('qwen38-sglang.service').right.textContent,
            cardKol: LCARDS.get('qwen38-kolibri.service').right.textContent,
            bay27: BAYS.get('qwen38-sglang.service').line.textContent,
            bayKol: BAYS.get('qwen38-kolibri.service').line.textContent,
            bayImg: BAYS.get('qwen38-image.service').line.textContent,
            pinned: tb.rows[0].cells[1].textContent, theirs: tb.rows[1].cells[1].textContent});
    """

    def test_the_capsule_the_bays_the_cards_and_the_library_say_it(self):
        r = run(self, self.BODY)
        self.assertTrue(r["sub"].startswith("SGLang 1.0.0 · "), r["sub"])
        self.assertIn("EngineSGLang 1.0.0", r["card27"])
        self.assertIn("EnginevLLM 0.29.0 + Aleph Alpha plugin 1.0.0", r["cardKol"])
        self.assertTrue(r["bay27"].startswith("engine SGLang 1.0.0"), r["bay27"])
        self.assertTrue(r["bayKol"].startswith("engine vLLM 0.29.0 + Aleph Alpha plugin 1.0.0"), r["bayKol"])
        self.assertNotIn("engine", r["bayImg"], "a lane the table lacks says no engine rather than a wrong one")
        self.assertEqual(r["pinned"], "SGLang 1.0.0 lmsysorg/sglang@02dea624d027…")
        # an image of the operator's is not the pin: named by itself, never given the pin's version
        self.assertEqual(r["theirs"], "example.org/my-sglang@ffffffffffff…")

    LIVE = r"""
    const engines = {'qwen38-sglang.service': {engine: 'SGLang', version: '1.0.0', label: 'SGLang 1.0.0', pin: 'p', reports: '1.0.0'},
                     'qwen38-flash.service': {engine: 'SGLang', version: 'nightly 53295c6', label: 'SGLang nightly 53295c6',
                                              pin: 'q', reports: '0.0.0.dev1+g53295c697'}};
    const U = JSON.parse(JSON.stringify(UNITS));
    U.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
    U.units['qwen38-flash.service'] = {active: 'active', enabled: 'enabled'};
    feed({config: CONFIG, engine_table: {table: engines}, units: U,
          lifecycle: life({'qwen38-flash.service': eng('ready', {target: 'flash'})}),
          engine_info: {served_target: 'flash', info: {version: %s}}});
    report({sub: txt('serving-sub'), ver: txt('eng-ver'), card: LCARDS.get('qwen38-flash.service').right.textContent,
            other: LCARDS.get('qwen38-sglang.service').right.textContent});
    """

    def test_the_lane_that_serves_says_the_version_its_engine_reports(self):
        # the serving lane's version is read on its engine. The pinned image's: the table's words
        # (the nightly's own string, "0.0.0.dev1+g53295c697", read "SGLang 0.0.0.dev1" in the engine facts)
        r = run(self, self.LIVE % "'0.0.0.dev1+g53295c697'")
        self.assertTrue(r["sub"].startswith("SGLang nightly 53295c6 · "), r["sub"])
        self.assertEqual(r["ver"], "SGLang nightly 53295c6")
        self.assertIn("EngineSGLang nightly 53295c6", r["card"])
        # an image of the operator's: what its engine says, never the pin's version
        r = run(self, self.LIVE % "'0.0.0.dev1+g043cfc4aa'")
        self.assertTrue(r["sub"].startswith("SGLang 0.0.0.dev1+g043cfc4aa · "), r["sub"])
        self.assertIn("EngineSGLang 0.0.0.dev1+g043cfc4aa", r["card"])
        # a lane that does not serve keeps its pin's version
        self.assertIn("EngineSGLang 1.0.0", r["other"])

    def test_another_image_can_report_the_same_upstream_version(self):
        body = self.LIVE.replace("pin: 'q', reports:", "pin: 'q', pinned: false, reports:")
        r = run(self, body % "'0.0.0.dev1+g53295c697'")
        self.assertEqual(r["ver"], "SGLang, another image")
        self.assertIn("EngineSGLang, another image", r["card"])
        r = run(self, body % "'0.0.0.dev1+g043cfc4aa'")
        self.assertEqual(r["ver"], "SGLang 0.0.0.dev1+g043cfc4aa")

    def test_a_phone_capsule_keeps_the_lanes_state_and_a_bay_title_breaks_before_its_build(self):
        # 375 to 430 px: "Qwen3.8 27B NV..." left "ready" out of the capsule (captures of 2026-11-08), and a bay's title
        # broke right after its " · ". The part after the family is its own element: a phone hides it in the capsule,
        # a bay keeps it whole
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready')})});
        const ver = el => { const v = el.querySelector('.ver'); return v ? v.textContent : null; };
        report({name: txt('serving-name'), ver: ver($('serving-name')), bay: BAYS.get('qwen38-flash.service').h.textContent,
                bayVer: ver(BAYS.get('qwen38-sglang.service').h)});
        """)
        self.assertEqual(r["name"], "Qwen3.8 27B NVFP4 · RadixArk, ready")
        self.assertEqual(r["ver"], " NVFP4 · RadixArk")
        self.assertEqual(r["bayVer"], "NVFP4 · RadixArk")
        # and a tablet upright (820 px read "Qwen3.8 27B NVFP…", captures of 2026-11-08): the drawer's width, 980 px
        phone = [d for s, media, d in css_rules() if s == ".serving .what .ver" and any("max-width:980px" in m for m in media)]
        self.assertTrue(phone and "display:none" in phone[0].replace(" ", ""), phone)
        whole = [d for s, media, d in css_rules() if s == ".bay h3 .ver" and not media]
        self.assertTrue(whole and "white-space:nowrap" in whole[0].replace(" ", ""), whole)
        # the second line's small grey type is its own: given to every span of the capsule, it shrank "NVFP4 ·
        # RadixArk" on a MacBook (captures of 2026-11-08)
        rules = css_rules()
        self.assertFalse([s for s, _, _ in rules if s == ".serving .what span"])
        self.assertTrue([s for s, _, _ in rules if s == ".serving .what > span"])
        # and at 375 px "Qwen3.8 27B, ready" lacked some 10 px: the name a size down there
        small = [d for s, media, d in rules if s == ".serving .what b" and any("max-width:380px" in m for m in media)]
        self.assertTrue(small and "--t-13" in small[0], small)

    def test_a_lane_on_an_image_of_the_operators_is_not_given_the_pins_version(self):
        # its unit starts another image (engine_table's pinned: false): the pin's "vLLM 0.29.0 + ..." would be false
        r = run(self, self.BODY.replace("pin: 'vllm/vllm-openai@sha256:18'}", "pin: 'vllm/vllm-openai@sha256:18', pinned: false}"))
        self.assertTrue(r["bayKol"].startswith("engine vLLM, another image"), r["bayKol"])
        self.assertIn("EnginevLLM, another image", r["cardKol"])
        self.assertIn("EngineSGLang 1.0.0", r["card27"])

    def test_the_table_read_again_wins_and_a_stopped_lane_drops_its_engines_word(self):
        # code review of v1.45.0: the config's table is read once at the cockpit's start (engine_table refreshes it
        # every 30 s), and the version an engine reported was kept after its lane stopped
        r = run(self, self.LIVE % "'0.0.0.dev1+g043cfc4aa'" + r"""
        feed({engine_table: {table: Object.assign({}, engines, {'qwen38-sglang.service': {engine: 'SGLang', version: '1.0.0',
              label: 'SGLang 1.0.0', pin: 'p', reports: '1.0.0', pinned: false}})}});
        const U2 = JSON.parse(JSON.stringify(U)); U2.units['qwen38-flash.service'] = {active: 'inactive', enabled: 'enabled'};
        feed({units: U2, lifecycle: life({'qwen38-flash.service': eng('stopped', {target: 'flash'})})});
        report({other: LCARDS.get('qwen38-sglang.service').right.textContent, stopped: engineLabel('qwen38-flash.service')});
        """)
        self.assertIn("EngineSGLang, another image", r["other"])
        # stopped, the flash lane is named by its table again, not by the version its engine reported while it served
        self.assertEqual(r["stopped"], "SGLang nightly 53295c6", r)

    def test_without_the_table_nothing_is_said(self):
        # a cockpit of an older release beside this page (the table came with v1.45.0): no line reads "undefined"
        r = run(self, self.BODY.replace("engine_table: {table: engines}, ", ""))
        self.assertFalse(r["sub"].startswith(" · "), r["sub"])
        self.assertNotIn("Engine", r["card27"])
        self.assertNotIn("undefined", r["card27"] + r["bay27"] + r["sub"])
        self.assertEqual(r["pinned"], "lmsysorg/sglang@02dea624d027…")


class TheTranscriptionTab(unittest.TestCase):
    """The Transcription tab (v1.54): the rail, the section and the router carry it together
    (test_cockpit_code.TabsAgree sweeps the three lists), the lane card in the tab offers the
    same Load journey as the Lanes view's card when the lane is not serving, and the lane's bay
    in Now opens the tab once the lane serves."""

    def test_the_rail_the_section_and_the_router_carry_the_tab(self):
        r = run(self, r"""
        showView('transcribe');
        report({view: activeView, active: $('view-transcribe').classList.contains('active'),
                nav: !!document.querySelector('.rail .nav[data-view="transcribe"]'),
                label: (document.querySelector('.rail .nav[data-view="transcribe"] .lab') || {}).textContent,
                inViews: VIEWS.includes('transcribe')});
        """)
        self.assertEqual(r, {"view": "transcribe", "active": True, "nav": True,
                             "label": "Transcription", "inViews": True})

    def test_the_lane_card_offers_load_when_the_lane_is_not_serving(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/transcribe'
          ? __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036,
                             host: '127.0.0.1', state: 'stopped', available: false})
          : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-sglang.service': eng('ready', {target: 'stock'}),
                                                            'qwen38-transcribe.service': eng('stopped', {target: 'transcribe'})})});
        showView('transcribe'); await __settle();
        const btns = [...$('tcr-lane').querySelectorAll('button')].map(b => b.textContent);
        report({cap: txt('tcr-cap'), btns, box: txt('tcr-lane'), runDisabled: isOff('tcr-run'), why: txt('tcr-why')});
        """)
        self.assertEqual(r["btns"], ["Load NVIDIA Nemotron Transcribe"], r)
        self.assertIn("stopped", r["cap"])
        self.assertIn("holds the box", r["box"])
        self.assertTrue(r["runDisabled"])
        self.assertIn("not serving", r["why"])

    def test_the_lane_card_is_quiet_while_it_serves_and_the_run_needs_audio(self):
        r = run(self, r"""
        __fetch = async url => url === '/api/transcribe'
          ? __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036,
                             host: '127.0.0.1', state: 'ready', available: true})
          : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
        showView('transcribe'); await __settle();
        report({cap: txt('tcr-cap'), box: txt('tcr-lane'), runDisabled: isOff('tcr-run'), why: txt('tcr-why'),
                langs: [...$('tcr-lang').options].map(o => o.value)});
        """)
        self.assertEqual(r["cap"], "ready")
        self.assertEqual(r["box"], "")
        self.assertTrue(r["runDisabled"])
        self.assertIn("Drop an audio file", r["why"])
        self.assertEqual(r["langs"][0], "")
        self.assertIn("fr", r["langs"])
        self.assertIn("en", r["langs"])

    def test_the_bay_in_now_opens_the_tab_once_the_lane_serves(self):
        r = run(self, r"""
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
        BAYS.get('qwen38-transcribe.service').root.click();
        report({view: activeView, act: BAYS.get('qwen38-transcribe.service').act.textContent});
        """)
        self.assertEqual(r, {"view": "transcribe", "act": "Open transcription"})

    LANE_UP = r"""
    __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
      : url === '/api/transcribe' && init && init.method === 'POST' ? (window.__sent = JSON.parse(init.body), __response(200, {text: 'bonjour le monde', usage: {total_tokens: 43}, seconds: 1.4}))
      : url === '/api/transcribe' ? __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036, host: '127.0.0.1', state: 'ready', available: true})
      : new Promise(() => {});
    feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
    showView('transcribe'); await __settle();
    window.FileReader = class { readAsDataURL(f){ this.result = f.dataUrl; queueMicrotask(() => this.onload && this.onload()); } };
    """

    def test_a_picked_file_is_sent_and_the_transcript_shown_with_copy_and_txt(self):
        r = run(self, self.LANE_UP + r"""
        trPickFiles([{name: 'meeting.wav', size: 100, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,' + btoa('RIFF....WAVE')}]);
        await __settle();
        $('tcr-lang').value = 'fr';
        await trRun(); await __settle();
        report({sent: window.__sent, screen: txt('tcr-screen'), time: txt('tcr-time'),
                copyHidden: $('tcr-copy').hidden, dlHidden: $('tcr-dl').hidden,
                curl: txt('tcr-curl'), info: txt('tcr-audio-info'), name: trDownloadName(), url: trDownloadUrl().slice(0, 30)});
        """)
        sent = r["sent"]
        self.assertEqual(sent["filename"], "meeting.wav")
        self.assertEqual(sent["language"], "fr")
        self.assertTrue(sent["audio"].startswith("data:audio/wav;base64,"))
        self.assertIn("csrf", sent)
        self.assertIn("bonjour le monde", r["screen"])
        self.assertEqual(r["time"], "1.4 s")
        self.assertFalse(r["copyHidden"])
        self.assertFalse(r["dlHidden"])
        self.assertIn("30036", r["curl"])
        self.assertIn("file=@'meeting.wav'", r["curl"])
        self.assertIn("language=fr", r["curl"])
        self.assertNotIn("api-key)", r["curl"].replace("head -1 ~/.config/qwen38/api-key", ""))  # the key is read, never printed
        self.assertIn("meeting.wav", r["info"])
        self.assertEqual(r["name"], "meeting.txt")
        self.assertTrue(r["url"].startswith("data:text/plain;charset=utf-8,"), r["url"])

    def test_a_file_the_lane_cannot_read_is_refused_before_it_is_sent(self):
        r = run(self, self.LANE_UP + r"""
        trPickFiles([{name: 'call.m4a', size: 100, type: 'audio/mp4', dataUrl: 'data:audio/mp4;base64,AAAA'}]);
        await __settle();
        report({toast: toastText(), audio: !!TRS.audio, sent: !!window.__sent, runDisabled: isOff('tcr-run')});
        """)
        self.assertIn("wav, mp3", r["toast"])
        self.assertFalse(r["audio"])
        self.assertFalse(r["sent"])
        self.assertTrue(r["runDisabled"])

    def test_a_file_past_the_cap_is_refused_with_the_number(self):
        r = run(self, self.LANE_UP + r"""
        trPickFiles([{name: 'long.wav', size: TR_MAX_AUDIO + 1, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]);
        await __settle();
        report({toast: toastText(), audio: !!TRS.audio, sent: !!window.__sent});
        """)
        self.assertIn("64", r["toast"])
        self.assertFalse(r["audio"])
        self.assertFalse(r["sent"])

    def test_a_busy_lane_is_said_and_a_refusal_is_shown(self):
        r = run(self, r"""
        __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/transcribe' && init && init.method === 'POST' ? __response(409, {error: 'this lane transcribes one file at a time'})
          : url === '/api/transcribe' ? __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036, host: '127.0.0.1', state: 'ready', available: true})
          : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
        showView('transcribe'); await __settle();
        window.FileReader = class { readAsDataURL(f){ this.result = f.dataUrl; queueMicrotask(() => this.onload && this.onload()); } };
        trPickFiles([{name: 'a.wav', size: 10, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]);
        await __settle();
        await trRun(); await __settle();
        report(toastText());
        """)
        self.assertIn("one file at a time", r)

    def test_a_busy_lane_disables_the_run_and_says_why(self):
        # GET /api/transcribe reports the lane's lock ("busy"), and a 409 sets it too: the run
        # button says someone else's file is being transcribed, until the next poll says the lane
        # is free again
        r = run(self, r"""
        __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/transcribe' && init && init.method === 'POST' ? __response(409, {error: 'this lane transcribes one file at a time'})
          : url === '/api/transcribe' ? __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036, host: '127.0.0.1', state: 'ready', available: true, busy: true})
          : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
        showView('transcribe'); await __settle();
        window.FileReader = class { readAsDataURL(f){ this.result = f.dataUrl; queueMicrotask(() => this.onload && this.onload()); } };
        trPickFiles([{name: 'a.wav', size: 10, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]);
        await __settle();
        const before = {busy: TRS.busy, why: txt('tcr-why'), runDisabled: isOff('tcr-run'), cap: txt('tcr-cap')};
        await trRun(); await __settle();
        report({before, busyAfter409: TRS.busy, why: txt('tcr-why'), runDisabled: isOff('tcr-run'), cap: txt('tcr-cap'), toast: toastText()});
        """)
        self.assertTrue(r["before"]["busy"], "the status route's busy never reached the page")
        self.assertIn("Someone else", r["before"]["why"])
        self.assertTrue(r["before"]["runDisabled"])
        self.assertEqual(r["before"]["cap"], "transcribing")
        self.assertTrue(r["busyAfter409"])
        self.assertIn("Someone else", r["why"])
        self.assertTrue(r["runDisabled"])
        self.assertEqual(r["cap"], "transcribing")
        self.assertIn("one file at a time", r["toast"])

    def test_a_lane_said_busy_is_read_again_until_it_is_free(self):
        # nothing read the lane's lock again after a 409: "Someone else's file is being transcribed" stayed for as long as
        # the view was open (found 2026-11-30, 20 s later in a browser, the server saying busy: false)
        r = run(self, r"""
        let busy = true, asked = 0;
        __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/transcribe' && init && init.method === 'POST' ? __response(409, {error: 'this lane transcribes one file at a time'})
          : url === '/api/transcribe' ? (asked++, __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036, host: '127.0.0.1', state: 'ready', available: true, busy}))
          : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
        showView('transcribe'); await __settle();
        window.FileReader = class { readAsDataURL(f){ this.result = f.dataUrl; queueMicrotask(() => this.onload && this.onload()); } };
        trPickFiles([{name: 'a.wav', size: 10, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]);
        await __settle();
        TRS.busy = false; trSync();          // the lane read free, then another file taken before this one is sent
        await trRun(); await __settle();
        const at409 = {busy: TRS.busy, disabled: isOff('tcr-run')};
        await __advance(7000); await __settle();
        const still = {busy: TRS.busy, disabled: isOff('tcr-run')};
        busy = false;
        await __advance(4000); await __settle();
        const free = {busy: TRS.busy, disabled: isOff('tcr-run'), why: txt('tcr-why')};
        // once it is free it is not read again, and neither is it from another view
        const n = asked; await __advance(30000); await __settle(); const idle = asked - n;
        busy = true; await trLane(); await __settle(); showView('now');
        await __advance(4000); await __settle(); const m = asked; await __advance(30000); await __settle();
        report({at409, still, free, idle, away: asked - m});
        """)
        self.assertEqual(r["at409"], {"busy": True, "disabled": True})
        self.assertEqual(r["still"], {"busy": True, "disabled": True})
        self.assertEqual((r["free"]["busy"], r["free"]["disabled"]), (False, False), r)
        self.assertEqual((r["idle"], r["away"]), (0, 0))

    def test_a_run_that_fails_gives_the_screen_back(self):
        # the screen kept "Transcribing…" for good after a refusal or an unreachable cockpit (found 2026-11-30)
        r = run(self, r"""
        let answer = () => __response(502, {error: 'the transcribe lane did not answer'});
        __fetch = async (url, init) => url === '/api/csrf' ? __response(200, {token: 't'})
          : url === '/api/transcribe' && init && init.method === 'POST' ? answer()
          : url === '/api/transcribe' ? __response(200, {unit: 'qwen38-transcribe.service', installed: true, port: 30036, host: '127.0.0.1', state: 'ready', available: true})
          : new Promise(() => {});
        feed({config: CONFIG, units: UNITS, lifecycle: life({'qwen38-transcribe.service': eng('ready', {target: 'transcribe'})})});
        showView('transcribe'); await __settle();
        window.FileReader = class { readAsDataURL(f){ this.result = f.dataUrl; queueMicrotask(() => this.onload && this.onload()); } };
        trPickFiles([{name: 'a.wav', size: 10, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]);
        await __settle();
        await trRun(); await __settle();
        const refused = {screen: txt('tcr-screen'), mode: $('tcr-screen').dataset.mode};
        answer = () => __response(200, {text: 'bonjour le monde', seconds: 1.4});
        await trRun(); await __settle();
        answer = () => { throw new Error('Failed to fetch'); };
        await trRun(); await __settle();
        const gone = {screen: txt('tcr-screen'), mode: $('tcr-screen').dataset.mode, time: txt('tcr-time'), copy: !$('tcr-copy').hidden};
        // a file picked while one is being transcribed clears the screen itself: the failure does not bring the old one back
        answer = () => { trPickFiles([{name: 'b.wav', size: 10, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]); return __response(502, {error: 'no'}); };
        await trRun(); await __settle();
        report({refused, gone, picked: txt('tcr-screen'), toast: toastText()});
        """)
        self.assertEqual((r["refused"]["mode"], "Transcribing" in r["refused"]["screen"]), ("empty", False), r["refused"])
        self.assertIn("Your transcript appears here", r["refused"]["screen"])
        self.assertEqual(r["gone"], {"screen": "bonjour le monde", "mode": "show", "time": "1.4 s", "copy": True})
        self.assertIn("Your transcript appears here", r["picked"])
        self.assertIn("could not reach", r["toast"])

    def test_a_file_known_by_its_extension_goes_with_a_type_the_server_takes(self):
        # accepted by its extension, sent with the browser's own type (empty becomes application/octet-stream): the server,
        # which reads the type alone, refused it with HTTP 400 (found 2026-11-30)
        r = run(self, self.LANE_UP + r"""
        const out = [];
        for (const [name, type] of [['meeting.wav', ''], ['meeting.wav', 'audio/vnd.wave'], ['call.MP3', 'audio/x-mp3'], ['a.flac', ''],
                                    ['take.wav', 'audio/x-wav'], ['song.mp3', 'audio/mpeg'], ['voice', 'audio/flac']]){
          trPickFiles([{name, size: 10, type, dataUrl: `data:${type || 'application/octet-stream'};base64,UklGRg==`}]);
          await __settle();
          out.push(TRS.audio && [TRS.audio.type, TRS.audio.dataUrl]);
        }
        // a playlist's type holds "audio/mpeg" in its own name: it is no sound file, and the server refuses it
        trPickFiles([{name: 'list.m3u', size: 10, type: 'audio/mpegurl', dataUrl: 'data:audio/mpegurl;base64,AAAA'}]);
        await __settle();
        report({out, playlist: !!TRS.audio});
        """)
        want = ["audio/wav", "audio/wav", "audio/mpeg", "audio/flac", "audio/x-wav", "audio/mpeg", "audio/flac"]
        self.assertEqual(r["out"], [[m, f"data:{m};base64,UklGRg=="] for m in want])
        self.assertFalse(r["playlist"])

    def test_every_type_the_page_sends_is_one_the_server_takes(self):
        cockpit = (pagejs.DASH / "cockpit.py").read_text()
        server = set(re.findall(r'"([a-z]+/[a-z0-9.-]+)"', re.search(r"TRANSCRIBE_MIME_OK = frozenset\(\((.*?)\)\)", cockpit, re.S).group(1)))
        self.assertGreaterEqual(server, {"audio/wav", "audio/mpeg", "audio/flac"})
        r = run(self, "report({ok: %s.filter(t => TR_MIME_OK.test(t)), ext: Object.values(TR_EXT_MIME)});"
                % json.dumps(sorted(server) + ["audio/vnd.wave", "audio/mpegurl", "audio/wavelet", "audio/ogg", "audio/webm", "x-audio/wav"]))
        self.assertEqual(set(r["ok"]), server)
        self.assertLessEqual(set(r["ext"]), server)

    def test_the_copy_button_copies_the_transcript(self):
        r = run(self, self.LANE_UP + r"""
        trPickFiles([{name: 'a.wav', size: 10, type: 'audio/wav', dataUrl: 'data:audio/wav;base64,AAAA'}]);
        await __settle();
        await trRun(); await __settle();
        $('tcr-copy').click(); await __settle();
        report(toastText());
        """)
        self.assertIn("Copied", r)

    def test_the_micro_button_is_disabled_with_the_reason_outside_a_secure_context(self):
        r = run(self, r"""
        window.isSecureContext = false;
        trSyncMic();
        report({ok: trMicState().ok, disabled: $('tcr-rec').disabled, title: $('tcr-rec').title,
                note: txt('tcr-rec-note'), hidden: $('tcr-rec-note').hidden});
        """)
        self.assertFalse(r["ok"])
        self.assertTrue(r["disabled"])
        self.assertIn("secure context", r["title"])
        self.assertIn("HTTPS", r["note"])
        self.assertFalse(r["hidden"])

    def test_the_microphones_advice_is_one_that_works(self):
        # it said to open https://<host>:30090, where nothing speaks TLS, or http://localhost:30090, which a cockpit bound
        # to the tailnet's address does not answer (found 2026-11-30): a tunnel brings the page to localhost from anywhere
        r = run(self, r"""
        window.isSecureContext = false; trSyncMic();
        const far = txt('tcr-rec-note');
        location.hostname = 'box.example'; location.port = ''; trSyncMic();
        report({far, plain: txt('tcr-rec-note')});
        """, opts={"location": {"hostname": "100.101.102.103", "port": "30090", "host": "100.101.102.103:30090"}})
        self.assertNotIn("https://", r["far"])
        # Alzeo Live's guide first: it knows the way that works from this device, a phone's included (v1.79.0)
        self.assertIn("Open Alzeo Live", r["far"])
        self.assertIn("ssh -N -L 30090:100.101.102.103:30090 100.101.102.103", r["far"])
        self.assertIn("http://localhost:30090", r["far"])
        self.assertIn("ssh -N -L 8090:box.example:80 box.example", r["plain"])     # no port in the address is 80
        self.assertIn("http://localhost:8090", r["plain"])

    def test_the_micro_button_is_disabled_when_the_browser_has_no_getusermedia(self):
        r = run(self, r"""
        report({ok: trMicState().ok, why: trMicState().why, disabled: $('tcr-rec').disabled});
        """)
        self.assertFalse(r["ok"])          # fakedom's navigator has no mediaDevices
        self.assertIn("getUserMedia", r["why"])
        self.assertTrue(r["disabled"])

    def test_a_recording_is_encoded_as_wav_in_the_browser(self):
        r = run(self, r"""
        // the wav encoder alone: a RIFF/WAVE header, PCM16 mono, the samples clamped and scaled
        const pcm = new Float32Array([0, 0.5, -0.5, 1, -1, 2]);
        const wav = trEncodeWav(pcm, 16000);
        const v = new DataView(wav.buffer);
        const str = (o, n) => String.fromCharCode(...wav.slice(o, o + n));
        const b64 = trBytesToB64(wav);
        report({riff: str(0, 4), wave: str(8, 4), fmt: str(12, 4), data: str(36, 4),
                channels: v.getUint16(22, true), rate: v.getUint32(24, true), bits: v.getUint16(34, true),
                bytes: v.getUint32(40, true), s0: v.getInt16(44, true), s1: v.getInt16(46, true),
                s2: v.getInt16(48, true), s3: v.getInt16(50, true), s4: v.getInt16(52, true), s5: v.getInt16(54, true),
                b64: b64, decoded: atob(b64).slice(0, 4)});
        """)
        self.assertEqual((r["riff"], r["wave"], r["fmt"], r["data"]), ("RIFF", "WAVE", "fmt ", "data"))
        self.assertEqual((r["channels"], r["rate"], r["bits"], r["bytes"]), (1, 16000, 16, 12))
        self.assertEqual([r["s0"], r["s1"], r["s2"], r["s3"], r["s4"], r["s5"]],
                         [0, 16383, -16384, 32767, -32768, 32767])   # setInt16 truncates; 2 clamps to 1
        self.assertEqual(r["decoded"], "RIFF")

    def test_the_decode_context_is_closed_after_each_recording(self):
        # Chrome caps the open AudioContexts (about 6): each recording's decode context must be
        # closed, on success as on failure, or a few recordings later the creation throws
        r = run(self, self.LANE_UP + r"""
        let closed = 0, fail = false;
        window.AudioContext = class {
          decodeAudioData(buf){ return fail ? Promise.reject(new Error('undecodable'))
                                            : Promise.resolve({duration: 1, sampleRate: 48000}); }
          close(){ closed++; return Promise.resolve(); }
        };
        window.MediaRecorder = class { constructor(s){ this.mimeType = 'audio/webm'; } start(){} stop(){ this.onstop(); } };
        navigator.mediaDevices = {getUserMedia: async () => ({getTracks: () => [{stop(){}}]})};
        window.Blob = class { arrayBuffer(){ return Promise.resolve(new Uint8Array([1, 2, 3, 4]).buffer); } };
        window.OfflineAudioContext = class {
          createBufferSource(){ return {connect(){}, start(){}}; }
          startRendering(){ return Promise.resolve({getChannelData: () => new Float32Array(16).fill(0.1)}); }
        };
        await trRecordStart(); await __settle();
        $('tcr-rec-stop').click(); await __settle(); await __advance(50);
        const afterOk = closed;
        fail = true;
        await trRecordStart(); await __settle();
        $('tcr-rec-stop').click(); await __settle(); await __advance(50);
        report({afterOk, afterFail: closed, audio: !!TRS.audio, toast: toastText()});
        """)
        self.assertEqual(r["afterOk"], 1, "the AudioContext was not closed after a recording")
        self.assertEqual(r["afterFail"], 2, "the AudioContext was not closed after a failed decode")
        self.assertTrue(r["audio"])
        self.assertIn("could not be encoded", r["toast"])

    def test_one_microphone_is_open_whatever_is_clicked_while_the_browser_asks(self):
        # the browser's question stays open as long as a person takes to answer it, and may never be answered (MDN, getUserMedia),
        # so a click asks again. Each click opened a microphone, Stop closed the last one only (a real Chrome, 2026-11-30:
        # record-check.mjs)
        r = run(self, self.LANE_UP + r"""
        let asked = 0, open = 0; const questions = [];
        const mic = () => { open++; return {getTracks: () => [{stop(){ open--; }}]}; };
        navigator.mediaDevices = {getUserMedia: () => { asked++;
          return new Promise((yes, no) => questions.push({allow: () => yes(mic()), refuse: () => no(new Error('denied'))})); }};
        const recorder = class { constructor(){ this.mimeType = 'audio/webm'; } start(){} stop(){ this.onstop(); } };
        window.MediaRecorder = recorder;
        window.Blob = class { arrayBuffer(){ return Promise.resolve(new Uint8Array([1, 2, 3, 4]).buffer); } };
        window.AudioContext = class { decodeAudioData(){ return Promise.resolve({duration: 1, sampleRate: 48000}); } close(){ return Promise.resolve(); } };
        window.OfflineAudioContext = class { createBufferSource(){ return {connect(){}, start(){}}; }
          startRendering(){ return Promise.resolve({getChannelData: () => new Float32Array(16)}); } };
        const note = () => $('tcr-rec-note').hidden ? '' : $('tcr-rec-note').textContent;
        const last = () => questions[questions.length - 1];
        const stop = async () => { $('tcr-rec-stop').click(); await __settle(); await __advance(50); };
        const said = word => (toastText() || '').split(word).length - 1;        // the toasts still on the screen, all of them
        const start = async () => { trRecordStart(); await __settle(); return last(); };
        const out = {}; trSyncMic();
        await start(); out.first = [asked, $('tcr-rec').disabled, note()];
        await __advance(300); await start(); out.again = asked;
        await __advance(700); out.waiting = note();
        questions[0].allow(); await __settle(); out.recording = [open, !!TRS.recording, note().slice(0, 10)];     // the first given records
        out.buttons = [$('tcr-rec').disabled, $('tcr-rec-stop').hidden];
        last().allow(); await __settle(); out.other = [open, !!TRS.recording];                                  // the other is closed as it comes
        await start(); out.whileRecording = asked;
        await stop(); out.stopped = open;
        // questions nobody answered: one is answered late while another records, one after Stop, and neither opens anything
        const lost = await start(), later = await start();
        (await start()).allow(); await __settle(); await __advance(900); out.unanswered = [open, !!TRS.recording, note().slice(0, 10)];
        lost.allow(); await __settle(); out.late = [open, !!TRS.recording];
        await stop(); later.allow(); await __settle(); out.afterStop = [open, !!TRS.recording, $('tcr-rec-stop').hidden];
        // refused: said at once, the other question still stands and its microphone records
        const no = await start(), yes = await start(); no.refuse(); await __settle(); out.refused = said('The microphone was refused: denied');
        yes.allow(); await __settle(); out.other_stands = [open, !!TRS.recording];
        await stop(); out.stoppedAgain = open;
        // refused alone: the button is offered again, with nothing of the question left
        const alone = await start(); await __advance(700); alone.refuse(); await __settle();
        out.alone = [!$('tcr-rec').disabled, note(), $('tcr-rec-stop').hidden, open];
        (await start()).refuse(); await __settle(); await __advance(700); out.quick = note();       // answered: no hint comes after
        // a refusal that comes once another click's microphone records says nothing
        const mute = await start(); (await start()).allow(); await __settle(); const before = said('refused'); mute.refuse(); await __settle();
        out.mute = [said('refused') - before, open, !!TRS.recording]; await stop();
        // a recorder that does not start gives back the microphone it was handed, and is not a refusal
        window.MediaRecorder = class { constructor(){ throw new Error('no codec'); } };
        (await start()).allow(); await __settle();
        out.unstarted = [open, !!TRS.recording, !$('tcr-rec').disabled, $('tcr-rec-stop').hidden, said('The recording could not start: no codec'), said('refused: no codec')];
        // ... and leaves the other click's question as it stands: its microphone records, its refusal is said
        const broken = await start(), next = await start(), third = await start(); broken.allow(); await __settle();
        window.MediaRecorder = recorder; next.allow(); await __settle(); out.after_unstarted = [open, !!TRS.recording];
        third.refuse(); await stop();
        window.MediaRecorder = class { constructor(){ throw new Error('no codec'); } };
        const b2 = await start(), r2 = await start(); b2.allow(); await __settle();
        // an error stays until it is closed, four of them at most on the screen: counted from none
        clear($('toasts')); const b4 = said('refused: denied'); r2.refuse(); await __settle();
        out.said_after = said('refused: denied') - b4;
        report(out);
        """)
        self.assertEqual([1, True], r["after_unstarted"], "a recorder that fails to start ended the other click's question")
        self.assertEqual(1, r["said_after"])
        self.assertEqual([1, False, ""], r["first"], "a click locks the button, or says what it does not know yet")
        self.assertEqual(2, r["again"], "a click while the browser asks does not ask again")
        self.assertIn("if your browser asks for it, answer its question", r["waiting"])
        self.assertEqual([1, True, "Recording."], r["recording"], "the microphone the person allowed was thrown away")
        self.assertEqual([True, False], r["buttons"])
        self.assertEqual([1, True], r["other"], "a microphone asked for by another click stays open")
        self.assertEqual(2, r["whileRecording"])
        self.assertEqual(0, r["stopped"])
        self.assertEqual([1, True, "Recording."], r["unanswered"], "the hint of a lost question covers the recording's note")
        self.assertEqual([1, True], r["late"])
        self.assertEqual([0, False, True], r["afterStop"], "a question answered after Stop opened a microphone nobody sees")
        self.assertEqual(1, r["refused"])
        self.assertEqual([1, True], r["other_stands"], "one refusal ended the question the person then allowed")
        self.assertEqual(0, r["stoppedAgain"])
        self.assertEqual([True, "", True, 0], r["alone"])
        self.assertEqual("", r["quick"])
        self.assertEqual([0, 1, True], r["mute"])
        self.assertEqual([0, False, True, True, 1, 0], r["unstarted"])

    MIC = r"""
        let open = 0; const questions = [], tracks = [];
        const mic = () => { open++; const t = {stop(){ open--; }}; tracks.push(t); return {getTracks: () => [t]}; };
        navigator.mediaDevices = {getUserMedia: () => new Promise((yes, no) => questions.push({allow: () => yes(mic()), refuse: () => no(new Error('denied'))}))};
        window.MediaRecorder = class { constructor(){ this.mimeType = 'audio/webm'; } start(){} stop(){ this.onstop(); } };
        window.Blob = class { arrayBuffer(){ return Promise.resolve(new Uint8Array([1, 2, 3, 4]).buffer); } };
        let decoded = null;
        window.AudioContext = class { decodeAudioData(){ return new Promise(r => { decoded = () => r({duration: 1, sampleRate: 48000}); }); } close(){ return Promise.resolve(); } };
        window.OfflineAudioContext = class { createBufferSource(){ return {connect(){}, start(){}}; }
          startRendering(){ return Promise.resolve({getChannelData: () => new Float32Array(16)}); } };
        window.FileReader = class { readAsDataURL(){ this.result = 'data:audio/wav;base64,AAAA'; setTimeout(() => this.onload(), 10); } };
        const pick = async (name, wait = true) => { trPickFiles([{name, size: 10, type: 'audio/wav'}]); if (wait){ await __advance(20); await __settle(); } };
        const ask = async () => { trRecordStart(); await __settle(); return questions[questions.length - 1]; };
        const stop = async () => { $('tcr-rec-stop').click(); await __settle(); await __advance(50); await __settle(); };
        const held = () => TRS.audio && TRS.audio.name.replace(/-\d.*/, '');
        trSyncMic(); showView('transcribe');
    """

    def test_a_microphone_given_once_it_is_not_wanted_any_more_is_closed(self):
        # asked for, then a file was chosen, the view left or the page reset: given after that, it recorded over the file, or
        # on a view where nothing shows that it records
        r = run(self, self.LANE_UP + self.MIC + r"""
        const out = {};
        for (const [k, meanwhile] of [['file', () => pick('a.wav')], ['view', async () => { showView('now'); }], ['reset', async () => { $('tcr-reset').click(); }]]){
          showView('transcribe'); const q = await ask(); await __advance(700); await meanwhile(); await __settle();
          const note = $('tcr-rec-note').hidden; q.allow(); await __settle();
          out[k] = [open, !!TRS.recording, held(), note, $('tcr-rec').disabled];
        }
        showView('transcribe'); (await ask()).allow(); await __settle(); showView('now'); await __settle();
        out.recordingGoesOn = [open, !!TRS.recording]; showView('transcribe'); await stop(); decoded(); await __settle();
        out.kept = [open, held()];
        report(out);
        """)
        self.assertEqual(r["file"], [0, False, "a.wav", True, False])
        self.assertEqual(r["view"], [0, False, "a.wav", True, False])
        self.assertEqual(r["reset"], [0, False, None, True, False])
        self.assertEqual(r["recordingGoesOn"], [1, True], "leaving the view does not cut a recording that runs")
        self.assertEqual(r["kept"], [0, "recording"])

    def test_a_microphone_that_stops_by_itself_ends_its_recording_and_what_it_recorded_is_kept(self):
        r = run(self, self.LANE_UP + self.MIC + r"""
        (await ask()).allow(); await __settle(); const was = !!TRS.recording;
        tracks[0].onended(); await __settle(); await __advance(50);
        const ended = [!!TRS.recording, $('tcr-rec-stop').hidden, $('tcr-rec').disabled]; decoded(); await __settle();
        const said = toastText();
        // the end of an earlier microphone stops nothing that records now
        (await ask()).allow(); await __settle(); tracks[0].onended(); await __settle();
        report({was, ended, held: held(), said, now: !!TRS.recording});
        """)
        self.assertTrue(r["was"])
        self.assertEqual(r["ended"], [False, True, False])
        self.assertEqual(r["held"], "recording")
        self.assertIn("The microphone stopped by itself", r["said"])
        self.assertTrue(r["now"])

    def test_a_file_refused_is_the_last_one_asked_for_too(self):
        # what was on its way came in the place of a file refused, and a microphone asked for recorded (review of v1.60.0)
        r = run(self, self.LANE_UP + self.MIC + r"""
        const out = [];
        for (const bad of [{name: 'call.m4a', size: 10, type: 'audio/mp4'}, {name: 'long.wav', size: TR_MAX_AUDIO + 1, type: 'audio/wav'}]){
          await pick('slow.wav', false); trPickFiles([bad]); await __advance(50); await __settle(); out.push(held());
          const q = await ask(); trPickFiles([bad]); q.allow(); await __settle(); out.push([open, !!TRS.recording]);
        }
        report(out);
        """)
        self.assertEqual(r, [None, [0, False], None, [0, False]])

    def test_the_audio_in_hand_is_the_last_one_asked_for(self):
        # a long recording still being encoded took the place of the file chosen, or of the recording made, since
        r = run(self, self.LANE_UP + self.MIC + r"""
        const out = {};
        (await ask()).allow(); await __settle(); await stop(); const first = decoded;
        await pick('b.wav'); out.chosen = held(); first(); await __settle(); out.after = [held(), toastText()];
        (await ask()).allow(); await __settle(); await stop(); const one = decoded;
        (await ask()).allow(); await __settle(); await stop(); const two = decoded;
        two(); await __settle(); const mine = TRS.audio; one(); await __settle(); out.twice = TRS.audio === mine;
        (await ask()).allow(); await __settle(); await stop(); const late = decoded; $('tcr-reset').click(); late(); await __settle(); out.reset = held();
        pick('slow.wav', false); await pick('fast.wav'); out.files = held();
        pick('read.wav', false); $('tcr-reset').click(); await __advance(20); await __settle(); out.unread = held();
        report(out);
        """)
        self.assertEqual(r["chosen"], "b.wav")
        self.assertEqual(r["after"][0], "b.wav")
        self.assertIn("That recording was not kept", r["after"][1])
        self.assertTrue(r["twice"])
        self.assertIsNone(r["reset"])
        self.assertEqual(r["files"], "fast.wav")
        self.assertIsNone(r["unread"], "a file still being read came back after a Reset")

    def test_the_same_words_are_said_once_while_they_are_on_the_screen(self):
        r = run(self, self.LANE_UP + self.MIC + r"""
        const a = await ask(), b = await ask(), c = await ask(); a.refuse(); b.refuse(); c.refuse(); await __settle();
        const three = $('toasts').children.length;
        toast('one thing', 'warn'); toast('another', 'warn'); toast('one thing', 'warn'); toast('one thing', 'ok');
        report({three, all: [...$('toasts').children].map(t => t.firstChild.textContent || t.textContent)});
        """)
        self.assertEqual(r["three"], 1, "three refusals of one microphone")
        self.assertEqual(r["all"], ["The microphone was refused: denied", "another", "one thing", "one thing"])

    def test_the_transcript_screen_is_a_region_said_in_one_line_and_the_dead_field_is_gone(self):
        # a transcript can take minutes: it was a live region, which read the whole transcript at once; it is a named
        # region now, focused as the run starts, and one line says it is ready (accessibility audit, 2026-12-07,
        # test_a11y_page.py). TRS.watching (never read nor written) is gone
        r = run(self, r"""
        report({role: $('tcr-screen').getAttribute('role'), live: $('tcr-screen').getAttribute('aria-live'),
                name: $('tcr-screen').getAttribute('aria-label'), watching: 'watching' in TRS});
        """)
        self.assertEqual((r["role"], r["live"], r["name"]), ("region", None, "Transcript"))
        self.assertFalse(r["watching"], "TRS.watching is still declared, never used")

    def test_the_whole_record_flow_ends_in_a_wav_file_ready_to_send(self):
        r = run(self, self.LANE_UP + r"""
        // the browser's own pieces, faked: getUserMedia, MediaRecorder (webm, what Chrome gives),
        // the decode, the resample to 16 kHz mono, the wav encode
        const stream = {getTracks: () => [{stop(){}}]};
        navigator.mediaDevices = {getUserMedia: async () => stream};
        window.MediaRecorder = class {
          constructor(s){ this.mimeType = 'audio/webm'; this._chunks = []; }
          start(){ this.ondataavailable({data: {size: 4}}); }
          stop(){ this.onstop(); }
        };
        window.Blob = class { constructor(parts){ this.parts = parts; this.size = 4; }
          arrayBuffer(){ return Promise.resolve(new Uint8Array([1, 2, 3, 4]).buffer); } };
        window.AudioContext = class { decodeAudioData(buf){ return Promise.resolve({duration: 2.5, sampleRate: 48000}); }
          close(){ return Promise.resolve(); } };
        window.OfflineAudioContext = class {
          constructor(ch, len, rate){ this.len = len; }
          createBufferSource(){ return {connect(){}, start(){}}; }
          startRendering(){ const pcm = new Float32Array(this.len).fill(0.25);
            return Promise.resolve({getChannelData: () => pcm}); }
        };
        trSyncMic();
        await trRecordStart(); await __settle();
        const recOn = !!TRS.recording;
        $('tcr-rec-stop').click();
        await __settle(); await __advance(50);
        const audio = TRS.audio;
        await trRun(); await __settle();
        const sent = window.__sent || {};
        report({recOn, stopShown: !$('tcr-rec-stop').hidden, audio: !!audio,
                type: audio && audio.type, name: audio && audio.name, dur: audio && audio.duration,
                head: audio && atob(audio.dataUrl.split(',')[1]).slice(0, 4),
                sentAudio: String(sent.audio || '').slice(0, 30), sentName: sent.filename || null,
                sentLang: sent.language, sentLen: String(sent.audio || '').length});
        """)
        self.assertTrue(r["recOn"])
        self.assertTrue(r["audio"])
        self.assertEqual(r["type"], "audio/wav")
        self.assertTrue(r["name"].endswith(".wav"))
        self.assertEqual(r["dur"], 2.5)
        self.assertEqual(r["head"], "RIFF")
        self.assertTrue(r["sentAudio"].startswith("data:audio/wav;base64,"))
        self.assertTrue(r["sentName"].endswith(".wav"))
        self.assertGreater(r["sentLen"], 100000)      # the whole WAV went out, not a stub


class TheLoadKnowsTheRoom(unittest.TestCase):
    """v1.70.2: a lane that would not fit once the serving lane stops is refused before any
    step runs, with the numbers and what holds the memory, and the lane that serves keeps serving; one that would start
    with a smaller pool says so in the Load's window; a lane the cockpit has no verdict for loads as before."""

    def page(self, target, unit, verdict):
        return run(self, r"""
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units['qwen38-sglang.service'] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-mistral-5-nano.service'] = {active: 'active', enabled: 'enabled'};
        const now = Date.now() / 1000, args = %s;
        const room = {serving: 'qwen38-mistral-5-nano.service', avail_mib: 16384, holders: ['python3 25.0 GiB'], units: {}};
        if (args.v) room.units[args.unit] = args.v;
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               lifecycle: {data: life({'qwen38-mistral-5-nano.service': eng('ready', {target: 'mistral-5-nano'}),
                                       'qwen38-sglang.service': eng('stopped', {target: 'stock'})}), ts: now},
               room: {data: room, ts: now}});
        showView('lanes');
        askJourney(args.target);
        report({open: !$('scrim').hidden, toast: toastText(), warns: txt('sh-warns') || '',
                label: laneLabel('qwen38-mistral-5-nano.service'), name: TARGET_NAME[args.target],
                steps: [...$('sh-journey').children].map(li => li.textContent)});
        """ % json.dumps({"target": target, "unit": unit, "v": verdict}))

    def test_a_lane_that_does_not_fit_is_refused_before_anything_stops(self):
        r = self.page("qwen4-35b-fp8", "qwen38-qwen4-35b-fp8.service",
                      {"fits": False, "verdict": "no", "free_after_mib": 40960, "short_mib": 11264, "need_mib": 47848,
                       "min_need_mib": None})
        self.assertFalse(r["open"], "no step offered: nothing stops")
        self.assertIn(f"{r['name']} needs 46.8 GiB of memory at its lowest point and 4 GiB beside it", r["toast"])
        self.assertIn(f"would have 40.0 GiB once {r['label']} stops: 11.0 GiB short.", r["toast"])
        self.assertIn("The largest other holders: python3 25.0 GiB.", r["toast"])
        self.assertIn(f"{r['label']} keeps serving.", r["toast"])

    def test_a_lane_beside_that_the_load_stops_is_not_named_as_one_to_close(self):
        """DeepSeek V4.1 takes the box alone: its Load stops the OCR lane first and counts its memory as back, and the refusal
        named it still. Closed by hand, it changed nothing (review of v1.71.0)."""
        r = run(self, r"""
        F.room = {holders: ['the OvisOCR3 lane 12.7 GiB', 'python3 9.0 GiB'], units: {},
                  others: [{name: 'the OvisOCR3 lane', mib: 13005, gpu: false, unit: 'qwen38-ocr.service'}, {name: 'python3', mib: 9216, gpu: false}]};
        const stop = u => ({name: 'unit', params: {verb: 'stop', unit: u}});
        report({stops: roomHolders([stop('qwen38-ocr.service')]), keeps: roomHolders([stop('qwen38-sglang.service')]), none: roomHolders(),
                nano: nanoRoomSaid('Maximum', {need: 100000, keep: 4096, short: 5000, free: 99096, steps: [stop('qwen38-ocr.service')]})});
        """)
        self.assertEqual(r["stops"], " The largest other holders: python3 9.0 GiB.")
        self.assertEqual(r["keeps"], " The largest other holders: the OvisOCR3 lane 12.7 GiB, python3 9.0 GiB.")
        self.assertEqual(r["none"], r["keeps"])
        self.assertNotIn("OvisOCR3", r["nano"])

    def test_a_lane_a_few_mib_short_says_numbers_that_add_up(self):
        """DeepSeek V4.1, 15 MiB short of its own gate on the reference box (2026-12-24): "116.0 GiB needed, would have
        116.0, 0.0 GiB short". What is needed rounds up, what there is rounds down."""
        r = self.page("deepseek-v41", "qwen38-deepseek-v41.service",
                      {"fits": False, "verdict": "no", "free_after_mib": 118769, "short_mib": 15, "need_mib": 114688,
                       "min_need_mib": None})
        self.assertIn(f"{r['name']} needs 112.0 GiB of memory at its lowest point and 4 GiB beside it", r["toast"])
        self.assertIn(f"would have 115.9 GiB once {r['label']} stops: 0.1 GiB short.", r["toast"])

    def test_a_lane_that_starts_smaller_says_so_in_its_load(self):
        r = self.page("stock", "qwen38-sglang.service",
                      {"fits": True, "verdict": "smaller", "free_after_mib": 71680, "short_mib": 30720,
                       "need_mib": 100352, "min_need_mib": 60000})
        self.assertTrue(r["open"], r)
        self.assertIn("starts with a smaller pool: the box would have 70.0 GiB, 30.0 GiB less than its full size takes", r["warns"])
        self.assertTrue(r["steps"], r)

    def test_a_lane_whose_minimum_is_not_measured_is_warned_of_and_loads(self):
        r = self.page("stock", "qwen38-sglang.service",
                      {"fits": True, "verdict": "warn", "free_after_mib": 71680, "short_mib": 32666, "need_mib": 100250,
                       "min_need_mib": None, "kind": "adaptive"})
        self.assertTrue(r["open"], "never refused")
        self.assertIn("takes 97.9 GiB from an empty box, and the box would have 70.0 GiB: it starts with a smaller pool, "
                      "and other programs' memory may go to swap", r["warns"])
        self.assertIn("The largest other holders: python3 25.0 GiB.", r["warns"])

    def test_the_nanos_window_opens_and_weighs_each_budget_before_the_load(self):
        """The Nano is refused under its share, its measured extra and 4 GiB beside it, and its Load window is where a
        smaller budget is chosen: refused before it opened, by the budget its unit has now, it said to choose a smaller
        budget that could not be chosen. The window opens, each budget says whether it fits now, and Load is refused for
        one that does not, before anything stops."""
        r = run(self, r"""
        const unit = MISTRAL_5_NANO_UNIT, target = 'mistral-5-nano';
        const nano = {window:'512k', budget:'dedicated', windows:{
          '512k':{tokens:524288, memory:{compact:0.635, shared:0.74, dedicated:0.82}, compaction:400000}}};
        const units = JSON.parse(JSON.stringify(UNITS));
        units.units[unit] = {active: 'inactive', enabled: 'disabled'};
        units.units['qwen38-sglang.service'] = {active: 'active', enabled: 'enabled'};
        const now = Date.now() / 1000;
        // 100 GiB once the 27B stops: Maximum (0.82, 99.7 GiB) and its 4 GiB of extra and 4 beside it does not fit
        const room = {serving: 'qwen38-sglang.service', avail_mib: 4096, holders: ['python3 15.0 GiB'], mem_total_mib: 124546,
                      keep_mib: 4096, units: {[unit]: {fits: false, verdict: 'no', free_after_mib: 102400, short_mib: 7920,
                                                       need_mib: 106224, kind: 'share', share: 0.82, extra_mib: 4096}}};
        apply({config: {data: CONFIG, ts: now}, units: {data: units, ts: now},
               lifecycle: {data: life({[unit]: eng('stopped', {target, nano}), 'qwen38-sglang.service': eng('ready', {target: 'stock'})}), ts: now},
               room: {data: room, ts: now}});
        F.machine = {mem: {MemTotal: 127535268 * 1024}};
        showView('lanes');
        askJourney(target);
        const read = () => ({choices: Array.from($('sh-nano-budget').options, o => o.textContent), memory: txt('sh-nano-memory'),
                             go: $('sh-go').disabled, status: txt('sh-status')});
        const opened = !$('scrim').hidden, toast0 = toastText(), maxi = read();
        $('sh-nano-budget').value = 'shared'; $('sh-nano').onchange();
        const bal = read();
        report({opened, toast0, maxi, bal, label: laneLabel('qwen38-sglang.service')});
        """)
        self.assertTrue(r["opened"], r["toast0"])
        self.assertNotIn("short", r["toast0"])
        self.assertEqual(r["maxi"]["choices"], ["Compact · 77.2 GiB", "Balanced · 90.0 GiB", "Maximum · 99.7 GiB · does not fit now"])
        self.assertIn(f"Maximum needs 103.8 GiB and 4.0 GiB beside it, and the box would have 100.0 GiB once {r['label']} "
                      "stops: 7.8 GiB short. The largest other holders: python3 15.0 GiB. Choose a smaller budget, or close "
                      "what is not needed.", r["maxi"]["memory"])
        self.assertTrue(r["maxi"]["go"], "Load refused for a budget that does not fit")
        self.assertIn("Too little memory for Maximum now", r["maxi"]["status"])
        self.assertFalse(r["bal"]["go"], "a budget that fits loads")
        self.assertNotIn("short", r["bal"]["memory"])
        self.assertNotIn("Too little memory", r["bal"]["status"])

    def test_a_lane_that_fits_or_has_no_verdict_loads_as_before(self):
        for v in ({"fits": True, "verdict": "fits", "free_after_mib": 116736, "short_mib": 0, "need_mib": 47848,
                   "min_need_mib": None}, None):
            with self.subTest(verdict=v and v["verdict"]):
                r = self.page("qwen4-35b-fp8", "qwen38-qwen4-35b-fp8.service", v)
                self.assertTrue(r["open"], r)
                self.assertNotIn("smaller pool", r["warns"])
                self.assertNotIn("short.", r["toast"])


if __name__ == "__main__":
    unittest.main()

"""Exercise Recipes in the real page scripts with profiles from the repository."""
import importlib.util
import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import pagejs  # noqa: E402
import recipes  # noqa: E402


class PlannerView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("planner_boxmem", REPO / "lanes/boxmem.py")
        policy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(policy)
        targets = {size: [rid for rid in recipes.BUILTIN_IDS if policy.target_fits(rid, size)]
                   for size in ("64", "128")}
        profiles = recipes.plans(recipes.parse_assignments((REPO / "install.sh").read_text()),
                                 recipes.load_templates(REPO), targets, {}, None)
        cls.setup = "const source = " + json.dumps(profiles) + ";\n" + r"""
        const path = '/api/recipes/plans';
        const snapshot = (memory_gb = 128, profiles = source) => ({profiles, memory_gb, inventory_at: null});
        const respond = body => { __fetch = async url => url.startsWith(path)
          ? __response(200, body) : new Promise(() => {}); };
        const open = async body => { respond(body); showView('recipes'); await __settle(); };
        const pick = (k, v) => { const field = $('rv-' + k); field.value = v; field.dispatchEvent({type:'change'}); };
        const selection = () => JSON.parse($('rv-json').textContent);
        const paste = s => { $('rv-paste').value = s; $('rv-open').click(); return $('rv-message').textContent; };
        """

    def test_all_reference_profiles_can_round_trip_locally(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot(64));
        const first = selection();
        const results = [];
        for (const row of source){
          const msg = paste(JSON.stringify(row.selection));
          const value = selection();
          results.push([msg.includes('opened'), Object.keys(value).length,
            Object.entries(value).every(([k,v]) => row.selection[k] === v),
            $('rv-capacity').textContent === String(row.preview.requests)]);
        }
        report({first, results, requests: __fetches.map(x => x.url).filter(u => u.startsWith(path))});
        """)
        self.assertEqual(r["first"]["memory_gb"], 64)
        self.assertEqual(r["first"]["profile"], "native")
        self.assertEqual(r["results"], [[True, 5, True, True]] * 25)
        self.assertEqual(r["requests"], ["/api/recipes/plans"])

    def test_flash_token_map_depends_on_the_launcher_and_file(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        const results = [];
        for (const row of source){
          paste(JSON.stringify(row.selection));
          const items = [...$('rv-settings').children].map(el => el.textContent);
          const i = items.indexOf('Draft token map');
          results.push([row.selection.id, row.selection.profile, i < 0 ? null : items[i+1]]);
        }
        report(results);
        """)
        self.assertEqual(len(r), 25)
        for ref, mode, label in r:
            with self.subTest(key=(ref, mode)):
                if ref.startswith('flash') and mode != 'throughput':
                    self.assertEqual(label, 'Used when available')
                else:
                    self.assertIsNone(label)

    def test_profiles_reset_on_a_change_of_target(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot(null));
        const unknown = $('rv-note').textContent;
        pick('lane','flash'); pick('model','flash-nvda'); pick('mode','throughput');
        const flash = [selection(), $('rv-draft').textContent, $('rv-capacity').textContent];
        pick('size','64');
        report({flash, unknown, small:selection(), draft:$('rv-draft').textContent,
          count:$('rv-capacity').textContent, model:$('rv-model').value});
        """)
        self.assertIn("unknown", r["unknown"])
        self.assertEqual(r["flash"][0]["id"], "flash-nvda")
        self.assertEqual(r["flash"][1:], ["Off", "24"])
        self.assertEqual(r["small"]["memory_gb"], 64)
        self.assertEqual(r["small"]["profile"], "native")
        self.assertEqual((r["model"], r["count"], r["draft"]), ("stock", "4", "DFLASH"))

    def test_switching_size_and_lane_keeps_the_last_profile_for_each(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        pick('model','arete');
        const large = selection();
        pick('lane','flash'); pick('model','flash-nvda'); pick('mode','throughput');
        const flash = selection();
        pick('size','64'); pick('model','daisyrose');
        const small = selection();
        pick('size','128'); const backFlash = selection();
        pick('lane','27b'); const backLarge = selection();
        pick('size','64');
        report({large, small, flash, backFlash, backLarge, backSmall:selection()});
        """)
        for key in ("flash", "large", "small"):
            self.assertEqual(r[key], r["back" + key.title()])

    def test_a_new_model_from_a_newer_server_does_not_hide_known_profiles(self):
        r = pagejs.run(self, self.setup + r"""
        const extra = {choice:{id:'another', profile:'next', memory_gb:128}};
        await open(snapshot(128, [extra,...source]));
        report({first:selection(), warning:$('rv-note').textContent});
        """)
        self.assertEqual(r["first"]["id"], "stock")
        self.assertIn("Reload", r["warning"])

    def test_slow_refresh_keeps_the_preview_visible_but_locks_the_old_selection(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        const first = $('rv-json').textContent;
        let done;
        __fetch = url => url.startsWith(path) ? new Promise(resolve => { done = resolve; }) : new Promise(() => {});
        $('rv-refresh').click(); $('rv-refresh').click(); await __settle();
        const actions = ['size','lane','model','mode','copy','open'].map(k => $('rv-' + k));
        const active = [$('rv-refresh').getAttribute('aria-disabled'), $('rv-output').hidden,
          $('rv-json').textContent === first, actions.every(e=>e.disabled)];
        done(__response(200,snapshot())); await __settle();
        report({active, ready:actions.every(e=>!e.disabled), json:$('rv-json').textContent === first,
          reads:__fetches.filter(x=>x.url === path + '?refresh=1').length});
        """)
        self.assertEqual(r, {"active": ["true", False, True, True], "ready": True,
                             "json": True, "reads": 1})

    def test_refresh_announces_changed_pins(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        const a = selection();
        respond(snapshot(128, source.map(row => ({...row,
          selection:{...row.selection, sha256:'f'.repeat(64)}}))));
        $('rv-refresh').click(); await __settle();
        report({status:$('rv-status').textContent, old:paste(JSON.stringify(a)), updated:selection().sha256});
        """)
        self.assertIn("changed", r["status"])
        self.assertIn("changed", r["old"])
        self.assertEqual(r["updated"], "f" * 64)

    def test_a_paste_never_submits_or_silently_substitutes_a_profile(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        const a = selection(), b = source.at(-1).selection;
        const before = __fetches.length;
        const streams = () => (globalThis.__eventsources || []).length;
        const opened = streams();
        const feedback = [paste('{'), paste(JSON.stringify({...b, extra:'ignored?'})),
          paste(JSON.stringify({...b, sha256:'f'.repeat(64)}))];
        await __settle();
        const after = selection();
        paste(JSON.stringify(b));
        await __settle();
        await __advance(500);
        report({feedback, a, after, b, imported:selection(), streams:streams() - opened,
                requests:__fetches.slice(before).map(x => x.init.method || 'GET')});
        """)
        self.assertIn("Paste", r["feedback"][0])
        self.assertIn("Paste", r["feedback"][1])
        self.assertIn("changed", r["feedback"][2])
        self.assertEqual(r["after"], r["a"])
        self.assertEqual(r["imported"], r["b"])
        self.assertEqual(r["streams"], 0)
        self.assertEqual(r["requests"], [])

    def test_a_late_response_cannot_replace_the_active_selection(self):
        r = pagejs.run(self, self.setup + r"""
        let done;
        __fetch = url => url.startsWith(path) ? new Promise(resolve => { done = resolve; }) : new Promise(() => {});
        showView('recipes'); await __settle();
        showView('now'); await open(snapshot(64));
        done(__response(200, snapshot())); await __settle();
        report({size:selection().memory_gb, disabled:$('rv-refresh').getAttribute('aria-disabled')});
        """)
        self.assertEqual(r, {"size": 64, "disabled": "false"})

    def test_an_unavailable_template_has_no_export_and_other_choices_still_work(self):
        r = pagejs.run(self, self.setup + r"""
        const [bad, ...rest] = source;
        await open(snapshot(128, [{choice:bad.choice, error:'profile_unavailable'}, ...rest]));
        const error = [$('rv-output').hidden, $('rv-copy').disabled, $('rv-json').textContent];
        pick('mode','native');
        report({error, restored:selection().profile});
        """)
        self.assertEqual(r["error"], [True, True, ""])
        self.assertEqual(r["restored"], "native")

    def test_returning_to_the_active_view_keeps_the_form_and_avoids_a_second_scan(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        const a = selection();
        $('rv-paste').value = 'in progress';
        showView('recipes'); await __settle();
        report({same:JSON.stringify(a) === JSON.stringify(selection()), pasted:$('rv-paste').value,
          scans:__fetches.filter(x=>x.url === path).length});
        """)
        self.assertEqual(r, {"same": True, "pasted": "in progress", "scans": 1})

    def test_an_expired_session_hides_the_old_preview_and_explains_the_login(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        __fetch = async () => __response(401,{});
        $('rv-refresh').click(); await __settle();
        report({status:$('rv-status').textContent, hidden:$('rv-share').hidden, body:$('rv-json').textContent});
        """)
        self.assertIn("Sign in", r["status"])
        self.assertTrue(r["hidden"])
        self.assertEqual(r["body"], "")

    def test_conflicting_or_oversized_selections_cannot_open_another_profile(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        const a = selection(), b = JSON.stringify(source.at(-1).selection);
        const feedback = [paste('{"id":"stock",'+ b.slice(1)), paste(b + ' '.repeat(1025))];
        report({feedback, a, after:selection()});
        """)
        for text in r["feedback"]:
            self.assertIn("Paste", text)
        self.assertEqual(r["after"], r["a"])

    def test_refresh_failure_clears_the_preview_and_can_be_retried(self):
        r = pagejs.run(self, self.setup + r"""
        await open(snapshot());
        __fetch = async () => __response(503,{error:'private text'});
        $('rv-refresh').click(); await __settle();
        const error = [$('rv-share').hidden, $('rv-status').textContent, $('rv-json').textContent];
        respond(snapshot()); $('rv-refresh').click(); await __settle();
        report({error, size:selection().memory_gb,
          fresh:__fetches.filter(x=>x.url === path + '?refresh=1').length});
        """)
        self.assertTrue(r["error"][0])
        self.assertNotIn("private", r["error"][1])
        self.assertEqual(r["error"][2], "")
        self.assertEqual((r["size"], r["fresh"]), (128, 2))


if __name__ == "__main__":
    unittest.main()

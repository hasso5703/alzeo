"""The table of the memory each lane needs (lanes/room.json, v1.70.2): read by the start guard's room mode and by the
cockpit's Load. A wrong entry refuses a start that would work or lets one through that loops, so the table is checked
here against the units it names and against the rules below."""
import importlib.util
import json
import pathlib
import re
import sys
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tests"))
TABLE = REPO / "lanes" / "room.json"
KINDS = {"fixed", "adaptive", "share"}


def template(unit):
    return (REPO / "systemd" / f"{unit}.template").read_text(encoding="utf-8")


def exec_start(text):
    joined = re.sub(r"\\\n", " ", text)
    return next(line for line in joined.splitlines() if line.startswith("ExecStart="))


def norm(text):
    return " ".join(text.split())


# The templates a unit is installed from: one, named after it, but the 27B's, which install.sh picks among three by the
# box (its context mode, its memory class) and installs under the same name.
def templates(unit):
    if unit == "qwen38-sglang.service":
        return ["qwen38-sglang.service.template", "qwen38-sglang-1m.service.template", "qwen38-sglang-64.service.template"]
    return [f"{unit}.template"]


class TheRoomTable(unittest.TestCase):
    def setUp(self):
        self.table = json.loads(TABLE.read_text(encoding="utf-8"))
        self.units = self.table["units"]

    def test_every_entry_names_a_unit_of_this_repository_and_says_where_its_numbers_come_from(self):
        self.assertTrue(self.units)
        for unit, e in self.units.items():
            with self.subTest(unit=unit):
                self.assertTrue(unit.startswith("qwen38-") and unit.endswith(".service"), unit)
                self.assertTrue((REPO / "systemd" / f"{unit}.template").is_file(), unit)
                self.assertIn(e.get("kind"), KINDS)
                self.assertGreater(len(e.get("source") or ""), 20, "where the numbers come from")
                for k in ("need_mib", "min_need_mib", "extra_mib", "images_mib"):
                    if k in e:
                        self.assertIsInstance(e[k], int)
                        self.assertNotIsInstance(e[k], bool)
                        self.assertGreater(e[k], 0)
                        self.assertLess(e[k], 128 * 1024, "less than the box")

    def test_a_lane_that_sizes_its_pool_is_never_refused_on_its_full_need(self):
        """Users run other programs (20 GB, even 100 GB) when they load a lane. A lane that sizes its pool
        to what it finds starts with less than its full need: refused on its full need alone, the check would refuse a
        start that works. Without a measured minimum it is told the numbers and never refused (lifecycle.room_state
        "warn", engine-preflight.sh's adaptive branch); with one, the minimum is below the full need, and its source
        says how it was measured."""
        choices = {p["choice"]: {**e, **p} for e in self.units.values() for p in e.get("profiles", [])}
        for name, e in {**self.units, **choices}.items():
            if e["kind"] == "adaptive":
                with self.subTest(name=name):
                    self.assertIn("need_mib", e)
                    if "min_need_mib" in e:
                        self.assertLess(e["min_need_mib"], e["need_mib"])
                    else:
                        self.assertIn("never refused", e["source"])

    def test_each_kind_is_what_its_unit_runs(self):
        for unit, e in self.units.items():
            with self.subTest(unit=unit, kind=e["kind"]):
                if e["kind"] == "share":
                    text = template(unit)
                    self.assertIn("extra_mib", e)
                    self.assertNotIn("need_mib", e)
                    self.assertIn("--gpu-memory-utilization", text)
                    self.assertIn(f"engine-preflight.sh {unit} room;", exec_start(text))
                else:
                    self.assertTrue("need_mib" in e or e.get("profiles"))

    def test_a_lane_with_choices_has_one_need_for_each_with_the_settings_its_unit_runs_with(self):
        """The Muse Glimmer lane's window and memory (clients/oc-muse-glimmer.py): a choice whose settings change has no need
        any more, on the box or here, until it is measured again. A cache asked in tokens is had whole or its start refused; the
        largest setting takes what it finds, down to a minimum."""
        muse, models = self.muse()
        self.assertEqual([u for u, e in self.units.items() if "profiles" in e], ["qwen38-muse-glimmer.service"])
        e = self.units["qwen38-muse-glimmer.service"]
        self.assertNotIn("need_mib", e)
        self.assertIn("engine-preflight.sh qwen38-muse-glimmer.service room-measured;", exec_start(template("qwen38-muse-glimmer.service")))
        needs = {}
        for p in e["profiles"]:
            with self.subTest(choice=p["choice"]):
                target, window, memory = p["choice"].split()
                tokens, share, pool, ratio = muse.flags(window, memory)
                self.assertEqual(p["measured_with"], [f"--model-path {models[target]}", f"--context-length {tokens}", f"--mem-fraction-static {share}",
                                                      f"--swa-full-tokens-ratio {ratio}"] + ([f"--max-total-tokens {pool}"] if pool else []))
                self.assertEqual({k: p.get(k) for k in p if k not in ("choice", "need_mib", "measured_with", "min_need_mib")},
                                 {} if pool else {"kind": "adaptive"})
                self.assertEqual("min_need_mib" in p, pool is None)
                self.assertTrue(type(p["need_mib"]) is int and 0 < p["need_mib"] < 121 * 1024)
                needs[target, window, memory] = p["need_mib"]
        every = [(t, w, m) for t in muse.TARGETS for w in muse.WINDOWS for m in muse.MEMORY if muse.allowed(w, m)]
        self.assertEqual(sorted(needs), sorted(every))
        for target, window, memory in every:
            more = needs.get((target, window, dict(compact="shared", shared="dedicated").get(memory)))
            self.assertTrue(more is None or needs[target, window, memory] < more, "a larger memory setting takes more")
            meta, derisked = needs["muse-glimmer", window, memory], needs["muse-glimmer-derisked", window, memory]
            self.assertTrue(meta == derisked if memory == "dedicated" else meta < derisked, "heavier weights, but at the setting that takes the same share")

    def muse(self):
        """clients/oc-muse-glimmer.py, and the checkpoint of each of its targets."""
        spec = importlib.util.spec_from_file_location("oc_muse_glimmer_room", REPO / "clients" / "oc-muse-glimmer.py")
        muse = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(muse)
        pins = dict(re.findall(r'^(MUSE_(?:DERISKED_)?REPO)="([^"]+)"', (REPO / "lanes" / "install-muse-glimmer.sh").read_text(encoding="utf-8"), re.M))
        return muse, {"muse-glimmer": pins["MUSE_REPO"], "muse-glimmer-derisked": pins["MUSE_DERISKED_REPO"]}

    def test_with_the_least_memory_a_choice_starts_from_sglang_has_room_for_its_cache(self):
        """SGLang counts --mem-fraction-static on what is free as the engine starts, and takes the weights out of it before the
        cache (_profile_available_bytes). A share cut to the cache on an empty box gave less than the weights on one where other
        programs run: the page said 128K Compact fitted from 46.5 GiB, and its engine stopped under 78 (review of v1.72.0).
        In GiB: the weights, the target's and the assistant's, and what the engine's processes take before it counts, read in its
        journal on the reference box (2026-12-25); a million tokens of cache there, 12.4 in full, 37.2 for the sliding window's own
        pool and 19.1 for the assistant's."""
        muse, _ = self.muse()
        weights, processes = {"muse-glimmer": 20.7, "muse-glimmer-derisked": 28.2}, 5.0
        for p in self.units["qwen38-muse-glimmer.service"]["profiles"]:
            with self.subTest(choice=p["choice"]):
                target, window, memory = p["choice"].split()
                tokens, share, pool, ratio = muse.flags(window, memory)
                free = p.get("min_need_mib", p["need_mib"]) / 1024 + 4 - processes
                cache = free * float(share) - weights[target]
                # the largest setting, with its least memory, still holds a whole request of its window
                self.assertGreater(cache, (pool or tokens / 0.92) / 1e6 * (12.4 + ratio * 37.2 + 19.1))

    def test_a_measured_need_holds_only_for_the_settings_it_was_measured_with(self):
        """Each need was measured with its unit's settings on the reference box (its memory share, its context, its
        cache): it names them (measured_with). Every template of its unit that has them all runs the measured check, a
        template without them does not (the 27B's 262K and 64 GB templates beside the measured 1M one), and the cockpit
        and the guard skip the need where the installed unit lacks them. A template whose settings change fails here
        until its need is measured again."""
        for unit, e in self.units.items():
            if "need_mib" not in e:
                continue
            with self.subTest(unit=unit):
                mw = e.get("measured_with")
                self.assertTrue(isinstance(mw, list) and mw and all(isinstance(f, str) and f.strip() for f in mw), mw)
                matching = []
                for tpl in templates(unit):
                    start = norm(exec_start((REPO / "systemd" / tpl).read_text(encoding="utf-8")))
                    has = all(norm(f) in start for f in mw)
                    if has:
                        matching.append(tpl)
                    calls = f"engine-preflight.sh {unit} room-measured;" in start
                    self.assertEqual(calls, has and not e.get("own_gate"), tpl)
                self.assertTrue(matching, "the settings it was measured with are in one of its templates")

    def test_the_27b_alone_is_installed_from_more_than_one_template(self):
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        found = sorted(set(re.findall(r'UNIT_TPL="\$REPO_DIR/systemd/(qwen38-[a-z0-9-]+\.service\.template)"', text)))
        self.assertEqual(found, ["qwen38-flash.service.template", "qwen38-sglang-1m.service.template",
                                 "qwen38-sglang-64.service.template", "qwen38-sglang.service.template"])
        for f in (REPO / "lanes").glob("*.sh"):
            with self.subTest(installer=f.name):
                self.assertNotRegex(f.read_text(encoding="utf-8"), r"systemd/qwen38-[a-z0-9-]+-(1m|64)\.service\.template")

    def test_a_lane_with_its_own_gate_says_it_in_the_form_the_cockpit_reads(self):
        """The cockpit asks a lane with its own memory gate at least that gate (lifecycle.room_state reads it in the
        installed unit, '"$$avail" -ge N'): a template that writes its gate otherwise fails here first."""
        for unit, e in self.units.items():
            if e.get("own_gate"):
                with self.subTest(unit=unit):
                    self.assertRegex(exec_start(template(unit)), r'\[ "\$\$avail" -ge __MEM_GATE_GIB__ \]')

    def test_a_share_per_target_is_its_installers_own(self):
        """Kolibri's targets ask their own share (install-kolibri.sh, which its switch writes in the unit): the table says
        each, as the installer does, so the page weighs the target it loads, never the one installed."""
        for unit, e in self.units.items():
            if "target_shares" in e:
                with self.subTest(unit=unit):
                    self.assertEqual(e["kind"], "share")
                    text = (REPO / "lanes" / "install-kolibri.sh").read_text(encoding="utf-8")
                    fp8 = float(re.search(r'^KOLIBRI_FP8_GMU="([0-9.]+)"', text, re.M).group(1))
                    nvfp4 = float(re.search(r'^KOLIBRI_NVFP4_GMU="([0-9.]+)"', text, re.M).group(1))
                    self.assertEqual(e["target_shares"], {"kolibri": fp8, "kolibri-nvfp4": nvfp4})
        self.assertIn("target_shares", self.units["qwen38-kolibri.service"])

    def test_the_installer_puts_it_beside_the_guard(self):
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn('put_whole "$REPO_DIR/lanes/room.json" "$CONFIG_DIR/room.json"', text)
        self.assertLess(text.index('"$CONFIG_DIR/engine-preflight.sh"'), text.index('"$CONFIG_DIR/room.json"'))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""switch-model.sh <flash-local|flash-unsloth|flash-unsloth-iq3> --clients: the clients of a lane whose clients follow its
unit's window (opencode, and through its config pi and claude-local) set for the window its installed unit starts with,
and nothing else: no fetch, no unit rewritten, no boot moved, no engine touched, no record written.

A window chosen with FLASH_LOCAL_CONTEXT or FLASH_UNSLOTH_CONTEXT and --units-only reaches the unit and not the clients,
which switch-model.sh alone sets. The Load of such a lane that serves without being the boot lane, with that update
owed to it, restarted its unit alone: a switch would have pointed the boot at it, which no update asks for (2026-10-17),
and back from 1M the clients kept 840,000 tokens where the proxy refuses a prompt past 250,000. Its Load now runs this
before the restart (base.js, laneJourneySteps).

The script runs as written on a copy whose unit paths point at this test's files (test_switch_fetch_only.Box), with a
fake docker and a systemctl and a sudo that record every call and answer nothing.
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import mkfile, where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tests"))
from test_switch_fetch_only import Box  # noqa: E402

LANES = {
    # target: (its unit's engine flags at the 1M window, the generator of its provider, its served model, the 1M pair)
    "flash-local": ("vllm serve m --max-model-len 1048576 --max-num-seqs 8", "oc-flash-local.py",
                    "qwen3.8-flash-next-fp4", 840000),
    "flash-unsloth": ("-m /x.gguf -c 1048576 -np 1", "oc-flash-unsloth.py", "qwen3.8-flash-next-unsloth", 830000),
}


class ClientsOnly(unittest.TestCase):
    def box(self, target):
        box = Box()
        self.addCleanup(shutil.rmtree, box.t, True)
        cfg = box.home / ".config" / "qwen38"
        (cfg / "api-key").write_text("k\n")
        flags, gen, model, _ = LANES[target]
        unit = box.flocal_unit if target == "flash-local" else box.unsloth_unit
        unit.write_text(f"[Service]\nExecStart=/bin/bash -c '/usr/bin/docker run --rm --name qwen38-{target} x \\\n"
                        f"    {flags} --port 30000'\n")
        # the clients as the lane's 262,144-token window left them
        out = subprocess.run([sys.executable, str(REPO / where(gen)), "http://127.0.0.1:30001/v1", str(cfg / "api-key"),
                              "205000", "32000", "a name (local, 262K)"], capture_output=True, text=True, check=True)
        base = {"model": "qwen38/qwen3.8-27b", "compaction": {"preserve_recent_tokens": 46000, "prune": False},
                "provider": {"qwen38": {"models": {"qwen3.8-27b": {
                    "name": "x", "limit": {"context": 547000, "input": 547000, "output": 182000}}}},
                    **json.loads(out.stdout)["provider"]}}
        (box.home / ".config" / "opencode").mkdir(parents=True)
        box.configs = (cfg / "opencode.json", box.home / ".config" / "opencode" / "opencode.json")
        for c in box.configs:
            c.write_text(json.dumps(base, indent=2) + "\n")
        # what the script runs beside it in this mode
        # oc-permissions.py too: the merger loads its sibling, the server matcher (e449833e, review 7)
        for f in ("oc-limits.sh", "oc-merge-limits.py", "oc-permissions.py", "oc-point-default.py", gen, "pi-gen.py", "boxmem.py"):
            (mkfile(box.script.parent / where(f))).write_text((REPO / where(f)).read_text())
        (mkfile(box.script.parent / where("oc-limits.sh"))).chmod(0o755)
        box.target_unit = unit
        return box

    def test_the_clients_take_the_pair_of_the_units_window_and_nothing_else_changes(self):
        for target, (_, _, model, ctx) in LANES.items():
            with self.subTest(target=target):
                box = self.box(target)
                base_model, base_compaction = "qwen38/qwen3.8-27b", {"preserve_recent_tokens": 46000, "prune": False}
                units = {p: p.read_bytes() for p in box.target_unit.parent.iterdir()}
                rc, out, runs, calls = box.run(target, "--clients")
                self.assertEqual(rc, 0, out)
                for c in box.configs:
                    entry = json.loads(c.read_text())["provider"][target]["models"][model]
                    self.assertEqual(entry["limit"], {"context": ctx, "input": ctx, "output": 32000}, c)
                    self.assertTrue(entry["name"].endswith("(local, 1M)"), entry["name"])
                    # the boot stays on another lane: so do opencode's default model and its compaction, sized for it
                    doc = json.loads(c.read_text())
                    self.assertEqual((doc["model"], doc["compaction"]), (base_model, base_compaction), c)
                self.assertEqual(runs, [], "a docker run: a fetch")
                self.assertEqual({p: p.read_bytes() for p in box.target_unit.parent.iterdir()}, units, "a unit changed")
                self.assertEqual([c for c in calls if c.startswith("sudo ")
                                  or c.split()[0] in ("enable", "disable", "daemon-reload")], [], "the boot moved")
                self.assertFalse((box.home / ".config/qwen38/text-lane").exists(), "--clients wrote the text-lane record")
                self.assertNotIn("Switch queued", out)

    def test_the_unsloth_lanes_entry_names_the_target_its_unit_serves(self):
        # UD-IQ3_XXS (v1.49): its four windows of 262,144 get the native pair, under its own name, whichever of the lane's
        # two targets --clients is run for: the unit in place says which one it serves
        for target in ("flash-unsloth-iq3", "flash-unsloth"):
            with self.subTest(target=target):
                box = self.box("flash-unsloth")
                box.target_unit.write_text(
                    "[Service]\nExecStart=/bin/bash -c '/usr/bin/docker run --rm --name qwen38-flash-unsloth x \\\n"
                    "    -m /root/.cache/huggingface/hub/models--unsloth--Qwen3.8-Flash-Next-GGUF/snapshots/x/UD-IQ3_XXS/q.gguf \\\n"
                    "    -c 1048576 -np 4 -ctk q8_0 -ctv q8_0 --port 30000'\n")
                rc, out, runs, calls = box.run(target, "--clients")
                self.assertEqual(rc, 0, out)
                for c in box.configs:
                    entry = json.loads(c.read_text())["provider"]["flash-unsloth"]["models"]["qwen3.8-flash-next-unsloth"]
                    self.assertEqual(entry["limit"], {"context": 205000, "input": 205000, "output": 32000}, c)
                    self.assertEqual(entry["name"], "Qwen3.8-Flash-Next Unsloth UD-IQ3_XXS + DFlash2 (local, 262K)", c)
                self.assertEqual(runs, [], "a docker run: a fetch")
                self.assertNotIn("Switch queued", out)

    def test_another_target_is_refused_and_nothing_changes(self):
        box = self.box("flash-local")
        before = [c.read_bytes() for c in box.configs]
        rc, out, runs, calls = box.run("kolibri", "--clients")
        self.assertNotEqual(rc, 0)
        self.assertIn("--clients", out)
        self.assertEqual([c.read_bytes() for c in box.configs], before)
        self.assertEqual((runs, [c for c in calls if c.startswith("sudo ")]), ([], []))



class Qwen4ClientsOnly(unittest.TestCase):
    """switch-model.sh <qwen4-35b|qwen4-35b-uncensored> --clients: the entry's name for the checkpoint the unit in place
    names, the default model, the limits, the unit and the boot left as they are; asked for the other checkpoint, refused
    (review of v1.64.5: install.sh runs it once the lane's installer has put in a unit for the other checkpoint)."""

    def box(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.t, True)
        cfg = box.home / ".config" / "qwen38"
        (cfg / "api-key").write_text("k\n")
        p = box.qwen4_pins
        text = box.qwen4_unit.read_text()
        old = f"--model-path {p['QWEN4_35B_REPO']} --revision {p['QWEN4_35B_REV']}"
        assert old in text
        box.qwen4_unit.write_text(text.replace(old, f"--model-path {p['QWEN4_35B_UNC_REPO']} --revision {p['QWEN4_35B_UNC_REV']}"))
        out = subprocess.run([sys.executable, str(REPO / where("oc-qwen4-35b.py")), "http://127.0.0.1:30001/v1",
                              str(cfg / "api-key"), "823000", "200000", "Qwen4 35B-A3B NVFP4 + DFlash2 (local, 1M)"],
                             capture_output=True, text=True, check=True)
        base = {"model": "qwen38/qwen3.8-27b", "provider": {"qwen38": {"models": {"qwen3.8-27b": {
            "name": "x", "limit": {"context": 547000, "output": 182000}}}}, **json.loads(out.stdout)["provider"]}}
        (box.home / ".config" / "opencode").mkdir(parents=True)
        box.configs = (cfg / "opencode.json", box.home / ".config" / "opencode" / "opencode.json")
        for c in box.configs:
            c.write_text(json.dumps(base, indent=2) + "\n")
        for f in ("oc-merge-limits.py", "oc-permissions.py", "oc-point-default.py", "pi-gen.py", "oc-limits.sh", "oc-muse-glimmer.py", "oc-fit-limits.py", "boxmem.py"):
            (mkfile(box.script.parent / where(f))).write_text((REPO / where(f)).read_text())
        (box.script.parent / where("oc-limits.sh")).chmod(0o755)
        return box

    def test_the_entry_takes_the_name_of_the_checkpoint_its_unit_serves_and_nothing_else_changes(self):
        box = self.box()
        unit_before = box.qwen4_unit.read_bytes()
        rc, out, runs, calls = box.run("qwen4-35b-uncensored", "--clients")
        self.assertEqual(rc, 0, out)
        for c in box.configs:
            d = json.loads(c.read_text())
            self.assertEqual(d["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["name"], "Qwen4 35B-A3B NVFP4 dealignai + DFlash2 (local, 1M)")
            self.assertEqual(d["model"], "qwen38/qwen3.8-27b")
        self.assertEqual(box.qwen4_unit.read_bytes(), unit_before)
        self.assertEqual(runs, [])
        self.assertFalse([c for c in calls if c.startswith("sudo ")
                          or re.search(r"\b(enable|disable|daemon-reload|restart|start|stop)\b", c)], calls)

    def test_the_other_checkpoint_is_refused_and_nothing_changes(self):
        box = self.box()
        before = [c.read_bytes() for c in box.configs]
        rc, out, runs, calls = box.run("qwen4-35b", "--clients")
        self.assertNotEqual(rc, 0)
        self.assertIn("./switch-model.sh qwen4-35b-uncensored --clients", out)
        self.assertEqual([c.read_bytes() for c in box.configs], before)

    def test_the_muse_glimmer_lanes_entry_follows_its_unit_the_same_way(self):
        """Its two checkpoints share one served name and one window: the entry's name says which one the unit serves."""
        name = {"muse-glimmer": "Muse Glimmer 1.5 30B NVFP4 + DFlash-2 (local, 1M)",
                "muse-glimmer-derisked": "Muse Glimmer 1.5 30B DERISKED NVFP4 + DFlash-2 (local, 1M)"}
        pins = dict(re.findall(r'^(MUSE_(?:DERISKED_)?RE(?:PO|V))="([^"]+)"', (REPO / "lanes/install-muse-glimmer.sh").read_text(), re.M))
        for serves, other, var in (("muse-glimmer-derisked", "muse-glimmer", "MUSE_DERISKED"),
                                   ("muse-glimmer", "muse-glimmer-derisked", "MUSE")):
            with self.subTest(serves=serves):
                box = self.box()
                box.muse_glimmer_unit.write_text("[Service]\nExecStart=/bin/bash -c 'exec docker run x "
                                                 f"--model-path {pins[var + '_REPO']} --revision {pins[var + '_REV']} --port 30000'\n")
                made = subprocess.run([sys.executable, str(REPO / where("oc-muse-glimmer.py")), "http://127.0.0.1:30001/v1", "/k",
                                       "959000", "64000", name[other]], capture_output=True, text=True, check=True)
                for c in box.configs:
                    d = json.loads(c.read_text())
                    d["provider"].update(json.loads(made.stdout)["provider"])
                    c.write_text(json.dumps(d))
                before = [c.read_bytes() for c in box.configs]
                rc, out, _, _ = box.run(other, "--clients")
                self.assertNotEqual(rc, 0)
                self.assertIn(f"./switch-model.sh {serves} --clients", out)
                self.assertEqual([c.read_bytes() for c in box.configs], before)
                rc, out, runs, calls = box.run(serves, "--clients")
                self.assertEqual((rc, runs), (0, []), out)
                for c in box.configs:
                    d = json.loads(c.read_text())
                    entry = d["provider"]["muse-glimmer"]["models"]["muse-glimmer-1.5-30b"]
                    self.assertEqual((entry["name"], entry["limit"]["context"], entry["limit"]["output"]), (name[serves], 959000, 64000))
                    self.assertEqual(d["model"], "qwen38/qwen3.8-27b")
                self.assertFalse([c for c in calls if c.startswith("sudo ")], calls)


if __name__ == "__main__":
    unittest.main()

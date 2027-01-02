"""Render both weight loader choices with the installers, without services or model files."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lanes"))
import conformity  # noqa: E402

LANES = {"nemotron-super": "NEMOTRON_SUPER_LOAD", "muse-glimmer": "MUSE_GLIMMER_LOAD"}


class WeightLoading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def render(self, lane, bad=False, args=(), **settings):
        script = (ROOT / f"lanes/install-{lane}.sh").read_text()
        # Run through the actual render step, with the docker session and all operations on the
        # host stubbed out. The two installers use different entry points for their service step.
        script = script[:script.index('\nstep "1/5 Preflight')]
        script = script.replace('HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"', 'HERE="$ROOT"')
        script = re.sub(r'^docker_session bash .*$', '', script, flags=re.M)
        script += """
step(){ :; }
vlane_service_files(){ touch "$HOME/wrote-auxiliary"; }
slane_service_files(){ touch "$HOME/wrote-auxiliary"; }
vlane_put_unit(){ [ -f "$HOME/wrote-auxiliary" ] || return 1; cat "$1"; }
lane_prune_images(){ :; }
"""
        script += 'install_service\n'
        installer = self.home / f"install-{lane}.sh"
        installer.write_text(script)
        auxiliary = self.home / "wrote-auxiliary"
        auxiliary.unlink(missing_ok=True)
        result = subprocess.run(["bash", str(installer), *args], timeout=15, text=True, capture_output=True,
                                env={"HOME": str(self.home), "ROOT": str(ROOT), "PATH": "/usr/bin:/bin",
                                     "QWEN38_MEMORY_CLASS": "128", "LANES_UNIT_DIR": str(self.home), **settings})
        if bad:
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(auxiliary.exists(), "an aborted refresh cannot replace files used by the prior service")
            if bad == "inherited":
                self.assertIn(f"{LANES[lane]}=default", result.stderr)
                self.assertIn(f"{LANES[lane]}=eager", result.stderr)
            else:
                self.assertIn(f"{LANES[lane]} takes default or eager", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(auxiliary.exists())
        unit = result.stdout.split("installed as a lane of its own.")[0].split("installed as a separate lane;")[0]
        self.assertNotIn("__EAGER__", unit)
        return unit

    def test_main_installer_checks_both_choices_before_installation(self):
        install = (ROOT / "install.sh").read_text()
        for key in LANES.values():
            start = install.index(f'case "$_ENV_{key}" in')
            self.assertLess(start, install.index('\nstep "'))
            check = install[start:install.index("\nesac\n", start) + len("\nesac\n")]
            for value in ("", "eager", "default", "eager --other-option"):
                with self.subTest(key=key, value=value):
                    result = subprocess.run(["bash", "-c", 'die(){ exit 2; }\n' + check], timeout=5,
                                            env={"PATH": "/usr/bin:/bin", "_ENV_" + key: value})
                    self.assertEqual(result.returncode, 2 if " " in value else 0)

    def test_round_trip(self):
        for lane, key in LANES.items():
            with self.subTest(lane=lane):
                unit = self.home / f"qwen38-{lane}.service"
                default = self.render(lane)
                self.assertNotIn("--weight-loader-disable-mmap", default)
                self.assertNotIn("--safetensors-load-strategy", default)
                eager = self.render(lane, **{key: "eager"})
                self.assertNotEqual(eager, default)
                self.assertEqual(re.findall(r"^Restart=(.*)$", eager, re.M), ["no"])
                self.assertEqual(re.findall(r"^Restart=(.*)$", default, re.M), ["always"])
                self.assertEqual(re.sub(r"(?m)^(?:Environment='MUSE_LOAD_CONFIG|    --weight-loader-disable-mmap|"
                                        r"    --safetensors-load-strategy).*\n", "", eager.replace("Restart=no\n", "Restart=always\n")), default)
                unit.write_text(eager)
                self.assertEqual(conformity.observe(self.home, self.home)[key], "eager")
                plan = conformity.plan(self.home, "27b", units_dir=self.home, recommended_run=True)
                self.assertIn((key, "moves", "default"), [(r["knob"], r["group"], r["recommended"]) for r in plan])
                self.assertEqual(self.render(lane), eager)
                self.assertEqual(self.render(lane, QWEN38_RECOMMENDED="1"), default)
                self.assertEqual(self.render(lane, QWEN38_RECOMMENDED="1", **{key: "eager"}), eager)
                self.assertEqual(self.render(lane, **{key: "default"}), default)
                unit.write_text(default + "\n# --safetensors-load-strategy eager \n# --weight-loader-disable-mmap --model-loader-extra-config x\n")
                self.assertEqual(conformity.observe(self.home, self.home)[key], "default")
                self.assertEqual(self.render(lane), default)
                self.render(lane, bad=True, **{key: "eager --other-option"})

    def test_pending_requires_matching_base(self):
        pending = self.home / ".config/qwen38/pending"
        pending.mkdir(parents=True)
        for lane, key in LANES.items():
            with self.subTest(lane=lane):
                unit = self.home / f"qwen38-{lane}.service"
                default = self.render(lane)
                eager = self.render(lane, **{key: "eager"})
                unit.write_text(default)
                (pending / unit.name).write_text(eager)
                base = pending / (unit.name + ".base")
                digest = hashlib.sha256(unit.read_bytes()).hexdigest().encode()
                for raw in (b"", digest + b"\n\n", digest + b"\r\n", digest + b" extra", digest + b"\xff"):
                    base.write_bytes(raw)
                    self.assertIsNone(conformity.pending_weight_mode(key, pending.parent, unit))
                for raw in (digest, digest + b"\n"):
                    base.write_bytes(raw)
                    self.assertEqual(conformity.pending_weight_mode(key, pending.parent, unit), "eager")
                for bad in (eager.replace("[Service]", "[Install]"), eager + "#\x00\n",
                            eager.replace("\nExecStop=", "\nExecStart=\nExecStop=", 1)):
                    (pending / unit.name).write_text(bad)
                    self.assertIsNone(conformity.pending_weight_mode(key, pending.parent, unit))
                for missing in ("", " \n", "# ExecStart=/bin/test\n", "[Service]\nExecStart=\n"):
                    (pending / unit.name).write_text(missing)
                    self.assertIsNone(conformity.pending_weight_mode(key, pending.parent, unit))
                (pending / unit.name).write_text(eager)
                self.assertEqual(self.render(lane), eager)
                self.assertEqual(self.render(lane, **{key: "default"}), default)
                self.assertEqual(self.render(lane, QWEN38_RECOMMENDED="1"), default)
                unit.write_text(default + "# changed\n")
                self.assertEqual(self.render(lane), default)

    def test_pending_experiment_stays_with_its_muse_model_and_profile(self):
        key, lane = "MUSE_GLIMMER_LOAD", "muse-glimmer"
        unit = self.home / "qwen38-muse-glimmer.service"
        pending = self.home / ".config/qwen38/pending"
        pending.mkdir(parents=True)

        def render(target, profile, mode):
            return self.render(lane, args=("--profile", "1m", profile),
                               MUSE_GLIMMER_TARGET=target, MUSE_GLIMMER_LOAD=mode)

        chosen = "muse-glimmer-derisked"
        default = render(chosen, "dedicated", "default")
        eager = render(chosen, "dedicated", "eager")
        unit.write_text(default)
        wait = pending / unit.name
        (pending / (unit.name + ".base")).write_text(hashlib.sha256(unit.read_bytes()).hexdigest())
        wait.write_text(eager)
        self.assertEqual(self.render(lane), eager)
        for variant in (render(lane, "dedicated", "eager"), render(chosen, "shared", "eager"),
                        eager.replace("Profile=", "Unknown="), eager + "\nProfile=1m shared\n"):
            with self.subTest(profile=re.findall(r"^Profile=.*", variant, re.M)):
                self.assertNotEqual(variant, eager)
                wait.write_text(variant)
                self.assertEqual(self.render(lane), default)
                self.assertEqual(self.render(lane, MUSE_GLIMMER_LOAD="eager"), eager)
                plan = conformity.plan(pending.parent, "27b", repo_dir=ROOT, units_dir=self.home, home=self.home)
                self.assertEqual([x["selected"] for x in plan if x["knob"] == key], ["default"])
        wait.unlink()
        unit.write_text(eager)
        plan = conformity.plan(pending.parent, "27b", {key: "default"}, repo_dir=ROOT, units_dir=self.home, home=self.home)
        self.assertEqual([x["selected"] for x in plan if x["knob"] == key], ["default"])

    def test_a_waiting_experiment_never_crosses_engine_model_or_memory_changes(self):
        cfg = self.home / ".config/qwen38"
        pending = cfg / "pending"
        pending.mkdir(parents=True)
        for lane, key in LANES.items():
            unit = self.home / f"qwen38-{lane}.service"
            normal = self.render(lane, **{key: "default"})
            eager = self.render(lane, **{key: "eager"})
            unit.write_text(normal)
            (pending / (unit.name + ".base")).write_text(hashlib.sha256(unit.read_bytes()).hexdigest())
            draft = "--speculative-draft-model-path" if lane == "muse-glimmer" else "--speculative-config.revision"
            for label, variant in (
                    ("revision", re.sub(r"(--revision\s+)\S+", r"\g<1>" + "1" * 40, eager)),
                    ("drafter", re.sub(r"(" + re.escape(draft) + r"\s+)\S+", r"\g<1>" + "2" * 40, eager)),
                    ("limit", re.sub(r"--memory \d+g", "--memory 12g", eager)),
                    ("engine", re.sub(r"(\s+)\S+( \\\n  (?:python3 -m sglang.launch_server|  \S+ --revision))",
                                      r"\g<1>other-image:v1\2", eager))):
                with self.subTest(lane=lane, change=label):
                    self.assertNotEqual(variant, eager)
                    self.assertEqual(conformity.weight_mode(key, variant), "eager")
                    (pending / unit.name).write_text(variant)
                    self.assertEqual(conformity.pending_weight_mode(key, cfg, unit), conformity.EXPERIMENT_MISMATCH)
                    self.assertEqual(self.render(lane), normal)

    def test_upgrade_of_an_installed_experiment_needs_an_explicit_choice(self):
        for lane, key in LANES.items():
            path = self.home / f"qwen38-{lane}.service"
            default = self.render(lane, **{key: "default"})
            eager = self.render(lane, **{key: "eager"})
            for label, variant in (
                    ("revision", re.sub(r"(--revision\s+)\S+", r"\g<1>" + "1" * 40, eager)),
                    ("engine", re.sub(r"(\s+)\S+( \\\n  (?:python3 -m sglang.launch_server|  \S+ --revision))",
                                      r"\g<1>other-image:v1\2", eager))):
                with self.subTest(lane=lane, change=label):
                    self.assertNotEqual(variant, eager)
                    path.write_text(variant)
                    self.render(lane, bad="inherited")
                    self.assertEqual(path.read_text(), variant)
                    self.assertEqual(self.render(lane, QWEN38_RECOMMENDED="1"), default)
                    self.assertEqual(self.render(lane, **{key: "default"}), default)
                    self.assertEqual(self.render(lane, **{key: "eager"}), eager)
            path.write_text(re.sub(r"--port \d+", "--port 32001", eager))
            refreshed = self.render(lane)
            self.assertIn("--port 32001", refreshed)
            self.assertEqual(conformity.weight_mode(key, refreshed), "eager")

    def test_eager_scope_keeps_loader_only_for_equivalent_commands(self):
        for lane, key in LANES.items():
            path = self.home / f"qwen38-{lane}.service"
            with self.subTest(lane=lane):
                eager = self.render(lane, HF_CACHE="/mnt//hf", **{key: "eager"})
                path.write_text(eager)
                normalized = self.render(lane)
                self.assertEqual(normalized, eager.replace("/mnt//hf", "/mnt/hf"))
                option = "--max-running-requests 8" if lane == "muse-glimmer" else "--max-num-batched-tokens 1024"
                custom = normalized.replace("--port 30000", "--port 30000 " + option)
                self.assertNotEqual(custom, normalized)
                path.write_text(custom)
                self.render(lane, bad="inherited")

    def test_engine_arguments(self):
        nem = self.render("nemotron-super", NEMOTRON_SUPER_LOAD="eager")
        self.assertIn("--safetensors-load-strategy eager ", nem)
        self.assertIn("--memory 110g --memory-swap 110g ", nem)
        muse = self.render("muse-glimmer", MUSE_GLIMMER_LOAD="eager")
        self.assertIn("--memory 28g --memory-swap 28g ", muse)
        # Model the unit's Environment= single quotes and systemd's $$ escape, then let
        # Bash parse just the two options. The JSON must reach the server as one argument.
        cfg = re.search(r"^Environment='MUSE_LOAD_CONFIG=(.*)'$", muse, re.M)[1]
        args = re.search(r'^    (--weight-loader-disable-mmap .*) \\$', muse, re.M)[1].replace("$$", "$")
        argv = subprocess.check_output(["bash", "-c", "printf '%s\\n' " + args], text=True,
                                       env={"MUSE_LOAD_CONFIG": cfg}, timeout=5).splitlines()
        self.assertEqual(argv[:2], ["--weight-loader-disable-mmap", "--model-loader-extra-config"])
        self.assertEqual(len(argv), 3)
        self.assertIs(json.loads(argv[2])["enable_multithread_load"], False)

    def test_only_active_loader_flags_select_the_mode(self):
        for lane, key in LANES.items():
            path = self.home / f"qwen38-{lane}.service"
            default = self.render(lane, **{key: "default"})
            eager = self.render(lane, **{key: "eager"})
            flag = "--safetensors-load-strategy" if lane == "nemotron-super" else "--weight-loader-disable-mmap"
            for value in (eager.replace(flag + " ", flag + "   "),
                          eager.replace("\\\n    " + flag, " " + flag)):
                with self.subTest(lane=lane, variation=value.index(flag)):
                    path.write_text(value)
                    self.assertEqual(conformity.observe(self.home, self.home)[key], "eager")
                    self.assertEqual(self.render(lane), eager)
            path.write_text(default + "\n# " + flag + " eager\n")
            self.assertEqual(self.render(lane), default)
            if lane == "muse-glimmer":
                for bad in (eager.replace('":false}', '":true}'), eager.replace("MUSE_LOAD_CONFIG=", "OTHER="),
                            eager.replace(flag, flag + " " + flag)):
                    path.write_text(bad)
                    self.assertEqual(conformity.observe(self.home, self.home)[key], "custom")
                    self.assertEqual(self.render(lane), default)
                    plan = conformity.plan(self.home, "27b", units_dir=self.home)
                    self.assertIn("custom", "\n".join(conformity.plan_lines(plan, "test")))
            else:
                path.write_text(eager.replace(flag + " ", flag + "="))
                self.assertEqual(self.render(lane), eager)
                path.write_text(eager.replace(flag, flag + " lazy " + flag))
                self.assertEqual(conformity.observe(self.home, self.home)[key], "custom")
                self.assertEqual(self.render(lane), default)

    def test_plan_and_refresh_agree_for_both_pending_directions(self):
        cfg = self.home / ".config/qwen38"
        pending = cfg / "pending"
        pending.mkdir(parents=True)
        for lane, key in LANES.items():
            unit = self.home / f"qwen38-{lane}.service"
            versions = {v: self.render(lane, **{key: v}) for v in ("default", "eager")}
            for installed, requested in (("default", "eager"), ("eager", "default")):
                unit.write_text(versions[installed])
                (pending / unit.name).write_text(versions[requested])
                base = pending / (unit.name + ".base")
                base.write_text(hashlib.sha256(unit.read_bytes()).hexdigest() + "\n")
                for choice in ("", "eager", "default"):
                    for reset in (True, False):
                        with self.subTest(lane=lane, choice=choice, reset=reset, installed=installed):
                            chose = {key: choice} if choice else {}
                            plan = conformity.plan(cfg, "27b", chose, units_dir=self.home, recommended_run=reset)
                            item, = (r for r in plan if r["knob"] == key)
                            expected = choice or ("default" if reset else requested)
                            self.assertEqual((item["installed"], item["pending"], item["selected"]),
                                             (installed, requested, expected))
                            line = "\n".join(conformity.plan_lines([item], "test"))
                            self.assertIn("pending " + requested, line)
                            self.assertIn("will use " + expected, line)
                            self.assertEqual(conformity.observe(self.home, cfg)[key], installed)
                            self.assertEqual(self.render(lane, **chose, QWEN38_RECOMMENDED=str(int(reset))),
                                             versions[expected])
                for stale in ("bad", None):
                    if stale:
                        base.write_text(stale)
                    else:
                        base.unlink()
                    plan = conformity.plan(cfg, "27b", units_dir=self.home)
                    self.assertFalse(any("pending" in row for row in plan if row["knob"] == key))
                    self.assertEqual(self.render(lane), versions[installed])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The Muse Glimmer 1.5 30B lane (install-muse-glimmer.sh): the unit its --stage writes for each of its two checkpoints, its
memory guard, its uninstall, its clients' provider and pair, and its switch (the proxy's part is
test_proxy_muse_glimmer.py's)."""
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import mkfile, where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
SERVED = "muse-glimmer-1.5-30b"
UNIT = "qwen38-muse-glimmer.service"
INSTALLER = REPO / "lanes/install-muse-glimmer.sh"
TEXT = INSTALLER.read_text()
PINS = {key: value.strip('"') for key, value in
        (line.split("=", 1) for line in TEXT.splitlines() if line.startswith("MUSE_") and "=" in line)}

spec = importlib.util.spec_from_file_location("oc_muse_glimmer", REPO / "clients/oc-muse-glimmer.py")
oc_muse_glimmer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oc_muse_glimmer)
fit_spec = importlib.util.spec_from_file_location("oc_fit_limits", REPO / "clients/oc-fit-limits.py")
oc_fit_limits = importlib.util.module_from_spec(fit_spec)
fit_spec.loader.exec_module(oc_fit_limits)


def exec_command(unit):
    line = unit[unit.index("ExecStart=/bin/bash -c '") + len("ExecStart=/bin/bash -c '"):]
    return line[:line.index("'\nExecStop=")].replace("\\\n", " ")


class TheStagedUnit(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="muse-glimmer-stage-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = self.t / "home"
        self.home.mkdir()
        self.units = self.t / "units"
        self.units.mkdir()
        self.output = self.t / "muse-glimmer.service"

    def stage(self, memory_class="128", target=None, profile=(), **more):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "HF_CACHE": str(self.t / "hf"),
               "LANES_UNIT_DIR": str(self.units), "QWEN38_MEMORY_CLASS": memory_class, **more}
        if target is not None:
            env["MUSE_GLIMMER_TARGET"] = target
        return subprocess.run(["bash", str(INSTALLER), *(("--profile", *profile) if profile else ()), "--stage", str(self.output)],
                              capture_output=True, text=True, env=env, timeout=120)

    def test_explicit_weight_loading_follows_a_switch_without_moving_the_memory_limit(self):
        result = self.stage(MUSE_GLIMMER_LOAD="eager")
        self.assertEqual(result.returncode, 0, result.stderr)
        shutil.copy(self.output, self.units / UNIT)
        for profile, limit in ((("128k", "compact"), 28), (("1m", "shared"), 28), (("1m", "dedicated"), 21)):
            previous = self.output.read_bytes()
            result = self.stage(target="muse-glimmer-derisked", profile=profile)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("MUSE_GLIMMER_LOAD=default", result.stderr)
            self.assertEqual(self.output.read_bytes(), previous)
            result = self.stage(target="muse-glimmer-derisked", profile=profile, MUSE_GLIMMER_LOAD="eager")
            self.assertEqual(result.returncode, 0, result.stderr)
            unit = self.output.read_text()
            self.assertIn("--weight-loader-disable-mmap --model-loader-extra-config", unit)
            self.assertIn(f"--memory {limit}g --memory-swap {limit}g ", unit)
            self.assertIn(f"--model-path {PINS['MUSE_DERISKED_REPO']} ", unit)

    def test_selecting_the_base_target_explicitly_keeps_the_default_unit(self):
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        default = self.output.read_bytes()
        result = self.stage(target="muse-glimmer")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.output.read_bytes(), default)

    def test_an_unknown_target_is_refused_without_overwriting_the_unit(self):
        self.output.write_text("existing unit")
        result = self.stage(target="unverified-finetune")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MUSE_GLIMMER_TARGET takes muse-glimmer or muse-glimmer-derisked, got: unverified-finetune", result.stderr)
        self.assertEqual(self.output.read_text(), "existing unit")

    def test_the_derisked_target_changes_the_checkpoint_alone(self):
        """Blackfrost AI's checkpoint, with Meta Models' assistant, flags and served name: what its weights weigh more is in the
        memory it needs (lanes/room.json), not in its command."""
        commands = {}
        for target in ("muse-glimmer", "muse-glimmer-derisked"):
            result = self.stage(target=target)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            commands[target] = re.sub(r"\s+", " ", exec_command(self.output.read_text()))
        meta, derisked = commands["muse-glimmer"], commands["muse-glimmer-derisked"]
        self.assertEqual(PINS["MUSE_DERISKED_REPO"], "Blackfrost-Research/Muse-Glimmer-1.5-30B-DERISKED-NVFP4")
        self.assertRegex(PINS["MUSE_DERISKED_REV"], r"^[0-9a-f]{40}$")
        self.assertEqual(derisked, meta.replace(
            f"--model-path {PINS['MUSE_REPO']} --revision {PINS['MUSE_REV']} ",
            f"--model-path {PINS['MUSE_DERISKED_REPO']} --revision {PINS['MUSE_DERISKED_REV']} "))

    def test_an_update_keeps_the_checkpoint_the_installed_unit_names(self):
        """The choice is in the unit: a plain update renders it again, a target given or --recommended moves it, and a box
        with no unit gets Meta Models'."""
        def served(**kw):
            result = self.stage(**kw)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return re.search(r"--model-path (\S+) ", exec_command(self.output.read_text())).group(1)
        meta, derisked = PINS["MUSE_REPO"], PINS["MUSE_DERISKED_REPO"]
        self.assertEqual(served(), meta)
        self.assertEqual(served(target="muse-glimmer-derisked"), derisked)
        shutil.copy(self.output, self.units / UNIT)
        self.assertEqual(served(), derisked)
        self.assertEqual(served(QWEN38_RECOMMENDED="1"), meta)
        self.assertEqual(served(target="muse-glimmer"), meta)
        # a checkpoint a comment names is not the one the unit serves
        (self.units / UNIT).write_text(f"# --model-path {derisked} --revision x\n" + self.output.read_text())
        self.assertEqual(served(), meta)

    def test_it_stages_the_pinned_nvfp4_target_and_dflash_assistant(self):
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        unit = self.output.read_text()
        command = re.sub(r"\s+", " ", exec_command(unit))
        self.assertNotRegex(unit, r"__[A-Z][A-Z0-9_]*__", "an unresolved unit placeholder")
        self.assertEqual(PINS["MUSE_REPO"], "meta-models/Muse-Glimmer-1.5-30B-NVFP4")
        self.assertEqual(PINS["MUSE_REV"], "10be8b0abc62ea899ac715f7d9ad29517b203604")
        self.assertEqual(PINS["MUSE_DRAFT_REPO"], "meta-models/Muse-Glimmer-1.5-30B-NVFP4-assistant")
        self.assertEqual(PINS["MUSE_DRAFT_REV"], "29586efd3008f8df8f0c6fd573ec283e3cd85e43")
        self.assertIn("lmsysorg/sglang@sha256:cb274be032b4430ab38383ef7ae80b16ef3e9db783088dc5e64b0aef79ff6b7c", command)
        self.assertIn(f"--model-path {PINS['MUSE_REPO']} --revision {PINS['MUSE_REV']}", command)
        draft_path = f"/root/.cache/huggingface/hub/models--meta-models--Muse-Glimmer-1.5-30B-NVFP4-assistant/snapshots/{PINS['MUSE_DRAFT_REV']}"
        self.assertIn(f"--speculative-draft-model-path {draft_path}", command)
        self.assertIn("--served-model-name muse-glimmer-1.5-30b", command)
        self.assertIn("--context-length 1048576", command)
        self.assertIn("--mem-fraction-static 0.85", command)
        self.assertIn("--swa-full-tokens-ratio 0.1", command)
        self.assertIn("--max-total-tokens 1235968", command)
        self.assertRegex(command, r"--max-running-requests 16(?:\s|$)")
        self.assertNotIn("--language-model-only", command, "the vision cut off")
        self.assertIn("--memory 28g --memory-swap 28g", command)
        self.assertIn("-e SGLANG_VLM_CACHE_SIZE_MB=2048 ", command, "a long video encoded again at each part of it read")
        self.assertIn("--kv-cache-dtype bf16", command)
        self.assertIn("--reasoning-parser muse", command)
        self.assertIn("--tool-call-parser muse", command)
        self.assertIn("--speculative-algorithm DFLASH", command)
        self.assertIn("--speculative-draft-model-quantization modelopt_fp4", command)
        self.assertIn("--speculative-draft-kv-cache-dtype bf16", command)
        self.assertIn("--speculative-num-draft-tokens 16", command)
        self.assertNotIn("--enable-multimodal", command)
        self.assertNotIn("DERISKED", command, "never the default")

    def test_its_container_makes_the_repositorys_fix_as_it_starts(self):
        """The image's detector read a tool argument whose schema says string as JSON when it could (lanes/sglang-start-muse.py
        says it): the unit mounts that file and the one that runs it, which the stage puts in place, as docker refuses a
        source that is not there."""
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cfg = self.home / ".config/qwen38"
        command = re.sub(r"\s+", " ", exec_command(self.output.read_text()))
        self.assertIn(f"--mount type=bind,source={cfg}/sglang-start-muse.py,target=/opt/alzeo/sglang-start.py,readonly "
                      f"--mount type=bind,source={cfg}/sglang-start.sh,"
                      f"target=/opt/nvidia/entrypoint.d/95-alzeo-sglang-start.sh,readonly {PINS['MUSE_IMAGE']} python3 -m ", command)
        for f in ("sglang-start-muse.py", "sglang-start.sh"):
            self.assertEqual((cfg / f).read_bytes(), (REPO / "lanes" / f).read_bytes())
        self.assertFalse((cfg / "sglang-start.py").exists(), "the Qwen lanes' fixes, which this lane does not mount")
        self.assertIn('SLANE_START_PY=sglang-start-muse.py\n', TEXT)
        self.assertIn('vlane_put_unit "$RENDER" "$CONFIG_DIR/sglang-start.sh" "$CONFIG_DIR/$SLANE_START_PY"\n', TEXT,
                      "a lane that serves with an older one is said and restarted for its proof")

    def test_the_unit_cache_reader_resolves_its_absolute_dflash_snapshot(self):
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        snap = (self.t / "hf" / "hub" /
                f"models--{PINS['MUSE_DRAFT_REPO'].replace('/', '--')}" / "snapshots" / PINS["MUSE_DRAFT_REV"])
        snap.mkdir(parents=True)
        (snap / "model.safetensors.index.json").write_text(
            '{"weight_map": {"weight": "model.safetensors"}}')
        (snap / "model.safetensors").write_bytes(b"weights")

        def cached():
            return subprocess.run(
                ["bash", "-c", f'. "{REPO}/lanes/lanes.sh"; draft_in_cache "$1"', "test", str(self.output)],
                capture_output=True, text=True,
                env={"PATH": "/usr/bin:/bin", "HOME": str(self.home), "HF_CACHE": str(self.t / "hf")},
                timeout=30,
            )

        self.assertEqual(cached().returncode, 0, "the host path mounted into the unit must be checked")
        (snap / "model.safetensors").unlink()
        self.assertNotEqual(cached().returncode, 0, "an incomplete snapshot must not count as cached")

    def test_it_refuses_a_64_gb_box_before_staging_a_unit(self):
        result = self.stage(memory_class="64")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("needs a 128 GB DGX Spark", result.stderr)
        self.assertFalse(self.output.exists())

    def test_the_unit_conflicts_with_every_other_gpu_lane(self):
        result = self.stage()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        head = self.output.read_text().split("[Service]")[0]
        conflicts = set(re.search(r"^Conflicts=(.*)$", head, re.M).group(1).split())
        after = set(re.search(r"^After=(.*)$", head, re.M).group(1).split())
        others = {path.name.removesuffix(".template") for path in (REPO / "systemd").glob("qwen38-*.service.template")
                  if re.search(r"^Conflicts=", path.read_text(), re.M)} - {
                      "qwen38-muse-glimmer.service", "qwen38-sglang-1m.service", "qwen38-sglang-64.service"}
        self.assertEqual(conflicts, others)
        self.assertLessEqual(conflicts, after)


    CHOICES = [(w, m) for w in oc_muse_glimmer.WINDOWS for m in oc_muse_glimmer.MEMORY if (w, m) != ("1m", "compact")]

    def test_each_window_and_memory_setting_reaches_the_command_and_is_named_in_the_unit(self):
        """The window of a request and the cache its requests share: what the unit runs, and the choice it names for the next
        update and the cockpit, whichever checkpoint it serves."""
        self.assertEqual(len(self.CHOICES), 11)
        for target in oc_muse_glimmer.TARGETS:
            for window, memory in self.CHOICES:
                with self.subTest(target=target, window=window, memory=memory):
                    result = self.stage(target=target, profile=(window, memory))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    unit = self.output.read_text()
                    command = re.sub(r"\s+", " ", exec_command(unit))
                    tokens, share, pool, ratio = oc_muse_glimmer.flags(window, memory)
                    self.assertIn(f"--context-length {tokens} --mem-fraction-static {share} --swa-full-tokens-ratio {ratio} "
                                  + (f"--max-total-tokens {pool} " if pool else "--max-running-requests "), command)
                    self.assertEqual("--max-total-tokens" in command, bool(pool))
                    host = oc_muse_glimmer.HOST_GIB[memory]
                    self.assertIn(f" --memory {host}g --memory-swap {host}g ", command)
                    self.assertEqual(oc_muse_glimmer.from_unit(unit), (window, memory))

    def test_an_update_and_a_switch_of_checkpoint_keep_the_choice(self):
        def chosen(**kw):
            result = self.stage(**kw)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return oc_muse_glimmer.from_unit(self.output.read_text())
        self.assertEqual(chosen(), ("1m", "shared"), "a new unit")
        self.assertEqual(chosen(profile=("256k", "compact")), ("256k", "compact"))
        shutil.copy(self.output, self.units / UNIT)
        self.assertEqual(chosen(), ("256k", "compact"))
        self.assertEqual(chosen(target="muse-glimmer-derisked"), ("256k", "compact"))
        self.assertEqual(chosen(profile=("1m", "dedicated")), ("1m", "dedicated"))
        # a unit from before the choices, and one that names none this version knows
        for section in ("", "\n[X-Alzeo]\nProfile=2m huge\n", "\n[X-Alzeo]\nProfile=1m compact\n", "\n# [X-Alzeo]\n# Profile=256k compact\n"):
            (self.units / UNIT).write_text("[Service]\nExecStart=/bin/true\n" + section)
            with self.subTest(section=section):
                self.assertEqual(chosen(), ("1m", "shared"))

    def test_a_choice_that_does_not_exist_is_refused_without_overwriting_the_unit(self):
        self.output.write_text("existing unit")
        for profile in (("1m", "compact"), ("2m", "shared"), ("256k", "huge"), ("256K", "shared")):
            with self.subTest(profile=profile):
                result = self.stage(profile=profile)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"1m takes shared or dedicated), got: {' '.join(profile)}", result.stderr)
                self.assertEqual(self.output.read_text(), "existing unit")

    def test_systemd_leaves_the_section_that_names_the_choice_alone(self):
        """systemd.unit(5): a section whose name begins with X- is ignored completely."""
        self.assertEqual(self.stage().returncode, 0)
        unit = self.output.read_text()
        self.assertEqual(unit.count("\n[X-Alzeo]\nProfile="), 1)
        self.assertLess(unit.index("[Install]"), unit.index("[X-Alzeo]"), "a key after it would belong to it")


class TheChoices(unittest.TestCase):
    """clients/oc-muse-glimmer.py: one table of the windows and the memory settings, for the installer, the switch, the clients
    and the cockpit."""

    def test_every_cache_holds_a_whole_request_of_its_window_with_the_clients_pair(self):
        """A cache the window does not fit in, less the 8 % of a pool the proxy never gives one prompt, has the proxy count every
        prompt against it, a video at the most one can cost (81,600 tokens): two clips of 4 s, 424 tokens in all, were refused at
        128K on a cache of 133,120 (review of v1.72.0). And the button that fits opencode's limits to the engine (oc-fit-limits.py)
        says of each cache what this table says."""
        for window, memory in TheStagedUnit.CHOICES:
            with self.subTest(window=window, memory=memory):
                tokens, prompt, answer = oc_muse_glimmer.pair(window, memory)
                _, _, pool, ratio = oc_muse_glimmer.flags(window, memory)
                self.assertLessEqual(prompt - 20000 + 43863 + answer, tokens)
                if pool:
                    self.assertGreaterEqual(int(pool * oc_fit_limits.USABLE), tokens)
                    self.assertEqual(oc_fit_limits.fit(pool, 0, tokens, (prompt, answer)), (prompt, answer))
                    # the sliding window's own pool: 16 requests at their most and two prefill chunks (SGLang's
                    # compute_swa_request_cap), and the ends of ten conversations the cache can take up again
                    self.assertGreaterEqual(int(pool * ratio), 16 * (2047 + 128 * 16 + 1 + 34) + 2 * 8192 + 10 * 2048)

    def test_a_larger_memory_setting_holds_more_and_only_the_largest_has_no_bound(self):
        for window, memory in TheStagedUnit.CHOICES:
            self.assertEqual(oc_muse_glimmer.flags(window, memory)[2] is None, memory == "dedicated")
        self.assertLess(max(oc_muse_glimmer.COMPACT_TOKENS.values()), oc_muse_glimmer.SHARED_TOKENS)

    def test_the_cockpit_is_given_the_same_choices(self):
        options = oc_muse_glimmer.window_options()
        self.assertEqual([(w, m) for w in options for m in options[w]["memory"]], TheStagedUnit.CHOICES)
        for window, memory in TheStagedUnit.CHOICES:
            tokens, prompt, answer = oc_muse_glimmer.pair(window, memory)
            own = options[window]["memory"][memory]
            self.assertEqual((options[window]["tokens"], options[window]["output"]), (tokens, answer))
            self.assertEqual((own["share"], own["pool"]), (float(oc_muse_glimmer.flags(window, memory)[1]), oc_muse_glimmer.flags(window, memory)[2]))
            self.assertEqual(own["compaction"], oc_fit_limits.v2_ceiling(prompt, prompt))
            self.assertEqual(own["compaction_v1"], prompt - 20000)

    def test_the_limits_table_reads_the_choice_from_the_unit(self):
        with tempfile.TemporaryDirectory(prefix="muse-glimmer-limits-") as directory:
            unit = pathlib.Path(directory) / "unit"
            for window, memory in TheStagedUnit.CHOICES:
                unit.write_text(f"[Install]\n\n[X-Alzeo]\nProfile={window} {memory}\n")
                for target in oc_muse_glimmer.TARGETS:
                    with self.subTest(window=window, memory=memory, target=target):
                        r = subprocess.run(["bash", str(REPO / "clients/oc-limits.sh"), target, "--from", str(unit)],
                                           capture_output=True, text=True, timeout=30)
                        _, prompt, answer = oc_muse_glimmer.pair(window, memory)
                        self.assertEqual((r.returncode, r.stdout.strip()), (0, f"{prompt} {answer} local, {window.upper()}"), r.stderr)


class TheServiceInstaller(unittest.TestCase):
    def test_failed_assistant_fetch_names_the_repository_without_assuming_a_token_will_help(self):
        source = (REPO / "lanes/vllm-lane.sh").read_text()
        start = source.index("vlane_fetch(){")
        fetch = source[start:source.index("\n}", start) + 2]
        start = TEXT.index("fetch_files(){")
        pair = TEXT[start:TEXT.index("\n}", start) + 2]
        with tempfile.TemporaryDirectory() as home:
            script = """
set -euo pipefail
die(){ echo "$*" >&2; exit 1; }
ckpt_fetch_user(){ echo 1000:1000; }
docker(){
  if [[ $* == *"$DRAFT_REPO"* ]]; then echo "HTTP 403" >&2; return 1; fi
  echo "cached main model"
}
HERE=$HOME
HF_CACHE=$HOME/cache
LOCAL_IMAGE=fixture
""" + fetch + "\n" + pair + "\nfetch_files\n"
            for prefix in ("MUSE", "MUSE_DERISKED"):
                with self.subTest(prefix=prefix):
                    env = {"PATH": "/usr/bin:/bin", "HOME": home, "MODEL": PINS[f"{prefix}_REPO"],
                           "MODEL_REV": PINS[f"{prefix}_REV"], "DRAFT_REPO": PINS["MUSE_DRAFT_REPO"],
                           "DRAFT_REV": PINS["MUSE_DRAFT_REV"]}
                    r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True,
                                       timeout=15, check=False)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("cached main model", r.stdout)
                    self.assertIn("HTTP 403", r.stderr)
                    self.assertIn(env["DRAFT_REPO"], r.stderr)
                    self.assertIn("Keep the existing cache", r.stderr)
                    self.assertNotIn("HF_TOKEN", r.stderr)

    def test_its_help_names_every_option_it_takes(self):
        result = subprocess.run(["bash", str(INSTALLER), "--help"], capture_output=True, text=True, timeout=30,
                                env={"PATH": "/usr/bin:/bin", "HOME": "/nonexistent"})
        self.assertEqual(result.returncode, 0, result.stderr)
        options = re.findall(r"^  (--[a-z-]+)\)", TEXT, re.M)
        self.assertEqual(len(options), 6, options)
        for option in options:
            self.assertIn(f"install-muse-glimmer.sh {option}", result.stdout)

    def test_main_installer_refuses_an_unknown_target_before_any_install_step(self):
        install = (REPO / "install.sh").read_text()
        start = install.index('case "$_ENV_MUSE_GLIMMER_TARGET" in')
        block = install[start:install.index("\nesac\n", start) + len("\nesac\n")]
        self.assertLess(start, install.index('\nstep "'))
        for target, accepted in (("", True), ("muse-glimmer", True), ("muse-glimmer-derisked", True), ("unverified-finetune", False)):
            with self.subTest(target=target):
                result = subprocess.run(
                    ["bash", "-c", 'die(){ echo "$*" >&2; exit 1; }\n' + block],
                    env={"PATH": "/usr/bin:/bin", "_ENV_MUSE_GLIMMER_TARGET": target},
                    capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                if not accepted:
                    self.assertIn("MUSE_GLIMMER_TARGET takes muse-glimmer (Meta Models' NVFP4) or muse-glimmer-derisked", result.stderr)

    def test_an_unknown_selector_does_not_prevent_uninstall(self):
        with tempfile.TemporaryDirectory(prefix="muse-glimmer-uninstall-") as directory:
            root = pathlib.Path(directory)
            home, units, hf, bin_ = (root / name for name in ("home", "units", "hf", "bin"))
            for path in (home / ".config/qwen38", units, hf, bin_):
                path.mkdir(parents=True)
            for name in ("sglang-start-muse.py", "sglang-start.py", "sglang-start.sh"):
                (home / ".config/qwen38" / name).write_text("installed\n")
            kept = [hf / "hub" / f"models--{PINS[v].replace('/', '--')}" for v in ("MUSE_REPO", "MUSE_DERISKED_REPO", "MUSE_DRAFT_REPO")]
            for path in kept:
                path.mkdir(parents=True)
            for tool in ("docker", "systemctl", "sudo"):
                executable = bin_ / tool
                executable.write_text(
                    '#!/bin/bash\n[ "$1" = is-enabled ] || [ "$1" = is-active ] && exit 1\n'
                    + ('exec "$@"\n' if tool == "sudo" else "exit 0\n")
                )
                executable.chmod(0o755)
            result = subprocess.run(
                ["bash", str(INSTALLER), "--uninstall"], capture_output=True, text=True, timeout=120,
                env={"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(home), "HF_CACHE": str(hf),
                     "LANES_UNIT_DIR": str(units), "QWEN38_MEMORY_CLASS": "128",
                     "MUSE_GLIMMER_TARGET": "unverified-finetune", "NO_COLOR": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("──", result.stdout + result.stderr)
            self.assertEqual({f.name for f in (home / ".config/qwen38").glob("sglang-start*")}, {"sglang-start.py", "sglang-start.sh"},
                             "its own file goes, the two the Qwen lanes mount stay")
            for path in kept:
                self.assertTrue(path.is_dir(), path)
                self.assertIn(f"checkpoint kept, delete it yourself for the space: rm -rf {path}", result.stdout)

    def test_temporary_unit_is_removed_after_install_success_or_failure(self):
        function = "install_service(){\n" + TEXT.split("install_service(){\n", 1)[1].split("\nfetch_files(){", 1)[0]
        with tempfile.TemporaryDirectory(prefix="muse-glimmer-install-") as directory:
            for status in (0, 29):
                with self.subTest(status=status):
                    script = "\n".join((
                        "set -euo pipefail",
                        "step(){ :; }",
                        "slane_service_files(){ :; }",
                        'render_unit(){ echo unit > "$1"; }',
                        f"vlane_put_unit(){{ return {status}; }}",
                        # the installer sets them above it
                        "MUSE_CACHES=(cache); CONFIG_DIR=config; SLANE_START_PY=start.py; TARGET=muse-glimmer",
                        function,
                        "install_service",
                    ))
                    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                            env={"PATH": "/usr/bin:/bin", "TMPDIR": directory}, timeout=30)
                    self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                    self.assertEqual(list(pathlib.Path(directory).iterdir()), [])


class WhatInstallShSaysOfItsCheckpoint(unittest.TestCase):
    """install.sh names the checkpoint the unit serves, its size and its clients' entry: a box serving Blackfrost AI's was
    offered Meta Models' at the end of each update, and its entry kept the name of the one before."""
    SH = (REPO / "install.sh").read_text()

    def test_the_summary_offers_the_checkpoint_the_box_serves_with_its_size(self):
        line = [ln.strip() for ln in self.SH.splitlines() if ln.strip().startswith('lane_line "Muse Glimmer')]
        self.assertEqual(line, ['lane_line "Muse Glimmer 1.5 30B" "$MUSE_GLIMMER_STATE" muse-glimmer "$MUSE_GLIMMER_POINT_CHOICE" '
                                '"$MUSE_GLIMMER_SIZE" "$MUSE_GLIMMER_UNIT_PATH"'])
        r = subprocess.run(["bash", "-c", f'. "{REPO}/lanes/lanes.sh"; for t in muse-glimmer muse-glimmer-derisked; do '
                                          f'muse_glimmer_size "$t" "{INSTALLER}"; done'], capture_output=True, text=True, timeout=30)
        image = -(-int(re.search(r"^IMAGE_GB=(\d+)$", TEXT, re.M).group(1)) * 2**30 // 10**9)     # GiB, as df counts it
        self.assertEqual(r.stdout.splitlines(), [f"{int(PINS[v]) + image} GB" for v in ("MUSE_GB", "MUSE_DERISKED_GB")], r.stderr)

    def follow(self, serves, choice, oc=1):
        """(what the run keeps, the switches it ran) once the lane's installer put in a unit for `serves`."""
        d = pathlib.Path(tempfile.mkdtemp(prefix="muse-glimmer-follow-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "lanes").mkdir()
        (d / "lanes/install-muse-glimmer.sh").write_text(TEXT)
        (d / "switch-model.sh").write_text(f'#!/bin/bash\necho "$*" >> "{d}/calls"\n')
        (d / "switch-model.sh").chmod(0o755)
        (d / UNIT).write_text(f"ExecStart=/bin/bash -c 'exec docker run x --model-path {PINS[serves]} --revision y --port 30000'\n")
        start = self.SH.index("muse_clients_follow(){")
        script = (f'set -eu\n. "{REPO}/lanes/lanes.sh"\nREPO_DIR="{d}"; MUSE_GLIMMER_UNIT_PATH="{d}/{UNIT}"; '
                  f'MUSE_GLIMMER_POINT_CHOICE={choice}; MUSE_GLIMMER_SIZE=x; OC_MUSE_GLIMMER={oc}\n'
                  + self.SH[start:self.SH.index("\n}\n", start) + 3]
                  + 'muse_clients_follow\necho "$MUSE_GLIMMER_POINT_CHOICE $MUSE_GLIMMER_SIZE"\n')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip(), (d / "calls").read_text() if (d / "calls").exists() else ""

    def test_the_clients_entry_follows_a_unit_that_names_the_other_checkpoint(self):
        self.assertEqual(self.follow("MUSE_DERISKED_REPO", "muse-glimmer"), ("muse-glimmer-derisked 93 GB", "muse-glimmer-derisked --clients\n"))
        self.assertEqual(self.follow("MUSE_REPO", "muse-glimmer-derisked"), ("muse-glimmer 85 GB", "muse-glimmer --clients\n"))
        self.assertEqual(self.follow("MUSE_DERISKED_REPO", "muse-glimmer", oc=0), ("muse-glimmer-derisked 93 GB", ""))
        self.assertEqual(self.follow("MUSE_DERISKED_REPO", "muse-glimmer-derisked"), ("muse-glimmer-derisked x", ""))

    def test_it_runs_whatever_the_lanes_installer_returned(self):
        for block in re.findall(r'(?ms)^( +)if \[ "\$WANT_MUSE_GLIMMER" -eq 1 \]; then\n(.*?)^\1fi$', self.SH):
            self.assertEqual(block[1].rstrip().splitlines()[-1].strip(), "muse_clients_follow")
        self.assertEqual(self.SH.count("\n    muse_clients_follow\n") + self.SH.count("\n      muse_clients_follow\n"), 2)


class TheClientConfiguration(unittest.TestCase):
    def test_managed_selection_recognizes_muse_but_not_a_custom_model(self):
        merge_spec = importlib.util.spec_from_file_location("oc_merge_limits", REPO / "clients/oc-merge-limits.py")
        merge = importlib.util.module_from_spec(merge_spec)
        merge_spec.loader.exec_module(merge)
        provider = oc_muse_glimmer.provider("http://127.0.0.1:30001/v1", "/tmp/key", 959000, 64000, "Muse")
        doc = {"model": "muse-glimmer/muse-glimmer-1.5-30b", "provider": {"muse-glimmer": provider}}
        self.assertTrue(merge.manages_selection("/tmp/muse-opencode.json", doc))
        doc["model"] = "muse-glimmer/custom"
        self.assertFalse(merge.manages_selection("/tmp/muse-opencode.json", doc))

    def test_opencode_exposes_the_context_and_only_verified_input_types(self):
        result = oc_muse_glimmer.provider("http://127.0.0.1:30001/v1", "/tmp/key", 959000, 64000, "Muse Glimmer")
        self.assertIn("NVFP4", result["name"])
        model = result["models"]["muse-glimmer-1.5-30b"]
        self.assertEqual(model["limit"], {"context": 959000, "input": 959000, "output": 64000})
        self.assertEqual(model["modalities"], {"input": ["text", "image"], "output": ["text"]})
        self.assertIs(model["attachment"], True)
        self.assertEqual(set(model["variants"]), {"xhigh", "high", "medium", "low"})
        for variant in model["variants"].values():
            self.assertIn(variant["chat_template_kwargs"]["reasoning_effort"], {"xhigh", "high", "medium", "low"})

    def test_the_pair_leaves_the_model_room_to_reason_and_answer_in_the_pool_and_the_window(self):
        """The model always reasons, in the answer's budget: 4,096 tokens for both cut every long answer, with no text at
        all when the reasoning filled them. The pair fits the pool less the proxy's 8 % and 10 % for a boot that gets
        less, and the window holds the prompt at opencode's compaction point, one worst step and the answer."""
        for target in ("muse-glimmer", "muse-glimmer-derisked"):      # one window, one pool asked
            result = subprocess.run(["bash", str(REPO / "clients/oc-limits.sh"), target], capture_output=True,
                                    text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            context, output = map(int, result.stdout.split()[:2])
            self.assertEqual((context, output), (959000, 64000), target)
        self.assertLessEqual(context + output, int(1235968 * 0.92 * 0.90))
        self.assertLessEqual(context - 20000 + 43863 + output, 1048576)

    def test_opencode_2_compacts_before_one_large_step_exhausts_the_pool_budget(self):
        result = subprocess.run(["bash", str(REPO / "clients/oc-limits.sh"), "muse-glimmer"], capture_output=True,
                                text=True, timeout=30, check=True)
        context, output = map(int, result.stdout.split()[:2])
        threshold = oc_fit_limits.v2_ceiling(context, context)
        self.assertEqual(threshold, 815150)
        self.assertLessEqual(threshold + oc_fit_limits.WORST_STEP + output, int(1235968 * 0.92 * 0.90))

    def test_the_fit_keeps_the_pair_on_the_pool_it_was_sized_on(self):
        """The automatic fit after a boot lands on the table's pair on that pool, and lowers the prompt, never the answer,
        on a smaller one. A window that cannot hold one worst step leaves no room at all, on every lane."""
        with tempfile.TemporaryDirectory(prefix="muse-glimmer-fit-") as directory:
            unit = pathlib.Path(directory) / "unit"
            unit.write_text("ExecStart=engine --context-length 1048576\n")
            with mock.patch.object(oc_fit_limits, "MUSE_GLIMMER_UNIT", unit):
                cap = oc_fit_limits.cap_for(SERVED, 1048576)
        self.assertEqual(cap, (959000, 64000))
        self.assertEqual(oc_fit_limits.fit(1235968, window=1048576, cap=cap), (959000, 64000))
        self.assertEqual(oc_fit_limits.fit(1000000, window=1048576, cap=cap), (764000, 64000))
        self.assertEqual(oc_fit_limits.fit(1235968, window=40000, cap=(959000, 32000)), (0, 32000))


class TheSwitch(unittest.TestCase):
    """./switch-model.sh muse-glimmer, run as written on a copy whose unit paths point at this test's folder: its
    checkpoint and its assistant fetched in its image, its unit rendered by its installer's --stage, the boot moved to it,
    opencode pointed at its provider, and nothing started or stopped."""

    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="muse-glimmer-switch-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = self.t / "home"
        self.cfg = self.home / ".config/qwen38"
        self.user = self.home / ".config/opencode"
        self.bin, self.units, repo = self.t / "bin", self.t / "units", self.t / "repo"
        for d in (self.cfg, self.user, self.bin, self.units, repo):
            d.mkdir(parents=True)
        (self.cfg / "api-key").write_text("test-key\n")
        text = (REPO / "switch-model.sh").read_text()
        for unit in ("qwen38-sglang.service", "qwen38-flash.service", UNIT):
            text = text.replace(f'"/etc/systemd/system/{unit}"', f'"{self.units}/{unit}"')
        self.script = repo / "switch-model.sh"
        self.script.write_text(text)
        self.script.chmod(0o755)
        for f in ("install.sh", "lanes.sh", "conformity.py", "boxmem.py", "ckpt-fetch.py", "install-muse-glimmer.sh", "sglang-lane.sh",
                  "sglang-start.sh", "sglang-start-muse.py", "vllm-lane.sh", UNIT + ".template", "oc-limits.sh",
                  "oc-muse-glimmer.py", "oc-fit-limits.py", "oc-merge-limits.py", "oc-permissions.py", "oc-point-default.py", "pi-gen.py"):
            shutil.copy(REPO / where(f), mkfile(repo / where(f)))
        self.unit = self.units / UNIT
        self.unit.write_text("[Service]\nExecStart=/bin/bash -c 'exec /usr/bin/docker run --rm --name qwen38-muse-glimmer \\\n"
                             f"  -v {self.t}/hf:/root/.cache/huggingface \\\n  {PINS['MUSE_IMAGE']} \\\n"
                             f"  python3 -m sglang.launch_server --model-path {PINS['MUSE_REPO']} --revision old'\n")
        (self.units / "qwen38-sglang.service").write_text("[Service]\n")
        self.oc = self.cfg / "opencode.json"
        self.oc.write_text(json.dumps({"model": "qwen38/qwen3.8-27b", "provider": {"qwen38": {
            "options": {"baseURL": "http://127.0.0.1:30001/v1"},
            "models": {"qwen3.8-27b": {"limit": {"context": 700000, "output": 200000}}}}}}))
        self.log = self.t / "calls.log"

    def switch(self, *args, active="none", target="muse-glimmer", deny_draft=False):
        """(rc, what it said, the calls it made), the 27B lane at boot; `active`: the unit systemd says is up, its engine
        still loading (nothing answers on its port)."""
        stub = {"docker": f'echo "docker $*" >> "{self.log}"\nexit 0',
                "systemctl": f'echo "systemctl $*" >> "{self.log}"\n'
                             'case "$*" in "is-enabled --quiet qwen38-sglang.service") exit 0 ;; '
                             f'"is-active --quiet {active}") exit 0 ;; esac\n'
                             'case "$1" in is-enabled|is-active|list-unit-files) exit 1 ;; esac\nexit 0',
                "sudo": f'echo "sudo $*" >> "{self.log}"\nexec "$@"',
                "curl": f'echo "curl $*" >> "{self.log}"\nexit 7',
                "sleep": f'echo "sleep $*" >> "{self.log}"\nexit 0',
                "df": "echo Avail; echo 500G"}
        if deny_draft:
            stub["docker"] = (f'echo "docker $*" >> "{self.log}"\n'
                              f'if [[ $* == *"{PINS["MUSE_DRAFT_REPO"]}"* ]]; then echo "HTTP 403" >&2; exit 1; fi\n'
                              'exit 0')
        for name, body in stub.items():
            (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.bin / name).chmod(0o755)
        self.log.unlink(missing_ok=True)
        r = subprocess.run([str(self.script), target, *args], capture_output=True, text=True, timeout=120,
                           env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "QWEN38_MEMORY_CLASS": "128"})
        return r.returncode, r.stdout + r.stderr, self.log.read_text() if self.log.exists() else ""

    def test_denied_assistant_leaves_the_previous_lane_and_client_configuration_in_place(self):
        before = self.unit.read_bytes(), self.oc.read_bytes()
        for target in ("muse-glimmer", "muse-glimmer-derisked"):
            with self.subTest(target=target):
                rc, out, calls = self.switch(target=target, deny_draft=True)
                self.assertNotEqual(rc, 0)
                self.assertIn("HTTP 403", out)
                self.assertIn(f"{PINS['MUSE_DRAFT_REPO']} could not be verified", out)
                self.assertIn("Keep the existing cache", out)
                self.assertNotIn("HF_TOKEN", out)
                self.assertEqual((self.unit.read_bytes(), self.oc.read_bytes()), before)
                self.assertNotRegex(calls, r"systemctl (enable|disable|start|stop|restart) qwen38-")

    def test_it_puts_in_its_unit_moves_the_boot_and_points_opencode_at_it(self):
        rc, out, calls = self.switch()
        self.assertEqual(rc, 0, out)
        self.assertIn(f"--model-path {PINS['MUSE_REPO']} --revision {PINS['MUSE_REV']} ", self.unit.read_text())
        self.assertFalse((self.cfg / (UNIT + ".switch-stage")).exists())
        fetches = [c for c in calls.splitlines() if c.startswith("docker run") and "/opt/qwen38/ckpt-fetch.py" in c]
        self.assertEqual(len(fetches), 2, calls)
        for call, repo, rev in ((fetches[0], "MUSE_REPO", "MUSE_REV"), (fetches[1], "MUSE_DRAFT_REPO", "MUSE_DRAFT_REV")):
            self.assertIn(f" {PINS['MUSE_IMAGE']} /opt/qwen38/ckpt-fetch.py {PINS[repo]} {PINS[rev]} --offline-first "
                          "--refs-main pin ", call)
        self.assertIn("sudo systemctl disable qwen38-sglang.service", calls)
        self.assertIn(f"sudo systemctl enable {UNIT}", calls)
        self.assertEqual((self.cfg / "text-lane").read_text().strip(), "qwen38-sglang.service")
        self.assertFalse(re.search(r"systemctl (start|stop|restart) qwen38-", calls), calls)
        cfg = json.loads(self.oc.read_text())
        self.assertEqual(cfg["model"], f"muse-glimmer/{SERVED}")
        self.assertEqual(cfg["provider"]["muse-glimmer"]["models"][SERVED]["limit"],
                         {"context": 959000, "input": 959000, "output": 64000})
        self.assertIn("qwen38", cfg["provider"])

    def test_a_switch_to_the_derisked_checkpoint_and_back(self):
        """The same lane, the same provider and served name: the unit, the fetch and the entry's name follow the choice."""
        for target, var, name in (("muse-glimmer-derisked", "MUSE_DERISKED", "Muse Glimmer 1.5 30B DERISKED NVFP4 + DFlash-2 (local, 1M)"),
                                  ("muse-glimmer", "MUSE", "Muse Glimmer 1.5 30B NVFP4 + DFlash-2 (local, 1M)")):
            with self.subTest(target=target):
                rc, out, calls = self.switch(target=target)
                self.assertEqual(rc, 0, out)
                self.assertIn(f"--model-path {PINS[var + '_REPO']} --revision {PINS[var + '_REV']} ", self.unit.read_text())
                self.assertIn(f"Switch queued: {PINS[var + '_REPO']} ({UNIT})", out)
                fetches = [c for c in calls.splitlines() if c.startswith("docker run") and "/opt/qwen38/ckpt-fetch.py" in c]
                self.assertEqual(len(fetches), 2, calls)
                self.assertIn(f" /opt/qwen38/ckpt-fetch.py {PINS[var + '_REPO']} {PINS[var + '_REV']} ", fetches[0])
                self.assertIn(f"--need-gb {PINS[var + '_GB']} ", fetches[0])
                self.assertIn(f" /opt/qwen38/ckpt-fetch.py {PINS['MUSE_DRAFT_REPO']} {PINS['MUSE_DRAFT_REV']} ", fetches[1])
                cfg = json.loads(self.oc.read_text())
                self.assertEqual(cfg["model"], f"muse-glimmer/{SERVED}")
                self.assertEqual(cfg["provider"]["muse-glimmer"]["models"][SERVED]["name"], name)

    def entry(self):
        cfg = json.loads(self.oc.read_text())
        m = cfg["provider"]["muse-glimmer"]["models"][SERVED]
        return cfg["model"], m["limit"]["context"], m["limit"]["output"], m["name"]

    def test_a_window_and_a_memory_setting_reach_the_unit_and_the_clients_and_stay(self):
        default = f"muse-glimmer/{SERVED}"
        rc, out, _ = self.switch("--profile", "256k", "compact")
        self.assertEqual(rc, 0, out)
        self.assertEqual(oc_muse_glimmer.from_unit(self.unit.read_text()), ("256k", "compact"))
        self.assertIn("--context-length 262144 ", self.unit.read_text())
        self.assertEqual(self.entry(), (default, 173000, 64000, "Muse Glimmer 1.5 30B NVFP4 + DFlash-2 (local, 256K)"))
        # an entry already there follows the next choice, and a switch that names none keeps the unit's
        rc, out, _ = self.switch("--profile", "1m", "dedicated")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.entry(), (default, 959000, 64000, "Muse Glimmer 1.5 30B NVFP4 + DFlash-2 (local, 1M)"))
        rc, out, _ = self.switch(target="muse-glimmer-derisked")
        self.assertEqual(rc, 0, out)
        self.assertEqual(oc_muse_glimmer.from_unit(self.unit.read_text()), ("1m", "dedicated"))
        self.assertEqual(self.entry()[1:], (959000, 64000, "Muse Glimmer 1.5 30B DERISKED NVFP4 + DFlash-2 (local, 1M)"))

    def test_a_choice_that_does_not_exist_changes_nothing(self):
        before = self.unit.read_text(), self.oc.read_text()
        for args, said in ((("--profile", "1m", "compact"), "1m takes shared or dedicated), got: 1m compact"),
                           (("--profile", "256k"), "--profile takes a window and a memory setting"),
                           (("--profile", "9k", "shared"), "got: 9k shared")):
            with self.subTest(args=args):
                rc, out, calls = self.switch(*args)
                self.assertNotEqual(rc, 0)
                self.assertIn(said, out)
                self.assertEqual((self.unit.read_text(), self.oc.read_text(), calls), (*before, ""))
        rc, out, calls = self.switch("--profile", "256k", "compact", target="stock")
        self.assertNotEqual(rc, 0)
        self.assertIn("--profile is for muse-glimmer and muse-glimmer-derisked", out)

    def test_the_clients_alone_follow_the_unit_and_the_default_stays(self):
        """./switch-model.sh muse-glimmer --clients, which the cockpit runs before a restart of a lane that is not the boot one,
        and install.sh after its installer put in a unit for the other checkpoint."""
        self.assertEqual(self.switch()[0], 0)
        cfg = json.loads(self.oc.read_text())
        cfg["model"], keep = "qwen38/qwen3.8-27b", cfg["compaction"]
        self.oc.write_text(json.dumps(cfg))
        self.unit.write_text(self.unit.read_text().replace("Profile=1m shared", "Profile=512k compact"))
        rc, out, calls = self.switch("--clients")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.entry(), ("qwen38/qwen3.8-27b", 435000, 64000, "Muse Glimmer 1.5 30B NVFP4 + DFlash-2 (local, 512K)"))
        self.assertEqual(json.loads(self.oc.read_text())["compaction"], keep, "sized for the model opencode starts on")
        self.assertNotRegex(calls, r"docker run|systemctl (enable|disable|start|stop|restart) qwen38-")
        rc, out, _ = self.switch("--clients", target="muse-glimmer-derisked")
        self.assertNotEqual(rc, 0)
        self.assertIn("./switch-model.sh muse-glimmer --clients", out)

    def test_the_checkpoint_switched_to_is_recorded_as_the_operators_choice(self):
        block = self.script.read_text().split('if [ "$CHOICE" = "muse-glimmer" ] || [ "$CHOICE" = "muse-glimmer-derisked" ]; then')[1]
        self.assertIn('lanes/conformity.py" choose --config-dir "$CONFIG_DIR" --repo-dir "$REPO_DIR" \\\n    MUSE_GLIMMER_TARGET "$CHOICE"',
                      block.split("\nfi\n")[0])

    def test_a_switch_while_its_engine_loads_writes_the_same_limits_and_waits_for_nothing(self):
        """Its window is its unit's, one value. A switch run again while the engine loaded wrote 24,000 tokens, and a
        compaction that keeps 1,000, then waited for the engine."""
        self.assertEqual(self.switch()[0], 0)
        ready = self.oc.read_text()
        self.assertIn("234000", ready, "a compaction keeps a quarter of its point (oc-limits.sh --preserve)")
        rc, out, calls = self.switch(active=UNIT)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.oc.read_text(), ready)
        self.assertNotRegex(calls, r"(?m)^(curl|sleep) ")

    def test_an_opencode_file_it_cannot_read_is_said_and_the_switch_ends_well(self):
        """The cockpit stops a Load at its first step that fails: the boot had moved to this lane, and the lane never
        loaded."""
        (self.user / "opencode.json").write_text("{ not json")
        rc, out, calls = self.switch()
        self.assertEqual(rc, 0, out)
        self.assertIn(f"NOTE: could not update {self.user}/opencode.json", out)
        self.assertIn(f"sudo systemctl enable {UNIT}", calls)
        self.assertEqual(json.loads(self.oc.read_text())["model"], f"muse-glimmer/{SERVED}")

    def test_with_no_unit_installed_it_says_how_to_install_it_and_changes_nothing(self):
        self.unit.unlink()
        for target, said in (("muse-glimmer", "Install it once: ./install.sh --with-muse-glimmer (about 20 GB"),
                             ("muse-glimmer-derisked", "MUSE_GLIMMER_TARGET=muse-glimmer-derisked ./install.sh --with-muse-glimmer (about 28 GB")):
            with self.subTest(target=target):
                rc, out, calls = self.switch(target=target)
                self.assertNotEqual(rc, 0)
                self.assertIn(said, out)
                self.assertNotIn("docker run", calls)
                self.assertNotIn("sudo", calls)


if __name__ == "__main__":
    unittest.main()

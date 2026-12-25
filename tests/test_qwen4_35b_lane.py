#!/usr/bin/env python3
"""The Qwen4 35B-A3B lane (install-qwen4-35b.sh): the unit its --stage writes for a switch, the room its fetch asks, what
its --uninstall removes and keeps, its switch, and its clients' pair, provider and efforts (the proxy's part is
test_proxy_qwen4_effort.py's).

--stage runs the installer as written, in a throwaway home, with no sudo and no docker. The uninstall block runs whole
against a fake unit folder and a fake config directory, sudo, systemctl and docker stubs writing down every call, as in
test_inkling_lane.py."""
import importlib.util
import json
import math
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import glob, mkfile, where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "lanes/install-qwen4-35b.sh").read_text()
PINS = {k: v.strip('"') for k, v in (ln.split("=", 1) for ln in TEXT.splitlines()
                                       if ln.startswith("QWEN4_35B_") and "=" in ln)}
SERVED = "qwen4-35b-a3b"
# the least KV cache the reference box's engine held with the unit's flags (max_total_num_tokens, 2026-12-04)
POOL = 1278336
WINDOW = 1048576


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, REPO / where(rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def exec_command(unit: str) -> str:
    """The ExecStart command as bash runs it: systemd joins the lines a backslash ends."""
    line = unit[unit.index("ExecStart=/bin/bash -c '") + len("ExecStart=/bin/bash -c '"):]
    return line[:line.index("'\nExecStop=")].replace("\\\n", " ")


class TheStagedUnit(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-35b-stage-"))
        self.home = self.t / "home"
        self.cfg = self.home / ".config" / "qwen38"
        self.cfg.mkdir(parents=True)
        (self.cfg / "api-key").write_text("test-key\n")
        self.units = self.t / "units"
        self.units.mkdir()
        self.hf = self.t / "hf"
        self.out = self.t / "stage.service"

    def tearDown(self):
        shutil.rmtree(self.t, ignore_errors=True)

    def stage(self, **env):
        e = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "HF_CACHE": str(self.hf), "LANES_UNIT_DIR": str(self.units),
             "QWEN38_MEMORY_CLASS": "128", **env}
        r = subprocess.run(["bash", str(REPO / "lanes/install-qwen4-35b.sh"), "--stage", str(self.out)],
                           capture_output=True, text=True, env=e, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def test_the_unit_is_whole_and_serves_the_pinned_checkpoint_on_its_own_image(self):
        rc, out = self.stage()
        self.assertEqual(rc, 0, out)
        unit = self.out.read_text()
        self.assertNotRegex(unit, r"__[A-Z][A-Z0-9_]*__", "a placeholder left")
        cmd = exec_command(unit)
        self.assertEqual(PINS["QWEN4_35B_IMAGE"],
                         "lmsysorg/sglang@sha256:ee7b5f2e97a68a122f172f26bbb6bc76f7f3e505999f302059364fd4d44eefaf",
                         "the arm64 build of lmsysorg/sglang:qwen4 the reference box ran")
        self.assertIn(f" {PINS['QWEN4_35B_IMAGE']} ", cmd)
        self.assertIn(f"--model-path {PINS['QWEN4_35B_REPO']} --revision {PINS['QWEN4_35B_REV']} ", cmd)
        self.assertIn(f"--served-model-name {SERVED} ", cmd)
        self.assertIn(f"-v {self.hf}:/root/.cache/huggingface ", cmd)
        self.assertIn("--host 127.0.0.1 --port 30000", cmd)

    def test_the_lane_pages_serving_command_is_the_units(self):
        """docs/qwen4-35b-lane.md gave the unit's command with the recipe's share of 0.65 after the unit moved to 0.72
        (code review of v1.62.0): each flag it shows is the rendered unit's, with the unit's value."""
        self.assertEqual(self.stage()[0], 0)
        unit = exec_command(self.out.read_text()).split()
        page = (REPO / "docs" / "qwen4-35b-lane.md").read_text()
        block = page.split("## The serving command", 1)[1].split("```", 2)[1]
        block = (block.replace("--speculative-draft-model-revision <pinned sha>",
                               "--speculative-draft-model-revision " + PINS["QWEN4_35B_DRAFT_REV"])
                 .replace("<pinned sha>", PINS["QWEN4_35B_REV"]))
        shown = block.replace("\\\n", " ").split()
        flags = [i for i, w in enumerate(shown) if w.startswith("--") and w not in ("--host", "--port")]
        self.assertGreater(len(flags), 20)
        for i in flags:
            value = shown[i + 1] if i + 1 < len(shown) and not shown[i + 1].startswith("--") else None
            self.assertIn(shown[i], unit, f"{shown[i]} is not the unit's")
            if value is not None:
                self.assertEqual(unit[unit.index(shown[i]) + 1], value, f"{shown[i]} has another value in the unit")
        # and the page shows every flag the unit gives the server
        served = unit[unit.index("sglang.launch_server") + 1:]
        self.assertEqual(sorted({w for w in served if w.startswith("--")} - set(shown)), [])

    def test_it_reads_qwens_tokenizer_from_its_checkpoint(self):
        """Qwen's Qwen4Tokenizer (its code, --trust-remote-code), as RadixArk's checkpoint carries it, the cookbook's
        recipe: no tokenizer of another repository, which another fetch would have to bring."""
        self.assertEqual(self.stage()[0], 0)
        cmd = exec_command(self.out.read_text())
        self.assertIn(" --trust-remote-code ", cmd)
        # by its folder in the cache the unit mounts, at the pinned revision: named by repository and commit, the
        # engine asked the Hub for the repository's tree at its start and failed offline (OfflineModeIsEnabled,
        # 2026-12-04), where its campaigns had passed the checkpoint by its folder
        repo, rev = PINS["QWEN4_35B_REPO"], PINS["QWEN4_35B_REV"]
        self.assertIn(f" --tokenizer-path /root/.cache/huggingface/hub/models--{repo.replace('/', '--')}/snapshots/{rev} ", cmd)
        self.assertIn(":/root/.cache/huggingface ", cmd, "the cache mounted where the tokenizer's folder is named")
        self.assertNotRegex(cmd, r"-e HF_(HOME|HUB_CACHE)=", "the cache moved inside the container")
        self.assertIn(f" --model-path {repo} --revision {rev} ", cmd, "the weights still by name and revision")
        # transformers copies the tokenizer's code into the lane's cache, not into the Hugging Face cache it mounts
        self.assertIn("-e HF_MODULES_CACHE=/cache/hf_modules ", cmd)

    def test_its_caches_are_kept_from_one_start_to_the_next_and_made_as_this_user(self):
        """The kernels SGLang, FlashInfer and Triton compile and tune at the first start, and the tokenizer's code: the
        lane's own folders, made by the user, not by docker as root."""
        self.assertEqual(self.stage()[0], 0)
        cmd = exec_command(self.out.read_text())
        self.assertIn(f"-v {self.home}/.config/qwen38/qwen4-35b-cache:/cache ", cmd)
        self.assertIn(f"-v {self.home}/.config/qwen38/qwen4-35b-cache/sglang:/root/.cache/sglang ", cmd)
        for d in ("sglang", "hf_modules"):
            self.assertTrue((self.cfg / "qwen4-35b-cache" / d).is_dir(), d)

    def test_it_serves_the_cookbooks_dgx_spark_recipe_with_its_dflash2_draft(self):
        """The DFlash2 arm of the cookbook's DGX Spark recipe for the NVFP4 checkpoint (SGLang's
        docs/src/snippets/configs/Qwen/qwen4.jsx, read 2026-12-04), the draft named by its pinned repository and revision,
        and the target's KV cache in FP8: with the draft's in BF16, SGLang left the target's in BF16 too, 612,672 tokens
        at the recipe's share, less than the window; in FP8, 1,062,464 (2026-12-04)."""
        self.assertEqual(self.stage()[0], 0)
        cmd = re.sub(r"\s+", " ", exec_command(self.out.read_text()))
        for flag in ("--tp 1", "--qsa-indexer-dtype fp8_e4m3", "--linear-attn-prefill-backend flashinfer",
                     "--linear-attn-decode-backend flashinfer", "--mamba-ssm-dtype bfloat16", "--no-ple-offload-embedding",
                     "--mem-fraction-static 0.72", "--kv-cache-dtype fp8_e4m3", "--speculative-algorithm DFLASH",
                     f"--speculative-draft-model-path {PINS['QWEN4_35B_DRAFT_REPO']}",
                     f"--speculative-draft-model-revision {PINS['QWEN4_35B_DRAFT_REV']}",
                     "--speculative-dflash-block-size 8", "--speculative-draft-kv-cache-dtype bf16",
                     "--speculative-use-block-verification"):
            self.assertIn(f" {flag} ", f" {cmd} ", flag)
        # the MTP head of the checkpoint drafts no more, and the model's own window
        self.assertNotIn("NEXTN", cmd)
        self.assertNotIn("--speculative-num-steps", cmd)
        self.assertNotIn("--context-length", cmd)

    def test_its_parsers_are_the_recipes_and_it_takes_no_template(self):
        self.assertEqual(self.stage()[0], 0)
        cmd = exec_command(self.out.read_text())
        self.assertIn("--reasoning-parser qwen4 --tool-call-parser qwen4 ", cmd)
        self.assertNotIn("--chat-template", cmd, "Qwen's tokenizer renders the conversation itself")

    def test_the_key_is_on_no_command_line_and_every_belt_of_an_sglang_lane_is_there(self):
        self.assertEqual(self.stage()[0], 0)
        unit = self.out.read_text()
        cmd = exec_command(unit)
        self.assertNotIn("--api-key", cmd)
        self.assertNotIn("test-key", unit)
        self.assertIn("--config /out/engine-secrets.yaml ", cmd)
        self.assertIn(f"--mount type=bind,source={self.home}/.config/qwen38/engine-secrets.yaml,"
                      "target=/out/engine-secrets.yaml,readonly ", cmd)
        self.assertIn(f"ExecStartPre=/bin/bash {self.home}/.config/qwen38/engine-secrets.sh\n", unit)
        self.assertIn(f"ExecStartPre=/bin/bash {self.home}/.config/qwen38/engine-preflight.sh qwen38-qwen4-35b.service\n", unit)
        for env in ("HF_HUB_OFFLINE=1", "SGLANG_ENABLE_REQUEST_HEADER_OVERRIDES=1", "SGLANG_ENABLE_HEALTH_ENDPOINT_GENERATION=0",
                    "SGLANG_DISTRIBUTED_INIT_METHOD_OVERRIDE=file:///tmp/sglang-rdv", "GLOO_SOCKET_IFNAME=lo",
                    "NCCL_SOCKET_IFNAME=lo"):
            self.assertIn(f"-e {env} ", cmd, env)
        for flag in ("--sleep-on-idle", "--enable-metrics", "--enable-cache-report"):
            self.assertIn(f"{flag} ", cmd, flag)

    def test_its_container_starts_with_the_repositorys_fixes_which_the_stage_puts_in_place(self):
        """The literal text "<image>" in a conversation got HTTP 400 at the next real image (lanes/sglang-start.py says
        why): the container makes the fixes as it starts (the image's entrypoint sources sglang-start.sh, which runs
        sglang-start.py from /opt/alzeo), both mounted read-only from the config directory, where the stage puts them for a
        Load whose clone moved ahead of its last install, since docker refuses a --mount whose source is not there."""
        (self.cfg / "sglang-start.py").write_text("an older copy\n")
        self.assertEqual(self.stage()[0], 0)
        cmd = re.sub(r"\s+", " ", exec_command(self.out.read_text()))
        self.assertIn(f"--mount type=bind,source={self.home}/.config/qwen38/sglang-start.py,target=/opt/alzeo/sglang-start.py,"
                      f"readonly --mount type=bind,source={self.home}/.config/qwen38/sglang-start.sh,"
                      f"target=/opt/nvidia/entrypoint.d/95-alzeo-sglang-start.sh,readonly {PINS['QWEN4_35B_IMAGE']} "
                      "python3 -m sglang.launch_server ", cmd)
        self.assertNotIn("--entrypoint", cmd)
        for f in ("sglang-start.py", "sglang-start.sh"):
            self.assertEqual((self.cfg / f).read_bytes(), (REPO / "lanes" / f).read_bytes(), f)

    def test_dealignais_unit_reads_its_own_snapshot_tokenizer_included(self):
        """dealignai's checkpoint carries Qwen's tokenizer, byte for byte the files of Qwen/Qwen4-35B-A3B: its unit reads
        the weights and the tokenizer in its own snapshot, as the standard unit does, and needs no other repository (a
        tokenizer read in RadixArk's snapshot left a box that never fetched RadixArk's checkpoint unable to switch
        offline, and a deletion of it in Library unseen: review of pull request #89)."""
        rc, out = self.stage(QWEN4_35B_TARGET="qwen4-35b-uncensored")
        self.assertEqual(rc, 0, out)
        cmd = re.sub(r"\s+", " ", exec_command(self.out.read_text()))
        repo, rev = PINS["QWEN4_35B_UNC_REPO"], PINS["QWEN4_35B_UNC_REV"]
        self.assertIn(f"--model-path {repo} --revision {rev} ", cmd)
        self.assertIn(f"--tokenizer-path /root/.cache/huggingface/hub/models--{repo.replace('/', '--')}/snapshots/{rev} ", cmd)
        self.assertNotIn("RadixArk--Qwen4-35B-A3B-NVFP4", cmd)

    def test_its_unit_goes_in_with_every_file_of_the_config_folder_it_mounts(self):
        """vlane_put_unit compares the files it is given with the start of a lane that serves: one the unit mounts and
        the call leaves out is never seen as newer, and an update that changes it alone says nothing and proves the
        engine that still runs the older one (review of v1.64.5: the two start files of v1.64.4)."""
        self.assertEqual(self.stage()[0], 0)
        mounted = set(re.findall(r"source=[^,\s]*/\.config/qwen38/([A-Za-z0-9._-]+)", self.out.read_text()))
        self.assertTrue({"sglang-start.sh", "sglang-start.py"} <= mounted, mounted)
        # but the key's file: engine-secrets.sh writes it before every start of every lane (ExecStartPre), so a key
        # changed reaches the engine at its next start, and no lane's installer hands it to vlane_put_unit
        mounted.discard("engine-secrets.yaml")
        call = re.search(r"^  vlane_put_unit (.*)$", TEXT.split("install_service(){", 1)[1], re.M).group(1)
        for name in sorted(mounted):
            self.assertIn(f'"$CONFIG_DIR/{name}"', call, name)

    def test_the_end_of_the_install_names_the_checkpoint_the_box_serves(self):
        """Its line in the summary of an install offers the switch to the checkpoint the box serves: a box serving the
        checkpoint of dealignai's was told ./switch-model.sh qwen4-35b, which replaces it (review of v1.64.5)."""
        line = [ln for ln in (REPO / "install.sh").read_text().splitlines() if ln.strip().startswith('lane_line "Qwen4 35B')]
        self.assertEqual(len(line), 1, line)
        # $1 label, $2 state, $3 its flag, $4 its switch target (lane_line in install.sh)
        self.assertEqual(shlex.split(line[0])[4], "$QWEN4_35B_POINT_CHOICE")

    def test_its_engine_is_the_one_engine_on_the_box(self):
        self.assertEqual(self.stage()[0], 0)
        head = self.out.read_text().split("[Service]")[0]
        conflicts = set(re.search(r"^Conflicts=(.*)$", head, re.M).group(1).split())
        after = set(re.search(r"^After=(.*)$", head, re.M).group(1).split())
        others = {f"{t.name[:-len('.template')]}" for t in glob("qwen38-*.service.template")
                  if re.search(r"^Conflicts=", t.read_text(), re.M)} - {"qwen38-qwen4-35b.service", "qwen38-sglang-1m.service",
                                                                         "qwen38-sglang-64.service"}
        self.assertEqual(conflicts, others)
        self.assertLessEqual(conflicts, after)

    def test_with_no_file_to_write_to_it_refuses(self):
        e = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "LANES_UNIT_DIR": str(self.units)}
        r = subprocess.run(["bash", str(REPO / "lanes/install-qwen4-35b.sh"), "--stage"], capture_output=True, text=True, env=e,
                           timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--stage takes the file to write the unit to", r.stderr)


class TheRoomItsFetchAsks(unittest.TestCase):
    def test_the_repositorys_size_rounded_up(self):
        """QWEN4_35B_GB is what the fetch asks room for and what the help and the cockpit say it downloads: the
        checkpoint's and the draft's files at their revisions, written above it, together, rounded up to the GB."""
        m = re.search(r"^# The two repositories at these revisions, ([\d,]+) and ([\d,]+) bytes .*\n(?:#.*\n)*QWEN4_35B_GB=\"(\d+)\"$",
                      TEXT, re.M)
        self.assertIsNotNone(m, "install-qwen4-35b.sh: no measure of the two repositories above QWEN4_35B_GB")
        self.assertEqual(int(m.group(3)), math.ceil(sum(int(m.group(i).replace(",", "")) for i in (1, 2)) / 1e9))
        gb = m.group(3)
        js = (REPO / "dashboard" / "static" / "js" / "base.js").read_text()
        self.assertIsNotNone(re.search(rf"^  'qwen4-35b': '[^']*The first switch downloads about {gb} GB\.'(?:}};|,)$", js,
                                       re.M), "base.js's note says another size")

    def test_the_image_at_its_pulls_peak_rounded_up_as_df_counts_it(self):
        """IMAGE_GB is the image unpacked and its download kept beside it by the containerd store, in GiB, times 1.02,
        rounded up, plus one: the rule install-lfm3.sh counts its image by."""
        m = re.search(r"^# Its pull at its peak: ([\d.]+) GB unpacked .* and ([\d.]+) GB to download .*\n(?:#.*\n)*IMAGE_GB=(\d+)$",
                      TEXT, re.M)
        self.assertIsNotNone(m, "install-qwen4-35b.sh: no measure of the image above IMAGE_GB")
        gib = (float(m.group(1)) + float(m.group(2))) * 1e9 / 2 ** 30
        self.assertEqual(int(m.group(3)), math.ceil(gib * 1.02) + 1)
        sh = (REPO / "install.sh").read_text()
        total = int(PINS["QWEN4_35B_GB"]) + int(m.group(3))
        self.assertIn(f"--no-qwen4-35b        leave the Qwen4 35B-A3B lane (SGLang, {total} GB)", sh)
        self.assertIn('lane_line "Qwen4 35B  " "$QWEN4_35B_STATE" qwen4-35b "$QWEN4_35B_POINT_CHOICE" "$QWEN4_35B_SIZE"', sh)
        # the size of the checkpoint the box serves: dealignai's is a GB larger (review of v1.64.5)
        out = subprocess.run(["bash", "-c", f'. "{REPO}/lanes/lanes.sh"; inst="{REPO}/lanes/install-qwen4-35b.sh"; '
                              'qwen4_35b_size qwen4-35b "$inst"; qwen4_35b_size qwen4-35b-uncensored "$inst"'],
                             capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"}).stdout.split("\n")
        self.assertEqual(out[:2], [f"{total} GB", f"{int(PINS['QWEN4_35B_UNC_GB']) + int(m.group(3))} GB"])


class TheFetch(unittest.TestCase):
    def test_the_checkpoint_and_its_draft_are_pinned_as_refs_main(self):
        """RadixArk's checkpoint and its DFlash2 draft by their revisions, refs/main pointed at each: the unit names both
        revisions and runs offline, and SGLang's speculative hook reads the draft's config by its name, through refs/main,
        which a download by commit never writes (as the Liquid AI LFM2.5 24B-A2B lane's draft). The installer fetches the
        two, the switch the two in one loop."""
        self.assertIn('vlane_fetch "$MODEL" "$MODEL_REV" pin', TEXT)
        self.assertIn('vlane_fetch "$QWEN4_35B_DRAFT_REPO" "$QWEN4_35B_DRAFT_REV" pin', TEXT)
        self.assertEqual(TEXT.count("vlane_fetch "), 2)
        self.assertIn('vlane_room "$QWEN4_35B_IMAGE" "$MODEL" "$QWEN4_35B_DRAFT_REPO"', TEXT)
        block = (REPO / "switch-model.sh").read_text().split('if [ "$CHOICE" = "qwen4-35b" ] || [ "$CHOICE" = "qwen4-35b-uncensored" ]; then')[1].split("\nfi\n")[0]
        self.assertIn('"$QWEN4_35B_REPO $QWEN4_35B_REV $QWEN4_35B_GB" "$QWEN4_35B_DRAFT_REPO $QWEN4_35B_DRAFT_REV 1"', block)
        self.assertIn('"$QWEN4_35B_R" "$QWEN4_35B_V" --offline-first --refs-main pin', block)
        self.assertEqual(block.count("docker run --rm --init"), 1)


class TheTargetGiven(unittest.TestCase):
    """QWEN4_35B_TARGET: refused by install.sh before its first step when it names no checkpoint, and no obstacle to
    removing the lane (review of v1.64.5: refused only by the lane's installer, once the rest was installed, and before
    its --uninstall too)."""

    def test_install_sh_refuses_another_value_before_its_first_step(self):
        sh = (REPO / "install.sh").read_text()
        start = sh.index("# and the Qwen4 35B-A3B lane's, refused here")
        block = sh[start:sh.index("\nesac\n", start) + len("\nesac\n")]
        self.assertLess(start, sh.index('\nstep "'), "refused after a step began")
        for value, ok in (("", True), ("qwen4-35b", True), ("qwen4-35b-uncensored", True), ("uncensored", False)):
            with self.subTest(value=value):
                r = subprocess.run(["bash", "-c", 'die(){ echo "DIE: $*"; exit 1; }\n'
                                    f'_ENV_QWEN4_35B_TARGET="{value}"\n' + block + "echo PASSED\n"],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual("PASSED" in r.stdout, ok, r.stdout + r.stderr)
                if not ok:
                    self.assertIn("QWEN4_35B_TARGET takes qwen4-35b (RadixArk's NVFP4) or qwen4-35b-uncensored", r.stdout)

    def test_a_stray_value_does_not_stop_an_uninstall(self):
        d = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-35b-stray-"))
        self.addCleanup(shutil.rmtree, d, True)
        units, home, hf, bin_ = d / "units", d / "home", d / "hf", d / "bin"
        for x in (units, home / ".config/qwen38", hf, bin_):
            x.mkdir(parents=True)
        for tool in ("docker", "systemctl", "sudo"):
            (bin_ / tool).write_text('#!/bin/bash\n[ "$1" = is-enabled ] || [ "$1" = is-active ] && exit 1\n'
                                     + ('exec "$@"\n' if tool == "sudo" else "exit 0\n"))
            (bin_ / tool).chmod(0o755)
        r = subprocess.run(["bash", str(REPO / "lanes/install-qwen4-35b.sh"), "--uninstall"], capture_output=True, text=True,
                           timeout=120, env={"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(home), "HF_CACHE": str(hf),
                                             "LANES_UNIT_DIR": str(units), "QWEN38_MEMORY_CLASS": "128",
                                             "QWEN4_35B_TARGET": "uncensored"})
        self.assertNotIn("QWEN4_35B_TARGET takes", r.stdout + r.stderr)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TheClientsFollow(unittest.TestCase):
    """install.sh's qwen4_clients_follow, once the lane's installer has run: the unit names the other checkpoint now,
    ./switch-model.sh <it> --clients renames the entry and the end of the install offers it with its size; the same
    checkpoint, nothing runs (review of v1.64.5)."""

    def follow(self, unc, choice, oc=1):
        d = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-35b-follow-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "lanes").mkdir()
        (d / "lanes/install-qwen4-35b.sh").write_text(TEXT)
        log = d / "switch.log"
        (d / "switch-model.sh").write_text(f'#!/bin/bash\necho "$*" >> "{log}"\n')
        (d / "switch-model.sh").chmod(0o755)
        repo = PINS["QWEN4_35B_UNC_REPO"] if unc else PINS["QWEN4_35B_REPO"]
        unit = d / "qwen38-qwen4-35b.service"
        unit.write_text(f"# a header naming --model-path {PINS['QWEN4_35B_UNC_REPO']} --revision x\n"
                        f"ExecStart=/bin/bash -c 'exec docker run x --model-path {repo} --revision y --port 30000'\n")
        sh = (REPO / "install.sh").read_text()
        start = sh.index("qwen4_clients_follow(){")
        fn = sh[start:sh.index("\n}\n", start) + 3]
        r = subprocess.run(["bash", "-c", f'set -eu\n. "{REPO}/lanes/lanes.sh"\nREPO_DIR="{d}"\n'
                            f'QWEN4_35B_UNIT_PATH="{unit}"\nQWEN4_35B_POINT_CHOICE={choice}\nQWEN4_35B_SIZE=x\nOC_QWEN4_35B={oc}\n' + fn
                            + '\nqwen4_clients_follow\necho "NOW=$QWEN4_35B_POINT_CHOICE SIZE=$QWEN4_35B_SIZE"\n'],
                           capture_output=True, text=True, timeout=30, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout, log.read_text() if log.exists() else ""

    def test_the_entry_follows_a_unit_that_names_the_other_checkpoint(self):
        out, calls = self.follow(unc=True, choice="qwen4-35b")
        self.assertEqual(calls, "qwen4-35b-uncensored --clients\n")
        self.assertIn(f"NOW=qwen4-35b-uncensored SIZE={int(PINS['QWEN4_35B_UNC_GB']) + 53} GB", out)
        out, calls = self.follow(unc=False, choice="qwen4-35b-uncensored")
        self.assertEqual(calls, "qwen4-35b --clients\n")

    def test_a_run_that_wrote_no_entry_names_none_and_its_summary_follows(self):
        out, calls = self.follow(unc=True, choice="qwen4-35b", oc=0)
        self.assertEqual(calls, "")
        self.assertIn("NOW=qwen4-35b-uncensored", out)

    def test_it_runs_whatever_the_lanes_installer_returned(self):
        """After the lane's install, outside its success branch: the installer may have put in the unit for the other
        checkpoint before a proof that failed (third review of v1.64.5)."""
        sh = (REPO / "install.sh").read_text()
        for head in ('    if side_install qwen4-35b "$(side_mode', '      if side_install qwen4-35b "$QWEN4_35B_MODE"'):
            start = sh.index(head)
            indent = len(head) - len(head.lstrip())
            close = sh.index("\n" + " " * indent + "fi\n", start) + indent + 4
            self.assertNotIn("qwen4_clients_follow", sh[start:close])
            after = [ln.strip() for ln in sh[close:close + 400].splitlines() if ln.strip() and not ln.strip().startswith("#")]
            self.assertEqual(after[0], "qwen4_clients_follow", sh[close:close + 300])

    def test_a_switch_records_the_checkpoint_as_the_operators_choice(self):
        block = (REPO / "switch-model.sh").read_text().split(
            'if [ "$CHOICE" = "qwen4-35b" ] || [ "$CHOICE" = "qwen4-35b-uncensored" ]; then')[1].split("\nfi\n")[0]
        self.assertIn('lanes/conformity.py" choose --config-dir "$CONFIG_DIR" --repo-dir "$REPO_DIR" \\\n    QWEN4_35B_TARGET "$CHOICE"',
                      block)

    def test_the_same_checkpoint_runs_nothing(self):
        out, calls = self.follow(unc=True, choice="qwen4-35b-uncensored")
        self.assertEqual(calls, "")
        self.assertIn("NOW=qwen4-35b-uncensored SIZE=x", out)


class TheUninstall(unittest.TestCase):
    """Its unit, its container, its local tag on its image, its caches and its opencode provider go; the key's yaml (the
    27B lane's unit reads it too), the vLLM lanes' middleware and the checkpoint stay. The image is no other lane's: once
    its tag is gone, a docker image prune can reclaim it, and the uninstall says so."""

    def setUp(self):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-35b-uninstall-"))
        self.home = self.d / "home"
        self.cfg = self.home / ".config" / "qwen38"
        for sub in ("sglang", "hf_modules"):
            (self.cfg / "qwen4-35b-cache" / sub).mkdir(parents=True)
        (self.cfg / "vllm-auth").mkdir()
        (self.cfg / "engine-secrets.yaml").write_text('api-key: "k"\n')
        self.sd = self.d / "systemd"
        self.sd.mkdir()
        self.unit = self.sd / "qwen38-qwen4-35b.service"
        self.unit.write_text("ExecStart=/bin/bash -c 'exec /usr/bin/docker run x'\n")
        self.hf = self.d / "hf"
        for repo in (PINS['QWEN4_35B_REPO'], PINS['QWEN4_35B_DRAFT_REPO']):
            (self.hf / "hub" / f"models--{repo.replace('/', '--')}").mkdir(parents=True)
        self.oc = self.cfg / "opencode.json"
        self.oc.write_text(json.dumps({"model": f"qwen4-35b/{SERVED}", "provider": {
            "qwen38": {"models": {"qwen3.8-27b": {"limit": {"context": 173000, "output": 64000}}}},
            "qwen4-35b": {"models": {SERVED: {"limit": {"context": 823000, "output": 200000}}}}}}))
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.log = self.d / "calls.log"
        self.tag = f"qwen38-pinned:qwen4-35b-{PINS['QWEN4_35B_IMAGE'].split('@sha256:')[1][:12]}"
        # its tag and no other on the image
        docker = ("#!/bin/bash\n"
                  f'echo "docker $*" >> "{self.log}"\n'
                  f'case "$1" in images) echo "{self.tag} sha256:feed" ;;\nesac\nexit 0\n')
        (self.bin / "docker").write_text(docker)
        (self.bin / "systemctl").write_text(f'#!/bin/bash\necho "systemctl $*" >> "{self.log}"\n'
                                            '[ "$1" = is-enabled ] && exit 1\n[ "$1" = is-active ] && exit 1\nexit 0\n')
        (self.bin / "sudo").write_text(f'#!/bin/bash\necho "sudo $*" >> "{self.log}"\nexec "$@"\n')
        for tool in ("docker", "systemctl", "sudo"):
            (self.bin / tool).chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def run_block(self):
        start = TEXT.index('if [ "$ACTION" = uninstall ]; then')
        block = TEXT[start:TEXT.index("\n  exit 0\nfi\n", start) + len("\n  exit 0\nfi\n")]
        pins = [ln for ln in TEXT.splitlines() if ln.startswith(("QWEN4_35B_", "LOCAL_IMAGE=", "VLANE="))]
        script = "\n".join(["set -euo pipefail", "step(){ :; }", "die(){ echo \"ERROR: $*\" >&2; exit 1; }",
                            f'LANES_UNIT_DIR="{self.sd}"', f'HERE="{REPO}"', f'. "{REPO}/lanes/lanes.sh"',
                            f'. "{REPO}/lanes/sglang-lane.sh"', f'CONFIG_DIR="{self.cfg}"', *pins, "ACTION=uninstall",
                            "UNIT=qwen38-qwen4-35b.service", f'INSTALLED="{self.unit}"', "CONTAINER=qwen38-qwen4-35b",
                            f'HF_CACHE="{self.hf}"', block])
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", HOME=str(self.home))
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout, self.log.read_text() if self.log.exists() else ""

    def test_its_own_parts_go(self):
        out, calls = self.run_block()
        self.assertFalse(self.unit.exists())
        self.assertIn("unit removed", out)
        self.assertIn("docker rm -f qwen38-qwen4-35b", calls)
        self.assertIn(f"docker rmi {self.tag}", calls)
        self.assertFalse((self.cfg / "qwen4-35b-cache").exists())

    def test_its_image_is_left_to_a_prune_and_the_key_and_the_middleware_stay(self):
        out, calls = self.run_block()
        self.assertNotRegex(calls, r"docker rmi lmsysorg/sglang")
        self.assertIn(f"untagged {self.tag}: a docker image prune can reclaim it", out)
        self.assertTrue((self.cfg / "engine-secrets.yaml").exists(), "the 27B lane's unit reads it too")
        self.assertTrue((self.cfg / "vllm-auth").is_dir(), "the vLLM lanes' middleware is none of this lane's")

    def test_the_checkpoint_and_its_draft_stay_and_it_says_so(self):
        out, _ = self.run_block()
        for repo in (PINS['QWEN4_35B_REPO'], PINS['QWEN4_35B_DRAFT_REPO']):
            d = self.hf / "hub" / f"models--{repo.replace('/', '--')}"
            self.assertTrue(d.is_dir())
            self.assertIn(f"checkpoint kept, delete it yourself for the space: rm -rf {d}", out)

    def test_its_opencode_provider_goes_and_the_default_comes_back_to_the_27b(self):
        self.run_block()
        cfg = json.loads(self.oc.read_text())
        self.assertNotIn("qwen4-35b", cfg["provider"])
        self.assertIn("qwen38", cfg["provider"])
        self.assertEqual(cfg["model"], "qwen38/qwen3.8-27b")


class TheSwitch(unittest.TestCase):
    """./switch-model.sh qwen4-35b, run as written on a copy whose unit paths point at this test's folder: its checkpoint
    fetched in its image, its unit rendered by its installer's --stage and put in place, the boot moved
    to it from the text lane noted first, opencode pointed at its provider, and nothing started or stopped."""

    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-35b-switch-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.home = self.t / "home"
        self.cfg = self.home / ".config" / "qwen38"
        self.cfg.mkdir(parents=True)
        (self.cfg / "api-key").write_text("test-key\n")
        self.units = self.t / "units"
        self.units.mkdir()
        repo = self.t / "repo"
        repo.mkdir()
        text = (REPO / "switch-model.sh").read_text()
        for unit in ("qwen38-sglang.service", "qwen38-flash.service", "qwen38-qwen4-35b.service"):
            text = text.replace(f'"/etc/systemd/system/{unit}"', f'"{self.units}/{unit}"')
        (repo / "switch-model.sh").write_text(text)
        (repo / "switch-model.sh").chmod(0o755)
        for f in ("install.sh", "lanes.sh", "boxmem.py", "ckpt-fetch.py", "install-qwen4-35b.sh", "sglang-lane.sh",
                  "sglang-start.py", "sglang-start.sh", "vllm-lane.sh", "qwen38-qwen4-35b.service.template", "oc-limits.sh", "oc-qwen4-35b.py", "oc-merge-limits.py",
                  # the merger loads its sibling, the server matcher
                  "oc-permissions.py", "oc-point-default.py", "pi-gen.py"):
            shutil.copy(REPO / where(f), mkfile(repo / where(f)))
        self.hf = self.t / "hf"
        # the unit an install put there: its image, this box's cache
        self.unit = self.units / "qwen38-qwen4-35b.service"
        self.unit.write_text("[Service]\nExecStart=/bin/bash -c 'exec /usr/bin/docker run --rm --name qwen38-qwen4-35b \\\n"
                             f"  -v {self.hf}:/root/.cache/huggingface \\\n  {PINS['QWEN4_35B_IMAGE']} \\\n"
                             f"  python3 -m sglang.launch_server --model-path {PINS['QWEN4_35B_REPO']} --revision old'\n")
        (self.units / "qwen38-sglang.service").write_text("[Service]\n")
        self.oc = self.cfg / "opencode.json"
        self.oc.write_text(json.dumps({"model": "qwen38/qwen3.8-27b", "provider": {"qwen38": {
            "options": {"baseURL": "http://127.0.0.1:30001/v1"},
            "models": {"qwen3.8-27b": {"limit": {"context": 700000, "output": 200000}}}}}}))
        self.bin = self.t / "bin"
        self.bin.mkdir()
        self.log = self.t / "calls.log"
        stub = {"docker": f'echo "docker $*" >> "{self.log}"\nexit 0',
                # the 27B lane at boot, nothing running
                "systemctl": f'echo "systemctl $*" >> "{self.log}"\n'
                             'case "$*" in "is-enabled --quiet qwen38-sglang.service") exit 0 ;; esac\n'
                             'case "$1" in is-enabled|is-active|list-unit-files) exit 1 ;; esac\nexit 0',
                "sudo": f'echo "sudo $*" >> "{self.log}"\nexec "$@"',
                "df": "echo Avail; echo 500G"}
        for name, body in stub.items():
            (self.bin / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.bin / name).chmod(0o755)
        self.script = repo / "switch-model.sh"

    def switch(self, *args):
        e = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.home), "QWEN38_MEMORY_CLASS": "128"}
        r = subprocess.run([str(self.script), "qwen4-35b", *args], capture_output=True, text=True, env=e, timeout=120)
        return r.returncode, r.stdout + r.stderr, self.log.read_text() if self.log.exists() else ""

    def test_it_puts_in_its_unit_moves_the_boot_and_points_opencode_at_it(self):
        rc, out, calls = self.switch()
        self.assertEqual(rc, 0, out)
        unit = self.unit.read_text()
        self.assertIn(f"--model-path {PINS['QWEN4_35B_REPO']} --revision {PINS['QWEN4_35B_REV']} ", unit,
                      "its installer's own render")
        self.assertIn(f"-v {self.hf}:/root/.cache/huggingface ", unit, "the cache its unit mounted")
        self.assertFalse((self.cfg / "qwen38-qwen4-35b.service.switch-stage").exists())
        fetches = [c for c in calls.splitlines() if c.startswith("docker run") and "/opt/qwen38/ckpt-fetch.py" in c]
        self.assertEqual(len(fetches), 2, calls)
        self.assertIn(f" {PINS['QWEN4_35B_IMAGE']} /opt/qwen38/ckpt-fetch.py {PINS['QWEN4_35B_REPO']} {PINS['QWEN4_35B_REV']} "
                      f"--offline-first --refs-main pin --need-gb {PINS['QWEN4_35B_GB']} ", fetches[0])
        self.assertIn(f" {PINS['QWEN4_35B_IMAGE']} /opt/qwen38/ckpt-fetch.py {PINS['QWEN4_35B_DRAFT_REPO']} "
                      f"{PINS['QWEN4_35B_DRAFT_REV']} --offline-first --refs-main pin --need-gb 1 ", fetches[1])
        self.assertIn("sudo systemctl disable qwen38-sglang.service", calls)
        self.assertIn("sudo systemctl enable qwen38-qwen4-35b.service", calls)
        self.assertEqual((self.cfg / "text-lane").read_text().strip(), "qwen38-sglang.service")
        self.assertFalse(re.search(r"systemctl (start|stop|restart) qwen38-", calls), calls)
        self.assertIn("Effective after:  sudo systemctl start qwen38-qwen4-35b.service", out)
        cfg = json.loads(self.oc.read_text())
        self.assertEqual(cfg["model"], f"qwen4-35b/{SERVED}")
        self.assertEqual(cfg["provider"]["qwen4-35b"]["models"][SERVED]["limit"],
                         {"context": 823000, "input": 823000, "output": 200000})
        self.assertIn("qwen38", cfg["provider"])

    def test_boot_only_puts_in_its_unit_and_moves_the_boot_and_leaves_opencode_as_it_is(self):
        """The cockpit's Start at boot (switch-model.sh --boot-only): the switch up to the boot, the text lane before it
        noted, and no client pointed at it while another lane serves (tests/test_switch_boot_only.py)."""
        before = self.oc.read_bytes()
        rc, out, calls = self.switch("--boot-only")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"--model-path {PINS['QWEN4_35B_REPO']} --revision {PINS['QWEN4_35B_REV']} ", self.unit.read_text())
        self.assertIn("sudo systemctl disable qwen38-sglang.service", calls)
        self.assertIn("sudo systemctl enable qwen38-qwen4-35b.service", calls)
        self.assertEqual((self.cfg / "text-lane").read_text().strip(), "qwen38-sglang.service")
        self.assertEqual(self.oc.read_bytes(), before)
        self.assertFalse(re.search(r"systemctl (start|stop|restart) ", calls), calls)
        self.assertIn("--boot-only: qwen38-qwen4-35b.service starts at boot; the clients and every service were left as they are", out)

    def test_with_no_unit_installed_it_says_how_to_install_it_and_changes_nothing(self):
        self.unit.unlink()
        rc, out, calls = self.switch()
        self.assertNotEqual(rc, 0)
        self.assertIn("./install.sh --with-qwen4-35b", out)
        self.assertNotIn("docker run", calls)
        self.assertNotIn("sudo", calls)


class ItsClients(unittest.TestCase):
    def test_its_pair_fits_its_pool_and_its_window(self):
        """Its pair is the fit of its least pool measured, so a boot's own fit finds it whole: it fits that pool less the
        proxy's 8 % and 10 % for a smaller boot, and the window holds the prompt at opencode's compaction point, one agent
        step and the answer."""
        r = subprocess.run(["bash", str(REPO / "clients/oc-limits.sh"), "qwen4-35b"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "823000 200000 local, 1M", r.stderr)
        ctx, out = 823000, 200000
        self.assertLessEqual(ctx + out, int(POOL * 0.92 * 0.90))
        self.assertLessEqual(ctx - 20000 + 43863 + out, WINDOW)

    def test_the_ci_and_oc_limits_check_it_against_the_same_pool(self):
        """The CI's check of its pair kept the pool of the lane's MTP arm (2,202,240) after the lane moved to its DFlash2
        draft and its pool to 1,278,336 (code review of v1.62.0): a pair past the real pool would have passed it. The
        CI, oc-limits.sh's arithmetic and this file name one pool."""
        ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
        block = ci.split('[ "$(l qwen4-35b)" =', 1)[1].split("\n", 4)
        low = re.search(r"LOW=\$\(\( (\d+) \* 92 / 100 \* 90 / 100 \)\)", "\n".join(block[:4]))
        self.assertIsNotNone(low, "the CI's check of the qwen4-35b pair is no longer where this reads it")
        self.assertEqual(int(low.group(1)), POOL)
        sh = (REPO / "clients/oc-limits.sh").read_text().split("  qwen4-35b|qwen4-35b-uncensored)", 1)[1].split(";;", 1)[0]
        said = re.search(r"<=\s+([\d,]+) x 0\.92 x 0\.90", sh)
        self.assertIsNotNone(said, "oc-limits.sh's arithmetic for the lane is no longer where this reads it")
        self.assertEqual(int(said.group(1).replace(",", "")), POOL)

    def test_past_its_native_window_the_pool_decides_at_the_fit(self):
        """Qwen's card asks room for a long answer: the lane is none of ANSWER_CAPPED, so on its 1M window the fit gives
        its answer a quarter of the pool up to 200,000 tokens, as on the other lanes past 262,144."""
        fit = load("oc_fit_limits_qwen4", "oc-fit-limits.py")
        self.assertEqual(fit.LANE_MODEL[SERVED], "qwen4-35b")
        self.assertNotIn(SERVED, fit.ANSWER_CAPPED)
        self.assertIsNone(fit.cap_for(SERVED, WINDOW))
        self.assertEqual(fit.fit(POOL, 0, WINDOW, None), (823000, 200000), "its pair, oc-limits.sh's")
        with tempfile.TemporaryDirectory(prefix="qwen4-35b-fit-") as d:
            unit = pathlib.Path(d, "qwen38-qwen4-35b.service")
            unit.write_text("  python3 -m sglang.launch_server \\\n")
            os.environ["OC_QWEN4_35B_UNIT"] = str(unit)
            try:
                fit = load("oc_fit_limits_qwen4_unit", "oc-fit-limits.py")
                self.assertEqual(fit.lane_cap(SERVED), (823000, 200000))
            finally:
                del os.environ["OC_QWEN4_35B_UNIT"]

    def test_its_provider_offers_the_tokenizers_levels_and_images(self):
        r = subprocess.run(["python3", str(REPO / "clients/oc-qwen4-35b.py"), "http://127.0.0.1:30001/v1", "/k", "823000", "200000",
                            "n"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        block = json.loads(r.stdout)["provider"]["qwen4-35b"]
        self.assertEqual(list(block["models"]), [SERVED])
        model = block["models"][SERVED]
        self.assertEqual(model["limit"], {"context": 823000, "input": 823000, "output": 200000})
        # its default first, as a picker lists it, then the others from the lowest: the four levels its tokenizer takes
        # (encoding_qwen4.py's SUPPORTED_REASONING_EFFORTS at the pinned revision)
        self.assertEqual(list(model["variants"]), ["high", "off", "low", "xhigh"])
        for level, v in model["variants"].items():
            self.assertEqual(v, {"chat_template_kwargs": {"reasoning_effort": level}})
        self.assertEqual(model["modalities"], {"input": ["text", "image"], "output": ["text"]})
        self.assertTrue(model["attachment"])
        self.assertEqual(block["options"]["apiKey"], "{file:/k}")

    def test_its_name_in_the_picker_says_its_checkpoint_and_window(self):
        r = subprocess.run(["python3", str(REPO / "clients/oc-point-default.py"), "--label", "qwen4-35b", "1048576"],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "Qwen4 35B-A3B NVFP4 + DFlash2 (local, 1M)")

    def test_opencode_is_pointed_at_it_and_pi_and_omp_send_its_levels(self):
        with tempfile.TemporaryDirectory(prefix="qwen4-35b-oc-") as d:
            oc = pathlib.Path(d, "opencode.json")
            prov = json.loads(subprocess.run(["python3", str(REPO / "clients/oc-qwen4-35b.py"), "http://127.0.0.1:30001/v1", "/k",
                                              "823000", "200000", "n"], capture_output=True, text=True).stdout)
            oc.write_text(json.dumps({"model": "qwen38/qwen3.8-27b", "provider": {"qwen38": {
                "options": {"baseURL": "http://127.0.0.1:30001/v1"}, "models": {"qwen3.8-27b": {}}}}}))
            src = pathlib.Path(d, "src.json")
            src.write_text(json.dumps(prov))
            r = subprocess.run(["python3", str(REPO / "clients/oc-merge-limits.py"), str(oc), "--add-providers", str(src)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run(["python3", str(REPO / "clients/oc-point-default.py"), str(oc), "qwen4-35b", "qwen4-35b", "1048576"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            cfg = json.loads(oc.read_text())
            self.assertEqual(cfg["model"], f"qwen4-35b/{SERVED}")
            pi = load("pi_gen_qwen4", "pi-gen.py")
            models, settings, efforts = pi.build(cfg)
            meta = models["providers"]["qwen4-35b"]["models"][0]
            self.assertEqual((settings["defaultProvider"], settings["defaultModel"]), ("qwen4-35b", SERVED))
            # pi sends its level, its off as off, and starts at high, the tokenizer's own default
            self.assertEqual(settings["modelThinkingLevels"][f"qwen4-35b/{SERVED}"], "high")
            self.assertTrue(meta["compat"]["supportsReasoningEffort"])
            self.assertEqual(meta["thinkingLevelMap"], {"off": "off"})
            self.assertEqual(meta["input"], ["text", "image"])
            omp, _ = pi.omp_convert(models, settings, efforts)
            e = omp["providers"]["qwen4-35b"]["models"][0]
            self.assertEqual(e["thinking"]["defaultLevel"], "high")
            # omp offers the four levels of the tokenizer, its minimal sent as off: an off tier it could not name was
            # left out, and no level of omp turned the reasoning off
            self.assertEqual(e["thinking"]["efforts"], ["high", "minimal", "low", "xhigh"])
            self.assertEqual(e["compat"]["reasoningEffortMap"], {"minimal": "off"})
            self.assertTrue(e["compat"]["qwenTemplateReasoningEffort"])


class ItIsNoLaneOfA64GbBox(unittest.TestCase):
    def test_boxmem_holds_it_for_a_128_gb_box_only(self):
        """Its memory was measured on a 128 GB box only (44.7 GiB of weights once loaded): no 64 GB share is claimed."""
        bm = load("boxmem_qwen4", "boxmem.py")
        self.assertTrue(bm.fits("qwen4-35b", "128"))
        self.assertFalse(bm.fits("qwen4-35b", "64"))
        self.assertEqual(bm.TARGETS["qwen4-35b"], "qwen4-35b")


if __name__ == "__main__":
    unittest.main()

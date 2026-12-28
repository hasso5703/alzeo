#!/usr/bin/env python3
"""uninstall.sh removes what it can without sudo, and finds every cache the lanes use.

Found in review and in a sandbox run, 2026-09-24:
  - it called sudo unconditionally, and `sudo rm -f` had no fallback under set -e, so on a
    box without sudo rights (the one --no-service exists for) the first refusal ended the
    script before it removed any of the user's own files;
  - its inventory and reclaim commands looked at the environment's HF_CACHE and PLE_DIR
    only, so a box installed on another disk had its weights and PLE file neither listed
    nor reclaimable.
A copy of the script runs here with its three system paths moved into a sandbox, the
image lane folder pinned to the sandbox, and sudo, docker and systemctl replaced by stubs
that only record what they were asked (sudo never runs anything).
"""
import fcntl
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import mkfile, where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "uninstall.sh").read_text()
OC = '#!/bin/bash\n# oc launcher installed by dgx-spark-qwen38\nexec "$OPENCODE_BIN" "$@" --auto\n'
CL = '#!/bin/bash\n# claude-local launcher installed by dgx-spark-qwen38\nexec python3 -I "/clone/claude-local.py" "$@"\n'


class Box:
    def __init__(self, units=(), sudo_ok=True, mounted_cache=None):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="uninst-"))
        self.etc = self.d / "etc"
        self.etc.mkdir()
        self.home = self.d / "home"
        (self.home / ".config/qwen38").mkdir(parents=True)
        (self.home / ".config/qwen38/api-key").write_text("k\n")
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".local/bin/oc").write_text(OC)
        self.lane = self.d / "lane"
        (self.lane / "venv").mkdir(parents=True)
        for u in units:
            (self.etc / u).write_text("[Service]\n" + (f"ExecStart=docker run -v {mounted_cache}:/root/.cache/huggingface x\n"
                                                        if mounted_cache and u == "qwen38-sglang.service" else ""))
        text = (TEXT.replace("SYSTEMD_DIR=/etc/systemd/system", f"SYSTEMD_DIR={self.etc}")
                    .replace("SUDOERS_FILE=/etc/sudoers.d/qwen38-cockpit", f"SUDOERS_FILE={self.etc}/sudoers")
                    .replace("PYSPY_WRAPPER=/usr/local/bin/qwen38-pyspy-scheduler", f"PYSPY_WRAPPER={self.etc}/pyspy")
                    .replace("ROOT_LIB=/usr/local/lib/qwen38", f"ROOT_LIB={self.etc}/root-lib")
                    .replace("BOX_KEPT=/etc/qwen38-box.json", f"BOX_KEPT={self.etc}/box.json"))
        assert "/etc/" not in text.replace(str(self.etc), "") and "/usr/local" not in text, "a real system path is left"
        self.script = self.d / "uninstall.sh"
        self.script.write_text(text)
        for client in ("oc-merge-limits.py", "oc-permissions.py", "oc-mistral-5-nano.py", "vibe-gen.py"):
            (mkfile(self.d / "clients" / client)).write_text((REPO / "clients" / client).read_text())
        # the library it sources since v1.37.2, for the docker group of a terminal older than it
        (mkfile(self.d / where("lanes.sh"))).write_text((REPO / "lanes/lanes.sh").read_text())
        stub = self.d / "bin"
        stub.mkdir()
        log = self.d / "calls"
        (stub / "sudo").write_text(f"""#!/bin/sh
echo "sudo $*" >> {log}
if [ "$*" = "systemctl disable --now $TEST_UNIT" ] && [ "$FAULT" = refuse ]; then exit 1; fi
exit {0 if sudo_ok else 1}
""")
        (stub / "docker").write_text(f"#!/bin/sh\necho \"docker $*\" >> {log}\nexit 1\n")
        (stub / "systemctl").write_text(f"""#!/bin/sh
echo "systemctl $*" >> {log}
[ "$1" = show ] || exit 1
state=inactive; main=0; control=0; job=; enabled=
[ ! -e "{self.etc}/$2" ] || enabled=disabled
if [ "$2" = "$TEST_UNIT" ]; then
  case "$FAULT" in
    unknown) exit 1 ;;
    active|activating|deactivating|failed) state=$FAULT ;;
    process) main=321 ;;
    helper) control=987 ;;
    job) job=23 ;;
    enabled) enabled=enabled ;;
    enabled-runtime) enabled=enabled-runtime ;;
    wrong-id) set -- show qwen38-different.service ;;
    duplicate) echo MainPID=0 ;;
    missing) echo ActiveState=inactive; exit 0 ;;
  esac
fi
printf 'Id=%s\\nActiveState=%s\\nMainPID=%s\\nControlPID=%s\\nJob=%s\\nUnitFileState=%s\\n' "$2" "$state" "$main" "$control" "$job" "$enabled"
""")
        for f in stub.iterdir():
            f.chmod(0o755)
        self.stub, self.log = stub, log

    def run(self, *args, fault="", target="qwen38-speech.service", vibe_home=""):
        r = subprocess.run(["bash", str(self.script), *args], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, cwd=str(self.d),
                           env={"PATH": f"{self.stub}:/usr/bin:/bin", "HOME": str(self.home),
                                "IMAGE_LANE_DIR": str(self.lane), "FAULT": fault, "TEST_UNIT": target,
                                "XDG_CONFIG_HOME": str(self.home / ".config"), "VIBE_HOME": vibe_home,
                                "TEST_PATH": str(self.home / ".config/qwen38/api-key")})
        calls = self.log.read_text() if self.log.exists() else ""
        return r.returncode, r.stdout + r.stderr, calls


class TheBoxsOwnSettings(unittest.TestCase):
    def test_they_go_back_before_what_sets_them_goes(self):
        """The unit that sets them at each boot went first, and the program that then disables it failed: the note said that
        nothing could be put back, every time (review of v1.73.0)."""
        for chosen in (True, False):
            with self.subTest(chosen=chosen):
                box = Box(units=("qwen38-dashboard.service", "qwen38-box-settings.service"), sudo_ok=True)
                self.addCleanup(shutil.rmtree, box.d, True)
                (box.etc / "root-lib").mkdir()
                (box.etc / "root-lib/box-setting.py").write_text("")
                if chosen:
                    (box.etc / "box.json").write_text('{"cpu_max": "3000"}')
                rc, out, calls = box.run("--yes")
                self.assertEqual(rc, 0, out)
                lines = calls.splitlines()
                back = [i for i, ln in enumerate(lines) if "box-setting.py" in ln]
                self.assertEqual([lines[i].split("box-setting.py ")[1] for i in back], ["cpu-max none", "anti-freeze off"] if chosen else [])
                self.assertEqual("back to the factory setting" in out, chosen)
                gone = next(i for i, ln in enumerate(lines) if ln.startswith("sudo rm -f") and "qwen38-box-settings.service" in ln)
                self.assertTrue(all(i < gone for i in back), calls)
                self.assertTrue(any(ln.startswith("sudo rm -rf") and "root-lib" in ln for ln in lines))


class WithoutSudo(unittest.TestCase):
    def test_a_box_with_no_service_needs_no_sudo_and_is_cleaned(self):
        box = Box(units=(), sudo_ok=False)
        rc, out, calls = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("sudo", calls, "sudo was asked for with nothing of root's to remove")
        self.assertFalse((box.home / ".local/bin/oc").exists(), "the launcher was left")
        self.assertFalse((box.home / ".config/qwen38").exists(), "the config was left")

    def test_personal_launchers_and_links_are_neither_listed_nor_deleted(self):
        for kind in ("mention", "link", "wrong-name", "edited"):
            with self.subTest(kind=kind):
                box = Box()
                self.addCleanup(shutil.rmtree, box.d, True)
                launchers = box.home / ".local/bin"
                oc, cl = launchers / "oc", launchers / "claude-local"
                cl.write_text(CL)
                if kind == "link":
                    for path in (oc, cl):
                        target = path.rename(path.with_suffix(".original"))
                        path.symlink_to(target)
                elif kind == "edited":
                    oc.write_text(OC.replace(" --auto", ""))
                    cl.write_text(CL.replace("exec python3", "exec my-python"))
                elif kind == "mention":
                    oc.write_text('#!/bin/bash\ncd "$HOME/dgx-spark-qwen38"\nexec opencode "$@"\n')
                    cl.write_text("#!/bin/bash\n# custom\n" + cl.read_text())
                else:
                    original = oc.read_bytes()
                    oc.write_bytes(cl.read_bytes())
                    cl.write_bytes(original)
                before = {p: p.read_bytes() for p in (oc, cl)}
                rc, out, _ = box.run("--yes")
                self.assertEqual(rc, 0, out)
                for path, data in before.items():
                    self.assertNotIn(f"  launcher  {path} (", out)
                    self.assertEqual(path.is_symlink(), kind == "link")
                    self.assertEqual(path.read_bytes(), data)

    def test_refused_sudo_leaves_the_running_services_whole(self):
        box = Box(units=("qwen38-sglang.service", "qwen38-image.service"), sudo_ok=False)
        self.addCleanup(shutil.rmtree, box.d, True)
        launchers = box.home / ".local/bin"
        (launchers / "claude-local").write_text(CL)
        vibe = box.home / ".vibe/config.d/alzeo.toml"
        vibe.parent.mkdir(parents=True)
        vibe.write_text("# Written by Alzeo's clients/vibe-gen.py\n")
        rc, out, calls = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("sudo was refused", out)
        self.assertNotIn("docker rm", calls, "a container was removed under a unit that restarts it")
        self.assertTrue((box.etc / "qwen38-sglang.service").exists())
        self.assertTrue((box.lane / "venv").exists(), "the image lane's runtime went while it may run")
        self.assertTrue((box.home / ".config/qwen38/api-key").exists(), "the key the services read went")
        for launcher in ("oc", "claude-local"):
            self.assertTrue((launchers / launcher).is_file(), "the services kept running without their launcher")
        self.assertTrue(vibe.is_file())

    def test_vibe_home_with_a_literal_tilde_is_listed_and_removed(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.d, True)
        vibe = box.home / "custom vibe/config.d/alzeo.toml"
        vibe.parent.mkdir(parents=True)
        vibe.write_text("# Written by Alzeo's clients/vibe-gen.py\n")
        rc, out, _ = box.run("--list", vibe_home="~/custom vibe")
        self.assertEqual(rc, 0, out)
        self.assertTrue(vibe.exists())
        self.assertIn(str(vibe), out)
        rc, out, _ = box.run("--yes", vibe_home="~/custom vibe")
        self.assertEqual(rc, 0, out)
        self.assertFalse(vibe.exists())

    def test_an_unfinished_provider_edit_keeps_the_key_for_a_retry(self):
        for kind in ("invalid", "directory", "foreign", "relative", "slashes", "symlink", "mixed",
                     "env", "inline", "block", "double", "xdg", "variable", "linked", "dotdir", "otherfile"):
            with self.subTest(kind=kind):
                box = Box()
                self.addCleanup(shutil.rmtree, box.d, True)
                config = box.home / ".config/opencode/opencode.jsonc"
                config.parent.mkdir()
                key = box.home / ".config/qwen38/api-key"
                ref = '"{file:' + str(key) + '}"'
                if kind == "directory":
                    config.mkdir()
                elif kind == "invalid":
                    config.write_text('{"provider":{"mine":{"options":{"apiKey":' + ref)
                elif kind == "symlink":
                    real = box.home / "dotfiles.jsonc"
                    real.write_text('{"provider":{"mine":{"options":{"apiKey":' + ref + '}}}}')
                    config.symlink_to(real)
                elif kind == "mixed":
                    config.write_text('{"provider":{"auto":{"options":{"apiKey":' + ref
                                      + '}},"mine":{"options":{"headers":{"X-Test":' + ref + '}}}}}')
                elif kind == "inline":
                    config.write_text('{} // formerly ' + ref + '\n')
                elif kind == "block":
                    config.write_text('/* ' + ref + ' */\n{}\n')
                else:
                    if kind in ("relative", "dotdir"):
                        if kind == "dotdir":
                            real = box.home / "dotfiles/opencode"
                            real.mkdir(parents=True)
                            config.parent.rmdir()
                            config.parent.symlink_to(real, target_is_directory=True)
                        ref = '"{file:../qwen38/api-key}"'
                    elif kind == "otherfile":
                        extra = key.with_name("custom")
                        extra.write_text("custom")
                        ref = '"{file:' + str(extra) + '}"'
                    elif kind == "slashes":
                        ref = '"{file:~/.config//qwen38//api-key}"'
                    elif kind == "env":
                        ref = '"{file:{env:HOME}/.config/qwen38/api-key}"'
                    elif kind == "xdg":
                        ref = '"{file:{env:XDG_CONFIG_HOME}/qwen38/api-key}"'
                    elif kind == "variable":
                        ref = '"{file:{env:TEST_PATH}}"'
                    elif kind == "double":
                        ref = '"{file:/' + str(key) + '}"'
                    elif kind == "linked":
                        (box.home / "link").symlink_to(key.parent, target_is_directory=True)
                        ref = '"{file:~/link/api-key}"'
                    config.write_text('{"provider":{"mine":{"options":{"headers":{"X-Test":' + ref + '}}}}}')
                original = config.read_bytes() if config.is_file() else None
                rc, out, _ = box.run("--yes")
                self.assertNotIn("Traceback", out)
                self.assertNotIn("can't open file", out)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("api-key", out)
                if kind not in ("invalid", "directory", "symlink"):
                    self.assertIn("Check the reference by hand", out)
                    self.assertNotIn("not valid JSON", out)
                if kind == "otherfile":
                    self.assertEqual(extra.read_text(), "custom")
                self.assertNotIn("config removed.", out)
                self.assertEqual(key.read_text(), "k\n")
                if kind == "symlink":
                    self.assertTrue(config.is_symlink())
                if original is not None:
                    self.assertEqual(config.read_bytes(), original)
                    config.unlink()
                else:
                    config.rmdir()
                rc, out, _ = box.run("--yes")
                self.assertEqual(rc, 0, out)
                self.assertFalse(key.exists())

    def test_decoded_box_references_are_checked_before_deleting_the_key(self):
        for home in ("caf\u00e9", "home{test}", "escaped-slashes", "escaped-braces", "test{", "a}b", "caf\u00e9{x}"):
            for header in (False, True):
                with self.subTest(home=home, header=header):
                    box = Box()
                    self.addCleanup(shutil.rmtree, box.d, True)
                    box.home = box.home.rename(box.home.with_name(home))
                    config = box.home / ".config/opencode/opencode.json"
                    config.parent.mkdir()
                    key = box.home / ".config/qwen38/api-key"
                    ref = "{file:" + str(key) + "}"
                    other = ref.replace("/.config/", "//.config/") if home in ("test{", "a}b", "caf\u00e9{x}") else ref
                    mine = {"options": {"headers": {"X-Test": "Bearer " + other}}} if header else {}
                    providers = {"mine": mine, "auto": {"options": {"apiKey": ref}}}
                    text = json.dumps({"provider": providers, "model": "auto/m"})
                    if home in ("escaped-slashes", "caf\u00e9{x}"):
                        text = text.replace("/", r"\/")
                    if home == "escaped-braces":
                        text = text.replace("{file:", r"\u007bfile:")
                    config.write_text(text)
                    rc, out, _ = box.run("--yes")
                    if header:
                        self.assertNotEqual(rc, 0, out)
                        self.assertIn("Check the reference by hand", out)
                        self.assertEqual(config.read_text(), text)
                        self.assertEqual(key.read_text(), "k\n")
                    else:
                        self.assertEqual(rc, 0, out)
                        self.assertFalse(key.exists())
                        self.assertEqual(json.loads(config.read_text()), {"provider": {"mine": {}}})

    def test_unquoted_substitution_cannot_hide_a_decoded_reference(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.d, True)
        config = box.home / ".config/opencode/opencode.jsonc"
        config.parent.mkdir()
        text = (r'{"provider":{"mine":{"options":{"timeout":{env:MS},'
                r'"apiKey":"\u007bfile:~\/.config\/qwen38\/api-key}"}}}}')
        config.write_text(text)
        rc, out, _ = box.run("--yes")
        self.assertNotEqual(rc, 0, out)
        self.assertIn("api-key", out)
        self.assertEqual(config.read_text(), text)
        self.assertEqual((box.home / ".config/qwen38/api-key").read_text(), "k\n")

    def test_a_comment_or_another_key_does_not_prevent_cleanup(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.d, True)
        config = box.home / ".config/opencode/opencode.jsonc"
        config.parent.mkdir()
        text = ('  // example {file:~/.config/qwen38/api-key}\n'
                '{"provider":{"mine":{"options":{"apiKey":"{file:~/.config/elsewhere/api-key}"}}}}')
        config.write_text(text)
        rc, out, _ = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertFalse((box.home / ".config/qwen38/api-key").exists())
        self.assertEqual(config.read_text(), text)

    def test_a_header_name_alone_does_not_request_a_provider_edit(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.d, True)
        config = box.home / ".config/opencode/opencode.jsonc"
        config.parent.mkdir()
        text = ('{"provider":{"other":{"options":{"headers":{"x-api-key":"{env:KEY}",'
                '"X-Other":"{file:~/.config/qwen38-other/key}"},"timeout":{env:MS}}}}}')
        config.write_text(text)
        rc, out, _ = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertFalse((box.home / ".config/qwen38/api-key").exists())
        self.assertEqual(config.read_text(), text)

    def test_a_mixed_symlink_stays_a_symlink_and_only_loses_the_dependent_provider(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.d, True)
        config = box.home / ".config/opencode/opencode.jsonc"
        config.parent.mkdir()
        real = box.home / "dotfiles.jsonc"
        real.write_text('{"provider":{"mine":{},"auto":{"options":{"apiKey":"{file:~/.config/qwen38/api-key}"}}}}')
        config.symlink_to(real)
        rc, out, _ = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue(config.is_symlink())
        self.assertFalse((box.home / ".config/qwen38/api-key").exists())
        self.assertIn('"mine"', real.read_text())
        self.assertNotIn('"auto"', real.read_text())

    def test_granted_sudo_removes_the_units(self):
        box = Box(units=("qwen38-sglang.service",), sudo_ok=True)
        rc, out, calls = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"sudo rm -f {box.etc}/qwen38-sglang.service", calls)
        self.assertIn("services removed.", out)

    def test_all_units_stop_once_with_the_memory_guard_last(self):
        names = re.search(r"^for u in (qwen38-sglang\.service .+?); do$", TEXT, re.M)[1].split()
        box = Box(units=names)
        self.addCleanup(shutil.rmtree, box.d, True)
        rc, out, calls = box.run("--yes")
        self.assertEqual(rc, 0, out)
        stops = re.findall(r"^sudo systemctl disable --now (.+)$", calls, re.M)
        self.assertCountEqual(stops, names)
        self.assertEqual(stops[-1], "qwen38-memory-guard.service")
        self.assertLess(stops.index("qwen38-speech.service"), stops.index("qwen38-dashboard.service"))

    def test_a_failed_engine_stop_never_takes_the_memory_guard_with_it(self):
        helpers = ("qwen38-dashboard.service", "qwen38-keepalive.service", "qwen38-box-settings.service",
                   "qwen38-memory-guard.service")
        for fault in ("refuse", "job", "active", "unknown"):
            for name in ("qwen38-image.service", "qwen38-mistral-5-nano.service", "qwen38-dashboard.service"):
                with self.subTest(fault=fault, name=name):
                    box = Box(units=(*helpers, "qwen38-image.service", "qwen38-mistral-5-nano.service",
                                     "qwen38-speech.service"))
                    self.addCleanup(shutil.rmtree, box.d, True)
                    rc, out, calls = box.run("--yes", target=name, fault=fault)
                    self.assertNotEqual(rc, 0, out)
                    self.assertIn(name, out)
                    self.assertNotIn("disable --now qwen38-memory-guard.service", calls)
                    if name not in helpers:
                        for unit in helpers:
                            self.assertNotIn("disable --now " + unit, calls)
                    self.assertNotIn("sudo rm", calls)
                    self.assertNotIn("docker rm", calls)
                    self.assertTrue((box.home / ".config/qwen38/api-key").exists())


class TheSpeechLane(unittest.TestCase):
    """install-speech.sh keeps its models in its own folder, not in the HF cache: the
    runtime goes with the unit, the models stay with a command that reclaims them."""

    def box(self, sudo_ok):
        box = Box(units=("qwen38-speech.service",), sudo_ok=sudo_ok)
        self.addCleanup(shutil.rmtree, box.d, True)
        lane = box.d / "speech"
        for sub in ("venv/bin", "llama.cpp/build/bin", "models"):
            (lane / sub).mkdir(parents=True)
        (lane / "speech-server.py").write_text("routes")
        (lane / "models/Qwen3-ASR-0.6B-Q8_0.gguf").write_text("weights")
        (box.etc / "qwen38-speech.service").write_text(f"[Service]\nWorkingDirectory={lane}\n")
        return box, lane

    def test_incomplete_stop_keeps_runtime_and_all_removal_steps_pending(self):
        for fault in ("refuse", "active", "activating", "deactivating", "job", "process", "helper",
                      "enabled", "enabled-runtime", "wrong-id", "duplicate", "missing", "unknown"):
            with self.subTest(fault=fault):
                box, lane = self.box(sudo_ok=True)
                config = box.home / ".config/qwen38"
                for name in ("speech.reload", "speech.restore", "speech.unproved", "cockpit-gpu-clock.json", "text-lane"):
                    (config / name).write_text("pending")
                rc, out, calls = box.run("--yes", fault=fault)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("qwen38-speech.service", out)
                self.assertNotIn("services removed.", out)
                for action in ("sudo rm", "docker rm", "nvidia-smi -rgc", "daemon-reload"):
                    self.assertNotIn(action, calls)
                self.assertEqual((lane / "speech-server.py").read_text(), "routes")
                self.assertTrue((lane / "venv").is_dir())
                self.assertTrue((box.lane / "venv").is_dir())
                self.assertTrue((box.home / ".local/bin/oc").is_file())
                self.assertEqual((config / "api-key").read_text(), "k\n")
                for name in ("speech.reload", "speech.restore", "speech.unproved", "cockpit-gpu-clock.json", "text-lane"):
                    self.assertEqual((config / name).read_text(), "pending")

    def test_failed_but_stopped_can_be_removed_with_config_kept(self):
        box, lane = self.box(sudo_ok=True)
        config = box.home / ".config/qwen38"
        for name in ("speech.reload", "speech.restore", "speech.unproved"):
            (config / name).touch()
        rc, out, calls = box.run(fault="failed")
        self.assertEqual(rc, 0, out)
        self.assertEqual(sorted(p.name for p in lane.iterdir()), ["models"])
        self.assertNotIn("disable --now opencode-web.service", calls)
        self.assertFalse(any((config / name).exists() for name in ("speech.reload", "speech.restore", "speech.unproved")))
        self.assertEqual((config / "api-key").read_text(), "k\n")

    def test_no_removal_while_the_speech_installer_holds_the_lock(self):
        box, lane = self.box(sudo_ok=True)
        lock = box.home / ".config/qwen38/.speech-install"
        lock.mkdir()
        fd = os.open(lock, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(box.run("--list")[0], 0)
            rc, out, calls = box.run("--yes")
            self.assertNotEqual(rc, 0, out)
            self.assertNotIn("sudo ", calls)
            self.assertNotIn("docker rm", calls)
            self.assertTrue((lane / "speech-server.py").exists())
        finally:
            os.close(fd)

    def test_an_active_service_without_a_unit_file_protects_its_runtime(self):
        box, lane = self.box(sudo_ok=True)
        (box.etc / "qwen38-speech.service").unlink()
        dest = box.home / ".local/share/qwen38-speech"
        dest.parent.mkdir(parents=True)
        lane.rename(dest)
        rc, out, calls = box.run("--yes", fault="active")
        self.assertNotEqual(rc, 0, out)
        self.assertNotIn("sudo ", calls)
        self.assertNotIn("docker rm", calls)
        self.assertTrue((dest / "speech-server.py").exists())

    def test_check_orphans_before_disabling_other_services(self):
        for fault in ("active", "job", "helper", "enabled", "unknown"):
            with self.subTest(fault=fault):
                box = Box(units=("qwen38-dashboard.service",))
                self.addCleanup(shutil.rmtree, box.d, True)
                rc, out, calls = box.run("--yes", fault=fault)
                self.assertNotEqual(rc, 0, out)
                self.assertIn("qwen38-speech.service", out)
                self.assertNotIn("disable --now", calls)
                self.assertNotIn("sudo rm", calls)
                self.assertNotIn("docker rm", calls)

    def test_a_dangling_unit_link_is_checked_and_removed_without_a_stop(self):
        box = Box()
        self.addCleanup(shutil.rmtree, box.d, True)
        link = box.etc / "qwen38-speech.service"
        link.symlink_to(box.d / "gone")
        rc, out, calls = box.run(fault="refuse")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("disable --now", calls)
        self.assertIn("systemctl show qwen38-speech.service ", calls)
        self.assertTrue(any(str(link) in line.split() for line in calls.splitlines() if line.startswith("sudo rm -f ")))

    def test_retry_after_unit_removal_clears_only_the_stale_records(self):
        for fault in ("", "active"):
            with self.subTest(fault=fault):
                box = Box(sudo_ok=False)
                self.addCleanup(shutil.rmtree, box.d, True)
                config = box.home / ".config/qwen38"
                records = ("speech.restore", "speech.unproved", "speech.reload", "text-lane", "text-lane-sglang",
                           "text-lane-before", "lane-before-image", "lane-before-video", "lane-before-kolibri")
                for name in (*records, "speech.user", "text-lane.user"):
                    (config / name).touch()
                rc, out, calls = box.run(fault=fault)
                self.assertEqual(rc == 0, not fault, out)
                self.assertNotIn("sudo ", calls)
                for name in records:
                    self.assertEqual((config / name).exists(), bool(fault), name)
                for name in ("api-key", "speech.user", "text-lane.user"):
                    self.assertTrue((config / name).is_file())

    def test_any_installed_engine_can_block_removal(self):
        for unit in ("qwen38-mistral-5-nano.service", "opencode-web.service", "qwen38-dashboard.service"):
            with self.subTest(unit=unit):
                box = Box(units=(unit,))
                self.addCleanup(shutil.rmtree, box.d, True)
                rc, out, calls = box.run("--yes", fault="active", target=unit)
                self.assertNotEqual(rc, 0, out)
                self.assertIn(unit, out)
                self.assertNotIn("docker rm", calls)
                self.assertNotIn("sudo rm", calls)

    def test_the_runtime_goes_and_the_models_stay_with_their_command(self):
        box, lane = self.box(sudo_ok=True)
        rc, out, calls = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("systemctl disable --now qwen38-speech.service", calls)
        self.assertIn(f"{box.etc}/qwen38-speech.service", calls)
        self.assertEqual(sorted(p.name for p in lane.iterdir()), ["models"])
        self.assertIn(f"rm -rf '{lane}/models'", out)

    def test_the_embeddings_lanes_code_goes_where_the_config_stays(self):
        """Their code is this repo's, copied into a folder named by its content (install-embeddings.sh, install-clipstral.sh):
        the Clipstral lane's went with the units, the embeddings lane's stayed (found in the review of v1.61.0, 2026-12-02)."""
        box = Box(units=("qwen38-embed.service", "qwen38-clipstral.service"))
        for lane in ("embed", "clipstral"):
            (box.home / f".config/qwen38/{lane}/0123456789ab").mkdir(parents=True)
            (box.home / f".config/qwen38/{lane}/0123456789ab/vectors_server.py").write_text("#")
        rc, out, _ = box.run()                      # no --yes, and no answer: the config stays
        self.assertEqual(rc, 0, out)
        self.assertTrue((box.home / ".config/qwen38/api-key").exists(), out)
        for lane in ("embed", "clipstral"):
            self.assertFalse((box.home / f".config/qwen38/{lane}").exists(), f"{lane}: {out[-600:]}")

    def test_refused_sudo_leaves_the_speech_lane_whole(self):
        box, lane = self.box(sudo_ok=False)
        rc, out, _ = box.run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue((lane / "venv").exists(), "the speech lane's runtime went while it may run")

    def test_the_inventory_names_it(self):
        box, lane = self.box(sudo_ok=True)
        rc, out, _ = box.run("--list")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"unit      {box.etc}/qwen38-speech.service", out)
        self.assertIn(f"runtime   {lane} (speech lane", out)
        self.assertIn(f"weights   {lane}/models", out)


class VibesFile(unittest.TestCase):
    """The Mistral 5 Nano lane's file in Mistral Vibe's settings (clients/vibe-gen.py): outside this box's folders, so the
    inventory names it. A file of that name the user wrote is not this repository's."""

    def test_the_inventory_names_it_and_not_the_users(self):
        for text, listed in (("# Written by Alzeo's clients/vibe-gen.py\n", True), ("vim_mode = true\n", False)):
            with self.subTest(text=text):
                box = Box(units=("qwen38-mistral-5-nano.service",))
                f = box.home / ".vibe/config.d/alzeo.toml"
                f.parent.mkdir(parents=True)
                f.write_text(text)
                rc, out, _ = box.run("--list")
                self.assertEqual(rc, 0, out)
                self.assertEqual(f"  vibe      {f}" in out, listed, out)
                self.assertEqual(f.read_text(), text)


class WhereOneItemIsDeleted(unittest.TestCase):
    """Library, in the cockpit, deletes one model, image, runtime or cache since v1.51.0, and nothing here said so:
    "uninstall.sh gives me a list, but there is no option to uninstall a single image" (discussion 78, 2026-11-30)."""

    def test_the_list_names_library_where_the_cockpit_is_installed(self):
        rc, out, calls = Box(units=("qwen38-sglang.service", "qwen38-dashboard.service")).run("--list")
        self.assertEqual(rc, 0, out)
        self.assertIn("To delete one item and keep the rest: Library, in the cockpit", out)
        self.assertLess(out.index("Inventory only: nothing was changed."), out.index("Library, in the cockpit"))
        self.assertNotIn("sudo", calls)

    def test_a_box_without_the_cockpit_is_not_sent_to_it(self):
        rc, out, _ = Box(units=("qwen38-sglang.service",)).run("--list")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Library", out)

    def test_a_removal_takes_the_cockpit_with_it_and_names_no_view_of_it(self):
        rc, out, _ = Box(units=("qwen38-sglang.service", "qwen38-dashboard.service")).run("--yes")
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Library", out)


class EveryCacheTheLanesUse(unittest.TestCase):
    def test_weights_on_a_mounted_cache_are_listed(self):
        cache = pathlib.Path(tempfile.mkdtemp(prefix="uninst-hf-"))
        (cache / "hub/models--RadixArk--Qwen3.8-27B-NVFP4").mkdir(parents=True)
        box = Box(units=("qwen38-sglang.service",), mounted_cache=cache)
        rc, out, _ = box.run("--list")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"weights   {cache}/hub/models--RadixArk--Qwen3.8-27B-NVFP4", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)

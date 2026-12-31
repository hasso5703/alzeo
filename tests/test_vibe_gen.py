#!/usr/bin/env python3
"""clients/vibe-gen.py and the places that run it: the Mistral 5 Nano lane in Mistral Vibe's own config.

Vibe reads every config.d/*.toml of its folder beneath the user's config.toml and never writes there. The generator owns
one file of that folder: these tests hold it to that file, to the window the installed unit serves, and to the boxes
where Vibe is installed.
"""
import os
import re
import runpy
import subprocess
import sys
import tomllib
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_mistral_5_nano_lane as nano  # noqa: E402  (its box alone: its class would bring its tests here)
from test_mistral_5_nano_lane import DOCKER, INSTALL, NAME, REPO  # noqa: E402

GEN = REPO / "clients/vibe-gen.py"
ALIAS = "mistral-5-nano-local"
PAGE = REPO / "docs/vibe.md"
WINDOWS = {"128k": 131_072, "256k": 262_144, "512k": 524_288, "1m": 1_048_576}


class TheClientIsNamedWhereTheOthersAre(unittest.TestCase):
    def test_the_installers_help_and_the_cockpit_name_it(self):
        helped = subprocess.run(["bash", str(REPO / "install.sh"), "--help"], capture_output=True, text=True, timeout=60).stdout
        self.assertIn("docs/vibe.md", helped)
        base = (REPO / "dashboard/static/js/base.js").read_text(encoding="utf-8")
        self.assertIn("unit === MISTRAL_5_NANO_UNIT ? 'opencode, pi, Vibe and claude-local' : 'opencode, pi and claude-local'", base)
        self.assertEqual(base.count("opencode, pi and claude-local"), 2, "the others go through clientsSet: the rule and its comment")
        now = (REPO / "dashboard/static/js/now.js").read_text(encoding="utf-8")
        self.assertIn(f"vibe --model {ALIAS}", now, "the name vibe-gen.py gives the model")


class VibeBox(unittest.TestCase):
    fake, invoke, render = nano.NanoBox.fake, nano.NanoBox.invoke, nano.NanoBox.render

    def setUp(self):
        nano.NanoBox.setUp(self)
        self.vibe = self.home / ".vibe"
        self.file = self.vibe / "config.d/alzeo.toml"
        self.fake("vibe", "exit 97")          # installed, and never run by the generator

    def gen(self, *args, rc=0):
        r = subprocess.run([sys.executable, "-B", str(GEN), "--units", str(self.units), *args], env=self.env,
                           text=True, check=False, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(r.returncode, rc, r.stdout)
        self.assertNotIn("test-only", r.stdout, "the key was printed")
        return r.stdout

    def read(self):
        return tomllib.loads(self.file.read_text(encoding="utf-8"))

    def served(self, size, memory="dedicated"):
        self.invoke(INSTALL, "--stage", str(self.unit), "--profile", size, memory)


class Generator(VibeBox):
    def test_the_lane_as_vibe_reads_it(self):
        self.gen()
        doc = self.read()
        self.assertEqual(set(doc), {"providers", "models"}, "a setting of the user's would be decided here")
        (provider,), (model,) = doc["providers"], doc["models"]
        # vLLM names the field reasoning: under Vibe's default, reasoning_content, the thoughts were lost both ways
        self.assertEqual(provider, {"name": "alzeo-nano", "api_base": "http://127.0.0.1:30001/v1",
                                    "credential_command": ["head", "-n", "1", str(self.key)],
                                    "extra_headers": {"X-Alzeo-Vibe-Retry": "terminal-v1"},
                                    "reasoning_field_name": "reasoning"})
        self.assertEqual((model["name"], model["provider"], model["alias"]), (NAME, "alzeo-nano", ALIAS))
        self.assertEqual((model["thinking"], model["thinking_levels"]), ("max", ["low", "high", "max"]))
        self.assertIs(model["supports_images"], True)
        # past it Vibe compacts the session: Mistral's API's 100 summed up a session the lane still held whole
        self.assertEqual(model["max_images"], 999, "what docs/vibe.md says, the engine's own bound for one request")
        self.assertNotIn("--limit-mm-per-prompt", (REPO / "systemd/qwen38-mistral-5-nano.service.template").read_text(),
                         "the unit sets another bound: Vibe's max_images and docs/vibe.md follow it")
        self.assertNotIn("test-only", self.file.read_text(), "the key was copied")

    def test_a_provider_of_the_users_called_alzeo_does_not_take_this_ones_place(self):
        """Vibe merges [[providers]] by name, config.toml's replacing one whole. A user's own "alzeo", with its key in the
        environment, replaced this provider: once the Nano was the default model, Vibe stopped at each start on "the API key
        for provider "alzeo" is still missing" (seen with Vibe 3.2.9 on 2026-12-25)."""
        self.gen()
        doc = self.read()
        own = {"name": "alzeo", "api_base": "http://127.0.0.1:30001/v1", "api_key_env_var": "ALZEO_API_KEY", "backend": "generic"}
        merged = {p["name"]: p for p in [*doc["providers"], own]}
        self.assertEqual(merged[doc["models"][0]["provider"]]["credential_command"], ["head", "-n", "1", str(self.key)])
        page = (REPO / "docs/vibe.md").read_text(encoding="utf-8")
        self.assertIn(f'name = "{doc["providers"][0]["name"]}"\n', page, "the block to copy names another provider")

    def test_the_key_command_prints_the_key(self):
        self.gen()
        out = subprocess.run(self.read()["providers"][0]["credential_command"], capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "test-only")

    def test_the_window_and_the_compaction_follow_the_unit(self):
        compact = runpy.run_path(str(GEN))["COMPACT_AT"]
        self.assertEqual(set(compact), set(WINDOWS))
        for size, window in WINDOWS.items():
            with self.subTest(size=size):
                self.served(size)
                self.gen()
                model = self.read()["models"][0]
                self.assertEqual((model["max_context_length"], model["auto_compact_threshold"]), (window, compact[size]))
                # outside these bounds (threshold_bounds in its bounds.py) Vibe moves the threshold inside and says so
                # (its _completion_facts.py, 3.2.7 to 3.2.9)
                self.assertLessEqual(min(50_000, window // 2), compact[size])
                self.assertLessEqual(compact[size], window - min(24_000, window // 4))
        *first, last = (f"{compact[size]:,}" for size in WINDOWS)
        self.assertIn(f"| `auto_compact_threshold` | {', '.join(first)} or {last} tokens for 128K, 256K, 512K or 1M |",
                      PAGE.read_text())

    def test_update_does_not_copy_a_temporary_live_profile_to_vibe(self):
        import hashlib
        self.served("1m", "shared")
        self.gen()
        before = self.file.read_bytes()
        self.served("256k", "compact")
        marker = self.config / ".live-profile"
        marker.write_text(hashlib.sha256(self.unit.read_bytes()).hexdigest() + " 1m shared\n")
        self.gen()
        self.assertEqual(self.file.read_bytes(), before)
        marker.unlink()
        self.gen()
        self.assertEqual(self.read()["models"][0]["max_context_length"], 262144)

    def test_the_port_is_the_installed_proxys(self):
        (self.units / "qwen38-keepalive.service").write_text(
            "[Service]\nExecStart=/usr/bin/python3 /home/u/.config/qwen38/keepalive-proxy.py 31001\n")
        self.gen()
        self.assertEqual(self.read()["providers"][0]["api_base"], "http://127.0.0.1:31001/v1")

    def test_run_again_it_changes_nothing_and_touches_no_other_file(self):
        self.vibe.mkdir()
        mine = {self.vibe / "config.toml": 'active_model = "devstral"\n', self.vibe / "config.d/zz.toml": "vim_mode = true\n"}
        for path, text in mine.items():
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        self.gen()
        before, when = self.file.read_bytes(), self.file.stat().st_mtime_ns
        self.assertIn("left as it is", self.gen())
        self.assertEqual((self.file.read_bytes(), self.file.stat().st_mtime_ns), (before, when))
        self.assertEqual({p: p.read_text() for p in mine}, mine)
        self.assertEqual({p for p in self.vibe.rglob("*") if p.is_file()}, {*mine, self.file})

    def test_an_existing_managed_profile_picks_up_the_retry_marker(self):
        self.gen()
        current = self.file.read_text(encoding="utf-8")
        old = "".join(line for line in current.splitlines(keepends=True)
                      if not line.startswith("extra_headers"))
        self.file.write_text(old, encoding="utf-8")
        self.assertNotIn("extra_headers", self.read()["providers"][0])
        (self.bindir / "vibe").unlink()  # A cockpit update need not have Vibe on its PATH.
        self.gen("--dry-run")
        self.assertEqual(self.file.read_text(encoding="utf-8"), old)
        self.gen()
        self.assertEqual(self.read()["providers"][0]["extra_headers"], {"X-Alzeo-Vibe-Retry": "terminal-v1"})
        self.assertEqual(self.file.read_text(encoding="utf-8"), current)

    def test_a_file_of_that_name_it_did_not_write_is_the_users(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("vim_mode = true\n")
        for args in ((), ("--remove",)):
            self.assertIn("left as it is", self.gen(*args))
            self.assertEqual(self.file.read_text(), "vim_mode = true\n")

    def test_no_vibe_no_file(self):
        (self.bindir / "vibe").unlink()
        self.assertEqual(self.gen(), "")
        self.assertFalse(self.vibe.exists())
        # uv puts it in ~/.local/bin, which a service's PATH does not hold
        uv = self.home / ".local/bin/vibe"
        uv.parent.mkdir(parents=True)
        uv.write_text("#!/bin/sh\nexit 97\n")
        uv.chmod(0o755)
        self.gen()
        self.assertTrue(self.file.is_file())

    def test_its_own_file_follows_the_lane_where_vibe_is_not_found(self):
        # vibe in a folder the caller's PATH does not hold (a venv, brew, UV_TOOL_BIN_DIR): written from the user's
        # shell at 1M, the file kept that window once the cockpit had loaded the lane at 128K, and nothing was said
        self.gen()
        (self.bindir / "vibe").unlink()
        self.served("128k")
        self.assertIn("wrote", self.gen())
        self.assertEqual(self.read()["models"][0]["max_context_length"], 131_072)

    def test_vibe_home_is_followed(self):
        self.env["VIBE_HOME"] = str(self.root / "elsewhere")
        self.gen()
        self.assertTrue((self.root / "elsewhere/config.d/alzeo.toml").is_file())
        self.assertFalse(self.vibe.exists())

    def test_it_goes_with_the_lane_even_once_vibe_is_gone(self):
        for how in ("no unit", "--remove"):
            with self.subTest(how=how):
                self.fake("vibe", "exit 97")
                self.render()
                self.gen()
                (self.bindir / "vibe").unlink()
                if how == "no unit":
                    self.unit.unlink()
                self.assertIn("removed", self.gen(*(["--remove"] if how == "--remove" else [])))
                self.assertFalse(self.file.exists())
                self.assertEqual(self.gen("--remove"), "")

    def test_a_unit_set_by_hand_leaves_the_file_alone(self):
        self.gen()
        before = self.file.read_bytes()
        self.unit.write_text(re.sub(r"--max-model-len[= ]\S+", "--max-model-len 99999", self.unit.read_text()))
        said = self.gen(rc=3)
        self.assertIn("--nano-load", said, "running it again would say the same: a profile is what is missing")
        self.assertEqual(self.file.read_bytes(), before)
        self.invoke("switch-model.sh", NAME, "--clients", ok=False)       # OpenCode's part refuses such a unit too
        self.assertIn("--nano-load", self.output)
        self.assertNotIn("by hand", self.output)

    def test_it_says_which_vibe_reads_the_file(self):
        self.assertIn("3.2.4", self.gen(), "an older Vibe has no config.d, and no such model under /model")

    def test_a_removal_says_that_vibe_still_starts_on_the_model(self):
        # Vibe then runs its own default, a model hosted by Mistral
        config = self.vibe / "config.toml"
        for line, told in ((f'active_model = "{ALIAS}"', True), (f"active_model='{ALIAS}'  # mine", True),
                           ('active_model = "devstral"', False), (f'# active_model = "{ALIAS}"', False)):
            with self.subTest(line=line):
                self.gen()
                config.write_text(line + "\n")
                self.assertEqual("active_model" in self.gen("--remove"), told)
                self.assertEqual(config.read_text(), line + "\n")

    def test_dry_run_writes_nothing(self):
        self.assertIn("would write", self.gen("--dry-run"))
        self.assertFalse(self.vibe.exists())
        self.gen()
        self.assertIn("would remove", self.gen("--remove", "--dry-run"))
        self.assertTrue(self.file.is_file())

    def test_a_failed_write_keeps_the_last_file(self):
        self.gen()
        before = self.file.read_bytes()
        self.served("128k")
        (self.file.parent / "alzeo.toml.tmp").mkdir()
        self.assertIn("could not", self.gen(rc=1))
        self.assertEqual(self.file.read_bytes(), before)

    def test_it_is_executable(self):
        self.assertTrue(os.access(GEN, os.X_OK))


class Followed(VibeBox):
    """switch-model.sh, install.sh and the two uninstallers keep the file with the lane."""

    def window(self):
        return self.read()["models"][0]["max_context_length"]

    def test_a_switch_and_a_client_refresh_write_the_window(self):
        for off in (False, True):                 # a box that opted out of opencode may use Vibe all the same
            for option in ("--clients", "--select"):
                with self.subTest(off=off, option=option):
                    (self.config / "opencode.off").unlink(missing_ok=True)
                    if off:
                        (self.config / "opencode.off").touch()
                    self.file.unlink(missing_ok=True)
                    self.served("256k")
                    self.invoke("switch-model.sh", NAME, option)
                    self.assertEqual(self.window(), 262_144)

    def test_a_box_without_vibe_gets_nothing(self):
        (self.bindir / "vibe").unlink()
        self.invoke("switch-model.sh", NAME, "--clients")
        self.assertFalse(self.vibe.exists())
        for word in ("Vibe", "vibe-gen", "alzeo.toml"):
            self.assertNotIn(word, self.output)

    def test_a_refusal_never_fails_the_switch(self):
        self.vibe.write_text("not a folder")
        self.invoke("switch-model.sh", NAME, "--clients")
        self.assertIn("Vibe keeps its previous settings", self.output)

    def follow(self, **env):
        """install.sh's nano_clients_follow, as written, on this test's unit."""
        text = (REPO / "install.sh").read_text()
        body = re.search(r"^nano_clients_follow\(\)\{\n.*?^\}\n", text, re.MULTILINE | re.DOTALL)[0]
        script = f'set -eu\nREPO_DIR="$PWD"\nCONFIG_DIR="{self.config}"\nMISTRAL_5_NANO_UNIT_PATH="{self.unit}"\n' + body + "nano_clients_follow\n"
        r = subprocess.run(["bash", "-c", script], cwd=self.repo, env={**self.env, **env}, text=True, check=False,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout)
        return r.stdout

    def test_install_and_update_write_it_whatever_opencode_does(self):
        cases = ({"OPENCODE": "1"}, {"OPENCODE": "0"}, {"OPENCODE": "1", "OC_MISTRAL_5_NANO": "1"})
        for env in cases:
            with self.subTest(env=env):
                self.file.unlink(missing_ok=True)
                out = self.follow(**env)
                self.assertEqual(self.window(), 1_048_576)
                self.assertEqual(out.count(str(self.file)), 1, out)
        self.file.unlink()
        self.unit.unlink()
        self.follow(OPENCODE="1")
        self.assertFalse(self.file.exists(), "no lane, no file")

    def test_an_update_goes_on_when_vibes_file_cannot_be_written(self):
        # a failure of nano_clients_follow counts as a failed install of the lane
        self.vibe.write_text("not a folder")
        self.assertIn("Vibe keeps its previous settings", self.follow(OPENCODE="0"))

    def test_an_update_goes_on_past_a_unit_set_by_hand(self):
        self.gen()
        before = self.file.read_bytes()
        self.unit.write_text(re.sub(r"--max-model-len[= ]\S+", "--max-model-len 99999", self.unit.read_text()))
        # what install.sh sets on such a unit: the switch would refuse it, and the lane would count as failed
        self.assertIn("--nano-load", self.follow(OPENCODE="1", OC_MISTRAL_5_NANO="0", NANO_UNIT_OWN="1"))
        self.assertEqual(self.file.read_bytes(), before)

    def test_choosing_the_boot_lane_alone_touches_no_client(self):
        self.fake("sudo", '''echo "sudo $*" >>"$LOG"
case "$*" in
  "systemctl daemon-reload") ;;
  "systemctl enable qwen38-mistral-5-nano.service") touch "$HOME/on-$3" ;;
  *) exit 83 ;;
esac''')
        nano.NanoBox.boot_status(self)
        log = self.invoke("switch-model.sh", NAME, "--nano-boot-only")
        self.assertIn("sudo systemctl enable qwen38-mistral-5-nano.service", log)
        self.assertFalse(self.vibe.exists())

    def test_the_lanes_uninstall_takes_it_away(self):
        self.gen()
        self.unit.unlink()
        (self.config / "opencode.off").touch()
        self.fake("docker", DOCKER.replace("  info*)", "  images*|rm*) exit 0 ;;\n  info*)"))
        self.invoke(INSTALL, "--uninstall")
        self.assertFalse(self.file.exists())

    def test_the_box_uninstall_takes_it_away_with_the_unit(self):
        text = (REPO / "uninstall.sh").read_text()
        start = text.index("# Keep the clients with the services")
        self.assertEqual(self.env["HOME"], str(self.home))
        block = (f'set -eu\nSYSTEMD_DIR="{self.units}"; REPO_DIR="{REPO}"; VIBE_FILE="{self.file}"\n'
                 + next(line for line in text.splitlines() if line.startswith("die(){")) + "\n"
                 + 'PRIV=1; PRIV_DONE="$1"\n' + text[start:text.index("\nfi\n", start) + 4])
        self.gen()
        for sudo_refused in (True, False):
            if not sudo_refused:
                self.unit.unlink()
            r = subprocess.run(["bash", "-c", block, "_", str(int(not sudo_refused))],
                               env=self.env, text=True, check=False, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout)
            self.assertEqual(self.file.exists(), sudo_refused, r.stdout)


if __name__ == "__main__":
    unittest.main()

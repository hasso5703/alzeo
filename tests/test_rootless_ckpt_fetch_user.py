#!/usr/bin/env python3
"""A checkpoint fetch writes the Hugging Face cache as this user under rootless Docker too (pull request #84).

Every fetch runs in a container with --user: this user's ids, so that what it writes in the cache is this user's. Under
rootless Docker those ids inside a container are a subordinate id of the host, which cannot write the cache, and root
inside is this user: lanes.sh's ckpt_fetch_user gives 0:0 when docker info names "name=rootless" among the daemon's
security options, and this user's ids otherwise (a rootful daemon, a probe that fails, an answer it does not know).
Every docker run that passes a --user asks it: the installer's fetch, the side lanes' (vllm-lane.sh), the 27B's
preparation, and the nine of switch-model.sh, which a Load from the cockpit runs. The pull request changed the first
three; a Load still wrote the cache as the subordinate id."""
import os
import pathlib
import re
import subprocess
import tempfile
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import glob, where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
ME = f"{os.getuid()}:{os.getgid()}\n"
# what the reference box's rootful daemon answers (docker 28, 2026-12-07), and a rootless one (Docker's documentation:
# "rootless" among the security options of docker info)
ROOTFUL = '["name=apparmor","name=seccomp,profile=builtin"]'
ROOTLESS = '["name=seccomp,profile=builtin","name=rootless","name=cgroupns"]'


class TheHelper(unittest.TestCase):
    def user(self, answer, rc=0):
        """ckpt_fetch_user from lanes.sh, sourced as the scripts source it, with a docker that answers `answer`."""
        with tempfile.TemporaryDirectory() as d:
            docker = pathlib.Path(d) / "docker"
            docker.write_text(f"#!/bin/sh\nprintf '%s' '{answer}'\nexit {rc}\n")
            docker.chmod(0o755)
            env = {"PATH": f"{d}:/usr/bin:/bin", "HOME": d, "CONFIG_DIR": d}
            r = subprocess.run(["bash", "-c", f'. "{REPO}/lanes/lanes.sh" && ckpt_fetch_user'], env=env,
                               capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_a_rootless_daemon_gets_root_inside_which_is_this_user(self):
        self.assertEqual(self.user(ROOTLESS), "0:0\n")

    def test_a_rootful_daemon_keeps_this_users_ids(self):
        self.assertEqual(self.user(ROOTFUL), ME)

    def test_a_probe_that_fails_or_an_answer_it_does_not_know_keeps_them(self):
        for answer, rc in (("", 1), ("Cannot connect to the Docker daemon", 1), ("not json", 0), ("[]", 0),
                           ('["name=rootlessish"]', 0), ('["rootless"]', 0)):
            with self.subTest(answer=answer, rc=rc):
                self.assertEqual(self.user(answer, rc), ME)


def commands(text):
    """The script's commands with their continuation lines joined, one per line, its comment lines left out."""
    return [line for line in text.replace("\\\n", " ").splitlines() if not line.lstrip().startswith("#")]


class EveryFetch(unittest.TestCase):
    SITES = {"install.sh": 1, "vllm-lane.sh": 1, "prepare-lane.sh": 1, "switch-model.sh": 9}

    def test_every_docker_run_with_a_user_asks_the_helper(self):
        # the files themselves, not git's list: the suite also runs in an exported tree, with no repository around it
        files = sorted(str(p.relative_to(REPO)) for p in REPO.rglob("*")
                       if p.is_file() and (p.suffix == ".sh" or p.name.endswith(".template"))
                       and not any(part.startswith(".") for part in p.relative_to(REPO).parts))
        self.assertIn("switch-model.sh", files)
        bad = []
        for name in files:
            if name.startswith("tests/"):
                continue
            for line in commands((REPO / where(name)).read_text()):
                if "docker run" in line and re.search(r"(--user|-u)[ =]", line.split("docker run", 1)[1]):
                    # a unit template's own placeholder, which its renderer fills with the helper's answer (the
                    # TensorFold lanes', v1.65.0: tensorfold-lane.sh's tlane_render_unit, checked below)
                    if '--user "$(ckpt_fetch_user)"' not in line and not (name.endswith(".template")
                                                                           and "--user __CKPT_USER__ " in line):
                        bad.append(f"{name}: {line.strip()[:120]}")
        self.assertEqual(bad, [], "a docker run that passes its own --user writes the cache as a subordinate id "
                                  "under rootless Docker")
        renderers = [n for n in files if not n.endswith(".template") and "__CKPT_USER__" in (REPO / where(n)).read_text()]
        self.assertEqual(renderers, ["lanes/tensorfold-lane.sh"])
        lib = (REPO / "lanes/tensorfold-lane.sh").read_text()
        self.assertIn('run_as="$(ckpt_fetch_user)"', lib)
        self.assertIn('-e "s|__CKPT_USER__|$run_as|g"', lib)

    def test_the_twelve_fetches_are_there(self):
        for name, n in self.SITES.items():
            with self.subTest(name):
                self.assertGreaterEqual((REPO / where(name)).read_text().count('--user "$(ckpt_fetch_user)"'), n)
                self.assertNotIn('--user "$(id -u):$(id -g)"', (REPO / where(name)).read_text())

    def test_each_script_has_the_helper_before_its_fetches(self):
        """install.sh and switch-model.sh source lanes.sh before any fetch; prepare-lane.sh before prepare_27b runs;
        vllm-lane.sh is sourced after it by every installer of a side lane."""
        for name in ("install.sh", "switch-model.sh"):
            with self.subTest(name):
                text = (REPO / where(name)).read_text()
                self.assertLess(text.index('. "$REPO_DIR/lanes/lanes.sh"'), text.index('--user "$(ckpt_fetch_user)"'))
        prep = (REPO / "lanes/prepare-lane.sh").read_text()
        branch = prep[prep.rindex("\n  flash|27b)\n"):]          # the dispatch at the end, not the usage check
        self.assertLess(branch.index('. "$HERE/lanes/lanes.sh"'), branch.index("else prepare_27b; fi"))
        sourced = lambda text, lib: re.search(r'^\s*\. "\$HERE/lanes/' + re.escape(lib) + '"', text, re.M)
        seen = 0
        for installer in sorted(glob("install-*.sh")):
            text = installer.read_text()
            lib = sourced(text, "vllm-lane.sh") or sourced(text, "llamacpp-lane.sh") or sourced(text, "sglang-lane.sh")
            if lib:
                seen += 1
                with self.subTest(installer.name):
                    self.assertTrue(sourced(text, "lanes.sh"))
                    self.assertLess(sourced(text, "lanes.sh").start(), lib.start())
        self.assertGreaterEqual(seen, 11)
        for lib in ("llamacpp-lane.sh", "sglang-lane.sh"):          # each reaches vlane_fetch through vllm-lane.sh
            self.assertTrue(sourced((REPO / where(lib)).read_text(), "vllm-lane.sh"), lib)


if __name__ == "__main__":
    unittest.main()

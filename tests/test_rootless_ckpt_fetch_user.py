#!/usr/bin/env python3
"""Rootless Docker checkpoint fetches use container root for the daemon's mapped host user."""

import pathlib
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]


class CheckpointFetchUser(unittest.TestCase):
    def run_probe(self, result, status=0):
        lanes = (REPO / "lanes.sh").read_text()
        helper = lanes[lanes.index("ckpt_fetch_user(){"):lanes.index("\n}\n", lanes.index("ckpt_fetch_user(){")) + 3]
        with tempfile.TemporaryDirectory() as directory:
            bindir = pathlib.Path(directory)
            docker = bindir / "docker"
            docker.write_text(f"#!/bin/sh\nprintf '%s' '{result}'\nexit {status}\n")
            docker.chmod(0o755)
            script = helper + "\nckpt_fetch_user\n"
            return subprocess.run(["bash", "-c", script], env={"PATH": f"{bindir}:/usr/bin:/bin"},
                                  capture_output=True, text=True, check=True).stdout

    def test_exact_rootless_security_option_uses_container_root(self):
        self.assertEqual(self.run_probe('["name=seccomp","name=rootless"]'), "0:0\n")

    def host_identity(self):
        uid = subprocess.check_output(["id", "-u"], text=True).strip()
        gid = subprocess.check_output(["id", "-g"], text=True).strip()
        return f"{uid}:{gid}\n"

    def test_rootful_security_options_keep_host_uid_gid(self):
        self.assertEqual(self.run_probe('["name=seccomp","name=apparmor"]'), self.host_identity())

    def test_failed_or_unrecognized_probe_keeps_host_uid_gid(self):
        self.assertEqual(self.run_probe("not-json", 1), self.host_identity())
        self.assertEqual(self.run_probe("unknown"), self.host_identity())

    def test_only_the_three_host_identity_fetch_sites_use_the_helper(self):
        for name in ("install.sh", "vllm-lane.sh", "prepare-lane.sh"):
            text = (REPO / name).read_text()
            self.assertIn('--user "$(ckpt_fetch_user)"', text, name)
            self.assertNotIn('--user "$(id -u):$(id -g)"', text, name)


if __name__ == "__main__":
    unittest.main()

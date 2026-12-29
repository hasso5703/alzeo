#!/usr/bin/env python3
"""An update that waits for its Load (2026-11-16 and 17): the cockpit reads
the lane units waiting in $CONFIG_DIR/pending (what each lacks beside it), calls such a lane not prepared so that its
Load prepares it first, and apply_pending puts the waiting unit in place once the box has all it reads (lanes.sh's
unit_needs, asked again), through the fixed staging path its exact sudoers line allows. The cockpit runs live here,
on a config folder of the test's own, its sudo and unit_needs stubbed."""
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
REPO = HERE.parents[2]
sys.path.insert(0, str(DASH))
ENV_BEFORE = dict(os.environ)
UNIT = "qwen38-sglang.service"


def tearDownModule():
    os.environ.clear()
    os.environ.update(ENV_BEFORE)


class Ran(str):
    ok = True


class RanFail(str):
    ok = False


class ApplyPending(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-apply-pending-"))
        (cls.tmp / "config").mkdir()
        (cls.tmp / "config" / "api-key").write_text("k\n")
        closed = "http://127.0.0.1:1"
        os.environ.update(HOME=str(cls.tmp), COCKPIT_DRY_RUN="0", COCKPIT_CONFIG_DIR=str(cls.tmp / "config"),
                          COCKPIT_REPO_DIR=str(REPO), COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0",
                          COCKPIT_AUTOHEAL="0", COCKPIT_ENGINE=closed, COCKPIT_PROXY=closed, COCKPIT_IMAGE=closed,
                          COCKPIT_IMAGE_H3=closed, COCKPIT_VIDEO=closed, COCKPIT_TRANSCRIBE=closed, COCKPIT_UNIT_DIR=str(cls.tmp / "units"))
        spec = importlib.util.spec_from_file_location("cockpit_apply_pending_under_test", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)
        # every unit the module reads or writes is the test's own: never the box's (a test wrote a real checkpoint
        # away on 2026-10-22; this one reached /etc/systemd/system before this line, refused for want of root)
        units = cls.tmp / "units"
        units.mkdir()
        for name, value in list(vars(cls.cp).items()):
            if name.endswith("_UNIT_PATH") and isinstance(value, Path):
                setattr(cls.cp, name, units / value.name)
        cls.cp.UNIT_PATHS = {k: units / k for k in cls.cp.UNIT_PATHS}
        cls.cp.UNIT_DIR = units

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.pdir = self.cp.PENDING_DIR
        shutil.rmtree(self.pdir, ignore_errors=True)
        self.pdir.mkdir(parents=True)
        (self.pdir / UNIT).write_text("[Service]\nExecStart=new\n")
        (self.pdir / (UNIT + ".needs")).write_text("image lmsysorg/sglang@sha256:" + "b" * 64 + "\n")
        # the unit in place the waiting one was rendered against (its sha256 in <unit>.base, lanes.sh)
        self.in_place = self.cp.UNIT_DIR / UNIT
        self.in_place.write_text("[Service]\nExecStart=old\n")
        import hashlib
        (self.pdir / (UNIT + ".base")).write_text(hashlib.sha256(self.in_place.read_bytes()).hexdigest() + "\n")
        self.lacks, self.calls = "", []
        real_sp = subprocess.run

        def fake_sp(argv, **kw):
            if argv[:2] == ["bash", "-c"] and "unit_needs" in argv[2]:
                return subprocess.CompletedProcess(argv, 0, self.lacks, "")
            return real_sp(argv, **kw)
        self.cp.subprocess.run = fake_sp
        self.addCleanup(setattr, self.cp.subprocess, "run", real_sp)

        def fake_run(argv, timeout=5.0, merge_err=False, errors="strict"):
            if argv[0] == "sudo":
                self.calls.append(argv)
                if argv[2] == "/usr/bin/install":
                    shutil.copyfile(argv[5], self.cp.UNIT_DIR / Path(argv[6]).name)
            return Ran("")
        self.cp.run = fake_run

    def act(self, unit=UNIT):
        code, body = self.cp.start_action("apply_pending", {"unit": unit})
        self.assertEqual(code, 202, body)
        job = self.cp.JOBS[body["job"]]
        for _ in range(200):
            if job.status != "running":
                break
            time.sleep(0.05)
        return job

    def test_lock_held_by_shell_refuses_the_job(self):
        from types import SimpleNamespace
        script = f'. "{REPO}/lanes/lanes.sh"; unit_pending_lock && echo locked && read -r _'
        with subprocess.Popen(["bash", "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              env={**os.environ, "CONFIG_DIR": str(self.cp.CONFIG_DIR)}, text=True) as proc:
            try:
                self.assertEqual(proc.stdout.readline(), "locked\n")
                ok, _, _ = self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
                self.assertFalse(ok)
                self.assertFalse(self.calls)
            finally:
                proc.communicate("\n", timeout=5)

    def test_a_replacement_flash_wait_during_patch_survives(self):
        from unittest.mock import patch
        flash = "qwen38-flash.service"
        launch = self.cp.CONFIG_DIR / "launch-flash.sh"
        launch.write_bytes(b"old")
        (self.pdir / flash).write_bytes(b"wrapper")
        (self.pdir / (flash + ".base")).write_text(hashlib.sha256(b"old").hexdigest())
        waiting = self.pdir / launch.name
        waiting.write_bytes(b"#!/bin/bash\nchecked\n")

        def replace(unit, src):
            self.assertEqual(src, launch)
            waiting.write_bytes(b"next")
            return subprocess.CompletedProcess([], 0, "", "")

        with patch.object(self.cp, "patch_waiting_checkpoint", side_effect=replace):
            self.assertEqual(self.act(flash).status, "failed")
        self.assertEqual(launch.read_bytes(), b"#!/bin/bash\nchecked\n")
        self.assertEqual(waiting.read_bytes(), b"next")
        self.assertEqual(self.cp.pending_state(flash), "current")

    def test_truncated_legacy_render_with_a_valid_base_is_kept(self):
        for data in (b"[Se", b"[Service]\nExecStart=", b"[Service]\nExecStart=x\0"):
            with self.subTest(data=data):
                (self.pdir / UNIT).write_bytes(data)
                self.assertEqual(self.act().status, "failed")
                self.assertEqual((self.pdir / UNIT).read_bytes(), data)
                self.assertFalse(self.calls)

    def test_service_candidates_agree_with_the_switch(self):
        # A continuation consumes the next non-comment line. An empty assignment
        # clears earlier ExecStart commands, including across repeated sections.
        src = self.pdir / UNIT

        def switch():
            return subprocess.run(["bash", "-c", '. "$1"; unit_pending_candidate "$2"', "test",
                                   str(REPO / "lanes/lanes.sh"), str(src)],
                                  env={"HOME": str(self.tmp), "PATH": "/usr/bin:/bin"},
                                  capture_output=True, timeout=5).returncode == 0

        for data in (b"[Service]\n[Install]\nExecStart=/bin/test\n",
                     b"ExecStart=/bin/test\n[Service]\n",
                     b"[Service]\nExecStart=x\n[Install]\nExecStart=y\n",
                     b"[Service]\n ;ExecStart=x\n#ExecStart=y\n",
                     b"[Service]\nEnvironment=X=1 \\\n# comment\nExecStart=x\n",
                     b"[Unit]\nDescription=x \\\n[Service]\nExecStart=x\n",
                     b"[Service]\nExecStart=/bin/test \\\n",
                     b"[Service]\nExecStart=x \\\n ;more\n\n",
                     b"[Service]\nExecStart=x \\\n[Install]\n",
                     b"[Service]\nExecStart=x\0\n",
                     b"[Service]\nExecStart=x\nExecStart=\n",
                     b"[Service]\nExecStart=x\n[Service]\n ExecStart = \t\r\n"):
            with self.subTest(data=data):
                src.write_bytes(data)
                self.assertFalse(switch())
                self.assertEqual(self.act().status, "failed")
                self.assertEqual(src.read_bytes(), data)
                self.assertFalse(self.calls)
        templates = sorted((REPO / "systemd").glob("*.service.template"))
        self.assertTrue(templates)
        for data in [p.read_bytes() for p in templates] + [
                b" [Service]\r\n ExecStart = /bin/test\r\n",
                b"[Service]\nExecStart=/bin/test \\\n# comment\n   arg\n[Install]\n",
                b"[Service]\nExecStart=x\nExecStart=\nExecStart=y",
                b"[Service]\nEnvironment=X=abc\\\\\nExecStart=x\n"]:
            with self.subTest(data=data[:100]):
                src.write_bytes(data)
                self.assertTrue(switch())
                self.assertTrue(self.cp.pending_service_candidate(data))

    def test_failed_install_that_already_changed_the_unit_is_retryable(self):
        def late_failure(argv, **kwargs):
            self.calls.append(argv)
            shutil.copyfile(argv[5], self.in_place)
            return RanFail("interrupted")

        self.cp.run = late_failure
        self.assertEqual(self.act().status, "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.cp.pending_state(UNIT), "current")

    def test_backup_failure_prevents_install(self):
        prev = self.cp.CONFIG_DIR / f"{UNIT}.prev"
        prev.unlink(missing_ok=True)
        prev.mkdir()
        self.addCleanup(prev.rmdir)
        self.assertEqual(self.act().status, "failed")
        self.assertFalse(self.calls)
        self.assertEqual(self.cp.pending_state(UNIT), "current")

    def test_partial_install_is_incomplete_on_retry_and_keeps_the_wait(self):
        candidate = (self.pdir / UNIT).read_bytes()
        original = self.in_place.read_bytes()
        backup = self.cp.CONFIG_DIR / f"{UNIT}.prev"
        proof = self.pdir / f"{UNIT}.base"
        for damaged in (candidate[:11], b"", None, b"external edit"):
            with self.subTest(damaged=damaged):
                self.calls.clear()
                self.in_place.write_bytes(original)
                proof.write_text(hashlib.sha256(original).hexdigest() + "\n")

                def partial(argv, **kwargs):
                    self.calls.append(argv)
                    if damaged is None:
                        self.in_place.unlink()
                    else:
                        self.in_place.write_bytes(damaged)
                    return RanFail("interrupted")

                self.cp.run = partial
                first = self.act()
                self.assertEqual(first.status, "failed")
                self.assertIn(backup.name, "\n".join(first.lines))
                self.assertEqual(self.cp.pending_state(UNIT), "incomplete")
                self.assertNotIn(UNIT, self.cp.collect_pending_targets())
                retry = self.act()
                self.assertEqual(retry.status, "failed")
                self.assertIn("incomplete", "\n".join(retry.lines))
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(backup.read_bytes(), original)
                self.assertEqual((self.pdir / UNIT).read_bytes(), candidate)
                self.assertEqual(self.in_place.read_bytes() if self.in_place.exists() else None, damaged)

    def test_a_failed_install_that_changed_nothing_restores_the_original_proof(self):
        proof = self.pdir / f"{UNIT}.base"
        saved = proof.read_bytes().strip()
        proof.write_bytes(saved)
        states = []

        def untouched(argv, **kwargs):
            states.append(self.cp.pending_state(UNIT))
            return RanFail("no write")

        self.cp.run = untouched
        self.assertEqual(self.act().status, "failed")
        self.assertEqual(states, ["incomplete"])
        self.assertEqual(proof.read_bytes(), saved)
        self.assertEqual(self.cp.pending_state(UNIT), "current")

    def test_installed_bytes_must_match_before_daemon_reload(self):
        def wrong_install(argv, **kwargs):
            self.calls.append(argv)
            self.in_place.write_text("different")
            return Ran("")
        self.cp.run = wrong_install
        self.assertEqual(self.act().status, "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertTrue((self.pdir / UNIT).exists())

    def test_incomplete_proof_keeps_both_files_and_blocks_the_target(self):
        from types import SimpleNamespace
        base = self.pdir / (UNIT + ".base")
        digest = base.read_bytes().strip()
        for value in (None, b"", digest[:-1], digest + b"\n\n", digest + b" ignored", b"\xff"):
            with self.subTest(value=value):
                base.unlink(missing_ok=True)
                if value is not None:
                    base.write_bytes(value)
                ok, _, _ = self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
                self.assertFalse(ok)
                self.assertEqual(self.calls, [])
                self.assertTrue((self.pdir / UNIT).exists())
                self.assertNotIn(UNIT, self.cp.collect_pending_targets())
                self.assertIn("incomplete", self.cp.pending_units()[UNIT][0])

    def test_a_legacy_load_cannot_drop_the_launcher_or_needs_between_renames(self):
        from types import SimpleNamespace
        # v1.73.3 enters apply_pending only when the unit name is visible.
        # It accepts a missing proof and deletes every file on any mismatch.
        # Interrupt the real writer before each public rename, then reinstall.
        script = """
            . "$1/lanes/lanes.sh"
            unit_needs(){ echo "image $GEN"; }
            mv(){ [ "$3" != "$STOP" ] && command mv "$@"; }
            unit_render_begin "$2"
            unit_pending_lock
            unit_pending_put "$3" "$2" "$4"
        """
        for unit in (UNIT, "qwen38-flash.service"):
            flash = unit != UNIT
            job = SimpleNamespace(params={"unit": unit})
            installed = self.cp.CONFIG_DIR / "launch-flash.sh" if flash else self.in_place
            old = b"#!/bin/bash\nold\n" if flash else installed.read_bytes()
            installed.write_bytes(old)
            wrapper = self.cp.UNIT_DIR / unit
            if flash:
                wrapper.write_text("[Service]\nExecStart=launch\n")
            candidate = self.tmp / "rendered"
            marker = self.pdir / unit
            needs = self.pdir / (unit + ".needs")
            base = self.pdir / (unit + ".base")
            payload = self.pdir / installed.name

            def publish(gen, stop=""):
                candidate.write_text(("#!/bin/bash\n" if flash else "[Service]\nExecStart=") + gen + "\n")
                env = {"HOME": str(self.tmp), "TMPDIR": str(self.tmp), "PATH": os.environ["PATH"],
                       "CONFIG_DIR": str(self.cp.CONFIG_DIR), "LANES_UNIT_DIR": str(self.cp.UNIT_DIR),
                       "GEN": gen, "STOP": str(stop)}
                return subprocess.run(["bash", "-eu", "-c", script, "test", str(REPO), str(installed),
                                       str(candidate), str(wrapper) if flash else ""], capture_output=True,
                                      text=True, timeout=10, env=env)

            def waiting_files():
                # Include the private recovery directories as well as the
                # published files. A refused Load must leave both untouched.
                return {p.relative_to(self.pdir): None if p.is_dir() else p.read_bytes()
                        for p in self.pdir.rglob("*")}

            if flash:
                # First install, no wrapper or launcher in pending yet.
                self.assertNotEqual(publish("first", payload).returncode, 0)
                self.assertFalse(marker.exists() or payload.exists())
                self.assertFalse(self.cp.job_apply_pending(job)[0])
                self.assertEqual(needs.read_text(), "image first\n")
            for stop in [needs, base, marker] + ([payload] if flash else []):
                with self.subTest(unit=unit, stop=stop.name):
                    prior = publish("first")
                    self.assertEqual(prior.returncode, 0, prior.stderr)
                    existing = set(self.pdir.glob(".stage.*/previous"))
                    previous = {p.name: p.read_bytes() for p in (marker, needs, base, payload)}
                    failed = publish("second", stop)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertFalse(marker.exists(), "an old cockpit could consume this partial wait")
                    self.assertIn("incomplete", self.cp.pending_units()[unit][0])
                    self.assertNotIn(unit, self.cp.collect_pending_targets())
                    saved, = set(self.pdir.glob(".stage.*/previous")) - existing
                    self.assertEqual(previous, {p.name: p.read_bytes() for p in saved.iterdir()})
                    before = waiting_files()
                    ok, lines, _ = self.cp.job_apply_pending(job)
                    self.assertFalse(ok, lines)
                    self.assertIn("incomplete", lines[0])
                    self.assertFalse(self.calls)
                    self.assertEqual(before, waiting_files())
                    self.assertEqual(installed.read_bytes(), old)
                    repaired = publish("second")
                    self.assertEqual(repaired.returncode, 0, repaired.stderr)
                    self.assertEqual(previous, {p.name: p.read_bytes() for p in saved.iterdir()})
                    self.assertEqual(self.cp.pending_state(unit), "current")
                    self.assertEqual(self.cp.pending_units()[unit], ["image second"])
                    self.assertEqual(payload.read_bytes(), candidate.read_bytes())
                    self.assertEqual(marker.read_bytes(), (wrapper if flash else candidate).read_bytes())
            ok, lines, _ = self.cp.job_apply_pending(job)
            self.assertTrue(ok, lines)
            self.assertEqual(installed.read_bytes(), candidate.read_bytes())
            self.assertNotIn(unit, self.cp.pending_units())
            if flash:
                self.assertFalse(self.calls)
            self.calls.clear()

    def test_lost_installed_unit_or_marker_does_not_authorize_install(self):
        from types import SimpleNamespace
        self.in_place.unlink()
        ok, _, _ = self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
        self.assertFalse(ok)
        self.assertTrue((self.pdir / UNIT).exists())
        flash = "qwen38-flash.service"
        (self.pdir / "launch-flash.sh").write_text("candidate")
        ok, _, _ = self.cp.job_apply_pending(SimpleNamespace(params={"unit": flash}))
        self.assertFalse(ok)
        self.assertIn("incomplete", self.cp.pending_units()[flash][0])
        self.assertTrue((self.pdir / "launch-flash.sh").exists())
        self.assertEqual(self.calls, [])

    def test_switch_during_needs_check_is_not_overwritten(self):
        from types import SimpleNamespace

        def switch(argv, **kwargs):
            self.in_place.write_text("new choice\n")
            return subprocess.CompletedProcess(argv, 0, "", "")

        self.cp.subprocess.run = switch
        ok, _, _ = self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
        self.assertFalse(ok)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.in_place.read_text(), "new choice\n")

    def test_what_waits_is_read_with_what_it_lacks(self):
        self.assertEqual(self.cp.pending_units(), {UNIT: ["image lmsysorg/sglang@sha256:" + "b" * 64]})

    def test_the_waits_target_is_read_from_the_pending_unit(self):
        # the Load toward another target than the wait's neither prepares nor poses it (third review of
        # v1.52.0, 2026-11-19, GLM 5.3): the page reads which target each waiting unit serves
        (self.pdir / UNIT).write_text("[Service]\nExecStart=x --model-path RadixArk/Qwen3.8-27B-NVFP4 --revision "
                                      + "1" * 40 + "\n")
        self.assertEqual(self.cp.collect_pending_targets(), {UNIT: "stock"})
        (self.pdir / UNIT).write_text("[Service]\nExecStart=x --model-path Qwen/Qwen3.8-27B-FP8 --revision "
                                      + "2" * 40 + "\n")
        self.assertEqual(self.cp.collect_pending_targets(), {UNIT: "fp8"})
        (self.pdir / UNIT).write_text("[Service]\nExecStart=x --model-path some/other --revision " + "3" * 40 + "\n")
        self.assertEqual(self.cp.collect_pending_targets(), {UNIT: None})

    def test_the_flash_waits_target_is_read_from_its_pending_launcher(self):
        flash = "qwen38-flash.service"
        (self.pdir / flash).write_text("[Service]\nExecStart=launch\n")
        (self.pdir / "launch-flash.sh").write_text("#!/bin/bash\n--model-path nvidia/Qwen3.8-Flash-Next-NVFP4 --revision "
                                                   + "4" * 40 + "\n")
        launcher = self.cp.CONFIG_DIR / "launch-flash.sh"
        launcher.write_text("old")
        (self.pdir / (flash + ".base")).write_text(hashlib.sha256(launcher.read_bytes()).hexdigest())
        self.assertEqual(self.cp.collect_pending_targets()[flash], "flash-nvda")

    def test_a_wait_whose_unit_in_place_changed_since_is_marked_stale_before_the_load(self):
        # said by pending_units, so the card says it and proposes no Load that would download then drop it
        # (review of v1.52.0, 2026-11-19)
        self.in_place.write_text("[Service]\nExecStart=switched to another target\n")
        self.assertEqual(self.cp.pending_units(),
                         {UNIT: ["stale: the unit in place changed since this update waited (a switch); "
                                 "it is dropped, ./install.sh writes it again"]})

    def test_the_flash_lanes_wait_is_marked_stale_off_its_launchers_base(self):
        flash = "qwen38-flash.service"
        (self.pdir / flash).write_text("[Service]\nExecStart=launch\n")
        (self.pdir / "launch-flash.sh").write_text("#!/bin/bash\nnew\n")
        (self.pdir / (flash + ".needs")).write_text("image x\n")
        launcher = self.cp.CONFIG_DIR / "launch-flash.sh"
        launcher.write_text("#!/bin/bash\nold\n")
        import hashlib
        (self.pdir / (flash + ".base")).write_text(hashlib.sha256(b"another launcher").hexdigest() + "\n")
        self.assertEqual(self.cp.pending_units()[flash],
                         ["stale: the unit in place changed since this update waited (a switch); "
                          "it is dropped, ./install.sh writes it again"])
        (self.pdir / (flash + ".base")).write_text(hashlib.sha256(launcher.read_bytes()).hexdigest() + "\n")
        self.assertEqual(self.cp.pending_units()[flash], ["image x"])

    def test_a_lane_whose_update_waits_stays_built(self):
        # it serves, or can start, the release it served: its Load prepares the update (the page's journey), and its
        # Start as installed, its runtime's line and Library's Download stay (code review of v1.52.0)
        src = (self.cp.REPO_DIR / "dashboard" / "cockpit.py").read_text()
        body = src[src.index("def lane_prepared(lane: str):"):src.index("# ---- An update that waits for its Load")]
        self.assertNotIn("PENDING_DIR", body)

    def test_a_waiting_unit_rendered_before_a_switch_is_dropped_not_put(self):
        self.in_place.write_text("[Service]\nExecStart=switched to another target\n")
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.cp.pending_units(), {})
        self.assertTrue(any("changed since the update" in ln for ln in job.lines), job.lines)

    def test_a_waiting_unit_whose_checkpoint_is_not_on_the_box_is_not_put_in_place(self):
        # apply_pending alone (an API call, steps clicked in another order) must not pose a unit whose
        # weights are not there: the lane would serve in memory and not start at its next boot
        # (review of v1.52.0, 2026-11-19)
        self.lacks = "checkpoint RadixArk/Qwen3.8-27B-NVFP4@" + "2" * 40 + "\n"
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual(self.calls, [])
        self.assertTrue((self.pdir / UNIT).exists(), "the wait is kept, not cleared")
        self.assertTrue(any("still lacks" in ln and "checkpoint" in ln for ln in job.lines), job.lines)

    def test_a_unit_that_still_lacks_something_is_not_put_in_place(self):
        self.lacks = "image lmsysorg/sglang@sha256:" + "b" * 64 + "\n"
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual(self.calls, [])
        self.assertTrue((self.pdir / UNIT).exists())
        self.assertTrue(any("still lacks" in ln for ln in job.lines), job.lines)

    def test_once_the_box_has_it_all_it_goes_in_place_by_the_exact_sudoers_line(self):
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)
        stage = str(self.cp.CONFIG_DIR / f"{UNIT}.switch-stage")
        self.assertEqual(self.calls, [["sudo", "-n", "/usr/bin/install", "-m", "644", stage, f"/etc/systemd/system/{UNIT}"],
                                      ["sudo", "-n", "/usr/bin/systemctl", "daemon-reload"]])
        sudoers = (DASH / "sudoers-cockpit.template").read_text()
        self.assertIn(f"/usr/bin/install -m 644 __HOME__/.config/qwen38/{UNIT}.switch-stage /etc/systemd/system/{UNIT}",
                      sudoers)
        self.assertEqual(self.cp.pending_units(), {})
        self.assertFalse(Path(stage).exists())

    def test_the_embeddings_lanes_wait_goes_in_place_by_its_own_sudoers_line(self):
        # the embeddings lane has no switch to put its new unit in place (a lane beside every lane): its Load's
        # apply_pending does, as the 27B's, and the action refused it, 400 "invalid unit", the Load stopping
        # there (code review of v1.60.0). Its server reads its snapshot as it is: no checkpoint to patch
        import hashlib
        embed = "qwen38-embed.service"
        (self.pdir / embed).write_text("[Service]\nExecStart=new embed\n")
        (self.pdir / (embed + ".needs")).write_text("image lmsysorg/sglang@sha256:" + "c" * 64 + "\n")
        in_place = self.cp.UNIT_DIR / embed
        in_place.write_text("[Service]\nExecStart=old embed\n")
        self.addCleanup(in_place.unlink, missing_ok=True)
        (self.pdir / (embed + ".base")).write_text(hashlib.sha256(in_place.read_bytes()).hexdigest() + "\n")
        self.assertIn(embed, self.cp.pending_units())
        job = self.act(embed)
        self.assertEqual(job.status, "done", job.lines)
        stage = str(self.cp.CONFIG_DIR / f"{embed}.switch-stage")
        self.assertEqual(self.calls, [["sudo", "-n", "/usr/bin/install", "-m", "644", stage, f"/etc/systemd/system/{embed}"],
                                      ["sudo", "-n", "/usr/bin/systemctl", "daemon-reload"]])
        sudoers = (DASH / "sudoers-cockpit.template").read_text()
        self.assertIn(f"/usr/bin/install -m 644 __HOME__/.config/qwen38/{embed}.switch-stage /etc/systemd/system/{embed}",
                      sudoers)
        self.assertNotIn(embed, self.cp.pending_units())
        self.assertFalse(Path(stage).exists())

    def test_the_unit_in_place_is_kept_beside_the_pose(self):
        # <unit>.prev holds what served before the pose: a new unit that does not start leaves it to
        # put back by hand (fifth review of v1.52.0, 2026-11-19: nothing kept it)
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)
        prev = self.cp.CONFIG_DIR / f"{UNIT}.prev"
        self.assertTrue(prev.is_file(), "the unit in place is copied before the install")
        self.assertEqual(prev.read_text(), "[Service]\nExecStart=old\n")

    def test_a_daemon_reload_that_fails_after_an_install_that_worked_leaves_no_wait(self):
        # the unit is in place, so the wait is cleared however the reload goes, and the failure says so:
        # a retry must not read the leftover wait as stale (a switch) and drop it with a false message
        # (fifth review of v1.52.0, 2026-11-19, GLM 5.3)
        def failing_run(argv, timeout=5.0, merge_err=False, errors="strict"):
            if argv[0] == "sudo":
                self.calls.append(argv)
                if "daemon-reload" in argv:
                    return RanFail("systemd busy")
                shutil.copyfile(argv[5], self.in_place)
            return Ran("")
        self.cp.run = failing_run
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual([c[2] for c in self.calls], ["/usr/bin/install", "/usr/bin/systemctl"])
        self.assertTrue(any("the unit is in place, systemd did not reload it" in ln for ln in job.lines), job.lines)
        self.assertFalse(any("changed since" in ln or "stale" in ln for ln in job.lines),
                         "no switch message: the unit IS in place")
        self.assertEqual(self.cp.pending_units(), {}, "the wait is cleared: the unit is in place")
        stage = self.cp.CONFIG_DIR / f"{UNIT}.switch-stage"
        self.assertFalse(stage.exists(), "the stage is not left behind")
        # a retry says there is nothing to apply, not that the update was dropped as stale
        self.calls.clear()
        job = self.act()
        self.assertEqual(self.calls, [])
        self.assertTrue(any("no update waits" in ln for ln in job.lines), job.lines)

    def test_an_install_that_fails_keeps_the_wait_for_the_retry(self):
        def failing_run(argv, timeout=5.0, merge_err=False, errors="strict"):
            if argv[0] == "sudo":
                self.calls.append(argv)
                return RanFail("no")
            return Ran("")
        self.cp.run = failing_run
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual(len(self.calls), 1, "the reload is not asked after a failed install")
        self.assertTrue(any("install failed" in ln for ln in job.lines), job.lines)
        self.assertTrue((self.pdir / UNIT).exists(), "nothing was put in place: the wait is kept")
        self.assertFalse((self.cp.CONFIG_DIR / f"{UNIT}.switch-stage").exists())

    def test_every_unit_that_can_wait_has_its_sudoers_line(self):
        sudoers = (DASH / "sudoers-cockpit.template").read_text()
        self.assertEqual(self.cp.PENDING_UNITS, ("qwen38-sglang.service", "qwen38-flash.service"))
        for unit in ("qwen38-sglang.service",):     # the flash lane's launcher is the user's file: no sudo (below)
            with self.subTest(unit=unit):
                self.assertIn(f"/usr/bin/install -m 644 __HOME__/.config/qwen38/{unit}.switch-stage /etc/systemd/system/{unit}",
                              sudoers)


    def test_the_flash_lanes_launcher_goes_in_place_with_no_sudo(self):
        flash = "qwen38-flash.service"
        (self.pdir / flash).write_text("[Service]\nExecStart=launch\n")
        (self.pdir / "launch-flash.sh").write_text("#!/bin/bash\nnew\n")
        (self.pdir / (flash + ".needs")).write_text("image x\n")
        launcher = self.cp.CONFIG_DIR / "launch-flash.sh"
        launcher.write_text("#!/bin/bash\nold\n")
        (self.pdir / (flash + ".base")).write_text(hashlib.sha256(launcher.read_bytes()).hexdigest() + "\n")
        code, body = self.cp.start_action("apply_pending", {"unit": flash})
        self.assertEqual(code, 202, body)
        job = self.cp.JOBS[body["job"]]
        for _ in range(200):
            if job.status != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job.status, "done", job.lines)
        self.assertEqual(launcher.read_text(), "#!/bin/bash\nnew\n")
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertEqual(self.calls, [], "no sudo for the user's own file")
        self.assertNotIn(flash, self.cp.pending_units())
        prev = self.cp.CONFIG_DIR / "launch-flash.sh.prev"
        self.assertEqual(prev.read_text(), "#!/bin/bash\nold\n", "the launcher in place is kept beside the pose")


    def test_a_flash_wait_whose_launcher_is_gone_refuses_and_clears_without_asking_unit_needs(self):
        # pending/qwen38-flash.service without pending/launch-flash.sh: what waits is the launcher, and src
        # is only a copy of the unit in place, so nothing can be posed, unit_needs must not run on that copy,
        # and the job must not report a success that posed nothing (fifth review of v1.52.0, 2026-11-19,
        # GLM 5.3)
        flash = "qwen38-flash.service"
        (self.pdir / flash).write_text("[Service]\nExecStart=launch\n")
        (self.pdir / (flash + ".needs")).write_text("image x\n")
        launcher = self.cp.CONFIG_DIR / "launch-flash.sh"
        launcher.write_text("#!/bin/bash\nold\n")
        import hashlib
        (self.pdir / (flash + ".base")).write_text(hashlib.sha256(launcher.read_bytes()).hexdigest() + "\n")
        needs_calls = []
        real_sp = subprocess.run

        def spy_sp(argv, **kw):
            if argv[:2] == ["bash", "-c"] and "unit_needs" in argv[2]:
                needs_calls.append(argv[2])
                return subprocess.CompletedProcess(argv, 0, "", "")
            return real_sp(argv, **kw)
        self.cp.subprocess.run = spy_sp
        code, body = self.cp.start_action("apply_pending", {"unit": flash})
        self.assertEqual(code, 202, body)
        job = self.cp.JOBS[body["job"]]
        for _ in range(200):
            if job.status != "running":
                break
            time.sleep(0.05)
        self.assertEqual(job.status, "failed", job.lines)
        self.assertTrue(any("the launch script that waited is gone: ./install.sh writes it again" in ln
                            for ln in job.lines), job.lines)
        self.assertEqual(needs_calls, [], "unit_needs ran on the copy of the unit in place")
        self.assertEqual(launcher.read_text(), "#!/bin/bash\nold\n", "nothing was posed")
        self.assertNotIn(flash, self.cp.pending_units(), "the incoherent wait is cleared")
        self.assertFalse((self.pdir / flash).exists())
        self.assertFalse((self.pdir / (flash + ".needs")).exists())

class TheApplyPendingPatchesTheWaitingCheckpointAfterThePose(unittest.TestCase):
    """Render a private template before installing the command, publish the pair before daemon-reload,
    and only then patch the checkpoint config for the window the installed unit serves. Run in the
    prepare, the patch touched the config the unit previously in place still served when the wait serves
    the same snapshot with another window: a restart before the pose left a 1M lane that no longer
    loads. The cockpit runs live here, on a config folder and a cache of the test's own; only the
    unit_needs probe and sudo are stubbed, the patch scripts are the repo's own."""

    REV = "3" * 40
    IMG = "lmsysorg/sglang@sha256:" + "c" * 64
    REPO_MODEL = "RadixArk/Qwen3.8-27B-NVFP4"

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-apply-patch-"))
        (cls.tmp / "config").mkdir()
        (cls.tmp / "config" / "api-key").write_text("k\n")
        closed = "http://127.0.0.1:1"
        os.environ.update(HOME=str(cls.tmp), COCKPIT_DRY_RUN="0", COCKPIT_CONFIG_DIR=str(cls.tmp / "config"),
                          COCKPIT_REPO_DIR=str(REPO), COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0",
                          COCKPIT_AUTOHEAL="0", COCKPIT_ENGINE=closed, COCKPIT_PROXY=closed, COCKPIT_IMAGE=closed,
                          COCKPIT_IMAGE_H3=closed, COCKPIT_UNIT_DIR=str(cls.tmp / "units"))
        spec = importlib.util.spec_from_file_location("cockpit_apply_patch_under_test", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)
        cls.real_run = staticmethod(cls.cp.run)
        units = cls.tmp / "units"
        units.mkdir()
        for name, value in list(vars(cls.cp).items()):
            if name.endswith("_UNIT_PATH") and isinstance(value, Path):
                setattr(cls.cp, name, units / value.name)
        cls.cp.UNIT_PATHS = {k: units / k for k in cls.cp.UNIT_PATHS}
        cls.cp.UNIT_DIR = units

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        cp = self.cp
        self.pdir = cp.PENDING_DIR
        shutil.rmtree(self.pdir, ignore_errors=True)
        self.pdir.mkdir(parents=True)
        for unit in cp.PENDING_UNITS:
            self.addCleanup(shutil.rmtree, cp.CONFIG_DIR / (".start-" + unit), ignore_errors=True)
        shutil.copyfile(REPO / "lanes/lane-head.sh", cp.CONFIG_DIR / "lane-head.sh")
        # a fabricated cache holding the waiting revision's snapshot, as if the Load's prepare had
        # just fetched it; the waiting unit is a 1M one mounting that cache
        self.hf = self.tmp / "hf"
        shutil.rmtree(self.hf, ignore_errors=True)
        snap = self.hf / "hub" / ("models--" + self.REPO_MODEL.replace("/", "--")) / "snapshots" / self.REV
        snap.mkdir(parents=True)
        (snap / "config.json").write_text('{"text_config": {"max_position_embeddings": 262144, '
                                          '"rope_scaling": {"type": "linear"}}}\n')
        spec = importlib.util.spec_from_file_location("pt_anchors", REPO / "lanes/patch-template.py")
        pt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pt)
        (snap / "chat_template.jinja").write_text(
            "\n".join((pt.EFFORT_ANCHOR, pt.LEAN_ANCHOR, pt.MSG_ANCHOR, pt.SYSTEM_ANCHOR,
                       pt.TOOL_REF_ANCHOR, pt.TOOL_REF_RAISE)) + "\n")
        self.snap = snap
        (self.pdir / UNIT).write_text(
            "[Service]\nExecStart=/usr/bin/docker run --rm "
            f"-v {self.hf}:/root/.cache/huggingface {self.IMG} \\\n"
            f"  python3 -m sglang.launch_server --model-path {self.REPO_MODEL} --revision {self.REV} "
            "--context-length 1010000 --port 30000\n")
        (self.pdir / (UNIT + ".needs")).write_text("image " + self.IMG + "\n")
        self.in_place = cp.UNIT_DIR / UNIT
        self.in_place.write_text("[Service]\nExecStart=old\n")
        import hashlib
        (self.pdir / (UNIT + ".base")).write_text(hashlib.sha256(self.in_place.read_bytes()).hexdigest() + "\n")
        self.calls = []
        real_sp = subprocess.run

        def fake_sp(argv, **kw):
            if argv[:2] == ["bash", "-c"] and "unit_needs" in argv[2]:
                return subprocess.CompletedProcess(argv, 0, "", "")
            # The placeholder services have no systemd instance. Exercise
            # the real probe when the test supplies an older manager below.
            if argv[:2] == ["bash", "-c"] and "unit_pair_start_safe" in argv[2] and not self.use_manager:
                marker = cp.CONFIG_DIR / (".start-" + argv[-1]) / "applying"
                return subprocess.CompletedProcess(argv, 0 if marker.is_dir() else 1, "", "")
            return real_sp(argv, **kw)
        self.use_manager = False
        cp.subprocess.run = fake_sp
        self.addCleanup(setattr, cp.subprocess, "run", real_sp)

        def fake_run(argv, timeout=5.0, merge_err=False, errors="strict"):
            if argv[0] == "sudo":
                self.calls.append(argv)
                if argv[2] == "/usr/bin/install":
                    shutil.copyfile(argv[5], self.cp.UNIT_DIR / Path(argv[6]).name)
            return Ran("")
        cp.run = fake_run

    def act(self, unit=UNIT):
        code, body = self.cp.start_action("apply_pending", {"unit": unit})
        self.assertEqual(code, 202, body)
        job = self.cp.JOBS[body["job"]]
        for _ in range(200):
            if job.status != "running":
                break
            time.sleep(0.05)
        return job

    def pair(self, flash=False):
        cfg = self.cp.CONFIG_DIR
        unit = "qwen38-flash.service" if flash else UNIT
        name = "chat-template-flashnext.jinja" if flash else "chat-template-sglang.jinja"
        template = cfg / name
        template.write_text("previous\n'lean' %}\nreasoning_effort|default('xhigh')\n")
        template.chmod(0o640)
        os.utime(template, (1_700_000_000, 1_700_000_000))
        installed = cfg / "launch-flash.sh" if flash else self.in_place
        if flash:
            installed.write_text("#!/bin/bash\nold\n")
            installed.chmod(0o750)
            (self.pdir / unit).write_text("[Service]\nExecStart=launch\n")
            (self.pdir / (unit + ".needs")).write_text("image new\n")
            (self.pdir / (unit + ".base")).write_text(hashlib.sha256(installed.read_bytes()).hexdigest())
            command = (f"#!/bin/bash\ntrue -v {self.hf}:/root/.cache/huggingface "
                       f"--model-path {self.REPO_MODEL} --revision {self.REV}")
        else:
            command = (self.pdir / UNIT).read_text().rstrip()
        (self.pdir / installed.name).write_text(f"{command} --chat-template /out/{name}\n")
        return unit, installed, template

    def custom_wait(self):
        """A verbatim checkpoint keeps its user's template, even on an image update."""
        _, installed, template = self.pair()
        command = self.pdir / UNIT
        cmd = command.read_text().replace(self.REPO_MODEL, "fixture/custom")
        command.write_text(cmd)
        installed.write_text(cmd.replace(self.IMG, "fixture/image:v1"))
        base = self.pdir / (UNIT + ".base")
        base.write_text(hashlib.sha256(installed.read_bytes()).hexdigest() + "\n")
        self.assertIsNone(self.cp.pending_target(UNIT))
        self.assertNotEqual(command.read_bytes(), installed.read_bytes())
        target = self.hf / "hub/models--fixture--custom/snapshots" / self.REV
        target.parent.mkdir(parents=True)
        shutil.copytree(self.snap, target)
        return installed, command, template

    def test_a_kept_27b_uses_the_same_private_template_through_load(self):
        installed, command, template = self.custom_wait()
        pending = command.read_bytes()
        before = self.cp.pending_template_file(template)
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)
        self.assertEqual(self.cp.pending_template_file(template), before)
        self.assertEqual(installed.read_bytes(), pending)
        self.assertFalse(self.cp.pending_present(UNIT))

    def test_load_and_patch_agree_on_the_static_27b_revision(self):
        installed, command, template = self.custom_wait()
        bank = self.hf / "hub/models--fixture--custom"
        main = bank / "snapshots" / ("a" * 40)
        target = bank / "snapshots" / self.REV
        shutil.copytree(target, main)
        (bank / "refs").mkdir()
        (bank / "refs/main").write_text(main.name)
        # Even a coincidentally named ref must not redirect a full commit.
        (bank / "refs" / self.REV).write_text(main.name)
        original = (main / "config.json").read_bytes()
        before = self.cp.pending_template_file(template)
        command.write_text(command.read_text().replace("[Service]", "[Service]\nExecStartPre=/bin/true --revision main")
                           .replace("--revision " + self.REV, '--revision="' + self.REV + '"'))
        pending = command.read_bytes()
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)
        self.assertEqual(installed.read_bytes(), pending)
        self.assertEqual(self.cp.pending_template_file(template), before)
        self.assertEqual(json.loads((target / "config.json").read_text())["text_config"]["max_position_embeddings"],
                         1010000)
        self.assertEqual((main / "config.json").read_bytes(), original)
        self.assertFalse((main / "config.json.pre-yarn").exists())

    def test_the_installed_27b_status_checks_the_served_branch(self):
        from unittest.mock import patch
        installed, _, _ = self.custom_wait()
        repo = self.hf / "hub/models--fixture--custom"
        (repo / "refs/release").mkdir(parents=True)
        (repo / "refs/release/v1").write_text(self.REV)
        (repo / "refs/main").write_text("a" * 40)
        target = repo / "snapshots" / self.REV
        (target / "model.safetensors").write_bytes(b"weights")
        installed.write_text(installed.read_text().replace("--revision " + self.REV, "--revision=release/v1"))
        with patch.object(self.cp, "lane_prepared", return_value=True):
            self.assertEqual(self.cp.checkpoint_bytes(UNIT), len(b"weights"))
            self.assertFalse(self.cp.lane_startable("27b"))
            (target / "config.json").write_text('{"max_position_embeddings": 1010000}')
            self.assertTrue(self.cp.lane_startable("27b"))

    def test_a_local_or_dynamic_checkpoint_cannot_publish_a_kept_27b_pair(self):
        installed, command, template = self.custom_wait()
        old, next_unit = installed.read_text(), command.read_text()
        saved = self.cp.pending_template_file(template)
        for field, value in (("fixture/custom", "/models/local"), (self.REV, "$REV"), (self.REV, "../main"),
                             ("--model-path fixture/custom", "$MODEL_ARGS"),
                             ("--rm", "--rm -v /other:/root/.cache/huggingface:ro")):
            with self.subTest(value=value):
                installed.write_text(old.replace(field, value))
                command.write_text(next_unit.replace(field, value))
                base = self.pdir / (UNIT + ".base")
                base.write_text(hashlib.sha256(installed.read_bytes()).hexdigest() + "\n")
                before = [f.read_bytes() for f in (installed, command, base)]
                job = self.act()
                self.assertEqual(job.status, "failed", job.lines)
                self.assertEqual(self.calls, [])
                self.assertEqual([f.read_bytes() for f in (installed, command, base)], before)
                self.assertEqual(self.cp.pending_template_file(template), saved)
                self.assertFalse(self.cp.pair_interrupted(UNIT))

    def test_custom_load_never_patches_a_different_revision(self):
        installed, command, template = self.custom_wait()
        bank = self.hf / "hub/models--fixture--custom/snapshots"
        other = bank / ("a" * 40)
        target = bank / self.REV
        target.rename(other)
        config = other / "config.json"
        before = config.read_bytes(), self.cp.pending_template_file(template)
        result = self.act()
        self.assertEqual(result.status, "failed", result.lines)
        self.assertEqual((config.read_bytes(), self.cp.pending_template_file(template)), before)
        self.assertFalse(config.with_name("config.json.pre-yarn").exists())
        self.assertTrue(self.cp.pair_interrupted(UNIT))
        self.assertEqual(installed.read_bytes(), command.read_bytes())
        other.rename(target)
        self.assertEqual(self.act().status, "done")
        self.assertEqual(json.loads((target / "config.json").read_text())["text_config"]["max_position_embeddings"],
                         1010000)

    def test_custom_load_does_not_assume_a_different_lanes_switch_target(self):
        _, command, _ = self.custom_wait()
        payload = command.read_text()
        for key in ("FLASH_REV", "QWEN4_35B_REV", "MUSE_REV"):
            command.write_text(payload.replace("fixture/custom", self.cp.rg.PIN_MODELS[key]))
            self.assertIsNone(self.cp.pending_target(UNIT))

    def test_a_kept_27b_does_not_inherit_a_template_across_model_revision_or_cache(self):
        installed, command, template = self.custom_wait()
        saved = self.cp.pending_template_file(template)
        original, candidate = installed.read_text(), command.read_text()
        for old, new in (("fixture/custom", "fixture/old"), (self.REV, "4" * 40),
                         (str(self.hf), "/another/cache"), ("--revision", "--no-pin")):
            with self.subTest(field=old):
                installed.write_text(original.replace(old, new))
                self.assertNotEqual(installed.read_text(), original)
                base = self.pdir / (UNIT + ".base")
                base.write_text(hashlib.sha256(installed.read_bytes()).hexdigest() + "\n")
                job = self.act()
                self.assertEqual(job.status, "failed", job.lines)
                self.assertIn("--with-27b", "\n".join(job.lines))
                self.assertEqual(self.calls, [])
                self.assertEqual(command.read_text(), candidate)
                self.assertEqual(self.cp.pending_template_file(template), saved)
                self.assertFalse(self.cp.pair_interrupted(UNIT))

    def test_custom_initial_proof_write_failure_leaves_the_old_pair_retryable(self):
        import errno
        from types import SimpleNamespace
        from unittest.mock import patch

        installed, command, template = self.custom_wait()
        base = self.pdir / (UNIT + ".base")
        marker = self.cp.CONFIG_DIR / (".start-" + UNIT) / "applying"
        files = installed, command, template, base
        before = [f.read_bytes() for f in files]
        replace = os.replace

        for published in (True, False):
            with self.subTest(published=published):
                proof = base.stat()

                def interrupt(src, dst, published=published):
                    if dst == base and Path(src).read_bytes().startswith(b"applying\n"):
                        self.assertTrue((marker / "installer").is_dir())
                        if published:
                            replace(src, dst)
                        raise OSError(errno.ENOSPC, "no space for proof")
                    return replace(src, dst)

                with patch.object(os, "replace", interrupt), self.assertRaisesRegex(OSError, "no space for proof"):
                    self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
                self.assertEqual(self.calls, [])
                self.assertEqual([f.read_bytes() for f in files], before)
                if not published:
                    self.assertTrue(os.path.samestat(proof, base.stat()))
                self.assertFalse(self.cp.pair_interrupted(UNIT))
                self.assertEqual(self.cp.pending_state(UNIT), "current")

    def test_custom_initial_proof_failure_does_not_disarm_a_changed_pair_or_foreign_marker(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        installed, command, template = self.custom_wait()
        base = self.pdir / (UNIT + ".base")
        marker = self.cp.CONFIG_DIR / (".start-" + UNIT) / "applying"
        write = self.cp.pending_replace
        owner = marker / "installer"
        keep = owner / self.cp.kept_name("fixture/custom", template.read_bytes())
        for path in (installed, command, template, base, marker, owner, keep):
            with self.subTest(path=path):
                saved = marker.parent / (path.name + ".saved")

                def interrupt(target, data, *args, path=path, saved=saved, **kwargs):
                    if target == base and data.startswith(b"applying\n"):
                        path.rename(saved)
                        if saved.is_dir():
                            shutil.copytree(saved, path)
                        else:
                            shutil.copy2(saved, path)
                        raise OSError("no space for proof")
                    return write(target, data, *args, **kwargs)

                with patch.object(self.cp, "pending_replace", interrupt), self.assertRaisesRegex(OSError, "no space"):
                    self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
                self.assertEqual(self.calls, [])
                self.assertTrue((marker / "installer").is_dir())
                self.assertEqual(self.cp.pending_state(UNIT), "incomplete")
                shutil.rmtree(marker)
                if saved.is_file():
                    saved.replace(path)

    def test_custom_proof_write_failure_preserves_a_previous_marker_on_retry(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        installed, command, template = self.custom_wait()
        installed.write_bytes(command.read_bytes())
        base = self.pdir / (UNIT + ".base")
        base.write_text(hashlib.sha256(installed.read_bytes()).hexdigest() + "\n")
        marker = self.cp.CONFIG_DIR / (".start-" + UNIT) / "applying"
        keep = self.cp.kept_name("fixture/custom", template.read_bytes())
        (marker / "verified" / keep).mkdir(parents=True)
        previous = marker.stat()
        self.assertEqual(self.cp.pending_state(UNIT), "current")

        with patch.object(self.cp, "pending_replace", side_effect=OSError("no space")), self.assertRaises(OSError):
            self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
        self.assertTrue(os.path.samestat(previous, marker.stat()))
        self.assertTrue(self.cp.pair_interrupted(UNIT))
        self.assertTrue((marker / "verified" / keep).is_dir())
        self.assertEqual(self.cp.pending_state(UNIT), "current")
        self.assertEqual(self.calls, [])

    def test_custom_staging_failure_is_retryable_without_an_installer(self):
        from unittest.mock import patch
        installed, command, template = self.custom_wait()
        before = installed.read_bytes(), self.cp.pending_template_file(template)
        write = self.cp.pending_replace

        def staging(path, *args, **kwargs):
            if path.name.endswith(".switch-stage"):
                raise OSError("no space for staging")
            return write(path, *args, **kwargs)

        with patch.object(self.cp, "pending_replace", staging):
            job = self.act()
        self.assertEqual(job.status, "failed")
        self.assertIn("no space for staging", "\n".join(job.lines))
        self.assertEqual(self.calls, [])
        self.assertEqual((installed.read_bytes(), self.cp.pending_template_file(template)), before)
        self.assertEqual(self.cp.pending_state(UNIT), "current")
        self.assertFalse(self.cp.pair_interrupted(UNIT))
        self.assertTrue(command.exists())
        self.assertEqual(self.act().status, "done")

    def test_concurrent_command_edit_keeps_the_block_and_explains_repair(self):
        from unittest.mock import patch

        installed, command, template = self.custom_wait()
        before = self.cp.pending_template_file(template)
        candidate = command.read_bytes()
        updated = installed.read_bytes() + b"# separate edit\n"
        base = self.pdir / (UNIT + ".base")
        replace = self.cp.pending_replace

        def changed(path, data, *args, **kwargs):
            replace(path, data, *args, **kwargs)
            if path == base and data.startswith(b"applying\n"):
                installed.write_bytes(updated)

        with patch.object(self.cp, "pending_replace", side_effect=changed):
            job = self.act()
        self.assertEqual(job.status, "failed")
        self.assertEqual(self.calls, [])
        self.assertEqual(installed.read_bytes(), updated)
        self.assertEqual(command.read_bytes(), candidate)
        self.assertEqual(self.cp.pending_template_file(template), before)
        self.assertEqual(self.cp.pending_state(UNIT), "incomplete")
        self.assertTrue(self.cp.pair_interrupted(UNIT))
        self.assertIn("./install.sh --with-27b", "\n".join(job.lines))
        self.assertIn("./install.sh --with-27b", self.cp.pending_units()[UNIT][0])

    def test_custom_timeout_keeps_a_private_proof_for_the_installer(self):
        installed, command, template = self.custom_wait()
        before = self.cp.pending_template_file(template)
        self.cp.run = lambda *a, **kw: RanFail("timeout")
        job = self.act()
        self.assertEqual(job.status, "failed")
        self.assertIn("./install.sh --with-27b", "\n".join(job.lines))
        marker = self.cp.CONFIG_DIR / (".start-" + UNIT) / "applying"
        proof, = (marker / "installer").iterdir()
        for directory in (marker, marker / "installer", proof):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        matching = ["bash", "-ec",
                    ('. "$1/lanes/lanes.sh"; MODEL_REPO=fixture/custom; TEMPLATE=$2; '
                     'unit_kept_template=$(unit_kept_digest); unit_kept_matches "$3"'),
                    "x", str(REPO), str(template), str(marker)]
        subprocess.run(matching, check=True, capture_output=True)
        # A late write cannot consume the proof or let a normal Load through.
        installed.write_bytes(command.read_bytes())
        self.assertEqual(self.cp.pending_state(UNIT), "incomplete")
        self.assertEqual(self.act().status, "failed")
        self.assertEqual(self.cp.pending_template_file(template), before)
        subprocess.run(matching, check=True, capture_output=True)
        # Neither an extra item nor a modified private template is ours to consume.
        (proof / "unknown").touch()
        self.assertNotEqual(subprocess.run(matching, check=False, capture_output=True).returncode, 0)
        (proof / "unknown").unlink()
        template.write_text("changed")
        self.assertNotEqual(subprocess.run(matching, check=False, capture_output=True).returncode, 0)

    def test_custom_reload_failure_keeps_the_same_template_on_retry(self):
        installed, command, template = self.custom_wait()
        before = self.cp.pending_template_file(template)
        delegate = self.cp.run

        def busy(argv, **kwargs):
            return RanFail("busy") if "daemon-reload" in argv else delegate(argv, **kwargs)

        self.cp.run = busy
        self.assertEqual(self.act().status, "failed")
        self.assertEqual(installed.read_bytes(), command.read_bytes())
        self.assertEqual(self.cp.pending_template_file(template), before)
        self.assertEqual(self.cp.pending_state(UNIT), "current")
        self.assertTrue(self.cp.pair_interrupted(UNIT))
        self.cp.run = delegate
        # A retry cannot silently adopt a different template after the
        # command was committed but the reload failed.
        template.write_text("unrelated template")
        self.assertEqual(self.cp.pending_state(UNIT), "incomplete")
        notice = self.cp.pending_units()[UNIT][0]
        self.assertTrue(notice.startswith("stale: incomplete update kept."))
        self.assertIn("chat-template-sglang.jinja", notice)
        job = self.act()
        self.assertEqual(job.status, "failed")
        self.assertIn("restore", "\n".join(job.lines))
        self.assertEqual(template.read_text(), "unrelated template")
        template.write_bytes(before.data)
        os.utime(template, ns=(before.mtime_ns, before.mtime_ns))
        self.assertEqual(self.act().status, "done")
        self.assertEqual(self.cp.pending_template_file(template), before)
        self.assertFalse(self.cp.pair_interrupted(UNIT))

    def test_start_check_timeout_before_any_write_restores_the_original_wait(self):
        from unittest.mock import patch
        unit, installed, template = self.pair()
        marker = self.cp.CONFIG_DIR / (".start-" + unit) / "applying"
        watched = [installed, template, self.pdir / (unit + ".base"), self.pdir / unit]
        before = [f.read_bytes() for f in watched]
        checking = []
        run = self.cp.subprocess.run

        def timeout(argv, **kwargs):
            if argv[:2] == ["bash", "-c"] and "unit_pair_start_safe" in argv[2]:
                checking.append(marker.is_dir())
                raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
            return run(argv, **kwargs)

        with patch.object(self.cp.subprocess, "run", timeout):
            job = self.act(unit)
        self.assertEqual(checking, [True])
        self.assertEqual(job.status, "failed")
        self.assertEqual([f.read_bytes() for f in watched], before)
        self.assertFalse(marker.exists())
        self.assertFalse(self.calls)

    def test_wait_retained_while_an_older_service_is_already_starting(self):
        import hashlib
        import tempfile
        from unittest.mock import patch
        unit, installed, template = self.pair()
        self.use_manager = True
        cfg = self.cp.CONFIG_DIR
        marker = cfg / (".start-" + unit) / "applying"
        shutil.copyfile(REPO / "lanes/engine-preflight.sh", cfg / "engine-preflight.sh")
        installed.write_text(f"[Service]\nExecStartPre=/bin/bash {cfg}/engine-preflight.sh {unit}\nExecStart=old\n")
        base = self.pdir / (unit + ".base")
        base.write_text(hashlib.sha256(installed.read_bytes()).hexdigest() + "\n")
        watched = [installed, template, base, self.pdir / unit]
        before = [f.read_bytes() for f in watched]
        with tempfile.TemporaryDirectory(dir=self.tmp) as tmp:
            manager = Path(tmp) / "systemctl"
            manager.write_text("""#!/bin/bash
test -d "$CHECK_MARKER" || exit 1
case "$*" in
  *ActiveState,SubState,InvocationID*) printf '%s\\n' ActiveState=activating SubState=start-pre; touch "$OBSERVED" ;;
  *ExecStartPre*) echo "{ path=/bin/bash ; argv[]=/bin/bash $COCKPIT_CONFIG_DIR/engine-preflight.sh ${!#} ; ignore_errors=no ; }" ;;
  *ExecStart*) echo old ;;
  *ActiveState*) echo activating; touch "$OBSERVED" ;;
  *SubState*) echo start-pre ;;
  *) exit 1 ;;
esac
""")
            manager.chmod(0o700)
            path = Path(tmp) / "observed"
            with patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"],
                            CHECK_MARKER=str(marker), OBSERVED=str(path)):
                job = self.act(unit)
            self.assertTrue(path.is_file())
            self.assertEqual(job.status, "failed")
        self.assertEqual([f.read_bytes() for f in watched], before)
        self.assertFalse(marker.exists())
        self.assertFalse(self.calls)

    def pending_draft(self):
        draft = self.hf / "hub/models--org--draft/snapshots/abc"
        draft.mkdir(parents=True)
        command = self.pdir / UNIT
        args = "--speculative-draft-model-path org/draft --speculative-draft-model-revision abc "
        command.write_text(command.read_text().replace("--port 30000", args + "--port 30000"))
        return draft / "config.json"

    def test_pending_window_includes_the_draft_on_success(self):
        cfg = self.pending_draft()
        cfg.write_text('{"text_config":{"max_position_embeddings":262144}}')
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)
        self.assertEqual(json.loads(cfg.read_text())["text_config"]["max_position_embeddings"], 1010000)
        self.assertFalse(self.cp.pair_interrupted(UNIT))

    def test_pending_draft_restore_failure_keeps_the_wait_and_blocks_start(self):
        cfg = self.pending_draft()
        command = self.pdir / UNIT
        command.write_text(command.read_text().replace("--context-length 1010000", "--context-length 262144"))
        cfg.write_text('{"text_config":{"max_position_embeddings":1010000}}')
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertTrue(command.exists())
        self.assertTrue(self.cp.pair_interrupted(UNIT))
        cfg.with_suffix(".json.pre-yarn").write_text('{"text_config":{"max_position_embeddings":262144}}')
        self.assertEqual(self.act().status, "done")
        self.assertEqual(json.loads(cfg.read_text())["text_config"]["max_position_embeddings"], 262144)
        self.assertFalse(self.cp.pair_interrupted(UNIT))

    def test_start_holds_its_pair_through_disk_wait_and_engine_start(self):
        # A real lane-head with a missing disk, then a long-running stand-in
        # for docker. The 27B wrapper runs docker *after* lane-head returns.
        head = self.cp.CONFIG_DIR / "lane-head.sh"
        shutil.copyfile(REPO / "lanes" / head.name, head)
        for flash in (False, True):
            with self.subTest(flash=flash), tempfile.TemporaryDirectory(dir=self.tmp) as folder:
                root = Path(folder)
                unit, installed, template = self.pair(flash)
                files = [installed, template, *self.pdir.iterdir()]
                before = {p: p.read_bytes() for p in files}
                (root / "link").symlink_to(root / "disk")
                ctl, health = root / "ctl", root / "health"
                ctl.write_text('#!/bin/sh\nif [ "$3" = ExecStart ]; then echo "docker run -v $HOME/link:/model"; fi\n')
                health.write_text('#!/bin/sh\ntest -f "$HOME/ready"\n')
                ctl.chmod(0o700)
                health.chmod(0o700)
                env = dict(PATH="/usr/bin:/bin", HOME=folder, INVOCATION_ID="a" * 32,
                           QWEN38_HEAD_SYSTEMCTL=str(ctl), QWEN38_HEAD_CURL=str(health), QWEN38_HEAD_SS="/bin/true",
                           QWEN38_HEAD_FSTAB="/dev/null", QWEN38_HEAD_POLL_S=".05", QWEN38_HEAD_WATCH_S="1",
                           QWEN38_LANE_STATE=folder)
                args = ["bash", str(head), unit, "http://127.0.0.1:1/health"]
                engine = 'touch "$HOME/started"; while [ ! -e "$HOME/stop" ] && (( SECONDS < 30 )); do sleep .05; done'
                if flash:
                    args += ["--", "bash", "-c", engine]
                else:
                    args = ["bash", "-c", '"$@" || exit $?; ' + engine, "wrapper", *args]
                log = root / "log"

                def until(condition):
                    end = time.monotonic() + 10
                    while not condition():
                        self.assertIsNone(proc.poll(), log.read_text())
                        self.assertLess(time.monotonic(), end, log.read_text())
                        time.sleep(.025)

                with log.open("w") as err, subprocess.Popen(args, env=env, stderr=err) as proc:
                    try:
                        until(lambda: "waits for its disk" in log.read_text())
                        for waiting in (True, False):
                            if not waiting:
                                (root / "disk").mkdir()
                                until((root / "started").exists)
                                # Pass the normal watcher timeout with the engine still starting.
                                time.sleep(1.2)
                            job = self.act(unit)
                            self.assertEqual(job.status, "failed", job.lines)
                            self.assertIn("starting", " ".join(job.lines))
                            self.assertEqual({p: p.read_bytes() for p in files}, before)
                        (root / "ready").touch()
                        until((root / unit / "answered").exists)
                        job = self.act(unit)
                        self.assertEqual(job.status, "done", job.lines)
                        self.assertNotEqual(installed.read_bytes(), before[installed])
                        self.assertNotEqual(template.read_bytes(), before[template])
                        self.assertIsNone(proc.poll())
                    finally:
                        (root / "disk").mkdir(exist_ok=True)
                        (root / "stop").touch()
                        (root / "ready").touch()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            raise

    def test_publisher_excludes_only_its_lane_even_before_the_marker(self):
        from unittest.mock import patch
        head = self.cp.CONFIG_DIR / "lane-head.sh"
        shutil.copyfile(REPO / "lanes" / head.name, head)
        replace = self.cp.pending_replace
        for flash in (False, True):
            unit, _, _ = self.pair(flash)
            starts = []

            def during(path, data, *args, **kw):
                if path == self.pdir / (unit + ".base") and data.startswith(b"applying\n"):
                    for lane in (unit, UNIT if flash else "qwen38-flash.service"):
                        starts.append(subprocess.run(
                            ["bash", str(head), lane, "http://127.0.0.1:1", "--", "echo", "started"],
                            env={"PATH": "/usr/bin:/bin", "QWEN38_HEAD_SYSTEMCTL": "/bin/false"},
                            capture_output=True, timeout=5))
                return replace(path, data, *args, **kw)

            with self.subTest(flash=flash), patch.object(self.cp, "pending_replace", side_effect=during):
                self.assertEqual(self.act(unit).status, "done")
                self.assertEqual([(r.returncode, r.stdout) for r in starts], [(78, b""), (0, b"started\n")])

    def test_bad_checkpoint_template_keeps_both_commands_and_their_waits_for_retry(self):
        source = self.snap / "chat_template.jinja"
        valid = source.read_bytes()
        config = (self.snap / "config.json").read_bytes()
        for flash in (True, False):
            with self.subTest(flash=flash):
                unit, installed, template = self.pair(flash)
                files = [installed, template, *self.pdir.iterdir()]
                before = {p: p.read_bytes() for p in files}
                source.write_text("missing patch anchors")
                job = self.act(unit)
                self.assertEqual(job.status, "failed", job.lines)
                self.assertIn("template", " ".join(job.lines).lower())
                self.assertEqual({p: p.read_bytes() for p in files}, before)
                self.assertEqual(template.stat().st_mtime, 1_700_000_000)
                self.assertEqual((self.snap / "config.json").read_bytes(), config)
                self.assertFalse(self.calls)
                self.assertEqual(self.cp.pending_state(unit), "current")
                source.write_bytes(valid)
                candidate = (self.pdir / installed.name).read_bytes()
                self.assertEqual(self.act(unit).status, "done")
                self.assertEqual(installed.read_bytes(), candidate)
                self.assertEqual(template.stat().st_mode & 0o777, 0o640)
                self.assertIn("reasoning_effort|default('xhigh')", template.read_text())
                self.assertIn("'max', 'high'", template.read_text())
                self.assertNotIn(unit, self.cp.pending_units())

    def test_incomplete_cockpit_upgrade_refuses_to_change_the_pair(self):
        guard = self.cp.CONFIG_DIR / "lane-head.sh"
        for flash in (True, False):
            unit, installed, template = self.pair(flash)
            before = installed.read_bytes(), template.read_bytes()
            guard.write_text("#!/bin/sh\nexit 0\n")
            for missing in (False, True):
                with self.subTest(flash=flash, missing=missing):
                    if missing:
                        guard.unlink()
                    job = self.act(unit)
                    self.assertEqual(job.status, "failed")
                    self.assertEqual((installed.read_bytes(), template.read_bytes()), before)
                    self.assertEqual(self.cp.pending_state(unit), "current")
                    self.assertFalse(self.calls)
                    self.assertFalse(self.cp.pair_interrupted(unit))

    def check_late_writer(self, rollback, partial=False, embed=False):
        # A timeout on sudo can kill the parent while install still has
        # the file open. A retry must never overtake that writer.
        import fcntl
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch

        unit, installed, template = self.pair()
        if embed:
            unit = "qwen38-embed.service"
            installed = self.cp.UNIT_DIR / unit
            installed.write_text("[Service]\nExecStart=old embed\n")
            self.addCleanup(installed.unlink, missing_ok=True)
            (self.pdir / unit).write_text("[Service]\nExecStart=new embed\n")
            (self.pdir / (unit + ".needs")).write_text("image new\n")
            (self.pdir / (unit + ".base")).write_text(hashlib.sha256(installed.read_bytes()).hexdigest())
        job = SimpleNamespace(params={"unit": unit})
        candidate, old = (self.pdir / unit).read_bytes(), installed.read_bytes()
        previous = template.read_bytes()
        stage = self.cp.CONFIG_DIR / f"{unit}.switch-stage"
        started = threading.Event()
        writers, answers = [], []
        release = self.tmp / ("release-rollback" if rollback else "release-install")
        paths = [self.cp.CONFIG_DIR]
        if not embed:
            paths.append(self.cp.CONFIG_DIR / (".start-" + unit))
        self.addCleanup(release.unlink, missing_ok=True)

        def delayed(argv, **kwargs):
            self.assertEqual(argv[:3], ["sudo", "-n", "/usr/bin/install"])
            self.assertIsNone(kwargs["timeout"])
            if rollback and Path(argv[5]).read_bytes() == candidate:
                shutil.copyfile(stage, installed)
                return Ran("")
            writers.append(threading.current_thread())
            started.set()
            # Run a child in the fixture only. It can write after the job returns.
            program = """import sys, time
from pathlib import Path
src, dst, release = map(Path, sys.argv[1:4])
data = src.read_bytes()
deadline = time.monotonic() + 8
while not release.exists():
    if time.monotonic() > deadline: sys.exit(1)
    time.sleep(.01)
if sys.argv[4] == 'partial':
    dst.write_bytes(data[:2])
    sys.exit(1)
dst.write_bytes(data)
"""
            command = [sys.executable, "-IBS", "-c", program, str(stage), str(installed), str(release),
                       "partial" if partial else "complete"]
            answers.append(self.real_run(command, **kwargs))
            return answers[-1]

        replace = os.replace

        def fail_template(src, dst):
            if dst == template:
                self.cp.PENDING_INSTALL_TIMEOUT = 0
                raise OSError("failed to publish the template")
            return replace(src, dst)

        self.cp.run = delayed
        try:
            with patch.object(self.cp, "PENDING_INSTALL_TIMEOUT", 60 if rollback else 0), \
                    patch.object(os, "replace", fail_template):
                ok, lines, _ = self.cp.job_apply_pending(job)
            self.assertFalse(ok)
            self.assertIn("still finishing", lines[0])
            self.assertTrue(started.wait(5))
            self.assertEqual(self.cp.pending_state(unit), "incomplete")
            self.assertEqual(stage.read_bytes(), old if rollback else candidate)
            self.assertEqual(installed.read_bytes(), candidate if rollback else old)
            self.assertFalse(self.cp.job_apply_pending(job)[0])
            for path in paths:
                fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(fd)
        finally:
            release.touch()
            for thread in writers:
                thread.join(10)
        self.assertEqual(len(writers), 1)
        self.assertFalse(writers[0].is_alive())
        self.assertEqual(answers[0].ok, not partial)
        for path in paths:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(fd)
        self.assertFalse(stage.exists())
        expected = old if rollback else candidate
        self.assertEqual(installed.read_bytes(), expected[:2] if partial else expected)
        self.assertEqual(template.read_bytes(), previous)
        self.assertEqual(self.cp.pair_interrupted(unit), not embed)
        self.assertEqual(self.cp.pending_state(unit), "incomplete")

    def test_a_slow_27b_writer_cannot_outlive_the_pair_lock(self):
        self.check_late_writer(rollback=False)

    def test_a_slow_27b_rollback_cannot_outlive_the_pair_lock(self):
        self.check_late_writer(rollback=True)

    def test_a_partial_write_after_the_deadline_keeps_the_start_blocked(self):
        self.check_late_writer(rollback=False, partial=True)

    def test_an_embedding_update_keeps_the_install_lock_until_the_writer_exits(self):
        self.check_late_writer(rollback=False, embed=True)

    def test_an_install_timeout_before_the_write_does_not_authorize_a_late_start(self):
        unit, installed, template = self.pair()
        old = installed.read_bytes(), template.read_bytes()
        self.cp.run = lambda *a, **kw: RanFail("timeout")
        self.assertEqual(self.act(unit).status, "failed")
        self.assertEqual((installed.read_bytes(), template.read_bytes()), old)
        self.assertEqual(self.cp.pending_state(unit), "current")
        self.assertTrue(self.cp.pair_interrupted(unit))
        # A child still running after the timeout now completes its write.
        installed.write_bytes((self.pdir / unit).read_bytes())
        self.assertEqual(self.cp.pending_state(unit), "incomplete")
        self.assertEqual(self.act(unit).status, "failed")
        self.assertTrue(self.cp.pair_interrupted(unit))
        self.assertTrue((self.pdir / unit).is_file())
        self.assertEqual(template.read_bytes(), old[1])

    def test_a_completed_refusal_before_any_write_does_not_lock_out_the_old_pair(self):
        unit, installed, template = self.pair()
        before = installed.read_bytes(), template.read_bytes()
        pose = self.cp.run
        denied = RanFail("permission denied")
        denied.rc = 1
        self.cp.run = lambda *a, **kw: denied
        self.assertEqual(self.act(unit).status, "failed")
        self.assertEqual((installed.read_bytes(), template.read_bytes()), before)
        self.assertFalse(self.cp.pair_interrupted(unit))
        self.assertEqual(self.cp.pending_state(unit), "current")
        self.cp.run = pose
        self.assertEqual(self.act(unit).status, "done")

    def test_interrupted_installer_requires_the_installer_even_with_a_retryable_wait(self):
        # Only the installer can finish the wrapper and context settings.
        # A complete launcher staged for a later Load cannot prove either.
        for flash in (True, False):
            with self.subTest(flash=flash):
                unit, installed, template = self.pair(flash)
                marker = self.cp.CONFIG_DIR / (".start-" + unit) / "applying"
                (marker / "installer").mkdir(parents=True)
                payload = self.pdir / installed.name
                before = [p.read_bytes() for p in (installed, template, payload)]
                self.assertEqual(self.cp.pending_state(unit), "incomplete")
                job = self.act(unit)
                self.assertEqual(job.status, "failed")
                self.assertIn("./install.sh", " ".join(job.lines))
                self.assertTrue((marker / "installer").is_dir())
                self.assertEqual([p.read_bytes() for p in (installed, template, payload)], before)
                self.assertEqual(self.calls, [])

    def test_retrying_a_flash_patch_needs_no_privileged_wrapper_reload(self):
        from unittest.mock import patch
        unit, installed, template = self.pair(True)
        with patch.object(self.cp, "patch_waiting_checkpoint",
                          return_value=subprocess.CompletedProcess([], 1, "", "failed")):
            self.assertEqual(self.act(unit).status, "failed")
        self.assertTrue(self.cp.pair_interrupted(unit))
        self.assertEqual(self.cp.pending_state(unit), "current")
        self.assertEqual(installed.read_bytes(), (self.pdir / installed.name).read_bytes())
        self.assertIn("'max', 'high'", template.read_text())
        self.assertEqual(self.act(unit).status, "done")
        self.assertFalse(self.cp.pair_interrupted(unit))
        self.assertEqual(self.calls, [])

    def test_reload_sees_the_matching_template_and_a_late_install_error_remains_retryable(self):
        unit, installed, template = self.pair()
        pose = self.cp.run
        observed = []

        def late(argv, **kwargs):
            pose(argv, **kwargs)
            if "daemon-reload" in argv:
                observed.append(template.read_text())
            return RanFail("timeout") if len(self.calls) == 1 else Ran("")

        self.cp.run = late
        self.assertEqual(self.act().status, "failed")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(installed.read_bytes(), (self.pdir / unit).read_bytes())
        self.assertIn("'max', 'high'", template.read_text())
        self.assertEqual(self.cp.pending_state(unit), "current")
        stamp = template.stat().st_mtime_ns
        self.assertEqual(self.act().status, "done")
        self.assertEqual(observed, [template.read_text()])
        self.assertEqual(template.stat().st_mtime_ns, stamp)

    def test_template_links_never_redirect_the_patch_or_change_the_command(self):
        unit, installed, template = self.pair()
        other = self.tmp / "unrelated"
        template.rename(other)
        old = installed.read_bytes(), other.read_bytes()
        for link in (template.symlink_to, template.hardlink_to):
            with self.subTest(link=link.__name__):
                link(other)
                try:
                    self.assertEqual(self.act(unit).status, "failed")
                    self.assertFalse(self.calls)
                    self.assertTrue(template.samefile(other))
                    self.assertEqual((installed.read_bytes(), other.read_bytes()), old)
                finally:
                    template.unlink()

    def test_interrupted_pair_survives_a_legacy_cockpit_clearing_the_wait(self):
        from multiprocessing import get_context
        from types import SimpleNamespace
        from unittest.mock import patch
        replace = os.replace
        for flash in (False, True):
            with self.subTest(flash=flash):
                unit, installed, template = self.pair(flash)
                job = SimpleNamespace(params={"unit": unit})
                previous = template.read_bytes()
                payload = self.pdir / installed.name
                proof = self.pdir / (unit + ".base")
                files = {self.pdir / unit, payload, proof, self.pdir / (unit + ".needs")}
                waiting = {p: p.read_bytes() for p in files}

                def interrupt(src, dst, template=template):
                    if dst == template:
                        os._exit(77)  # Stop this writer without running its rollback.
                    return replace(src, dst)

                def publish(job=job):
                    with patch.object(os, "replace", interrupt):
                        self.cp.job_apply_pending(job)

                writer = get_context("fork").Process(target=publish)
                writer.start()
                writer.join(10)
                if writer.is_alive():
                    writer.kill()
                    writer.join()
                self.assertEqual(writer.exitcode, 77)
                interrupted = waiting[payload], previous
                self.assertEqual((installed.read_bytes(), template.read_bytes()), interrupted)
                self.assertEqual(self.cp.pending_state(unit), "incomplete")

                # v1.73.3 treats the interrupted proof as stale and removes every public file.
                # Even a copy of the old wait must not turn this into an ordinary stale drop.
                for path in files:
                    path.unlink()
                for stale in (False, True):
                    with self.subTest(stale=stale):
                        if stale:
                            for path, data in waiting.items():
                                path.write_bytes(data)
                        ok, lines, _ = self.cp.job_apply_pending(job)
                        self.assertFalse(ok, lines)
                        self.assertIn("incomplete", lines[0])
                        self.assertIn("incomplete", self.cp.pending_units()[unit][0])
                        self.assertNotIn(unit, self.cp.collect_pending_targets())
                        self.assertTrue((self.cp.CONFIG_DIR / (".start-" + unit) / "applying").exists())
                        self.assertEqual({p: p.read_bytes() for p in files if p.exists()}, waiting if stale else {})
                        self.assertEqual((installed.read_bytes(), template.read_bytes()), interrupted)
                        self.assertFalse(self.calls)

    def test_interruptions_restore_the_old_pair_until_the_proof_is_committed(self):
        from unittest.mock import patch
        replace = os.replace
        for flash in (True, False):
            unit, installed, template = self.pair(flash)
            applying = self.cp.CONFIG_DIR / (".start-" + unit) / "applying"
            call_start = len(self.calls)
            proof = self.pdir / (unit + ".base")
            before = installed.read_bytes(), template.read_bytes(), proof.read_bytes()
            for path, step, after in ((proof, "begin", False), (proof, "begin", True),
                                      (template, "publish", False), (template, "publish", True),
                                      (proof, "commit", False), (proof, "commit", True)):
                with self.subTest(flash=flash, path=path.name, step=step, after=after):
                    fired = False

                    def interrupt(src, dst):
                        nonlocal fired
                        if fired or dst != path:
                            return replace(src, dst)
                        if path == proof and (step == "begin") != Path(src).read_bytes().startswith(b"applying\n"):
                            return replace(src, dst)
                        fired = True
                        if after:
                            replace(src, dst)
                        raise InterruptedError()

                    with patch.object(os, "replace", interrupt):
                        self.assertEqual(self.act(unit).status, "failed")
                    self.assertTrue(fired)
                    if step == "commit" and after:
                        self.assertEqual(installed.read_bytes(), (self.pdir / installed.name).read_bytes())
                        self.assertIn("'max', 'high'", template.read_text())
                    else:
                        self.assertEqual((installed.read_bytes(), template.read_bytes(), proof.read_bytes()), before)
                        self.assertEqual(template.stat().st_mtime, 1_700_000_000)
                        self.assertFalse(applying.exists())
                    self.assertEqual(template.stat().st_mode & 0o777, 0o640)
                    self.assertEqual(self.cp.pending_state(unit), "current")
                    self.assertFalse(any("daemon-reload" in cmd for cmd in self.calls[call_start:]))
            self.assertEqual(self.act(unit).status, "done")
            self.assertEqual([cmd for cmd in self.calls[call_start:] if "daemon-reload" in cmd],
                             [] if flash else [["sudo", "-n", "/usr/bin/systemctl", "daemon-reload"]])
            self.assertFalse(applying.exists())
            self.assertEqual((self.cp.CONFIG_DIR / (installed.name + ".prev")).read_bytes(), before[0])

    def test_a_change_to_either_template_during_install_prevents_reload(self):
        from unittest.mock import patch
        unit, installed, template = self.pair()
        original = installed.read_bytes()
        old = template.read_text()
        pose = self.cp.run

        def edit(argv, **kwargs):
            answer = pose(argv, **kwargs)
            if len(self.calls) == 1:
                path = template if live else render.call_args.args[2]
                path.write_text("manual edit")
            return answer

        self.cp.run = edit
        for live in (False, True):
            with self.subTest(live=live), patch.object(self.cp, "pending_patch", wraps=self.cp.pending_patch) as render:
                self.calls.clear()
                self.assertEqual(self.act().status, "failed")
                self.assertEqual(installed.read_bytes(), original)
                self.assertEqual(template.read_text(), "manual edit" if live else old)
                self.assertEqual(self.cp.pending_state(unit), "current")
                self.assertFalse(any("daemon-reload" in cmd for cmd in self.calls))

    def test_an_older_helper_cannot_patch_the_live_checkpoint_during_preparation(self):
        from unittest.mock import patch
        unit, installed, template = self.pair()
        before = installed.read_bytes(), template.read_bytes()
        repo = self.tmp / "old"
        (repo / "lanes").mkdir(parents=True)
        # Keep the preflight current so this exercises the older patcher.
        shutil.copyfile(REPO / "lanes/lane-head.sh", repo / "lanes/lane-head.sh")
        (repo / "lanes/lanes.sh").write_text(
            'patch_served_checkpoint(){ local lane="$1" choice="$2" unit="$3" hf="$4" repo="$5" rev="$6"; '
            'echo wrong > "$CONFIG_DIR/chat-template-sglang.jinja"; }\n')
        with patch.object(self.cp, "REPO_DIR", repo):
            job = self.act(unit)
        self.assertEqual(job.status, "failed", job.lines)
        self.assertIn("Incompatible checkpoint helper", " ".join(job.lines))
        self.assertFalse(self.calls)
        self.assertEqual((installed.read_bytes(), template.read_bytes()), before)
        self.assertEqual(self.cp.pending_state(unit), "current")

    def test_the_posed_units_checkpoint_is_patched_once_the_unit_is_in_place(self):
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)
        cfg = json.loads((self.snap / "config.json").read_text())
        self.assertEqual(cfg["text_config"]["max_position_embeddings"], 1010000,
                         "the 1M unit that was put in place got its YaRN patch, after the pose")
        self.assertEqual(cfg["text_config"].get("rope_parameters", {}).get("rope_type"), "yarn")
        tpl = self.cp.CONFIG_DIR / "chat-template-sglang.jinja"
        self.assertTrue(tpl.is_file(), job.lines)
        self.assertIn("'max', 'high'", tpl.read_text(), "the template regenerated from the waiting revision")
        self.assertEqual(self.cp.pending_units(), {})

    def test_a_wait_that_names_no_checkpoint_is_posed_without_a_patch(self):
        (self.pdir / UNIT).write_text("[Service]\nExecStart=new\n")
        job = self.act()
        self.assertEqual(job.status, "done", job.lines)

    def test_a_unit_apply_pending_does_not_take_gets_no_patch(self):
        # blind review of v1.53.1 (2026-11-19, GLM 5.3), latent defect (g): patch_waiting_checkpoint
        # treated every unit other than the 27B's as the flash lane. The apply_pending API takes only
        # PENDING_UNITS (its enum is closed), so a unit outside them is nothing to patch: the guard
        # returns before any bash runs, exactly as the "--model-path not read" case does.
        foreign = "qwen38-transcribe.service"
        src = self.pdir / foreign
        src.write_text("[Service]\nExecStart=docker run x --model-path R/Q --revision " + self.REV + "\n")
        calls = []
        real_sp = self.cp.subprocess.run

        def rec(argv, **kw):
            if argv[:2] == ["bash", "-c"]:
                calls.append(argv)
                return subprocess.CompletedProcess(argv, 0, "", "")
            return real_sp(argv, **kw)
        self.cp.subprocess.run = rec
        self.addCleanup(setattr, self.cp.subprocess, "run", real_sp)
        pr = self.cp.patch_waiting_checkpoint(foreign, src)
        self.assertEqual(pr.returncode, 0)
        self.assertEqual(calls, [], "a unit outside PENDING_UNITS runs no patch: no bash call at all")

    def fail_patch(self):
        real = self.cp.patch_waiting_checkpoint
        self.cp.patch_waiting_checkpoint = (
            lambda unit, src: subprocess.CompletedProcess([], 1, "", "boom: patch failed"))
        self.addCleanup(setattr, self.cp, "patch_waiting_checkpoint", real)
        return real

    def pose_for_real(self):
        def posing_run(argv, timeout=5.0, merge_err=False, errors="strict"):
            if argv[0] == "sudo":
                self.calls.append(argv)
                if len(argv) > 5 and argv[2] == "/usr/bin/install":
                    shutil.copyfile(argv[5], self.cp.UNIT_DIR / UNIT)
                return Ran("")
            return Ran("")
        self.cp.run = posing_run

    def test_retry_after_interruption_in_daemon_reload(self):
        from types import SimpleNamespace
        self.pose_for_real()
        pose = self.cp.run

        def interrupted(argv, **kwargs):
            if "daemon-reload" in argv:
                self.assertIn("'max', 'high'", (self.cp.CONFIG_DIR / "chat-template-sglang.jinja").read_text())
                cfg = json.loads((self.snap / "config.json").read_text())
                self.assertEqual(cfg["text_config"]["max_position_embeddings"], 262144)
                raise InterruptedError()
            return pose(argv, **kwargs)

        self.cp.run = interrupted
        with self.assertRaises(InterruptedError):
            self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
        self.assertEqual(self.cp.pending_state(UNIT), "current")
        self.cp.run = pose
        self.assertEqual(self.act().status, "done")

    def test_patch_must_not_consume_a_replacement_wait(self):
        from unittest.mock import patch
        self.pose_for_real()

        def replace(unit, src):
            (self.pdir / UNIT).write_text("next")
            (self.pdir / (UNIT + ".base")).write_text(hashlib.sha256(self.in_place.read_bytes()).hexdigest())
            return subprocess.CompletedProcess([], 0, "", "")

        with patch.object(self.cp, "patch_waiting_checkpoint", side_effect=replace):
            self.assertEqual(self.act().status, "failed")
        self.assertEqual((self.pdir / UNIT).read_text(), "next")
        self.assertEqual(self.cp.pending_state(UNIT), "current")

    def test_timeout_after_install_leaves_a_retryable_wait(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        self.pose_for_real()
        with patch.object(self.cp, "patch_waiting_checkpoint", side_effect=subprocess.TimeoutExpired("patch", 300)):
            with self.assertRaises(subprocess.TimeoutExpired):
                self.cp.job_apply_pending(SimpleNamespace(params={"unit": UNIT}))
        self.assertEqual(self.cp.pending_state(UNIT), "current")
        self.assertEqual(self.in_place.read_bytes(), (self.pdir / UNIT).read_bytes())

    def test_a_patch_that_fails_at_the_pose_keeps_the_wait_and_still_reloads(self):
        # 27B branch (blind review of v1.53.1, 2026-11-19, GLM 5.3): before, a failed patch cleared the
        # wait, skipped the daemon-reload and said "the lane serves what it loaded": systemd kept the
        # old unit while the disk carried the new unpatched one, and nothing ever retried the patch.
        # Now the unit is posed, systemd reloads it whatever the patch does, the wait is KEPT with its
        # .base naming the unit in place now (the next Load retries, not drops as stale), and the message
        # names the .prev
        import hashlib
        real_patch = self.fail_patch()
        self.pose_for_real()
        old = self.in_place.read_text()
        job = self.act()
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual([c[2] for c in self.calls], ["/usr/bin/install", "/usr/bin/systemctl"],
                         "the daemon-reload runs even when the patch fails")
        self.assertTrue((self.pdir / UNIT).exists(), "the wait is kept for the next Load")
        self.assertTrue((self.pdir / (UNIT + ".needs")).exists())
        base = self.pdir / (UNIT + ".base")
        self.assertEqual(base.read_text().strip(),
                         hashlib.sha256((self.cp.UNIT_DIR / UNIT).read_bytes()).hexdigest(),
                         "the kept wait's .base names the unit in place now")
        self.assertFalse(self.cp.pending_stale(UNIT), "the next Load does not read the kept wait as stale")
        self.assertTrue(any("could not be patched" in ln and f"{UNIT}.prev" in ln and "the wait is kept" in ln
                            for ln in job.lines), job.lines)
        prev = self.cp.CONFIG_DIR / f"{UNIT}.prev"
        self.assertEqual(prev.read_text(), old, "the unit that served is kept beside the pose")
        # the next Load retries the patch and applies the wait; the retry does not overwrite <unit>.prev
        # with the unit already in place
        self.cp.patch_waiting_checkpoint = real_patch
        job2 = self.act()
        self.assertEqual(job2.status, "done", job2.lines)
        self.assertEqual(prev.read_text(), old)
        self.assertEqual(self.cp.pending_units(), {})

    def test_a_flash_patch_that_fails_at_the_pose_keeps_the_wait(self):
        # flash branch, same review: the launcher is posed, but a failed patch keeps the waiting
        # launcher (and the wait) with its .base naming the launcher in place now, and says the .prev
        flash, launcher, template = self.pair(flash=True)
        new_launch = (self.pdir / launcher.name).read_text()
        self.fail_patch()
        job = self.act(flash)
        self.assertEqual(job.status, "failed", job.lines)
        self.assertEqual(self.calls, [], "no sudo for the user's own launcher")
        self.assertEqual(launcher.read_text(), new_launch, "the new launcher is in place")
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o750)
        self.assertIn("'max', 'high'", template.read_text())
        self.assertTrue((self.pdir / "launch-flash.sh").exists(), "the waiting launcher is kept for the retry")
        self.assertTrue((self.pdir / flash).exists() and (self.pdir / (flash + ".needs")).exists())
        base = self.pdir / (flash + ".base")
        self.assertEqual(base.read_text().strip(), hashlib.sha256(launcher.read_bytes()).hexdigest(),
                         "the kept wait's .base names the launcher in place now")
        self.assertFalse(self.cp.pending_stale(flash))
        self.assertTrue(any("launch-flash.sh.prev" in ln and "the wait is kept" in ln for ln in job.lines), job.lines)
        prev = self.cp.CONFIG_DIR / "launch-flash.sh.prev"
        self.assertEqual(prev.read_text(), "#!/bin/bash\nold\n", "the launcher that served is kept beside the pose")


if __name__ == "__main__":
    unittest.main()

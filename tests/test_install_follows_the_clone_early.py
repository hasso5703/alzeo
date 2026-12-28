#!/usr/bin/env python3
"""What lives on from the release before follows the clone at step 1, before any download (v1.64.2).

get.sh moves the clone's files before install.sh runs: v1.64.2 moved 124 of them into folders. Two things that live on
named their old places until the run's end: the claude-local launcher in ~/.local/bin, written at step 7, and the
cockpit's process, which runs the code it started with until step 10 restarts it (its Load, Settings and the apply of an
update named scripts at the root). An update that stopped on the way, at a download or for room, left both so, and
claude-local and those buttons failed until a run went to its end (review of v1.64.2). Both follow the clone now once
sudo is there, before step 2: the launcher is written when it is not the one this clone writes, and the cockpit is
restarted when it is this clone's and runs older code than the clone has. --plan changes neither, and says so.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
INSTALL = (REPO / "install.sh").read_text()
LANES = (REPO / "lanes/lanes.sh").read_text()


def function(text, name):
    """The text of a shell function `name(){ ... }` of text, to its closing brace at the start of a line."""
    i = text.index(f"\n{name}(){{") + 1
    return text[i:text.index("\n}\n", i) + 3]


class TheyComeBeforeAnyDownload(unittest.TestCase):
    def test_both_are_called_once_sudo_is_there_and_before_step_2(self):
        sudo = INSTALL.index('sudo -v || die "sudo could not be used here')
        step2 = INSTALL.index('step "2/10')
        for call in ("\nclaude_local_repair\n", "\ncockpit_follows_clone\n"):
            with self.subTest(call=call.strip()):
                self.assertEqual(INSTALL.count(call), 1, f"{call.strip()} is not called exactly once")
                self.assertLess(sudo, INSTALL.index(call))
                self.assertLess(INSTALL.index(call), step2)
        # the launcher itself is written where it always was, at the end of step 7: a run that step 2 refuses never points
        # it at its own clone (second review of v1.64.2)
        self.assertEqual(INSTALL.count("\nclaude_local_launcher\n"), 1)
        self.assertLess(INSTALL.index("\n# end of step 7\n"), INSTALL.index("\nclaude_local_launcher\n"))

    def test_the_cockpit_is_older_by_the_files_step_10_compares(self):
        # step 1 and step 10 agree on what older code means: the cockpit's own files and the modules it loads once
        ten = (REPO / "dashboard/install-dashboard.sh").read_text()
        line = next(ln for ln in ten.splitlines() if ln.startswith('if [ "$DASH_CHANGED" -eq 1 ] || stale_since "$UNIT" '))
        at_ten = re.findall(r'"\$(?:HERE|REPO_DIR)"?(/[^" ]*)"?', line.split('stale_since "$UNIT" ', 1)[1])
        at_ten = {("/dashboard" + x if x.startswith("/*") else x) for x in at_ten}
        one = function(INSTALL, "cockpit_runs_older")
        at_one = set(re.findall(r'"\$REPO_DIR"?(/[^" ]*)"?', one.split("lane_serves_older qwen38-dashboard.service", 1)[1]))
        self.assertGreaterEqual(len(at_ten), 9)
        self.assertEqual(at_one, at_ten)

    def test_the_launcher_is_written_in_one_place(self):
        # the step-7 block that wrote it after the downloads is gone: one writer, the function
        self.assertEqual(INSTALL.count("<<CLWRAP"), 1)
        self.assertEqual(INSTALL.count('exec python3 -I "$REPO_DIR/clients/claude-local.py"'), 1)

    def test_plan_changes_neither_and_says_so(self):
        plan = INSTALL[INSTALL.index('if [ "$PLAN_ONLY" -eq 1 ]; then\n  echo\n'):INSTALL.index('step "1/10 Preflight checks"')]
        self.assertIn('[ "$NO_SERVICE" -eq 0 ] && [ -z "$SECONDARY" ] && cockpit_runs_older', plan)
        self.assertIn("cockpit_job_runs", plan)
        self.assertIn("claude_local_will_change", plan)
        self.assertIn("NOTE: the claude-local launcher is not the one this clone writes", plan)
        self.assertNotIn("claude_local_launcher", plan)
        self.assertNotIn("systemctl restart", plan)


LAUNCHER_FNS = (function(LANES, "our_launcher") + function(LANES, "write_launcher")
                + function(INSTALL, "claude_local_text") + function(INSTALL, "claude_local_will_change")
                + function(INSTALL, "claude_local_launcher") + function(INSTALL, "claude_local_repair"))


class TheLauncher(unittest.TestCase):
    def run_it(self, before=None, secondary=""):
        d = pathlib.Path(tempfile.mkdtemp(prefix="cl-early-"))
        self.addCleanup(shutil.rmtree, d, True)
        cl = d / ".local/bin/claude-local"
        if before is not None:
            cl.parent.mkdir(parents=True)
            cl.write_text(before)
            cl.chmod(0o755)
        script = (f'set -euo pipefail\nHOME="{d}"; REPO_DIR=/the/clone; CONFIG_DIR=/the/config; PROXY_PORT=30001; '
                  f'SECONDARY="{secondary}"\n' + LAUNCHER_FNS + "claude_local_launcher\n")
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout, cl

    def test_a_box_without_one_gets_it_naming_the_clients_folder(self):
        out, cl = self.run_it()
        self.assertIn("installed the claude-local launcher", out)
        self.assertIn('exec python3 -I "/the/clone/clients/claude-local.py" "$@"', cl.read_text())
        self.assertTrue(os.access(cl, os.X_OK))

    def test_the_launcher_of_the_release_before_is_rewritten(self):
        old = ('#!/bin/bash\n# claude-local launcher installed by dgx-spark-qwen38: Claude Code on the lane this box serves.\n'
               '# The key, the model and the limits are read at each launch by claude-local.py in the clone.\n'
               'export QWEN38_CONFIG_DIR="${QWEN38_CONFIG_DIR:-/the/config}"\n'
               'export QWEN38_PROXY_URL="${QWEN38_PROXY_URL:-http://127.0.0.1:30001}"\n'
               'exec python3 -I "/the/clone/claude-local.py" "$@"\n')
        out, cl = self.run_it(before=old)
        self.assertIn("installed the claude-local launcher", out)
        self.assertEqual(cl.read_text(), old.replace("/the/clone/claude-local.py", "/the/clone/clients/claude-local.py"))

    def test_the_same_launcher_is_left_as_it_is_and_nothing_is_said(self):
        _, cl = self.run_it()
        text = cl.read_text()
        os.utime(cl, (1, 1))
        d = cl.parents[2]
        script = (f'set -euo pipefail\nHOME="{d}"; REPO_DIR=/the/clone; CONFIG_DIR=/the/config; PROXY_PORT=30001; SECONDARY=""\n'
                  + LAUNCHER_FNS + "claude_local_launcher\n")
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        self.assertEqual((cl.read_text(), cl.stat().st_mtime), (text, 1))

    def test_one_that_is_not_this_repos_is_never_touched(self):
        out, cl = self.run_it(before="#!/bin/sh\nexec somebody-elses-claude \"$@\"\n")
        self.assertIn("NOTE: an unrelated 'claude-local' exists", out)
        self.assertEqual(cl.read_text(), "#!/bin/sh\nexec somebody-elses-claude \"$@\"\n")

    def will_change(self, before, port=30001):
        """--plan's question, on the launcher in place: would the run write another?"""
        d = pathlib.Path(tempfile.mkdtemp(prefix="cl-plan-"))
        self.addCleanup(shutil.rmtree, d, True)
        if before is not None:
            (d / ".local/bin").mkdir(parents=True)
            (d / ".local/bin/claude-local").write_text(before)
            (d / ".local/bin/claude-local").chmod(0o755)
        script = (f'set -euo pipefail\nHOME="{d}"; REPO_DIR=/the/clone; CONFIG_DIR=/the/config; PROXY_PORT={port}; SECONDARY=""\n'
                  + LAUNCHER_FNS + "if claude_local_will_change; then echo yes; else echo no; fi\n")
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def test_plan_says_what_the_run_writes_exactly(self):
        _, cl = self.run_it()
        written = cl.read_text()
        self.assertEqual(self.will_change(written), "no", "the launcher the run writes is left as it is")
        self.assertEqual(self.will_change(written, port=31001), "yes", "another proxy port is written anew")
        self.assertEqual(self.will_change(written.replace("/clients/claude-local.py", "/claude-local.py")), "yes")
        self.assertEqual(self.will_change(None), "no", "none in place: nothing to rewrite")
        self.assertEqual(self.will_change("#!/bin/sh\nexec mine\n"), "no", "another's is never touched")
        self.assertEqual(self.will_change("#!/bin/sh\n# ~/.local/bin/claude-local: Claude Code on the lane the box serves\n"
                                          'exec claude "$@"\n'), "yes", "discussion #59's is replaced")

    def repair(self, before, clone):
        """Step 1's repair, on the launcher in place, for the clone at `clone` (a folder of this test): what it leaves."""
        d = pathlib.Path(tempfile.mkdtemp(prefix="cl-repair-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / clone / "clients").mkdir(parents=True)
        (d / clone / "clients/claude-local.py").write_text("")
        cl = d / ".local/bin/claude-local"
        if before is not None:
            cl.parent.mkdir(parents=True)
            cl.write_text(before.replace("<D>", str(d)))
            cl.chmod(0o755)
        script = (f'set -euo pipefail\nHOME="{d}"; REPO_DIR="{d}/{clone}"; CONFIG_DIR=/the/config; PROXY_PORT=30001; SECONDARY=""\n'
                  + LAUNCHER_FNS + "claude_local_repair\n")
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout, (cl.read_text().replace(str(d), "<D>") if cl.exists() else None)

    def test_step_1_repairs_a_launcher_that_names_a_file_this_clone_moved(self):
        old = ('#!/bin/bash\n# claude-local launcher installed by dgx-spark-qwen38: Claude Code on the lane this box serves.\n'
               'exec python3 -I "<D>/clone/claude-local.py" "$@"\n')
        out, text = self.repair(old, "clone")
        self.assertIn("installed the claude-local launcher", out)
        self.assertIn('exec python3 -I "<D>/clone/clients/claude-local.py" "$@"', text)

    def test_step_1_leaves_every_other_launcher_to_step_7(self):
        cases = {
            "another clone's (a run from it that step 2 refuses never points it there)":
                ('#!/bin/bash\n# claude-local launcher installed by dgx-spark-qwen38\nexec python3 -I "<D>/other/claude-local.py" "$@"\n', "clone"),
            "this clone's, its file there":
                ('#!/bin/bash\n# claude-local launcher installed by dgx-spark-qwen38\nexec python3 -I "<D>/clone/clients/claude-local.py" "$@"\n', "clone"),
            "another's": ("#!/bin/sh\nexec mine\n", "clone"),
            "none": (None, "clone"),
        }
        for what, (before, clone) in cases.items():
            with self.subTest(what):
                out, text = self.repair(before, clone)
                self.assertEqual((out, text), ("", before))

    def test_the_run_for_the_other_text_lane_leaves_it_alone(self):
        out, cl = self.run_it(secondary="27b")
        self.assertEqual(out, "")
        self.assertFalse(cl.exists())


class TheCockpit(unittest.TestCase):
    def run_it(self, names_this_clone=True, active=True, started_after=False, no_service=0, audit=None, rotated=False, tz=None):
        d = pathlib.Path(tempfile.mkdtemp(prefix="cockpit-early-"))
        self.addCleanup(shutil.rmtree, d, True)
        clone, units, bin_ = d / "clone", d / "units", d / "bin"
        cfg = d / "config"
        for x in (clone / "dashboard", units, bin_, cfg):
            x.mkdir(parents=True)
        (clone / "dashboard/cockpit.py").write_text("# the new code\n")
        now = int(time.time())
        os.utime(clone / "dashboard/cockpit.py", (now, now))
        (units / "qwen38-dashboard.service").write_text(
            f"[Service]\nExecStart=/usr/bin/python3 {clone if names_this_clone else d / 'another'}/dashboard/cockpit.py\n")
        started = now + 60 if started_after else now - 3600
        if audit is not None:
            entries = audit(started)
            if rotated:   # the first entry in the log renamed .1 past its bound, the rest in the new one
                (cfg / "cockpit-audit.log.1").write_text(json.dumps(entries[0]) + "\n")
                entries = entries[1:]
            (cfg / "cockpit-audit.log").write_text("".join(json.dumps(e) + "\n" for e in entries))
        calls = d / "calls"
        (bin_ / "systemctl").write_text(
            "#!/bin/sh\n"
            f'case "$*" in *ActiveState*) echo {"active" if active else "inactive"} ;; '
            f"*ExecMainStartTimestamp*) echo @{started} ;; *) exit 1 ;; esac\n")
        (bin_ / "sudo").write_text(f'#!/bin/sh\necho "sudo $*" >> "{calls}"\n')
        for f in bin_.iterdir():
            f.chmod(0o755)
        fns = (function(LANES, "lane_serves_older") + function(INSTALL, "cockpit_runs_older") + function(INSTALL, "cockpit_job_runs")
               + function(INSTALL, "cockpit_follows_clone")).replace("/etc/systemd/system/", f"{units}/")
        script = (f'set -euo pipefail\nREPO_DIR="{clone}"; CONFIG_DIR="{cfg}"; NO_SERVICE={no_service}; SECONDARY=""\n' + fns
                  + "cockpit_follows_clone\n")
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "HOME": str(d)}
        if tz:
            env["TZ"] = tz
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout, calls.read_text().splitlines() if calls.exists() else []

    def test_a_cockpit_on_older_code_of_this_clone_is_restarted(self):
        out, calls = self.run_it()
        self.assertEqual(calls, ["sudo systemctl restart qwen38-dashboard.service"])
        self.assertIn("The cockpit runs older code than this clone's", out)

    def test_a_job_of_its_own_process_is_not_cut(self):
        def at(t):
            # as the cockpit writes it: in the system's zone, whatever the zone of this test's process
            return subprocess.run(["env", "-u", "TZ", "date", "-d", f"@{int(t)}", "+%Y-%m-%d %H:%M:%S"],
                                  capture_output=True, text=True, check=True).stdout.strip()
        running = lambda started: [{"kind": "job_start", "action": "delete_repo", "id": "a1", "ts": at(started + 5)}]
        out, calls = self.run_it(audit=running)
        self.assertEqual(calls, [])
        self.assertIn("and a job of its own now (delete_repo): it is left as it is, for step 10", out)
        # ended, or started by a process before this one (a crash left it open): the cockpit is restarted
        ended = lambda started: running(started) + [{"kind": "job_end", "action": "delete_repo", "id": "a1", "ts": at(started + 9)}]
        before = lambda started: [{"kind": "job_start", "action": "smoke", "id": "b2", "ts": at(started - 60)}]
        for audit in (ended, before):
            with self.subTest(audit=audit):
                out, calls = self.run_it(audit=audit)
                self.assertEqual(calls, ["sudo systemctl restart qwen38-dashboard.service"], out)
        # its start in the log renamed .1 past its bound, and an installer's shell in another zone than the system's (one far
        # east of it read the job as begun hours before the cockpit): the job is still seen (second review of v1.64.2)
        two = lambda started: running(started) + [{"kind": "smoke", "ts": at(started + 6)}]
        for kw in ({"rotated": True}, {"tz": "Asia/Tokyo"}, {"tz": "America/Los_Angeles"}):
            with self.subTest(**kw):
                out, calls = self.run_it(audit=two, **kw)
                self.assertEqual(calls, [], out)
                self.assertIn("a job of its own now (delete_repo)", out)

    def test_nothing_else_restarts_it(self):
        for kw in ({"started_after": True}, {"names_this_clone": False}, {"active": False}, {"no_service": 1}):
            with self.subTest(**kw):
                out, calls = self.run_it(**kw)
                self.assertEqual((out, calls), ("", []))


if __name__ == "__main__":
    unittest.main()

"""Failure injection for the update and restart boundaries. No service is contacted."""

import fcntl
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = (Path(__file__).resolve().parents[1] / "lanes/install-speech.sh").read_text()
boot = "10000000-1000-1000-1000-100000000001"
active = "active " + "a" * 32 + " 10"
failed = "failed " + "b" * 32 + " 20"


def segment(a):
    def cut(start, end):
        pos = a.index(start)
        return a[pos : a.index(end, pos)]

    return (
        cut("CHANGED=0\n", 'step "2/6')
        + cut('cmp -s "$HERE/servers/speech-server.py"', 'echo "venv ready')
        + "\nif [[ $fault == copy || $fault == unchanged ]]; then exit 8; fi\n"
        + cut('if [ -f "$INSTALLED" ] && sudo cmp', "# Asked to run")
    ).replace("cat /proc/sys/kernel/random/boot_id", 'echo "$BOOT"')


base = r"""
set -euo pipefail
UNIT=qwen38-speech.service; RELOAD="$HOME/speech.reload"; CONFIG_DIR="$HOME"; LAUNCHER="$HOME/launcher"; LANE_DIR="$HOME"; HERE="$HOME"
SMOKE=0
INSTALLED="$HOME/installed";RENDER_UNIT="$HOME/render"
die(){ echo "$*" >&2; exit 1; }
lane_serves_older(){ [[ $fault == legacy ]]; }
systemctl(){
  if [[ "$1" == -q ]]; then [[ $fault == ds ]]; return; fi
  read -r st id at < "$HOME/state"
  if [[ $1 == is-active ]]; then [[ $st == active ]];return;fi
  if [[ $1 == show && $* == *" -p Job"* ]]; then
    [[ $fault != unreadable ]] || return 1
    printf 'ActiveState=%s\nMainPID=0\n' "$st"
    case "$fault" in
      queued) echo Job=200 ;;
      missing) : ;;
      *) echo Job= ;;
    esac
    return
  fi
  if [[ $1 == show && $2 == -p ]]; then echo "$st";return;fi
  if [[ $1 == show ]]; then printf 'InvocationID=%s\nActiveState=%s\nStateChangeTimestampMonotonic=%s\n' "$id" "$st" "$at";return;fi
  echo "unexpected $*" >&2;exit 90
}
sudo(){
 if [[ $1 == cmp ]]; then "$@";return;fi
 if [[ $1 == install ]]; then "$@";return;fi
 [[ $1 == systemctl && $# -le 3 ]] || exit 91
 echo "$2" >> "$HOME/log"
 if [[ $2 == daemon-reload ]]; then
   if [[ $fault == concurrent ]];then echo "active aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 42" > "$HOME/state";fi
   [[ $fault != daemon ]];return
 fi
 if [[ $fault == noop ]];then return 0;fi
 if [[ $fault == refused ]];then return 1;fi
 if [[ $fault == stopped ]];then echo "inactive - 20" > "$HOME/state";return 1;fi
 if [[ $fault == failed ]];then echo "failed bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 20" > "$HOME/state";return 1;fi
 echo 'active cccccccccccccccccccccccccccccccc 30' > "$HOME/state"
 cp "$HOME/speech-server.py" "$HOME/live"
 if [[ $fault == lost ]]; then exit 8;fi
}
"""


def run(text, fault, state=active, retry="", changed=None, version=boot, recover=False):
    with tempfile.TemporaryDirectory() as name:
        d = Path(name)
        (d / "servers").mkdir()
        for f, x in [
            ("speech-server.py", "old"),
            ("servers/speech-server.py", "new"),
            ("state", state + "\n"),
            ("live", "old"),
            ("render", "v1"),
            ("installed", "v0" if fault == "daemon" else "v1"),
            ("log", ""),
        ]:
            (d / f).write_text(x)
        if fault == "legacy":
            (d / "speech.unproved").touch()
            (d / "speech-server.py").write_text("new")
        if fault == "unchanged":
            (d / "speech-server.py").write_text("new")
            (d / "live").write_text("new")

        def one(f, b, stopped=False):
            r = subprocess.run(
                ["/bin/bash", "-c", base + segment(text)],
                check=False,
                env={"BOOT": b, "HOME": name, "PATH": "/usr/bin:/bin", "fault": f, "RESUME_STOPPED": str(int(stopped))},
                text=True,
                capture_output=True,
                timeout=3,
            )
            assert r.returncode in (0, 1, 8), (r.returncode, r.stderr)
            return r.returncode

        rc1 = one(fault, boot)
        if changed:
            (d / "state").write_text(changed + "\n")
        rc2 = one(retry, version, recover)
        if recover and rc2:
            assert (d / "speech.reload").exists()
        rc3 = one(retry, version, recover and rc2 != 0)
        acts = (d / "log").read_text().splitlines()
        live = (d / "live").read_text()
        result = (rc1, rc2, rc3, acts, live)

        return result


class SpeechResume(unittest.TestCase):
    def test_install_and_uninstall_share_one_lock(self):
        # Run option parsing only, up to the first read of the previous configuration.
        start = SCRIPT.index("SMOKE=1; ACTION=install")
        stop = SCRIPT.index("launcher_flag(){", start)
        prefix = 'set -eu\ndie(){ echo "$*" >&2;exit 1; }\n' + SCRIPT[start:stop]
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name) / ".config" / "qwen38" / ".speech-install"
            directory.mkdir(parents=True)

            def attempt(*args, boot="0"):
                return subprocess.run(
                    ["/bin/bash", "-c", prefix, "speech", *args],
                    check=False,
                    env={"HOME": name, "PATH": "/usr/bin:/bin", "SPEECH_BOOT": boot},
                    capture_output=True,
                    text=True,
                    timeout=3,
                )

            lock = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for args in [(), ("--no-smoke",), ("--uninstall",), ("--resume-stopped",)]:
                    with self.subTest(args=args):
                        r = attempt(*args)
                        self.assertEqual(r.returncode, 1)
                        self.assertIn("another speech update is running", r.stderr)
            finally:
                os.close(lock)
            self.assertEqual(attempt("--uninstall").returncode, 0)
            self.assertNotEqual(attempt("--resume-stopped", "--uninstall").returncode, 0)
            self.assertNotEqual(attempt("--uninstall", "--resume-stopped").returncode, 0)
            self.assertNotEqual(attempt("--resume-stopped", boot="1").returncode, 0)
            directory.rmdir()
            directory.symlink_to(name, target_is_directory=True)
            self.assertNotEqual(attempt().returncode, 0)

    def test_retry(self):
        for fault in ["copy", "daemon", "refused"]:
            with self.subTest(fault=fault):
                a, b, c, actions, live = run(SCRIPT, fault)
                self.assertTrue(a)
                self.assertEqual((b, c, live), (0, 0, "new"))
                self.assertEqual(actions.count("start"), 0)
                self.assertEqual(actions.count("try-restart"), 2 if fault == "refused" else 1)
                self.assertEqual(actions.count("daemon-reload"), 2 if fault == "daemon" else 1)

    def test_interruption_before_any_change_does_not_restart_the_service(self):
        self.assertEqual(run(SCRIPT, "unchanged"), (8, 0, 0, [], "new"))

    def test_a_failed_stop_does_not_remove_the_installed_runtime(self):
        block = SCRIPT[SCRIPT.index('if [ "$ACTION" = uninstall ]'):SCRIPT.index('step "1/6 Preflight"')]
        for check in ("denied", "active", "unknown", "inactive", "orphan"):
            with self.subTest(check=check), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                files = [root / f for f in ("unit", "launcher", "speech.reload", "venv/installed", "llama.cpp/installed")]
                for f in files:
                    f.parent.mkdir(exist_ok=True)
                    f.write_text("before")
                if check == "orphan":
                    files.pop(0).unlink()  # an already running service can outlive its unit file
                script = r"""
set -euo pipefail
ACTION=uninstall; UNIT=qwen38-speech.service; INSTALLED="$HOME/unit"
LANE_DIR="$HOME"; VENV="$HOME/venv"; LLAMA_DIR="$HOME/llama.cpp"; MODELS="$HOME/models"; LAUNCHER="$HOME/launcher"
step(){ :; }
die(){ echo "$*" >&2; exit 1; }
sudo(){
  case "$*" in
    "systemctl disable --now $UNIT") [ "$CHECK" != denied ] ;;
    "rm -f $INSTALLED") rm -f "$INSTALLED" ;;
    "systemctl daemon-reload") : ;;
    *) exit 89 ;;
  esac
}
systemctl(){
  [[ $* == "show -p ActiveState --value $UNIT" ]] || exit 90
  [[ $CHECK != unknown ]] || return 1
  if [[ $CHECK == orphan ]]; then echo active; else echo "$CHECK"; fi
}
""" + block
                p = subprocess.run(["bash", "-c", script], env={"HOME": name, "PATH": "/usr/bin:/bin", "CHECK": check},
                                   text=True, capture_output=True, timeout=5, check=False)
                if check == "inactive":
                    self.assertEqual(p.returncode, 0, p.stderr)
                    self.assertFalse(any(f.exists() for f in files))
                else:
                    self.assertEqual(p.returncode, 1, p.stderr)
                    self.assertIn("stop", p.stderr)
                    self.assertTrue(all(f.read_text() == "before" for f in files))

    def test_legacy_or_idle(self):
        self.assertEqual(run(SCRIPT, "copy", "inactive - 10")[3], ["daemon-reload"])
        self.assertEqual(run(SCRIPT, "legacy"), (0, 0, 0, ["daemon-reload", "try-restart"], "new"))

    def test_completed_restart_that_lost_its_ack_is_not_replayed(self):
        self.assertEqual(run(SCRIPT, "lost"), (8, 0, 0, ["try-restart"], "new"))
        for changed in ("active " + "c" * 32 + " 9", active.replace(" 10", " 30"), "active - 50"):
            with self.subTest(changed=changed):
                a, b, c, acts, _ = run(SCRIPT, "lost", changed=changed)
                self.assertTrue(a and b and c)
                self.assertEqual(acts, ["try-restart"])

    def test_deepseek_defers_the_restart_without_claiming_a_failed_update(self):
        self.assertEqual(run(SCRIPT, "ds"), (0, 0, 0, ["daemon-reload", "try-restart"], "new"))
        a, b, c, acts, live = run(SCRIPT, "ds", retry="ds")
        self.assertEqual((a, b, c, live), (0, 0, 0, "old"))
        self.assertNotIn("try-restart", acts)

    def test_an_explicit_stop_while_deferred_does_not_need_a_restart(self):
        self.assertEqual(run(SCRIPT, "ds", changed="inactive - 30"), (0, 0, 0, [], "old"))
        later = "active " + "c" * 32 + " 30"
        self.assertEqual(run(SCRIPT, "ds", changed=later)[:4], (0, 0, 0, []))

    def test_a_restart_owed_on_an_earlier_boot_is_never_replayed(self):
        for fault in ("lost", "ds", "refused"):
            for state in ("inactive - 30", "active " + "d" * 32 + " 1"):
                with self.subTest(fault=fault, state=state):
                    a, b, c, acts, _ = run(SCRIPT, fault, changed=state, version=boot.replace("1", "2"))
                    self.assertEqual(a == 0, fault == "ds")
                    self.assertEqual((b, c), (0, 0))
                    self.assertEqual(acts, [] if fault == "ds" else ["try-restart"])

    def test_missing_or_malformed_boot_identity_cannot_confirm_a_restart(self):
        for version in ("", "-", "-" * 36, boot.replace("1", "0")):
            with self.subTest(version=version):
                a, b, c, acts, _ = run(SCRIPT, "lost", version=version)
                self.assertTrue(a and b and c)
                self.assertEqual(acts, ["try-restart"])

    def test_unknown(self):
        for kw in [
            {},
            {"changed": "inactive - 30"},
            {"changed": failed.replace(" 20", " 21")},
            {"changed": failed.replace("b", "c")},
            {"changed": active},
            {"version": boot.replace("1", "2")},
            {"retry": "ds"},
            {"changed": "failed - 20"},
        ]:
            with self.subTest(kw=kw):
                a, b, c, actions, live = run(SCRIPT, "failed", **kw)
                self.assertTrue(a and b and c)
                self.assertNotIn("start", actions)
                self.assertEqual(actions.count("try-restart"), 1)
                self.assertEqual(live, "old")

    def test_stop_and_false_success(self):
        a, b, c, actions, live = run(SCRIPT, "stopped")
        self.assertTrue(a and b and c)
        self.assertEqual(actions, ["try-restart"])
        self.assertEqual(live, "old")
        self.assertNotEqual(run(SCRIPT, "noop")[0], 0)

    def test_explicit_recovery_of_a_stopped_lane_reloads_the_manager(self):
        for fault in ("stopped", "failed", "daemon", "refused"):
            with self.subTest(fault=fault):
                a, b, c, acts, _ = run(SCRIPT, fault, changed="inactive - 30", recover=True)
                self.assertEqual((a, b, c), (1, 0, 0))
                self.assertEqual(acts[1:], ["daemon-reload"])

    def test_stopped_recovery_never_restarts_or_forgets_an_unsettled_update(self):
        for f in ("active", "concurrent", "queued", "missing", "daemon", "unreadable"):
            with self.subTest(f=f):
                a, b, c, acts, _ = run(SCRIPT, "refused", retry=f, changed=active if f == "active" else "inactive - 30",
                                       recover=True)
                self.assertEqual((a, b, c), (1, 1, 1))
                self.assertEqual(acts.count("try-restart"), 1)
                if f in ("active", "queued", "missing", "unreadable"):
                    self.assertNotIn("daemon-reload", acts)


class SpeechProof(unittest.TestCase):
    """Run the actual proof and exit trap, with no network or system service."""

    def exercise(self, initial, fault, actions, final, success=False, pending=False):
        begin = SCRIPT.index("CHANGED=0\n")
        before = SCRIPT[begin:SCRIPT.index('step "2/6', begin)]
        proof = SCRIPT[SCRIPT.index('step "6/6 Proving'):]
        env = r"""
set -euo pipefail
UNIT=qwen38-speech.service; CONFIG_DIR=$HOME; LAUNCHER=$HOME/l; LANE_DIR=$HOME
SMOKE=1; BIND=127.0.0.1; PORT=30024; VOICE=test; RENDER_UNIT=$HOME/r; RENDER_LAUNCH=$HOME/s; INSTALLED=$HOME/i
step(){ echo "$*"; }
lane_serves_older(){ return 1; }
die(){ echo "$*" >&2; exit 1; }
systemctl(){
  read -r state id at < "$HOME/state"
  case "$*" in
    "show -p ActiveState --value $UNIT") [[ $FAULT != unreadable ]] || return 1; echo "$state" ;;
    "show $UNIT -p ActiveState -p InvocationID -p StateChangeTimestampMonotonic")
      if [[ $FAULT == read-once && $state == active && ! -f $HOME/read ]]; then
        touch "$HOME/read"; return 1
      fi
      [[ $FAULT != no-read || $state != active ]] || return 1
      printf 'ActiveState=%s\nInvocationID=%s\nStateChangeTimestampMonotonic=%s\n' "$state" "$id" "$at" ;;
    "show $UNIT -p ActiveState -p MainPID -p Job")
      job=; pid=0
      if [[ $state == active ]]; then pid=214; fi
      if [[ $FAULT == queued && $at == 20 ]]; then job=15; fi
      printf 'ActiveState=%s\nMainPID=%s\nJob=%s\n' "$state" "$pid" "$job" ;;
    "show $UNIT -p ActiveState -p SubState -p InvocationID -p StateChangeTimestampMonotonic -p Job")
      [[ $FAULT != no-read ]] || return 1
      sub=running; job=
      if [[ $state == activating ]]; then sub=auto-restart; fi
      if [[ $FAULT == other-job ]]; then job=32; fi
      printf 'ActiveState=%s\nSubState=%s\nInvocationID=%s\nStateChangeTimestampMonotonic=%s\nJob=%s\n' \
          "$state" "$sub" "$id" "$at" "$job" ;;
    "show -p ControlGroup --value $UNIT") echo /nonexistent-test-only ;;
    "is-active --quiet $UNIT") [[ $FAULT != unreadable && $state == active ]] ;;
    *) exit 91 ;;
  esac
}
sudo(){
  if [[ $1 == journalctl ]]; then
    [[ $* == *'--output-fields=INVOCATION_ID'* ]] || return 0
    if [[ $* == *'_PID=1 JOB_TYPE=start JOB_RESULT=done' ]]; then
      [[ $FAULT != no-journal ]] || return 1
      echo 123456789012345678901234567890ab
      return 0
    fi
    [[ $* == *"_PID=1 UNIT=$UNIT JOB_ID=31 JOB_TYPE=start JOB_RESULT=done" ]] || return 1
    [[ $FAULT != no-receipt && $FAULT != no-journal && $FAULT != replaced-no-receipt ]] || return 1
    if [[ $FAULT == empty ]]; then return 0; fi
    if [[ $FAULT == duplicate ]]; then echo bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb; fi
    if [[ $FAULT == slow-journal && ! -e $HOME/lag ]]; then
      touch "$HOME/lag"; return 0
    fi
    echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
    return 0
  fi
  [[ $1 == systemctl && $3 == "$UNIT" ]] || exit 92
  echo "$2" >> "$HOME/ops"
  case "$2" in
    start)
      [[ $FAULT != bad-start ]] || return 0
      if [[ $* == *--show-transaction* ]]; then echo "Enqueued anchor job 31 $UNIT/start." >&2; fi
      echo 'active aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 10' > "$HOME/state"
      if [[ $FAULT == lost-replaced || $FAULT == early-replaced || $FAULT == replaced-no-receipt ]]; then
        echo 'active bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 20' > "$HOME/state"
        [[ $FAULT != lost-replaced ]]; return
      fi
      [[ $FAULT != start-lost && $FAULT != no-receipt && $FAULT != slow-journal ]] || return 1
      [[ $FAULT != interrupted ]] || exec /bin/bash -c 'exit 77' ;;
    stop)
      [[ $FAULT != refused ]] || return 1
      [[ $FAULT != not-stopped ]] || return 0
      if [[ $FAULT == stop-timeout ]]; then echo 'failed - 20' > "$HOME/state"; return 0; fi
      echo 'inactive - 20' > "$HOME/state" ;;
    *) exit 93 ;;
  esac
}
curl(){
  if [[ $FAULT == startup-crash && $* == *health* ]]; then
    if [[ -f $HOME/first ]]; then
      echo 'active bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 30' > "$HOME/state"
      return 0
    fi
    touch "$HOME/first"
    echo 'activating aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 20' > "$HOME/state"
    return 1
  fi
  if [[ $FAULT == replaced ]];then echo 'active bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 20' > "$HOME/state";fi
  if [[ $FAULT == crash ]]; then echo 'activating aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 20' > "$HOME/state"; fi
  if [[ $FAULT == another-crash ]]; then echo 'activating bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 20' > "$HOME/state"; fi
  if [[ "$*" != *health* ]]; then
    if [[ $FAULT == no-audio ]]; then echo 500;else echo 200;fi
  fi
}
sleep(){ :; }
python3(){ cat >/dev/null; }
"""
        with tempfile.TemporaryDirectory() as name:
            d = Path(name)
            (d / "state").write_text((active if initial == "active" else initial + " - 1") + "\n")
            (d / "ops").touch()
            body = (env + before + proof).replace("cat /proc/sys/kernel/random/boot_id", 'echo "$BOOT"')

            def invoke(mode):
                return subprocess.run(
                    ["/bin/bash", "-c", body], cwd=name, timeout=5, capture_output=True, text=True, check=False,
                    env={"FAULT": mode, "HOME": name, "TMPDIR": name, "PATH": "/usr/bin:/bin", "BOOT": boot},
                )

            r = invoke(fault)
            code = 77 if fault == "interrupted" else (0 if success else 1)
            self.assertEqual(r.returncode, code, (r.stdout, r.stderr))
            self.assertEqual("proved it hears" in r.stdout, success)
            self.assertEqual((d / "ops").read_text().split(), actions)
            self.assertEqual((d / "state").read_text().split()[0], final)
            self.assertEqual((d / "speech.unproved").exists(), not success)
            restore = d / "speech.restore"
            self.assertEqual(restore.exists(), pending)
            if pending:
                # Another run must not count an unresolved temporary service
                # as an intentional start, even with working audio.
                def retry(rc):
                    result = invoke("normal")
                    self.assertEqual(result.returncode, rc, (result.stdout, result.stderr))
                    self.assertEqual(restore.exists(), rc != 0)
                    self.assertEqual((d / "speech.unproved").exists(), rc != 0)

                if final not in ("inactive", "failed"):
                    retry(1)
                    self.assertEqual((d / "ops").read_text().split(), actions)
                if final != "failed":
                    (d / "state").write_text("inactive - 30\n")
                retry(0)
                self.assertEqual((d / "ops").read_text().split(), [*actions, "start", "stop"])

    def test_round_trip_leaves_an_existing_service_running(self):
        self.exercise("active", "normal", [], "active", success=True)
        self.exercise("inactive", "normal", ["start", "stop"], "inactive", success=True)
        self.exercise("failed", "normal", ["start", "stop"], "inactive", success=True)
        self.exercise("active", "no-journal", [], "active", success=True)

    def test_temporary_proof_needs_a_receipt_even_if_start_returns_success(self):
        for fault in ("replaced-no-receipt", "empty", "duplicate"):
            with self.subTest(fault=fault):
                self.exercise("inactive", fault, ["start"], "active", pending=True)

    def test_check_for_start_records_before_asking_for_a_temporary_start(self):
        self.exercise("inactive", "no-journal", [], "inactive")

    def test_no_service_action_on_uncertain_state(self):
        for state, fault in [("active", "unreadable"), ("activating", "normal"), ("deactivating", "normal")]:
            with self.subTest(state=state):
                self.exercise(state, fault, [], state)

    def test_an_unconfirmed_start_or_stop_cannot_pass(self):
        self.exercise("inactive", "bad-start", ["start"], "inactive")
        for fault in ("refused", "not-stopped"):
            with self.subTest(fault=fault):
                self.exercise("inactive", fault, ["start", "stop"], "active", pending=True)
        self.exercise("inactive", "queued", ["start", "stop"], "inactive", pending=True)

    def test_a_replacement_is_neither_proved_nor_stopped(self):
        self.exercise("inactive", "replaced", ["start"], "active", pending=True)
        self.exercise("active", "replaced", [], "active")

    def test_temporary_start_failure_never_counts_as_a_successful_proof(self):
        for fault in ("start-lost", "read-once", "slow-journal"):
            with self.subTest(fault=fault):
                self.exercise("inactive", fault, ["start", "stop"], "inactive")
        for fault in ("no-read", "no-receipt", "lost-replaced", "early-replaced", "interrupted", "other-job"):
            with self.subTest(fault=fault):
                self.exercise("inactive", fault, ["start"], "active", pending=True)

    def test_temporary_crash_cancels_only_its_own_restart(self):
        self.exercise("inactive", "crash", ["start", "stop"], "inactive")
        self.exercise("inactive", "another-crash", ["start"], "activating", pending=True)
        self.exercise("active", "crash", [], "activating")

    def test_stop_failure_must_not_prevent_a_fresh_proof_after_processes_and_jobs_are_gone(self):
        self.exercise("inactive", "stop-timeout", ["start", "stop"], "failed", pending=True)

    def test_check_for_a_startup_crash_before_retrying_health(self):
        self.exercise("inactive", "startup-crash", ["start", "stop"], "inactive")

    def test_a_failed_request_still_restores_the_original_state_and_requires_a_new_proof(self):
        self.exercise("inactive", "no-audio", ["start", "stop"], "inactive")
        self.exercise("active", "no-audio", [], "active")


if __name__ == "__main__":
    unittest.main()

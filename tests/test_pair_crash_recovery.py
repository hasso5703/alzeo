"""Kill the publishing shell, then ask a fresh lane-head whether the engine may start."""
import json
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SWITCH = (ROOT / "switch-model.sh").read_text()
INSTALL = (ROOT / "install.sh").read_text()
SGL = "qwen38-sglang.service"
FLASH = "qwen38-flash.service"


def section(source, first, end):
    start = source.index(first)
    return source[start:source.index(end, start)].replace("/etc/systemd/system/", "$LANES_UNIT_DIR/")


COMMON = r'''
set -euo pipefail
CONFIG_DIR="$PWD/cfg"; LANES_UNIT_DIR="$PWD"; HF_CACHE="$PWD/hf"
SGL_UNIT_PATH="$PWD/qwen38-sglang.service"
. "$REPO_DIR/lanes/lanes.sh"
die(){ echo "$*" >&2; exit 90; }
systemctl(){ die "unexpected systemctl"; }
docker(){ die "unexpected container command"; }
sudo(){
  [[ "${!#}" == "$PWD/"* ]] || die "unexpected destination"
  case "$1" in
    install|mktemp|cmp|mv|touch|cat|rm) command "$@" ;;
    *) die "unexpected sudo command" ;;
  esac
}
unit_render_begin "$CONFIG_DIR/switch-generation"
'''

# Keep the switch's real selection checks, lock, rewrite, EXIT trap and publication.
# Skip the download and simulate the staged template and boot state.
SWITCH_CRASH = COMMON + r'''
FETCH_ONLY=0; TARGET_REPO=org/next; TARGET_REV=def
TARGET_UNIT="$PWD/$TARGET_UNIT_NAME"; INVOCATION="$TARGET_UNIT"; CHOICE=stock
if [ "$TARGET_LANE" = flash ]; then
  INVOCATION="$CONFIG_DIR/launch-flash.sh"; CHOICE=flash
fi
unit_boot_state(){ echo enabled; }
patch_served_checkpoint(){
  [ "${8:-}" != target-config ] || return 0
  echo "template for $5" > "$7"
}
mv(){
  if [[ "${!#}" == "${TEMPLATE:-}" ]]; then kill -KILL "$BASHPID"; fi
  command mv "$@"
}
''' + section(SWITCH, "fetched(){", "boot_only_end(){") + section(
    SWITCH, "# A switch here rewrites", "# The cache the installed engine"
) + section(SWITCH, "rewrite_27b_unit() {", 'DL_IMAGE="$(unit_image') + section(
    SWITCH, 'fetched "$TARGET_REPO @', "# 3b) Install the legacy ceiling")


# The target and draft both start in 1M mode. Use the real YaRN restore and
# interrupt it immediately after restoring the target, before touching the draft.
CONTEXT_CRASH = COMMON + r'''
LANE=27b; UNIT_NAME=qwen38-sglang.service; UNIT_TPL=stub; RENDERED=()
KEEP_MODEL_VERBATIM=0; UNITS_ONLY=0; NO_SERVICE=0; CONTEXT_MODE=native
MODEL_CHOICE=stock; MODEL_REPO=org/old; MODEL_REV=abc; DRAFT2_REPO=org/draft; DRAFT2_REV=abc
unit_render_begin "$SGL_UNIT_PATH"
render_tpl(){ sed 's/1010000/262144/' "$SGL_UNIT_PATH"; }
forget_run_mark(){ :; }
forget_sudo_keeper(){ :; }
python3(){
  case "$1" in
    */patch-template.py) return 0 ;;  # template_prepare seeded the unchanged template
    */patch-yarn.py)
      command python3 -IB "$@" || exit 91
      if [[ "$2" == --restore && "$4" == "$MODEL_REPO" ]]; then kill -KILL "$BASHPID"; fi ;;
    *) die "unexpected patch" ;;
  esac
}
''' + section(INSTALL, "# One patched template per engine file name:", "# ── The other text lane") + section(
    INSTALL, 'TMP_UNIT="$(mktemp)"; RENDERED+=', "# Cross-engine switch:")


class OlderUnit(unittest.TestCase):
    """The manager can still have a pre-lane-head command after the on-disk unit changed."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = self.home / "cfg"
        self.cfg.mkdir()
        for script in ("engine-preflight.sh", "lane-head.sh"):
            (self.cfg / script).write_bytes((ROOT / "lanes" / script).read_bytes())
        self.env = {"HOME": tmp.name, "TMPDIR": tmp.name, "REPO_DIR": str(ROOT),
                    "PATH": f"{tmp.name}:/usr/bin:/bin", "CONFIG_DIR": str(self.cfg), "LANES_UNIT_DIR": tmp.name}
        (self.home / "mem").write_text("MemTotal: 134217728 kB\nMemFree: 132120576 kB\nMemAvailable: 132120576 kB\n")
        for unit in (SGL, FLASH):
            (self.home / unit).write_text(
                f"ExecStartPre=/bin/bash {self.cfg}/engine-preflight.sh {unit}\n"
                f"ExecStart=/bin/bash {self.cfg}/lane-head.sh {unit} http://127.0.0.1:30001/health\n")
        (self.cfg / "launch-flash.sh").write_text("#!/bin/bash\nexec true --port 30000\n")
        self.stub("systemctl", r'''
case "$*" in
  *NRestarts*) echo 0 ;;
  *ActiveState,SubState,InvocationID*)
    state=$LIVE
    sub=start-pre
    invocation=1111
    if [[ "$LIVE" == modern ]]; then state=inactive; sub=dead; fi
    if [[ "$LIVE" == active ]]; then sub=running; fi
    if [[ "$LIVE" == auto-restart* ]]; then state=activating; sub=$LIVE; fi
    if [[ -e "$HOME/restarted" ]]; then invocation=2222; fi
    if [[ -e "$HOME/drained" ]]; then state=deactivating; sub=stop; fi
    printf 'SubState=%s\nActiveState=%s\nInvocationID=%s\n' "$sub" "$state" "$invocation" ;;
  *ExecStart*) case "$LIVE" in
       modern) echo "{ argv[]=/bin/bash $CONFIG_DIR/lane-head.sh ${!#} http://127.0.0.1:30000/health ; }" ;;
       unknown) exit 1 ;;
       *) echo "{ argv[]=/bin/bash -c ${HEAD_CMD:-} exec docker run --port 30000 ; }" ;;
     esac ;;
  *ActiveState*) echo "$LIVE" ;;
  *InvocationID*) if [[ -e "$HOME/restarted" ]]; then echo 2222; else echo 1111; fi ;;
  *SubState*) echo start-pre ;;
  *) exit 99 ;;
esac
''')
        self.stub("docker", r'''
[[ "$1" == inspect && "${!#}" == "$EXPECTED" ]] || exit 99
case "${OWNER:-}" in
    error) exit 2 ;;
    stopped) printf '%064d false host\n' 7 ;;
    remote) printf '%064d true bridge\n' 7 ;;
    malformed) echo "broken true host" ;;
    *) printf '%064d true host\n' 7 ;;
esac
''')
        self.stub("ss", r'''
[[ "$*" == *"sport = :30000"* ]] || exit 99
owner="${OWNER:-}"
if [[ "$owner" == gone && -e "$HOME/probed" ]]; then exit 0; fi
if [[ "$owner" == changed && -e "$HOME/probed" ]]; then owner=other; fi
id=$(printf '%064d' 7)
group="/system.slice/docker-$id.scope"
address="127.0.0.1"
case "$owner" in
  missing) exit 0 ;;
  unknown) group=/ ;;
  nonlocal) address=192.0.2.1 ;;
  other) group="/system.slice/docker-$(printf '%064d' 8).scope" ;;
  device) group=/system.slice/app.service ;;
  cgroupfs) group="/docker/$id" ;;
  custom) group="/gpu.slice/docker-$id.scope" ;;
  user) group="/user.slice/user-1000.slice/user@1000.service/app.slice/docker-$id.scope" ;;
  truncated) group="/system.slice/docker-${id:0:12}.scope" ;;
  mismatch) group="/gpu.slice/docker-$id.scope-else" ;;
  wildcard) address=0.0.0.0 ;;
  both) address='*' ;;
  two) echo 'LISTEN 0 128 0.0.0.0:30000 0.0.0.0:* ino:25 cgroup:/system.slice/app.service <->' ;;
  away) echo 'LISTEN 0 128 192.0.2.1:30000 0.0.0.0:* ino:25 cgroup:/system.slice/app.service <->' ;;
esac
echo "LISTEN 0 128 $address:30000 0.0.0.0:* ino:42 sk:c3 cgroup:$group <->"
[[ "$owner" != partial ]] || exit 1
''')
        self.stub("curl", r'''
[[ "$*" == *"http://127.0.0.1:30000/health"* ]] || exit 99
echo checked >> "$HOME/probed"
if [[ "$REPLY_KIND" == restart ]]; then touch "$HOME/restarted"; fi
if [[ "$REPLY_KIND" == draining ]]; then touch "$HOME/drained"; printf 200; exit; fi
[[ "$REPLY_KIND" != busy ]] || exit 7
if [[ "$REPLY_KIND" == restart ]]; then printf 200; else printf '%s' "$REPLY_KIND"; fi
''')

    def stub(self, name, content):
        script = self.home / name
        script.write_text("#!/bin/bash\nset -eu\n" + content)
        script.chmod(0o700)

    def run_guard(self, unit, live, smi="/bin/true", *mode):
        env = dict(self.env, LIVE=live, QWEN38_PREFLIGHT_SMI=smi, QWEN38_PREFLIGHT_WAIT_S="0",
                   QWEN38_PREFLIGHT_MEMINFO=str(self.home / "mem"), QWEN38_PREFLIGHT_PROC=str(self.home),
                   QWEN38_PREFLIGHT_LLAMACPP_CONTAINER="empty", QWEN38_PREFLIGHT_DOCKER="/bin/false")
        return subprocess.run(["bash", str(self.cfg / "engine-preflight.sh"), unit, *mode], cwd=self.home, env=env,
                              capture_output=True, timeout=7, text=True)

    def test_only_the_current_manager_command_can_defer_to_lane_head(self):
        for unit in (SGL, FLASH):
            with self.subTest(unit=unit):
                marker = self.cfg / (".start-" + unit) / "applying"
                marker.mkdir(parents=True)
                for state, rc in (("inactive", 78), ("unknown", 78), ("modern", 0)):
                    p = self.run_guard(unit, state)
                    self.assertEqual(p.returncode, rc, p.stdout + p.stderr)
                marker.rmdir()
                marker.symlink_to("missing")
                self.assertEqual(self.run_guard(unit, "inactive").returncode, 78)
                marker.unlink()
                proof = self.cfg / "pending" / (unit + ".base")
                proof.parent.mkdir(exist_ok=True)
                proof.write_text("applying\n")
                self.assertEqual(self.run_guard(unit, "inactive").returncode, 78)
                proof.write_text("ordinary wait\n")
                self.assertEqual(self.run_guard(unit, "inactive").returncode, 0)

    def mark(self, unit, live, reply):
        return subprocess.run(["bash", "-c", r'''
set -euo pipefail
. "$REPO_DIR/lanes/lanes.sh"
unit_install_lock "$1"
unit_pair_mark "$1"
unit_pair_clear "$1"
''', "test", unit], cwd=self.home, env=dict(self.env, LIVE=live, REPLY_KIND=reply, EXPECTED=unit.removesuffix(".service")),
                              capture_output=True, timeout=10, text=True)

    def test_older_start_must_finish_before_a_writer_changes_the_template(self):
        for unit in (SGL, FLASH):
            for live, reply, ok in (("inactive", "", True), ("failed", "", True), ("activating", "", False),
                                    ("modern", "", True), ("unknown", "", False), ("active", "busy", False),
                                    ("active", "302", False), ("active", "503", False), ("active", "200", True),
                                    ("active", "restart", False)):
                with self.subTest(unit=unit, live=live, reply=reply):
                    probe = self.home / "probed"
                    probe.unlink(missing_ok=True)
                    (self.home / "restarted").unlink(missing_ok=True)
                    p = self.mark(unit, live, reply)
                    self.assertEqual(p.returncode == 0, ok, p.stdout + p.stderr)
                    self.assertEqual(probe.exists(), live == "active")
                    self.assertFalse((self.cfg / (".start-" + unit) / "applying").exists())

    def test_health_must_come_from_the_expected_container(self):
        for unit in (SGL, FLASH):
            for owner in ("other", "unknown", "missing", "nonlocal", "device", "stopped", "error",
                          "remote", "malformed", "partial", "two", "gone", "changed",
                          "truncated", "mismatch", "wildcard", "cgroupfs", "both", "away", "custom", "user"):
                with self.subTest(unit=unit, owner=owner):
                    self.env["OWNER"] = owner
                    (self.home / "probed").unlink(missing_ok=True)
                    result = self.mark(unit, "active", "200")
                    self.assertEqual(result.returncode == 0, owner in ("wildcard", "cgroupfs", "both", "away", "custom", "user"),
                                     result.stdout + result.stderr)
                    self.assertFalse((self.cfg / (".start-" + unit) / "applying").exists())

    def test_lane_head_may_have_started_before_start_locks_were_introduced(self):
        for unit in (SGL, FLASH):
            self.env["HEAD_CMD"] = f"/bin/bash {self.cfg}/lane-head.sh {unit} http://127.0.0.1:30000/health; "
            for state, owner, ok in (("activating", "", False), ("active", "other", False),
                                     ("active", "", True), ("inactive", "", True)):
                with self.subTest(unit=unit, state=state, owner=owner):
                    self.env["OWNER"] = owner
                    result = self.mark(unit, state, "200")
                    self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)

    def test_an_outdated_start_hook_cannot_protect_a_switch(self):
        for script in ("engine-preflight.sh", "lane-head.sh"):
            with self.subTest(script=script):
                hook = self.cfg / script
                hook.write_text("exit 0\n")
                self.assertNotEqual(self.mark(SGL, "inactive", "").returncode, 0)
                hook.write_bytes((ROOT / "lanes" / script).read_bytes())

    def test_refusing_a_busy_replacement_leaves_the_original_retry_intact(self):
        for unit in (SGL, FLASH):
            marker = self.cfg / (".start-" + unit) / "applying"
            marker.mkdir(parents=True)
            self.assertNotEqual(self.mark(unit, "activating", "").returncode, 0)
            self.assertEqual(list(marker.iterdir()), [], "cockpit wait turned into an install")

    def test_refused_replacement_does_not_consume_a_custom_retry(self):
        for unit in (SGL, FLASH):
            marker = self.cfg / (".start-" + unit) / "applying"
            proof = marker / "installer" / ("kept-" + "7" * 64)
            proof.mkdir(parents=True, exist_ok=True)
            self.assertNotEqual(self.mark(unit, "activating", "").returncode, 0)
            self.assertTrue(proof.is_dir(), "custom context lost its retry proof")

    def test_an_old_start_reports_a_block_before_waiting_for_other_gpu_users(self):
        self.stub("smi", 'touch "$HOME/gpu"; exit 1')
        (self.cfg / (".start-" + SGL) / "applying").mkdir(parents=True)
        p = self.run_guard(SGL, "inactive", str(self.home / "smi"))
        self.assertEqual(p.returncode, 78, p.stderr + p.stdout)
        self.assertFalse((self.home / "gpu").exists())
        self.assertEqual(self.run_guard(SGL, "inactive", "/bin/true", "beside").returncode, 0)

    def test_a_wait_that_arrives_during_the_gpu_probe_is_still_seen(self):
        self.stub("smi", f'mkdir -p "$CONFIG_DIR/.start-{SGL}/applying"')
        self.assertEqual(self.run_guard(SGL, "inactive", str(self.home / "smi")).returncode, 78)

    def test_a_managed_service_with_different_whitespace_cannot_bypass_the_check(self):
        for unit in (SGL, FLASH):
            file = self.home / unit
            file.write_text(file.read_text().replace("ExecStartPre=", " ExecStartPre =  "))
            self.assertNotEqual(self.mark(unit, "activating", "").returncode, 0)

    def test_a_modern_loaded_command_uses_its_own_guard(self):
        (self.cfg / "engine-preflight.sh").write_text("exit 0\n")
        self.assertEqual(self.mark(SGL, "modern", "").returncode, 0)
        (self.cfg / "lane-head.sh").write_text("exit 0\n")
        self.assertNotEqual(self.mark(SGL, "modern", "").returncode, 0)

    def test_a_queued_attempt_does_not_hold_a_legacy_migration(self):
        for sub in ("auto-restart", "auto-restart-queued"):
            with self.subTest(sub=sub):
                self.assertEqual(self.mark(SGL, sub, "").returncode, 0)

    def test_a_health_response_after_shutdown_began_is_not_enough(self):
        self.assertNotEqual(self.mark(SGL, "active", "draining").returncode, 0)


class PairCrashRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.cfg = self.home / "cfg"
        self.cfg.mkdir()
        self.head = self.cfg / "lane-head.sh"
        self.head.write_bytes((ROOT / "lanes/lane-head.sh").read_bytes())
        self.env = {"HOME": tmp.name, "TMPDIR": tmp.name, "PATH": "/usr/bin:/bin", "REPO_DIR": str(ROOT),
                    "QWEN38_HEAD_SYSTEMCTL": "/bin/false", "QWEN38_HEAD_CURL": "/bin/false",
                    "QWEN38_HEAD_SS": "/bin/false"}

    def preflight(self, unit, expected):
        result = subprocess.run(["bash", str(self.head), unit, "http://unused/health", "--", "/bin/true"],
                                env=self.env, cwd=self.home, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, expected, f"{unit} preflight. {result.stderr}")

    def crash(self, script, unit, initial=0):
        self.preflight(unit, initial)
        env = {**self.env, "TARGET_UNIT_NAME": unit, "TARGET_LANE": "flash" if unit == FLASH else "27b"}
        result = subprocess.run(["bash", "-c", script], cwd=self.home, capture_output=True, text=True, timeout=10,
                                env=env)
        self.assertEqual(result.returncode, -signal.SIGKILL, result.stdout + result.stderr)

    def check_interrupted_switch(self, unit):
        flash = unit == FLASH
        command = self.cfg / "launch-flash.sh" if flash else self.home / SGL
        template = self.cfg / ("chat-template-flashnext.jinja" if flash else "chat-template-sglang.jinja")
        template.write_text("template for org/old\n")
        start = "#!/bin/bash\nexec true" if flash else "[Service]\nExecStart=/bin/true"
        flags = "--quantization modelopt_fp4" if flash else "--mem-fraction-static 0.50"
        command.write_text(f"{start} --model-path org/old --revision abc \\\n  {flags} \\\n  --tp-size 1\n")
        self.crash(SWITCH_CRASH, unit)
        self.assertIn("--model-path org/next --revision def", command.read_text())
        self.assertEqual(template.read_text(), "template for org/old\n")
        self.preflight(SGL if flash else FLASH, 0)
        self.preflight(unit, 78)

    def test_interrupted_27b_switch_blocks_only_27b(self):
        self.check_interrupted_switch(SGL)

    def test_interrupted_flash_switch_blocks_only_flash(self):
        self.check_interrupted_switch(FLASH)

    def context_fixture(self):
        unit = self.home / SGL
        unit.write_text("[Service]\nExecStart=/bin/true --model-path org/old --revision abc --context-length 1010000\n")
        (self.cfg / "chat-template-sglang.jinja").write_text("template for org/old\n")
        configs = []
        for name in ("old", "draft"):
            snap = self.home / f"hf/hub/models--org--{name}/snapshots/abc"
            snap.mkdir(parents=True)
            configs.append(snap / "config.json")
            configs[-1].write_text('{"max_position_embeddings": 1010000}')
            (snap / "config.json.pre-yarn").write_text('{"max_position_embeddings": 262144}')
        return unit, configs

    def test_interrupted_native_restore_blocks_the_installed_1m_service(self):
        unit, configs = self.context_fixture()
        self.crash(CONTEXT_CRASH, SGL)
        self.assertIn("--context-length 1010000", unit.read_text())
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [262144, 1010000])
        self.preflight(FLASH, 0)
        self.preflight(SGL, 78)

    def context_run(self, before="", end="", expect=0):
        script = CONTEXT_CRASH.replace('kill -KILL "$BASHPID"', ":") + end
        script = script.replace("unit_render_begin \"$SGL_UNIT_PATH\"", before + 'unit_render_begin "$SGL_UNIT_PATH"')
        result = subprocess.run(["bash", "-c", script], cwd=self.home, env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)

    def test_pending_context_change_leaves_both_configs_and_service_alone(self):
        unit, configs = self.context_fixture()
        self.context_run("PENDING_PUT=1; PENDING_FORCE=1\nunit_needs(){ echo 'image test'; }\n",
                         end='test "$UNIT_PUT" = pending\n')
        self.assertIn("--context-length 262144", (self.cfg / "pending" / SGL).read_text())
        self.assertIn("--context-length 1010000", unit.read_text())
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [1010000, 1010000])
        self.preflight(SGL, 0)

    def test_resume_restore_after_crash_checks_context_and_waits_for_reload(self):
        unit, configs = self.context_fixture()
        self.crash(CONTEXT_CRASH, SGL)
        self.context_run(end='test -d "$CONFIG_DIR/.start-$UNIT_NAME/applying/installer"\n')
        self.assertIn("--context-length 262144", unit.read_text())
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [262144, 262144])
        self.preflight(SGL, 78)
        # A retry with an unchanged command after a failed reload.
        self.context_run(end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)

    def test_custom_model_can_retry_its_own_interrupted_context_update(self):
        unit, configs = self.context_fixture()
        template = self.cfg / "chat-template-sglang.jinja"
        template.write_text("custom template\n")
        before = template.stat()
        self.crash(CONTEXT_CRASH.replace("KEEP_MODEL_VERBATIM=0", "KEEP_MODEL_VERBATIM=1"), SGL)
        self.preflight(SGL, 78)
        self.context_run("KEEP_MODEL_VERBATIM=1\n", end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)
        self.assertIn("--context-length 262144", unit.read_text())
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [262144, 262144])
        self.assertEqual(template.read_text(), "custom template\n")
        self.assertEqual((template.stat().st_ino, template.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))

    def test_units_only_cannot_clear_a_context_interruption(self):
        unit, configs = self.context_fixture()
        self.crash(CONTEXT_CRASH, SGL)
        for extra in ("UNITS_ONLY=1", "KEEP_MODEL_VERBATIM=1", "UNITS_ONLY=1;KEEP_MODEL_VERBATIM=1"):
            self.context_run(extra + "\n", expect=1)
            self.preflight(SGL, 78)
        self.assertIn("--context-length 1010000", unit.read_text())
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [262144, 1010000])

    def test_kept_model_cannot_inherit_a_different_template_or_checkpoint(self):
        self.context_fixture()
        self.crash(CONTEXT_CRASH.replace("KEEP_MODEL_VERBATIM=0", "KEEP_MODEL_VERBATIM=1"), SGL)
        self.context_run("KEEP_MODEL_VERBATIM=1; MODEL_REPO=org/another\n", expect=1)
        self.preflight(SGL, 78)
        template = self.cfg / "chat-template-sglang.jinja"
        template.write_text("unrelated template\n")
        self.context_run("KEEP_MODEL_VERBATIM=1\n", expect=1)
        self.preflight(SGL, 78)
        # A full installer can still prepare a known template from scratch.
        self.context_run(end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)

    def test_change_during_custom_install_preserves_the_block(self):
        self.context_fixture()
        self.context_run("KEEP_MODEL_VERBATIM=1\n", end='echo changed > "$TEMPLATE"\nunit_pair_finish "$UNIT_NAME"\n',
                         expect=1)
        self.preflight(SGL, 78)

    def test_interrupted_replacement_retires_the_custom_retry_before_the_first_patch(self):
        self.context_fixture()
        custom = CONTEXT_CRASH.replace("KEEP_MODEL_VERBATIM=0", "KEEP_MODEL_VERBATIM=1")
        self.crash(custom, SGL)
        self.crash(custom, SGL, initial=78)
        self.crash(CONTEXT_CRASH, SGL, initial=78)
        self.context_run("KEEP_MODEL_VERBATIM=1\n", expect=1)
        self.preflight(SGL, 78)
        self.context_run(end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)

    def test_custom_model_interrupted_while_preparing_the_block_is_retryable(self):
        self.context_fixture()
        self.context_run(r'''
KEEP_MODEL_VERBATIM=1
mkdir(){
  command mkdir "$@" || return
  case "${!#}" in */installer) kill -KILL "$BASHPID";; esac
}
''', expect=-signal.SIGKILL)
        # No checkpoint could have been touched before the block was complete.
        self.preflight(SGL, 0)
        self.context_run("KEEP_MODEL_VERBATIM=1\n", end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)

    def test_custom_model_interrupted_while_retiring_a_verified_block_is_retryable(self):
        self.context_fixture()
        self.context_run("KEEP_MODEL_VERBATIM=1\n", end=r'''
rmdir(){
  command rmdir "$@" || return
  case "${!#}" in */kept-*) kill -KILL "$BASHPID";; esac
}
unit_pair_finish "$UNIT_NAME"
''', expect=-signal.SIGKILL)
        self.preflight(SGL, 0)
        self.context_run("KEEP_MODEL_VERBATIM=1\n", end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)

    def test_a_link_is_not_a_custom_retry(self):
        self.context_fixture()
        self.crash(CONTEXT_CRASH.replace("KEEP_MODEL_VERBATIM=0", "KEEP_MODEL_VERBATIM=1"), SGL)
        proof, = (self.cfg / f".start-{SGL}" / "applying" / "installer").iterdir()
        original = self.cfg / "original"
        proof.rename(original)
        proof.symlink_to(original)
        self.context_run("KEEP_MODEL_VERBATIM=1\n", expect=1)
        self.context_run(expect=1)
        self.assertTrue(proof.is_symlink() and original.is_dir())
        self.preflight(SGL, 78)

    def test_a_custom_retry_cannot_retire_a_block_with_unknown_files(self):
        self.context_fixture()
        self.crash(CONTEXT_CRASH.replace("KEEP_MODEL_VERBATIM=0", "KEEP_MODEL_VERBATIM=1"), SGL)
        unknown = self.cfg / f".start-{SGL}" / "applying" / "installer" / ".other"
        unknown.write_text("unrelated")
        self.context_run("KEEP_MODEL_VERBATIM=1\n", expect=1)
        self.assertEqual(unknown.read_text(), "unrelated")
        self.preflight(SGL, 78)

    def test_draft_restore_failure_requires_a_complete_retry(self):
        unit, configs = self.context_fixture()
        configs[1].with_suffix(".json.pre-yarn").unlink()
        configs[1].write_text('{"rope_scaling":{"type":"yarn","factor":4},"max_position_embeddings":1010000}')
        self.context_run(expect=91)
        self.assertIn("--context-length 1010000", unit.read_text())
        self.assertEqual(json.loads(configs[0].read_text())["max_position_embeddings"], 262144)
        self.preflight(SGL, 78)
        self.preflight(FLASH, 0)

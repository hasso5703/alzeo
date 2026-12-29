"""Kill the publishing shell, then ask a fresh lane-head whether the engine may start."""
import hashlib
import json
import os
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
# The crash fixtures use /bin/true in place of the installed service.
# OlderUnit below exercises the real manager check against both commands.
unit_pair_start_safe(){ unit_pair_held "$1" && [ -d "$CONFIG_DIR/.start-$1/applying" ]; }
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
render_tpl(){ sed 's/1010000/262144/; s/engine:old/engine:new/' "$SGL_UNIT_PATH"; }
forget_run_mark(){ :; }
forget_sudo_keeper(){ :; }
python3(){
  case "$1" in
    -IB) [[ "$2" == */checkpoint_27b.py ]] || die "unexpected reader"; command python3 "$@" ;;
    */patch-template.py) return 0 ;;  # template_prepare seeded the unchanged template
    */patch-yarn.py)
      command python3 -IB "$@" || exit 91
      if [[ "$2" == --restore && "$4" == "$MODEL_REPO" ]]; then kill -KILL "$BASHPID"; fi ;;
    *) die "unexpected patch" ;;
  esac
}
''' + section(INSTALL, "# One patched template per engine file name:", "# ── The other text lane") + section(
    INSTALL, 'TMP_UNIT="$(mktemp)"; RENDERED+=', "# Cross-engine switch:")


# Read the installed target exactly as install.sh does, including the argument
# later rendered in ExecStart. Do not seed CUR_REV in these tests.
SELECT_27B = r'''
PORT=30000; _ENV_PORT=""; _ENV_HF_CACHE=""; _ENV_MODEL_CHOICE="$1"; RECOMMENDED="$2"; INSTALLED_CHOICE=27b
STOCK_REPO=org/stock; UNC_REPO=org/unc; FP8_REPO=org/fp8; UNCFP8_REPO=org/uncfp8
ARETE_REPO=org/arete; DAISYROSE_REPO=org/daisy; MODEL_REPO="$STOCK_REPO"; MODEL_REV=stock
if false; then :
''' + section(INSTALL, 'elif [ "$INSTALLED_CHOICE" = "27b" ]; then\n  UNIT_PATH=', '  # Same promise for the drafter:'
) + '\nfi\n' + section(INSTALL, 'if [ -n "$INSTALLED_CHOICE" ]; then\n  if [ -z "$_ENV_PORT" ]',
                       '  # The same promise the context mode gets') + '\nfi\n' + section(
    INSTALL, 'if [ "$KEEP_MODEL_VERBATIM" -eq 1 ]; then\n  MODEL_REV_ARGS=', '# The 27B lane serves')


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
  *LoadState,ActiveState*)
    echo "LoadState=${LOAD:-loaded}"
    echo "ActiveState=$LIVE" ;;
  *ExecStartPre*)
    hook="$CONFIG_DIR/engine-preflight.sh ${!#}"; ignore=no
    case "${PRE:-}" in
      error) exit 1 ;;
      ignored) ignore=yes ;;
      omitted) exit 0 ;;
      other) hook="$CONFIG_DIR/engine-preflight.sh other.service" ;;
      extra) hook="$hook beside" ;;
      echo) hook="-c echo $hook" ;;
    esac
    echo "{ path=/usr/bin/docker ; argv[]=/usr/bin/docker rm -f old ; ignore_errors=yes ; }"
    echo "{ path=/bin/bash ; argv[]=/bin/bash $hook ; ignore_errors=$ignore ; start_time=[n/a] ; }" ;;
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
       modern) echo "{ path=/bin/bash ; argv[]=/bin/bash $CONFIG_DIR/lane-head.sh ${!#} http://127.0.0.1:30000/health ; ignore_errors=no ; }" ;;
       unknown) exit 1 ;;
       *) echo "{ path=/bin/bash ; argv[]=/bin/bash -c ${HEAD_CMD:-} exec docker run --port 30000 ; ignore_errors=no ; }" ;;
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

    def test_a_disk_hook_is_not_proof_of_a_loaded_preflight(self):
        for unit in (SGL, FLASH):
            for pre in ("omitted", "ignored", "other", "extra", "echo", "error"):
                with self.subTest(unit=unit, pre=pre):
                    self.env["PRE"] = pre
                    p = self.mark(unit, "inactive", "")
                    self.assertNotEqual(p.returncode, 0)
                    self.assertFalse((self.cfg / (".start-" + unit) / "applying").exists())
            self.env["PRE"] = ""
            self.assertEqual(self.mark(unit, "inactive", "").returncode, 0)

    def test_a_legacy_service_needs_a_guard_on_disk_and_in_systemd(self):
        for unit in (SGL, FLASH):
            service = self.home / unit
            service.write_text("[Service]\nExecStart=/usr/bin/docker run old\n")
            for live in ("active", "activating", "inactive", "failed", "auto-restart"):
                with self.subTest(unit=unit, live=live):
                    self.assertNotEqual(self.mark(unit, live, "200").returncode, 0)
            # A preflight can be restored without changing the existing command.
            service.write_text(service.read_text() + f"ExecStartPre=/bin/bash {self.cfg}/engine-preflight.sh {unit}\n")
            self.assertEqual(self.mark(unit, "inactive", "").returncode, 0)
            service.write_text(service.read_text() + "ExecStartPre=\n")
            self.assertNotEqual(self.mark(unit, "inactive", "").returncode, 0)

    def test_missing_unit_is_a_fresh_install_only_if_systemd_agrees(self):
        (self.home / SGL).unlink()
        self.assertNotEqual(self.mark(SGL, "inactive", "").returncode, 0)
        self.env["LOAD"] = "not-found"
        self.assertNotEqual(self.mark(SGL, "active", "200").returncode, 0)
        self.assertNotEqual(self.mark(SGL, "activating", "").returncode, 0)
        self.assertEqual(self.mark(SGL, "failed", "").returncode, 0)
        self.assertEqual(self.mark(SGL, "inactive", "").returncode, 0)

    def test_mentioning_head_in_a_shell_command_is_not_a_guard(self):
        self.env["PRE"] = "omitted"
        self.env["HEAD_CMD"] = f"echo {self.cfg}/lane-head.sh {SGL} http://127.0.0.1:30000/health;"
        self.assertNotEqual(self.mark(SGL, "inactive", "").returncode, 0)
        self.env["HEAD_CMD"] = f"/bin/bash {self.cfg}/lane-head.sh {SGL} http://127.0.0.1:30000/health;"
        self.assertNotEqual(self.mark(SGL, "inactive", "").returncode, 0)
        marker = self.cfg / (".start-" + SGL) / "applying"
        marker.mkdir()
        self.assertEqual(self.run_guard(SGL, "inactive").returncode, 78)
        self.env["HEAD_CMD"] += " [ $$? = 78 ] && exit 78;"
        self.assertEqual(self.run_guard(SGL, "inactive").returncode, 0)
        marker.rmdir()
        self.assertEqual(self.mark(SGL, "inactive", "").returncode, 0)

    def test_a_malformed_marker_does_not_leave_staging_folders(self):
        start = self.cfg / (".start-" + SGL)
        start.mkdir()
        (start / "applying").write_text("operator file")
        self.assertNotEqual(self.mark(SGL, "inactive", "").returncode, 0)
        self.assertEqual(list(start.iterdir()), [start / "applying"])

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

    def context_run(self, before="", end="", expect=0, expand=False):
        script = CONTEXT_CRASH.replace('kill -KILL "$BASHPID"', ":") + end
        if expand:
            script = script.replace("CONTEXT_MODE=native", "CONTEXT_MODE=1m").replace(
                "s/1010000/262144/", "s/262144/1010000/")
        script = script.replace("unit_render_begin \"$SGL_UNIT_PATH\"", before + 'unit_render_begin "$SGL_UNIT_PATH"')
        result = subprocess.run(["bash", "-c", script], cwd=self.home, env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, expect, result.stdout + result.stderr)
        return result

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

    def custom_snapshots(self):
        unit, (target, draft) = self.context_fixture()
        newer = target.parent.with_name("another")
        newer.mkdir()
        foreign = newer / "config.json"
        foreign.write_bytes(target.read_bytes())
        (newer / "config.json.pre-yarn").write_bytes((target.parent / "config.json.pre-yarn").read_bytes())
        os.utime(target, (100, 100))
        return unit, target, draft, foreign

    def select_27b(self, unit, args, model="org/old", choice="", recommended="0", expect=0):
        unit.write_text(
            "# Example --model-path org/other --revision another\n[Service]\n"
            "Environment=EXAMPLE='--revision main'\n"
            "ExecStartPre=/bin/true --revision another\n"
            f"ExecStart=/bin/bash -c 'exec python3 -m sglang.launch_server \\\n"
            "  ; Example --revision another\n"
            f"  --model-path {model} {args} --speculative-draft-model-revision another'\n")
        script = COMMON + 'KEEP_MODEL_VERBATIM=0\n' + SELECT_27B + '\necho "$MODEL_REPO|$MODEL_REV_ARGS"\n'
        r = subprocess.run(["bash", "-c", script, "x", choice, recommended], cwd=self.home, env=self.env,
                           capture_output=True, text=True, timeout=5, check=False)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        return r.stdout.splitlines()[-1] if r.stdout else ""

    def test_install_retains_the_real_27b_revision(self):
        for arg, rev in (("--revision abc", "abc"), ("--revision  abc", "abc"), ("--revision\tabc", "abc"),
                         ("--revision=abc", "abc"), ('--revision "release/v1.0"', "release/v1.0"), ("", "")):
            with self.subTest(arg=arg):
                self.assertEqual(self.select_27b(self.home / SGL, arg), "org/old|" + (f"--revision {rev}" if rev else ""))

    def test_unreproducible_27b_checkpoint_needs_an_explicit_replacement(self):
        unit = self.home / SGL
        for arg in ("--revision", "--revision=", "--revision $REV", "--revision ../other", "--revision a --revision b"):
            with self.subTest(arg=arg):
                self.select_27b(unit, arg, expect=90)
        self.select_27b(unit, "", model="/models/local", expect=90)
        self.assertEqual(self.select_27b(unit, "", model="/models/local", choice="stock"), "org/stock|--revision stock")
        self.assertEqual(self.select_27b(unit, "--revision $REV", recommended="1"), "org/stock|--revision stock")

    def test_pending_probe_reads_the_generated_27b_command(self):
        unit = self.home / SGL
        config = self.home / ".config/qwen38"
        config.mkdir(parents=True)
        for file in ("sglang-start.py", "sglang-start.sh"):
            (config / file).touch()
        for variant in ("", "-1m", "-64"):
            with self.subTest(template=variant or "native"):
                service = (ROOT / f"systemd/qwen38-sglang{variant}.service.template").read_text()
                cache = self.home / "mounted"
                service = (service.replace("__HOME__", str(self.home)).replace("__HF_CACHE__", str(cache))
                           .replace("__MODEL__", "org/old")
                           .replace("__MODEL_REV_ARGS__", "--revision=release/v1"))
                unit.write_text("# -v /other:/root/.cache/huggingface --revision main\n" + service)
                script = COMMON + """
docker_probe(){ die "unexpected probe"; }
engine_image(){ :; }
draft_in_cache(){ return 0; }
ckpt_cached(){ echo "$1|$2"; }
unit_needs "$SGL_UNIT_PATH"
engine_image(){ echo fixture; }
docker(){ [[ "$*" == "image inspect fixture" ]]; }
text_lane_prepared 27b
"""
                result = subprocess.run(["bash", "-c", script], cwd=self.home, env=self.env, capture_output=True,
                                        text=True, timeout=5, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), [f"{cache}/hub/models--org--old|release/v1"] * 2)

    def test_real_27b_selection_restores_the_pin_when_main_is_another_snapshot(self):
        unit, target, draft, foreign = self.custom_snapshots()
        unit.write_text("# Example --revision another\n" + unit.read_text().replace("--revision abc", "--revision=abc"))
        refs = target.parents[2] / "refs"
        refs.mkdir()
        (refs / "main").write_text("another")
        self.context_run('set -- "" 0\n' + SELECT_27B, end='unit_pair_finish "$UNIT_NAME"\n')
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in (target, draft, foreign)],
                         [262144, 262144, 1010000])

    def test_custom_restore_uses_the_installed_pin_over_a_newer_snapshot(self):
        _, target, draft, foreign = self.custom_snapshots()
        self.context_run("KEEP_MODEL_VERBATIM=1; CUR_REV=abc\n", end='unit_pair_finish "$UNIT_NAME"\n')
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in (target, draft, foreign)],
                         [262144, 262144, 1010000])

    def test_a_missing_kept_revision_never_patches_a_different_model_snapshot(self):
        unit, target, draft, foreign = self.custom_snapshots()
        unit.write_text(unit.read_text().replace("--revision abc", "--revision gone"))
        files = [unit, target, draft, foreign]
        before = [f.read_bytes() for f in files]
        self.context_run("KEEP_MODEL_VERBATIM=1; CUR_REV=gone\n", expect=91)
        self.assertEqual([f.read_bytes() for f in files], before)
        self.preflight(SGL, 78)

    def test_expanding_a_custom_model_only_patches_its_served_snapshot_and_draft(self):
        unit, target, draft, foreign = self.custom_snapshots()
        unit.write_text(unit.read_text().replace("1010000", "262144"))
        for config in (target, draft, foreign):
            config.with_name("config.json.pre-yarn").replace(config)
        os.utime(target, (100, 100))
        untouched = foreign.read_bytes()
        self.context_run("KEEP_MODEL_VERBATIM=1; CUR_REV=abc\n", end='unit_pair_finish "$UNIT_NAME"\n', expand=True)
        self.assertIn("--context-length 1010000", unit.read_text())
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in (target, draft)],
                         [1010000, 1010000])
        self.assertEqual(foreign.read_bytes(), untouched)
        self.assertFalse(foreign.with_name("config.json.pre-yarn").exists())

    def test_custom_restore_without_a_pin_checks_the_main_ref_before_falling_back(self):
        unit, target, draft, foreign = self.custom_snapshots()
        unit.write_text(unit.read_text().replace(" --revision abc", ""))
        refs = target.parents[2] / "refs"
        refs.mkdir()
        (refs / "main").write_text("abc")
        self.context_run("KEEP_MODEL_VERBATIM=1; CUR_REV=''\n", end='unit_pair_finish "$UNIT_NAME"\n')
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in (target, draft, foreign)],
                         [262144, 262144, 1010000])

    def test_custom_installer_can_resume_a_committed_cockpit_wait(self):
        unit, configs = self.context_fixture()
        template = self.cfg / "chat-template-sglang.jinja"
        before = template.stat()
        marker = self.cfg / (".start-" + SGL) / "applying"
        marker.mkdir(parents=True)
        candidate = self.cfg / "pending" / SGL
        candidate.parent.mkdir(exist_ok=True)
        base = candidate.with_name(SGL + ".base")
        proof = hashlib.sha256(unit.read_bytes()).hexdigest() + "\n"
        keep = "KEEP_MODEL_VERBATIM=1\n"

        candidate.write_bytes(unit.read_bytes())
        base.write_text(proof)
        # The command alone does not establish which template was committed.
        self.context_run(keep, expect=1)
        before_bytes = template.read_bytes()
        digest = hashlib.sha256(before_bytes).hexdigest()
        verified = marker / "verified" / ("kept-" + hashlib.sha256(f"org/old\0{digest}\0".encode()).hexdigest())
        verified.mkdir(parents=True)
        template.write_text("unexpected template\n")
        refused = self.context_run(keep, expect=1)
        self.assertIn("chat-template-sglang.jinja", refused.stderr)
        self.assertIn("restore", refused.stderr)
        self.assertEqual(template.read_text(), "unexpected template\n")
        template.write_bytes(before_bytes)
        os.utime(template, ns=(before.st_mtime_ns, before.st_mtime_ns))

        # A partial or different update is not a committed cockpit pair.
        for data, digest in ((unit.read_bytes(), "applying\n" + proof),
                             (b"[Service]\nExecStart=/bin/false\n", proof),
                             (unit.read_bytes(), "0" * 64 + "\n")):
            candidate.write_bytes(data)
            base.write_text(digest)
            self.context_run(keep, expect=1)
            self.assertTrue(verified.is_dir())
        base.write_text(proof)
        for extra in ("UNITS_ONLY=1", "MODEL_REPO=org/another"):
            self.context_run(keep + extra + "\n", expect=1)
        (marker / "unknown").touch()
        self.context_run(keep, expect=1)
        (marker / "unknown").unlink()
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [1010000, 1010000])
        self.preflight(SGL, 78)

        self.context_run(keep, end='unit_pair_finish "$UNIT_NAME"\n')
        self.preflight(SGL, 0)
        self.assertFalse(marker.exists() or candidate.exists() or base.exists())
        self.assertEqual((template.stat().st_ino, template.stat().st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertEqual([json.loads(p.read_text())["max_position_embeddings"] for p in configs], [262144, 262144])

    def check_custom_wait_with_missing_image(self, interruption):
        unit, configs = self.context_fixture()
        # Include the cache and the private template that the cockpit uses to
        # recognize this command as a custom checkpoint.
        unit.write_text(unit.read_text().replace("/bin/true", f"/bin/true -v {self.home}/hf:/root/.cache/huggingface "
                                                 "engine:old --chat-template /out/chat-template-sglang.jinja"))
        template = self.cfg / "chat-template-sglang.jinja"
        digest = hashlib.sha256(template.read_bytes()).hexdigest()
        marker = self.cfg / (".start-" + SGL) / "applying"
        key = "kept-" + hashlib.sha256(f"org/old\0{digest}\0".encode()).hexdigest()
        owner = "installer" if interruption == "timeout" else "verified"
        (marker / owner / key).mkdir(parents=True)
        if interruption == "retry":
            # A committed Load was killed immediately after handing back its proof.
            (marker / "verified").rename(marker / "installer")
            owner = "installer"
        candidate = self.cfg / "pending" / SGL
        candidate.parent.mkdir()
        base = candidate.with_name(SGL + ".base")
        needs = candidate.with_name(SGL + ".needs")
        files = [unit, template, candidate, base, needs, *configs]

        # A new command lacks its image. Let unit_put_waits and unit_pending_put
        # run for real, both with and without a change to the files beside the unit.
        keep = "KEEP_MODEL_VERBATIM=1\nPENDING_PUT=1\n"
        missing = 'unit_needs(){ if grep -q engine:new "$1"; then echo "image engine:new"; fi; }\n'
        for previous in ("new", "old"):
            with self.subTest(previous=previous):
                # A timed-out install may still write its distinct candidate later.
                command = unit.read_bytes()
                if interruption == "timeout":
                    command = command.replace(b"engine:old", b"engine:pending")
                candidate.write_bytes(command)
                base.write_text(hashlib.sha256(unit.read_bytes()).hexdigest() + "\n")
                needs.write_text(f"image engine:{previous}\n")
                before = [f.read_bytes() for f in files]
                result = self.context_run(keep + missing, expect=1)
                self.assertEqual([f.read_bytes() for f in files], before)
                self.assertTrue((marker / owner / key).is_dir())
                if owner == "verified":
                    self.assertIn("retry the Load", result.stderr)
                else:
                    self.assertIn("image engine:new", result.stderr)
                    self.assertIn("./install.sh --with-27b", result.stderr)
                self.preflight(SGL, 78)

        # Once the command can go live, the installer may still finish the repair.
        self.context_run(keep + 'unit_needs(){ :; }\n', end='unit_pair_finish "$UNIT_NAME"\n')
        self.assertIn("engine:new", unit.read_text())
        self.assertIn("--context-length 262144", unit.read_text())
        self.assertFalse(any(f.exists() for f in (marker, candidate, base, needs)))
        self.preflight(SGL, 0)

    def test_missing_image_cannot_replace_a_verified_cockpit_wait(self):
        self.check_custom_wait_with_missing_image("reload")

    def test_missing_image_preserves_a_timed_out_custom_install(self):
        self.check_custom_wait_with_missing_image("timeout")

    def test_missing_image_preserves_an_interrupted_custom_load_retry(self):
        self.check_custom_wait_with_missing_image("retry")

    def test_stock_repair_can_still_stage_an_update_with_a_missing_image(self):
        unit, configs = self.context_fixture()
        installer = self.cfg / (".start-" + SGL) / "applying" / "installer"
        installer.mkdir(parents=True)
        files = [unit, self.cfg / "chat-template-sglang.jinja", *configs]
        before = [f.read_bytes() for f in files]
        self.context_run('PENDING_PUT=1\nunit_needs(){ if grep -q 262144 "$1"; then echo "image new"; fi; }\n',
                         expect=1)
        candidate = self.cfg / "pending" / SGL
        self.assertIn("--context-length 262144", candidate.read_text())
        self.assertEqual([f.read_bytes() for f in files], before)
        self.assertTrue(installer.is_dir())
        self.preflight(SGL, 78)
        self.context_run('PENDING_PUT=1\nunit_needs(){ :; }\n', end='unit_pair_finish "$UNIT_NAME"\n')
        self.assertFalse(installer.exists() or candidate.exists())
        self.preflight(SGL, 0)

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


if __name__ == "__main__":
    unittest.main(verbosity=2)

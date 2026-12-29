"""Exercise the template, launcher, unit and foreground blocks of install.sh without a service manager."""
import hashlib
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL = (ROOT / "install.sh").read_text()


def section(start, end):
    a = INSTALL.index(start)
    return INSTALL[a:INSTALL.index(end, a)]


STAGE = section("# One patched template per engine file name:", "# The checkpoint configs the context mode")
FLASH = section('  TMP_LAUNCH="$(mktemp)"; RENDERED+=', '  rm -f "$TMP_LAUNCH"') + '  rm -f "$TMP_LAUNCH"\n'
UNIT = section('TMP_UNIT="$(mktemp)"; RENDERED+=', '# Cross-engine switch:').replace(
    '"/etc/systemd/system/$UNIT_NAME"', '"$HOME/$UNIT_NAME"')
FOREGROUND = section("  # A foreground install can still change", "  printf ")
SERVICE_CLEANUP = section("forget_rendered(){", "# The lanes beside every lane") + \
    "start_held(){ :; }\n" + section("trap 'forget_rendered;", "\n") + "\n"

SETUP = r'''
set -euo pipefail
CONFIG_DIR="$PWD/cfg"; LANES_UNIT_DIR=$PWD; HF_CACHE=$PWD
SGL_UNIT_PATH="$PWD/qwen38-sglang.service"; UNIT_NAME=qwen38-sglang.service
MODEL_REPO=org/desired; MODEL_REV=desired; UNIT_TPL=stub
RENDERED=(); NO_SERVICE=0; UNITS_ONLY=0; KEEP_MODEL_VERBATIM=0; LEFT_OUT=0; ATS_CANNOT=""
[ "$FOREGROUND" != 1 ] || NO_SERVICE=1
[ "$CASE" != "keep" ] || KEEP_MODEL_VERBATIM=1
[ "$CASE" != "on-demand" ] || UNITS_ONLY=1
die(){ echo "DIE: $*" >&2; exit 1; }
. "$REPO_DIR/lanes/lanes.sh"
forget_run_mark(){ :; }
forget_sudo_keeper(){ :; }
check_lock(){ if flock -n "$CONFIG_DIR" true; then echo lost-lock >&2; exit 88; fi; }
# These are mock units. Still require the start block before publication.
unit_pair_start_safe(){ check_lock; unit_pair_held "$1" && [ -d "$CONFIG_DIR/.start-$1/applying" ]; }
write_command(){
  check_lock
  if [ "$CASE" = reload ]; then check_start_blocked; fi
  case "$CASE" in
    install-fails) return 1;;
    no-old) return 1;;
    external) echo 'manual edit' > "$TARGET"; return 1;;
  esac
  "$@" || return 1
  if [ "$CASE" = late ]; then return 1; fi
}
sudo(){
  check_lock
  case "$1" in
    install) if [ "$CASE" = partial ]; then printf 'torn\n' > "${!#}"; return 1; fi; "$@";;
    mv) write_command "$@";;
    touch) [ "$*" = "touch -chm -- $SGL_UNIT_PATH" ] || exit 83; "$@";;
    mktemp|cmp|cat|rm) "$@";;
    *) exit 83;;
  esac
}
render_tpl(){ printf '#!/bin/sh\necho desired\n'; }
put_whole(){ write_command cp -- "$1" "$2" || die install-fails; }
apply_context_configs(){ check_lock; echo config >> events; [ "$CASE" != "configs-fail" ] || die configs-fail; }
unit_put_waits(){ check_lock; [ "$CASE" = pending ] && [ "$2" = "$invocation" ]; }
unit_pending_put(){ check_lock; echo pending >> events; }
python3(){
  [ "$1" = "$REPO_DIR/lanes/patch-template.py" ] || exit 80
  echo rendered >> events
  if [ "$CASE" = real ]; then "$PYTHON" -B "$@"; return; fi
  if [ "$CASE" = patch-fails ]; then echo partial > "$3"; return 1; fi
  if [ "$CASE" = empty ]; then : > "$3"; return; fi
  if [ "$CASE" = fresh ] || [ "$CASE" = no-old ]; then [ ! -s "$3" ] || exit 85
  else grep -q lean "$3" || exit 86; fi
  printf 'template for %s lean\n' "$4" > "$3"
  if [ "$CASE" = aged ]; then touch -d @1600000000 "$3"; fi
}
PENDING_PUT=1
invocation=$SGL_UNIT_PATH
if [ "$LANE" = flash ]; then invocation="$CONFIG_DIR/launch-flash.sh"; UNIT_NAME=qwen38-flash.service; fi
lock_path="$CONFIG_DIR/.start-$UNIT_NAME"
check_start_blocked(){
  if [ ! -d "$lock_path" ] || flock -sn "$lock_path" true; then echo lost-start-lock >&2; exit 92; fi
}
if [ "$CASE" = starting ]; then
  mkdir "$lock_path"
  exec {engine}<"$lock_path"
  flock -sn "$engine"
fi
case "$CASE" in
  wait-*) mkdir -p "$CONFIG_DIR/pending"; echo waiting > "$CONFIG_DIR/pending/${invocation##*/}${CASE#wait-}";;
esac
unit_render_begin "$CONFIG_DIR/switch-generation"
unit_render_begin "$invocation"
competing_switch(){
  unit_pending_lock
  echo switched > "$invocation"
  echo 'selected template lean' > "$TARGET"
  touch "$CONFIG_DIR/switch-generation"
  unit_pending_unlock
}
if [ "$CASE" = switch-before ]; then competing_switch; fi
'''
AFTER = r'''
if [ "$CASE" = aged ]; then touch started; fi
if [ "$CASE" = switch-after ]; then competing_switch; fi
if [ "$CASE" = edited ]; then echo 'edited lean' > "$TARGET"; fi
if [ "$CASE" = damaged ]; then echo changed > "$TEMPLATE_DIR/next"; fi
if [ "$CASE" = step-7 ]; then die interrupted; fi
mv(){
  if [ "$1" = -fT ] && [ "$4" = "$TARGET" ] && [ "${3##*/}" != previous ]; then
    echo moving >> events
    case "$CASE" in
      rename-fails) return 1;;
      term-before) kill -TERM "$$"; return 143;;
      term-after) command mv "$@" || return; kill -TERM "$$"; return 143;;
    esac
  fi
  command mv "$@"
}
'''


class InstallChatTemplate(unittest.TestCase):
    def exercise(self, lane, case, foreground=False, waiting=False, interrupted=False):
        body = FOREGROUND if foreground else SERVICE_CLEANUP + (FLASH if lane == "flash" else UNIT)
        check_wrapper = interrupted and case == "pending" and lane == "flash"
        if check_wrapper:
            body += UNIT
        if not foreground:
            body += '\ncheck_start_blocked\n'
            if interrupted or case in ("success", "same-command", "reload", "reload-fails", "fresh", "aged", "real"):
                body += '[ -d "$lock_path/applying/installer" ] || exit 93\n'
            body += section('sudo systemctl daemon-reload\n', 'if [ -n "$SECONDARY" ]; then').replace(
                "sudo systemctl daemon-reload", 'check_start_blocked; [ "$CASE" != reload-fails ]')
            body += '\nunit_pending_unlock\nflock -sn "$lock_path" true\n'
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cfg = home / "cfg"
            cfg.mkdir()
            unit = "qwen38-flash.service" if lane == "flash" else "qwen38-sglang.service"
            repair = cfg / (".start-" + unit) / "applying"
            if check_wrapper:
                wrapper = home / unit
                original = b"[Service]\nExecStart=/bin/true\n"
                wrapper.write_bytes(original)
            if interrupted:
                (repair / "installer").mkdir(parents=True)
            name = "flashnext" if lane == "flash" else "sglang"
            target = cfg / f"chat-template-{name}.jinja"
            inv = cfg / "launch-flash.sh" if lane == "flash" else home / "qwen38-sglang.service"
            old = "#!/bin/sh\necho original\n"
            if case == "same-command" or waiting:
                old = "#!/bin/sh\necho desired\n"
            inv.write_text(old)
            if waiting:
                pending = cfg / "pending"
                pending.mkdir()
                marker = "qwen38-flash.service" if lane == "flash" else inv.name
                saved = {marker: "[Service]\nExecStart=/bin/true\n", marker + ".needs": "image\n",
                         marker + ".base": hashlib.sha256(inv.read_bytes()).hexdigest() + "\n"}
                if lane == "flash":
                    saved["launch-flash.sh"] = "#!/bin/sh\necho waiting\n"
                for part, data in saved.items():
                    (pending / part).write_text(data)
            previous = "template for desired lean\n" if case == "same" else "previous lean\n"
            if case == "real":
                anchors = runpy.run_path(str(ROOT / "lanes/patch-template.py"))
                snap = home / "hub/models--org--desired/snapshots/desired"
                snap.mkdir(parents=True)
                (snap / "chat_template.jinja").write_text("desired\n" + "\n".join(
                    anchors[k + "_ANCHOR"] for k in ("EFFORT", "MSG", "LEAN", "SYSTEM", "TOOL_REF")))
                previous = "previous\n'lean' %}\nreasoning_effort|default('xhigh')\n"
            if case not in ("fresh", "no-old"):
                target.write_text(previous)
                target.chmod(0o640)
                os.utime(target, (1_700_000_000, 1_700_000_000))
            if case == "symlink":
                other = home / "independent"
                target.rename(other)
                target.symlink_to(other)
            if case == "hardlink":
                os.link(target, home / "independent")
            result = subprocess.run(
                ["bash", "-c", SETUP + STAGE + AFTER + body], check=False, text=True, capture_output=True,
                timeout=15, cwd=home,
                env={"PATH": "/usr/bin:/bin", "HOME": tmp, "TMPDIR": tmp, "REPO_DIR": str(ROOT), "PYTHON": sys.executable,
                     "FOREGROUND": str(int(foreground)), "LANE": lane, "CASE": case, "TARGET": str(target)})
            output = result.stdout + result.stderr
            self.assertNotIn("lost-lock", output)
            if check_wrapper:
                self.assertEqual(wrapper.read_bytes(), original, output)
                self.assertNotIn("config", (home / "events").read_text())
            succeeds = case in ("success", "same", "same-command", "keep", "on-demand", "fresh", "pending", "real", "aged", "reload")
            if interrupted:
                succeeds = succeeds and not foreground and case not in ("keep", "on-demand", "pending")
                self.assertEqual(repair.exists(), not succeeds, output)
                self.assertEqual((repair / "installer").is_dir(), not succeeds, output)
                if case == "pending":
                    self.assertIn("Load", output)
                if case in ("keep", "on-demand"):
                    self.assertIn("--with-" + lane, output)
            elif not foreground:
                # Only a committed change awaiting reload, an unverified edit
                # or a killed publication of a new pair must keep the block.
                self.assertEqual(repair.exists(), case in ("external", "late", "reload-fails")
                                 or (waiting and case == "term-after"), output)
            self.assertEqual(result.returncode == 0, succeeds, output)
            if case == "starting":
                self.assertIn("starting", output)
                self.assertNotIn("config", (home / "events").read_text())
            if waiting:
                self.assertEqual({p.name: p.read_text() for p in pending.iterdir()}, {} if succeeds else saved)
            if case.startswith("switch-"):
                self.assertIn("changed since rendering", output)
                self.assertEqual(inv.read_text(), "switched\n")
                self.assertEqual(target.read_text(), "selected template lean\n")
            elif case == "edited":
                self.assertEqual(target.read_text(), "edited lean\n")
                self.assertEqual(inv.read_text(), old)
            elif case == "no-old":
                self.assertEqual(inv.read_text(), old)
                self.assertFalse(target.exists())
            elif case == "external":
                self.assertEqual(inv.read_text(), old)
                self.assertEqual(target.read_text(), "manual edit\n")
                self.assertIn("Recovery files kept", output)
                folder, = cfg.glob(".install-template.*")
                self.assertEqual((folder / "previous").read_text(), previous)
                return
            else:
                replaced = case in ("late", "reload-fails") or (succeeds and case != "pending") or (waiting and case == "term-after")
                self.assertEqual(inv.read_text(), "#!/bin/sh\necho desired\n" if replaced and not foreground else old)
                if case == "real":
                    self.assertTrue(target.read_text().startswith("desired\n"))
                    self.assertIn("reasoning_effort|default('xhigh')", target.read_text())
                else:
                    self.assertEqual(target.read_text(), "template for desired lean\n"
                                     if replaced and case not in ("keep", "on-demand") else previous)
                if case != "fresh":
                    self.assertEqual(target.stat().st_mode & 0o777, 0o640)
                if case == "same":
                    self.assertEqual(target.stat().st_mtime, 1_700_000_000)
                if case == "aged":
                    self.assertGreaterEqual(target.stat().st_mtime_ns, (home / "started").stat().st_mtime_ns)
                if case.startswith("wait-"):
                    self.assertIn("27B", output)
                    self.assertNotIn("config", (home / "events").read_text())
                    waiting, = (cfg / "pending").iterdir()
                    self.assertEqual(waiting.read_text(), "waiting\n")
                if case == "symlink":
                    self.assertTrue(target.is_symlink())
                if case == "hardlink":
                    self.assertTrue(target.samefile(home / "independent"))
                if case == "pending":
                    self.assertIn("pending", (home / "events").read_text())
                if case in ("rename-fails", "term-before", "term-after"):
                    self.assertIn("moving", (home / "events").read_text())
                    if not replaced:
                        self.assertEqual(target.stat().st_mtime, 1_700_000_000)
            self.assertFalse(list(cfg.glob(".install-template.*")), output)
            self.assertFalse(list(home.glob(".alzeo-unit.*")), output)

    def test_only_a_complete_repair_removes_an_interrupted_publication_marker(self):
        for lane in ("27b", "flash"):
            for case in ("success", "same-command", "on-demand", "keep", "install-fails", "pending"):
                with self.subTest(lane=lane, case=case):
                    self.exercise(lane, case, interrupted=True)
        self.exercise("27b", "success", foreground=True, interrupted=True)

    def test_committed_switch_wins_even_if_the_installer_renders_later(self):
        for lane, foreground in (("27b", False), ("flash", False), ("27b", True)):
            for case in ("switch-before", "switch-after", "edited"):
                with self.subTest(lane=lane, foreground=foreground, case=case):
                    self.exercise(lane, case, foreground)

    def test_service_publication_and_start_are_exclusive_through_daemon_reload(self):
        for lane in ("27b", "flash"):
            for case in ("starting", "reload", "reload-fails"):
                with self.subTest(lane=lane, case=case):
                    self.exercise(lane, case)
        block = section('unit_put_locked "$TMP_UNIT"', 'sudo systemctl daemon-reload')
        self.assertNotIn("unit_pending_unlock", block)

    def test_failures_and_pending_updates_keep_the_installed_template(self):
        for lane, foreground in (("27b", False), ("flash", False), ("27b", True)):
            cases = ["patch-fails", "step-7", "symlink", "hardlink", "empty", "damaged"]
            if lane == "27b":
                cases.append("configs-fail")
            if not foreground:
                cases.extend(["install-fails", "pending", "rename-fails", "term-before", "term-after", "no-old", "external"])
            for case in cases:
                with self.subTest(lane=lane, foreground=foreground, case=case):
                    self.exercise(lane, case, foreground)

    def test_same_command_clears_an_older_wait_only_after_template_success(self):
        for lane in ("27b", "flash"):
            for case in ("rename-fails", "term-before", "term-after", "same-command"):
                with self.subTest(lane=lane, case=case):
                    self.exercise(lane, case, waiting=True)

    def test_a_late_error_keeps_a_fully_written_pair(self):
        for lane in ("27b", "flash"):
            with self.subTest(lane=lane):
                self.exercise(lane, "late")

    def test_a_short_unit_write_cannot_truncate_the_installed_command(self):
        self.exercise("27b", "partial")

    def test_foreground_refuses_to_change_the_service_template_while_an_update_waits(self):
        for marker in ("", ".base", ".needs"):
            with self.subTest(marker=marker):
                self.exercise("27b", "wait-" + marker, foreground=True)

    def test_new_template_is_dated_when_published_not_when_rendered(self):
        for lane, foreground in (("27b", False), ("flash", False), ("27b", True)):
            with self.subTest(lane=lane, foreground=foreground):
                self.exercise(lane, "aged", foreground)

    def test_only_the_selected_checkpoint_gets_a_new_template(self):
        for lane, foreground in (("27b", False), ("flash", False), ("27b", True)):
            for case in ("success", "same", "same-command", "fresh", "keep", "on-demand", "real"):
                with self.subTest(lane=lane, foreground=foreground, case=case):
                    self.exercise(lane, case, foreground)


if __name__ == "__main__":
    unittest.main()

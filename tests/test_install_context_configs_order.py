#!/usr/bin/env python3
"""The configs of a context mode are written right before the unit that reads them.

A 27B unit on checkpoint configs of the other mode crashes at load: a 1m unit asks for
a window a native config no longer derives, and a native server crashes on a YaRN-
patched config (measured 2026-09-11). install.sh patched or restored those configs at
step 6 and wrote the unit at step 8, so any failure in between (the opencode download of
step 7, a sudo that could not ask any more at step 8) left the installed unit of the old
mode on configs of the new one, to crash the next time systemd started it (found in
review, 2026-09-24). The patch now runs in one function, called at step 8 immediately
before the unit is installed, or at the end of step 7 on --no-service, which writes none.

install.sh cannot run to its step 8 here, so this reads its order of execution: where the
patch tool is called, and where the function that calls it runs.
"""
import pathlib
import re
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "install.sh").read_text()
FUNC_START = TEXT.index("apply_context_configs(){")
FUNC_END = TEXT.index("\n}\n", FUNC_START)
STEP7 = TEXT.index('step "7/10')



class TheConfigsMoveWithTheUnit(unittest.TestCase):
    def test_the_patch_tool_is_only_called_from_the_function(self):
        for m in re.finditer(r"patch-yarn\.py", TEXT):
            line_start = TEXT.rfind("\n", 0, m.start()) + 1
            if TEXT[line_start:m.start()].lstrip().startswith("#"):
                continue
            self.assertTrue(FUNC_START < m.start() < FUNC_END,
                            f"patch-yarn.py runs outside apply_context_configs, line "
                            f"{TEXT.count(chr(10), 0, m.start()) + 1}")

    def test_patch_and_restore_require_the_original_generation_and_hold_the_lock(self):
        # Run both actual call sites. All engine and privileged actions are stubs.
        for no_service in (0, 1):
            if no_service:
                end = TEXT.index("Prepared (no systemd")
                begin = TEXT.rindex('if [ "$NO_SERVICE" -eq 1 ]; then', 0, end)
                body = TEXT[begin:TEXT.rindex("  printf ", begin, end)] + "fi\n"
            else:
                begin = TEXT.index('render_tpl "$UNIT_TPL" > "$TMP_UNIT"')
                body = TEXT[begin:TEXT.index('[ "$UNIT_PUT" != deps ]', begin)]
                body = body.replace("/etc/systemd/system/$UNIT_NAME", "$PWD/$UNIT_NAME")
                # The unit write now holds the lock through boot selection. Take
                # its actual secondary release path, checking both sides of it.
                secondary = TEXT.index('if [ -n "$SECONDARY" ]; then', TEXT.index('sudo systemctl daemon-reload', begin))
                release = TEXT[secondary:TEXT.index("  # Installed, not enabled", secondary)]
                body += 'check_lock\nSECONDARY=flash\n' + release + "fi\n"
            script = r"""
set -euo pipefail
CONFIG_DIR=$PWD/cfg; LANES_UNIT_DIR=$PWD; UNIT_NAME=qwen38-sglang.service
SGL_UNIT_PATH=$PWD/$UNIT_NAME; TMP_UNIT=$PWD/render; UNIT_TPL=stub
LANE=27b; KEEP_MODEL_VERBATIM=0; UNITS_ONLY=0; MODEL_CHOICE=stock
MODEL_REPO=target; MODEL_REV=mock; DRAFT2_REPO=draft; DRAFT2_REV=mock; HF_CACHE=$PWD
. "$REPO_DIR/lanes/lanes.sh"
render_tpl(){ echo changed; }
die(){ exit 88; }
check_lock(){ if ( unit_pending_lock ) 2>/dev/null; then exit 90; fi; }
unit_pair_start_safe(){ check_lock; unit_pair_held "$1" && [ -d "$CONFIG_DIR/.start-$1/applying" ]; }
python3(){ echo "$*" >> calls; check_lock; }
sudo(){ check_lock; case $1 in install|cmp|cat|mktemp|mv|rm|touch) "$@";; *) exit 85;; esac; }
echo original > "$SGL_UNIT_PATH"
unit_render_begin "$CONFIG_DIR/switch-generation"
unit_render_begin "$SGL_UNIT_PATH"
if [ "$CONFLICT" = 1 ]; then echo switched > "$SGL_UNIT_PATH"; fi
""" + TEXT[FUNC_START:FUNC_END + 3] + body + "unit_pending_lock\n"
            for mode in ("native", "1m"):
                for conflict in (0, 1):
                    with self.subTest(no_service=no_service, mode=mode, conflict=conflict), tempfile.TemporaryDirectory() as d:
                        result = subprocess.run(["bash", "-c", script], cwd=d, capture_output=True, timeout=10,
                                                text=True, env=dict(HOME=d, PATH="/usr/bin:/bin", REPO_DIR=str(REPO),
                                                                    NO_SERVICE=str(no_service), CONTEXT_MODE=mode,
                                                                    CONFLICT=str(conflict)))
                        calls = pathlib.Path(d, "calls")
                        unit = pathlib.Path(d, "qwen38-sglang.service")
                        if conflict:
                            self.assertFalse(calls.exists(), "stale render touched a checkpoint")
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn("changed since rendering", result.stderr)
                            self.assertEqual(unit.read_text(), "switched\n")
                        else:
                            self.assertEqual(result.returncode, 0, result.stderr)
                            self.assertEqual(len(calls.read_text().splitlines()), 2)
                            self.assertEqual(calls.read_text().count("--restore"), 2 if mode == "native" else 0)
                            self.assertEqual(unit.read_text(), "original\n" if no_service else "changed\n")

    def test_it_runs_after_step_7_and_right_before_the_unit(self):
        calls = [m.start() for m in re.finditer(r"(?m)^\s*apply_context_configs\b(?!\(\))", TEXT)]
        self.assertEqual(len(calls), 2, "expected one call for --no-service and one at step 8")
        for pos in calls:
            self.assertGreater(pos, STEP7, "the configs are written before step 7 can fail")
        no_service, step8 = calls
        exit_pos = TEXT.index("exit 0", no_service)
        block = TEXT[TEXT.rfind('if [ "$NO_SERVICE" -eq 1 ]; then', 0, no_service):exit_pos]
        self.assertIn("Prepared (no systemd", block, "the first call is not the --no-service exit")
        # A live 27B update now waits for the pending decision and the start
        # lock. Other installs only have the closing 'fi' before the unit.
        self.assertTrue(TEXT[:step8].rstrip().endswith("if (( ! unit_install_context )); then"))
        after = [ln.strip() for ln in TEXT[step8:].splitlines()[1:] if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertEqual(after[0], "fi")
        self.assertTrue(after[1].startswith('unit_put_locked "$TMP_UNIT"'))
        lanes = (REPO / "lanes/lanes.sh").read_text()
        publish = lanes.split("unit_install_template(){", 1)[1].split("\n}", 1)[0]
        self.assertLess(publish.index("unit_pair_mark "), publish.index("apply_context_configs "))
        self.assertLess(publish.index("apply_context_configs "), publish.index("template_put "))
        write = lanes.split("unit_put_file(){", 1)[1].split("\n}", 1)[0]
        self.assertLess(write.index("unit_install_template publish"), write.index("sudo mv -fT"))


if __name__ == "__main__":
    unittest.main(verbosity=2)

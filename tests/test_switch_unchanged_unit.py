#!/usr/bin/env python3
"""A switch to what a 27B unit or the flash launch script already loads rewrites nothing.

Rewritten, the file got a new date, which reads as an update the serving engine has not taken:
the cockpit then offered a restart of 8 to 13 minutes for nothing (found in review, 2026-10-17).
Kolibri, Nemotron and the image lane already compared before rewriting; the 27B unit and the
flash launch script now do too. The switch's own lines run here with sudo and install recorded.
"""
import pathlib
import re
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "switch-model.sh").read_text()


def block(first):
    """The lines from `first` to the fi at its own indent."""
    start = TEXT.index(first)
    indent = first[:len(first) - len(first.lstrip())]
    return TEXT[start:TEXT.index(f"\n{indent}fi\n", start) + len(indent) + 4]


UNIT_27B = block('  if cmp -s "$STAGE_UNIT" "$TARGET_UNIT"; then')
FLASH = block('  if cmp -s "$TMP_UNIT" "$FLASH_LAUNCH"; then')


def run(snippet, staged, installed, pending=False, lose_copy=False):
    d = pathlib.Path(tempfile.mkdtemp(prefix="sw-same-"))
    (d / "staged").write_text(staged)
    (d / "qwen38-sglang.service").write_text(installed)
    (d / "launch-flash.sh").write_text(installed)
    (d / "launch-flash.sh").chmod(0o755)
    cfg = d / "cfg" / "pending"
    cfg.mkdir(parents=True)
    if pending:
        (cfg / "qwen38-sglang.service").write_text("waiting\n")
        (cfg / "launch-flash.sh").write_text("waiting\n")
    script = ("set -euo pipefail\n"
              f'CONFIG_DIR="{d}/cfg"; LANES_UNIT_DIR="{d}"\n. "{REPO}/lanes/lanes.sh"\nunit_pending_lock\n'
              f'log="{d}/calls"; lost={int(lose_copy)}\n'
              'sudo(){ echo "sudo $*" >> "$log"; test "$1" = install; shift; install "$@"; }\n'
              'install(){ echo "install $*" >> "$log"; [ "$lost" -eq 1 ] || cp "$3" "$4"; }\n'
              f'unit_pending_clear(){{ echo "clear $*" >> "$log"; }}\n'
              f'CHOICE=stock; STAGE_UNIT="{d}/staged"; TARGET_UNIT="{d}/qwen38-sglang.service"; '
              f'TARGET_UNIT_NAME=qwen38-sglang.service; FLASH_UNIT="{d}/qwen38-flash.service"; '
              f'TMP_UNIT="{d}/staged"; FLASH_LAUNCH="{d}/launch-flash.sh"\n' + snippet +
              "unit_rewrite_verify\nunit_rewrite_commit\necho REACHED\n")
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    calls = (d / "calls").read_text() if (d / "calls").exists() else ""
    return r.stdout + r.stderr, calls


class ASwitchToWhatIsInstalledRewritesNothing(unittest.TestCase):
    def test_download_cannot_make_an_older_selection_replace_a_newer_wait(self):
        begin = TEXT.index('unit_render_begin "$INVOCATION" || exit 1')
        cache = TEXT.index('unit_hf_cache "$_inv"', begin)
        fetched = TEXT.index('fetched "$TARGET_REPO', cache)
        check = TEXT.index('unit_render_check "$INVOCATION" || exit 1', fetched)
        patch = TEXT.index('patch_served_checkpoint "$TARGET_LANE"', check)
        for stage, dest in (("STAGE_UNIT", "TARGET_UNIT"), ("TMP_UNIT", "FLASH_LAUNCH")):
            with self.subTest(dest=dest):
                final = TEXT.index(f'unit_render_check "${dest}" || exit 1', patch)
                self.assertLess(final, TEXT.index(f'if cmp -s "${stage}" "${dest}"; then', patch))

    def test_a_successful_status_without_a_copy_preserves_both_waits(self):
        for choice, snippet in (("unit", UNIT_27B), ("launcher", FLASH)):
            with self.subTest(choice=choice):
                out, calls = run(snippet, "new\n", "current\n", pending=True, lose_copy=True)
                self.assertIn("install -m ", calls, out)
                self.assertNotIn("clear ", calls, out)
                self.assertNotIn("REACHED", out)
                self.assertIn("ERROR:", out)

    def test_the_27b_unit_unchanged_keeps_its_date(self):
        out, calls = run(UNIT_27B, "ExecStart=x --revision a\n", "ExecStart=x --revision a\n")
        self.assertEqual(calls, "", out)
        self.assertIn("unit unchanged: it already loads stock", out)
        self.assertIn("REACHED", out)

    def test_the_27b_unit_changed_is_installed(self):
        out, calls = run(UNIT_27B, "ExecStart=x --revision b\n", "ExecStart=x --revision a\n")
        self.assertIn("sudo install -m 644", calls, out)
        self.assertIn("REACHED", out)

    def test_a_changed_unit_clears_the_wait_the_switch_makes_stale(self):
        # an update rendered against the unit before this switch is caduque now (review of v1.52.0, 2026-11-19)
        out, calls = run(UNIT_27B, "ExecStart=x --revision b\n", "ExecStart=x --revision a\n", pending=True)
        self.assertIn("clear ", calls, out)
        self.assertIn("was dropped", out)

    def test_an_unchanged_unit_keeps_its_wait(self):
        out, calls = run(UNIT_27B, "ExecStart=x --revision a\n", "ExecStart=x --revision a\n", pending=True)
        self.assertNotIn("clear ", calls, out)
        self.assertIn("REACHED", out)

    def test_the_flash_launcher_unchanged_keeps_its_date(self):
        out, calls = run(FLASH, "docker run x\n", "docker run x\n")
        self.assertEqual(calls, "", out)
        self.assertIn("launch script unchanged", out)

    def test_the_flash_launcher_changed_is_installed(self):
        out, calls = run(FLASH, "docker run y\n", "docker run x\n")
        self.assertIn("install -m 755", calls, out)

    def test_a_changed_launcher_clears_the_wait_the_switch_makes_stale(self):
        out, calls = run(FLASH, "docker run y\n", "docker run x\n", pending=True)
        self.assertIn("clear ", calls, out)
        self.assertIn("was dropped", out)



LANE_BLOCKS = {
    "flash-local": ('    if ! cmp -s "$FLL_STAGE" "$FLASH_LOCAL_UNIT"; then',
                    {"FLL_STAGE": "staged", "FLASH_LOCAL_UNIT": "installed",
                     "FLASH_LOCAL_UNIT_NAME": "qwen38-flash-local.service"}),
    "flash-unsloth": ('    if ! cmp -s "$FLU_STAGE" "$FLASH_UNSLOTH_UNIT"; then',
                      {"FLU_STAGE": "staged", "FLASH_UNSLOTH_UNIT": "installed",
                       "FLASH_UNSLOTH_UNIT_NAME": "qwen38-flash-unsloth.service"}),
    "ornith-122b": ('  if ! cmp -s "$ORN_STAGE" "$ORNITH_122B_UNIT"; then',
                   {"ORN_STAGE": "staged", "ORNITH_122B_UNIT": "installed",
                    "ORNITH_122B_UNIT_NAME": "qwen38-ornith-122b.service"}),
    "transcribe": ('  if ! cmp -s "$TRANSCRIBE_STAGE" "$TRANSCRIBE_UNIT"; then',
                   {"TRANSCRIBE_STAGE": "staged", "TRANSCRIBE_UNIT": "installed",
                    "TRANSCRIBE_UNIT_NAME": "qwen38-transcribe.service"}),
    "lfm25": ('  if ! cmp -s "$LFM25_STAGE" "$LFM25_UNIT"; then',
              {"LFM25_STAGE": "staged", "LFM25_UNIT": "installed",
               "LFM25_UNIT_NAME": "qwen38-lfm25.service"}),
    "lfm3": ('  if ! cmp -s "$LFM3_STAGE" "$LFM3_UNIT"; then',
             {"LFM3_STAGE": "staged", "LFM3_UNIT": "installed",
              "LFM3_UNIT_NAME": "qwen38-lfm3.service"}),
    # the DeepSeek V4.1 Flash 1214 lane's switch (v1.69.0, its else branch found missing in review, 2026-12-17)
    "deepseek-v41": ('    if ! cmp -s "$DSV_STAGE" "$DEEPSEEK_V41_UNIT"; then',
                     {"DSV_STAGE": "staged", "DEEPSEEK_V41_UNIT": "installed",
                      "DEEPSEEK_V41_UNIT_NAME": "qwen38-deepseek-v41.service"}),
}


def run_lane(snippet, vars_, staged, installed, pending):
    d = pathlib.Path(tempfile.mkdtemp(prefix="sw-lane-same-"))
    (d / "staged").write_text(staged)
    (d / "installed").write_text(installed)
    cfg = d / "cfg" / "pending"
    cfg.mkdir(parents=True)
    if pending:
        for name in {v for v in vars_.values() if v.endswith(".service")}:
            (cfg / name).write_text("waiting\n")
    assigns = "; ".join(f'{k}="{d}/{v}"' if v in ("staged", "installed") else f'{k}="{v}"'
                        for k, v in vars_.items())
    script = ("set -euo pipefail\n"
              f'log="{d}/calls"; sudo(){{ echo "sudo $*" >> "$log"; test "$1" = install; cp "$4" "$5"; }}\n'
              'unit_pending_clear(){ echo "clear $*" >> "$log"; }\n'
              f'CONFIG_DIR="{d}/cfg"; {assigns}\n' + snippet + "echo REACHED\n")
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
    calls = (d / "calls").read_text() if (d / "calls").exists() else ""
    return r.stdout + r.stderr, calls


class TheSideLaneSwitchesClearAWaitTheirRenderedUnitMatches(unittest.TestCase):
    """Blind review of v1.53.1 (2026-11-19, GLM 5.3), latent defect (h): the transcribe, lfm25 and
    lfm3 switches had no else branch like Kolibri's and Nemotron's. When the unit they render
    equals the one in place (a pin moved back between two versions before the Load), a wait for
    the lane was not cleared, and the lane's card kept saying an update waited for its Load
    until the next ./install.sh."""

    def test_each_side_lane_clears_the_wait_when_the_rendered_unit_is_the_one_in_place(self):
        for lane, (first, vars_) in LANE_BLOCKS.items():
            with self.subTest(lane=lane):
                out, calls = run_lane(block(first), vars_, "unit text\n", "unit text\n", pending=True)
                self.assertIn("clear ", calls, out)
                self.assertIn("REACHED", out)

    def test_each_side_lane_installs_and_clears_when_the_rendered_unit_differs(self):
        for lane, (first, vars_) in LANE_BLOCKS.items():
            with self.subTest(lane=lane):
                out, calls = run_lane(block(first), vars_, "new text\n", "unit text\n", pending=True)
                self.assertIn("sudo install -m 644", calls, out)
                self.assertIn("clear ", calls, out)
                self.assertIn("REACHED", out)


class StagedSwitches(unittest.TestCase):
    """Rebuilding a unit after a download must not consume a newer choice."""

    def test_select_download_recheck_render_verify_and_install_order(self):
        names = {
            "FLASH_LOCAL", "FLASH_UNSLOTH", "ORNITH_122B", "TRANSCRIBE", "LFM25",
            "LFM3", "INKLING", "MUSE_GLIMMER", "QWEN4_35B", "TF", "DEEPSEEK_V41",
        }
        selected = re.findall(r'unit_stage_select "\$(\w+)_UNIT"', TEXT)
        self.assertCountEqual(selected, names)
        for name in names:
            with self.subTest(name=name):
                unit = f'"${name}_UNIT"'
                start = TEXT.index(f'unit_stage_select {unit}')
                fetched = TEXT.index('fetched "', start)
                ready = TEXT.index(f'unit_stage_check {unit} || exit 1', start)
                stage = TEXT.index(' --stage "', ready)
                staged = TEXT[stage:].split('"', 2)[1]
                check = TEXT.index(f'unit_stage_check {unit} "{staged}" || exit 1', start)
                put = TEXT.index('sudo install -m 644', start)
                verify = TEXT.index(f'cmp -s "{staged}" {unit} ||', start)
                clear = TEXT.index(f'unit_pending_clear {unit}', start)
                positions = [fetched, ready, stage, check, put, verify, clear]
                self.assertEqual(positions, sorted(positions))
                self.assertNotIn("unit_stage_select ", TEXT[fetched:clear])

    def test_templates_and_read_only_fetch(self):
        script = r'''
set -euo pipefail
CONFIG_DIR="$HOME/a folder"; LANES_UNIT_DIR=$HOME
. "$1/lanes/lanes.sh"
unit="$HOME/test.service"
mkdir -p "$CONFIG_DIR/pending"
printf 'original\n' > "$unit"
printf 'broken\n' > "$CONFIG_DIR/pending/test.service"
FETCH_ONLY=1
unit_stage_select "$unit"
[ -s "$CONFIG_DIR/pending/test.service" ]
FETCH_ONLY=0
if unit_stage_select "$unit"; then exit 31; fi
rm "$CONFIG_DIR/pending/test.service"
unit_stage_select "$unit"
unit_pending_lock
unit_stage_check "$unit"
for f in "$1"/systemd/qwen38-{flash-local,flash-unsloth,ornith-122b,transcribe,lfm25,lfm3,inkling,muse-glimmer,qwen4-35b,qwen4-35b-fp8,cyber-frost-35b,deepseek-v41}.service.template; do
  unit_stage_check "$unit" "$f"
done
ln -s "$f" "$HOME/link"
if unit_stage_check "$unit" "$HOME/link"; then exit 32; fi
if unit_stage_check "$unit" "$HOME/missing"; then exit 33; fi
cp "$unit" "$HOME/other.service"
if unit_stage_check "$HOME/other.service" "$f"; then exit 34; fi
echo changed >> "$unit"
if unit_stage_check "$unit" "$f"; then exit 35; fi
'''
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(["bash", "-c", script, "--", str(REPO)],
                                    cwd=home, capture_output=True, timeout=30, text=True,
                                    env={"HOME": home, "PATH": "/usr/bin:/bin"})
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)

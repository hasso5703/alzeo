"""Muse switch publication using local files and a mock stage. No services."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SWITCH = (ROOT / "switch-model.sh").read_text()
UNIT = "qwen38-muse-glimmer.service"
OLD = b"[Service]\nExecStart=/bin/test old\n"
NEW = b"[Service]\nExecStart=/bin/test new\n"


def block(a, b):
    i = SWITCH.index(a)
    return SWITCH[i:SWITCH.index(b, i)]


class MuseSwitch(unittest.TestCase):
    def exercise(self, change="", proof=True, candidate=NEW, same=False):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            pending = home / "pending" / UNIT
            pending.parent.mkdir()
            pending.write_bytes(candidate)
            unit = home / UNIT
            unit.write_bytes(OLD)
            base = pending.with_suffix(".service.base")
            if proof:
                base.write_text(hashlib.sha256(OLD).hexdigest() + "\n")
            repo = home / "repo"
            (repo / "lanes").mkdir(parents=True)
            installer = repo / "lanes/install-muse-glimmer.sh"
            installer.write_text('set -eu\n[ "$4" = --stage ]\ncp "$HOME/render" "$5"\n'
                                 'case "$CHANGE" in\n'
                                 '  damaged) echo "[Service]" > "$5" ;;\n'
                                 '  rendering) echo "# updated" >> "$HOME/pending/qwen38-muse-glimmer.service" ;;\n'
                                 'esac\n')
            stage = home / "stage"
            if change == "stage-link":
                stage.symlink_to(pending)
            if change == "stage-hardlink":
                stage.hardlink_to(pending)
            if change == "stage-leftover":
                stage.write_bytes(OLD)
                installer.write_text("exit 0\n")
            (home / "render").write_bytes(OLD if same else NEW)
            body = r'''
set -euo pipefail
CONFIG_DIR=$HOME; LANES_UNIT_DIR=$HOME; FETCH_ONLY=0
. "$SOURCE/lanes/lanes.sh"
unit_render_begin "$CONFIG_DIR/switch-generation"
MUSE_GLIMMER_UNIT_NAME=qwen38-muse-glimmer.service
MUSE_GLIMMER_UNIT="$HOME/$MUSE_GLIMMER_UNIT_NAME"
MUSE_GLIMMER_STAGE="$HOME/stage"
MUSE_PROFILE=(--profile 256k compact)
HF_CACHE="$HOME/hf"; CHOICE=muse-glimmer
MUSE_REPO=model; MUSE_REV=123; MUSE_DRAFT_REPO=draft; MUSE_DRAFT_REV=123
die(){ echo "$*" >&2; exit 1; }
sudo(){
  [ "$1" = install ] || exit 81
  echo install >> "$HOME/calls"
  if [ "$CHANGE" != lost-copy ]; then cp "$4" "$5"; fi
}
'''
            body += block('fetched(){', 'boot_only_end(){')
            marker = "pulls it, then switch again"
            selection = SWITCH.rindex(marker, 0, SWITCH.index('  MUSE_TOKEN_ARGS=()'))
            body += SWITCH[SWITCH.index("\n", selection):SWITCH.index('  MUSE_TOKEN_ARGS=()')]
            body += r'''
case "$CHANGE" in
  installed) echo "# switched" >> "$MUSE_GLIMMER_UNIT" ;;
  pending) echo "# updated" >> "$CONFIG_DIR/pending/$MUSE_GLIMMER_UNIT_NAME" ;;
esac
'''
            body += block('  fetched "$MUSE_REPO', "  # The checkpoint is the operator")
            result = subprocess.run(["bash", "-c", body], timeout=10, text=True, capture_output=True,
                                    cwd=home, env=dict(HOME=folder, SOURCE=str(ROOT), REPO_DIR=str(repo),
                                                       PATH="/usr/bin:/bin", CHANGE=change))
            if change or not proof or candidate != NEW:
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("ERROR:" if change not in ("installed", "pending", "rendering") else "changed during",
                              result.stderr)
                self.assertEqual(unit.read_bytes(), OLD + (b"# switched\n" if change == "installed" else b""))
                self.assertEqual(pending.read_bytes(),
                                 candidate + (b"# updated\n" if change in ("pending", "rendering") else b""))
                self.assertEqual(base.exists(), proof)
                self.assertEqual((home / "calls").exists(), change == "lost-copy")
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(unit.read_bytes(), OLD if same else NEW)
                self.assertFalse(base.exists() or pending.exists())
                self.assertEqual((home / "calls").exists(), not same)

    def test_wait_requires_a_valid_proof_and_a_complete_unit(self):
        self.exercise(proof=False)
        self.exercise(candidate=b"[Service]\n")

    def test_concurrent_switch_and_replaced_wait(self):
        for change in ("installed", "pending", "rendering"):
            with self.subTest(change=change):
                self.exercise(change)

    def test_failed_copy_cannot_clear_a_wait(self):
        self.exercise("lost-copy")

    def test_render_cannot_write_through_a_link_or_reuse_a_leftover(self):
        for change in ("stage-link", "stage-hardlink", "stage-leftover"):
            with self.subTest(change=change):
                self.exercise(change, same=True)

    def test_incomplete_render_cannot_replace_the_installed_unit(self):
        self.exercise("damaged")

    def test_valid_wait_is_cleared_after_replacement_or_identical_render(self):
        self.exercise()
        self.exercise(same=True)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""uninstall.sh knows ~/.local/state/qwen38 (v1.71.0): what the lanes' heads note of their starts (lanes/lane-head.sh, the
start guard's refusals), a few bytes per lane written since v1.70.2. The inventory did not name the folder and it stayed
after the config was removed (found in review of v1.70.2). The two blocks run here as uninstall.sh has them."""
import pathlib
import shutil
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "uninstall.sh").read_text(encoding="utf-8")


def block(start, end):
    i = TEXT.index(start)
    return TEXT[i:TEXT.index(end, i) + len(end)]


class TheStateOfTheLanesHeads(unittest.TestCase):
    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="uninst-state-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.state = self.home / ".local" / "state" / "qwen38"
        note = self.state / "lanes" / "qwen38-mistral-5-nano.service" / "quick"
        note.parent.mkdir(parents=True)
        note.write_text("1")
        (self.home / ".local" / "state" / "other").mkdir()

    def bash(self, code):
        r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + code], capture_output=True, text=True, timeout=30,
                           env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_the_folder_is_where_the_head_and_the_guard_write(self):
        self.assertIn('LANE_STATE_DIR="$HOME/.local/state/qwen38"', TEXT)
        for f in ("lane-head.sh", "engine-preflight.sh"):
            self.assertIn("/.local/state/qwen38/lanes}/", (REPO / "lanes" / f).read_text(encoding="utf-8"), f)

    def test_the_inventory_names_it_while_it_is_there(self):
        code = 'dir_size(){ echo 4K; }\nLANE_STATE_DIR="$HOME/.local/state/qwen38"\n' + block('[ -d "$LANE_STATE_DIR" ]', "\n")
        self.assertEqual(self.bash(code), f"  state     {self.state} (4K): what the lanes' starts left written, to stop one that "
                                          "cannot succeed\n")
        shutil.rmtree(self.state)
        self.assertEqual(self.bash(code + "true\n"), "")

    def test_it_goes_with_the_config_and_nothing_else_does(self):
        cfg = self.home / ".config" / "qwen38"
        cfg.mkdir(parents=True)
        code = (f'CONFIG_DIR="{cfg}"; LANE_STATE_DIR="$HOME/.local/state/qwen38"\n'
                + block('  case "$CONFIG_DIR" in */.config/qwen38) ;;', '\n  fi\n'))
        self.assertEqual(self.bash(code), "config removed.\n")
        self.assertFalse(cfg.exists())
        self.assertFalse(self.state.exists())
        self.assertTrue((self.home / ".local" / "state" / "other").is_dir())


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The end of an install gives a sign-in code of eight digits with the cockpit's address (accessibility, 2026-12-07): a person who
reads the cockpit with a screen reader typed it in place of the key, 48 characters, copied from a terminal."""
import os
import pathlib
import subprocess
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
INSTALL = (REPO / "install.sh").read_text()


class TheEndOfAnInstallGivesACode(unittest.TestCase):
    def test_the_lines_print_a_code_kept_hashed_for_the_cockpit(self):
        at = INSTALL.index("# a code to type, eight digits, in place of the key to copy (accessibility, 2026-12-07)")
        lines = INSTALL[at:INSTALL.index("      echo\n", at)]
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(["bash", "-c", f'set -euo pipefail\nCONFIG_DIR="{d}"; REPO_DIR="{REPO}"\n{lines}'],
                               capture_output=True, text=True, timeout=30, env={**os.environ, "HOME": d})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex(r.stdout, r"log in with the API key in .*/api-key, or with a sign-in code of eight digits:\n"
                                       r"      Sign-in code for the cockpit: \d{4} \d{4}\n")
            self.assertTrue((pathlib.Path(d) / "cockpit-codes").exists())

    def test_the_command_on_the_box_runs_by_its_path(self):
        # in the folder of its role, as every script since the repository's layout of v1.64.2: run by its path, from
        # anywhere, as the sign-in page and Settings name it
        script = REPO / "dashboard" / "cockpit-code.py"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(script.read_text().splitlines()[0], "#!/usr/bin/env python3")
        self.assertFalse((REPO / "cockpit-code.sh").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)

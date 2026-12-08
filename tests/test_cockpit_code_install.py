#!/usr/bin/env python3
"""The end of an install gives a sign-in code of eight digits with the cockpit's address (accessibility, 2026-12-07): a person who
reads the cockpit with a screen reader typed it in place of the key, 48 characters, copied from a terminal. At the end of every run
that installed the cockpit: a run that did not start the text lane, a new 128 GB box's among them (it serves its Qwen4 lane),
ended without them (found by the proof of v1.64.3 on the reference box, which serves that lane)."""
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_install_cockpit import function_of  # noqa: E402
from test_update_no_boot_lane import Update  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
INSTALL = (REPO / "install.sh").read_text()
BLURB = ("    Start, stop and switch the served model, watch every live request,\n"
         "    read the engine logs, run the benchmarks and drive an agent, from\n"
         "    that page. Nothing else needs installing or starting by hand.\n")
A_CODE = (r"    log in with the API key in .*/api-key, or with a sign-in code of eight digits:\n"
          r"      Sign-in code for the cockpit: \d{4} \d{4}\n")


class TheEndOfAnInstallGivesACode(unittest.TestCase):
    def test_the_lines_print_a_code_kept_hashed_for_the_cockpit(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + function_of(INSTALL, "open_the_cockpit")
                                + f'CONFIG_DIR="{d}"; REPO_DIR="{REPO}"; COCKPIT_URL=http://100.64.0.7:30090\nopen_the_cockpit\n'],
                               capture_output=True, text=True, timeout=30, env={**os.environ, "HOME": d})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertRegex(r.stdout, A_CODE)
            self.assertTrue((pathlib.Path(d) / "cockpit-codes").exists())

    def test_at_the_end_of_a_run_that_did_not_start_the_text_lane(self):
        u = Update(cockpit_bind="100.64.0.7")
        self.assertTrue(u.ended_beside, u.out[-3000:])
        end = u.out[u.out.index("Done: the text lane is up to date"):]
        self.assertIn("OPEN THE COCKPIT:  http://100.64.0.7:30090", end)
        self.assertRegex(end, r"    on this box's own screen: http://localhost:30090\n\n" + re.escape(BLURB) + r"\n" + A_CODE)
        self.assertTrue((u.cfg / "cockpit-codes").exists())
        # the address is this run's own: a cockpit that did not install gives none
        self.assertIn('  COCKPIT_URL=""\n  if [ "$COCKPIT" -eq 1 ] && [ -x "$REPO_DIR/dashboard/install-dashboard.sh" ]; then\n',
                      INSTALL)

    def test_at_the_end_of_a_run_that_started_it(self):
        # last, after a first load of Bolt or Qwen4 (test_spark_64, test_install_new_box_qwen4), and once on each path
        self.assertIn("    open_the_cockpit\n    record_install full\n    star_line\n", INSTALL)
        self.assertEqual(INSTALL.count("open_the_cockpit\n"), 2)

    def test_the_address_is_read_once_the_agent_tab_is_installed(self):
        # install-agent.sh re-renders the cockpit's unit: read before it, on the path that leaves another lane serving,
        # the address could be one the cockpit no longer serves (second code review of v1.64.3); as at step 10
        for start in ('\n  COCKPIT_URL=""\n  if [ "$COCKPIT" -eq 1 ]', '\n    COCKPIT_URL=""\n    if [ "$COCKPIT" -eq 1 ]'):
            with self.subTest(start=start.strip()):
                at = INSTALL.index(start)
                self.assertEqual(INSTALL.count(start), 1)
                end = INSTALL.index("\n    else\n", at)
                block = INSTALL[at:end]
                self.assertLess(block.index('"$REPO_DIR/dashboard/install-agent.sh"'), block.index("cockpit_url_from_unit"))

    def test_a_refusal_of_the_script_is_said(self):
        # its refusal went to /dev/null: the end of an install named the script with no word of why it gave no code (fifth
        # code review of v1.64.3)
        with tempfile.TemporaryDirectory() as d:
            missing = pathlib.Path(d) / "none"
            r = subprocess.run(["bash", "-c", "set -euo pipefail\n" + function_of(INSTALL, "open_the_cockpit")
                                + f'CONFIG_DIR="{missing}"; REPO_DIR="{REPO}"; COCKPIT_URL=http://100.64.0.7:30090\n'
                                + "open_the_cockpit\n"],
                               capture_output=True, text=True, timeout=30, env={**os.environ, "HOME": d})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"      No cockpit folder at {missing}", r.stdout)
        self.assertIn("cockpit-code.py gives one, valid once for 10 minutes", r.stdout)

    def test_the_command_on_the_box_runs_by_its_path(self):
        # in the folder of its role, as every script since the repository's layout of v1.64.2: run by its path, from
        # anywhere, as the sign-in page and Settings name it
        script = REPO / "dashboard" / "cockpit-code.py"
        self.assertTrue(os.access(script, os.X_OK))
        self.assertEqual(script.read_text().splitlines()[0], "#!/usr/bin/env python3")
        self.assertFalse((REPO / "cockpit-code.sh").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)

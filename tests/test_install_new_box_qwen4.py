#!/usr/bin/env python3
"""A new 128 GB box serves the Qwen4 35B-A3B lane from its first install, where it served the 27B (v1.63.0,
2026-12-06): its whole lane installed, enabled at boot and started at the end of the run, opencode pointed at it, and the
27B lane's units put in place, built and fetched at its first Load. Only a new box: no API key yet, no installed.json, no
text lane's unit, no MODEL_CHOICE given, the Qwen4 lane not left out, a service the run may start. A 64 GB box keeps its
own default (Qwen4 was never measured on one), and a box installed before keeps its boot lane.
Each case runs install.sh itself up to step 1 (installer_wall) in a throwaway HOME, with the units of a directory the test
owns; the rest is read in install.sh's text, where the run starts the lane."""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import mkfile, where  # noqa: E402  (v1.64.2: each file in its role's folder)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import installer_wall as wall  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
TEXT = (REPO / "install.sh").read_text()
SAYS = "A new 128 GB DGX Spark: it serves the Qwen4 35B-A3B lane, installed whole and started at the end of this run;"
# the Qwen4 lane's wait for its first start, given to prove_text_lane wherever the run starts that lane
START = re.search(r"^QWEN4_START_MIN=\d+$", TEXT, re.M).group(0)


def run(*args, home=None, units=None, **env):
    fenv, _ = wall.fenced_env(home=home, **env)
    script = wall.walled(units=str(units or wall._tmp("units-")))
    r = subprocess.run([script, *args], capture_output=True, text=True, env=fenv, cwd=wall.cwd(), timeout=180)
    return r.returncode, r.stdout + r.stderr


class ANewBox(unittest.TestCase):
    def test_a_new_128_gb_box_serves_the_qwen4_lane(self):
        rc, out = run()
        self.assertIn(SAYS, out)
        self.assertIn("the 27B lane comes as its units, built and fetched at its first Load", out)
        self.assertIn(wall.WALL, out)

    def test_a_target_named_keeps_its_lane(self):
        rc, out = run(MODEL_CHOICE="stock")
        self.assertNotIn(SAYS, out)
        self.assertIn(wall.WALL, out)

    def test_the_qwen4_lane_left_out_keeps_the_27b(self):
        rc, out = run("--no-qwen4-35b")
        self.assertNotIn(SAYS, out)

    def test_a_64_gb_box_keeps_its_default(self):
        rc, out = run(QWEN38_MEMORY_CLASS="64")
        self.assertNotIn(SAYS, out)

    def test_a_box_installed_before_keeps_its_boot_lane(self):
        rc, out = run(home=wall.box_home(key_at="2026-11-01T10:00:00+01:00"))
        self.assertNotIn(SAYS, out)

    def test_a_run_that_starts_nothing_is_not_refused(self):
        # --with-qwen4-35b refuses --no-start: the new box's choice must not turn a --no-start first install into that
        # refusal, it keeps the old default instead
        rc, out = run("--no-start")
        self.assertNotIn(SAYS, out)
        self.assertNotIn("--with-qwen4-35b needs the full install", out)

    def test_a_box_with_a_text_lane_unit_is_not_new(self):
        units = wall._tmp("units-")
        (units / "qwen38-sglang.service").write_text("[Unit]\nDescription=27B\n")
        rc, out = run(units=units)
        self.assertNotIn(SAYS, out)


class AFirstInstallCutShortResumes(unittest.TestCase):
    """A first install cut before its end (its Qwen4 lane installed and not answering, a closed terminal) left the API key,
    the units and the lane enabled at boot, and no installed.json: the next run took the box for one installed before,
    kept the lane at boot and started nothing (review of v1.63.0 by Mistral Large 4). A mark written when a run takes the box
    for new, and taken away when a run ends whole, makes the next run a new box's again."""
    RESUMES = "A new 128 GB DGX Spark whose first install did not end: this run installs, starts and proves its Qwen4 35B-A3B"

    def cut_box(self, mark=True):
        home = pathlib.Path(wall.box_home(key_at=OLD_BOX))
        if mark:
            (home / ".config/qwen38/new-box-qwen4").write_text("")
        units = wall._tmp("units-")
        (units / "qwen38-qwen4-35b.service").write_text("[Unit]\nDescription=Qwen4\n")
        (units / "qwen38-sglang.service").write_text("[Unit]\nDescription=27B\n")
        return home, units

    def test_the_next_run_is_a_new_boxs_again(self):
        home, units = self.cut_box()
        rc, out = run(home=str(home), units=units, enabled=("qwen38-qwen4-35b.service",))
        self.assertIn(self.RESUMES, out)
        self.assertNotIn("The Qwen4 35B-A3B lane is this box's boot lane", out)

    def test_without_the_mark_it_is_a_box_installed_before(self):
        home, units = self.cut_box(mark=False)
        rc, out = run(home=str(home), units=units, enabled=("qwen38-qwen4-35b.service",))
        self.assertNotIn(self.RESUMES, out)
        self.assertIn("The Qwen4 35B-A3B lane is this box's boot lane", out)

    def test_a_box_that_ended_whole_or_serves_a_text_lane_is_not_resumed(self):
        home, units = self.cut_box()
        (home / ".config/qwen38/installed.json").write_text('{"path": "side-boot"}')
        rc, out = run(home=str(home), units=units, enabled=("qwen38-qwen4-35b.service",))
        self.assertNotIn(self.RESUMES, out)
        home, units = self.cut_box()
        rc, out = run(home=str(home), units=units, enabled=("qwen38-sglang.service",))
        self.assertNotIn(self.RESUMES, out)

    def test_the_mark_is_written_by_a_new_box_and_not_by_plan(self):
        home = pathlib.Path(wall.box_home())
        rc, out = run("--plan", home=str(home))
        self.assertIn(SAYS, out)
        self.assertFalse((home / ".config/qwen38/new-box-qwen4").exists(), "--plan changes nothing")
        home = pathlib.Path(wall.box_home())
        rc, out = run(home=str(home))
        self.assertTrue((home / ".config/qwen38/new-box-qwen4").exists())

    def test_a_run_that_ends_whole_takes_it_away(self):
        rec = TEXT[TEXT.index("record_install() {"):]
        rec = rec[:rec.index("\n}\n")]
        self.assertIn('rm -f "$CONFIG_DIR/new-box-qwen4"', rec)
        self.assertIn('NEW_BOX_MARK="$CONFIG_DIR/new-box-qwen4"', TEXT, "one file for the mark, read and taken away")


class TheRunStartsIt(unittest.TestCase):
    """Past step 1 the run cannot be walled, so the lines that start the lane are read where they are."""

    def block(self):
        m = re.search(r'if side_install qwen4-35b .*?\n    else\n(.*?)\n    fi\n(?:    #[^\n]*\n)*    qwen4_clients_follow\n  fi\n', TEXT, re.S)
        self.assertIsNotNone(m, "the side-boot run's Qwen4 install block moved")
        return m.group(0)

    def test_it_is_enabled_started_and_waited_for(self):
        b = self.block()
        self.assertIn('if [ "$NEW_BOX_QWEN4" -eq 1 ]; then', b)
        self.assertIn("sudo systemctl enable qwen38-qwen4-35b.service \\\n", b)
        # proved as the 27B is: started, waited for, one real generation judged, under the name the lane serves
        self.assertIn('prove_text_lane qwen38-qwen4-35b.service qwen4-35b-a3b "" "$QWEN4_START_MIN" unlock-after-start \\\n', b)
        self.assertIn("--served-model-name qwen4-35b-a3b", (REPO / "systemd/qwen38-qwen4-35b.service.template").read_text())
        self.assertIn('die "the Qwen4 35B-A3B lane, this new box\'s serving lane, did not serve', b)
        # defined before the side-boot path that calls it (bash reads a function where it is defined)
        self.assertLess(TEXT.index("prove_text_lane(){"), TEXT.index(b))

    def test_its_first_start_gets_its_installers_wait(self):
        # 20 minutes would end a first start (its kernels are built then) that install-qwen4-35b.sh waits 25 for, on a new
        # box and at a --recommended run's Load alike (code review of v1.63.0, 2026-12-07)
        lane = re.search(r"VLANE_WAIT_MIN=(\d+)", (REPO / "lanes/install-qwen4-35b.sh").read_text()).group(1)
        self.assertEqual(START, f"QWEN4_START_MIN={lane}")
        self.assertEqual(TEXT.count('prove_text_lane qwen38-qwen4-35b.service qwen4-35b-a3b "" "$QWEN4_START_MIN"'), 2)
        self.assertLess(TEXT.index(START), TEXT.index("qwen4_load() {"))

    def test_a_failed_install_stops_a_new_box_and_only_a_new_box(self):
        b = self.block()
        self.assertIn('[ "$NEW_BOX_QWEN4" -eq 0 ] || die "the Qwen4 35B-A3B lane, this new box\'s serving lane, did not install', b)
        self.assertIn('echo "NOTE: the Qwen4 35B-A3B lane did not install or update; retry with ./lanes/install-qwen4-35b.sh --no-smoke"', b)

    def run_block(self, new, installs=0, proves=0):
        """install.sh's own block, run with side_install, sudo, prove_text_lane and text_lane_note (lanes.sh: the box's
        text lane, the Qwen4 lane on a new box since v1.63.2) as stubs that write their calls."""
        d = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-new-box-"))
        self.addCleanup(shutil.rmtree, d, True)
        calls = d / "calls"
        (d / "sudo").write_text(f'#!/bin/bash\necho "sudo $*" >> "{calls}"\nexit 0\n')
        (d / "sudo").chmod(0o755)
        block = re.search(r'(  if \[ "\$WANT_QWEN4_35B" -eq 1 \]; then\n    if side_install qwen4-35b .*?\n    fi\n(?:    #[^\n]*\n)*    qwen4_clients_follow\n  fi\n)', TEXT, re.S)
        self.assertIsNotNone(block, "the side-boot run's Qwen4 block moved")
        script = ("set -euo pipefail\n"
                  f'PATH="{d}:$PATH"; PORT=30000; WANT_QWEN4_35B=1; WITH_QWEN4_35B={new}; NEW_BOX_QWEN4={new}\n'
                  f'CONFIG_DIR="{d}"\n'
                  f'source "{REPO}/lanes/lanes.sh"\n'
                  'unit_render_begin "$CONFIG_DIR/switch-generation"\n'
                  + START + "\n"
                  'step(){ echo "== $*"; }\ndie(){ echo "DIE $*"; exit 1; }\n'
                  'side_mode(){ [ "$2" -eq 1 ] && echo --no-smoke || echo --units-only; }\n'
                  f'side_install(){{ echo "side_install $*" >> "{calls}"; return {installs}; }}\n'
                  # the entry follows the unit after the lane's install (v1.64.5), proved in test_qwen4_35b_lane.py
                  'qwen4_clients_follow(){ :; }\n'
                  f'prove_text_lane(){{ unit_stage_locked || exit 91; echo "prove $*" >> "{calls}"; '
                  f'unit_pending_unlock; return {proves}; }}\n'
                  f'text_lane_note(){{ echo "note $*" >> "{calls}"; }}\n'
                  + block.group(1) + 'echo "RUN ENDS"\n')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines() if calls.exists() else []

    def test_a_new_box_installs_enables_and_proves_it(self):
        rc, out, calls = self.run_block(1)
        self.assertEqual(rc, 0, out)
        # noted as the box's text lane once enabled (v1.63.2): a side lane loaded over it and uninstalled gives it back
        self.assertEqual(calls, ["side_install qwen4-35b --no-smoke 1", "sudo systemctl enable qwen38-qwen4-35b.service",
                                 "note qwen38-qwen4-35b.service", "prove qwen38-qwen4-35b.service qwen4-35b-a3b  25 unlock-after-start"])
        self.assertIn("OK: the Qwen4 35B-A3B lane serves on :30000", out)

    def test_a_new_box_whose_lane_fails_stops_there(self):
        for kw, said in (({"installs": 1}, "did not install"), ({"proves": 1}, "did not serve")):
            with self.subTest(**kw):
                rc, out, calls = self.run_block(1, **kw)
                self.assertNotEqual(rc, 0)
                self.assertIn(f"DIE the Qwen4 35B-A3B lane, this new box's serving lane, {said}", out)
                self.assertNotIn("RUN ENDS", out)

    def test_a_box_installed_before_neither_starts_it_nor_stops_on_it(self):
        rc, out, calls = self.run_block(0)
        self.assertEqual((rc, calls), (0, ["side_install qwen4-35b --units-only 0"]), out)
        rc, out, calls = self.run_block(0, installs=1)
        self.assertEqual(rc, 0, out)
        self.assertIn("NOTE: the Qwen4 35B-A3B lane did not install or update", out)
        self.assertIn("RUN ENDS", out)

    def test_opencode_points_at_it_from_the_start(self):
        self.assertIn('{ [ -f "$QWEN4_35B_UNIT_PATH" ] || [ "$NEW_BOX_QWEN4" -eq 1 ]; } && OC_QWEN4_35B=1', TEXT)
        self.assertIn('OC_QWEN4_35B_BOOT="$QWEN4_35B_BOOT"', TEXT)

    def test_the_new_box_boots_qwen4_and_leaves_the_27b_downloads_out(self):
        self.assertIn("NEW_BOX_QWEN4=1; QWEN4_35B_BOOT=1; WITH_QWEN4_35B=1", TEXT)
        # QWEN4_35B_BOOT counts in SIDE_BOOT, which leaves the 27B lane's downloads out when it is not prepared
        self.assertRegex(TEXT, r"SIDE_BOOT=\$\(\(.*\bQWEN4_35B_BOOT\b.*\)\)")
        self.assertIn('LEFT_OUT=1; LEFT_WHY="not prepared on this box"', TEXT)


class ANewBoxIsNotToldItStartsNothing(unittest.TestCase):
    """The 27B lane is not prepared on a new box, and its NOTE said "this run starts nothing" on a run that starts the
    Qwen4 lane (code review of v1.63.0, 2026-12-07). install.sh's own lines, run with text_lane_prepared as a stub."""

    def left_out(self, new):
        block = between(TEXT, 'LEFT_OUT=0; LEFT_WHY=""\n', "\n# An update downloads nothing large")
        script = ("set -euo pipefail\ndie(){ echo \"DIE $*\"; exit 1; }\ntext_lane_prepared(){ return 1; }\n"
                  "SIDE_BOOT=1; STARTS_NONE=''; LANE=27b; WANT_27B=1; WANT_FLASH=1; WITH_27B=0; WITH_FLASH=0\n"
                  f"NO_SERVICE=0; ALL_WEIGHTS=0; UNITS_ONLY=0; NEW_BOX_QWEN4={new}\n" + block
                  + '\necho "LEFT_OUT=$LEFT_OUT UNITS_ONLY=$UNITS_ONLY"\n')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_a_new_box_gets_the_27b_units_without_the_note(self):
        out = self.left_out(1)
        self.assertIn("LEFT_OUT=1 UNITS_ONLY=1", out)
        self.assertNotIn("starts nothing", out)

    def test_a_box_installed_before_is_still_told(self):
        out = self.left_out(0)
        self.assertIn("LEFT_OUT=1 UNITS_ONLY=1", out)
        self.assertIn("NOTE: the 27B lane is not prepared on this box: its units only, none of its downloads, and this "
                      "run starts nothing.", out)


OLD_BOX = "2026-11-01T10:00:00+01:00"
LOADS = "--recommended on a 128 GB DGX Spark: this run loads the Qwen4 35B-A3B lane at its end, as the cockpit's Load does it,"


def between(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i) + len(end)]


class TheRecommendedRunSaysIt(unittest.TestCase):
    """./install.sh --recommended gives a box what a new one gets (v1.36.0): on a 128 GB box the Qwen4 lane since 1737,
    loaded at the end of the run, the 27B made the boot lane first where a lane beside it booted, as before."""

    def test_a_box_booting_the_27b_is_told_the_qwen4_lane_comes_at_the_end(self):
        rc, out = run("--recommended", home=wall.box_home(key_at=OLD_BOX), enabled=("qwen38-sglang.service",))
        self.assertIn(LOADS, out)
        self.assertNotIn(SAYS, out)
        self.assertIn(wall.WALL, out)

    def test_a_side_lane_booting_gives_the_boot_to_the_27b_then_qwen4_comes(self):
        rc, out = run("--recommended", home=wall.box_home(key_at=OLD_BOX), enabled=("qwen38-image.service",))
        self.assertIn("--recommended on a box booting the image lane: the 27B lane becomes the boot lane again.\n", out)
        self.assertIn(LOADS, out)

    def test_a_64_gb_box_keeps_its_own(self):
        rc, out = run("--recommended", home=wall.box_home(key_at=OLD_BOX), enabled=("qwen38-image.service",),
                      QWEN38_MEMORY_CLASS="64")
        self.assertIn("--recommended on a box booting the image lane: the 27B lane becomes the boot lane again, "
                      "as on a new box.", out)
        self.assertNotIn(LOADS, out)

    def test_a_box_booting_the_qwen4_lane_keeps_it(self):
        rc, out = run("--recommended", home=wall.box_home(key_at=OLD_BOX), enabled=("qwen38-qwen4-35b.service",))
        self.assertIn("--recommended on a box booting the Qwen4 35B-A3B lane: it stays the boot lane, as on a new 128 GB box",
                      out)
        self.assertNotIn(LOADS, out)
        self.assertNotIn("the 27B lane becomes the boot lane again", out)

    def test_what_names_or_leaves_out_or_starts_nothing_keeps_the_27b(self):
        for args, env in ((("--recommended", "--no-qwen4-35b"), {}), (("--recommended",), {"MODEL_CHOICE": "stock"}),
                          (("--recommended", "--no-start"), {})):
            with self.subTest(args=args, env=env):
                rc, out = run(*args, home=wall.box_home(key_at=OLD_BOX), enabled=("qwen38-image.service",), **env)
                self.assertNotIn(LOADS, out)
                # a new 128 GB box serves the Qwen4 lane since v1.63.0: the 27B made the boot lane is not what it gets
                # (code review of v1.63.0, 2026-12-07)
                self.assertNotIn("as on a new box", out)
        rc, out = run("--recommended", "--no-qwen4-35b", home=wall.box_home(key_at=OLD_BOX),
                      enabled=("qwen38-qwen4-35b.service",))
        self.assertIn("--recommended on a box booting the Qwen4 35B-A3B lane: the 27B lane becomes the boot lane again.\n",
                      out)

    def test_a_plain_run_moves_nothing(self):
        rc, out = run(home=wall.box_home(key_at=OLD_BOX), enabled=("qwen38-sglang.service",))
        self.assertNotIn(LOADS, out)
        self.assertNotIn("Qwen4 35B-A3B lane: it stays", out)


class TheRecommendedRunLoadsIt(unittest.TestCase):
    """The end of a --recommended run on a 128 GB box: install.sh's own lines (qwen4_load, the epilogue), with
    prepare-lane.sh, switch-model.sh, sudo, systemctl, curl and oc-fit-limits.py replaced by stubs that write down
    their calls, as the test of Bolt's first load does (test_spark_64.ANew64GBBoxServesBolt)."""

    def epilogue(self, cls="128", recommended="1", rec="1", side_boot="0", secondary="", want="1", fail=(),
                 qwen4="serves", back27="answers", cockpit="active", opencode="1", url=""):
        """qwen4: the Qwen4 lane once started: "serves" (/health and a real generation answer), "late" (/health answers
        from its 31st ask), "loops" (its unit relaunched, /health never answers), "fails" (its unit failed), "wedged"
        (/health answers, its generation does not). back27: the 27B started again answers /health ("answers") or not."""
        d = pathlib.Path(tempfile.mkdtemp(prefix="qwen4-rec-"))
        self.addCleanup(shutil.rmtree, d, True)
        calls = d / "calls"

        def stub(name, body):
            (d / name).write_text("#!/bin/bash\n" + body)
            (d / name).chmod(0o755)
        for name in ("prepare-lane.sh", "switch-model.sh"):
            rc = 1 if any(f == name or f == f"{name} qwen4-35b" for f in fail) else 0
            (mkfile(d / where(name))).write_text(f'echo "{name} $*" >> "{calls}"\n[ "$*" = qwen4-35b ] && exit {rc}\nexit 0\n')
        (mkfile(d / where("oc-fit-limits.py"))).write_text(
            f'import sys\nopen("{calls}", "a").write(" ".join(["oc-fit-limits.py"] + sys.argv[1:]) + "\\n")\n')
        start_rc = 1 if "start" in fail else 0
        stub("sudo", f'echo "sudo $*" >> "{calls}"\n'
                     f'[ "$2" = start ] && [ "$3" = qwen38-qwen4-35b.service ] && exit {start_rc}\n'
                     f'[ "$2" = start ] && [ "$3" = qwen38-sglang.service ] && : > "{d}/27b-up"\nexit 0\n')
        # systemd counts the relaunches of a unit in NRestarts, and Restart=always keeps it "activating" between them
        restarts = (f'n=$(cat "{d}/n" 2>/dev/null || echo 0); echo "$n"; echo $((n + 1)) > "{d}/n"'
                    if qwen4 == "loops" else "echo 0")
        stub("systemctl", 'case "$*" in\n'
                          f'  *qwen38-dashboard.service*) {"echo active" if cockpit == "active" else "echo inactive; exit 3"} ;;\n'
                          f"  *NRestarts*) {restarts} ;;\n"
                          f'  *is-active*qwen4-35b*) {"echo failed" if qwen4 == "fails" else "echo activating"} ;;\n'
                          '  *) echo active ;;\nesac\n')
        health = {"serves": "exit 0", "wedged": "exit 0",
                  "late": f'n=$(cat "{d}/asked" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "{d}/asked"; '
                          '[ "$n" -gt 30 ] && exit 0; exit 7'}.get(qwen4, "exit 7")
        answer = ('{"error": {"message": "the scheduler does not move"}}' if qwen4 == "wedged"
                  else '{"choices":[{"message":{"content":"READY"}}]}')
        stub("curl", f'echo "curl $*" >> "{calls}"\n'
                     'case "$*" in\n'
                     f'  *"/health"*) [ -e "{d}/27b-up" ] && exit {0 if back27 == "answers" else 7}; {health} ;;\n'
                     f"  *) echo '{answer}' ;;\nesac\n")
        stub("journalctl", "echo JOURNAL\n")
        stub("sleep", "exit 0\n")
        helpers = (between(TEXT, "text_lane_answers() {", "\n}\n") + between(TEXT, "prove_text_lane(){", "\n}\n")
                   + START + "\n" + between(TEXT, "qwen4_load() {", "\n}\n") + between(TEXT, "open_the_cockpit() {", "\n}\n"))
        (d / "dashboard").mkdir()
        shutil.copy(REPO / "dashboard" / "cockpit-code.py", d / "dashboard" / "cockpit-code.py")
        (d / "cfg").mkdir()
        block = between(TEXT, "    # --recommended on a 128 GB DGX Spark (REC_QWEN4, step 1)", "    record_install full\n")
        block = block[:block.rindex("    record_install full\n")]
        script = ("set -euo pipefail\nstep(){ echo \"== $*\"; }\n"
                  f'PATH="{d}:$PATH"; REPO_DIR="{d}"; PORT=30000; KEY=k; UNIT_NAME=qwen38-sglang.service; MODEL_CHOICE=stock\n'
                  f'MEM_CLASS={cls}; RECOMMENDED={recommended}; REC_QWEN4={rec}; SIDE_BOOT={side_boot}; SECONDARY="{secondary}"\n'
                  f'WANT_QWEN4_35B={want}; OPENCODE={opencode}; COCKPIT_URL="{url}"; CONFIG_DIR="{d}/cfg"\n' + helpers + block)
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout, calls.read_text().splitlines() if calls.exists() else []

    LOAD = ["prepare-lane.sh qwen4-35b", "switch-model.sh qwen4-35b", "sudo systemctl stop qwen38-sglang.service",
            "sudo systemctl start qwen38-qwen4-35b.service"]
    BACK = ["sudo systemctl stop qwen38-qwen4-35b.service", "switch-model.sh stock", "sudo systemctl start qwen38-sglang.service"]

    def test_it_ends_on_the_qwen4_lane_serving(self):
        out, calls = self.epilogue()
        self.assertEqual(calls[:4], self.LOAD)
        self.assertTrue(calls[4].startswith("curl ") and "127.0.0.1:30000/health" in calls[4], calls)
        # one real generation under the name the lane serves, as on a new box (prove_text_lane)
        self.assertIn("127.0.0.1:30000/v1/chat/completions", calls[5])
        self.assertIn('"model":"qwen4-35b-a3b"', calls[5])
        self.assertEqual(len(calls), 6, calls)
        self.assertIn("The Qwen4 35B-A3B lane serves now, and at boot", out)

    def test_the_cockpit_and_a_code_come_after_its_load(self):
        """The code's 10 minutes start when the run ends: given at "Installed, verified", before this load, it was often
        spent by then, and the address scrolled away (code review of v1.64.3). The Qwen4 lane that serves, or the 27B back."""
        for qwen4, said in (("serves", "The Qwen4 35B-A3B lane serves now"), ("fails", "NOTE: the Qwen4 35B-A3B lane did not come up")):
            with self.subTest(qwen4=qwen4):
                out, _ = self.epilogue(qwen4=qwen4, url="http://100.64.0.7:30090")
                at = out.index("OPEN THE COCKPIT:  http://100.64.0.7:30090")
                self.assertLess(out.index(said), at)
                self.assertRegex(out[at:], r"\n      Sign-in code for the cockpit: \d{4} \d{4}\n")

    def test_a_lane_that_answers_late_still_serves(self):
        out, calls = self.epilogue(qwen4="late")
        self.assertIn("The Qwen4 35B-A3B lane serves now, and at boot", out)
        self.assertNotIn("switch-model.sh stock", calls)

    def test_a_preparation_that_fails_moves_nothing(self):
        out, calls = self.epilogue(fail=("prepare-lane.sh",), cockpit="inactive")
        self.assertEqual(calls, ["prepare-lane.sh qwen4-35b"])
        self.assertIn("NOTE: the Qwen4 35B-A3B lane did not come up", out)

    def test_a_switch_that_fails_switches_back(self):
        out, calls = self.epilogue(fail=("switch-model.sh qwen4-35b",))
        self.assertEqual(calls, ["prepare-lane.sh qwen4-35b", "switch-model.sh qwen4-35b", "switch-model.sh stock"])
        self.assertNotIn("serves now", out)

    def test_a_lane_that_does_not_start_or_fails_gives_the_box_back_to_the_27b(self):
        for kw in ({"fail": ("start",)}, {"qwen4": "fails"}):
            with self.subTest(**kw):
                out, calls = self.epilogue(**kw)
                self.assertEqual(calls[:4], self.LOAD)
                self.assertEqual(calls[-3:], self.BACK, calls)
                self.assertIn("so the 27B serves this box", out)

    def test_a_lane_that_relaunches_is_given_back_at_once(self):
        # Restart=always keeps its unit "activating" between two relaunches, never "failed": the load waited its 30
        # minutes on a lane that died at every start. A relaunch is a death now, as on a new box (code review of
        # v1.63.0, 2026-12-07)
        out, calls = self.epilogue(qwen4="loops")
        self.assertEqual(calls[:4], self.LOAD)
        self.assertEqual(calls[-3:], self.BACK, calls)
        self.assertEqual(sum("/health" in c for c in calls), 1, calls)
        self.assertIn("died during startup", out)
        self.assertIn("so the 27B serves this box", out)

    def test_a_lane_whose_health_answers_and_generation_does_not_is_given_back(self):
        # /health answers from the server's state (SGLANG_ENABLE_HEALTH_ENDPOINT_GENERATION=0 in the units): a real
        # generation says whether the lane serves (code review of v1.63.0, 2026-12-07)
        out, calls = self.epilogue(qwen4="wedged")
        self.assertTrue(any("/v1/chat/completions" in c for c in calls), calls)
        self.assertEqual(calls[-3:], self.BACK, calls)
        self.assertIn("its generation failed", out)
        self.assertNotIn("serves now", out)

    def test_with_no_cockpit_opencode_is_fitted_to_the_27b_again(self):
        # the Qwen4 lane's unit fails, and the 27B, started again, answers
        out, calls = self.epilogue(qwen4="fails", cockpit="inactive")
        self.assertEqual(calls[-1], "oc-fit-limits.py --engine http://127.0.0.1:30000 --restart-agent", calls)
        for kw in ({"opencode": "0"}, {"cockpit": "active"}):
            with self.subTest(**kw):
                out, calls = self.epilogue(**{"qwen4": "fails", "cockpit": "inactive", **kw})
                self.assertFalse(any(c.startswith("oc-fit-limits.py") for c in calls), calls)
        # a 27B that does not answer in time is not fitted, and the run says so
        out, calls = self.epilogue(qwen4="fails", back27="silent", cockpit="inactive")
        self.assertFalse(any(c.startswith("oc-fit-limits.py") for c in calls), calls[-3:])
        self.assertIn("the 27B does not answer yet", out)

    def test_nothing_else_is_moved(self):
        for kw in ({"cls": "64"}, {"recommended": "0"}, {"rec": "0"}, {"side_boot": "1"}, {"secondary": "27b"},
                   {"want": "0"}):
            with self.subTest(**kw):
                out, calls = self.epilogue(**kw)
                self.assertEqual(calls, [])
                self.assertNotIn("Qwen4", out)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""The text lane the box comes back to: one record (lanes.sh), since v1.30.

Until v1.29 each side lane kept a link to the lane it took the boot from, written by every
switch, read by install.sh's six resolution lines and by three uninstalls, each its own way: a
round trip between side lanes made two links name each other (the reference box, 2026-10-14),
a side lane removed left another's link naming a unit that was gone, and the review of
2026-10-14 asked for one record. These run lanes.sh itself, then every sequence of switches
up to six long through switch-model.sh's own lines (each side lane's note, a text target's
note), then install.sh's own resolution and the uninstalls' own give-back, and hold them to
the one truth: the text lane is the last SGLang text lane the box served.
"""
import itertools
import os
import pathlib
import re
import subprocess
import tempfile
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import text_lane_fixture as fixture  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
LANES = REPO / "lanes/lanes.sh"
SWITCH = (REPO / "switch-model.sh").read_text()
INSTALL = (REPO / "install.sh").read_text()
UNIT = {"27b": "qwen38-sglang.service", "flash": "qwen38-flash.service", "image": "qwen38-image.service",
        "video": "qwen38-video.service", "kolibri": "qwen38-kolibri.service", "nemotron": "qwen38-nemotron.service",
        "nemotron-super": "qwen38-nemotron-super.service", "qwen4-35b": "qwen38-qwen4-35b.service"}
SIDES = ("image", "video", "kolibri", "nemotron", "nemotron-super")


def side_note(lane):
    """switch-model.sh's lines that note the text lane when it switches to this side lane."""
    head = {"image": 'if [ "$CHOICE" = "image" ] || [ "$CHOICE" = "image-turbo" ]; then',
            "video": 'if [ "$CHOICE" = "video" ]; then',
            "kolibri": 'if [ "$CHOICE" = "kolibri" ] || [ "$CHOICE" = "kolibri-nvfp4" ]; then',
            # the two Nemotron lanes' one block
            "nemotron": 'if [ "$CHOICE" = "nemotron" ] || [ "$CHOICE" = "nemotron-super" ]; then',
            "nemotron-super": 'if [ "$CHOICE" = "nemotron" ] || [ "$CHOICE" = "nemotron-super" ]; then'}[lane]
    at = SWITCH.index(head)
    m = re.compile(r"\n  for TEXT_UNIT_NAME in [^\n]*; do\n(    \[[^\n]*&& continue\n)?"
                   r"    if systemctl is-enabled --quiet \"\$TEXT_UNIT_NAME\" "
                   r"2>/dev/null; then\n      text_lane_note \"\$TEXT_UNIT_NAME\"(; break[^\n]*)?\n    fi\n  done\n").search(SWITCH, at)
    assert m, f"switch-model.sh's note for the {lane} lane moved"
    # run with the target the switch has: the Nemotron block's note leaves Bolt out of its own (v1.63.4)
    return f'CHOICE="{lane}"\n' + m.group(0)


NOTES = {lane: side_note(lane) for lane in SIDES}
assert 'text_lane_note "$TARGET_UNIT_NAME"' in SWITCH, "a switch to a text target no longer notes it"
_r = INSTALL.index("text_lane_migrate\nTEXT_LANE_LAST=")
RESOLVE = INSTALL[_r:INSTALL.index("\n", INSTALL.index("TEXT_LANE_LAST=", _r)) + 1]


class Box:
    """A config directory, a units directory and a systemctl that answers which unit is
    enabled at boot from a file. Its text lanes can start (text_lane_fixture) but those named
    in unready, whose unit is there and names nothing; sudo writes down what it is given."""

    def __init__(self, units=("27b", "flash", "image", "video", "kolibri", "nemotron", "nemotron-super"), unready=()):
        self.d = pathlib.Path(tempfile.mkdtemp(prefix="text-lane-"))
        self.cfg, self.units, self.bin = self.d / "cfg", self.d / "units", self.d / "bin"
        for p in (self.cfg, self.units, self.bin):
            p.mkdir()
        ready = [lane for lane in units if lane in ("27b", "flash", "qwen4-35b", "nemotron") and lane not in unready]
        for lane in units:
            if lane not in ready:
                (self.units / UNIT[lane]).write_text("[Service]\n")
        fixture.put_ready(self.units, self.cfg, self.d / "hf", ready)
        (self.d / "enabled").write_text("")
        (self.bin / "systemctl").write_text(
            f'#!/bin/bash\n[ "$1" = is-enabled ] && grep -qx -- "${{@: -1}}" "{self.d}/enabled"\n')
        (self.bin / "docker").write_text("#!/bin/bash\n" + fixture.DOCKER_HAS_IT + "exit 1\n")
        (self.bin / "sudo").write_text(f'#!/bin/bash\necho "sudo $*" >> "{self.d}/sudo"\n')
        for f in self.bin.iterdir():
            f.chmod(0o755)

    def run(self, body, timeout=30):
        script = (f'set -euo pipefail\nCONFIG_DIR="{self.cfg}"; LANES_UNIT_DIR="{self.units}"\n'
                  f'. "{LANES}"\n' + body)
        # from a file: a script of many sequences is past what one argument of bash -c may hold
        with tempfile.NamedTemporaryFile("w", dir=self.d, suffix=".sh", delete=False) as f:
            f.write(script)
        try:
            r = subprocess.run(["bash", f.name], capture_output=True, text=True, timeout=timeout,
                               env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.d)})
        finally:
            os.unlink(f.name)
        assert r.returncode == 0, r.stdout + r.stderr
        return r.stdout.strip()

    def boot(self, lane):
        (self.d / "enabled").write_text(UNIT[lane] + "\n")

    def files(self, **links):
        for name, value in links.items():
            (self.cfg / name.replace("_", "-")).write_text(value + "\n")
        return self


def qwen4_note():
    """switch-model.sh's lines that note the text lane when it switches to the Qwen4 35B-A3B lane: the lane before it."""
    at = SWITCH.index('if [ "$CHOICE" = "qwen4-35b" ] || [ "$CHOICE" = "qwen4-35b-uncensored" ]; then')
    m = re.compile(r"\n  for TEXT_UNIT_NAME in [^\n]*; do\n(    \[[^\n]*&& continue[^\n]*\n)?"
                   r"    if systemctl is-enabled --quiet \"\$TEXT_UNIT_NAME\" "
                   r"2>/dev/null; then\n      text_lane_note \"\$TEXT_UNIT_NAME\"(; break[^\n]*)?\n    fi\n  done\n").search(SWITCH, at)
    assert m, "switch-model.sh's note for the Qwen4 35B-A3B lane moved"
    return m.group(0)


QWEN4_NOTE = qwen4_note()


class TheQwen4Lane(unittest.TestCase):
    """A new 128 GB box serves the Qwen4 35B-A3B lane from its first install (v1.63.0), and its 27B has units only: a
    side lane loaded over it, then uninstalled, gave the boot to nothing and opencode's default to that 27B, since only
    SGLang's 27B and flash were text lanes (code review of v1.63.1). It is one now: noted, given back, and loaded."""

    def test_its_unit_is_noted_and_read_back(self):
        b = Box(units=("27b", "qwen4-35b"))
        b.run("text_lane_note qwen38-qwen4-35b.service")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-qwen4-35b.service\n")
        self.assertEqual(b.run("text_lane_last kolibri"), "qwen38-qwen4-35b.service")

    def test_a_side_lane_loaded_over_it_gives_it_the_boot_back(self):
        for lane in SIDES:
            with self.subTest(lane=lane):
                b = Box(units=("27b", "qwen4-35b", lane), unready=("27b",))
                b.boot("qwen4-35b")
                b.run(NOTES[lane])
                self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-qwen4-35b.service\n")
                out = b.run(f'text_lane_give_back {lane} "the {lane} lane"')
                self.assertIn("qwen38-qwen4-35b.service is enabled at boot again, as it was before", out)
                self.assertEqual((b.d / "sudo").read_text(), "sudo systemctl enable qwen38-qwen4-35b.service\n")

    def test_its_own_switch_notes_the_lane_before_it(self):
        # removing the Qwen4 lane gives the boot back to the lane it took it from, as before
        b = Box(units=("27b", "qwen4-35b"))
        b.boot("27b")
        b.run(qwen4_note())
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")
        # loaded again over itself it notes nothing: the lane before it stays noted
        b.boot("qwen4-35b")
        b.run(qwen4_note())
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")

    def test_with_nothing_noted_a_qwen4_lane_that_can_start_gets_the_boot(self):
        b = Box(units=("27b", "qwen4-35b", "image"), unready=("27b",))
        self.assertEqual(b.run("text_lane_back image"), "qwen38-qwen4-35b.service")
        self.assertEqual(Box(units=("qwen4-35b", "image"), unready=("qwen4-35b",)).run("text_lane_home image"),
                         "qwen38-qwen4-35b.service")

    def test_an_update_notes_it_on_a_box_that_boots_it_with_no_record(self):
        # a new 128 GB box installed by v1.63.0 or v1.63.1 noted nothing: install.sh's own lines note its Qwen4 lane, never
        # over a record (the lane before it, its uninstall's) and never on a new box (noted as it enables it) or a plan
        at = INSTALL.index("text_lane_migrate\nTEXT_LANE_LAST=")
        block = INSTALL[at:INSTALL.index("\nfi\n", INSTALL.index('text_lane_note qwen38-qwen4-35b.service; TEXT_LANE_LAST=', at)) + 4]
        run = lambda b, **v: b.run("".join(f"{k}={x}; " for k, x in v.items()) + "\n" + block + 'echo "$TEXT_LANE_LAST"')
        b = Box(units=("27b", "qwen4-35b"), unready=("27b",))
        b.boot("qwen4-35b")
        self.assertEqual(run(b, NEW_BOX_QWEN4=0, SECONDARY='""', QWEN4_35B_BOOT=1, PLAN_ONLY=0), "qwen38-qwen4-35b.service")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-qwen4-35b.service\n")
        b = Box(units=("27b", "qwen4-35b")).files(text_lane="qwen38-sglang.service")
        b.boot("qwen4-35b")
        self.assertEqual(run(b, NEW_BOX_QWEN4=0, SECONDARY='""', QWEN4_35B_BOOT=1, PLAN_ONLY=0), "qwen38-sglang.service")
        for v in ({"NEW_BOX_QWEN4": 1}, {"PLAN_ONLY": 1}, {"QWEN4_35B_BOOT": 0}):
            with self.subTest(**v):
                b = Box(units=("27b", "qwen4-35b"))
                b.boot("qwen4-35b")
                run(b, **{"NEW_BOX_QWEN4": 0, "SECONDARY": '""', "QWEN4_35B_BOOT": 1, "PLAN_ONLY": 0, **v})
                self.assertFalse((b.cfg / "text-lane").exists())

    def test_its_way_back_when_it_cannot_start_is_its_own_load(self):
        b = Box(units=("qwen4-35b", "image"), unready=("qwen4-35b",)).files(text_lane="qwen38-qwen4-35b.service")
        out = b.run('text_lane_give_back image "the image lane"')
        self.assertIn("or: ./lanes/prepare-lane.sh qwen4-35b, then ./switch-model.sh qwen4-35b", out)


class TheBoltLane(unittest.TestCase):
    """Nemotron 3.5 Bolt is a 64 GB box's own lane (v1.40.0), and any box's boot lane once it is loaded: a side lane
    loaded over it, then uninstalled, gave the boot to the 27B, since only SGLang's lanes and the Qwen4 lane were text
    lanes (v1.63.4). It is one now: noted, given back when it can start (its unit read by unit_needs), and loaded."""

    def test_its_unit_is_noted_and_read_back(self):
        b = Box(units=("27b", "nemotron"))
        b.run("text_lane_note qwen38-nemotron.service")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-nemotron.service\n")
        self.assertEqual(b.run("text_lane_last image"), "qwen38-nemotron.service")

    def test_a_side_lane_loaded_over_it_gives_it_the_boot_back(self):
        for lane in ("image", "video", "kolibri", "nemotron-super"):
            with self.subTest(lane=lane):
                b = Box(units=("27b", "nemotron", lane))
                b.boot("nemotron")
                b.run(NOTES[lane])
                self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-nemotron.service\n")
                out = b.run(f'text_lane_give_back {lane} "the {lane} lane"')
                self.assertIn("qwen38-nemotron.service is enabled at boot again, as it was before", out)
                self.assertEqual((b.d / "sudo").read_text(), "sudo systemctl enable qwen38-nemotron.service\n")

    def test_its_own_switch_notes_the_lane_before_it(self):
        # removing Bolt gives the boot back to the lane it took it from, as the Qwen4 lane's switch does; Bolt loaded
        # again over itself notes nothing, and the lane before it stays noted
        b = Box(units=("27b", "nemotron"))
        b.boot("27b")
        b.run(NOTES["nemotron"])
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")
        b.boot("nemotron")
        b.run(NOTES["nemotron"])
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")

    def test_with_nothing_noted_a_bolt_that_can_start_gets_the_boot(self):
        b = Box(units=("27b", "nemotron", "image"), unready=("27b",))
        self.assertEqual(b.run("text_lane_back image"), "qwen38-nemotron.service")

    def test_a_bolt_that_cannot_start_does_not(self):
        # its unit names nothing (an install cut short): it lacks nothing, and is no lane that can start
        self.assertEqual(Box(units=("nemotron", "image"), unready=("nemotron",)).run("text_lane_back image"), "")
        # its checkpoint gone from the cache
        b = Box(units=("nemotron", "image"))
        for p in sorted((b.d / "hf" / "hub").glob("models--org--text-bolt/snapshots/main/*")):
            p.unlink()
        self.assertEqual(b.run("text_lane_back image"), "")

    def test_the_qwen4_switch_notes_bolt_at_boot(self):
        # the Qwen4 lane loaded over Bolt: its uninstall gives Bolt the boot back, where its loop knew the 27B and the
        # flash alone (review of v1.63.4)
        b = Box(units=("27b", "nemotron", "qwen4-35b"))
        b.boot("nemotron")
        b.run(qwen4_note())
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-nemotron.service\n")

    def test_its_way_back_when_it_cannot_start_is_its_own_load(self):
        b = Box(units=("nemotron", "image"), unready=("nemotron",)).files(text_lane="qwen38-nemotron.service")
        out = b.run('text_lane_give_back image "the image lane"')
        self.assertIn("or: ./lanes/prepare-lane.sh nemotron, then ./switch-model.sh nemotron", out)


class TheSGLangLane(unittest.TestCase):
    """install.sh updates the box's SGLang text lane, the 27B or the flash, read in the record: the Qwen4 lane (v1.63.2) and
    Bolt (v1.63.4) noted over it took a flash box loaded with one of them then a side lane for a 27B box. The 27B or the
    flash the record named stays known beside it (review of v1.63.4)."""

    def test_a_text_lane_of_another_engine_noted_over_the_flash_keeps_it(self):
        for other in ("qwen38-nemotron.service", "qwen38-qwen4-35b.service"):
            with self.subTest(other=other):
                b = Box()
                b.run(f"text_lane_note qwen38-flash.service; text_lane_note {other}")
                self.assertEqual(b.run("text_lane_last"), other)
                self.assertEqual(b.run("text_lane_sglang"), "qwen38-flash.service")

    def test_no_record_is_no_sglang_lane_whatever_an_earlier_life_left(self):
        """A box uninstalled with its config kept, then reinstalled and cut before its 27B unit: the file of its earlier
        life made it a flash box, which fetched 152 GB (code review of v1.63.4). With no record it says nothing."""
        self.assertEqual(Box().files(text_lane_sglang="qwen38-flash.service").run("text_lane_sglang"), "")

    def test_a_record_noted_before_this_file_is_read_as_v1633_read_it_never_from_installed_json(self):
        """A record of v1.63.2 or v1.63.3 named the Qwen4 lane with no file beside it: nothing, and install.sh takes the
        27B as v1.63.3 did. installed.json's lane was read then: install.sh writes it and a switch does not, so a 27B
        loaded from the cockpit on a box installed as flash read as the flash (second code review of v1.63.4)."""
        b = Box().files(text_lane="qwen38-qwen4-35b.service")
        (b.cfg / "installed.json").write_text('{"path": "side-boot", "lane": "flash"}')
        self.assertEqual(b.run("text_lane_sglang"), "")

    def test_bolt_over_the_qwen4_lane_gives_the_boot_back_to_the_qwen4_lane(self):
        """The 27B, then the Qwen4 lane (which notes the 27B), then Bolt (which notes the Qwen4 lane), then Kolibri (which
        notes Bolt): the lane before Bolt is the Qwen4 lane, which the kept SGLang lane alone lost, and Bolt's uninstall,
        then Kolibri's, gave the 27B the boot (second code review of v1.63.4)."""
        b = Box(units=("27b", "qwen4-35b", "nemotron", "kolibri"))
        b.boot("27b"); b.run("text_lane_note qwen38-sglang.service")
        b.run(qwen4_note()); b.boot("qwen4-35b")
        b.run(NOTES["nemotron"]); b.boot("nemotron")
        b.run(NOTES["kolibri"]); b.boot("kolibri")
        self.assertEqual((b.run("text_lane_last"), b.run("text_lane_before"), b.run("text_lane_sglang")),
                         ("qwen38-nemotron.service", "qwen38-qwen4-35b.service", "qwen38-sglang.service"))
        (b.units / "qwen38-nemotron.service").unlink()          # Bolt uninstalled from the Library, Kolibri at boot
        self.assertEqual(b.run("text_lane_back kolibri"), "qwen38-qwen4-35b.service")
        self.assertEqual(b.run("text_lane_home kolibri"), "qwen38-qwen4-35b.service")

    def test_bolt_loaded_again_over_a_side_lane_then_uninstalled_says_the_qwen4_lane_was_before_it(self):
        b = Box(units=("27b", "qwen4-35b", "nemotron", "image"))
        b.boot("qwen4-35b"); b.run("text_lane_note qwen38-qwen4-35b.service")
        for lane in ("nemotron", "image", "nemotron"):
            b.run(NOTES[lane]); b.boot(lane)
        (b.units / "qwen38-nemotron.service").unlink()          # vlane_uninstall_unit removes it first
        out = b.run('text_lane_give_back nemotron "Nemotron 3.5 Bolt"')
        self.assertIn("qwen38-qwen4-35b.service is enabled at boot again, as it was before Nemotron 3.5 Bolt", out)
        self.assertEqual((b.d / "sudo").read_text(), "sudo systemctl enable qwen38-qwen4-35b.service\n")

    def test_the_lane_before_is_said_only_behind_a_record(self):
        self.assertEqual(Box().files(text_lane_before="qwen38-flash.service").run("text_lane_before"), "")

    def test_bolt_loaded_again_over_a_side_lane_then_uninstalled_gives_a_flash_box_its_flash(self):
        """flash, then Bolt (which notes the flash), then the image lane (which notes Bolt), then Bolt again (which notes
        nothing: no text lane boots then), then Bolt's uninstall, whose unit goes first: the record names Bolt itself.
        The flash gets the boot back, said as before Bolt, where the 27B got it (code review of v1.63.4)."""
        b = Box(units=("27b", "flash", "nemotron", "image"))
        b.boot("flash"); b.run("text_lane_note qwen38-flash.service")
        for lane in ("nemotron", "image", "nemotron"):
            b.run(NOTES[lane]); b.boot(lane)
        self.assertEqual(b.run("text_lane_last"), "qwen38-nemotron.service")
        (b.units / "qwen38-nemotron.service").unlink()          # vlane_uninstall_unit removes it first
        out = b.run('text_lane_give_back nemotron "Nemotron 3.5 Bolt"')
        self.assertIn("qwen38-flash.service is enabled at boot again, as it was before Nemotron 3.5 Bolt", out)
        self.assertEqual((b.d / "sudo").read_text(), "sudo systemctl enable qwen38-flash.service\n")

    def test_the_27b_or_the_flash_noted_is_the_sglang_lane_too(self):
        b = Box()
        b.run("text_lane_note qwen38-flash.service; text_lane_note qwen38-nemotron.service; text_lane_note qwen38-sglang.service")
        self.assertEqual((b.run("text_lane_last"), b.run("text_lane_sglang")), ("qwen38-sglang.service",) * 2)
        self.assertEqual(Box().run("text_lane_sglang"), "")

    def test_a_flash_box_that_loaded_bolt_then_a_side_lane_is_updated_as_a_flash_box(self):
        """install.sh's own lines: the record names Bolt, and the run converges on the flash, where it took the 27B."""
        at = INSTALL.index("if [ \"$FLASH_READABLE\" -eq 1 ] && [ \"$FLASH_ENABLED\" -eq 1 ] && [ \"$SGL_ENABLED\" -eq 0 ]; then\n")
        chain = INSTALL[at:INSTALL.index("\nfi\n", at) + 4]
        self.assertIn('TEXT_LANE_SGL="$(text_lane_sglang)"', INSTALL)
        for sides, want in ((("nemotron", "kolibri"), "flash"), (("qwen4-35b", "image"), "flash"), (("kolibri",), "flash")):
            with self.subTest(sides=sides):
                b = Box(units=("27b", "flash", "nemotron", "qwen4-35b", "kolibri", "image"))
                b.boot("flash")
                b.run("text_lane_note qwen38-flash.service")
                for lane in sides:
                    b.run(NOTES.get(lane) or qwen4_note())
                    b.boot(lane)
                out = b.run('SIDE_BOOT=1; STARTS_NONE=""; FLASH_READABLE=1; SGL_READABLE=1; FLASH_ENABLED=0; SGL_ENABLED=0\n'
                            'INSTALLED_CHOICE=""; TEXT_LANE_SGL="$(text_lane_sglang)"\n' + chain + 'echo "$INSTALLED_CHOICE"')
                self.assertEqual(out, want)


class TheLibrary(unittest.TestCase):
    def test_only_a_text_lane_unit_is_noted(self):
        b = Box()
        for unit in ("qwen38-image.service", "qwen38-kolibri.service", "qwen38-nemotron-super.service",
                     "qwen38-video.service", "x"):
            b.run(f'text_lane_note "{unit}"')
            self.assertFalse((b.cfg / "text-lane").exists(), unit)
        for unit in ("qwen38-flash.service", "qwen38-nemotron.service"):      # Bolt is a text lane since v1.63.4
            b.run(f'text_lane_note {unit}')
            self.assertEqual((b.cfg / "text-lane").read_text(), unit + "\n")

    def test_the_record_wins_over_any_link(self):
        b = Box().files(text_lane="qwen38-flash.service", lane_before_video="qwen38-sglang.service")
        self.assertEqual(b.run("text_lane_last video"), "qwen38-flash.service")

    def test_the_links_are_followed_from_the_side_lane_at_boot_first(self):
        # the reference box before v1.30: image named Kolibri, Kolibri the flash, and an older
        # round trip left video naming the 27B
        b = Box().files(lane_before_image="qwen38-kolibri.service", lane_before_kolibri="qwen38-flash.service",
                        lane_before_video="qwen38-sglang.service")
        self.assertEqual(b.run("text_lane_last kolibri"), "qwen38-flash.service")
        self.assertEqual(b.run("text_lane_last image"), "qwen38-flash.service")
        self.assertEqual(b.run("text_lane_last video"), "qwen38-sglang.service")

    def test_a_chain_through_every_side_lane_is_followed(self):
        # video named Kolibri, Kolibri the image lane, the image lane the flash: three links, each
        # side lane once, and the same when they are read again after a record older than them
        b = Box().files(lane_before_video="qwen38-kolibri.service", lane_before_kolibri="qwen38-image.service",
                        lane_before_image="qwen38-flash.service")
        self.assertEqual(b.run("text_lane_last video"), "qwen38-flash.service")
        b = TheLibrary.dated(("text-lane", "qwen38-sglang.service", 400), ("lane-before-image", "qwen38-flash.service", 300),
                             ("lane-before-kolibri", "qwen38-image.service", 200),
                             ("lane-before-video", "qwen38-kolibri.service", 100))
        b.boot("video")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-flash.service\n")

    def test_links_that_loop_or_lead_nowhere_say_nothing(self):
        b = Box().files(lane_before_image="qwen38-kolibri.service", lane_before_kolibri="qwen38-image.service")
        self.assertEqual(b.run("text_lane_last image"), "")
        self.assertEqual(Box().run("text_lane_last"), "")

    def test_the_migration_writes_once_from_what_boots(self):
        b = Box().files(lane_before_image="qwen38-kolibri.service", lane_before_kolibri="qwen38-flash.service",
                        lane_before_video="qwen38-sglang.service")
        b.boot("kolibri")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-flash.service\n")
        b.boot("video")                       # later runs never read the links again
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-flash.service\n")

    def test_both_text_lanes_at_boot_note_the_27b(self):
        # install.sh follows the 27B first when both are enabled, and so does the note: it noted
        # the flash, the last one the loop met (found in review, 2026-10-14)
        for lane in SIDES:
            with self.subTest(lane=lane):
                b = Box()
                (b.d / "enabled").write_text("qwen38-sglang.service\nqwen38-flash.service\n")
                b.run(NOTES[lane])
                self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")

    def test_links_newer_than_the_record_are_read_again(self):
        # the box went back to v1.29, which switched from the 27B to the image lane and wrote its
        # link, then came to v1.30 again: the record says what v1.30 saw before (found in review,
        # 2026-10-14)
        b = Box().files(text_lane="qwen38-flash.service", lane_before_image="qwen38-sglang.service")
        now = time.time()
        os.utime(b.cfg / "text-lane", (now - 100, now - 100))
        os.utime(b.cfg / "lane-before-image", (now - 50, now - 50))
        b.boot("image")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")
        self.assertEqual(b.run("text_lane_back image"), "qwen38-sglang.service")

    def test_a_newer_link_through_an_older_one_keeps_the_record(self):
        # v1.29 switched the 27B to images (an old link), v1.30 noted the flash before going to
        # images again, then v1.29 went from images to video: the video lane's link is newer than
        # the record and leads to the image lane's, which is older, and the record knows better
        # than that one (found in review, 2026-10-14)
        b = self.dated(("lane-before-image", "qwen38-sglang.service", 300), ("text-lane", "qwen38-flash.service", 200),
                       ("lane-before-video", "qwen38-image.service", 100))
        b.boot("video")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-flash.service\n")
        self.assertEqual(b.run("text_lane_back video"), "qwen38-flash.service")

    def test_a_newer_link_through_a_newer_one_is_followed(self):
        # the same, with v1.29 back on the 27B and then images after the record: both links newer
        b = self.dated(("text-lane", "qwen38-flash.service", 300), ("lane-before-image", "qwen38-sglang.service", 200),
                       ("lane-before-video", "qwen38-image.service", 100))
        b.boot("video")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")

    @staticmethod
    def dated(*files):
        """A box whose config holds these (name, value, age in seconds)."""
        b = Box()
        now = time.time()
        for name, value, age in files:
            (b.cfg / name).write_text(value + "\n")
            os.utime(b.cfg / name, (now - age, now - age))
        return b

    def test_links_older_than_the_record_are_not(self):
        b = Box().files(text_lane="qwen38-flash.service", lane_before_image="qwen38-sglang.service")
        now = time.time()
        os.utime(b.cfg / "lane-before-image", (now - 100, now - 100))
        os.utime(b.cfg / "text-lane", (now - 50, now - 50))
        b.boot("image")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-flash.service\n")

    def test_newer_links_that_lead_nowhere_keep_the_record(self):
        b = Box().files(text_lane="qwen38-flash.service", lane_before_image="qwen38-video.service")
        now = time.time()
        os.utime(b.cfg / "text-lane", (now - 100, now - 100))
        os.utime(b.cfg / "lane-before-image", (now - 50, now - 50))
        b.boot("image")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-flash.service\n")

    def test_a_text_lane_at_boot_is_the_text_lane(self):
        b = Box().files(lane_before_image="qwen38-flash.service")
        b.boot("27b")
        b.run("text_lane_migrate")
        self.assertEqual((b.cfg / "text-lane").read_text(), "qwen38-sglang.service\n")

    def test_the_boot_goes_back_to_an_installed_text_lane(self):
        b = Box(units=("27b", "image")).files(text_lane="qwen38-flash.service")
        self.assertEqual(b.run("text_lane_back image"), "qwen38-sglang.service", "the flash is gone")
        self.assertEqual(Box(units=("flash",)).run("text_lane_back"), "qwen38-flash.service")
        self.assertEqual(Box(units=("image",)).run("text_lane_back image"), "")

    def test_the_boot_goes_back_only_to_a_text_lane_that_can_start(self):
        """Its image and its checkpoint on the box: a lane installed on demand and never loaded,
        or left out beside a side lane at boot (its units, none of its downloads: issue #57), got
        the boot, and pulled its image at boot or started again every 15 s without its checkpoint
        (found in review, 2026-10-21)."""
        noted = Box(units=("27b", "flash", "image"), unready=("flash",)).files(text_lane="qwen38-flash.service")
        self.assertEqual(noted.run("text_lane_back image"), "qwen38-sglang.service", "the flash cannot start")
        self.assertEqual(Box(units=("27b", "flash"), unready=("27b",)).run("text_lane_back"), "qwen38-flash.service")
        self.assertEqual(Box(units=("27b", "flash"), unready=("27b", "flash")).run("text_lane_back"), "")
        # left out (its marker) and able to start, the lane noted keeps the boot: nothing else is wrong with it
        b = Box(units=("27b", "flash", "image")).files(text_lane="qwen38-flash.service")
        (b.cfg / "flash.off").write_text("left out with ./install.sh --no-flash\n")
        self.assertEqual(b.run("text_lane_back image"), "qwen38-flash.service")
        # each half of "can start": the image, then the checkpoint
        b = Box(units=("27b", "flash"), unready=("27b",)).files(text_lane="qwen38-flash.service")
        (b.bin / "docker").write_text("#!/bin/bash\nexit 1\n")
        self.assertEqual(b.run("text_lane_back image"), "", "no image on the box")
        b = Box(units=("27b", "flash"), unready=("27b",)).files(text_lane="qwen38-flash.service")
        for f in (b.d / "hf").rglob("model.safetensors"):
            f.unlink()
        self.assertEqual(b.run("text_lane_back image"), "", "no checkpoint in its cache")

    def test_what_the_uninstall_says_of_the_boot_it_gives_back(self):
        """'as it was before' only of the lane it noted; with none that can start, nothing is
        enabled, and the way to get one is a Load, not `systemctl enable --now qwen38-sglang`."""
        b = Box(units=("27b", "flash", "image")).files(text_lane="qwen38-flash.service")
        out = b.run('text_lane_give_back image "the image lane"')
        self.assertEqual(out, "qwen38-flash.service is enabled at boot again, as it was before the image lane; "
                              "start it now with: sudo systemctl start qwen38-flash.service   (or the cockpit)")
        self.assertEqual((b.d / "sudo").read_text(), "sudo systemctl enable qwen38-flash.service\n")
        b = Box(units=("27b", "flash", "image"), unready=("flash",)).files(text_lane="qwen38-flash.service")
        out = b.run('text_lane_give_back image "the image lane"')
        self.assertIn("qwen38-sglang.service is enabled at boot, a text lane that can start (the one before the "
                      "image lane, qwen38-flash.service, cannot:", out)
        self.assertNotIn("again", out)
        b = Box(units=("27b", "flash", "image"), unready=("27b", "flash"))
        out = b.run('text_lane_give_back image "the image lane"')
        self.assertIn("NOTE: no engine is enabled at boot any more: no text lane on this box can start", out)
        self.assertIn("Load one from the cockpit's Lanes view, or: ./lanes/prepare-lane.sh 27b stock, then ./switch-model.sh stock", out)
        self.assertNotIn("enable --now", out)
        self.assertFalse((b.d / "sudo").exists(), "nothing enabled")
        # the way it names is a lane the box has: prepare-lane.sh refuses a 27B the box does not have
        out = Box(units=("flash", "image"), unready=("flash",)).run('text_lane_give_back image "the image lane"')
        self.assertIn("or: ./lanes/prepare-lane.sh flash flash, then ./switch-model.sh flash", out)
        out = Box(units=("image",)).run('text_lane_give_back image "the image lane"')
        self.assertIn("or: ./install.sh installs one", out)

    def test_the_lane_the_box_comes_back_to_ready_or_not(self):
        """What opencode's default follows when no text lane can start (vllm-lane.sh): the lane noted, else one
        installed, as text_lane_back said before v1.37.7; the 27B on a box without one was a default to nothing."""
        b = Box(units=("flash", "image"), unready=("flash",)).files(text_lane="qwen38-flash.service")
        self.assertEqual(b.run("text_lane_back image"), "")
        self.assertEqual(b.run("text_lane_home image"), "qwen38-flash.service")
        self.assertEqual(Box(units=("27b", "flash"), unready=("27b", "flash")).run("text_lane_home"), "qwen38-sglang.service")
        self.assertEqual(Box(units=("image",)).run("text_lane_home image"), "")

    def test_a_lane_whose_unit_is_gone_gets_no_boot_however_ready_its_files(self):
        b = Box(units=("27b", "image"), unready=("27b",)).files(text_lane="qwen38-flash.service")
        fixture.put_ready(b.units, b.cfg, b.d / "hf", ["flash"])        # its launcher and checkpoint stay
        (b.units / "qwen38-flash.service").unlink()                      # its unit went
        self.assertEqual(b.run("text_lane_back image"), "")

    def test_a_lane_serving_older_files_is_told(self):
        b = Box()
        unit, runtime = b.units / "qwen38-image.service", b.cfg / "runtime-changed"
        runtime.write_text("")
        started = int(time.time()) - 100
        (b.bin / "systemctl").write_text(
            "#!/bin/bash\n"
            'case "$*" in *ActiveState*) echo "${STATE:-active}";; '
            f'*ExecMainStartTimestamp*) echo "@{started}";; esac\n')
        older = f'lane_serves_older qwen38-image.service "{unit}" "{runtime}" "{b.cfg}/absent" && echo OLDER || echo SAME'
        for f in (unit, runtime):
            os.utime(f, (started - 50, started - 50))
        self.assertEqual(b.run(older), "SAME")
        for f in (unit, runtime):                        # either one newer than the start is enough
            with self.subTest(newer=f.name):
                os.utime(f, (started + 50, started + 50))
                self.assertEqual(b.run(older), "OLDER")
                self.assertEqual(b.run("STATE=inactive " + older), "SAME", "a lane that does not serve serves nothing older")
                os.utime(f, (started - 50, started - 50))

    def test_stale_since_is_true_for_a_service_that_does_not_serve(self):
        # install.sh's own (the proxy's), moved here: it restarts a service that is down, or
        # that serves files older than these
        b = Box()
        unit = b.units / "qwen38-keepalive.service"
        unit.write_text("[Service]\n")
        started = int(time.time()) - 100
        (b.bin / "systemctl").write_text(
            "#!/bin/bash\n"
            'case "$*" in *ActiveState*) echo "${STATE:-active}";; '
            f'*ExecMainStartTimestamp*) echo "${{STARTED-@{started}}}";; esac\n')
        stale = f'stale_since qwen38-keepalive.service "{unit}" && echo STALE || echo FRESH'
        os.utime(unit, (started - 50, started - 50))
        self.assertEqual(b.run(stale), "FRESH")
        self.assertEqual(b.run("STATE=inactive " + stale), "STALE")
        self.assertEqual(b.run("STARTED= " + stale), "STALE", "no start time read: restarted, as before")
        os.utime(unit, (started + 50, started + 50))
        self.assertEqual(b.run(stale), "STALE")


class EverySequenceOfSwitches(unittest.TestCase):
    """Every sequence of lanes up to six long (9,330) that starts on a text lane (the box's first install does), and every
    one up to five long that goes through the Qwen4 35B-A3B lane (1,246), switched through switch-model.sh's own notes:
    install.sh resolves the last text lane served, the record keeps the lane noted before it and the box's SGLang lane,
    and the uninstall of the side lane at boot, Bolt's included, gives the boot back to the lane the model says."""

    LANES = ("27b", "flash", "image", "video", "kolibri", "nemotron", "nemotron-super")
    TEXT = ("27b", "flash", "nemotron", "qwen4-35b")

    @staticmethod
    def steps(b, seq):
        """One sequence's lines: each switch's own, then the box boots the next lane."""
        boot = lambda lane: f'printf "%s\\n" {UNIT[lane]} > "{b.d}/enabled"\n'
        steps = [boot(seq[0]), f'text_lane_note "{UNIT[seq[0]]}"\n']   # the first install notes its lane
        for nxt in seq[1:]:
            if nxt in SIDES:
                steps.append(NOTES[nxt])            # noted while the lane it leaves still boots
            elif nxt == "qwen4-35b":
                steps.append(QWEN4_NOTE)            # the Qwen4 lane's switch notes the lane it leaves, and exits
            else:
                steps.append(f'TARGET_UNIT_NAME="{UNIT[nxt]}"\ntext_lane_note "$TARGET_UNIT_NAME"\n')
            steps.append(boot(nxt))
        steps.append(RESOLVE + 'echo "R=$TEXT_LANE_LAST"\necho "S=$(text_lane_sglang)"\necho "P=$(text_lane_before)"\n')
        if seq[-1] in ("nemotron", "qwen4-35b"):
            # Bolt's uninstall and the Qwen4 lane's remove their unit before they give the boot back (vlane_uninstall_unit):
            # put aside, then put back for the next sequence (a subshell keeps no file: removed there, it was gone for all
            # the next ones)
            u = f'{b.units}/{UNIT[seq[-1]]}'
            steps.append(f'mv "{u}" "{u}.away"\necho "B=$(text_lane_back {seq[-1]})"\nmv "{u}.away" "{u}"\n')
        elif seq[-1] in SIDES:
            steps.append(f'echo "B=$(text_lane_back {seq[-1]})"\n')
        return "".join(steps)

    def replay(self, seqs):
        """Many sequences in one shell, each in a subshell of its own that starts on a fresh box (no
        text lane noted): the same lines, a fork each where it was a bash each, which took 450 s of
        the offline step on the reference box (2026-10-24). A failing line fails the shell, as it
        failed the one-sequence shell before."""
        b = Box(units=self.LANES + ("qwen4-35b",))
        fresh = " ".join(f'"{b.cfg}/{n}"' for n in ("text-lane", "text-lane-sglang", "text-lane-before"))
        body = "".join(f'echo "SEQ={i}"\n(\nrm -f {fresh}\n{self.steps(b, seq)})\n' for i, seq in enumerate(seqs))
        out, cur = {}, None
        for ln in b.run(body, timeout=900).splitlines():
            if ln.startswith("SEQ="):
                cur = int(ln[4:])
                out[cur] = {}
            elif "=" in ln and cur is not None:
                k, v = ln.split("=", 1)
                out[cur][k] = v
        return [(out[i]["R"], out[i].get("B"), out[i].get("S"), out[i].get("P")) for i in range(len(seqs))]

    @classmethod
    def model(cls, seq):
        """The record, the lane before it and the SGLang lane once the sequence is played: a switch to the 27B or the
        flash notes that lane; one to Bolt or to the Qwen4 lane, text lanes whose uninstall gives the boot back, notes the
        text lane it leaves; one to a side lane notes the text lane at boot. A lane noted over another keeps that one as
        the lane before it, of any engine, and the last 27B or flash noted is the SGLang lane (v1.63.4)."""
        record, before, sglang = UNIT[seq[0]], "", UNIT[seq[0]]
        for boot, nxt in zip(seq, seq[1:]):
            noted = UNIT[nxt] if nxt in ("27b", "flash") else UNIT[boot] if boot in cls.TEXT else None
            if noted and noted != record:
                before, record = record, noted
            if noted in (UNIT["27b"], UNIT["flash"]):
                sglang = noted
        return record, before, sglang

    @classmethod
    def given(cls, seq):
        """The text lane the uninstall of the side lane at boot gives the boot back to, every unit there and able to
        start: the one noted, but for Bolt's or the Qwen4 lane's own uninstall when the record names that lane (loaded
        again over a side lane), where its unit is gone: the lane before it, else the SGLang lane."""
        record, before, sglang = cls.model(seq)
        if seq[-1] in ("nemotron", "qwen4-35b") and record == UNIT[seq[-1]]:
            return before if before and before != UNIT[seq[-1]] else sglang
        return record

    def test_every_sequence(self):
        def walk(lanes, longest, must=None):
            for length in range(2, longest + 1):
                for tail in itertools.product(lanes, repeat=length - 1):
                    seq = (("flash", "27b")[length % 2],) + tail
                    if not any(a == b for a, b in zip(seq, seq[1:])) and (must is None or must in tail):
                        yield seq
        seqs = list(walk(self.LANES, 6)) + list(walk(self.LANES + ("qwen4-35b",), 5, must="qwen4-35b"))
        self.assertEqual(len(seqs), 9330 + 1246)
        chunks = [seqs[i::4] for i in range(4)]       # four shells, each its own box
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(self.replay, chunks))
        bad = []
        for chunk, res in zip(chunks, results):
            for seq, (resolved, back, sglang, before) in zip(chunk, res):
                record, want_before, sgl = self.model(seq)
                if (resolved, sglang, before) != (record, sgl, want_before) or back not in (None, self.given(seq)):
                    bad.append((seq, (resolved, back, sglang, before), (record, self.given(seq), sgl, want_before)))
        self.assertEqual(bad[:5], [], f"{len(bad)} of {len(seqs)} sequences")


if __name__ == "__main__":
    unittest.main()

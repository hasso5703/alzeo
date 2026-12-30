#!/usr/bin/env python3
"""dashboard/box-setting.py (v1.73.0): the box's own settings of the cockpit's Machine view, done as root. What it writes is a
kernel setting or a line of /etc/fstab, so each verb runs here on a tree of the test's own, never on the machine's."""
import importlib.util
import itertools
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

REPO = pathlib.Path(__file__).resolve().parents[1]
BOX = REPO / "dashboard" / "box-setting.py"
SUDOERS = (REPO / "dashboard" / "sudoers-cockpit.template").read_text()
DISK = {"target": "/mnt/ssd", "source": "/dev/sda1", "uuid": "76e5b157-e9f6", "fstype": "ext4", "label": "models", "size": "1.8T"}
SYSTEM = ("# /etc/fstab\nUUID=root / ext4 errors=remount-ro 0 1\n/dev/disk/by-uuid/efi /boot/efi vfat defaults 0 1\n/swap.img\tnone\tswap\tsw\t0\t0\n")
# a GB10: ten cores that go up to 3,900 MHz, ten to 2,808
CORES = {**{n: (338_000, 2_808_000) for n in (*range(5), *range(10, 15))}, **{n: (1_378_000, 3_900_000) for n in (*range(5, 10), *range(15, 20))}}


class Case(unittest.TestCase):
    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="box-setting-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        for n, (low, high) in CORES.items():
            p = self.t / f"sys/devices/system/cpu/cpufreq/policy{n}"
            p.mkdir(parents=True)
            for f, v in (("cpuinfo_min_freq", low), ("cpuinfo_max_freq", high), ("scaling_max_freq", high)):
                (p / f).write_text(f"{v}\n")
        (self.t / "sys/kernel/mm/lru_gen").mkdir(parents=True)
        (self.t / "sys/kernel/mm/lru_gen/min_ttl_ms").write_text("0\n")
        (self.t / "etc/systemd/system").mkdir(parents=True)
        self.cache = self.t / ".cache/huggingface"
        self.cache.mkdir(parents=True)
        # the three programs of the system it runs, of the test's own: findmnt says the disk of the folder it is asked for, and
        # how many faults /etc/fstab has, one line of "faults" at each question
        (self.t / "usr/bin").mkdir(parents=True)
        self.tool("findmnt", f"""case "$*" in
  *--verify*) head -1 {self.t}/faults; sed -i 1d {self.t}/faults ;;
  *) for a; do [ "$b" = -T ] && t=$a; b=$a; done; cat "{self.t}/disks$t" 2>/dev/null ;;
esac""")
        self.tool("systemctl", f"""echo "$*" >> {self.t}/systemctl.log
[ "$1" != is-active ] || cat {self.t}/active 2>/dev/null || echo inactive""")
        self.tool("systemd-escape", 'exec /usr/bin/systemd-escape "$@"')
        self.faults("Success, no errors or warnings detected")
        self.fstab(SYSTEM)

    def tool(self, name, body):
        p = self.t / "usr/bin" / name
        p.write_text(f"#!/bin/sh\n{body}\n")
        p.chmod(0o755)

    def faults(self, *said):
        (self.t / "faults").write_text("\n".join(said) + "\n")

    def asked(self):
        """What systemd was told since the last time, but for the questions."""
        log = self.t / "systemctl.log"
        said = [ln for ln in log.read_text().splitlines() if not ln.startswith("is-")] if log.exists() else []
        log.unlink(missing_ok=True)
        return said

    def fstab(self, text=None):
        p = self.t / "etc/fstab"
        if text is not None:
            p.write_text(text)
        return p.read_text()

    def run_it(self, *a, disk=None, code=0, at=None):
        """The program, on a box whose models (at, the cache of the person who asks unless said) are on this disk."""
        shutil.rmtree(self.t / "disks", ignore_errors=True)
        if disk:
            f = pathlib.Path(f"{self.t}/disks{at or self.cache}")
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps({"filesystems": [disk]}))
        r = subprocess.run([sys.executable, "-I", str(BOX), *a], capture_output=True, text=True, timeout=60,
                           env={"PATH": "/usr/bin:/bin", "QWEN38_BOX_ROOT": str(self.t)})
        self.assertEqual(r.returncode != 0, code != 0, r.stdout + r.stderr)
        return json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else r.stderr

    def limits(self):
        return {n: int((self.t / f"sys/devices/system/cpu/cpufreq/policy{n}/scaling_max_freq").read_text()) for n in CORES}

    def ttl(self):
        return int((self.t / "sys/kernel/mm/lru_gen/min_ttl_ms").read_text())


class TheProcessorsClock(Case):
    def test_limit_summary_cannot_hide_a_lower_limit_on_one_fast_core(self):
        state = self.run_it("state")["cpu"]
        self.assertIs(state["policies_match"], True)
        path = self.t / "sys/devices/system/cpu/cpufreq/policy5/scaling_max_freq"
        path.write_text("2808000")
        lower = self.run_it("state")["cpu"]
        self.assertEqual(lower["limits_mhz"], state["limits_mhz"])
        self.assertIs(lower["policies_match"], False)
        path.unlink()
        self.assertIs(self.run_it("state")["cpu"]["policies_match"], False)

    def test_each_core_is_limited_and_never_over_what_it_can_do(self):
        for mhz in (3400, 3000, 2600):
            with self.subTest(mhz=mhz):
                said = self.run_it("cpu-max", str(mhz))
                self.assertEqual(self.limits(), {n: min(high, mhz * 1000) for n, (_, high) in CORES.items()})
                self.assertEqual((said["cpu"]["chosen"], said["cpu"]["cores_mhz"], max(said["cpu"]["limits_mhz"])), (str(mhz), [3900, 2808], mhz))

    def test_none_gives_each_core_its_own_highest_clock_back(self):
        self.run_it("cpu-max", "2600")
        self.assertEqual(self.run_it("cpu-max", "none")["cpu"]["chosen"], "none")
        self.assertEqual(self.limits(), {n: high for n, (_, high) in CORES.items()})

    def test_a_reboot_loses_it_and_its_unit_sets_it_again(self):
        self.run_it("cpu-max", "3000")
        self.run_it("anti-freeze", "on")
        for n, (_, high) in CORES.items():
            (self.t / f"sys/devices/system/cpu/cpufreq/policy{n}/scaling_max_freq").write_text(str(high))
        (self.t / "sys/kernel/mm/lru_gen/min_ttl_ms").write_text("0")
        self.run_it("apply")
        self.assertEqual((max(self.limits().values()), self.ttl()), (3_000_000, 1000))
        self.assertEqual(self.asked(), ["enable qwen38-box-settings.service"] * 2)
        # and what is no longer chosen is not
        self.run_it("cpu-max", "none")
        self.run_it("anti-freeze", "off")
        self.assertEqual(self.asked(), ["enable qwen38-box-settings.service", "disable qwen38-box-settings.service"])
        self.run_it("apply")
        self.assertEqual((max(self.limits().values()), self.ttl()), (3_900_000, 0))

    def test_what_is_chosen_for_the_disk_is_kept_with_the_rest(self):
        self.run_it("models-disk", "on", disk=DISK)
        self.run_it("cpu-max", "3000")
        self.run_it("cpu-max", "none")
        self.assertEqual(self.asked()[-1], "disable qwen38-box-settings.service", "nothing to set at boot")
        self.run_it("models-disk", "off", disk=DISK)
        self.assertEqual(self.fstab(), SYSTEM, "it still knew there was no line")

    def test_the_guard_is_a_service_of_systemds(self):
        for value, verb in (("off", "disable"), ("on", "enable")):
            self.run_it("memory-guard", value)
            self.assertEqual(self.asked(), [f"{verb} --now qwen38-memory-guard.service"])

    def test_a_file_of_choices_it_cannot_read_sets_nothing(self):
        for text in ("{", "[]", '{"cpu_max": "99999", "anti_freeze": "yes"}', '{"cpu_max": 3000}'):
            with self.subTest(text=text):
                (self.t / "etc/qwen38-box.json").write_text(text)
                self.run_it("apply")
                self.assertEqual((max(self.limits().values()), self.ttl()), (3_900_000, 0))


class TheAntiFreeze(Case):
    def test_on_and_off(self):
        self.assertEqual(self.run_it("anti-freeze", "on")["anti_freeze"], {"chosen": True, "ms": 1000})
        self.assertEqual(self.ttl(), 1000)
        self.assertEqual(self.run_it("anti-freeze", "off")["anti_freeze"], {"chosen": False, "ms": 0})
        self.assertEqual(self.ttl(), 0)

    def test_a_kernel_without_it_says_so(self):
        shutil.rmtree(self.t / "sys/kernel/mm/lru_gen")
        self.assertIn("this kernel has no such setting", self.run_it("anti-freeze", "on", code=1))
        self.assertIsNone(self.run_it("state")["anti_freeze"])


class TheModelsDisk(Case):
    WANTED = {"nofail", "x-systemd.automount", "x-systemd.device-timeout=30s"}

    def line(self, target="/mnt/ssd"):
        found = [ln.split() for ln in self.fstab().splitlines() if not ln.startswith("#") and ln.split()[1:2] == [target]]
        self.assertEqual(len(found), 1, self.fstab())
        return found[0]

    def test_a_disk_with_no_line_gets_one_by_its_uuid_and_the_systems_lines_do_not_move(self):
        self.assertFalse(self.run_it("state", disk=DISK)["models_disk"]["auto"])
        self.assertTrue(self.run_it("models-disk", "on", disk=DISK)["models_disk"]["auto"])
        f = self.line()
        self.assertEqual((f[0], f[2], f[4:]), ("UUID=76e5b157-e9f6", "ext4", ["0", "0"]), "no check of the disk is added to a boot")
        self.assertLessEqual({*self.WANTED, "nosuid", "nodev"}, set(f[3].split(",")), "as the desktop mounts it")
        self.assertEqual(self.asked(), ["daemon-reload"])
        self.assertTrue(self.fstab().startswith(SYSTEM))
        kept = list((self.t / "etc").glob("fstab.before-qwen38-*"))
        self.assertEqual([p.read_text() for p in kept], [SYSTEM], "the file as it was")

    def test_the_line_it_has_keeps_its_own_options_whatever_they_were(self):
        """Every mix of the options, in any order, and the fields fstab lets one leave out."""
        own = ("noatime", "nofail", "x-systemd.automount", "x-systemd.device-timeout=5", "user")
        for n in range(len(own) + 1):
            for options in itertools.permutations(own, n) if n <= 2 else itertools.combinations(own, n):
                for rest in ((" 0 2", ["0", "2"]), ("", ["0", "0"])):
                    with self.subTest(options=options, rest=rest):
                        self.fstab(SYSTEM + f"LABEL=models /mnt/ssd ext4 {','.join(options) or 'defaults'}{rest[0]}\n# the end\n")
                        self.run_it("models-disk", "on", disk=DISK)
                        f = self.line()
                        have = f[3].split(",")
                        self.assertEqual((f[0], f[1], f[2], f[4:]), ("LABEL=models", "/mnt/ssd", "ext4", rest[1] if rest[0] or set(own[1:4]) - set(options) else []))
                        self.assertEqual(len(have), len(set(have)), have)
                        self.assertLessEqual({"nofail", "x-systemd.automount"}, set(have))
                        self.assertLessEqual({"noatime", "user"} & set(options), set(have))
                        self.assertEqual([o for o in have if o.startswith("x-systemd.device-timeout")],
                                         ["x-systemd.device-timeout=" + ("5" if own[3] in options else "30s")], "a wait of the owner's stays")
                        self.assertTrue(self.fstab().startswith(SYSTEM) and self.fstab().endswith("\n# the end\n"))
                        before = self.fstab()
                        self.run_it("models-disk", "on", disk=DISK)
                        self.assertEqual(self.fstab(), before, "twice is once")

    def test_off_gives_the_line_back_and_a_box_that_starts_without_the_disk(self):
        for own, back in (("", ""),                                    # no line before: none after
                          ("LABEL=models /mnt/ssd ext4 noatime 0 2\n", "LABEL=models\t/mnt/ssd\text4\tnoatime,nofail\t0\t2\n"),
                          ("LABEL=models /mnt/ssd ext4\n", "LABEL=models\t/mnt/ssd\text4\tdefaults,nofail\n"),
                          ("LABEL=models /mnt/ssd ext4 noauto,user 0 0\n", "LABEL=models\t/mnt/ssd\text4\tnoauto,user,nofail\t0\t0\n"),
                          # by itself before this ever ran: turned off, its other options stay
                          ("LABEL=models /mnt/ssd ext4 nofail,x-systemd.automount,x-systemd.idle-timeout=60 0 0\n",
                           "LABEL=models\t/mnt/ssd\text4\tnofail,x-systemd.idle-timeout=60\t0\t0\n")):
            with self.subTest(own=own):
                self.fstab(SYSTEM + own)
                self.run_it("models-disk", "on", disk=DISK)
                self.assertFalse(self.run_it("models-disk", "off", disk=DISK)["models_disk"]["auto"])
                self.assertEqual(self.fstab(), SYSTEM + back)
        # a line its owner changed since is theirs
        self.fstab(SYSTEM)
        self.run_it("models-disk", "on", disk=DISK)
        self.fstab(self.fstab().replace("defaults,noatime", "defaults,relatime"))
        self.run_it("models-disk", "off", disk=DISK)
        self.assertEqual(self.line()[3], "defaults,relatime,nosuid,nodev,nofail")

    def test_a_mount_point_said_with_a_bar_is_the_same_one(self):
        """The bar a shell adds: a second line was written, which systemd does not read, and the page said that the box started
        without its disk (review of v1.73.0)."""
        self.fstab(SYSTEM + "LABEL=models /mnt/ssd/ ext4 defaults 0 2\n")
        self.assertFalse(self.run_it("state", disk=DISK)["models_disk"]["auto"])
        self.assertTrue(self.run_it("models-disk", "on", disk=DISK)["models_disk"]["auto"])
        self.assertEqual(self.line("/mnt/ssd/")[3], "defaults,nofail,x-systemd.automount,x-systemd.device-timeout=30s")
        self.assertEqual(len(self.fstab().splitlines()), len(SYSTEM.splitlines()) + 1)

    def test_two_lines_for_one_folder_are_the_owners_to_sort_out(self):
        two = SYSTEM + "LABEL=a /mnt/ssd ext4 defaults 0 2\nLABEL=b /mnt/ssd/ ext4 nofail 0 2\n"
        self.fstab(two)
        for on in ("on", "off"):
            self.assertIn("/etc/fstab has 2 lines for /mnt/ssd: the system reads the first alone", self.run_it("models-disk", on, disk=DISK, code=1))
            self.assertEqual(self.fstab(), two)

    def test_the_line_is_changed_and_not_a_copy_of_it_in_a_comment(self):
        line = "LABEL=models /mnt/ssd ext4 defaults 0 2"
        self.fstab(f"{SYSTEM}#{line}\n{line}\n")
        self.run_it("models-disk", "on", disk=DISK)
        self.assertIn(f"\n#{line}\n", self.fstab())
        self.assertIn("x-systemd.automount", self.line()[3])

    def test_a_fault_that_was_there_is_no_fault_of_this_and_a_new_one_is_undone(self):
        """findmnt --verify counts a disk that is not plugged in as a fault, and the folder of a NAS that is not there."""
        self.faults("0 parse errors, 2 errors, 1 warning", "0 parse errors, 2 errors, 1 warning")
        self.assertTrue(self.run_it("models-disk", "on", disk=DISK)["models_disk"]["auto"])
        self.fstab(SYSTEM)
        self.asked()
        self.faults("0 parse errors, 1 error, 0 warnings", "1 parse error, 1 error, 0 warnings")
        self.assertIn("the one before is back", self.run_it("models-disk", "on", disk=DISK, code=1))
        self.assertEqual((self.fstab(), self.asked()), (SYSTEM, []))

    def test_what_a_line_by_its_uuid_would_mount_elsewhere_gets_none(self):
        """A folder of a disk mounted where the models are (a bind mount, a btrfs subvolume)."""
        disk = {**DISK, "source": "/dev/sda1[/models]"}
        self.assertIsNone(self.run_it("state", disk=disk)["models_disk"])
        self.fstab(SYSTEM + "UUID=76e5b157-e9f6 /mnt/ssd btrfs subvol=models 0 0\n")
        self.assertTrue(self.run_it("models-disk", "on", disk={**disk, "fstype": "btrfs"})["models_disk"]["auto"], "its owner's line says which")

    def test_the_folder_the_lanes_read_is_the_one_looked_at(self):
        """A box installed with HF_CACHE elsewhere: its units name the folder."""
        elsewhere = self.t / "media/disk/hf"
        elsewhere.mkdir(parents=True)
        for text in (f"ExecStart=/bin/bash -c 'exec docker run --rm \\\n  -v {elsewhere}:/root/.cache/huggingface x'\n", f"Environment=HF_HOME={elsewhere}\n"):
            with self.subTest(text=text):
                (self.t / "etc/systemd/system/qwen38-image.service").write_text("[Service]\n# -v /nowhere:/root/.cache/huggingface\n" + text)
                self.assertEqual(self.run_it("state", disk=DISK, at=elsewhere)["models_disk"]["mount"], "/mnt/ssd")

    def test_it_says_when_systemd_waits_for_the_disk_already(self):
        """A disk that is mounted cannot be waited for: from the next boot alone."""
        self.assertEqual({k: self.run_it("state", disk=DISK)["models_disk"][k] for k in ("auto", "boot", "now")}, {"auto": False, "boot": False, "now": False})
        self.run_it("models-disk", "on", disk=DISK)
        self.assertEqual({k: self.run_it("state", disk=DISK)["models_disk"][k] for k in ("auto", "boot", "now")}, {"auto": True, "boot": True, "now": False})
        (self.t / "active").write_text("active\n")
        self.assertTrue(self.run_it("state", disk=DISK)["models_disk"]["now"])

    def test_a_folder_with_a_space_in_its_name(self):
        disk = {**DISK, "target": "/media/me/My Passport"}
        self.run_it("models-disk", "on", disk=disk)
        self.assertEqual(self.line("/media/me/My\\040Passport")[2], "ext4")
        self.assertTrue(self.run_it("state", disk=disk)["models_disk"]["auto"], "its own line is found again")

    def test_the_systems_own_disk_and_one_without_links_are_never_touched(self):
        """Hugging Face's cache is made of links, which exFAT and NTFS have not."""
        for disk in (None, *({**DISK, "target": t} for t in ("/", "/boot", "/boot/efi", "/home", "/usr", "/var/lib/docker", "/etc")),
                     {**DISK, "uuid": None}, {**DISK, "fstype": "exfat"}, {**DISK, "fstype": "ntfs3"}):
            with self.subTest(disk=disk):
                self.assertIsNone(self.run_it("state", disk=disk)["models_disk"])
                self.assertIn("nothing to set", self.run_it("models-disk", "on", disk=disk, code=1))
                self.assertEqual(self.fstab(), SYSTEM)


class TheCockpitsSandbox(unittest.TestCase):
    """The cockpit's unit has ProtectSystem=full: /etc is read-only to what it starts with sudo too. Every setting chosen in the
    page ended on "Read-only file system" (the reference box, 2026-12-25), where the same command in a terminal was made."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("box_setting_sandbox", BOX)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        self.assertIn("ProtectSystem=full", (REPO / "dashboard/qwen38-dashboard.service.template").read_text())

    def ask(self, a, inside, root=True):
        """What main() hands over to process 1's view of the files, None when it goes on where it is."""
        ino = {"/proc/self/ns/mnt": 1 if inside else 2, "/proc/1/ns/mnt": 2}
        on = types.SimpleNamespace(st_ino=0)
        with unittest.mock.patch.multiple(self.m, TEST=None, set_cpu_max=on_way, set_anti_freeze=on_way, set_models_disk=on_way, run=on_way), \
                unittest.mock.patch.object(self.m.os, "geteuid", lambda: 0 if root else 1000), \
                unittest.mock.patch.object(self.m.os, "stat", lambda p: types.SimpleNamespace(st_ino=ino[p]) if p in ino else on), \
                unittest.mock.patch.object(self.m.os, "execv", side_effect=SystemExit) as gone:
            with self.assertRaises((SystemExit, GoesOn)):
                self.m.main(a)
        return gone.call_args and gone.call_args.args

    def test_every_setting_is_made_in_the_boxs_own_view_of_its_files(self):
        for a in (["cpu-max", "3000"], ["cpu-max", "none"], ["anti-freeze", "on"], ["memory-guard", "off"], ["models-disk", "on"]):
            with self.subTest(a):
                self.assertEqual(self.ask(a, inside=True), ("/usr/bin/nsenter", [
                    "nsenter", "--mount=/proc/1/ns/mnt", "/usr/bin/python3", "-I", str(BOX), *a]))
                self.assertIsNone(self.ask(a, inside=False), "in it already: once, not for ever")

    def test_a_word_it_does_not_take_goes_nowhere(self):
        self.assertIsNone(self.ask(["cpu-max", "9000"], inside=True))


class GoesOn(Exception):
    """A setting about to be made where the program is."""


def on_way(*_a, **_k):
    raise GoesOn


class WhatItTakes(Case):
    def test_anything_else_is_refused_and_changes_nothing(self):
        for a in ((), ("cpu-max",), ("cpu-max", "9999"), ("cpu-max", "3000", "x"), ("anti-freeze", "1"), ("models-disk", "/etc"), ("state", "x"),
                  ("apply", "x"), ("--help",), ("cpu-max", "3000;id")):
            with self.subTest(a=a):
                self.run_it(*a, disk=DISK, code=1)
                self.assertEqual((self.fstab(), self.ttl(), max(self.limits().values())), (SYSTEM, 0, 3_900_000))

    def test_the_tree_of_a_test_is_never_one_for_root(self):
        self.assertIn('TEST = os.geteuid() != 0 and os.environ.get("QWEN38_BOX_ROOT")', BOX.read_text())
        self.assertNotEqual(os.geteuid(), 0, "these tests are not run by root")

    def test_the_cockpit_and_its_sudoers_name_each_line_whole_and_no_other(self):
        text = (REPO / "dashboard" / "cockpit.py").read_text()
        block = text[text.index("BOX_SETTING_SAYS = {"):text.index("BOX_SETTINGS = tuple")]
        named = set(re.findall(r'"((?:cpu-max|anti-freeze|memory-guard|models-disk) \w+)"', block)) | {
            f"cpu-max {m}" for m in re.search(r'for m in \(([^)]*)\)', block)[1].replace('"', "").split(", ")}
        allowed = set(re.findall(r"^__USER__ ALL=\(root\) NOPASSWD: /usr/bin/python3 -I /usr/local/lib/qwen38/box-setting\.py (.+)$", SUDOERS, re.M))
        self.assertEqual(allowed, named)
        self.assertEqual(len(allowed), 10)
        for line in sorted(allowed):
            with self.subTest(line=line):
                self.run_it(*line.split(), disk=DISK)


if __name__ == "__main__":
    unittest.main(verbosity=2)

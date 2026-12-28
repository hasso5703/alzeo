#!/usr/bin/env python3
"""The head of a main lane's start (lanes/lane-head.sh, v1.70.2). Each main unit started again every 15 s, for good, when
its start could not succeed: 26 times on the reference box between 2026-11-30 and 2026-12-24, 18 for a user whose box
held its memory elsewhere. The head runs first in the unit's ExecStart, where an exit 78 is not started again: it stops a
start when its engine stopped twice in a row while it loaded, or kept stopping within seconds for 10 minutes, before it
answered (the lane notes itself how long its engine lived and that it answered: a watcher asks the engine's health URL
and writes a witness tied to the start), when its port is taken by another program, and when its guard gave up at this
same start. A start by hand, a Load or a boot (NRestarts at 0) starts from zero.
These run the head as written against a fake systemctl, a fake curl or a real HTTP server, and a fake ss."""
import http.server
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import localports  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
HEAD = REPO / "lanes" / "lane-head.sh"
UNIT = "qwen38-test.service"
URL = "http://127.0.0.1:30000/health"


class Head:
    def __init__(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="lane-head-"))
        self.state = self.t / "state"
        self.restarts(0)
        self.uptime(5000)
        self.script("systemctl", f'[ "$3" = NRestarts ] && cat {self.t}/nrestarts')
        self.answers(False)
        self.script("ss", "exit 0")

    def script(self, name, body):
        p = self.t / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)
        return p

    def restarts(self, n):
        (self.t / "nrestarts").write_text(f"{n}\n")

    def uptime(self, s):
        """The box's uptime, the clock the head counts with: no NTP step at boot moves it."""
        (self.t / "uptime").write_text(f"{s}.42 9999.00\n")

    def lived(self, inv, began, secs):
        """The start before this one: begun at that uptime, its engine last seen alive secs later, never answered."""
        d = self.state / UNIT
        d.mkdir(parents=True, exist_ok=True)
        (d / "run").write_text(f"{inv} {began}\n")
        (d / "alive").write_text(f"{inv} {began + secs}\n")

    def answers(self, yes):
        """The fake curl: it says the engine answers while the file "up" is there, and notes the URL it was given."""
        (self.t / "up").unlink(missing_ok=True)
        if yes:
            (self.t / "up").write_text("")
        self.script("curl", f'for a in "$@"; do :; done; echo "$a" >> {self.t}/asked; [ -f {self.t}/up ]')

    def run(self, inv, *cmd, extra=None, url=URL, head=HEAD, unit=UNIT):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.t), "QWEN38_LANE_STATE": str(self.state),
               "QWEN38_HEAD_SYSTEMCTL": str(self.t / "systemctl"), "QWEN38_HEAD_CURL": str(self.t / "curl"),
               "QWEN38_HEAD_SS": str(self.t / "ss"), "QWEN38_HEAD_POLL_S": "1", "QWEN38_HEAD_PORT_WAIT_S": "0",
               # the watcher ends within the test (on a box, it ends with its unit)
               "QWEN38_HEAD_WATCH_S": "8", "QWEN38_HEAD_UPTIME": str(self.t / "uptime"),
               **({"INVOCATION_ID": inv} if inv else {}), **(extra or {})}
        args = ["bash", str(head), unit, url] + (["--", *cmd] if cmd else [])
        r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def file(self, name):
        p = self.state / UNIT / name
        return p.read_text().strip() if p.exists() else None

    def wait_for(self, name, secs=8):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if self.file(name):
                return self.file(name)
            time.sleep(0.2)
        return self.file(name)

    def wait_witness(self, inv, secs=8):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if (self.file("answered") or "").split()[:1] == [inv]:
                return True
            time.sleep(0.2)
        return False

    def done(self):
        time.sleep(0.1)
        shutil.rmtree(self.t, ignore_errors=True)


INV = ["a" * 32, "b" * 32, "c" * 32, "d" * 32]
# the lives these tests write are not written over by the head's own watcher
NO_WATCH = {"QWEN38_HEAD_WATCH_S": "0"}


class TheHead(unittest.TestCase):
    def setUp(self):
        self.h = Head()
        self.addCleanup(self.h.done)

    def test_interrupted_command_publication_stops_only_its_lane(self):
        config = self.h.t / "config"
        pending = config / "pending"
        pending.mkdir(parents=True)
        head = config / HEAD.name
        head.write_bytes(HEAD.read_bytes())
        proof = "1" * 64 + "\n"
        sgl, flash = "qwen38-sglang.service", "qwen38-flash.service"
        for unit, other in ((sgl, flash), (flash, sgl)):
            with self.subTest(unit=unit):
                marker = pending / (unit + ".base")
                marker.write_text("applying\n" + proof)
                for cmd in ((), ("/bin/echo", "engine started")):
                    rc, out = self.h.run("", *cmd, head=head, unit=unit)
                    self.assertEqual(rc, 78, out)
                    self.assertIn("./install.sh", out)
                    self.assertNotIn("engine started", out)
                self.assertEqual(self.h.run("", head=head, unit=other)[0], 0)
                marker.write_text(proof)
                self.assertEqual(self.h.run("", head=head, unit=unit)[0], 0)
                marker.unlink()
                # Older cockpits may drop all pending files during recovery.
                active = config / (".start-" + unit) / "applying"
                active.mkdir()
                self.assertEqual(self.h.run("", head=head, unit=unit)[0], 78)
                self.assertEqual(self.h.run("", head=head, unit=other)[0], 0)
                active.rmdir()
                self.assertEqual(self.h.run("", head=head, unit=unit)[0], 0)
                active.symlink_to(config / "missing")
                self.assertEqual(self.h.run("", head=head, unit=unit)[0], 78)
                active.unlink()

    def test_managed_pair_wont_start_without_a_reliable_lock_or_watcher(self):
        config = self.h.t / "config"
        config.mkdir()
        head = config / HEAD.name
        head.write_bytes(HEAD.read_bytes())
        for unit in ("qwen38-sglang.service", "qwen38-flash.service"):
            with self.subTest(unit=unit):
                lock = config / (".start-" + unit)
                lock.symlink_to(config)
                rc, out = self.h.run(INV[0], "echo", "started", head=head, unit=unit)
                self.assertEqual(rc, 78, out)
                self.assertNotIn("started", out)
                lock.unlink()
                for extra in ({"QWEN38_HEAD_CURL": "/not/here"}, {"QWEN38_LANE_STATE": str(head)}):
                    rc, out = self.h.run(INV[0], "echo", "started", head=head, unit=unit, extra=extra)
                    self.assertEqual(rc, 78, out)
                    self.assertIn("cannot protect", out)
                    self.assertNotIn("started", out)

    def test_manual_call_with_no_watcher_does_not_pass_the_lock_to_the_command(self):
        config = self.h.t / "config"
        config.mkdir()
        head = config / HEAD.name
        head.write_bytes(HEAD.read_bytes())
        unit = "qwen38-flash.service"
        lock = config / (".start-" + unit)
        rc, out = self.h.run("", "flock", "-nx", str(lock), "echo", "started", head=head, unit=unit)
        self.assertEqual(rc, 0, out)
        self.assertIn("started", out)

    def test_it_refuses_what_it_was_not_made_for(self):
        for args in ([], [UNIT], ["sshd.service", URL], [UNIT, "/health"], [UNIT, URL, "extra"], [UNIT, URL, "--"]):
            with self.subTest(args=args):
                r = subprocess.run(["bash", str(HEAD), *args], capture_output=True, text=True, timeout=30,
                                   env={"PATH": "/usr/bin:/bin", "INVOCATION_ID": INV[0]})
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("preflight: usage: lane-head.sh", r.stderr)

    def test_after_its_checks_it_runs_the_command_it_heads_as_given(self):
        rc, out = self.h.run(INV[0], "/bin/sh", "-c", 'echo "ran with $#: $1 $2"; exit 7', "sh", "x y", "z")
        self.assertEqual(rc, 7, out)
        self.assertIn("ran with 2: x y z", out)
        rc, out = self.h.run(INV[1])
        self.assertEqual(rc, 0, out)

    def test_two_stops_in_a_row_while_it_loads_stop_it_and_a_start_by_hand_starts_from_zero(self):
        """Each try of an engine that loads reads tens of GB again: the second stop in a row ends it."""
        rc, out = self.h.run(INV[0], extra=NO_WATCH)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.h.file("run"), f"{INV[0]} 5000")
        self.h.lived(INV[0], 5000, 130)
        self.h.restarts(1); self.h.uptime(5150)
        rc, out = self.h.run(INV[1], extra=NO_WATCH)
        self.assertEqual(rc, 0, out)
        self.assertIn("preflight: qwen38-test.service starts: again, its engine stopped once before it answered "
                      "(a second time stops it)", out)
        self.h.lived(INV[1], 5150, 130)
        self.h.restarts(2); self.h.uptime(5300)
        rc, out = self.h.run(INV[2], extra=NO_WATCH)
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service gave up: its engine stopped twice in a row before it answered. "
                      "Its journal in Logs says why; a Load starts it again", out)
        self.h.restarts(0)
        rc, out = self.h.run(INV[3], extra=NO_WATCH)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.h.file("fails"), "0")

    def test_stops_within_seconds_are_tried_again_for_ten_minutes_then_stop(self):
        """A disk or docker late at boot: the engine stops within seconds, with nothing loaded, and a later try works
        (the OCR lane's nine stops of 30 s on 2026-12-04, up by itself after six minutes). Tried again every 15 s, never
        for good (second code review of v1.70.2)."""
        self.h.lived(INV[0], 5000, 20)
        for i in range(1, 13):
            began = 5000 + 45 * i
            self.h.restarts(i); self.h.uptime(began)
            rc, out = self.h.run(INV[i % 3], extra=NO_WATCH)
            self.assertEqual(rc, 0, f"try {i}: {out}")
            self.assertIn("starts: again, its engine stopped within seconds of its start (tried again for 10 minutes at "
                          "most)", out)
            self.h.lived(INV[i % 3], began, 20)
        self.h.restarts(14); self.h.uptime(5601)
        rc, out = self.h.run(INV[3], extra=NO_WATCH)
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service gave up: its engine kept stopping within seconds of its start for 10 "
                      "minutes. Its journal in Logs says why; a Load starts it again", out)
        self.h.restarts(0)
        self.assertEqual(self.h.run(INV[0], extra=NO_WATCH)[0], 0, "a start by hand starts from zero")
        self.assertFalse(self.h.file("short"))

    def test_the_wait_for_memory_is_no_part_of_the_engines_life(self):
        """The room check runs after the head and waits up to 10 minutes: two engines that stopped at once after two minutes of
        it were counted as two that stopped while they loaded, and the lane was given up at its third start instead of being
        tried for ten minutes (found in review of v1.70.2). What waited says when the engine begins."""
        def began(inv):
            env = {"PATH": "/usr/bin:/bin", "HOME": str(self.h.t), "QWEN38_LANE_STATE": str(self.h.state), "INVOCATION_ID": inv,
                   "QWEN38_HEAD_UPTIME": str(self.h.t / "uptime")}
            r = subprocess.run(["bash", str(HEAD), UNIT, "began"], capture_output=True, text=True, env=env, timeout=30)
            self.assertEqual((r.returncode, r.stdout + r.stderr), (0, ""))
        began(INV[0])                                   # no start noted yet: nothing to say
        self.assertIsNone(self.h.file("run"))
        for i in range(3):
            self.h.restarts(i); self.h.uptime(5000 + 200 * i)
            rc, out = self.h.run(INV[i], extra=NO_WATCH)
            self.assertEqual(rc, 0, out)
            self.assertEqual("stopped within seconds" in out, i > 0, out)
            self.h.uptime(5000 + 200 * i + 150)         # 150 s of wait, then the engine, which stops 5 s later
            began(INV[3])                               # another start's word is none of this one's
            self.assertEqual(self.h.file("run"), f"{INV[i]} {5000 + 200 * i}")
            began(INV[i])
            self.assertEqual(self.h.file("run"), f"{INV[i]} {5000 + 200 * i + 150}")
            (self.h.state / UNIT / "alive").write_text(f"{INV[i]} {5000 + 200 * i + 155}\n")
        self.assertEqual(self.h.file("fails"), "0")

    def test_a_stop_within_seconds_between_two_while_loading_does_not_forgive_them(self):
        self.h.lived(INV[0], 5000, 200)
        self.h.restarts(1); self.h.uptime(5215)
        self.assertEqual(self.h.run(INV[1], extra=NO_WATCH)[0], 0)
        self.h.lived(INV[1], 5215, 10)
        self.h.restarts(2); self.h.uptime(5240)
        self.assertEqual(self.h.run(INV[2], extra=NO_WATCH)[0], 0)
        self.h.lived(INV[2], 5240, 200)
        self.h.restarts(3); self.h.uptime(5455)
        rc, out = self.h.run(INV[3], extra=NO_WATCH)
        self.assertEqual(rc, 78, out)
        self.assertIn("stopped twice in a row", out)

    def test_a_stop_while_loading_ends_the_ten_minutes_of_the_quick_stops_before_it(self):
        """Its ten minutes count from the first of the quick stops in a row: one that loaded in between closes them (third
        code review of v1.70.2: a second quick stop, 25 s after its own start, gave the lane up at once)."""
        self.h.lived(INV[0], 5000, 20)
        self.h.restarts(1); self.h.uptime(5035)
        self.assertEqual(self.h.run(INV[1], extra=NO_WATCH)[0], 0)
        self.h.lived(INV[1], 5035, 700)
        self.h.restarts(2); self.h.uptime(5750)
        rc, out = self.h.run(INV[2], extra=NO_WATCH)
        self.assertEqual(rc, 0, out)
        self.assertIn("its engine stopped once before it answered", out)
        self.assertFalse(self.h.file("short"))
        self.h.lived(INV[2], 5750, 10)
        self.h.restarts(3); self.h.uptime(5775)
        rc, out = self.h.run(INV[3], extra=NO_WATCH)
        self.assertEqual(rc, 0, out)
        self.assertEqual((self.h.file("short"), self.h.file("fails")), ("5750", "1"))

    def test_the_watcher_notes_how_long_its_engine_lives(self):
        rc, out = self.h.run(INV[0])
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.h.wait_for("alive"))
        self.h.uptime(5007)
        end = time.monotonic() + 6
        while time.monotonic() < end and self.h.file("alive") != f"{INV[0]} 5007":
            time.sleep(0.2)
        self.assertEqual(self.h.file("alive"), f"{INV[0]} 5007")

    def test_an_engine_that_answered_is_started_again_as_often_as_it_stops(self):
        self.h.answers(True)
        for i, inv in enumerate(INV):
            self.h.restarts(i)
            rc, out = self.h.run(inv)
            self.assertEqual(rc, 0, out)
            self.assertNotIn("starts: again", out)
            self.assertEqual(self.h.file("fails"), "0")
            self.assertTrue(self.h.wait_witness(inv), "the witness of this start")

    def test_the_watcher_writes_the_witness_of_its_start_at_the_first_answer_only(self):
        rc, out = self.h.run(INV[0])
        self.assertEqual(rc, 0, out)
        time.sleep(2.5)
        self.assertIsNone(self.h.file("answered"), "no answer, no witness")
        self.h.answers(True)
        self.assertTrue(self.h.wait_witness(INV[0]))
        asked = (self.h.t / "asked").read_text().split()
        self.assertTrue(asked and set(asked) == {URL}, asked)

    def test_an_engine_that_listens_on_every_address_is_asked_on_the_loopback(self):
        self.h.answers(True)
        rc, out = self.h.run(INV[0], url="http://0.0.0.0:30001/v1/models")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.h.wait_witness(INV[0]))
        self.assertEqual(set((self.h.t / "asked").read_text().split()), {"http://127.0.0.1:30001/v1/models"})

    def test_a_real_http_answer_and_a_503_while_it_loads(self):
        """The watcher's curl, the box's own: a 503 (llama.cpp's and the image lanes' answer while their model loads) is
        no answer; the first 200 is."""
        codes = [503, 503, 200]

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(codes.pop(0) if len(codes) > 1 else codes[0])
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        curl = shutil.which("curl")
        if not curl:
            self.skipTest("no curl on this machine")
        rc, out = self.h.run(INV[0], url=f"http://127.0.0.1:{srv.server_port}/health", extra={"QWEN38_HEAD_CURL": curl})
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.h.wait_witness(INV[0], 12))
        self.assertEqual(codes, [200], "two 503 before the 200")

    def on_a_disk(self, command=None, options="defaults,nofail", kind=None):
        """A unit whose models are on an external disk: its cache is a link to it, /etc/fstab names it, and it is not mounted."""
        h = self.h
        disk = h.t / "ssd"
        disk.mkdir()
        (h.t / "cache").symlink_to(disk / "huggingface")
        (h.t / "fstab").write_text(f"# the system's\nUUID=1 / ext4 defaults 0 1\nUUID=2 /boot/efi vfat defaults 0 1\n/swap.img none swap sw 0 0\n"
                                   f"LABEL=models {disk} ext4 {options} 0 2\n")
        self.mount(kind)
        command = command or f"/usr/bin/docker run --rm -v {h.t}/cache:/root/.cache/huggingface x --model-path a/b"
        h.script("systemctl", f"""case "$*" in *NRestarts*) cat {h.t}/nrestarts ;; *ExecStart*) cat <<'EOF'
{{ path=/bin/bash ; argv[]=/bin/bash -c exec {command} ; ignore_errors=no }}
EOF
;; esac""")
        return {"QWEN38_HEAD_FSTAB": str(h.t / "fstab"), "QWEN38_HEAD_MOUNTS": str(h.t / "mounts"), "QWEN38_HEAD_DISK_WAIT_S": "0"}

    def mount(self, kind):
        """The kernel's list of mounts: the system's disk, and on the folder a disk ("ext4"), systemd's wait for one or none."""
        lines = ["28 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw"]
        if kind:
            lines.append(f"88 28 0:44 / {self.h.t}/ssd rw,relatime shared:40 - autofs systemd-1 rw,fd=59")
        if kind == "ext4":
            lines.append(f"99 88 8:1 / {self.h.t}/ssd rw,noatime shared:50 master:3 - ext4 /dev/sda1 rw")
            (self.h.t / "ssd" / "huggingface").mkdir(exist_ok=True)
        (self.h.t / "mounts").write_text("\n".join(lines) + "\n")

    def test_the_disk_of_its_models_not_mounted_stops_it_after_its_wait(self):
        """The reference box, 2026-12-25: the SSD's check was cut at boot, and the lane started again every 15 s."""
        for kind in (None, "autofs"):
            with self.subTest(kind=kind):
                self.setUp()
                extra = self.on_a_disk(kind=kind)
                rc, out = self.h.run("a" * 32, extra=extra)
                self.assertEqual(rc, 78, out)
                self.assertIn(f"preflight: {UNIT} gave up: the disk of its models, {self.h.t}/ssd (LABEL=models in /etc/fstab), is not mounted. "
                              f"Plug it in, or run sudo mount {self.h.t}/ssd, then Load the lane again", out)
                self.assertIsNone(self.h.file("run"), "it is no life of its engine")

    def test_a_disk_mounted_while_it_waits_lets_it_start(self):
        extra = self.on_a_disk()
        late = threading.Timer(1.5, self.mount, ("ext4",))
        late.start()
        self.addCleanup(late.join)
        rc, out = self.h.run("a" * 32, extra={**extra, "QWEN38_HEAD_DISK_WAIT_S": "30"})
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("waits for its disk: the disk of its models"), 1, out)
        self.assertIn(f"preflight: {UNIT} starts: the disk of its models is there", out)
        self.assertTrue(self.h.file("run"))

    def test_a_disk_that_is_there_says_nothing_wherever_the_unit_names_it(self):
        (self.h.t / "launch-flash.sh").write_text(f"docker run -v {self.h.t}/cache:/root/.cache/huggingface x\n")
        for command in (None, f"{self.h.t}/launch-flash.sh", f"python3 -m server --root {self.h.t}/ssd/engine"):
            with self.subTest(command=command):
                for there in (True, False):
                    shutil.rmtree(self.h.t / "ssd", ignore_errors=True)
                    (self.h.t / "cache").unlink(missing_ok=True)
                    extra = self.on_a_disk(command, kind="ext4" if there else None)
                    rc, out = self.h.run("a" * 32, extra=extra)
                    self.assertEqual((rc, "preflight:" in out), (0, False) if there else (78, True), out)

    def test_a_cache_no_disk_of_fstab_holds_is_looked_for_too(self):
        """A disk the desktop mounts when someone signs in: /etc/fstab says nothing of it, and its folder is not there."""
        extra = self.on_a_disk()
        (self.h.t / "fstab").write_text("UUID=1 / ext4 defaults 0 1\n")
        rc, out = self.h.run("a" * 32, extra=extra)
        self.assertEqual(rc, 78, out)
        self.assertIn(f"gave up: the folder of its models, {self.h.t}/ssd/huggingface, is not there: the disk that holds it is not mounted", out)
        (self.h.t / "ssd" / "huggingface").mkdir()
        self.assertEqual(self.h.run("b" * 32, extra=extra)[0], 0)

    def test_models_that_are_there_are_taken_whatever_fstab_says_of_their_folder(self):
        """A disk that went, its line left in /etc/fstab, and the models downloaded again in the same folder of the box's own disk."""
        extra = self.on_a_disk()
        (self.h.t / "ssd" / "huggingface" / "hub").mkdir(parents=True)
        self.assertEqual(self.h.run("a" * 32, extra=extra), (0, ""))
        shutil.rmtree(self.h.t / "ssd" / "huggingface" / "hub")         # the folder docker makes on the bare mount point is empty
        self.assertEqual(self.h.run("b" * 32, extra=extra)[0], 78)

    def test_a_folder_not_made_yet_is_no_disk_that_went(self):
        """The cache of an engine's kernels, deleted to be made again, on a box whose settings are behind a link: docker makes the
        folder, and the lane was refused (review of v1.73.0)."""
        h = self.h
        (h.t / "elsewhere/qwen38").mkdir(parents=True)
        (h.t / ".config").symlink_to(h.t / "elsewhere")
        extra = self.on_a_disk(f"/usr/bin/docker run --rm -v {h.t}/.config/qwen38/sglang-cache:/cache x", kind="ext4")
        self.assertEqual(h.run("a" * 32, extra=extra), (0, ""))
        shutil.rmtree(h.t / "elsewhere")                                # and the link itself leads nowhere
        rc, out = h.run("b" * 32, extra=extra)
        self.assertEqual(rc, 78, out)
        self.assertIn(f"the folder of its models, {h.t}/elsewhere/qwen38/sglang-cache, is not there", out)

    def test_every_units_own_folders_are_waited_for_and_none_of_its_containers(self):
        """Two lanes name a folder of their container's (-e HF_HOME=/tmp/hf): taken for one of the box's, it kept them from
        starting on every box (review of v1.73.0)."""
        h, waited = self.h, []
        (h.t / "cache").symlink_to(h.t / "ssd" / "huggingface")
        launch = h.t / "launch-flash.sh"
        for tpl in sorted((REPO / "systemd").glob("qwen38-*.service.template")):
            text = tpl.read_text(encoding="utf-8")
            if "/lane-head.sh " not in text:
                continue
            launch.write_text((REPO / "systemd" / "qwen38-flash-launch.sh.template").read_text(encoding="utf-8").replace("__HF_CACHE__", f"{h.t}/cache"))
            text = "\n".join(ln for ln in text.splitlines() if not ln.startswith("#")).replace("\\\n", " ").replace("$$", "$").replace("%%", "%")
            text = text.replace("__HOME__/.config/qwen38/launch-flash.sh", str(launch)).replace("__HF_CACHE__", f"{h.t}/cache")
            (h.t / "exec").write_text(next(ln for ln in text.splitlines() if ln.startswith("ExecStart="))[10:] + "\n")
            (h.t / "env").write_text(" ".join(ln[12:] for ln in text.splitlines() if ln.startswith("Environment=")) + "\n")
            h.script("systemctl", f'case "$*" in *NRestarts*) echo 0 ;; *Environment*) cat {h.t}/env ;; *ExecStart*) cat {h.t}/exec ;; esac')
            extra = {"QWEN38_HEAD_FSTAB": "/dev/null", "QWEN38_HEAD_MOUNTS": "/dev/null", "QWEN38_HEAD_DISK_WAIT_S": "0"}
            with self.subTest(unit=tpl.name):
                shutil.rmtree(h.t / "ssd", ignore_errors=True)
                rc, out = h.run("a" * 32, extra=extra)
                if rc == 78:
                    self.assertIn(f"the folder of its models, {h.t}/ssd/huggingface, is not there", out)
                    waited.append(tpl.name.split(".")[0])
                else:
                    self.assertEqual((rc, out), (0, ""))
                (h.t / "ssd" / "huggingface" / "hub").mkdir(parents=True)
                self.assertEqual(h.run("b" * 32, extra=extra), (0, ""))
        # every main lane but the one whose files are in a folder of its own (DeepSeek V4.1's)
        self.assertGreaterEqual(len(waited), 18, waited)
        self.assertIn("qwen38-qwen4-35b-fp8", waited)
        self.assertIn("qwen38-flash", waited)

    def test_a_disk_the_user_mounts_by_hand_is_not_waited_for(self):
        (self.h.t / "ssd").mkdir()
        shutil.rmtree(self.h.t / "ssd")
        extra = self.on_a_disk(command=f"python3 -m server --root {self.h.t}/ssd/engine", options="noauto,user")
        self.assertEqual(self.h.run("a" * 32, extra=extra), (0, ""))

    def test_its_port_taken_by_another_program_stops_it_at_once(self):
        self.h.script("ss", 'echo \'LISTEN 0 4096 127.0.0.1:30000 0.0.0.0:* users:(("python3",pid=4242,fd=3))\'')
        rc, out = self.h.run(INV[0])
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service gave up: port 30000 is already taken by another program "
                      "(python3, pid 4242), which its engine cannot share. Stop that program, then Load the lane again", out)
        self.assertIsNone(self.h.file("run"), "no engine started")

    def test_a_program_on_an_address_its_engine_does_not_take_never_stops_it(self):
        """A forwarder on the box's Tailscale or LAN address, with the lane's own port number, keeps no engine out of
        127.0.0.1: it stopped the lane for good (third code review of v1.70.2). What does was measured on the box, bind by
        bind: the same address, 0.0.0.0 and a dual-stack "*"; an engine on 0.0.0.0, every IPv4 address."""
        for host, listener, rc in (("127.0.0.1", "100.100.1.2:30000", 0), ("127.0.0.1", "192.168.1.20%eth0:30000", 0),
                                   ("127.0.0.1", "[::1]:30000", 0), ("127.0.0.1", "[::]:30000", 0),
                                   ("127.0.0.1", "127.0.0.1:30000", 78), ("127.0.0.1", "0.0.0.0:30000", 78),
                                   ("127.0.0.1", "*:30000", 78), ("127.0.0.1", "[::ffff:127.0.0.1]:30000", 78),
                                   ("0.0.0.0", "100.100.1.2:30000", 78), ("0.0.0.0", "192.168.1.20%eth0:30000", 78),
                                   ("0.0.0.0", "[::1]:30000", 0),
                                   # the image, video and transcribe lanes take localhost for their bind, which ss never
                                   # says (fourth code review of v1.70.2)
                                   ("localhost", "127.0.0.1:30000", 78), ("localhost", "0.0.0.0:30000", 78),
                                   ("localhost", "*:30000", 78), ("localhost", "100.100.1.2:30000", 0)):
            with self.subTest(engine=host, listener=listener):
                self.h.script("ss", f"echo 'LISTEN 0 4096 {listener} 0.0.0.0:* users:((\"socat\",pid=4242,fd=3))'")
                got, out = self.h.run(INV[0], url=f"http://{host}:30000/health", extra=NO_WATCH)
                self.assertEqual(got, rc, out)
                self.assertEqual("(socat, pid 4242)" in out, rc == 78, out)

    def test_the_boxs_own_ss_tells_the_addresses_apart(self):
        ss = shutil.which("ss")
        if not ss:
            self.skipTest("no ss on this machine")
        for address, rc in (("127.0.0.2", 0), ("127.0.0.1", 78), ("0.0.0.0", 78)):
            port = localports.held(self, address)
            with self.subTest(address=address), socket.socket() as other:
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)   # shared with the socket that keeps the port
                other.bind((address, port))
                other.listen()
                got, out = self.h.run(INV[0], url=f"http://127.0.0.1:{port}/health", extra={**NO_WATCH, "QWEN38_HEAD_SS": ss})
                self.assertEqual(got, rc, out)

    def test_a_port_freed_within_its_wait_is_waited_for(self):
        self.h.script("ss", f'[ -f {self.h.t}/once ] && exit 0; touch {self.h.t}/once; echo "LISTEN 0 4096 *:30000 *:*"')
        rc, out = self.h.run(INV[0], extra={"QWEN38_HEAD_PORT_WAIT_S": "10"})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("gave up", out)

    def test_the_wait_for_its_port_is_no_part_of_the_engines_life(self):
        """18 s of it and 105 s of engine passed for the 120 s that say it was loading, and two such starts ended a lane that
        has ten minutes of tries (review of v1.71.0)."""
        t = self.h.t
        self.h.uptime(5000)
        self.h.script("ss", f'[ -f {t}/once ] && {{ echo "5018.00 1.0" > {t}/uptime; exit 0; }}; touch {t}/once; echo "LISTEN 0 4096 *:30000 *:*"')
        rc, out = self.h.run(INV[0], extra={"QWEN38_HEAD_PORT_WAIT_S": "10", **NO_WATCH})
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.h.file("run"), f"{INV[0]} 5018")

    def test_its_guard_giving_up_at_this_same_start_stops_it_with_the_guards_words(self):
        said = ("preflight: qwen38-test.service needs a reboot: the GPU driver does not answer nvidia-smi, at two starts "
                "in a row. Alzeo never reboots the box by itself: reboot it, and the lane starts at boot or with a Load")
        (self.h.state / UNIT).mkdir(parents=True)
        (self.h.state / UNIT / "give-up").write_text(f"{INV[1]} {said}\n")
        rc, out = self.h.run(INV[1], "/bin/echo", "engine")
        self.assertEqual(rc, 78, out)
        self.assertEqual(out.strip(), said)
        rc, out = self.h.run(INV[2], "/bin/echo", "engine")
        self.assertEqual(rc, 0, "another start: the guard's word was for that one")
        self.assertIn("engine", out)

    def test_the_guards_word_holds_even_when_nothing_else_can_be_counted(self):
        """The guard's give-up is read first: without curl (or a folder it could count in) the start would have gone on to
        an engine the guard refused (code review of v1.70.2)."""
        said = "preflight: qwen38-test.service needs a reboot: the GPU driver does not answer nvidia-smi, at two starts in a row"
        (self.h.state / UNIT).mkdir(parents=True)
        (self.h.state / UNIT / "give-up").write_text(f"{INV[1]} {said}\n")
        rc, out = self.h.run(INV[1], "/bin/echo", "engine", extra={"QWEN38_HEAD_CURL": str(self.h.t / "no-curl")})
        self.assertEqual(rc, 78, out)
        self.assertNotIn("engine", out.replace("qwen38-test.service", ""))

    def test_what_it_cannot_see_never_stops_a_start(self):
        """Without systemd's id for the start, a folder for its state or the curl its watcher asks with, a lane that
        served would read as one that never answered: the start goes on as before."""
        self.h.restarts(5)
        (self.h.state / UNIT).mkdir(parents=True)
        (self.h.state / UNIT / "fails").write_text("1\n")
        (self.h.state / UNIT / "run").write_text(f"{INV[0]} 1\n")
        for inv, extra in ((None, None), (INV[1], {"QWEN38_HEAD_CURL": str(self.h.t / "no-curl")}),
                           (INV[1], {"QWEN38_LANE_STATE": "/proc/no-such-dir"}), ("not-hex-at-all", None)):
            with self.subTest(inv=inv, extra=extra):
                rc, out = self.h.run(inv, "/bin/echo", "engine", extra=extra)
                self.assertEqual(rc, 0, out)
                self.assertIn("engine", out)
                self.assertEqual(self.h.file("fails"), "1", "nothing counted")


def exec_start(text):
    import re
    joined = re.sub(r"\\\n", " ", text)
    return next(line for line in joined.splitlines() if line.startswith("ExecStart="))


class TheUnitsRunTheHeadFirst(unittest.TestCase):
    """Every main engine unit runs the head first in its ExecStart, with the health URL the cockpit asks its engine on
    (vLLM's, SGLang's, llama.cpp's and TensorFold's /health, ds4-dfm-rs's /v1/models, which has no /health), keeps its
    exit 78 from being started again, and finds it where its unit lets it read its config folder; every installer that
    puts the guard in place puts the head beside it."""
    NOT_MAIN = {"keepalive", "speech", "ocr", "clipstral", "embed", "memory-guard", "box-settings"}   # no engine, or one beside
    URLS = {"deepseek-v41": "http://__ENGINE_BIND__:__PORT__/v1/models",
            "transcribe": "http://__ENGINE_BIND__:__TRANSCRIBE_PORT__/health",
            "image": "http://__IMAGE_BIND__:__IMAGE_PORT__/health",
            "image-h3": "http://__IMAGE_H3_BIND__:__IMAGE_H3_PORT__/health",
            "video": "http://__VIDEO_BIND__:__VIDEO_PORT__/health"}
    DIRECT = {"flash", "image", "image-h3", "video"}   # their ExecStart runs the engine itself: the head execs it
    SAME_UNIT = {"sglang-1m": "qwen38-sglang.service", "sglang-64": "qwen38-sglang.service"}

    def templates(self):
        for t in sorted((REPO / "systemd").glob("qwen38-*.service.template")):
            name = t.name[len("qwen38-"):-len(".service.template")]
            if name not in self.NOT_MAIN:
                yield name, t.read_text(encoding="utf-8")

    def test_every_main_engine_unit_runs_it_first_with_its_engines_health_url(self):
        import re
        seen = []
        for name, text in self.templates():
            with self.subTest(unit=name):
                unit = self.SAME_UNIT.get(name, f"qwen38-{name}.service")
                url = self.URLS.get(name, "http://__ENGINE_BIND__:__PORT__/health")
                head = f"/bin/bash __HOME__/.config/qwen38/lane-head.sh {unit} {url}"
                start = exec_start(text)
                if name in self.DIRECT:
                    self.assertTrue(start.startswith(f"ExecStart={head} -- "), start[:200])
                else:
                    self.assertTrue(start.startswith(f"ExecStart=/bin/bash -c '{head}; [ $$? = 78 ] && exit 78; "), start[:200])
                self.assertRegex(text, r"\nRestartPreventExitStatus=([0-9 ]* )?78( [0-9 ]*)?\n")
                port = re.search(r":(__[A-Z0-9_]+__)/", url).group(1)
                if name != "flash":   # its engine's flags are in launch-flash.sh, which install.sh writes with the same port
                    self.assertIn(port, start.split(url, 1)[1], "the port its engine listens on")
                if "TemporaryFileSystem=__HOME__/.config/qwen38:ro" in text:
                    self.assertIn("\nBindReadOnlyPaths=-__HOME__/.config/qwen38/lane-head.sh\n", text)
                seen.append(name)
        self.assertEqual(len(seen), 23, seen)

    def test_every_installer_puts_the_guard_the_head_and_the_table_in_place_together(self):
        """lanes.sh's lane_start_files_put, before the unit: the guard reads the table of the needs beside itself, which
        ./install.sh alone put there. A lane's installer run on its own left another version's table, or none (found in
        review of v1.70.2)."""
        import re
        texts = {f.name: f.read_text(encoding="utf-8") for f in sorted((REPO / "lanes").glob("*.sh"))}
        calls = {name for name, text in texts.items() if re.search(r"^ *lane_start_files_put( |$)", text, re.M)}
        self.assertEqual(calls, {"install-image.sh", "install-image-h3.sh", "install-ocr.sh", "install-video.sh", "llamacpp-lane.sh",
                                 "sglang-lane.sh", "tensorfold-lane.sh", "vllm-lane.sh"})
        own = {name for name, text in texts.items() if re.search(r"install -m 755 .*/engine-preflight\.sh", text)}
        self.assertEqual(own, set(), "the guard is every lane's: no installer writes over it in place")
        d = pathlib.Path(tempfile.mkdtemp(prefix="start-files-"))
        self.addCleanup(shutil.rmtree, d, True)
        cfg = d / "cfg"
        run = ["bash", "-c", 'set -euo pipefail; . "$HERE/lanes/lanes.sh"; lane_start_files_put']
        env = {"PATH": "/usr/bin:/bin", "HOME": str(d), "HERE": str(REPO), "CONFIG_DIR": str(cfg)}
        r = subprocess.run(run, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        put = {f.name: oct(f.stat().st_mode & 0o777) for f in cfg.iterdir()}
        self.assertEqual(put, {"engine-preflight.sh": "0o755", "lane-head.sh": "0o755", "room.json": "0o644"})
        for name in put:
            self.assertEqual((cfg / name).read_bytes(), (REPO / "lanes" / name).read_bytes(), name)
        # a file already the same keeps its date, which says whether a serving lane started after it; another is replaced
        (cfg / "room.json").write_text("{}")
        for name in put:
            os.utime(cfg / name, (1_700_000_000, 1_700_000_000))
        subprocess.run(run, env=env, check=True, timeout=30)
        self.assertEqual([int((cfg / n).stat().st_mtime) for n in ("engine-preflight.sh", "lane-head.sh")], [1_700_000_000] * 2)
        self.assertEqual((cfg / "room.json").read_bytes(), (REPO / "lanes" / "room.json").read_bytes())
        # a disk that fills while one is written: the one in place stays whole, and the installer stops with its reason
        fake = d / "bin"
        fake.mkdir()
        (fake / "install").write_text('#!/bin/bash\nhead -c 100 "${@: -2:1}" > "${@: -1}"; echo "No space left on device" >&2; exit 1\n')
        (fake / "install").chmod(0o755)
        (cfg / "engine-preflight.sh").write_text("# the guard of another version\n")
        run[2] = 'die(){ echo "ERROR: $*" >&2; exit 1; }; ' + run[2]
        r = subprocess.run(run, env=dict(env, PATH=f"{fake}:/usr/bin:/bin"), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("the one in place is kept", r.stderr)
        self.assertEqual((cfg / "engine-preflight.sh").read_text(), "# the guard of another version\n")
        self.assertEqual([f.name for f in cfg.iterdir() if f.name.endswith(".new")], [])
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn('put_whole "$REPO_DIR/lanes/lane-head.sh" "$CONFIG_DIR/lane-head.sh"', text)
        self.assertLess(text.index('"$CONFIG_DIR/lane-head.sh"'), text.index('render_tpl "$UNIT_TPL"') if 'render_tpl "$UNIT_TPL"' in text else len(text))

    def test_a_new_head_or_guard_never_restarts_or_flags_a_serving_engine(self):
        """They run before the engine and hand over to it: no input of the engine (engine-inputs.py, which says when a serving
        engine runs older files and the update restarts it), and in no installer's list of what a lane runs. The guard was
        in each of those lists: an update that changed it alone restarted the Qwen-Image lane that served, the image being
        made lost, and told every other lane's user to restart it, for a script its next start reads anyway (review of
        v1.71.0)."""
        import importlib.util
        import re
        spec = importlib.util.spec_from_file_location("engine_inputs", REPO / "lanes" / "engine-inputs.py")
        ei = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ei)
        self.assertLessEqual({"lane-head.sh", "engine-preflight.sh"}, ei.NOT_INPUTS)
        lists = 0
        for f in sorted((REPO / "lanes").glob("*.sh")):
            text = f.read_text(encoding="utf-8").replace("\\\n", " ")
            for said in re.findall(r"^\s*(?:LANE_FILES|[A-Z_]*PROVE_FILES)\+?=\([^)]*\)|lane_serves_older \"\$UNIT\"[^;]*;", text, re.M):
                lists += 1
                for guard in ei.NOT_INPUTS:
                    with self.subTest(installer=f.name, guard=guard):
                        self.assertNotIn(guard, said)
        self.assertGreaterEqual(lists, 12)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""lanes/memory-guard.py (v1.73.0): the lane that serves gives way before the box runs out of memory, which on a DGX Spark
freezes the whole machine (the reference box, 2026-12-25: 87 GiB available to none in 30 s, a build beside an engine).
These run the guard as written, against a meminfo, a docker socket, control groups and a systemctl of the test's own."""
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
GUARD = REPO / "lanes" / "memory-guard.py"
UNIT = REPO / "systemd" / "qwen38-memory-guard.service.template"
MUSE, OCR, OWN = "a" * 64, "b" * 64, "c" * 64


class Box:
    """A box of the test's own: what is available, the lanes' units, the containers docker says, and each one's control group,
    with a kernel that ends what is told to."""

    def __init__(self, containers=((MUSE, "qwen38-muse-glimmer"), (OCR, "qwen38-ocr"), (OWN, "my-training")), docker=True, layout="system.slice/docker-{}.scope"):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="memory-guard-"))
        self.groups = self.t / "cgroup" / "system.slice"
        self.groups.mkdir(parents=True)
        (self.t / "proc").mkdir()
        (self.t / "units").mkdir()
        self.containers, self.layout, self.silent, self.stuck, self.open = list(containers), layout, False, set(), []
        for lane in ("qwen38-muse-glimmer", "qwen38-deepseek-v41", "qwen38-image"):
            self.unit(lane, f"ExecStart=/bin/bash -c '/bin/bash /home/u/.config/qwen38/lane-head.sh {lane}.service http://127.0.0.1:30000/health; exec x'")
        for name in ("qwen38-ocr", "qwen38-keepalive", "qwen38-dashboard"):
            self.unit(name, "ExecStart=/usr/bin/x")
        for n, (i, _) in enumerate(self.containers):
            self.group(layout.format(i))
            self.process(1000 + n, "python3", 500, "/" + layout.format(i))
        self.available(40_000)
        self.asked = 0
        (self.t / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> {self.t}/systemctl.log\n')
        (self.t / "systemctl").chmod(0o755)
        self.sock, self.alive = None, True
        if docker:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.bind(str(self.t / "docker.sock"))
            self.sock.listen(8)
            threading.Thread(target=self.serve, daemon=True).start()
        threading.Thread(target=self.kernel, daemon=True).start()
        self.p = None

    def unit(self, name, text):
        (self.t / "units" / f"{name}.service").write_text(f"[Service]\n{text}\n")

    def group(self, path, mib=0):
        g = self.t / "cgroup" / path
        g.mkdir(parents=True, exist_ok=True)
        (g / "cgroup.kill").write_text("")
        (g / "cgroup.events").write_text("populated 1\nfrozen 0\n")
        (g / "memory.current").write_text(f"{mib << 20}\n")
        return g

    def kernel(self):
        while self.alive:
            for kill in self.t.glob("cgroup/**/cgroup.kill"):
                try:
                    events = kill.parent / "cgroup.events"
                    if kill.read_text() == "1" and kill.parent.name not in self.stuck and "populated 1" in events.read_text():
                        self.end(kill.parent)
                except OSError:
                    pass                          # a test took it away
            time.sleep(0.02)

    def serve(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            asked = c.recv(4096).split()[1].decode()
            if self.silent:                       # it takes the question and says nothing
                self.open.append(c)
                continue
            with c:
                self.asked += 1
                said = [{"Id": i, "Names": ["/" + n]} for i, n in self.containers]
                if asked != "/containers/json":
                    said = {"State": {"Pid": 1000 + [i for i, _ in self.containers].index(asked.split("/")[2])}}
                c.sendall(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n" + json.dumps(said).encode())

    def available(self, mib):
        new = self.t / "meminfo.new"
        new.write_text(f"MemTotal:       127535268 kB\nMemFree:         1000000 kB\nMemAvailable:   {mib * 1024} kB\n")
        # over the same file: the guard keeps it open, as /proc's
        with open(self.t / "meminfo", "r+" if (self.t / "meminfo").exists() else "w") as f:
            f.write(new.read_text())
            f.truncate()

    def process(self, pid, name, mib, group):
        d = self.t / "proc" / str(pid)
        d.mkdir()
        (d / "status").write_text(f"Name:\t{name}\nVmRSS:\t{mib * 1024} kB\nRssAnon:\t   {mib * 1024} kB\n")
        (d / "cgroup").write_text(f"0::{group}\n")

    def start(self, **env):
        self.log = open(self.t / "journal", "w")
        self.p = subprocess.Popen([sys.executable, "-I", str(GUARD)], stdout=self.log, stderr=subprocess.STDOUT, env={
            "PATH": "/usr/bin:/bin", "QWEN38_GUARD_MEMINFO": str(self.t / "meminfo"), "QWEN38_GUARD_PROC": str(self.t / "proc"),
            "QWEN38_GUARD_CGROUPS": str(self.t / "cgroup"), "QWEN38_GUARD_UNITS": str(self.t / "units"), "QWEN38_GUARD_DOCKER": str(self.t / "docker.sock"),
            "QWEN38_GUARD_EVENTS": str(self.t / "events.json"), "QWEN38_GUARD_SYSTEMCTL": str(self.t / "systemctl"),
            "QWEN38_GUARD_CALM_S": "0.1", **env})
        self.wait(lambda: "watching" in self.journal())
        if self.sock:
            self.wait(lambda: self.asked > sum(n in ("qwen38-muse-glimmer", "qwen38-ocr", "qwen38-deepseek-v41") for _, n in self.containers))
        time.sleep(0.2)

    def journal(self):
        return (self.t / "journal").read_text() if (self.t / "journal").exists() else ""

    def killed(self, name):
        return (self.groups / name / "cgroup.kill").read_text() == "1"

    def kept(self):
        try:
            return json.loads((self.t / "events.json").read_text())
        except OSError:
            return {}

    def events(self):
        return self.kept().get("events", [])

    def end(self, group):
        """What its kernel does of a group that is told to end, whole: a reader never finds the file empty."""
        new = group / "cgroup.new"
        new.write_text("populated 0\nfrozen 0\n")
        os.replace(new, group / "cgroup.events")

    def wait(self, true, secs=10):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if true():
                return True
            time.sleep(0.05)
        return False

    def done(self):
        if self.p:
            self.p.terminate()
            self.p.wait(10)
            self.log.close()
        self.alive = False
        if self.sock:
            self.sock.close()
        shutil.rmtree(self.t, ignore_errors=True)


class TheGuard(unittest.TestCase):
    def box(self, *a, **kw):
        b = Box(*a, **kw)
        self.addCleanup(b.done)
        return b

    def test_the_lane_that_serves_gives_way_and_the_cockpit_can_say_why(self):
        b = self.box()
        b.process(101, "cc1plus", 9_000, "/user.slice/user-1000.slice/session-2.scope")
        b.process(102, "cc1plus", 8_000, "/user.slice/user-1000.slice/session-2.scope")
        b.process(103, "python3", 60_000, f"/system.slice/docker-{MUSE}.scope")
        b.process(104, "python3", 5_000, "/system.slice/qwen38-image.service")
        b.process(105, "gnome-shell", 700, "/user.slice/user-1000.slice")
        b.start()
        back = threading.Timer(1.0, b.available, (70_000,))
        back.start()
        self.addCleanup(back.join)
        b.available(1_400)
        self.assertTrue(b.wait(b.events), b.journal())
        self.assertTrue(b.killed(f"docker-{MUSE}.scope"))
        self.assertFalse(b.killed(f"docker-{OCR}.scope"), "one was enough")
        self.assertFalse(b.killed(f"docker-{OWN}.scope"), "never what is not Alzeo's")
        e, = b.events()
        self.assertEqual({k: e[k] for k in ("lane", "available_mib", "others", "held")},
                         {"lane": "qwen38-muse-glimmer", "available_mib": 1_400, "others": ["cc1plus 16.6 GiB (2 processes)"], "held": False})
        self.assertLess(abs(e["at"] - time.time()), 30)
        self.assertEqual((b.t / "events.json").stat().st_mode & 0o777, 0o644, "the cockpit is another user")
        self.assertIn("memory-guard: stopped qwen38-muse-glimmer: 1400 MiB available, the box was about to freeze", b.journal())
        self.assertFalse((b.t / "systemctl.log").exists(), "systemd starts it again by itself")

    def test_the_lanes_beside_it_give_way_next_when_that_was_not_enough(self):
        b = self.box()
        b.start()
        b.available(1_000)
        self.assertTrue(b.wait(lambda: len(b.events()) == 2, 20), b.journal())
        self.assertEqual([e["lane"] for e in b.events()], ["qwen38-muse-glimmer", "qwen38-ocr"])
        self.assertFalse(b.killed(f"docker-{OWN}.scope"))

    def test_a_lane_without_docker_is_stopped_by_its_unit_and_a_script_alone_is_not(self):
        b = self.box(containers=())
        image = b.group("system.slice/qwen38-image.service", 9_000)
        for name, mib in (("qwen38-keepalive.service", 2_000), ("qwen38-dashboard.service", 2_000), ("qwen38-muse-glimmer.service", 12)):
            b.group("system.slice/" + name, mib)
        b.start()
        b.available(1_200)
        self.assertTrue(b.wait(b.events, 20), b.journal())
        time.sleep(1)
        self.assertEqual((image / "cgroup.kill").read_text(), "1")
        self.assertEqual([g.name for g in b.groups.iterdir() if (g / "cgroup.kill").read_text()], ["qwen38-image.service"])

    def test_what_only_bears_the_name_of_a_lane_is_left_alone(self):
        """The containers that draw the pages of a PDF (qwen38-ocr-pages-...) came first, five seconds each, and one a user had
        called qwen38-finetune was stopped (review of v1.73.0)."""
        b = self.box(containers=(("d" * 64, "qwen38-ocr-pages-0a1b2c3d4e5f"), ("e" * 64, "qwen38-finetune"), (MUSE, "qwen38-muse-glimmer")))
        b.start()
        t0 = time.monotonic()
        b.available(1_200)
        self.assertTrue(b.wait(lambda: b.killed(f"docker-{MUSE}.scope"), 5), b.journal())
        self.assertLess(time.monotonic() - t0, 1.5)
        time.sleep(4)
        self.assertEqual([e["lane"] for e in b.events()], ["qwen38-muse-glimmer"])
        for i in "de":
            self.assertFalse(b.killed(f"docker-{i * 64}.scope"))

    def test_a_docker_that_says_nothing_does_not_hold_the_guard(self):
        """Short of memory itself, dockerd takes a question and does not answer: the guard waited 3 s for it, in the loop that
        reads the memory (review of v1.73.0)."""
        b = self.box()
        b.start()
        b.silent = True
        b.available(5_000)
        time.sleep(1.5)
        t0 = time.monotonic()
        b.available(1_000)
        self.assertTrue(b.wait(lambda: b.killed(f"docker-{MUSE}.scope"), 5), b.journal())
        self.assertLess(time.monotonic() - t0, 1)

    def test_docker_can_put_its_containers_elsewhere(self):
        """Its cgroupfs driver, NVIDIA's way round "Failed to initialize NVML", and a parent of the user's."""
        for layout in ("docker/{}", "machines.slice/docker-{}.scope"):
            with self.subTest(layout=layout):
                b = self.box(layout=layout)
                b.start()
                b.available(1_000)
                self.assertTrue(b.wait(lambda: (b.t / "cgroup" / layout.format(MUSE) / "cgroup.kill").read_text() == "1", 5), b.journal())

    def test_what_it_cannot_guard_is_said_until_it_can(self):
        def cannot(b):
            return json.loads((b.t / "events.json").read_text())["cannot"] if (b.t / "events.json").exists() else None
        b = self.box()
        (b.groups / f"docker-{MUSE}.scope" / "cgroup.kill").unlink()
        b.start()
        self.assertTrue(b.wait(lambda: cannot(b)), b.journal())
        self.assertEqual(cannot(b), "qwen38-muse-glimmer runs in a control group this system cannot stop at once")
        b.group(f"system.slice/docker-{MUSE}.scope")
        self.assertTrue(b.wait(lambda: cannot(b) is None), b.journal())
        self.assertIn("memory-guard: guards the lane that runs", b.journal())
        b = self.box(docker=False)
        b.group("system.slice/qwen38-image.service", 9_000)
        b.start(QWEN38_GUARD_BLIND_S="1")
        self.assertTrue(b.wait(lambda: cannot(b) == "docker does not answer it"), b.journal())
        b.available(1_000)
        self.assertTrue(b.wait(lambda: b.killed("qwen38-image.service")), "a lane that runs without docker is seen all the same")

    def test_a_name_the_kernel_cut_in_a_character_stops_nothing_of_it(self):
        """A name of a program is 15 bytes at most: the guard fell on one in Chinese after it had stopped the lane, and kept
        nothing of it (review of v1.73.0)."""
        b = self.box()
        b.process(7, "x", 9_000, "/user.slice")
        name = "a訓練模型測試".encode()[:15]
        (b.t / "proc" / "7" / "status").write_bytes(b"Name:\t" + name + b"\nRssAnon:\t 9216000 kB\n")
        b.start()
        threading.Timer(0.5, b.available, (70_000,)).start()
        b.available(1_000)
        self.assertTrue(b.wait(b.events), b.journal())
        self.assertRegex(b.events()[0]["others"][0], r"^a訓練模型.* 8\.8 GiB$")
        self.assertIsNone(b.p.poll(), "it still runs")

    def test_an_engine_that_does_not_end_is_said_once_and_the_next_gives_way(self):
        """One in the middle of asking the driver for memory took four SIGKILL without ending (NVIDIA's forum, 390055)."""
        b = self.box()
        b.stuck.add(f"docker-{MUSE}.scope")
        b.start()
        b.available(1_000)
        self.assertTrue(b.wait(lambda: len(b.events()) == 2, 20), b.journal())
        time.sleep(4)
        self.assertEqual([(e["lane"], e["ended"], e["held"]) for e in b.events()], [("qwen38-muse-glimmer", False, False), ("qwen38-ocr", True, False)])
        self.assertIn("memory-guard: qwen38-muse-glimmer has not ended 3 s after it was told to\n", b.journal())

    def test_an_engine_whose_memory_is_back_has_ten_seconds_to_end(self):
        """On the reference box an engine that held 80 GiB took more than 3 s to end once its memory was back, and the cockpit went on
        saying that it had not (the proof of v1.73.0)."""
        b, name = self.box(), f"docker-{MUSE}.scope"
        b.stuck.add(name)
        b.start()
        threading.Timer(1, b.available, (70_000,)).start()
        threading.Timer(4.5, b.stuck.discard, (name,)).start()
        b.available(1_000)
        self.assertTrue(b.wait(b.events, 14), b.journal())
        self.assertEqual([(e["lane"], e["ended"]) for e in b.events()], [("qwen38-muse-glimmer", True)])
        self.assertNotIn("has not ended", b.journal())

    def test_a_stop_that_is_refused_is_said_until_the_lane_ends(self):
        """A sandbox that would not let it write there left it silent, and the cockpit saying that the lane is guarded (last
        review of v1.73.0)."""
        b = self.box(containers=((MUSE, "qwen38-muse-glimmer"),))
        group = b.groups / f"docker-{MUSE}.scope"
        (group / "cgroup.kill").unlink()
        (group / "cgroup.kill").mkdir()                 # refused to root too
        b.start()
        b.available(1_000)
        refused = "qwen38-muse-glimmer could not be stopped (Is a directory)"
        self.assertTrue(b.wait(lambda: b.kept() == {"events": [], "cannot": refused}), b.journal())
        time.sleep(0.6)
        self.assertEqual(b.journal().count("could not be stopped"), 1, "once, not at each reading")
        b.available(40_000)
        time.sleep(0.6)
        self.assertEqual(b.kept()["cannot"], refused, "it still cannot")
        b.end(group)
        self.assertTrue(b.wait(lambda: b.kept()["cannot"] is None), b.journal())

    def test_of_two_lanes_a_refused_one_stays_said(self):
        """Two refusals were said in turn at each reading, ten times a second while the box ran out of memory, and the next lane
        stopped made the first refusal forgotten: the cockpit said guarded, and the lane still ran (last review of v1.73.0)."""
        for both in (True, False):
            with self.subTest(both=both):
                b = self.box()
                muse, ocr = (b.groups / f"docker-{i}.scope" for i in (MUSE, OCR))
                for group in (muse, ocr) if both else (muse,):
                    (group / "cgroup.kill").unlink()
                    (group / "cgroup.kill").mkdir()
                b.start()
                b.available(1_000)
                refused = "qwen38-muse-glimmer could not be stopped (Is a directory)"
                self.assertTrue(b.wait(lambda: b.kept().get("cannot") == refused and (both or b.events())), b.journal())
                b.available(40_000)
                time.sleep(0.6)
                self.assertEqual(b.journal().count("could not be stopped"), 1, b.journal())
                self.assertEqual(b.kept()["cannot"], refused)
                self.assertEqual([e["lane"] for e in b.events()], [] if both else ["qwen38-ocr"])
                b.end(muse)
                then = "qwen38-ocr could not be stopped (Is a directory)" if both else None
                self.assertTrue(b.wait(lambda: b.kept()["cannot"] == then), b.journal())

    def test_deepseek_goes_down_to_two_gib_in_a_request_and_no_other_lane(self):
        """The cockpit lets it (its floor there is 2 GiB): its largest request, over a second and a half."""
        for lane, stops in (("qwen38-deepseek-v41", False), ("qwen38-muse-glimmer", True)):
            with self.subTest(lane=lane):
                b = self.box(containers=((MUSE, lane),))
                b.start()
                b.available(4_900)
                time.sleep(0.5)
                for free in range(4_900, 2_150, -90):         # twice at each of its readings: a slow runner loses none of the fall
                    b.available(free)
                    time.sleep(0.05)
                b.available(9_000)
                self.assertEqual(b.wait(b.events, 1), stops, b.journal())

    def test_twice_in_half_an_hour_it_stays_down(self):
        for ago, held in ((600, True), (3_600, False)):
            with self.subTest(ago=ago):
                b = self.box()
                (b.t / "events.json").write_text(json.dumps({"events": [{"at": int(time.time()) - ago, "lane": "qwen38-muse-glimmer"}]}))
                b.start()
                threading.Timer(0.5, b.available, (70_000,)).start()
                b.available(1_200)
                self.assertTrue(b.wait(lambda: len(b.events()) == 2), b.journal())
                self.assertEqual(b.events()[-1]["held"], held)
                self.assertEqual(b.wait(lambda: (b.t / "systemctl.log").exists(), 3), held)
                if held:
                    self.assertEqual((b.t / "systemctl.log").read_text(), "stop --no-block qwen38-muse-glimmer.service\n")

    def test_over_the_floor_and_for_one_reading_it_stops_nothing(self):
        b = self.box()
        b.start(QWEN38_GUARD_CALM_S="0.5")
        b.available(4_900)
        time.sleep(0.6)
        b.available(2_150)          # DeepSeek V4.1's largest request takes 2.7 GiB at once, and gives them back
        time.sleep(1.5)
        b.available(1_400)
        time.sleep(0.03)
        b.available(9_000)
        time.sleep(1)
        self.assertEqual((b.events(), b.killed(f"docker-{MUSE}.scope")), ([], False), b.journal())

    def test_a_fall_of_a_gib_a_second_is_not_waited_out(self):
        """The reference box, 2026-12-25: 4.6 GiB available, 2.6 two seconds later, and nothing after that."""
        # its limit is apart from the floor's: a trial on a real box raises both, and only the floor may stop a lane that loads
        for step, stops, env in ((200, True, {}), (20, False, {}), (200, False, {"QWEN38_GUARD_FALLING_MIB": "1536"})):
            with self.subTest(step=step, env=env):
                b = self.box()
                b.start(**env)
                b.available(5_000)
                time.sleep(0.5)
                for free in range(3_000, 1_700, -step // 2):
                    b.available(free)
                    time.sleep(0.05)
                b.available(9_000)
                self.assertEqual(b.wait(b.events, 1), stops, b.journal())
                if stops:
                    self.assertGreater(b.events()[0]["available_mib"], 1_536, "before the floor")

    def test_a_docker_that_does_not_answer_any_more_leaves_what_it_said(self):
        b = self.box()
        b.start()
        b.sock.close()
        (b.t / "docker.sock").unlink()
        time.sleep(1.2)
        threading.Timer(1.0, b.available, (70_000,)).start()
        b.available(1_200)
        self.assertTrue(b.wait(b.events), b.journal())
        self.assertTrue(b.killed(f"docker-{MUSE}.scope"))

    def test_what_it_keeps_is_bounded_and_a_file_it_cannot_read_starts_again(self):
        for text, left in ((json.dumps({"events": [{"at": n, "lane": "x"} for n in range(40)]}), 20), ("{not json", 1), ('{"events": 3}', 1)):
            with self.subTest(text=text[:20]):
                b = self.box()
                (b.t / "events.json").write_text(text)
                b.start()
                threading.Timer(0.5, b.available, (70_000,)).start()
                b.available(1_200)
                self.assertTrue(b.wait(lambda: b.killed(f"docker-{MUSE}.scope") and "available now" in b.journal()), b.journal())
                self.assertEqual(len(b.events()), left)


class TheLanesItKnows(unittest.TestCase):
    def test_every_lane_of_the_repository_and_nothing_else(self):
        """By what its unit runs: the lanes of an update that waits for a Load keep the unit of an older version, whose engine
        started with no head (review of v1.73.0)."""
        text = GUARD.read_text()
        lane = re.compile(re.search(r'^LANE = re\.compile\(r"(.+)"\)$', text, re.M)[1])
        beside = set(re.findall(r'"([a-z0-9-]+)"', re.search(r"^BESIDE = \((.+)\)$", text, re.M)[1]))
        sys.path.insert(0, str(REPO / "lanes"))
        import lane_registry
        units = {f["unit"].removesuffix(".service") for f in lane_registry.LANES.values()}
        self.assertGreaterEqual(len(units), 20)
        for t in sorted((REPO / "systemd").glob("qwen38-*.service.template")):
            name = t.name.removesuffix(".service.template").replace("qwen38-sglang-1m", "qwen38-sglang").replace("qwen38-sglang-64", "qwen38-sglang")
            with self.subTest(unit=t.name):
                self.assertEqual(name in beside or bool(lane.search(t.read_text())), name in units)
        # an image lane's unit of v1.70.1
        self.assertTrue(lane.search("ExecStartPre=/bin/bash /home/u/.config/qwen38/engine-preflight.sh qwen38-image.service\nExecStart=/home/u/venv/bin/sglang serve"))


class ItsUnit(unittest.TestCase):
    def test_it_runs_as_root_from_a_file_only_root_can_write(self):
        """A root service that ran a file of the user's folder would give that user root."""
        unit = UNIT.read_text()
        self.assertNotRegex(unit, r"(?m)^User=")
        command = re.search(r"^ExecStart=(.+)$", unit, re.M)[1]
        self.assertEqual(command, "/usr/bin/python3 -I /usr/local/lib/qwen38/memory-guard.py")
        self.assertNotIn("__HOME__", unit)
        for line in ("OOMScoreAdjust=-1000", "NoNewPrivileges=yes", "ProtectSystem=strict", "ProtectHome=yes", "PrivateNetwork=yes",
                     "RestrictAddressFamilies=AF_UNIX", "StateDirectory=qwen38-memory-guard", "Restart=always"):
            self.assertIn("\n" + line + "\n", unit)
        self.assertNotIn("ProtectControlGroups=yes", unit, "it writes a control group's cgroup.kill")

    def test_the_floor_is_under_what_a_start_keeps_for_the_box(self):
        """Each start guard keeps 4 GiB beside a lane (engine-preflight.sh): the guard never stops a lane that fits."""
        floor = int(re.search(r'"QWEN38_GUARD_FLOOR_MIB", "(\d+)"', GUARD.read_text())[1])
        preflight = (REPO / "lanes" / "engine-preflight.sh").read_text()
        kept = sum(int(re.search(rf"QWEN38_PREFLIGHT_{k}:-(\d+)", preflight)[1]) for k in ("ROOM_FLOOR_MIB", "ROOM_MARGIN_MIB"))
        self.assertLessEqual(floor + 1024, kept)
        cockpit = (REPO / "dashboard" / "cockpit.py").read_text()
        least = min(float(x) for x in re.findall(r'MEM_FLOOR_GIB", "([\d.]+)"', cockpit))
        self.assertLess(floor, least * 1024, "the cockpit ends the generations first")


if __name__ == "__main__":
    unittest.main(verbosity=2)

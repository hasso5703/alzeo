"""The cockpit's room collector (v1.70.2): every 5 s, the verdict of a Load for each lane of
lanes/room.json, from what is available, what the serving lane's OWN processes hold (its container's anonymous memory
and the GPU memory of its processes, the page cache not counted twice) and the largest other holders."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
ENV_BEFORE = {}
GIB_KIB = 1048576


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


class TheRoomCollector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-room-"))
        (cls.tmp / "api-key").write_text("k\n")
        units = cls.tmp / "units"
        units.mkdir()
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.tmp), COCKPIT_REPO_DIR=str(DASH.parent),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0",
                          COCKPIT_UPDATE_CHECK="0", COCKPIT_UNIT_DIR=str(units))
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_room", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        cp = self.cp
        self.t = Path(tempfile.mkdtemp(prefix="room-", dir=self.tmp))
        self.saved = (cp.ROOM_TABLE, cp.ROOM_PROC, cp.ROOM_MEMINFO, cp.CGROUP_DIR, dict(cp.CONTAINER_ID),
                      dict(cp.LIFE), dict(cp.STATE), cp.run)
        # what docker says runs: the collector asks it for a lane beside, whose id nothing else reads (the lifecycle's own
        # collector asks for the main lanes alone)
        self.docker, self.asked = {}, []
        cp.run = self.answer
        cp.ROOM_TABLE = self.t / "room.json"
        cp.ROOM_TABLE.write_text(json.dumps({"units": {
            "qwen38-qwen4-35b-fp8.service": {"kind": "fixed", "need_mib": 47848},
            "qwen38-sglang.service": {"kind": "adaptive", "need_mib": 100352, "min_need_mib": 60000}}}))
        cp.ROOM_PROC = self.t / "proc"
        cp.ROOM_MEMINFO = self.t / "meminfo"
        cp.CGROUP_DIR = self.t / "cgroup"
        scope = cp.CGROUP_DIR / "system.slice" / "docker-abc123def.scope"
        scope.mkdir(parents=True)
        (scope / "memory.stat").write_text(f"anon {4 * 1024 ** 3}\nfile {30 * 1024 ** 3}\n")
        cp.CONTAINER_ID["qwen38-mistral-5-nano"] = "abc123def"
        for pid, name, rss_gib, cg in ((201, "VLLM::EngineCor", 4.0, "/system.slice/docker-abc123def.scope"),
                                       (301, "python3", 25.0, "/user.slice/user-1000.slice/session-2.scope"),
                                       (302, "small", 0.5, "/user.slice")):
            d = cp.ROOM_PROC / str(pid)
            d.mkdir(parents=True)
            # RssAnon, what a stop frees; VmRSS adds the file pages the pool shows as page cache
            (d / "status").write_text(f"Name:\t{name}\nVmRSS:\t{int((rss_gib + 9) * GIB_KIB)} kB\n"
                                      f"RssAnon:\t{int(rss_gib * GIB_KIB)} kB\n")
            (d / "cgroup").write_text(f"0::{cg}\n")
        self.mem(16)
        cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "ready"}
        cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "96000 MiB", "name": "VLLM::EngineCor"},
                                              {"pid": 301, "mem": "4096 MiB", "name": "python3"}]}}

    def tearDown(self):
        cp = self.cp
        cp.ROOM_TABLE, cp.ROOM_PROC, cp.ROOM_MEMINFO, cp.CGROUP_DIR, cid, life, state, cp.run = self.saved
        cp.CONTAINER_ID.clear(); cp.CONTAINER_ID.update(cid)
        cp.LIFE.clear(); cp.LIFE.update(life)
        cp.STATE.clear(); cp.STATE.update(state)

    def answer(self, argv, **kw):
        self.asked.append(argv)
        name = argv[-1][len("name=^"):-1] if argv[:3] == ["docker", "ps", "-q"] else ""
        return self.docker.get(name, "") + "\n" if name else ""

    def mem(self, avail_gib):
        self.cp.ROOM_MEMINFO.write_text(f"MemTotal: 127535268 kB\nMemAvailable: {int(avail_gib * GIB_KIB)} kB\n")

    def collect(self):
        out = self.cp.collect_room()
        return out.get("data", out) if isinstance(out, dict) and "data" in out and "units" not in out else out

    def test_the_serving_lanes_own_holdings_are_its_anonymous_memory_and_its_gpu_memory(self):
        r = self.collect()
        self.assertEqual(r["serving"], "qwen38-mistral-5-nano.service")
        self.assertEqual(r["serving_holds_mib"], 4 * 1024 + 96000, "anon + its GPU memory, not its page cache")
        self.assertEqual(r["avail_mib"], 16 * 1024)
        self.assertEqual(r["units"]["qwen38-qwen4-35b-fp8.service"]["verdict"], "fits")
        self.assertEqual(r["units"]["qwen38-sglang.service"]["verdict"], "fits")

    def test_the_drivers_own_memory_for_the_serving_engine_is_counted_freed_by_its_stop(self):
        """On this unified memory a GPU allocation is in none of the kernel's categories: MemTotal less all of them is
        what the driver holds, the processes' GPU memory and its own. Above what it holds with no engine, that is the
        serving engine's, and its stop gives it back: left out, a Load of DeepSeek V4.1 (its gate: 116 GiB available)
        was refused for 251 MiB while Mistral 5 Nano served on the reference box, where it fits (2026-12-24)."""
        held_kib = (96000 + 4096 + 1884) * 1024          # the GPU memory listed, and 1.84 GiB the driver lists for nobody
        cats = 127535268 - held_kib
        self.cp.ROOM_MEMINFO.write_text(f"MemTotal: 127535268 kB\nMemFree: {cats - 3107748} kB\nMemAvailable: {16 * GIB_KIB} kB\n"
                                        f"Buffers: 0 kB\nCached: 3107748 kB\nSwapCached: 0 kB\nAnonPages: 0 kB\n"
                                        f"KReclaimable: 0 kB\nSUnreclaim: 0 kB\nKernelStack: 0 kB\nPageTables: 0 kB\n"
                                        f"SecPageTables: 0 kB\nPercpu: 0 kB\n")
        # another program on the GPU (pid 301) keeps its own part of it, which nothing tells apart: not counted, as an
        # over-count would stop the lane that serves for one that does not fit (second code review of v1.70.2)
        r = self.collect()
        self.assertEqual(r["serving_holds_mib"], 4 * 1024 + 96000)
        self.assertEqual((r["driver_extra_mib"], r["driver_extra_sides"]), (1884 - self.cp.DRIVER_IDLE_MIB, None))
        # that program is the OCR lane beside: a Load whose journey stops it too gets it back (the page adds it)
        scope = self.cp.CGROUP_DIR / "system.slice" / "docker-0c0c0c0c.scope"
        scope.mkdir(parents=True)
        (scope / "memory.stat").write_text("anon 1073741824\nfile 0\n")
        self.docker["qwen38-ocr"] = "0c0c0c0c"
        (self.cp.ROOM_PROC / "301" / "cgroup").write_text("0::/system.slice/docker-0c0c0c0c.scope\n")
        self.cp.LIFE["states"]["qwen38-ocr.service"] = "ready"
        self.assertEqual(self.collect()["driver_extra_sides"], ["qwen38-ocr.service"])
        # alone on the GPU, it is all the serving lane's
        self.cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "100096 MiB", "name": "VLLM::EngineCor"}]}}
        r = self.collect()
        self.assertEqual(r["serving_holds_mib"], 4 * 1024 + 100096 + (1884 - self.cp.DRIVER_IDLE_MIB))
        self.assertEqual(r["driver_extra_mib"], 0)
        # with no engine serving, nothing is the lane's
        self.cp.LIFE["states"] = {}
        self.assertEqual(self.collect()["serving_holds_mib"], 0)

    def test_the_other_holders_are_named_and_the_lanes_own_are_not(self):
        r = self.collect()
        self.assertIn("python3 25.0 GiB", r["holders"])
        self.assertIn("GPU: 301 python3 4.0 GiB", r["holders"])
        self.assertFalse(any("VLLM" in h for h in r["holders"]), r["holders"])
        self.assertFalse(any("small" in h for h in r["holders"]), "under 1 GiB, not named")

    def test_the_other_programs_are_counted_for_the_pool_with_their_names(self):
        """v1.70.2 (discussion #99): the pool of Now showed another program's memory as the system's, or the lane's when it
        was on the GPU. The collector counts every other holder of 1 GiB or more: its anonymous memory (RssAnon, never the
        file pages the pool shows as page cache) and the GPU memory of processes that are not the serving lane's."""
        r = self.collect()
        self.assertEqual(r["others"], [{"name": "python3", "pid": 301, "mib": 25600, "gpu": False},
                                       {"name": "python3", "pid": 301, "mib": 4096, "gpu": True}])
        self.assertEqual(r["others_mib"], 25600 + 4096)
        self.assertIn("python3 25.0 GiB", r["holders"], "its anonymous memory, not its 34 GiB of VmRSS")

    def test_the_lanes_own_processes_off_the_gpu_are_never_other_programs(self):
        """Its API server, its tokenizer: in its container's cgroup, counted in its own memory already. Taken for other
        programs, they were counted twice and named as holders of the memory the Load would free (code review and
        verifier of v1.70.2: the Nano's vLLM API server, 1.0 GiB)."""
        d = self.cp.ROOM_PROC / "202"
        d.mkdir(parents=True)
        (d / "status").write_text(f"Name:\tpython\nVmRSS:\t{2 * GIB_KIB} kB\nRssAnon:\t{int(1.6 * GIB_KIB)} kB\n")
        (d / "cgroup").write_text("0::/system.slice/docker-abc123def.scope\n")
        r = self.collect()
        self.assertFalse([o for o in r["others"] if o["pid"] == 202], r["others"])
        self.assertFalse([h for h in r["holders"] if h.startswith("python ")], r["holders"])

    def test_the_lanes_beside_say_what_their_stop_frees(self):
        """A Load stops the lanes beside first when its lane takes the box alone or leaves them too little (the page's
        journey): what each holds, its container's anonymous memory and its GPU memory, lets the page weigh that."""
        cp = self.cp
        scope = cp.CGROUP_DIR / "system.slice" / "docker-0c0c0c0c.scope"
        scope.mkdir(parents=True)
        (scope / "memory.stat").write_text(f"anon {2 * 1024 ** 3}\nfile {1024 ** 3}\n")
        self.docker["qwen38-ocr"] = "0c0c0c0c"
        d = cp.ROOM_PROC / "401"
        d.mkdir(parents=True)
        (d / "status").write_text(f"Name:\tsglang::schedul\nRssAnon:\t{GIB_KIB // 2} kB\n")
        (d / "cgroup").write_text("0::/system.slice/docker-0c0c0c0c.scope\n")
        cp.STATE["gpu"]["data"]["procs"].append({"pid": 401, "mem": "11000 MiB", "name": "sglang::scheduler"})
        cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "ready", "qwen38-ocr.service": "ready"}
        r = self.collect()
        self.assertEqual(r["side_holds_mib"].get("qwen38-ocr.service"), 2048 + 11000)
        # its id is asked of docker once, and again when its container is another one (it stopped and started)
        self.collect()
        self.assertEqual(len(self.asked), 1, self.asked)
        scope.rename(scope.with_name("docker-0d0d0d0d.scope"))
        (d / "cgroup").write_text("0::/system.slice/docker-0d0d0d0d.scope\n")
        self.docker["qwen38-ocr"] = "0d0d0d0d"
        self.assertEqual(self.collect()["side_holds_mib"].get("qwen38-ocr.service"), 2048 + 11000)
        # the speech lane, which its own collector says runs (a native unit: its cgroup is its unit's)
        sp = cp.CGROUP_DIR / "system.slice" / "qwen38-speech.service"
        sp.mkdir(parents=True)
        (sp / "memory.stat").write_text(f"anon {int(2.5 * 1024 ** 3)}\nfile 0\n")
        saved = dict(cp.STATE)
        try:
            cp.STATE["speech"] = {"data": {"installed": True, "active": "active"}}
            self.assertEqual(self.collect()["side_holds_mib"].get("qwen38-speech.service"), 2560)
        finally:
            cp.STATE.clear(); cp.STATE.update(saved)

    def cannot_tell(self, r):
        self.assertTrue(r["units"] and all(v["fits"] is None for v in r["units"].values()), r)
        # unknown is said as unknown: at 0, the pool of Now took the lane's own engine for another program's
        self.assertIsNone(r["serving_holds_mib"], r)
        self.assertEqual((r["others"], r["others_mib"], r["holders"]), ([], 0, []), "its own engine may be among them")

    def test_with_its_cgroup_gone_it_cannot_tell_and_refuses_nothing(self):
        shutil.rmtree(self.cp.CGROUP_DIR / "system.slice" / "docker-abc123def.scope")
        self.cannot_tell(self.collect())

    def test_a_gpu_driver_that_does_not_answer_leaves_it_unable_to_tell(self):
        """nvidia-smi timed out: the GPU panel says None, not an empty GPU. Read as empty, the serving lane held 4 GiB
        instead of 98, and every Load was refused (third code review of v1.70.2)."""
        cp = self.cp
        cp.STATE["gpu"] = {"data": {"procs": None}}
        self.cannot_tell(self.collect())
        cp.STATE.pop("gpu")            # its panel not read yet: the cockpit just started
        self.cannot_tell(self.collect())
        # a lane beside, what its stop frees unknown too: said so, and the page refuses nothing on it
        scope = cp.CGROUP_DIR / "system.slice" / "docker-0c0c0c0c.scope"
        scope.mkdir(parents=True)
        (scope / "memory.stat").write_text("anon 1073741824\nfile 0\n")
        self.docker["qwen38-ocr"] = "0c0c0c0c"
        cp.LIFE["states"] = {"qwen38-ocr.service": "ready"}
        r = self.collect()
        self.assertEqual(r["side_holds_mib"], {"qwen38-ocr.service": None})
        self.assertEqual(r["units"]["qwen38-qwen4-35b-fp8.service"]["verdict"], "no", "16 GiB available, nothing to free")
        # with nothing running, what is available is all there is to read
        cp.LIFE["states"] = {}
        self.mem(60)
        self.assertEqual(self.collect()["units"]["qwen38-qwen4-35b-fp8.service"]["verdict"], "fits")

    def test_no_lane_serving_and_a_box_held_by_others(self):
        self.cp.LIFE["states"] = {}
        # 60 GiB free: the 46.7 GiB of Qwen4 FP8 leave 13.3, the 27B's 58.6 GiB minimum would leave 1.4, under 4
        self.mem(60)
        r = self.collect()
        self.assertIsNone(r["serving"])
        self.assertEqual(r["units"]["qwen38-qwen4-35b-fp8.service"]["verdict"], "fits")
        self.assertEqual(r["units"]["qwen38-sglang.service"]["verdict"], "no")

    def test_a_share_lane_is_checked_by_the_share_its_installed_unit_gives(self):
        cp = self.cp
        saved = cp.UNIT_DIR
        try:
            cp.UNIT_DIR = self.t / "units"
            cp.UNIT_DIR.mkdir()
            (cp.UNIT_DIR / "qwen38-mistral-5-nano.service").write_text(
                "ExecStart=/bin/bash -c 'docker run x --gpu-memory-utilization=0.5 y --gpu-memory-utilization 0.82'\n")
            cp.ROOM_TABLE.write_text(json.dumps({"units": {"qwen38-mistral-5-nano.service": {"kind": "share", "extra_mib": 4096}}}))
            cp.LIFE["states"] = {}
            self.mem(100)
            r = self.collect()
            v = r["units"]["qwen38-mistral-5-nano.service"]
            self.assertEqual(v["need_mib"], -(-int(124546 * 1024 * 0.82) // 1024) + 4096, v)
            self.assertEqual(v["verdict"], "no", "99.7 GiB of share and 4 GiB of extra do not fit in 100 GiB with 4 beside")
            self.mem(110)
            self.assertEqual(self.collect()["units"]["qwen38-mistral-5-nano.service"]["verdict"], "fits")
        finally:
            cp.UNIT_DIR = saved

    def test_the_repositorys_table_is_read_against_the_installed_units(self):
        cp = self.cp
        saved = cp.UNIT_DIR
        try:
            cp.UNIT_DIR = self.t / "units"
            cp.UNIT_DIR.mkdir()
            tpl = DASH.parent / "systemd"
            # the installed units: Qwen4 FP8 as its template gives it, the 27B from its 64 GB template
            (cp.UNIT_DIR / "qwen38-qwen4-35b-fp8.service").write_text((tpl / "qwen38-qwen4-35b-fp8.service.template").read_text())
            (cp.UNIT_DIR / "qwen38-sglang.service").write_text((tpl / "qwen38-sglang-64.service.template").read_text())
            cp.ROOM_TABLE = DASH.parent / "lanes" / "room.json"
            r = self.collect()
            self.assertIn("qwen38-qwen4-35b-fp8.service", r["units"])
            self.assertNotIn("qwen38-sglang.service", r["units"], "its need was measured with the 1M template")
            self.assertNotIn("qwen38-cyber-frost-35b.service", r["units"], "not installed: nothing said")
            self.assertNotIn("qwen38-nemotron.service", r["units"], "a share lane is checked by its unit")
            (cp.UNIT_DIR / "qwen38-sglang.service").write_text((tpl / "qwen38-sglang-1m.service.template").read_text())
            self.assertIn("qwen38-sglang.service", self.collect()["units"])
        finally:
            cp.UNIT_DIR = saved


if __name__ == "__main__":
    unittest.main()

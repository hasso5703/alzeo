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

    def categories(self, avail_mib, **mib):
        """/proc/meminfo with the kernel's categories: those given (MiB), nothing in the others, the rest free but for DRIVER,
        what the GPU driver holds and the kernel counts nowhere."""
        kib = {k: mib.get(k, 0) * 1024 for k in self.cp._KERNEL_CATEGORIES}
        if "MemFree" not in mib:
            kib["MemFree"] = 127535268 - mib["DRIVER"] * 1024 - sum(kib.values())
        self.cp.ROOM_MEMINFO.write_text(f"MemTotal: {mib.get('MemTotal', 0) * 1024 or 127535268} kB\nMemAvailable: {avail_mib * 1024} kB\n"
                                        + "".join(f"{k}: {v} kB\n" for k, v in kib.items()))

    def collect(self):
        out = self.cp.collect_room()
        return out.get("data", out) if isinstance(out, dict) and "data" in out and "units" not in out else out

    def test_room_identifies_the_cap_of_the_gpu_reading_it_used(self):
        data = self.cp.STATE["gpu"]["data"]
        self.assertIsNone(self.collect()["gpu_clock_at"])
        data["clock"] = {"at": 500.125}
        first = self.collect()
        data["clock"]["at"] = 504.75
        self.assertEqual(first["gpu_clock_at"], 500.125)
        self.assertEqual(self.collect()["gpu_clock_at"], 504.75)

    def test_the_serving_lanes_own_holdings_are_what_its_cgroup_gives_back_and_its_gpu_memory(self):
        r = self.collect()
        self.assertEqual(r["serving"], "qwen38-mistral-5-nano.service")
        self.assertEqual(r["serving_holds_mib"], 4 * 1024 + 96000, "anon + its GPU memory, not its page cache")
        # its shared memory, its page tables and its stacks end with it; its page cache was available already
        (self.cp.CGROUP_DIR / "system.slice" / "docker-abc123def.scope" / "memory.stat").write_text(
            f"anon {4 * 1024 ** 3}\nfile {30 * 1024 ** 3}\nkernel_stack {4 * 1024 ** 2}\npagetables {50 * 1024 ** 2}\n"
            f"shmem {387 * 1024 ** 2}\nslab {150 * 1024 ** 2}\n")
        self.assertEqual(self.collect()["serving_holds_mib"], 4 * 1024 + 387 + 50 + 4 + 96000)
        self.assertEqual(r["avail_mib"], 16 * 1024)
        self.assertEqual(r["units"]["qwen38-qwen4-35b-fp8.service"]["verdict"], "fits")
        self.assertEqual(r["units"]["qwen38-sglang.service"]["verdict"], "fits")

    def test_the_drivers_own_memory_for_the_serving_engine_is_counted_freed_by_its_stop(self):
        """On this unified memory a GPU allocation is in none of the kernel's categories: MemTotal less all of them is
        what the driver holds, the processes' GPU memory and its own. Above what it holds with no engine, that is the
        serving engine's, and its stop gives it back: left out, a Load of DeepSeek V4.1 (its gate: 116 GiB available)
        was refused for 251 MiB while Mistral 5 Nano served on the reference box, where it fits (2026-12-24)."""
        # the GPU memory listed, and 1.84 GiB the driver lists for nobody
        self.categories(16 * 1024, DRIVER=96000 + 4096 + 1884, Cached=3000)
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
        # and with nobody listed holding any, the driver's is what is left of an engine that ended: no stop gives it back
        self.cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "ready"}
        self.cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "0 MiB", "name": "VLLM::EngineCor"}]}}
        r = self.collect()
        self.assertEqual((r["serving_holds_mib"], r["driver_extra_mib"]), (4 * 1024, 0), "97.7 GiB nobody holds")

    def test_the_prediction_holds_on_real_stops(self):
        """What the box would have once the lane that serves stops, against what it had, on each stop read on the reference
        box (fixtures/lane-stops.json). DeepSeek V4.1 fits after each of them, by 0.3 to 1.2 GiB over its 116 GiB: it was
        refused from the 27B and from Qwen4 35B-A3B, and every other reading from Mistral 5 Nano (2026-12-24)."""
        cp = self.cp
        for stop in json.loads((HERE.parent / "fixtures" / "lane-stops.json").read_text())["stops"]:
            lane, mib = stop["lane"], dict(stop["meminfo_mib"])
            with self.subTest(lane=lane):
                cp.CONTAINER_ID[cp.UNIT2CONT[lane]] = "abc123def"
                (cp.CGROUP_DIR / "system.slice" / "docker-abc123def.scope" / "memory.stat").write_text(
                    "".join(f"{k} {v * 1024 ** 2}\n" for k, v in stop["cgroup_mib"].items()))
                cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": f"{stop['gpu_mib']} MiB", "name": "engine"}]}}
                cp.LIFE["states"] = {lane: "ready"}
                self.categories(mib.pop("MemAvailable"), **mib)
                told = self.collect()["free_after_mib"]
                # never more than the 0.45 GiB MemAvailable moves by itself on that box: said to fit, a lane whose start asks
                # for memory the box does not get back would stop the one that serves for nothing
                self.assertLess(told - stop["free_after_mib"], 460, f"told {told}, the box had {stop['free_after_mib']}")
                self.assertLess(stop["free_after_mib"] - told, 300, f"told {told}, the box had {stop['free_after_mib']}")
                self.assertGreaterEqual(stop["free_after_mib"], 116 * 1024)
                self.assertGreaterEqual(told, 116 * 1024, "DeepSeek V4.1 fits, and was refused")

    def test_the_kernels_tables_for_the_serving_engine_come_back_with_its_stop(self):
        """Its GPU memory weighs in two of the kernel's categories too: the IOMMU's page tables, 8 bytes for each of its 4 KiB
        pages, and the driver's lists of those pages, in the slab when the engine takes it in small blocks. Left out, DeepSeek
        V4.1 was refused for 15 MiB while Mistral 5 Nano served on the reference box, where it fits (2026-12-24)."""
        cp = self.cp
        cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "96000 MiB", "name": "VLLM::EngineCor"}]}}
        own = 4 * 1024 + 96000
        self.categories(16 * 1024, DRIVER=96000 + cp.DRIVER_IDLE_MIB, SecPageTables=18 + 150, SUnreclaim=512 + 1600)
        self.assertEqual(self.collect()["serving_holds_mib"], own + 150 + 1600)
        # never more than such tables weigh for that memory: a file server's or a virtual machine's stay
        self.categories(16 * 1024, DRIVER=96000 + cp.DRIVER_IDLE_MIB, SecPageTables=18 + 900, SUnreclaim=512 + 3000)
        self.assertEqual(self.collect()["serving_holds_mib"], own + 96000 // 512 + 96000 // 50)
        # nor when the lists show outside every category too: the two are one thing, read in two places
        self.categories(16 * 1024, DRIVER=96000 + cp.DRIVER_IDLE_MIB + 1500, SUnreclaim=512 + 3000)
        self.assertEqual(self.collect()["serving_holds_mib"], own + 96000 // 50)
        # an idle kernel's own, less than on the reference box: nothing is taken off
        self.categories(16 * 1024, DRIVER=96000 + 700, SecPageTables=2, SUnreclaim=200)
        self.assertEqual(self.collect()["serving_holds_mib"], own)

    def test_what_a_dead_engine_left_on_the_gpu_is_nobodys_to_give_back(self):
        """An engine killed hard can leave its GPU memory with the driver, listed for no process (sglang#40948): no stop
        gives that back, and only the lane's own lists come with it. Counted whole, 16 GiB of it had the lane that serves
        stopped for one that did not fit (fifth code review of v1.70.2). While the lane loads, nvidia-smi lists its GPU
        memory late, by tens of GiB for some seconds: all of it is the lane's."""
        cp = self.cp
        left = 16 * 1024
        cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "96000 MiB", "name": "VLLM::EngineCor"}]}}
        self.categories(4 * 1024, DRIVER=96000 + cp.DRIVER_IDLE_MIB + left)
        self.assertEqual(self.collect()["serving_holds_mib"], 4 * 1024 + 96000 + 96000 // 50)
        cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "30000 MiB", "name": "VLLM::EngineCor"}]}}
        for state, holds in (("ready", 30000 + 30000 // 50), ("loading-weights", 30000 + left), ("stopping", 30000 + left)):
            with self.subTest(state=state):
                cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": state}
                self.categories(70 * 1024, DRIVER=30000 + cp.DRIVER_IDLE_MIB + left)
                self.assertEqual(self.collect()["serving_holds_mib"], 4 * 1024 + holds)

    def test_the_drivers_part_of_a_lane_beside_alone_is_handed_to_the_page(self):
        """No engine serves and the OCR lane is alone on the GPU: a Load whose journey stops it gets the driver's part back
        too. Handed over only while a lane served, it was missing just then."""
        cp = self.cp
        scope = cp.CGROUP_DIR / "system.slice" / "docker-0c0c0c0c.scope"
        scope.mkdir(parents=True)
        (scope / "memory.stat").write_text(f"anon {2 * 1024 ** 3}\nfile 0\n")
        self.docker["qwen38-ocr"] = "0c0c0c0c"
        (cp.ROOM_PROC / "301" / "cgroup").write_text("0::/system.slice/docker-0c0c0c0c.scope\n")
        cp.STATE["gpu"] = {"data": {"procs": [{"pid": 301, "mem": "11000 MiB", "name": "sglang::scheduler"}]}}
        cp.LIFE["states"] = {"qwen38-ocr.service": "ready"}
        self.categories(100 * 1024, DRIVER=11000 + cp.DRIVER_IDLE_MIB + 150)
        r = self.collect()
        self.assertEqual((r["serving"], r["serving_holds_mib"], r["side_holds_mib"]), (None, 0, {"qwen38-ocr.service": 2048 + 11000}))
        self.assertEqual((r["driver_extra_mib"], r["driver_extra_sides"]), (150, ["qwen38-ocr.service"]))
        # what an engine that ended left beside it is not
        self.categories(100 * 1024, DRIVER=11000 + cp.DRIVER_IDLE_MIB + 16 * 1024)
        self.assertEqual(self.collect()["driver_extra_mib"], 11000 // 50)

    def test_the_other_holders_are_named_and_the_lanes_own_are_not(self):
        r = self.collect()
        self.assertIn("python3 25.0 GiB", r["holders"])
        self.assertIn("GPU: 301 python3 4.0 GiB", r["holders"])
        self.assertFalse(any("VLLM" in h for h in r["holders"]), r["holders"])
        self.assertFalse(any("small" in h for h in r["holders"]), "under 1 GiB, not named")

    def test_a_dead_engine_the_driver_still_lists_is_named_and_one_just_stopped_is_not(self):
        """nvidia-smi goes on listing an engine that is gone while its memory is held (sglang#40948): it had no name left
        when the GPU was read, and it is what holds the memory. One that had its name then and is gone now is the lane's
        own, just stopped (fifth code review of v1.70.2)."""
        self.cp.STATE["gpu"] = {"data": {"procs": [{"pid": 201, "mem": "96000 MiB", "name": "VLLM::EngineCor"},
                                                   {"pid": 777, "mem": "16384 MiB", "name": ""},
                                                   {"pid": 778, "mem": "9000 MiB", "name": "sglang::schedul"}]}}
        r = self.collect()
        self.assertIn("GPU: 777 ? 16.0 GiB", r["holders"])
        self.assertIn({"name": "?", "pid": 777, "mib": 16384, "gpu": True}, r["others"])
        self.assertFalse([o for o in r["others"] if o["pid"] == 778], r["others"])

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
        # named as the lane it is, once and whole: the pool of Now and a refusal said "sglang::scheduler 10.7 GiB on the GPU"
        # of a lane the page shows running (found in review of v1.70.2)
        self.assertEqual([o for o in r["others"] if o.get("unit")],
                         [{"name": "the OvisOCR3 lane", "pid": None, "mib": 2048 + 11000, "gpu": False, "unit": "qwen38-ocr.service"}])
        self.assertFalse([o for o in r["others"] if o["pid"] == 401], r["others"])
        self.assertEqual(r["others_mib"], 25600 + 4096 + 2048 + 11000)
        self.assertIn("the OvisOCR3 lane 12.7 GiB", r["holders"])
        self.assertFalse([h for h in r["holders"] if "401" in h], r["holders"])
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

    def test_a_lane_beside_that_cannot_be_counted_leaves_its_processes_named(self):
        """Its cgroup gone or not found yet: what it holds is not known, and its GPU memory is still somebody's."""
        cp = self.cp
        d = cp.ROOM_PROC / "401"
        d.mkdir(parents=True)
        (d / "status").write_text(f"Name:\tsglang::schedul\nRssAnon:\t{GIB_KIB // 2} kB\n")
        (d / "cgroup").write_text("0::/system.slice/docker-0c0c0c0c.scope\n")
        cp.STATE["gpu"]["data"]["procs"].append({"pid": 401, "mem": "11000 MiB", "name": "sglang::scheduler"})
        cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "ready", "qwen38-ocr.service": "ready"}
        r = self.collect()
        self.assertEqual(r["side_holds_mib"], {"qwen38-ocr.service": None})
        self.assertIn({"name": "sglang::scheduler", "pid": 401, "mib": 11000, "gpu": True}, r["others"])

    def test_a_units_comments_say_nothing_of_its_settings(self):
        """TensorFold's unit explains its flags above its command ("--prompt-cache-gib 16: ..."): with the flag changed in the
        command alone, the comment still held the measured one, and a Load was refused on a need that is not this unit's.
        A share quoted in a comment is none either (found in review of v1.70.2)."""
        cp = self.cp
        saved = cp.UNIT_DIR
        self.addCleanup(setattr, cp, "UNIT_DIR", saved)
        cp.UNIT_DIR = self.t / "units"
        cp.UNIT_DIR.mkdir()
        cp.ROOM_TABLE.write_text(json.dumps({"units": {
            "qwen38-qwen4-35b-fp8.service": {"kind": "fixed", "need_mib": 47848, "measured_with": ["--prompt-cache-gib 16"]},
            "qwen38-mistral-5-nano.service": {"kind": "share", "extra_mib": 4096}}}))
        tf, nano = (cp.UNIT_DIR / f"qwen38-{u}.service" for u in ("qwen4-35b-fp8", "mistral-5-nano"))
        nano.write_text("[Service]\nExecStart=/bin/x --gpu-memory-utilization 0.82 \\\n  --port 30000\n"
                        "# --gpu-memory-utilization 0.30 was tried\n")
        for gib, there in ((16, True), (8, False)):
            tf.write_text(f"[Service]\n#   --prompt-cache-gib 16: the prompts it keeps\nExecStart=/bin/x \\\n  --prompt-cache-gib {gib}\n")
            r = self.collect()
            self.assertEqual("qwen38-qwen4-35b-fp8.service" in r["units"], there, gib)
            self.assertEqual(r["units"]["qwen38-mistral-5-nano.service"]["share"], 0.82)

    def cannot_tell(self, r):
        self.assertTrue(r["units"] and all(v["fits"] is None for v in r["units"].values()), r)
        # unknown is said as unknown: at 0, the pool of Now took the lane's own engine for another program's
        self.assertIsNone(r["serving_holds_mib"], r)
        self.assertEqual((r["others"], r["others_mib"], r["holders"]), ([], 0, []), "its own engine may be among them")

    def test_with_its_cgroup_gone_it_cannot_tell_and_refuses_nothing(self):
        shutil.rmtree(self.cp.CGROUP_DIR / "system.slice" / "docker-abc123def.scope")
        self.cannot_tell(self.collect())

    def test_a_lane_whose_container_is_not_there_yet_holds_nothing(self):
        """Its guard waits for room up to 10 minutes, or docker fetches its image: docker says that it runs none, which is
        known, not unknown. Read as unknown, the page named no other program just when its banner asks to close some, and
        showed their GPU memory as the lane's (fourth code review of v1.70.2)."""
        cp = self.cp
        cp.STATE["gpu"] = {"data": {"procs": [{"pid": 301, "mem": "4096 MiB", "name": "python3"}]}}
        cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "starting"}
        shutil.rmtree(cp.ROOM_PROC / "201")
        self.assertEqual(cp.container_id("qwen38-mistral-5-nano"), "", "docker answered, and runs none under that name")
        r = self.collect()
        self.assertEqual((r["serving_holds_mib"], r["free_after_mib"]), (0, 16 * 1024))
        self.assertEqual([(o["name"], o["mib"], o["gpu"]) for o in r["others"]], [("python3", 25600, False), ("python3", 4096, True)])
        self.assertIn("python3 25.0 GiB", r["holders"])
        self.assertEqual(r["units"]["qwen38-qwen4-35b-fp8.service"]["verdict"], "no", "16 GiB available, nothing to free")
        # the engine that just stopped, on the GPU panel's last reading and gone since, is no program to close
        cp.STATE["gpu"]["data"]["procs"].append({"pid": 999, "mem": "96000 MiB", "name": "VLLM::EngineCor"})
        self.assertNotIn(999, [o["pid"] for o in self.collect()["others"]])
        # at its stop, its container gone and its memory still on its way back: what it holds is not known
        cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "stopping"}
        self.cannot_tell(self.collect())
        cp.LIFE["states"] = {"qwen38-mistral-5-nano.service": "starting"}
        # docker did not answer: whether it runs one is not known, and nothing is told
        silent = cp.Ran("")
        silent.ok = False
        cp.run = lambda argv, **kw: silent
        self.assertEqual(cp.container_id("qwen38-mistral-5-nano"), "")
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

    def test_a_share_set_in_a_drop_in_is_the_one_weighed(self):
        """As systemd runs the unit, and as the start guard reads it: `systemctl edit` with a smaller share left the cockpit
        refusing a Load for the share of the unit's own file (review of v1.71.0)."""
        cp = self.cp
        saved = cp.UNIT_DIR
        self.addCleanup(setattr, cp, "UNIT_DIR", saved)
        cp.UNIT_DIR = self.t / "units"
        unit, more = cp.UNIT_DIR / "qwen38-nemotron.service", cp.UNIT_DIR / "qwen38-nemotron.service.d"
        more.mkdir(parents=True)
        unit.write_text("[Service]\nExecStartPre=/bin/true\nExecStart=/bin/bash -c 'docker run x --gpu-memory-utilization 0.70'\n")
        cp.ROOM_TABLE.write_text(json.dumps({"units": {unit.name: {"kind": "share", "extra_mib": 6656}}}))
        cp.LIFE["states"] = {}
        self.mem(90)
        need = lambda share: -(-int(124546 * 1024 * share) // 1024) + 6656
        (more / "disk.conf").write_text("[Unit]\nRequiresMountsFor=/mnt/ssd\n# ExecStart=\n")
        v = self.collect()["units"][unit.name]
        self.assertEqual((v["need_mib"], v["verdict"]), (need(0.70), "no"), "a drop-in that gives no command changes none")
        (more / "share.conf").write_text("[Service]\nExecStart=\nExecStart=/bin/bash -c 'docker run x \\\n  --gpu-memory-utilization 0.50'\n")
        v = self.collect()["units"][unit.name]
        self.assertEqual((v["need_mib"], v["verdict"]), (need(0.50), "fits"))
        said = cp.unit_in_force(unit.name)
        self.assertNotIn("0.70", said)
        self.assertIn("ExecStartPre=/bin/true", said)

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

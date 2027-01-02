#!/usr/bin/env python3
"""No engine starts on GPU memory the last one has not given back.

Issue #26: a 27B engine died with "CUDA error: operation not permitted" and systemd started
it again 17 s later, the window sglang#40948 blames for a DGX Spark frozen 9.5 h until a
power cycle. Measured on the reference box (2026-10-01): a crashed engine's 92 GB comes back
2 to 5 s after its scheduler dies, so the relaunch lands on free memory; the freeze is the
other case, a driver that kept a dead engine's memory while the next start piled on top of
it. Every engine unit now runs engine-preflight.sh first, which refuses a start while what
is left of an engine holds GPU memory, while the driver holds memory no process accounts
for, or while nvidia-smi does not answer, and lets anything else through.

These run the guard as written against a fake /proc/meminfo, a fake nvidia-smi and a fake
/proc, and pin where the units and the installers put it."""
import importlib.util
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import where  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
GUARD = REPO / "lanes/engine-preflight.sh"
UNITS = {"qwen38-sglang.service.template": "qwen38-sglang.service",
         "qwen38-sglang-1m.service.template": "qwen38-sglang.service",
         "qwen38-flash.service.template": "qwen38-flash.service",
         "qwen38-image.service.template": "qwen38-image.service",
         "qwen38-video.service.template": "qwen38-video.service",
         "qwen38-kolibri.service.template": "qwen38-kolibri.service"}
# MemTotal minus every category the kernel accounts for: 1.35 GiB, the reference box's own
# figure with no engine and a desktop session (1.1 GiB measured)
MEMINFO = """MemTotal:       127535084 kB
MemFree:        102000000 kB
MemAvailable:   120000000 kB
Buffers:           10000 kB
Cached:         17000000 kB
SwapCached:        50000 kB
AnonPages:       4000000 kB
KReclaimable:    1500000 kB
SUnreclaim:      1400000 kB
KernelStack:       40000 kB
PageTables:       100000 kB
SecPageTables:         0 kB
Percpu:            20000 kB
"""


# the llama.cpp lane's container, as docker inspect gives its id, and the cgroup its processes run in
LANE_ID = "ab" * 32


class Box:
    """A fake /proc with eight processes: 101 an SGLang scheduler, 102 SGLang's launcher
    (a python3 whose command line names sglang), 103 somebody's own training script, 104
    vLLM's engine core (the Kolibri lane), 105 vLLM's API server, 106 somebody's own script
    in a directory named vllm, 107 somebody's own llama-server, 108 the llama.cpp lane's
    llama-server in its container; and a fake docker, which knows no container until told."""

    def __init__(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="preflight-"))
        self.proc = self.t / "proc"
        for pid, comm, cmd in (("101", "sglang::schedul", "x"),
                               ("102", "python3", "python3\0-m\0sglang.launch_server"),
                               ("103", "python3", "python3\0train.py"),
                               ("104", "VLLM::EngineCor", "VLLM::EngineCore"),
                               ("105", "python3", "/usr/bin/python3\0/usr/local/bin/vllm\0serve\0Aleph-Alpha/Kolibri-1"),
                               ("106", "python3", "python3\0/home/u/vllm/benchmarks/bench.py"),
                               ("107", "llama-server", "/home/u/llama.cpp/build/bin/llama-server\0-m\0x.gguf"),
                               ("108", "llama-server", "/app/llama-server\0-m\0/root/.cache/huggingface/x.gguf")):
            (self.proc / pid).mkdir(parents=True)
            (self.proc / pid / "comm").write_text(comm + "\n")
            (self.proc / pid / "cmdline").write_text(cmd + "\0")
        (self.proc / "107" / "cgroup").write_text("0::/user.slice/user-1000.slice/session-2.scope\n")
        (self.proc / "108" / "cgroup").write_text(f"0::/system.slice/docker-{LANE_ID}.scope\n")
        self.meminfo(0)
        self.docker("exit 1")

    def in_container(self, pid, container_id, comm="llama-server", cmd="/app/llama-server\0-m\0x.gguf"):
        """One more process, running in the container whose id is container_id."""
        (self.proc / pid).mkdir(parents=True)
        (self.proc / pid / "comm").write_text(comm + "\n")
        (self.proc / pid / "cmdline").write_text(cmd + "\0")
        (self.proc / pid / "cgroup").write_text(f"0::/system.slice/docker-{container_id}.scope\n")

    def docker_containers(self, ids):
        """The docker the guard asks the llama.cpp lanes' container ids of, in one call: one
        "{{.Name}} {{.Id}}" line per container it is given (ids: {container: id})."""
        lines = " ".join(f'[ "$a" = {c} ] && echo "/{c} {i}";' for c, i in ids.items())
        self.docker(f'for a in "$@"; do {lines} done')

    def meminfo(self, orphan_gib):
        """The fake meminfo, with orphan_gib more GiB that no kernel category accounts for."""
        free = 102000000 - int(orphan_gib * 1048576)
        (self.t / "meminfo").write_text(re.sub(r"MemFree: +\d+", f"MemFree:        {free}", MEMINFO))

    def smi(self, body):
        (self.t / "smi").write_text("#!/bin/sh\n" + body + "\n")
        (self.t / "smi").chmod(0o755)

    def docker(self, body):
        """The docker the guard asks the llama.cpp lane's container id of: never the box's own."""
        (self.t / "docker").write_text("#!/bin/sh\n" + body + "\n")
        (self.t / "docker").chmod(0o755)

    def run(self, wait_s=2, smi_timeout_s=10, extra=None, mode=None):
        env = {"PATH": "/usr/bin:/bin", "QWEN38_PREFLIGHT_MEMINFO": str(self.t / "meminfo"),
               "QWEN38_PREFLIGHT_SMI": str(self.t / "smi"), "QWEN38_PREFLIGHT_PROC": str(self.proc),
               "QWEN38_PREFLIGHT_WAIT_S": str(wait_s), "QWEN38_PREFLIGHT_STEP_S": "1",
               "QWEN38_PREFLIGHT_SMI_TIMEOUT_S": str(smi_timeout_s),
               "QWEN38_PREFLIGHT_DOCKER": str(self.t / "docker"),
               # the repository's registry, named: the script looks for nothing beside itself
               "QWEN38_PREFLIGHT_REGISTRY": str(REPO / "lanes/lane_registry.py"),
               # the room mode's table of measured needs: none unless a test writes one (room.json in the box)
               "QWEN38_PREFLIGHT_ROOM_FILE": str(self.t / "room.json"), **(extra or {})}
        t0 = time.monotonic()
        r = subprocess.run(["bash", str(GUARD), "qwen38-test.service"] + ([mode] if mode else []), capture_output=True,
                           text=True, env=env, timeout=120)
        return r.returncode, r.stdout + r.stderr, time.monotonic() - t0

    def done(self):
        shutil.rmtree(self.t, ignore_errors=True)


class WhatBlocksAStart(unittest.TestCase):
    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)

    def test_nothing_held_starts_at_once(self):
        self.box.smi("exit 0")
        rc, out, secs = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("preflight: qwen38-test.service starts: no GPU memory held from before", out)
        self.assertLess(secs, 2, out)

    def test_a_scheduler_still_holding_memory_is_refused_and_named(self):
        self.box.smi('echo "101, sglang::scheduler, 89531"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        self.assertIn("preflight: qwen38-test.service waits: what is left of an engine still holds 87 GiB", out)
        self.assertIn("preflight: NOT starting qwen38-test.service:", out)
        self.assertIn("101 sglang::schedul 89531 MiB", out)
        self.assertEqual(out.count("waits:"), 1, "one waiting line per reason, not one per poll")

    def test_the_launcher_and_a_pid_the_system_lost_are_remnants_too(self):
        for line, named in (('echo "102, python3, 40000"', "102 python3 40000 MiB"),
                            ('echo "999, python3, 30000"', "999 gone 30000 MiB")):
            with self.subTest(named=named):
                self.box.smi(line)
                rc, out, _ = self.box.run()
                self.assertEqual(rc, 1, out)
                self.assertIn(named, out)

    def test_what_is_left_of_a_vllm_engine_is_a_remnant_too(self):
        """The Kolibri lane runs vLLM: its engine core and its API server hold the GPU like
        SGLang's scheduler does, and a start on top of them is the same freeze."""
        for line, named in (('echo "104, VLLM::EngineCore, 75000"', "104 VLLM::EngineCor 75000 MiB"),
                            ('echo "105, python3, 3000"', "105 python3 3000 MiB")):
            with self.subTest(named=named):
                self.box.smi(line)
                rc, out, _ = self.box.run()
                self.assertEqual(rc, 1, out)
                self.assertIn(named, out)

    def test_what_is_left_of_a_tensorfold_engine_is_a_remnant_too(self):
        """The two TensorFold lanes (v1.65.0) run tensorfold-native, which holds the GPU as SGLang's scheduler does: the
        kernel keeps 15 characters of its name, and its command line names it whole. Read as another program's, a lane
        loaded after one of them started on memory the driver had not given back yet."""
        self.box.in_container("109", "cd" * 32, comm="tensorfold-nati",
                              cmd="tensorfold-native\0serve\0/model/x\0--name\0qwen4-35b-a3b-fp8")
        (self.box.proc / "110").mkdir(parents=True)
        (self.box.proc / "110" / "comm").write_text("bash\n")
        (self.box.proc / "110" / "cmdline").write_text("/opt/tensorfold/native/bin/tensorfold-native\0serve\0x\0")
        for line, named in (('echo "109, tensorfold-native, 61000"', "109 tensorfold-nati 61000 MiB"),
                            ('echo "110, bash, 9000"', "110 bash 9000 MiB")):
            with self.subTest(named=named):
                self.box.smi(line)
                rc, out, _ = self.box.run()
                self.assertEqual(rc, 1, out)
                self.assertIn("what is left of an engine still holds", out)
                self.assertIn(named, out)

    def test_another_programs_llama_server_never_blocks_a_start(self):
        """A llama-server is the llama.cpp lane's engine only in that lane's container: told by
        its name alone, the user's own llama-server on the GPU held every lane's start back
        (code review of v1.48.0, 2026-11-12)."""
        self.box.docker_containers({"qwen38-flash-unsloth": LANE_ID})
        self.box.smi('echo "107, llama-server, 30000"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 107 llama-server 30000 MiB", out)

    def test_what_is_left_of_the_llamacpp_lanes_engine_is_a_remnant(self):
        self.box.docker_containers({"qwen38-flash-unsloth": LANE_ID})
        self.box.smi('printf "108, llama-server, 30000\\n107, llama-server, 20000\\n"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        reason = out.split("NOT starting", 1)[1]
        self.assertIn("108 llama-server 30000 MiB", reason)
        self.assertNotIn("107 llama-server", reason)
        # and with no such container, a llama-server is nobody's remnant
        self.box.docker("exit 1")
        self.box.smi('echo "108, llama-server, 30000"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)

    def test_what_is_left_of_the_transcribe_lanes_engine_is_a_remnant_too(self):
        """Every llama.cpp lane's left-behind llama-server holds a start back, not only the Unsloth
        GGUF lane's: the transcribe lane runs its own in qwen38-transcribe (qwen38-transcribe.service
        names that container), and a stop that did not take the container leaves it holding the GPU,
        which is the pile-on sglang#40948 froze a box on."""
        tid = "cd" * 32
        self.box.in_container("109", tid)
        self.box.docker_containers({"qwen38-flash-unsloth": LANE_ID, "qwen38-transcribe": tid})
        self.box.smi('echo "109, llama-server, 30000"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        reason = out.split("NOT starting", 1)[1]
        self.assertIn("109 llama-server 30000 MiB", reason)
        self.assertNotIn("other programs", reason)
        # and a llama-server of another program still never blocks, beside ours
        self.box.smi('printf "109, llama-server, 30000\\n107, llama-server, 20000\\n"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        reason = out.split("NOT starting", 1)[1]
        self.assertIn("109 llama-server 30000 MiB", reason)
        self.assertNotIn("107 llama-server", reason)

    def test_the_installed_copy_reads_the_llamacpp_containers_from_the_units_dir(self):
        """The copy the units run (~/.config/qwen38/engine-preflight.sh) has no lane_registry.py
        beside it: it reads the units' directory, where each llama.cpp lane's unit runs the files'
        check (llamacpp-files.sh, the marker the uninstall reads too) and names its container."""
        tid = "cd" * 32
        self.box.in_container("109", tid)
        units = self.box.t / "units"
        units.mkdir()
        (units / "qwen38-sglang.service").write_text(
            "ExecStart=/bin/bash -c 'exec docker run --rm --name qwen38-sglang x'\n")
        (units / "qwen38-transcribe.service").write_text(
            "ExecStart=/bin/bash -c 'bash $check qwen38-transcribe.service transcribe f || exit $?; \\\n"
            "  exec docker run --rm --name qwen38-transcribe --gpus all x'\n".replace("$check", "llamacpp-files.sh"))
        (units / "qwen38-flash-unsloth.service").write_text(
            "ExecStart=/bin/bash -c 'bash llamacpp-files.sh qwen38-flash-unsloth.service flash-unsloth f || exit $?; \\\n"
            "  exec docker run --rm --name qwen38-flash-unsloth --gpus all x'\n")
        self.box.docker_containers({"qwen38-transcribe": tid})
        self.box.smi('echo "109, llama-server, 30000"')
        rc, out, _ = self.box.run(extra={"QWEN38_PREFLIGHT_REGISTRY": str(self.box.t / "no-registry.py"),
                                         "QWEN38_PREFLIGHT_UNITS_DIR": str(units)})
        self.assertEqual(rc, 1, out)
        self.assertIn("109 llama-server 30000 MiB", out.split("NOT starting", 1)[1])

    def test_another_programs_gpu_memory_never_blocks_a_start(self):
        """Somebody's own GPU work is no remnant: the lane starts and the journal names it."""
        self.box.smi('echo "103, python3, 16578"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 103 python3 16578 MiB", out)

    def test_a_path_with_vllm_in_it_is_not_an_engine(self):
        """Any command line holding "vllm/" was a remnant, so a script of one's own in a vllm
        checkout held every lane's start (found in review, 2026-10-14)."""
        self.box.smi('echo "106, python3, 3000"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 106 python3 3000 MiB", out)

    def test_a_small_remnant_is_below_the_line(self):
        """The tokenizer of an engine being torn down holds 196 MiB for a few seconds."""
        self.box.smi('echo "101, sglang::scheduler, 196"')
        self.assertEqual(self.box.run()[0], 0)
        self.box.smi('echo "101, sglang::scheduler, 2049"')
        self.assertEqual(self.box.run()[0], 1)

    def test_memory_the_driver_keeps_for_nobody_is_refused_past_16_gib(self):
        self.box.smi("exit 0")
        self.box.meminfo(14.0)        # 1.35 + 14.0 = 15.35 GiB unaccounted: a desktop at its worst
        self.assertEqual(self.box.run()[0], 0)
        self.box.meminfo(15.0)        # 16.35 GiB
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        self.assertIn("the GPU driver holds 16.3 GiB that no process accounts for", out)

    def test_listed_memory_is_not_counted_as_the_drivers_own(self):
        """An engine holding 50 GiB raises the unaccounted figure by 50 GiB: that is its own,
        not memory the driver keeps for nobody."""
        self.box.meminfo(50.0)
        self.box.smi('echo "103, python3, 51200"')
        self.assertEqual(self.box.run()[0], 0)

    def test_a_driver_that_does_not_answer_is_refused(self):
        for body in ("exit 9", "sleep 30"):
            with self.subTest(smi=body):
                self.box.smi(body)
                rc, out, secs = self.box.run(wait_s=1, smi_timeout_s=1)
                self.assertEqual(rc, 1, out)
                self.assertIn("the GPU driver does not answer nvidia-smi", out)
                self.assertLess(secs, 15, "a hung nvidia-smi is cut off, not waited for")

    def test_odd_lines_are_read_or_left_out(self):
        """[N/A] memory has nothing to count, and a process name may hold commas."""
        self.box.smi('echo "103, python3, [N/A]"; echo ""; echo "103, my,odd,app, 16578"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 103 python3 16578 MiB", out)
        self.box.smi('echo "101, sglang, odd, 60000"')
        self.assertEqual(self.box.run()[0], 1)

    def test_memory_released_while_it_waits_lets_the_start_through(self):
        flag = self.box.t / "released"
        self.box.smi(f'[ -f {flag} ] || echo "101, sglang::scheduler, 60000"')
        proc = subprocess.Popen(["sh", "-c", f"sleep 2; touch {flag}"])
        self.addCleanup(proc.wait)
        rc, out, secs = self.box.run(wait_s=20)
        self.assertEqual(rc, 0, out)
        self.assertIn("waits:", out)
        self.assertIn("starts:", out)
        self.assertLess(secs, 10, out)


# the OvisOCR3 lane's engine container (v1.62), as docker inspect gives its id
OCR_ID = "ef" * 32


class TheEngineOfALaneBeside(unittest.TestCase):
    """The OvisOCR3 lane runs SGLang on the GPU beside the lane that serves (v1.62). Its engine, in its container, is no remnant
    for a text lane that starts beside it: counted as one, a text lane would never start again while documents can be read. And
    its own start runs the guard "beside": the text engine then serves, alive, and is no remnant either, while what the driver
    keeps for a process that is gone, or for nobody, still refuses it (sglang#40948's freeze is no less one beside)."""

    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)

    def test_its_engine_in_its_container_never_blocks_a_text_lane(self):
        self.box.in_container("201", OCR_ID, comm="sglang::schedul", cmd="python3\0-m\0sglang.launch_server")
        self.box.docker_containers({"qwen38-ocr": OCR_ID})
        self.box.smi('echo "201, sglang::scheduler, 6100"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 201 sglang::schedul 6100 MiB", out)

    def test_an_sglang_process_out_of_its_container_is_still_a_remnant(self):
        # its container gone (docker knows it no more): what is left of it is a remnant, as any engine's
        self.box.in_container("201", OCR_ID, comm="sglang::schedul", cmd="python3\0-m\0sglang.launch_server")
        self.box.smi('echo "201, sglang::scheduler, 6100"')
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        self.assertIn("201 sglang::schedul 6100 MiB", out.split("NOT starting", 1)[1])

    def test_a_docker_that_does_not_answer_never_counts_a_live_engine_beside(self):
        """A Load runs a pull or a prune and docker then answers only past DOCKER_TIMEOUT_S: what it would have said
        is unknown, and no live process is ever counted "beside" for lack of an answer. beside_engine serves the main
        lanes' preflight only (remnant leaves early in mode beside), and there a live SGLang or vLLM holding memory
        stays what it is, a remnant: the guard waits (docker is asked again on every pass) and then refuses, it never
        says "starts" on an unknown. What a Load leaves dying in the lane before is exactly this: its 90 GiB must be
        waited for, or the next engine piles on memory the driver has not given back (sglang#40948)."""
        self.box.in_container("201", OCR_ID, comm="sglang::schedul", cmd="python3\0-m\0sglang.launch_server")
        self.box.smi('echo "201, sglang::scheduler, 6100"')
        self.box.docker("exec sleep 30 1>&-")       # hangs, cut off by timeout at 1 s: rc 124, no output
        # 5 s, not the helper's 2: every look waits for docker's cut-off (1 s), and the guard counts whole seconds
        # ($SECONDS): a first look that ended past the shell's second second refused at once, with no line saying it
        # waited (the release CI of v1.63.1, its one-process pass beside it; with docker cut at 2 s, 3 runs of 3 red at
        # 2 s and green at 5 s). The test of the cockpit's words below had the same cause (2026-10-02).
        rc, out, secs = self.box.run(wait_s=5, extra={"QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S": "1"})
        self.assertEqual(rc, 1, out)
        self.assertIn("preflight: qwen38-test.service waits:", out)
        self.assertIn("NOT starting qwen38-test.service", out)
        self.assertIn("201 sglang::schedul 6100 MiB", out.split("NOT starting", 1)[1])
        self.assertNotIn("starts:", out)
        self.assertLess(secs, 15, "the slow docker is cut off at its timeout, not waited for")
        # and a docker that answers at once, with no container: what is left of the engine is a remnant
        self.box.docker("exit 1")
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)
        self.assertIn("201 sglang::schedul 6100 MiB", out.split("NOT starting", 1)[1])

    def test_beside_the_live_engine_of_the_lane_that_serves_is_no_remnant(self):
        self.box.smi('printf "101, sglang::scheduler, 89531\n102, python3, 900\n"')
        rc, out, secs = self.box.run(mode="beside")
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 101 sglang::schedul 89531 MiB; 102 python3 900 MiB", out)
        self.assertLess(secs, 2, out)

    def test_beside_a_process_gone_or_memory_kept_for_nobody_still_refuses(self):
        self.box.smi('echo "999, python3, 30000"')
        rc, out, _ = self.box.run(mode="beside")
        self.assertEqual(rc, 1, out)
        self.assertIn("999 gone 30000 MiB", out)
        self.box.smi("exit 0")
        self.box.meminfo(20)
        rc, out, _ = self.box.run(mode="beside")
        self.assertEqual(rc, 1, out)
        self.assertIn("the GPU driver holds", out)

    def test_another_word_is_refused(self):
        self.box.smi("exit 0")
        rc, out, _ = self.box.run(mode="alone")
        self.assertEqual(rc, 2, out)
        self.assertIn("usage: engine-preflight.sh <unit name> [beside|room|room-measured]", out)

    def test_its_unit_runs_it_beside_and_its_installer_puts_it_in_place(self):
        text = (REPO / "systemd/qwen38-ocr.service.template").read_text()
        line = "ExecStartPre=/bin/bash __HOME__/.config/qwen38/engine-preflight.sh qwen38-ocr.service beside\n"
        self.assertEqual(text.count(line), 1)
        self.assertLess(text.index("ExecStartPre=-/usr/bin/docker rm -f qwen38-ocr\n"), text.index(line))
        self.assertLess(text.index(line), text.index("ExecStart="))
        inst = (REPO / "lanes/install-ocr.sh").read_text()
        self.assertIn("\n  lane_start_files_put\n", inst.split("\nput_code(){")[1].split("\n}\n")[0])
        # the container the guard asks docker about is the one the unit names
        guard = GUARD.read_text()
        self.assertIn('BESIDE_CONTAINERS="${QWEN38_PREFLIGHT_BESIDE_CONTAINER:-qwen38-ocr}"', guard)
        self.assertIn("--name qwen38-ocr --gpus all", text)


class WhereItRuns(unittest.TestCase):
    def test_every_engine_unit_runs_it_before_it_starts(self):
        for tpl, unit in UNITS.items():
            with self.subTest(tpl=tpl):
                text = (REPO / where(tpl)).read_text()
                line = f"ExecStartPre=/bin/bash __HOME__/.config/qwen38/engine-preflight.sh {unit}\n"
                self.assertEqual(text.count(line), 1, tpl)
                self.assertLess(text.index(line), text.index("ExecStart="), tpl)
                rm = re.search(r"ExecStartPre=-/usr/bin/docker rm -f \S+\n", text)
                if rm:
                    # the old container goes first, then the guard waits for its memory
                    self.assertLess(rm.start(), text.index(line), tpl)

    def test_no_attempt_outlasts_the_units_start_timeout(self):
        """systemd kills a start step after TimeoutStartSec (90 s by default, and no engine
        unit sets another): a guard killed mid-wait would refuse with no word said."""
        guard = GUARD.read_text()
        wait = int(re.search(r'WAIT_S="\$\{QWEN38_PREFLIGHT_WAIT_S:-(\d+)\}"', guard).group(1))
        step = int(re.search(r'STEP_S="\$\{QWEN38_PREFLIGHT_STEP_S:-(\d+)\}"', guard).group(1))
        smi = int(re.search(r'SMI_TIMEOUT_S="\$\{QWEN38_PREFLIGHT_SMI_TIMEOUT_S:-(\d+)\}"', guard).group(1))
        docker = int(re.search(r'DOCKER_TIMEOUT_S="\$\{QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S:-(\d+)\}"', guard).group(1))
        self.assertIn('timeout -k 2 "$SMI_TIMEOUT_S"', guard)
        self.assertIn('timeout -k 2 "$DOCKER_TIMEOUT_S"', guard)
        for tpl in UNITS:
            text = (REPO / where(tpl)).read_text()
            m = re.search(r"^TimeoutStartSec=(\d+)", text, re.M)
            budget = int(m.group(1)) if m else 90
            # the docker call asking the llama.cpp lane's container id, once a pass (2026-11-12)
            self.assertLess(wait + step + smi + 2 + docker + 2 + 5, budget, tpl)

    def test_every_installer_that_writes_such_a_unit_puts_it_in_place(self):
        """Run on its own, install-image.sh or install-video.sh would leave a unit naming a
        script that is not there, and the lane would never start. A main lane's installer puts it in place through
        lanes.sh's lane_start_files_put, which tests/test_lane_head.py runs (written only when it changed)."""
        text = (REPO / "install.sh").read_text()
        self.assertIn('put_whole "$REPO_DIR/lanes/engine-preflight.sh" "$CONFIG_DIR/engine-preflight.sh"', text)
        self.assertIn('cmp -s "$REPO_DIR/lanes/engine-preflight.sh" "$CONFIG_DIR/engine-preflight.sh"', text)
        for inst in ("install-image.sh", "install-video.sh", "install-image-h3.sh"):
            text = (REPO / where(inst)).read_text()
            # in place before the unit naming it is rendered ("$HERE/systemd/$UNIT.template")
            self.assertLess(text.index("\n  lane_start_files_put\n"), text.index('"$HERE/systemd/$UNIT.template"'), inst)
        self.assertIn("\n  lane_start_files_put\n", (REPO / where("vllm-lane.sh")).read_text().split("vlane_service_files(){")[1])
        # The service step installs the preflight before publishing the unit. Nemotron Super
        # renders a temporary file first to reject stale loader choices without changing files.
        for inst in ("install-kolibri.sh", "install-nemotron.sh", "install-nemotron-super.sh"):
            text = (REPO / where(inst)).read_text()
            put = text.index("  vlane_service_files ")
            render = text.index('"$HERE/systemd/$UNIT.template"')
            if inst == "install-nemotron-super.sh":
                validate = text.index("  lane_weight_reuse ")
                self.assertLess(render, validate, inst)
                self.assertLess(validate, put, inst)
                self.assertLess(put, text.index('  vlane_put_unit "$RENDER"'), inst)
            else:
                self.assertLess(put, render, inst)
        install = (REPO / "install.sh").read_text()
        self.assertLess(install.index('put_whole "$REPO_DIR/lanes/engine-preflight.sh"'),
                        install.index("qwen38-sglang.service.template"))

    def test_it_is_a_bash_script_that_says_what_it_does_on_one_line(self):
        guard = GUARD.read_text()
        self.assertTrue(guard.startswith("#!/usr/bin/env bash\n"))
        self.assertTrue(GUARD.stat().st_mode & 0o111, "executable in the repo")
        # the three lines the cockpit reads to say why a lane is not up yet
        for said in ('"preflight: $LANE starts:', '"preflight: $LANE waits:', '"preflight: NOT starting $LANE:'):
            self.assertIn(said, guard)


class TheCockpitReadsWhatItWrites(unittest.TestCase):
    """A contract with dashboard/lifecycle.py, run as written: the cockpit reads these lines
    from the unit's journal, and a pattern written against a remembered line would let the
    two drift apart. It sat in the cockpit's suite, where the mutation gate replays the suite
    for every mutant of lifecycle.py (309 of them), a second each."""

    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)
        spec = importlib.util.spec_from_file_location("lifecycle_read_by_the_guard_test",
                                                      REPO / "dashboard" / "lifecycle.py")
        self.lc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.lc)

    def test_its_lines_are_the_words_the_cockpit_reads(self):
        # 3 s, not 1: the guard counts whole seconds ($SECONDS), so with 1 s a first look
        # that ended past the shell's first second refused at once, with no line saying it
        # waited, and this failed once in a full local CI run (2026-10-02; reproduced with an
        # nvidia-smi that answers in 1.2 s). The service's own wait is 60 s.
        self.box.smi('echo "101, sglang::scheduler, 60000"')
        rc, out, _ = self.box.run(wait_s=3)
        self.assertEqual(rc, 1, out)
        held = "what is left of an engine still holds 58 GiB of GPU memory: 101 sglang::schedul 60000 MiB"
        lines = out.splitlines()
        self.assertEqual(self.lc.parse_preflight(lines[:1]), {"verdict": "waits", "reason": held})
        self.assertEqual(self.lc.parse_preflight(lines), {"verdict": "refused", "reason": held})
        self.box.smi("exit 0")
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.lc.parse_preflight(out.splitlines())["verdict"], "starts")

    def test_a_start_refused_for_room_is_what_the_cockpit_shows(self):
        """The room a vLLM engine asks (TheRoomAVllmEngineAsks): the cockpit reads "lacks room", flags the failed lane
        with the reason, and ends that reason with its own period."""
        self.box.smi("exit 0")
        (self.box.t / "systemctl").write_text("#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run --gpu-memory-utilization 0.74 ; }'\n")
        (self.box.t / "systemctl").chmod(0o755)
        (self.box.t / "meminfo").write_text("MemTotal:       127535268 kB\nMemAvailable:   74629120 kB\n")
        rc, out, _ = self.box.run(mode="room", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                       "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
        self.assertEqual(rc, 78, out)
        said = self.lc.parse_preflight(out.splitlines())
        self.assertEqual(said["verdict"], "lacks room", out)
        self.assertTrue(said["reason"].startswith("its engine needs 97.1 GiB available to start"), said)
        self.assertFalse(said["reason"].endswith("."), "the cockpit adds the period: a second one read \"..\"")
        flags = self.lc.preflight_flags({"state": "failed"}, unit_sub="dead", preflight=said)
        self.assertEqual(flags.get("room"), said["reason"])


    def test_a_wait_for_room_is_what_the_cockpit_shows_as_held(self):
        """The room mode's calm wait (v1.70.2): the cockpit reads its line as the lane held, with the guard's numbers."""
        self.box.smi("exit 0")
        (self.box.t / "systemctl").write_text("#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run x ; }'\n")
        (self.box.t / "systemctl").chmod(0o755)
        (self.box.t / "room.json").write_text(json.dumps({"units": {"qwen38-test.service": {"need_mib": 96 * 1024}}}))
        (self.box.t / "meminfo").write_text("MemTotal:       127535268 kB\nMemAvailable:   62914560 kB\n")
        rc, out, _ = self.box.run(mode="room", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                       "QWEN38_PREFLIGHT_ROOM_WAIT_S": "2", "QWEN38_PREFLIGHT_ROOM_SAY_S": "1"})
        self.assertEqual(rc, 78, out)
        waiting = [ln for ln in out.splitlines() if "waits for room" in ln]
        self.assertTrue(waiting, out)
        said = self.lc.parse_preflight(waiting)
        self.assertEqual(said["verdict"], "waits for room", out)
        self.assertTrue(said["reason"].startswith("its engine needs 100.0 GiB available to start and the box has 60.0 GiB"), said)
        flags = self.lc.preflight_flags({"state": "starting"}, unit_sub="running", preflight=said)
        self.assertEqual(flags.get("held"), said["reason"])
        # and once it gave up, the last word is the refusal
        self.assertEqual(self.lc.parse_preflight(out.splitlines())["verdict"], "lacks room")

# The reference box's MemTotal: 127,535,268 KiB, 130,596,114,432 bytes, the device total torch reports on GB10 (read in the
# Nano's container, 2026-12-23), and the 3 GiB the guard adds for the engine's own processes (engine-preflight.sh)
BOX_TOTAL_KIB = 127535268
EXTRA_KIB = 3072 * 1024
# and the box's floor and margin (3 + 1 GiB), which the room mode keeps beside every engine since v1.70.2
KEEP_KIB = 4 * 1048576


def vllm_asks_kib(share):
    """What vLLM asks for at its start, ceil(MemTotal in bytes x share) (vllm/v1/worker/utils.py, request_memory), in KiB
    rounded up as MemAvailable counts: in exact decimals here, not in the guard's floating point."""
    from decimal import Decimal
    b = Decimal(BOX_TOTAL_KIB * 1024) * Decimal(share)
    c = int(b) + (b != int(b))
    return -(-c // 1024)


class TheRoomAVllmEngineAsks(unittest.TestCase):
    """vLLM without an extensible KV cache asks for MemTotal x --gpu-memory-utilization at its start and stops at once when
    less is available; the guard let other programs' memory through, so such a start died and systemd started it again
    every 15 s, for good. Room, run inside the unit's ExecStart, refuses that start with exit 78, which the units do not
    restart, and says what the engine needs, what the box has and what holds it."""

    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)
        self.box.smi("exit 0")
        self.unit_command(share="0.74")

    def unit_command(self, share=None, body=None, rc=0):
        """The systemctl that shows the unit's command, as systemctl show -p ExecStart --value prints it."""
        cmd = body if body is not None else (f"/bin/bash -c docker run x --max-model-len 524288 "
                                             f"--gpu-memory-utilization {share} --max-num-seqs 32")
        (self.box.t / "systemctl").write_text(f"#!/bin/sh\necho '{{ path=/bin/bash ; argv[]={cmd} ; }}'\nexit {rc}\n")
        (self.box.t / "systemctl").chmod(0o755)

    def mem(self, avail_kib, total_kib=BOX_TOTAL_KIB):
        (self.box.t / "meminfo").write_text(f"MemTotal:       {total_kib} kB\nMemFree:        1000 kB\n"
                                            f"MemAvailable:   {avail_kib} kB\n")

    def room(self, wait_s=0):
        return self.box.run(mode="room", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                "QWEN38_PREFLIGHT_ROOM_WAIT_S": str(wait_s)})

    def test_what_vllm_asks_and_its_own_processes_start_and_a_kib_less_is_refused(self):
        """To the KiB, for each share a lane's unit or a Nano setting writes: the bound is vLLM's own arithmetic."""
        for share in ("0.615", "0.62", "0.635", "0.66", "0.70", "0.74", "0.75", "0.8", "0.80", "0.82"):
            with self.subTest(share=share):
                self.unit_command(share=share)
                want = vllm_asks_kib(share) + EXTRA_KIB + KEEP_KIB
                self.mem(want)
                rc, out, _ = self.room()
                self.assertEqual(rc, 0, out)
                self.assertIn("starts: room for its engine", out)
                self.mem(want - 1)
                rc, out, _ = self.room()
                self.assertEqual(rc, 78, out)
                self.assertIn("lacks room", out)

    def test_a_box_short_of_room_is_refused_and_told_what_holds_the_memory(self):
        for pid, name, kib in (("103", "python3", 26214400), ("107", "llama-server", 2097152), ("101", "sglang", 524288)):
            # RssAnon, what closing it gives back (v1.70.2); VmRSS adds the file pages counted as available already
            (self.box.proc / pid / "status").write_text(f"Name:\t{name}\nVmRSS:\t{kib + 9437184} kB\nRssAnon:\t{kib} kB\n")
        self.box.smi('echo "103, python3, 30000"')
        self.mem(74629120)
        rc, out, _ = self.room()
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service lacks room: its engine needs 97.1 GiB available to start (74% of the "
                      "memory, what its own processes take first and 4 GiB for the box) and the box has 71.1 GiB.", out)
        self.assertIn("The largest other holders: python3 25.0 GiB, llama-server 2.0 GiB, GPU: 103 python3 30000 MiB.", out)
        self.assertNotIn("sglang", out, "under 1 GiB, a process is not named")
        self.assertIn("Load the lane with a smaller memory setting where it has one, then start it again", out)

    def test_the_holders_are_named_whole_past_a_process_gone_and_with_the_engines_on_the_gpu(self):
        """A process gone between the glob and its read (the cockpit forks often) stopped awk at that file, and the list
        was cut short or empty; a name with a space kept its first word; and an engine holding GPU memory (an SGLang
        scheduler, counted apart as a remnant) was never named."""
        (self.box.proc / "100").mkdir()
        (self.box.proc / "100" / "status").symlink_to(self.box.t / "gone")
        (self.box.proc / "103" / "status").write_text("Name:\tWeb Content\nVmRSS:\t35651584 kB\nRssAnon:\t26214400 kB\n")
        (self.box.proc / "107" / "status").write_text("Name:\tllama-server\nVmRSS:\t11534336 kB\nRssAnon:\t2097152 kB\n")
        self.box.smi('printf "101, sglang::scheduler, 4000\\n103, python3, 30000\\n"')
        self.mem(74629120)
        rc, out, _ = self.room()
        self.assertEqual(rc, 78, out)
        self.assertIn("The largest other holders: Web Content 25.0 GiB, llama-server 2.0 GiB, "
                      "GPU: 101 sglang::schedul 4000 MiB; 103 python3 30000 MiB.", out)

    def test_the_share_is_the_units_own_command_and_its_last_flag(self):
        """The setting a Load wrote in the unit is the one checked: read from the command systemd runs, never a copy."""
        self.unit_command(body="/bin/bash -c docker run --gpu-memory-utilization=0.5 x --gpu-memory-utilization 0.82 y")
        want = vllm_asks_kib("0.82") + EXTRA_KIB + KEEP_KIB
        self.mem(want - 1)
        self.assertEqual(self.room()[0], 78)
        self.mem(want)
        self.assertEqual(self.room()[0], 0)

    def test_no_share_read_leaves_the_engine_to_check_itself(self):
        """A command without the flag, or a systemctl that does not answer: the start goes on as before this guard."""
        self.mem(1048576)
        for body, rc in (("/bin/bash -c docker run x --max-model-len 8192", 0), ("", 1)):
            with self.subTest(body=body, rc=rc):
                self.unit_command(body=body, rc=rc)
                code, out, _ = self.room()
                self.assertEqual(code, 0, out)
                self.assertIn("its engine checks its room itself", out)

    def test_memory_coming_back_is_waited_for(self):
        """The lane that served before gives its memory back within seconds: a start a little early is not refused."""
        import threading
        want = vllm_asks_kib("0.74") + EXTRA_KIB + KEEP_KIB
        self.mem(want - 1048576)
        threading.Timer(1.5, self.mem, (want,)).start()
        rc, out, secs = self.room(wait_s=6)
        self.assertEqual(rc, 0, out)
        self.assertGreater(secs, 1.0, out)


class TheMeasuredRoomOfALane(unittest.TestCase):
    """v1.70.2: the room mode reads the lane's need MEASURED on the reference box
    (room.json beside the guard: its lowest point from an empty box, and the least a lane that sizes its pool to what it
    finds starts with), keeps the cockpit's 3 GiB floor and a 1 GiB margin, waits calmly with its numbers (rule 3), and
    refuses with exit 78 and what holds the memory."""

    GIB = 1048576  # KiB

    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)
        self.box.smi("exit 0")
        # no share in the command: only the measured need decides
        (self.box.t / "systemctl").write_text("#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run x ; }'\n")
        (self.box.t / "systemctl").chmod(0o755)

    def table(self, entry):
        (self.box.t / "room.json").write_text(json.dumps({"units": {"qwen38-test.service": entry}}))

    def mem(self, avail_gib):
        (self.box.t / "meminfo").write_text(f"MemTotal:       {BOX_TOTAL_KIB} kB\nMemFree:        1000 kB\n"
                                            f"MemAvailable:   {int(avail_gib * self.GIB)} kB\n")

    def room(self, wait_s=0, say_s=30):
        return self.box.run(mode="room", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                "QWEN38_PREFLIGHT_ROOM_WAIT_S": str(wait_s),
                                                "QWEN38_PREFLIGHT_ROOM_SAY_S": str(say_s)})

    def test_the_measured_need_and_the_floor_and_margin_decide_to_the_kib(self):
        self.table({"need_mib": 96 * 1024})
        self.mem(100)
        rc, out, _ = self.room()
        self.assertEqual(rc, 0, out)
        self.assertIn("starts: room for its engine, 100.0 GiB available for the 100.0 GiB it needs", out)
        (self.box.t / "meminfo").write_text(f"MemTotal:       {BOX_TOTAL_KIB} kB\nMemAvailable:   {100 * self.GIB - 1} kB\n")
        rc, out, _ = self.room()
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service lacks room: its engine needs 100.0 GiB available to start (what it took "
                      "at its lowest point from an empty box, measured on the reference box, and a 4 GiB margin)", out)
        self.assertIn("and the box has 99.9 GiB", out, "never 100.0 needed and 100.0 there: what there is rounds down")
        self.table({"need_mib": 96 * 1024 + 11})        # and what is needed rounds up
        self.mem(100)
        self.assertIn("its engine needs 100.1 GiB available to start", self.room()[1])

    def test_a_lane_that_sizes_its_pool_starts_smaller_above_its_minimum(self):
        self.table({"need_mib": 96 * 1024, "min_need_mib": 50 * 1024})
        self.mem(70)
        rc, out, _ = self.room()
        self.assertEqual(rc, 0, out)
        self.assertIn("starts: room for a smaller pool, 70.0 GiB available, its full pool needs 100.0 GiB", out)
        self.mem(53.9)
        rc, out, _ = self.room()
        self.assertEqual(rc, 78, out)
        self.assertIn("its engine needs 54.0 GiB available to start", out)

    def test_it_waits_calmly_with_its_numbers_and_starts_once_the_memory_is_back(self):
        import threading
        self.table({"need_mib": 96 * 1024})
        self.mem(60)
        threading.Timer(2.5, self.mem, (101,)).start()
        rc, out, secs = self.room(wait_s=20, say_s=1)
        self.assertEqual(rc, 0, out)
        self.assertGreater(secs, 2.0, out)
        # 1 s on a slow runner (GitHub's, 2026-12-25)
        self.assertRegex(out, r"preflight: qwen38-test\.service waits for room: its engine needs 100\.0 GiB available to start and the "
                              r"box has 60\.0 GiB, waited [01] s of 20\.")
        self.assertGreaterEqual(out.count("waits for room"), 2, "said again while it waits")
        self.assertIn("starts: room for its engine", out)

    def test_a_table_it_cannot_read_or_without_the_lane_falls_back_to_the_share(self):
        (self.box.t / "systemctl").write_text("#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run --gpu-memory-utilization 0.74 ; }'\n")
        want = vllm_asks_kib("0.74") + EXTRA_KIB + KEEP_KIB
        for text in ("not json", json.dumps({"units": {"qwen38-other.service": {"need_mib": 10}}}),
                     json.dumps({"units": {"qwen38-test.service": {"need_mib": "96"}}})):
            with self.subTest(table=text[:30]):
                (self.box.t / "room.json").write_text(text)
                (self.box.t / "meminfo").write_text(f"MemTotal:       {BOX_TOTAL_KIB} kB\nMemAvailable:   {want} kB\n")
                self.assertEqual(self.room()[0], 0)
                (self.box.t / "meminfo").write_text(f"MemTotal:       {BOX_TOTAL_KIB} kB\nMemAvailable:   {want - 1} kB\n")
                self.assertEqual(self.room()[0], 78)

    def test_a_lane_that_sizes_its_pool_without_a_measured_minimum_is_never_refused(self):
        self.table({"kind": "adaptive", "need_mib": 96 * 1024})
        self.mem(40)
        rc, out, secs = self.room(wait_s=30)
        self.assertEqual(rc, 0, out)
        self.assertLess(secs, 10, "no wait either")
        self.assertIn("starts: with less than its full size, 40.0 GiB available where it takes 100.0 GiB from an empty box; "
                      "it starts with a smaller pool, and other programs' memory may go to swap", out)
        self.mem(101)
        rc, out, _ = self.room()
        self.assertEqual(rc, 0, out)
        self.assertIn("starts: room for its engine", out)

    def test_more_than_the_box_can_ever_have_is_refused_at_once(self):
        """A need beyond the whole memory of this box less 2 GiB: no wait frees that, so it is refused at once, not after
        10 min."""
        self.table({"kind": "fixed", "need_mib": 120 * 1024})
        self.mem(110)
        rc, out, secs = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                   "QWEN38_PREFLIGHT_ROOM_WAIT_S": "600"})
        self.assertEqual(rc, 78, out)
        self.assertLess(secs, 10, "no wait")
        self.assertIn("lacks room: its engine needs 124.0 GiB available to start", out)
        self.assertIn("more than this box can ever have with 121.6 GiB of memory in all", out)
        self.assertNotIn("waits for room", out)

    def test_a_start_that_waited_for_its_room_begins_its_engines_life_then(self):
        """lane-head.sh counts how long an engine lived from the start of the unit: the guard tells it when a wait is over, and
        says nothing when there was none (found in review of v1.70.2)."""
        self.table({"kind": "fixed", "need_mib": 96 * 1024})
        state = self.box.t / "state" / "qwen38-test.service"
        state.mkdir(parents=True)
        (self.box.t / "uptime").write_text("5150.42 1.0\n")
        inv = "a" * 32
        env = {"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"), "QWEN38_PREFLIGHT_ROOM_WAIT_S": "20",
               "QWEN38_LANE_STATE": str(self.box.t / "state"), "QWEN38_HEAD_UPTIME": str(self.box.t / "uptime"), "INVOCATION_ID": inv}
        (state / "run").write_text(f"{inv} 5000\n")
        self.mem(100)
        rc, out, _ = self.box.run(mode="room", extra=env)
        self.assertEqual((rc, (state / "run").read_text()), (0, f"{inv} 5000\n"), out)
        self.mem(60)
        back = threading.Timer(1.5, self.mem, (100,))
        back.start()
        self.addCleanup(back.join)
        rc, out, _ = self.box.run(mode="room", extra=env)
        self.assertIn("waits for room", out)
        self.assertEqual((rc, (state / "run").read_text()), (0, f"{inv} 5150\n"), out)
        # a wait that ends because the memory can no longer be read is over too
        (state / "run").write_text(f"{inv} 5000\n")
        self.mem(60)
        lost = threading.Timer(1.5, (self.box.t / "meminfo").write_text, ("MemTotal: x kB\n",))
        lost.start()
        self.addCleanup(lost.join)
        rc, out, _ = self.box.run(mode="room", extra=env)
        self.assertIn("MemAvailable not read", out)
        self.assertEqual((rc, (state / "run").read_text()), (0, f"{inv} 5150\n"), out)

    def test_a_setting_is_read_whole_and_as_the_engine_reads_it(self):
        """The cockpit's rule (dashboard/tests/test_lifecycle.py): a whole word, the last one when it is given twice."""
        self.table({"kind": "fixed", "need_mib": 96 * 1024, "measured_with": ["--parallel 16", "TF_PAGES=256"]})
        self.mem(60)
        for command, holds in (("--parallel 16 -e TF_PAGES=256", True), ("--parallel=16 -e TF_PAGES=256", True),
                               ("--parallel 160 -e TF_PAGES=256", False), ("--parallel 16 -e TF_PAGES=2560", False),
                               ("--parallel 8 --parallel 16 -e TF_PAGES=256", True), ("--parallel 16 --parallel 8 -e TF_PAGES=256", False)):
            with self.subTest(command=command):
                (self.box.t / "systemctl").write_text(
                    f"#!/bin/sh\necho '{{ argv[]=/bin/bash -c docker run x {command} ; }}'\n")
                rc, out, _ = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                        "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
                self.assertEqual(rc, 78 if holds else 0, out)

    def test_a_need_measured_with_other_settings_is_not_used(self):
        """The 27B's unit is installed from three templates (262K, 1M, 64 GB) under one name: its need, measured with
        the 1M one, names the settings it was measured with, and a unit without them is left to its engine."""
        self.table({"kind": "fixed", "need_mib": 96 * 1024,
                    "measured_with": ["--context-length 1010000", "--mem-fraction-static 0.76"]})
        self.mem(60)
        (self.box.t / "systemctl").write_text(
            "#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run x --mem-fraction-static 0.65 ; }'\n")
        rc, out, _ = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
        self.assertEqual(rc, 0, out)
        self.assertIn("starts: its unit is not set as its need was measured (--context-length 1010000 is not in its "
                      "command), its engine checks its room itself", out)
        (self.box.t / "systemctl").write_text(
            "#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run x --context-length   1010000 --mem-fraction-static 0.76 ; }'\n")
        rc, out, _ = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
        self.assertEqual(rc, 78, out)
        self.assertIn("lacks room: its engine needs 100.0 GiB available to start", out)

    def test_a_lane_with_choices_is_weighed_by_the_one_its_unit_runs(self):
        """The Muse Glimmer lane's window and memory (clients/oc-muse-glimmer.py): one need a choice, each named by its settings."""
        self.table({"kind": "fixed", "profiles": [
            {"choice": "x 256k compact", "need_mib": 40 * 1024, "measured_with": ["--context-length 262144", "--mem-fraction-static 0.32"]},
            {"choice": "x 1m shared", "need_mib": 70 * 1024, "measured_with": ["--context-length 1048576", "--mem-fraction-static 0.54"]},
            {"choice": "x 1m dedicated", "kind": "adaptive", "need_mib": 100 * 1024, "min_need_mib": 90 * 1024, "measured_with": ["--mem-fraction-static 0.8"]},
            {"choice": "broken", "need_mib": 1}, "neither"]})
        for command, avail, rc, said in (
                ("--context-length 262144 --mem-fraction-static 0.32", 45, 0, "room for its engine, 45.0 GiB available for the 44.0 GiB it needs"),
                ("--context-length 262144 --mem-fraction-static 0.32", 43, 78, "lacks room: its engine needs 44.0 GiB available to start"),
                ("--context-length 1048576 --mem-fraction-static 0.54", 45, 78, "lacks room: its engine needs 74.0 GiB available to start"),
                # a choice of its own kind: it takes what it finds, down to its minimum
                ("--context-length 1048576 --mem-fraction-static 0.8", 98, 0, "room for a smaller pool, 98.0 GiB available, its full pool needs 104.0 GiB"),
                ("--context-length 1048576 --mem-fraction-static 0.8", 93, 78, "lacks room: its engine needs 94.0 GiB available to start"),
                ("--context-length 1048576 --mem-fraction-static 0.78", 45, 0, "starts: no measured need, its engine checks its room itself")):
            with self.subTest(command=command, avail=avail):
                (self.box.t / "systemctl").write_text(f"#!/bin/sh\necho '{{ argv[]=/bin/bash -c docker run x {command} ; }}'\n")
                self.mem(avail)
                got, out, _ = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                          "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
                self.assertEqual(got, rc, out)
                self.assertIn(said, out)

    def test_room_measured_never_reads_the_share(self):
        """An engine that sizes its pool to what it finds, or whose extensible cache skips vLLM's check, says so in its
        unit (room-measured): without a measured need it starts, whatever its command's share, so a missing or older
        room.json never refuses a start the Nano makes."""
        (self.box.t / "systemctl").write_text("#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run --gpu-memory-utilization 0.82 ; }'\n")
        self.mem(60)
        rc, out, _ = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
        self.assertEqual(rc, 0, out)
        self.assertIn("starts: no measured need, its engine checks its room itself", out)
        self.table({"need_mib": 96 * 1024})
        rc, out, _ = self.box.run(mode="room-measured", extra={"QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl"),
                                                                "QWEN38_PREFLIGHT_ROOM_WAIT_S": "0"})
        self.assertEqual(rc, 78, out)
        self.assertIn("lacks room: its engine needs 100.0 GiB available to start", out)

    def test_a_vllm_lanes_own_extra_from_the_table(self):
        """What a vLLM engine's own processes take before it measures, lane by lane (Bolt 5.3 GiB)."""
        (self.box.t / "systemctl").write_text("#!/bin/sh\necho '{ argv[]=/bin/bash -c docker run --gpu-memory-utilization 0.74 ; }'\n")
        self.table({"extra_mib": 6 * 1024})
        want = vllm_asks_kib("0.74") + 6 * self.GIB + KEEP_KIB
        (self.box.t / "meminfo").write_text(f"MemTotal:       {BOX_TOTAL_KIB} kB\nMemAvailable:   {want} kB\n")
        self.assertEqual(self.room()[0], 0)
        (self.box.t / "meminfo").write_text(f"MemTotal:       {BOX_TOTAL_KIB} kB\nMemAvailable:   {want - 1} kB\n")
        self.assertEqual(self.room()[0], 78)


class TheVllmUnitsCheckTheirRoom(unittest.TestCase):
    """Every lane whose engine asks for a fixed share of the memory (--gpu-memory-utilization) runs the room check inside
    its ExecStart, before its engine, and exits 78 when it lacks room. A lane added later with that flag and no check
    fails here. The two lanes beside every lane check their own room in their units (their own lines, their own floor).
    Mistral 5 Nano's and Liquid AI LFM3's engines size an extensible KV cache, on by default in their vLLM, to the memory
    they find: they skip that start check (vllm/config/vllm.py, vllm/v1/worker/utils.py), the Nano started on the
    reference box with 97.0 GiB available for a 99.7 GiB share (2026-12-23) and LFM3's journal says it "extends it into"
    the memory free, so this check would refuse starts they make. Kolibri's vLLM 0.29.0, Nemotron's nightly 77154ca6 and
    the b12x fork of FP4-Local and Ornith raise at their start instead (their utils.py, read at the units' images).
    v1.70.2: Mistral 5 Nano runs the share check after all, with its measured extra (lanes/room.json): on 2026-12-24,
    started in 512k shared with 85 GiB available (the rest held by a program's memory), its extensible cache took that
    program's place and pushed 32 GiB of it to swap, the box down to 3.3 GiB available. LFM3 stays out (not measured)."""
    BESIDE = {"qwen38-ocr.service.template", "qwen38-clipstral.service.template"}
    EXTENSIBLE = {"qwen38-lfm3.service.template"}

    def test_an_extensible_kv_cache_is_not_checked_for_a_share_it_does_not_ask_at_once(self):
        for name in sorted(self.EXTENSIBLE):
            with self.subTest(template=name):
                text = (REPO / "systemd" / name).read_text(encoding="utf-8")
                self.assertIn("--gpu-memory-utilization", text)
                # never the share's check; the measured one (room-measured) is theirs, which never reads the share
                self.assertNotIn(".service room;", text)

    def exec_start(self, text):
        joined = re.sub(r"\\\n", " ", text)
        return next(line for line in joined.splitlines() if line.startswith("ExecStart="))

    def test_each_one_checks_before_its_engine(self):
        found = []
        for p in sorted((REPO / "systemd").glob("*.service.template")):
            text = p.read_text(encoding="utf-8")
            if "--gpu-memory-utilization" not in text or p.name in self.BESIDE | self.EXTENSIBLE:
                continue
            unit = p.name[: -len(".template")]
            found.append(unit)
            with self.subTest(unit=unit):
                start = self.exec_start(text)
                # only its refusal stops the start: any other failure of the guard (an older one without this mode,
                # a bash error) lets the engine start as before it, which checks itself
                call = f"engine-preflight.sh {unit} room; [ $$? = 78 ] && exit 78;"
                self.assertIn(call, start)
                self.assertLess(start.index(call), start.index("/usr/bin/docker run"), "before its engine")
                # a Type=notify unit (the Nano) says READY first: systemctl start, which the cockpit's unit action waits
                # for 90 s, never waits on its room (code review of v1.70.2)
                if "systemd-notify --ready" in start:
                    self.assertLess(start.index("systemd-notify --ready"), start.index(call), "after READY")
                self.assertIn(f"ExecStartPre=/bin/bash __HOME__/.config/qwen38/engine-preflight.sh {unit}\n", text)
                # the refusal is the main process's exit, which systemd starts again unless told: refused once
                self.assertIn("\nRestart=always\n", text)
                self.assertRegex(text, r"\nRestartPreventExitStatus=([0-9 ]* )?78( [0-9 ]*)?\n")
                # bash stays the main process, so the stop's mapping after the engine (exit 143) still runs
                self.assertNotIn("exec /usr/bin/docker run", start)
        self.assertEqual(found, ["qwen38-flash-local.service", "qwen38-kolibri.service", "qwen38-mistral-5-nano.service",
                                 "qwen38-nemotron-super.service", "qwen38-nemotron.service",
                                 "qwen38-ornith-122b.service"])


class TheMainUnitsCheckTheirMeasuredRoom(unittest.TestCase):
    """v1.70.2: the lanes whose need is measured on the reference box (lanes/room.json) run the measured room check
    inside their ExecStart, before their engine (the Nano after it tells systemd it is ready), and every main engine
    unit keeps a refusal (exit 78) from being started again."""
    # (template, unit): the 27B's need was measured with its 1M template, which install.sh installs as qwen38-sglang
    MEASURED = (("qwen38-sglang-1m", "qwen38-sglang"), ("qwen38-qwen4-35b", "qwen38-qwen4-35b"),
                ("qwen38-qwen4-35b-fp8", "qwen38-qwen4-35b-fp8"), ("qwen38-cyber-frost-35b", "qwen38-cyber-frost-35b"))
    NOT_ENGINES = {"qwen38-keepalive", "qwen38-speech"}
    BESIDE = {"qwen38-ocr", "qwen38-clipstral", "qwen38-embed"}

    def exec_start(self, text):
        joined = re.sub(r"\\\n", " ", text)
        return next(line for line in joined.splitlines() if line.startswith("ExecStart="))

    def test_each_measured_lane_checks_before_its_engine(self):
        for tpl, name in self.MEASURED:
            with self.subTest(template=tpl):
                text = (REPO / "systemd" / f"{tpl}.service.template").read_text(encoding="utf-8")
                start = self.exec_start(text)
                call = f"engine-preflight.sh {name}.service room-measured; [ $$? = 78 ] && exit 78;"
                self.assertIn(call, start)
                engine = start.index("docker run")
                self.assertLess(start.index(call), engine, "before its engine")
                if "systemd-notify --ready" in start:
                    self.assertLess(start.index("systemd-notify --ready"), start.index(call), "after it says it is ready")
                self.assertRegex(text, r"\nRestartPreventExitStatus=([0-9 ]* )?78( [0-9 ]*)?\n")

    def test_the_nano_checks_its_share_after_it_says_it_is_ready_and_before_its_engine(self):
        """The Nano is Type=notify: systemctl start waits for its READY, and the cockpit's unit action for 90 s. Its room
        wait (up to 10 min) comes after READY, as in the Type=simple units, so a Load does not time out on it (code
        review of v1.70.2), and no longer start timeout of its own is needed."""
        text = (REPO / "systemd" / "qwen38-mistral-5-nano.service.template").read_text(encoding="utf-8")
        start = self.exec_start(text)
        call = "engine-preflight.sh qwen38-mistral-5-nano.service room; [ $$? = 78 ] && exit 78;"
        self.assertIn(call, start)
        self.assertLess(start.index("systemd-notify --ready"), start.index(call))
        self.assertLess(start.index(call), start.index("docker run"))
        self.assertNotIn("\nTimeoutStartSec=", text)

    def test_a_unit_whose_start_can_refuse_with_78_is_not_started_again_after_it(self):
        """The converse of test_unit_lessons.py's lesson (RestartPreventExitStatus=78 only where the main process can exit
        78): every engine unit whose ExecStart can refuse with 78 (the room check, a file it lacks) keeps that refusal
        from being started again every RestartSec."""
        seen = []
        for p in sorted((REPO / "systemd").glob("qwen38-*.service.template")):
            name = p.name[: -len(".service.template")]
            if name in self.NOT_ENGINES | self.BESIDE:
                continue
            text = p.read_text(encoding="utf-8")
            start = self.exec_start(text)
            if re.search(r"exit 78|\.service room", start):
                seen.append(name)
                with self.subTest(unit=name):
                    self.assertRegex(text, r"\nRestartPreventExitStatus=([0-9 ]* )?78( [0-9 ]*)?\n")
        for name in [tpl for tpl, _ in self.MEASURED] + ["qwen38-mistral-5-nano"]:
            self.assertIn(name, seen)


USER_ID, OURS_ID, GONE_ID = "1f" * 32, "2e" * 32, "3d" * 32


class TheUsersOwnEngineIsNoRemnant(unittest.TestCase):
    """v1.70.2: a vLLM or an SGLang of the user's held every lane's start back after 60 s, then again every 15 s, for good,
    with advice to reboot that changed nothing. An engine is a remnant only when it is Alzeo's: in a lane's container
    (qwen38-*), in a native lane's unit, in a container docker no longer knows; and, prudence, when its cgroup cannot be
    read or docker does not answer. The user's own, on the machine or in a container of theirs, is another program."""

    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)
        self.docker("error: no such object: $4")

    def docker(self, unknown):
        """docker inspect, with its own words for an id it does not know: "error: no such object: ID" since docker 29.0,
        "Error: No such object: ID" up to 28 (docker/cli, cli/command/system/inspect.go at each tag)."""
        self.box.docker(f"""if [ "$1" = inspect ] && [ "$3" = '{{{{.Name}}}}' ]; then
  case "$4" in {USER_ID}) echo /my-vllm ;; {OURS_ID}) echo /qwen38-kolibri ;;
    *) echo; echo "{unknown}" >&2; exit 1 ;; esac
  exit 0
fi
exit 1""")

    def engine(self, pid, cgroup):
        (self.box.proc / pid).mkdir(parents=True)
        (self.box.proc / pid / "comm").write_text("VLLM::EngineCor\n")
        (self.box.proc / pid / "cmdline").write_text("VLLM::EngineCore\0")
        (self.box.proc / pid / "cgroup").write_text(f"0::{cgroup}\n")
        self.box.smi(f'echo "{pid}, VLLM::EngineCore, 50000"')

    def test_the_users_engine_on_the_machine_or_in_a_container_of_theirs_lets_a_start_through(self):
        for pid, cg in (("201", "/user.slice/user-1000.slice/session-2.scope"),
                        ("202", f"/system.slice/docker-{USER_ID}.scope"),
                        ("203", "/user.slice/user-1000.slice/user@1000.service/app.slice/libpod-ab12.scope")):
            with self.subTest(cgroup=cg):
                self.engine(pid, cg)
                rc, out, _ = self.box.run()
                self.assertEqual(rc, 0, out)
                self.assertIn(f"other programs hold GPU memory: {pid} VLLM::EngineCor 50000 MiB", out)

    def test_alzeos_own_engines_and_what_docker_no_longer_knows_are_remnants(self):
        for pid, cg in (("211", f"/system.slice/docker-{OURS_ID}.scope"),
                        ("212", f"/system.slice/docker-{GONE_ID}.scope"),
                        ("213", "/system.slice/qwen38-video.service"),
                        ("214", f"/docker/{OURS_ID}")):
            with self.subTest(cgroup=cg):
                self.engine(pid, cg)
                rc, out, _ = self.box.run()
                self.assertEqual(rc, 1, out)
                self.assertIn(f"what is left of an engine still holds 48 GiB of GPU memory: {pid} VLLM::EngineCor", out)

    def test_under_rootless_docker_a_container_is_told_by_its_name_too(self):
        """Rootless docker, which the installers support, runs its containers under the user's own slice: what was left of a
        lane's engine there read as the user's, and the next start piled on its memory (third code review of v1.70.2). One
        that docker does not know there is another docker's (the user's rootless one, beside the system's): theirs."""
        under = "/user.slice/user-1000.slice/user@1000.service/user.slice/docker-%s.scope"
        n = 240
        for unknown in ("error: no such object: $4", "Error: No such object: $4"):      # docker 29, docker 28 and before
            self.docker(unknown)
            for cid, rc in ((OURS_ID, 1), (USER_ID, 0), (GONE_ID, 0)):
                with self.subTest(container=cid[:2], docker=unknown):
                    n += 1
                    self.engine(str(n), under % cid)
                    code, out, _ = self.box.run()
                    self.assertEqual(code, rc, out)
        self.box.docker("sleep 5")
        rc, out, _ = self.box.run(extra={"QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S": "1"})
        self.assertEqual(rc, 1, "a docker that does not answer: unknown, so it waits and asks again " + out)

    def test_this_machines_own_docker_says_what_the_guard_reads(self):
        """The one test that asks the real docker, for an id it does not know (it reads, and changes nothing): the stubs of this
        file kept the words of docker 28 and passed, while docker 29 held the user's rootless engine for Alzeo's, for good
        (fourth code review of v1.70.2)."""
        docker = shutil.which("docker")
        if not docker or subprocess.run([docker, "ps", "-q"], capture_output=True, timeout=60).returncode:
            self.skipTest("no docker that answers on this machine")
        self.engine("251", f"/user.slice/user-1000.slice/user@1000.service/user.slice/docker-{GONE_ID}.scope")
        rc, out, _ = self.box.run(extra={"QWEN38_PREFLIGHT_DOCKER": docker, "QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S": "30"})
        self.assertEqual(rc, 0, out)
        self.assertIn("other programs hold GPU memory: 251", out)

    def test_a_cgroup_of_any_other_layout_stays_prudent(self):
        """Prudence (code review of v1.70.2): only a layout it knows is the user's (a user session or service, a system
        service of theirs, a container docker names otherwise) lets a start through. cgroup v1, a custom cgroup-parent or
        a nested docker tree: its container id is looked for and asked of docker, and with none it is Alzeo's."""
        for pid, cg, rc in (("231", f"12:pids:/system.slice/docker-{OURS_ID}.scope", 1),
                            ("232", f"/gpu/{OURS_ID}", 1),
                            ("233", f"/kubepods/burstable/pod1/{USER_ID}", 0),
                            ("234", "/some/where/else", 1),
                            ("235", "/system.slice/vllm-of-mine.service", 0),
                            # another container runtime's, which docker never knew: Alzeo's lanes run on docker alone
                            # (second code review: "a container docker no longer knows" stopped every lane for good)
                            ("236", f"/machine.slice/libpod-{GONE_ID}.scope/container", 0),
                            ("237", f"/kubepods.slice/kubepods-pod1.slice/cri-containerd-{GONE_ID}.scope", 0),
                            ("238", f"/system.slice/crio-{GONE_ID}.scope", 0)):
            with self.subTest(cgroup=cg):
                self.engine(pid, cg)
                (self.box.proc / pid / "cgroup").write_text((cg if ":" in cg.split("/")[0] else "0::" + cg) + "\n")
                code, out, _ = self.box.run()
                self.assertEqual(code, rc, out)

    def test_a_docker_that_does_not_answer_is_asked_once_a_pass(self):
        """Three engines in three containers and a docker busy with a pull: asked for each, one pass took three timeouts, and
        with the real 7 s the guard outlasted the 90 s systemd gives a start (review of v1.71.0)."""
        calls = self.box.t / "docker-calls"
        self.box.docker(f'echo "$*" >> {calls}; exec sleep 5')
        ids = [c * 64 for c in "abd"]
        for pid, cid in zip(("231", "232", "233"), ids):
            self.engine(pid, f"/system.slice/docker-{cid}.scope")
        self.box.smi("".join(f'echo "{pid}, VLLM::EngineCore, 20000"; ' for pid in ("231", "232", "233")))
        rc, out, _ = self.box.run(wait_s=1, extra={"QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S": "1"})
        self.assertEqual(rc, 1, out)
        named = [ln for ln in calls.read_text().splitlines() if any(cid in ln for cid in ids)]
        self.assertLessEqual(len(named), 2, "one a pass, and two passes at most in that wait")
        self.assertEqual(len(set(named)), 1, named)

    def test_a_docker_that_does_not_answer_or_a_cgroup_unread_stays_prudent(self):
        self.box.docker("sleep 5")
        self.engine("221", f"/system.slice/docker-{USER_ID}.scope")
        rc, out, _ = self.box.run(extra={"QWEN38_PREFLIGHT_DOCKER_TIMEOUT_S": "1"})
        self.assertEqual(rc, 1, out)
        self.assertIn("what is left of an engine", out)
        self.box.smi('echo "104, VLLM::EngineCore, 50000"')   # 104 has no cgroup file
        rc, out, _ = self.box.run()
        self.assertEqual(rc, 1, out)


class TheGuardGivesUpAtTwoRefusalsInARow(unittest.TestCase):
    """v1.70.2: the same lane refused at two starts in a row stops there, with what to do, instead of being tried again
    every 15 s for good (a GPU driver that did not answer never came back by itself on the reference box, only a reboot
    ended it). The guard, an ExecStartPre whose exit 78 systemd starts again all the same, lets that start through to the
    head of the unit's ExecStart (lane-head.sh), which stops it with the guard's words. Only where the unit runs that
    head; a start by hand, a Load or a boot (NRestarts at 0) starts from zero."""

    INV = ("a1" * 16, "b2" * 16, "c3" * 16)

    def setUp(self):
        self.box = Box()
        self.addCleanup(self.box.done)
        self.state = self.box.t / "state"
        self.box.smi("exit 1")   # the GPU driver does not answer
        self.restarts(0)
        self.head(True)
        (self.box.t / "systemctl").write_text(f"""#!/bin/sh
case "$3" in NRestarts) cat {self.box.t}/nrestarts ;; ExecStart) cat {self.box.t}/execstart ;; esac
""")
        (self.box.t / "systemctl").chmod(0o755)

    def restarts(self, n):
        (self.box.t / "nrestarts").write_text(f"{n}\n")

    def head(self, yes):
        (self.box.t / "execstart").write_text(
            "{ path=/bin/bash ; argv[]=/bin/bash -c " + ("/bin/bash /h/.config/qwen38/lane-head.sh qwen38-test.service "
                                                          "http://127.0.0.1:30000/health; " if yes else "")
            + "exec docker run x ; }\n")

    def run_guard(self, inv, mode=None):
        return self.box.run(wait_s=1, mode=mode, extra={"INVOCATION_ID": inv, "QWEN38_LANE_STATE": str(self.state),
                                                        "QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl")})

    def file(self, name):
        p = self.state / "qwen38-test.service" / name
        return p.read_text().strip() if p.exists() else None

    def test_a_driver_that_does_not_answer_at_two_starts_in_a_row_needs_a_reboot(self):
        rc, out, _ = self.run_guard(self.INV[0])
        self.assertEqual(rc, 1, out)
        self.assertIn("preflight: NOT starting qwen38-test.service: the GPU driver does not answer nvidia-smi", out)
        self.assertEqual(self.file("refused"), "the GPU driver does not answer nvidia-smi")
        self.restarts(1)
        rc, out, _ = self.run_guard(self.INV[1])
        self.assertEqual(rc, 0, "let through to the head, which stops it")
        said = ("preflight: qwen38-test.service needs a reboot: the GPU driver does not answer nvidia-smi, at two starts in "
                "a row. Alzeo never reboots the box by itself: reboot it, and the lane starts at boot or with a Load")
        self.assertIn(said, out)
        self.assertNotIn("NOT starting", out)
        self.assertEqual(self.file("give-up"), f"{self.INV[1]} {said}")
        self.assertIsNone(self.file("refused"))

    def test_the_head_stops_that_start_with_the_guards_words(self):
        self.run_guard(self.INV[0])
        self.restarts(1)
        rc, out, _ = self.run_guard(self.INV[1])
        self.assertEqual(rc, 0, out)
        env = {"PATH": "/usr/bin:/bin", "INVOCATION_ID": self.INV[1], "QWEN38_LANE_STATE": str(self.state),
               "QWEN38_HEAD_SYSTEMCTL": str(self.box.t / "systemctl"), "QWEN38_HEAD_CURL": "/bin/false",
               "QWEN38_HEAD_SS": "/bin/true", "QWEN38_HEAD_WATCH_S": "1"}
        r = subprocess.run(["bash", str(REPO / "lanes" / "lane-head.sh"), "qwen38-test.service", "http://127.0.0.1:30000/health"],
                           capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(r.returncode, 78, r.stderr)
        self.assertIn("needs a reboot: the GPU driver does not answer nvidia-smi, at two starts in a row", r.stderr)

    def test_a_first_start_it_refuses_never_counts_an_older_series_against_the_next(self):
        """The head of the unit starts from zero when it runs at a start by hand, a Load or a boot (NRestarts at 0). When
        the guard refuses that first start, the head first runs at the next one, and read the notes of another day: one
        stop while loading then was the first of two (third code review of v1.70.2)."""
        d = self.state / "qwen38-test.service"
        old = {"run": f"{'e5' * 16} 100\n", "alive": f"{'e5' * 16} 900\n", "answered": f"{'f6' * 16} 1\n", "fails": "1\n",
               "short": "100\n"}

        def write_old():
            d.mkdir(parents=True, exist_ok=True)
            for name, text in old.items():
                (d / name).write_text(text)

        def head(inv):
            (self.box.t / "uptime").write_text("5000.00 1.00\n")
            env = {"PATH": "/usr/bin:/bin", "INVOCATION_ID": inv, "QWEN38_LANE_STATE": str(self.state),
                   "QWEN38_HEAD_SYSTEMCTL": str(self.box.t / "systemctl"), "QWEN38_HEAD_CURL": "/bin/false",
                   "QWEN38_HEAD_SS": "/bin/true", "QWEN38_HEAD_WATCH_S": "0", "QWEN38_HEAD_UPTIME": str(self.box.t / "uptime")}
            r = subprocess.run(["bash", str(REPO / "lanes" / "lane-head.sh"), "qwen38-test.service",
                                "http://127.0.0.1:30000/health"], capture_output=True, text=True, env=env, timeout=30)
            return r.returncode, r.stderr

        write_old()
        rc, out, _ = self.run_guard(self.INV[0])            # the GPU driver does not answer yet: refused
        self.assertEqual(rc, 1, out)
        self.restarts(1)
        self.box.smi("exit 0")
        rc, out, _ = self.run_guard(self.INV[1])
        self.assertEqual(rc, 0, out)
        rc, said = head(self.INV[1])
        self.assertEqual((rc, said), (0, ""), "the first start of this series that reaches its engine")
        # another step before the head can fail after the guard let the first start through: forgotten there too
        self.restarts(0)
        write_old()
        self.assertEqual(self.run_guard(self.INV[0])[0], 0)
        self.assertEqual([n for n in old if (d / n).exists()], [])
        # within a series they are kept, and a lane beside every lane has none to forget
        for n, mode in ((1, None), (0, "beside")):
            self.restarts(n)
            write_old()
            self.assertEqual(self.run_guard(self.INV[1], mode=mode)[0], 0)
            self.assertEqual(sorted(x for x in old if (d / x).exists()), sorted(old))

    def test_a_start_by_hand_a_unit_without_the_head_and_a_lane_beside_never_give_up(self):
        self.run_guard(self.INV[0])
        rc, out, _ = self.run_guard(self.INV[1])           # NRestarts 0: a start by hand
        self.assertEqual(rc, 1, out)
        self.assertNotIn("needs a reboot", out)
        self.restarts(1)
        self.head(False)
        rc, out, _ = self.run_guard(self.INV[2])
        self.assertEqual(rc, 1, "without the head, a start let through would reach its engine")
        self.assertNotIn("needs a reboot", out)
        self.head(True)
        rc, out, _ = self.run_guard(self.INV[2], mode="beside")
        self.assertEqual(rc, 1, out)
        self.assertNotIn("needs a reboot", out)

    def test_it_never_lets_a_start_through_that_the_head_could_not_stop(self):
        """At its second refusal it exits 0 for the head to stop that start: only when its word for the head is written
        and the head is there beside it; else it refuses as before (code review of v1.70.2: a full disk, a head missing
        from a clone ahead of its last install, and the engine would start on memory the driver kept)."""
        self.run_guard(self.INV[0])
        self.restarts(1)
        # its word cannot be written
        (self.state / "qwen38-test.service").chmod(0o500)
        try:
            rc, out, _ = self.run_guard(self.INV[1])
        finally:
            (self.state / "qwen38-test.service").chmod(0o700)
        self.assertEqual(rc, 1, out)
        self.assertIn("NOT starting", out)
        # the head is not beside it: a copy of the guard alone
        alone = self.box.t / "alone"
        alone.mkdir()
        shutil.copy(GUARD, alone / "engine-preflight.sh")
        env = {"PATH": "/usr/bin:/bin", "QWEN38_PREFLIGHT_MEMINFO": str(self.box.t / "meminfo"),
               "QWEN38_PREFLIGHT_SMI": str(self.box.t / "smi"), "QWEN38_PREFLIGHT_PROC": str(self.box.proc),
               "QWEN38_PREFLIGHT_WAIT_S": "1", "QWEN38_PREFLIGHT_STEP_S": "1", "QWEN38_PREFLIGHT_DOCKER": str(self.box.t / "docker"),
               "QWEN38_PREFLIGHT_ROOM_FILE": str(self.box.t / "room.json"), "INVOCATION_ID": self.INV[2],
               "QWEN38_LANE_STATE": str(self.state), "QWEN38_PREFLIGHT_SYSTEMCTL": str(self.box.t / "systemctl")}
        r = subprocess.run(["bash", str(alone / "engine-preflight.sh"), "qwen38-test.service"], capture_output=True,
                           text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("needs a reboot", r.stdout + r.stderr)

    def test_a_start_that_goes_ahead_forgets_the_refusal_before_it(self):
        self.run_guard(self.INV[0])
        self.assertTrue(self.file("refused"))
        self.box.smi("exit 0")
        rc, out, _ = self.run_guard(self.INV[1])
        self.assertEqual(rc, 0, out)
        self.assertIn("starts: no GPU memory held from before", out)
        self.assertIsNone(self.file("refused"))

    def test_what_is_left_of_an_engine_twice_gives_up_and_memory_no_process_accounts_for_needs_a_reboot(self):
        self.box.smi('echo "101, sglang::scheduler, 89531"')
        self.run_guard(self.INV[0])
        self.restarts(1)
        rc, out, _ = self.run_guard(self.INV[1])
        self.assertEqual(rc, 0, out)
        self.assertIn("preflight: qwen38-test.service gave up: what is left of an engine still holds 87 GiB of GPU memory: "
                      "101 sglang::schedul 89531 MiB, at two starts in a row. Stop what holds it, or reboot the box if "
                      "nothing does, then Load the lane again", out)
        self.restarts(0)
        self.box.smi("exit 0")
        self.box.meminfo(20)
        self.run_guard(self.INV[0])
        self.restarts(1)
        rc, out, _ = self.run_guard(self.INV[2])
        self.assertEqual(rc, 0, out)
        self.assertIn("needs a reboot: the GPU driver holds", out)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""install-mistral-5-nano.sh --stage: the unit a switch to the Mistral 5 Nano lane puts in place.

The lane serves Mistral's NemoChonk-Nano-95B-A7B-Preview with Mistral's own vLLM fork, patched for
the GB10's sm_121 and installed in a venv that reuses the pinned image's torch, all of it mounted at
/work. These run the installer as written, in a throwaway home, and hold the unit to the shape the
lane is for: sixteen requests at once and the checkpoint's whole window of 1,048,576 tokens, at a share of
the GPU's memory that leaves the box its own, with the allocator's collection under it.

The numbers beside the assertions are measured by the upstream recipe (tonyd2wild/
Mistral5-NemoChonk-Nano-DGX-Spark, Apache-2.0, its README and results/concurrency) on a DGX Spark;
docs/mistral-5-nano-lane.md says which is which."""
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
VENDOR = REPO / "lanes" / "mistral-5-nano"
PINS = {k: v.strip('"') for k, v in (line.split("=", 1) for line in (REPO / "lanes/install-mistral-5-nano.sh").read_text().splitlines()
                                     if line.startswith("MISTRAL_5_NANO_") and "=" in line)}
SERVED = "mistral-5-nano"
# The engine image the unit names: the installer builds it from the base with lanes/mistral-5-nano/Dockerfile,
# and its tag carries the fork's commit and the patch's digest, so the name says exactly what is inside and
# a pin that moves names an image that has to be built again.
ENGINE_IMAGE = (f"{PINS['MISTRAL_5_NANO_ENGINE']}:{PINS['MISTRAL_5_NANO_FORK_COMMIT'][:12]}"
                f"-{PINS['MISTRAL_5_NANO_PATCH_SHA256'][:12]}")
# what this box measured at 0.90 of the GPU, the lane's first share (2026-12-20): a KV pool of 8,335,245 tokens in
# 50.61 GiB, and its engine's own warning "keeping 3.32 GiB of free device memory", 0.3 GiB above the keepalive
# proxy's floor of 3.0 GiB, which ten agents then crossed. Under up to eleven requests running the pool's usage
# peaked at 7.7% over 110 samples of the engine's log, about 640,000 tokens. The recipe's own boot at 0.75 and the
# whole window reported 5,060,578 to 5,418,328. Sixteen whole windows are 16,777,216 tokens, twice that pool: the
# sixteen are a ceiling on the requests, not a reservation of windows, and what the lane's share has to leave is
# the box its own memory, and the pool one whole window and several times what real agents held.
POOL_AT_090 = 8_335_245
POOL_GIB_AT_090 = 50.61
GPU_GIB = 121.69
PEAK_LIVE_TOKENS = 640_000
FLOOR_GIB = 3.0
FREE_GIB_AT_090 = 3.32
REQUESTS = 16
WINDOW = 1_048_576


def pool_at(share):
    """The KV pool a share leaves, projected from the 0.90 boot: a hundredth of the share is 1.22 GiB, all of it KV."""
    gib = POOL_GIB_AT_090 - (0.90 - share) * GPU_GIB
    return POOL_AT_090 * gib / POOL_GIB_AT_090


def free_gib_at(share):
    return FREE_GIB_AT_090 + (0.90 - share) * GPU_GIB


class Box:
    """A throwaway home with a key, and the units' directory a stage writes beside."""

    def __init__(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="mistral-5-nano-stage-"))
        self.home = self.t / "home"
        (self.home / ".config" / "qwen38").mkdir(parents=True)
        (self.home / ".config" / "qwen38" / "api-key").write_text("test-key\n")
        self.units = self.t / "units"
        self.units.mkdir()
        self.hf = self.t / "hf"
        self.hf.mkdir()
        self.out = self.t / "stage.service"

    def stage(self, **env):
        e = {"PATH": "/usr/bin:/bin", "HOME": str(self.home), "HF_CACHE": str(self.hf),
             "LANES_UNIT_DIR": str(self.units), **env}
        r = subprocess.run(["bash", str(REPO / "lanes/install-mistral-5-nano.sh"), "--stage", str(self.out)],
                           capture_output=True, text=True, env=e, timeout=120)
        return r.returncode, r.stdout + r.stderr


def exec_command(unit: str) -> str:
    """The ExecStart command as bash runs it: systemd joins the lines a backslash ends, and hands
    bash a $ for each $$."""
    line = unit[unit.index("ExecStart=/bin/bash -c '") + len("ExecStart=/bin/bash -c '"):]
    line = line[:line.index("'\nExecStop=")]
    return line.replace("\\\n", " ").replace("$$", "$")


class TheStagedUnit(unittest.TestCase):
    def setUp(self):
        self.box = Box()

    def tearDown(self):
        shutil.rmtree(self.box.t, ignore_errors=True)

    def stage(self):
        rc, out = self.box.stage()
        self.assertEqual(rc, 0, out)
        return self.box.out.read_text()

    def test_it_names_nothing_unrendered_and_bash_reads_it(self):
        unit = self.stage()
        self.assertNotRegex(unit, r"__[A-Z][A-Z0-9_]*__", "a placeholder left")
        self.assertIn("Description=Mistral 5 Nano", unit)
        cmd = exec_command(unit)
        self.assertIn("/usr/bin/docker run --rm --name qwen38-mistral-5-nano", cmd)
        # The engine is the image the installer built (the fork, its patches and a venv on the base's
        # torch, in a layer), named by the pins: its tag carries the fork's commit and the patch's
        # digest, so a pin that moves names an image that has to be built again. Nothing of the fork is
        # on the host: no /work, no venv, no entrypoint override, exactly as the other lanes' units run
        # their engines out of their pinned images.
        self.assertIn(ENGINE_IMAGE, cmd)
        self.assertNotIn("/work", cmd)
        self.assertNotIn("venv", cmd)
        self.assertNotIn("--entrypoint", cmd)
        # the fork, not the base's own vLLM: PYTHONPATH and the empty VLLM_PLUGINS are the image's ENV,
        # said here too so the unit reads as the whole command, and the recipe's E32 quantization
        self.assertIn("-e VLLM_ML5_ONLINE_INT4=1", cmd)
        self.assertIn("-e VLLM_ML5_INT4_GROUP_SIZE=32", cmd)
        self.assertIn("B12xMxfp8LinearKernel,EmulationMxfp8LinearKernel", cmd)   # what leaves them on Humming
        self.assertIn("--mm-encoder-attn-backend TORCH_SDPA", cmd)
        self.assertIn(f"vllm serve {PINS['MISTRAL_5_NANO_REPO']} --revision {PINS['MISTRAL_5_NANO_REV']}", cmd)
        self.assertIn(f"--served-model-name {SERVED}", cmd)
        # its caches, in the lane's own folder, so a boot after the first computes nothing again
        for cache in ("vllm", "flashinfer", "triton"):
            self.assertIn(f"-v {self.box.home / '.config' / 'qwen38' / 'mistral-5-nano-cache' / cache}:", cmd)
        self.assertIn("-e TORCHINDUCTOR_CACHE_DIR=", cmd)
        self.assertIn(f"-v {self.box.hf}:/root/.cache/huggingface", cmd)   # the checkpoint the switch fetched
        self.assertNotIn("vllm-auth", cmd)   # it mounts no key middleware (its fork loads none)
        r = subprocess.run(["bash", "-n", "-c", cmd], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_it_serves_sixteen_requests_in_the_whole_window(self):
        # The recipe's own shape: sixteen requests, the checkpoint's whole window. The window is the most one
        # request may hold and the sixteen share the pool, which holds what they hold and not a window each.
        cmd = exec_command(self.stage())
        self.assertEqual(int(re.search(r"--max-num-seqs (\d+)", cmd).group(1)), REQUESTS)
        self.assertEqual(int(re.search(r"--max-model-len (\d+)", cmd).group(1)), WINDOW)
        self.assertEqual(int(re.search(r"--max-num-batched-tokens (\d+)", cmd).group(1)), 8192)
        # the MTP head the checkpoint ships, drafting three: where the recipe's 71.5 tok/s comes from
        self.assertEqual(re.search(r"--speculative-config\.num_speculative_tokens (\d+)", cmd).group(1), "3")
        share = float(re.search(r"--gpu-memory-utilization (\S+)", cmd).group(1))
        # the pool at this share holds one whole window several times over, and many times what agents held
        pool = pool_at(share)
        self.assertGreaterEqual(pool / WINDOW, 5, f"a pool of {pool:,.0f} tokens holds fewer than five whole windows")
        self.assertGreaterEqual(pool / PEAK_LIVE_TOKENS, 8, "the pool is not several times what real agents held")
        # sixteen whole windows are not what it holds, and that is the design: said here so a "fix" of the
        # share to make them fit (which no share of this GPU can do) is read as the mistake it is
        self.assertGreater(REQUESTS * WINDOW, POOL_AT_090)

    def test_the_share_leaves_the_box_clear_of_the_proxys_memory_floor(self):
        # At 0.90 the engine said "keeping 3.32 GiB of free device memory", 0.3 GiB above the proxy's floor of
        # 3.0 GiB, and ten agents at once crossed it: the proxy stopped every generation. The lane's share
        # keeps the engine's own free figure well past the floor, at least twice it.
        share = float(re.search(r"--gpu-memory-utilization (\S+)", exec_command(self.stage())).group(1))
        self.assertLess(share, 0.90, "the share the proxy's floor was crossed at")
        self.assertGreaterEqual(free_gib_at(share), 2 * FLOOR_GIB, (share, free_gib_at(share)))

    def test_the_allocator_follows_the_share_and_the_share_is_this_runs(self):
        # The same rule the Qwen3.8 Flash-Next FP4-Local lane's unit carries: a ceiling of 0.95 of the GPU,
        # and the collection past 0.04 of the GPU under the share over that ceiling, so it never happens
        # inside a CUDA graph capture, which CUDA refuses.
        cmd = exec_command(self.stage())
        conf = dict(kv.split(":", 1) for kv in re.search(r"-e PYTORCH_CUDA_ALLOC_CONF=(\S+)", cmd).group(1).split(","))
        ceiling, threshold = float(conf["per_process_memory_fraction"]), float(conf["garbage_collection_threshold"])
        share = float(re.search(r"--gpu-memory-utilization (\S+)", cmd).group(1))
        self.assertEqual(ceiling, 0.95)
        self.assertTrue(share - 0.05 <= ceiling * threshold < share, (share, ceiling, threshold))
        # and this run moves it, to four decimals, the threshold with it
        rc, out = self.box.stage(MISTRAL_5_NANO_MEMORY_SHARE="0.8713")
        self.assertEqual(rc, 0, out)
        cmd = exec_command(self.box.out.read_text())
        self.assertIn("--gpu-memory-utilization 0.8713", cmd)
        conf = dict(kv.split(":", 1) for kv in re.search(r"-e PYTORCH_CUDA_ALLOC_CONF=(\S+)", cmd).group(1).split(","))
        self.assertAlmostEqual(float(conf["garbage_collection_threshold"]), (0.8713 - 0.04) / 0.95, places=4)
        # refused by name: past the ceiling the box has nothing left for its own processes
        for bad in ("0.4", "0.93", "0.91234", "half"):
            self.box.out.unlink(missing_ok=True)
            rc, out = self.box.stage(MISTRAL_5_NANO_MEMORY_SHARE=bad)
            self.assertNotEqual(rc, 0, f"a share of {bad} was taken")
            self.assertIn("MISTRAL_5_NANO_MEMORY_SHARE", out)

    def test_the_engine_takes_no_key_and_listens_on_the_loopback_alone(self):
        # The proxy asks the box's key; the engine behind it has none, as the DeepSeek V4.1 lane's,
        # since the fork loads no middleware of ours.
        cmd = exec_command(self.stage())
        self.assertIn("--host 127.0.0.1", cmd)
        self.assertNotIn("vllm_engine_auth", cmd)
        self.assertNotIn("RequireKey", cmd)

    def test_the_fork_is_the_pinned_one_and_the_patches_vendored_hash_to_their_pin(self):
        # A patch changed without its pin is a patch nobody reviewed: the installer refuses it before
        # it fetches anything, and this holds the pin to the file.
        self.assertEqual(hashlib.sha256((VENDOR / "all_patches.diff").read_bytes()).hexdigest(),
                         PINS["MISTRAL_5_NANO_PATCH_SHA256"])
        # the two commits the fork is pinned at: the checkout, and the precompiled kernels beside it
        for pin in ("MISTRAL_5_NANO_FORK_COMMIT", "MISTRAL_5_NANO_PRECOMPILED_COMMIT"):
            self.assertRegex(PINS[pin], r"^[0-9a-f]{40}$", pin)
        self.assertTrue(PINS["MISTRAL_5_NANO_FORK_URL"].startswith("https://github.com/mistral/"))
        # the five files the checkpoint's weights are five, each by its sha256, as the recipe's
        # sha256sum -c asks them
        lines = [ln.split() for ln in (VENDOR / "weights.sha256").read_text().splitlines() if ln.strip()]
        self.assertEqual([name for _, name in lines],
                         [f"consolidated-0000{i}-of-00004.safetensors" for i in (1, 2, 3, 4)] + ["tekken.json"])
        for want, _ in lines:
            self.assertRegex(want, r"^[0-9a-f]{64}$")
        # the image by its digest, never by a tag: a tag is a moving name
        self.assertRegex(PINS["MISTRAL_5_NANO_IMAGE"], r"^vllm/vllm-omni@sha256:[0-9a-f]{64}$")
        # and the engine the unit runs, which is built from it by the lane's own recipe
        self.assertEqual(PINS["MISTRAL_5_NANO_ENGINE"], "qwen38-mistral-5-nano-engine")

    def test_the_engine_is_built_by_a_recipe_that_names_no_version_of_anything(self):
        # lanes/mistral-5-nano/Dockerfile is the recipe; the installer hands it every version, so a
        # number in the file would be a pin that moves without the pins moving.
        recipe = (VENDOR / "Dockerfile").read_text()
        for arg in ("ARG BASE", "ARG FORK_URL", "ARG FORK_COMMIT", "ARG PRECOMPILED_COMMIT"):
            self.assertIn(arg, recipe, arg)
        # Nothing of the base image or the forks is spelled here: the FROM is the argument, and no
        # digest or commit appears, so the pins in the installer are the only place a version lives.
        # (The prose that says what the fork wants torch and FlashInfer to be is narrative, and the
        # build-time setuptools ranges are pip's, not the lane's.)
        self.assertIn("FROM ${BASE}", recipe)
        self.assertNotIn("@sha256:", recipe)
        self.assertNotRegex(recipe, r"\b[0-9a-f]{40}\b", "a commit spelled in the recipe, not passed to it")
        # what the recipe has to do, each of it the recipe's own notes: the patch applied, a venv on the
        # base's packages, the fork editable on the precompiled kernels under the constraints, and the
        # fork winning over the image's own vLLM
        self.assertIn("git -C /src apply /opt/qwen38/all_patches.diff", recipe)
        self.assertIn("--system-site-packages", recipe)
        self.assertIn("-e /src --no-build-isolation -c /opt/qwen38/constraints.txt", recipe)
        self.assertIn("VLLM_USE_PRECOMPILED=1", recipe)
        self.assertIn("PYTHONPATH=/src", recipe)
        self.assertIn("VLLM_PLUGINS=", recipe)
        # the build proves the engine it made: the fork is the vllm that imports, and its compiled
        # kernels are in the checkout, which is what the unit runs
        self.assertIn("assert p == '/src/vllm'", recipe)
        self.assertIn("_C*.so", recipe)

    def test_the_unit_conflicts_with_every_other_engine_and_waits_for_the_preflight(self):
        unit = self.stage()
        conflicts = re.search(r"^Conflicts=(.*)$", unit, re.M).group(1)
        after = re.search(r"^After=(.*)$", unit, re.M).group(1)
        for other in ("qwen38-flash-local.service", "qwen38-sglang.service", "qwen38-ornith-122b.service",
                      "qwen38-deepseek-v41.service"):
            self.assertIn(other, conflicts, f"a lane the new unit does not conflict with serves beside it: {other}")
            # Conflicts= alone orders nothing: the other unit's stop has to finish before this start
            self.assertIn(other, after, f"{other} is conflicted but not ordered after")
        self.assertIn("After=network-online.target docker.service", unit)
        self.assertIn("ExecStartPre=/bin/bash", unit)
        self.assertIn("engine-preflight.sh qwen38-mistral-5-nano.service", unit,
                      "the memory the last engine held is not waited for")
        self.assertIn("RestartPreventExitStatus=78", unit)


if __name__ == "__main__":
    unittest.main(verbosity=2)

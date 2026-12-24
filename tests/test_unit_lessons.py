#!/usr/bin/env python3
"""What every unit template of this repo has learned, so that a new lane's starts with it: the two lanes beside were written
on 2026-11-20 and 2026-12-01 without two lessons the others had held for weeks (review of v1.60.0)."""
import pathlib
import re
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import glob  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]
UNITS = {p.name[:-len(".service.template")]: p.read_text() for p in sorted(glob("qwen38-*.service.template"))}
# docker stop sends SIGTERM to the container's first process, which the kernel gives no default for it there: an engine that
# handles none is killed after its wait, and docker run ends in 137, which systemd reads as a failure. These two end at once,
# with 0: vectors_server.py (test_clipstral_server.StoppedByItsUnit)
ENDS_WELL = {"qwen38-embed", "qwen38-clipstral"}


def lines(text, key):
    return [ln.split("=", 1)[1] for ln in text.replace("\\\n", " ").splitlines() if ln.startswith(key + "=")]


class EachUnit(unittest.TestCase):
    def test_there_are_units(self):
        self.assertGreater(len(UNITS), 15)
        self.assertTrue(ENDS_WELL <= set(UNITS))

    def test_no_start_step_ends_in_78(self):
        """RestartPreventExitStatus holds the main process's exit alone (systemd.service(5)): from a start step the same 78 is
        tried again every RestartSec, without end."""
        for name, text in UNITS.items():
            with self.subTest(name):
                self.assertEqual([x for x in lines(text, "ExecStartPre") if re.search(r"\b78\b", x)], [])
                if "78" in " ".join(lines(text, "RestartPreventExitStatus")):
                    # lane-head.sh exits 78 itself where the ExecStart runs the engine directly (v1.70.2)
                    self.assertRegex(" ".join(lines(text, "ExecStart")), r"exit 78|-files\.sh|launch-|engine-preflight|lane-head\.sh", name)

    def test_a_hybrid_model_on_sglang_keeps_a_state_at_every_chunk(self):
        """A hybrid model (Gated DeltaNet, Mamba or short-convolution layers beside attention) reuses a cached prefix only
        up to a position where SGLang also kept that layer's state. By default (--hybrid-cache-checkpoints-level 2,
        sgl-project/sglang#49886) it keeps one per path, where a request ends and where two requests part: the 27B and
        LFM2.5 lost their prefix cache at every agent turn on SGLang 1.0.0 without level 3 (v1.61.0), and the Qwen4 lane,
        shipped without it in v1.62.0, recomputed 610,000 to 660,000 tokens at 8 of the 13 requests of an opencode /goal
        session once it held more than half its KV pool (2026-12-06). Every SGLang unit of a
        hybrid model carries level 3, a state kept at every prefill chunk and every decode tracking boundary.
        Inkling is hybrid too, with sliding-window layers: SGLang keeps a state at every prefill chunk for such a model at
        level 2 already (docs/advanced_features/hybrid_cache_checkpoints.mdx of the image), so its unit needs no flag.
        The flash lane (Qwen3.8 Flash-Next, hybrid) starts through its launcher, on the nightly of 2026-10-11, older than
        the levels (sgl-project/sglang#49886, merged 2026-11-13): its tier keeps --mamba-max-states-per-path 2, and a new
        pin of that image is where this lesson is to be read again."""
        install = (REPO / "install.sh").read_text()
        self.assertIn("lmsysorg/sglang:nightly-cu134-20261011-53295c6", install,
                      "the flash lane's image moved: does the new one take --hybrid-cache-checkpoints-level 3?")
        self.assertIn("--mamba-max-states-per-path 2", install)
        hybrid = {"qwen38-sglang", "qwen38-sglang-1m", "qwen38-sglang-64", "qwen38-lfm25", "qwen38-qwen4-35b"}
        for name, text in UNITS.items():
            cmd = " ".join(lines(text, "ExecStart"))
            if "sglang.launch_server" not in cmd or not (name in hybrid or re.search(r"--mamba-|--linear-attn-", cmd)):
                continue
            with self.subTest(name):
                hybrid.discard(name)
                self.assertIn("--hybrid-cache-checkpoints-level 3", cmd)
        self.assertEqual(hybrid, set(), "a hybrid lane's unit is gone or no longer runs SGLang: say so here")

    def test_a_stop_is_no_failure(self):
        for name, text in UNITS.items():
            if "docker run" not in " ".join(lines(text, "ExecStart")):
                continue
            with self.subTest(name):
                status = " ".join(lines(text, "SuccessExitStatus")).split()
                self.assertEqual("137" in status, name not in ENDS_WELL, status)
                if name in ENDS_WELL:       # 137 is also the cgroup's kill: with Restart=on-failure it must stay a failure
                    self.assertEqual(lines(text, "Restart"), ["on-failure"])


if __name__ == "__main__":
    unittest.main()

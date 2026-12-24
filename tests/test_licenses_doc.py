#!/usr/bin/env python3
"""Every lane of lane_registry.py has its row in docs/licenses.md.

The license matrix is written by hand from what the sources say, one row per model, drafter,
adapter, engine image and third-party package the installers pin, and a lane that serves several
models has several rows. What binds it to the rest of the repo is the Lane column: each row names
the lane of lane_registry.py its model belongs to, so a lane added to the registry without its
license read and written down fails here, with the lane's key.

The lane keys are read from lane_registry.py itself (loaded from its source, like
tests/test_lane_registry.py loads it), never restated here: a restated list would drift exactly
the way this test exists to catch. The speech lane has no official name of its own, but it is a
lane of the registry like the others, so it has its rows too.
"""
import importlib.util
import pathlib
import re
import unittest
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent))
from layout import glob  # noqa: E402  (v1.64.2: each file in its role's folder)

REPO = pathlib.Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reg = load("lane_registry_for_licenses_doc", REPO / "lanes/lane_registry.py")

DOC = REPO / "docs" / "licenses.md"


class LicensesDoc(unittest.TestCase):
    def test_every_lane_has_its_row(self):
        text = DOC.read_text(encoding="utf-8")
        # the Lane column of a table row: "| 27b |", "| flash-unsloth |"...; the separator row
        # ("|---|---|") is not one
        lanes_in_doc = set(re.findall(r"^\|\s*([a-z0-9][a-z0-9-]*)\s*\|", text, re.M))
        missing = [lane for lane in reg.LANES if lane not in lanes_in_doc]
        self.assertEqual(
            missing,
            [],
            f"lanes of lane_registry.py with no row in {DOC.relative_to(REPO)}: {missing}. "
            "A lane needs its license read at the source and a row in the matrix before it ships.",
        )

    def test_no_lane_key_invented(self):
        text = DOC.read_text(encoding="utf-8")
        lanes_in_doc = set(re.findall(r"^\|\s*([a-z0-9][a-z0-9-]*)\s*\|", text, re.M))
        unknown = sorted(lanes_in_doc - set(reg.LANES))
        self.assertEqual(
            unknown,
            [],
            f"the Lane column of {DOC.relative_to(REPO)} names lanes lane_registry.py does not: {unknown}",
        )

    def test_every_row_is_read_at_the_revision_the_installers_pin(self):
        """A pin that moves is a row to read again: the page names the revision each was read at, and it has to be the one
        pinned now."""
        text = DOC.read_text(encoding="utf-8")
        rows = re.findall(r"\[([\w.-]+/[\w.-]+)\]\(https://huggingface\.co/[^)]+\) @ `([0-9a-f]{7,40})`", text)
        self.assertGreaterEqual(len(rows), 30)
        pins = "".join(f.read_text(encoding="utf-8", errors="replace") for f in sorted(glob("*.sh")))
        revisions = set(re.findall(r"\b[0-9a-f]{40}\b", pins))
        for repo, rev in rows:
            with self.subTest(repo=repo):
                self.assertIn(repo, pins, "no installer names this repository")
                self.assertTrue(any(full.startswith(rev) for full in revisions), f"{rev} is no revision an installer pins")
                # and the revision of THIS repository: an installer writes the two within a few lines of each other, and the
                # revision of any repository passed (found in the review of v1.61.0, 2026-12-02)
                near = [pins[max(0, m.start() - 1500):m.end() + 1500] for m in re.finditer(re.escape(repo), pins)]
                self.assertTrue(any(re.search(rf"\b{rev}[0-9a-f]*\b", around) for around in near),
                                f"{rev} is pinned, but not beside {repo}")

    def test_every_checkpoint_of_the_qwen4_lane_has_its_row(self):
        # dealignai's, the lane's one checkpoint not under Apache 2.0, had none (review of v1.64.5)
        text = (REPO / "docs/licenses.md").read_text()
        pins = re.findall(r'^QWEN4_35B_\w*REPO="([^"]+)"', (REPO / "lanes/install-qwen4-35b.sh").read_text(), re.M)
        self.assertGreaterEqual(len(pins), 3, pins)
        for repo in pins:
            with self.subTest(repo=repo):
                self.assertIn(f"[{repo}](https://huggingface.co/{repo})", text)

    def test_a_model_whose_card_names_a_usage_policy_says_so_in_its_rows_and_in_the_cockpit(self):
        """Inkling 2 Mini's card and Muse Glimmer's ask that their use keep to a policy of their makers' beside the Apache
        License: "Yes, no condition" left it out for Muse Glimmer, whose two repositories carry it. The lane's other
        checkpoint is made from the same model with its refusals removed, which that policy forbids, and its repository
        carries no word of it: the row and the page say so, with the policy's own words."""
        rows = [ln for ln in DOC.read_text(encoding="utf-8").splitlines() if re.match(r"\| (inkling|muse-glimmer) \| (Ink|Muse)", ln)]
        self.assertEqual(len(rows), 4, rows)
        for row in rows:
            with self.subTest(row=row[:60]):
                self.assertRegex(row, r"\[[^]]*(Usage|Use) Policy\]\(https://")
                if "DERISKED" not in row:
                    self.assertTrue(row.endswith("| Yes, within that policy |"), row[-60:])
        derisked = next(row for row in rows if "DERISKED" in row)
        point = "to intentionally circumvent or remove usage restrictions or other safety measures"
        page = " ".join((REPO / "docs/muse-glimmer-lane.md").read_text(encoding="utf-8").replace("\n> ", " ").split())
        for text in (derisked, page):
            self.assertIn(point, text)
        self.assertNotRegex(derisked, r"\| Yes[^|]*\|$")
        js = (REPO / "dashboard/static/js/base.js").read_text(encoding="utf-8")
        for target in ("inkling", "'muse-glimmer'", "'muse-glimmer-derisked'"):
            self.assertRegex(js, rf"\n  {target}: '[^\n]*(?i:us(e|age) policy)", target)

    def test_every_recognizer_of_the_speech_lane_has_its_row(self):
        # a recognizer is a branch of install-speech.sh's case on SPEECH_ASR, and the lane had its row already: a
        # third one came with no license read (review of PR #103)
        text = DOC.read_text(encoding="utf-8")
        pins = re.findall(r'ASR_REPO="([^"]+)"; ASR_REV="([0-9a-f]{40})"', (REPO / "lanes/install-speech.sh").read_text())
        self.assertGreaterEqual(len(pins), 3, pins)
        for repo, rev in pins:
            with self.subTest(repo=repo):
                self.assertRegex(text, rf"(?m)^\| speech \|[^\n]*\[{re.escape(repo)}\]\(https://huggingface\.co/{re.escape(repo)}\) @ `{rev[:8]}`")

    def test_every_package_the_speech_lane_pins_has_its_row(self):
        text = DOC.read_text(encoding="utf-8")
        pinned = re.findall(r"^([A-Za-z0-9_.-]+)==([^\s#]+)", (REPO / "servers/speech-requirements.txt").read_text(), re.M)
        self.assertGreaterEqual(len(pinned), 10)
        for name, version in pinned:
            with self.subTest(package=name):
                self.assertRegex(text, rf"{re.escape(name)} {re.escape(version)}\b", "a package the speech lane installs has no row")

    def test_every_pinned_image_has_its_row(self):
        text = DOC.read_text(encoding="utf-8")
        pins = "".join(f.read_text(encoding="utf-8", errors="replace") for f in sorted(glob("install*.sh")))
        images = set(re.findall(r'^[A-Z0-9_]*IMAGE="(?:\$\{[A-Z_]+:-)?([\w./-]+)@sha256:([0-9a-f]{64})', pins, re.M))
        self.assertGreaterEqual(len(images), 8)
        for name, digest in sorted(images):
            with self.subTest(image=name):
                self.assertIn(f"sha256:{digest[:7]}", text, f"{name}@sha256:{digest[:12]} has no row among the engines")
        told = set(re.findall(r"sha256:([0-9a-f]{7,64})", text))
        self.assertEqual([d for d in sorted(told) if not any(full.startswith(d) for _, full in images)], [], "images no installer pins now")


if __name__ == "__main__":
    unittest.main()

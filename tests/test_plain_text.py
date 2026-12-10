"""Plain text for a screen reader or a log: NO_COLOR set (no-color.org: present and not empty).

A person who listens to the installer heard its colors' escape codes and its drawn marks ("──", "▶", "✅") read
aloud, and docker's and Hugging Face's progress drawn again in place, line over line. Every tracked shell script
that colors its output takes its codes from the C_* variables one block defines at its top: empty in plain text,
with Hugging Face's bars off (HF_HUB_DISABLE_PROGRESS_BARS=1) and, on a terminal, `docker pull --quiet`. TERM=dumb
alone changes nothing: tests and tools set it, and a pull made quiet off a terminal hid lines a reader of its output
(the cockpit's jobs) could use, where docker writes plain lines anyway."""
import os
import pathlib
import re
import shlex
import subprocess
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
DEF_START = "# NO_COLOR set (no-color.org: any value but empty): plain text for a screen reader or a log"
ESC_RE = re.compile(r"\\033\[|\\e\[|\\x1b\[|\x1b\[")


def scripts():
    """The repo's shell scripts, read from the disk: the suites also run in copies that are no git clone."""
    return sorted(p for p in REPO.rglob("*.sh") if not {".git", "node_modules"} & set(p.relative_to(REPO).parts))


def code_lines(text):
    return [(i, ln) for i, ln in enumerate(text.split("\n")) if not ln.lstrip().startswith("#")]


def definition(text):
    """The block's lines, from its comment to its `fi`."""
    lines = text.split("\n")
    i = next(k for k, ln in enumerate(lines) if ln.startswith(DEF_START))
    j = next(k for k in range(i, len(lines)) if lines[k].rstrip().endswith("; fi"))
    return lines[i:j + 1], i


class EveryScript(unittest.TestCase):
    def test_no_color_code_outside_the_block(self):
        bad = []
        for p in scripts():
            text = p.read_text(errors="replace")
            for i, ln in code_lines(text):
                if ESC_RE.search(ln) and not ln.startswith("else C_OFF=$'\\033[0m'"):
                    bad.append(f"{p.relative_to(REPO)}:{i + 1}: {ln.strip()[:80]}")
        self.assertEqual(bad, [], "a color code written in place, which plain text cannot take away")

    def test_a_script_that_uses_the_colors_defines_them_first(self):
        bad = []
        for p in scripts():
            text = p.read_text(errors="replace")
            uses = [i for i, ln in code_lines(text) if re.search(r"\$\{?C_(OFF|STEP|FAIL|ERR|DONE|OK|WARN|MARK|ARROW|CHECK|PULL)\b", ln)
                    and not ln.lstrip().startswith(("if [ -n \"${NO_COLOR", "else C_OFF="))]
            if not uses:
                continue
            if DEF_START not in text:
                bad.append(f"{p.relative_to(REPO)}: uses C_* without the block")
                continue
            _, at = definition(text)
            if min(uses) < at:
                bad.append(f"{p.relative_to(REPO)}:{min(uses) + 1}: used before the block (line {at + 1})")
        self.assertEqual(bad, [])

    def test_every_pull_is_quiet_in_plain_text(self):
        bad = [f"{p.relative_to(REPO)}:{i + 1}" for p in scripts() for i, ln in code_lines(p.read_text(errors="replace"))
               if re.search(r"\bdocker pull\b", ln) and "docker pull ${C_PULL:+--quiet} " not in ln
               and "docker pull of" not in ln]
        self.assertEqual(bad, [])

    def test_no_mark_drawn_outside_the_block(self):
        # "──", "▶" and "✅" a screen reader says: from C_MARK, C_ARROW and C_CHECK, or behind ${C_MARK:+...}
        bad = []
        for p in scripts():
            if {"tests"} & set(p.relative_to(REPO).parts):
                continue
            for i, ln in code_lines(p.read_text(errors="replace")):
                rest = re.sub(r"\$\{C_[A-Z]+:\+[^}]*\}", "", ln)
                if not ln.startswith("else C_OFF=") and re.search("──|▶|✅", rest):
                    bad.append(f"{p.relative_to(REPO)}:{i + 1}: {ln.strip()[:80]}")
        self.assertEqual(bad, [])

    def test_every_hugging_face_container_hears_the_bars_switch(self):
        # a container's bars come through docker to the terminal, carriage returns and all: each download from Hugging
        # Face (they all set HF_HUB_DISABLE_XET) passes HF_HUB_DISABLE_PROGRESS_BARS, which plain text exports
        bad = []
        for p in scripts():
            lines = p.read_text(errors="replace").split("\n")
            for i, ln in enumerate(lines):
                if "-e HF_HUB_DISABLE_XET=1" not in ln or ln.lstrip().startswith("#"):
                    continue
                a, b = i, i
                while a > 0 and lines[a - 1].rstrip().endswith("\\"):
                    a -= 1
                while b < len(lines) - 1 and lines[b].rstrip().endswith("\\"):
                    b += 1
                if not any("HF_HUB_DISABLE_PROGRESS_BARS" in lines[k] for k in range(a, b + 1)):
                    bad.append(f"{p.relative_to(REPO)}:{i + 1}")
        self.assertEqual(bad, [])
        self.assertIn('[ -z "${NO_COLOR:-}" ] || DL_NO_BARS=1', (REPO / "switch-model.sh").read_text(),
                      "switch-model's downloads take their bars off on a terminal in plain text too")

    def test_the_first_clone_is_quiet_in_plain_text_too(self):
        # git clone draws its progress again in place in a terminal: get.sh's first clone of the box
        lines = [ln for _, ln in code_lines((REPO / "get.sh").read_text()) if re.search(r"^\s*git clone\b", ln)]
        self.assertTrue(lines)
        self.assertTrue(all("git clone ${C_PULL:+--quiet} " in ln for ln in lines), lines)

    def test_the_block_is_the_same_everywhere(self):
        blocks = {}
        for p in scripts():
            text = p.read_text(errors="replace")
            if DEF_START in text:
                blocks.setdefault("\n".join(definition(text)[0]), []).append(str(p.relative_to(REPO)))
        self.assertEqual(len(blocks), 1, list(blocks.values())[:3])
        self.assertGreaterEqual(len(next(iter(blocks.values()))), 30)


class WhatItPrints(unittest.TestCase):
    """Each script's block and its die() and step(), run as bash runs them."""

    def run_helpers(self, p, env, tty=False):
        text = p.read_text(errors="replace")
        block, _ = definition(text)
        helpers = [ln for ln in text.split("\n") if re.match(r"^(die|step)\(\) *\{", ln)]
        calls = (["step 'the step'"] if any(h.startswith("step") for h in helpers) else []) + \
                (["die 'the error'"] if any(h.startswith("die") for h in helpers) else [])
        body = "\n".join(block + helpers + ['echo "PULL=${C_PULL:-} BARS=${HF_HUB_DISABLE_PROGRESS_BARS:-}"'] + calls)
        clean = {k: v for k, v in os.environ.items() if k not in ("NO_COLOR", "TERM", "HF_HUB_DISABLE_PROGRESS_BARS")}
        argv = ["script", "-qec", "bash -c " + shlex.quote(body), "/dev/null"] if tty else ["bash", "-c", body]
        r = subprocess.run(argv, capture_output=True, text=True, env={**clean, **env}, timeout=20)
        return r.stdout + r.stderr, bool(helpers)

    def test_plain_text_has_no_code_and_no_mark(self):
        for p in scripts():
            if DEF_START not in p.read_text(errors="replace"):
                continue
            for env, tty in (({"NO_COLOR": "1"}, False), ({"NO_COLOR": "yes", "TERM": "xterm-256color"}, True)):
                out, _ = self.run_helpers(p, env, tty)
                with self.subTest(script=str(p.relative_to(REPO)), env=env, tty=tty):
                    self.assertNotIn("\x1b", out)
                    for mark in ("──", "▶", "✅"):
                        self.assertNotIn(mark, out)
                    # quiet pulls on a terminal only: off one, docker writes plain lines already
                    self.assertIn("PULL=1 BARS=1" if tty else "PULL= BARS=1", out)

    def test_a_terminal_keeps_its_colors(self):
        for p in scripts():
            text = p.read_text(errors="replace")
            if DEF_START not in text:
                continue
            for env in ({"TERM": "xterm-256color"}, {"NO_COLOR": "", "TERM": "xterm-256color"}, {"TERM": "dumb"}):
                out, helpers = self.run_helpers(p, env)
                with self.subTest(script=str(p.relative_to(REPO)), env=env):
                    if helpers:
                        self.assertIn("\x1b[", out, "an empty NO_COLOR is no NO_COLOR (no-color.org), TERM=dumb no plain text")
                    self.assertIn("PULL= BARS=", out)


if __name__ == "__main__":
    unittest.main()

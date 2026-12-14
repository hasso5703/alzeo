#!/usr/bin/env python3
"""The image lanes' unit readers must trust real directives, not comments, and must fall
back (not raise) when a flag is left with no value.

_image_unit_flag and embed_port read the installed unit file; the video lane's twin
_video_unit_flag has carried this guard since review 2026-09-29 ("a comment naming the
flag must not win, and a flag left with no value must fall back instead of raising") but
the image side never received it. An operator editing qwen38-image.service (or a template
drift) would otherwise make the Image tab probe a commented port forever, or raise
IndexError out of image_port / image_h3_port (which catch only ValueError) and black out
every engine panel.

Each port assertion drives a value the reader must actually read from the unit: the real
directive differs from both the commented decoy and the fallback/default, so a reader that
trusts the comment, or that ignores the unit file and returns its fallback, fails here
(code review 2026-12-14, mutation-proved: the old assertions passed a reader mutated to
`return fallback` / `return BESIDE_PORTS[unit]`).

The environment is snapshotted and restored like the neighbouring modules (test_image_routes.py,
test_embed_cockpit.py): what this file leaves changed is inherited by the file after it, and
tests/run_suite.py fails a file that leaves one (docs/TESTING.md). The CI `suite` job runs every
file on its own and caught the module-level writes this replaces; the `cockpit` job (one process)
imports every module before running any test, so it would not have.

Run against either tree with COCKPIT_DASH pointed at its dashboard dir, so the same test can be
shown to fail on the old readers and pass on the fixed ones:
    COCKPIT_DASH=<tree>/dashboard python3 test_image_unit_flag_readers.py
"""
import importlib.util
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

DASH = pathlib.Path(os.environ.get("COCKPIT_DASH") or pathlib.Path(__file__).resolve().parents[1])

ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


class ImageUnitFlagReaders(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A throwaway config/systemd dir, never the real one, pointed at before cockpit.py is
        # loaded (it reads them at import) and removed when the class ends (the old module-level
        # mkdtemp leaked one directory per run, code review 2026-12-14).
        cls.box = tempfile.mkdtemp(prefix="cockpit-readers-test-")
        os.environ.update(COCKPIT_CONFIG_DIR=cls.box, COCKPIT_SYSTEMD_DIR=cls.box)
        if str(DASH) not in sys.path:
            sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_under_test", DASH / "cockpit.py")
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.box, ignore_errors=True)

    def test_a_comment_naming_the_flag_does_not_win(self):
        # The real directive says 30021, the decoy comment 30099, the fallback 30020: only a
        # reader that skips the comment and reads the real line answers 30021.
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-image.service"
            p.write_text("# --port 30099 is not the image lane's port, do not probe it\n"
                         "ExecStart=/x --host 127.0.0.1 --port 30021\n")
            self.assertEqual(self.m._image_unit_flag("--port", "30020", p), "30021")

    def test_a_flag_left_with_no_value_falls_back_instead_of_raising(self):
        # The old readers raised IndexError on `--host` with no value (split()[0] of an empty
        # string); image_port/image_h3_port catch only ValueError, so it reached the tick. The
        # fixed reader falls back. (The decoy tests above prove it reads the file; this one
        # proves the valueless flag no longer raises.)
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-image.service"
            p.write_text("ExecStart=/x --host\n")
            self.assertEqual(self.m._image_unit_flag("--host", "127.0.0.1", p), "127.0.0.1")

    def test_embed_port_skips_comment_lines(self):
        # The real directive says 30029, the decoy comment 30099, BESIDE_PORTS[EMBED_UNIT] is
        # 30028: only a reader that skips the comment and reads the real line answers 30029.
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-embed.service"
            p.write_text("# --port 30099 was the old bind\nExecStart=/x --port 30029\n")
            orig = self.m.beside_path
            self.m.beside_path = lambda u: p
            try:
                self.assertEqual(self.m.embed_port(self.m.EMBED_UNIT), 30029)
            finally:
                self.m.beside_path = orig


if __name__ == "__main__":
    unittest.main()

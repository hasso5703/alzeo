#!/usr/bin/env python3
"""Every unit reader in the cockpit must read directives as systemd does: a blank line and a
comment (a line whose first non-blank character is # or ;, systemd.unit(5)) carry none, so an
old port or path a comment names must never win over the one the unit passes.

The cockpit's unit readers answered this question their own way, and each missed one half of
it. The image and video flag readers skipped # but not ;. The OCR front's reader
(ocr_view.unit_port) kept the last --port in the whole text, so a trailing comment won.
embed_unit_model and embed_unit_files searched the whole text, so a comment block above the
real line won and the Preparation panel said a prepared lane was not prepared (Load would
download it again). transcribe_flag and speech_flags filtered # only. The same trap sat in the
readers that name a lane's checkpoint or window (unit_target, pending_target, engine_table,
lane_startable, video_variant), and each of them now filters the two comment forms before its
match. An operator editing a unit (the OCR template already carries a comment block naming
ocr-server.py) or a template drift reaches all of them; the shipped units are clean today, so
the defect is latent.

Each assertion drives a value the reader must read from the unit: the real directive differs
from the commented decoy and from the fallback, so a reader that trusts the comment, or that
ignores the unit and returns its fallback, fails here.

Run against either tree with COCKPIT_DASH pointed at its dashboard dir, to show these tests
fail on the old readers and pass on the fixed ones:
    COCKPIT_DASH=<tree>/dashboard python3 test_unit_readers_comments.py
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


class UnitReadersReadSystemdComments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # A throwaway config/systemd dir, pointed at before cockpit.py is loaded (it reads
        # them at import), removed when the class ends (docs/TESTING.md, the repo's
        # isolation convention: the file after this one must inherit nothing).
        cls.box = tempfile.mkdtemp(prefix="cockpit-unit-readers-test-")
        os.environ.update(COCKPIT_CONFIG_DIR=cls.box, COCKPIT_SYSTEMD_DIR=cls.box)
        if str(DASH) not in sys.path:
            sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_under_test", DASH / "cockpit.py")
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.box, ignore_errors=True)

    def test_ocr_front_port_ignores_a_trailing_comment(self):
        # The real front says 30037, the trailing comment 30099, the fallback 30032: only a
        # reader that drops the comment reads the real line (the old one kept the last match).
        text = ("ExecStart=/usr/bin/python3 -I ocr-server.py --host 127.0.0.1 --port 30037 \\\n"
                "# was: ocr-server.py --port 30099\n")
        self.assertEqual(self.m.ocr_view.unit_port(text, 30032), 30037)

    def test_ocr_front_port_ignores_a_semicolon_comment_above(self):
        text = ("; ocr-server.py --port 39999\n"
                "ExecStart=/usr/bin/python3 -I ocr-server.py --port 30035\n")
        self.assertEqual(self.m.ocr_view.unit_port(text, 30032), 30035)

    def test_ocr_front_port_ignores_a_semicolon_comment_after(self):
        # The reader keeps the last match, so a ; comment after the real line won before.
        text = ("ExecStart=/usr/bin/python3 -I ocr-server.py --port 30036\n"
                "; ocr-server.py --port 39998\n")
        self.assertEqual(self.m.ocr_view.unit_port(text, 30032), 30036)

    def test_embed_unit_model_ignores_a_comment_above(self):
        real = "/root/.cache/huggingface/hub/models--perplexity-ai--pplx-embed-v1-0.6b/snapshots/" + "2c4d510dd4a732063c31a0f70193e35067b51fd8"
        old = "/root/.cache/huggingface/hub/models--old--name/snapshots/" + "a" * 40
        text = f"# was --model-id {old}\n  --model-id {real} --revision 2c4d510dd4a732063c31a0f70193e35067b51fd8 \\\n"
        self.assertEqual(self.m.embed_unit_model(text), "perplexity-ai/pplx-embed-v1-0.6b")

    def test_embed_unit_files_ignores_a_comment_above(self):
        real = "/home/operator/.cache/huggingface/hub/models--p--n/snapshots/" + "b" * 40
        text = ('# snap="/old/path"; for f in old1 old2; do [ -f "$snap/$f" ] || exit 78; done\n'
                f'  snap="{real}"; for f in model.safetensors tokenizer.json; do [ -f "$snap/$f" ] || exit 78; done \\\n')
        self.assertEqual([str(p) for p in self.m.embed_unit_files(text)],
                         [f"{real}/model.safetensors", f"{real}/tokenizer.json"])

    def test_image_unit_flag_ignores_a_semicolon_comment(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-image.service"
            p.write_text("; --port 39999\nExecStart=/x --host 127.0.0.1 --port 30021\n")
            self.assertEqual(self.m._image_unit_flag("--port", "30020", p), "30021")

    def test_video_unit_flag_ignores_a_semicolon_comment(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-video.service"
            p.write_text("; --port 39998\nExecStart=/x --port 30022\n")
            orig = self.m._video_unit_text
            self.m._video_unit_text = lambda: p.read_text()
            try:
                self.assertEqual(self.m._video_unit_flag("--port", "30024"), "30022")
            finally:
                self.m._video_unit_text = orig

    def test_transcribe_flag_ignores_a_semicolon_comment_after(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-transcribe.service"
            p.write_text("ExecStart=/x --port 30024\n; --port 39997\n")
            orig = self.m.TRANSCRIBE_UNIT_PATH
            self.m.TRANSCRIBE_UNIT_PATH = p
            try:
                self.assertEqual(self.m.transcribe_flag("--port", "30025"), "30024")
            finally:
                self.m.TRANSCRIBE_UNIT_PATH = orig

    def test_speech_flags_ignore_a_semicolon_comment(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "launcher.sh"
            p.write_text("exec /x --host 127.0.0.1 --port 30024\n; --port 39996\n")
            orig = self.m.SPEECH_LAUNCHER
            self.m.SPEECH_LAUNCHER = p
            try:
                self.assertEqual(self.m.speech_flags("--port"), {"--port": "30024"})
            finally:
                self.m.SPEECH_LAUNCHER = orig

    def test_embed_port_ignores_a_semicolon_comment(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-embed.service"
            p.write_text("; --port 39995\nExecStart=/x --port 30029\n")
            orig = self.m.beside_path
            self.m.beside_path = lambda u: p
            try:
                self.assertEqual(self.m.embed_port(self.m.EMBED_UNIT), 30029)
            finally:
                self.m.beside_path = orig

    def test_llamacpp_window_ignores_a_semicolon_comment(self):
        text = "; -c 99999 was the old window\nExecStart=/x -c 32768\n"
        self.assertEqual(self.m.llamacpp_window(text), 32768)

    def test_tensorfold_window_ignores_a_semicolon_comment(self):
        text = "; --context 99999\nExecStart=/x --context 32768\n"
        self.assertEqual(self.m.tensorfold_window(text), 32768)

    def test_video_variant_ignores_a_comment(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / "qwen38-video.service"
            p.write_text("; --model-variant old/weights\n"
                         "ExecStart=/x --model-variant MiniMaxAI/MiniMax-H3-Turbo\n")
            orig = self.m.VIDEO_UNIT_PATH
            self.m.VIDEO_UNIT_PATH = p
            try:
                self.assertEqual(self.m.video_variant(), "MiniMaxAI/MiniMax-H3-Turbo")
            finally:
                self.m.VIDEO_UNIT_PATH = orig

    def test_unit_target_ignores_a_comment(self):
        unit = "qwen38-sglang.service"
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d) / unit
            p.write_text("# --model-path old/model\nExecStart=/x --model-path Qwen/Qwen3.8-27B\n")
            orig = dict(self.m.UNIT_PATHS)
            self.m.UNIT_PATHS[unit] = p
            self.m.UNIT_TARGET_CACHE.pop(unit, None)
            try:
                self.assertEqual(self.m.unit_target(unit)["model"], "Qwen/Qwen3.8-27B")
            finally:
                self.m.UNIT_PATHS.clear()
                self.m.UNIT_PATHS.update(orig)
                self.m.UNIT_TARGET_CACHE.pop(unit, None)

    def test_embed_port_of_an_unknown_unit_does_not_raise(self):
        # beside_path falls back to the OCR unit for a unit it does not know; when that file
        # cannot be read either, embed_port used to raise KeyError out of BESIDE_PORTS.
        orig = self.m.beside_path
        self.m.beside_path = lambda u: pathlib.Path(self.box) / "no-such.service"
        try:
            self.assertEqual(self.m.embed_port("qwen38-unknown.service"), 30032)
        finally:
            self.m.beside_path = orig


if __name__ == "__main__":
    unittest.main()

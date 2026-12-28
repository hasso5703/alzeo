#!/usr/bin/env python3
"""Fetch ignores an incomplete wait, while a real switch refuses it.

Fixtures are minimal and target only the pending-wait guard. Cache completeness,
room accounting and full production unit shapes are outside this test's scope.
"""
import os
import pathlib
import re
import shlex
import sys
import unittest

REPO = pathlib.Path(os.environ.get("ALZEO_TEST_REPO", pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(REPO / "tests"))
from layout import mkfile, where  # noqa: E402
from test_switch_fetch_only import Box as FetchBox  # noqa: E402


class PendingBox(FetchBox):
    def __init__(self):
        super().__init__()
        self.units = self.unit.parent
        self.repo = self.script.parent

    def add_installer(self, name):
        target = mkfile(self.repo / where(name))
        target.write_text((REPO / where(name)).read_text())

    def add_unit(self, unit, text):
        unit.write_text(text)
        old = f'"/etc/systemd/system/{unit.name}"'
        new = f'"{unit}"'
        script = self.script.read_text()
        assert old in script, unit.name
        self.script.write_text(script.replace(old, new))

    def runtime(self, lane):
        wd = self.t / lane
        python = wd / "venv/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {shlex.quote(str(self.docker_log))}\nexit 0\n')
        python.chmod(0o755)
        return wd

    def unit_text(self, wd, model):
        return (f"[Service]\nWorkingDirectory={wd}\n"
                f"Environment=HF_HOME={self.home}/.cache/huggingface\n"
                f"ExecStart={wd}/venv/bin/sglang serve --model-path {model}\n")


def pin(installer, name):
    text = (REPO / where(installer)).read_text()
    return re.search(rf'^{name}="([^"]+)"', text, re.M).group(1)


class IncompleteWaitFetches(unittest.TestCase):
    def assert_wait(self, box, target, unit_name, expected):
        pending = box.home / ".config/qwen38/pending"
        pending.mkdir()
        (pending / unit_name).write_text("[Service]\n")

        rc, out, runs, _ = box.run(target, "--fetch")
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(runs), len(expected), runs)
        for run, fragments in zip(runs, expected):
            for fragment in fragments:
                self.assertIn(fragment, run, run)

        rc, out, runs, _ = box.run(target)
        self.assertNotEqual(rc, 0, out)
        self.assertIn("incomplete update", out)
        self.assertEqual(len(runs), len(expected), runs)
        self.assertEqual((pending / unit_name).read_text(), "[Service]\n")

    def test_kolibri(self):
        box = PendingBox()
        box.add_installer("install-kolibri.sh")
        repo = pin("install-kolibri.sh", "KOLIBRI_FP8_REPO")
        rev = pin("install-kolibri.sh", "KOLIBRI_FP8_REV")
        gmu = pin("install-kolibri.sh", "KOLIBRI_FP8_GMU")
        gb = pin("install-kolibri.sh", "KOLIBRI_FP8_GB")
        unit = box.units / "qwen38-kolibri.service"
        box.add_unit(unit,
                     f"[Service]\nEnvironment=HF_HOME={box.home}/.cache/huggingface\n"
                     f"ExecStart=/usr/bin/docker run qwen38-kolibri:test --revision {rev} "
                     f"--gpu-memory-utilization {gmu}\n")
        self.assert_wait(box, "kolibri", unit.name,
                         [(f"/opt/qwen38/ckpt-fetch.py {repo} {rev} ",
                           f"--need-gb {gb} ", " qwen38-kolibri:test ")])

    def test_image(self):
        box = PendingBox()
        box.add_installer("install-image.sh")
        model = pin("install-image.sh", "IMAGE_MODEL_PIN")
        rev = pin("install-image.sh", "IMAGE_MODEL_PIN_REV")
        wd = box.runtime("image")
        unit = box.units / "qwen38-image.service"
        box.add_unit(unit, box.unit_text(wd, model))
        self.assert_wait(box, "image", unit.name,
                         [(f"ckpt-fetch.py {model} {rev} ", "--offline-first",
                           "--need-gb 34 ", "--refs-main fill")])

    def test_video(self):
        box = PendingBox()
        box.add_installer("install-video.sh")
        model = pin("install-video.sh", "VIDEO_MODEL_PIN")
        rev = pin("install-video.sh", "VIDEO_MODEL_PIN_REV")
        wd = box.runtime("video")
        unit = box.units / "qwen38-video.service"
        box.add_unit(unit, box.unit_text(wd, model))
        self.assert_wait(box, "video", unit.name,
                         [(f"ckpt-fetch.py {model} {rev} ", "--allow FL2VA/* ",
                           "--offline-first", "--refs-main fill")])

    def test_image_h3(self):
        box = PendingBox()
        box.add_installer("install-image-h3.sh")
        model = pin("install-image-h3.sh", "IMAGE_H3_MODEL_PIN")
        rev = pin("install-image-h3.sh", "IMAGE_H3_MODEL_PIN_REV")
        encoder = pin("install-image-h3.sh", "IMAGE_H3_ENCODER_PIN")
        encoder_rev = pin("install-image-h3.sh", "IMAGE_H3_ENCODER_PIN_REV")
        allow = pin("install-image-h3.sh", "ALLOW")
        wd = box.runtime("image-h3")
        unit = box.units / "qwen38-image-h3.service"
        box.add_unit(unit, box.unit_text(wd, model))
        self.assert_wait(box, "image-h3", unit.name,
                         [(f"ckpt-fetch.py {model} {rev} ", f"--allow {allow} ",
                           "--offline-first", "--refs-main pin"),
                          (f"ckpt-fetch.py {encoder} {encoder_rev} ",
                           "--allow text_encoder/* ", "--offline-first")])


if __name__ == "__main__":
    unittest.main()

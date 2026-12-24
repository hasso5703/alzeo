#!/usr/bin/env python3
"""lanes/sglang-start.sh and sglang-start.py, the repository's fixes to the image's code that the Qwen SGLang lanes'
containers make as they start, and the units that mount them.

The literal text "<image>" in a conversation got HTTP 400 at the next real image on the Qwen4 lane ("Prompt has 2 image
placeholders but 1 image inputs were provided", reproduced on the reference box on 2026-12-08): SGLang's Qwen-VL
processor counts it as an image placeholder (sgl-project/sglang#43979). The image's own entrypoint, NVIDIA's, sources
sglang-start.sh from /opt/nvidia/entrypoint.d before it runs the server, and that runs sglang-start.py (/opt/alzeo), which fixes the
image's own file, checked against the text it replaces. These pin the fix on a processor's text built with the two anchors
the pinned images have (each image's own file is checked by running the fix in it, the release's proof), the shorthand
/generate keeps, what the journal says, the part the entrypoint sources, and the units that mount both (the 27B's three,
the flash's launcher, the Qwen4 lane's, whose staged unit test_qwen4_35b_lane.py checks), as engine-inputs.py counts
them."""
import ast
import asyncio
import importlib.util
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "lanes/sglang-start.py"
SOURCED = REPO / "lanes/sglang-start.sh"
NATIVE = "<|vision_start|><|image_pad|><|vision_end|>"
DIGEST = "lmsysorg/sglang@sha256:" + "b" * 64
FIXED = "sglang-start: the literal <image> is text, not an image placeholder: fixed"
NOT_MADE = "sglang-start: the <image> fix was NOT made"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


START = load("sglang_start", SCRIPT)
ENGINE_INPUTS = load("engine_inputs", REPO / "lanes/engine-inputs.py")


def processor(pattern=None, entry=None):
    """A Qwen-VL processor's text with the two anchors where the pinned images have them: the placeholder pattern of
    its special tokens, and the entry every request with an image goes through (its body here returns the prompt)."""
    pattern = START.PATTERN_OLD if pattern is None else pattern
    entry = START.ENTRY if entry is None else entry
    return ("import re\nfrom typing import List, Union\n\n\nclass Processor:\n    def __init__(self, tokens):\n"
            "        self.mm_tokens = tokens\n        self.regex = re.compile(\n"
            f"            {pattern}\n        )\n\n" + entry + "        return input_text\n")


class TheFix(unittest.TestCase):
    def test_it_counts_the_native_placeholder_alone(self):
        old, new = (re.compile(ast.literal_eval(p)) for p in (START.PATTERN_OLD, START.PATTERN_NEW))
        self.assertTrue(old.search("a page said <image> here"))          # the defect, as the images have it
        self.assertIsNone(new.search("a page said <image> here"))
        for placeholder in (NATIVE, "<|vision_start|>" + "<|image_pad|>" * 3 + "<|vision_end|>"):
            self.assertEqual(new.fullmatch(placeholder).group(0), placeholder)

    def test_it_fixes_the_text_and_a_second_start_finds_it_made(self):
        text, done = START.fix_qwen_vl(processor())
        self.assertEqual(done, "fixed")
        self.assertNotIn(START.PATTERN_OLD, text)
        self.assertEqual(text.count(START.PATTERN_NEW), 1)
        self.assertEqual(text.count(START.ENTRY + START.SHORTHAND), 1)
        compile(text, "qwen_vl.py", "exec")
        self.assertEqual(START.fix_qwen_vl(text), (text, "already"))

    def test_a_text_it_does_not_expect_is_left_as_it_is(self):
        fixed = START.fix_qwen_vl(processor())[0]
        for why, text in (
                ("SGLang's own fix: the pattern changed", processor(pattern='r"<\\|vision_start\\|>(?:<\\|image_pad\\|>)+'
                                                                           '<\\|vision_end\\|>"')),
                ("the entry's signature changed", processor(entry=START.ENTRY.replace("        *args,\n", ""))),
                ("the pattern twice", processor() + "\nX = " + START.PATTERN_OLD + "\n"),
                ("half fixed: the pattern alone", fixed.replace(START.SHORTHAND, ""))):
            with self.subTest(why):
                self.assertEqual(START.fix_qwen_vl(text), (text, "not as expected"))

    def test_the_shorthand_of_generate_stays_and_text_is_text(self):
        """/generate's "<image>" is an image in a prompt given as text that comes with images and has no native image
        placeholder; anywhere else it is the text it is, a prompt that mixes both counting the native ones alone."""
        ns = {}
        exec(compile(START.fix_qwen_vl(processor())[0], "qwen_vl.py", "exec"), ns)
        p = ns["Processor"](types.SimpleNamespace(image_token=NATIVE))
        video = "<|vision_start|><|video_pad|><|vision_end|>"
        for images, prompt, expected in (
                (["i"], "<image>What is this?", NATIVE + "What is this?"),
                (["i", "j"], "<image><image> compare", NATIVE + NATIVE + " compare"),
                (["i"], f"{video} and <image>", f"{video} and {NATIVE}"),
                (["i"], f"a page said <image>. {NATIVE} what is it?", f"a page said <image>. {NATIVE} what is it?"),
                (["i", "j"], f"{NATIVE} vs <image>", f"{NATIVE} vs <image>"),
                ([], "<image> as text", "<image> as text"),
                (None, f"<image> beside a video {video}", f"<image> beside a video {video}"),
                (["i"], [1, 2, 3], [1, 2, 3])):
            with self.subTest(prompt=prompt, images=images):
                self.assertEqual(asyncio.run(p.process_mm_data_async(images, prompt, None)), expected)


def detector(next_call=None, call_end=None):
    """The Qwen3-Coder detector cut to what the fix touches, its two anchors as SGLang 1.0.0 has them: one tag a step, the
    text between tags dropped, a parameter's value read whole."""
    return ("""import json
import re
from collections import namedtuple

ToolCallItem = namedtuple("ToolCallItem", "tool_index name parameters", defaults=(None, ""))


class Detector:
    tool_call_start_token, tool_call_end_token = "<tool_call>", "</tool_call>"
    tool_call_prefix, function_end_token = "<function=", "</function>"

    def __init__(self):
        self.parsed_pos, self.current_tool_id = 0, -1
        self.json_started, self.current_func_name, self.current_tool_name_sent = False, None, False

    def parse(self, text):
        calls = []
        while self.parsed_pos < len(text):
            current_slice = text[self.parsed_pos :]
            if current_slice.startswith(self.tool_call_prefix):
                end_angle = current_slice.find(">")
                if end_angle != -1:
""" + (START.NEXT_CALL if next_call is None else next_call) + """                    self.json_started = False
                    self.current_func_name = current_slice[len(self.tool_call_prefix) : end_angle]
                    calls.append(ToolCallItem(self.current_tool_id, self.current_func_name))
                    self.parsed_pos += end_angle + 1
                    continue
            m = re.match(r"<parameter=(\\w+)>\\n(.*?)\\n</parameter>", current_slice, re.DOTALL)
            if m:
                calls.append(ToolCallItem(self.current_tool_id, None, ("" if self.json_started else "{") + json.dumps(m[1]) + ": " + json.dumps(m[2])))
                self.json_started = True
                self.parsed_pos += m.end()
                continue
            if current_slice.startswith(self.function_end_token):
                calls.append(ToolCallItem(self.current_tool_id, None, "}" if self.json_started else "{}"))
                self.current_func_name = None
                self.parsed_pos += len(self.function_end_token)
                continue
""" + (START.CALL_END if call_end is None else call_end) + """                continue
            self.parsed_pos += 1
        return calls
""")


def called(text, reply):
    """The arguments each call of a reply is given, as the client puts the pieces together."""
    ns = {}
    exec(compile(text, "qwen3_coder_detector.py", "exec"), ns)
    args = {}
    for c in ns["Detector"]().parse(reply):
        args[c.tool_index] = args.get(c.tool_index, "") + c.parameters
    return list(args.values())


class TheCallLeftOpen(unittest.TestCase):
    """The 27B in Claude Code, 2026-12-24: of its calls followed by another in one message, three came with no closing
    brace, and Claude Code refused them. The detector sends it on </function> alone, which the model had left out."""
    WHOLE = "<tool_call>\n<function=press>\n<parameter=ref>\n{}\n</parameter>\n</function>\n</tool_call>\n"
    OPEN = WHOLE.replace("</function>\n", "")

    def test_it_ends_at_the_end_of_the_block_and_at_the_next_call(self):
        fixed, done = START.fix_tool_calls(detector())
        self.assertEqual(done, "fixed")
        self.assertEqual(START.fix_tool_calls(fixed), (fixed, "already"))
        bare = "<tool_call>\n<function=press>\n</tool_call>\n"
        no_block = "<function=press>\n<parameter=ref>\na\n</parameter>\n<function=press>\n<parameter=ref>\nb\n</parameter>\n</function>"
        for reply, before, after in (
                (self.OPEN.format("a") + self.WHOLE.format("b"), ['{"ref": "a"', '{"ref": "b"}'], ['{"ref": "a"}', '{"ref": "b"}']),
                (self.OPEN.format("a") + self.OPEN.format("b"), ['{"ref": "a"', '{"ref": "b"'], ['{"ref": "a"}', '{"ref": "b"}']),
                (bare + self.WHOLE.format("b"), ["", '{"ref": "b"}'], ["{}", '{"ref": "b"}']),
                (no_block, ['{"ref": "a"', '{"ref": "b"}'], ['{"ref": "a"}', '{"ref": "b"}'])):
            with self.subTest(reply=reply):
                self.assertEqual(called(detector(), reply), before, "the defect, as the images have it")
                self.assertEqual(called(fixed, reply), after)

    def test_a_reply_as_it_should_be_gives_the_same_calls(self):
        fixed = START.fix_tool_calls(detector())[0]
        for reply in (self.WHOLE.format("a"), "Pressing.\n" + "".join(self.WHOLE.format(v) for v in "abc"), "no call", ""):
            with self.subTest(reply=reply):
                self.assertEqual(called(fixed, reply), called(detector(), reply))

    def test_a_text_it_does_not_expect_is_left_as_it_is(self):
        fixed = START.fix_tool_calls(detector())[0]
        half = detector(next_call=fixed[fixed.index("                    # Alzeo"):fixed.index("                    self.json_started")])
        for why, text in (("an anchor changed", detector(call_end=START.CALL_END.replace("tool_call_end_token", "end_token"))),
                          ("an anchor twice", detector() + START.NEXT_CALL), ("half fixed", half)):
            with self.subTest(why):
                self.assertEqual(START.fix_tool_calls(text), (text, "not as expected"))

    def test_it_says_so_on_a_line_of_its_own(self):
        f = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-calls-")) / "qwen3_coder_detector.py"
        self.addCleanup(shutil.rmtree, f.parent, True)
        f.write_text(detector())
        with unittest.mock.patch.object(START, "qwen3_coder_file", lambda: f):
            self.assertEqual(START.fix_calls(), f"sglang-start: a tool call left without </function> ends all the same: fixed ({f})")
            self.assertEqual(START.fix_tool_calls(f.read_text())[1], "already")
        with unittest.mock.patch.object(START, "qwen3_coder_file", lambda: None):
            self.assertEqual(START.fix_calls(), "sglang-start: the tool call fix was NOT made: no Qwen3-Coder detector where this "
                                                "image's sglang keeps it; the server starts as the image has it")


class WhatItSays(unittest.TestCase):
    """fix() says what it did on one line of the lane's journal, a line that never claims a fix not made."""

    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.proc = self.t / "qwen_vl.py"

    def said(self, where):
        saved = START.qwen_vl_file
        START.qwen_vl_file = lambda: where
        try:
            return START.fix()
        finally:
            START.qwen_vl_file = saved

    def test_fixed_then_already(self):
        self.proc.write_text(processor())
        self.assertEqual(self.said(self.proc), f"{FIXED} ({self.proc})")
        self.assertEqual(START.fix_qwen_vl(self.proc.read_text())[1], "already")
        self.assertEqual(self.said(self.proc),
                         f"sglang-start: the literal <image> is text, not an image placeholder: already ({self.proc})")

    def test_a_fix_not_made_says_so_and_leaves_the_file(self):
        text = processor(entry=START.ENTRY.replace("        *args,\n", ""))
        self.proc.write_text(text)
        line = self.said(self.proc)
        self.assertTrue(line.startswith(f"{NOT_MADE}: the Qwen-VL processor does not read as expected"), line)
        self.assertNotIn("not an image placeholder", line)
        self.assertEqual(self.proc.read_text(), text)
        line = self.said(self.t)                  # a folder where the file is: it cannot be read
        self.assertTrue(line.startswith(f"{NOT_MADE} (IsADirectoryError"), line)
        self.assertEqual(self.said(None), f"{NOT_MADE}: no Qwen-VL processor where this image's sglang keeps it; "
                                          "the server starts as the image has it")

    def test_a_write_cut_short_leaves_the_images_file_whole(self):
        """A disk full in the container's layer, the write stopped halfway: the image's file stays whole (the server
        would not import a file cut in two, and the lane would not start), nothing is left beside it, and the line says
        the fix was not made."""
        text = processor()
        self.proc.write_text(text)
        real = pathlib.Path.write_text

        def half_then_full(path, data, *args, **kwargs):
            real(path, data[:len(data) // 2], *args, **kwargs)
            raise OSError(28, "No space left on device")
        with unittest.mock.patch.object(pathlib.Path, "write_text", half_then_full):
            line = self.said(self.proc)
        self.assertTrue(line.startswith(f"{NOT_MADE} (OSError"), line)
        self.assertEqual(self.proc.read_text(), text)
        self.assertEqual([q.name for q in self.t.iterdir()], ["qwen_vl.py"])

    def test_run_it_always_ends_with_0(self):
        # -S: no site-packages, so no sglang whose file it would fix, whatever the test's Python has
        r = subprocess.run([sys.executable, "-I", "-S", str(SCRIPT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("sglang-start: "), r.stdout)


class TheSourcedPart(unittest.TestCase):
    """sglang-start.sh as NVIDIA's entrypoint sources it, in its own shell: it runs the fixes, and the entrypoint goes on
    whatever they do, a failing python3 included."""

    def entrypoint(self, python_rc):
        t = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-sh-"))
        self.addCleanup(shutil.rmtree, t, True)
        (t / "python3").write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {t}/args\nexit {python_rc}\n")
        (t / "python3").chmod(0o755)
        # the loop of nvidia_entrypoint.sh, as the three pinned images have it (the same file, md5 9580dc7a), then its exec
        ep = (f'set -e\n_file={SOURCED}\ncase "${{_file}}" in *.sh) source "${{_file}}";; esac\n'
              'echo "the entrypoint goes on: _file=${_file}"\nexec echo server\n')
        return subprocess.run(["bash", "-c", ep], capture_output=True, text=True, timeout=60,
                              env={"PATH": f"{t}:/usr/bin:/bin"}), t

    def test_it_runs_the_fixes_and_the_entrypoint_goes_on(self):
        r, t = self.entrypoint(0)
        self.assertEqual((t / "args").read_text().split("\n")[:-1], ["/opt/alzeo/sglang-start.py"])
        self.assertEqual(r.stdout, f"the entrypoint goes on: _file={SOURCED}\nserver\n")
        self.assertEqual(r.returncode, 0)

    def test_a_fix_that_cannot_run_says_so_and_the_server_still_starts(self):
        r, _ = self.entrypoint(1)
        self.assertEqual(r.stdout.split("\n")[0], f"{NOT_MADE} (python3 /opt/alzeo/sglang-start.py failed); the server "
                                                  "starts as the image has it")
        self.assertTrue(r.stdout.endswith("server\n"), r.stdout)

    def test_it_is_read_not_run(self):
        """Sourced in the entrypoint's shell: nothing in it ends that shell or changes how it runs."""
        code = [ln for ln in SOURCED.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        self.assertEqual(len(code), 2, code)
        self.assertFalse(any(re.search(r"\b(exit|set|exec|cd|export|unset|shopt|trap)\b", ln) for ln in code), code)


# Each unit as its template has it, with the config directory it reads both from
UNITS_27B = ("systemd/qwen38-sglang.service.template", "systemd/qwen38-sglang-1m.service.template",
             "systemd/qwen38-sglang-64.service.template")
FLASH = "systemd/qwen38-flash-launch.sh.template"
QWEN4 = "systemd/qwen38-qwen4-35b.service.template"
MOUNT_PY = ("  --mount type=bind,source=__HOME__/.config/qwen38/sglang-start.py,"
            "target=/opt/alzeo/sglang-start.py,readonly \\\n")
MOUNT_SH = ("  --mount type=bind,source=__HOME__/.config/qwen38/sglang-start.sh,"
            "target=/opt/nvidia/entrypoint.d/95-alzeo-sglang-start.sh,readonly \\\n")


class TheUnits(unittest.TestCase):
    def test_each_mounts_both_by_name_and_keeps_the_images_entrypoint_and_its_image_right_before_the_server(self):
        """Both files mounted read-only, each by its name in the unit (engine-inputs.py counts a file a unit names; a
        file named only inside sglang-start.sh it would not). The image stays on the line right before
        `python3 -m sglang.launch_server`: lanes.sh, switch-model.sh, recipes.py, the cockpit and engine-inputs.py read
        it there; and no unit replaces the image's entrypoint."""
        for rel in (*UNITS_27B, FLASH, QWEN4):
            with self.subTest(rel):
                text = (REPO / rel).read_text()
                self.assertIn(MOUNT_PY + MOUNT_SH + "  __IMAGE__ \\\n  python3 -m sglang.launch_server \\\n", text)
                self.assertNotIn("--entrypoint", text)

    def test_no_unit_turns_on_the_token_space_processor(self):
        """SGLang's token-space processor keeps its own copy of the pattern, which the fix leaves as it is: it is off
        unless a unit passes --enable-token-space-processor, and a unit that did would bring the 400 back."""
        for f in [*sorted((REPO / "systemd").iterdir()), *sorted((REPO / "lanes").glob("*.sh")),
                  REPO / "install.sh", REPO / "switch-model.sh"]:
            with self.subTest(f.name):
                self.assertNotIn("enable-token-space-processor", f.read_text())

    def render(self, rel, image=DIGEST):
        """(unit, config directory) of a box whose home is a temporary folder, both files installed in it."""
        t = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-unit-"))
        self.addCleanup(shutil.rmtree, t, True)
        cfg = t / "home/.config/qwen38"
        cfg.mkdir(parents=True)
        for f in ("sglang-start.py", "sglang-start.sh"):
            shutil.copy(REPO / "lanes" / f, cfg / f)
        body = (REPO / rel).read_text().replace("__HOME__", str(t / "home")).replace("__IMAGE__", image)
        unit = t / "qwen38-x.service"
        if rel == FLASH:
            (cfg / "launch-flash.sh").write_text(body)
            unit.write_text(f"[Service]\nExecStart=/bin/bash {cfg}/launch-flash.sh\n")
        else:
            unit.write_text(body)
        return unit, cfg

    def test_engine_inputs_counts_both_as_files_the_engine_reads(self):
        """An update that changes the fixes changes what the engine starts with: the cockpit says the lane runs older
        files, and install.sh restarts the 27B or the flash that serves."""
        for rel in (*UNITS_27B, FLASH, QWEN4):
            for image in (DIGEST, "lmsysorg/sglang:v1.0.0"):    # a moving tag too, read right before the server
                with self.subTest(rel, image=image):
                    unit, cfg = self.render(rel, image)
                    files, images, _ = ENGINE_INPUTS.inputs(str(unit), str(cfg), str(cfg.parent / "hf"), [])
                    self.assertIn(f"{cfg}/sglang-start.sh", files)
                    self.assertIn(f"{cfg}/sglang-start.py", files)
                    self.assertIn(image, images)


class TheInstallers(unittest.TestCase):
    def test_install_sh_puts_both_before_it_writes_the_27b_unit_or_the_flash_launcher(self):
        text = (REPO / "install.sh").read_text()
        put = text.index('for f in sglang-start.sh sglang-start.py; do\n'
                         '  cmp -s "$REPO_DIR/lanes/$f" "$CONFIG_DIR/$f" || put_whole "$REPO_DIR/lanes/$f" "$CONFIG_DIR/$f"\n'
                         'done\n')
        self.assertLess(put, text.index('UNIT_TPL="$REPO_DIR/systemd/qwen38-sglang.service.template"'))
        self.assertLess(put, text.index('render_tpl "$REPO_DIR/systemd/qwen38-flash-launch.sh.template"'))

    def test_the_sglang_side_lanes_services_put_them_too(self):
        text = (REPO / "lanes/sglang-lane.sh").read_text()
        body = text[text.index("slane_service_files(){"):text.index("\n}\n", text.index("slane_service_files(){"))]
        self.assertIn("\n  slane_start_file\n", body)

    def test_run_sh_mounts_them_as_the_unit_and_writes_nothing(self):
        """run.sh serves without the service, from the clone: it reads both where ./install.sh put them, as the unit
        does, refuses to start without them, and never writes them (the services start with them too)."""
        text = (REPO / "lanes/run.sh").read_text()
        self.assertIn('  [ -f "$CONFIG_DIR/$f" ] || die "no $CONFIG_DIR/$f, the repository\'s fixes the start mounts. '
                      'Run: $PREP"\n', text)
        self.assertIn('  -v "$CONFIG_DIR":/out:ro \\\n'
                      '  --mount "type=bind,source=$CONFIG_DIR/sglang-start.py,target=/opt/alzeo/sglang-start.py,readonly" \\\n'
                      '  --mount "type=bind,source=$CONFIG_DIR/sglang-start.sh,target=/opt/nvidia/entrypoint.d/'
                      '95-alzeo-sglang-start.sh,readonly" \\\n  "$SERVE_IMAGE" \\\n  python3 -m sglang.launch_server \\\n', text)
        self.assertNotRegex(text, r"(install|cp|mv|tee)\b[^\n]*\$CONFIG_DIR/(\$f|sglang-start)")


if __name__ == "__main__":
    unittest.main()

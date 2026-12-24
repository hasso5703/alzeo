#!/usr/bin/env python3
"""lanes/sglang-start-muse.py, the repository's fix to the code of the Muse Glimmer lane's image, and the unit that mounts it
where the Qwen SGLang lanes' units mount sglang-start.py (test_sglang_start.py has the part both run through).

A tool argument whose schema says string reached the client as an object, a number or a boolean when its text was JSON
(sgl-project/sglang#43017). These pin the fix on a detector's text built with the three texts it replaces, as the image's
commit has them (the image's own file is checked by running the fix in it, the release's proof), what the journal says,
and that a change of this file is no input of a Qwen lane's engine."""
import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

REPO = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = REPO / "lanes/sglang-start-muse.py"
SAID = "sglang-start: a tool argument whose schema says string is the text the model wrote"
NOT_MADE = "sglang-start: the string argument fix was NOT made"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


START = load("sglang_start_muse", SCRIPT)
ENGINE_INPUTS = load("engine_inputs", REPO / "lanes/engine-inputs.py")


def detector(**replaced):
    """A text with the three SGLang's Muse Glimmer detector has and the fix replaces, around the little they stand on."""
    old = {"decode": START.DECODE_OLD, "tools": START.TOOLS_OLD, "args": START.ARGS_OLD, **replaced}
    return ("import json\nimport re\n\n"
            "_PARAM_RE = re.compile(r'<atem:parameter\\b[^>]*?\\bname=\"(?P<key>[^\"]+)\"[^>]*?>(?P<value>.*?)</atem:parameter>', "
            "re.DOTALL)\n\n\n" + old["decode"] + "\n\ndef _normalize_name(emitted, registered):\n"
            "    return emitted.partition('.')[0] if emitted not in registered else emitted\n\n\nclass Detector:\n"
            "    def _registered_names(self, tools):\n" + old["tools"] +
            "\n    def call(self, name, body, tools):\n        registered = self._registered_names(tools)\n"
            "        self._open_invoke = name\n        while True:\n" + old["args"] + "            return args\n")


class AToolArgumentThatIsText(unittest.TestCase):
    """The value the client gets for a parameter, by what its schema says, on the image's own detector and on the fixed one."""

    def read(self, text, schema, value, name="write"):
        ns = {}
        exec(compile(text, "muse_glimmer_detector.py", "exec"), ns)
        function = types.SimpleNamespace(name="write", parameters=schema)
        return ns["Detector"]().call(name, f'<atem:parameter name="content">{value}</atem:parameter>',
                                     [types.SimpleNamespace(function=None), types.SimpleNamespace(function=function)])["content"]

    def setUp(self):
        self.old = detector()
        self.new, done = START.fix_detector(self.old)
        self.assertEqual(done, "fixed")

    def fixed(self, prop, value, **more):
        """The fixed reading of this text for a parameter of this schema, which its arguments' JSON gives back whole."""
        got = self.read(self.new, {"type": "object", "properties": {"content": prop}, **more}, value)
        self.assertEqual(json.loads(json.dumps(got)), got)
        return got

    def image(self, value, prop=None):
        """The image's own reading, whatever the schema."""
        return self.read(self.old, {"properties": {"content": prop or {}}}, value)

    PACKAGE = '{\n  "name": "x",\n  "private": true\n}\n'
    TEXTS = (PACKAGE, "true", "false", "null", "12", "00123", "1e3", "[1, 2]", '"quoted"', " spaces kept ", "", "plain", "NaN",
             "[" * 100_000)

    def test_the_defect_a_text_that_is_json_is_no_text(self):
        self.assertEqual(self.image(self.PACKAGE, {"type": "string"}), {"name": "x", "private": True})
        self.assertIs(self.image("true", {"type": "string"}), True)

    def test_a_string_is_the_exact_text(self):
        defs = {"$defs": {"Mode": {"enum": ["true", "false"]}, "Text": {"$ref": "#/$defs/a~1b"}, "a/b": {"type": "string"}}}
        for prop in ({"type": "string"}, {"type": ["string"]}, {"type": "string", "enum": ["true", "12"]},
                     {"enum": ["true", "false"]}, {"const": "12"}, {"anyOf": [{"type": "string"}, {"enum": ["12"]}]},
                     {"allOf": [{"type": "string"}, {"minLength": 1}]}, {"$ref": "#/$defs/Mode"}, {"$ref": "#/$defs/Text"}):
            for value in self.TEXTS:
                with self.subTest(prop=prop, value=value[:20]):
                    self.assertEqual(self.fixed(prop, value, **defs), value)

    def test_a_union_with_string_takes_another_type_it_names_and_else_the_text(self):
        for prop, value, expected in (
                ({"type": ["string", "null"]}, "null", None),
                ({"anyOf": [{"type": "string"}, {"type": "null"}]}, "null", None),
                ({"anyOf": [{"type": "string"}, {"type": "null"}]}, "true", "true"),
                ({"anyOf": [{"type": "string"}, {"type": "null"}]}, self.PACKAGE, self.PACKAGE),
                ({"type": ["string", "integer"]}, "12", 12),
                ({"type": ["string", "integer"]}, "1.5", "1.5"),
                ({"type": ["string", "number"]}, "12", 12),
                ({"type": ["string", "integer"]}, "true", "true"),
                ({"type": ["string", "boolean"]}, "true", True),
                ({"enum": ["auto", 1, None]}, "1", 1),
                ({"enum": ["auto", 1, None]}, "auto", "auto"),
                ({"oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}]}, '["a"]', ["a"]),
                ({"oneOf": [{"type": "string"}, {"type": "array"}]}, self.PACKAGE, self.PACKAGE),
                ({"type": ["string", "integer"]}, '"12"', '"12"')):
            with self.subTest(prop=prop, value=value):
                got = self.fixed(prop, value)
                self.assertEqual((got, type(got)), (expected, type(expected)))

    def test_where_no_string_is_named_the_images_reading_stays(self):
        loop = {"$defs": {"A": {"anyOf": [{"$ref": "#/$defs/A"}, {"type": "integer"}]}}}
        for prop in ({"type": "integer"}, {"type": "number"}, {"type": "boolean"}, {"type": "null"}, {"type": "object"},
                     {"type": "array", "items": {"type": "string"}}, {"type": ["integer", "null"]}, {"description": "any"}, {},
                     True, {"$ref": "#/$defs/A"}, {"$ref": "#/$defs/none"}, {"$ref": "#"}, {"type": 3}):
            for value in ("12", "1.5", "true", "null", '{"a": 1}', "[1]", '"quoted"', "plain"):
                with self.subTest(prop=prop, value=value):
                    self.assertEqual(self.fixed(prop, value, **loop), self.image(value))

    def test_with_no_schema_for_the_parameter_the_images_reading_stays(self):
        text = {"properties": {"content": {"type": "string"}}}
        for schema in (None, {}, {"type": "object", "properties": {}}, {"properties": None}, "x",
                       {"allOf": [text]}, {"$ref": "#/$defs/T", "$defs": {"T": text}}):    # its parameters behind another schema
            with self.subTest(schema=schema):
                self.assertEqual(self.read(self.new, schema, '{"a": 1}'), {"a": 1})
        self.assertEqual(self.read(self.new, text, "12", "elsewhere"), 12, "a tool the request does not name")

    def test_a_name_the_model_doubles_finds_its_schema(self):
        self.assertEqual(self.read(self.new, {"properties": {"content": {"type": "string"}}}, "12", "write.write"), "12")

    def test_a_second_start_finds_it_made_and_another_text_is_left_as_it_is(self):
        self.assertEqual(START.fix_detector(self.new), (self.new, "already"))
        for why, text in (("SGLang changed its reading", detector(decode=START.DECODE_OLD.replace("ValueError)", "TypeError)"))),
                          ("its call changed", detector(args=START.ARGS_OLD.replace("finditer(body)", "finditer(body, 0)"))),
                          ("half fixed", self.new.replace(START.TOOLS_NEW, START.TOOLS_OLD)),
                          ("a text twice", self.old + "\n\n" + START.DECODE_OLD)):
            with self.subTest(why):
                self.assertEqual(START.fix_detector(text), (text, "not as expected"))


class WhatItSays(unittest.TestCase):
    """Run as sglang-start.sh runs it, with the detector where the image's package keeps it: one line of the lane's journal,
    which never claims a fix not made, and 0 whatever happens."""

    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-muse-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        (self.t / "sglang/srt/function_call").mkdir(parents=True)
        (self.t / "sglang/__init__.py").write_text("")
        self.f = self.t / "sglang/srt/function_call/muse_glimmer_detector.py"

    def said(self):
        r = subprocess.run([sys.executable, "-B", "-S", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                           env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(self.t)})
        self.assertEqual((r.returncode, r.stdout.count("\n")), (0, 1), r.stdout + r.stderr)
        return r.stdout.rstrip("\n")

    def test_fixed_then_already(self):
        self.f.write_text(detector())
        self.assertEqual(self.said(), f"{SAID}: fixed ({self.f})")
        self.assertEqual(self.f.read_text(), START.fix_detector(detector())[0])
        self.assertEqual(self.said(), f"{SAID}: already ({self.f})")
        self.assertEqual([q.name for q in self.f.parent.iterdir()], [self.f.name])

    def test_a_fix_not_made_says_so_and_leaves_the_file(self):
        as_it_is = "the server starts as the image has it"
        self.assertEqual(self.said(), f"{NOT_MADE}: no Muse Glimmer tool-call detector where this image's sglang keeps it; "
                                      f"{as_it_is}")
        self.f.write_text("import json\n")
        self.assertEqual(self.said(), f"{NOT_MADE}: the Muse Glimmer tool-call detector does not read as expected ({self.f}); "
                                      f"{as_it_is}")
        self.assertEqual(self.f.read_text(), "import json\n")
        self.f.write_bytes(b"\xff")
        self.assertTrue(self.said().startswith(f"{NOT_MADE} (UnicodeDecodeError"))

    def test_a_write_cut_short_leaves_the_images_file_whole(self):
        """A disk full in the container's layer, the write stopped halfway: the server would not import a file cut in two."""
        self.f.write_text(detector())
        real = pathlib.Path.write_text

        def half_then_full(path, data, *args, **kwargs):
            real(path, data[:len(data) // 2], *args, **kwargs)
            raise OSError(28, "No space left on device")
        with unittest.mock.patch.object(START, "detector_file", lambda: self.f), \
                unittest.mock.patch.object(pathlib.Path, "write_text", half_then_full):
            line = START.fix()
        self.assertTrue(line.startswith(f"{NOT_MADE} (OSError"), line)
        self.assertEqual(self.f.read_text(), detector())
        self.assertEqual([q.name for q in self.f.parent.iterdir()], [self.f.name])


class TheUnitsThatMountIt(unittest.TestCase):
    PY = "source=__HOME__/.config/qwen38/sglang-start{}.py,target=/opt/alzeo/sglang-start.py,readonly \\\n"
    SH = ("  --mount type=bind,source=__HOME__/.config/qwen38/sglang-start.sh,"
          "target=/opt/nvidia/entrypoint.d/95-alzeo-sglang-start.sh,readonly \\\n")
    TEMPLATES = sorted((REPO / "systemd").glob("*.template"))

    def test_the_muse_unit_alone_mounts_it_where_sglang_start_sh_runs_it(self):
        named = [f.name for f in self.TEMPLATES if "/sglang-start-muse.py" in f.read_text()]
        self.assertEqual(named, ["qwen38-muse-glimmer.service.template"])
        text = (REPO / "systemd" / named[0]).read_text()
        self.assertIn("  --mount type=bind," + self.PY.format("-muse") + self.SH
                      + "  __IMAGE__ \\\n  python3 -m sglang.launch_server \\\n", text)
        self.assertNotIn("--entrypoint", text)

    def test_a_change_of_one_file_asks_no_other_lane_for_a_restart(self):
        """The cockpit and install.sh restart a lane, or ask for it, when a file its engine reads changed (engine-inputs.py):
        this one is an input of the Muse Glimmer lane alone, and sglang-start.py of the Qwen lanes alone."""
        t = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-muse-unit-"))
        self.addCleanup(shutil.rmtree, t, True)
        cfg = t / ".config/qwen38"
        cfg.mkdir(parents=True)
        for f in ("sglang-start.sh", "sglang-start.py", "sglang-start-muse.py"):
            shutil.copy(REPO / "lanes" / f, cfg / f)
        read = {}
        for template in self.TEMPLATES:
            if "/sglang-start.sh" in template.read_text():
                unit = t / template.name
                unit.write_text(template.read_text().replace("__HOME__", str(t)))
                files, _, _ = ENGINE_INPUTS.inputs(str(unit), str(cfg), str(t / "hf"), [])
                read[template.name] = {pathlib.Path(f).name for f in files if f.startswith(f"{cfg}/sglang-start")}
        self.assertEqual(read.pop("qwen38-muse-glimmer.service.template"), {"sglang-start.sh", "sglang-start-muse.py"})
        self.assertEqual(len(read), 5, sorted(read))
        for name, files in read.items():
            with self.subTest(name):
                self.assertEqual(files, {"sglang-start.sh", "sglang-start.py"})


if __name__ == "__main__":
    unittest.main()

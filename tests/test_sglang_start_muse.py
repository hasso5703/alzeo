#!/usr/bin/env python3
"""lanes/sglang-start-muse.py, the repository's four fixes to the code of the Muse Glimmer lane's image, and the unit that mounts
it where the Qwen SGLang lanes' units mount sglang-start.py (test_sglang_start.py has the part both run through).

An image reached the model without the two tokens it was trained to find around one (sgl-project/sglang#56401): on small and
wide pictures it read the end of a line of text twice.

A tool argument whose schema says string reached the client as an object, a number or a boolean when its text was JSON
(sgl-project/sglang#43017).

A conversation without an image began with two <|begin_of_text|>, the template's and the tokenizer's (sgl-project/sglang#49682).

A video was prepared whole, three copies of it in 32-bit numbers at once, then put whole on the GPU, twice: a five-minute one took
more memory than the lane's largest setting left the box.

These pin the fixes on texts built with the ones they replace, as the image's commit has them (the image's own files are
checked by running the fixes in it, the release's proof), what the journal says, and that a change of this file is no input of
a Qwen lane's engine."""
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
SAID_IMAGE = "sglang-start: an image is between <|image_start|> and <|image_end|> in the prompt"
NOT_MADE_IMAGE = "sglang-start: the image fix was NOT made"
SAID_BEGIN = "sglang-start: a conversation begins with one <|begin_of_text|>"
NOT_MADE_BEGIN = "sglang-start: the <|begin_of_text|> fix was NOT made"
SAID_VIDEO = "sglang-start: a video is prepared sixteen pictures at a time, and stays out of the GPU's memory"
NOT_MADE_VIDEO = "sglang-start: the video memory fix was NOT made"
FIRST, LAST, PATCH, BEGIN = 200080, 200081, 200092, 200000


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


def image_texts(**replaced):
    """The two files that write an image in the prompt, with the three texts the fix replaces, around the little they stand on.
    The first is the one that prepares a video."""
    old = {"span": START.SPAN_OLD, "tokens": START.TOKENS_OLD, "beside": START.BESIDE_OLD, "frames": START.FRAMES_OLD, **replaced}
    return ["import math\n\n\nclass Processor:\n    image_token = '<|patch|>'\n    do_rescale = do_normalize = True\n"
            "    rescale_factor, image_mean, image_std = 1 / 255, [0.5] * 3, [0.25] * 3\n    patch_size, temporal_patch_size = 14, 2\n\n"
            "    def replace_image_token(self, num_image_tokens):\n" + old["span"] +
            "\n    def preprocess_video(self, pil_frames, resized_h, resized_w):\n        pt = self.temporal_patch_size\n" + old["frames"] +
            "        return pixel_values_videos, [grid_t, grid_h, grid_w]\n",
            "class Base:\n    @staticmethod\n    def _expand_input_ids(original_ids, counts, placeholder_token_id):\n"
            "        rebuilt, left = [], iter(counts)\n        for t in original_ids:\n"
            "            rebuilt += [t] * next(left) if t == placeholder_token_id else [t]\n        return rebuilt\n\n\n"
            "class Multimodal(Base):\n    image_token_id = 200092\n\n" + old["tokens"]
            + "        tokenizer, prompt_ids, image_token_counts = base_output\n        input_ids, offsets, img_idx = [], [], 0\n"
            "        for tok in prompt_ids:\n            if tok == self.image_token_id and img_idx < len(image_token_counts):\n"
            "                n_toks = image_token_counts[img_idx]\n" + old["beside"] +
            "                offsets.append((start, start + n_toks - 1))\n                img_idx += 1\n"
            "            else:\n                input_ids.append(tok)\n        return input_ids, offsets\n"]


def video_texts(**replaced):
    """The three files a video goes through, with the texts the fix replaces, around the little they stand on: the first is one
    of the images' two."""
    old = {"host": START.HOST_OLD, "whole": START.WHOLE_OLD, **replaced}
    return [image_texts(**{k: v for k, v in replaced.items() if k == "frames"})[0],
            "def takes_from_the_box():\n    return {\n        \"Qwen3VLForConditionalGeneration\",\n" + old["host"],
            "class Model:\n    def get_image_feature(self, items):\n" + old["whole"] + "        return pixel_values\n\n"
            "    def get_video_feature(self, items):\n" + old["whole"] + "        return pixel_values\n"]


def chat_text(begin=START.BEGIN_OLD):
    """What SGLang's chat route gives the engine, with the text the fix replaces, around the little it stands on: the text of
    the prompt for a model that reads images, its tokens for one that does not, or when the text would lose some."""
    return ("class Chat:\n    _prompt_text_round_trip_is_lossy = False\n\n"
            "    def _engine_prompt(self, processed_messages, is_multimodal):\n" + begin +
            "        if is_multimodal and not (self._prompt_text_round_trip_is_lossy and not has_media):\n"
            "            return \"text\", processed_messages.prompt\n"
            "        return \"input_ids\", processed_messages.prompt_ids\n")


class Tokenizer:
    IDS = {"<|image_start|>": FIRST, "<|image_end|>": LAST}

    def convert_tokens_to_ids(self, t):
        return self.IDS[t] if isinstance(t, str) else [self.IDS[x] for x in t]


class AnImageBetweenItsTwoTokens(unittest.TestCase):
    """What the prompt holds of an image, on the image's own code and on the fixed one, in the three places SGLang writes it."""

    def setUp(self):
        self.old = image_texts()
        self.new, done = START.fix_images(self.old)
        self.assertEqual(done, "fixed")

    def classes(self, texts):
        ns = {}
        for t in texts:
            exec(compile(t, "muse_glimmer.py", "exec"), ns)
        m = ns["Multimodal"]()
        m._processor = types.SimpleNamespace(tokenizer=Tokenizer())
        return ns["Processor"](), m

    def test_the_defect_the_image_s_tokens_come_alone(self):
        processor, m = self.classes(self.old)
        self.assertEqual(processor.replace_image_token(3), "<|patch|>" * 3)
        self.assertEqual(m._expand_input_ids([7, PATCH, 8], [2], PATCH), [7, PATCH, PATCH, 8])

    def test_its_processor_writes_them_around_the_image(self):
        self.assertEqual(self.classes(self.new)[0].replace_image_token(3), "<|image_start|>" + "<|patch|>" * 3 + "<|image_end|>")

    def test_a_prompt_given_as_tokens_gets_them_around_each_image(self):
        expand = self.classes(self.new)[1]._expand_input_ids
        self.assertEqual(expand([7, PATCH, 8], [2], PATCH), [7, FIRST, PATCH, PATCH, LAST, 8])
        self.assertEqual(expand([PATCH, PATCH], [1, 3], PATCH), [FIRST, PATCH, LAST, FIRST, PATCH, PATCH, PATCH, LAST],
                         "two images side by side stay two")
        self.assertEqual(expand([1, 2], [], PATCH), [1, 2])
        for prompt, counts in (([7, PATCH], [1, 1]), ([PATCH, PATCH], [1]), ([7], [1])):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):   # SGLang takes its processor's tokens then
                expand(prompt, counts, PATCH)

    def test_an_image_beside_a_video_gets_them_and_its_place_is_the_image_s_alone(self):
        ids, offsets = self.classes(self.new)[1]._preprocess_video_and_build_output((Tokenizer(), [5, PATCH, 6, PATCH], [2, 1]))
        self.assertEqual(ids, [5, FIRST, PATCH, PATCH, LAST, 6, FIRST, PATCH, LAST])
        self.assertEqual(offsets, [(2, 3), (7, 7)])
        for a, b in offsets:
            self.assertEqual(set(ids[a:b + 1]), {PATCH})

    def test_the_two_files_together_or_neither(self):
        self.assertEqual(START.fix_images(self.new), (self.new, "already"))
        for why, texts in (("one file fixed, the other as it was", [self.new[0], self.old[1]]),
                           ("the other way round", [self.old[0], self.new[1]]),
                           ("SGLang changed its processor", image_texts(span="        return self.image_token * int(num_image_tokens)\n")),
                           ("a text twice", [self.old[0], self.old[1] + START.BESIDE_OLD]),
                           ("SGLang writes them itself", image_texts(span='        return "<|image_start|>" + self.image_token\n'))):
            with self.subTest(why):
                self.assertEqual(START.fix_images(texts), (texts, "not as expected"))


class OneBeginOfText(unittest.TestCase):
    """The tokens a conversation reaches the engine with, on the image's own code and on the fixed one: the engine puts a text
    through the tokenizer, which begins every text with <|begin_of_text|>, and takes tokens as they are."""
    WRITTEN = (BEGIN, 7, 8)     # the template's own tokens, which begin with the one it writes

    def read(self, text, *, vision=True, ids=WRITTEN, **media):
        ns = {}
        exec(compile(text, "serving_chat.py", "exec"), ns)
        chat = ns["Chat"]()
        chat.tokenizer_manager = types.SimpleNamespace(tokenizer=types.SimpleNamespace(bos_token_id=BEGIN))
        ids = list(ids) if isinstance(ids, tuple) else ids
        given = types.SimpleNamespace(prompt=ids, prompt_ids=ids, **{"image_data": None, "video_data": None, "audio_data": None, **media})
        kind, prompt = chat._engine_prompt(given, vision)
        return [BEGIN, *prompt] if kind == "text" else prompt

    def setUp(self):
        self.old = chat_text()
        self.new, done = START.fix_begin(self.old)
        self.assertEqual(done, "fixed")

    def test_the_defect_a_conversation_without_an_image_has_two(self):
        self.assertEqual(self.read(self.old), [BEGIN, BEGIN, 7, 8])

    def test_it_has_the_template_s_own_tokens(self):
        self.assertEqual(self.read(self.new), [BEGIN, 7, 8])
        self.assertEqual(self.read(self.new, image_data=[]), [BEGIN, 7, 8], "an empty list is no image")

    def test_where_there_is_an_image_a_video_or_a_sound_the_processor_gets_the_text_as_before(self):
        for media in ("image_data", "video_data", "audio_data"):    # it takes the second one out itself (base_processor.py)
            with self.subTest(media):
                self.assertEqual(self.read(self.new, **{media: ["x"]}), self.read(self.old, **{media: ["x"]}))

    def test_what_begins_otherwise_or_is_no_list_of_tokens_is_read_as_before(self):
        """A template that writes none (--chat-template) keeps the tokenizer's."""
        self.assertEqual(self.read(self.new, ids=(7, 8)), [BEGIN, 7, 8])
        for ids in ((7, 8), (), "text"):
            for vision in (True, False):
                with self.subTest(ids=ids, vision=vision):
                    self.assertEqual(self.read(self.new, ids=ids, vision=vision), self.read(self.old, ids=ids, vision=vision))

    def test_a_second_start_finds_it_made_and_another_text_is_left_as_it_is(self):
        self.assertEqual(START.fix_begin(self.new), (self.new, "already"))
        for why, text in (("SGLang changed its reading", chat_text(START.BEGIN_OLD.replace("video_data", "videos"))),
                          ("a text twice", self.old + self.old), ("an older fix of ours", self.new.replace("ids[:1]", "ids[0:1]"))):
            with self.subTest(why):
                self.assertEqual(START.fix_begin(text), (text, "not as expected"))


class Numbers:
    """A few of torch's and numpy's words on a list of pictures, each a number, and how many are held in 32 bits at once."""
    held = most = 0

    def __init__(self, values, wide=True):
        self.values, self.wide = list(values), wide
        Numbers.held += len(self.values) * wide
        Numbers.most = max(Numbers.most, Numbers.held)

    def __del__(self):
        Numbers.held -= len(self.values) * self.wide

    shape = property(lambda self: (len(self.values),))

    def permute(self, *_):
        return self
    view = permute

    def contiguous(self):
        return self

    def reshape(self, rows, _width):
        """The patches of each pair of pictures, a row a patch."""
        pairs = [tuple(self.values[i:i + 2]) for i in range(0, len(self.values), 2)]
        return Numbers([(pair, n) for pair in pairs for n in range(rows // len(pairs))], self.wide)

    def to(self, dtype):
        return Numbers([round(v, 3) for v in self.values] if dtype == "bf16" else self.values, dtype != "bf16")

    def __truediv__(self, by):
        return Numbers(v / by for v in self.values)

    def __mul__(self, by):
        return Numbers(v * by for v in self.values)

    def __sub__(self, less):
        return Numbers(v - less for v in self.values)

    def __setitem__(self, where, part):
        self.values[where] = part.values


class AVideoInParts(unittest.TestCase):
    """What a video's pictures become, on the image's own code and on the fixed one: the same numbers, with sixteen pictures in
    32 bits where the whole video was, given to the encoder from the box's memory and with no copy."""

    def prepare(self, text, pictures, **own):
        ns = {"np": types.SimpleNamespace(stack=lambda some, axis: list(some), asarray=lambda picture, dtype: picture, uint8="uint8"),
              "torch": types.SimpleNamespace(from_numpy=Numbers, float32="float32", bfloat16="bf16",
                                             empty=lambda shape, dtype: Numbers([None] * shape[0], False),
                                             tensor=lambda values, dtype: types.SimpleNamespace(view=lambda *_: values[0]))}
        exec(compile(text, "muse_glimmer_processing.py", "exec"), ns)
        Numbers.held = Numbers.most = 0
        processor = ns["Processor"]()
        vars(processor).update(own)
        patches, grid = processor.preprocess_video(list(pictures), 28, 42)
        return (patches.values, grid), Numbers.most

    def setUp(self):
        self.old = video_texts()
        self.new, done = START.fix_frames(self.old)
        self.assertEqual(done, "fixed")

    def test_the_encoder_takes_its_part_from_the_box_and_one_video_is_no_copy(self):
        def seen(texts, items):
            ns = {"torch": types.SimpleNamespace(cat=lambda features, dim: [x for f in features for x in f])}
            for t in texts[1:]:
                exec(compile(t, "sglang.py", "exec"), ns)
            features = [types.SimpleNamespace(feature=f) for f in items]
            return ("MuseGlimmerForConditionalGeneration" in ns["takes_from_the_box"](),
                    [getattr(ns["Model"](), f"get_{kind}_feature")(features) for kind in ("image", "video")])
        one, two = [1, 2], [3]
        self.assertEqual((seen(self.old, [one]), seen(self.old, [one, two])), ((False, [one] * 2), (False, [[1, 2, 3]] * 2)))
        self.assertEqual((seen(self.new, [one]), seen(self.new, [one, two])), ((True, [one] * 2), (True, [[1, 2, 3]] * 2)))
        self.assertTrue(all(x is one for x in seen(self.new, [one])[1]) and not any(x is one for x in seen(self.old, [one])[1]))

    def test_the_same_numbers_and_sixteen_pictures_held_wide(self):
        for n in (2, 14, 16, 18, 32, 600):
            for own in ({}, {"rescale_factor": 0.5}, {"do_rescale": False}, {"do_normalize": False}):
                with self.subTest(pictures=n, own=own):
                    before, whole = self.prepare(self.old[0], range(n), **own)
                    after, parts = self.prepare(self.new[0], range(n), **own)
                    self.assertEqual(after, before)
                    self.assertEqual((len(after[0]), after[1]), (n // 2 * 6, [n // 2, 2, 3]))
                    self.assertGreaterEqual(whole, n)
                    self.assertLessEqual(parts, 4 * 16)
        self.assertGreaterEqual(self.prepare(self.old[0], range(600))[1], 1200, "the defect: the whole video, twice at least")

    def test_beside_the_images_fix_in_the_same_file_whichever_comes_first(self):
        images, done = START.fix_images([self.new[0], image_texts()[1]])
        self.assertEqual(done, "fixed")
        self.assertEqual(START.fix_frames([START.fix_images(image_texts())[0][0], *self.old[1:]]), ([images[0], *self.new[1:]], "fixed"))
        self.assertEqual((START.fix_frames([images[0], *self.new[1:]])[1], START.fix_images(images)[1]), ("already", "already"))

    def test_the_three_files_together_or_none(self):
        self.assertEqual(START.fix_frames(self.new), (self.new, "already"))
        for why, texts in (("SGLang prepares a video another way", video_texts(frames=START.FRAMES_OLD.replace("float32", "float64"))),
                           ("SGLang has this model in its list", video_texts(host=START.HOST_OLD.replace("KimiK31", "MuseGlimmer"))),
                           ("SGLang copies nothing", video_texts(whole="        pixel_values = items\n")),
                           ("a text once more", [*self.old[:2], self.old[2] + START.WHOLE_OLD]),
                           ("one file fixed, not the others", [self.new[0], *self.old[1:]]),
                           ("the others and not it", [self.old[0], *self.new[1:]]),
                           ("an older fix of ours", [self.new[0].replace("8 * pt", "4 * pt"), *self.new[1:]])):
            with self.subTest(why):
                self.assertEqual(START.fix_frames(texts), (texts, "not as expected"))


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
    """Run as sglang-start.sh runs it, with the files where the image's package keeps them: one line of the lane's journal a
    fix, which never claims one not made, and 0 whatever happens."""

    def setUp(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="sglang-start-muse-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        (self.t / "sglang/srt/function_call").mkdir(parents=True)
        (self.t / "sglang/__init__.py").write_text("")
        self.f = self.t / "sglang/srt/function_call/muse_glimmer_detector.py"
        self.images = [self.t / "sglang/srt/configs/muse_glimmer_processing.py",
                       self.t / "sglang/srt/multimodal/processors/muse_glimmer.py"]
        self.video = [self.images[0], self.t / "sglang/srt/managers/mm_schedule.py", self.t / "sglang/srt/models/muse_glimmer.py"]
        self.chat = self.t / "sglang/srt/entrypoints/openai/serving_chat.py"
        for f in (*self.images, *self.video[1:], self.chat):
            f.parent.mkdir(parents=True)

    def said(self, line=0):
        r = subprocess.run([sys.executable, "-B", "-S", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                           env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(self.t)})
        self.assertEqual((r.returncode, r.stdout.count("\n")), (0, 4), r.stdout + r.stderr)
        return r.stdout.splitlines()[line]

    def test_fixed_then_already(self):
        self.f.write_text(detector())
        self.assertEqual(self.said(), f"{SAID}: fixed ({self.f})")
        self.assertEqual(self.f.read_text(), START.fix_detector(detector())[0])
        self.assertEqual(self.said(), f"{SAID}: already ({self.f})")
        self.assertEqual([q.name for q in self.f.parent.iterdir()], [self.f.name])

    def test_the_images_fixed_then_already_whatever_became_of_the_other_fix(self):
        for f, text in zip(self.images, image_texts()):
            f.write_text(text)
        self.assertEqual(self.said(1), f"{SAID_IMAGE}: fixed ({self.images[0]})")
        self.assertEqual([f.read_text() for f in self.images], START.fix_images(image_texts())[0])
        self.assertEqual(self.said(1), f"{SAID_IMAGE}: already ({self.images[0]})")
        self.assertEqual([[q.name for q in f.parent.iterdir()] for f in self.images], [[f.name] for f in self.images])

    def test_the_video_fixed_then_already_beside_the_images(self):
        for f, text in zip([*self.video, self.images[1]], [*video_texts(), image_texts()[1]]):
            f.write_text(text)
        self.assertEqual(self.said(3), f"{SAID_VIDEO}: fixed ({self.video[0]})")
        self.assertEqual([f.read_text() for f in self.video],
                         START.fix_frames([START.fix_images(image_texts())[0][0], *video_texts()[1:]])[0], "the first has both fixes")
        self.assertEqual([self.said(i) for i in (1, 3)], [f"{SAID_IMAGE}: already ({self.images[0]})", f"{SAID_VIDEO}: already ({self.video[0]})"])

    def test_the_video_fix_not_made_says_so_and_leaves_the_three_files(self):
        as_it_is = "the server starts as the image has it"
        texts = video_texts(whole="        pixel_values = items\n")
        for f, text in zip(self.video[:2], texts):
            f.write_text(text)
        self.assertEqual(self.said(3), f"{NOT_MADE_VIDEO}: no code a video goes through where this image's sglang keeps it; {as_it_is}")
        self.video[2].write_text(texts[2])
        self.assertEqual(self.said(3), f"{NOT_MADE_VIDEO}: the code a video goes through does not read as expected ({self.video[0]}); {as_it_is}")
        self.assertEqual([f.read_text() for f in self.video], texts)

    def test_the_begin_of_text_fixed_then_already_or_said_not_made(self):
        self.assertEqual(self.said(2), f"{NOT_MADE_BEGIN}: no chat route's prompt where this image's sglang keeps it; "
                                       "the server starts as the image has it")
        self.chat.write_text(chat_text())
        self.assertEqual(self.said(2), f"{SAID_BEGIN}: fixed ({self.chat})")
        self.assertEqual(self.chat.read_text(), START.fix_begin(chat_text())[0])
        self.assertEqual(self.said(2), f"{SAID_BEGIN}: already ({self.chat})")
        self.chat.write_text("x = 1\n")
        self.assertEqual(self.said(2), f"{NOT_MADE_BEGIN}: the chat route's prompt does not read as expected ({self.chat}); "
                                       "the server starts as the image has it")
        self.assertEqual(([q.name for q in self.chat.parent.iterdir()], self.chat.read_text()), ([self.chat.name], "x = 1\n"))

    def test_the_image_fix_not_made_says_so_and_leaves_both_files(self):
        as_it_is = "the server starts as the image has it"
        self.images[0].write_text(image_texts()[0])
        self.assertEqual(self.said(1), f"{NOT_MADE_IMAGE}: no Muse Glimmer image processor where this image's sglang keeps it; "
                                       f"{as_it_is}")
        self.images[1].write_text("x = 1\n")
        self.assertEqual(self.said(1), f"{NOT_MADE_IMAGE}: the Muse Glimmer image processor does not read as expected "
                                       f"({self.images[0]}); {as_it_is}")
        self.assertEqual([f.read_text() for f in self.images], [image_texts()[0], "x = 1\n"])

    def test_a_write_cut_short_on_the_second_file_leaves_both_whole(self):
        for f, text in zip(self.images, image_texts()):
            f.write_text(text)
        real, seen = pathlib.Path.write_text, []

        def second_full(path, data, *args, **kwargs):
            seen.append(path)
            if len(seen) == 2:
                real(path, data[:len(data) // 2], *args, **kwargs)
                raise OSError(28, "No space left on device")
            return real(path, data, *args, **kwargs)
        with unittest.mock.patch.object(START, "image_files", lambda: self.images), \
                unittest.mock.patch.object(pathlib.Path, "write_text", second_full):
            line = START.fix_vision()
        self.assertTrue(line.startswith(f"{NOT_MADE_IMAGE} (OSError"), line)
        self.assertEqual([f.read_text() for f in self.images], image_texts())
        self.assertEqual([[q.name for q in f.parent.iterdir()] for f in self.images], [[f.name] for f in self.images])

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

#!/usr/bin/env python3
"""sglang-start-muse.py : the repository's four fixes to the code of the Muse Glimmer lane's image, made in the container as it
starts, as sglang-start.py's are on the Qwen lanes: its unit mounts this file where theirs mount that one
(/opt/alzeo/sglang-start.py), and the same sglang-start.sh runs it. A file of its own, though the two make their fixes the
same way: engine-inputs.py counts the file each unit mounts, and a change here asks no Qwen lane for a restart. It says
what it did on four lines of the lane's journal, one a fix, and always ends with 0: a fix it cannot make leaves the server
to start as the image has it, the image's files whole (each written beside it, then put over it in one step).

1. An image between the two tokens the model was trained with. Its prompt has <|image_start|>, the image's tokens, then
<|image_end|>: Transformers' processor writes them so, and vLLM's. SGLang's wrote the image's tokens alone
(sgl-project/sglang#56401, open): on small and wide pictures the model read the end of a line of text twice. On the
reference box, 2026-12-25, a code of 7 letters read in pictures of six shapes, Meta Models' NVFP4: 46 of 72 right as the
image has it, 72 of 72 with the two tokens. SGLang expands an image in three places: its processor, the prompts it is
given as tokens, and the requests with a video.

2. A tool argument whose schema says string. The model writes strings and scalars as they are, and lists and objects in JSON
(its chat template tells it so), and SGLang's detector for it read every value as JSON when it could
(function_call/muse_glimmer_detector.py, _decode_value; sgl-project/sglang#43017): a package.json written to disk came
out as an object, the text true as a boolean, which a tool that asks for a string refuses. Now the parameter's schema
decides, in the detector's own file:
  - it names string alone (by its type, an enum's or a const's values, or a $ref to such a schema): the exact text, null,
    12 and {"a": 1} included;
  - a union that names string: the value the text decodes to when the schema names its type too (null in string or null,
    12 in string or integer), else the exact text;
  - no string named (a number, a boolean, a list, an object), or no schema for the parameter: as the image had it, decoded
    when it is JSON, else the text. A tool whose parameters are themselves a $ref or an allOf has none for any of them.

3. One <|begin_of_text|> before a conversation. The model's chat template writes it, and its tokenizer puts one before any
text: for a model that reads images, SGLang gave the template's text to the tokenizer again, and a conversation without an
image began with two (entrypoints/openai/serving_chat.py, _engine_prompt; sgl-project/sglang#49682, open, for the chat route),
where one with an image has one, and the model was trained with one. The first image of a conversation changed its first token
too, so that nothing the engine had read before it could come from its cache. The tokens the template gave are now taken as
they are, on the chat, Messages and Responses routes.

4. The memory a long video takes. SGLang prepared a video whole, three copies of it in 32-bit numbers at once
(configs/muse_glimmer_processing.py, preprocess_video), then put it whole on the GPU, twice (managers/mm_schedule.py,
models/muse_glimmer.py), for an encoder that takes it part by part. On the reference box (2026-12-25) one video of five minutes,
600 pictures read, took 20.1 GiB of the box's memory at once, more than the largest memory setting left free: the box would have
frozen. It is now prepared sixteen pictures at a time, the same numbers to the bit, and stays out of the GPU's memory but for the
part being encoded: 9.2 GiB.
"""
import importlib.util
import os
import sys
from pathlib import Path

# SGLang's detector for Muse Glimmer (commit 871b8b40, the lane's image): the three texts replaced, each there once
DECODE_OLD = """def _decode_value(raw: str):
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw
"""
DECODE_NEW = """# Alzeo's sglang-start-muse.py: a tool argument whose schema says string is the exact text the model wrote
_ALZEO_JSON = {str: {"string"}, bool: {"boolean"}, int: {"integer", "number"}, float: {"number"},
               type(None): {"null"}, list: {"array"}, dict: {"object"}}


def _alzeo_types(key, schema):
    # the JSON types a tool's schema names for this parameter; none when it has none for it, or cannot be read
    named, seen = set(), []
    try:
        todo = [schema["properties"][key]]
        while todo:
            s = todo.pop()
            if not isinstance(s, dict) or any(s is known for known in seen):
                continue
            seen.append(s)
            kind = s.get("type") or []
            named.update([kind] if isinstance(kind, str) else kind)
            for value in [*(s.get("enum") or []), *([s["const"]] if "const" in s else [])]:
                named |= _ALZEO_JSON[type(value)]
            for union in ("anyOf", "oneOf", "allOf"):
                todo += s.get(union) or []
            if str(s.get("$ref")).startswith("#/"):
                target = schema
                for part in s["$ref"][2:].split("/"):
                    target = target[part.replace("~1", "/").replace("~0", "~")]
                todo.append(target)
    except Exception:
        return set()
    return named


def _decode_value(raw: str, key: str, schema):
    named = _alzeo_types(key, schema)
    if named == {"string"}:
        return raw
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return raw
    if "string" in named and (isinstance(value, str) or not _ALZEO_JSON[type(value)] & named):
        return raw
    return value
"""
TOOLS_OLD = """        return {t.function.name for t in tools or [] if t.function and t.function.name}
"""
TOOLS_NEW = """        self._alzeo_schemas = {
            t.function.name: t.function.parameters for t in tools or [] if t.function
        }
""" + TOOLS_OLD
ARGS_OLD = """            args = {
                pm.group("key"): _decode_value(pm.group("value"))
                for pm in _PARAM_RE.finditer(body)
            }
"""
ARGS_NEW = """            schema = self._alzeo_schemas.get(
                _normalize_name(self._open_invoke, registered)
            )
            args = {
                pm.group("key"): _decode_value(pm.group("value"), pm.group("key"), schema)
                for pm in _PARAM_RE.finditer(body)
            }
"""
CHANGES = ((DECODE_OLD, DECODE_NEW), (TOOLS_OLD, TOOLS_NEW), (ARGS_OLD, ARGS_NEW))

# SGLang's two files that write an image in the prompt (the same commit): the texts replaced, each there once
MARK = "Alzeo's sglang-start-muse.py: an image between the two tokens the model was trained with"
SPAN_OLD = """        return self.image_token * num_image_tokens
"""
SPAN_NEW = f"""        # {MARK}
        return "<|image_start|>" + self.image_token * num_image_tokens + "<|image_end|>"
"""
TOKENS_OLD = """    def _preprocess_video_and_build_output(self, base_output):
"""
TOKENS_NEW = f"""    def _expand_input_ids(self, original_ids, counts, placeholder_token_id):
        # {MARK}
        first, last = self._processor.tokenizer.convert_tokens_to_ids(
            ["<|image_start|>", "<|image_end|>"]
        )
        if sum(t == placeholder_token_id for t in original_ids) != len(counts):
            raise ValueError(
                f"the prompt does not name as many images as it carries ({{len(counts)}})"
            )
        rebuilt, left = [], iter(counts)
        for t in original_ids:
            rebuilt += [first, *([t] * next(left)), last] if t == placeholder_token_id else [t]
        return rebuilt

""" + TOKENS_OLD
BESIDE_OLD = """                start = len(input_ids)
                input_ids.extend([self.image_token_id] * n_toks)
"""
BESIDE_NEW = """                input_ids.append(tokenizer.convert_tokens_to_ids("<|image_start|>"))
                start = len(input_ids)
                input_ids.extend([self.image_token_id] * n_toks)
                input_ids.append(tokenizer.convert_tokens_to_ids("<|image_end|>"))
"""
IMAGE_FILES = ((("configs", "muse_glimmer_processing.py"), ((SPAN_OLD, SPAN_NEW),)),
               (("multimodal", "processors", "muse_glimmer.py"), ((TOKENS_OLD, TOKENS_NEW), (BESIDE_OLD, BESIDE_NEW))))


# What SGLang's chat and Responses routes give the engine (the same commit): where it knows whether there is an image, once
BEGIN_MARK = "Alzeo's sglang-start-muse.py: one <|begin_of_text|>, the one the chat template wrote"
BEGIN_OLD = """        has_media = (
            processed_messages.image_data
            or processed_messages.video_data
            or processed_messages.audio_data
        )
"""
BEGIN_NEW = BEGIN_OLD + f"""        # {BEGIN_MARK}
        ids = processed_messages.prompt_ids
        if (
            is_multimodal
            and not has_media
            and isinstance(ids, list)
            and ids[:1] == [self.tokenizer_manager.tokenizer.bos_token_id]
        ):
            return "input_ids", ids
"""


# How SGLang makes a video's pictures into the numbers its encoder reads (the same commit), the whole of it at once
FRAMES_MARK = "Alzeo's sglang-start-muse.py: sixteen pictures at a time, not the whole video"
FRAMES_OLD = """        frames_np = np.stack([np.asarray(f, dtype=np.uint8) for f in pil_frames], axis=0)
        tensor = torch.from_numpy(frames_np).permute(0, 3, 1, 2).to(torch.float32)
        if self.do_rescale:
            if math.isclose(self.rescale_factor, 1.0 / 255.0, rel_tol=1e-7):
                tensor = tensor / 255.0
            else:
                tensor = tensor * self.rescale_factor
        if self.do_normalize:
            mean = torch.tensor(self.image_mean, dtype=torch.float32).view(1, 3, 1, 1)
            std = torch.tensor(self.image_std, dtype=torch.float32).view(1, 3, 1, 1)
            tensor = (tensor - mean) / std
        tensor = tensor.to(torch.bfloat16)

        grid_t = tensor.shape[0] // pt
        grid_h = resized_h // self.patch_size
        grid_w = resized_w // self.patch_size
        p = self.patch_size
        patches = tensor.view(grid_t, pt, 3, grid_h, p, grid_w, p)
        patches = patches.permute(0, 3, 5, 1, 2, 4, 6).contiguous()
        pixel_values_videos = patches.reshape(grid_t * grid_h * grid_w, pt * 3 * p * p)
"""
FRAMES_NEW = f"""        # {FRAMES_MARK}
        whole, groups = None, len(pil_frames) // pt
        for first in range(0, len(pil_frames), 8 * pt):
            some = pil_frames[first : first + 8 * pt]
            pil_frames[first : first + 8 * pt] = [None] * len(some)
""" + "".join("    " + line if line.strip() else line for line in FRAMES_OLD.splitlines(True)).replace("for f in pil_frames]", "for f in some]") + """\
            if whole is None:
                whole = torch.empty((groups * grid_h * grid_w, pt * 3 * p * p), dtype=torch.bfloat16)
            at = first // pt * grid_h * grid_w
            whole[at : at + pixel_values_videos.shape[0]] = pixel_values_videos
        grid_t, pixel_values_videos = groups, whole
"""


# The models whose encoder takes its pictures from the box's memory itself, part by part: this one does (its _forward_chunk), and
# was not in the list
HOST_MARK = "Alzeo's sglang-start-muse.py: this one too"
HOST_OLD = """        "KimiK31ForConditionalGeneration",
    }
"""
HOST_NEW = f"""        "KimiK31ForConditionalGeneration",
        "MuseGlimmerForConditionalGeneration",  # {HOST_MARK}
    }}
"""
# and the copy its pictures and its videos were given to the encoder in, even one alone
WHOLE_MARK = "Alzeo's sglang-start-muse.py: one alone is no copy"
WHOLE_OLD = """        pixel_values = torch.cat([item.feature for item in items], dim=0)
"""
WHOLE_NEW = f"""        # {WHOLE_MARK}
        pixel_values = items[0].feature if len(items) == 1 else torch.cat([item.feature for item in items], dim=0)
"""
# each file, the text replaced, how many times it is there, the new one and the words that say it is ours
VIDEO_FILES = ((("configs", "muse_glimmer_processing.py"), FRAMES_OLD, 1, FRAMES_NEW, FRAMES_MARK),
               (("managers", "mm_schedule.py"), HOST_OLD, 1, HOST_NEW, HOST_MARK),
               (("models", "muse_glimmer.py"), WHOLE_OLD, 2, WHOLE_NEW, WHOLE_MARK))


def fix_frames(texts):
    """(the three files' texts, what was done), as fix_images: the three together, or none."""
    every = list(zip(texts, VIDEO_FILES))
    if all(text.count(new) == n and old not in text.replace(new, "") for text, (_, old, n, new, _) in every):
        return list(texts), "already"
    if any(text.count(old) != n or mark in text for text, (_, old, n, _, mark) in every):
        return list(texts), "not as expected"
    return [text.replace(old, new) for text, (_, old, _, new, _) in every], "fixed"


def fix_begin(text: str):
    """(the text, what was done), as fix_detector."""
    if text.count(BEGIN_NEW) == 1:
        return text, "already"
    if text.count(BEGIN_OLD) != 1 or BEGIN_MARK in text:
        return text, "not as expected"
    return text.replace(BEGIN_OLD, BEGIN_NEW), "fixed"


def fix_detector(text: str):
    """(the text, what was done): "fixed", "already" (this fix is in it), or "not as expected" (left as it is)."""
    if all(text.count(new) == 1 for _, new in CHANGES) and DECODE_OLD not in text and ARGS_OLD not in text:
        return text, "already"
    if any(text.count(old) != 1 for old, _ in CHANGES) or "_alzeo_" in text:
        return text, "not as expected"
    for old, new in CHANGES:
        text = text.replace(old, new)
    return text, "fixed"


def fix_images(texts):
    """(the two files' texts, what was done), as fix_detector: the two together, or neither."""
    texts = list(texts)
    pairs = [(i, old, new) for i, (_, changes) in enumerate(IMAGE_FILES) for old, new in changes]
    if all(texts[i].count(new) == 1 and texts[i].replace(new, "").count(old) == 0 for i, old, new in pairs):
        return texts, "already"
    if any(texts[i].count(old) != 1 for i, old, _ in pairs) or any(MARK in t or "<|image_start|>" in t for t in texts):
        return texts, "not as expected"
    for i, old, new in pairs:
        texts[i] = texts[i].replace(old, new)
    return texts, "fixed"


def sglang_file(*parts):
    """A file of the image's own sglang, found where the package is, without importing it; None if there is none."""
    spec = importlib.util.find_spec("sglang")
    if spec is None or not spec.origin:
        return None
    f = Path(spec.origin).parent.joinpath("srt", *parts)
    return f if f.is_file() else None


def detector_file():
    return sglang_file("function_call", "muse_glimmer_detector.py")


def chat_file():
    return sglang_file("entrypoints", "openai", "serving_chat.py")


def image_files():
    return [sglang_file(*parts) for parts, _ in IMAGE_FILES]


def video_files():
    return [sglang_file(*parts) for parts, *_ in VIDEO_FILES]


def fix() -> str:
    return make("the string argument fix", "the Muse Glimmer tool-call detector", lambda: [detector_file()],
                lambda texts: (lambda text, done: ([text], done))(*fix_detector(texts[0])),
                "a tool argument whose schema says string is the text the model wrote")


def fix_vision() -> str:
    return make("the image fix", "the Muse Glimmer image processor", image_files, fix_images,
                "an image is between <|image_start|> and <|image_end|> in the prompt")


def fix_conversation() -> str:
    return make("the <|begin_of_text|> fix", "the chat route's prompt", lambda: [chat_file()],
                lambda texts: (lambda text, done: ([text], done))(*fix_begin(texts[0])),
                "a conversation begins with one <|begin_of_text|>")


def fix_video() -> str:
    return make("the video memory fix", "the code a video goes through", video_files, fix_frames,
                "a video is prepared sixteen pictures at a time, and stays out of the GPU's memory")


def make(name, what, find, change, says) -> str:
    """Makes one fix in this container's own sglang, in all its files or in none, and says what it did; never raises."""
    not_made, as_it_is = f"sglang-start: {name} was NOT made", "the server starts as the image has it"
    try:
        files = find()
        if None in files:
            return f"{not_made}: no {what.removeprefix('the ')} where this image's sglang keeps it; {as_it_is}"
        texts, done = change([f.read_text(encoding="utf-8") for f in files])
        if done == "not as expected":
            return f"{not_made}: {what} does not read as expected ({files[0]}); {as_it_is}"
        if done == "fixed":
            # beside them, then over them in one step each: a write cut short (a disk full in the container's layer) leaves
            # the image's files whole, where a file cut in two would keep the server from importing it
            beside = [f.with_name(f.name + ".alzeo-new") for f in files]
            try:
                for new, text in zip(beside, texts):
                    new.write_text(text, encoding="utf-8")
                for new, f in zip(beside, files):
                    os.replace(new, f)
            finally:
                for new in beside:
                    new.unlink(missing_ok=True)
        return f"sglang-start: {says}: {done} ({files[0]})"
    except Exception as e:      # never the reason a lane does not start
        return f"{not_made} ({type(e).__name__}: {e}); {as_it_is}"


if __name__ == "__main__":
    print(fix(), fix_vision(), fix_conversation(), fix_video(), sep="\n", flush=True)
    sys.exit(0)

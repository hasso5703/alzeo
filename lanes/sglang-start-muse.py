#!/usr/bin/env python3
"""sglang-start-muse.py : the repository's fix to the code of the Muse Glimmer lane's image, made in the container as it
starts, as sglang-start.py's is on the Qwen lanes: its unit mounts this file where theirs mount that one
(/opt/alzeo/sglang-start.py), and the same sglang-start.sh runs it. A file of its own, though the two make their fix the
same way: engine-inputs.py counts the file each unit mounts, and a change here asks no Qwen lane for a restart. It says
what it did on one line of the lane's journal, and always ends with 0: a fix it cannot make leaves the server to start as
the image has it, the image's file whole (written beside it, then put over it in one step).

A tool argument whose schema says string. The model writes strings and scalars as they are, and lists and objects in JSON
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


def fix_detector(text: str):
    """(the text, what was done): "fixed", "already" (this fix is in it), or "not as expected" (left as it is)."""
    if all(text.count(new) == 1 for _, new in CHANGES) and DECODE_OLD not in text and ARGS_OLD not in text:
        return text, "already"
    if any(text.count(old) != 1 for old, _ in CHANGES) or "_alzeo_" in text:
        return text, "not as expected"
    for old, new in CHANGES:
        text = text.replace(old, new)
    return text, "fixed"


def detector_file():
    """The image's detector, found where its sglang package is, without importing it; None if there is none."""
    spec = importlib.util.find_spec("sglang")
    if spec is None or not spec.origin:
        return None
    f = Path(spec.origin).parent / "srt" / "function_call" / "muse_glimmer_detector.py"
    return f if f.is_file() else None


def fix() -> str:
    """Makes the fix in this container's own sglang, and says what it did; never raises."""
    not_made = "sglang-start: the string argument fix was NOT made"
    as_it_is = "the server starts as the image has it"
    try:
        f = detector_file()
        if f is None:
            return f"{not_made}: no Muse Glimmer tool-call detector where this image's sglang keeps it; {as_it_is}"
        text, done = fix_detector(f.read_text(encoding="utf-8"))
        if done == "not as expected":
            return f"{not_made}: the Muse Glimmer tool-call detector does not read as expected ({f}); {as_it_is}"
        if done == "fixed":
            # beside it, then over it in one step: a write cut short (a disk full in the container's layer) leaves the
            # image's file whole, where a file cut in two would keep the server from importing it
            new = f.with_name(f.name + ".alzeo-new")
            try:
                new.write_text(text, encoding="utf-8")
                os.replace(new, f)
            finally:
                new.unlink(missing_ok=True)
        return f"sglang-start: a tool argument whose schema says string is the text the model wrote: {done} ({f})"
    except Exception as e:      # never the reason a lane does not start
        return f"{not_made} ({type(e).__name__}: {e}); {as_it_is}"


if __name__ == "__main__":
    print(fix(), flush=True)
    sys.exit(0)

#!/usr/bin/env python3
"""sglang-start.py : the repository's fixes to an SGLang image's own code, made in the container as it starts, each one
checked against the text it replaces. Run by sglang-start.sh, which the image's own entrypoint sources before it runs
the server (NVIDIA's nvidia_entrypoint.sh sources each /opt/nvidia/entrypoint.d/*.sh, then execs the command), as the
Qwen SGLang lanes' units mount it there, and this file at /opt/alzeo, alone in its folder. Run as the server is (python3
with no -I), so that it finds the sglang the server will import. It says what it did on one line of the lane's journal,
and always ends with 0: a fix it cannot make leaves the server to start as the image has it, the image's file whole
(written beside it, then put over it in one step).

The literal text "<image>" in a conversation. The Qwen-VL processor counts it as an image placeholder in any prompt (the
"legacy sglang <image> sentinel" its pattern matches since sgl-project/sglang#39278), so a conversation that ever
carried that text (a web page an agent fetched, whose pictures read "<image>"; code that builds a vision prompt) got
HTTP 400 at its next real image, "Prompt has 2 image placeholders but 1 image inputs were provided"
(sgl-project/sglang#43979). Its pattern is the native placeholder alone again; /generate's "<image>" shorthand is still
read, in a prompt given as text that comes with images and has no native image placeholder, where it becomes the native
one before anything counts (a prompt that mixes a native placeholder with the shorthand counts the native ones alone).
The token-space processor's own copy of the pattern (multimodal/token_space_mm_process, off unless
--enable-token-space-processor, which no unit of this repository passes, a test holds that) is left as it is.
"""
import importlib.util
import os
import sys
from pathlib import Path

PATTERN_OLD = 'r"<\\|vision_start\\|>(?:<\\|image_pad\\|>)+<\\|vision_end\\|>|<image>"'
PATTERN_NEW = 'r"<\\|vision_start\\|>(?:<\\|image_pad\\|>)+<\\|vision_end\\|>"'
ENTRY = """    async def process_mm_data_async(
        self,
        image_data: List[Union[str, bytes]],
        input_text,
        request_obj,
        *args,
        **kwargs,
    ):
"""
SHORTHAND = """        # Alzeo's sglang-start.py: "<image>" is /generate's shorthand for an image only in a prompt given
        # as text that comes with images and has no native image placeholder; anywhere else it is text
        if (image_data and isinstance(input_text, str) and "<image>" in input_text
                and "<|image_pad|>" not in input_text):
            input_text = input_text.replace("<image>", self.mm_tokens.image_token)
"""


def fix_qwen_vl(text: str):
    """(the text, what was done): "fixed", "already" (this fix is in it), or "not as expected" (left as it is)."""
    if PATTERN_OLD not in text and text.count(PATTERN_NEW) == 1 and text.count(ENTRY + SHORTHAND) == 1:
        return text, "already"
    if text.count(PATTERN_OLD) != 1 or text.count(ENTRY) != 1 or SHORTHAND in text:
        return text, "not as expected"
    return text.replace(PATTERN_OLD, PATTERN_NEW).replace(ENTRY, ENTRY + SHORTHAND), "fixed"


def qwen_vl_file():
    """The image's Qwen-VL processor, found where its sglang package is, without importing it; None if there is none."""
    spec = importlib.util.find_spec("sglang")
    if spec is None or not spec.origin:
        return None
    f = Path(spec.origin).parent / "srt" / "multimodal" / "processors" / "qwen_vl.py"
    return f if f.is_file() else None


def fix() -> str:
    """Makes the fix in this container's own sglang, and says what it did; never raises."""
    try:
        f = qwen_vl_file()
        if f is None:
            return ("sglang-start: the <image> fix was NOT made: no Qwen-VL processor where this image's sglang "
                    "keeps it; the server starts as the image has it")
        text, done = fix_qwen_vl(f.read_text(encoding="utf-8"))
        if done == "not as expected":
            return (f"sglang-start: the <image> fix was NOT made: the Qwen-VL processor does not read as expected "
                    f"({f}); the server starts as the image has it")
        if done == "fixed":
            # beside it, then over it in one step: a write cut short (a disk full in the container's layer) leaves the
            # image's file whole, where a file cut in two would keep the server from importing it
            new = f.with_name(f.name + ".alzeo-new")
            try:
                new.write_text(text, encoding="utf-8")
                os.replace(new, f)
            finally:
                new.unlink(missing_ok=True)
        return f"sglang-start: the literal <image> is text, not an image placeholder: {done} ({f})"
    except Exception as e:      # never the reason a lane does not start
        return (f"sglang-start: the <image> fix was NOT made ({type(e).__name__}: {e}); "
                "the server starts as the image has it")


if __name__ == "__main__":
    print(fix(), flush=True)
    sys.exit(0)

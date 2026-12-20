#!/usr/bin/env python3
"""The Mistral 5 Nano lane's opencode provider, in one place.

install.sh's generator writes it into the opencode config once the lane is installed, and
switch-model.sh adds it to a config written before that, so both take it from here and the two
cannot drift.

Usage: oc-mistral-5-nano.py <base_url> <api-key file> <ctx> <out> <name>
prints {"provider": {"mistral-5-nano": ...}}, the shape oc-merge-limits.py --add-providers reads.
       oc-mistral-5-nano.py --limits <ctx> <out>
prints "<context> <input> <output>", the limit block alone, for oc-merge-limits.py <file> mistral-5-nano
mistral-5-nano <context> <output> --input <input> on a config that has the provider already.

<ctx> <out> is the lane's pair (oc-limits.sh mistral-5-nano), the limits opencode 1.x gets, for the
window its clients are given (WINDOW). With OC_MAJOR=2 in the environment (install.sh and switch-model.sh
export the OpenCode the box serves), the limits are OpenCode 2's: the window less 1 % in limit.context
and the compaction's in limit.input (oc-fit-limits.py, v2_context and v2_input, which say why).
"""
import importlib.util
import json
import os
import sys

# The fork reads a chat request's reasoning effort at its top (entrypoints/openai/chat_completion/protocol.py) and hands
# chat_template_kwargs to tekken's apply_chat_template as it came (renderers/mistral.py, params.py's
# get_apply_chat_template_kwargs), which refuses a keyword it does not know: where opencode's variants put the level on
# every lane of this box is a 400 here, so the proxy moves it to the top (keepalive-proxy.py, mistral_nano_effort) as it
# does on ds4-dfm-rs (ds4_effort). What the model's tekken.json settings allow is low, high and max alone, and
# mistral_common refuses the rest (protocol/instruct/validator.py): the reasoning cannot be switched off (the recipe says
# so, "Reasoning cannot be switched off", and its checks.py expects a 400 for none). Three variants, the model's default
# first as a picker lists it, the recipe's own measurements at low beside it.
LEVELS = ("high", "low", "max")
# The lane's window, 524,288 tokens, half the checkpoint's 1,048,576: twelve agents of it each fit the KV pool at the
# share the unit starts the engine with, the whole checkpoint's window would not (install-mistral-5-nano.sh,
# MISTRAL_5_NANO_MAXLEN, which says why). Its clients are given this window, not the checkpoint's.
WINDOW = 524_288


def _module(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def limits(ctx, out, major):
    """The limit block for the OpenCode the box serves: the pair on 1.x; on 2, the window less 1 % in limit.context
    and in limit.input the largest whose compaction point leaves the whole answer within 0.99 of it, as the Qwen4
    35B-A3B lane's (oc-fit-limits.py, v2_limits), for the window its clients are given rather than the engine's."""
    if major != "2":
        return {"context": ctx, "input": ctx, "output": out}
    fit = _module("oc_fit_limits", "oc-fit-limits.py")
    context = fit.v2_context(WINDOW)
    return {"context": context, "input": fit.v2_input(context, out), "output": out}


def provider(base_url, key_file, ctx, out, name, major=None):
    """The provider block. Text only: nothing the recipe or the model card shows says the model reads
    images, so opencode is told not to attach one."""
    major = major if major is not None else os.environ.get("OC_MAJOR", "1")
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Mistral 5 Nano (DGX Spark)",
        "options": {"baseURL": base_url, "apiKey": f"{{file:{key_file}}}"},
        "models": {"mistral-5-nano": {
            "name": name,
            "limit": limits(ctx, out, major),
            "variants": {lvl: {"chat_template_kwargs": {"reasoning_effort": lvl}} for lvl in LEVELS},
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
        }},
    }


def _counts(*args):
    try:
        got = [int(a) for a in args]
    except ValueError:
        print("ctx and out are token counts", file=sys.stderr)
        sys.exit(2)
    if any(v <= 0 for v in got):
        print("ctx and out are token counts", file=sys.stderr)
        sys.exit(2)
    return got


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--limits":
        ctx, out = _counts(*sys.argv[2:4])
        lim = limits(ctx, out, os.environ.get("OC_MAJOR", "1"))
        print(lim["context"], lim["input"], lim["output"])
        return
    if len(sys.argv) != 6:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(2)
    base_url, key_file, ctx, out, name = sys.argv[1:6]
    ctx, out = _counts(ctx, out)
    print(json.dumps({"provider": {"mistral-5-nano": provider(base_url, key_file, ctx, out, name)}}, indent=2))


if __name__ == "__main__":
    main()

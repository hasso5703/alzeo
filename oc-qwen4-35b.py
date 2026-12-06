#!/usr/bin/env python3
"""The Qwen4 35B-A3B lane's opencode provider, in one place.

install.sh's generator writes it into the opencode config once the lane is installed, and
switch-model.sh adds it to a config written before that, so both take it from here and the two
cannot drift.

Usage: oc-qwen4-35b.py <base_url> <api-key file> <ctx> <out> <name>
prints {"provider": {"qwen4-35b": ...}}, the shape oc-merge-limits.py --add-providers reads.
       oc-qwen4-35b.py --limits <ctx> <out>
prints "<context> <input> <output>", the limit block alone, for oc-merge-limits.py <file> qwen4-35b qwen4-35b-a3b
<context> <output> --input <input> on a config that has the provider already.

<ctx> <out> is the lane's pair (oc-limits.sh qwen4-35b), the limits opencode 1.x gets. With OC_MAJOR=2 in the
environment (install.sh and switch-model.sh export the OpenCode the box serves), the limits are OpenCode 2's: the
engine's window in limit.context and the compaction's in limit.input, from oc-fit-limits.py (v2_limits, which says why).
"""
import importlib.util
import json
import os
import sys

# Qwen's tokenizer for Qwen4 (its encoding_qwen4.py, served as published, read at the pinned revision on 2026-12-04)
# takes reasoning_effort xhigh, high, low or off and refuses any other (medium among them); with none given it reasons at
# high. Four variants, each one of its levels by its name, in chat_template_kwargs as on the Inkling 2 Mini lane: high,
# the default, first as a picker lists it, then the others from the lowest. The proxy maps the levels other clients send
# onto these four (keepalive-proxy.py, qwen4_effort), and turns enable_thinking off with off, as the tokenizer asks.
LEVELS = ("high", "off", "low", "xhigh")


def limits(ctx, out, major):
    """The limit block for the OpenCode the box serves."""
    if major != "2":
        return {"context": ctx, "input": ctx, "output": out}
    spec = importlib.util.spec_from_file_location(
        "oc_fit_limits", os.path.join(os.path.dirname(os.path.abspath(__file__)), "oc-fit-limits.py"))
    fit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fit)
    return fit.v2_limits("qwen4-35b-a3b", ctx, out)


def provider(base_url, key_file, ctx, out, name, major=None):
    """The provider block. The model reads images (its vision tower, which Qwen's processor and SGLang serve), so
    opencode may attach one."""
    major = major if major is not None else os.environ.get("OC_MAJOR", "1")
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Qwen4 35B-A3B (DGX Spark)",
        "options": {"baseURL": base_url, "apiKey": f"{{file:{key_file}}}"},
        "models": {"qwen4-35b-a3b": {
            "name": name,
            "limit": limits(ctx, out, major),
            "variants": {lvl: {"chat_template_kwargs": {"reasoning_effort": lvl}} for lvl in LEVELS},
            "attachment": True,
            "modalities": {"input": ["text", "image"], "output": ["text"]},
        }},
    }


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--limits":
        try:
            lim = limits(int(sys.argv[2]), int(sys.argv[3]), os.environ.get("OC_MAJOR", "1"))
        except ValueError:
            print("ctx and out are token counts", file=sys.stderr)
            sys.exit(2)
        print(lim["context"], lim["input"], lim["output"])
        return
    if len(sys.argv) != 6:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(2)
    base_url, key_file, ctx, out, name = sys.argv[1:6]
    try:
        ctx, out = int(ctx), int(out)
    except ValueError:
        print("ctx and out are token counts", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"provider": {"qwen4-35b": provider(base_url, key_file, ctx, out, name)}}, indent=2))


if __name__ == "__main__":
    main()

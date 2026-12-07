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
       oc-qwen4-35b.py --kept <ctx> <out> <config>...
prints "<context> <input> <output> <prompt>", the limit block an earlier fit to the pool left in every one of these
configs (OpenCode 2 only), and the prompt its compaction is sized from (oc-fit-limits.py, safe_prompt), or nothing:
install.sh keeps that block instead of writing the bounds over it.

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
    return _module("oc_fit_limits", "oc-fit-limits.py").v2_limits("qwen4-35b-a3b", ctx, out)


def _module(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), file))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def kept(paths, ctx, out, major):
    """The limit block an earlier fit to this box's pool left (the cockpit's automatic fit, its Settings button,
    oc-fit-limits.py), to keep at an update: on OpenCode 2, the same v2 block in every one of these configs, under the
    bounds limits() gives and not the bounds themselves; else None, and the bounds go to all of them. install.sh wrote
    the bounds over a fit at every update, and the fit then lowered them again (code review of v1.63.0); a fit kept in
    one config alone left the other at the bounds (that of v1.63.1). The 27B's fitted() keeps its pair the same way."""
    if major != "2" or not paths:
        return None
    bound = limits(ctx, out, major)
    ocm = _module("oc_merge_limits", "oc-merge-limits.py")
    seen = set()
    for path in paths:
        try:
            lim = ocm.load(ocm.read(path))["provider"]["qwen4-35b"]["models"]["qwen4-35b-a3b"]["limit"]
            seen.add((lim["context"], lim["input"], lim["output"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None
    if len(seen) != 1:
        return None
    c, i, o = seen.pop()
    if not all(type(v) is int for v in (c, i, o)):
        return None
    if not (0 < i < c <= bound["context"] and i <= bound["input"] and 0 < o <= bound["output"]):
        return None
    if (c, i, o) == (bound["context"], bound["input"], bound["output"]):
        return None
    # whole in itself, as a fit writes it: the compaction point and the whole answer within the 0.99 of limit.context that
    # opencode 2 bounds a request by (v2_fit). A block written by hand, or by an older formula, that cuts its answers was
    # kept by every update where the bounds replaced it before (code review of v1.63.3)
    fit = _module("oc_fit_limits", "oc-fit-limits.py")
    if fit.v2_ceiling(c, i) + o > int(c * (1 - fit.V2_HEADROOM)) or fit.safe_prompt(c, i, o) <= 0:
        return None
    return {"context": c, "input": i, "output": o}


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
    if len(sys.argv) >= 5 and sys.argv[1] == "--kept":
        try:
            got = kept(sys.argv[4:], int(sys.argv[2]), int(sys.argv[3]), os.environ.get("OC_MAJOR", "1"))
        except ValueError:
            print("ctx and out are token counts", file=sys.stderr)
            sys.exit(2)
        if got:
            fit = _module("oc_fit_limits", "oc-fit-limits.py")
            print(got["context"], got["input"], got["output"], fit.safe_prompt(got["context"], got["input"], got["output"]))
        return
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

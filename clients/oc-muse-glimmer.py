#!/usr/bin/env python3
"""The Muse Glimmer 1.5 30B lane's opencode provider, in one place: install.sh's generator and switch-model.sh both take
it from here.

Usage: oc-muse-glimmer.py <base_url> <api-key file> <ctx> <out> <name>
prints {"provider": {"muse-glimmer": ...}}, the shape oc-merge-limits.py --add-providers reads.
"""
import json
import sys

# the four levels its chat template takes (it refuses any other), its default first, as a picker lists it
LEVELS = ("xhigh", "high", "medium", "low")


def provider(base_url, key_file, ctx, out, name):
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Muse Glimmer 1.5 30B NVFP4 (DGX Spark)",
        "options": {"baseURL": base_url, "apiKey": f"{{file:{key_file}}}"},
        "models": {"muse-glimmer-1.5-30b": {
            "name": name,
            "limit": {"context": ctx, "input": ctx, "output": out},
            "variants": {level: {"chat_template_kwargs": {"reasoning_effort": level}} for level in LEVELS},
            "attachment": False,        # the lane reads text only (its unit's --language-model-only)
            "modalities": {"input": ["text"], "output": ["text"]},
        }},
    }


def main():
    if len(sys.argv) != 6:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(2)
    base_url, key_file, ctx, out, name = sys.argv[1:6]
    try:
        ctx, out = int(ctx), int(out)
    except ValueError:
        print("ctx and out are token counts", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"provider": {"muse-glimmer": provider(base_url, key_file, ctx, out, name)}}, indent=2))


if __name__ == "__main__":
    main()

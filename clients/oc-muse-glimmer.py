#!/usr/bin/env python3
"""The Muse Glimmer 1.5 30B lane's two choices, the window of a request and the memory of the cache its requests share, and its
opencode provider, in one place: its installer, install.sh, switch-model.sh and the cockpit take them from here.

Usage: oc-muse-glimmer.py <base_url> <api-key file> <ctx> <out> <name>   {"provider": {"muse-glimmer": ...}}, the shape
                                                                        oc-merge-limits.py --add-providers reads
       oc-muse-glimmer.py --profile <window> <memory> <target>          the unit's flags for this choice
       oc-muse-glimmer.py --installed <unit file>                       "<window> <memory>" the unit in place names, or the default
       oc-muse-glimmer.py --pair <window> <memory>                      "<window tokens> <ctx> <out>" for the clients
"""
import importlib.util
import json
import re
import sys
from pathlib import Path

# the four levels its chat template takes (it refuses any other), its default first, as a picker lists it
LEVELS = ("xhigh", "high", "medium", "low")
TARGETS = ("muse-glimmer", "muse-glimmer-derisked")

# The window of one request: its tokens, then the clients' prompt and answer (oc-limits.sh's rule, the same as the Nano's
# windows). At 1M on the balanced cache, the cache decides and not the window: BALANCED_1M.
WINDOWS = {
    "128k": (131_072, 74_000, 32_000),
    "256k": (262_144, 173_000, 64_000),
    "512k": (524_288, 435_000, 64_000),
    "1m": (1_048_576, 959_000, 64_000),
}
# The cache the requests share, in tokens (the unit's --max-total-tokens): the smallest that holds a whole request of the
# window with the clients' margins, a balanced one that holds the 1M window whole, and all the lane's share of the memory
# gives (no limit). A cache smaller than the window would refuse what the window promises, so 1M starts at balanced.
MEMORY = ("compact", "shared", "dedicated")
COMPACT_TOKENS = {"128k": 133_120, "256k": 286_720, "512k": 602_880}
SHARED_TOKENS = 1_064_960
BALANCED_1M = (817_000, 64_000)
# The share of the memory each asks (--mem-fraction-static), with Meta Models' checkpoint. SGLang takes the weights out of
# the share before the cache, and the DERISKED checkpoint's text weights are 20.00 GiB where Meta Models' are 14.59
# (their files' headers, 2026-12-24): the same cache asks 5.41 GiB more, under 0.05 of the 116 GiB the box has free.
SHARES = {("128k", "compact"): 0.28, ("256k", "compact"): 0.32, ("512k", "compact"): 0.42, "shared": 0.54, "dedicated": 0.78}
DERISKED_SHARE = 0.05
DEFAULT = ("1m", "shared")
# The unit says its choice by name, in a section systemd leaves to others (systemd.unit(5): names that begin with X-): an
# update writes the numbers of the day for the same choice.
SECTION = re.compile(r"^\[X-Alzeo\][^\[]*?^Profile=(\S+) (\S+)[ \t]*$", re.M | re.S)


def allowed(window, memory):
    return window in WINDOWS and memory in MEMORY and (window, memory) != ("1m", "compact")


def flags(window, memory, target="muse-glimmer"):
    """What the unit's command says for this choice: (window, share, cache or None)."""
    if not allowed(window, memory) or target not in TARGETS:
        raise ValueError(f"no Muse Glimmer profile {window} {memory} for {target}")
    share = SHARES[(window, "compact")] if memory == "compact" else SHARES[memory]
    share += DERISKED_SHARE if target == "muse-glimmer-derisked" else 0
    pool = COMPACT_TOKENS[window] if memory == "compact" else SHARED_TOKENS if memory == "shared" else None
    return WINDOWS[window][0], f"{share:.2f}", pool


def from_unit(text):
    """The choice a unit names, or the default: a unit from before the choices, or one that names none we know."""
    m = SECTION.search(text)
    return (m[1], m[2]) if m and allowed(m[1], m[2]) else DEFAULT


def installed(path):
    try:
        return from_unit(Path(path).read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return DEFAULT


def pair(window, memory):
    """(window tokens, the clients' prompt, their answer)."""
    if not allowed(window, memory):
        raise ValueError(f"no Muse Glimmer profile {window} {memory}")
    tokens, ctx, out = WINDOWS[window]
    if (window, memory) == ("1m", "shared"):
        ctx, out = BALANCED_1M
    return tokens, ctx, out


def window_options():
    """The choices as the cockpit shows them: each window's tokens and answer, and for each memory setting it takes, its
    share, its cache (None: all the share gives) and where opencode 2 and 1.x compact a conversation on it."""
    spec = importlib.util.spec_from_file_location("oc_fit_limits", Path(__file__).resolve().with_name("oc-fit-limits.py"))
    fit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fit)
    windows = {}
    for window, (tokens, _, _) in WINDOWS.items():
        memory = {}
        for m in MEMORY:
            if not allowed(window, m):
                continue
            _, share, pool = flags(window, m)
            _, ctx, out = pair(window, m)
            memory[m] = {"share": float(share), "pool": pool, "compaction": fit.v2_ceiling(ctx, ctx),
                         "compaction_v1": ctx - min(fit.COMPACTION_RESERVE, out)}
        windows[window] = {"tokens": tokens, "output": pair(window, "dedicated")[2], "memory": memory}
    return windows


def provider(base_url, key_file, ctx, out, name):
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Muse Glimmer 1.5 30B NVFP4 (DGX Spark)",
        "options": {"baseURL": base_url, "apiKey": f"{{file:{key_file}}}"},
        "models": {"muse-glimmer-1.5-30b": {
            "name": name,
            "limit": {"context": ctx, "input": ctx, "output": out},
            "variants": {level: {"chat_template_kwargs": {"reasoning_effort": level}} for level in LEVELS},
            "attachment": True,
            "modalities": {"input": ["text", "image"], "output": ["text"]},
        }},
    }


def main():
    a = sys.argv[1:]
    if len(a) == 4 and a[0] == "--profile":
        tokens, share, pool = flags(a[1], a[2], a[3])
        print(f"--context-length {tokens} --mem-fraction-static {share}" + (f" --max-total-tokens {pool}" if pool else ""))
        return
    if len(a) == 2 and a[0] == "--installed":
        print(*installed(a[1]))
        return
    if len(a) == 3 and a[0] == "--pair":
        print(*pair(a[1], a[2]))
        return
    if len(a) != 5:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(2)
    base_url, key_file, ctx, out, name = a
    try:
        ctx, out = int(ctx), int(out)
    except ValueError:
        print("ctx and out are token counts", file=sys.stderr)
        sys.exit(2)
    print(json.dumps({"provider": {"muse-glimmer": provider(base_url, key_file, ctx, out, name)}}, indent=2))


if __name__ == "__main__":
    try:
        main()
    except ValueError as e:
        sys.exit(str(e))

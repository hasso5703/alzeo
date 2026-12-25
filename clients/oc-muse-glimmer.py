#!/usr/bin/env python3
"""The Muse Glimmer 1.5 30B lane's two choices, the window of a request and the memory of the cache its requests share, and its
opencode provider, in one place: its installer, install.sh, switch-model.sh and the cockpit take them from here.

Usage: oc-muse-glimmer.py <base_url> <api-key file> <ctx> <out> <name>   {"provider": {"muse-glimmer": ...}}, the shape
                                                                        oc-merge-limits.py --add-providers reads
       oc-muse-glimmer.py --profile <window> <memory>                   the unit's flags for this choice, for either checkpoint
       oc-muse-glimmer.py --host <window> <memory>                      what its container may hold of the box's memory, in GiB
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
# windows), whatever the memory setting: every cache below holds them.
WINDOWS = {
    "128k": (131_072, 74_000, 32_000),
    "256k": (262_144, 173_000, 64_000),
    "512k": (524_288, 435_000, 64_000),
    "1m": (1_048_576, 959_000, 64_000),
}
# The cache the requests share, in tokens (the unit's --max-total-tokens): the smallest that holds a whole request of the
# window, a balanced one that holds the 1M window whole, and all the lane's share of the memory gives (no limit). Whole: with
# the 8 % of a pool the proxy never gives one prompt and the 10 % oc-fit-limits.py leaves on top, so that the window decides
# what a request may ask, never the cache. 1M starts at balanced.
MEMORY = ("compact", "shared", "dedicated")
COMPACT_TOKENS = {"128k": 154_624, "256k": 309_248, "512k": 603_136}
SHARED_TOKENS = 1_235_968
# The share of the memory (--mem-fraction-static). SGLang counts it on what the box has free as the engine starts and takes
# the weights out of it before the cache (kv_cache_configurator.py, _profile_available_bytes): cut to the cache on an empty
# box, it leaves none on a box where other programs run, and the engine stops once its weights are read. Where the cache is
# asked in tokens, the share only has to be enough for it, with either checkpoint, and takes nothing more; the memory each
# choice starts from is lanes/room.json's. The largest setting has no other bound: its share is the lane's size, and leaves room
# for what long videos take besides, 10 GiB for five minutes of one, and up to 19 once the lane has read several.
BOUNDED_SHARE, DEDICATED_SHARE = 0.85, 0.67
# What its container may hold of the box's own memory (--memory, in GiB), the engine's GPU memory not counted there: its processes
# hold 7 as they start, 11 once they have read videos and many pictures, and a video of five minutes 7 more until its answer.
# Past it the lane is stopped and starts again, where the box would have run out of memory: so it is no more than each setting
# leaves.
HOST_GIB = {"compact": 28, "shared": 28, "dedicated": 21}
# Three of every four layers attend to a sliding window of 2,048 tokens and take their cache from a pool of their own, this
# part of the one above (--swa-full-tokens-ratio). What it must hold does not follow the cache: 4,130 tokens at most for each
# of the lane's 16 requests and two chunks of 8,192 being read (SGLang's compute_swa_request_cap), and the last 2,048 of every
# conversation the cache can take up again. A smaller cache takes a larger part of itself: 120,000 tokens or more in each.
RATIOS = {("128k", "compact"): 0.8, ("256k", "compact"): 0.4, ("512k", "compact"): 0.2}
RATIO = 0.1
DEFAULT = ("1m", "shared")
# The unit says its choice by name, in a section systemd leaves to others (systemd.unit(5): names that begin with X-): an
# update writes the numbers of the day for the same choice.
SECTION = re.compile(r"^\[X-Alzeo\][^\[]*?^Profile=(\S+) (\S+)[ \t]*$", re.M | re.S)


def allowed(window, memory):
    return window in WINDOWS and memory in MEMORY and (window, memory) != ("1m", "compact")


def flags(window, memory):
    """What the unit's command says for this choice: (window, share, cache or None, the sliding window's part of it)."""
    if not allowed(window, memory):
        raise ValueError(f"no Muse Glimmer profile {window} {memory}")
    pool = COMPACT_TOKENS[window] if memory == "compact" else SHARED_TOKENS if memory == "shared" else None
    return WINDOWS[window][0], f"{BOUNDED_SHARE if pool else DEDICATED_SHARE:.2f}", pool, RATIOS.get((window, memory), RATIO)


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
    return WINDOWS[window]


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
            _, share, pool, _ = flags(window, m)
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
    if len(a) == 3 and a[0] == "--profile":
        tokens, share, pool, ratio = flags(a[1], a[2])
        print(f"--context-length {tokens} --mem-fraction-static {share} --swa-full-tokens-ratio {ratio}"
              + (f" --max-total-tokens {pool}" if pool else ""))
        return
    if len(a) == 3 and a[0] == "--host" and allowed(a[1], a[2]):
        print(HOST_GIB[a[2]])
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

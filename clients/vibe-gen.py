#!/usr/bin/env python3
"""Add the Mistral 5 Nano lane to Mistral Vibe, as one more model to pick.

Usage: vibe-gen.py [--units DIR] [--remove] [--dry-run]

Vibe (https://github.com/mistralai/mistral-vibe) reads every *.toml file of its config.d folder beneath the user's own
config.toml, and writes to none of them (since 3.2.4). This owns one file there and touches no other:

  $VIBE_HOME/config.d/alzeo.toml     (~/.vibe/config.d/alzeo.toml when VIBE_HOME is not set)

It holds a provider, this box's proxy, and a model with the window the installed unit serves. The user's default model,
telemetry and other settings are not in it, and whatever config.toml says of this provider or this model wins.

The file is created only where the vibe command is found, then kept current wherever this runs. It goes when the lane
does (no unit in DIR, /etc/systemd/system by default) or with --remove. A file of that name this did not write is left
alone. The installer, switch-model.sh and the uninstallers run this; docs/vibe.md is the page. Exit 0 when done or with
nothing to do, 1 on a failed read or write, 2 on usage errors, 3 on a unit whose window is not one of the lane's.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path

ALIAS = "mistral-5-nano-local"     # Mistral's own catalog lists mistral-5-nano, the hosted model
# Not plain "alzeo": Vibe replaces a provider whole by the one of the same name in config.toml. One written there by hand,
# with a key in the environment, took this one's place, and Vibe no longer started once the model was the default.
PROVIDER = "alzeo-nano"
# The prompt at which Vibe compacts, by window: OpenCode's budgets for this lane (oc-mistral-5-nano.py), which leave room
# for a whole answer and one more step. A test holds docs/vibe.md to these numbers.
COMPACT_AT = {"128k": 74_000, "256k": 173_000, "512k": 435_000, "1m": 959_000}
MARK = "# Written by Alzeo's clients/vibe-gen.py"


def nano():
    spec = importlib.util.spec_from_file_location("oc_mistral_5_nano", Path(__file__).with_name("oc-mistral-5-nano.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(path):
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


def render(units, unit):
    lane = nano()
    profile = lane.client_profile(unit)[0]
    port = re.search(r"PROXY_PORT=(\d+)|keepalive-proxy\.py (\d+)", read(units / "qwen38-keepalive.service") or "")
    port = (port[1] or port[2]) if port else "30001"
    key = Path.home() / ".config/qwen38/api-key"

    def q(value):                  # a JSON string is a TOML one, once its non-ASCII letters stay as they are
        return json.dumps(value, ensure_ascii=False)

    return f"""{MARK}, which writes it again at each update and switch.
# Your own choices go in config.toml, which Vibe reads after this file (docs/vibe.md in the Alzeo repository).

[[providers]]
name = {q(PROVIDER)}
api_base = "http://127.0.0.1:{port}/v1"
extra_headers = {{ "X-Alzeo-Vibe-Retry" = "terminal-v1" }}
# the box's key, read when Vibe needs it: no copy here, and a new key is picked up
credential_command = {q(["head", "-n", "1", str(key)])}
# vLLM's name for the thoughts, which Vibe reads and sends back under it
reasoning_field_name = "reasoning"

[[models]]
name = {q(lane.MODEL)}
provider = {q(PROVIDER)}
alias = {q(ALIAS)}
display_name = "Mistral 5 Nano (DGX Spark)"
thinking = "max"
thinking_levels = ["low", "high", "max"]
supports_images = true
# what the lane's engine takes in one request: past it Vibe compacts the session, and it keeps 8 on a server it does not know
max_images = 999
max_context_length = {lane.WINDOWS[profile][0]}
# the conversation length at which Vibe compacts: by itself, it would at 256,000 tokens at most
auto_compact_threshold = {COMPACT_AT[profile]}
"""


def main():
    ap = argparse.ArgumentParser(description="Add the Mistral 5 Nano lane to Mistral Vibe (docs/vibe.md)")
    ap.add_argument("--units", type=Path, default=Path("/etc/systemd/system"), help="where the installed units are")
    ap.add_argument("--remove", action="store_true", help="take the file away")
    ap.add_argument("--dry-run", action="store_true", help="say what would change")
    args = ap.parse_args()
    path = Path(os.environ.get("VIBE_HOME") or "~/.vibe").expanduser() / "config.d/alzeo.toml"
    unit = args.units / "qwen38-mistral-5-nano.service"
    old, text = read(path), None
    if old is not None and not old.startswith(MARK):
        print(f"left as it is: {path} (not written by Alzeo)")
        return
    if not args.remove and unit.is_file():
        # Asked before the first write only: a file already there follows the lane, wherever vibe is. uv installs it in
        # ~/.local/bin, which the PATH of a service does not hold
        if old is None and not (shutil.which("vibe") or shutil.which(str(Path.home() / ".local/bin/vibe"))):
            return
        text = render(args.units, unit)
    if text == old:
        if text is not None:
            print(f"left as it is: {path}")
        return
    if args.dry_run:
        print(f"would {'remove' if text is None else 'write'} {path}")
    elif text is None:
        path.unlink()
        print(f"removed {path}")
        config = path.parents[1] / "config.toml"
        if re.search(rf"""^\s*active_model\s*=\s*["']{ALIAS}["']""", read(config) or "", re.MULTILINE):
            print(f"NOTE: {config} still names it as active_model.\n"
                  "      Vibe runs its own default, a model hosted by Mistral, until you change that line.")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")     # Vibe reads *.toml only, and a half-written one would stop it
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        print(f"wrote {path}: pick {ALIAS} with /model in Vibe (3.2.4 or later)")


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        print(f"Vibe's settings are left as they are: {exc}.\nPick a profile with Load in the cockpit, or "
              "./switch-model.sh mistral-5-nano --nano-load <window> <budget>", file=sys.stderr)
        sys.exit(3)
    except OSError as exc:
        print(f"could not update Vibe's settings: {exc}", file=sys.stderr)
        sys.exit(1)

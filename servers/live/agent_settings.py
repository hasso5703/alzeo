"""Settings for the dedicated Live session. Never overwrite the user's client."""

from __future__ import annotations

import json
import re
import runpy
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def preferences(settings):
    helpers = runpy.run_path(str(REPO / "clients/oc-merge-limits.py"))
    docs = []
    for filename in ("opencode.json", "opencode.jsonc"):
        file = settings / filename
        if file.is_file():
            obj = helpers["load"](file.read_text())
            if not isinstance(obj, dict):
                raise ValueError("Check the OpenCode settings file")
            docs.append(obj)
    rules = []
    old = {}
    for doc in docs:
        current = doc.get("permissions", [])
        if not isinstance(current, list):
            raise TypeError("Check the OpenCode 2 permissions array")
        rules.extend(current)
        legacy = doc.get("permission")
        if legacy is not None:
            if isinstance(legacy, str):
                legacy = {"*": legacy}
            if not isinstance(legacy, dict):
                raise ValueError("Check OpenCode permissions")
            for k, v in legacy.items():
                if isinstance(v, dict) and isinstance(old.get(k), dict):
                    v = {**old[k], **v}
                old[k] = v
    required = helpers["deny_permissions_v2"]()
    if rules[-len(required) :] != required:
        rules.extend(required)
    return {
        "permissions": rules,
        "permission": old or helpers["deny_permission"](),
    }, docs


def connected_browser(docs, home):
    """Use only the already running Browse integration. Never connect on its behalf."""
    server = None
    for doc in docs:
        mcp = doc.get("mcp")
        servers = mcp.get("servers", mcp) if isinstance(mcp, dict) else None
        if isinstance(servers, dict) and "browse" in servers:
            server = servers["browse"]
    if not isinstance(server, dict) or server.get("enabled") is False:
        return None
    local = home / ".local/bin/browse"
    if server.get("command") != [str(local), "mcp"] or server.get("type") != "local":
        return None
    try:
        data = json.loads(
            subprocess.check_output(
                [local, "status", "--json"], timeout=3, stderr=subprocess.DEVNULL
            )
        )
        relay = data["relay"]
        if relay["running"] and re.match(
            r"^(?:https?://)?(?:127\.0\.0\.1|localhost)(?::|/)", relay["endpoint"]
        ):
            return {**server, "codemode": False}
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        pass
    return None

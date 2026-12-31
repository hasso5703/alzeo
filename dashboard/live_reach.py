"""Where Alzeo Live can hear this browser: what the box offers to a browser that may not use its microphone here.

A browser hands a page the microphone only in a secure context: https, or http on localhost. The cockpit answers in
plain http on the box's tailnet and LAN addresses, so Live draws a guide there instead of its controls. This reads,
without root and without changing anything, what that guide needs to name the one thing to do:

- Tailscale on the box: its name on the tailnet, whether the tailnet gives it https certificates, and whether a Serve
  rule already puts the cockpit, and the agent's relay, behind https on the tailnet. Reading needs no root (the
  daemon's socket grants read access to every local user); writing a rule does, so the guide gives the command to run
  once, and the address it will open.
- NVIDIA Sync: it keeps the custom apps it opens through its own tunnel in config/custom.json on the box itself
  (docs.nvidia.com/sync, Applications). An app on the cockpit's port opens the cockpit on the laptop's localhost, which
  is a secure context. Sync runs on Windows, macOS and Ubuntu alone, and its built-in Tailscale reaches nothing for the
  laptop's browser (an embedded node of its own), so it is the way of a laptop and never of a phone.
- A microphone of the box's own (ALSA capture devices), for a browser on the box itself: the DGX Spark has none built in.
- How this connection came: from the tailnet, from the box itself, or through a proxy that hides who asks.
"""
from __future__ import annotations

import ipaddress
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

# Tailscale's addresses: the shared address space it gives its nodes and its own IPv6 range
TAILNET = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
# The https port a new Serve rule is offered on: the first one free with the port after it, where the page looks for
# the agent's relay when it came over https itself (agent.js). Not 443: the port most often in use for something else.
OFFER = (8443, 9443, 10443)
CACHE_S = 3.0
_lock = threading.Lock()
_cache: dict = {"at": 0.0, "key": None, "box": None}


def run_json(argv: list[str], timeout: float = 4.0):
    """What a command printed as JSON, or None when it is missing, failed, hung or printed something else."""
    try:
        out = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except ValueError:
        return None


def _address(text):
    try:
        a = ipaddress.ip_address(str(text or "").split("%")[0])
    except ValueError:
        return None
    return a.ipv4_mapped if a.version == 6 and a.ipv4_mapped else a


def on_tailnet(text) -> bool:
    a = _address(text)
    return a is not None and any(a.version == n.version and a in n for n in TAILNET)


def loopback(text) -> bool:
    a = _address(text)
    return a is not None and a.is_loopback


def proxies_to(target, port: int) -> bool:
    """Whether a Serve handler's proxy is this box's own port: what `tailscale serve 30090` and
    `tailscale serve http://127.0.0.1:30090` write, or the same by localhost or ::1."""
    t = str(target or "").strip().rstrip("/")
    return t in {f"http://{h}:{port}" for h in ("127.0.0.1", "localhost", "[::1]")} | {str(port), f"localhost:{port}",
                                                                                      f"127.0.0.1:{port}"}


def listening_ports(names=("/proc/net/tcp", "/proc/net/tcp6")) -> set:
    """The TCP ports something listens on, on any address of the box, read from /proc: no ss, no root."""
    out = set()
    for name in names:
        try:
            lines = Path(name).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            f = line.split()
            try:
                if len(f) > 3 and f[3] == "0A":
                    out.add(int(f[1].rsplit(":", 1)[1], 16))
            except (ValueError, IndexError):
                continue
    return out


def tailscale(port: int, relay_port: int, busy: set, run=run_json, which=shutil.which) -> dict:
    """Tailscale on this box as the guide needs it. url: the https address a Serve rule already gives the cockpit on
    the tailnet; cmd: the command that makes one, with future, the address it will open; relay_*: the same for the
    agent's relay, which the page looks for on the port after its own."""
    if not which("tailscale"):
        return {"installed": False}
    st = run(["tailscale", "status", "--json"])
    if not isinstance(st, dict) or st.get("BackendState") != "Running":
        return {"installed": True, "running": False}
    me = st.get("Self") if isinstance(st.get("Self"), dict) else {}
    name = str(me.get("DNSName") or "").rstrip(".").lower() or None
    certs = {str(c).lower() for c in (st.get("CertDomains") or []) if isinstance(c, str)}
    out = {"installed": True, "running": True, "name": name, "https": bool(name) and name in certs, "url": None,
           "public": False, "relay_url": None, "relay_cmd": None, "cmd": None, "future": None}
    serve = run(["tailscale", "serve", "status", "--json"])
    serve = serve if isinstance(serve, dict) else {}
    web = serve.get("Web") if isinstance(serve.get("Web"), dict) else {}
    funnel = serve.get("AllowFunnel") if isinstance(serve.get("AllowFunnel"), dict) else {}
    used = {int(p) for p in (serve.get("TCP") or {}) if str(p).isdigit()} | set(busy)

    def rule(target):
        for hostport, conf in web.items():
            handler = ((conf or {}).get("Handlers") or {}).get("/") if isinstance(conf, dict) else None
            host, _, p = str(hostport).rpartition(":")
            if isinstance(handler, dict) and host and p.isdigit() and proxies_to(handler.get("Proxy"), target):
                return host, int(p), bool(funnel.get(hostport))
        return None

    def address(host, p):
        return f"https://{host}/" if p == 443 else f"https://{host}:{p}/"

    mine = rule(port)
    relay = rule(relay_port) if relay_port else None
    if relay:
        out["relay_url"] = address(relay[0], relay[1])
    if mine:
        host, p, public = mine
        out["url"], out["public"] = address(host, p), public
        if relay_port and not relay and p + 1 not in used:
            out["relay_cmd"] = f"sudo tailscale serve --bg --https={p + 1} http://127.0.0.1:{relay_port}"
        return out
    if not name:
        return out                                  # MagicDNS off: no name to give an https address to
    # a relay already served on R is found by a page on R - 1, the port it then gets when free
    pick = relay[1] - 1 if relay and relay[1] > 1 and relay[1] - 1 not in used else None
    pick = pick or next((p for p in OFFER if p not in used and (not relay_port or relay or p + 1 not in used)), None)
    if pick:
        cmd = f"sudo tailscale serve --bg --https={pick} http://127.0.0.1:{port}"
        if relay_port and not relay:
            cmd += f" && sudo tailscale serve --bg --https={pick + 1} http://127.0.0.1:{relay_port}"
        out["cmd"], out["future"] = cmd, address(name, pick)
    return out


def sync(port: int, home=None, env=None) -> dict:
    """NVIDIA Sync on this box: paired when its folder is there, and the custom app it keeps on the cockpit's port."""
    env = os.environ if env is None else env
    home = Path(home) if home else Path.home()
    bases = [Path(env["XDG_CONFIG_HOME"]) / "NVIDIA" / "Sync"] if env.get("XDG_CONFIG_HOME") else []
    bases.append(home / ".config" / "NVIDIA" / "Sync")
    out = {"paired": any(b.is_dir() for b in bases), "app": None}
    for base in bases:
        try:
            apps = json.loads((base / "config" / "custom.json").read_text())
        except (OSError, ValueError):
            continue
        for a in apps if isinstance(apps, list) else []:
            if isinstance(a, dict) and str(a.get("port", "")).strip() == str(port):
                name = " ".join(str(a.get("name") or "").split())[:60] or None
                url = str(a.get("url") or "").rstrip("/")
                out["app"] = {"name": name, "live": url.endswith(("/live", "#live"))}
                return out
    return out


def box_mic(pcm="/proc/asound/pcm"):
    """Whether the box has a capture device of its own (a USB headset, a webcam), None when unknown."""
    try:
        return any("capture" in line for line in Path(pcm).read_text().splitlines())
    except OSError:
        return None


def connection(here: dict) -> dict:
    """How this connection came: from the tailnet, from the box itself (its own address, or its loopback under another
    name), or through a proxy, behind which the address says nothing of who asks."""
    here = here or {}
    local, peer, proxied = here.get("local"), here.get("peer"), bool(here.get("proxied"))
    return {"tailnet": not proxied and on_tailnet(peer),
            "box": not proxied and bool(peer) and (peer == local or loopback(peer)),
            "proxied": proxied}


def reach(port: int, relay_port: int, here: dict, code_cmd: str | None = None) -> dict:
    """The guide's facts: the box's own, read at most every CACHE_S seconds whoever asks, and this connection's."""
    key = (port, relay_port)
    with _lock:
        if _cache["box"] is None or _cache["key"] != key or time.monotonic() - _cache["at"] > CACHE_S:
            _cache.update(at=time.monotonic(), key=key, box={
                "tailscale": tailscale(port, relay_port, listening_ports()), "sync": sync(port), "box_mic": box_mic()})
        box = _cache["box"]
    return {**box, "here": connection(here), "port": port, "code_cmd": code_cmd}

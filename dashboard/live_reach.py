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
  is a secure context, and opens the browser there only when its "Auto open in browser" is ticked. Sync runs on
  Windows, macOS and Ubuntu alone, and its built-in Tailscale reaches nothing for the laptop's browser (an embedded
  node of its own), so it is the way of a laptop and never of a phone.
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
# then the next free pair above them, so that a box with those taken still gets a command it can run as it is
SPARE = tuple(range(10444, 10600))
CACHE_S = 3.0
# what a page is told when a read fails: nothing offered, nothing known, never an error that keeps Live from loading
NOTHING = {"tailscale": {"installed": None}, "sync": {"paired": False, "app": None}, "box_mic": None}
_lock = threading.Lock()
_cache: dict = {}             # (port, relay_port, full) -> (time read, the box's facts)


def run_json(argv: list[str], timeout: float = 3.0):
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


def proxies_to(target, port: int, own=()) -> bool:
    """Whether a Serve handler's proxy is this box's own port: what `tailscale serve 30090` and
    `tailscale serve http://127.0.0.1:30090` write, or the same by localhost, ::1, or one of the box's own names and
    addresses (own), where the cockpit listens too."""
    t = str(target or "").strip().rstrip("/")
    hosts = ["127.0.0.1", "localhost", "[::1]", *(f"[{h}]" if ":" in h else h for h in own)]
    return t in {f"http://{h}:{port}" for h in hosts} | {str(port), f"localhost:{port}", f"127.0.0.1:{port}"}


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
    the tailnet (a private one first); public: the cockpit's addresses Funnel opens to the internet; cmd: the command
    that makes a rule, with future, the address it will open; relay_cmd: the rule the agent's relay still needs. A page
    on https port P looks for the relay on P + 1 (agent.js), so a relay served on any other port is no relay for it.
    running is None when tailscale answered nothing readable: the guide then says it cannot tell, never "stopped"."""
    if not which("tailscale"):
        return {"installed": False}
    st = run(["tailscale", "status", "--json", "--peers=false"])
    if not isinstance(st, dict):
        return {"installed": True, "running": None}
    if st.get("BackendState") != "Running":
        return {"installed": True, "running": False}
    me = st.get("Self") if isinstance(st.get("Self"), dict) else {}
    tailnet = st.get("CurrentTailnet") if isinstance(st.get("CurrentTailnet"), dict) else {}
    # a node keeps its name with MagicDNS off, and that name then resolves nowhere and gets no certificate
    name = str(me.get("DNSName") or "").rstrip(".").lower() or None
    if tailnet.get("MagicDNSEnabled") is False:
        name = None
    own = [str(a) for a in (me.get("TailscaleIPs") or []) if isinstance(a, str)] + ([name] if name else [])
    certs = {str(c).lower() for c in (st.get("CertDomains") or []) if isinstance(c, str)}
    out = {"installed": True, "running": True, "name": name, "https": bool(name) and name in certs, "url": None,
           "url_public": False, "public": [], "relay_cmd": None, "cmd": None, "future": None}
    serve = run(["tailscale", "serve", "status", "--json"])
    serve = serve if isinstance(serve, dict) else {}
    web = serve.get("Web") if isinstance(serve.get("Web"), dict) else {}
    funnel = serve.get("AllowFunnel") if isinstance(serve.get("AllowFunnel"), dict) else {}
    tcp = serve.get("TCP") if isinstance(serve.get("TCP"), dict) else {}
    used = {int(p) for p in tcp if str(p).isdigit()} | set(busy)

    def rules(target):
        """The (port, public) of each "/" handler that proxies to target over https under this box's current name. A
        rule made with --http has its Web entry too, with HTTP on its port instead of HTTPS (ipn/serve.go,
        SetWebHandler): no secure context. One left under a former name (the machine renamed) answers no more."""
        for hostport, conf in web.items():
            handlers = conf.get("Handlers") if isinstance(conf, dict) else None
            handler = handlers.get("/") if isinstance(handlers, dict) else None
            host, _, p = str(hostport).rpartition(":")
            https = isinstance(tcp.get(p), dict) and tcp[p].get("HTTPS") is True
            if (isinstance(handler, dict) and name and host.lower() == name and p.isdigit() and https
                    and proxies_to(handler.get("Proxy"), target, own)):
                yield int(p), bool(funnel.get(hostport))

    def address(p):
        return f"https://{name}/" if p == 443 else f"https://{name}:{p}/"

    def relay_rule(p):
        return f"sudo tailscale serve --bg --https={p} http://127.0.0.1:{relay_port}"

    mine = sorted(rules(port))
    relay = sorted(rules(relay_port)) if relay_port else []
    relays = {p for p, _ in relay}
    out["public"] = [address(p) for p, public in mine + relay if public]
    if mine:
        p, public = next((r for r in mine if not r[1]), mine[0])
        out["url"], out["url_public"] = address(p), public
        if relay_port and p < 65535 and p + 1 not in relays and p + 1 not in used:  # 65536 is no port
            out["relay_cmd"] = relay_rule(p + 1)
        return out
    if not name:
        return out
    # a relay already served on R is found by a page on R - 1, the port it then gets when free; else the first offer
    # free with the port after it, where the relay's rule goes in the same command
    pick = next((r - 1 for r in sorted(relays) if r > 1 and r - 1 not in used), None)
    pick = pick or next((p for p in OFFER + SPARE if p not in used and (not relay_port or p + 1 not in used)), None)
    if pick:
        cmd = f"sudo tailscale serve --bg --https={pick} http://127.0.0.1:{port}"
        if relay_port and pick + 1 not in relays:
            cmd += " && " + relay_rule(pick + 1)
        out["cmd"], out["future"] = cmd, address(pick)
    return out


def sync(port: int, home=None, env=None) -> dict:
    """NVIDIA Sync on this box: paired when its folder is there, and the custom app it keeps on the cockpit's port, with
    whether Sync opens a browser for it (open) and lands on Live (live)."""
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
        if isinstance(apps, dict):          # a list today; an object holding it would be read the same
            apps = next((v for k, v in apps.items() if k in ("custom_apps", "apps", "custom") and isinstance(v, list)), [])
        for a in apps if isinstance(apps, list) else []:
            if isinstance(a, dict) and str(a.get("port", "")).strip() == str(port):
                name = " ".join(str(a.get("name") or "").split())[:60] or None
                url = str(a.get("url") or "").rstrip("/")
                opens = a.get("autoOpen") is True
                out["app"] = {"name": name, "open": opens, "live": opens and url.endswith(("/live", "#live")),
                              "shown": a.get("shown") is not False}
                return out
    return out


def box_mic(pcm="/proc/asound/pcm"):
    """Whether the box has a capture device of its own (a USB headset, a webcam): False with no sound device at all
    (no pcm list), None when the list cannot be read."""
    try:
        return any("capture" in line for line in Path(pcm).read_text().splitlines())
    except FileNotFoundError:
        return False
    except OSError:
        return None


# The loopback addresses a proxy or a tunnel arrives from: a browser on the box itself comes by the box's own address,
# or by its host name, which Ubuntu maps to 127.0.1.1, never through these for a page that is not a secure context
TUNNELS = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def connection(here: dict) -> dict:
    """How this connection came: from the tailnet, from the box itself, or through a proxy, behind which the address
    says nothing of who asks."""
    here = here or {}
    local, peer, proxied = here.get("local"), here.get("peer"), bool(here.get("proxied"))
    return {"tailnet": not proxied and on_tailnet(peer),
            "box": not proxied and bool(peer) and peer == local and str(peer) not in TUNNELS,
            "proxied": proxied}


def _box(port: int, relay_port: int, full: bool) -> dict:
    if not full:
        return {**NOTHING, "box_mic": box_mic()}
    return {"tailscale": tailscale(port, relay_port, listening_ports()), "sync": sync(port), "box_mic": box_mic()}


def reach(port: int, relay_port: int, here: dict, full: bool = True) -> dict:
    """The guide's facts: the box's own, read at most every CACHE_S seconds whoever asks, and this connection's. Not
    full, for a page that is already a secure context, only the microphone is read. The reads run outside the lock (a
    hung tailscaled held every other page behind it), the time is taken once they are done, and a failure is an empty
    answer, never an error that keeps Live from loading."""
    key = (port, relay_port, full)
    with _lock:
        at, box = _cache.get(key, (0.0, None))
        if box is not None and time.monotonic() - at > CACHE_S:
            box = None
    if box is None:
        try:
            box = _box(port, relay_port, full)
        except Exception:  # noqa: BLE001 (an unforeseen answer of a tool must not break Live)
            box = dict(NOTHING)
        with _lock:
            _cache[key] = (time.monotonic(), box)
    return {**box, "here": connection(here), "port": port, "relay_port": relay_port}

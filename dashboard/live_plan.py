"""Read the actual lane, memory and disk before offering an Alzeo Live action.

Planning has no side effects. Keep the consent snapshot separate from the live
request count, free space and RAM, which must be remeasured at dispatch.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

import spark_gate
import spark_lanes as lanes

TARGET = "mistral-5-nano"
PROFILE = ("256k", "compact")
TOKENS = 262144
# On the GB10, with Nano loaded, the largest drop in MemAvailable across
# our browser tests (speech, OpenCode, a running tool and a second turn)
# was 10.5 GiB. Round up and keep the same 3 GiB floor + 1 GiB margin as
# the cockpit load check. The engine's extra_mib is engine overhead.
BOX_MIB = 4 * 1024
AUDIO_MIB = 11 * 1024 + BOX_MIB
BUILD_BYTES = 32 * 1024**3
ROOT = Path(__file__).resolve().parents[1] / "servers" / "live"


class Refused(ValueError):
    """Stable reason for the cockpit. Never send raw worker output to the page."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def stamp(file):
    try:
        s = file.stat()
        return digest((s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns))
    except FileNotFoundError:
        return None


def home_dir():
    return Path(
        os.environ.get("COCKPIT_LIVE_HOME") or Path.home() / ".local/share/qwen38-live"
    ).resolve()


def command(cp, home, action):
    return [
        sys.executable,
        "-IBu",
        str(ROOT / "install.py"),
        action,
        "--home",
        str(home),
        "--speech",
        str(cp.speech_paths()[0]),
    ]


def installation(cp, home):
    try:
        data = subprocess.check_output(
            command(cp, home, "status"), timeout=15, stderr=subprocess.DEVNULL
        )
        return json.loads(data)
    except (
        subprocess.SubprocessError,
        OSError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        raise Refused("install_failed") from exc


def profile(cp):
    if not cp.MISTRAL_5_NANO_UNIT_PATH.exists():
        return None
    target = cp.unit_target(cp.MISTRAL_5_NANO_UNIT)
    settings = target.get("nano") or {}
    require(
        target.get("target") == TARGET
        and settings.get("window")
        and settings.get("budget"),
        "unknown_profile",
    )
    return settings["window"], settings["budget"]


def lane_stamp(cp, unit):
    if not unit:
        return None
    return stamp(cp.UNIT_PATHS.get(unit) or cp.on_demand_unit_path(unit))


def guards(cp):
    data = cp.collect_box()
    risks = []
    if (data.get("memory_guard") or {}).get("active") != "active":
        risks.append("memory-guard")
    if (data.get("anti_freeze") or {}).get("ms") != 1000 or not data.get("lru_gen"):
        risks.append("anti-freeze")
    return risks


def headroom(cp):
    floor = float(getattr(cp, "MEM_FLOOR_GIB", 3.0))
    return math.ceil(max(floor - 3.0, 0) * 1024)


def build_reserve(cp):
    # Two compile jobs used about 4 GiB on GB10. Allow one further GiB
    # and keep the normal cockpit floor while the current lane is running.
    return 8 * 1024 + headroom(cp)


def memory(
    cp, *, loaded, replacing=None, profile_key=PROFILE, building=False, audio=True
):
    """Use MemAvailable, which already includes reclaimable file cache.

    Only credit a previous engine with a fresh measurement. After it stops we
    check again, with no credit. Never sum CPU and GPU views of unified memory.
    """
    kib = {}
    try:
        for line in cp.ROOM_MEMINFO.read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                kib[key] = int(value.split()[0])
        total, available = (kib[key] // 1024 for key in ("MemTotal", "MemAvailable"))
        # Preserve extra headroom above the normal cockpit floor.
        extra_floor = headroom(cp)
        before_switch = build_reserve(cp) if building else 0
    except (OSError, KeyError, ValueError, OverflowError, TypeError, IndexError) as exc:
        raise Refused("memory_unknown") from exc
    require(0 < available <= total, "memory_unknown")
    released = 0
    if replacing:
        released = None
        with cp.STATE_LOCK:
            gpu = cp.STATE.get("gpu") or {}
        if lanes._recent(gpu.get("ts"), time.time(), 3 * cp.PERIODS["gpu"] + 3):
            procs = (gpu.get("data") or {}).get("procs")
            held = cp.lane_holds_mib(replacing, procs, "ready")[0]
            if type(held) is int and 0 <= held <= total:
                released = held
    needed = AUDIO_MIB if audio else BOX_MIB
    cold = 0
    if not loaded:
        try:
            table = cp.room_table()["units"][cp.MISTRAL_5_NANO_UNIT]
            window, budget = profile_key
            share = cp._NANO_OPTIONS[window]["memory"][budget]
            valid = (
                table["kind"] == "share"
                and type(share) in (float, int)
                and 0 < share <= 1
                and all(
                    type(table[key]) is int and table[key] >= 0
                    for key in ("extra_mib", "images_mib")
                )
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise Refused("memory_unknown") from exc
        require(valid, "memory_unknown")
        base = math.ceil(total * share) + table["extra_mib"]
        # Live sends text. Keep the cockpit's separate image allowance
        # for ordinary Nano clients and test the larger of the two uses.
        # The unit's own preflight also checks space at the actual start.
        cold = base + table["images_mib"]
        # On restore the voice processes are already gone. Use the share
        # of the requested profile, even if a different one is still active.
        needed = max(cold + BOX_MIB, base + needed)
    needed += extra_floor
    fits = min(total, available + (released or 0)) >= needed
    if not fits and released is None and needed <= total:
        fits = None
    if available < before_switch:
        fits = False
    return {
        "beforeSwitch": before_switch,
        "available": available,
        "total": total,
        "reclaim": released or 0,
        "required": needed,
        "cold": cold,
        "fits": fits,
    }


def require_room(room):
    if room.get("beforeSwitch"):
        require(room["available"] >= room["beforeSwitch"], "build_memory")
    require(room["fits"] is not None, "room_unknown")
    require(room["fits"], "memory")


def render_unit(cp, selected):
    # --stage is the installer's read-only renderer, not --switch-stage.
    try:
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder) / "nano"
            subprocess.run(
                [
                    "bash",
                    cp.REPO_DIR / "lanes/install-mistral-5-nano.sh",
                    "--stage",
                    stage,
                    "--profile",
                    *selected,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=12,
            )
            return stage.read_bytes()
    except (subprocess.SubprocessError, OSError) as exc:
        raise Refused("install_unit") from exc


def profile_files(cp, old):
    """A temporary change must be reversible without losing a custom unit."""
    if old == PROFILE:
        return None
    original = render_unit(cp, old)
    require(cp.MISTRAL_5_NANO_UNIT_PATH.read_bytes() == original, "custom_profile")
    target = render_unit(cp, PROFILE)
    return [hashlib.sha256(data).hexdigest() for data in (original, target)]


def first_install_disk(cp):
    # Ask the installer for the actual cache instead of a Library replica.
    content = render_unit(cp, PROFILE).decode()
    caches = cp.rg.cache_dirs(["\n".join(cp._real_unit_lines(content))])
    require(len(caches) == 1, "install_unit")
    root = (
        Path(caches[0])
        / "hub"
        / ("models--" + cp.rg.PIN_MODELS["MISTRAL_5_NANO_REV"].replace("/", "--"))
    )
    mount = cp.rg.mount_of(root)
    space = os.statvfs(mount)
    result = {"mount": mount, "free": space.f_bavail * space.f_frsize}
    cp.nano_load_space(result, root, cp.read_pins()["pins"]["MISTRAL_5_NANO_REV"])
    return result


def same_volume(folder, mount):
    """Compare the nearest existing parent, also on the first install."""
    if not mount:
        return None
    try:
        path = Path(folder)
        while not path.exists() and path.parent != path:
            path = path.parent
        return path.stat().st_dev == os.stat(mount).st_dev
    except OSError:
        return None


def disk(cp, *, home=None, reserve=0):
    unit = cp.MISTRAL_5_NANO_UNIT
    check = (
        cp.load_plan(TARGET)
        if cp.MISTRAL_5_NANO_UNIT_PATH.is_file()
        else first_install_disk(cp)
    )
    need = check.get("need_bytes")
    image = cp.nano_recipe_image_id(cp.en.ENGINES[unit]["unit_image"])
    build = 0 if image else BUILD_BYTES
    size = check.get("free")
    docker = check.get("docker_free")
    shared = check.get("shared_disk")
    fits = None
    combined = []
    if (
        isinstance(need, int)
        and need >= 0
        and isinstance(size, int)
        and (not build or (isinstance(docker, int) and isinstance(shared, bool)))
    ):
        want = need + min(need // 20, 1_000_000_000)
        # Live installs first. Account for files sharing the model or Docker
        # volume before asking for consent. Check real free space again later.
        if reserve and home is not None:
            if same_volume(home, check.get("mount")) is not False:
                want += reserve
                combined.append("weights")
            if build and not shared:
                root = cp.run(
                    ["docker", "info", "--format", "{{.DockerRootDir}}"], timeout=3
                ).strip()
                mount = cp.rg.mount_of(root) if os.path.isabs(root) else None
                if same_volume(home, mount) is not False:
                    combined.append("docker")
        fits = size >= want + (build if shared else 0) and (
            not build or docker >= build + (reserve if "docker" in combined else 0)
        )
    return {
        "newUnit": not cp.MISTRAL_5_NANO_UNIT_PATH.is_file(),
        "weights": need,
        "build": build,
        "free": size,
        "dockerFree": docker,
        "state": check["state"],
        "fits": fits,
        "shared": shared,
        "combined": combined,
        "install": not image
        or check["state"] != "complete"
        or cp.lane_startable(TARGET) is not True,
    }


def snapshot(cp):
    require(not cp.install_running(), "installer_busy")
    require(not cp.pending_present(cp.MISTRAL_5_NANO_UNIT), "pending_update")
    view = lanes._View(cp, None)
    old = view.current
    if old:
        require(old in view.lanes, "other_engine")
        activation = view.activation(old)
        require(not cp.pending_present(old), "pending_update")
    else:
        activation = None
    settings = profile(cp)
    return {
        "unit": old,
        "activation": activation,
        "lane": view.lanes.get(old),
        "old_stamp": lane_stamp(cp, old),
        "profile": settings,
        "nano_stamp": stamp(cp.MISTRAL_5_NANO_UNIT_PATH),
        "off": stamp(cp.CONFIG_DIR / "opencode.off"),
    }


def traffic(cp, unit):
    if not unit:
        return {"requests": 0, "proxy": 0}
    count = lanes.counts(cp, unit)
    return {"requests": count["total"], "proxy": spark_gate.Gate(cp).count()}


def port(cp):
    base = urllib.parse.urlsplit(cp.PROXY_BASE)
    require(
        base.hostname in ("127.0.0.1", "localhost", "::1")
        and base.scheme in ("http", "https")
        and base.username is None
        and base.path in ("", "/")
        and not base.query
        and not base.fragment
        and base.port,
        "proxy_unavailable",
    )
    return base


def local_certificate(cp, proxy):
    # The proxy certificate usually names the box, not 127.0.0.1. Trust
    # just its configured leaf for the one fixed local destination.
    if proxy.scheme != "https":
        return ""
    filename = cp.proxy_unit_bases(include_certificate=True)
    if not filename:
        return ""
    pem = Path(filename).read_text(encoding="ascii")
    leaf = re.search(r"-----BEGIN CERTIFICATE-----[^-]+-----END CERTIFICATE-----", pem)
    require(leaf, "proxy_unavailable")
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf.group())).hexdigest()


def engine(cp):
    """Validate the running container and checkpoint, not just the next unit."""
    nano = cp.MISTRAL_5_NANO_UNIT
    activation = lanes._View(cp, None).activation(nano)
    require(profile(cp) == PROFILE, "profile_changed")
    image = cp.nano_recipe_image_id(cp.en.ENGINES[nano]["unit_image"])
    require(image, "wrong_engine")
    output = cp.run(
        [
            "docker",
            "inspect",
            "--format",
            "{{.Image}}|{{json .Args}}",
            nano.removesuffix(".service"),
        ],
        timeout=5,
    )
    image_id, _, body = output.strip().partition("|")
    require(image_id == image, "wrong_engine")
    args = json.loads(body)
    rev = cp.read_pins()["pins"].get("MISTRAL_5_NANO_REV")
    require(re.fullmatch("[0-9a-f]{40}", rev or ""), "unknown_revision")
    checkpoint = "/checkpoint/snapshots/" + rev
    require(args[:2] == ["/opt/alzeo/start.pyc", checkpoint], "wrong_engine")
    tokens, utilization = cp._NANO.service_values(*PROFILE)
    require(tokens == TOKENS, "profile_changed")
    flags = {
        "--revision": rev,
        "--served-model-name": TARGET,
        "--max-model-len": str(TOKENS),
        "--gpu-memory-utilization": str(utilization),
        "--kv-cache-dtype": "fp8_ds_mla",
    }
    for key, value in flags.items():
        positions = [i for i, arg in enumerate(args) if arg.split("=", 1)[0] == key]
        require(
            len(positions) == 1
            and args[positions[0] : positions[0] + 2] == [key, value],
            "wrong_engine",
        )
    models = cp.http_json(cp.ENGINE_BASE + "/v1/models").get("data", [])
    require(
        len(models) == 1
        and models[0].get("id") == TARGET
        and models[0].get("root") == checkpoint
        and models[0].get("max_model_len") == TOKENS,
        "wrong_engine",
    )
    metrics = lanes._get(cp, "vllm", "/metrics") or ""
    positions = set(
        re.findall(
            r'^vllm:spec_decode_num_verified_tokens_per_pos_total\{[^}\n]*\bposition="(\d+)"',
            metrics,
            re.MULTILINE,
        )
    )
    require(positions == {"0", "1", "2"}, "mtp_unavailable")
    require(
        lanes._View(cp, None).activation(nano) == activation
        and cp.unit_invocation(nano) == activation[2],
        "state_changed",
    )
    return activation


def make(cp, home):
    state = snapshot(cp)
    unit = state["unit"]
    loaded = unit == cp.MISTRAL_5_NANO_UNIT and state["profile"] == PROFILE
    # Do this before quoting a large download. Recheck at switch time in
    # case a user edits the service after reviewing the plan.
    if state["profile"] and state["profile"] != PROFILE:
        profile_files(cp, state["profile"])
    sound = installation(cp, home)
    nano = disk(cp, home=home, reserve=0 if sound["ready"] else sound["required"])
    if loaded:
        require(not nano["install"], "nano_repair")
        engine(cp)
    risks = guards(cp)
    counts = traffic(cp, unit)
    building = bool(nano["build"]) or not sound.get("runtime", sound["ready"])
    ram = memory(
        cp, loaded=loaded, replacing=None if loaded else unit, building=building
    )
    proxy = port(cp)
    try:
        local_certificate(cp, proxy)
    except (OSError, ValueError) as e:
        raise Refused("proxy_unavailable") from e
    require(snapshot(cp) == state, "state_changed")
    public = {
        "lane": state["lane"],
        "profile": state["profile"],
        "loaded": loaded,
        "off": bool(state["off"]),
        "nano": nano,
        "audio": sound,
        "memory": ram,
        "warnings": risks,
        "traffic": counts,
        "dry": cp.DRY_RUN,
    }
    consent = digest(
        [
            state,
            risks,
            sound["ready"],
            sound["download"],
            sound["required"],
            sound["gpu"],
            nano["install"],
            nano["build"],
            nano["weights"],
        ]
    )
    return state, {**public, "consent": consent}

#!/usr/bin/python3 -I
"""box-setting.py : the settings of the box itself that the cockpit's Machine view offers, and nothing else.

    box-setting.py state                       what is set and what the box has, as JSON (no root needed)
    box-setting.py cpu-max 3400|3000|2600|none the highest clock of the processor's cores, in MHz
    box-setting.py anti-freeze on|off          the kernel stops a program rather than let the box freeze when memory runs out
    box-setting.py memory-guard on|off         Alzeo's own guard (lanes/memory-guard.py), a service of its own
    box-setting.py models-disk on|off          the external disk the models are on mounts by itself, at boot and when plugged in
    box-setting.py apply                       set again what was chosen (its unit runs this at each boot)

install-dashboard.sh puts this file in /usr/local/lib/qwen38, where only root can write, and the cockpit's sudoers file allows
each of these lines by its exact words. What is chosen is kept in /etc/qwen38-box.json.

cpu-max: the kernel's own ceiling (scaling_max_freq) of each core, never over what that core can do. A box that serves runs its
model on the GPU: its processor heats most when something is built or many requests are prepared at once.

anti-freeze: Linux's multi-generational LRU keeps the pages used in the last second in memory, and when it cannot, the kernel's
OOM killer ends a program instead (min_ttl_ms, Documentation/admin-guide/mm/multigen_lru.rst). Without it, a box whose memory
runs out reads its own programs from the disk again and again, and stops answering. The kernel picks the program that holds the
most of the box's own memory, a browser or a build as well as a lane's: the GPU's memory is not counted.

models-disk: the line /etc/fstab has for that disk gets nofail (the box starts without it), x-systemd.automount (it is mounted
when a program first asks for it, and again after it was unplugged: from the next boot, as systemd cannot wait for a disk that is
mounted already) and a wait of 30 s. A disk with no line gets one, by its UUID, where it is mounted now. Off gives the line back
as it was, but for nofail, which stays: nothing here leaves a box that does not start without its disk. The file before each
change is kept beside it."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

TEST = os.geteuid() != 0 and os.environ.get("QWEN38_BOX_ROOT")        # a tree of a test's own, never for root
ROOT = Path(TEST or "/")
CPUS, LRU = ROOT / "sys/devices/system/cpu/cpufreq", ROOT / "sys/kernel/mm/lru_gen"
KEPT, FSTAB, UNITS, TOOLS = ROOT / "etc/qwen38-box.json", ROOT / "etc/fstab", ROOT / "etc/systemd/system", ROOT / "usr/bin"
GUARD, BOOT = "qwen38-memory-guard.service", "qwen38-box-settings.service"
CPU_MAX = ("3400", "3000", "2600")
TTL_MS = 1000                      # what the kernel's documentation says usually ends the lags one can see
OPTIONS = ("nofail", "x-systemd.automount", "x-systemd.device-timeout=30s")
SYSTEM = re.compile(r"/(?:|boot(?:/.*)?|usr(?:/.*)?|var(?:/.*)?|etc(?:/.*)?|home)")   # mount points this never touches


def run(tool, *args, check=True):
    # in English whatever the box speaks: what findmnt says of /etc/fstab is read below
    argv = [str(TOOLS / tool), *args]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=60, env={**os.environ, "LC_ALL": "C"})
    if check and r.returncode:
        raise SystemExit(f"{' '.join(argv)}: {(r.stderr or r.stdout).strip() or r.returncode}")
    return r.stdout.strip()


def number(path):
    try:
        return int(path.read_text())
    except (OSError, ValueError):
        return None


def kept():
    try:
        k = json.loads(KEPT.read_text())
    except (OSError, ValueError):
        return {}
    k = k if isinstance(k, dict) else {}
    line = k.get("fstab")
    return {**({"cpu_max": k["cpu_max"]} if k.get("cpu_max") in CPU_MAX else {}), **({"anti_freeze": True} if k.get("anti_freeze") is True else {}),
            **({"fstab": line} if isinstance(line, dict) and set(line) == {"wrote", "was"} and isinstance(line["wrote"], str) else {})}


def keep(**choices):
    """These choices, kept with the others; None forgets one."""
    now = {k: v for k, v in {**kept(), **choices}.items() if v is not None}
    write(KEPT, json.dumps(now) + "\n")
    return now


def write(path, text):
    """Written beside, then put over the file in one step, on the disk before and after, with the rights it had."""
    new = path.with_name(path.name + ".qwen38-new")
    with open(new, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    new.chmod(path.stat().st_mode & 0o777 if path.exists() else 0o644)
    os.replace(new, path)
    folder = os.open(path.parent, os.O_RDONLY)
    os.fsync(folder)
    os.close(folder)


# ── the processor's highest clock ──
def cpus():
    return [p for p in sorted(CPUS.glob("policy*"), key=lambda p: int(p.name[6:])) if number(p / "cpuinfo_max_freq")]


def set_cpu_max(mhz):
    for p in cpus():
        most = number(p / "cpuinfo_max_freq")
        (p / "scaling_max_freq").write_text(str(most if mhz == "none" else max(number(p / "cpuinfo_min_freq") or 0, min(most, int(mhz) * 1000))))


# ── the disk the models are on ──
def fields(line):
    """A line's fields, its options said when it leaves them out."""
    f = line.split()
    return f + ["defaults"] if len(f) == 3 else f


def lines():
    """[(its place in /etc/fstab, its fields, its mount point)] of each line that is one, a mount point without the bar one can
    end it with (/mnt/ssd/ is /mnt/ssd to systemd) and with its spaces."""
    found = []
    for n, ln in enumerate(FSTAB.read_text().splitlines()):
        f = fields(ln)
        if len(f) >= 4 and not f[0].startswith("#"):
            found.append((n, f, os.path.normpath(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), f[1]))))
    return found


def caches():
    """Where the lanes of this box read their models: the folder of the person who asks, and those the lanes' units name."""
    home = Path(TEST or os.path.expanduser("~" + os.environ.get("SUDO_USER", "")))
    named = [home / ".cache" / "huggingface"]
    for unit in sorted(UNITS.glob("qwen38-*.service")):
        text = "\n".join(ln for ln in unit.read_text(errors="replace").splitlines() if not ln.startswith("#"))
        named += [Path(m) for m in re.findall(r"-v (/[^\s:]+):/root/\.cache/huggingface\b|^Environment=HF_HOME=(/\S+)", text, re.M) for m in m if m]
    return list(dict.fromkeys(os.path.realpath(p) for p in named))


def models_disk():
    """The first disk of its models that is not the system's: {"mount", "source", "uuid", "type", "label", "size", "auto": whether
    /etc/fstab has it mounted by itself, "now": whether systemd waits for it already, "boot": whether it is mounted at boot without
    that}. None when there is none, or none this can name."""
    for cache in caches():
        said = run("findmnt", "-J", "-T", cache, "-t", "noautofs", "-o", "TARGET,SOURCE,UUID,FSTYPE,LABEL,SIZE", check=False)
        found = (json.loads(said)["filesystems"][-1:] or [None])[0] if said else None
        if not found or SYSTEM.fullmatch(found["target"]) or not found.get("uuid") or found.get("fstype") not in ("ext4", "xfs", "btrfs", "ext3", "f2fs"):
            continue
        line = next((f for _, f, at in lines() if at == found["target"]), None)      # systemd takes the first
        if not line and "[" in found["source"]:
            continue                                # a folder of a disk (a bind mount, a btrfs subvolume): a line by its UUID would mount another
        options = line[3].split(",") if line else []
        auto = set(OPTIONS[:2]) <= set(options)
        return {"mount": found["target"], "source": found["source"], "uuid": found["uuid"], "type": found["fstype"], "label": found.get("label"),
                "size": found.get("size"), "auto": auto, "boot": bool(line) and "noauto" not in options,
                "now": auto and run("systemctl", "is-active", run("systemd-escape", "-p", "--suffix=automount", found["target"]), check=False) == "active"}
    return None


def faults():
    """How many faults findmnt finds in /etc/fstab. A disk that is not plugged in, or a folder that is not there, is one of the
    owner's, there before and after."""
    return sum(int(n) for n in re.findall(r"(\d+) (?:parse )?errors?\b", run("findmnt", "--verify", "--tab-file", str(FSTAB), check=False)))


def set_models_disk(on):
    disk = models_disk()
    if not disk:
        raise SystemExit("the models are on the system's own disk, or on none this can name: nothing to set")
    text, mine = FSTAB.read_text(), [(n, f) for n, f, at in lines() if at == disk["mount"]]
    if len(mine) > 1:
        raise SystemExit(f"/etc/fstab has {len(mine)} lines for {disk['mount']}: the system reads the first alone. Keep one, then try again")
    all_of_it, was = text.splitlines(), kept().get("fstab") or {}
    if on:
        if mine:
            n, f = mine[0]
            options = [o for o in f[3].split(",") if o not in OPTIONS]
            options += OPTIONS if not any(o.startswith("x-systemd.device-timeout") for o in options) else OPTIONS[:2]      # a wait of the owner's stays theirs
            if set(options) == set(f[3].split(",")):
                return                              # it has them all
            old, new = all_of_it[n], "\t".join([*f[:3], ",".join(options), *(f[4:6] + ["0", "0"])[:2]])
            all_of_it[n] = new
        else:
            old, new = None, "\t".join([f"UUID={disk['uuid']}", re.sub(r"[\s\\]", lambda m: f"\\{ord(m[0]):03o}", disk["mount"]), disk["type"],
                                       f"defaults,noatime,nosuid,nodev,{','.join(OPTIONS)}", "0", "0"])
            all_of_it.append(new)
        changed = {"wrote": new, "was": old}
    else:
        if not disk["auto"]:
            return
        n, f = mine[0]
        if all_of_it[n] == was.get("wrote") and was["was"] is None:
            del all_of_it[n]                        # there was no line before this one
        else:
            before = fields(was["was"] if all_of_it[n] == was.get("wrote") else all_of_it[n])
            options = [o for o in before[3].split(",") if o not in OPTIONS[1:]]
            all_of_it[n] = "\t".join([*before[:3], ",".join(options + ([] if "nofail" in options else ["nofail"])), *before[4:6]])
        changed = None
    before, at_first = FSTAB.with_name(f"fstab.before-qwen38-{time.strftime('%Y%m%d-%H%M%S')}"), faults()
    write(before, text)
    write(FSTAB, "\n".join(all_of_it) + "\n")
    if faults() > at_first:
        write(FSTAB, text)
        raise SystemExit("the system finds a fault in the /etc/fstab this would write, so the one before is back")
    keep(fstab=changed)
    run("systemctl", "daemon-reload")


def set_anti_freeze(on):
    if number(LRU / "min_ttl_ms") is None:
        raise SystemExit("this kernel has no such setting (multi-generational LRU)")
    (LRU / "min_ttl_ms").write_text(str(TTL_MS if on else 0))


def state():
    now = kept()
    chosen = now.get("cpu_max", "none")
    policies = [(number(p / "cpuinfo_max_freq"), number(p / "scaling_max_freq"))
                for p in CPUS.glob("policy[0-9]*")]
    tops = sorted({top // 1000 for top, _ in policies if top}, reverse=True)
    lim = sorted({limit // 1000 for _, limit in policies if limit}, reverse=True)
    # A hand-set ceiling on one core can equal another cluster's hardware
    # maximum. The two sets alone cannot prove it is safe to suggest a cap.
    matches = all(top is not None and top > 0 and limit == (
        top if chosen == "none" else min(top, int(chosen) * 1000)) for top, limit in policies)
    ttl = number(LRU / "min_ttl_ms")
    return {"cpu": {"chosen": chosen, "choices": list(CPU_MAX), "cores_mhz": tops,
                    "limits_mhz": lim, "policies_match": matches} if tops else None,
            "anti_freeze": {"chosen": now.get("anti_freeze", False), "ms": ttl} if ttl is not None else None,
            "memory_guard": {"active": run("systemctl", "is-active", GUARD, check=False), "enabled": run("systemctl", "is-enabled", GUARD, check=False)},
            "models_disk": models_disk()}


def in_the_box(a):
    """The cockpit runs in a sandbox (ProtectSystem=full, its unit), and so does what it starts with sudo: /etc is read-only there,
    to root too. A setting is made in the box's own view of its files, process 1's."""
    if TEST or os.geteuid() != 0 or os.stat("/proc/self/ns/mnt").st_ino == os.stat("/proc/1/ns/mnt").st_ino:
        return
    os.execv("/usr/bin/nsenter", ["nsenter", "--mount=/proc/1/ns/mnt", "/usr/bin/python3", "-I", os.path.abspath(__file__), *a])


def main(a):
    if a == ["state"]:
        print(json.dumps(state()))
        return
    if a == ["apply"]:
        now = kept()
        if now.get("cpu_max"):
            set_cpu_max(now["cpu_max"])
        if now.get("anti_freeze"):
            set_anti_freeze(True)
        return
    if len(a) != 2 or a not in ([["cpu-max", c] for c in (*CPU_MAX, "none")]
                                + [[v, s] for v in ("anti-freeze", "memory-guard", "models-disk") for s in ("on", "off")]):
        raise SystemExit(__doc__.split("\n\n")[1])
    in_the_box(a)
    verb, value = a
    if verb == "models-disk":
        set_models_disk(value == "on")
    elif verb == "memory-guard":
        run("systemctl", "enable" if value == "on" else "disable", "--now", GUARD)
    else:
        if verb == "cpu-max":
            set_cpu_max(value)
            now = keep(cpu_max=None if value == "none" else value)
        else:
            set_anti_freeze(value == "on")
            now = keep(anti_freeze=True if value == "on" else None)
        # set again at each boot, while there is something to set
        run("systemctl", "enable" if now.keys() & {"cpu_max", "anti_freeze"} else "disable", BOOT)
    print(json.dumps(state()))


if __name__ == "__main__":
    main(sys.argv[1:])

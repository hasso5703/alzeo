#!/usr/bin/python3 -I
"""memory-guard.py : the lane that serves gives way before the box runs out of memory.

On a DGX Spark the GPU's memory is the box's: when it runs out, the driver retries without end, the kernel looks for pages to
give back, and the whole machine stops answering until someone holds its power button. No limit prevents it: GPU memory is
charged to no process and to no container, so neither docker's --memory nor the kernel's own OOM killer sees who holds it
(NVIDIA's forum, topics 387182 and 390055). The reference box, 2026-12-25: 87 GiB available, a build started beside an engine,
2.6 GiB thirty seconds later, and nothing after that.

The cockpit already ends the generations under way when less than 3 GiB is left (2 for DeepSeek V4.1, cockpit.py MEM_FLOOR_GIB).
That gives back what a request took. This is for what it does not stop: another program, a build, beside a lane that serves.

What this does: it reads MemAvailable twice a second, ten times when less than 8 GiB is left. Under 1.5 GiB at two readings in a
row, or under 3 GiB (2 for DeepSeek V4.1) and still losing a GiB a second, it stops a lane of Alzeo's: the one that serves, then,
if that was not enough, the ones beside it. It stops it by its control group (cgroup.kill), which asks nothing of docker nor of
the disk. systemd starts the lane again, and its start guard waits for the room it needs. Stopped twice in 30 minutes, it stays
down until a Load: something else is taking the memory, and it would only be stopped again.

What it never does: it stops nothing that is not a lane of Alzeo's, whatever holds the memory. It says who did.

What it cannot do: an engine in the middle of asking the driver for memory may not end when it is told to, and nothing short of
the power button ends it then (topic 390055). It is told before that point, and one that has not ended is said.

It runs as root, from a file only root can write (install-dashboard.sh puts it in /usr/local/lib/qwen38), stays in memory
(mlockall), and speaks to docker on its socket alone, apart from the loop that reads the memory, to know which control group is
whose. Its journal says what it did, and /var/lib/qwen38-memory-guard/events.json keeps it for the cockpit."""
import collections
import ctypes
import json
import os
import re
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path

E = os.environ.get
# the reference box froze at 0.8 to 1 GiB (2026-12-16)
FLOOR_MIB = int(E("QWEN38_GUARD_FLOOR_MIB", "1536"))
# and within 2 s of 2.6 GiB when every core was compiling (2026-12-25): under this, three readings in a row that each lose
# 100 MiB in a tenth of a second. DeepSeek V4.1 goes down to 2.1 GiB in its largest request and comes back.
FALLING_MIB, FALL_MIB = int(E("QWEN38_GUARD_FALLING_MIB", FLOOR_MIB * 2)), 100
FALLING_OF = {"qwen38-deepseek-v41": FALLING_MIB * 2 // 3}
NEAR_MIB = int(E("QWEN38_GUARD_NEAR_MIB", "8192"))
CALM_S, NEAR_S = float(E("QWEN38_GUARD_CALM_S", "0.5")), 0.1
BACK_S, END_S = 3, 10               # how long a lane has to give its memory back before the next one is looked at, and to end once
                                    # it did (an engine that held 80 GiB took more than 3 s, on the reference box)
AGAIN_S = 1800                      # two stops of a lane within this keep it down
BLIND_S = float(E("QWEN38_GUARD_BLIND_S", "30"))        # a docker that has not answered for this long is said
MEMINFO, PROC = E("QWEN38_GUARD_MEMINFO", "/proc/meminfo"), Path(E("QWEN38_GUARD_PROC", "/proc"))
CGROUPS = Path(E("QWEN38_GUARD_CGROUPS", "/sys/fs/cgroup"))
UNITS = Path(E("QWEN38_GUARD_UNITS", "/etc/systemd/system"))
DOCKER = E("QWEN38_GUARD_DOCKER", "/run/docker.sock")
EVENTS = Path(E("QWEN38_GUARD_EVENTS", "/var/lib/qwen38-memory-guard/events.json"))
SYSTEMCTL = E("QWEN38_GUARD_SYSTEMCTL", "/usr/bin/systemctl")
# the lanes beside the one that serves give way after it, in this order
BESIDE = ("qwen38-ocr", "qwen38-clipstral", "qwen38-embed", "qwen38-speech")
# what the unit of a lane runs: its head (v1.70.2), or before that its start guard and its engine
LANE = re.compile(r"/lane-head\.sh |/engine-preflight\.sh qwen38-|--name qwen38-|/launch-flash\.sh")


def available_mib(fd):
    text = os.pread(fd, 4096, 0)
    at = text.index(b"MemAvailable:") + 13
    return int(text[at:text.index(b"kB", at)]) // 1024


def ask(path):
    """What docker answers on its socket, whole within 3 s. Raises OSError or ValueError."""
    end, answer = time.monotonic() + 3, b""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(3)
        s.connect(DOCKER)
        s.sendall(f"GET {path} HTTP/1.0\r\nHost: docker\r\n\r\n".encode())
        while (more := s.recv(65536)):
            answer += more
            s.settimeout(max(0.01, end - time.monotonic()))
    finally:
        s.close()
    head, _, body = answer.partition(b"\r\n\r\n")
    if head.split(None, 2)[1:2] != [b"200"]:
        raise ValueError("docker did not answer 200")
    return json.loads(body)


def lanes():
    """The lanes that have a unit on this box, by name. Nothing else is ever stopped, whatever its name: a container of the
    user's, one that draws the pages of a PDF, the proxy, the cockpit."""
    found = set()
    for unit in UNITS.glob("qwen38-*.service"):
        name = unit.name.removesuffix(".service")
        try:
            if name in BESIDE or LANE.search(unit.read_text(errors="replace")):
                found.add(name)
        except OSError:
            pass
    return found


def group_of(container):
    """The control group of a container, wherever docker's own settings put them: the one that has its id in its name, and that
    the kernel can stop at once. None when there is none."""
    line = next((ln for ln in (PROC / str(ask(f"/containers/{container}/json")["State"]["Pid"]) / "cgroup").read_text().splitlines()
                 if ln.startswith("0::")), "0::/")
    group = CGROUPS / line[3:].lstrip("/")
    return next((g for g in (group, *group.parents) if container in g.name and (g / "cgroup.kill").exists()), None)


class Watch(threading.Thread):
    """Which lanes run, and their control groups, asked apart from the loop that reads the memory: a docker that is short of
    memory too answers late, or never, and the loop has seconds. What it said last holds until it answers again."""

    def __init__(self):
        super().__init__(daemon=True)
        self.lanes, self.cannot, self.near = [], None, False
        self.containers, self.answered = {}, time.monotonic()

    def look(self):
        ours = lanes()
        try:
            self.containers = {c["Names"][0].lstrip("/"): group_of(c["Id"]) for c in ask("/containers/json")
                               if c["Names"][0].lstrip("/") in ours}
            self.answered = time.monotonic()
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            pass
        found = {n: g for n, g in self.containers.items() if g}
        far = [n for n, g in self.containers.items() if not g]
        # a lane that runs without docker holds its engine in its unit's group (a GiB of the box's own memory at least). The
        # unit of a lane in a container holds docker's client alone, and stopping that gives nothing back
        for name in ours - self.containers.keys():
            group = CGROUPS / "system.slice" / f"{name}.service"
            try:
                if int((group / "memory.current").read_text()) >= 1 << 30:
                    found[name] = group
            except (OSError, ValueError):
                pass                                    # it does not run
        self.lanes = sorted(found.items(), key=lambda lane: BESIDE.index(lane[0]) + 1 if lane[0] in BESIDE else 0)
        self.cannot = (f"{far[0]} runs in a control group this system cannot stop at once" if far
                       else "docker does not answer it" if time.monotonic() - self.answered > BLIND_S else None)

    def run(self):
        while True:
            try:
                self.look()
            except Exception as e:  # noqa: BLE001 (said, and tried again: a guard that no longer looks would guard nothing)
                self.cannot = f"it could not look at the lanes ({type(e).__name__})"
            time.sleep(min(1 if self.near else 5, CALM_S * 10))


def ended(group):
    """No process is left in this control group, or it is gone."""
    try:
        return "populated 0" in (group / "cgroup.events").read_text()
    except OSError:
        return True


def stop(group):
    """Every process of a control group, killed by the kernel at once (cgroup v2, Linux 5.14)."""
    fd = os.open(group / "cgroup.kill", os.O_WRONLY)
    try:
        os.write(fd, b"1")
    finally:
        os.close(fd)


def holders(ours):
    """The three largest programs that are not Alzeo's, by what closing them gives back: "cc1plus 41.2 GiB (12 processes)"."""
    held, count = collections.Counter(), collections.Counter()
    for p in PROC.glob("[0-9]*"):
        try:
            # the kernel cuts a name at 15 bytes, in the middle of a character when it has to
            group = (p / "cgroup").read_text(errors="replace")
            if "/qwen38-" in group or any(g in group for g in ours):
                continue
            status = (p / "status").read_text(errors="replace")
            kib = int(re.search(r"^RssAnon:\s+(\d+)", status, re.M)[1])
            name = re.search(r"^Name:\s+(.+)", status, re.M)[1]
        except (OSError, TypeError):
            continue
        held[name] += kib
        count[name] += 1
    return [f"{n} {k / 1048576:.1f} GiB" + (f" ({count[n]} processes)" if count[n] > 1 else "")
            for n, k in held.most_common(3) if k >= 1048576]


def kept():
    """What this kept for the cockpit, the last twenty."""
    try:
        return [e for e in json.loads(EVENTS.read_text())["events"] if isinstance(e, dict) and isinstance(e.get("at"), int)][-20:]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def keep(events, cannot):
    """What it did, and what it cannot do now, written beside and put over the file: the cockpit never reads half of one."""
    try:
        new = EVENTS.with_suffix(".new")
        new.write_text(json.dumps({"events": events[-20:], "cannot": cannot}))
        new.chmod(0o644)
        os.replace(new, EVENTS)
    except OSError as e:
        print(f"memory-guard: could not keep this for the cockpit ({e.strerror})", flush=True)


def after(fd, free, lane, group, watch, cannot):
    """This lane was told to end: what came of it, kept and said. Whether it has ended."""
    at, earlier = int(time.time()), kept()
    print(f"memory-guard: stopped {lane}: {free} MiB available, the box was about to freeze", flush=True)
    told, back = time.monotonic(), False                # its memory comes back as its processes end
    while time.monotonic() - told < (END_S if back else BACK_S) and not (back and ended(group)):
        time.sleep(NEAR_S)
        back = available_mib(fd) >= FLOOR_MIB + 2048
    gone, waited = ended(group), round(time.monotonic() - told)
    others = holders([str(g).removeprefix(str(CGROUPS)) for _, g in watch.lanes])
    held = any(e.get("lane") == lane and at - e["at"] < AGAIN_S for e in earlier)
    keep([*earlier, {"at": at, "lane": lane, "available_mib": free, "others": others, "held": held, "ended": gone}], cannot)
    print(f"memory-guard: {available_mib(fd)} MiB available now. The largest other programs: {', '.join(others) or 'none over 1 GiB'}", flush=True)
    if not gone:
        print(f"memory-guard: {lane} has not ended {waited} s after it was told to", flush=True)
    if held:
        print(f"memory-guard: {lane} stays down, stopped twice in {AGAIN_S // 60} minutes: a Load starts it again", flush=True)
        try:
            subprocess.run([SYSTEMCTL, "stop", "--no-block", f"{lane}.service"], timeout=20, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"memory-guard: systemd could not be told ({e})", flush=True)
    return gone


def main():
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))
    threading.stack_size(256 * 1024)                    # all of it stays in memory
    if ctypes.CDLL(None, use_errno=True).mlockall(3):
        print("memory-guard: could not stay in memory (mlockall refused)", flush=True)
    fd, under, falls, before, stuck, said = os.open(MEMINFO, os.O_RDONLY), 0, 0, 0, set(), None
    refused = {}                                        # why each control group the kernel refused to stop was not, until it ends

    def say(cannot):
        """What it cannot guard, once each time it changes: in its journal, and kept for the cockpit."""
        nonlocal said
        if cannot != said:
            said = cannot
            print(f"memory-guard: {'cannot guard: ' + said if said else 'guards the lane that runs'}", flush=True)
            keep(kept(), said)

    watch = Watch()
    watch.start()
    print(f"memory-guard: watching: a lane of Alzeo's is stopped under {FLOOR_MIB} MiB available", flush=True)
    while True:
        free = available_mib(fd)
        watch.near = free < NEAR_MIB
        stuck = {g for g in stuck if not ended(g)}      # told to end, and not told again until it has
        known = [(n, g) for n, g in watch.lanes if g not in stuck]
        under = under + 1 if free < FLOOR_MIB else 0
        falls = falls + 1 if free < (FALLING_OF.get(known[0][0], FALLING_MIB) if known else 0) and before - free >= FALL_MIB else 0
        before = free
        if under >= 2 or falls >= 3:
            for lane, group in known:
                try:
                    if ended(group):
                        continue
                    stop(group)
                except OSError as e:
                    if not ended(group):                # refused, where a lane that ended by itself is none to stop
                        refused.setdefault(group, f"{lane} could not be stopped ({e.strerror})")
                    continue                            # the next one
                refused.pop(group, None)
                if not after(fd, free, lane, group, watch, next(iter(refused.values()), watch.cannot)):
                    stuck.add(group)
                under, falls = 0, 0
                break
        refused = {g: why for g, why in refused.items() if not ended(g)}
        say(next(iter(refused.values()), watch.cannot))
        time.sleep(NEAR_S if free < NEAR_MIB else CALM_S)


if __name__ == "__main__":
    main()

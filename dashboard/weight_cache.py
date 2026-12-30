"""Preview clean Linux file cache for one complete managed HF revision.

Only local weight files. The caller owns the job lock and checks for users
and transfers. The client never supplies a file name or a byte range.
"""

import ctypes
import os
import re
import secrets
import stat
import sys
import threading
import time
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

MIN_WEIGHT = 16 << 20
MAX_WEIGHT_FILES = 256
MAX_ENTRIES = 4096
MAX_AGE = 90
_PAGE = os.sysconf("SC_PAGE_SIZE")
_REPO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*/[a-zA-Z0-9][a-zA-Z0-9_.-]*")
_BLOB = re.compile(r"\.\./\.\./blobs/([a-f0-9]{64})")


class Unavailable(Exception):
    """Generic on purpose. Never forward a path or a raw OS error to a browser."""


class NoEligibleWeights(Unavailable):
    """The snapshot was readable, but no safetensors shard met the size threshold."""


class Shared(Unavailable):
    """Reclaiming the same inode could disturb another cache."""


class InUse(Unavailable):
    """A running job or another reader prevents this review."""


class Retry(Unavailable):
    """The review could not finish while the inventory was quiet."""


def _check(ok):
    if not ok:
        raise Unavailable()


def _resident(fd, size):
    # Linux 6.5+. A zero length covers the entire file. Do not infer residency
    # from file size, pages removed in the past, or a box-wide Cached value.
    _check(
        sys.platform == "linux"
        and os.uname().machine in ("aarch64", "x86_64")
        and ctypes.sizeof(ctypes.c_long) == 8
        and _PAGE > 0
    )
    # include/uapi/linux/mman.h: cachestat_range and cachestat.
    region = (ctypes.c_uint64 * 2)(0, 0)
    counts = (ctypes.c_uint64 * 5)()
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    _check(libc.syscall(451, fd, ctypes.byref(region), ctypes.byref(counts), 0) == 0)
    cached, dirty, writing = counts[:3]
    _check(dirty == writing == 0 and cached <= (size + _PAGE - 1) // _PAGE)
    return min(size, cached * _PAGE)


def _mount(fd):
    entry = Path(f"/proc/self/fdinfo/{fd}").read_text()
    match = re.search(r"^mnt_id:\s*([0-9]+)$", entry, re.MULTILINE)
    _check(match)
    return match[1]


def _local(mount):
    with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith(mount + " "):
                fs = line.partition(" - ")[2].split()
                return bool(fs and fs[0] in ("ext4", "xfs", "btrfs"))
    return False


@dataclass(frozen=True)
class Snapshot:
    cache: str
    repo: str
    revision: str


@dataclass(frozen=True)
class Preview:
    source: Snapshot
    # Internal only. Bind approval to the same files, including mount and
    # inode, even if the library still lists the same named revision.
    files: tuple
    resident: tuple
    created: float

    @property
    def cached(self):
        return sum(self.resident)


@dataclass(frozen=True)
class Outcome:
    files: int
    requested: int
    before: int
    after: int | None
    interrupted: bool


def managed(registry, pin_models, keep):
    """Only trusted, complete pins from the server's own library."""
    if (
        registry.get("partial")
        or registry.get("pins_lost")
        or not isinstance(registry.get("pins"), dict)
        or not isinstance(registry.get("caches"), list)
    ):
        return
    seen = set()
    for model in registry.get("models", ()):
        name = model.get("repo_id")
        if (
            not model.get("managed")
            or model.get("active") != 0
            or model.get("incomplete") != 0
            or not isinstance(model.get("cache"), str)
            or model["cache"] not in registry["caches"]
            or not isinstance(name, str)
            or name in keep
            or not _REPO.fullmatch(name)
        ):
            continue
        for rev in model.get("revisions", ()):
            if (
                rev.get("status") != "pinned"
                or rev.get("complete") is not True
                or not isinstance(rev.get("pin"), str)
                or pin_models.get(rev["pin"]) != name
                or not isinstance(rev.get("rev"), str)
                or registry["pins"].get(rev["pin"]) != rev["rev"]
                or not re.fullmatch(r"[a-f0-9]{40}", rev["rev"])
            ):
                continue
            src = Snapshot(model["cache"], name, rev["rev"])
            if src not in seen:
                seen.add(src)
                yield src


def _stamp(fd, mount):
    s = os.fstat(fd)
    if s.st_nlink > 1:
        raise Shared()
    _check(
        stat.S_ISREG(s.st_mode)
        and s.st_uid == os.geteuid()
        and s.st_nlink == 1
        and s.st_size > 0
        and not s.st_mode & stat.S_IWOTH
        and _mount(fd) == mount
    )
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, mount)


def _flat_shards(snapshot, mount):
    """Allow metadata directories, but never offer just part of a weight tree."""
    names = []
    remaining = MAX_ENTRIES

    def scan(parent, depth):
        nonlocal remaining
        _check(depth <= 8)
        with os.scandir(parent) as entries:
            for item in entries:
                remaining -= 1
                _check(remaining >= 0)
                if item.name.endswith(".safetensors"):
                    _check(depth == 0 and item.is_symlink())
                    names.append(item.name)
                elif item.is_dir(follow_symlinks=False):
                    fd = os.open(item.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 dir_fd=parent)
                    try:
                        _check(_mount(fd) == mount)
                        scan(fd, depth + 1)
                    finally:
                        os.close(fd)

    scan(snapshot, 0)
    return names


@contextmanager
def _weights(source):
    root = Path(source.cache)
    _check(
        root.is_absolute()
        and root.anchor == "/"
        and ".." not in root.parts
        and len(root.parts) <= 64
        and _REPO.fullmatch(source.repo)
        and re.fullmatch(r"[a-f0-9]{40}", source.revision)
    )
    with ExitStack() as stack:

        def opened(name, parent=None, directory=True):
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
            fd = os.open(name, flags | (os.O_DIRECTORY if directory else 0), dir_fd=parent)
            stack.callback(os.close, fd)
            return fd

        cache = opened("/")
        for component in root.parts[1:]:
            cache = opened(component, cache)
        hub = opened("hub", cache)
        repo = opened("models--" + source.repo.replace("/", "--"), hub)
        blobs = opened("blobs", repo)
        snap = opened(source.revision, opened("snapshots", repo))
        mount = _mount(blobs)
        _check(_local(mount) and _mount(snap) == mount)
        files = {}
        for entry in _flat_shards(snap, mount):
            link = _BLOB.fullmatch(os.readlink(entry, dir_fd=snap))
            _check(link)
            name = link[1]
            if name in files:
                continue
            _check(len(files) < MAX_WEIGHT_FILES)
            info = os.stat(name, dir_fd=blobs, follow_symlinks=False)
            _check(stat.S_ISREG(info.st_mode))
            fd = opened(name, blobs, False)
            stamp = _stamp(fd, mount)
            _check(stamp[:2] == (info.st_dev, info.st_ino))
            files[name] = (fd, stamp)
        rows = [(k, fd, stamp) for k, (fd, stamp) in sorted(files.items()) if stamp[2] >= MIN_WEIGHT]
        if not rows:
            raise NoEligibleWeights()
        yield rows


def _read(fd, expected):
    _check(_stamp(fd, expected[-1]) == expected)
    value = _resident(fd, expected[2])
    _check(_stamp(fd, expected[-1]) == expected)
    return value


@contextmanager
def _no_paths():
    # A revision can disappear or change between preview and approval.
    # Return the same unavailable result without exposing filesystem paths.
    try:
        yield
    except OSError:
        raise Unavailable() from None


def preview(source):
    with _no_paths(), _weights(source) as rows:
        amount = tuple(_read(fd, meta) for _, fd, meta in rows)
        return Preview(source, tuple((name, meta) for name, _, meta in rows), amount, time.monotonic())


def release(plan, idle):
    with _no_paths():
        return _release(plan, idle)


def _release(plan, idle):
    """A best-effort request. A successful syscall can reclaim zero pages."""
    _check(0 <= time.monotonic() - plan.created < MAX_AGE and plan.cached > 0 and idle())
    with _weights(plan.source) as rows:
        _check(plan.files == tuple((k, meta) for k, _, meta in rows))
        initial = [_read(fd, meta) for _, fd, meta in rows]
        _check(len(initial) == len(plan.resident) and all(a <= b for a, b in zip(initial, plan.resident)))
        asked = 0
        interrupted = False
        for (_, fd, meta), limit in zip(rows, initial):
            if not limit:
                continue
            try:
                _check(idle())
                now = _read(fd, meta)
                _check(now <= limit)
                if now:
                    os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
                    asked += 1
            except (OSError, Unavailable):
                interrupted = True
                break
        try:
            after = sum(_read(fd, meta) for _, fd, meta in rows)
        except (OSError, Unavailable):
            after = None
        return Outcome(len(rows), asked, sum(initial), after, interrupted)


# Only offer a substantial amount of known, clean file cache. A falling
# MemFree alone is expected when Linux caches reads.
MIN_OFFER = 256 << 20
MIN_HINT = 8 << 30


def quiet_units(output, units):
    """Require a complete reply, no pending start, stop or restart."""
    seen = set()
    for block in output.strip().split("\n\n"):
        row = dict(s.split("=", 1) for s in block.splitlines() if "=" in s)
        if not row.get("Id") or row["Id"] in seen or row.get("Job") != "":
            return False
        state = (row.get("LoadState"), row.get("ActiveState"), row.get("SubState"))
        if state not in {("loaded", "inactive", "dead"), ("not-found", "inactive", "dead"),
                         ("loaded", "failed", "failed")}:
            return False
        seen.add(row["Id"])
    return bool(seen) and seen == set(units)


def candidate(sources, *, available, reviewing):
    """Choose one revision from trusted inventory. Never partially approve a file set."""
    offers = []
    unknown = shared = False
    for src in sources:
        if not reviewing():
            raise Retry()
        try:
            plan = preview(src)
        except NoEligibleWeights:
            continue
        except Shared:
            shared = True
            continue
        except Unavailable:
            unknown = True
            continue
        if plan.cached >= MIN_OFFER:
            offers.append(plan)
    for plan in sorted(offers, key=lambda p: p.cached, reverse=True):
        if not reviewing():
            raise Retry()
        if available(plan):
            return plan
    if offers:
        raise InUse()
    if shared:
        raise Shared()
    if unknown:
        raise Unavailable()
    return None


class Reviews:
    """Bound the number of short-lived choices from open cockpit tabs."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pending = {}

    def _expire(self):
        now = time.monotonic()
        self._pending = {k: v for k, v in self._pending.items() if 0 <= now - v.created < MAX_AGE}

    def show(self, plan):
        with self._lock:
            self._expire()
            ttl = int(MAX_AGE - (time.monotonic() - plan.created))
            _check(0 < ttl <= MAX_AGE and plan.cached >= MIN_OFFER)
            key = secrets.token_hex(12)
            if len(self._pending) >= 4:
                self._pending.pop(next(iter(self._pending)))
            self._pending[key] = plan
            return {"preview": key, "seconds": ttl, "repo": plan.source.repo,
                    "files": len(plan.files), "cached": plan.cached}

    def keys(self):
        with self._lock:
            self._expire()
            return tuple(self._pending)

    def take(self, key):
        with self._lock:
            self._expire()
            _check(key in self._pending)
            plan = self._pending[key]
            self._pending.clear()
            return plan


def idle_inventory(state, wall, units):
    """Use recent, complete samples in addition to the fresh service check."""
    def sample(name, age):
        row = state.get(name)
        if not isinstance(row, dict):
            return {}
        at, data = row.get("ts"), row.get("data")
        if (type(at) not in (int, float) or not 0 <= wall - at <= age
                or not isinstance(data, dict) or data.get("error")):
            return {}
        return data

    gpu, life = sample("gpu", 6), sample("lifecycle", 6)
    if gpu.get("procs") != [] or gpu.get("smi") is not None or life.get("orphans") != []:
        return False
    engines = life.get("engines")
    if not isinstance(engines, dict) or not units or set(engines) != set(units):
        return False
    if not all(isinstance(e, dict) and e.get("state") in ("stopped", "failed")
               and not e.get("restarting") for e in engines.values()):
        return False
    update = sample("update", 90)
    return bool(update) and not update.get("install_running")


def after_stop(machine, box, wall):
    """Only consider a hint after an actual recent stop and recovery."""
    event, mem = box.get("guard_last"), machine.get("mem")
    if not isinstance(event, dict) or not isinstance(mem, dict) or event.get("ended") is not True:
        return None
    at, free_at_stop = event.get("at"), event.get("available_mib")
    if (type(at) is not int or not 0 <= wall - at < 600
            or type(free_at_stop) is not int or not 0 < free_at_stop < 3072):
        return None
    total, avail, free, cached, dirty = (mem.get(k) for k in ("MemTotal", "MemAvailable", "MemFree", "Cached", "Dirty"))
    if not all(type(v) is int and v >= 0 for v in (total, avail, free, cached, dirty)):
        return None
    if (free < avail <= total and 0 < free <= total // 4 and MIN_HINT <= avail
            and cached - dirty >= MIN_HINT and free + cached <= total):
        return at
    return None

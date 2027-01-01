"""Explicit, resumable preparation of the optional Live runtime (Unix, user space)."""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import platform
import re
import secrets
import shutil
import stat
import time
import signal
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

import live_client
from assets import (
    GIB,
    MODULES,
    PreparationError,
    Seals,
    acquire,
    atomic_json,
    content_id,
    digest,
    fingerprint,
    kept_copy,
    manifest,
    scratch,
    sweep,
    verified,
)
from build_native import compile_native

PARALLEL = 3
TOOL_PATH = "/usr/local/cuda/bin:/usr/bin:/bin"
# Model pack and native runtime are versioned apart: one never forces redoing the other.
PACK = "pack-" + content_id(manifest()["models"])[:16]
# Folders prepare() sweeps. leftovers() credits nothing outside them and recover().
SWEPT = (PACK, "inputs")
# Keeps status well inside the cockpit timeout. A cut scan only credits less.
SCAN_SECONDS = 4.0
CUDA_LIB = Path("/usr/local/cuda/targets/sbsa-linux/lib")
PYTHON = "python3.12"
INTERPRETERS = ("env/bin/python", "tts/bin/python")
SEALED = ("env/pyvenv.cfg", "tts/pyvenv.cfg", "native/tiny.so", "native/verify.so")
FAILED = "Live preparation failed. Check free space, dependencies and connection, then retry."


def runtime_id(gpu):
    """Build sources by pinned SHA-256 plus the local recipe. Model pins stay out."""
    recipe = ("asr.cpp", "build_native.py", *(k + ".txt" for k in MODULES))
    data = "layout-2" + content_id(manifest()["build"])
    data += "".join(digest(HERE / f) for f in recipe)
    return ("cuda-" if gpu else "cpu-") + hashlib.sha256(data.encode()).hexdigest()[:20]


def platform_status():
    missing = []
    if (
        sys.version_info[:2] != (3, 12)
        or sys.platform != "linux"
        or platform.machine() != "aarch64"
    ):
        missing.append("DGX OS with Python 3.12 (Arm64)")
    for tool in ("cmake", "ninja", "g++", "curl"):
        if not shutil.which(tool, path=TOOL_PATH):
            missing.append({"ninja": "ninja-build"}.get(tool, tool))
    if any(not importlib.util.find_spec(n) for n in ("venv", "ensurepip")):
        missing.append("python3.12-venv")
    gpu = bool(shutil.which("nvcc", path=TOOL_PATH) and (CUDA_LIB / "libcudart.so.13").exists())
    return missing, gpu


def read(path):
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def existing(path):
    while not path.exists():
        path = path.parent
    return path


def free(path):
    return shutil.disk_usage(existing(path)).free


def device(path):
    """The device whose free space free(path) reports."""
    return os.stat(existing(path)).st_dev


def relative(name):
    return isinstance(name, str) and not Path(name).is_absolute() and ".." not in Path(name).parts


def interpreter(link):
    """A venv link to the distribution Python: any executable 3.12.x will do."""
    python = Path(os.path.realpath(link))
    return python.name == PYTHON and python.is_file() and os.access(python, os.X_OK)


def runtime(home, gpu):
    """Only sealed, complete installs are selectable. Never pick up staging output.

    Release files keep their fingerprint, native libraries included. The venv links
    to the distribution interpreter are checked by value and minor version only, so
    a 3.12.x update of the distribution does not force a rebuild."""
    version = runtime_id(gpu)
    state = read(home / (version + ".json"))
    name, files, links = state.get("release"), state.get("files"), state.get("links")
    if (
        not isinstance(name, str)
        or not name.startswith(version + "-")
        or Path(name).name != name
        or not isinstance(files, dict)
        or not isinstance(links, dict)
        or not all(n in files for n in SEALED)
        or not all(n in links for n in INTERPRETERS)
        or not all(map(relative, [*files, *links]))
    ):
        return None
    target = home / name
    if target.is_symlink() or not target.is_dir():
        return None
    digests = state.get("digests", {})
    if not isinstance(digests, dict):
        return None
    try:
        for path, fp in files.items():
            if fingerprint(target / path) != fp:
                # A restore or metadata change can leave every byte intact.
                # Older seals have no digest, so keep their exact-match rule.
                if not isinstance(fp, list) or len(fp) != 5 or not digests.get(path):
                    return None
                if verified(target / path, {"size": fp[2], "sha256": digests[path]}) is None:
                    return None
        for path, value in links.items():
            if os.readlink(target / path) != value or not interpreter(target / path):
                return None
        return target
    except (OSError, TypeError, PreparationError):
        return None


def inspect(home, speech, *, full=False, reclaim=True):
    """A read-only plan. Only files sealed for their pin that still match count as
    present ('full' rereads them). reuse requires a hash match.

    'required' is the additional space Live needs on the same volume as home.
    It credits the 'reclaimable' leftovers prepare() removes before its own check;
    prepare() itself passes reclaim=False and measures after the real cleanup."""

    missing, gpu = platform_status()
    active = runtime(home, gpu)
    if not gpu and (CUDA_LIB / "libcudart.so.13").is_file():
        # A previously built CUDA runtime can outlive the optional compiler.
        cuda = runtime(home, True)
        if cuda:
            active, gpu = cuda, True
    pin = manifest()
    models = Seals(home / PACK)
    rows = {}
    total = 0
    packed = []
    installed = True
    for spec in pin["models"]:
        row = rows.setdefault(
            spec["id"],
            {
                "id": spec["id"],
                "license": spec["license"],
                "size": 0,
                "reuse": 0,
                "download": 0,
            },
        )
        row["size"] += spec["size"]
        if models.ok(spec, full=full):
            continue
        installed = False
        if spec.get("reuse"):
            candidate = speech / spec["reuse"]
            try:
                if (
                    candidate.is_file()
                    and candidate.stat().st_size == spec["size"]
                    and verified(candidate, spec)
                ):
                    row["reuse"] += spec["size"]
                    continue
            except OSError:
                pass
        if kept_copy(models.root, spec) is not None:
            # the same file in an older pack: linked, no download and no space (the update of v1.79.0 refused to
            # prepare on a box short of space that needed none: CodeRabbit review)
            row["reuse"] += spec["size"]
            continue
        total += spec["size"]
        if "compressed" in spec:
            packed.append(spec["compressed"]["size"])
        row["download"] += spec.get("compressed", spec)["size"]
    native = archives = 0
    if not active:
        inputs = Seals(home / "inputs")
        native = sum(pin["wheels"][n] for n in MODULES if n != "acceleration" or gpu)
        for spec in pin["build"]:
            if not inputs.ok(spec, full=full):
                archives += spec["size"]
                native += spec.get("compressed", spec)["size"]
                if "compressed" in spec:
                    packed.append(spec["compressed"]["size"])
    oc = live_client.plan(home, Path.home() / ".opencode/bin/opencode", full=full)
    download = oc["download"] + native + sum(r["download"] for r in rows.values())
    if active:
        # A working installation no longer needs the build tools.
        missing = [
            m for m in missing if m not in ("cmake", "ninja-build", "g++", "python3.12-venv")
        ]
    if not download:
        missing = [m for m in missing if m != "curl"]
    # Measure free before the scan: space freed in between is missed, never counted twice.
    space = free(home)
    # Up to PARALLEL archives coexist with their decompressed outputs.
    # Build inputs stay on disk. Allow separate space for compiler, wheels and build.
    need = (
        oc["required"]
        + total
        + sum(sorted(packed)[-PARALLEL:])
        + archives
        + (0 if active else (7 if gpu else 4) * GIB)
    )
    spare = leftovers(home)[0] if reclaim and need else 0
    return {
        "client": oc,
        "models": list(rows.values()),
        "ready": bool(active and installed and oc["ready"]),
        "runtime": bool(active),
        "gpu": gpu,
        "missing": missing,
        "free": space,
        "native": native,
        "download": download,
        "reclaimable": spare,
        # Net of the cleanup prepare() runs first. Never negative: the credit
        # only exists if Live preparation runs, so it never pays for other work.
        "required": max(0, need - spare),
    }


def worker_env(release):
    return {
        "HOME": str(Path.home()),
        "PATH": TOOL_PATH,
        "LANG": "C.UTF-8",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "TOKENIZERS_PARALLELISM": "false",
        "LD_LIBRARY_PATH": f"{release}/ortgpu/nvidia/cudnn/lib:{CUDA_LIB}",
    }


def install_python(release, stage, gpu, progress=print, wheelhouse=None):
    """Keep the two CPU ONNX distributions and CUDA wheel out of each other's paths."""
    base = worker_env(release)
    base.update(HOME=str(stage), TMPDIR=str(stage))

    def run(*cmd):
        subprocess.run(
            cmd,
            cwd=stage,
            env=base,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def packages(python, component, *extra):
        progress("Installing " + component + " libraries")
        offline = () if wheelhouse is None else ("--no-index", "--find-links", str(wheelhouse))
        run(
            python,
            "-IBm",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--no-cache-dir",
            "--no-compile",
            "--require-hashes",
            "--no-deps",
            "--only-binary=:all:",
            "--no-input",
            "--retries",
            "4",
            "--timeout",
            "90",
            *offline,
            *extra,
            "-r",
            HERE / (component + ".txt"),
        )

    for name, pin in (("env", "runtime"), ("tts", "synthesis")):
        path = release / name
        run(sys.executable, "-IBm", "venv", path)
        packages(path / "bin/python", pin)
    if gpu:
        packages(release / "tts/bin/python", "acceleration", "--target", release / "ortgpu")


def probe(release, gpu):
    env = worker_env(release)
    tests = [
        (
            "env",
            (
                "import numpy,tokenizers,aiohttp,onnxruntime; import ctypes,sys;"
                "ctypes.CDLL(sys.argv[1]); ctypes.CDLL(sys.argv[2])"
            ),
        ),
        ("tts", "import numpy,onnxruntime,kokoro_onnx,misaki.espeak"),
    ]
    if gpu:
        tests.append(
            (
                "tts",
                (
                    "import sys; sys.path.insert(0,sys.argv[3]); import onnxruntime as rt;"
                    "assert 'CUDAExecutionProvider' in rt.get_available_providers()"
                ),
            )
        )
    for env_name, code in tests:
        subprocess.run(
            [
                release / env_name / "bin/python",
                "-IBc",
                code,
                release / "native/tiny.so",
                release / "native/verify.so",
                release / "ortgpu",
            ],
            cwd=release,
            env=env,
            check=True,
            timeout=75,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def seal(home, release, gpu):
    probe(release, gpu)
    links = {}
    for name in INTERPRETERS:
        link = release / name
        if not link.is_symlink() or not interpreter(link):
            raise PreparationError("Live requires the system Python 3.12")
        links[name] = os.readlink(link)
    watched = [release / "env/pyvenv.cfg", release / "tts/pyvenv.cfg"]
    watched.extend((release / "native").glob("*.so*"))
    if gpu:
        watched.append(release / "ortgpu/onnxruntime/__init__.py")
    files, digests = {}, {}
    for path in watched:
        name = str(path.relative_to(release))
        files[name] = fingerprint(path)
        digests[name] = digest(path)
        if files[name] != fingerprint(path):
            raise PreparationError("Live files changed during setup")
    atomic_json(
        home / (runtime_id(gpu) + ".json"),
        {"release": release.name, "files": files, "digests": digests, "links": links},
    )


@contextlib.contextmanager
def lock(home):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (home / "prepare.lock").open("a") as stream:
        # A status probe (idle) holds a shared lock for microseconds: wait it out.
        for pause in (0.05, 0.1, 0.2, 0.4, None):
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if pause is None:
                    raise PreparationError("Live preparation is already running") from None
                time.sleep(pause)
        yield


def doomed(home):
    """The trees recover() removes, or None without a valid marker. Read-only."""
    name = read(home / ".preparing.json").get("release")
    if not isinstance(name, str) or not re.fullmatch(r"(cuda|cpu)-[0-9a-f]{20}-[0-9a-f]{16}", name):
        return None
    state = home / (name.rsplit("-", 1)[0] + ".json")
    trees = []
    # A kill may have arrived just after the atomic commit. In doubt keep it.
    current = read(state).get("release")
    other = (
        isinstance(current, str)
        and current != name
        and re.fullmatch(re.escape(name.rsplit("-", 1)[0]) + "-[0-9a-f]{16}", current)
    )
    if not os.path.lexists(state) or other:
        trees.append(home / name)
    trees.append(home / ("build-" + name))
    return [t for t in trees if t.is_dir() and not t.is_symlink()]


def recover(home):
    """Clean up only a recorded, incomplete build. Keep all sealed runtimes."""
    trees = doomed(home)
    if trees is None:
        return
    for tree in trees:
        shutil.rmtree(tree)
    (home / ".preparing.json").unlink(missing_ok=True)


def idle(home):
    """No preparation holds the lock right now. Read-only: never creates the file."""
    try:
        fd = os.open(home / "prepare.lock", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return False
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)  # drops the shared lock at once


def leftovers(home):
    """(bytes, paths) that recover() and sweep() would give back to the volume
    free(home) reports. Read-only and conservative: regular files on that device
    only, links never followed, each inode once and only when all its links are in
    the set. Nothing while a preparation holds the lock, before or after the scan."""
    none = 0, frozenset()
    if not idle(home):
        return none
    try:
        dev = device(home)
    except OSError:
        return none
    deadline = time.monotonic() + SCAN_SECONDS
    inodes = {}  # st_ino: [highest st_nlink seen, allocated bytes, paths]

    def count(path):
        try:
            info = os.lstat(path)
        except OSError:
            return  # removed meanwhile
        if stat.S_ISREG(info.st_mode) and info.st_dev == dev:
            entry = inodes.setdefault(info.st_ino, [0, info.st_blocks * 512, set()])
            entry[0] = max(entry[0], info.st_nlink)
            entry[2].add(os.fspath(path))

    def descend(top):
        # Same reach as shutil.rmtree, which never follows links. Other devices
        # give nothing back to this volume.
        folders = [top]
        while folders and time.monotonic() < deadline:
            folder = folders.pop()
            try:
                info = os.lstat(folder)
                if not stat.S_ISDIR(info.st_mode) or info.st_dev != dev:
                    continue
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if time.monotonic() >= deadline:
                            return
                        if entry.is_dir(follow_symlinks=False):
                            folders.append(entry.path)
                        else:
                            count(entry.path)
            except OSError:
                continue

    try:
        for top in doomed(home) or ():
            descend(top)
        for name in SWEPT:
            for item in scratch(home / name):
                if time.monotonic() >= deadline:
                    break
                count(item)
    except OSError:
        pass  # what was counted so far still holds
    credited = [e for e in inodes.values() if len(e[2]) >= e[0]]
    if not idle(home):
        return none
    return sum(e[1] for e in credited), frozenset(p for e in credited for p in e[2])


@contextlib.contextmanager
def workspace(home, gpu):
    name = runtime_id(gpu) + "-" + secrets.token_hex(8)
    stage = home / ("build-" + name)
    release = home / name
    if stage.exists() or release.exists():
        raise PreparationError("Live workspace already exists")
    atomic_json(home / ".preparing.json", {"release": name})
    try:
        stage.mkdir(mode=0o700)
        yield stage, release
    finally:
        recover(home)


def require_build_memory():
    """Recheck the current host after downloads, without counting an eventual unload."""
    required = int(os.environ.get("ALZEO_LIVE_BUILD_MIB", "8192"))
    values = Path("/proc/meminfo").read_text().splitlines()
    for line in values:
        if line.startswith("MemAvailable:") and int(line.split()[1]) >= required * 1024:
            return
    raise PreparationError("Live build needs more available memory")


def collect(folder, items, speech, progress):
    """Each file is sealed once verified, so a cut keeps the finished ones."""
    seals = Seals(folder)
    pool = concurrent.futures.ThreadPoolExecutor(PARALLEL)
    try:
        jobs = pool.map(lambda x: acquire(folder, x, speech, seal=seals), items)
        for spec, result in zip(items, jobs):
            progress(spec["id"] + " " + result)
    finally:
        # Keep the preparation lock until writers have stopped. After a
        # cancellation, never send a download that was still queued.
        pool.shutdown(wait=True, cancel_futures=True)
    stored = Seals(folder)
    if not all(stored.ok(spec) for spec in items):
        raise PreparationError("Live verification failed. Retry preparation.")


def prepare(home, speech, progress=print):
    with lock(home):
        recover(home)
        models = home / PACK
        inputs = home / "inputs"
        for name in SWEPT:
            sweep(home / name)  # partial downloads of a killed run
        # Real figures under the lock, after the cleanup itself: no credit here.
        info = inspect(home, speech, full=True, reclaim=False)

        if info["missing"]:
            raise PreparationError("Missing Live prerequisites: " + ", ".join(info["missing"]))
        if info["required"] > info["free"]:
            raise PreparationError("Not enough disk space for Live")
        if info["ready"]:
            return
        gpu = info["gpu"]
        pin = manifest()
        with workspace(home, gpu) as (stage, release):
            if not info["client"]["ready"]:
                progress("Preparing OpenCode " + live_client.VERSION + " for Live")
                live_client.ensure(home, Path.home() / ".opencode/bin/opencode", stage=stage)

            collect(models, pin["models"], speech, progress)
            if not info["runtime"]:
                collect(inputs, pin["build"], speech, progress)
                require_build_memory()
                release.mkdir(mode=0o700)
                install_python(release, stage, gpu, progress)
                require_build_memory()
                compile_native(inputs, stage, release / "native", gpu=gpu, progress=progress)
                seal(home, release, gpu)
        if not inspect(home, speech)["ready"]:
            raise PreparationError("Check Live and retry preparation")


def json_stdout():
    """fd 1 becomes stderr for everything else (pip, cmake, rustc, stray prints).
    Only the returned stream, the original stdout, carries JSON lines."""
    sys.stdout.flush()
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    return out


def emit(out, payload):
    out.write(json.dumps(payload, allow_nan=False) + "\n")
    out.flush()


class UsageError(Exception):
    """Raised instead of argparse's text output and exit."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError(message)


def main(argv=None, out=None):
    os.umask(0o077)
    if out is None:
        out = json_stdout()
    parser = Parser(add_help=False)
    parser.add_argument("action", choices=("status", "prepare"))
    parser.add_argument("--home", type=Path, required=True)
    parser.add_argument("--speech", type=Path, required=True)
    try:
        args = parser.parse_args(argv)
        home = args.home.resolve()
        speech = args.speech.resolve()
        if args.action == "prepare":
            prepare(home, speech, lambda text: emit(out, {"step": text}))
        emit(out, inspect(home, speech))
        return 0
    except UsageError:
        emit(out, {"error": "Invalid Live command"})
        return 2
    except PreparationError as error:
        emit(out, {"error": str(error)})
    except KeyboardInterrupt:
        emit(out, {"error": "Live preparation was interrupted. Retry to resume."})
        return 130
    except Exception:  # noqa: BLE001 (report a stable error to the cockpit at this process boundary)
        emit(out, {"error": FAILED})
    return 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(main())

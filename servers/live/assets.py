"""Data and native source pins for Alzeo Live. No downloads at import time."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import threading
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
GIB = 1024**3
MODULES = ("runtime", "synthesis", "acceleration")
SEALS = "verified.json"
# Scratch names of acquire() and atomic_json(): "." + token_hex(12) + ".part" or ".gz".
SCRATCH = re.compile(r"\.[0-9a-f]{24}\.(?:part|gz)")


class PreparationError(Exception):
    """Short, displayable failure without a URL, a local path or command output."""


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest():
    doc = json.loads((HERE / "assets.json").read_text())
    seen = set()
    if doc.get("format") != 1 or not doc["models"] or not doc["build"]:
        raise PreparationError("Unsupported Live manifest")
    for item in doc["models"] + doc["build"]:
        p = PurePosixPath(item["path"])
        if (
            not p.parts
            or p.is_absolute()
            or ".." in p.parts
            or p in seen
            or p == PurePosixPath(SEALS)
        ):
            raise PreparationError("Unexpected Live asset name")
        seen.add(p)
        if "reuse" in item and Path(item["reuse"]).name != item["reuse"]:
            raise PreparationError("Unexpected Speech asset name")
        url = urlsplit(item["url"])
        if (
            url.scheme != "https"
            or url.netloc
            not in {
                "huggingface.co",
                "github.com",
                "raw.githubusercontent.com",
                "codeload.github.com",
                "static.rust-lang.org",
            }
            or url.query
            or url.fragment
        ):
            raise PreparationError("Unexpected Live asset source")
        for spec in (item, item.get("compressed", item)):
            if (
                not isinstance(spec["size"], int)
                or spec["size"] < 1
                or len(bytes.fromhex(spec["sha256"])) != 32
            ):
                raise PreparationError("Incomplete Live asset pin")
    wheels = doc.get("wheels")
    if (
        not isinstance(wheels, dict)
        or set(wheels) != set(MODULES)
        or not all(type(v) is int and v > 0 for v in wheels.values())
    ):
        raise PreparationError("Incomplete Live wheel pin")
    return doc


def content_id(items) -> str:
    """What lands on disk: path, size and SHA-256. URL, label or license edits keep it."""
    rows = sorted([i["path"], i["size"], i["sha256"]] for i in items)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def fingerprint(path: Path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise PreparationError("Expected a regular Live asset")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def verified(path: Path, spec: dict, previous=None):
    """A changed inode, size, ctime or mtime requires reading the whole file again."""
    try:
        before = fingerprint(path)
        if (
            before[2] == spec["size"]
            and (before == previous or digest(path) == spec["sha256"])
            and before == fingerprint(path)
        ):
            return before
    except (OSError, PreparationError):
        pass
    return None


def settle(path: Path, spec: dict, before):
    """rename(2) may move ctime only. Same device, inode, size and mtime keep the hash."""
    try:
        after = fingerprint(path)
    except (OSError, PreparationError):
        return None
    return after if after[:4] == before[:4] else verified(path, spec)


def download(url: str, dest: Path, size: int):
    # The URL is from the distribution. No provider keys, cookies or curlrc.
    try:
        subprocess.run(
            [
                "curl",
                "-q",
                "--fail",
                "--silent",
                "--location",
                "--proto",
                "=https",
                "--proto-redir",
                "=https",
                "--retry",
                "3",
                "--connect-timeout",
                "18",
                "--speed-limit",
                "512",
                "--speed-time",
                "90",
                "--max-filesize",
                str(size),
                "--output",
                str(dest),
                url,
            ],
            stdin=subprocess.DEVNULL,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise PreparationError("Live download failed. Check connectivity and retry.") from exc


def sync_dir(folder: Path):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_json(path: Path, payload):
    tmp = path.with_name("." + secrets.token_hex(12) + ".part")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(payload, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def copy_gzip(source: Path, output: Path, length: int):
    with gzip.open(source, "rb") as f, output.open("xb") as out:
        while piece := f.read(min(1024**2, 1 + length)):
            if len(piece) > length:
                raise PreparationError("Live asset exceeds its declared size")
            out.write(piece)
            length -= len(piece)
        if length:
            raise PreparationError("Incomplete compressed Live asset")


class Seals:
    """Per-file records in root/verified.json: {path: {"sha256": pin, "stat": fingerprint}}.

    Rewritten atomically after every file, so a cut download keeps finished work.
    A record counts only for the same pin and while the file still matches it."""

    def __init__(self, root: Path):
        self.root = root
        self.file = root / SEALS
        self.lock = threading.Lock()
        try:
            data = json.loads(self.file.read_text())
        except (OSError, ValueError):
            data = {}
        self.data = data if isinstance(data, dict) else {}

    def ok(self, spec: dict, *, full=False) -> bool:
        mark = self.data.get(spec["path"])
        if not isinstance(mark, dict) or mark.get("sha256") != spec["sha256"]:
            return False
        stamp = mark.get("stat")
        return bool(stamp) and (
            verified(self.root / spec["path"], spec, None if full else stamp) is not None
        )

    def __call__(self, spec: dict, stamp):
        """seal(spec, fingerprint) records a verified file; seal(spec, None) revokes."""
        key = spec["path"]
        mark = None if stamp is None else {"sha256": spec["sha256"], "stat": list(stamp)}
        with self.lock:
            if self.data.get(key) == mark:
                return
            if mark is None:
                del self.data[key]
            else:
                self.data[key] = mark
            atomic_json(self.file, self.data)


def scratch(root: Path):
    """Exactly what sweep() removes: scratch names, as files or links, under an
    ordinary root. Read-only."""
    if root.is_symlink() or not root.is_dir():
        return
    for item in root.rglob(".*"):
        if SCRATCH.fullmatch(item.name) and (item.is_symlink() or item.is_file()):
            yield item


def sweep(root: Path):
    """Under the preparation lock only: drop scratch files a killed run left behind."""
    for item in list(scratch(root)):
        item.unlink(missing_ok=True)


def kept_copy(root: Path, spec: dict):
    """The same file (same size and hash) in an older pack of this Live home, the newest first: an update that
    changed other files takes it instead of downloading it again, so an offline box can still start. A link into the
    speech lane is not taken here: the speech lane itself is asked first."""
    try:
        older = sorted((p for p in root.parent.glob("pack-*") if p != root and p.is_dir() and not p.is_symlink()),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for old in older:
        candidate = old / spec["path"]
        if not candidate.is_symlink() and verified(candidate, spec):
            return candidate
    return None


def acquire(root: Path, spec: dict, speech: Path | None = None, fetch=download, seal=None):
    """Install exactly one object. Interrupted work cannot replace a known good file.

    With seal (see Seals), the file is recorded as soon as it is verified in place,
    and a file that no longer matches its pin loses its record before any download."""
    record = seal or (lambda _spec, _stamp: None)
    path = root / spec["path"]
    root.mkdir(exist_ok=True, parents=True, mode=0o700)
    folder = root
    for part in PurePosixPath(spec["path"]).parts[:-1]:
        folder = folder / part
        if folder.is_symlink():
            raise PreparationError("Live requires an ordinary asset directory")
        folder.mkdir(exist_ok=True, mode=0o700)

    present = None if path.is_symlink() else verified(path, spec)
    if present:
        record(spec, present)
        return "present"
    src = found = None
    if speech is not None and spec.get("reuse"):
        candidate = speech / spec["reuse"]
        found = verified(candidate, spec)
        if found:
            src = candidate.resolve(strict=True)
    if src and path.is_symlink() and path.resolve() == src:
        record(spec, found)
        return "reused"
    record(spec, None)  # whatever sits at path now must never count as available
    kept = None if src else kept_copy(root, spec)
    tmp = folder / ("." + secrets.token_hex(12) + ".part")
    packed = tmp.with_suffix(".gz")
    try:
        if src:
            tmp.symlink_to(src)
            good = found
        elif kept is not None:
            try:
                os.link(kept, tmp)  # the same file: no copy, no space, no download
            except OSError:
                with kept.open("rb") as source, tmp.open("xb") as copy:
                    while chunk := source.read(1 << 20):
                        copy.write(chunk)
            good = verified(tmp, spec)
            if not good:
                raise PreparationError(f"{spec['id']} changed while Live reused it. Retry installation.")
            with tmp.open("rb") as handle:
                os.fsync(handle.fileno())
        else:
            compressed = spec.get("compressed")
            wire = compressed or spec
            target = packed if compressed else tmp
            fetch(spec["url"], target, wire["size"])
            good = verified(target, wire)
            if not good:
                raise PreparationError(
                    f"Download verification failed for {spec['id']}. Retry installation."
                )
            if compressed:
                copy_gzip(packed, tmp, spec["size"])
                good = verified(tmp, spec)
                if not good:
                    raise PreparationError(f"Decompression verification failed for {spec['id']}.")
            with tmp.open("rb") as handle:
                os.fsync(handle.fileno())
        os.replace(tmp, path)
        sync_dir(folder)
        done = settle(path, spec, good)
        if not done:
            raise PreparationError(f"{spec['id']} changed during Live installation.")
        record(spec, done)
        return "reused" if src or kept is not None else "downloaded"
    finally:
        tmp.unlink(missing_ok=True)
        packed.unlink(missing_ok=True)

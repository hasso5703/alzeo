"""Live's private OpenCode 2 build, independent of the CLI and the Agent tab."""

from __future__ import annotations

import os
import shutil
import stat
import tarfile
import tempfile
from pathlib import Path

from assets import PreparationError, atomic_json, download, sync_dir, verified

VERSION = "2.5.1"
URL = f"https://github.com/anomalyco/opencode/releases/download/v{VERSION}/opencode-linux-arm64.tar.gz"
ARCHIVE = {
    "size": 132082464,
    "sha256": "6afc1b953127381518082622e338aec53d4f11f4840d99c3123e3b8845f23372",
}
BINARY = {
    "size": 267832312,
    "sha256": "4b96d3cd2390ee0479eb9214510a3885b144f7d61f25cbfe913afa12bb58efd3",
}


def executable(home):
    return home / ("opencode-" + VERSION)


def installed(home, *, full=False):
    import json

    target = executable(home)
    if target.is_symlink() or not os.access(target, os.X_OK):
        return False
    try:
        mark = json.loads(target.with_name(target.name + ".stamp").read_text())
        if mark["pin"] != BINARY["sha256"]:
            return False
        return bool(verified(target, BINARY, None if full else mark["stat"]))
    except (KeyError, ValueError, OSError, TypeError):
        return False


def unsealed(target):
    """A killed install may have committed the binary just before writing its stamp."""
    if target.is_symlink() or not os.access(target, os.X_OK):
        return None
    return verified(target, BINARY)


def mark(target, check):
    atomic_json(target.with_name(target.name + ".stamp"), {"pin": BINARY["sha256"], "stat": check})


def plan(home, system, *, full=False):
    ok = installed(home, full=full)
    repair = not ok and unsealed(executable(home)) is not None
    reuse = repair
    if not ok and not repair:
        try:
            reuse = (
                system.is_file()
                and system.stat().st_size == BINARY["size"]
                and verified(system, BINARY) is not None
            )
        except OSError:
            pass
    wire = 0 if ok or reuse else ARCHIVE["size"]
    return {
        "id": "OpenCode " + VERSION,
        "license": "MIT",
        "ready": ok,
        "size": BINARY["size"],
        "reuse": reuse,
        "download": wire,
        "required": 0 if ok else (4096 if repair else BINARY["size"] + wire),
    }


def ensure(home, system, fetch=download, *, stage=None):
    """Call only after explicit Live install. Never edit ~/.opencode or opencode.off."""
    if installed(home, full=True):
        return
    target = executable(home)
    check = unsealed(target)
    if check:
        mark(target, check)
        return
    with tempfile.TemporaryDirectory(dir=stage or home, prefix="oc-") as work:
        scratch = Path(work) / "opencode"
        if verified(system, BINARY):
            shutil.copyfile(system, scratch)
        else:
            source = Path(work) / "archive.tgz"
            fetch(URL, source, ARCHIVE["size"])
            if not verified(source, ARCHIVE):
                raise PreparationError("Could not verify the OpenCode archive.")
            with tarfile.open(source, mode="r:gz") as archive:
                files = archive.getmembers()
                if (
                    len(files) != 1
                    or files[0].name != "opencode"
                    or not files[0].isfile()
                    or files[0].size != BINARY["size"]
                ):
                    raise PreparationError("Unexpected OpenCode archive.")
                with archive.extractfile(files[0]) as src, scratch.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
        if not verified(scratch, BINARY):
            raise PreparationError("Could not verify OpenCode for Live.")
        scratch.chmod(stat.S_IRWXU)
        with scratch.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(scratch, target)
        sync_dir(home)
        check = verified(target, BINARY)
        if not check:
            raise PreparationError("OpenCode changed during Live installation.")
        mark(target, check)

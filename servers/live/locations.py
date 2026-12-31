"""Runtime locations supplied only by the local Live supervisor."""

import os
from pathlib import Path


def directory(key):
    path = Path(os.environ["ALZEO_LIVE_" + key])
    if not path.is_absolute() or not path.is_dir():
        raise RuntimeError("Live directory unavailable")
    return path


def follow_supervisor():
    # Normal shutdown is explicit. On abrupt parent death Linux notifies every
    # child too, so no worker can hold model memory indefinitely.
    parent = os.environ.pop("ALZEO_LIVE_SUPERVISOR_PID", "")
    if not parent:
        return
    import ctypes
    import signal

    pr_set_pdeathsig = 1
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(pr_set_pdeathsig, signal.SIGTERM, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Could not track the Live supervisor")
    if os.getppid() != int(parent):
        raise SystemExit(1)


def serve_agent():
    """Arm parent-death notification in a fresh interpreter, then exec OpenCode.

    The audio service has native threads. Running Python in a pre-exec
    callback between fork and exec can deadlock there.
    """
    import sys

    if not os.environ.get("ALZEO_LIVE_SUPERVISOR_PID"):
        raise SystemExit(1)
    follow_supervisor()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from live_client import executable

    target = executable(Path(sys.argv[1]))
    os.execv(target, [str(target), "serve", "--hostname", "127.0.0.1", "--port", sys.argv[2]])


if __name__ == "__main__":
    serve_agent()


follow_supervisor()
RELEASE = directory("RELEASE")
ASSETS = directory("ASSETS")
RUN = directory("RUN")

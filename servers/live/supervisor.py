"""Live sidecars. One invocation, one conversation, no persistent microphone service."""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from assets import atomic_json
from install import PACK, inspect, runtime, worker_env
from speechlang import VOICES
from warmup import PREFLIGHT


def available():
    with open("/proc/meminfo", encoding="ascii") as f:
        for line in f:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    return 0


class StartupError(Exception):
    pass


# The start-up error of an audio worker that did not come up, kept: on 2026-12-31 the speech recognition fell back to
# the CPU and nothing said why, both workers' stderr going to /dev/null. Only the last TAIL bytes are kept, in memory
# while the worker runs, and written only when it fails to start: nothing a worker says once ready reaches a disk.
TAIL = 4096
ERRORS = "errors"


class Tail:
    """The last TAIL bytes a worker writes to stderr, read as it writes. Everything before is dropped, so a chatty
    worker neither blocks on a full pipe nor makes anything grow; the reader ends with the pipe."""

    def __init__(self, stream):
        self.data = bytearray()
        self.lock = threading.Lock()
        self.thread = None
        if stream is not None:
            self.thread = threading.Thread(target=self.read, args=(stream,), daemon=True)
            self.thread.start()

    def read(self, stream):
        try:
            while True:
                chunk = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not chunk:
                    break
                with self.lock:
                    self.data += chunk
                    del self.data[:-TAIL]
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def text(self, wait=1.0):
        # the worker has ended: what it said last is in the pipe, the reader takes it before the pipe closes
        if self.thread is not None:
            self.thread.join(wait)
        with self.lock:
            return self.data.decode("utf-8", "replace")


def shutdown(proc):
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=12)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=4)


class Session:
    def __init__(self, home, run, voice, project):
        self.home = home
        self.run = run
        self.project = project
        if voice not in VOICES:
            raise StartupError("voice")
        self.voice = voice
        self.env = None
        self.children = {}
        self.devices = {}
        self.recoveries = {}
        self.stopping = False
        # A cockpit can exit between fork and the first line of Python.
        # Do not mistake the process that adopted us for the original owner.
        self.parent = int(os.environ.get("ALZEO_LIVE_PARENT") or os.getppid())
        self.stage = "integrity"

    def update(self, stage):
        self.stage = stage
        atomic_json(self.run / "phase.json", {"stage": stage, "devices": self.devices})

    def check(self, needed):
        if self.stopping or os.getppid() != self.parent:
            raise StartupError("stopped")
        if needed and available() < needed:
            raise StartupError("memory")

    def launch(self, kind, device):
        audio = kind in ("asr", "tts")
        env = {
            **self.env,
            "ALZEO_LIVE_DEVICE": device,
            "ALZEO_LIVE_SUPERVISOR_PID": str(os.getpid()),
        }
        if device == "cpu":
            # The CUDA build is also our CPU fallback. Never initialize CUDA
            # from that child after a device fault.
            env["CUDA_VISIBLE_DEVICES"] = ""
        recovering = audio and "dialog" in self.children
        needed = {"asr": 12288, "tts": 8192, "dialog": 6144}[kind]
        if recovering:
            # Siblings are already resident. Reserve only the cost of the
            # replacement and the operating margin, not the entire stack.
            needed = 8192 if kind == "asr" else 6144
        self.check(needed)
        script, args, path, venv = {
            "asr": ("asrworker.py", [device], "transcript.sock", "env"),
            "tts": ("tts_cuda.py", [], "kokoro.sock", "tts"),
            "dialog": ("live.py", [], "stream.sock", "env"),
        }[kind]
        sock = self.run / path
        # The previous worker for this private socket has already exited.
        if sock.is_socket():
            sock.unlink()
        if not recovering:
            self.update(kind)
        window = 100 if audio else 180
        deadline = time.monotonic() + window
        proc = subprocess.Popen(
            [self.release / venv / "bin/python", "-IBu", HERE / script, *args],
            cwd=self.run,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE if audio else subprocess.DEVNULL,
        )
        tail = Tail(getattr(proc, "stderr", None) if audio else None)
        self.children[kind] = proc
        try:
            while time.monotonic() < deadline:
                self.check(4096)
                if recovering and self.children["dialog"].poll() is not None:
                    raise StartupError("dialog_closed")
                if proc.poll() is not None:
                    if kind == "dialog" and proc.returncode in PREFLIGHT and not sock.exists():
                        raise StartupError(PREFLIGHT[proc.returncode])
                    break
                if sock.is_socket():
                    if audio:
                        self.devices[kind] = device
                    return
                time.sleep(0.15)
            self.check(0)
            raise StartupError(kind)
        except BaseException as exc:
            code = proc.poll()
            shutdown(proc)
            self.children.pop(kind, None)
            if audio and isinstance(exc, StartupError) and str(exc) == kind:
                self.keep_error(kind, device, code, window, tail, env)
            raise

    def keep_error(self, kind, device, code, window, tail, env):
        """An audio worker that did not come up: when, how, and its last words, without the session's secrets, in the
        Live home's errors folder, one file per worker and device, replaced at each failure. A failure to write it never
        stands in the way of the fallback."""
        text = tail.text()
        for name, value in env.items():
            if value and len(value) >= 6 and any(w in name.upper() for w in ("PIN", "KEY", "TOKEN", "SECRET", "PASS")):
                text = text.replace(value, "***")
        how = f"exited with {code}" if code is not None else f"no answer within {window} s"
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        try:
            folder = self.home / ERRORS
            folder.mkdir(mode=0o700, exist_ok=True)
            final = folder / f"{kind}-{device}.log"
            tmp = folder / f".{kind}-{device}.log.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"{stamp} {kind} on {device}: {how}\n{text}")
            os.replace(tmp, final)
        except OSError:
            pass

    def begin(self):
        self.update("integrity")
        self.check(12288)
        info = inspect(self.home, Path.home() / ".local/share/qwen38-speech/models")
        self.release = runtime(self.home, info["gpu"])
        if not info["ready"] or self.release is None:
            raise StartupError("install")
        self.env = worker_env(self.release)
        self.env.update(
            ALZEO_LIVE_CONFIG=os.environ["ALZEO_LIVE_CONFIG"],
            ALZEO_LIVE_PROXY_PORT=os.environ["ALZEO_LIVE_PROXY_PORT"],
            ALZEO_LIVE_PROXY_PIN=os.environ.get("ALZEO_LIVE_PROXY_PIN", ""),
            ALZEO_LIVE_PROXY_HOST=os.environ.get("ALZEO_LIVE_PROXY_HOST", "127.0.0.1"),
            ALZEO_LIVE_PROXY_SCHEME=os.environ.get("ALZEO_LIVE_PROXY_SCHEME", "http"),
            ALZEO_LIVE_VOICE=self.voice,
            ALZEO_LIVE_RUN=str(self.run),
            ALZEO_LIVE_RELEASE=str(self.release),
            ALZEO_LIVE_ASSETS=str(self.home / PACK),
            ALZEO_LIVE_HOME=str(self.home),  # the per-turn timing log lives there (no words in it)
        )
        self.env["PATH"] = os.environ.get("PATH", self.env["PATH"])
        if "XDG_RUNTIME_DIR" in os.environ:
            self.env["XDG_RUNTIME_DIR"] = os.environ["XDG_RUNTIME_DIR"]
        if self.project:
            self.env["ALZEO_LIVE_PROJECT"] = self.project
        for kind in ("asr", "tts"):
            if info["gpu"]:
                try:
                    self.launch(kind, "cuda")
                    continue
                except StartupError as exc:
                    if str(exc) != kind:
                        raise
            self.launch(kind, "cpu")
        try:
            self.launch("dialog", "local")
        except StartupError as exc:
            # Retry a failed synthetic preflight once, before a microphone
            # or a project is connected. launch() rechecks memory and stop.
            if str(exc) not in PREFLIGHT.values():
                raise
            self.launch("dialog", "local")
        self.check(4096)
        self.update("ready")

    def recover(self, kind):
        """Keep the conversation and the working agent reachable during recovery."""
        self.children.pop(kind)
        previous = self.devices.get(kind)
        self.devices[kind] = "recovering"
        self.update("ready")
        try:
            # One restart for a CPU process. Avoid an unbounded restart loop.
            if previous == "cpu":
                if self.recoveries.get(kind):
                    raise StartupError(kind)
                self.recoveries[kind] = True
            self.launch(kind, "cpu")
        except (StartupError, OSError, subprocess.SubprocessError) as exc:
            if isinstance(exc, StartupError) and str(exc) == "stopped":
                raise
            self.devices[kind] = "unavailable"
        self.update("ready")

    def serve(self):
        self.begin()
        while self.children["dialog"].poll() is None:
            self.check(0)
            for k in ("asr", "tts"):
                if k in self.children and self.children[k].poll() is not None:
                    self.recover(k)
            time.sleep(0.35)
        self.check(0)
        if self.children["dialog"].returncode != 0:
            raise StartupError("dialog")

    def close(self):
        failure = None
        for proc in reversed(self.children.values()):
            try:
                shutdown(proc)
            except (OSError, subprocess.SubprocessError) as exc:
                failure = exc
        if failure is not None:
            raise failure


def main():
    os.umask(0o077)
    home = Path(os.environ["ALZEO_LIVE_HOME"])
    run = Path(os.environ["ALZEO_LIVE_RUN"])
    session = Session(
        home,
        run,
        os.environ["ALZEO_LIVE_VOICE"],
        os.environ.get("ALZEO_LIVE_PROJECT", ""),
    )

    def stop(*_):
        session.stopping = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stop)
    with (home / "active.lock").open("a") as handle:
        final = "failed_integrity"
        try:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise StartupError("busy") from None
            session.serve()
            final = "finished"
        except StartupError as exc:
            final = "failed_" + str(exc)
        except (ValueError, OSError, KeyError, subprocess.SubprocessError):
            final = "failed_" + session.stage
        finally:
            try:
                session.close()
            except (OSError, subprocess.SubprocessError):
                final = "failed_shutdown"
            session.update(final)
    return 0 if final in ("finished", "failed_stopped") else 1


if __name__ == "__main__":
    sys.exit(main())

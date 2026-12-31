"""Live sidecars. One invocation, one conversation, no persistent microphone service."""

from __future__ import annotations

import fcntl
import os
import signal
import subprocess
import sys
import time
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
        deadline = time.monotonic() + (100 if audio else 180)
        proc = subprocess.Popen(
            [self.release / venv / "bin/python", "-IBu", HERE / script, *args],
            cwd=self.run,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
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
        except BaseException:
            shutdown(proc)
            self.children.pop(kind, None)
            raise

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

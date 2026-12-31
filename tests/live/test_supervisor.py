"""Unit tests for the Live supervisor: preparation errors, CPU fallback, cleanup.

Isolation rules:
* the supervisor is executed from its source file under a private module name,
  with fake ``assets``, ``install`` and ``speechlang`` modules injected only
  while it is imported; the real package, venvs, models and GPU are never used;
* ``subprocess.Popen``, the clock, ``available()``, ``os.environ``, ``os.umask``
  and ``signal.signal`` are replaced: no worker is spawned, no test really
  sleeps, and the host's memory, home, umask and signal handlers are untouched;
* filesystem activity stays in a temporary directory, where worker readiness is
  simulated with local AF_UNIX socket files (bound then closed, no network).

Linux only (fcntl, AF_UNIX). Standard library only.
"""

from __future__ import annotations

import contextlib
import fcntl
import importlib.util
import itertools
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SUPERVISOR = ROOT / "servers" / "live" / "supervisor.py"

SCRIPTS = {
    "asrworker.py": ("asr", "transcript.sock"),
    "tts_cuda.py": ("tts", "kokoro.sock"),
    "live.py": ("dialog", "stream.sock"),
}
VOICE = "voice-a"
MODELS = Path(".local/share/qwen38-speech/models")
_names = itertools.count()


def _must_be_replaced(name):
    def fail(*_args, **_kwargs):
        raise AssertionError(
            f"{name}() reached the import-time fake; patch it in the test"
        )

    return fail


def _fake_module(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    return module


def load_supervisor():
    """Execute a fresh copy of the supervisor against fake sibling modules."""
    if not SUPERVISOR.is_file():
        raise FileNotFoundError(
            f"supervisor not found at {SUPERVISOR}; set ALZEO_SUPERVISOR_PATH"
        )
    fakes = {
        "assets": _fake_module("assets", atomic_json=_must_be_replaced("atomic_json")),
        "install": _fake_module(
            "install",
            PACK="pack",
            inspect=_must_be_replaced("inspect"),
            runtime=_must_be_replaced("runtime"),
            worker_env=_must_be_replaced("worker_env"),
        ),
        "speechlang": _fake_module(
            "speechlang", VOICES=frozenset({"voice-a", "voice-b"})
        ),
    }
    spec = importlib.util.spec_from_file_location(
        f"_alzeo_supervisor_{next(_names)}", SUPERVISOR
    )
    module = importlib.util.module_from_spec(spec)
    with (
        mock.patch.dict(sys.modules, fakes),
        mock.patch.object(sys, "path", [str(SUPERVISOR.parent), *sys.path]),
    ):
        spec.loader.exec_module(module)
    return module


def make_socket(path):
    """Leave a socket file behind, as a worker does once its endpoint is bound."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
        endpoint.bind(os.fspath(path))


class FakeClock:
    """Stands in for the supervisor's ``time`` module; sleeping advances virtual time."""

    MAX_SLEEPS = 5000

    def __init__(self):
        self.now = 1000.0
        self.sleeps = 0
        self.on_sleep = []  # one callback consumed per sleep, in order

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps += 1
        if self.sleeps > self.MAX_SLEEPS:
            raise AssertionError("supervisor loop did not terminate")
        self.now += seconds
        if self.on_sleep:
            self.on_sleep.pop(0)()


class FakeProc:
    """Minimal Popen double; ``returncode`` is driven by the test."""

    def __init__(
        self,
        kind="worker",
        device=None,
        args=("worker",),
        kwargs=None,
        clock=None,
        events=None,
    ):
        self.kind = kind
        self.device = device
        self.args = list(args)
        self.kwargs = kwargs or {}
        self.clock = clock
        self.events = [] if events is None else events
        self.returncode = None
        self.ignore_terminate = False
        self.ignore_kill = False
        self.terminated = False
        self.killed = False
        self.waits = []
        self.started = clock.now if clock else None
        self.terminated_at = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.terminated_at = self.clock.now if self.clock else None
        self.events.append(("terminate", self.kind))
        if not self.ignore_terminate:
            self.returncode = -signal.SIGTERM

    def kill(self):
        self.killed = True
        self.events.append(("kill", self.kind))
        if not self.ignore_kill:
            self.returncode = -signal.SIGKILL

    def wait(self, timeout=None):
        self.waits.append(timeout)
        if self.returncode is None:
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode


class Harness:
    """Fresh supervisor module plus fakes for one test; undone by test cleanups."""

    def __init__(self, case):
        tmp = tempfile.TemporaryDirectory(
            prefix="asv-"
        )  # short path: AF_UNIX length limit
        case.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home, self.run, self.user = root / "home", root / "run", root / "user"
        for path in (self.home, self.run, self.user):
            path.mkdir()
        self.release = root / "release"  # never created: nothing may execute from it
        self.gpu = True
        self.ready = True
        self.runtime_result = self.release
        self.inspect_error = None
        self.memory = 64 * 1024
        self.phases, self.launches, self.procs, self.events = [], [], [], []
        self.inspect_calls, self.runtime_calls, self.worker_env_calls = [], [], []
        # (kind, device) -> queue of "ready" | "exit" | "hang" | exception | callable(proc)
        self.behaviors = {}
        self.stderr = {}  # (kind, device) -> what that worker writes to stderr
        self.handlers = {}
        self.umask = None
        self.clock = FakeClock()

        self.mod = mod = load_supervisor()
        mod.atomic_json = self._atomic_json
        mod.inspect = self._inspect
        mod.runtime = self._runtime
        mod.worker_env = self._worker_env
        mod.available = lambda: self.memory
        mod.time = self.clock

        env = {
            "HOME": str(self.user),
            "PATH": "/opt/test/bin:/usr/bin",
            "ALZEO_LIVE_HOME": str(self.home),
            "ALZEO_LIVE_RUN": str(self.run),
            "ALZEO_LIVE_VOICE": VOICE,
            "ALZEO_LIVE_CONFIG": "/config/live-test.json",
            "ALZEO_LIVE_PROXY_PORT": "47123",
        }
        for patcher in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(subprocess, "Popen", self._popen),
        ):
            patcher.start()
            case.addCleanup(patcher.stop)

    @property
    def stages(self):
        return [data["stage"] for _, data in self.phases]

    def latest(self, kind):
        return [proc for proc in self.procs if proc.kind == kind][-1]

    def session(self, voice=VOICE, project=""):
        return self.mod.Session(self.home, self.run, voice, project)

    def main(self):
        def register(signum, handler):
            self.handlers[signum] = handler

        with (
            mock.patch.object(signal, "signal", side_effect=register),
            mock.patch.object(os, "umask", return_value=0o022) as self.umask,
        ):
            return self.mod.main()

    # Fakes -----------------------------------------------------------------

    def _atomic_json(self, path, data):
        # Snapshot: the supervisor passes its live ``devices`` dict.
        self.phases.append((Path(path), json.loads(json.dumps(data))))

    def _inspect(self, home, models):
        self.inspect_calls.append((home, models))
        if self.inspect_error is not None:
            raise self.inspect_error
        return {"ready": self.ready, "gpu": self.gpu}

    def _runtime(self, home, gpu):
        self.runtime_calls.append((home, gpu))
        return self.runtime_result

    def _worker_env(self, release):
        self.worker_env_calls.append(release)
        return {"PATH": "/release/bin", "ALZEO_TEST_WORKER_ENV": "1"}

    def _popen(self, args, **kwargs):
        kind, sockname = SCRIPTS[Path(args[2]).name]
        device = kwargs["env"]["ALZEO_LIVE_DEVICE"]
        self.launches.append((kind, device))
        queue = self.behaviors.get((kind, device))
        behavior = queue.pop(0) if queue else "ready"
        if isinstance(behavior, BaseException):
            raise behavior
        proc = FakeProc(kind, device, args, kwargs, self.clock, self.events)
        if kwargs.get("stderr") is subprocess.PIPE:
            proc.stderr = io.BytesIO(self.stderr.get((kind, device), b""))
        self.procs.append(proc)
        if behavior == "ready":
            make_socket(Path(kwargs["cwd"]) / sockname)
        elif behavior == "exit":
            proc.returncode = 1
        elif behavior != "hang":
            behavior(proc)
        return proc


class SupervisorTestCase(unittest.TestCase):
    def setUp(self):
        self.h = Harness(self)

    def assertStartupError(self, reason, func, *args):
        with self.assertRaises(self.h.mod.StartupError) as ctx:
            func(*args)
        self.assertEqual(str(ctx.exception), reason)


class AvailableMemoryTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_supervisor()

    def _available(self, meminfo):
        opener = mock.mock_open(read_data=meminfo)
        with mock.patch.object(self.mod, "open", opener, create=True):
            value = self.mod.available()
        opener.assert_called_once_with("/proc/meminfo", encoding="ascii")
        return value

    def test_reports_mem_available_in_mib(self):
        meminfo = (
            "MemTotal:  33554432 kB\nMemFree:  1024 kB\nMemAvailable:  12582912 kB\n"
        )
        self.assertEqual(self._available(meminfo), 12288)

    def test_missing_field_counts_as_no_memory(self):
        self.assertEqual(self._available("MemTotal:  33554432 kB\n"), 0)


class ShutdownTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_supervisor()

    def test_exited_process_is_left_alone(self):
        proc = FakeProc()
        proc.returncode = 0
        self.mod.shutdown(proc)
        self.assertFalse(proc.terminated)
        self.assertFalse(proc.killed)
        self.assertEqual(proc.waits, [])

    def test_terminates_and_waits_twelve_seconds(self):
        proc = FakeProc()
        self.mod.shutdown(proc)
        self.assertTrue(proc.terminated)
        self.assertFalse(proc.killed)
        self.assertEqual(proc.waits, [12])

    def test_kills_a_process_that_ignores_sigterm(self):
        proc = FakeProc()
        proc.ignore_terminate = True
        self.mod.shutdown(proc)
        self.assertTrue(proc.killed)
        self.assertEqual(proc.waits, [12, 4])
        self.assertEqual(proc.returncode, -signal.SIGKILL)


class PreparationErrorTests(SupervisorTestCase):
    def test_unknown_voice_is_rejected_before_any_work(self):
        self.assertStartupError("voice", self.h.session, "unknown-voice")
        self.assertEqual(self.h.phases, [])
        self.assertEqual(self.h.launches, [])

    def test_low_memory_stops_before_install_inspection(self):
        self.h.memory = 12287
        self.assertStartupError("memory", self.h.session().begin)
        self.assertEqual(self.h.stages, ["integrity"])
        self.assertEqual(self.h.inspect_calls, [])
        self.assertEqual(self.h.launches, [])

    def test_incomplete_install_is_reported(self):
        self.h.ready = False
        self.assertStartupError("install", self.h.session().begin)
        self.assertEqual(self.h.worker_env_calls, [])
        self.assertEqual(self.h.launches, [])

    def test_missing_release_is_reported(self):
        self.h.runtime_result = None
        self.assertStartupError("install", self.h.session().begin)
        self.assertEqual(self.h.worker_env_calls, [])
        self.assertEqual(self.h.launches, [])

    def test_missing_supervisor_variable_fails_in_integrity_stage(self):
        del os.environ["ALZEO_LIVE_CONFIG"]
        session = self.h.session()
        with self.assertRaises(KeyError):
            session.begin()
        self.assertEqual(session.stage, "integrity")
        self.assertEqual(self.h.launches, [])

    def test_stop_request_prevents_startup(self):
        session = self.h.session()
        session.stopping = True
        self.assertStartupError("stopped", session.begin)
        self.assertEqual(self.h.inspect_calls, [])
        self.assertEqual(self.h.launches, [])

    def test_cockpit_gone_before_the_first_instruction_never_loads_models(self):
        with mock.patch.dict(os.environ, ALZEO_LIVE_PARENT=str(os.getppid() + 1)):
            session = self.h.session()
        self.assertStartupError("stopped", session.begin)
        self.assertEqual(self.h.launches, [])

    def test_parent_exit_prevents_startup(self):
        session = self.h.session()
        with mock.patch.object(os, "getppid", return_value=session.parent + 1):
            self.assertStartupError("stopped", session.begin)
        self.assertEqual(self.h.launches, [])

    def test_stale_socket_cannot_fake_readiness(self):
        self.h.gpu = False
        stale = self.h.run / "transcript.sock"
        make_socket(stale)
        self.h.behaviors[("asr", "cpu")] = ["hang"]
        session = self.h.session()
        self.assertStartupError("asr", session.begin)
        self.assertFalse(stale.exists())
        (proc,) = self.h.procs
        self.assertTrue(proc.terminated)
        self.assertAlmostEqual(proc.terminated_at - proc.started, 100, delta=0.5)
        self.assertEqual(session.children, {})

    def test_dialog_gets_the_longer_startup_window(self):
        self.h.behaviors[("dialog", "local")] = ["hang"]
        session = self.h.session()
        self.assertStartupError("dialog", session.begin)
        dialog = self.h.latest("dialog")
        self.assertTrue(dialog.terminated)
        self.assertAlmostEqual(dialog.terminated_at - dialog.started, 180, delta=0.5)
        self.assertNotIn("ready", self.h.stages)
        self.assertEqual(set(session.children), {"asr", "tts"})


class WorkerLaunchTests(SupervisorTestCase):
    def test_successful_start_publishes_stages_and_devices(self):
        self.h.session().begin()
        self.assertEqual(self.h.inspect_calls, [(self.h.home, self.h.user / MODELS)])
        self.assertEqual(self.h.runtime_calls, [(self.h.home, True)])
        self.assertEqual(self.h.worker_env_calls, [self.h.release])
        self.assertEqual(self.h.stages, ["integrity", "asr", "tts", "dialog", "ready"])
        self.assertEqual(
            {path for path, _ in self.h.phases}, {self.h.run / "phase.json"}
        )
        self.assertEqual(
            self.h.phases[-1][1],
            {"stage": "ready", "devices": {"asr": "cuda", "tts": "cuda"}},
        )

    def test_retry_only_a_failed_synthetic_cold_start(self):
        for code, name in ((81, "warm_agent"), (82, "warm_audio"), (83, "warm_voice")):
            with self.subTest(stage=name):

                def fail(worker):
                    worker.returncode = code

                self.h.behaviors[("dialog", "local")] = [fail, fail]
                session = self.h.session()
                self.assertStartupError(name, session.begin)
                self.assertNotIn("ready", self.h.stages)
                self.assertNotIn("dialog", session.children)
                self.assertEqual(self.h.launches[-2:], [("dialog", "local")] * 2)
                session.close()

    def test_transient_preflight_failure_keeps_loaded_audio(self):
        def fail(worker):
            worker.returncode = 81

        self.h.behaviors[("dialog", "local")] = [fail, "ready"]
        self.h.session().begin()
        self.assertEqual(
            self.h.stages, ["integrity", "asr", "tts", "dialog", "dialog", "ready"]
        )
        self.assertEqual(self.h.launches.count(("asr", "cuda")), 1)

    def test_no_retry_after_generic_exit_or_memory_pressure(self):
        self.h.behaviors[("dialog", "local")] = ["exit"]
        self.assertStartupError("dialog", self.h.session().begin)
        self.assertEqual(self.h.launches.count(("dialog", "local")), 1)

        def low_memory(worker):
            self.h.memory = 100
            worker.returncode = 82

        self.h.behaviors[("dialog", "local")] = [low_memory]
        self.assertStartupError("memory", self.h.session().begin)
        self.assertEqual(self.h.launches.count(("dialog", "local")), 2)

    def test_command_lines_cwd_and_stdio(self):
        self.h.session().begin()
        asr, tts, dialog = self.h.procs
        here, release = self.h.mod.HERE, self.h.release
        self.assertEqual(
            asr.args,
            [release / "env" / "bin/python", "-IBu", here / "asrworker.py", "cuda"],
        )
        self.assertEqual(
            tts.args, [release / "tts" / "bin/python", "-IBu", here / "tts_cuda.py"]
        )
        self.assertEqual(
            dialog.args, [release / "env" / "bin/python", "-IBu", here / "live.py"]
        )
        for proc in self.h.procs:
            self.assertEqual(proc.kwargs["cwd"], self.h.run)
            for stream in ("stdin", "stdout"):
                self.assertIs(proc.kwargs[stream], subprocess.DEVNULL)
        # the audio workers' stderr is read for their start-up error, the dialog's is not
        self.assertEqual([p.kwargs["stderr"] for p in self.h.procs], [subprocess.PIPE, subprocess.PIPE, subprocess.DEVNULL])

    def test_worker_environment(self):
        os.environ["XDG_RUNTIME_DIR"] = "/run/user/test"
        self.h.session(project="demo-project").begin()
        for proc, device in zip(self.h.procs, ("cuda", "cuda", "local")):
            env = proc.kwargs["env"]
            self.assertEqual(env["ALZEO_LIVE_DEVICE"], device)
            self.assertEqual(env["ALZEO_LIVE_CONFIG"], "/config/live-test.json")
            self.assertEqual(env["ALZEO_LIVE_PROXY_PORT"], "47123")
            self.assertEqual(env["ALZEO_LIVE_VOICE"], VOICE)
            self.assertEqual(env["ALZEO_LIVE_RUN"], str(self.h.run))
            self.assertEqual(env["ALZEO_LIVE_RELEASE"], str(self.h.release))
            self.assertEqual(env["ALZEO_LIVE_ASSETS"], str(self.h.home / "pack"))
            self.assertEqual(env["ALZEO_LIVE_PROJECT"], "demo-project")
            self.assertEqual(env["XDG_RUNTIME_DIR"], "/run/user/test")
            self.assertEqual(env["PATH"], "/opt/test/bin:/usr/bin")
            self.assertEqual(env["ALZEO_TEST_WORKER_ENV"], "1")

    def test_optional_variables_are_omitted(self):
        self.h.session().begin()
        env = self.h.procs[0].kwargs["env"]
        self.assertNotIn("ALZEO_LIVE_PROJECT", env)
        self.assertNotIn("XDG_RUNTIME_DIR", env)


class CpuFallbackTests(SupervisorTestCase):
    def test_asr_falls_back_to_cpu_when_cuda_worker_exits(self):
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        session = self.h.session()
        session.begin()
        self.assertEqual(
            self.h.launches,
            [("asr", "cuda"), ("asr", "cpu"), ("tts", "cuda"), ("dialog", "local")],
        )
        cuda, cpu = self.h.procs[:2]
        self.assertIs(session.children["asr"], cpu)
        self.assertNotIn(cuda, session.children.values())
        self.assertEqual(cpu.args[-1], "cpu")
        self.assertEqual(cpu.kwargs["env"]["ALZEO_LIVE_DEVICE"], "cpu")
        self.assertEqual(
            self.h.stages, ["integrity", "asr", "asr", "tts", "dialog", "ready"]
        )
        self.assertEqual(
            self.h.phases[-1][1],
            {"stage": "ready", "devices": {"asr": "cpu", "tts": "cuda"}},
        )

    def test_tts_falls_back_to_cpu_after_cuda_startup_timeout(self):
        self.h.behaviors[("tts", "cuda")] = ["hang"]
        session = self.h.session()
        session.begin()
        cuda = self.h.procs[1]
        self.assertEqual((cuda.kind, cuda.device), ("tts", "cuda"))
        self.assertTrue(cuda.terminated)
        self.assertAlmostEqual(cuda.terminated_at - cuda.started, 100, delta=0.5)
        self.assertNotIn(cuda, session.children.values())
        self.assertEqual(self.h.latest("tts").kwargs["env"]["ALZEO_LIVE_DEVICE"], "cpu")
        self.assertEqual(session.devices, {"asr": "cuda", "tts": "cpu"})

    def test_fallback_clears_socket_left_by_crashed_cuda_worker(self):
        sock = self.h.run / "transcript.sock"
        seen = []

        def bind_then_crash(proc):
            make_socket(sock)
            proc.returncode = 1

        def cpu_worker(proc):
            seen.append(sock.exists())
            make_socket(sock)

        self.h.behaviors[("asr", "cuda")] = [bind_then_crash]
        self.h.behaviors[("asr", "cpu")] = [cpu_worker]
        session = self.h.session()
        session.begin()
        self.assertEqual(seen, [False])
        self.assertEqual(session.devices["asr"], "cpu")

    def test_cpu_only_host_never_tries_cuda(self):
        self.h.gpu = False
        session = self.h.session()
        session.begin()
        self.assertEqual(self.h.runtime_calls, [(self.h.home, False)])
        self.assertEqual(
            self.h.launches, [("asr", "cpu"), ("tts", "cpu"), ("dialog", "local")]
        )
        self.assertEqual(session.devices, {"asr": "cpu", "tts": "cpu"})

    def test_cpu_failure_after_cuda_failure_is_fatal(self):
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        self.h.behaviors[("asr", "cpu")] = ["exit"]
        session = self.h.session()
        self.assertStartupError("asr", session.begin)
        self.assertEqual(self.h.launches, [("asr", "cuda"), ("asr", "cpu")])
        self.assertEqual(session.children, {})
        self.assertEqual(session.devices, {})

    def test_memory_pressure_during_cuda_start_is_not_retried_on_cpu(self):
        def exhaust_memory(_proc):
            self.h.memory = 1024

        self.h.behaviors[("asr", "cuda")] = [exhaust_memory]
        session = self.h.session()
        self.assertStartupError("memory", session.begin)
        self.assertEqual(self.h.launches, [("asr", "cuda")])
        self.assertTrue(self.h.procs[0].terminated)
        self.assertEqual(session.children, {})

    def test_stop_during_cuda_start_is_not_retried_on_cpu(self):
        session = self.h.session()

        def request_stop(_proc):
            session.stopping = True

        self.h.behaviors[("asr", "cuda")] = [request_stop]
        self.assertStartupError("stopped", session.begin)
        self.assertEqual(self.h.launches, [("asr", "cuda")])
        self.assertTrue(self.h.procs[0].terminated)
        self.assertEqual(session.children, {})

    def test_cuda_crash_during_conversation_restarts_worker_on_cpu(self):
        sock = self.h.run / "kokoro.sock"
        seen = []

        def cpu_worker(proc):
            seen.append(sock.exists())
            make_socket(sock)

        self.h.behaviors[("tts", "cpu")] = [cpu_worker]
        self.h.clock.on_sleep = [
            lambda: setattr(self.h.latest("tts"), "returncode", -signal.SIGSEGV),
            lambda: setattr(self.h.latest("dialog"), "returncode", 0),
        ]
        session = self.h.session()
        self.assertIsNone(session.serve())
        self.assertEqual(seen, [False])
        self.assertEqual(self.h.launches[-1], ("tts", "cpu"))
        self.assertEqual(session.devices, {"asr": "cuda", "tts": "cpu"})
        self.assertEqual(self.h.stages[-3:], ["ready", "ready", "ready"])

    def test_cpu_replacement_has_no_visible_cuda(self):
        self.h.gpu = False
        self.h.session().begin()
        for kind in ("asr", "tts"):
            self.assertEqual(
                self.h.latest(kind).kwargs["env"]["CUDA_VISIBLE_DEVICES"], ""
            )
        self.assertNotIn("CUDA_VISIBLE_DEVICES", self.h.latest("dialog").kwargs["env"])

    def test_cpu_crash_keeps_opencode_and_restarts_at_most_once(self):
        self.h.gpu = False
        self.h.clock.on_sleep = [
            lambda: setattr(self.h.latest("asr"), "returncode", 1),
            lambda: setattr(self.h.latest("asr"), "returncode", 1),
            lambda: setattr(self.h.latest("dialog"), "returncode", 0),
        ]
        session = self.h.session()
        session.serve()
        self.assertEqual(len(self.h.launches), 4)
        self.assertEqual(session.devices, {"tts": "cpu", "asr": "unavailable"})

    def test_pressure_during_recovery_does_not_cancel_pending_work(self):
        def crash():
            self.h.memory = 5200
            self.h.latest("tts").returncode = 1

        self.h.clock.on_sleep = [
            crash,
            lambda: setattr(self.h.latest("dialog"), "returncode", 0),
        ]
        session = self.h.session()
        session.serve()
        self.assertEqual(session.devices["tts"], "unavailable")
        self.assertEqual(len(self.h.launches), 3)

    def test_dialog_failure_is_reported(self):
        self.h.clock.on_sleep = [
            lambda: setattr(self.h.latest("dialog"), "returncode", 2)
        ]
        self.assertStartupError("dialog", self.h.session().serve)

    def test_stop_request_during_conversation(self):
        session = self.h.session()
        self.h.clock.on_sleep = [lambda: setattr(session, "stopping", True)]
        self.assertStartupError("stopped", session.serve)


class CleanupTests(SupervisorTestCase):
    def terminations(self):
        return [kind for event, kind in self.h.events if event == "terminate"]

    def test_close_stops_workers_in_reverse_start_order_once(self):
        session = self.h.session()
        session.begin()
        session.close()
        session.close()
        self.assertEqual(self.terminations(), ["dialog", "tts", "asr"])
        self.assertTrue(all(proc.returncode is not None for proc in self.h.procs))

    def test_close_after_failed_startup_stops_remaining_workers(self):
        self.h.behaviors[("dialog", "local")] = ["exit"]
        session = self.h.session()
        self.assertStartupError("dialog", session.begin)
        session.close()
        self.assertEqual(self.terminations(), ["tts", "asr"])
        self.assertTrue(all(proc.returncode is not None for proc in self.h.procs))

    def test_close_escalates_to_kill(self):
        session = self.h.session()
        session.begin()
        tts = self.h.latest("tts")
        tts.ignore_terminate = True
        session.close()
        self.assertTrue(tts.killed)
        self.assertEqual(tts.waits, [12, 4])
        self.assertTrue(self.h.latest("asr").terminated)


class MainEntryPointTests(SupervisorTestCase):
    def test_finished_conversation(self):
        self.h.clock.on_sleep = [
            lambda: setattr(self.h.latest("dialog"), "returncode", 0)
        ]
        self.assertEqual(self.h.main(), 0)
        self.h.umask.assert_called_once_with(0o077)
        self.assertEqual(set(self.h.handlers), {signal.SIGINT, signal.SIGTERM})
        self.assertEqual(
            self.h.phases[-1][1],
            {"stage": "finished", "devices": {"asr": "cuda", "tts": "cuda"}},
        )
        self.assertTrue(self.h.latest("asr").terminated)
        self.assertTrue(self.h.latest("tts").terminated)

    def test_preparation_failure_is_published_and_lock_released(self):
        self.h.ready = False
        self.assertEqual(self.h.main(), 1)
        self.assertEqual(self.h.stages[-1], "failed_install")
        self.assertEqual(self.h.launches, [])
        with open(self.h.home / "active.lock", "a") as probe:
            fcntl.flock(
                probe, fcntl.LOCK_EX | fcntl.LOCK_NB
            )  # BlockingIOError if still held

    def test_second_session_is_refused_while_lock_is_held(self):
        with open(self.h.home / "active.lock", "a") as holder:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.h.main(), 1)
        self.assertEqual(self.h.stages, ["failed_busy"])
        self.assertEqual(self.h.inspect_calls, [])
        self.assertEqual(self.h.launches, [])

    def test_termination_signal_is_a_clean_stop(self):
        self.h.clock.on_sleep = [
            lambda: self.h.handlers[signal.SIGTERM](signal.SIGTERM, None)
        ]
        self.assertEqual(self.h.main(), 0)
        self.assertEqual(self.h.stages[-1], "failed_stopped")
        self.assertTrue(all(proc.terminated for proc in self.h.procs))

    def test_spawn_error_reports_stage_without_cpu_retry(self):
        self.h.behaviors[("asr", "cuda")] = [
            FileNotFoundError(2, "No such file", "python")
        ]
        self.assertEqual(self.h.main(), 1)
        self.assertEqual(self.h.stages[-1], "failed_asr")
        self.assertEqual(self.h.launches, [("asr", "cuda")])

    def test_missing_environment_reports_integrity_stage(self):
        del os.environ["ALZEO_LIVE_PROXY_PORT"]
        self.assertEqual(self.h.main(), 1)
        self.assertEqual(self.h.stages[-1], "failed_integrity")
        self.assertEqual(self.h.launches, [])


class StopRaceTests(SupervisorTestCase):
    def test_close_still_stops_other_workers_when_one_cannot_be_reaped(self):
        session = self.h.session()
        session.begin()
        stuck = self.h.latest("tts")
        stuck.ignore_terminate = stuck.ignore_kill = True
        with contextlib.suppress(subprocess.SubprocessError):
            session.close()
        self.assertTrue(self.h.latest("asr").terminated)

    def test_unexpected_error_is_not_published_as_finished(self):
        self.h.inspect_error = RuntimeError("unexpected")
        with contextlib.suppress(RuntimeError):
            self.h.main()
        self.assertTrue(self.h.stages[-1].startswith("failed_"))

    def test_stop_request_wins_over_dialog_exit_from_same_signal(self):
        session = self.h.session()

        def process_group_signal():
            session.stopping = True
            self.h.latest("dialog").returncode = -signal.SIGTERM

        self.h.clock.on_sleep = [process_group_signal]
        self.assertStartupError("stopped", session.serve)


class StartupErrorLogTests(SupervisorTestCase):
    """The start-up error of an audio worker that did not come up is kept (the fallback to the CPU of 2026-12-31 said
    nothing of why): its last words, without secrets, in the Live home, and nothing once a worker is ready."""

    def log(self, name):
        return (self.h.home / "errors" / name).read_text()

    def test_a_cuda_worker_that_exits_leaves_its_last_words(self):
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        self.h.stderr[("asr", "cuda")] = b"loading model\nCUDA error: out of memory\n"
        session = self.h.session()
        session.begin()
        self.assertEqual(session.devices, {"asr": "cpu", "tts": "cuda"})
        text = self.log("asr-cuda.log")
        self.assertRegex(text.splitlines()[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S* asr on cuda: exited with 1$")
        self.assertIn("CUDA error: out of memory", text)
        self.assertEqual(oct((self.h.home / "errors" / "asr-cuda.log").stat().st_mode & 0o777), "0o600")
        self.assertEqual(oct((self.h.home / "errors").stat().st_mode & 0o777), "0o700")

    def test_a_worker_that_never_answers_says_so(self):
        self.h.behaviors[("tts", "cuda")] = ["hang"]
        self.h.stderr[("tts", "cuda")] = b"warming up\n"
        self.h.session().begin()
        text = self.log("tts-cuda.log")
        self.assertIn("tts on cuda: no answer within 100 s", text)
        self.assertIn("warming up", text)

    def test_nothing_is_written_when_the_workers_come_up(self):
        self.h.stderr[("asr", "cuda")] = b"a private line said once ready\n"
        self.h.session().begin()
        self.assertFalse((self.h.home / "errors").exists())

    def test_secrets_of_the_session_are_masked(self):
        os.environ["ALZEO_LIVE_PROXY_PIN"] = "pin-0123456789"
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        self.h.stderr[("asr", "cuda")] = b"proxy pin pin-0123456789 refused\n"
        self.h.session().begin()
        text = self.log("asr-cuda.log")
        self.assertNotIn("pin-0123456789", text)
        self.assertIn("proxy pin *** refused", text)

    def test_only_the_end_is_kept_and_each_failure_replaces_the_last(self):
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        self.h.stderr[("asr", "cuda")] = b"x" * 100_000 + b"\nTHE END\n"
        self.h.session().begin()
        body = self.log("asr-cuda.log").split("\n", 1)[1]
        self.assertEqual(len(body.encode()), self.h.mod.TAIL)
        self.assertTrue(body.endswith("THE END\n"))
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        self.h.stderr[("asr", "cuda")] = b"second failure\n"
        self.h.session().begin()
        self.assertEqual(self.log("asr-cuda.log").split("\n", 1)[1], "second failure\n")
        self.assertEqual(sorted(p.name for p in (self.h.home / "errors").iterdir()), ["asr-cuda.log"])

    def test_a_log_that_cannot_be_written_never_stops_the_fallback(self):
        (self.h.home / "errors").write_text("a file where the folder would go")
        self.h.behaviors[("asr", "cuda")] = ["exit"]
        session = self.h.session()
        session.begin()
        self.assertEqual(session.devices, {"asr": "cpu", "tts": "cuda"})


class TailTests(unittest.TestCase):
    def test_a_real_worker_writing_more_than_a_pipe_holds_is_drained_and_cut(self):
        # 100 kB is more than a pipe buffers: undrained, the child would block on its write and never exit
        mod = load_supervisor()
        proc = subprocess.Popen(
            [sys.executable, "-c", "import sys; sys.stderr.write('y' * 100000 + 'LAST'); sys.exit(3)"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        tail = mod.Tail(proc.stderr)
        self.assertEqual(proc.wait(timeout=20), 3)
        text = tail.text(wait=5)
        self.assertEqual(len(text), mod.TAIL)
        self.assertTrue(text.endswith("LAST"))

    def test_no_stream_is_no_text(self):
        self.assertEqual(load_supervisor().Tail(None).text(), "")



if __name__ == "__main__":
    unittest.main()

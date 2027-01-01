"""Unit tests for the Alzeo Live cockpit panel (claim, run, serve, dispatch, handle).

Everything outside the panel is mocked: no subprocess, systemd unit, socket or
engine is ever started. Only throw-away temporary directories are written.
"""

import contextlib
import importlib
import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "dashboard"))
panel = importlib.import_module("live_panel")

CONSENT = "c" * 64
SID = "5" * 32
SOCK = Path("/run/alzeo-test/stream.sock")
OLD = {"unit": "old.service", "lane": "old", "off": None}
ACTIVATION = ("qwen38-mistral-5-nano.service", 7, "invocation")


def fake_cp():
    return types.SimpleNamespace(
        DRY_RUN=False,
        JOB_LOCK=threading.Lock(),
        PORT=8443,
        CONFIG_DIR=Path("/nonexistent/qwen38"),
        MISTRAL_5_NANO_UNIT=ACTIVATION[0],
        _NANO_OPTIONS={"256k": {"memory": {"compact": 0.62}}},
        ar=mock.Mock(),
        cookie_authed=lambda raw: False,
    )


def plan_public(**changes):
    public = {
        "consent": CONSENT,
        "loaded": True,
        "off": False,
        "warnings": [],
        "audio": {"missing": [], "ready": True, "free": 2, "required": 1},
        "memory": {"fits": True},
        "nano": {"install": False, "fits": True, "weights": 10, "build": 0},
    }
    for key, value in changes.items():
        public[key] = {**public[key], **value} if isinstance(value, dict) else value
    return public


def refused(reason):
    return panel.Refused, rf"\A{reason}\Z"


class LiveCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        home = mock.patch.object(panel.plan, "home_dir", return_value=self.home)
        home.start()
        self.addCleanup(home.stop)
        self.cp = fake_cp()
        self.cp.CONFIG_DIR = self.home
        self.live = panel.Live(self.cp)

    def activate(self, owner="alice", stage="engine", path=None):
        live = self.live
        live.active, live.owner, live.sid, live.voice, live.path = (
            True,
            owner,
            SID,
            "ff_siwis",
            path,
        )
        live.mark(stage)

    def assertEnded(self, stage, reason=None):
        expected = {"stage": stage, **({"reason": reason} if reason else {})}
        self.assertEqual(self.live.stage, expected)
        self.assertEqual(
            (self.live.active, self.live.owner, self.live.path), (False, None, None)
        )


class ClaimTests(LiveCase):
    def claim(self, data, owner="alice"):
        with mock.patch.object(panel, "threading") as threads:
            return self.live.claim(data, owner), threads.Thread

    def test_start_claims_a_fresh_session_for_the_owner(self):
        data = {"op": "start", "voice": "ff_siwis"}
        result, thread = self.claim(data)
        live = self.live
        self.assertEqual(result, {"session": live.sid})
        self.assertRegex(live.sid, r"\A[0-9a-f]{32}\Z")
        self.assertEqual(
            (live.active, live.owner, live.voice), (True, "alice", "ff_siwis")
        )
        self.assertEqual(live.stage, {"stage": "checking"})
        self.assertEqual(data["project"], "")
        thread.assert_called_once_with(
            target=live.run, args=(data,), daemon=True, name="alzeo-live"
        )
        thread.return_value.start.assert_called_once_with()
        self.assertFalse(self.cp.JOB_LOCK.locked())

    def test_invalid_requests_leave_the_panel_idle(self):
        self.live.record = {"token": "current"}
        cases = (
            ({"op": "start", "voice": "unknown"}, "voice"),
            ({"op": "start", "voice": "ff_siwis", "project": "a\nb"}, "project"),
            ({"op": "restore", "token": "stale"}, "state_changed"),
        )
        for data, reason in cases:
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(*refused(reason)):
                    self.claim(data)
                self.assertFalse(self.live.active)
                self.assertFalse(self.cp.JOB_LOCK.locked())

    def test_dry_run_busy_jobs_and_other_sessions_are_refused(self):
        start = {"op": "start", "voice": "ff_siwis"}
        self.cp.DRY_RUN = True
        with self.assertRaisesRegex(*refused("dry")):
            self.claim(dict(start))
        self.cp.DRY_RUN = False
        with self.cp.JOB_LOCK, self.assertRaisesRegex(*refused("job_busy")):
            self.claim(dict(start))
        self.activate("bob")
        with self.assertRaisesRegex(*refused("in_use")):
            self.claim(dict(start), owner="alice")
        self.assertEqual((self.live.owner, self.live.sid), ("bob", SID))
        self.assertFalse(self.cp.JOB_LOCK.locked())

    def test_restore_needs_the_current_token_and_has_no_voice(self):
        self.live.record = {"token": "current"}
        self.claim({"op": "restore", "token": "current"})
        self.assertTrue(self.live.active)
        self.assertIsNone(self.live.voice)

    def test_a_restarted_nano_requires_the_new_review_and_an_explicit_choice(self):
        self.live.record = {"token": "new", "review_run": ACTIVATION}
        for data, error in [
            ({"token": "old", "stopRestarted": True}, "state_changed"),
            ({"token": "new"}, "nano_restarted"),
            ({"token": "new", "stopRestarted": 1}, "nano_restarted"),
        ]:
            with self.assertRaisesRegex(*refused(error)):
                self.claim({"op": "restore", **data})
        self.claim({"op": "restore", "token": "new", "stopRestarted": True})
        self.assertTrue(self.live.active)

    def test_worker_start_failure_releases_the_session(self):
        with mock.patch.object(panel, "threading") as threads:
            threads.Thread.return_value.start.side_effect = RuntimeError("no threads")
            with self.assertRaises(RuntimeError):
                self.live.claim({"op": "start", "voice": "ff_siwis"}, "alice")
        self.assertFalse(self.live.active)
        self.assertEqual(self.live.stage, {"stage": "failed", "reason": "unavailable"})

    def test_project_must_be_an_existing_folder_strictly_under_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / "work" / "app").mkdir(parents=True)
            with mock.patch.object(panel.Path, "home", return_value=home):
                self.assertEqual(panel.project_path(""), "")
                self.assertEqual(
                    panel.project_path("~/work/app"), str(home / "work" / "app")
                )
                for bad in (
                    ".",
                    "~/",
                    "..",
                    "/etc",
                    "work/../..",
                    "missing",
                    "a\x00b",
                    7,
                ):
                    with (
                        self.subTest(bad=bad),
                        self.assertRaisesRegex(*refused("project")),
                    ):
                        panel.project_path(bad)


class RunTests(LiveCase):
    def run_start(
        self,
        public=None,
        *,
        guards_after=None,
        memory_after=True,
        disk_after=None,
        use_effect=None,
        **request,
    ):
        public = public or plan_public()
        data = {"op": "start", "consent": CONSENT, "project": "", **request}
        self.live.active, self.live.owner = True, "alice"
        with contextlib.ExitStack() as stack:

            def patch(target, name, **kwargs):
                return stack.enter_context(mock.patch.object(target, name, **kwargs))

            patch(panel.plan, "make", return_value=(OLD, public))
            patch(panel.plan, "snapshot", return_value=OLD)
            patch(
                panel.plan,
                "guards",
                return_value=public["warnings"]
                if guards_after is None
                else guards_after,
            )
            patch(panel.plan, "memory", return_value={"fits": memory_after})
            patch(
                panel.plan,
                "disk",
                return_value=disk_after or {"fits": True, "weights": 10, "build": 0},
            )
            self.switch = patch(panel.live_lanes, "Switch")
            serve = patch(self.live, "serve")
            install = patch(self.live, "install")
            flow = self.switch.return_value
            flow.use.return_value = ACTIVATION
            flow.use.side_effect = use_effect
            flow.prepare.return_value = OLD
            self.live.run(data)
        return flow, serve, install

    def test_loaded_start_serves_then_finishes(self):
        flow, serve, install = self.run_start()
        self.switch.assert_called_once_with(
            self.cp, self.live.mark, self.live.save, self.live.stop_requested.is_set
        )
        flow.use.assert_called_once_with(OLD, mock.ANY)
        serve.assert_called_once_with(ACTIVATION, "")
        install.assert_not_called()
        self.assertEnded("finished")

    def test_consent_and_review_gates_stop_before_any_change(self):
        cases = (
            ({}, {"consent": "stale"}, "state_changed"),
            ({"loaded": False}, {}, "review_switch"),
            ({"audio": {"missing": ["portaudio"]}}, {}, "dependencies"),
            ({"audio": {"ready": False}}, {}, "review_install"),
            ({"audio": {"ready": False, "free": 0}}, {"install": True}, "disk"),
            ({"nano": {"install": True, "fits": None}}, {"install": True}, "disk"),
        )
        for changes, request, reason in cases:
            with self.subTest(reason=reason, changes=changes):
                flow, serve, install = self.run_start(plan_public(**changes), **request)
                flow.use.assert_not_called()
                install.assert_not_called()
                serve.assert_not_called()
                self.assertEnded("failed", reason)

    def test_opencode_off_needs_an_explicit_true(self):
        for value in (None, 1, "true"):
            with self.subTest(allowOpenCode=value):
                flow, _, _ = self.run_start(plan_public(off=True), allowOpenCode=value)
                flow.use.assert_not_called()
                self.assertEnded("failed", "opencode_off")
        _, serve, _ = self.run_start(plan_public(off=True), allowOpenCode=True)
        serve.assert_called_once()
        self.assertEnded("finished")

    def test_protection_warnings_need_an_explicit_acknowledgement(self):
        for value in (None, "yes"):
            with self.subTest(allowWarnings=value):
                flow, _, _ = self.run_start(
                    plan_public(warnings=["memory-guard"]), allowWarnings=value
                )
                flow.use.assert_not_called()
                self.assertEnded("failed", "protections")
        self.run_start(plan_public(warnings=["memory-guard"]), allowWarnings=True)
        self.assertEnded("finished")

    def test_memory_shortfall_cannot_be_overridden(self):
        public = plan_public(memory={"fits": False}, warnings=["anti-freeze"], off=True)
        flow, _, _ = self.run_start(
            public, allowWarnings=True, allowOpenCode=True, install=True, switch=True
        )
        flow.use.assert_not_called()
        self.assertEnded("failed", "memory")

    def test_guards_and_memory_are_rechecked_after_the_switch(self):
        cases = (
            ({"guards_after": ["anti-freeze"]}, "protections"),
            ({"memory_after": False}, "memory"),
        )
        for kwargs, reason in cases:
            with self.subTest(reason=reason):
                flow, serve, _ = self.run_start(**kwargs)
                flow.use.assert_called_once()
                serve.assert_not_called()
                self.assertEnded("failed", reason)

    def test_pending_restore_blocks_a_new_switch_and_is_kept(self):
        self.live.save({"unit": "old.service", "lane": "old"})
        before = self.live.saved.read_bytes()
        flow, _, _ = self.run_start(plan_public(loaded=False), switch=True)
        flow.use.assert_not_called()
        self.assertEnded("failed", "review_restore")
        self.assertEqual(self.live.saved.read_bytes(), before)

    def test_update_blocks_live_before_any_action(self):
        fd = panel.os.open(
            self.home / ".live.lock", panel.os.O_CREAT | panel.os.O_RDONLY, 0o600
        )
        try:
            panel.fcntl.flock(fd, panel.fcntl.LOCK_SH)
            flow, serve, install = self.run_start(plan_public())
            self.assertEnded("failed", "installer_busy")
            flow.use.assert_not_called()
            serve.assert_not_called()
            install.assert_not_called()
        finally:
            panel.os.close(fd)

    def test_audio_install_runs_once_when_requested(self):
        _, serve, install = self.run_start(
            plan_public(audio={"ready": False}), install=True
        )
        install.assert_called_once_with()
        serve.assert_called_once_with(ACTIVATION, "")
        self.assertEnded("finished")

    def test_nano_disk_is_remeasured_before_any_download(self):
        public = plan_public(loaded=False, nano={"install": True})
        flow, _, _ = self.run_start(
            public,
            switch=True,
            install=True,
            disk_after={"fits": True, "weights": 11, "build": 0},
        )
        flow.prepare.assert_not_called()
        flow.use.assert_not_called()
        self.assertEnded("failed", "disk")

    def test_worker_errors_end_the_session_with_a_stable_reason(self):
        cases = (
            (panel.Refused("cancelled"), "cancelled", None),
            (panel.lanes.Refused("side_busy"), "failed", "side_busy"),
            (panel.Refused("Not A Code!"), "failed", "unavailable"),
            (RuntimeError("/home/user/secret"), "failed", "unavailable"),
        )
        for error, stage, reason in cases:
            with self.subTest(error=repr(error)):
                _, serve, _ = self.run_start(use_effect=error)
                serve.assert_not_called()
                self.assertEnded(stage, reason)

    def test_restore_runs_on_a_copy_and_never_drops_the_record_itself(self):
        record = {"token": "t", "unit": "old.service"}
        cases = (
            (None, "restored", None),
            (panel.Refused("not_startable"), "failed", "not_startable"),
        )
        for effect, stage, reason in cases:
            with self.subTest(stage=stage):
                self.live.record, self.live.active = record, True
                with (
                    mock.patch.object(panel.live_lanes, "Switch") as switch,
                    mock.patch.object(panel.plan, "make") as make,
                ):
                    switch.return_value.restore.side_effect = effect
                    self.live.run({"op": "restore", "token": "t"})
                given = switch.return_value.restore.call_args.args[0]
                self.assertEqual(given, record)
                self.assertIsNot(given, record)
                make.assert_not_called()
                switch.return_value.use.assert_not_called()
                self.assertIs(self.live.record, record)
                self.assertEnded(stage, reason)


class ServeTests(LiveCase):
    def launch(self, phase, returncode, current=ACTIVATION):
        self.procs = []

        def popen(command, env, **_):
            self.assertEqual(env["ALZEO_LIVE_PARENT"], str(panel.os.getpid()))
            if phase is not None:
                Path(env["ALZEO_LIVE_RUN"], "phase.json").write_text(json.dumps(phase))
            proc = mock.MagicMock(returncode=returncode)
            proc.__enter__.return_value = proc
            proc.poll.return_value = returncode
            self.procs.append(proc)
            return proc

        view = mock.Mock()
        view.return_value.activation.return_value = current
        proxy = types.SimpleNamespace(port=8080, scheme="http", hostname="127.0.0.1")
        self.live.voice = "ff_siwis"
        with (
            mock.patch.object(panel.plan, "port", return_value=proxy),
            mock.patch.object(panel.lanes, "_View", view, create=True),
            mock.patch.object(panel.subprocess, "Popen", side_effect=popen),
            mock.patch.object(panel.time, "sleep"),
        ):
            self.live.serve(ACTIVATION, "")

    def test_clean_exit_after_finished_phase(self):
        self.launch({"stage": "finished"}, 0)
        self.assertEqual(self.live.stage, {"stage": "finished", "devices": {}})

    def test_failed_phase_maps_to_its_reason(self):
        with self.assertRaisesRegex(*refused("memory")):
            self.launch({"stage": "failed_memory"}, 1)

    def test_engine_change_before_launch_is_refused(self):
        with self.assertRaisesRegex(*refused("state_changed")):
            self.launch(None, 0, current=("other",))
        self.assertEqual(self.procs, [])

    def test_cancel_before_ready_terminates_the_supervisor(self):
        self.live.stop_requested.set()
        with self.assertRaisesRegex(*refused("cancelled")):
            self.launch(None, None)
        self.procs[0].terminate.assert_called_once_with()

    def test_an_end_from_another_browser_stops_a_ready_supervisor(self):
        # once ready, a cancel no longer applies; an end asked by another browser still stops the supervisor
        self.live.end_requested.set()
        with self.assertRaisesRegex(*refused("cancelled")):
            self.launch({"stage": "ready", "devices": {"asr": "cuda", "tts": "cuda"}}, None)
        self.procs[0].terminate.assert_called_once_with()
        # a supervisor that ended by itself is never terminated, whatever was asked before
        self.live.end_requested.clear()
        self.live.stop_requested.set()
        self.launch({"stage": "finished"}, 0)
        self.procs[0].terminate.assert_not_called()

    def test_crash_after_finished_phase_is_not_reported_as_finished(self):
        with self.assertRaises(panel.Refused) as ctx:
            self.launch({"stage": "finished"}, 1)
        self.assertNotEqual(str(ctx.exception), "finished")


class InstallTests(LiveCase):
    """Only the explicit 'prepare' step may run; nothing is ever removed."""

    def install(self, returncode, lines=(), ready=True):
        proc = mock.MagicMock()
        proc.__enter__.return_value = proc
        proc.stdout = iter(lines)
        proc.wait.return_value = returncode
        self.command = mock.Mock(return_value=["install.py", "prepare"])
        self.popen = mock.Mock(return_value=proc)
        status = mock.Mock(return_value={"ready": ready})
        with (
            mock.patch.object(panel.plan, "command", self.command),
            mock.patch.object(panel.subprocess, "Popen", self.popen),
            mock.patch.object(panel.plan, "installation", status),
        ):
            self.live.install()

    def test_progress_is_sanitised_and_only_prepare_runs(self):
        self.install(0, ['{"step": "voices 1/2"}\n', '{"step": "bad;text"}\n', "log\n"])
        self.command.assert_called_once_with(self.cp, self.home, "prepare")
        self.popen.assert_called_once()
        self.assertEqual(self.live.stage, {"stage": "install", "step": "voices 1/2"})

    def test_memory_changed_during_installation(self):
        with self.assertRaisesRegex(*refused("build_memory")):
            self.install(1, ['{"error":"Live build needs more available memory"}'])

    def test_cancellation_stops_only_the_audio_build(self):
        self.live.stop_requested.set()
        proc = mock.MagicMock()
        proc.__enter__.return_value = proc
        proc.pid = 4628
        proc.wait.side_effect = [panel.subprocess.TimeoutExpired("prepare", 0.4), -15]
        with (
            mock.patch.object(panel.plan, "command"),
            mock.patch.object(panel.subprocess, "Popen", return_value=proc) as popen,
            mock.patch.object(panel.os, "killpg") as stop,
        ):
            with self.assertRaisesRegex(*refused("cancelled")):
                self.live.install()
        self.assertIs(popen.call_args.kwargs["start_new_session"], True)
        stop.assert_called_once_with(4628, panel.signal.SIGTERM)

    def test_failures_never_trigger_a_cleanup_or_uninstall(self):
        for returncode, ready in ((1, True), (0, False)):
            with self.subTest(returncode=returncode, ready=ready):
                with self.assertRaisesRegex(*refused("install_failed")):
                    self.install(returncode, ready=ready)
                self.command.assert_called_once_with(self.cp, self.home, "prepare")
                self.popen.assert_called_once()


class DispatchTests(LiveCase):
    def test_status_and_info_hide_another_owners_session(self):
        self.activate("alice")
        # since when, and nothing of the session itself (no id, no voice): another browser cannot join it
        busy = {"stage": "in_use", "active": True, "since": 0, "started": 0}
        self.assertEqual(self.live.dispatch({"op": "status"}, "bob"), busy)
        account = types.SimpleNamespace(pw_name="me")
        with mock.patch.object(panel.pwd, "getpwuid", return_value=account):
            info = self.live.dispatch({"op": "info"}, "bob")
        self.assertEqual((info["account"], info["status"]), ("me", busy))
        mine = self.live.dispatch({"op": "status"}, "alice")
        self.assertEqual(
            (mine["session"], mine["voice"], mine["restore"]), (SID, "ff_siwis", None)
        )

    def test_another_browser_sees_whether_the_sessions_tab_is_gone(self):
        # a lost tab keeps its session for the channel's grace, then 180 s more once OpenCode ends: say so to another tab
        self.activate("alice", stage="ready", path=SOCK)
        self.live.since = 1798745400.7
        with mock.patch.object(panel.live_transport, "call", return_value={"attached": False, "busy": True, "x": 1}) as call:
            seen = self.live.dispatch({"op": "status"}, "bob")
        self.assertEqual(seen, {"stage": "in_use", "active": True, "since": 1798745400, "started": 1798745400700,
                                "away": True, "busy": True})
        call.assert_called_once_with(SOCK, "status")
        with mock.patch.object(panel.live_transport, "call", side_effect=OSError("gone")):
            self.assertEqual(self.live.dispatch({"op": "status"}, "bob"),
                             {"stage": "in_use", "active": True, "since": 1798745400, "started": 1798745400700})

    def test_another_browser_may_end_a_session_it_does_not_own(self):
        self.activate("alice", stage="ready", path=SOCK)
        self.live.since = 1798745400.7
        self.cp.audit = mock.Mock()
        shown = {"op": "end_other", "started": 1798745400700}
        with self.assertRaisesRegex(*refused("changed")):
            self.live.dispatch(shown, "alice")      # its owner ends it its own way
        # only the session the page showed: one that started during the question is no one's to end, even within the
        # same second (two starts of one second were one: CodeRabbit review of v1.79.0)
        for started in (None, 1798745399700, 1798745400699, "1798745400700"):
            with self.subTest(started=started), self.assertRaisesRegex(*refused("changed")):
                self.live.dispatch({"op": "end_other", "started": started}, "bob")
        self.assertFalse(self.live.end_requested.is_set())
        self.assertEqual(self.live.dispatch(shown, "bob"), {"ok": True})
        self.assertTrue(self.live.end_requested.is_set() and self.live.stop_requested.is_set())
        self.cp.audit.assert_called_once_with({"kind": "live_end_other"})
        self.live.active = False
        with self.assertRaisesRegex(*refused("changed")):
            self.live.dispatch(shown, "bob")

    def test_another_browser_never_ends_a_session_in_the_middle_of_its_lane_switch(self):
        # its owner may not cancel there either: the production lane would stay stopped (code review of v1.79.0)
        self.activate("alice")
        self.live.since = 1798745400.7
        shown = {"op": "end_other", "started": 1798745400700}
        for stage in panel.SWITCHING:
            self.live.mark(stage)
            with self.subTest(stage=stage), self.assertRaisesRegex(*refused("working")):
                self.live.dispatch(shown, "bob")
        self.assertFalse(self.live.stop_requested.is_set())
        # Live's own start-up after the switch (its workers can wait minutes): ended at serve's next check
        for stage in ("integrity", "asr", "install"):
            self.live.mark(stage)
            self.live.stop_requested.clear()
            with self.subTest(stage=stage):
                self.assertEqual(self.live.dispatch(shown, "bob"), {"ok": True})

    def test_control_requires_owner_and_current_session(self):
        self.activate("alice", stage="checking")
        for owner, session in (("bob", SID), ("alice", "f" * 32), ("alice", None)):
            for op in ("cancel", "end"):
                with (
                    self.subTest(owner=owner, session=session, op=op),
                    self.assertRaisesRegex(*refused("changed")),
                ):
                    self.live.dispatch({"op": op, "session": session}, owner)
        self.assertFalse(self.live.stop_requested.is_set())

    def test_cancel_allowed_during_audio_setup_and_wait_only(self):
        self.activate("alice")
        request = {"op": "cancel", "session": SID}
        for stage in ("stopping", "engine", "integrity"):
            self.live.mark(stage)
            with self.subTest(stage=stage), self.assertRaisesRegex(*refused("working")):
                self.live.dispatch(request, "alice")
        self.assertFalse(self.live.stop_requested.is_set())
        self.live.mark("install")
        self.assertEqual(self.live.dispatch(request, "alice"), {"ok": True})
        self.assertTrue(self.live.stop_requested.is_set())
        self.live.stop_requested.clear()
        self.live.mark("waiting", requests=1, proxy=0)
        self.assertEqual(self.live.dispatch(request, "alice"), {"ok": True})
        self.assertTrue(self.live.stop_requested.is_set())

    def test_conversation_ops_reach_the_worker_only_when_ready(self):
        self.activate("alice", stage="ready", path=SOCK)
        with mock.patch.object(
            panel.live_transport, "call", return_value={"r": 1}
        ) as call:
            self.assertEqual(
                self.live.dispatch({"op": "status"}, "alice")["room"], {"r": 1}
            )
            self.live.dispatch({"op": "end", "session": SID}, "alice")
            with self.assertRaisesRegex(*refused("working")):
                self.live.dispatch({"op": "cancel", "session": SID}, "alice")
        self.assertEqual(
            call.call_args_list, [mock.call(SOCK, "status"), mock.call(SOCK, "end")]
        )

    def test_plan_is_exclusive_and_refused_during_a_session(self):
        with mock.patch.object(
            panel.plan, "make", return_value=(OLD, {"consent": CONSENT})
        ) as make:
            self.assertEqual(
                self.live.dispatch({"op": "plan"}, "a"), {"consent": CONSENT}
            )
            with self.live.planning, self.assertRaisesRegex(*refused("job_busy")):
                self.live.dispatch({"op": "plan"}, "a")
            self.activate("bob")
            with self.assertRaisesRegex(*refused("in_use")):
                self.live.dispatch({"op": "plan"}, "a")
        make.assert_called_once_with(self.cp, self.home)
        self.assertFalse(self.live.planning.locked())

    def test_sync_the_directories_holding_the_new_recovery_files(self):
        # The boot hook and the UI can live on different filesystems.
        self.cp.CONFIG_DIR = self.home / "settings"
        self.cp.CONFIG_DIR.mkdir()
        synced = []

        def check(fd):
            synced.append(Path(f"/proc/self/fd/{fd}").resolve())

        with mock.patch.object(panel.os, "fsync", side_effect=check):
            self.live.save(
                {"profiles": ["a" * 64, "b" * 64], "profile": ["256k", "compact"]}
            )
        self.assertIn(self.cp.CONFIG_DIR.resolve(), synced)
        self.assertIn(self.live.saved.parent.resolve(), synced)
        self.assertLess(
            synced.index(self.cp.CONFIG_DIR.resolve()),
            synced.index(self.live.saved.parent.resolve()),
        )

    def test_no_incomplete_record_if_either_initial_write_fails(self):
        marker = self.cp.CONFIG_DIR / ".live-profile"
        record = {"profiles": ["a" * 64, "b" * 64], "profile": ["256k", "compact"]}
        real = panel._replace
        for fail in (marker, self.live.saved):

            def write(path, content):
                if path == fail:
                    raise OSError("disk full")
                real(path, content)

            with (
                self.subTest(path=fail.name),
                mock.patch.object(panel, "_replace", write),
            ):
                with self.assertRaises(OSError):
                    self.live.save(record)
                self.assertIsNone(self.live.record)
                self.assertFalse(marker.exists())
                self.assertFalse(self.live.saved.exists())

    def test_recovery_information_keeps_its_receipt_if_dismiss_fails(self):
        marker = self.cp.CONFIG_DIR / ".live-profile"
        data = {"profiles": ["a" * 64, "b" * 64], "profile": ["256k", "compact"]}
        self.live.save(data)
        real = Path.unlink

        def remove(path, **kw):
            if path == self.live.saved:
                raise OSError("read only")
            return real(path, **kw)

        with mock.patch.object(Path, "unlink", remove), self.assertRaises(OSError):
            self.live.save(None)
        self.assertTrue(marker.exists())
        self.assertEqual(self.live.record, json.loads(self.live.saved.read_text()))

    def test_stale_receipt_is_retired_only_after_the_writer_releases_the_lock(self):
        marker = self.cp.CONFIG_DIR / ".live-profile"
        marker.write_text("b" * 64 + " 1m shared\n")
        with (self.cp.CONFIG_DIR / ".live.lock").open("a") as lease:
            panel.fcntl.flock(lease, panel.fcntl.LOCK_EX)
            self.assertIsNone(panel.Live(self.cp).record)
            self.assertTrue(marker.exists())
        self.assertIsNone(panel.Live(self.cp).record)
        self.assertFalse(marker.exists())

    def test_temporary_client_marker_survives_reload_until_the_user_chooses(self):
        marker = self.cp.CONFIG_DIR / ".live-profile"
        record = {
            "unit": None,
            "lane": None,
            "changed": False,
            "profile": ["256k", "compact"],
            "profiles": ["a" * 64, "b" * 64],
            "nano_stamp": "a" * 64,
            "old_stamp": None,
            "off": None,
        }
        self.live.save(record)
        self.assertEqual(marker.read_text(), "b" * 64 + " 256k compact\n")
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
        again = panel.Live(self.cp)
        self.assertNotIn("invalid", again.record)
        self.assertTrue(marker.exists())
        again.dispatch({"op": "dismiss", "token": again.record["token"]}, "a")
        self.assertFalse(marker.exists())

    def test_dismiss_forgets_only_the_restore_record(self):
        self.live.save({"unit": None, "lane": None})
        token = self.live.record["token"]
        history = self.home / "history.sqlite3"
        history.write_bytes(b"kept")
        self.activate("alice")
        with self.assertRaisesRegex(*refused("state_changed")):
            self.live.dispatch({"op": "dismiss", "token": token}, "alice")
        self.live.active = False
        with self.assertRaisesRegex(*refused("state_changed")):
            self.live.dispatch({"op": "dismiss", "token": "wrong"}, "alice")
        self.assertTrue(self.live.saved.exists())
        self.assertEqual(
            self.live.dispatch({"op": "dismiss", "token": token}, "alice"), {"ok": True}
        )
        self.assertFalse(self.live.saved.exists())
        self.assertEqual(history.read_bytes(), b"kept")
        self.assertEqual((self.live.record, self.live.stage), (None, {"stage": "idle"}))

    def test_erase_is_refused_during_a_session(self):
        self.activate("alice")
        with (
            mock.patch.object(panel, "History") as history,
            self.assertRaisesRegex(*refused("in_use")),
        ):
            self.live.dispatch({"op": "erase", "id": "0" * 32}, "alice")
        history.return_value.forget.assert_not_called()

    def test_active_session_only_allows_enabling_protections(self):
        self.assertFalse(self.live.blocks("unit", {"verb": "stop"}))
        self.activate()
        for action, params in (
            ("box_setting", {"set": "memory-guard on"}),
            ("box_setting", {"set": "anti-freeze on"}),
            ("diag_bundle", {}),
            ("gpu_clock", {}),
        ):
            self.assertFalse(self.live.blocks(action, params), (action, params))
        for action, params in (
            ("box_setting", {"set": "memory-guard off"}),
            ("unit", {"verb": "stop"}),
            ("switch", {}),
        ):
            self.assertTrue(self.live.blocks(action, params), (action, params))

    def test_broken_record_is_preserved_until_user_dismisses(self):
        for raw in (b"{", b'{"unit":"missing.service","lane":"gone"}'):
            self.live.saved.write_bytes(raw)
            with mock.patch.object(panel.lanes, "_lanes", return_value={}):
                live = panel.Live(self.cp)
            public = live.snapshot("alice")["restore"]
            self.assertTrue(public["invalid"])
            with self.assertRaisesRegex(*refused("review_restore")):
                live.claim({"op": "restore", "token": public["token"]}, "alice")
            self.assertEqual(self.live.saved.read_bytes(), raw)
            live.dispatch({"op": "dismiss", "token": public["token"]}, "alice")
            self.assertFalse(live.saved.exists())

    def test_save_cannot_promise_a_restore_on_disk_failure(self):
        self.live.save({"changed": False})
        previous = self.live.record
        with mock.patch.object(panel.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.live.save({"changed": True})
        self.assertIs(self.live.record, previous)
        self.assertEqual(json.loads(self.live.saved.read_bytes()), previous)

    def test_restore_record_survives_a_cockpit_restart(self):
        self.live.save(
            {
                "unit": "old.service",
                "lane": "old",
                "changed": True,
                "profile": ["256k", "compact"],
                "nano_stamp": "a" * 64,
                "old_stamp": None,
                "off": None,
                "activation": list(ACTIVATION),
            }
        )
        with mock.patch.object(
            panel.lanes, "_lanes", return_value={"old.service": "old"}
        ):
            again = panel.Live(self.cp)
        self.assertEqual(again.record, {**self.live.record, "activation": ACTIVATION})
        self.assertEqual(
            again.snapshot("someone")["restore"]["token"], self.live.record["token"]
        )

    def test_detail_without_history_database_is_empty_like_list(self):
        self.assertEqual(
            self.live.dispatch({"op": "history"}, "a"), {"sessions": [], "more": False}
        )
        self.assertEqual(
            self.live.dispatch({"op": "detail", "id": "0" * 32}, "a"),
            {"entries": [], "next": None},
        )

    def test_unknown_op_is_a_bad_request(self):
        with self.assertRaisesRegex(*refused("bad_request")):
            self.live.dispatch({"op": "reboot"}, "alice")


class FakeHandler:
    def __init__(self, path="/api/live", cross=False):
        self.path, self.cross, self.headers = path, cross, {}
        self.send_json = mock.Mock(side_effect=lambda body, status=200: (body, status))
        self.send_bytes = mock.Mock()

    def from_another_site(self):
        return self.cross


class HandleTests(LiveCase):
    def call(self, owner, data=None, **handler):
        self.handler = FakeHandler(**handler)
        with mock.patch.object(panel, "session_id", return_value=owner):
            return self.live.handle(self.handler, data)

    def test_requires_a_signed_in_same_site_session(self):
        for owner, cross in ((None, False), ("alice", True)):
            with self.subTest(owner=owner, cross=cross):
                self.assertEqual(
                    self.call(owner, {"op": "status"}, cross=cross),
                    ({"error": "origin"}, 403),
                )

    def test_errors_are_mapped_without_echoing_details(self):
        errors = [panel.Refused("in_use"), ValueError("raw"), RuntimeError("/home/u/x")]
        with mock.patch.object(self.live, "dispatch", side_effect=errors):
            results = [self.call("alice", {"op": "plan"}) for _ in errors]
        self.assertEqual(
            results,
            [
                ({"error": "in_use"}, 409),
                ({"error": "bad_request"}, 400),
                ({"error": "unavailable"}, 503),
            ],
        )

    def test_greeting_only_for_the_active_owner(self):
        self.activate("alice", stage="ready", path=SOCK)
        self.assertEqual(
            self.call("bob", path="/api/live/greeting"), ({"error": "not_ready"}, 409)
        )
        with mock.patch.object(
            panel.live_transport, "call", return_value=b"RIFF"
        ) as call:
            self.call("alice", path="/api/live/greeting")
        call.assert_called_once_with(SOCK, "greeting")
        self.handler.send_bytes.assert_called_once_with(b"RIFF", "audio/wav")

    def test_stream_stays_bound_to_session_owner_and_cookie(self):
        self.activate("alice", stage="ready", path=SOCK)
        with mock.patch.object(panel.live_transport, "stream") as stream:
            self.call("alice", path="/api/live/stream")
        _, _, path, sid, alive = stream.call_args.args
        self.assertEqual((path, sid), (SOCK, SID))
        with mock.patch.object(panel, "session_id", return_value="alice"):
            self.assertTrue(alive())
            self.live.sid = "e" * 32
            self.assertFalse(alive())
            self.live.sid, self.live.active = SID, False
            self.assertFalse(alive())
        self.live.active = True
        with mock.patch.object(panel, "session_id", return_value=None):
            self.assertFalse(alive())

    def test_session_id_is_digest_of_first_valid_cookie(self):
        self.cp.ar.cookie_values.return_value = ["stale", "good", "other"]
        self.cp.cookie_authed = lambda raw: raw in ("cockpit=good", "cockpit=other")
        self.assertEqual(
            panel.session_id(self.cp, {"Cookie": "x"}), panel.plan.digest("good")
        )
        self.cp.cookie_authed = lambda raw: False
        self.assertIsNone(panel.session_id(self.cp, {"Cookie": "x"}))


if __name__ == "__main__":
    unittest.main()

"""Direct pairing, permission, scheduling and loss of contact in the beta."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spark_fixture import Box, Gate, machine, mock_counts, pin, request, wait_until
from test_spark_lanes import put, Q, N, UNITS, TEXT
from spark_pilot import APPROVAL_LIFE, OFFER_LIFE, CONTACT_LIFE


class PilotTest(unittest.TestCase):
    def setUp(self):
        p = mock_counts()
        p.start()
        self.addCleanup(p.stop)
        self.network = {}
        self.controller = self.box("left", machine(*TEXT))
        self.worker = self.box("right", machine("27b", "mistral-5-nano", active="27b"))
        self.cp = self.worker.cp

    def box(self, name, cp):
        box = Box(name, self.network, cp)
        self.addCleanup(box.close)
        if name != "left":
            self.controller.links.direct[name] = pin(name)
            box.links.direct["left"] = pin("left")
        return box

    def paired(self):
        self.controller.enable()
        self.worker.enable()

    def authorize(self):
        self.paired()
        return self.controller.accept(self.worker)

    def send(self, command):
        return self.controller.send("right", "run", **command)

    def test_pairing_alone_never_confers_control(self):
        self.assertEqual(self.worker.pilot.status(), {"enabled": False})
        self.controller.enable()
        self.assertEqual(self.controller.send("right", "offer"), {"error": "unavailable"})
        self.worker.enable()
        self.assertEqual(self.controller.send("right"), {"status": "expired"})
        self.assertEqual(self.controller.send("right", "offer"), {"status": "pending"})
        self.assertEqual(self.controller.send("right"), {"status": "pending"})
        hidden = self.worker.pilot.status()["local"]
        self.assertEqual(self.send(request(hidden, "mistral-5-nano")), {"error": "no_approval"})
        self.assertIsNone(self.worker.peer("left")["outgoing"])
        self.assertEqual(self.worker.decide("left", "deny"), {"status": "denied"})
        self.assertEqual(self.controller.send("right"), {"status": "denied"})
        self.assertFalse(self.cp.calls)

    def test_operator_checks_are_scoped_to_this_offer_and_direction(self):
        data = self.authorize()
        self.assertNotIn("private", json.dumps(data))
        visible = json.dumps(self.worker.pilot.status())
        self.assertNotIn(pin("left"), visible)
        self.assertNotIn(self.worker.pilot.peers["left"].incoming.nonce, visible)
        left = self.worker.peer("left")
        self.assertEqual(self.worker.send("left", "offer"), {"status": "pending"})
        self.assertEqual(self.worker.send("left"), {"status": "pending"})
        self.assertEqual(self.controller.send("right", "release"), {"status": "released"})
        self.assertEqual(self.controller.send("right", "offer"), {"status": "pending"})
        old = dict(op="approve", name="left", link=left["link"], marker=left["incoming"]["marker"], body=None)
        self.assertEqual(self.worker.pilot.handle(old), {"error": "changed"})
        self.assertNotEqual(left["incoming"]["marker"], self.worker.peer("left")["incoming"]["marker"])
        self.assertEqual(self.controller.send("right"), {"status": "pending"})

    def test_changed_pin_and_process_restart_forget_consent(self):
        original = self.authorize()
        command = request(original, "mistral-5-nano")
        old = self.controller.peer("right")
        self.worker.links.direct["left"] = pin("third")
        self.assertEqual(self.send(command), {"error": "changed"})
        self.worker.links.direct["left"] = pin("left")
        self.assertEqual(self.controller.send("right"), {"status": "expired"})
        self.controller.accept(self.worker)
        self.worker.pilot.close()
        self.worker.enable()
        self.assertEqual(self.controller.send("right"), {"status": "expired"})
        self.controller.links.direct["right"] = pin("new")
        self.assertNotEqual(old["link"], self.controller.peer("right")["link"])
        self.assertFalse(self.cp.calls)

    def test_pending_then_approval_can_expire(self):
        self.paired()
        now = [0]
        self.worker.pilot.clock = lambda: now[0]
        self.controller.send("right", "offer")
        now[0] += OFFER_LIFE
        self.assertEqual(self.worker.decide("left"), {"error": "expired"})
        self.assertEqual(self.controller.send("right"), {"status": "expired"})
        self.controller.accept(self.worker)
        now[0] += APPROVAL_LIFE
        self.assertEqual(self.controller.send("right"), {"status": "expired"})
        self.assertFalse(self.cp.calls)

    def test_returning_after_the_offer_window_reads_an_approval_given_on_time(self):
        self.paired()
        now = 0
        self.controller.pilot.clock = self.worker.pilot.clock = lambda: now
        self.assertEqual(self.controller.send("right", "offer"), {"status": "pending"})
        now = OFFER_LIFE - 1
        self.assertEqual(self.worker.decide("left"), {"status": "connected"})
        now = OFFER_LIFE + 60
        # The browser only polls outgoing requests in pending or connected state.
        self.assertEqual(self.controller.peer("right")["outgoing"]["state"], "pending")
        self.assertEqual(self.controller.send("right")["status"], "connected")
        now = OFFER_LIFE - 1 + APPROVAL_LIFE
        self.assertEqual(self.controller.send("right"), {"status": "expired"})
        self.assertFalse(self.cp.calls)

    def test_a_blocked_local_job_remains_readable_on_both_machines(self):
        change = request(self.authorize(), "mistral-5-nano")
        with patch.object(self.cp, "start_action", return_value=(409, {"error":"blocked"})):
            self.send(change)
            self.assertEqual(self.worker.done()["reason"], "blocked")
        local = self.worker.pilot.status()["local"]
        self.assertIsNotNone(local)
        self.assertEqual(local["job"]["state"], "blocked")
        latest = self.controller.send("right")["data"]
        self.assertEqual(latest["job"]["reason"], "blocked")
        self.assertEqual(latest["lane"], Q)
        self.assertFalse(self.cp.calls)

    def test_poll_after_a_lost_receipt_can_keep_an_owned_change_in_contact(self):
        self.cp.proxy = self.cp.count = 1
        cmd = request(self.authorize(), "mistral-5-nano")
        wire = self.controller.links
        with patch("spark_pilot.FOLLOW_INTERVAL", .04), patch.object(wire, "call", wraps=wire.call) as calls:
            wire.drop = True
            self.assertEqual(self.send(cmd), {"error": "unverified"})
            wire.drop = False
            wait_until(lambda: self.worker.jobs.latest.state == "waiting")
            job = self.controller.send("right")["data"]["job"]
            self.assertEqual((job["id"], job["own"]), (cmd["id"], True))
            access = self.controller.pilot.peers["right"].outgoing
            self.assertTrue(access.watching)
            self.assertTrue(self.worker.peer("left")["incoming"]["changing"])
            self.cp.count = self.cp.proxy = 0
            self.assertEqual(self.worker.done()["state"], "ready")
            wait_until(lambda: not access.watching)
            self.assertFalse(self.worker.peer("left")["incoming"]["changing"])
            ops = [call.args[2]["body"]["op"] for call in calls.call_args_list]
            self.assertEqual(ops.count("run"), 1)
            self.assertEqual(set(ops[1:]), {"poll"})
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])

    def test_start_a_different_lane_per_box(self):
        self.controller.enable()
        lanes = ["27b", "mistral-5-nano", "flash", "kolibri", "nemotron",
                 "qwen4-35b", "muse-glimmer", "cyber-frost-35b"]
        workers = [self.box("spark" + str(i), machine(*TEXT)) for i in range(2, 9)]
        for worker in workers:
            worker.enable()
        plans = [self.controller.accept(b) for b in workers]
        here = self.controller.pilot.status()["local"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [pool.submit(self.controller.local, "run", **request(here, lanes[0]))]
            for i, b in enumerate(workers):
                jobs.append(pool.submit(self.controller.send, b.name, "run", **request(plans[i], lanes[i+1])))
            for job in jobs:
                self.assertNotIn("error", job.result())
        for box, lane in zip([self.controller]+workers, lanes, strict=True):
            self.assertEqual(box.done()["state"], "ready")
            self.assertEqual(box.cp.calls, [(UNITS[lane], "start")])
            self.assertEqual(box.pilot.status()["local"]["lane"], UNITS[lane])
        self.assertFalse(self.worker.cp.calls)

    def test_all_registered_text_lanes_start_from_idle_in_a_fixture(self):
        for lane, unit in TEXT.items():
            with self.subTest(lane=lane):
                b = self.box("solo" + str(len(self.network)), machine(*TEXT))
                b.enable()
                body = request(b.pilot.status()["local"], lane)
                self.assertEqual(b.local("run", **body), {"status": "local"})
                self.assertEqual(b.done()["state"], "ready")
                self.assertEqual(b.cp.calls, [(unit, "start")])

    def test_wait_then_reconnect_before_stop(self):
        self.cp.count = self.cp.proxy = 2
        command = request(self.authorize(), "mistral-5-nano")
        self.send(command)
        wait_until(lambda: self.worker.jobs.latest.state == "waiting")
        self.controller.links.offline = True
        self.cp.count = 0
        self.assertIn("error", self.controller.send("right"))
        time.sleep(.04)
        self.assertEqual(self.worker.jobs.latest.reason, "busy")  # proxy still busy
        self.assertFalse(self.cp.held or self.cp.calls)
        self.cp.proxy = 0
        wait_until(lambda: self.worker.jobs.latest.reason is None)
        self.assertFalse(self.cp.held or self.cp.calls)
        self.controller.links.offline = False
        self.controller.send("right")
        result = self.worker.done()
        self.assertEqual((result["state"], result["stop"], result["interrupted"]), ("ready", "done", None))
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])
        self.assertFalse(self.cp.held)

    def test_missing_counts_can_be_cancelled_without_changes(self):
        self.cp.count = None
        command = request(self.authorize(), "mistral-5-nano")
        self.send(command)
        wait_until(lambda: self.worker.jobs.latest.reason == "no_metrics")
        self.assertEqual(self.send({**command, "id": "b"*32}), {"error": "busy"})
        self.assertEqual(self.controller.send("right", "cancel", id="c"*32), {"error": "changed"})
        self.worker.local("cancel", id=command["id"])
        self.assertEqual(self.worker.done()["state"], "cancelled")
        self.assertFalse(self.cp.calls)

    def test_full_receipts_do_not_expire_an_accepted_switch(self):
        data = self.authorize()
        first = request(data, "mistral-5-nano", "1" * 32)
        second = request(data, "mistral-5-nano", "2" * 32)
        checking, resume = threading.Event(), threading.Event()

        def wait_for_second(gate):
            checking.set()
            return resume.wait(3)

        with patch("spark_pilot.MAX_REQUESTS", 1), patch.object(Gate, "valid", wait_for_second):
            self.send(first)
            try:
                self.assertTrue(checking.wait(2))
                self.assertEqual(self.send(first)["status"], "connected")
                self.assertEqual(self.send(second), {"error": "busy"})
            finally:
                resume.set()
            self.assertEqual(self.worker.done()["state"], "ready")
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])

    def test_revoke_during_final_gate_check_prevents_stop(self):
        def revoke(gate):
            self.worker.decide("left", "deny")
            return True

        cmd = request(self.authorize(), "mistral-5-nano")
        with patch.object(Gate, "valid", revoke):
            self.send(cmd)
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"]), ("expired", "no_approval"))
        self.assertFalse(self.cp.held or self.cp.calls)

    def test_approval_is_serialized_through_acceptance_but_not_job_wait(self):
        # A different thread must be able to revoke at the very first wait.
        pilot, jobs = self.worker.pilot, self.worker.jobs
        accepted = self.cp.start_action
        order = []

        def available():
            if not pilot.lock.acquire(blocking=False):
                return False
            pilot.lock.release()
            return True

        def submit(**kwargs):
            order.append(("submit", pool.submit(available).result(2)))
            code, reply = accepted(**kwargs)
            self.cp.JOBS[reply["job"]].status = "running"
            return code, reply

        def waiting(_):
            order.append(("wait", pool.submit(available).result(2)))
            self.cp.JOBS[str(len(self.cp.calls))].status = "done"

        cmd = request(self.authorize(), "mistral-5-nano")
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.cp, "start_action", submit), \
                patch.object(jobs, "sleep", waiting):
            self.send(cmd)
            self.assertEqual(self.worker.done()["state"], "ready")
        self.assertEqual(order, [("submit", False), ("wait", True)] * 2)

    def test_stop_with_delayed_worker_keeps_gate_even_on_timeout(self):
        jobs = self.worker.jobs
        observed = []

        def delayed(*_):
            self.cp.JOBS["1"].status = "running"

        def advance(_):
            observed.append(self.cp.held)
            if len(observed) == 2:
                self.cp.JOBS["1"].status = "done"

        cmd = request(self.authorize(), "mistral-5-nano")
        with patch.object(self.cp, "after", delayed), patch.object(jobs, "sleep", advance), \
                patch("spark_jobs.MAX_STOP", 0):
            self.send(cmd)
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"]), ("failed", "timeout"))
        self.assertEqual(observed, [True, True])
        self.assertEqual(self.cp.calls, [(Q, "stop")])
        self.assertFalse(self.cp.held)

    def test_decline_and_disconnect_stop_a_pending_action(self):
        self.cp.count = 2
        cmd = request(self.authorize(), "mistral-5-nano")
        self.send(cmd)
        wait_until(lambda: self.worker.jobs.latest.state == "waiting")
        self.worker.decide("left", "deny")
        self.assertEqual(self.worker.done()["state"], "expired")
        self.controller.send("right")
        self.controller.accept(self.worker)
        self.send(cmd)
        wait_until(lambda: self.worker.jobs.latest.state == "waiting")
        self.worker.pilot.peers["left"].incoming.seen -= CONTACT_LIFE + 1
        self.assertEqual(self.worker.done()["state"], "expired")
        self.assertFalse(self.cp.calls)

    def test_only_exact_known_count_can_be_interrupted(self):
        data = self.authorize()
        i = 0
        for proxy, engine in ((2, 1), (2, None), (0, 0), (1, 2), (None, 2)):
            self.cp.count, self.cp.proxy = engine, proxy
            i += 1
            self.send(request(data, "mistral-5-nano", str(i)*32, 2))
            self.assertEqual(self.worker.done()["state"], "blocked")
            self.assertFalse(self.cp.held or self.cp.calls)
        self.cp.proxy = self.cp.count = 2
        self.send(request(data, "mistral-5-nano", interrupt=2))
        result = self.worker.done()
        self.assertEqual((result["state"], result["interrupted"]), ("ready", 2))
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])

    def test_stale_selection_expired_gate_and_stale_activation(self):
        data = self.authorize()
        put(self.cp, "mistral-5-nano")["model"] = "Example/Else"
        self.send(request(data, "mistral-5-nano"))
        self.assertEqual(self.worker.done()["reason"], "changed")
        data = self.controller.send("right")["data"]
        self.cp.valid = False
        self.send(request(data, "mistral-5-nano", "b"*32))
        self.assertEqual(self.worker.done()["reason"], "changed")
        self.assertFalse(self.cp.held)
        self.cp.valid = True
        self.cp.LIFE["enter"][Q] = "2"
        self.send(request(data, "mistral-5-nano", "c"*32))
        self.assertEqual(self.worker.done()["reason"], "changed")
        self.assertFalse(self.cp.calls)

    def test_lost_reply_and_repeated_confirmation_never_restart(self):
        cmd = request(self.authorize(), "mistral-5-nano")
        self.controller.links.drop = True
        self.assertEqual(self.send(cmd), {"error": "unverified"})
        self.worker.done()
        self.controller.links.drop = False
        self.assertEqual(self.send(cmd)["data"]["job"]["state"], "ready")
        self.assertEqual(self.send({**cmd, "target": Q}), {"error": "conflict"})
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])

    def test_revocation_after_stop_reports_partial_completion(self):
        cmd = request(self.authorize(), "mistral-5-nano")
        self.cp.after = lambda u, v: self.worker.decide("left", "deny")
        self.send(cmd)
        result = self.worker.done()
        self.assertEqual((result["state"], result["stop"]), ("expired", "done"))
        self.assertEqual(self.cp.calls, [(Q, "stop")])
        self.assertFalse(self.cp.held)

    def test_failed_client_stays_fenced_until_the_stop_has_no_job(self):
        # The sampler still reports an active service when systemctl times out.
        # Only a fresh read of systemd can show its queued or ongoing stop.
        self.cp.fail = "stop"
        class Partial(str):
            ok = False

        readings = iter(["ActiveState=active\nJob=32", "Job=\nActiveState=deactivating",
                         "", "ActiveState=inactive", "ActiveState=failed\nJob=40",
                         Partial("ActiveState=inactive\nJob="), "ActiveState=inactive\nJob="])
        observed = []

        def read(argv, timeout):
            observed.append((argv, self.cp.held, self.worker.jobs.latest.state))
            return next(readings)

        cmd = request(self.authorize(), "mistral-5-nano")
        with patch.object(self.cp, "run", read, create=True), patch.object(self.worker.jobs, "sleep", lambda _: None):
            self.send(cmd)
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"], result["stop"]), ("failed", "stop_failed", "accepted"))
        self.assertEqual(observed, [(["systemctl", "show", Q, "--all", "-p", "ActiveState,Job"], True, "failed")] * 7)
        self.assertEqual(self.cp.calls, [(Q, "stop")])
        self.assertFalse(self.cp.held)

    def test_missing_receipt_cannot_bypass_an_outstanding_systemd_job(self):
        cmd = request(self.authorize(), "mistral-5-nano")
        readings = iter(("ActiveState=deactivating\nJob=8", "ActiveState=inactive\nJob="))
        observed = []

        def read(argv, timeout):
            observed.append(self.cp.held)
            return next(readings)

        self.cp.after = lambda *_: self.cp.JOBS.clear()
        with patch.object(self.cp, "run", read, create=True), patch.object(self.worker.jobs, "sleep", lambda _: None):
            self.send(cmd)
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"]), ("failed", "stop_failed"))
        self.assertEqual(observed, [True, True])
        self.assertEqual(self.cp.calls, [(Q, "stop")])
        self.assertFalse(self.cp.held)

    def test_timeout_keeps_the_pin_after_a_worker_failure_and_a_lost_status(self):
        self.cp.fail = "stop"
        observed = []
        cmd = request(self.authorize(), "mistral-5-nano")

        def read(argv, timeout):
            observed.append(self.cp.held)
            if len(observed) == 1:
                raise OSError()
            if len(observed) == 2:
                return "ActiveState=deactivating\nJob=60"
            return "ActiveState=failed\nJob="

        with patch.object(self.cp, "run", read, create=True), patch("spark_jobs.MAX_STOP", 0), \
                patch.object(self.worker.jobs, "sleep", lambda _: None):
            self.send(cmd)
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"]), ("failed", "timeout"))
        self.assertEqual(observed, [True, True, True])
        self.assertEqual(self.cp.calls, [(Q, "stop")])
        self.assertFalse(self.cp.held)

    def test_stop_failure_keeps_next_start_out_and_releases_gate(self):
        self.cp.fail = "stop"
        with patch.object(self.cp, "run", return_value="ActiveState=active\nJob=", create=True):
            self.send(request(self.authorize(), "mistral-5-nano"))
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"]), ("failed", "stop_failed"))
        self.assertEqual(self.cp.calls, [(Q, "stop")])
        self.assertFalse(self.cp.held)

    def test_a_job_returning_done_is_not_a_ready_model(self):
        self.cp.skip = "start"
        with patch("spark_jobs.MAX_BOOT", 0.1):
            self.send(request(self.authorize(), "mistral-5-nano"))
            self.assertEqual(self.worker.done()["reason"], "timeout")
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])
        self.assertFalse(self.cp.held)

    def test_only_a_closed_command_shape_can_reach_the_worker(self):
        cmd = request(self.authorize(), "mistral-5-nano")
        for extra in ({"interrupt": False}, {"interrupt": 0}, {"interrupt": 1.0}, {"target": "other"},
                      {"target": UNITS["image"]}, {"revision": ""}, {"action": "switch"}):
            self.assertEqual(self.send({**cmd, **extra}), {"error": "invalid"})
        self.assertIsNone(self.worker.jobs.latest)
        self.assertFalse(self.cp.calls)

    def test_bad_upstream_status_never_becomes_a_cockpit_result(self):
        good = self.authorize()
        for change in ({"secret": "extra"}, {"lane": "private"}, {"requests": True},
                       {"version": "bad"}, {"job": {}}, {"options": [good["options"][0]]*2}):
            with patch.object(self.controller.links, "call", return_value={"status": "connected", "data": {**good, **change}}):
                self.assertEqual(self.controller.send("right"), {"error": "invalid"})

    def test_controller_follows_an_accepted_change_with_the_browser_asleep(self):
        self.cp.proxy = self.cp.count = 1
        cmd = request(self.authorize(), "mistral-5-nano")
        wire = self.controller.links
        with patch("spark_pilot.FOLLOW_INTERVAL", .04), patch.object(wire, "call", wraps=wire.call) as calls:
            self.assertTrue(self.send(cmd)["data"]["job"]["own"])
            wait_until(lambda: self.worker.jobs.latest.state == "waiting")
            self.cp.count = self.cp.proxy = 0
            self.assertEqual(self.worker.done()["state"], "ready")
            wait_until(lambda: not self.controller.pilot.peers["right"].outgoing.watching)
            ops = [call.args[2]["body"]["op"] for call in calls.call_args_list]
            self.assertEqual(ops[:1], ["run"])
            self.assertGreater(len(ops), 1)
            self.assertEqual(set(ops[1:]), {"poll"})
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])

    def test_withdrawing_approval_interrupts_contact_not_another_change(self):
        self.cp.proxy = self.cp.count = 1
        cmd = request(self.authorize(), "mistral-5-nano")
        with patch("spark_pilot.FOLLOW_INTERVAL", .03):
            self.send(cmd)
            wait_until(lambda: self.worker.jobs.latest.state == "waiting")
            access = self.controller.pilot.peers["right"].outgoing
            self.assertTrue(access.watching)
            self.worker.decide("left", "deny")
            wait_until(lambda: not access.watching)
        self.assertEqual(self.worker.done()["state"], "expired")
        self.assertFalse(self.cp.calls)

    def test_no_false_refusal_on_invalid_ack_after_dispatch(self):
        command = request(self.authorize(), "mistral-5-nano")
        call = self.controller.links.call

        def bad_ack(*args):
            call(*args)
            return {"status": "connected", "data": {"invalid": True}}

        with patch.object(self.controller.links, "call", side_effect=bad_ack):
            self.assertEqual(self.send(command), {"error": "unverified"})
        self.assertEqual(self.worker.done()["state"], "ready")
        self.assertEqual(self.controller.send("right")["data"]["job"]["id"], command["id"])
        self.assertEqual(self.cp.calls, [(Q, "stop"), (N, "start")])

    def test_second_controller_can_see_but_not_cancel_a_remote_change(self):
        self.cp.proxy = self.cp.count = 2
        cmd = request(self.authorize(), "mistral-5-nano")
        other = self.box("observer", machine("27b"))
        self.worker.links.direct[other.name] = pin(other.name)
        other.links.direct["right"] = pin("right")
        other.enable()
        other.accept(self.worker)
        self.send(cmd)
        wait_until(lambda: self.worker.jobs.latest.state == "waiting")
        self.assertFalse(other.send("right")["data"]["job"]["own"])
        self.assertEqual(other.send("right", "cancel", id=cmd["id"]), {"error": "changed"})
        self.assertTrue(self.controller.send("right")["data"]["job"]["own"])
        self.assertTrue(self.worker.pilot.status()["local"]["job"]["own"])
        self.assertEqual(self.worker.local("cancel", id=cmd["id"]), {"status": "local"})
        self.assertEqual(self.worker.done()["state"], "cancelled")
        self.assertFalse(self.cp.calls)

    def test_two_tabs_approving_the_same_code_dont_extend_permission(self):
        self.authorize()
        started = self.worker.pilot.peers["left"].incoming.since
        self.assertEqual(self.worker.decide("left"), {"status": "connected"})
        self.assertEqual(self.worker.pilot.peers["left"].incoming.since, started)

    def test_running_lane_is_visible_during_an_unrelated_local_job(self):
        self.paired()
        with self.cp.JOB_LOCK:
            view = self.worker.pilot.status()["local"]
            self.assertEqual(view["lane"], Q)
            self.assertTrue(all(not row["revision"] for row in view["options"]))
        put(self.cp, "mistral-5-nano", "failed")
        view = self.worker.pilot.status()["local"]
        option = next(row for row in view["options"] if row["unit"] == N)
        self.assertEqual((option["state"], option["reason"], option["revision"]), ("failed", "failed", None))

    def test_known_memory_shortage_after_stop_is_reported_as_such(self):
        cmd = request(self.authorize(), "mistral-5-nano")

        def shortage(unit, verb):
            self.cp.d["room"]["units"][N] = {"fits": False, "verdict": "no"}

        self.cp.after = shortage
        with patch("spark_jobs.MAX_DRAIN", .09):
            self.send(cmd)
            result = self.worker.done()
        self.assertEqual((result["stop"], result["reason"]), ("done", "memory"))
        self.assertEqual(self.cp.calls, [(Q, "stop")])

    def test_verify_leaves_a_grace_period_for_samplers_then_reports_a_clean_exit(self):
        self.controller.enable()
        self.controller.cp.skip = "start"
        t = [0]
        self.controller.jobs.clock = lambda: t[0]
        self.controller.jobs.sleep = lambda dt: t.__setitem__(0, t[0] + dt)
        cmd = request(self.controller.pilot.status()["local"], "mistral-5-nano")
        self.controller.local("run", **cmd)
        result = self.controller.done()
        self.assertEqual((result["state"], result["reason"]), ("failed", "start_failed"))
        self.assertEqual(t[0], 15)

    def test_real_cockpit_queue_starts_and_switches_installed_text_units(self):
        # Exercise the actual action validators, job receipts, work queue
        # and completion contract. Only the systemd boundary is simulated.
        import os
        import tempfile
        from spark_fixture import model, settle
        from test_cockpit_http import FakeBox, load_cockpit, offline

        simulated = machine(*TEXT)
        actions = []

        def dispatch(job):
            u, verb = job.params["unit"], job.params["verb"]
            actions.append((job.argv, job.origin, job.action, box.cp.held))
            put(simulated, model(simulated, u), "ready" if verb == "start" else "stopped")
            settle(simulated)
            return True, [], {"rc": 0}

        with tempfile.TemporaryDirectory() as root, patch.dict(os.environ), patch.object(sys, "path", sys.path.copy()):
            cp = load_cockpit(Path(root))
            cp.run, cp._get_json = FakeBox(), offline
            # Keep the real service table, target names, timeouts and job locks.
            for field in ("STATE", "LIFE", "LAST_RUN", "unit_invocation", "unit_target",
                          "install_running", "pending_present", "lane_startable",
                          "count", "proxy", "held", "refuse", "valid"):
                setattr(cp, field, getattr(simulated, field))
            cp.refresh_owed = lambda: None
            cp.JOB_FUNCS["unit"] = dispatch
            with patch.object(cp.subprocess, "Popen", side_effect=AssertionError("no subprocess")) as popen:
                cp.DRY_RUN = False
                box = self.box("combined", cp)
                self.controller.enable()
                box.enable()
                data = self.controller.accept(box)
                self.assertEqual(len([opt for opt in data["options"] if opt["revision"]]), len(TEXT))
                for lane, ident in (("27b", "7"), ("mistral-5-nano", "8")):
                    command = request(data, lane, ident * 32)
                    self.assertNotIn("error", self.controller.send("combined", "run", **command))
                    self.assertEqual(box.done()["state"], "ready")
                    data = self.controller.send("combined")["data"]
                    self.assertEqual(data["lane"], TEXT[lane])
                self.assertFalse(cp.JOB_LOCK.locked())
                self.assertEqual([j.status for j in cp.JOBS.values()], ["done"] * 3)
                popen.assert_not_called()
        self.assertEqual(actions, [
            (["sudo", "-n", "/usr/bin/systemctl", verb, unit], "multi-spark", "unit", verb == "stop")
            for verb, unit in (("start", Q), ("stop", Q), ("start", N))
        ])

    def test_a_ready_sample_from_before_a_restart_cannot_confirm_the_new_start(self):
        command = request(self.authorize(), "mistral-5-nano")

        def advance_during_sample(unit, verb):
            if verb == "start":
                self.cp.LAST_RUN[unit] = "next"
                self.cp.unit_invocation.return_value = "next"

        self.cp.after = advance_during_sample
        with patch("spark_jobs.MAX_BOOT", .12):
            self.send(command)
            result = self.worker.done()
        self.assertEqual((result["state"], result["stop"], result["reason"]), ("failed", "done", "timeout"))

    def test_only_one_running_engine_can_confirm_a_start(self):
        command = request(self.authorize(), "mistral-5-nano")

        def competing_engine(unit, verb):
            if verb == "start":
                put(self.cp, "27b", "ready")

        self.cp.after = competing_engine
        with patch("spark_jobs.MAX_BOOT", .4):
            self.send(command)
            result = self.worker.done()
        self.assertEqual((result["state"], result["reason"]), ("failed", "conflict"))

    def test_block_after_stop_reports_a_failed_switch(self):
        command = request(self.authorize(), "mistral-5-nano")
        self.cp.deny = "start"
        self.send(command)
        result = self.worker.done()
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["stop"], "done")
        self.assertEqual(self.cp.calls, [(Q, "stop")])


class StopWait(unittest.TestCase):
    def switch(self, cp, on_wait=None, *, interrupt=None, counts=None):
        from spark_fixture import Gate, fake_counts
        from spark_jobs import Change, Jobs, _options

        now, waits = 0, []

        def advance(dt):
            nonlocal now
            self.assertFalse(cp.held or cp.calls)
            waits.append(change.reason)
            now += dt
            if on_wait:
                on_wait(len(waits))

        jobs = Jobs(cp, Gate, clock=lambda: now, sleep=advance)
        command = request({"options": _options(cp)[2]}, "mistral-5-nano", interrupt=interrupt)
        change = jobs.latest = Change(owner="test", created=now, **command)
        jobs.permitted = lambda: True
        with patch("spark_lanes.counts", side_effect=counts or fake_counts), patch("spark_jobs.MAX_WAIT", 9):
            jobs._run(change, lambda idle: now > idle)
        self.assertFalse(cp.held)
        return change, waits

    def test_wait_survives_two_publications_of_the_same_ready_run(self):
        cp = machine("27b", "mistral-5-nano", active="27b")
        cp.count = 1
        engine, enter, invocation = cp.LIFE["ready_runs"][Q]
        fresh = dict(engine)

        def publish(step):
            if step == 1:
                cp.count = 0
                cp.LIFE["ready_runs"][Q] = (fresh, enter, invocation)
            if step == 2:
                cp.d["lifecycle"]["engines"][Q] = fresh

        change, waits = self.switch(cp, publish)
        self.assertEqual((change.state, waits), ("ready", ["busy", "stale", None]))
        self.assertEqual(cp.calls, [(Q, "stop"), (N, "start")])

    def test_preflight_busy_then_unknown_final_count_each_require_a_new_poll(self):
        from spark_fixture import fake_counts
        cp = machine("27b", "mistral-5-nano", active="27b")
        cp.install_running.side_effect = lambda: cp.install_running.call_count == 1
        missed = False

        def readings(cp, unit, **kwargs):
            nonlocal missed
            if cp.held and not missed:
                missed = True
                return {"error": "counts_unknown"}
            return fake_counts(cp, unit)

        change, waits = self.switch(cp, counts=readings)
        self.assertEqual((change.state, waits), ("ready", ["busy", None, "no_metrics", None]))
        self.assertEqual(cp.calls, [(Q, "stop"), (N, "start")])

    def test_wait_cannot_authorize_a_different_run_target_or_competing_engine(self):
        for reason, alter in (("changed", lambda c: c.LAST_RUN.update({Q: "next"})),
                              ("changed", lambda c: setattr(c.unit_invocation, "return_value", "next")),
                              ("changed", lambda c: put(c, "mistral-5-nano").update(model="other")),
                              ("conflict", lambda c: put(c, "flash", "ready"))):
            with self.subTest(reason=reason):
                cp = machine("27b", "mistral-5-nano", active="27b")
                cp.count = 1

                def during_wait(step, cp=cp, alter=alter):
                    if step == 1:
                        cp.count = 0
                        alter(cp)

                change, _ = self.switch(cp, during_wait)
                self.assertEqual((change.state, change.reason, cp.calls), ("blocked", reason, []))

    def test_no_retry_of_interrupt_or_dispatch_and_no_deadline_extension(self):
        cp = machine("27b", "mistral-5-nano", active="27b")
        cp.install_running.return_value = True
        cp.proxy = cp.count = 1
        change, waits = self.switch(cp, interrupt=1)
        self.assertEqual((change.state, change.reason, waits), ("blocked", "busy", []))

        cp.proxy = cp.count = 0
        change, _ = self.switch(cp)
        self.assertEqual((change.state, change.reason, change.ended), ("expired", "timeout", 9))

        cp.install_running.return_value = False
        cp.deny = "stop"
        change, waits = self.switch(cp)
        self.assertEqual((change.state, change.reason, waits), ("blocked", "busy", []))
        self.assertFalse(cp.calls)


if __name__ == "__main__":
    unittest.main()

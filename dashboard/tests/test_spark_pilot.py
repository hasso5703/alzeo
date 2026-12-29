"""Direct pairing, permission, scheduling and loss of contact in the beta."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from spark_fixture import Box, machine, mock_counts, pin, request, wait_until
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

    def test_stop_failure_keeps_next_start_out_and_releases_gate(self):
        self.cp.fail = "stop"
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

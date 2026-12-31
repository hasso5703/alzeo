"""OpenCode question and approval lifecycles in an isolated Live import."""

import asyncio
import os
import sys
import time
import types
import unittest


def _stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module


class _ClientError(Exception):
    pass


from pathlib import Path
from unittest import mock

path = Path(__file__).resolve().parents[2] / "servers/live"
with (
    mock.patch.dict(sys.modules),
    mock.patch.dict(os.environ, {"ALZEO_LIVE_CONFIG": "/nonexistent"}, clear=True),
    mock.patch.object(sys, "path", [str(path), *sys.path]),
):
    for name in ("voiceagent", "approvals"):
        sys.modules.pop(name, None)
    os.environ.setdefault("ALZEO_LIVE_CONFIG", "/nonexistent")
    os.environ.pop("ALZEO_LIVE_PROXY_PIN", None)
    _stub("aiohttp", web=types.SimpleNamespace(), ClientError=_ClientError)
    _stub("speechlang", tr=lambda text: text)
    _stub("voiceevents", Events=object)
    _stub("briefing")
    _stub("live_client", executable=None)
    _stub("agent_settings", REPO=None, preferences=None, connected_browser=None)
    _stub("locations", RELEASE=None, RUN=None)

    import voiceagent
    from approvals import Approvals

SESSION = "/session/ses_abc"
FORM = {
    "id": "frm_1",
    "sessionID": "ses_abc",
    "metadata": {"kind": "question"},
    "fields": [{"type": "string", "key": "q1"}],
}
REQUEST = [{"id": "per_1", "sessionID": "ses_abc", "permission": "bash"}]


def make_agent(rpc, owner):
    agent = voiceagent.Agent.__new__(voiceagent.Agent)
    agent.sess, agent.rpc, agent.owner, agent.stopping = SESSION, rpc, owner, False
    agent.delivery, agent.presented = asyncio.Lock(), {}
    return agent


class InterruptTests(unittest.IsolatedAsyncioTestCase):
    async def test_lost_transport_is_unconfirmed_and_never_automatically_resent(self):
        calls = []

        def lost(*args, **kwargs):
            calls.append(args[0])
            raise _ClientError("response was lost")

        agent = voiceagent.Agent.__new__(voiceagent.Agent)
        agent.base = "http://localhost"
        agent.oc = types.SimpleNamespace(request=lost)
        with self.assertRaisesRegex(RuntimeError, "confirm delivery"):
            await agent.rpc("/permission/per_1/reply", {"decision": "once"})
        self.assertEqual(calls, ["POST"])

    async def test_unconfirmed_interrupt_keeps_handling_requests(self):
        async def rpc(path, data=None, method=None):
            return {"interrupted": False}

        agent = make_agent(rpc, object())
        await agent.stop()
        self.assertFalse(agent.stopping)

    async def test_timed_out_interrupt_releases_stopping(self):
        async def rpc(path, data=None, method=None):
            await asyncio.sleep(10)

        agent = make_agent(rpc, object())
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(agent.stop(), 0.05)
        self.assertFalse(agent.stopping)
        self.assertFalse(agent.delivery.locked())

    async def test_confirmed_interrupt_stops_handling(self):
        async def rpc(path, data=None, method=None):
            return {"interrupted": True}

        agent = make_agent(rpc, object())
        await agent.stop()
        self.assertTrue(agent.stopping)


class FormTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls, self.events, self.fail_delete = [], [], None

        async def rpc(path, data=None, method=None):
            self.calls.append((method, path))
            if method == "DELETE" and self.fail_delete:
                raise RuntimeError(self.fail_delete)
            return [FORM] if path == SESSION + "/form" else None

        self.owner = object()
        self.agent = make_agent(rpc, self.owner)

    async def emit(self, kind, value):
        self.events.append((kind, value))

    async def test_unanswered_question_is_closed(self):
        await self.agent.forms(self.emit)
        self.assertEqual(self.events, [("form", FORM)])
        self.agent.presented["frm_1"] = time.monotonic() - 1
        await self.agent.forms(self.emit)
        self.assertEqual(self.events[-1], ("form_closed", "frm_1"))
        self.assertEqual(self.calls[-1][0], "DELETE")
        self.assertFalse(await self.agent.answer("frm_1", {"q1": "late"}, self.owner))

    async def test_failed_close_is_retried_later(self):
        self.fail_delete = "OpenCode 500"
        self.agent.presented["frm_1"] = time.monotonic() - 1
        await self.agent.forms(self.emit)
        self.assertEqual(self.events, [])
        self.assertGreater(self.agent.presented["frm_1"], time.monotonic())

    async def test_question_already_gone_counts_as_closed(self):
        self.fail_delete = "OpenCode 404"
        self.agent.presented["frm_1"] = time.monotonic() - 1
        await self.agent.forms(self.emit)
        self.assertEqual(self.events, [("form_closed", "frm_1")])

    async def test_confirmed_answer_extends_queued_questions(self):
        now = time.monotonic()
        self.agent.presented = {"frm_1": now + 5, "frm_2": now + 5, "frm_3": -1, "frm_4": 0}
        self.assertTrue(await self.agent.answer("frm_1", {"q1": "a"}, self.owner))
        self.assertGreater(self.agent.presented["frm_2"], now + voiceagent.FORM_IDLE - 1)
        self.assertEqual(self.agent.presented["frm_3"], -1)
        self.assertEqual(self.agent.presented["frm_4"], 0)


class Screen:
    dead = False

    def __init__(self):
        self.said = []

    async def say(self, kind, **info):
        self.said.append((kind, info))


def approval_agent(rpc, owner, screen=None):
    return types.SimpleNamespace(
        sess=SESSION,
        rpc=rpc,
        owner=owner,
        stopping=False,
        warming=False,
        screen=screen,
        delivery=asyncio.Lock(),
        redact=lambda text: text,
    )


class ApprovalTests(unittest.IsolatedAsyncioTestCase):
    async def test_close_releases_pending_and_late_permissions_without_granting_either(self):
        owner, screen, rpc = object(), Screen(), mock.AsyncMock()
        agent, approvals = approval_agent(rpc, owner, screen), Approvals()
        self.addAsyncCleanup(approvals.finish)
        await approvals.poll(agent, owner, REQUEST)
        await asyncio.sleep(0)
        self.assertIn("per_1", approvals.open)
        screen.dead = True
        approvals.reject_open()
        await asyncio.wait_for(approvals.tasks["per_1"], 1)
        await approvals.poll(agent, owner, [dict(REQUEST[0], id="per_2")])
        await asyncio.wait_for(approvals.tasks["per_2"], 1)
        self.assertEqual([x.args[1]["decision"] for x in rpc.await_args_list], ["reject"] * 2)
        self.assertEqual([k for k, _ in screen.said].count("permission"), 1)
        self.assertFalse(approvals.open)

    async def test_permission_arriving_after_close_does_not_wait_for_the_browser(self):
        owner, screen, rpc = object(), Screen(), mock.AsyncMock()
        screen.dead = True
        agent, approvals = approval_agent(rpc, owner, screen), Approvals()
        self.addAsyncCleanup(approvals.finish)
        await approvals.poll(agent, owner, REQUEST)
        await asyncio.wait_for(approvals.tasks["per_1"], 1)
        self.assertEqual(rpc.await_args.args[1]["decision"], "reject")

    async def test_explicit_choice_already_received_before_close_still_counts(self):
        owner, screen, rpc = object(), Screen(), mock.AsyncMock()
        agent, approvals = approval_agent(rpc, owner, screen), Approvals()
        self.addAsyncCleanup(approvals.finish)
        await approvals.poll(agent, owner, REQUEST)
        await asyncio.sleep(0)
        self.assertTrue(approvals.choose("permit:per_1:once"))
        screen.dead = True
        approvals.reject_open()
        await asyncio.wait_for(approvals.tasks["per_1"], 1)
        self.assertEqual(rpc.await_args.args[1], {"decision": "once"})

    async def test_failed_reply_is_shown_again(self):
        async def rpc(path, data=None):
            raise RuntimeError("OpenCode 500")

        owner = object()
        agent, approvals = approval_agent(rpc, owner), Approvals()
        await approvals.poll(agent, owner, REQUEST)
        await asyncio.gather(*approvals.tasks.values())
        self.assertNotIn("per_1", approvals.seen)
        await approvals.poll(agent, owner, REQUEST)
        self.assertIn("per_1", approvals.seen)
        await approvals.finish()

    async def test_confirmed_reply_is_never_repeated(self):
        sent = []

        async def rpc(path, data=None):
            sent.append(data)

        owner = object()
        agent, approvals = approval_agent(rpc, owner), Approvals()
        await approvals.poll(agent, owner, REQUEST)
        await asyncio.gather(*approvals.tasks.values())
        await approvals.poll(agent, owner, REQUEST)
        await approvals.finish()
        self.assertEqual([d["decision"] for d in sent], ["reject"])

    async def test_large_edits_must_be_visible_in_full_or_refused(self):
        sent = []

        async def rpc(path, data=None):
            sent.append(data)

        owner, screen = object(), Screen()
        agent = approval_agent(rpc, owner, screen)
        for size in (20000, 300000):
            approvals = Approvals()
            detail = "é" * size + "END_OF_COMMAND"
            await approvals.poll(agent, owner, [{**REQUEST[0], "resources": [detail]}])
            for _ in range(3):
                await asyncio.sleep(0)
            if size == 20000:
                self.assertIn(detail, screen.said[0][1]["text"])
                self.assertTrue(approvals.choose("permit:per_1:once"))
            await asyncio.wait_for(asyncio.gather(*approvals.tasks.values()), 2)
            self.assertEqual(screen.said[-1][1]["state"], "once" if size == 20000 else "oversized")
            if size > 20000:
                self.assertFalse(any(m[0] == "permission" for m in screen.said))
            await approvals.finish()
            screen.said.clear()
        self.assertEqual([d["decision"] for d in sent], ["once", "reject"])

    async def test_cancelled_turn_releases_pending_request(self):
        async def rpc(path, data=None):
            raise AssertionError("no reply expected")

        owner, screen = object(), Screen()
        agent, approvals = approval_agent(rpc, owner, screen), Approvals()
        await approvals.poll(agent, owner, REQUEST)
        for _ in range(3):
            await asyncio.sleep(0)
        self.assertIn("per_1", approvals.open)
        await approvals.finish()
        self.assertNotIn("per_1", approvals.seen)
        self.assertEqual(
            screen.said[-1], ("permission_end", {"id": "per_1", "state": "unconfirmed"})
        )


if __name__ == "__main__":
    unittest.main()

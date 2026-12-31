"""Bridge explicit OpenCode approval requests to a single Live screen."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re

CHOICE = re.compile(r"permit:(per[A-Za-z0-9_]{1,160}):(once|reject)")
# Keep the entire action available for a decision, including large file
# edits. Never invite approval of a shortened or partial request.
MAX_DETAIL = 256 * 1024
ID = re.compile(r"per[A-Za-z0-9_]{1,160}")


class Approvals:
    """No blanket grants, automatic approvals, retries or voice confirmations."""

    def __init__(self):
        self.open = {}
        self.tasks = {}
        self.seen = set()

    def choose(self, text):
        match = CHOICE.fullmatch(text)
        if not match:
            return False
        item = self.open.get(match[1])
        if item and not item[0].done():
            item[0].set_result(match[2])
        return True

    def reject_open(self):
        """Resolve only unanswered prompts when the room closes for good."""
        for choice, _ in self.open.values():
            if not choice.done():
                choice.set_result("reject")

    async def restore(self, screen):
        for rid, (choice, detail) in list(self.open.items()):
            if not choice.done():
                await screen.say("permission", id=rid, text=detail)

    async def poll(self, agent, owner, requests):
        for req in requests:
            rid = req.get("id", "")
            if (
                not isinstance(rid, str)
                or not ID.fullmatch(rid)
                or req.get("sessionID") != agent.sess.split("/")[-1]
                or rid in self.seen
            ):
                continue
            if agent.stopping or agent.owner is not owner:
                return
            self.seen.add(rid)
            # Do not keep the payload in history or play it through the speaker.
            fields = {k: v for k, v in req.items() if k not in ("id", "sessionID", "time")}
            info = json.dumps(fields, ensure_ascii=False, indent=2)
            if agent.screen is not None:
                info = agent.redact(info)
            self.tasks[rid] = asyncio.create_task(self._respond(agent, owner, rid, info))
        for rid, t in list(self.tasks.items()):
            if t.done():
                del self.tasks[rid]
                await t

    async def _respond(self, agent, owner, rid, detail):
        state = "unconfirmed"
        screen = agent.screen
        try:
            choice = asyncio.get_running_loop().create_future()
            oversized = len(detail.encode("utf-8")) > MAX_DETAIL
            if screen and not screen.dead and not agent.warming and not oversized:
                self.open[rid] = (choice, detail)
                await screen.say("permission", id=rid, text=detail)
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(asyncio.shield(choice), 300)
            async with agent.delivery:
                if agent.stopping or agent.owner is not owner:
                    return
                allow = choice.done() and choice.result() == "once"
                decision = (
                    {"decision": "once"}
                    if allow
                    else {
                        "decision": "reject",
                        "message": "No confirmation for this action in Alzeo Live.",
                    }
                )
                try:
                    await asyncio.wait_for(
                        agent.rpc(agent.sess + "/permission/" + rid + "/reply", decision),
                        8,
                    )
                except (RuntimeError, OSError, TimeoutError, ValueError):
                    # Never resubmit the decision. Re-present the action only if
                    # OpenCode still asks for an answer on a later poll.
                    pass
                else:
                    state = "once" if allow else "oversized" if oversized else "reject"
        finally:
            self.open.pop(rid, None)
            if state == "unconfirmed":
                # Covers failed replies, a stale owner and a cancelled turn.
                self.seen.discard(rid)
            if screen:
                await screen.say("permission_end", id=rid, state=state)

    async def finish(self):
        for t in self.tasks.values():
            if not t.done():
                t.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)
        self.tasks.clear()
        self.open.clear()
        self.seen.clear()

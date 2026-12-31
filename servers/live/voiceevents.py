"""Consume public output from the owned OpenCode session only.
The model gateway can also see compactions and nested models; it never speaks.
"""

import asyncio as a
import json, re
import aiohttp


def web_failure(name, err):
    # Only a normalized HTTP status. Never expose a raw diagnostic or URL.
    if name not in ("webfetch", "websearch_web_search") or not isinstance(err, str):
        return ""
    m = re.search(
        r"\b(?:HTTP(?:/[12](?:\.[01])?)?|status(?:\s+code)?)\s*[:=]?\s*([45][0-9]{2})\b",
        err[:1500],
        re.I,
    )
    return "HTTP " + m[1] if m else ""


class Events:
    def __init__(self, ag, emit):
        self.ag = ag
        self.emit = emit
        self.session = ag.sess.split("/")[-1]
        self.ready = a.Event()
        self.finished = a.Event()
        self.pending = {}
        self.seen = set()
        self.toolnames = {}
        self.results = set()
        self.lost = False
        self.current = set()
        self.outcome = None
        self.reader = None
        self.route = ag.sess

    async def open(self):
        self.reader = a.create_task(self.listen())
        await a.wait_for(self.ready.wait(), 4)
        if self.reader.done():
            raise RuntimeError("event connection")

    async def close(self):
        if self.reader:
            self.reader.cancel()
            await a.gather(self.reader, return_exceptions=True)

    async def listen(self):
        try:
            async with self.ag.oc.get(
                self.ag.base + "/api/event",
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=3),
            ) as res:
                if res.status != 200:
                    raise RuntimeError("connection failed")
                chunks = []
                async for raw in res.content.iter_chunked(32768):
                    chunks.append(raw)
                    if b"\n" not in raw:
                        if len(chunks) > 2048:
                            raise ValueError("oversize event")
                        continue
                    data = b"".join(chunks).split(b"\n")
                    chunks = [data.pop()]
                    for line in data:
                        if not line.startswith(b"data:"):
                            continue
                        try:
                            event = json.loads(line[5:])
                        except ValueError:
                            continue
                        if event.get("type") == "server.connected":
                            self.ready.set()
                        value = event.get("data") or {}
                        if value.get("sessionID") != self.session:
                            continue
                        await self.receive(event["type"], value)
        except Exception as e:
            if self.ag.test:
                print("event-error", type(e).__name__, flush=True)
        finally:
            self.lost = True
            self.ready.set()

    async def receive(self, k, d):
        mid = d.get("assistantMessageID")
        if k == "session.execution.started":
            self.finished.clear()
            self.outcome = None
        elif k in (
            "session.execution.succeeded",
            "session.execution.failed",
            "session.execution.interrupted",
        ):
            self.outcome = k.split(".")[-1]
            self.finished.set()
        elif k == "session.inbox.delivered":
            await self.emit("delivery", d["inboxID"])
        elif k == "session.step.started":
            self.current.add(mid)
            await self.emit("step", None)
        elif k == "session.reasoning.started":
            # Only the change of phase, no private text or token content.
            await self.emit("thinking", None)
        elif k == "session.text.delta":
            ident = (mid, d["ordinal"])
            if ident in self.seen:
                return
            delta = d.get("delta", "")
            self.pending[ident] = self.pending.get(ident, "") + delta
            if delta:
                await self.emit("part", delta)
        elif k == "session.text.ended":
            await self.finishtext(mid, d["ordinal"], d["text"])
        elif k == "session.tool.input.started":
            ident = (mid, d["id"])
            self.toolnames[ident] = d["name"]
            await self.emit("tool", (d["name"], d["id"]))
        elif k == "session.tool.called":
            name = self.toolnames.get((mid, d["id"]), "outil")
            await self.emit("started", (name, d["id"], d.get("input", {})))
        elif k in ("session.tool.success", "session.tool.failed"):
            ident = (mid, d["id"])
            await self.outcome_tool(
                mid, d["id"], self.toolnames.get(ident, "outil"), k.endswith("success"), d
            )
        elif k in (
            "session.compaction.started",
            "session.compaction.ended",
            "session.compaction.failed",
        ):
            await self.emit("compaction", k.rsplit(".", 1)[-1])

    async def finishtext(self, mid, n, txt):
        ident = (mid, n)
        if ident in self.seen:
            return
        prev = self.pending.pop(ident, "")
        self.seen.add(ident)
        if txt.startswith(prev) and len(txt) > len(prev):
            await self.emit("part", txt[len(prev) :])
        elif not txt.startswith(prev):
            await self.emit("replace", txt)
        if txt:
            await self.emit("visible", (mid, n, txt))

    async def outcome_tool(self, mid, item, name, ok, data):
        if (mid, item) in self.results:
            return
        self.results.add((mid, item))
        parts = data.get("content") or [] if ok else []
        code = web_failure(name, data.get("error")) if not ok else ""
        if code:
            parts = [{"type": "http_status", "value": code}]
        await self.emit("result", (name, item, ok, parts))

    async def settle(self, accepted):
        # The SSE stream is volatile. Reconcile from committed messages on a gap.
        if not self.finished.is_set() and not self.lost:
            try:
                await a.wait_for(self.finished.wait(), 0.20)
            except TimeoutError:
                self.lost = True
        # A late event must not race with replay. The authoritative ordinals
        # are per text block, independent from tool and reasoning counters.
        await self.close()
        recent = await self.ag.recent(48 if self.pending or self.lost else 10)
        inside = False
        for m in recent:
            if m.get("id") in accepted:
                inside = True
            if not inside and m.get("id") not in self.current:
                continue
            if m.get("type") == "idle":
                self.outcome = m.get("outcome", self.outcome)
            if m.get("type") != "assistant":
                continue
            n = 0
            for c in m.get("content") or ():
                if c.get("type") == "tool":
                    state = c.get("state", {})
                    if state.get("status") in ("completed", "error"):
                        await self.outcome_tool(
                            m["id"], c["id"], c["name"], state["status"] == "completed", state
                        )
                elif c.get("type") == "text":
                    await self.finishtext(m["id"], n, c["text"])
                    n += 1
        if self.outcome == "failed":
            raise RuntimeError("execution failed")

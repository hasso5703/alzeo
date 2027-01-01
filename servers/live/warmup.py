"""Preflight checks for a new conversation, before any user message is accepted."""

import asyncio


# Only these exit codes, emitted before opening the user's room, may trigger
# a second cold start. No user prompts, tool calls or failures are replayed.
PREFLIGHT = {81: "warm_agent", 82: "warm_audio", 83: "warm_voice"}


class CheckFailed(RuntimeError):
    def __init__(self, code):
        super().__init__(PREFLIGHT[code])
        self.code = code


async def checks(*steps):
    """Join all checks, including on failure, before closing shared clients."""
    running = {asyncio.create_task(step): code for code, step in steps}
    try:
        # Keep the first meaningful failure, without logging any exception
        # details from a client or retaining audio in a diagnostic file.
        done, _ = await asyncio.wait(running, return_when=asyncio.FIRST_EXCEPTION)
        for task, code in running.items():
            if task in done and task.exception() is not None:
                raise CheckFailed(code) from task.exception()
    finally:
        for task in running:
            if not task.done():
                task.cancel()
        await asyncio.gather(*running, return_exceptions=True)


async def prepare_until_stopped(preparation, stopped):
    """A cancelled startup must reach the OpenCode and session cleanup code."""
    work = asyncio.create_task(preparation)
    stop = asyncio.create_task(stopped.wait())
    try:
        await asyncio.wait((work, stop), return_when=asyncio.FIRST_COMPLETED)
        if stopped.is_set():
            return False
        await work
        return True
    finally:
        for task in (work, stop):
            if not task.done():
                task.cancel()
        await asyncio.gather(work, stop, return_exceptions=True)


def worker_response(trace, since):
    """Auxiliary model requests (e.g. titles) can follow the synthetic turn."""
    return next(
        (
            record
            for record in reversed(trace)
            if record["call"] > since
            and record.get("http") == 200
            and record.get("input_effort") == "high"
            and "text_ms" in record
            and {"read", "parole_mode"}.issubset(record.get("tools", ()))
        ),
        None,
    )

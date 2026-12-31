import speechlang as sl
import asyncio as a, contextlib
import numpy as np
from locations import RUN

SOCKET = RUN / "transcript.sock"


async def guess(path, x, draft):
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    data = draft.encode("utf-8")
    if len(data) > 8189:
        data = b""
    data = sl.lang().encode("ascii") + b"\n" + data
    if not 0 < len(pcm) <= 2 * 62 * 16000:
        raise ValueError("size")
    async with a.timeout(min(65.0, 12.0 + len(x) / 16000)):
        reader, writer = await a.open_unix_connection(str(path))
        try:
            writer.write(len(pcm).to_bytes(4, "big") + len(data).to_bytes(4, "big") + pcm + data)
            await writer.drain()
            n = int.from_bytes(await reader.readexactly(4), "big")
            if not 0 < n < 65536:
                raise ValueError("transcript")
            raw = (await reader.readexactly(n)).decode("utf-8")
            return {"choices": [{"finish_reason": "stop", "message": {"content": raw}}]}
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()


async def transcribe(x, draft, parse):
    # A worker or a malformed transcript cannot promote a draft to an instruction.
    try:
        return parse(await guess(SOCKET, x, draft))
    except (OSError, ValueError, TimeoutError, a.IncompleteReadError):
        return None

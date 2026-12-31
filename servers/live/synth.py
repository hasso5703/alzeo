import speechlang as sl

"""Bounded local speech requests. Retry only synthesis, never agent actions."""
import asyncio as a, contextlib
from locations import RUN

SOCKET = RUN / "kokoro.sock"


async def synth(path, txt):
    data = (sl.voice() + "\n" + txt).encode("utf-8")
    if not 0 < len(data) <= 3072 or len(txt) > 480:
        raise ValueError("size")
    async with a.timeout(6.0 + len(txt) * 0.025):
        reader, writer = await a.open_unix_connection(str(path))
        try:
            writer.write(len(data).to_bytes(4, "big") + data)
            await writer.drain()
            n = int.from_bytes(await reader.readexactly(4), "big")
            if not 2000 < n < 1800000:
                raise ValueError("invalid size")
            b = await reader.readexactly(n)
            if b[:4] != b"RIFF" or b[8:12] != b"WAVE":
                raise ValueError("invalid header")
            return b
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

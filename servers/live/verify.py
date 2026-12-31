import ctypes as c

import numpy as np
from locations import ASSETS, RELEASE


class Model:
    def __init__(self, profile):
        self.lib = lib = c.CDLL(str(RELEASE / "native/verify.so"))
        lib.create_asr.restype = c.c_void_p
        lib.create_asr.argtypes = [c.c_char_p, c.c_char_p, c.c_int]
        lib.close_asr.restype = None
        lib.close_asr.argtypes = [c.c_void_p]
        lib.decode_asr.restype = c.c_int
        lib.decode_asr.argtypes = [
            c.c_void_p,
            c.c_void_p,
            c.c_int,
            c.c_char_p,
            c.c_int,
            c.c_int,
            c.POINTER(c.c_int),
            c.c_char_p,
            c.c_int,
            c.c_int,
        ]
        root = ASSETS / "models"
        if profile not in ("cuda", "cpu"):
            raise ValueError("ASR mode")
        self.handle = lib.create_asr(
            bytes(root / "Qwen3-ASR-1.7B-Q8_0.gguf"),
            bytes(root / "mmproj-Qwen3-ASR-1.7B-Q8_0.gguf"),
            int(profile == "cuda"),
        )
        if not self.handle:
            raise RuntimeError("ASR unavailable")

    def close(self):
        if self.handle is not None:
            self.lib.close_asr(self.handle)
            self.handle = None

    def __call__(self, x, draft, block=16, peer=-1):
        x = np.ascontiguousarray(x, dtype="f")
        if (
            x.ndim != 1
            or not 1 <= len(x) <= 65 * 16000
            or len(draft) > 8200
            or not np.isfinite(x).all()
        ):
            raise ValueError("input")
        out = c.create_string_buffer(65536)
        stats = (c.c_int * 6)()
        n = self.lib.decode_asr(
            self.handle,
            x.ctypes.data,
            len(x),
            draft.encode(),
            int(64 + 16 * len(x) / 16000),
            block,
            stats,
            out,
            len(out),
            peer,
        )
        if n == -5:
            raise RuntimeError("recognition backend failed")
        if n < 0:
            raise ValueError(n)
        return out.raw[:n].decode("utf-8"), list(stats)

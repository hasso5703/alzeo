from pathlib import Path
import os, asyncio
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import onnxruntime as rt

HERE = Path(__file__).resolve().parent
from locations import ASSETS
from tokenizers import Tokenizer

os.environ["TOKENIZERS_PARALLELISM"] = "false"
P = ASSETS / "e5"


class Vector:
    def __init__(self):
        cfg = rt.SessionOptions()
        cfg.intra_op_num_threads = 2
        cfg.inter_op_num_threads = 1
        cfg.add_session_config_entry("session.intra_op.allow_spinning", "0")
        cfg.log_severity_level = 3
        self.model = rt.InferenceSession(
            str(P / "model_qint8_avx512_vnni.onnx"), cfg, providers=["CPUExecutionProvider"]
        )
        self.names = {x.name for x in self.model.get_inputs()}
        self.tokenizer = Tokenizer.from_file(str(P / "tokenizer.json"))
        self.tokenizer.enable_truncation(128)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id("<pad>"), pad_token="<pad>")

    def encode(self, rows):
        ts = self.tokenizer.encode_batch(rows)
        inp = np.array([t.ids for t in ts], dtype="int64")
        mask = np.array([t.attention_mask for t in ts], dtype="int64")
        feed = {"input_ids": inp, "attention_mask": mask}
        if "token_type_ids" in self.names:
            feed["token_type_ids"] = np.zeros_like(inp)
        x = self.model.run(None, feed)[0]
        if x.ndim == 3:
            x = np.sum(x * mask[:, :, None].astype("f"), axis=1)
        return x / (np.linalg.norm(x, axis=1, keepdims=True) + 1e-8)


_pool = ThreadPoolExecutor(1, thread_name_prefix="memoire")
_instance = None


def _encode(rows):
    global _instance
    if _instance is None:
        _instance = Vector()
    return _instance.encode(rows)


async def embed(rows):
    return await asyncio.get_running_loop().run_in_executor(_pool, _encode, rows)

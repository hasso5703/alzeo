import speechlang as sl
import ctypes as c, json
import numpy as np
import onnxruntime as rt
from locations import ASSETS, RELEASE

MD = ASSETS / "tiny"


def ort(f):
    o = rt.SessionOptions()
    o.intra_op_num_threads = 1
    o.inter_op_num_threads = 1
    o.log_severity_level = 3
    return rt.InferenceSession(str(f), sess_options=o, providers=["CPUExecutionProvider"])


sil = ort(MD / "silero_vad.onnx")
SR = np.array(16000, dtype=np.int64)


class Vad:
    def __init__(self):
        self.x = np.zeros((1, 576), np.float32)
        self.s = np.zeros((2, 1, 128), np.float32)

    def __call__(self, a):
        self.x[:, 64:] = a
        y, self.s = sil.run(None, {"input": self.x, "state": self.s, "sr": SR})
        self.x[:, :64] = self.x[:, -64:]
        return float(y[0, 0])


lib = c.CDLL(str(RELEASE / "native/tiny.so"))


def fn(name, r, *args):
    f = getattr(lib, "tinyasr_" + name)
    f.restype = r
    f.argtypes = args
    return f


v = c.c_void_p
sz = c.c_size_t
st = c.c_char_p
err = c.create_string_buffer(1024)
_load = fn("load_file", v, st, st, v, sz)
_set_threads = fn("set_threads", None, v, c.c_uint32)
_models = {}


def model(lang):
    package = sl.PROFILES[lang].package
    if package not in _models:
        root = MD
        mod = _load(bytes(root / (package + ".tzf")), bytes(MD / "silero_vad.onnx"), err, len(err))
        if not mod:
            raise RuntimeError("Streaming recognizer unavailable")
        _set_threads(mod, 2)
        _models[package] = mod
    return _models[package]


new = fn("session_new", v, v, st, v, c.c_uint32, c.c_int, v, sz)
push = fn("session_push", st, v, v, sz)
finish = fn("session_finish", st, v)
free = fn("session_free", None, v)


class Tiny:
    def __init__(self, lang="fr"):
        tmp = c.create_string_buffer(1024)
        self.s = new(model(lang), lang.encode("ascii"), None, 0, 0, tmp, len(tmp))
        if not self.s:
            raise RuntimeError("ASR unavailable")
        self.words = []
        self.tail = []
        self.p = None

    def parse(self, data):
        if not data:
            raise RuntimeError("ASR state lost")
        for d in json.loads(data):
            t = d["type"]
            if t == "replace":
                self.words = d["words"]
                self.tail = []
            if t == "commit":
                self.words.extend(d["words"])
                self.tail = []
            if t == "partial":
                self.tail = d["open"] + d["tail"]
            if t == "eou":
                self.p = float(d["p"])
        return " ".join(x["text"] for x in self.words + self.tail).strip()

    def feed(self, x):
        if not self.s:
            raise RuntimeError("closed")
        a = np.ascontiguousarray(x, dtype=np.float32)
        return self.parse(push(self.s, a.ctypes.data, len(a)))

    def close(self):
        if self.s:
            free(self.s)
            self.s = None

    def end(self):
        if not self.s:
            raise RuntimeError("closed")
        try:
            self.parse(finish(self.s))
            return " ".join(x["text"] for x in self.words).strip()
        finally:
            self.close()

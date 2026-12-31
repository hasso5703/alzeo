"""Local FP32 Kokoro worker. Single consumer, no text retained, CPU service is the fallback."""

import io
import os
import socketserver
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import speechlang as sl
from locations import ASSETS, RELEASE, RUN

CPU = os.environ.get("ALZEO_LIVE_DEVICE") == "cpu"
if not CPU:
    sys.path.insert(0, str(RELEASE / "ortgpu"))
import shutil
import tempfile

import espeakng_loader
import numpy as np
import onnxruntime as ort
from kokoro_onnx import EspeakConfig, Kokoro
from misaki.espeak import EspeakG2P

ROOT = ASSETS / "models"


def phonetics(session):
    # eSpeak resolves the absolute data directory. With a long venv path the
    # native library can exit while looking for its build machine's phontab.
    # A symlink does not help. Keep one short copy per synthesis process.
    directory = Path(tempfile.mkdtemp(dir=RUN, prefix="sp-")) / "espeak-ng-data"
    shutil.copytree(espeakng_loader.get_data_path(), directory)
    options = EspeakConfig(data_path=str(directory))
    engine = Kokoro.from_session(session, str(ROOT / "voices-v1.0.bin"), espeak_config=options)
    return engine, EspeakG2P(language="fr-fr")


def synth_engine(
    threads=2,
    search="HEURISTIC",
    *,
    budget=2400000000,
    workspace=1,
    strategy="kSameAsRequested",
):
    o = ort.SessionOptions()
    o.intra_op_num_threads = threads
    o.inter_op_num_threads = 1
    o.log_severity_level = 3
    o.add_session_config_entry("session.intra_op.allow_spinning", "0")
    gpu = {
        "cudnn_conv_algo_search": search,
        "use_tf32": 0,
        "gpu_mem_limit": budget,
        "arena_extend_strategy": strategy,
        "cudnn_conv_use_max_workspace": workspace,
    }
    if CPU:
        sess = ort.InferenceSession(
            str(ROOT / "kokoro-v1.0.onnx"), o, providers=["CPUExecutionProvider"]
        )
        return phonetics(sess)
    sess = ort.InferenceSession(
        str(ROOT / "kokoro-v1.0.onnx"),
        o,
        providers=[("CUDAExecutionProvider", gpu), "CPUExecutionProvider"],
    )
    if sess.get_providers()[0] != "CUDAExecutionProvider":
        raise RuntimeError("CUDA unavailable")
    opt = sess.get_provider_options()["CUDAExecutionProvider"]
    if str(opt.get("use_tf32", "")).lower() not in ("0", "false"):
        raise RuntimeError("FP32 required")
    if int(opt["gpu_mem_limit"]) != budget or opt["arena_extend_strategy"] != strategy:
        raise RuntimeError("memory policy")
    if str(opt["cudnn_conv_use_max_workspace"]).lower() not in (
        str(workspace),
        str(bool(workspace)).lower(),
    ):
        raise RuntimeError("workspace")
    sess.disable_fallback()
    return phonetics(sess)


def synth(voice, text, selected="ff_siwis"):
    engine, g2p = voice
    if selected not in sl.VOICES:
        raise ValueError("unsupported voice")
    lang = sl.SYNTH_LANG[selected[0]]
    if lang == "fr-fr":
        text, _ = g2p(text)
    samples, rate = engine.create(
        text, voice=selected, speed=1.04, lang=lang, is_phonemes=lang == "fr-fr"
    )
    if rate != 24000 or not 1000 < len(samples) < 24000 * 36 or not np.isfinite(samples).all():
        raise ValueError("invalid audio")
    with io.BytesIO() as data:
        with wave.open(data, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(24000)
            out.writeframes((samples.clip(-1, 1) * 32767).astype("<i2").tobytes())
        return data.getvalue()


class Request(socketserver.StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            n = int.from_bytes(self.rfile.read(4), "big")
            if not 0 < n <= 3072:
                return
            data = self.rfile.read(n)
            if len(data) != n:
                return
            selected, sep, txt = data.decode("utf-8").partition("\n")
            if not sep or selected not in sl.VOICES:
                return
            if "\0" in txt or len(txt) > 480 or not txt.strip():
                return
            b = synth(self.server.voice, txt, selected)
            self.wfile.write(len(b).to_bytes(4, "big") + b)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            pass
        except (UnicodeError, ValueError):
            return
        except Exception:  # noqa: BLE001 (opaque errors from the ONNX backend)
            # Give a fresh worker the next utterance if the runtime failed.
            # Do not log user text or retry the failed response in the background.
            raise SystemExit(1) from None


def main():
    os.umask(0o077)
    voice = synth_engine(4 if CPU else 2)
    for t in (
        "Bonjour.",
        "Bonjour, je t’écoute.",
        "Je suis prêt à répondre.",
        "La première étape est terminée, je vais maintenant vérifier si le résultat correspond à ce que tu voulais.",
    ):
        synth(voice, t)
    path = RUN / "kokoro.sock"
    server = socketserver.UnixStreamServer(str(path), Request)
    inode = path.stat().st_ino
    try:
        with server:
            server.voice = voice
            print("ready Kokoro", "cpu" if CPU else "cuda", ort.__version__, flush=True)
            server.serve_forever()
    finally:
        if path.is_socket() and path.stat().st_ino == inode:
            path.unlink()


if __name__ == "__main__":
    main()

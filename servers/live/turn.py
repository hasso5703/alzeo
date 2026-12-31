import numpy as np
import onnxruntime as ort

SR, N_FFT, HOP, N_MELS = 16000, 400, 160, 80
N_SAMPLES = 8 * SR


def _mel_filters():
    """HF mel filter bank, 201 bins, 80 filters, 0 to 8000 Hz, Slaney scale and norm (float64)."""
    mel_max = 15.0 + np.log(8000.0 / 1000.0) * (27.0 / np.log(6.4))
    m = np.linspace(0.0, mel_max, N_MELS + 2)
    f = np.where(m >= 15.0, 1000.0 * np.exp(np.log(6.4) / 27.0 * (m - 15.0)), 200.0 * m / 3.0)
    fft_f = np.linspace(0, SR // 2, N_FFT // 2 + 1)
    fd, sl = np.diff(f), f[None, :] - fft_f[:, None]
    fb = np.maximum(np.zeros(1), np.minimum(-sl[:, :-2] / fd[:-1], sl[:, 2:] / fd[1:]))
    return fb * (2.0 / (f[2:] - f[:-2]))[None, :]


MEL = _mel_filters()
WIN = np.hanning(N_FFT + 1)[:-1]


def whisper_features(audio):
    """audio : mono float32 16 kHz dans [-1, 1]. Retourne float32 (1, 80, 800)."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)[-N_SAMPLES:]
    x = np.pad(x, (N_SAMPLES - x.size, 0))
    x = (x - x.mean()) / np.sqrt(x.var() + 1e-7)
    xp = np.pad(x, N_FFT // 2, mode="reflect").astype(np.float64)
    fr = np.lib.stride_tricks.sliding_window_view(xp, N_FFT)[::HOP][:-1] * WIN
    spec = np.fft.rfft(fr, axis=-1).astype(np.complex64)
    power = np.abs(spec, dtype=np.float64) ** 2
    mel = np.log10(np.maximum(1e-10, MEL.T @ power.T)).astype(np.float32)
    mel = np.maximum(mel, mel.max() - 8.0)
    return ((mel + 4.0) / 4.0)[None, :, :].astype(np.float32)


def make_session(path="smart-turn-v3.2-cpu.onnx"):
    so = ort.SessionOptions()
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    so.inter_op_num_threads = so.intra_op_num_threads = 1
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(path, sess_options=so, providers=["CPUExecutionProvider"])


def predict_endpoint(sess, audio):
    feats = whisper_features(audio)
    assert feats.shape == (1, N_MELS, 800) and feats.dtype == np.float32
    prob = float(sess.run(None, {"input_features": feats})[0].reshape(-1)[0])
    return {"prediction": int(prob > 0.5), "probability": prob}


from locations import ASSETS

model = make_session(str(ASSETS / "smart-turn-v3.2-cpu.onnx"))


def score(audio):
    return predict_endpoint(model, audio)["probability"]

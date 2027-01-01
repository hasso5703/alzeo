"""Local verification over a private Unix socket. All data is in memory."""

import os
import socket
import socketserver
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import speechlang as sl
from locations import RUN
from recognition import foreign
from speechlang import normalized as norm
from verify import Model


def transcript(model, x, language, draft, block, peer=-1):
    """Qwen's reading of the whole sound, in the conversation's language."""
    tag = "language " + sl.PROFILES[language].name + "<asr_text>"
    # Predictions never become part of the input audio or chat prompt.
    # Only the full-signal verifier can populate the response.
    out, _ = model(x, tag + draft, block, peer)
    if not foreign(out, sl.PROFILES[language].name):
        return out
    heard = out.split("<asr_text>", 1)[1].strip()
    if len(heard.split()) > 2:
        return tag + heard  # a whole sentence in another language is what the person said: kept, in this conversation
    # Qwen names the language it heard before the words, and on a word or two it can name the wrong one ("Oui." read
    # as English "We.", a hum as Chinese): the draft of the recognizer of this conversation's language, of this very
    # sound, stands then, when it is as short (a longer draft is what the verifier did not confirm). Otherwise the
    # reading stays in the other language: not confirmed.
    return tag + draft.strip() if 0 < len(norm(draft).split()) <= 3 else out


def disconnected(s):
    try:
        return s.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
    except (TimeoutError, BlockingIOError):
        return False


class Client(socketserver.StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            head = self.rfile.read(8)
            if len(head) != 8:
                return
            n, q = int.from_bytes(head[:4], "big"), int.from_bytes(head[4:], "big")
            if not (0 < n <= 16000 * 62 * 2 and n % 2 == 0 and 0 <= q <= 8192):
                return
            b = self.rfile.read(n + q)
            if len(b) != n + q:
                return
            self.connection.setblocking(True)
            if disconnected(self.connection):
                return
            x = np.frombuffer(b, dtype="<i2", count=n // 2).astype("f") / 32768
            language, sep, draft = b[n:].decode("utf-8").partition("\n")
            if not sep or language not in sl.PROFILES:
                return
            if "\0" in draft:
                return
            out = transcript(
                self.server.model, x, language, draft, self.server.block, self.connection.fileno()
            )
            if disconnected(self.connection):
                return
            y = out.encode("utf-8")
            self.connection.settimeout(2.0)
            self.wfile.write(len(y).to_bytes(4, "big") + y)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            pass
        except RuntimeError:
            # Exit the failed backend. The supervisor can rewarm a CPU worker.
            raise SystemExit(1) from None
        except (ValueError, UnicodeError):
            try:
                self.wfile.write(bytes(4))
            except OSError:
                pass


def main():
    os.umask(0o077)
    profile = sys.argv[1]
    block = 16
    model = Model(profile)
    try:
        # Warm the audio encoder, the prompt and several verification lengths.
        for n in (1, 4, 8, int(block)):
            model(
                np.zeros(18432, "f"),
                "language French<asr_text>Bonjour, je suis ici.",
                n,
            )
        path = RUN / "transcript.sock"
        server = socketserver.UnixStreamServer(str(path), Client)
        inode = path.stat().st_ino
        try:
            with server:
                server.model = model
                server.block = int(block)
                print("ready Qwen3 ASR", profile, block, flush=True)
                server.serve_forever()
        finally:
            if path.is_socket() and path.stat().st_ino == inode:
                path.unlink()
    finally:
        model.close()


if __name__ == "__main__":
    main()

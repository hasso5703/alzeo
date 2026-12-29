#!/usr/bin/env python3
"""bench-agent's "TTFT per 1k added prompt tokens" is in the unit it prints.

It is the line the README calls the one to read: near zero means the prefix cache is
reused, a number that tracks the prompt means it is not. It divided seconds by tokens,
multiplied by 1,000 and printed "ms", so the value was 1,000 times too small: an engine
that re-prefilled the whole prompt (about 1,000 ms per 1k) printed "+1 ms", under a
sentence saying that near zero is a cache that works (found in review, 2026-09-24).

Run the CLI entry point against a local HTTP server. The server advances only the
benchmark's clock before each reply. A 31-token increase in prompt length represents
just 15.5 ms, less than ordinary scheduling noise on a busy runner.
"""
import contextlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import re
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

REPO = pathlib.Path(__file__).resolve().parents[1]
MS_PER_TOKEN = 0.5          # 500 ms per 1k prompt tokens: the slope the script must print


class Engine(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"data": [{"id": "m"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = sum(len(m["content"]) for m in req["messages"]) // 4
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        self.server.now += prompt * MS_PER_TOKEN / 1000.0
        out = req["max_tokens"]
        for data in ({"choices": [{"delta": {"content": "x" * 8}}]},
                     {"choices": [], "usage": {"prompt_tokens": prompt, "completion_tokens": out}}):
            self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.close_connection = True


class TheSlopeIsInMilliseconds(unittest.TestCase):
    def test_a_prefill_that_tracks_the_prompt_reads_as_one(self):
        path = REPO / "bench/bench-agent.py"
        spec = importlib.util.spec_from_file_location("bench_agent", path)
        bench = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bench)
        out = io.StringIO()
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Engine) as srv:
            srv.now = 100.0
            bench.time = SimpleNamespace(time=lambda: srv.now)
            argv = [str(path), "--port", str(srv.server_address[1]), "--turns", "4",
                    "--turn-tokens", "8", "--prefix-tokens", "2000"]
            thread = threading.Thread(target=srv.serve_forever, args=(.01,), daemon=True)
            thread.start()
            try:
                with patch.object(sys, "argv", argv), patch.dict(os.environ, QWEN38_API_KEY="k"), \
                        contextlib.redirect_stdout(out):
                    bench.main()
            finally:
                srv.shutdown()
                thread.join()
        text = out.getvalue()
        m = re.search(r"TTFT per 1k added prompt tokens\s+([+-]\d+) ms", text)
        self.assertIsNotNone(m, text)
        self.assertEqual(int(m.group(1)), MS_PER_TOKEN * 1000, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)

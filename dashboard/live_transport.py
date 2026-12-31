"""Same-origin audio transport for one active, authenticated Live conversation."""

from __future__ import annotations

import base64
import http.client
import json
import socket

from live_plan import Refused, require


def call(path, operation):
    require(
        operation in ("status", "greeting", "leave", "end", "interrupt"), "bad_request"
    )
    method = "GET" if operation in ("status", "greeting") else "POST"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(4)
        sock.connect(str(path))
        sock.sendall(
            f"{method} /{operation} HTTP/1.1\r\nHost: live\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode(
                "ascii"
            )
        )
        with http.client.HTTPResponse(sock, method=method) as response:
            response.begin()
            require(response.status != 409, "working")
            require(
                response.status == 200
                and response.length is not None
                and 0 < response.length <= 1_000_000,
                "not_ready",
            )
            data = response.read()
            if operation == "greeting":
                return data
            return json.loads(data)


def stream(cp, handler, path, session, alive):
    headers = handler.headers

    def single(name):
        values = headers.get_all(name, [])
        require(len(values) == 1, "bad_request")
        return values[0].strip()

    require(
        not handler.from_another_site()
        and single("Origin")
        and cp.ar.origin_allowed(single("Origin"), single("Host")),
        "origin",
    )
    require(
        single("Upgrade").lower() == "websocket"
        and "upgrade" in [x.strip().lower() for x in single("Connection").split(",")]
        and single("Sec-WebSocket-Version") == "13"
        and not headers.get("Transfer-Encoding")
        and not headers.get("Content-Length"),
        "bad_request",
    )
    key = single("Sec-WebSocket-Key")
    try:
        require(
            len(key) == 24 and len(base64.b64decode(key, validate=True)) == 16,
            "bad_request",
        )
    except ValueError as exc:
        raise Refused("bad_request") from exc
    # The browser echoes the conversation it meant to join. A stale page must
    # never attach to a new session, even on the same signed-in browser.
    protocol = "alzeo-live." + session
    require(single("Sec-WebSocket-Protocol") == protocol and alive(), "changed")
    handler.close_connection = True
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(str(path))
        # Cookies, browser headers and extensions stay outside the worker.
        sock.sendall(
            (
                "GET /stream HTTP/1.1\r\nHost: live\r\nConnection: Upgrade\r\n"
                f"Upgrade: websocket\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        head = bytearray()
        while b"\r\n\r\n" not in head:
            part = sock.recv(4096)
            require(part and len(head) < 8192, "not_ready")
            head.extend(part)
        response, frames = head.split(b"\r\n\r\n", 1)
        require(response.startswith(b"HTTP/1.1 101 ") and alive(), "in_use")
        accepts = [
            row.split(b":", 1)[1].strip()
            for row in response.split(b"\r\n")
            if row.lower().startswith(b"sec-websocket-accept:")
        ]
        require(len(accepts) == 1 and len(accepts[0]) == 28, "not_ready")
        try:
            handler.send_response_only(101)
            handler.send_header("Connection", "Upgrade")
            handler.send_header("Upgrade", "websocket")
            handler.send_header("Sec-WebSocket-Accept", accepts[0].decode("ascii"))
            handler.send_header("Sec-WebSocket-Protocol", protocol)
            handler.end_headers()
            if frames:
                handler.wfile.write(frames)
            handler.wfile.flush()
            sock.settimeout(10)
            cp.ar.pump(handler.connection, sock, alive, every=2)
        except OSError:
            # A disconnect is normal. After 101, never write an HTTP error to
            # this socket. The worker keeps the session available for resume.
            return

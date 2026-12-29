"""A local Spark switch reserves proxy admission only for the stop step."""
import concurrent.futures
import http.client
import http.server
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
KEY = "fixture-operator"
CHAT = "/v1/chat/completions"
MODEL = "qwen3.8-27b"


def load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


Gate = load("dashboard/spark_gate.py").Gate


class PairPilotBody(unittest.TestCase):
    def test_fragmented_body_shares_one_deadline(self):
        with mock.patch.dict(os.environ, {"UPSTREAM": "fixture://engine", "HOME": str(ROOT / "unused")}, clear=True):
            m = load("servers/keepalive-proxy.py")
        # Stop just after a successful decode, before any cockpit I/O.
        m._pair_box_of = lambda pin: None
        m.time = SimpleNamespace(monotonic=lambda: now)

        class Body(io.BytesIO):
            def readinto(self, buf):
                nonlocal now
                timeout = h.connection.settimeout.call_args.args[0]
                waits.append(timeout)
                now += min(delay, timeout)
                if delay > timeout:
                    raise TimeoutError()
                return super().readinto(memoryview(buf)[:chunk])

        for case, data, size, chunk, delay, status, expected in (
                ("complete", b"{}".ljust(2048) + b"x", 2048, 1536, 1, 409, [3.5, 2.5]),
                ("short", b"{}", 3, 2, 1, 400, [3.5, 2.5]),
                ("timeout", b"{  }", 4, 1, 1, 400, [3.5, 2.5, 1.5, 0.5]),
                ("expired", b"{}", 2, 1, 1.75, 400, [3.5, 1.75]),
                ("oversize", b"{}", 2049, 1, 1, 400, [])):
            with self.subTest(case=case):
                now, waits = 10, []
                h = m.H.__new__(m.H)
                h._pair_box, h._pair_pin = "peer", "fixture"
                h.headers = http.client.HTTPMessage()
                h.headers["Content-Type"] = "application/json"
                h.headers["Content-Length"] = str(size)
                h.connection, h._plain, h._done = mock.Mock(), mock.Mock(), mock.Mock()
                h.connection.gettimeout.return_value = 30
                with io.BufferedReader(Body(data)) as h.rfile:
                    h._pair_pilot()
                self.assertEqual(h._plain.call_args.args[0], status)
                self.assertEqual(waits, expected)
                if expected:
                    h.connection.settimeout.assert_called_with(30)
                    self.assertTrue(h._body_read)  # _plain must not start a second read via _linger


class SparkGate(unittest.TestCase):
    def setUp(self):
        with mock.patch.dict(os.environ, {"UPSTREAM": "fixture://engine", "HOME": str(ROOT / "unused")}, clear=True):
            m = self.m = load("servers/keepalive-proxy.py")
        m.log = lambda line: None
        m._api_key = lambda: KEY
        m.pair_conf = lambda: None
        m.pool_tokens = lambda: 100000
        m.H._sampling_refused = lambda *a: False
        m.H._served_name = lambda h, b: b
        m.H._watch_client = lambda *a: None
        m.H._keep_waiting = lambda *a: None
        self.opened = []

        def upstream(h, body, **kwargs):
            self.opened.append(h.path)
            response = io.BytesIO(b'{"ok":true}')
            response.headers = {"Content-Type": "application/json"}
            response.status = 200
            return response, None, None

        def relay(h, response, names):
            h._plain(response.status, response.headers, response.read())
            h._done("ok")

        m.H._open, m.H._relay = upstream, relay
        # A client can finish reading the response before _done releases
        # the generation. Wait for the handler, never for a particular count.
        finished = self.finished = threading.Event()

        class Handler(m.H):
            def do_POST(self):
                super().do_POST()
                # A nested gate call must not signal its caller's completion.
                if self.path.split("?")[0] != m.SPARK_GATE_PATH:
                    finished.set()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(self.server.shutdown)
        self.cp = SimpleNamespace(PROXY_BASE=f"http://127.0.0.1:{self.server.server_port}",
                                  api_key=lambda: KEY, PROXY_TLS={})
        self.gate = Gate(self.cp)

    def request(self, path=CHAT, data=None, method="POST", key=KEY):
        self.finished.clear()
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            body = json.dumps(data if data is not None else {"model": MODEL}).encode() if method == "POST" else None
            conn.request(method, path, body, {"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
            with conn.getresponse() as r:
                result = r.status, r.getheader("Retry-After"), r.read()
        finally:
            conn.close()
        if method == "POST" and path.split("?")[0] != self.m.SPARK_GATE_PATH:
            self.assertTrue(self.finished.wait(3), path)
        return result

    def test_idle_without_an_engine_and_release(self):
        self.assertEqual(self.request()[0], 200)
        self.assertFalse(self.gate.valid())
        self.assertTrue(self.gate.acquire(0))
        self.assertTrue(self.gate.valid())
        self.assertFalse(self.gate.acquire(0))
        for path in (CHAT, "/generate", "/api/generate", "/v1/messages", "/v1/messages/count_tokens", "/v1/systemone"):
            status, wait, body = self.request(path)
            self.assertEqual((status, wait), (503, "2"), path)
            self.assertIn(b"switching lanes", body)
            self.assertIn("detail" if path == self.m.SYSTEMONE_PATH else "error", json.loads(body))
        self.assertEqual(self.request("/health", method="GET")[0], 200)
        self.assertEqual(self.opened, [CHAT, "/health"])
        self.assertEqual(self.gate.count(), 0)
        self.gate.release()
        self.gate.release()
        self.assertFalse(self.gate.valid())
        self.assertEqual(self.request()[0], 200)

    def test_count_is_the_union_plus_system_one_and_ignores_outgoing_work(self):
        m, g = self.m, self.gate
        a, b, c = object(), object(), object()
        with m._GEN_LOCK:
            m._GENERATIONS.add(a)
            m._HELD.update((a, b))
            m._PAIR_HERE.update((a, c))
            m._SYSTEMONE_SENT[0] = 2
            m._PAIR_OUT["peer"] = 20
            m._FINISHING.add(object())
        self.assertEqual(g.count(), 5)
        with m._GEN_LOCK:
            m._HELD.remove(b)
        self.assertFalse(g.acquire(5))
        self.assertTrue(g.acquire(4))
        self.assertEqual(g.count(), 4)
        self.assertTrue(g.valid())

    def stop_directory(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cp.CONFIG_DIR = Path(tmp.name)
        self.m.PAIR_FILE = str(self.cp.CONFIG_DIR / "pair.json")
        self.addCleanup(self.gate.release)

    def test_unusable_stop_file_cannot_block_an_unrelated_chat(self):
        self.stop_directory()
        path = self.cp.CONFIG_DIR / ".spark-stop.lock"
        path.symlink_to("not-a-lock")
        self.assertEqual(self.request()[0], 200)
        self.assertTrue(self.gate.acquire(0))
        self.assertFalse(self.gate.pin(0))
        self.gate.release()
        self.assertEqual(self.request()[0], 200)

    def test_stop_pin_outlives_reservation_until_real_release(self):
        self.stop_directory()
        m, gate = self.m, self.gate
        m.time = mock.Mock(wraps=time)
        m.time.monotonic.return_value = 10
        self.assertTrue(gate.acquire(0))
        self.assertTrue(gate.pin(0))
        m.time.monotonic.return_value = 500
        self.assertEqual(self.request()[0], 503)
        self.assertFalse(Gate(self.cp).acquire(0))
        # Losing the local state or the reply to a release must not strand the proxy.
        with mock.patch.dict(os.environ, {"UPSTREAM": "fixture://engine", "QWEN38_PAIR_FILE": m.PAIR_FILE},
                             clear=True):
            restarted = load("servers/keepalive-proxy.py")
        self.assertTrue(restarted._spark_switching())
        with mock.patch.object(gate, "_post", return_value=None):
            gate.release()
        self.assertFalse(restarted._spark_switching())
        self.assertEqual(self.request()[0], 200)
        self.assertTrue(gate.acquire(0))
        self.assertTrue(gate.pin(0))

    def test_stop_pin_needs_current_owner_count_and_same_directory(self):
        self.stop_directory()
        m, gate = self.m, self.gate
        self.assertFalse(gate.pin(0))
        self.assertTrue(gate.acquire(0))
        self.assertFalse(gate.pin(1))
        gate.release()
        self.assertTrue(gate.acquire(0))
        with tempfile.TemporaryDirectory() as other, mock.patch.object(self.cp, "CONFIG_DIR", Path(other)):
            self.assertFalse(gate.pin(0))
        gate.release()
        m.time = mock.Mock(wraps=time)
        m.time.monotonic.return_value = 10
        self.assertTrue(gate.acquire(0))
        m.time.monotonic.return_value = 41
        self.assertFalse(gate.pin(0))
        self.assertEqual(self.request()[0], 200)

    def test_one_owner_expires_in_30_seconds_without_poll_extension(self):
        m, old, new = self.m, self.gate, Gate(self.cp)
        m.time = mock.Mock(wraps=time)
        m.time.monotonic.return_value = 10
        self.assertTrue(old.acquire(0))
        m.time.monotonic.return_value = 39.9
        self.assertTrue(old.valid())
        self.assertFalse(new.acquire(0))
        m.time.monotonic.return_value = 40
        self.assertFalse(old.valid())
        self.assertEqual(self.request()[0], 200)
        self.assertTrue(new.acquire(0))
        old.release()
        self.assertTrue(new.valid())
        m._SPARK_LEASE = None             # proxy restart
        self.assertFalse(new.valid())

    def test_competing_owners_and_starting_generation(self):
        m, g = self.m, self.gate
        start = threading.Barrier(3, timeout=3)
        h = m.H.__new__(m.H)

        def reserve(gate):
            start.wait()
            return gate.acquire(0)

        def send():
            start.wait()
            try:
                h._now_a_generation()
                return True
            except m._SparkSwitch:
                return False

        with concurrent.futures.ThreadPoolExecutor(3) as pool:
            futures = [pool.submit(reserve, gate) for gate in (g, Gate(self.cp))] + [pool.submit(send)]
            accepted = [f.result(timeout=5) for f in futures]
        self.assertEqual(sum(accepted), 1)
        self.assertEqual(g.count(), int(accepted[-1]))

    def test_operator_only_and_no_untyped_acquire(self):
        m = self.m
        m.CLIENT_KEYS = {"fixture-client": "test"}
        self.assertEqual(self.request(m.SPARK_GATE_PATH, key="fixture-client")[0], 401)
        self.assertEqual(self.request(m.SPARK_GATE_PATH, method="GET")[0], 405)
        self.server.from_network = True
        self.assertIsNone(self.gate.count())
        self.server.from_network = False
        for expected in (True, 0.0, -1, None, "0"):
            self.assertFalse(self.gate.acquire(expected))
            args = {"op": "acquire", "owner": "a" * 32, "expected": expected}
            self.assertEqual(self.request(m.SPARK_GATE_PATH, args)[0], 400)
        self.assertEqual(self.gate.count(), 0)
        self.assertFalse(m._spark_switching())
        self.assertFalse(self.opened)

    def test_fail_closed_and_lost_acquire_reply(self):
        cp, g = self.cp, self.gate
        with mock.patch.object(cp, "PROXY_BASE", "http://other.invalid:1234"), mock.patch.object(cp, "api_key") as key:
            self.assertIsNone(g.count())
            self.assertFalse(g.acquire(0))
            key.assert_not_called()
        with mock.patch.object(cp, "api_key", return_value=""):
            self.assertIsNone(g.count())
        with mock.patch.object(http.client.HTTPConnection, "connect", side_effect=TimeoutError):
            self.assertFalse(g.acquire(0))
            self.assertFalse(g.valid())
        original = self.m._spark_gate

        def reply(args):
            result = original(args)
            return {} if args["op"] == "acquire" else result

        self.m._spark_gate = reply
        self.assertFalse(g.acquire(0))
        self.assertFalse(self.m._spark_switching())

    def test_typed_replies_only_and_no_unpaired_traffic_lines(self):
        m, g = self.m, self.gate
        lines = []
        m.log = lines.append
        self.assertEqual(g.count(), 0)
        self.assertTrue(g.acquire(0))
        self.assertTrue(g.valid())
        g.release()
        self.assertFalse(lines)
        for reply in ({"busy": 0}, {"spark_gate_v1": "count", "busy": True, "ok": True},
                      {"spark_gate_v1": "count", "busy": -1, "ok": True},
                      {"spark_gate_v1": "count", "busy": 0, "ok": 1},
                      {"spark_gate_v1": "count", "busy": 0, "ok": True, "extra": "x" * 512}):
            m._spark_gate = lambda args: reply
            self.assertIsNone(g.count())

    def test_gate_does_not_replace_the_stop_or_side_lane(self):
        m = self.m
        m.stop_generations = mock.Mock(return_value=(0, False))
        m.embed_lane_serving = lambda: True
        m.embed_upstream = lambda: "fixture"
        m.H._embed_relay = lambda h, *a: (h._plain(200, {}, b"embedding"), h._done("ok"))
        self.assertTrue(self.gate.acquire(0))
        self.assertEqual(self.request(m.STOP_PATH, {"kind": "operator"})[0], 200)
        self.assertEqual(self.request(m.STOP_PATH, key="fixture-client")[0], 401)
        m.stop_generations.assert_called_once()
        self.assertEqual(self.request("/v1/embeddings")[2], b"embedding")
        self.assertTrue(self.gate.valid())

    def test_a_hop_is_local_and_cannot_operate_the_gate(self):
        m = self.m
        normal_setup = m.H.setup

        def hop(h):
            normal_setup(h)
            h._pair_box = "peer"

        self.assertTrue(self.gate.acquire(0))
        m.H.setup = hop
        m._pair_box_of = lambda pin: "peer"
        m.served_models = mock.Mock(side_effect=AssertionError("engine should stay idle"))
        self.assertEqual(self.request()[0:2], (503, "2"))
        self.assertEqual(self.request(m.SPARK_GATE_PATH, {"op": "count"})[0], 403)
        self.assertFalse(self.opened)
        m.served_models.assert_not_called()

    def test_gate_between_start_and_dispatch(self):
        def pool():
            self.assertFalse(self.gate.acquire(0))
            self.assertTrue(self.gate.acquire(1))
            return 100000

        self.m.pool_tokens = pool
        self.assertEqual(self.request()[0], 503)
        self.assertFalse(self.opened)
        self.assertEqual(self.gate.count(), 0)
        self.assertTrue(self.gate.valid())

    def test_held_retry_has_to_enter_again(self):
        m, g = self.m, self.gate

        def hold(h, why, streamed):
            self.assertEqual(g.count(), 1)
            self.assertTrue(g.acquire(1))
            return True

        m.H._hold = hold
        m.H._pair_held_refused = lambda *a: False
        m.H._open = lambda *a: (None, None, ConnectionRefusedError())
        self.assertEqual(self.request()[0], 503)
        self.assertEqual(g.count(), 0)
        self.assertTrue(g.valid())

    def test_held_stream_reports_the_switch_inside_the_open_stream(self):
        m, g = self.m, self.gate

        def hold(h, why, streamed):
            self.assertTrue(streamed)
            h._begin(200, {"Content-Type": "text/event-stream"})
            h._held_sse = True
            self.assertTrue(g.acquire(1))
            return True

        m.H._hold = hold
        m.H._pair_held_refused = lambda *a: False
        m.H._open = lambda *a: (None, None, ConnectionRefusedError())
        status, _, data = self.request(data={"stream": True})
        self.assertEqual(status, 200)
        self.assertIn(b"switching lanes", data)
        self.assertNotIn(b"HTTP/1.1", data)
        self.assertEqual(g.count(), 0)

    def test_live_peer_still_serves_and_returning_work_is_refused(self):
        m, g = self.m, self.gate
        m.pair_conf = lambda: {"name": "local", "peers": [{"name": "peer"}]}
        m.unit_revision = lambda: "a" * 40
        m.served_models = lambda: [MODEL]
        m._peer_models_soon = lambda p: None
        m._PAIR_MODELS["peer"] = {"models": [MODEL], "running": 0, "revision": m.unit_revision()}

        def peer(h, *a, **kwargs):
            m.pair_sent("peer", -1)
            h._plain(200, {}, b"peer")
            h._done("ok")

        m.H._forward_peer = peer
        self.assertTrue(g.acquire(0))
        self.assertEqual(self.request()[2], b"peer")
        m.H._forward_peer = lambda *a, **kw: "fallback"
        self.assertEqual(self.request()[0], 503)
        self.assertEqual(g.count(), 0)
        self.assertFalse(self.opened)

    def test_failed_takeover_cannot_restore_an_old_local_reservation(self):
        m, g = self.m, self.gate
        h = m.H.__new__(m.H)
        h._hold_until, h._peer = None, "fixture"
        h._pair_alt = ([{"name": "peer"}], MODEL, {}, [MODEL], [], None)
        h._now_a_generation()

        def fallback(*args, **kwargs):
            self.assertTrue(g.acquire(0))
            return "fallback"

        h._forward_peer = fallback
        with self.assertRaises(m._SparkSwitch):
            h._pair_take_over(b"{}")
        self.assertEqual(g.count(), 0)

    def test_system_one_branch_waiting_for_a_slot_and_its_retry(self):
        m, g = self.m, self.gate
        plan = {"warm_first": True, "prefix": "", "branches": [(None, "x", ["A", "B"], 2, None)]}
        slots = mock.MagicMock()

        def enter():
            self.assertEqual(g.count(), 1)
            self.assertTrue(g.acquire(1))

        slots.__enter__.side_effect = enter
        m._systemone_slots = slots
        with self.assertRaises(m._SparkSwitch):
            m.systemone_run(None, MODEL, plan)
        with self.assertRaises(m._SparkSwitch):
            m.systemone_run(None, MODEL, plan)
        self.assertEqual(slots.__enter__.call_count, 1)
        self.assertEqual(g.count(), 0)


class SparkGateOverHTTP(unittest.TestCase):
    """The cockpit, proxy and a deliberately busy fake engine on real loopback connections."""

    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def setUp(self):
        with mock.patch.object(sys, "path", sys.path.copy()):
            pair = load("tests/pairbox.py")
        self.until = pair._until
        self.engine = pair.fake_engine("local", MODEL)
        upstream = self.serve(pair.Engine(("127.0.0.1", 0), self.engine))
        with mock.patch.dict(os.environ, {"UPSTREAM": upstream, "HOME": str(ROOT / "unused")}, clear=True):
            m = self.m = load("servers/keepalive-proxy.py")
        # Engine metadata also goes directly to this fixture, whatever the suite's default opener.
        request = m.urllib.request
        direct = mock.patch.object(request, "_opener", request.build_opener(request.ProxyHandler({})))
        direct.start()
        self.addCleanup(direct.stop)
        m._api_key = lambda: KEY
        m.log = lambda line: None
        self.proxy = m.Server(("127.0.0.1", 0), m.H)
        cp = SimpleNamespace(PROXY_BASE=self.serve(self.proxy), api_key=lambda: KEY, PROXY_TLS={})
        self.gate = Gate(cp)
        self.addCleanup(self.gate.release)

    def post(self, path, **body):
        conn = http.client.HTTPConnection(*self.proxy.server_address, timeout=10)
        try:
            conn.request("POST", path, json.dumps(body).encode(),
                         {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
            with conn.getresponse() as r:
                return r.status, r.headers, json.loads(r.read())
        finally:
            conn.close()

    def chat(self, user, **args):
        return self.post(CHAT, model=MODEL, user=user, messages=[{"role": "user", "content": user}], **args)

    def check_reply(self, op, ok, busy, **args):
        status, headers, reply = self.post("/proxy/spark-gate", op=op, **args)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(reply, {"spark_gate_v1": op, "ok": ok, "busy": busy})
        self.assertIs(reply["ok"], ok)
        self.assertIs(type(reply["busy"]), int)

    def test_in_flight_chat_drains_but_new_chats_wait_for_release(self):
        gate = self.gate
        self.assertEqual(gate.count(), 0)
        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            first = pool.submit(self.chat, "first", x_delay=10)
            try:
                self.assertTrue(self.until(lambda: self.engine.users == ["first"], 3))
                self.assertEqual(gate.count(), 1)
                self.assertFalse(gate.acquire(0))
                self.assertTrue(gate.acquire(1))
                self.check_reply("count", True, 1)
                self.check_reply("release", False, 1, owner="f" * 32)
                self.assertTrue(gate.valid())
                status, headers, body = self.chat("during")
                self.assertEqual((status, headers["Retry-After"], body["error"]["code"]), (503, "2", "lane_switch"))
            finally:
                self.engine.release.set()
            status, _, answer = first.result(timeout=5)
        self.assertEqual(status, 200)
        self.assertEqual(answer["choices"][0]["message"]["content"], "from local")
        self.assertTrue(self.until(lambda: gate.count() == 0, 3))
        self.assertTrue(gate.valid())
        self.assertEqual(self.chat("drained")[0], 503)
        gate.release()
        self.assertEqual(self.chat("after")[0], 200)
        self.assertEqual(self.engine.users, ["first", "after"])

    def test_expired_cockpit_owner_cannot_release_the_next_http_lease(self):
        gate, other = self.gate, "f" * 32
        self.m.time = mock.Mock(wraps=time)
        self.m.time.monotonic.return_value = 100
        self.assertTrue(gate.acquire(0))
        self.m.time.monotonic.return_value = 129
        self.check_reply("acquire", False, 0, owner=other, expected=0)
        self.assertTrue(gate.valid())
        self.m.time.monotonic.return_value = 130
        self.check_reply("acquire", True, 0, owner=other, expected=0)
        self.assertFalse(gate.valid())
        gate.release()
        self.check_reply("valid", True, 0, owner=other)
        self.check_reply("release", True, 0, owner=other)
        self.assertTrue(gate.acquire(0))
        self.assertFalse(self.engine.seen)


if __name__ == "__main__":
    unittest.main()

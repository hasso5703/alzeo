"""Verify Live OpenCode settings and installation using local fixtures."""

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LIVE = str(Path(__file__).resolve().parents[2] / "servers" / "live")
if LIVE not in sys.path:
    sys.path.insert(0, LIVE)
import agent_settings as S
import live_client as C

DATA, BAD = b"oc2" * 500, b"OC2" * 500
REQ = [{"permission": "bash", "pattern": "*", "action": "deny"}]
DENY = {"bash": "deny"}
HELP = {
    "load": json.loads,
    "deny_permissions_v2": lambda: [dict(r) for r in REQ],
    "deny_permission": lambda: dict(DENY),
}
HOME = Path("/nonexistent")
LOCAL = HOME / ".local/bin/browse"
SRV = {"type": "local", "command": [str(LOCAL), "mcp"]}


def pin(b):
    return {"size": len(b), "sha256": hashlib.sha256(b).hexdigest()}


def targz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.DIRTYPE if data is None else tarfile.REGTYPE
            info.size = len(data or b"")
            t.addfile(info, io.BytesIO(data or b""))
    return buf.getvalue()


def mcp(server):
    return {"mcp": {"servers": {"browse": server}}}


def status(running=True, endpoint="http://127.0.0.1:9222"):
    return json.dumps({"relay": {"running": running, "endpoint": endpoint}}).encode()


class Tmp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)

    def use(self, patcher):
        value = patcher.start()
        self.addCleanup(patcher.stop)
        return value


class Preferences(Tmp):
    def setUp(self):
        super().setUp()
        self.run = self.use(mock.patch.object(S.runpy, "run_path", return_value=HELP))

    def prefs(self, **files):
        texts = {
            n.replace("_", "."): d if isinstance(d, str) else json.dumps(d)
            for n, d in files.items()
        }
        for name, text in texts.items():
            (self.tmp / name).write_text(text)
        out = S.preferences(self.tmp)
        for name, text in texts.items():
            self.assertEqual((self.tmp / name).read_text(), text)
        return out

    def test_home_without_opencode(self):
        out = S.preferences(self.tmp / "absent")
        self.assertEqual(out, ({"permissions": REQ, "permission": DENY}, []))
        self.assertTrue(self.run.call_args.args[0].endswith("clients/oc-merge-limits.py"))

    def test_global_preferences_merge(self):
        a, b = (
            {"permission": "read", "action": "allow"},
            {"permission": "edit", "action": "ask"},
        )
        out, docs = self.prefs(
            opencode_json={
                "permissions": [a],
                "permission": {"edit": "ask", "bash": {"git *": "allow"}},
            },
            opencode_jsonc={
                "permissions": [b, *REQ],
                "permission": {"bash": {"rm *": "deny"}},
            },
        )
        self.assertEqual(len(docs), 2)
        self.assertEqual(out["permissions"], [a, b, *REQ])
        self.assertEqual(
            out["permission"],
            {"edit": "ask", "bash": {"git *": "allow", "rm *": "deny"}},
        )

    def test_required_stays_last(self):
        out, _ = self.prefs(opencode_json={"permissions": [*REQ, {"x": 1}], "permission": "ask"})
        self.assertEqual(out, {"permissions": [*REQ, {"x": 1}, *REQ], "permission": {"*": "ask"}})

    def test_invalid_files(self):
        for doc, exc in [
            ("[]", ValueError),
            ("{", ValueError),
            ({"permissions": {}}, TypeError),
            ({"permissions": None}, TypeError),
            ({"permission": 3}, ValueError),
            ({"permission": ["deny"]}, ValueError),
        ]:
            with self.subTest(doc=doc):
                self.assertRaises(exc, self.prefs, opencode_jsonc=doc)


class Browser(unittest.TestCase):
    def call(self, docs, out=None, error=None):
        with mock.patch.object(
            S.subprocess, "check_output", return_value=out, side_effect=error
        ) as run:
            return S.connected_browser(docs, HOME), run

    def test_not_connected_never_runs_browse(self):
        for docs in (
            [],
            [{}],
            [{"mcp": []}],
            [{"mcp": {"servers": []}}],
            [mcp(None)],
            [mcp({**SRV, "enabled": False})],
            [mcp({**SRV, "type": "remote"})],
            [mcp({**SRV, "command": "browse mcp"})],
            [mcp(SRV), mcp({**SRV, "enabled": False})],
        ):
            with self.subTest(docs=docs):
                got, run = self.call(docs, status())
                self.assertIsNone(got)
                run.assert_not_called()

    def test_connected(self):
        for docs in (
            [mcp(SRV)],
            [mcp({**SRV, "enabled": False}), mcp(SRV)],
            [mcp(SRV), {"mcp": {}}],
        ):
            for ep in ("http://127.0.0.1:9222", "localhost:1", "https://localhost/ws"):
                with self.subTest(docs=docs, ep=ep):
                    got, run = self.call(docs, status(endpoint=ep))
                    self.assertEqual(got, {**SRV, "codemode": False})
                    self.assertEqual(run.call_args.args[0], [LOCAL, "status", "--json"])
                    self.assertEqual(run.call_args.kwargs["timeout"], 3)

    def test_unusable_status_json(self):
        for out in (
            b"",
            b"not json",
            b"\xff",
            b"[]",
            b"null",
            b"{}",
            b'{"relay": null}',
            b'{"relay": "up"}',
            b'{"relay": {"running": true}}',
            status(running=False),
            status(endpoint=None),
            status(endpoint=5),
            status(endpoint="http://example.com:1"),
            status(endpoint="http://127.0.0.1.evil:1"),
        ):
            with self.subTest(out=out):
                self.assertIsNone(self.call([mcp(SRV)], out)[0])

    def test_status_command_failure(self):
        cmd = [str(LOCAL), "status", "--json"]
        for err in (
            FileNotFoundError(),
            PermissionError(),
            subprocess.TimeoutExpired(cmd, 3),
            subprocess.CalledProcessError(1, cmd),
        ):
            with self.subTest(err=type(err).__name__):
                self.assertIsNone(self.call([mcp(SRV)], error=err)[0])

    def test_absent_then_present(self):
        with mock.patch.object(
            S.subprocess, "check_output", side_effect=[FileNotFoundError(), status()]
        ):
            self.assertIsNone(S.connected_browser([mcp(SRV)], HOME))
            self.assertEqual(S.connected_browser([mcp(SRV)], HOME), {**SRV, "codemode": False})


class Client(Tmp):
    def setUp(self):
        super().setUp()
        self.home, self.system = self.tmp / "home", self.tmp / "opencode"
        self.home.mkdir()
        self.archive = targz({"opencode": DATA})
        self.use(mock.patch.dict(C.BINARY, pin(DATA)))
        self.use(mock.patch.dict(C.ARCHIVE, pin(self.archive)))
        self.target = C.executable(self.home)
        self.stamp = self.target.with_name(self.target.name + ".stamp")

    def fetch(self, payload=None, fail=False):
        def run(url, dest, size):
            run.calls.append((url, size))
            if fail:
                raise C.PreparationError("network")
            Path(dest).write_bytes(self.archive if payload is None else payload)

        run.calls = []
        return run

    def left(self):
        return {p.name for p in self.home.iterdir()} - {
            self.target.name,
            self.stamp.name,
        }

    def test_home_without_opencode(self):
        for content in (None, BAD):
            if content:
                self.system.write_bytes(content)
            with self.subTest(content=content):
                self.assertFalse(C.installed(self.home))
                p = C.plan(self.home, self.system)
                self.assertEqual(
                    (p["ready"], p["reuse"], p["download"], p["required"]),
                    (False, False, len(self.archive), len(DATA) + len(self.archive)),
                )

    def test_download_then_present(self):
        fetch = self.fetch()
        C.ensure(self.home, self.system, fetch)
        self.assertEqual(fetch.calls, [(C.URL, len(self.archive))])
        self.assertEqual(
            (self.target.read_bytes(), self.target.stat().st_mode & 0o777),
            (DATA, 0o700),
        )
        self.assertEqual(json.loads(self.stamp.read_text())["pin"], C.BINARY["sha256"])
        self.assertTrue(C.installed(self.home) and C.installed(self.home, full=True))
        p = C.plan(self.home, self.system)
        self.assertEqual((p["ready"], p["download"], p["required"]), (True, 0, 0))
        C.ensure(self.home, self.system, self.fetch(fail=True))
        self.assertEqual(self.left(), set())

    def test_reuse_system_binary(self):
        self.system.write_bytes(DATA)
        p = C.plan(self.home, self.system)
        self.assertEqual((p["reuse"], p["download"], p["required"]), (True, 0, len(DATA)))
        C.ensure(self.home, self.system, self.fetch(fail=True))
        self.assertTrue(C.installed(self.home, full=True))
        self.assertEqual(self.system.read_bytes(), DATA)

    def test_rejected_archives(self):
        for n, files in enumerate(
            (
                {"opencode": DATA, "x": b""},
                {"bin/opencode": DATA},
                {"opencode": None},
                {"opencode": BAD},
                {"opencode": DATA[:-1]},
            )
        ):
            payload = targz(files)
            with self.subTest(n), mock.patch.dict(C.ARCHIVE, pin(payload)):
                self.assertRaises(
                    C.PreparationError,
                    C.ensure,
                    self.home,
                    self.system,
                    self.fetch(payload),
                )
        for fetch in (self.fetch(b"corrupt"), self.fetch(fail=True)):
            self.assertRaises(C.PreparationError, C.ensure, self.home, self.system, fetch)
        self.assertFalse(self.target.exists() or self.stamp.exists())
        self.assertEqual(self.left(), set())

    def test_recover_binary_committed_before_stamp(self):
        C.ensure(self.home, self.system, self.fetch())
        ino = self.target.stat().st_ino
        for broken in (None, "{"):
            self.stamp.unlink()
            if broken:
                self.stamp.write_text(broken)
            p = C.plan(self.home, self.system)
            self.assertEqual((p["ready"], p["download"], p["reuse"]), (False, 0, True))
            self.assertEqual(self.stamp.read_text() if self.stamp.exists() else None, broken)
            C.ensure(self.home, self.system, self.fetch(fail=True))
            self.assertEqual(self.target.stat().st_ino, ino)
            self.assertTrue(C.installed(self.home, full=True))
        self.stamp.unlink()
        self.target.write_bytes(BAD)
        self.assertGreater(C.plan(self.home, self.system)["download"], 0)
        self.target.unlink()
        self.system.write_bytes(DATA)
        self.system.chmod(0o700)
        self.target.symlink_to(self.system)
        C.ensure(self.home, self.system, self.fetch(fail=True))
        self.assertFalse(self.target.is_symlink())

    def test_bad_stamp_tamper_symlink(self):
        C.ensure(self.home, self.system, self.fetch())
        good = self.stamp.read_text()
        for text in (
            "",
            "nope",
            "null",
            "[]",
            "{}",
            '{"pin": "0", "stat": []}',
            json.dumps({"pin": C.BINARY["sha256"]}),
        ):
            with self.subTest(text=text):
                self.stamp.write_text(text)
                self.assertFalse(C.installed(self.home))
        self.stamp.write_text(good)
        self.target.chmod(0o600)
        self.assertFalse(C.installed(self.home))
        self.target.chmod(0o700)
        self.target.write_bytes(BAD)
        os.utime(self.target, ns=(1, 1))
        self.assertFalse(C.installed(self.home) or C.installed(self.home, full=True))
        self.system.write_bytes(DATA)
        self.target.unlink()
        self.target.symlink_to(self.system)
        self.assertFalse(C.installed(self.home, full=True))
        C.ensure(self.home, self.system, self.fetch(fail=True))
        self.assertFalse(self.target.is_symlink())
        self.assertTrue(C.installed(self.home))


if __name__ == "__main__":
    unittest.main()

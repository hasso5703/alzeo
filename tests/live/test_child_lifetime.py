"""Verify the lifetime of the local OpenCode process, without a model."""

import os
import select
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2] / "servers/live"
with mock.patch.object(sys, "path", [str(ROOT), *sys.path]), mock.patch.dict(sys.modules):
    import live_client


@unittest.skipUnless(sys.platform == "linux", "DGX OS process supervision")
class ChildLifetime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        tool = live_client.executable(home)
        tool.write_text(
            "#!" + sys.executable + "\n"
            "import os, signal, sys\n"
            "assert sys.argv[1:] == ['serve', '--hostname', '127.0.0.1', '--port', '23456']\n"
            "assert 'ALZEO_LIVE_SUPERVISOR_PID' not in os.environ\n"
            "signal.signal(signal.SIGTERM, lambda *_: sys.exit(15))\n"
            "print('ready', flush=True)\n"
            "signal.pause()\n"
        )
        tool.chmod(0o700)
        self.cmd = [sys.executable, "-IB", str(ROOT / "locations.py"), str(home), "23456"]

    def test_parent_already_gone_does_not_start_the_server(self):
        proc = subprocess.run(
            self.cmd,
            env={"ALZEO_LIVE_SUPERVISOR_PID": "1"},
            capture_output=True,
            timeout=5,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, b"")

    def test_the_server_exits_if_the_launching_thread_dies(self):
        # Linux tracks the creating thread. Ending just that thread lets the
        # test reap the server itself, without ever orphaning a subprocess.
        opened, release = threading.Event(), threading.Event()
        children = []

        def opener():
            children.append(
                subprocess.Popen(
                    self.cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    env={"ALZEO_LIVE_SUPERVISOR_PID": str(os.getpid())},
                )
            )
            opened.set()
            release.wait(12)

        thread = threading.Thread(target=opener)
        thread.start()
        try:
            self.assertTrue(opened.wait(5))
            child = children[0]
            self.assertTrue(select.select([child.stdout], [], [], 5)[0])
            self.assertEqual(child.stdout.readline(), b"ready\n")
            self.assertIsNone(child.poll())
            release.set()
            self.assertEqual(child.wait(timeout=5), 15)
        finally:
            release.set()
            thread.join(5)
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
                child.stdout.close()

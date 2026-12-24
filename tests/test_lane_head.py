#!/usr/bin/env python3
"""The head of a main lane's start (lanes/lane-head.sh, v1.70.2). Each main unit started again every 15 s, for good, when
its start could not succeed: 26 times on the reference box between 2026-11-30 and 2026-12-24, 18 for a user whose box
held its memory elsewhere. The head runs first in the unit's ExecStart, where an exit 78 is not started again: it stops a
start when its engine stopped twice in a row before it answered (the lane notes itself that it answered: a watcher asks
the engine's health URL and writes a witness tied to the start), when its port is taken by another program, and when its
guard gave up at this same start. A start by hand, a Load or a boot (NRestarts at 0) starts from zero.
These run the head as written against a fake systemctl, a fake curl or a real HTTP server, and a fake ss."""
import http.server
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
HEAD = REPO / "lanes" / "lane-head.sh"
UNIT = "qwen38-test.service"
URL = "http://127.0.0.1:30000/health"


class Head:
    def __init__(self):
        self.t = pathlib.Path(tempfile.mkdtemp(prefix="lane-head-"))
        self.state = self.t / "state"
        self.restarts(0)
        self.script("systemctl", f'[ "$3" = NRestarts ] && cat {self.t}/nrestarts')
        self.answers(False)
        self.script("ss", "exit 0")

    def script(self, name, body):
        p = self.t / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)
        return p

    def restarts(self, n):
        (self.t / "nrestarts").write_text(f"{n}\n")

    def answers(self, yes):
        """The fake curl: it says the engine answers while the file "up" is there, and notes the URL it was given."""
        (self.t / "up").unlink(missing_ok=True)
        if yes:
            (self.t / "up").write_text("")
        self.script("curl", f'for a in "$@"; do :; done; echo "$a" >> {self.t}/asked; [ -f {self.t}/up ]')

    def run(self, inv, *cmd, extra=None, url=URL):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.t), "QWEN38_LANE_STATE": str(self.state),
               "QWEN38_HEAD_SYSTEMCTL": str(self.t / "systemctl"), "QWEN38_HEAD_CURL": str(self.t / "curl"),
               "QWEN38_HEAD_SS": str(self.t / "ss"), "QWEN38_HEAD_POLL_S": "1", "QWEN38_HEAD_PORT_WAIT_S": "0",
               # the watcher ends within the test (on a box, it ends with its unit)
               "QWEN38_HEAD_WATCH_S": "8",
               **({"INVOCATION_ID": inv} if inv else {}), **(extra or {})}
        args = ["bash", str(HEAD), UNIT, url] + (["--", *cmd] if cmd else [])
        r = subprocess.run(args, capture_output=True, text=True, env=env, timeout=60)
        return r.returncode, r.stdout + r.stderr

    def file(self, name):
        p = self.state / UNIT / name
        return p.read_text().strip() if p.exists() else None

    def wait_for(self, name, secs=8):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if self.file(name):
                return self.file(name)
            time.sleep(0.2)
        return self.file(name)

    def wait_witness(self, inv, secs=8):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if (self.file("answered") or "").split()[:1] == [inv]:
                return True
            time.sleep(0.2)
        return False

    def done(self):
        time.sleep(0.1)
        shutil.rmtree(self.t, ignore_errors=True)


INV = ["a" * 32, "b" * 32, "c" * 32, "d" * 32]


class TheHead(unittest.TestCase):
    def setUp(self):
        self.h = Head()
        self.addCleanup(self.h.done)

    def test_it_refuses_what_it_was_not_made_for(self):
        for args in ([], [UNIT], ["sshd.service", URL], [UNIT, "/health"], [UNIT, URL, "extra"], [UNIT, URL, "--"]):
            with self.subTest(args=args):
                r = subprocess.run(["bash", str(HEAD), *args], capture_output=True, text=True, timeout=30,
                                   env={"PATH": "/usr/bin:/bin", "INVOCATION_ID": INV[0]})
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("preflight: usage: lane-head.sh", r.stderr)

    def test_after_its_checks_it_runs_the_command_it_heads_as_given(self):
        rc, out = self.h.run(INV[0], "/bin/sh", "-c", 'echo "ran with $#: $1 $2"; exit 7', "sh", "x y", "z")
        self.assertEqual(rc, 7, out)
        self.assertIn("ran with 2: x y z", out)
        rc, out = self.h.run(INV[1])
        self.assertEqual(rc, 0, out)

    def test_two_stops_in_a_row_before_it_answered_stop_it_and_a_start_by_hand_starts_from_zero(self):
        rc, out = self.h.run(INV[0])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.h.file("run").split()[0], INV[0])
        self.h.restarts(1)
        rc, out = self.h.run(INV[1])
        self.assertEqual(rc, 0, out)
        self.assertIn("preflight: qwen38-test.service starts: again, its engine stopped once before it answered "
                      "(a second time stops it)", out)
        self.h.restarts(2)
        rc, out = self.h.run(INV[2])
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service gave up: its engine stopped twice in a row before it answered. "
                      "Its journal in Logs says why; a Load starts it again", out)
        self.h.restarts(0)
        rc, out = self.h.run(INV[3])
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.h.file("fails"), "0")

    def test_an_engine_that_answered_is_started_again_as_often_as_it_stops(self):
        self.h.answers(True)
        for i, inv in enumerate(INV):
            self.h.restarts(i)
            rc, out = self.h.run(inv)
            self.assertEqual(rc, 0, out)
            self.assertNotIn("starts: again", out)
            self.assertEqual(self.h.file("fails"), "0")
            self.assertTrue(self.h.wait_witness(inv), "the witness of this start")

    def test_the_watcher_writes_the_witness_of_its_start_at_the_first_answer_only(self):
        rc, out = self.h.run(INV[0])
        self.assertEqual(rc, 0, out)
        time.sleep(2.5)
        self.assertIsNone(self.h.file("answered"), "no answer, no witness")
        self.h.answers(True)
        self.assertTrue(self.h.wait_witness(INV[0]))
        asked = (self.h.t / "asked").read_text().split()
        self.assertTrue(asked and set(asked) == {URL}, asked)

    def test_an_engine_that_listens_on_every_address_is_asked_on_the_loopback(self):
        self.h.answers(True)
        rc, out = self.h.run(INV[0], url="http://0.0.0.0:30001/v1/models")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.h.wait_witness(INV[0]))
        self.assertEqual(set((self.h.t / "asked").read_text().split()), {"http://127.0.0.1:30001/v1/models"})

    def test_a_real_http_answer_and_a_503_while_it_loads(self):
        """The watcher's curl, the box's own: a 503 (llama.cpp's and the image lanes' answer while their model loads) is
        no answer; the first 200 is."""
        codes = [503, 503, 200]

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(codes.pop(0) if len(codes) > 1 else codes[0])
                self.end_headers()

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        curl = shutil.which("curl")
        if not curl:
            self.skipTest("no curl on this machine")
        rc, out = self.h.run(INV[0], url=f"http://127.0.0.1:{srv.server_port}/health", extra={"QWEN38_HEAD_CURL": curl})
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.h.wait_witness(INV[0], 12))
        self.assertEqual(codes, [200], "two 503 before the 200")

    def test_its_port_taken_by_another_program_stops_it_at_once(self):
        self.h.script("ss", 'echo \'LISTEN 0 4096 127.0.0.1:30000 0.0.0.0:* users:(("python3",pid=4242,fd=3))\'')
        rc, out = self.h.run(INV[0])
        self.assertEqual(rc, 78, out)
        self.assertIn("preflight: qwen38-test.service gave up: port 30000 is already taken by another program "
                      "(python3, pid 4242), which its engine cannot share. Stop that program, then Load the lane again", out)
        self.assertIsNone(self.h.file("run"), "no engine started")

    def test_a_port_freed_within_its_wait_is_waited_for(self):
        self.h.script("ss", f'[ -f {self.h.t}/once ] && exit 0; touch {self.h.t}/once; echo "LISTEN 0 4096 *:30000 *:*"')
        rc, out = self.h.run(INV[0], extra={"QWEN38_HEAD_PORT_WAIT_S": "10"})
        self.assertEqual(rc, 0, out)
        self.assertNotIn("gave up", out)

    def test_its_guard_giving_up_at_this_same_start_stops_it_with_the_guards_words(self):
        said = ("preflight: qwen38-test.service needs a reboot: the GPU driver does not answer nvidia-smi, at two starts "
                "in a row. Alzeo never reboots the box by itself: reboot it, and the lane starts at boot or with a Load")
        (self.h.state / UNIT).mkdir(parents=True)
        (self.h.state / UNIT / "give-up").write_text(f"{INV[1]} {said}\n")
        rc, out = self.h.run(INV[1], "/bin/echo", "engine")
        self.assertEqual(rc, 78, out)
        self.assertEqual(out.strip(), said)
        rc, out = self.h.run(INV[2], "/bin/echo", "engine")
        self.assertEqual(rc, 0, "another start: the guard's word was for that one")
        self.assertIn("engine", out)

    def test_what_it_cannot_see_never_stops_a_start(self):
        """Without systemd's id for the start, a folder for its state or the curl its watcher asks with, a lane that
        served would read as one that never answered: the start goes on as before."""
        self.h.restarts(5)
        (self.h.state / UNIT).mkdir(parents=True)
        (self.h.state / UNIT / "fails").write_text("1\n")
        (self.h.state / UNIT / "run").write_text(f"{INV[0]} 1\n")
        for inv, extra in ((None, None), (INV[1], {"QWEN38_HEAD_CURL": str(self.h.t / "no-curl")}),
                           (INV[1], {"QWEN38_LANE_STATE": "/proc/no-such-dir"}), ("not-hex-at-all", None)):
            with self.subTest(inv=inv, extra=extra):
                rc, out = self.h.run(inv, "/bin/echo", "engine", extra=extra)
                self.assertEqual(rc, 0, out)
                self.assertIn("engine", out)
                self.assertEqual(self.h.file("fails"), "1", "nothing counted")


def exec_start(text):
    import re
    joined = re.sub(r"\\\n", " ", text)
    return next(line for line in joined.splitlines() if line.startswith("ExecStart="))


class TheUnitsRunTheHeadFirst(unittest.TestCase):
    """Every main engine unit runs the head first in its ExecStart, with the health URL the cockpit asks its engine on
    (vLLM's, SGLang's, llama.cpp's and TensorFold's /health, ds4-dfm-rs's /v1/models, which has no /health), keeps its
    exit 78 from being started again, and finds it where its unit lets it read its config folder; every installer that
    puts the guard in place puts the head beside it."""
    NOT_MAIN = {"keepalive", "speech", "ocr", "clipstral", "embed"}
    URLS = {"deepseek-v41": "http://__ENGINE_BIND__:__PORT__/v1/models",
            "transcribe": "http://__ENGINE_BIND__:__TRANSCRIBE_PORT__/health",
            "image": "http://__IMAGE_BIND__:__IMAGE_PORT__/health",
            "image-h3": "http://__IMAGE_H3_BIND__:__IMAGE_H3_PORT__/health",
            "video": "http://__VIDEO_BIND__:__VIDEO_PORT__/health"}
    DIRECT = {"flash", "image", "image-h3", "video"}   # their ExecStart runs the engine itself: the head execs it
    SAME_UNIT = {"sglang-1m": "qwen38-sglang.service", "sglang-64": "qwen38-sglang.service"}

    def templates(self):
        for t in sorted((REPO / "systemd").glob("qwen38-*.service.template")):
            name = t.name[len("qwen38-"):-len(".service.template")]
            if name not in self.NOT_MAIN:
                yield name, t.read_text(encoding="utf-8")

    def test_every_main_engine_unit_runs_it_first_with_its_engines_health_url(self):
        import re
        seen = []
        for name, text in self.templates():
            with self.subTest(unit=name):
                unit = self.SAME_UNIT.get(name, f"qwen38-{name}.service")
                url = self.URLS.get(name, "http://__ENGINE_BIND__:__PORT__/health")
                head = f"/bin/bash __HOME__/.config/qwen38/lane-head.sh {unit} {url}"
                start = exec_start(text)
                if name in self.DIRECT:
                    self.assertTrue(start.startswith(f"ExecStart={head} -- "), start[:200])
                else:
                    self.assertTrue(start.startswith(f"ExecStart=/bin/bash -c '{head}; [ $$? = 78 ] && exit 78; "), start[:200])
                self.assertRegex(text, r"\nRestartPreventExitStatus=([0-9 ]* )?78( [0-9 ]*)?\n")
                port = re.search(r":(__[A-Z0-9_]+__)/", url).group(1)
                if name != "flash":   # its engine's flags are in launch-flash.sh, which install.sh writes with the same port
                    self.assertIn(port, start.split(url, 1)[1], "the port its engine listens on")
                if "TemporaryFileSystem=__HOME__/.config/qwen38:ro" in text:
                    self.assertIn("\nBindReadOnlyPaths=-__HOME__/.config/qwen38/lane-head.sh\n", text)
                seen.append(name)
        self.assertEqual(len(seen), 22, seen)

    def test_every_installer_that_puts_the_guard_in_place_puts_the_head_beside_it(self):
        import re
        for f in [REPO / "install.sh"] + sorted((REPO / "lanes").glob("*.sh")):
            text = f.read_text(encoding="utf-8")
            if f.name == "install-ocr.sh" or not re.search(r'cmp -s "\$(HERE|REPO_DIR)/lanes/engine-preflight\.sh"', text):
                continue   # the OCR lane runs beside every lane, with no head
            with self.subTest(installer=f.name):
                guard = re.search(r'cmp -s "\$(HERE|REPO_DIR)/lanes/engine-preflight\.sh"', text).start()
                head = text.find("/lanes/lane-head.sh\" \"$CONFIG_DIR/lane-head.sh\"")
                self.assertGreater(head, guard, "the head in place beside the guard")
        text = (REPO / "install.sh").read_text(encoding="utf-8")
        self.assertIn('put_whole "$REPO_DIR/lanes/lane-head.sh" "$CONFIG_DIR/lane-head.sh"', text)
        self.assertLess(text.index('"$CONFIG_DIR/lane-head.sh"'), text.index('render_tpl "$UNIT_TPL"') if 'render_tpl "$UNIT_TPL"' in text else len(text))

    def test_a_new_head_never_restarts_or_flags_a_serving_engine(self):
        """It runs before the engine and hands over to it: no input of the engine (engine-inputs.py, which says when a
        serving engine runs older files and the update restarts it), and in no installer's list of what a lane runs."""
        import importlib.util
        import re
        spec = importlib.util.spec_from_file_location("engine_inputs", REPO / "lanes" / "engine-inputs.py")
        ei = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ei)
        self.assertIn("lane-head.sh", ei.NOT_INPUTS)
        for f in sorted((REPO / "lanes").glob("*.sh")):
            for line in f.read_text(encoding="utf-8").splitlines():
                if re.match(r"\s*(LANE_FILES|[A-Z_]*PROVE_FILES)=\(", line):
                    with self.subTest(installer=f.name):
                        self.assertNotIn("lane-head.sh", line)


if __name__ == "__main__":
    unittest.main()

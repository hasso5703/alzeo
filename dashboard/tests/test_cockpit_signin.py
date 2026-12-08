#!/usr/bin/env python3
"""Sign-in made simple (accessibility, 2026-12-07). A person who reads the cockpit with a screen reader copied the server's key, 48
characters, from a terminal at each start of the browser and every 12 hours. Now: a session kept 30 days when the sign-in
asks for it, a code of eight digits from dashboard/cockpit-code.py in place of the key (once, within 10 minutes), and Sign out on
every browser, which renews the secret. Against the real Handler and Server (test_cockpit_http.Base)."""
import importlib.util
import fcntl
import json
import os
import pathlib
import re
import stat
import subprocess
import socket
import sys
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from test_cockpit_http import API_KEY, Base, setUpModule, tearDownModule  # noqa: E402,F401

CODE_PY = HERE.parent / "cockpit-code.py"
DAY = 24 * 3600


class ASessionKeptOrACode(Base):
    def setUp(self):
        super().setUp()
        self.cp.CODE_FAILS.clear()   # the wrong codes of one test count in no other's
        self.cp.CODES_USED.clear()
        (self.tmp / "cockpit-codes").write_text('{"codes": []}')   # nor its codes (second code review of v1.64.3)

    def codes(self):
        return json.loads((self.tmp / "cockpit-codes").read_text())["codes"]

    def other(self, *codes, start=0):
        """A wrong code: eight digits that are none of `codes` (with their spaces or not)."""
        taken = {c.replace(" ", "") for c in codes}
        i = start
        while f"{i:08d}" in taken:
            i += 1
        return f"{i:08d}"

    def audit(self):
        f = self.tmp / "cockpit-audit.log"
        return [json.loads(ln) for ln in f.read_text().splitlines() if ln.strip()] if f.exists() else []

    def code(self):
        r = subprocess.run([sys.executable, str(CODE_PY)], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "COCKPIT_CONFIG_DIR": str(self.tmp)})
        self.assertEqual(r.returncode, 0, r.stderr)
        m = re.search(r"Sign-in code for the cockpit: (\d{4}) (\d{4})\n", r.stdout)
        self.assertTrue(m, r.stdout)
        return m.group(1) + " " + m.group(2)

    def aged(self, kind, age_s):
        """A token of this kind signed `age_s` seconds ago with the server's own secret."""
        cp, ts = self.cp, int(time.time() - age_s)
        raw = f"{kind}:{ts}" + (":00112233aabbccdd" if kind == "sesl" else "")   # a kept session carries its nonce
        sig = cp.hmac.new(cp.SESSION_SECRET, raw.encode(), cp.hashlib.sha256).hexdigest()[:32]
        return f"cockpit={raw}:{sig}"

    def state(self, cookie):
        return self.req("GET", "/api/state", cookie=cookie)[0]

    def test_a_session_is_kept_30_days_only_when_asked(self):
        st, hdrs, _ = self.req("POST", "/api/login", {"key": API_KEY})
        self.assertEqual(st, 200)
        self.assertNotIn("Max-Age", hdrs.get("Set-Cookie", ""), "a session of this browser's run, as before")
        st, hdrs, _ = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})
        raw = hdrs.get("Set-Cookie", "")
        self.assertIn("Max-Age=2592000", raw)
        self.assertNotIn("Expires=Thu, 01 Jan 1970", raw, "kept, not deleted")
        self.assertIn("HttpOnly", raw)
        self.assertIn("SameSite=Strict", raw)
        self.assertEqual(self.state(raw.split(";")[0]), 200)
        for not_true in ("yes", 1, "true", None):
            with self.subTest(remember=not_true):
                st, hdrs, _ = self.req("POST", "/api/login", {"key": API_KEY, "remember": not_true})
                self.assertNotIn("Max-Age", hdrs.get("Set-Cookie", ""), "only true asks for it")

    def test_a_long_session_ends_after_30_days_and_a_short_one_after_12_hours(self):
        self.assertEqual(self.state(self.aged("sesl", 29 * DAY)), 200)
        self.assertEqual(self.state(self.aged("sesl", 31 * DAY)), 401)
        self.assertEqual(self.state(self.aged("sess", 11 * 3600)), 200)
        self.assertEqual(self.state(self.aged("sess", 13 * 3600)), 401, "a short one stays 12 hours")
        self.assertEqual(self.state(self.aged("csrf", 60)), 401, "no other kind is a session")

    def test_a_code_signs_in_once_within_10_minutes_and_is_kept_hashed(self):
        code = self.code()
        f = self.tmp / "cockpit-codes"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertNotIn(code.replace(" ", ""), f.read_text(), "kept hashed")
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 200)
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 403, "once")
        later = self.code()
        d = json.loads(f.read_text())
        d["codes"][-1]["exp"] = time.time() - 1
        f.write_text(json.dumps(d))
        self.assertEqual(self.req("POST", "/api/login", {"key": later})[0], 403, "expired")
        self.assertEqual(json.loads(f.read_text())["codes"], [c for c in d["codes"] if c["exp"] > time.time()],
                         "an expired code goes with the reading")

    def test_a_code_typed_with_spaces_or_a_dash_signs_in(self):
        for typed in (lambda c: c.replace(" ", ""), lambda c: c.replace(" ", "-"), lambda c: f"  {c}  "):
            with self.subTest():
                self.assertEqual(self.req("POST", "/api/login", {"key": typed(self.code())})[0], 200)

    def test_a_wrong_code_counts_in_the_rate_limit(self):
        self.code()
        for _ in range(5):
            self.assertEqual(self.req("POST", "/api/login", {"key": "0000 0001"})[0], 403)
        self.assertEqual(self.req("POST", "/api/login", {"key": self.code()})[0], 429, "locked, a right code too")

    def test_a_code_goes_after_30_wrong_codes_of_its_own_life_and_a_new_one_is_spared(self):
        # each live code counts the wrong codes tried during its own life, from every address together (the limit of each
        # address leaves many addresses free to guess): a code drawn before 30 of them goes, one drawn after them is not
        # killed by them, as one address that guesses killed every new code at once (review of v1.64.3)
        good = self.code()
        for i in range(self.cp.CODE_FAILS_MAX - 1):
            self.assertFalse(self.cp.take_code(self.other(good, start=10 * i)))
        self.assertEqual(len(self.codes()), 1, "29 wrong ones: kept")
        self.assertFalse(self.cp.take_code(self.other(good, start=5000)))
        self.assertEqual(self.codes(), [], "the 30th: the code goes")
        self.assertIn("codes_dropped", [e.get("kind") for e in self.audit()])
        self.cp.LOGIN_FAILS.clear()
        self.assertEqual(self.req("POST", "/api/login", {"key": good})[0], 403, "the right code no longer signs in")
        time.sleep(0.01)
        fresh = self.code()
        self.assertFalse(self.cp.take_code(self.other(good, fresh, start=7000)), "one wrong code more, after it")
        self.cp.LOGIN_FAILS.clear()
        self.assertEqual(self.req("POST", "/api/login", {"key": fresh})[0], 200, "a code drawn after the guesses is spared")
        self.assertEqual(self.req("POST", "/api/login", {"key": API_KEY})[0], 200, "and the key always signs in")

    def test_a_used_code_never_signs_in_again_whatever_the_file_says(self):
        # a writer that read the file before the code was used writes it back: the code stays used (review of v1.64.3)
        code = self.code()
        before = (self.tmp / "cockpit-codes").read_text()
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 200)
        (self.tmp / "cockpit-codes").write_text(before)
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 403)

    @unittest.skipIf(os.geteuid() == 0, "root writes in a folder of mode 500")
    def test_a_code_that_cannot_be_used_up_signs_nothing_in(self):
        # the file not rewritten, the code would stay alive: it signs nothing in then (review of v1.64.3)
        code = self.code()
        (self.tmp / "cockpit-codes.lock").touch()
        os.chmod(self.tmp, 0o500)
        try:
            self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 403)
        finally:
            os.chmod(self.tmp, 0o700)
        self.cp.LOGIN_FAILS.clear()
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 200, "once the file can be written, it does")

    def test_a_code_typed_with_full_width_digits_signs_in(self):
        code = self.code().replace(" ", "")
        wide = "".join(chr(ord(ch) + 0xFEE0) for ch in code)
        self.assertEqual(self.req("POST", "/api/login", {"key": wide})[0], 200)

    def test_the_script_and_the_cockpit_give_a_code_the_same_life(self):
        spec = importlib.util.spec_from_file_location("cockpit_code", CODE_PY)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertEqual(m.TTL_S, self.cp.CODE_TTL_S, "a code's life is the window its wrong codes are counted in")

    def test_the_script_waits_for_the_cockpit_s_lock(self):
        # one reader and writer of the codes at a time, the script and the cockpit alike (review of v1.64.3)
        fd = os.open(self.tmp / "cockpit-codes.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        p = subprocess.Popen([sys.executable, str(CODE_PY)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env={**os.environ, "COCKPIT_CONFIG_DIR": str(self.tmp)})
        try:
            time.sleep(1.0)
            self.assertIsNone(p.poll(), "it waits while the lock is held")
        finally:
            os.close(fd)
        out, err = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 0, err)
        self.assertRegex(out, r"Sign-in code for the cockpit: \d{4} \d{4}")

    def test_two_kept_sessions_of_the_same_second_are_two(self):
        # each kept session carries a nonce: the sign-out of one is the end of that one alone (review of v1.64.3)
        a = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        b = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        self.assertNotEqual(a, b)
        self.req("POST", "/api/logout", {"csrf": self.csrf(a)}, cookie=a)
        self.assertEqual((self.state(a), self.state(b)), (401, 200))
        self.assertEqual(self.state(self.aged("sesl", 60).replace(":00112233aabbccdd", "")), 401,
                         "a kept session without its nonce is none")

    def test_kept_sessions_signed_out_at_once_are_all_revoked(self):
        # two sign-outs at once changed the list while it was written, and a thread died with no answer (second review
        # of v1.64.3): every change of it under its lock, the file written from a copy
        import threading
        cookies = [self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
                   for _ in range(24)]
        errors, interval = [], sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        try:
            def one(c):
                try:
                    self.assertTrue(self.cp.revoke(c))
                except BaseException as e:   # noqa: BLE001 (any end of the thread is what this test looks for)
                    errors.append(repr(e))
            ts = [threading.Thread(target=one, args=(c,)) for c in cookies]
            for t in ts:
                t.start()
            for t in ts:
                t.join(30)
        finally:
            sys.setswitchinterval(interval)
        self.assertEqual(errors, [])
        on_disk = json.loads((self.tmp / "cockpit-revoked").read_text())
        self.assertTrue(all(c.split(":")[-1] in on_disk for c in cookies), "every one on disk")
        self.assertEqual([p.name for p in self.tmp.glob("cockpit-revoked.*")], [], "no temporary file left")

    @unittest.skipIf(os.geteuid() == 0, "root writes in a folder of mode 500")
    def test_a_kept_session_s_sign_out_that_cannot_be_written_changes_nothing(self):
        # said done, it came back at the next start of the cockpit (second review of v1.64.3): nothing changes, and the
        # page's Sign out says the session is still open
        kept = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        tok = self.csrf(kept)
        os.chmod(self.tmp, 0o500)
        try:
            st, hdrs, body = self.req("POST", "/api/logout", {"csrf": tok}, cookie=kept)
        finally:
            os.chmod(self.tmp, 0o700)
        self.assertEqual(st, 500)
        self.assertIn("nothing changed, the session is still open", json.loads(body)["error"])
        self.assertNotIn("Set-Cookie", hdrs, "the cookie stays on the browser, as the session does")
        self.assertEqual(self.state(kept), 200)
        self.assertEqual(self.req("POST", "/api/logout", {"csrf": self.csrf(kept)}, cookie=kept)[0], 200)
        self.assertEqual(self.state(kept), 401, "written, it ends")

    def test_a_code_does_not_wait_for_ever_behind_a_held_lock(self):
        # a script suspended while it held the lock kept every sign-in by code waiting, and the sign-out of every browser
        # (second review of v1.64.3): a few tries, then no code signs in; the key still does
        code = self.code()
        fd = os.open(self.tmp / "cockpit-codes.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            t0 = time.time()
            self.assertFalse(self.cp.take_code(code))
            self.assertLess(time.time() - t0, 5)
            self.assertFalse(self.cp.drop_codes())
            self.assertEqual(self.req("POST", "/api/login", {"key": API_KEY})[0], 200)
        finally:
            os.close(fd)
        self.cp.LOGIN_FAILS.clear()
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 200, "the lock free, the code signs in")

    def test_sign_out_on_every_browser_drops_the_codes_first_or_changes_nothing(self):
        # said done, it is all done: the codes could not be dropped (their lock held), so nothing changes (second code
        # review of v1.64.3)
        short = self.login()
        secret = self.cp.SESSION_SECRET
        fd = os.open(self.tmp / "cockpit-codes.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            st, _, body = self.req("POST", "/api/logout-all", {"csrf": self.csrf(short)}, cookie=short)
        finally:
            os.close(fd)
        self.assertEqual(st, 500)
        self.assertIn("could not be dropped", json.loads(body)["error"])
        self.assertEqual(self.cp.SESSION_SECRET, secret)
        self.assertEqual(self.state(short), 200)

    def test_the_script_runs_as_the_cockpit_s_user_never_as_root(self):
        # as root, the code went to root's folder or left a lock of root's (second code review of v1.64.3)
        spec = importlib.util.spec_from_file_location("cockpit_code_root", CODE_PY)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        import contextlib
        import io
        from unittest import mock
        err = io.StringIO()
        with mock.patch.object(m.os, "geteuid", return_value=0), contextlib.redirect_stderr(err):
            self.assertEqual(m.main(), 1)
        self.assertIn("without sudo", err.getvalue())
        self.assertEqual(self.codes(), [], "nothing written")

    def test_one_bad_entry_wipes_no_live_code(self):
        # the script read the file in one piece: one bad entry wiped every live code (second code review of v1.64.3)
        good = self.code()
        f = self.tmp / "cockpit-codes"
        f.write_text(json.dumps({"codes": [{"h": "x", "exp": "not a time"}] + json.loads(f.read_text())["codes"]}))
        self.code()
        self.assertEqual(len(self.codes()), 2, "the live code and the new one; the bad entry gone")
        self.assertEqual(self.req("POST", "/api/login", {"key": good})[0], 200)

    def test_a_sign_in_is_said_in_the_audit_log(self):
        self.assertEqual(self.req("POST", "/api/login", {"key": API_KEY})[0], 200)
        self.assertEqual(self.req("POST", "/api/login", {"key": self.code(), "remember": True})[0], 200)
        logins = [e for e in self.audit() if e.get("kind") == "login"][-2:]
        self.assertEqual([(e["by"], e["kept"]) for e in logins], [("key", False), ("code", True)])
        self.assertTrue(all("key" not in e and "code" not in e for e in logins), "no key and no code in it")

    def test_a_kept_session_signed_out_on_its_browser_signs_in_no_more(self):
        # a copy of a kept session's cookie signed in again after Sign out, for 30 days: revoked now, until those days
        # are over, in the config folder (0600); a short session stays bounded by its 12 hours (review of v1.64.3)
        st, hdrs, _ = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})
        kept = hdrs["Set-Cookie"].split(";")[0]
        st, _, _ = self.req("POST", "/api/logout", {"csrf": self.csrf(kept)}, cookie=kept)
        self.assertEqual(st, 200)
        self.assertEqual(self.state(kept), 401, "its copy signs in no more")
        f = self.tmp / "cockpit-revoked"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertIn(kept.split(":")[-1], json.loads(f.read_text()), "kept on disk: a restarted cockpit keeps it out")
        self.assertIn(kept.split(":")[-1], self.cp._load_revoked())
        short = self.login()
        self.req("POST", "/api/logout", {"csrf": self.csrf(short)}, cookie=short)
        self.assertEqual(self.state(short), 200, "a short one's copy: its 12 hours, as before")

    @unittest.skipIf(os.geteuid() == 0, "root writes in a folder of mode 500")
    def test_sign_out_on_every_browser_is_all_or_nothing(self):
        # the new secret not written, a restart gave the old sessions back while the page had said they ended: nothing
        # changes then, and the page says so (review of v1.64.3)
        short = self.login()
        secret = self.cp.SESSION_SECRET
        os.chmod(self.tmp, 0o500)
        try:
            st, _, body = self.req("POST", "/api/logout-all", {"csrf": self.csrf(short)}, cookie=short)
        finally:
            os.chmod(self.tmp, 0o700)
        self.assertEqual(st, 500)
        self.assertIn("every session is still open", json.loads(body)["error"])
        self.assertEqual(self.cp.SESSION_SECRET, secret)
        self.assertEqual(self.state(short), 200, "still open, as said")

    def test_sign_out_on_every_browser_drops_the_codes(self):
        code = self.code()
        short = self.login()
        self.assertEqual(self.req("POST", "/api/logout-all", {"csrf": self.csrf(short)}, cookie=short)[0], 200)
        self.cp.LOGIN_FAILS.clear()
        self.assertEqual(self.req("POST", "/api/login", {"key": code})[0], 403, "a code drawn before signs nothing in")

    def test_an_open_stream_ends_with_its_session(self):
        # an open stream of the state outlived Sign out on every browser: its session is read at each frame (review of
        # v1.64.3)
        mine, other = self.login(), self.login()
        c = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        try:
            c.sendall(f"GET /api/stream HTTP/1.1\r\nHost: 127.0.0.1\r\nCookie: {mine}\r\n\r\n".encode())
            got = b""
            while b"data: " not in got:
                got += c.recv(65536)
            self.assertEqual(self.req("POST", "/api/logout-all", {"csrf": self.csrf(other)}, cookie=other)[0], 200)
            t0 = time.time()
            while time.time() - t0 < 10:
                piece = c.recv(65536)
                if not piece:
                    break
            self.assertLess(time.time() - t0, 10, "the stream closes within a frame or two")
        finally:
            c.close()

    def test_five_codes_at_most_and_a_bad_file_is_no_code(self):
        for _ in range(7):
            self.code()
        f = self.tmp / "cockpit-codes"
        self.assertEqual(len(json.loads(f.read_text())["codes"]), 5)
        for bad in ("{not json", '{"codes": 3}', '{"codes": [{"h": 1, "exp": "x"}, 5]}', "[]"):
            with self.subTest(file=bad):
                self.cp.LOGIN_FAILS.clear()
                f.write_text(bad)
                self.assertEqual(self.req("POST", "/api/login", {"key": "1234 5678"})[0], 403)

    def test_the_script_and_the_cockpit_hash_alike(self):
        spec = importlib.util.spec_from_file_location("cockpit_code", CODE_PY)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        self.assertEqual(m.code_hash("12345678"), self.cp.code_hash("12345678"))

    def test_sign_out_on_every_browser_ends_every_session(self):
        short = self.login()
        st, hdrs, _ = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})
        long_ = hdrs["Set-Cookie"].split(";")[0]
        tok = self.csrf(short)
        st, hdrs, _ = self.req("POST", "/api/logout-all", {"csrf": tok}, cookie=short)
        self.assertEqual(st, 200)
        self.assertIn("Max-Age=0", hdrs.get("Set-Cookie", ""))
        for cookie in (short, long_):
            self.assertEqual(self.state(cookie), 401)
        self.assertEqual((self.tmp / "cockpit-secret").read_bytes()[:32], self.cp.SESSION_SECRET,
                         "the new secret on disk: a restarted cockpit keeps the sign-out")
        self.assertEqual(stat.S_IMODE((self.tmp / "cockpit-secret").stat().st_mode), 0o600)
        self.assertEqual(self.state(self.login()), 200, "a new sign-in works")
        self.assertEqual(self.req("POST", "/api/logout-all", {"csrf": "x"}, cookie=self.login())[0], 403, "it needs the csrf")


if __name__ == "__main__":
    unittest.main(verbosity=2)

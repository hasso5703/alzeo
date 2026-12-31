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
import threading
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

    def test_the_terminal_tool_never_counts_a_pages_codes(self):
        # codes a signed-in page drew are kept apart: the terminal's last five stay (re-review of v1.79.0)
        now = time.time()
        page = [{"h": self.cp.code_hash(f"{n:08d}"), "exp": now + 500, "by": "page", "kind": "sess", "born": int(now)}
                for n in (70000007, 80000008, 90000009)]
        (self.tmp / "cockpit-codes").write_text(json.dumps({"codes": page}))
        mine = [self.code() for _ in range(5)]
        codes = json.loads((self.tmp / "cockpit-codes").read_text())["codes"]
        self.assertEqual(sum(1 for c in codes if c.get("by") == "page"), 3)
        self.assertEqual(len(codes), 8)
        for c in mine:
            self.assertIn(self.cp.code_hash(c.replace(" ", "")), {x["h"] for x in codes})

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

    def test_a_code_drawn_before_the_cockpit_started_signs_nothing_in(self):
        # its wrong codes were counted by a cockpit that is gone (CODE_FAILS lives in memory): a restart in its 10 minutes
        # gave it 30 more (code review of v1.64.3)
        before = self.code()
        since = self.cp.CODES_SINCE if hasattr(self.cp, "CODES_SINCE") else None
        self.addCleanup(setattr, self.cp, "CODES_SINCE", since)
        self.cp.CODES_SINCE = time.time() + 0.01     # as if this cockpit started now
        time.sleep(0.02)
        after = self.code()
        self.assertEqual(self.req("POST", "/api/login", {"key": before})[0], 403)
        self.assertEqual(self.req("POST", "/api/login", {"key": after})[0], 200, "a code drawn after the start signs in")

    def test_a_spent_code_typed_again_is_no_guess(self):
        # a code used, or drawn before this cockpit started, typed again counted as a wrong guess against the live codes
        # (second code review of v1.64.3)
        used = self.code()
        self.assertTrue(self.cp.take_code(used))
        before = self.code()
        since = self.cp.CODES_SINCE
        self.addCleanup(setattr, self.cp, "CODES_SINCE", since)
        self.cp.CODES_SINCE = time.time() + 0.01     # as if this cockpit started now
        time.sleep(0.02)
        live = self.code()
        for _ in range(3):
            self.assertFalse(self.cp.take_code(used))
            self.assertFalse(self.cp.take_code(before))
        self.assertEqual(self.cp.CODE_FAILS, [], "no guess counted")
        self.assertFalse(self.cp.take_code(self.other(used, before, live)))
        self.assertEqual(len(self.cp.CODE_FAILS), 1, "a wrong code still counts")
        self.assertTrue(self.cp.take_code(live))

    def test_a_stale_key_beside_a_code_signs_in_by_the_code(self):
        # the key a password manager filled, stale (a box installed again, two boxes behind one tunnel), hid the code typed
        # beside it (fifth code review of v1.64.3): the key, then the code, as one attempt
        self.assertEqual(self.req("POST", "/api/login", {"key": "a stale key", "code": self.code()})[0], 200)
        self.assertEqual([e for e in self.audit() if e.get("kind") == "login"][-1]["by"], "code")
        good = self.code()
        self.assertEqual(self.req("POST", "/api/login", {"key": API_KEY, "code": self.other(good)})[0], 200, "the key first")
        self.assertEqual(self.cp.CODE_FAILS, [], "a code beside a right key is not tried")
        self.cp.LOGIN_FAILS.clear()
        self.assertEqual(self.req("POST", "/api/login", {"key": "a stale key", "code": self.other(good)})[0], 403)
        self.assertEqual(sum(len(v) for v in self.cp.LOGIN_FAILS.values()), 1, "one attempt for the two")
        self.assertEqual(self.req("POST", "/api/login", {"key": good})[0], 200, "a code in the key's field, as before")

    def test_a_number_too_big_in_the_file_is_no_code_and_breaks_nothing(self):
        # json reads 400 digits, and float() of them raised OverflowError, which the guard of a file another hand wrote let
        # through: the sign-in's thread died with no answer, and the script with a traceback (fifth code review of v1.64.3)
        good = self.code()
        f = self.tmp / "cockpit-codes"
        live = json.dumps(json.loads(f.read_text())["codes"])[1:-1]
        f.write_text('{"codes": [{"h": "x", "exp": 1' + "0" * 400 + '}, ' + live + ']}')
        self.assertEqual(self.req("POST", "/api/login", {"key": good})[0], 200)     # in the key's field, as before
        f.write_text('{"codes": [{"h": "x", "exp": 1' + "0" * 400 + '}]}')
        self.code()

    def test_a_code_worn_by_wrong_codes_stays_worn_when_its_file_cannot_be_written(self):
        # dropped from the file alone, a worn code stayed in it when the write failed, and signed in later past its 30
        # wrong codes (sixth code review of v1.64.3)
        from unittest import mock
        good = self.code()
        with mock.patch.object(self.cp, "write_codes", return_value=False):
            for i in range(self.cp.CODE_FAILS_MAX):
                self.assertFalse(self.cp.take_code(self.other(good, start=10 * i)))
        self.assertEqual(len(self.codes()), 1, "the file kept it, as its write failed")
        self.assertFalse(self.cp.take_code(good), "worn all the same")

    def test_the_revoked_list_is_read_entry_by_entry(self):
        # a number too big for a float raised at the import, and the cockpit started again every 3 s for ever (sixth code
        # review of v1.64.3): it is a revocation still, and the other entries stand
        f = self.tmp / "cockpit-revoked"
        before = f.read_text() if f.exists() else None
        self.addCleanup(lambda: f.write_text(before) if before is not None else f.unlink(missing_ok=True))
        f.write_text('{"huge": 1' + "0" * 400 + ', "kept": ' + str(time.time() + 3600) + ', "bad": "x", "flag": true}')
        got, read = self.cp._load_revoked()
        # every entry a revocation still: an end that is no number is held 30 days (tenth code review of v1.64.3)
        self.assertEqual((set(got), read), ({"huge", "kept", "bad", "flag"}, True))
        self.assertGreater(got["huge"], time.time() + 29 * 24 * 3600)
        self.assertGreater(got["bad"], time.time() + 29 * 24 * 3600)
        # and a file 20,000 brackets deep is no list, not a cockpit that cannot start (seventh code review of v1.64.3)
        f.write_text("[" * 20000 + "]" * 20000)
        self.assertEqual(self.cp._load_revoked(), ({}, False))

    def test_no_file_another_hand_wrote_breaks_a_sign_in(self):
        # a lone surrogate in a hash killed every sign-in by code, and a file 20,000 brackets deep the sign-in's thread and
        # the script (seventh code review of v1.64.3): an entry is a hash of 64 hexadecimal digits and a finite end, or it
        # is none, and a file that cannot be read is none
        good = self.code()
        f = self.tmp / "cockpit-codes"
        live = json.dumps(json.loads(f.read_text())["codes"])[1:-1]
        f.write_text('{"codes": [{"h": "\\ud800", "exp": 1e12}, {"h": "x", "exp": 1e12}, ' + live + ']}')
        self.assertEqual(self.req("POST", "/api/login", {"key": good})[0], 200)
        f.write_text("[" * 20000 + "]" * 20000)
        self.assertEqual(self.req("POST", "/api/login", {"key": "1234 5678"})[0], 403, "an answer, no dead thread")
        self.code()                          # the script reads it as no code, and gives one
        self.assertEqual(len(self.codes()), 1)

    def test_the_cockpit_and_the_script_read_an_entry_alike(self):
        spec = importlib.util.spec_from_file_location("cockpit_code_entry", CODE_PY)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        now, h = time.time(), "a" * 64
        samples = [{"h": h, "exp": now + 60}, {"h": h, "exp": now - 1}, {"h": h.upper(), "exp": now + 60},
                   {"h": "\ud800", "exp": now + 60}, {"h": h, "exp": True}, {"h": h, "exp": "9e99"},
                   {"h": h, "exp": float("inf")}, {"h": h, "exp": float("nan")}, {"h": h, "exp": 10 ** 400}, [h], None]
        self.assertEqual([self.cp.code_entry_end(c, now) for c in samples], [m.code_entry_end(c, now) for c in samples])
        self.assertEqual([self.cp.code_entry_end(c, now) is not None for c in samples], [True] + [False] * 10)

    def test_the_codes_lock_of_this_cockpit_is_waited_on_a_bounded_time(self):
        # behind a lock held by a script suspended, the sign-ins by code queued two seconds each on this cockpit's own
        # lock, and the sign-out of every browser behind them (ninth code review of v1.64.3)
        done = {}
        self.cp.CODES_LOCK.acquire()
        try:
            t = threading.Thread(target=lambda: done.update(dropped=self.cp.drop_codes()), daemon=True)
            t0 = time.monotonic()
            t.start()
            t.join(6)
            took = time.monotonic() - t0
        finally:
            self.cp.CODES_LOCK.release()
        t.join(10)
        self.assertEqual(done.get("dropped"), False)
        self.assertLess(took, 5, "it waited for the lock as long as it was held")

    def test_a_dry_run_on_the_box_s_own_folder_writes_none_of_the_files_of_the_sessions_and_codes(self):
        # a second cockpit, for tests, shared the box's config folder and changed the secret of the one that serves it
        # (ninth code review of v1.64.3); a dry run with a folder of its own, as these tests, writes in it
        self.assertFalse(self.cp.DRY_RUN_SHARED, "these tests' cockpit has a folder of its own")
        self.assertTrue(self.cp.DRY_RUN)
        from unittest import mock
        self.code()
        files = {n: (self.tmp / n).read_bytes() if (self.tmp / n).exists() else None
                 for n in ("cockpit-secret", "cockpit-revoked", "cockpit-codes")}
        with mock.patch.object(self.cp, "DRY_RUN_SHARED", True):
            self.assertTrue(self.cp.renew_session_secret())
            self.assertTrue(self.cp.write_revoked())
            self.assertTrue(self.cp.drop_codes())
        self.assertEqual({n: (self.tmp / n).read_bytes() if (self.tmp / n).exists() else None for n in files}, files)

    def test_a_revoked_list_that_cannot_be_read_at_the_start_ends_every_session(self):
        # read as an empty list, it let a session signed out before sign in again (tenth code review of v1.64.3): a new
        # secret then, which ends every session; a list that is not there is an empty one, and changes nothing
        import contextlib
        import io
        kept = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        f = self.tmp / "cockpit-revoked"
        before = f.read_text() if f.exists() else None
        self.addCleanup(lambda: f.write_text(before) if before is not None else f.unlink(missing_ok=True))
        secret = self.cp.SESSION_SECRET
        f.unlink(missing_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.cp.revoked_at_start(), {})
        self.assertTrue(self.cp.SESSION_SECRET == secret, "no list: nothing to fear")
        self.assertEqual(self.state(kept), 200)
        f.write_text("{not json")
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(self.cp.revoked_at_start(), {})
        self.assertFalse(self.cp.SESSION_SECRET == secret, "a new secret")
        self.assertIn("cannot be read, so a new secret ends every session", said.getvalue())
        self.assertEqual(self.state(kept), 401)

    def test_the_cockpit_starts_on_a_revoked_list_that_cannot_be_read(self):
        # the import itself ran revoked_at_start, which called write_revoked before it was defined: NameError, and the
        # cockpit started again every 3 s (eleventh code review of v1.64.3). Imported anew, the file in place
        import shutil
        import tempfile
        d = pathlib.Path(tempfile.mkdtemp(prefix="cockpit-revoked-start-"))
        self.addCleanup(shutil.rmtree, d, True)
        (d / "api-key").write_text(API_KEY + "\n")
        (d / "cockpit-revoked").write_text("{not json")
        code = ("import sys, pathlib; sys.path.insert(0, %r); from test_cockpit_http import load_cockpit; "
                "cp = load_cockpit(pathlib.Path(%r)); print('revoked', len(cp.REVOKED))") % (str(HERE), str(d))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=180)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertIn("revoked 0", r.stdout)
        self.assertIn("cannot be read, so a new secret ends every session", r.stdout)
        self.assertTrue((d / "cockpit-secret").exists(), "the new secret written")

    def test_the_key_signs_in_from_the_code_s_field(self):
        # the first field, focused, is the code's: the key pasted there was refused as a wrong code (tenth code review of
        # v1.64.3)
        self.assertEqual(self.req("POST", "/api/login", {"code": API_KEY})[0], 200)
        self.assertEqual([e for e in self.audit() if e.get("kind") == "login"][-1]["by"], "key")
        self.assertEqual(self.cp.CODE_FAILS, [], "no wrong code counted")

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
    def test_a_kept_session_s_sign_out_that_cannot_be_written_signs_this_browser_out_and_says_so(self):
        # said done, it came back at the next start of the cockpit (second review of v1.64.3); then nothing changed, and
        # the browser kept its 30-day cookie, a shared computer's (eighth code review): this browser is signed out, and
        # the answer says a copy elsewhere still signs in
        kept = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        tok = self.csrf(kept)
        os.chmod(self.tmp, 0o500)
        try:
            st, hdrs, body = self.req("POST", "/api/logout", {"csrf": tok}, cookie=kept)
        finally:
            os.chmod(self.tmp, 0o700)
        self.assertEqual(st, 200)
        self.assertIn("Max-Age=0", hdrs.get("Set-Cookie", ""), "this browser is signed out")
        self.assertIn("a copy of its cookie on another device still signs in", json.loads(body)["warning"])
        self.assertEqual(self.state(kept), 200, "a copy: its sign-out was not written")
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

    def test_sign_out_on_every_browser_ends_the_sessions_when_the_codes_cannot_go(self):
        # the codes could not be dropped (their lock held, or one that cannot be opened), and nothing changed: every
        # session stayed open for good (eighth code review of v1.64.3). The secret, what ends them, is renewed all the
        # same, and the answer says the codes end within their 10 minutes
        short = self.login()
        secret = self.cp.SESSION_SECRET
        fd = os.open(self.tmp / "cockpit-codes.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            st, _, body = self.req("POST", "/api/logout-all", {"csrf": self.csrf(short)}, cookie=short)
        finally:
            os.close(fd)
        self.assertEqual(st, 200)
        self.assertIn("could not be dropped: they end within their 10 minutes", json.loads(body)["warning"])
        self.assertNotEqual(self.cp.SESSION_SECRET, secret)
        self.assertEqual(self.state(short), 401)

    def test_the_script_runs_as_the_cockpit_s_user_never_as_root(self):
        # as root, the code went to root's folder or left a lock of root's (second code review of v1.64.3)
        spec = importlib.util.spec_from_file_location("cockpit_code_root", CODE_PY)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        import contextlib
        import io
        from unittest import mock
        err = io.StringIO()
        # a user's folder, whoever runs the suite: as root, the test's own folder was root's, and the code went in (third
        # code review of v1.64.3)
        with mock.patch.object(m.os, "geteuid", return_value=0), \
                mock.patch.object(m, "folder_owner", return_value=os.getuid() or 1000, create=True), \
                contextlib.redirect_stderr(err):
            self.assertEqual(m.main(), 1)
        self.assertIn("without sudo", err.getvalue())
        self.assertEqual(self.codes(), [], "nothing written")

    def code_script(self):
        spec = importlib.util.spec_from_file_location("cockpit_code_owner", CODE_PY)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    def as_root(self, cockpit_user):
        """The script run as root, from a shell whose home holds root's own folder, as sudo leaves it (HOME=/root), with
        the cockpit's unit naming `cockpit_user`: (its code, what it said, the codes in that folder)."""
        import contextlib
        import io
        import tempfile
        from unittest import mock
        m = self.code_script()
        import shutil
        home = pathlib.Path(tempfile.mkdtemp(prefix="cockpit-code-root-"))
        self.addCleanup(shutil.rmtree, home, True)
        (home / ".config" / "qwen38").mkdir(parents=True)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ), mock.patch.object(m.os, "geteuid", return_value=0), \
                mock.patch.object(m, "folder_owner", return_value=0, create=True), \
                mock.patch.object(m, "cockpit_user", return_value=cockpit_user, create=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            os.environ.pop("COCKPIT_CONFIG_DIR", None)
            os.environ["HOME"] = str(home)
            rc = m.main()
        f = home / ".config" / "qwen38" / "cockpit-codes"
        return rc, out.getvalue() + err.getvalue(), json.loads(f.read_text())["codes"] if f.exists() else []

    def test_on_a_box_whose_only_login_is_root_root_gets_its_code(self):
        # ALLOW_ROOT=1 (dashboard/install-dashboard.sh): the cockpit runs as root and reads root's folder, and the script
        # that refused root gave no code at the end of its install (code review of v1.64.3)
        rc, said, codes = self.as_root("root")
        self.assertEqual(rc, 0, said)
        self.assertIn("Sign-in code for the cockpit: ", said)
        self.assertEqual(len(codes), 1)

    def test_under_sudo_root_s_own_folder_gets_no_code(self):
        # root's folder, root's own on a box that once ran an install as root, while the cockpit runs as its user: the
        # code went there, and the cockpit never read it (second code review of v1.64.3)
        rc, said, codes = self.as_root("alzeo-cockpit-user")
        self.assertEqual(rc, 1)
        self.assertIn("Run it as alzeo-cockpit-user, the user the cockpit runs as, without sudo", said)
        self.assertEqual(codes, [])

    def test_a_folder_not_the_user_s_own_or_none_gets_no_code(self):
        # another user's folder, or no folder: a code there signs nothing in, and no folder is made for it
        import contextlib
        import io
        from unittest import mock
        m = self.code_script()
        # and each is told its own cause: a folder that is not there is no matter of sudo (second code review of v1.64.3)
        for folder, euid, why in ((self.tmp, os.geteuid() + 1, "without sudo"),
                                  (self.tmp / "none", os.geteuid(), f"No cockpit folder at {self.tmp / 'none'}")):
            with self.subTest(folder=folder.name):
                err = io.StringIO()
                with mock.patch.dict(os.environ, {"COCKPIT_CONFIG_DIR": str(folder)}), \
                        mock.patch.object(m.os, "geteuid", return_value=euid), contextlib.redirect_stderr(err):
                    self.assertEqual(m.main(), 1)
                self.assertIn(why, err.getvalue())
                self.assertEqual(self.codes(), [])
                self.assertFalse((self.tmp / "none").exists())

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
        self.assertIn(kept.split(":")[-1], self.cp._load_revoked()[0])
        short = self.login()
        self.req("POST", "/api/logout", {"csrf": self.csrf(short)}, cookie=short)
        self.assertEqual(self.state(short), 200, "a short one's copy: its 12 hours, as before")

    def test_a_sign_out_that_cannot_be_written_keeps_an_earlier_one(self):
        # its undo took back every signature it had added, one an earlier sign-out had revoked among them: that session's
        # copy signed in again until a restart (third code review of v1.64.3)
        from unittest import mock

        def kept():
            return self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        old, new = kept(), kept()
        self.assertTrue(self.cp.revoke(old))
        with mock.patch.object(self.cp, "write_revoked", return_value=False):
            self.assertFalse(self.cp.revoke(f"{new}; {old}"))
        self.assertEqual(self.state(old), 401, "the earlier sign-out holds")
        self.assertEqual(self.state(new), 200, "this one, not written, changed nothing")

    def test_a_sign_out_beside_another_is_said_done_only_once_written(self):
        # a signature already in memory, added by a sign-out beside this one and not written yet: this one said done
        # without writing, and the other's failed write undid it (fourth code review of v1.64.3)
        from unittest import mock
        cookie = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        sig = cookie.rsplit(":", 1)[-1]
        self.addCleanup(self.cp.REVOKED.pop, sig, None)
        self.cp.REVOKED[sig] = time.time() + 3600          # the other sign-out's, in memory
        with mock.patch.object(self.cp, "write_revoked", return_value=False):
            self.assertFalse(self.cp.revoke(cookie), "not written: not done")
        self.assertIn(sig, self.cp.REVOKED, "the other's undo is its own")

    def test_two_sign_outs_of_one_session_at_once_go_one_after_the_other(self):
        # one added the signature, the other found it there and wrote the list, said done, then the first one's failed
        # write took it back: the session valid in memory after it was said signed out (fifth code review of v1.64.3)
        from unittest import mock
        cookie = self.req("POST", "/api/login", {"key": API_KEY, "remember": True})[1]["Set-Cookie"].split(";")[0]
        sig, real, calls, other = cookie.rsplit(":", 1)[-1], self.cp.write_revoked, [], {}
        self.addCleanup(self.cp.REVOKED.pop, sig, None)

        def write():
            calls.append(1)
            if len(calls) > 1:
                return real()
            t = threading.Thread(target=lambda: other.update(said=self.cp.revoke(cookie)))
            other["t"] = t
            t.start()
            t.join(0.5)          # held by the lock, the other one waits for this one
            return False         # this one's write fails
        with mock.patch.object(self.cp, "write_revoked", side_effect=write):
            first = self.cp.revoke(cookie)
            other["t"].join(10)
        self.assertEqual((first, other.get("said")), (False, True))
        self.assertIn(sig, self.cp.REVOKED, "the one said done holds")
        self.assertEqual(self.state(cookie), 401)

    def test_a_short_session_s_sign_out_writes_nothing(self):
        # nothing to revoke: the list was written all the same, and a folder that cannot be written refused it (a guard
        # lost in the third code review's change, found before the release)
        from unittest import mock
        short = self.req("POST", "/api/login", {"key": API_KEY})[1]["Set-Cookie"].split(";")[0]
        with mock.patch.object(self.cp, "write_revoked", return_value=False) as w:
            self.assertTrue(self.cp.revoke(short))
        w.assert_not_called()

    def test_two_sign_outs_of_every_browser_at_once_leave_one_secret(self):
        # the server answers in threads: two side by side kept one's secret in memory and the other's on disk, and every
        # session signed after them went at the next restart (code review of v1.64.3)
        import threading
        from unittest import mock
        real, other = os.replace, []

        def replace(src, dst):
            real(src, dst)
            if not other and str(dst).endswith("cockpit-secret"):   # the first one's file written: the second one runs
                t = threading.Thread(target=self.cp.renew_session_secret)
                other.append(t)
                t.start()
                t.join(0.5)                                         # held by the lock, it waits for the first one
        with mock.patch.object(self.cp.os, "replace", side_effect=replace):
            self.assertTrue(self.cp.renew_session_secret())
            other[0].join(10)
        self.assertFalse(other[0].is_alive())
        self.assertTrue(self.cp.SESSION_SECRET == (self.tmp / "cockpit-secret").read_bytes(),
                        "the secret in memory is not the one on disk")     # never the secret itself in a log

    def test_the_secret_and_the_signed_out_are_on_disk_before_they_are_said_done(self):
        # the box cuts out at its thermal limit: written but not synced, the old secret or the old list could come back at
        # the boot, a lost phone's 30-day session with them (second code review of v1.64.3)
        import stat as st
        from unittest import mock
        events, sync, replace = [], os.fsync, os.replace

        def fsync(fd):
            events.append(("fsync", "folder" if st.S_ISDIR(os.fstat(fd).st_mode) else "file"))
            return sync(fd)

        def moved(src, dst):
            events.append(("replace", pathlib.Path(dst).name))
            return replace(src, dst)
        for name, call in (("cockpit-secret", self.cp.renew_session_secret), ("cockpit-revoked", self.cp.write_revoked)):
            with self.subTest(file=name):
                events.clear()
                with mock.patch.object(self.cp.os, "fsync", side_effect=fsync), \
                        mock.patch.object(self.cp.os, "replace", side_effect=moved):
                    self.assertTrue(call())
                at = events.index(("replace", name))
                self.assertIn(("fsync", "file"), events[:at])
                self.assertIn(("fsync", "folder"), events[at:])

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
                piece = c.recv(65536)
                # closed before its first frame, it spun on recv() for ever and held the CI (eighth code review)
                self.assertTrue(piece, "the stream closed before its first frame")
                got += piece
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

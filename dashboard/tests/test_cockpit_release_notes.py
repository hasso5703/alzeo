"""What a newer release changes, read before the update (discussion #97).

The cockpit said a release was out and gave the command; what it changed was a link in Settings to GitHub. The check's
own answer holds the latest release's title and notes, so they are kept, and the releases between this box's and the
latest are read from the same endpoint when the Updates view asks. Held here: only published releases this box does not
run yet, the newest first; a title and notes that are text and nothing else, of a bounded size; one question to GitHub
in six hours whatever the page does, a failure retried on the check's own schedule; a box GitHub does not answer says
what it knows; and COCKPIT_UPDATE_CHECK=0 asks nothing."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
import unicodedata
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]

# The environment this module sets for the cockpit it loads is handed back when it ends,
# so the next module in the same process starts from what this one found.
ENV_BEFORE = {}


def setUpModule():
    ENV_BEFORE.update(os.environ)


def tearDownModule():
    for name in set(os.environ) - set(ENV_BEFORE):
        del os.environ[name]
    os.environ.update(ENV_BEFORE)


def release(tag, name=..., body="What it changes.", **more):
    """A release as GitHub's API gives it, the fields the cockpit reads and two it does not."""
    return {"tag_name": tag, "name": tag + " (2026-12-22): the title of " + tag if name is ... else name, "body": body,
            "published_at": "2026-12-22T18:58:49Z", "draft": False, "prerelease": False,
            "html_url": "https://example.invalid/not-read", "author": {"login": "someone"}, **more}


class Loaded(unittest.TestCase):
    """A cockpit of this checkout on a throwaway box whose last install recorded v1.68.0, GitHub answered by `self.hub`."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-notes-"))
        (cls.tmp / "api-key").write_text("k\n")
        (cls.tmp / "units").mkdir()
        os.environ.update(COCKPIT_DRY_RUN="1", COCKPIT_CONFIG_DIR=str(cls.tmp), COCKPIT_REPO_DIR=str(DASH.parent),
                          COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0", COCKPIT_AUTOHEAL="0",
                          COCKPIT_UNIT_DIR=str(cls.tmp / "units"))
        sys.path.insert(0, str(DASH))
        spec = importlib.util.spec_from_file_location("cockpit_release_notes", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)
        cls.cp.run = lambda argv, **k: ""          # git, systemctl and docker answer nothing: none is this test's
        cls.real = {"get_json": cls.cp._get_json}  # cockpit.py's own, which each test replaces by its GitHub

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.asked, self.latest, self.listed, self.clock = [], release("v1.70.0"), [], [1_000_000.0]
        self.cp.UPDATE_CHECK = True
        self.cp._RELEASE.clear()
        self.cp._RELEASE.update(latest=None, ts=0.0, fails=0, answered=False)
        self.cp._NOTES.update({"for": None, "ts": 0.0, "fails": 0, "list": None, "full": False, "why": None, "until": 0.0})
        self.cp._get_json = self.hub
        real = self.cp.time
        test = self

        class Clock:                                  # this module's clock only, not the process's
            def __getattr__(self, name):
                return getattr(real, name)

            def time(self):
                return test.clock[0]
        self.cp.time = Clock()
        self.addCleanup(setattr, self.cp, "time", real)
        self.record("v1.68.0")

    def record(self, installed):
        (self.tmp / "installed.json").write_text(json.dumps(
            {"schema": 1, "release": installed, "path": "full", "choices": {}}))

    def hub(self, url, timeout=5.0):
        """GitHub's two answers: the latest release, and the list of them. An exception in their place is raised."""
        self.asked.append(url)
        got = self.latest if url.endswith("/releases/latest") else self.listed
        if isinstance(got, Exception):
            raise got
        return got

    def lists(self):
        return [u for u in self.asked if "/releases?" in u]


class TheLatestReleaseKeepsItsTitle(Loaded):
    def test_the_title_comes_with_the_check_and_the_notes_stay_out_of_the_stream(self):
        self.latest = release("v1.70.0", body="NOTES-NOT-IN-THE-STREAM " * 400)
        out = self.cp.collect_update()
        self.assertEqual((out["latest"], out["behind"]), ("v1.70.0", True))
        self.assertEqual(out["latest_title"], "the title of v1.70.0")
        # the stream brings the update's state with every frame: the notes are read when the Updates view asks
        self.assertNotIn("NOTES-NOT-IN-THE-STREAM", json.dumps(out))
        self.assertEqual(self.asked, ["https://api.github.com/repos/hasso5703/alzeo/releases/latest"])

    def test_a_title_says_its_version_once(self):
        for name, title in (("v1.70.0 (2026-12-22): Nano on one box", "Nano on one box"),
                            ("v1.70.0: Nano on one box", "Nano on one box"),
                            ("1.70.0 Nano on one box", "Nano on one box"),
                            ("opencode 2.5.1, the pin of the Agent view", "opencode 2.5.1, the pin of the Agent view"),
                            # another release's number is no prefix of this one's title
                            ("v1.69.0: what it left open is closed", "v1.69.0: what it left open is closed"),
                            ("  two   spaces\tand a\nline  ", "two spaces and a line")):
            with self.subTest(name=name):
                self.assertEqual(self.cp.release_title("v1.70.0", name), title)

    def test_a_release_named_by_its_tag_alone_has_no_title(self):
        for name in ("v1.70.0", "", "v1.70.0 (2026-12-22):", None):
            with self.subTest(name=name):
                self.latest = release("v1.70.0", name=name)
                self.cp._RELEASE.update(ts=0.0)
                self.assertNotIn("latest_title", self.cp.collect_update())

    def test_what_is_no_text_is_no_title_and_no_failure(self):
        for name in ({"a": 1}, 5, ["v1.70.0: x"], True):
            with self.subTest(name=name):
                self.latest = release("v1.70.0", name=name, body={"not": "text"})
                self.cp._RELEASE.update(ts=0.0)
                out = self.cp.collect_update()
                self.assertNotIn("error", out)
                self.assertEqual(out["latest"], "v1.70.0")
                self.assertNotIn("latest_title", out)

    def test_a_title_is_short_plain_text(self):
        # control characters, and the ones that turn a line's direction around (a title that reads as another)
        self.latest = release("v1.70.0", name="v1.70.0: a\x00b\x1b[31mc\u202egnp.exe\u2066d\x7f" + "x" * 500)
        title = self.cp.collect_update()["latest_title"]
        self.assertTrue(title.startswith("ab[31mcgnp.exed"), title)
        self.assertEqual(len(title), self.cp.NOTE_TITLE_MAX)
        self.assertTrue(title.endswith("…"))

    def test_the_title_of_a_release_that_is_no_longer_the_latest_is_not_said(self):
        self.assertEqual(self.cp.collect_update()["latest_title"], "the title of v1.70.0")
        self.cp._RELEASE.update(latest="v1.71.0")       # the check's state as another answer left it
        self.assertNotIn("latest_title", self.cp.collect_update())

    def test_an_answer_too_large_is_refused_whole(self):
        """The list of releases is the first answer of a size the project does not bound by itself: read up to a limit,
        and refused past it instead of held in memory."""
        test = self

        class Answer:
            asked = None

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, n=-1):
                Answer.asked = n
                return b" " * (test.cp.GET_JSON_MAX + 10 if n < 0 else min(n, test.cp.GET_JSON_MAX + 10))
        with mock.patch.object(self.cp.urllib.request, "urlopen", lambda req, timeout=None: Answer()):
            with self.assertRaises(ValueError) as e:
                self.real["get_json"]("https://api.github.com/repos/hasso5703/alzeo/releases?per_page=100")
        self.assertIn("too large", str(e.exception))
        self.assertEqual(Answer.asked, self.cp.GET_JSON_MAX + 1, "read without a limit")


class TheNotesOfEachReleaseThisBoxDoesNotRun(Loaded):
    def behind(self):
        self.cp.collect_update()
        return self.cp.release_notes()

    def test_each_published_release_past_this_boxs_up_to_the_latest_newest_first(self):
        self.listed = [release("v1.72.0"),                              # past the latest: the update does not install it
                       release("v1.71.0-rc1"), release("nightly"),      # no version this project publishes
                       release("v1.69.5", draft=True), release("v1.69.4", prerelease=True),
                       release("v1.68.1"), release("v1.70.0"), release("v1.69.0", name="a lane, in beta"),
                       release("v1.68.0"), release("v1.67.0"), "not a release", None, {"tag_name": 7}]
        got = self.behind()
        self.assertEqual([r["tag"] for r in got["releases"]], ["v1.70.0", "v1.69.0", "v1.68.1"])
        self.assertEqual((got["installed"], got["latest"], got["behind"]), ("v1.68.0", "v1.70.0", True))
        self.assertEqual(got["releases"][1], {"tag": "v1.69.0", "title": "a lane, in beta", "at": "2026-12-22T18:58:49Z",
                                              "body": "What it changes.", "cut": False})
        self.assertNotIn("partial", got)
        self.assertNotIn("older", got)
        # nothing of GitHub's answer but those five fields: no address it names is ever followed
        self.assertNotIn("example.invalid", json.dumps(got))
        self.assertEqual(self.lists(), ["https://api.github.com/repos/hasso5703/alzeo/releases?per_page=100"])

    def test_no_control_and_no_format_character_is_kept(self):
        """Titles and notes were cleared of the controls and of the marks that embed, override or isolate a direction, not
        of U+200E, U+200F and U+061C, which set one too, nor of the characters of no width (U+200B to U+200D, U+2060,
        U+FEFF), while the commit said control and direction characters (review, 2026-12-23). Now of every control but
        the tab and the line feed and every format character this interpreter's Unicode names (Cc, Cf), and of nothing
        else: a line separator, a space of another width and an emoji stay."""
        every = "".join(map(chr, range(0x110000)))
        cleared = set(every) - set(self.cp.NOT_TEXT_RE.sub("", every))
        should = {c for c in every if unicodedata.category(c) in ("Cc", "Cf")} - {"\t", "\n"}
        self.assertEqual(sorted(f"U+{ord(c):04X}" for c in should - cleared), [], "kept")
        self.assertEqual(sorted(f"U+{ord(c):04X}" for c in cleared - should), [], "cleared though text")
        hidden = "\u200eA\u200fB\u061cC\u200bD\u200cE\u200dF\u2060G\ufeffH\u00adI\U000e0041J\u2064K"
        self.latest = release("v1.70.0", name="v1.70.0: " + hidden, body=hidden + "\u2028\u2003\u2705")
        self.listed = []
        self.assertEqual(self.cp.collect_update()["latest_title"], "ABCDEFGHIJK")
        self.assertEqual(self.cp.release_notes()["releases"][0]["body"], "ABCDEFGHIJK\u2028\u2003\u2705")

    def test_the_notes_are_bounded_text(self):
        self.listed = [release("v1.70.0", body="a\r\nb\x00\x07c\u202ed\te\n" + "x" * 100_000, published_at="yesterday"),
                       release("v1.69.0", body=["not", "text"]), release("v1.68.5", body=None)]
        first, second, third = self.behind()["releases"]
        self.assertTrue(first["body"].startswith("a\nbcd\te\nxxx"), first["body"][:20])
        self.assertEqual((len(first["body"]), first["cut"]), (self.cp.NOTE_BODY_MAX, True))
        self.assertIsNone(first["at"])
        self.assertEqual([(r["body"], r["cut"]) for r in (second, third)], [("", False), ("", False)])

    def test_each_address_asked_of_github_is_named_in_security_md(self):
        """SECURITY.md said the Updates view asks "the same endpoint once more", while the check asks /releases/latest
        and the view /releases?per_page=100 (review, 2026-12-23): each address the cockpit asks GitHub by itself is
        named there whole, as the code asks it, and in the cockpit's guide."""
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        self.behind()
        self.assertEqual(len(set(self.asked)), 2, self.asked)
        for doc in ("SECURITY.md", "docs/cockpit.md"):
            text = (DASH.parent / doc).read_text()
            for url in sorted(set(self.asked)):
                with self.subTest(doc=doc, url=url):
                    self.assertIn(f"`{url}`", text)

    def test_github_is_asked_once_in_six_hours_whatever_the_page_does(self):
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        self.cp.collect_update()
        for _ in range(60):                           # an hour of a view opened again every minute
            self.assertEqual(len(self.cp.release_notes()["releases"]), 2)
            self.clock[0] += 60
        self.assertEqual(len(self.lists()), 1, f"{len(self.lists())} requests in an hour")
        self.clock[0] += 6 * 3600
        self.cp.release_notes()
        self.assertEqual(len(self.lists()), 2)

    def test_a_box_that_runs_the_latest_or_is_ahead_asks_for_no_list(self):
        for installed in ("v1.70.0", "v1.71.0", "unknown"):
            with self.subTest(installed=installed):
                self.record(installed)
                got = self.behind()
                self.assertEqual((got["releases"], got["latest"], got["behind"]), ([], "v1.70.0", False))
        self.assertEqual(self.lists(), [])

    def test_the_check_off_asks_nothing(self):
        self.cp.UPDATE_CHECK = False
        self.cp.collect_update()
        self.assertEqual(self.cp.release_notes(), {"checked": False, "releases": []})
        self.assertEqual(self.asked, [], "COCKPIT_UPDATE_CHECK=0 still called GitHub")

    def test_before_the_check_has_an_answer_nothing_is_asked_and_nothing_claimed(self):
        self.latest = OSError("no route to host")
        got = self.behind()
        self.assertEqual((got["latest"], got["behind"], got["releases"]), (None, False, []))
        self.assertEqual(self.lists(), [])

    def test_without_a_latest_release_it_says_what_the_check_knows(self):
        """The view said GitHub did not answer before the check had asked it anything (review, 2026-12-23): what the
        check knows is said, "pending" until its first answer or failure, and nothing more is asked for it."""
        self.assertEqual(self.cp.release_notes()["check"], "pending")          # the cockpit has just started
        self.cp._RELEASE["ts"] = self.clock[0]                                 # its check is asking now
        self.assertEqual(self.cp.release_notes()["check"], "pending")
        self.cp._RELEASE["ts"] = 0.0
        self.latest = OSError("no route to host")
        self.cp.collect_update()
        self.assertEqual(self.cp.release_notes()["check"], "no answer")
        self.clock[0] += 61
        self.latest = release("nightly")                                       # an answer, of no version
        self.cp.collect_update()
        got = self.cp.release_notes()
        self.assertEqual((got["latest"], got["check"]), (None, "no version"))
        self.assertEqual(self.lists(), [])
        self.clock[0] += 6 * 3600
        self.latest = release("v1.70.0")
        self.cp.collect_update()
        self.assertNotIn("check", self.cp.release_notes())

    def test_a_list_github_does_not_give_leaves_the_latest_releases_notes(self):
        self.listed = OSError("timed out")
        got = self.behind()
        self.assertEqual([(r["tag"], r["title"]) for r in got["releases"]], [("v1.70.0", "the title of v1.70.0")])
        self.assertEqual(got["partial"], "no answer")

    def test_a_list_that_is_no_list_is_no_answer(self):
        self.listed = {"message": "Not Found"}
        self.assertEqual(self.behind()["partial"], "no answer")

    def refusal(self, code=403, **said):
        return urllib.error.HTTPError("https://api.github.com/", code, "refused", {k.replace("_", "-"): v for k, v in said.items()}, None)

    def test_githubs_rate_limit_is_said_as_such_and_nothing_is_asked_before_the_time_it_names(self):
        """60 anonymous requests an hour for one address, shared by all that sits behind it: past them GitHub
        answers 403 or 429 with no request left and the time the hour ends, and asks not to be asked before."""
        self.listed = self.refusal(403, x_ratelimit_remaining="0", x_ratelimit_reset=str(int(self.clock[0]) + 1800))
        self.assertEqual(self.behind()["partial"], "limit")
        for minutes in (2, 5, 10, 29):                 # the backoff alone would have asked at 1, 3, 7 and 15 minutes
            self.clock[0] = 1_000_000.0 + 60 * minutes
            self.assertEqual(self.cp.release_notes()["partial"], "limit")
        self.assertEqual(len(self.lists()), 1, "asked again while GitHub said to wait")
        self.clock[0] = 1_000_000.0 + 1801
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        got = self.cp.release_notes()
        self.assertEqual((len(self.lists()), len(got["releases"]), "partial" in got), (2, 2, False))

    def test_a_retry_after_is_waited_for_and_a_time_that_is_no_number_is_an_hour(self):
        for said, waits in (({"retry_after": "600"}, 600), ({"retry_after": "5"}, 60), ({"retry_after": "soon"}, 3600),
                            ({"retry_after": "nan"}, 3600), ({"retry_after": "inf"}, 3600),
                            ({"x_ratelimit_remaining": "0", "x_ratelimit_reset": "nan"}, 3600),
                            ({"x_ratelimit_remaining": "0"}, 3600), ({"x_ratelimit_remaining": "0", "x_ratelimit_reset": "9" * 12}, 21600)):
            with self.subTest(said=said):
                self.clock[0] = 1_000_000.0
                self.cp._NOTES.update({"for": None, "until": 0.0})
                self.listed = self.refusal(429, **said)
                self.assertEqual(self.behind()["partial"], "limit")
                self.assertEqual(self.cp._NOTES["until"] - self.clock[0], waits)

    def test_a_refusal_that_is_no_rate_limit_is_no_answer(self):
        for refusal in (self.refusal(403), self.refusal(403, x_ratelimit_remaining="41"), self.refusal(404, x_ratelimit_remaining="0"),
                        self.refusal(500, retry_after="30")):
            with self.subTest(code=refusal.code, said=dict(refusal.headers)):
                self.cp._NOTES.update({"for": None, "until": 0.0})
                self.listed = refusal
                self.assertEqual(self.behind()["partial"], "no answer")
                self.assertEqual(self.cp._NOTES["until"], 0.0)

    def test_a_refusal_for_the_limit_outlasts_a_change_of_latest_release(self):
        self.listed = self.refusal(403, x_ratelimit_remaining="0", x_ratelimit_reset=str(int(self.clock[0]) + 1800))
        self.behind()
        self.latest = release("v1.71.0")
        self.cp._RELEASE.update(ts=0.0)
        self.clock[0] += 120
        got = self.behind()
        self.assertEqual((got["latest"], got["partial"], len(self.lists())), ("v1.71.0", "limit", 1))

    def test_a_reader_that_comes_while_github_is_asked_waits_for_its_answer(self):
        """The lock is held while GitHub is asked, its name resolution included, which urllib's timeout does not bound
        (review, 2026-12-23): a second reader waits, and gets the list. Let go during the question, it answered from
        the state before it, "no answer", while GitHub was being asked, or asked a second time."""
        self.cp.collect_update()
        asking, answer, got = threading.Event(), threading.Event(), {}
        hub = self.cp._get_json

        def slow(url, timeout=5.0):
            if "/releases?" in url:
                asking.set()
                answer.wait(10)
            return hub(url, timeout)
        self.cp._get_json = slow
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        first = threading.Thread(target=lambda: got.update(first=self.cp.release_notes()))
        second = threading.Thread(target=lambda: got.update(second=self.cp.release_notes()))
        first.start()
        self.assertTrue(asking.wait(10))
        second.start()
        second.join(0.3)
        self.assertTrue(second.is_alive(), "the second reader did not wait for GitHub's answer")
        answer.set()
        first.join(10)
        second.join(10)
        for name in ("first", "second"):
            self.assertEqual(([r["tag"] for r in got[name]["releases"]], "partial" in got[name]), (["v1.70.0", "v1.69.0"], False))
        self.assertEqual(len(self.lists()), 1)

    def test_a_failing_list_backs_off_as_the_check_does(self):
        self.listed = OSError("offline")
        self.cp.collect_update()
        for _ in range(5):
            self.cp.release_notes()
        self.assertEqual(len(self.lists()), 1, "a view opened again asked GitHub again at once")
        self.clock[0] += 61
        self.cp.release_notes()
        self.assertEqual(len(self.lists()), 2, "a list that failed once waited more than a minute")
        self.clock[0] += 61
        self.cp.release_notes()
        self.assertEqual(len(self.lists()), 2, "the second failure did not back off")
        self.clock[0] += 60
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        got = self.cp.release_notes()
        self.assertEqual(([r["tag"] for r in got["releases"]], "partial" in got), (["v1.70.0", "v1.69.0"], False))

    def test_a_list_read_once_is_kept_when_github_stops_answering(self):
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        self.cp.collect_update()
        self.cp.release_notes()
        self.clock[0] += 6 * 3600 + 1
        self.listed = OSError("offline")
        got = self.cp.release_notes()
        self.assertEqual(([r["tag"] for r in got["releases"]], "partial" in got), (["v1.70.0", "v1.69.0"], False))

    def test_another_latest_release_is_read_afresh(self):
        self.listed = [release("v1.70.0"), release("v1.69.0")]
        self.behind()
        self.latest, self.listed = release("v1.71.0"), [release("v1.71.0"), release("v1.70.0"), release("v1.69.0")]
        self.cp._RELEASE.update(ts=0.0)
        self.assertEqual([r["tag"] for r in self.behind()["releases"]], ["v1.71.0", "v1.70.0", "v1.69.0"])
        self.assertEqual(len(self.lists()), 2)

    def test_a_box_further_behind_than_one_answer_holds_is_told(self):
        with mock.patch.object(self.cp, "NOTES_PAGE", 3):
            self.listed = [release("v1.70.0"), release("v1.69.0"), release("v1.68.5")]
            self.record("v1.60.0")
            got = self.behind()
            self.assertEqual(len(got["releases"]), 3)
            self.assertIs(got["older"], True)
            # the same answer for a box it reaches: every release it lacks is there
            self.record("v1.68.5")
            self.assertNotIn("older", self.cp.release_notes())
        # and an answer that is not full is the whole list
        self.cp._NOTES.update({"for": None})
        self.record("v1.60.0")
        self.assertNotIn("older", self.cp.release_notes())

    def test_a_box_no_install_recorded_reads_from_the_first_recorded_release_on(self):
        (self.tmp / "installed.json").unlink()
        self.listed = [release("v1.70.0"), release("v1.36.0"), release("v1.35.9")]
        got = self.behind()
        self.assertEqual((got["installed"], [r["tag"] for r in got["releases"]]), ("before v1.36.0", ["v1.70.0", "v1.36.0"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)

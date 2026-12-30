"""Fixture-only previews. No account data, GPU or system services."""

import os
import tempfile
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import weight_cache as wc  # noqa: E402

MODEL = "demo/Sample"
REV = "a" * 40


class LocalCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "hub/models--demo--Sample"
        self.blobs = self.repo / "blobs"
        self.snap = self.repo / "snapshots" / REV
        self.snap.mkdir(parents=True)
        self.blobs.mkdir()
        self.src = wc.Snapshot(str(self.root), MODEL, REV)
        self.paths = []
        self.one = self.make(1)
        self.two = self.make(2)
        self.rev = {"rev": REV, "complete": True, "pin": "MODEL_SHA", "status": "pinned"}
        self.row = {
            "repo_id": MODEL,
            "cache": str(self.root),
            "managed": True,
            "incomplete": 0,
            "active": 0,
            "revisions": [self.rev],
        }
        self.registry = {
            "models": [self.row],
            "caches": [str(self.root)],
            "partial": [],
            "pins_lost": [],
            "pins": {"MODEL_SHA": REV},
        }
        for mock in (
            patch.object(wc, "MIN_WEIGHT", 1),
            patch.object(wc, "_local", return_value=True),
            patch.object(wc, "_resident", side_effect=lambda fd, n: n),
            patch.object(wc.os, "posix_fadvise", create=True),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def make(self, n):
        path = self.blobs / f"{n:064x}"
        path.write_bytes(b"fixture" * 32)
        link = self.snap / f"model-{n:05d}-of-00002.safetensors"
        link.symlink_to("../../blobs/" + path.name)
        self.paths.append(link)
        return path

    def test_candidate_is_owned_by_the_registry(self):
        def scan(keep=()):
            return list(wc.managed(self.registry, {"MODEL_SHA": MODEL}, keep))

        self.assertEqual(scan(), [self.src])
        self.assertEqual(scan([MODEL]), [])
        cases = (
            (self.rev, "status", "stray"),
            (self.rev, "complete", False),
            (self.rev, "pin", "OTHER_SHA"),
            (self.rev, "rev", "c" * 40),
            (self.row, "managed", False),
            (self.row, "active", 1),
            (self.row, "cache", str(self.root / "unknown")),
            (self.row, "incomplete", 2),
            (self.registry, "partial", ["model"]),
            (self.registry, "pins_lost", True),
        )
        for obj, key, bad in cases:
            with self.subTest(key=key):
                original = obj[key]
                obj[key] = bad
                self.assertEqual(scan(), [])
                obj[key] = original

    def test_preview_counts_a_blob_once_and_never_asks_to_release(self):
        (self.snap / "other.safetensors").symlink_to("../../blobs/" + self.one.name)
        (self.snap / "notes.txt").write_text("untouched")
        preview = wc.preview(self.src)
        self.assertEqual(len(preview.files), 2)
        self.assertEqual(preview.cached, 448)
        wc.os.posix_fadvise.assert_not_called()

    def test_cached_is_a_measurement_and_not_a_promise(self):
        plan = wc.preview(self.src)
        result = wc.release(plan, lambda: True)
        self.assertEqual(result, wc.Outcome(2, 2, 448, 448, False))
        for call in wc.os.posix_fadvise.call_args_list:
            self.assertEqual(call.args[1:], (0, 0, wc.os.POSIX_FADV_DONTNEED))
        self.assertEqual(wc.os.posix_fadvise.call_count, 2)

    def test_refuse_new_work_or_more_cached_pages(self):
        preview = wc.preview(self.src)
        for plan, idle in (
            (preview, False),
            (replace(preview, resident=(1, 224)), True),
            (replace(preview, created=preview.created - wc.MAX_AGE), True),
            (replace(preview, created=preview.created + 30), True),
        ):
            with self.assertRaises(wc.Unavailable):
                wc.release(plan, lambda idle=idle: idle)
        wc.os.posix_fadvise.assert_not_called()

    def test_replacement_same_length_rejected_before_acting(self):
        preview = wc.preview(self.src)
        replacement = self.blobs / "replacement"
        replacement.write_bytes(self.two.read_bytes())
        replacement.replace(self.two)
        with self.assertRaises(wc.Unavailable):
            wc.release(preview, lambda: True)
        wc.os.posix_fadvise.assert_not_called()

    def test_new_reader_stops_between_files(self):
        preview = wc.preview(self.src)
        idle = iter([True, True, False])
        result = wc.release(preview, lambda: next(idle))
        self.assertTrue(result.interrupted)
        self.assertEqual(result.requested, 1)
        wc.os.posix_fadvise.assert_called_once()

    def test_modified_files_are_skipped_even_after_initial_scan(self):
        preview = wc.preview(self.src)

        def change():
            self.two.write_bytes(b"now changing")

        wc.os.posix_fadvise.side_effect = lambda *args: change()
        result = wc.release(preview, lambda: True)
        self.assertEqual(result, wc.Outcome(2, 1, 448, None, True))

    def test_hint_refused_and_unknown_after_measurement(self):
        preview = wc.preview(self.src)
        wc.os.posix_fadvise.side_effect = OSError("no")
        wc._resident.side_effect = [224, 224, 224, OSError("unsupported")]
        out = wc.release(preview, lambda: True)
        self.assertIsNone(out.after)
        self.assertTrue(out.interrupted)
        self.assertEqual(out.requested, 0)

    def test_dirty_or_unreadable_weight(self):
        preview = wc.preview(self.src)
        wc._resident.side_effect = [224, wc.Unavailable()]
        with self.assertRaises(wc.Unavailable):
            wc.release(preview, lambda: True)
        wc.os.posix_fadvise.assert_not_called()

    def test_unknown_filesystem_or_noncanonical_path(self):
        with patch.object(wc, "_local", return_value=False), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        for source in (
            replace(self.src, cache="relative"),
            replace(self.src, cache="/tmp/../home"),
            replace(self.src, repo="test/../other"),
            replace(self.src, revision="main"),
        ):
            with self.assertRaises(wc.Unavailable):
                wc.preview(source)
        wc.os.posix_fadvise.assert_not_called()

    def test_skip_external_paths_and_shared_inodes(self):
        self.paths[0].unlink()
        for invalid in (str(self.one), "../../blobs/not-a-weight", "../" + self.one.name):
            self.paths[0].symlink_to(invalid)
            with self.assertRaises(wc.Unavailable):
                wc.preview(self.src)
            self.paths[0].unlink()
        os.link(self.two, self.root / "other-model")
        with self.assertRaises(wc.Unavailable):
            wc.preview(self.src)

    def test_metadata_folders_do_not_hide_a_complete_flat_snapshot(self):
        component = self.snap / "assets" / "icons"
        component.mkdir(parents=True)
        (component / "metadata.json").write_text("{}")
        (component / "thumbnail.png").symlink_to("../../../blobs/thumbnail")
        plan = wc.preview(self.src)
        self.assertEqual(len(plan.files), 2)
        with patch.object(wc, "MAX_ENTRIES", 5), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        wc.os.posix_fadvise.assert_not_called()
        (component / "extra.safetensors").symlink_to("../../../../blobs/" + self.one.name)
        with self.assertRaises(wc.Unavailable):
            wc.release(plan, lambda: True)
        wc.os.posix_fadvise.assert_not_called()

    def test_metadata_walk_limits_and_descriptor_cleanup(self):
        folder = self.snap
        for _ in range(10):
            folder = folder / "data"
            folder.mkdir()
        before = len(os.listdir("/proc/self/fd"))
        for _ in range(3):
            with self.assertRaises(wc.Unavailable):
                wc.preview(self.src)
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)
        wc.os.posix_fadvise.assert_not_called()

    def test_metadata_must_be_on_the_same_mount(self):
        (self.snap / "files").mkdir()
        original = wc._mount

        def mounts(fd):
            if os.readlink(f"/proc/self/fd/{fd}").endswith("/files"):
                return "moved"
            return original(fd)

        with patch.object(wc, "_mount", side_effect=mounts), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        wc.os.posix_fadvise.assert_not_called()

    def test_nested_weights_never_count_as_a_complete_flat_snapshot(self):
        component = self.snap / "component"
        component.mkdir()
        (component / "other.safetensors").symlink_to("../../../blobs/" + self.one.name)
        with self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        wc.os.posix_fadvise.assert_not_called()

    def test_refuse_blob_redirection_or_a_different_mount(self):
        original = self.root / "other"
        self.one.rename(original)
        self.one.symlink_to(original)
        with self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        self.one.unlink()
        original.rename(self.one)
        with patch.object(wc, "_mount", side_effect=["2", "7"]), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)

    def test_no_snapshot_shards_or_excessive_count(self):
        with patch.object(wc, "MAX_WEIGHT_FILES", 1), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        with patch.object(wc, "MAX_ENTRIES", 1), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)
        with patch.object(wc, "MIN_WEIGHT", 1024), self.assertRaises(wc.Unavailable):
            wc.preview(self.src)

    def test_scannable_revision_without_eligible_weights_is_not_an_error(self):
        def scan():
            return wc.candidate([self.src], available=lambda p: self.fail("no plan"), reviewing=lambda: True)

        with patch.object(wc, "MIN_WEIGHT", 1024):
            self.assertIsNone(scan())
        for link in self.paths:
            link.rename(link.with_suffix(".gguf"))
        self.assertIsNone(scan())
        # A missing snapshot or a broken shard still requires an unknown result.
        (self.snap / "broken.safetensors").symlink_to("../../blobs/" + "f" * 64)
        with self.assertRaises(wc.Unavailable):
            scan()
        wc.os.posix_fadvise.assert_not_called()

    def test_no_descriptors_leaked(self):
        before = len(os.listdir("/proc/self/fd"))
        for _ in range(10):
            wc.preview(self.src)
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)

    def assert_unavailable(self, source, plan=None):
        with self.assertRaises(wc.Unavailable) as cm:
            wc.preview(source)
        self.assertEqual(str(cm.exception), "")
        if plan:
            with self.assertRaises(wc.Unavailable):
                wc.release(plan, lambda: True)
        wc.os.posix_fadvise.assert_not_called()

    def test_root_symlink(self):
        link = self.root / "other"
        link.symlink_to(self.root, target_is_directory=True)
        self.assert_unavailable(replace(self.src, cache=str(link)))

    def test_missing_revision(self):
        plan = wc.preview(self.src)
        self.snap.rename(self.snap.with_name("gone"))
        self.assert_unavailable(self.src, plan)

    def test_plain_snapshot_entry(self):
        plan = wc.preview(self.src)
        self.paths[0].unlink()
        self.paths[0].write_bytes(b"fixture")
        self.assert_unavailable(self.src, plan)

GIB = 1 << 30


class OffersTest(unittest.TestCase):
    def setUp(self):
        clock = patch.object(wc.time, "monotonic", return_value=123.)
        self.now = clock.start()
        self.addCleanup(clock.stop)
        self.book = wc.Reviews()
        self.src = wc.Snapshot("/private/disk", MODEL, REV)
        self.plan = wc.Preview(self.src, (("never-shown", (1,)),), (GIB,), 123.)

    def test_preview_omits_files_and_cannot_be_used_twice(self):
        row = self.book.show(self.plan)
        self.assertEqual(set(row), {"preview", "seconds", "repo", "files", "cached"})
        self.assertEqual((row["repo"], row["files"], row["cached"]), (MODEL, 1, GIB))
        self.assertNotIn("private", str(row))
        self.assertNotIn("never-shown", str(row))
        key = row["preview"]
        self.assertRegex(key, "^[0-9a-f]{24}$")
        self.assertEqual(self.book.keys(), (key,))
        with self.assertRaises(wc.Unavailable):
            self.book.take("other")
        self.assertEqual(self.book.take(key), self.plan)
        self.assertFalse(self.book.keys())
        with self.assertRaises(wc.Unavailable):
            self.book.take(key)

    def test_multiple_reviews_stay_bounded_and_one_choice_clears_the_rest(self):
        ids = [self.book.show(self.plan)["preview"] for i in range(9)]
        self.assertEqual(self.book.keys(), tuple(ids[-4:]))
        self.book.take(ids[-2])
        self.assertFalse(self.book.keys())

    def test_clock_jump_and_expiration(self):
        for t in (110, 213, 214):
            self.now.return_value = 123.
            key = self.book.show(self.plan)["preview"]
            self.now.return_value = t
            with self.assertRaises(wc.Unavailable):
                self.book.take(key)
            self.assertFalse(self.book.keys())

    def test_busy_model_skipped_even_with_more_cache(self):
        other = wc.Snapshot("/other", "Other/Model", "c" * 40)
        second = replace(self.plan, source=other, resident=(4 * GIB,))

        def probe():
            return wc.candidate([self.src, other], available=lambda p: p.source == self.src, reviewing=lambda: True)

        with patch.object(wc, "preview", side_effect=[self.plan, second]):
            self.assertEqual(probe(), self.plan)
        small = replace(self.plan, resident=(wc.MIN_OFFER - 1,))
        with patch.object(wc, "preview", side_effect=[small, second]):
            with self.assertRaises(wc.InUse):
                probe()
        with patch.object(wc, "preview", side_effect=wc.Unavailable()):
            with self.assertRaises(wc.Unavailable):
                probe()

    def test_absence_low_amount_and_unavailable_have_distinct_outcomes(self):
        def choose(sources):
            return wc.candidate(sources, available=lambda p: True, reviewing=lambda: True)

        self.assertIsNone(choose([]))
        small = replace(self.plan, resident=(wc.MIN_OFFER - 1,))
        with patch.object(wc, "preview", return_value=small):
            self.assertIsNone(choose([self.src]))
        with patch.object(wc, "preview", side_effect=wc.Unavailable):
            with self.assertRaises(wc.Unavailable):
                choose([self.src])
        with patch.object(wc, "preview", side_effect=wc.Shared):
            with self.assertRaises(wc.Shared):
                choose([self.src])
        with patch.object(wc, "preview", side_effect=[wc.Shared(), self.plan]):
            self.assertEqual(choose([self.src, self.src]), self.plan)

    def test_stop_if_a_job_starts(self):
        with patch.object(wc, "preview", return_value=self.plan) as inspect:
            stages = iter([True, False])
            with self.assertRaises(wc.Unavailable):
                wc.candidate([self.src, self.src], available=lambda p: True, reviewing=lambda: next(stages))
            inspect.assert_called_once_with(self.src)


class HintTest(unittest.TestCase):
    def setUp(self):
        self.units = ("first", "second")
        self.case = {
            "gpu": {"ts": 1000, "data": {"procs": []}},
            "lifecycle": {"ts": 1001, "data": {"orphans": [],
                "engines": {n: {"state": "stopped"} for n in self.units}}},
            "update": {"ts": 995, "data": {"checked": False}},
        }
        self.event = {"ended": True, "at": 850, "available_mib": 2000, "lane": "qwen38-flash.service"}
        self.mem = {"MemTotal": 128 * GIB, "MemAvailable": 100 * GIB, "MemFree": 14 * GIB,
                    "Cached": 80 * GIB, "Dirty": 700}

    def test_idle_only_while_every_source_is_fresh(self):
        def check():
            return wc.idle_inventory(self.case, 1002, self.units)
        self.assertTrue(check())
        for key in self.case:
            for changes in ({"ts": 0}, {"ts": 1003}, {"data": {}}, {"data": {"error": "timeout"}}):
                with patch.dict(self.case[key], changes):
                    self.assertFalse(check())
        for key, change in (
            ("gpu", {"procs": None}), ("gpu", {"procs": [{"pid": 42}]}), ("gpu", {"smi": "error"}),
            ("update", {"install_running": {"started": 1000}}),
            ("lifecycle", {"engines": {"first": {"state": "stopped"}}}),
            ("lifecycle", {"orphans": [{"unit":"first"}]}),
        ):
            with patch.dict(self.case[key]["data"], change):
                self.assertFalse(check())
        for changes in ({"state": "starting"}, {"state": "ready"}, {"state": "?"}, {"restarting": True}):
            with patch.dict(self.case["lifecycle"]["data"]["engines"]["first"], changes):
                self.assertFalse(check())

    def test_a_missing_service_or_pending_job_cannot_authorize_release(self):
        first = "Id=first\nLoadState=loaded\nActiveState=inactive\nSubState=dead\nJob="
        other = "Id=second\nLoadState=not-found\nActiveState=inactive\nSubState=dead\nJob="
        ok = first + "\n\n" + other
        self.assertTrue(wc.quiet_units(ok, self.units))
        for value in ("", first, first+"\n\n"+first, ok+"42", ok.replace("dead","auto-restart"),
                      ok.replace("inactive","active"), ok.replace("loaded","masked"), ok.replace("Job=","")):
            self.assertFalse(wc.quiet_units(value, self.units))

    def test_never_advise_on_file_cache_alone_or_on_old_or_absurd_values(self):
        def decision():
            return wc.after_stop({"mem": self.mem}, {"guard_last": self.event}, 1000)
        self.assertEqual(decision(), 850)
        self.assertIsNone(wc.after_stop({"mem": self.mem}, {}, 1000))
        for state in ({"ended": False}, {"at": 400}, {"at": 1001}, {"available_mib": 0}, {"available_mib": 3072}):
            with patch.dict(self.event, state):
                self.assertIsNone(decision())
        for state in ({"MemFree": 0}, {"MemFree": 33 * GIB}, {"MemAvailable": 4 * GIB},
                      {"Dirty": True}, {"Cached": None}, {"Dirty": 79 * GIB}, {"MemTotal": 92 * GIB},
                      {"MemAvailable": 130 * GIB}, {"MemFree": float("nan")}):
            with patch.dict(self.mem, state):
                self.assertIsNone(decision())


if __name__ == "__main__":
    unittest.main()

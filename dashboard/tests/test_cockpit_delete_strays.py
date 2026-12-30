#!/usr/bin/env python3
"""The models view's delete: the stray revisions of the caches the lanes read, scanned again by
the job, each with only the blobs it alone links to; what a ref or an installed unit names is
kept, and said. The action takes no parameter: the page sends no name and no path, so every
action's parameters stay a closed set. The cockpit runs live here (not dry run), on a Hugging
Face cache of the test's own."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
__import__('sys').path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parents[2] / 'tests'))
from layout import mirror, where  # noqa: E402  (v1.64.2: each file in its role's folder)

HERE = Path(__file__).resolve()
DASH = HERE.parents[1]
REPO = HERE.parents[2]
sys.path.insert(0, str(DASH))
sys.path.insert(0, str(HERE.parent))
sys.path[1:1] = [str(HERE.parent / d) for d in ("lanes", "servers", "clients", "tools", "bench")]  # v1.64.2: modules in their role's folder
from test_registry import fake_repo  # noqa: E402
from fake_time import cockpit_time  # noqa: E402

ENV_BEFORE = dict(os.environ)
DSPARK = "RadixArk/Qwen3.8-27B-DSpark"


def tearDownModule():
    os.environ.clear()
    os.environ.update(ENV_BEFORE)



class Delete(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cockpit-delete-"))
        (cls.tmp / "config").mkdir()
        (cls.tmp / "config" / "api-key").write_text("k\n")
        closed = "http://127.0.0.1:1"
        os.environ.update(HOME=str(cls.tmp), COCKPIT_DRY_RUN="0", COCKPIT_CONFIG_DIR=str(cls.tmp / "config"),
                          COCKPIT_REPO_DIR=str(REPO), COCKPIT_PORT="0", COCKPIT_AGENT_PORT="0",
                          COCKPIT_AUTOHEAL="0", COCKPIT_ENGINE=closed, COCKPIT_PROXY=closed,
                          COCKPIT_IMAGE=closed, COCKPIT_IMAGE_H3=closed, COCKPIT_VIDEO=closed, COCKPIT_TRANSCRIBE=closed)
        spec = importlib.util.spec_from_file_location("cockpit_delete_under_test", DASH / "cockpit.py")
        cls.cp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cp)
        cls.cp.run = lambda argv, timeout=5.0, merge_err=False: ""    # no docker, no systemctl
        cls.unit = cls.tmp / "qwen38-kolibri.service"
        # every unit the module reads, whatever its lanes: the box's own, once installed, named its real
        # cache and the scan read it (found on the reference box, 2026-10-16). A list of names here
        # missed the Qwen3.8 Flash-Next FP4-Local lane's (v1.37.0): on a box with that lane its unit named the box's
        # real cache, and the delete took a real checkpoint of 77.6 GB the moment a pin moved past it
        # (found on the reference box, 2026-10-22).
        for name, value in list(vars(cls.cp).items()):
            if name.endswith("_UNIT_PATH") and isinstance(value, Path):
                setattr(cls.cp, name, cls.unit)
        cls.cp.UNIT_PATHS = {k: cls.unit for k in cls.cp.UNIT_PATHS}
        cls.pinned = cls.cp.registry_snapshot(max_age=0.0)["pins"]["DRAFT_REV"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.hub = self.tmp / ".cache" / "huggingface" / "hub"
        shutil.rmtree(self.hub, ignore_errors=True)
        self.hub.mkdir(parents=True)
        self.unit.write_text("ExecStart=/usr/bin/docker run --rm img\n")
        self.stray = "b" * 40
        self.repo = fake_repo(self.hub, {self.pinned: {"config.json": b"same", "w.safetensors": b"x" * 10},
                                         self.stray: {"config.json": b"same", "w.safetensors": b"y" * 20}},
                              shared={"config.json"}, name="models--RadixArk--Qwen3.8-27B-DSpark")
        self.cache = str(self.tmp / ".cache" / "huggingface")

    def act(self, params=None):
        # nothing is deleted unless every cache the cockpit would scan is this test's own
        own = os.path.realpath(self.tmp) + os.sep
        outside = [c for c in self.cp.lane_caches() if not os.path.realpath(c).startswith(own)]
        self.assertEqual(outside, [], "the delete would scan a cache outside the test's own: nothing was run")
        if params is None or "preview" not in params:
            preview = self.cp.registry_snapshot(max_age=0.0)["stray_preview"]
            params = {**(params or {}), "preview": preview}
        code, body = self.cp.start_action("delete_strays", params)
        if code == 202:
            job = self.cp.JOBS[body["job"]]
            for _ in range(200):
                if job.status != "running":
                    break
                time.sleep(0.05)
            body["status"], body["lines"], body["result"] = job.status, job.lines, job.result
        return code, body

    def test_change_before_confirmation_keeps_the_replacement_and_new_candidates(self):
        # Only the revision and the blob that the page showed were offered.
        preview = self.cp.registry_snapshot(max_age=0.0).get("stray_preview")
        blob = self.repo / "blobs" / "bbbb-w.safetensors"
        replacement = self.tmp / "other"
        replacement.write_bytes(b"z" * 20)
        replacement.replace(blob)
        new = self.repo / "snapshots" / ("c" * 40)
        new.mkdir()
        (new / "local").write_bytes(b"copy")
        code, body = self.act({"preview": preview})
        self.assertEqual(code, 202, body)
        self.assertEqual(body["result"]["deleted"], 0, body)
        self.assertNotEqual(body["status"], "done")
        self.assertTrue(any("changed" in line for line in body["lines"]))
        self.assertEqual(blob.read_bytes(), b"z" * 20)
        self.assertEqual((new / "local").read_bytes(), b"copy")

    def test_last_check_keeps_a_same_size_replacement(self):
        from unittest import mock
        params = {"preview": self.cp.registry_snapshot(max_age=0.0).get("stray_preview")}
        plan = self.cp.rg.deletion_plan
        blob = self.repo / "blobs" / "bbbb-w.safetensors"
        calls = []

        def changed(repo, rev):
            if rev == self.stray:
                calls.append(rev)
                if len(calls) == 2:
                    replacement = self.tmp / "replacement"
                    replacement.write_bytes(b"r" * 20)
                    replacement.replace(blob)
            return plan(repo, rev)

        with mock.patch.object(self.cp.rg, "deletion_plan", changed):
            code, body = self.act(params)
        self.assertEqual(code, 202, body)
        self.assertEqual(len(calls), 2)
        self.assertEqual(body["result"]["deleted"], 0, body)
        self.assertTrue(any("changed" in line for line in body["lines"]))
        self.assertEqual(blob.read_bytes(), b"r" * 20)

    def test_selection_missing_or_different_requires_a_fresh_preview(self):
        self.cp.registry_snapshot(max_age=0.0)
        for params in ({}, {"preview": "f" * 64}, {"preview": []}):
            code, body = self.cp.start_action("delete_strays", params)
            self.assertEqual(code, 409, body)
            self.assertIn("Library", body["error"])
            self.assertIs(body["preview_expired"], True)
            if not params:
                self.assertIn("Reload the page", body["message"])
        self.assertTrue((self.repo / "snapshots" / self.stray).is_dir())

    def test_library_keep_also_protects_stray_revisions(self):
        keep = self.cp.CONFIG_DIR / "library-keep"
        self.assertFalse(keep.exists())
        blob = self.repo / "blobs" / "bbbb-w.safetensors"
        try:
            keep.write_text(DSPARK + " # another project\n")
            code, body = self.act()
            self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
            self.assertTrue(any("library-keep" in line for line in body["lines"]))
            self.assertEqual(blob.read_bytes(), b"y" * 20)
        finally:
            keep.unlink(missing_ok=True)

    def test_missing_preview_is_refused_even_when_there_is_no_scan(self):
        self.cp.REGISTRY_CACHE.update(ts=0.0, data=None)
        for params in ({}, {"preview": None}, {"preview": "a" * 64}):
            code, body = self.cp.start_action("delete_strays", params)
            self.assertEqual(code, 409, body)

    def test_failure_after_one_unlink_allows_a_fresh_preview_and_retry(self):
        from unittest import mock
        other = self.repo / "blobs" / "zz-extra"
        other.write_bytes(b"second")
        (self.repo / "snapshots" / self.stray / "x").symlink_to("../../blobs/zz-extra")
        original = os.unlink

        def denied(f, *a, **k):
            if str(f) == str(other):
                raise PermissionError("test only")
            return original(f, *a, **k)

        with mock.patch.object(os, "unlink", denied):
            code, body = self.act()
        self.assertEqual((code, body["result"].get("ok")), (202, False))
        self.assertTrue(other.is_file())
        self.assertFalse((self.repo / "blobs" / "bbbb-w.safetensors").exists())
        self.assertTrue((self.repo / "snapshots" / self.stray / "x").is_file())
        code, body = self.act()
        self.assertEqual((code, body["result"].get("deleted")), (202, 1), body)
        self.assertEqual(body["result"]["bytes"], 6)
        self.assertTrue((self.repo / "snapshots" / self.pinned / "config.json").is_file())

    def test_same_size_new_revision_does_not_replace_the_one_approved(self):
        preview = self.cp.registry_snapshot(max_age=0.0)["stray_preview"]
        new = self.repo / "snapshots" / ("c" * 40)
        (self.repo / "snapshots" / self.stray).rename(new)
        code, body = self.act({"preview": preview})
        self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
        self.assertTrue((new / "w.safetensors").is_file())

    def test_an_unreadable_unit_may_protect_a_revision(self):
        from unittest import mock
        self.unit.write_text(f"ExecStart=/bin/model --revision {self.stray}\n")
        real = Path.read_text
        def read(path, *args, **kwargs):
            if path == self.unit:
                raise PermissionError("unit unavailable")
            return real(path, *args, **kwargs)
        with mock.patch.object(Path, "read_text", read):
            reg = self.cp.registry_snapshot(max_age=0.0)
            code, body = self.act()
        self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
        self.assertTrue((self.repo / "snapshots" / self.stray / "w.safetensors").is_file())
        self.assertTrue(reg["cache_scan_incomplete"])
        self.assertIsNone(reg["cache_scan_missed"])
        self.assertTrue(reg["unit_scan_incomplete"])
        self.assertTrue(any("lane configuration" in row for row in body["lines"]))
        self.assertIsNone(self.cp.REGISTRY_CACHE["data"])

    def test_a_clock_change_cannot_reuse_old_unit_data_for_confirmation(self):
        old = self.cp.registry_snapshot(max_age=0.0)
        self.unit.write_text(f"ExecStart=/bin/model --revision {self.stray}\n")
        self.cp.REGISTRY_CACHE["ts"] += 600
        code, body = self.act({"preview": old["stray_preview"]})
        self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
        self.assertTrue((self.repo / "snapshots" / self.stray / "w.safetensors").is_file())

    def test_group_counts_a_blob_shared_only_by_the_offered_revisions_once(self):
        second = "c" * 40
        snaps = self.repo / "snapshots"
        (snaps / second).mkdir()
        (snaps / second / "w").symlink_to("../../blobs/bbbb-w.safetensors")
        view = self.cp.registry_snapshot(max_age=0.0)
        rows = next(m for m in view["models"] if m["repo_id"] == DSPARK)["revisions"]
        offered = [r["delete"]["bytes"] for r in rows if r.get("delete") and "bytes" in r["delete"]]
        code, result = self.act({"preview": view["stray_preview"]})
        self.assertEqual((code, result["result"]["deleted"]), (202, 2), result)
        self.assertEqual(sum(offered), 20)
        self.assertEqual(result["result"]["bytes"], 20)
        self.assertFalse((self.repo / "blobs" / "bbbb-w.safetensors").exists())
        self.assertTrue((snaps / self.pinned / "config.json").is_file())

    def test_group_defers_another_name_of_an_inode_until_its_link_count_is_current(self):
        other = "c" * 40
        snap = self.repo / "snapshots" / other
        snap.mkdir()
        original = self.repo / "blobs" / "bbbb-w.safetensors"
        (self.repo / "blobs" / "cccc-w").hardlink_to(original)
        (snap / "w").symlink_to("../../blobs/cccc-w")
        view = self.cp.registry_snapshot(max_age=0.0)
        rows = next(m for m in view["models"] if m["repo_id"] == DSPARK)["revisions"]
        offered = [r["delete"]["bytes"] for r in rows if "bytes" in r.get("delete", {})]
        self.assertEqual(offered, [0])
        later = next(r["delete"] for r in rows if r["rev"] == other)
        self.assertIn("hard link", later["refused"])
        self.assertNotIn("hardlinks", json.dumps(view))
        code, result = self.act({"preview": view["stray_preview"]})
        self.assertEqual((code, result["result"]["deleted"]), (202, 1), result)
        self.assertEqual(result["result"]["bytes"], 0)
        self.assertFalse(original.exists())
        self.assertEqual((snap / "w").read_bytes(), b"y" * 20)
        code, result = self.act()
        self.assertEqual((code, result["result"]["deleted"]), (202, 1), result)
        self.assertEqual(result["result"]["bytes"], 20)
        self.assertFalse(snap.exists())

    def test_group_defers_a_snapshot_file_hardlinked_to_an_earlier_blob(self):
        snap = self.repo / "snapshots" / ("c" * 40)
        snap.mkdir()
        (snap / "extra").hardlink_to(self.repo / "blobs" / "bbbb-w.safetensors")
        # A separate revision is still safe to include in this batch.
        independent = self.repo / "snapshots" / ("d" * 40)
        independent.mkdir()
        (independent / "extra").write_bytes(b"other")
        view = self.cp.registry_snapshot(max_age=0.0)
        rows = next(m for m in view["models"] if m["repo_id"] == DSPARK)["revisions"]
        self.assertIn("hard link", next(r for r in rows if r["rev"] == snap.name)["delete"]["refused"])
        code, result = self.act({"preview": view["stray_preview"]})
        self.assertEqual((code, result["result"]["deleted"]), (202, 2), result)
        self.assertEqual(result["result"]["bytes"], 5)
        self.assertTrue((snap / "extra").is_file())
        self.assertFalse(independent.exists())

    def test_group_keeps_a_shared_blob_needed_by_a_ref(self):
        snaps = self.repo / "snapshots"
        for revision in ["c" * 40, "d" * 40]:
            (snaps / revision).mkdir()
            (snaps / revision / "w").symlink_to("../../blobs/bbbb-w.safetensors")
        (self.repo / "refs").mkdir(exist_ok=True)
        (self.repo / "refs" / "custom").write_text("d" * 40)
        code, result = self.act()
        self.assertEqual((code, result["result"]["deleted"]), (202, 2), result)
        self.assertEqual(result["result"]["bytes"], 0)
        self.assertEqual((snaps / ("d" * 40) / "w").stat().st_size, 20)

    def test_an_unreadable_video_unit_cannot_select_the_default_partition(self):
        from unittest import mock
        pin = self.cp.TARGET_PIN["video"]
        repo = self.cp.rg.PIN_MODELS[pin]
        rev = self.cp.read_pins()["pins"][pin]
        part = self.hub / ("models--" + repo.replace("/", "--")) / "snapshots" / rev / "FL2VA"
        part.mkdir(parents=True)
        (part / "model.safetensors").write_bytes(b"fl2va")
        unit = self.tmp / "test-video.service"
        unit.write_text("ExecStart=/bin/model --model-variant ref2va\n")
        self.addCleanup(unit.unlink, missing_ok=True)
        real = Path.read_text

        def denied(path, *args, **kwargs):
            if path == unit:
                raise PermissionError("test")
            return real(path, *args, **kwargs)

        def state():
            data = self.cp.registry_snapshot(max_age=0.0)
            return next(t["state"] for t in data["targets"] if t["target"] == "video"), data["unit_scan_incomplete"]

        with mock.patch.object(self.cp, "VIDEO_UNIT_PATH", unit):
            self.assertEqual(state(), ("incomplete", False))
            with mock.patch.object(Path, "read_text", denied):
                self.assertEqual(state(), ("unknown", True))
            unit.unlink()
            self.assertEqual(state(), ("complete", False))

    def test_a_fresh_keep_file_updates_a_cached_list(self):
        keep = self.cp.CONFIG_DIR / "library-keep"
        self.assertFalse(keep.exists())
        def deletable():
            reg = self.cp.registry_snapshot()
            m = next(m for m in reg["models"] if m["repo_id"] == DSPARK)
            return next(r for r in m["revisions"] if r["rev"] == self.stray)["delete"]
        self.cp.registry_snapshot(max_age=0.0)
        self.assertEqual(deletable().get("bytes"), 20)
        try:
            keep.write_text(DSPARK + " # shared\n")
            self.assertIn("refused", deletable())
            keep.write_bytes(b"\xff")
            self.assertIn("UTF-8", deletable()["refused"])
            keep.unlink()
            keep.symlink_to(self.tmp / "missing")
            self.assertIn("refused", deletable())
        finally:
            keep.unlink(missing_ok=True)
        self.assertEqual(deletable().get("bytes"), 20)

    def test_change_in_revision_size_between_checks_requires_a_new_scan(self):
        from unittest import mock
        plan = self.cp.rg.deletion_plan
        checked = []
        owned = self.repo / "blobs" / "bbbb-w.safetensors"

        def change(repo, rev):
            if rev == self.stray:
                checked.append(rev)
                if len(checked) == 2:
                    owned.write_bytes(b"new contents")
            return plan(repo, rev)

        params = {"preview": self.cp.registry_snapshot(max_age=0.0)["stray_preview"]}
        with mock.patch.object(self.cp.rg, "deletion_plan", change):
            code, body = self.act(params)
        self.assertEqual(code, 202)
        self.assertEqual(len(checked), 2)
        self.assertEqual(body["result"].get("deleted"), 0)
        self.assertTrue(any("changed" in line for line in body["lines"]))
        self.assertEqual(owned.read_bytes(), b"new contents")

    def test_a_blocked_unlink_invalidates_the_view_and_preserves_a_retry(self):
        from unittest import mock
        owned = self.repo / "blobs" / "bbbb-w.safetensors"
        real = os.unlink

        def denied(path, *args, **kw):
            if str(path) == str(owned):
                raise PermissionError("test only")
            return real(path, *args, **kw)

        with mock.patch.object(os, "unlink", denied):
            code, body = self.act()
        self.assertEqual(code, 202)
        self.assertNotEqual(body["status"], "done")
        self.assertIsNone(self.cp.REGISTRY_CACHE["data"])
        self.assertFalse(body["result"]["ok"])
        self.assertEqual(body["result"]["deleted"], 0)
        self.assertTrue(any("could not finish" in line for line in body["lines"]))
        self.assertTrue(owned.exists())
        self.assertEqual(self.act()[1]["result"]["deleted"], 1)
        self.assertTrue((self.repo / "snapshots" / self.pinned / "config.json").is_file())

    def _after_plan(self, change):
        from unittest import mock
        params = {"preview": self.cp.registry_snapshot(max_age=0.0)["stray_preview"]}
        plan, seen = self.cp.rg.deletion_plan, []

        def recheck(repo, rev):
            result = plan(repo, rev)
            if rev == self.stray:
                seen.append(rev)
                if len(seen) == 2:
                    change()
            return result

        with mock.patch.object(self.cp.rg, "deletion_plan", recheck):
            code, job = self.act(params)
        self.assertEqual(len(seen), 2)
        self.assertEqual(code, 202)
        self.assertEqual(job["result"]["deleted"], 0, job)
        self.assertEqual((self.repo / "snapshots" / self.stray / "w.safetensors").read_bytes(), b"y" * 20)
        return " ".join(job["lines"])

    def test_editing_a_launcher_during_the_job_scan_withdraws_its_revision(self):
        from unittest import mock
        params = {"preview": self.cp.registry_snapshot(max_age=0.0)["stray_preview"]}
        scan = self.cp.rg.scan_hf_cache

        def edit(*args, **kwargs):
            result = scan(*args, **kwargs)
            self.unit.write_text(f"ExecStart=/bin/model --revision {self.stray}\n")
            return result

        with mock.patch.object(self.cp.rg, "scan_hf_cache", edit):
            code, job = self.act(params)
        self.assertEqual(code, 202)
        self.assertEqual(job["result"]["deleted"], 0, job)
        self.assertTrue((self.repo / "snapshots" / self.stray / "w.safetensors").is_file())
        self.assertTrue(any("changed" in line for line in job["lines"]))

    def test_recheck_units_after_the_last_file_plan(self):
        lines = self._after_plan(lambda: self.unit.write_text(f"ExecStart=/bin/model --revision {self.stray}\n"))
        self.assertIn("lane", lines)

    def test_a_late_partial_unit_write_cannot_drop_protection(self):
        lines = self._after_plan(lambda: self.unit.write_bytes(b"ExecStart=\xff"))
        self.assertIn("lane", lines)

    def test_library_keep_added_during_file_planning_also_protects_the_revision(self):
        path = self.cp.CONFIG_DIR / "library-keep"
        self.addCleanup(path.unlink, missing_ok=True)
        lines = self._after_plan(lambda: path.write_text(f"{DSPARK} # kept locally\n"))
        self.assertIn("library-keep", lines)

    def test_a_pin_that_changes_while_planning_a_row_keeps_it(self):
        from unittest import mock
        normal = self.cp.read_pins
        late = []

        def changed(*args, **kwargs):
            result = normal(*args, **kwargs)
            if late:
                result["pins"]["DRAFT_REV"] = self.stray
            return result

        with mock.patch.object(self.cp, "read_pins", changed):
            lines = self._after_plan(lambda: late.append(True))
        self.assertIn("pins changed", lines)

    def test_a_lane_change_between_rows_is_seen_on_the_next_revision(self):
        from unittest import mock
        snap = self.repo / "snapshots" / ("d" * 40)
        snap.mkdir()
        (snap / "extra").write_bytes(b"second")
        original = self.cp.audit

        def edit(event):
            original(event)
            if event.get("kind") == "revision_deleted":
                self.unit.write_text(f"ExecStart=/bin/model --revision {snap.name}\n")

        with mock.patch.object(self.cp, "audit", edit):
            code, job = self.act()
        self.assertEqual((code, job["result"]["deleted"]), (202, 1), job)
        self.assertEqual(job["result"]["bytes"], 20)
        self.assertTrue(any("lane configuration" in line for line in job["lines"]))
        self.assertEqual((snap / "extra").read_bytes(), b"second")

    def _after_protection_read(self, change):
        from unittest import mock
        params = {"preview": self.cp.registry_snapshot(max_age=0.0)["stray_preview"]}
        original = self.cp.kept_for
        seen = []

        def observe(names, *args, **kwargs):
            result = original(names, *args, **kwargs)
            # The job reads the current keep file. The inventory passes
            # its already loaded keep list instead.
            if names == [DSPARK] and not args and not kwargs:
                seen.append(names)
                if len(seen) == 1:
                    change()
            return result

        with mock.patch.object(self.cp, "kept_for", observe):
            code, job = self.act(params)
        self.assertTrue(seen, job)
        self.assertEqual(code, 202)
        self.assertEqual(job["result"]["deleted"], 0, job)
        self.assertEqual(job["result"]["bytes"], 0)
        return self.repo / "snapshots" / self.stray / "w.safetensors"

    def test_ref_added_while_rechecking_protections_keeps_the_snapshot(self):
        def new_ref():
            (self.repo / "refs").mkdir()
            (self.repo / "refs" / "main").write_text(self.stray)

        file = self._after_protection_read(new_ref)
        self.assertEqual(file.read_bytes(), b"y" * 20)

    def test_blob_replaced_while_rechecking_protections_is_not_unlinked(self):
        def replace():
            blob = self.repo / "blobs" / "bbbb-w.safetensors"
            new = blob.with_suffix(".incoming")
            new.write_bytes(b"z" * 20)
            new.replace(blob)

        file = self._after_protection_read(replace)
        self.assertEqual(file.read_bytes(), b"z" * 20)

    def test_video_unit_missing_then_unreadable_never_confirms_default_partition(self):
        from unittest import mock
        pin = self.cp.TARGET_PIN["video"]
        repo = self.cp.rg.PIN_MODELS[pin]
        rev = self.cp.read_pins()["pins"][pin]
        part = self.hub / ("models--" + repo.replace("/", "--")) / "snapshots" / rev / "FL2VA"
        part.mkdir(parents=True)
        (part / "model.safetensors").write_bytes(b"fl2va")
        unit = self.tmp / "video-appearing.service"
        real = Path.read_text
        reads = []

        def changing(path, *args, **kwargs):
            if path == unit:
                reads.append(path)
                if len(reads) > 1:
                    raise PermissionError("could not read new unit")
            return real(path, *args, **kwargs)

        with (mock.patch.object(self.cp, "VIDEO_UNIT_PATH", unit),
              mock.patch.object(Path, "read_text", changing)):
            data = self.cp.registry_snapshot(max_age=0.0)
        self.assertGreaterEqual(len(reads), 2)
        self.assertTrue(data["unit_scan_incomplete"])
        self.assertEqual(next(t["state"] for t in data["targets"] if t["target"] == "video"), "unknown")

    def test_a_partial_second_scan_keeps_the_whole_revision(self):
        # The preview succeeded. A sibling snapshot becomes unreadable
        # when the job checks again, before it unlinks any files.
        from unittest import mock
        calls = []
        plan = self.cp.rg.deletion_plan
        scan = os.scandir
        pinned = self.repo / "snapshots" / self.pinned

        def partial(path):
            if str(path) == str(pinned):
                raise PermissionError("test only")
            return scan(path)

        def recheck(repo, rev):
            if rev == self.stray:
                calls.append(rev)
                if len(calls) > 1:
                    with mock.patch.object(os, "scandir", partial):
                        return plan(repo, rev)
            return plan(repo, rev)

        params = {"preview": self.cp.registry_snapshot(max_age=0.0)["stray_preview"]}
        with mock.patch.object(self.cp.rg, "deletion_plan", recheck):
            code, body = self.act(params)
        self.assertEqual(code, 202, body)
        self.assertEqual(body["status"], "done", body)
        self.assertEqual(len(calls), 2)
        self.assertEqual(body["result"].get("deleted"), 0)
        self.assertEqual(body["result"].get("bytes"), 0)
        self.assertTrue(any(line.startswith(f"kept {DSPARK} {self.stray[:10]}:") for line in body["lines"]))
        self.assertNotIn("no stray revision to delete", body["lines"])
        self.assertTrue((self.repo / "snapshots" / self.stray / "w.safetensors").is_file())
        self.assertEqual((pinned / "config.json").read_bytes(), b"same")

    def test_a_stray_revision_goes_with_only_its_own_blobs(self):
        code, body = self.act()
        self.assertEqual(code, 202, body)
        self.assertEqual(body["status"], "done", body)
        self.assertEqual((body["result"].get("deleted"), body["result"].get("bytes")), (1, 20), body)
        self.assertFalse((self.repo / "snapshots" / self.stray).exists())
        self.assertEqual((self.repo / "snapshots" / self.pinned / "w.safetensors").read_bytes(), b"x" * 10)
        self.assertEqual((self.repo / "snapshots" / self.pinned / "config.json").read_bytes(), b"same")
        self.assertEqual(sorted(b.name for b in (self.repo / "blobs").iterdir()),
                         sorted(["config.json", f"{self.pinned[:4]}-w.safetensors"]))

    def test_a_scan_that_misses_a_pin_deletes_nothing(self):
        # a checkout rewriting the file that pins this repository: read empty, its pin is not found and the pinned
        # revision reads stray. The scan deletes nothing, pinned or not, and says why (third review of v1.49.0: the
        # job deleted what such a scan called stray)
        pin_file = next(f for f in self.cp.rg.PIN_FILES
                        if "DRAFT_REV" in self.cp.rg.parse_pins((REPO / where(f)).read_text()))
        half = self.tmp / "half-repo"
        shutil.rmtree(half, ignore_errors=True)
        mirror(half, blank=[pin_file])
        real = self.cp.REPO_DIR
        self.cp.REPO_DIR = half
        self.addCleanup(setattr, self.cp, "REPO_DIR", real)
        cockpit_time(self.cp, self, sleep=lambda s: None)
        # the scan says what it missed, and calls neither revision stray
        reg = self.cp.registry_snapshot(max_age=0.0)
        self.assertIn("DRAFT_REV not found", reg["partial"])
        mine = next(m for m in reg["models"] if m["repo_id"] == "RadixArk/Qwen3.8-27B-DSpark")
        self.assertEqual({r["rev"]: r["status"] for r in mine["revisions"]},
                         {self.pinned: "unknown", self.stray: "unknown"})
        code, body = self.act()
        self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
        self.assertTrue((self.repo / "snapshots" / self.pinned / "w.safetensors").exists())
        self.assertTrue((self.repo / "snapshots" / self.stray).is_dir())
        self.assertTrue(any("kept" in ln and "could not read its pins (DRAFT_REV not found" in ln for ln in body["lines"]),
                        body["lines"])
        self.assertIn("nothing was deleted", body["lines"][-1], "not \"the disk is clean\"")
        self.assertNotIn("no stray revision to delete", body["lines"])
        # read whole again, the stray goes and the pinned stays
        self.cp.REPO_DIR = real
        code, body = self.act()
        self.assertEqual(body["result"].get("deleted"), 1, body)
        self.assertTrue((self.repo / "snapshots" / self.pinned / "w.safetensors").exists())

    def test_a_scan_that_missed_anything_deletes_nothing_and_says_the_rest_as_read(self):
        # a pin of another repository not read: this one's revisions are still told pinned and stray, but nothing is
        # deleted (sixth review: a file not read is a checkout in progress, and what it did read may mix two releases)
        half = self.tmp / "half-repo-2"
        shutil.rmtree(half, ignore_errors=True)
        mirror(half, blank=["lanes/install-video.sh"])
        real = self.cp.REPO_DIR
        self.cp.REPO_DIR = half
        self.addCleanup(setattr, self.cp, "REPO_DIR", real)
        cockpit_time(self.cp, self, sleep=lambda s: None)
        reg = self.cp.registry_snapshot(max_age=0.0)
        mine = next(m for m in reg["models"] if m["repo_id"] == "RadixArk/Qwen3.8-27B-DSpark")
        self.assertEqual({r["rev"]: r["status"] for r in mine["revisions"]}, {self.pinned: "pinned", self.stray: "stray"})
        code, body = self.act()
        self.assertEqual(body["result"].get("deleted"), 0, body)
        self.assertTrue((self.repo / "snapshots" / self.stray).is_dir())
        self.assertTrue(any("kept" in ln and "nothing is deleted until a scan reads the clone whole" in ln
                            for ln in body["lines"]), body["lines"])
        self.assertIn("nothing was deleted", body["lines"][-1])

    def test_what_a_ref_or_a_unit_names_is_kept_and_said(self):
        (self.repo / "refs").mkdir()
        (self.repo / "refs" / "main").write_text(self.stray)
        code, body = self.act()
        self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
        self.assertTrue(any("kept" in ln and "refs/main" in ln for ln in body["lines"]), body["lines"])
        (self.repo / "refs" / "main").unlink()
        # a custom target serves a revision no pin names: --revision in its unit
        self.unit.write_text(f"ExecStart=/usr/bin/docker run --rm img --revision {self.stray}\n")
        code, body = self.act()
        self.assertEqual(body["result"].get("deleted"), 0, body)
        self.assertTrue(any("kept" in ln and "unit" in ln for ln in body["lines"]), body["lines"])
        self.assertTrue((self.repo / "snapshots" / self.stray).is_dir())

    def test_what_the_client_sends_changes_nothing(self):
        # Only the preview is accepted. A name or path sent with it is ignored.
        code, body = self.act({"revision": f"{self.cache}|{DSPARK}|{self.pinned}", "path": str(self.repo)})
        self.assertEqual(code, 202, body)
        self.assertEqual(body["result"].get("deleted"), 1, body)
        self.assertTrue((self.repo / "snapshots" / self.pinned).is_dir())

    def test_nothing_stray_is_a_job_that_says_so(self):
        shutil.rmtree(self.repo / "snapshots" / self.stray)
        code, body = self.act()
        self.assertEqual((code, body["result"].get("deleted")), (202, 0), body)
        self.assertIn("no stray revision to delete", body["lines"][-1])

    def test_the_scan_says_what_a_delete_frees_or_why_it_is_kept(self):
        def stray():
            reg = self.cp.registry_snapshot(max_age=0.0)
            m = next(m for m in reg["models"] if m["repo_id"] == DSPARK)
            return {r["rev"]: r for r in m["revisions"]}
        revs = stray()
        self.assertEqual(revs[self.stray]["delete"]["bytes"], 20)
        self.assertRegex(revs[self.stray]["delete"]["fingerprint"], "^[0-9a-f]{64}$")
        self.assertNotIn("delete", revs[self.pinned])          # a pinned revision is never offered
        (self.repo / "refs").mkdir()
        (self.repo / "refs" / "main").write_text(self.stray)
        self.assertIn("refs/main", stray()[self.stray]["delete"]["refused"])
        (self.repo / "refs" / "main").unlink()
        self.unit.write_text(f"ExecStart=/usr/bin/docker run --rm img --revision {self.stray}\n")
        self.assertIn("unit", stray()[self.stray]["delete"]["refused"])


if __name__ == "__main__":
    unittest.main()

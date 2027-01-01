"""Live preparation: per-file seals, separate versions, runtime check, strict JSON CLI.
No network, packages, GPU or native build required."""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

LIVE = str(Path(__file__).resolve().parents[2] / "servers" / "live")
if LIVE not in sys.path:
    sys.path.insert(0, LIVE)
import assets as A
import install as I

DATA = b"alzeo-live" * 100
BAD = DATA.upper()


def pin(b, path="models/a.bin"):
    return {
        "id": path,
        "license": "MIT",
        "path": path,
        "url": "u",
        "size": len(b),
        "sha256": hashlib.sha256(b).hexdigest(),
    }


def writer(payload, fail=False):
    def fetch(url, dest, size):
        Path(dest).write_bytes(payload)
        if fail:
            raise A.PreparationError("interruption")

    return fetch


def touch(path, data):
    """Rewrite with a distinct mtime, whatever the timestamp granularity."""
    path.write_bytes(data)
    os.utime(path, ns=(1, 1))


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.root = self.tmp / "root"

    def seals(self):
        return json.loads((self.root / A.SEALS).read_text())


class Sealing(Base):
    def test_finished_files_survive_a_cut(self):
        a, b = pin(DATA, "models/a.bin"), pin(BAD, "models/b.bin")
        seals = A.Seals(self.root)
        self.assertEqual(A.acquire(self.root, a, fetch=writer(DATA), seal=seals), "downloaded")
        with self.assertRaises(A.PreparationError):
            A.acquire(self.root, b, fetch=writer(BAD[:9], True), seal=seals)
        later = A.Seals(self.root)  # what the next status reads from disk
        self.assertEqual((later.ok(a), later.ok(b)), (True, False))
        self.assertEqual(set(self.seals()), {a["path"]})
        self.assertEqual(list(self.root.rglob(".*")), [])

    def test_corrupt_file_never_available(self):
        a = pin(DATA)
        A.acquire(self.root, a, fetch=writer(DATA), seal=A.Seals(self.root))
        touch(self.root / a["path"], BAD)
        for full in (False, True):
            self.assertFalse(A.Seals(self.root).ok(a, full=full))
        with self.assertRaises(A.PreparationError):
            A.acquire(self.root, a, fetch=writer(BAD), seal=A.Seals(self.root))
        self.assertEqual(self.seals(), {})  # revoked before the download
        self.assertEqual(
            A.acquire(self.root, a, fetch=writer(DATA), seal=A.Seals(self.root)),
            "downloaded",
        )
        self.assertTrue(A.Seals(self.root).ok(a))

    def test_seal_bound_to_pin_and_not_rewritten(self):
        a = pin(DATA)
        A.acquire(self.root, a, fetch=writer(DATA), seal=A.Seals(self.root))
        inode = (self.root / A.SEALS).stat().st_ino
        self.assertEqual(
            A.acquire(self.root, a, fetch=writer(b"", True), seal=A.Seals(self.root)),
            "present",
        )
        self.assertEqual((self.root / A.SEALS).stat().st_ino, inode)
        self.assertFalse(A.Seals(self.root).ok(dict(a, sha256="0" * 64)))

    def test_settle_after_rename(self):
        s, f, g = pin(DATA), self.tmp / "f", self.tmp / "g"
        f.write_bytes(DATA)
        fp = A.verified(f, s)
        os.replace(f, g)
        self.assertEqual(A.settle(g, s, fp)[:4], fp[:4])
        touch(g, BAD)
        self.assertIsNone(A.settle(g, s, fp))

    def test_sweep_scratch_only(self):
        (self.root / "models").mkdir(parents=True)
        name = "." + "ab" * 12
        junk = [self.root / (name + ".part"), self.root / "models" / (name + ".gz")]
        keep = [self.root / ".config", self.root / "models/a.part", self.root / A.SEALS]
        for p in junk + keep:
            p.write_bytes(b"x")
        A.sweep(self.root)
        A.sweep(self.tmp / "absent")
        self.assertEqual([p.exists() for p in junk + keep], [False, False, True, True, True])


class Versions(Base):
    def edited(self, change):
        doc = json.loads((A.HERE / "assets.json").read_text())
        change(doc)
        return doc

    def ids(self, doc):
        with mock.patch.object(I, "manifest", return_value=doc):
            return A.content_id(doc["models"]), I.runtime_id(False), I.runtime_id(True)

    def test_wheels_single_source(self):
        self.assertFalse(hasattr(I, "WHEELS"))
        self.assertEqual(set(A.manifest()["wheels"]), set(I.MODULES))
        for change in (
            lambda d: d.pop("wheels"),
            lambda d: d["wheels"].pop("acceleration"),
            lambda d: d["wheels"].update(runtime=0),
            lambda d: d["wheels"].update(synthesis="1"),
            lambda d: d["build"][0].update(path=A.SEALS),
        ):
            (self.tmp / "assets.json").write_text(json.dumps(self.edited(change)))
            with self.subTest(), mock.patch.object(A, "HERE", self.tmp):
                self.assertRaises(A.PreparationError, A.manifest)

    def test_pack_and_runtime_versions_are_separate(self):
        base = self.ids(A.manifest())
        self.assertEqual(I.PACK, "pack-" + base[0][:16])
        self.assertTrue(base[1].startswith("cpu-") and base[2].startswith("cuda-"))

        def new_sha(section):
            return lambda d: d[section][-1].update(sha256="0" * 64)

        model = self.ids(self.edited(new_sha("models")))
        self.assertNotEqual(model[0], base[0])
        self.assertEqual(model[1:], base[1:])  # a new model never rebuilds natives
        build = self.ids(self.edited(new_sha("build")))
        self.assertEqual(build[0], base[0])  # a new source never refetches models
        self.assertNotEqual(build[1], base[1])
        self.assertNotEqual(build[2], base[2])

        def labels(d):
            d["models"][0]["url"] = "https://huggingface.co/mirror/x"
            d["build"][0].update(id="renamed", license="MIT")
            d["wheels"]["runtime"] += 1

        self.assertEqual(self.ids(self.edited(labels)), base)


class Runtime(Base):
    def setUp(self):
        super().setUp()
        self.home, self.bin = self.tmp / "home", self.tmp / "usr/bin"
        self.bin.mkdir(parents=True)
        self.install_python("python3.12", b"3.12.3")
        (self.bin / "python3").symlink_to("python3.12")  # like /usr/bin/python3
        self.release = self.home / "cpu-test-0123"
        for env in ("env", "tts"):
            (self.release / env / "bin").mkdir(parents=True)
            (self.release / env / "pyvenv.cfg").write_text("version = 3.12.3\n")
            (self.release / env / "bin/python").symlink_to(self.bin / "python3")
        native = self.release / "native"
        native.mkdir()
        for lib in ("tiny.so", "verify.so", "libllama.so.1"):
            (native / lib).write_bytes(lib.encode())
        (native / "libllama.so").symlink_to("libllama.so.1")
        patcher = mock.patch.multiple(I, runtime_id=mock.DEFAULT, probe=mock.DEFAULT)
        patcher.start()["runtime_id"].return_value = "cpu-test"
        self.addCleanup(patcher.stop)
        I.seal(self.home, self.release, False)

    def install_python(self, name, data):
        """New inode at the same path, as a distribution package update does."""
        new = self.bin / ".new"
        new.write_bytes(data)
        new.chmod(0o755)
        os.replace(new, self.bin / name)

    def valid(self):
        return I.runtime(self.home, False) == self.release

    def test_sealed_layout(self):
        state = json.loads((self.home / "cpu-test.json").read_text())
        self.assertEqual(set(state["links"]), set(I.INTERPRETERS))
        self.assertLessEqual(
            {*I.SEALED, "native/libllama.so.1", "native/libllama.so"},
            set(state["files"]),
        )
        self.assertTrue(self.valid())

    def test_python_patch_update_keeps_runtime(self):
        self.install_python("python3.12", b"3.12.4")
        self.assertTrue(self.valid())

    def test_native_libraries_recheck_changed_metadata_against_the_seal(self):
        lib = self.release / "native/verify.so"
        touch(lib, lib.read_bytes())
        self.assertTrue(self.valid())
        touch(lib, lib.read_bytes()[::-1])
        self.assertFalse(self.valid())

    def test_legacy_seals_still_need_the_exact_stat(self):
        path = self.home / "cpu-test.json"
        state = json.loads(path.read_text())
        state.pop("digests", None)
        path.write_text(json.dumps(state))
        self.assertTrue(self.valid())
        lib = self.release / "native/verify.so"
        touch(lib, lib.read_bytes())
        self.assertFalse(self.valid())

    def test_cuda_runtime_needs_the_library_but_not_the_compiler(self):
        runtime = self.release
        lib = self.bin / "libcudart.so.13"
        client = {"ready": True, "download": 0, "required": 0}
        doc = {"models": [], "build": [], "wheels": dict.fromkeys(I.MODULES, 10)}
        with (
            mock.patch.multiple(
                I,
                CUDA_LIB=self.bin,
                manifest=lambda: doc,
                platform_status=lambda: (["cmake", "ninja-build"], False),
                runtime=lambda h, gpu: runtime if gpu else None,
            ),
            mock.patch.object(I.live_client, "plan", return_value=client),
        ):
            self.assertFalse(I.inspect(self.home, self.tmp)["ready"])
            lib.write_bytes(b"cuda")
            info = I.inspect(self.home, self.tmp)
            self.assertTrue(info["ready"])
            self.assertTrue(info["gpu"])
            self.assertEqual(info["missing"], [])
            self.assertEqual(info["download"], 0)

    def test_other_minor_or_missing_python_invalidates(self):
        self.install_python("python3.13", b"3.13.0")
        (self.bin / "python3").unlink()
        (self.bin / "python3").symlink_to("python3.13")
        self.assertFalse(self.valid())
        self.assertRaises(A.PreparationError, I.seal, self.home, self.release, False)
        (self.bin / "python3").unlink()
        (self.bin / "python3").symlink_to("python3.12")
        self.assertTrue(self.valid())
        (self.bin / "python3.12").unlink()
        self.assertFalse(self.valid())


class Packaging(Base):
    def test_speech_link_is_verified_again_after_change_or_removal(self):
        src = self.tmp / "speech"
        src.mkdir()
        old = src / "model"
        old.write_bytes(DATA)
        spec = dict(pin(DATA), reuse=old.name)
        path = self.root / spec["path"]
        no_network = mock.Mock(side_effect=AssertionError)
        for _ in range(2):
            self.assertEqual(
                A.acquire(self.root, spec, src, no_network, seal=A.Seals(self.root)), "reused"
            )
            self.assertTrue(path.is_symlink() and path.samefile(old))
        no_network.assert_not_called()
        touch(old, BAD)
        self.assertFalse(A.Seals(self.root).ok(spec))
        old.unlink()
        self.assertFalse(A.Seals(self.root).ok(spec))
        self.assertEqual(
            A.acquire(self.root, spec, src, writer(DATA), seal=A.Seals(self.root)), "downloaded"
        )
        self.assertFalse(path.is_symlink() or old.exists())
        self.assertTrue(A.Seals(self.root).ok(spec, full=True))

    def test_validate_the_archive_and_the_inflated_file_before_replacement(self):
        import gzip

        spec = pin(DATA)
        packed = gzip.compress(DATA, mtime=0)
        dest = self.root / spec["path"]
        dest.parent.mkdir(parents=True)
        dest.write_bytes(BAD)
        cases = [(packed, packed[::-1])]
        for content in (DATA + b"!", DATA[:-1], DATA[::-1]):
            wrong = gzip.compress(content, mtime=0)
            cases.append((wrong, wrong))
        for raw, wire in cases:
            spec["compressed"] = pin(raw)
            with self.assertRaises(A.PreparationError):
                A.acquire(self.root, spec, fetch=writer(wire), seal=A.Seals(self.root))
            self.assertEqual(dest.read_bytes(), BAD)
            self.assertFalse(A.Seals(self.root).ok(spec))
            self.assertFalse(list(A.scratch(self.root)))
        spec["compressed"] = pin(packed)
        self.assertEqual(
            A.acquire(self.root, spec, fetch=writer(packed), seal=A.Seals(self.root)), "downloaded"
        )
        self.assertTrue(A.Seals(self.root).ok(spec, full=True))
        self.assertFalse(list(A.scratch(self.root)))


class Status(Base):
    def test_a_file_an_older_pack_holds_is_no_download_and_no_space(self):
        # the update of v1.79.0 changed the pack's name: a box short of space was refused though it needed none
        home, speech = self.tmp / "home", self.tmp / "speech"
        a = pin(DATA, "models/a.bin")
        doc = {"models": [a], "build": [], "wheels": {"runtime": 10, "synthesis": 20, "acceleration": 900}}
        client = {"ready": True, "download": 0, "required": 0}
        old = home / "pack-0ld"
        (old / "models").mkdir(parents=True)
        (old / "models/a.bin").write_bytes(DATA)
        with (
            mock.patch.multiple(I, manifest=lambda: doc, platform_status=lambda: ([], False), runtime=lambda h, g: None),
            mock.patch.object(I.live_client, "plan", return_value=client),
        ):
            info = I.inspect(home, speech)
            (old / "models/a.bin").unlink()
            without = I.inspect(home, speech)
        (row,) = info["models"]
        self.assertEqual((row["download"], row["reuse"]), (0, len(DATA)))
        self.assertEqual(without["required"] - info["required"], len(DATA))  # no space asked for a linked file

    def test_status_after_a_cut_and_indexed_inputs(self):
        home, speech = self.tmp / "home", self.tmp / "speech"
        code = b"pub fn f() {}"
        a, b = pin(DATA, "models/a.bin"), pin(BAD, "models/b.bin")
        src = pin(code, "tinyasr/src/lib.rs")
        doc = {
            "models": [a, b],
            "build": [src],
            "wheels": {"runtime": 10, "synthesis": 20, "acceleration": 900},
        }
        client = {"ready": True, "download": 0, "required": 0}
        pack, inputs = home / I.PACK, home / "inputs"
        with (
            mock.patch.multiple(
                I,
                manifest=lambda: doc,
                platform_status=lambda: ([], False),
                runtime=lambda h, g: None,
            ),
            mock.patch.object(I.live_client, "plan", return_value=client),
        ):
            A.acquire(pack, a, fetch=writer(DATA), seal=A.Seals(pack))
            with self.assertRaises(A.PreparationError):
                A.acquire(pack, b, fetch=writer(BAD[:5], True), seal=A.Seals(pack))
            info = I.inspect(home, speech)
            self.assertFalse(info["ready"])
            self.assertEqual([r["download"] for r in info["models"]], [0, len(BAD)])
            self.assertEqual(info["native"], 30 + len(code))
            src["compressed"] = pin(b"zip")
            compressed = I.inspect(home, speech)
            self.assertEqual(compressed["native"], 30 + 3)
            self.assertEqual(compressed["required"], info["required"] + 3)
            del src["compressed"]
            (inputs / "tinyasr/src").mkdir(parents=True)
            (inputs / src["path"]).write_bytes(code[::-1])  # right size, wrong bytes
            self.assertEqual(I.inspect(home, speech)["native"], 30 + len(code))
            A.acquire(inputs, src, fetch=writer(code), seal=A.Seals(inputs))
            self.assertEqual(I.inspect(home, speech)["native"], 30)
            for full in (False, True):
                info = I.inspect(home, speech, full=full)
                self.assertEqual(info["models"][0]["download"], 0)


NAME = "cpu-" + "a" * 20 + "-" + "b" * 16  # a release name recover() accepts
JUNK = "." + "ab" * 12  # a scratch stem sweep() accepts


def junk(path, size=1 << 16):
    """Synced, so the allocation already shows in st_blocks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        f.write(os.urandom(size))
        f.flush()
        os.fsync(f.fileno())
    return path


def allocated(*paths):
    """Allocated bytes, once per inode."""
    seen = {}
    for p in paths:
        info = os.lstat(p)
        seen[info.st_ino] = info.st_blocks * 512
    return sum(seen.values())


def snapshot(root):
    """Every entry under root, links not followed, with what a change would move."""
    entries = [Path(root)]
    for folder, dirs, files in os.walk(root):
        entries += [Path(folder, n) for n in dirs + files]
    out = {}
    for p in entries:
        s = os.lstat(p)
        out[p] = (s.st_ino, s.st_nlink, s.st_size, s.st_mtime_ns)
    return out


class Leftovers(Base):
    """Status credits exactly what prepare() removes first, and changes nothing itself."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.pack = self.home / I.PACK
        self.release = self.home / NAME
        self.stage = self.home / ("build-" + NAME)
        self.part = junk(self.pack / "models" / (JUNK + ".part"))
        self.gz = junk(self.home / "inputs" / (JUNK + ".gz"))
        self.built = junk(self.stage / "obj" / "llama.o")
        self.staged = junk(self.release / "env" / "lib.so")
        self.gone = [self.part, self.gz, self.built, self.staged]
        (self.home / ".preparing.json").write_text(json.dumps({"release": NAME}))
        self.keep = [
            junk(self.pack / "models" / "a.bin"),  # an asset
            junk(self.pack / "models" / "a.part"),  # a user name
            junk(self.pack / ("." + "AB" * 12 + ".part")),
            junk(self.home / (JUNK + ".part")),  # home itself is never swept
            junk(self.home / "pack-0000000000000000" / (JUNK + ".part")),  # older pack
            junk(self.home / "build-orphan" / "x.o"),  # no marker
        ]

    def clean(self):
        """The cleanup prepare() runs under the lock."""
        with I.lock(self.home):
            I.recover(self.home)
            for name in I.SWEPT:
                A.sweep(self.home / name)

    def names(self, *paths):
        return {str(p) for p in paths}

    def patched(self, room):
        """inspect() inputs: one missing model, a sealed runtime, a ready client."""
        doc = {"models": [pin(DATA)], "build": [], "wheels": dict.fromkeys(I.MODULES, 1)}
        client = {"ready": True, "download": 0, "required": 0}
        stack = contextlib.ExitStack()
        stack.enter_context(
            mock.patch.multiple(
                I,
                manifest=lambda: doc,
                platform_status=lambda: ([], False),
                runtime=lambda home, gpu: home,
                free=lambda path: room(),
            )
        )
        stack.enter_context(mock.patch.object(I.live_client, "plan", return_value=client))
        return stack

    def test_counts_exactly_what_cleanup_removes_and_changes_nothing(self):
        before = snapshot(self.home)
        size, paths = I.leftovers(self.home)
        self.assertEqual(snapshot(self.home), before)
        self.assertFalse((self.home / "prepare.lock").exists())
        self.assertEqual(paths, self.names(*self.gone))
        self.assertEqual(size, allocated(*self.gone))
        self.clean()
        self.assertFalse(any(map(os.path.lexists, paths)))
        self.assertTrue(all(p.exists() for p in self.keep))

    def test_absent_home_stays_absent(self):
        absent = self.tmp / "absent"
        self.assertEqual(I.leftovers(absent), (0, frozenset()))
        self.assertFalse(absent.exists())

    def test_sealed_or_unknown_release_is_never_counted(self):
        state = self.home / (NAME.rsplit("-", 1)[0] + ".json")
        for content in ("{", json.dumps({"release": NAME})):  # unreadable, or committed
            state.write_text(content)
            with self.subTest(state=content):
                self.assertNotIn(str(self.staged), I.leftovers(self.home)[1])
        self.clean()
        self.assertTrue(self.staged.exists())
        self.assertFalse(self.stage.exists())
        (self.home / ".preparing.json").write_text(json.dumps({"release": "build-orphan"}))
        self.assertEqual(I.leftovers(self.home)[1], set())

    def test_hardlinks_count_once_and_only_when_every_link_goes(self):
        user = junk(self.tmp / "user.bin")
        shared = self.stage / "obj" / "copy.bin"
        os.link(user, shared)  # the other link stays outside the set
        twin = self.pack / ("." + "cd" * 12 + ".part")
        os.link(self.built, twin)  # both links go
        size, paths = I.leftovers(self.home)
        self.assertNotIn(str(shared), paths)
        self.assertLessEqual(self.names(self.built, twin), paths)
        self.assertEqual(size, allocated(*self.gone))
        self.clean()
        self.assertEqual(user.stat().st_nlink, 1)
        self.assertFalse(os.path.lexists(twin))

    def test_symlinks_free_nothing_and_targets_stay(self):
        user = junk(self.tmp / "big.bin")
        outside = junk(self.tmp / "outside" / "x.o")
        link = self.pack / ("." + "ef" * 12 + ".part")
        link.symlink_to(user)  # sweep drops the link only
        (self.stage / "to-user").symlink_to(user)  # rmtree drops the link only
        (self.stage / "to-dir").symlink_to(outside.parent, target_is_directory=True)
        size, paths = I.leftovers(self.home)
        self.assertFalse(self.names(link, self.stage / "to-user", outside) & paths)
        self.assertEqual(size, allocated(*self.gone))
        self.clean()
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(user.exists() and outside.exists())

    def test_symlinked_folders_are_neither_walked_nor_removed(self):
        for folder in (self.release, self.pack):
            moved = self.tmp / folder.name
            os.replace(folder, moved)
            folder.symlink_to(moved, target_is_directory=True)
        self.assertEqual(I.leftovers(self.home)[1], self.names(self.gz, self.built))
        self.clean()
        self.assertTrue((self.tmp / NAME / "env" / "lib.so").exists())
        self.assertTrue((self.tmp / I.PACK / "models" / (JUNK + ".part")).exists())

    def test_other_volume_gives_no_credit(self):
        with mock.patch.object(I, "device", return_value=-1):
            self.assertEqual(I.leftovers(self.home), (0, frozenset()))
        self.assertEqual(I.leftovers(self.home)[1], self.names(*self.gone))

    def test_running_preparation_credits_nothing(self):
        with I.lock(self.home):
            self.assertEqual(I.leftovers(self.home), (0, frozenset()))
        real, held = I.doomed, contextlib.ExitStack()
        self.addCleanup(held.close)

        def starts(home):  # a preparation takes the lock while status scans
            held.enter_context(I.lock(home))
            return real(home)

        with mock.patch.object(I, "doomed", starts):
            self.assertEqual(I.leftovers(self.home), (0, frozenset()))
        held.close()
        self.assertEqual(I.leftovers(self.home)[1], self.names(*self.gone))

    def test_files_removed_during_the_scan_are_skipped(self):
        real = I.scratch

        def racing(root):
            for item in real(root):
                item.unlink()
                yield item

        with mock.patch.object(I, "scratch", racing):
            paths = I.leftovers(self.home)[1]
        self.assertEqual(paths, self.names(self.built, self.staged))

    def test_status_credits_the_cleanup_and_prepare_passes_under_lock(self):
        spare = allocated(*self.gone)
        if spare < len(DATA):
            self.skipTest("this filesystem does not report the allocation yet")

        def room():  # nothing free until the leftovers go
            return 0 if any(map(os.path.lexists, self.gone)) else spare

        class Reached(Exception):
            pass

        with self.patched(room), mock.patch.object(I, "workspace", side_effect=Reached):
            info = I.inspect(self.home, self.tmp)
            self.assertEqual((info["free"], info["reclaimable"], info["required"]), (0, spare, 0))
            with self.assertRaises(Reached):  # the real check under the lock passed
                I.prepare(self.home, self.tmp)
        self.assertTrue(all(p.exists() for p in self.keep))

    def test_prepare_never_trusts_the_status_credit(self):
        credit = (1 << 60, frozenset())
        with self.patched(lambda: 0), mock.patch.object(I, "leftovers", return_value=credit):
            self.assertEqual(I.inspect(self.home, self.tmp)["required"], 0)
            with self.assertRaisesRegex(A.PreparationError, "disk space"):
                I.prepare(self.home, self.tmp)

    def test_status_probe_never_fails_a_starting_preparation(self):
        stream = (self.home / "prepare.lock").open("a")
        self.addCleanup(stream.close)
        fcntl.flock(stream, fcntl.LOCK_SH)  # idle() probing at that very moment
        with mock.patch.object(
            I.time, "sleep", side_effect=lambda _: fcntl.flock(stream, fcntl.LOCK_UN)
        ) as sleep:
            with I.lock(self.home):
                pass
        sleep.assert_called_once()
        fcntl.flock(stream, fcntl.LOCK_SH)
        with mock.patch.object(I.time, "sleep"):
            with self.assertRaisesRegex(A.PreparationError, "already running"):
                with I.lock(self.home):
                    pass


class InterruptedBuild(Base):
    def test_interrupted_download_cancels_the_queue_before_releasing_lock(self):
        with tempfile.TemporaryDirectory() as root:
            with mock.patch.object(I.concurrent.futures, "ThreadPoolExecutor") as pool:
                executor = pool.return_value
                executor.map.return_value = iter(["reused", "present"])
                with self.assertRaises(KeyboardInterrupt):
                    I.collect(
                        Path(root),
                        [pin(DATA), pin(BAD)],
                        None,
                        mock.Mock(side_effect=KeyboardInterrupt),
                    )
                executor.shutdown.assert_called_once_with(wait=True, cancel_futures=True)

    def test_only_discard_the_marked_uncommitted_release(self):
        saved = self.tmp / "build-keep"
        saved.mkdir()
        (self.tmp / ".preparing.json").write_text(json.dumps({"release": "build-keep"}))
        I.recover(self.tmp)
        self.assertTrue(saved.exists())
        with self.assertRaises(KeyboardInterrupt):
            with I.workspace(self.tmp, False) as (stage, release):
                release.mkdir()
                (stage / "tmp").write_text("part")
                raise KeyboardInterrupt
        self.assertFalse(stage.exists())
        self.assertFalse(release.exists())
        self.assertFalse((self.tmp / ".preparing.json").exists())
        self.assertTrue(saved.exists())

    def test_kill_after_commit_keeps_the_release(self):
        with I.workspace(self.tmp, False) as (stage, release):
            release.mkdir()
            I.atomic_json(self.tmp / (I.runtime_id(False) + ".json"), {"release": release.name})
            I.recover(self.tmp)
        self.assertFalse(stage.exists())
        self.assertTrue(release.is_dir())

    def test_compiler_checks_real_available_memory(self):
        with (
            mock.patch.dict(os.environ, ALZEO_LIVE_BUILD_MIB="8192"),
            mock.patch.object(
                Path,
                "read_text",
                return_value="MemFree: 0 kB\nMemAvailable: 8388608 kB",
            ) as read,
        ):
            I.require_build_memory()
            read.return_value = "MemAvailable: 8388607 kB"
            with self.assertRaisesRegex(A.PreparationError, "available memory"):
                I.require_build_memory()

    def test_peak_disk_and_build_dependencies(self):
        a = pin(DATA)
        a["compressed"] = {"size": 87}
        b = pin(BAD, "model/b")
        doc = {"models": [a], "build": [b], "wheels": dict.fromkeys(I.MODULES, 10)}
        client = {"ready": True, "download": 0, "required": 0}
        with (
            mock.patch.multiple(
                I,
                manifest=lambda: doc,
                platform_status=lambda: (["cmake", "g++", "curl"], False),
            ),
            mock.patch.object(I, "runtime") as runtime,
            mock.patch.object(I.live_client, "plan", return_value=client),
        ):
            runtime.return_value = None
            self.assertEqual(
                I.inspect(self.tmp, self.tmp)["required"],
                len(DATA) + len(BAD) + 87 + 4 * I.GIB,
            )
            runtime.return_value = self.tmp
            self.assertEqual(I.inspect(self.tmp, self.tmp)["missing"], ["curl"])
            self.assertEqual(I.inspect(self.tmp, self.tmp)["required"], len(DATA) + 87)
            with mock.patch.object(I.Seals, "ok", return_value=True):
                self.assertEqual(I.inspect(self.tmp, self.tmp)["missing"], [])


class Cli(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(os.umask, os.umask(0o077))

    def run_cli(self, argv, **patches):
        out = io.StringIO()
        with contextlib.ExitStack() as stack:
            for name, value in patches.items():
                stack.enter_context(mock.patch.object(I, name, value))
            stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
            code = I.main(argv, out=out)
        return code, [json.loads(line) for line in out.getvalue().splitlines()]

    def test_steps_then_result(self):
        def prepare(home, speech, progress):
            progress("Installing runtime libraries")

        args = ["prepare", "--home", str(self.tmp), "--speech", str(self.tmp)]
        self.assertEqual(
            self.run_cli(args, prepare=prepare, inspect=lambda h, s: {"ready": True}),
            (0, [{"step": "Installing runtime libraries"}, {"ready": True}]),
        )

    def test_every_failure_is_one_json_error(self):
        ok = ["status", "--home", "h", "--speech", "s"]

        def failing(exc):
            return {"inspect": mock.Mock(side_effect=exc)}

        space = A.PreparationError("Not enough disk space for Live")
        cases = [
            (["oops"], {}, 2),
            (["status"], {}, 2),
            (ok + ["-h"], {}, 2),
            (ok, failing(space), 1),
            (ok, failing(RuntimeError("/private/path")), 1),
            (ok, failing(OSError("/private/path")), 1),
            (ok, failing(KeyboardInterrupt()), 130),
        ]
        for argv, patches, expected in cases:
            with self.subTest(argv=argv, patches=patches):
                code, lines = self.run_cli(argv, **patches)
                self.assertEqual(code, expected)
                self.assertEqual(len(lines), 1)
                self.assertEqual(list(lines[0]), ["error"])
                self.assertNotIn("/private", lines[0]["error"])
        self.assertEqual(self.run_cli(ok, **failing(space))[1], [{"error": str(space)}])
        with self.assertRaises(ValueError):
            I.emit(io.StringIO(), {"free": float("nan")})

    def test_tool_output_goes_to_stderr(self):
        code = (
            "import subprocess, sys; sys.path.insert(0, sys.argv[1]); import install;"
            "out = install.json_stdout(); print('stray');"
            "subprocess.run(['echo', 'cmake noise'], check=True);"
            "install.emit(out, {'step': 'ok'})"
        )
        done = subprocess.run(
            [sys.executable, "-I", "-c", code, LIVE],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        self.assertEqual(done.stdout, '{"step": "ok"}\n')
        self.assertIn("cmake noise", done.stderr)
        self.assertIn("stray", done.stderr)


if __name__ == "__main__":
    unittest.main()

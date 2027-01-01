"""Live assets and native build. No network, packages or GPU required."""

import gzip
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from pathlib import PurePosixPath as P
from unittest import mock
from urllib.parse import urlsplit

LIVE = str(Path(__file__).resolve().parents[2] / "servers" / "live")
if LIVE not in sys.path:
    sys.path.insert(0, LIVE)
import assets as A
import build_native as N

DATA = b"alzeo-live" * 100
BAD = DATA.upper()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def pin(b):
    return {"size": len(b), "sha256": sha(b)}


def spec(b=DATA, **kw):
    return {"id": "t", "path": "models/a.bin", "url": "u", **pin(b), **kw}


def writer(payload, fail=False):
    def fetch(url, dest, size):
        fetch.calls.append((url, Path(dest), size))
        Path(dest).write_bytes(payload)
        if fail:
            raise A.PreparationError("interruption")

    fetch.calls = []
    return fetch


def tar(path, mode, files):
    with tarfile.open(path, mode) as t:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.root, self.f = self.tmp / "root", self.tmp / "f.bin"
        self.f.write_bytes(DATA)

    def no_temp(self):
        self.assertEqual(list(self.tmp.rglob(".*")), [])


class Manifest(Base):
    def test_pin_integrity(self):
        doc = A.manifest()
        items = doc["models"] + doc["build"]
        self.assertEqual(len({i["path"] for i in items}), len(items))
        for i in items:
            url, name = urlsplit(i["url"]), P(i["path"]).name
            with self.subTest(i["path"]):
                for s in (i, i.get("compressed", i)):
                    self.assertRegex(s["sha256"], "^[0-9a-f]{64}$")
                    self.assertTrue(type(s["size"]) is int and s["size"] > 0)
                if url.netloc not in ("github.com", "static.rust-lang.org"):
                    self.assertRegex(url.path, "/[0-9a-f]{40}(/|$)")
                if ".tar." not in name:
                    self.assertEqual(
                        P(url.path).name, name + ".gz" * ("compressed" in i)
                    )
                self.assertEqual(i.get("reuse", name), name)
        self.assertTrue(all(type(v) is int and v > 0 for v in doc["wheels"].values()))

    def test_source_tree(self):
        build = {i["path"]: i["url"] for i in A.manifest()["build"]}
        need = {
            "llama.tar.gz",
            "rustc.tar.xz",
            "rust-std.tar.xz",
            "tinyasr/Cargo.toml",
            "tinyasr/src/lib.rs",
        }
        self.assertLessEqual(need, build.keys())
        tiny = {p: u for p, u in build.items() if p.startswith("tinyasr/")}
        self.assertEqual(len({u.split("/")[5] for u in tiny.values()}), 1)
        for p, u in tiny.items():
            self.assertTrue(u.endswith("/" + p.removeprefix("tinyasr/")), p)
            if P(p).parent.parent.name == "src":
                self.assertIn(f"{P(p).parent}/mod.rs", tiny)

    def test_reject_invalid_manifest(self):
        real = (A.HERE / "assets.json").read_text()
        for k, v in [
            ("path", ""),
            ("path", "/x"),
            ("path", "a/../x"),
            ("path", None),
            ("reuse", "a/b"),
            ("url", "http://github.com/x"),
            ("url", "https://example.com/x"),
            ("url", "https://github.com/x?a=1"),
            ("sha256", "ab" * 31),
            ("size", 0),
            ("compressed", {"size": "1", "sha256": "ab" * 32}),
        ]:
            doc = json.loads(real)
            doc["models"][0][k] = doc["models"][1]["path"] if v is None else v
            (self.tmp / "assets.json").write_text(json.dumps(doc))
            with self.subTest(k=k, v=v), mock.patch.object(A, "HERE", self.tmp):
                self.assertRaises(A.PreparationError, A.manifest)


class Files(Base):
    def test_stat_size_and_hash(self):
        st, s = self.f.stat(), spec()
        self.assertEqual(A.digest(self.f), sha(DATA))
        self.assertEqual(
            A.fingerprint(self.f),
            [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns],
        )
        self.assertRaises(A.PreparationError, A.fingerprint, self.tmp)
        self.assertEqual(A.verified(self.f, s), A.fingerprint(self.f))
        for bad in (dict(s, size=len(DATA) + 1), dict(s, sha256="0" * 64)):
            self.assertIsNone(A.verified(self.f, bad))
        for path in (self.tmp / "absent", self.tmp):
            self.assertIsNone(A.verified(path, s))

    def test_cache_invalidation(self):
        s = spec()
        fp = A.verified(self.f, s)
        with mock.patch.object(
            A, "digest", side_effect=AssertionError("unexpected read")
        ):
            self.assertEqual(A.verified(self.f, s, fp), fp)
        self.f.write_bytes(BAD)
        os.utime(self.f, ns=(1, 1))
        self.assertIsNone(A.verified(self.f, s, fp))

    def test_decompression(self):
        z = self.tmp / "a.gz"
        z.write_bytes(gzip.compress(DATA))
        A.copy_gzip(z, self.tmp / "ok", len(DATA))
        self.assertEqual((self.tmp / "ok").read_bytes(), DATA)
        for n in (len(DATA) - 1, len(DATA) + 1):
            self.assertRaises(A.PreparationError, A.copy_gzip, z, self.tmp / f"o{n}", n)
        self.assertRaises(FileExistsError, A.copy_gzip, z, self.tmp / "ok", len(DATA))


class Acquisition(Base):
    def test_download_then_present(self):
        fetch, target = writer(DATA), self.root / "models/a.bin"
        self.assertEqual(A.acquire(self.root, spec(), fetch=fetch), "downloaded")
        self.assertEqual(
            (fetch.calls[0][::2], target.read_bytes()), (("u", len(DATA)), DATA)
        )
        self.assertEqual(
            A.acquire(self.root, spec(), fetch=writer(b"", True)), "present"
        )
        self.no_temp()

    def test_compressed(self):
        packed, other = gzip.compress(DATA), gzip.compress(BAD)
        fetch = writer(packed)
        self.assertEqual(
            A.acquire(self.root, spec(compressed=pin(packed)), fetch=fetch),
            "downloaded",
        )
        self.assertEqual(
            (fetch.calls[0][1].suffix, fetch.calls[0][2]), (".gz", len(packed))
        )
        self.assertEqual((self.root / "models/a.bin").read_bytes(), DATA)
        with self.assertRaises(A.PreparationError):
            A.acquire(
                self.tmp / "r2", spec(compressed=pin(other)), fetch=writer(other)
            )
        self.no_temp()

    def test_retry_failed_download(self):
        target = self.root / "models/a.bin"
        for bad in (writer(DATA[:9], True), writer(BAD)):
            self.assertRaises(
                A.PreparationError, A.acquire, self.root, spec(), fetch=bad
            )
            self.assertFalse(target.exists())
            self.no_temp()
        target.write_bytes(BAD)
        self.assertEqual(A.acquire(self.root, spec(), fetch=writer(DATA)), "downloaded")
        self.assertEqual(target.read_bytes(), DATA)

    def test_reuse(self):
        speech, target, no = (
            self.tmp / "speech",
            self.root / "models/a.bin",
            writer(b"", True),
        )
        speech.mkdir()
        (speech / "a.bin").write_bytes(DATA)
        s = spec(reuse="a.bin")
        for _ in range(2):
            self.assertEqual(A.acquire(self.root, s, speech, fetch=no), "reused")
        self.assertEqual(
            (no.calls, target.resolve()), ([], (speech / "a.bin").resolve())
        )
        (speech / "a.bin").write_bytes(BAD)
        self.assertEqual(
            A.acquire(self.root, s, speech, fetch=writer(DATA)), "downloaded"
        )
        self.assertEqual(
            (target.is_symlink(), (speech / "a.bin").read_bytes()), (False, BAD)
        )


class Update(Base):
    def test_an_update_takes_the_same_file_from_the_older_pack(self):
        # the pack's name changed with the model list: a file that did not change is linked, never downloaded again
        old, new = self.tmp / "home" / "pack-0ld", self.tmp / "home" / "pack-n3w"
        (old / "models").mkdir(parents=True)
        (old / "models/a.bin").write_bytes(DATA)
        no = writer(b"", True)
        self.assertEqual(A.acquire(new, spec(), fetch=no), "reused")
        self.assertEqual(no.calls, [])
        self.assertEqual((new / "models/a.bin").read_bytes(), DATA)
        self.assertEqual((new / "models/a.bin").stat().st_ino, (old / "models/a.bin").stat().st_ino)  # one file, two names
        self.assertFalse((new / "models/a.bin").is_symlink())
        self.assertEqual(A.acquire(new, spec(), fetch=no), "present")

    def test_a_changed_or_linked_file_in_the_older_pack_is_not_taken(self):
        old, new = self.tmp / "home" / "pack-0ld", self.tmp / "home" / "pack-n3w"
        (old / "models").mkdir(parents=True)
        (old / "models/a.bin").write_bytes(BAD)  # another content under the same name
        fetch = writer(DATA)
        self.assertEqual(A.acquire(new, spec(), fetch=fetch), "downloaded")
        self.assertEqual(len(fetch.calls), 1)
        (old / "models/a.bin").unlink()
        (old / "models/a.bin").symlink_to(self.f)  # a link (into a speech lane) is asked through its own source
        self.assertEqual(A.kept_copy(self.tmp / "home" / "pack-other", spec()), new / "models/a.bin")
        (new / "models/a.bin").unlink()
        self.assertIsNone(A.kept_copy(self.tmp / "home" / "pack-other", spec()))


class Native(Base):
    def test_unpack(self):
        a = self.tmp / "a.tar.gz"
        tar(a, "w:gz", {"top/x": b"x"})
        self.assertEqual((N.unpack(a, self.tmp / "u") / "x").read_bytes(), b"x")
        self.assertRaises(FileExistsError, N.unpack, a, self.tmp / "u")
        for n, (files, exc) in enumerate(
            [
                ({"a/x": b"", "b/y": b""}, ValueError),
                ({"t/../../evil": b""}, tarfile.TarError),
            ]
        ):
            tar(a, "w:gz", files)
            self.assertRaises(exc, N.unpack, a, self.tmp / f"v{n}")
        self.assertFalse((self.tmp / "evil").exists())

    def build(self, gpu, link="libllama.so.1"):
        base = Path(tempfile.mkdtemp(dir=self.tmp))
        inp, stage, lib = base / "in", base / "stage", base / "stage/build/bin"
        lib.mkdir(parents=True)
        inp.mkdir()
        tar(inp / "rustc.tar.xz", "w:xz", {"r/rustc/bin/rustc": b""})
        tar(
            inp / "rust-std.tar.xz",
            "w:xz",
            {"s/rust-std-aarch64-unknown-linux-gnu/lib/std.rlib": b"s"},
        )
        tar(inp / "llama.tar.gz", "w:gz", {"l/include/llama.h": b""})
        (lib / "libllama.so.1").write_bytes(b"so")
        (lib / "libllama.so").symlink_to(link)
        with mock.patch.object(N.subprocess, "run") as run:
            N.compile_native(inp, stage, base / "out", gpu=gpu, progress=lambda _: None)
        return run, stage.resolve(), base / "out"

    def test_build_without_network_or_gpu(self):
        for gpu in (True, False):
            run, stage, out = self.build(gpu)
            cmds = [[str(c) for c in call.args[0]] for call in run.call_args_list]
            self.assertEqual(
                [c[0].rsplit("/", 1)[-1] for c in cmds],
                ["rustc", "cmake", "cmake", "g++"],
            )
            self.assertIn("-DGGML_CUDA=" + ("ON" if gpu else "OFF"), cmds[1])
            for kw in (call.kwargs for call in run.call_args_list):
                self.assertEqual(
                    (kw["cwd"], kw["env"]["HOME"], kw["stdin"]),
                    (stage, str(stage), N.subprocess.DEVNULL),
                )
                self.assertEqual(
                    set(kw["env"]),
                    {"HOME", "LANG", "PATH", "TMPDIR", "CMAKE_BUILD_PARALLEL_LEVEL"},
                )
            self.assertTrue((stage / "compiler/r/rustc/lib/std.rlib").is_file())
            self.assertEqual(
                (
                    (out / "libllama.so.1").read_bytes(),
                    os.readlink(out / "libllama.so"),
                ),
                (b"so", "libllama.so.1"),
            )

    def test_library_path_check(self):
        self.assertRaises(ValueError, self.build, True, "../libllama.so.1")


if __name__ == "__main__":
    unittest.main()

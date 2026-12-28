#!/usr/bin/env python3
"""ckpt-fetch.py, the one fetch of every lane's checkpoint, run whole against a fake hub.

Seven copies before it had drifted (found in review, 2026-10-14): only Kolibri's checked that
every shard an index names is in the cache before trusting a snapshot, a switch to the image or
video lane gave up at the first network error, the room was GiB in one copy and GB in another,
and the Xet exception for the one file over the CDN's limit lived in the text lanes' copies
alone. Each behaviour is held here once; tests/test_one_fetch.py holds that every caller runs
this script and none keeps a fetch of its own.
"""
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
FETCH = REPO / "lanes/ckpt-fetch.py"
SHA = "4" * 40
OTHER = "5" * 40

# The hub's calls, written down; the online path completes the snapshot from FAKE_FILES, after
# FAKE_FAILS transient errors, and refuses a file over the CDN's limit while Xet is off when
# FAKE_TOO_LARGE is set.
FAKE_HUB = '''
import json, os, pathlib


class _Constants:
    HF_HUB_CACHE = os.path.join(os.environ["HF_HOME"], "hub")
    HF_HUB_DISABLE_XET = True


constants = _Constants()


class HfApi:
    """The revision's files as the Hub lists them (FAKE_TREE: [name, blob, size] each), or no answer without it."""

    def model_info(self, repo, revision=None, files_metadata=False, timeout=None):
        import types
        tree = os.environ.get("FAKE_TREE")
        if not tree or not files_metadata:
            raise ConnectionError("the Hub does not answer")
        files = [types.SimpleNamespace(rfilename=n, size=s, blob_id=b, lfs=None) for n, b, s in json.loads(tree)]
        return types.SimpleNamespace(siblings=files)


def snapshot_download(repo, revision=None, local_files_only=False, allow_patterns=None, **kw):
    with open(os.environ["FAKE_LOG"], "a") as f:
        f.write(json.dumps({"repo": repo, "rev": revision, "local": local_files_only,
                            "allow": allow_patterns, "xet_off": constants.HF_HUB_DISABLE_XET}) + "\\n")
    snap = pathlib.Path(os.environ["SNAP"])
    if local_files_only:
        if not snap.exists():
            raise FileNotFoundError(repo)
        return str(snap)
    count = pathlib.Path(os.environ["FAKE_LOG"] + ".fails")
    if os.environ.get("FAKE_TOO_LARGE") and constants.HF_HUB_DISABLE_XET:
        raise ValueError("The file is too large to be downloaded using the regular download method. Use hf_xet.")
    n = int(count.read_text()) if count.exists() else 0
    if n < int(os.environ.get("FAKE_FAILS", "0")):
        count.write_text(str(n + 1))
        if os.environ.get("FAKE_FAULT"):
            error = os.environ["FAKE_FAULT"]
            detail = "request to https://example.invalid/?signature=PRIVATE from /cache/PRIVATE"
            class LocalEntryNotFoundError(Exception): pass
            class HfHubHTTPError(Exception): pass
            class Response:
                status_code = int(error) if error.isdigit() else error
                def __bool__(self):
                    return False  # requests.Response with an HTTP error
            wrapped = LocalEntryNotFoundError(detail)
            if error == "cycle":
                raise wrapped from wrapped
            if error == "unknown":
                raise type("PRIVATE", (Exception,), {})(detail)
            if error == "disk":
                raise wrapped from OSError(28, detail)
            if error == "access":
                raise wrapped from PermissionError(13, detail, "/cache/PRIVATE")
            if error == "readonly":
                raise wrapped from OSError(30, detail, "/cache/PRIVATE")
            if error == "denied":
                raise wrapped from PermissionError(13, detail)
            if error == "connect":
                class ConnectError(Exception): pass
                cause = ConnectError(detail)
                cause.__cause__ = PermissionError(1, detail)
                raise wrapped from cause
            if error == "chunked":
                from http.client import IncompleteRead
                class ChunkedEncodingError(Exception): pass
                class ProtocolError(Exception): pass
                cause = ChunkedEncodingError(detail)
                cause.__cause__ = ProtocolError(detail)
                cause.__cause__.__cause__ = IncompleteRead(b"PRIVATE")
                raise wrapped from cause
            if error == "dns":
                import socket
                raise wrapped from socket.gaierror(-3, detail)
            if error == "cert":
                import ssl
                raise wrapped from ssl.SSLCertVerificationError(1, detail)
            if error == "property":
                class BrokenResponse(Exception):
                    @property
                    def response(self):
                        raise RuntimeError(detail)
                raise wrapped from BrokenResponse(detail)
            if error == "timeout":
                raise wrapped from TimeoutError(detail)
            if os.environ.get("FAKE_SIZE_TEXT"):
                message = "The file is too large to be downloaded using the regular download method. Use hf_xet."
                if error == "value":
                    raise ValueError(f"{detail}: {message}")
                detail = message
            cause = HfHubHTTPError(detail)
            cause.response = Response()
            if "FAKE_HEADER" in os.environ:
                cause.response.headers = {"X-Error-Message": os.environ["FAKE_HEADER"]}
            if os.environ.get("FAKE_NO_HEADERS"):
                cause.response.headers = None
            if "FAKE_MESSAGE" in os.environ:
                cause.server_message = os.environ["FAKE_MESSAGE"]
            if os.environ.get("FAKE_SIZE_TEXT"):
                raise cause
            if n and os.environ.get("FAKE_LATER"):
                cause.server_message = os.environ["FAKE_LATER"]
            if os.environ.get("FAKE_CONTEXT"):
                try:
                    raise cause
                except HfHubHTTPError:
                    raise ConnectionError("reset by peer")
            raise wrapped from cause
        raise ConnectionError("reset by peer")
    snap.mkdir(parents=True, exist_ok=True)
    for name in json.loads(os.environ.get("FAKE_FILES", "[]")):
        (snap / name).parent.mkdir(parents=True, exist_ok=True)
        if (snap / name).is_symlink():   # a link to a blob that is gone: the hub replaces it
            (snap / name).unlink()
        (snap / name).write_text("w")
    return str(snap)
'''
# no 10 s pause between two attempts in a test: the interpreter of the fake loads this first
SITECUSTOMIZE = """import os, time, types
time.sleep = lambda s: None
if os.environ.get("FAKE_FREE"):   # what the cache's disk has left
    os.statvfs = lambda p: types.SimpleNamespace(f_bavail=int(os.environ["FAKE_FREE"]), f_frsize=1)
"""
FAKE_FOLDER = "def repo_folder_name(repo_id, repo_type): return 'models--' + repo_id.replace('/', '--')\n"
FAKE_UTILS = """import fnmatch


def filter_repo_objects(items, allow_patterns=None, ignore_patterns=None, key=None):
    return [i for i in items if not allow_patterns or any(fnmatch.fnmatchcase(key(i), p) for p in allow_patterns)]
"""


class Box:
    def __init__(self, files=(), index=None, cached=True, fails=0, too_large=False, online_files=None,
                 refs=None, blobs_gib=0, blobs_bytes=0):
        scratch = tempfile.TemporaryDirectory(prefix="ckpt-fetch-")
        unittest.addModuleCleanup(scratch.cleanup)
        self.d = pathlib.Path(scratch.name)
        (self.d / "py" / "huggingface_hub").mkdir(parents=True)
        (self.d / "py" / "huggingface_hub" / "__init__.py").write_text(FAKE_HUB)
        (self.d / "py" / "huggingface_hub" / "utils.py").write_text(FAKE_UTILS)
        (self.d / "py" / "huggingface_hub" / "file_download.py").write_text(FAKE_FOLDER)
        (self.d / "py" / "sitecustomize.py").write_text(SITECUSTOMIZE)
        self.cache = self.d / "hub" / "models--org--model"
        self.snap = self.cache / "snapshots" / SHA
        if cached:
            self.snap.mkdir(parents=True)
            if index is not None:
                (self.snap / "model.safetensors.index.json").write_text(json.dumps({"weight_map": index}))
            for name in files:
                (self.snap / name).parent.mkdir(parents=True, exist_ok=True)
                (self.snap / name).write_text("w")
        if refs is not None:
            (self.cache / "refs").mkdir(parents=True, exist_ok=True)
            (self.cache / "refs" / "main").write_text(refs)
        if blobs_gib or blobs_bytes:
            (self.cache / "blobs").mkdir(parents=True, exist_ok=True)
            with open(self.cache / "blobs" / ("0" * 64 + ".incomplete"), "wb") as f:
                f.truncate(blobs_gib * 2**30 + blobs_bytes)
        self.log = self.d / "calls.log"
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_")}
        self.env = dict(env, PYTHONPATH=str(self.d / "py"), HF_HOME=str(self.d), FAKE_LOG=str(self.log),
                        SNAP=str(self.snap), FAKE_FAILS=str(fails),
                        FAKE_FILES=json.dumps(list(online_files if online_files is not None else files or ["model.safetensors"])))
        if too_large:
            self.env["FAKE_TOO_LARGE"] = "1"

    def run(self, *args, rev=SHA):
        r = subprocess.run([sys.executable, str(FETCH), "org/model", rev, *args], capture_output=True, text=True,
                           env=self.env, timeout=120)
        calls = [json.loads(ln) for ln in self.log.read_text().splitlines()] if self.log.exists() else []
        return r.returncode, r.stdout, r.stderr, calls

    def ref(self):
        p = self.cache / "refs" / "main"
        return p.read_text() if p.exists() else None


INDEX = {"a.weight": "model-00001-of-00002.safetensors", "b.weight": "model-00002-of-00002.safetensors"}
SHARDS = list(INDEX.values())


class OfflineFirst(unittest.TestCase):
    def test_a_whole_snapshot_answers_without_the_network(self):
        b = Box(SHARDS, INDEX)
        rc, out, err, calls = b.run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True])
        self.assertEqual(out.splitlines()[-1], str(b.snap), "the snapshot's path, last")
        self.assertNotIn("fetching", out)

    def test_read_only_view_does_not_fall_back_to_download(self):
        rc, _, err, calls = Box(SHARDS[:1], INDEX, online_files=SHARDS).run("--cached-only")
        self.assertNotEqual(rc, 0)
        self.assertEqual([c["local"] for c in calls], [True])
        self.assertIn("fresh cache", err)

    def test_a_snapshot_missing_a_shard_is_fetched(self):
        rc, out, err, calls = Box(SHARDS[:1], INDEX, online_files=SHARDS).run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False])
        self.assertIn("not complete in the cache, fetching the rest", out)

    def test_a_shard_whose_blob_is_gone_is_missing(self):
        b = Box(SHARDS[:1], INDEX, online_files=SHARDS)
        (b.snap / SHARDS[1]).symlink_to(b.d / "blobs-gone" / "x")
        rc, _, err, calls = b.run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False])

    def test_an_index_in_a_component_is_read_too(self):
        # a diffusion model: the transformer and the text encoder each have their own index
        idx = {"w": "diffusion_pytorch_model-00001-of-00001.safetensors"}
        b = Box(["vae/diffusion_pytorch_model.safetensors"], online_files=[
            "vae/diffusion_pytorch_model.safetensors", "transformer/diffusion_pytorch_model-00001-of-00001.safetensors"])
        (b.snap / "transformer").mkdir()
        (b.snap / "transformer" / "diffusion_pytorch_model.safetensors.index.json").write_text(json.dumps({"weight_map": idx}))
        rc, _, err, calls = b.run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False], "the transformer's shard is missing")
        rc, _, err, calls = b.run("--offline-first")
        self.assertEqual([c["local"] for c in calls[2:]], [True], "now whole")

    def test_only_what_the_allow_patterns_cover_counts(self):
        # the reference box's MiniMax-H3: a full pull once began Ref2VA (its transformer index is
        # there, none of its 13 shards), and the lane serves the whole FL2VA partition
        idx = {"w": "model-00001-of-00001.safetensors"}
        b = Box(["FL2VA/transformer/model-00001-of-00001.safetensors"], online_files=[])
        for part in ("FL2VA", "Ref2VA"):
            (b.snap / part / "transformer").mkdir(parents=True, exist_ok=True)
            (b.snap / part / "transformer" / "model.safetensors.index.json").write_text(json.dumps({"weight_map": idx}))
        rc, out, err, calls = b.run("--offline-first", "--allow", "FL2VA/* model_index.json *.md")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True], "the partition served is whole")
        rc, out, err, calls = b.run("--offline-first")
        self.assertEqual([c["local"] for c in calls[1:]], [True, False], "the whole repo is not")

    def test_a_weights_file_outside_the_patterns_does_not_make_a_snapshot_whole(self):
        # no index the patterns cover, and a stray single file of another partition
        b = Box(["Ref2VA/vae/diffusion_pytorch_model.safetensors"], online_files=["FL2VA/vae/diffusion_pytorch_model.safetensors"])
        rc, _, err, calls = b.run("--offline-first", "--allow", "FL2VA/*")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False])

    def test_a_folder_pattern_covers_its_content(self):
        b = Box(["sub/model.safetensors"])
        rc, _, err, calls = b.run("--offline-first", "--allow", "sub/")
        self.assertEqual([c["local"] for c in calls], [True])

    def test_a_single_file_checkpoint_needs_its_file(self):
        rc, _, err, calls = Box([], online_files=["model.safetensors"]).run("--offline-first")
        self.assertEqual([c["local"] for c in calls], [True, False])
        rc, _, err, calls = Box(["model.safetensors"]).run("--offline-first")
        self.assertEqual([c["local"] for c in calls], [True])

    def test_nothing_in_the_cache_is_fetched(self):
        rc, out, err, calls = Box(cached=False, online_files=["model.safetensors"]).run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False])


class PinnedBySha256(unittest.TestCase):
    """--sha256 PATH=SHA256 (2026-12-02): the FP4-Local lane serves one file of another repository, the MTP
    head diffbot retrained, pinned by its content. Verified on the snapshot as it stands, fetched or whole in the cache
    already: a file that does not hash to its pin is refused, whatever put it there."""

    def setUp(self):
        self.b = Box(["model.safetensors"])          # the box writes "w" in each file
        self.good = hashlib.sha256(b"w").hexdigest()

    def test_multiple_shards_checked_individually(self):
        names = [f"params/part-{i}.safetensors" for i in range(6)]
        box = Box(names)
        pins = [v for n in names for v in ("--sha256", f"{n}={self.good}")]
        rc, _, err, _ = box.run("--offline-first", *pins)
        self.assertEqual(rc, 0, err)
        for i in (0, 3, 5):
            bad = pins.copy()
            bad[2 * i + 1] = names[i] + "=" + "0" * 64
            rc, out, err, _ = box.run("--offline-first", *bad)
            self.assertNotEqual(rc, 0)
            self.assertIn(f"{names[i]}: sha256 {self.good}", err)
            self.assertNotIn(str(box.snap), out)

    def test_empty_and_partial_last_read_with_hub_links(self):
        names = ["empty.bin", "large.bin", "model.safetensors"]
        box = Box(names)
        pins = []
        blobs = box.cache / "blobs"
        blobs.mkdir(exist_ok=True)
        for name, data in zip(names, (b"", b"x" * (2 << 20) + b"yz", b"0123" * (1 << 18))):
            sha = hashlib.sha256(data).hexdigest()
            (blobs / sha).write_bytes(data)
            (box.snap / name).unlink()
            (box.snap / name).symlink_to("../../blobs/" + sha)
            pins.extend(["--sha256", name + "=" + sha])
        rc, _, err, _ = box.run("--offline-first", *pins)
        self.assertEqual(rc, 0, err)
        with (box.snap / "large.bin").open("r+b") as f:
            f.seek(-1, os.SEEK_END)
            f.write(b"x")
        rc, _, err, _ = box.run("--offline-first", *pins)
        self.assertNotEqual(rc, 0)
        self.assertIn("large.bin: sha256", err)

    def test_replaced_path_during_hash_is_refused(self):
        # Swap in a different inode of the same size while the pinned one is open.
        with (self.b.d / "py/sitecustomize.py").open("a") as f:
            f.write("""
_fstat = os.fstat
def mutate(fd):
    before = _fstat(fd)
    name = os.path.join(os.environ["SNAP"], "model.safetensors")
    if os.path.samestat(before, os.stat(name)):
        with open(name + ".new", "wb") as replacement:
            replacement.write(b"x")
        os.replace(name + ".new", name)
    return before
os.fstat = mutate
""")
        rc, out, err, _ = self.b.run("--offline-first", "--sha256", f"model.safetensors={self.good}")
        self.assertNotEqual(rc, 0)
        self.assertIn("changed during verification", err)
        self.assertNotIn(str(self.b.snap), out)

    def test_cache_advice_keeps_every_byte_on_short_reads_and_fallback(self):
        content = bytes(range(251)) * 4300 + b"x"
        name = "model.safetensors"
        (self.b.snap / name).write_bytes(content)
        expected = name + "=" + hashlib.sha256(content).hexdigest()
        with (self.b.d / "py/sitecustomize.py").open("a") as f:
            f.write("""
import errno, sys
def advise(fd, buffers, offset, flags):
    assert flags == 0x80
    print("read hint", offset, file=sys.stderr)
    mode = os.environ.get("TEST_ADVICE")
    if mode == "short" or (mode == "late" and offset == 0):
        return os.preadv_for_test(fd, [buffers[0][:197531]], offset)
    if mode == "late":
        raise OSError(errno.EOPNOTSUPP, "hint not supported")
    if mode == "not-implemented":
        raise NotImplementedError
    if mode == "replace":
        path = os.path.join(os.environ["SNAP"], "model.safetensors")
        if not offset:
            with open(path + ".new", "wb") as target:
                target.write(os.pread(fd, os.fstat(fd).st_size, 0))
            os.replace(path + ".new", path)
        return os.preadv_for_test(fd, buffers, offset)
    raise OSError(getattr(errno, mode), "test read error")
os.preadv_for_test = getattr(os, "preadv", None)
if os.environ.get("TEST_ADVICE") == "absent":
    if hasattr(os, "preadv"):
        del os.preadv
else:
    os.preadv = advise
""")
        opts = ("--cached-only", "--avoid-cache-fill", "--sha256", expected)
        for mode in ("short", "late", "EINVAL", "EOPNOTSUPP", "ENOSYS", "EPERM", "EACCES",
                     "not-implemented", "absent", "replace", "EIO"):
            with self.subTest(mode=mode):
                self.b.env["TEST_ADVICE"] = mode
                self.b.log.unlink(missing_ok=True)
                rc, out, err, calls = self.b.run(*opts)
                self.assertEqual([c["local"] for c in calls], [True])
                if mode == "absent":
                    self.assertNotIn("read hint", err)
                else:
                    self.assertIn("read hint 0", err)
                if mode in ("short", "late"):
                    self.assertIn("read hint 197531", err)
                if mode in ("replace", "EIO"):
                    self.assertNotEqual(rc, 0)
                    self.assertNotIn(str(self.b.snap), out)
                    self.assertIn("changed during verification" if mode == "replace" else "test read error", err)
                else:
                    self.assertEqual(rc, 0, err)
        (self.b.snap / name).write_bytes(content[:-1] + b"z")
        for mode in ("late", "EPERM", "EACCES"):
            self.b.env["TEST_ADVICE"] = mode
            rc, out, err, _ = self.b.run(*opts)
            self.assertNotEqual(rc, 0)
            self.assertIn("the pin says", err)
            self.assertNotIn(str(self.b.snap), out)

    def test_denial_of_both_read_paths_is_fatal(self):
        with (self.b.d / "py/sitecustomize.py").open("a") as f:
            f.write("""
import builtins, errno
def refuse(*args):
    raise PermissionError(errno.EPERM, "positioned read unavailable")
os.preadv = refuse
class RefusingFile:
    def __init__(self, fh):
        self.fh = fh
    def __enter__(self):
        return self
    def __exit__(self, *exc):
        self.fh.close()
    def fileno(self):
        return self.fh.fileno()
    def seek(self, pos):
        return self.fh.seek(pos)
    def readinto(self, buf):
        raise PermissionError(errno.EACCES, "ordinary read denied")
_open = builtins.open
def limited(name, *args, **kwargs):
    fh = _open(name, *args, **kwargs)
    if str(name) == os.path.join(os.environ["SNAP"], "model.safetensors"):
        return RefusingFile(fh)
    return fh
builtins.open = limited
""")
        rc, out, err, _ = self.b.run("--cached-only", "--avoid-cache-fill", "--sha256",
                                      f"model.safetensors={self.good}")
        self.assertNotEqual(rc, 0)
        self.assertIn("ordinary read denied", err)
        self.assertNotIn(str(self.b.snap), out)

    def test_advice_is_for_cached_verification_only(self):
        with (self.b.d / "py/sitecustomize.py").open("a") as f:
            f.write("os.preadv = lambda *a: 1 / 0\n")
        args = ("--sha256", f"model.safetensors={self.good}")
        for choice in ("--offline-first", "--cached-only"):
            rc, _, err, _ = self.b.run(choice, *args)
            self.assertEqual(rc, 0, err)
        self.b.log.unlink(missing_ok=True)
        rc, _, err, calls = self.b.run("--avoid-cache-fill", *args)
        self.assertNotEqual(rc, 0)
        self.assertIn("--cached-only", err)
        self.assertEqual(calls, [])

    def test_disallowed_paths_checked_before_open(self):
        for bad in ("/etc/hosts", "../other", "x/../y", "x//file", "./foo"):
            with self.subTest(path=bad):
                rc, _, err, _ = self.b.run("--offline-first", "--sha256", f"{bad}={self.good}")
                self.assertNotEqual(rc, 0)
                self.assertIn("snapshot-relative", err)

    def test_the_file_that_hashes_to_its_pin_passes(self):
        rc, out, err, _ = self.b.run("--offline-first", "--sha256", f"model.safetensors={self.good}")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.splitlines()[-1], str(self.b.snap), "the snapshot's path, last")

    def test_a_file_that_does_not_hash_to_its_pin_is_refused(self):
        rc, out, err, _ = self.b.run("--offline-first", "--sha256", "model.safetensors=" + "0" * 64)
        self.assertNotEqual(rc, 0)
        self.assertIn(f"model.safetensors: sha256 {self.good}, the pin says {'0' * 64}: refused", err)
        self.assertIn("fresh cache", err)
        self.assertNotIn(str(self.b.snap), out, "a refused file gives no snapshot to serve")

    def test_a_pin_on_a_file_the_revision_does_not_hold_is_refused(self):
        rc, _, err, _ = self.b.run("--offline-first", "--sha256", f"tensors/other.safetensors={self.good}")
        self.assertNotEqual(rc, 0)
        self.assertIn("tensors/other.safetensors is not in the snapshot", err)

    def test_a_pin_that_is_not_a_sha256_is_refused(self):
        rc, _, err, _ = self.b.run("--offline-first", "--sha256", "model.safetensors=" + self.good.upper())
        self.assertNotEqual(rc, 0)
        self.assertIn("SHA256 must be 64 lowercase hexadecimal characters", err)


class Online(unittest.TestCase):
    def test_without_offline_first_the_hub_is_asked(self):
        # the installers: the Hub finds and fetches any missing file, the index or not
        rc, out, err, calls = Box(SHARDS, INDEX).run()
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [False])
        self.assertNotIn("not complete", out)

    def test_the_allow_patterns_go_to_both_asks(self):
        rc, _, err, calls = Box([], online_files=["FL2VA/x.safetensors"]).run("--offline-first", "--allow", "FL2VA/* *.md")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["allow"] for c in calls], [["FL2VA/*", "*.md"]] * 2)
        rc, _, err, calls = Box(["model.safetensors"]).run()
        self.assertEqual(calls[0]["allow"], None, "no pattern: the whole repo")


class Resumes(unittest.TestCase):
    unavailable = "This model is not available in your region."

    def test_explicit_region_refusal_stops_without_another_attempt_or_a_new_ref(self):
        for field in ("FAKE_HEADER", "FAKE_MESSAGE", "FAKE_LATER"):
            with self.subTest(field=field):
                box = Box(cached=False, fails=5)
                box.env.update(FAKE_FAULT="403", **{field: self.unavailable})
                rc, out, err, calls = box.run("--offline-first", "--refs-main", "pin")
                self.assertNotEqual(rc, 0)
                expected = 2 if field == "FAKE_LATER" else 1
                self.assertEqual([c["local"] for c in calls], [True] + [False] * expected)
                self.assertIsNone(box.ref())
                self.assertEqual(out.count("resuming ("), expected - 1)
                self.assertIn("HTTP 403", err)
                self.assertIn("unavailable in your region", err)
                self.assertNotRegex(out + err, r"PRIVATE|example\.invalid|Traceback|HF_TOKEN")

    def test_only_a_matching_server_message_and_status_justify_an_early_stop(self):
        for status, value in (("401", self.unavailable), ("429", self.unavailable),
                              ("503", self.unavailable), ("403", "Not the same. " + self.unavailable),
                              ("403", self.unavailable + " Refer to PRIVATE."),
                              ("403", "An expired URL with signature=PRIVATE"), ("403", "")):
            with self.subTest(status=status, value=value):
                box = Box(cached=False, fails=5)
                box.env.update(FAKE_FAULT=status, FAKE_MESSAGE=value)
                rc, out, err, calls = box.run()
                self.assertNotEqual(rc, 0)
                self.assertEqual(len(calls), 5)
                self.assertIn("HTTP " + status, err)
                self.assertNotIn("unavailable in your region", err)
                self.assertNotRegex(out + err, r"PRIVATE|example\.invalid|Traceback")
                if status == "403":
                    self.assertIn("regional", err)

    def test_temporary_403_can_still_resume_with_the_same_cache(self):
        box = Box(cached=False, fails=1)
        box.env.update(FAKE_FAULT="403", FAKE_HEADER="a signed URL expired PRIVATE")
        rc, out, err, calls = box.run("--refs-main", "pin")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(calls), 2)
        self.assertIn("HTTP 403", out)
        self.assertNotRegex(out + err, r"PRIVATE|example\.invalid")
        self.assertEqual(box.ref(), SHA)

    def test_a_handled_403_in_the_context_of_a_transient_fault_does_not_cancel_retries(self):
        box = Box(cached=False, fails=1)
        box.env.update(FAKE_FAULT="403", FAKE_MESSAGE=self.unavailable, FAKE_CONTEXT="1")
        rc, out, err, calls = box.run("--refs-main", "pin")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(calls), 2)
        self.assertIn("ConnectionError", out)
        self.assertNotRegex(out + err, r"unavailable in your region|PRIVATE|example\.invalid|Traceback")
        self.assertEqual(box.ref(), SHA)

    def test_regional_refusal_without_headers_during_the_large_file_fallback(self):
        box = Box(cached=False, fails=5)
        box.env.update(FAKE_TOO_LARGE="1", FAKE_FAULT="403", FAKE_NO_HEADERS="1", FAKE_MESSAGE=self.unavailable)
        rc, out, err, calls = box.run("--refs-main", "pin")
        self.assertNotEqual(rc, 0)
        self.assertEqual([c["xet_off"] for c in calls], [True, False])
        self.assertIsNone(box.ref())
        self.assertIn("unavailable in your region", err)
        self.assertNotRegex(out + err, r"PRIVATE|example\.invalid|Traceback")

    def test_server_text_and_unrelated_validation_failures_never_enable_xet(self):
        for error in ("403", "value"):
            with self.subTest(error=error):
                box = Box(cached=False, fails=5)
                box.env.update(FAKE_FAULT=error, FAKE_SIZE_TEXT="1", FAKE_HEADER=self.unavailable)
                rc, out, err, calls = box.run()
                self.assertNotEqual(rc, 0)
                self.assertEqual([c["xet_off"] for c in calls], [True] * (1 if error == "403" else 5))
                self.assertEqual("unavailable in your region" in err, error == "403")
                self.assertNotRegex(out + err, r"retrying this repo with Xet|PRIVATE|Traceback")

    def test_exact_refusal_header_with_additional_untrusted_server_text(self):
        box = Box(cached=False, fails=5)
        box.env.update(FAKE_FAULT="403", FAKE_HEADER=self.unavailable,
                       FAKE_MESSAGE=self.unavailable + "\nDetails: PRIVATE")
        rc, out, err, calls = box.run()
        self.assertNotEqual(rc, 0)
        self.assertEqual(len(calls), 1)
        self.assertIn("unavailable in your region", err)
        self.assertNotRegex(out + err, r"PRIVATE|example\.invalid|Traceback")

    def test_wrapped_causes_appear_on_retries_and_failure_without_private_details(self):
        for fault, detail, advice in (
                ("401", "HTTP 401", "access"), ("403", "HTTP 403", "access"),
                ("404", "HTTP 404", "revision"), ("429", "HTTP 429", "rate"),
                ("503", "HTTP 503", "retry"), ("disk", "ENOSPC", "space"),
                ("access", "EACCES", "permissions"), ("readonly", "EROFS", "write access"),
                ("denied", "EACCES", "PermissionError"), ("connect", "EPERM", "connection"),
                ("chunked", "ChunkedEncodingError", "existing cache"),
                ("dns", "gaierror", "DNS"), ("timeout", "TimeoutError", "connection"),
                ("cert", "SSLCertVerificationError", "certificate")):
            with self.subTest(fault=fault):
                box = Box(cached=False, fails=5)
                box.env["FAKE_FAULT"] = fault
                rc, out, err, calls = box.run("--offline-first", "--refs-main", "pin")
                self.assertNotEqual(rc, 0)
                self.assertEqual([c["local"] for c in calls], [True] + [False] * 5)
                self.assertIsNone(box.ref())
                self.assertEqual(out.count(detail), 4, out)
                self.assertIn("LocalEntryNotFoundError", out)
                self.assertIn("resuming (3/5)", out)
                self.assertIn(detail, err)
                self.assertIn(advice, err)
                self.assertNotRegex(out + err, r"PRIVATE|example\.invalid|Traceback")
                if fault == "cert":
                    self.assertNotRegex(out + err, r"EPERM|write access")
                if fault in ("denied", "connect"):
                    self.assertNotIn("cache", err.lower())
                if fault == "denied":
                    self.assertNotIn("connection", err.lower())
                if fault == "access":
                    self.assertNotIn("write access", err.lower())
                if fault == "chunked":
                    self.assertIn("ProtocolError, IncompleteRead", err)

    def test_a_wrapped_interruption_still_resumes_and_pins_the_snapshot(self):
        box = Box(cached=False, fails=1)
        box.env["FAKE_FAULT"] = "502"
        rc, out, err, calls = box.run("--refs-main", "pin")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(calls), 2)
        self.assertIn("HTTP 502", out)
        self.assertEqual(out.splitlines()[-1], str(box.snap))
        self.assertEqual(box.ref(), SHA)

    def test_unknown_errors_and_cycles_are_bounded(self):
        for fault in ("cycle", "unknown", "PRIVATE", "999", "property"):
            with self.subTest(fault=fault):
                box = Box(cached=False, fails=5)
                box.env["FAKE_FAULT"] = fault
                rc, out, err, calls = box.run()
                self.assertNotEqual(rc, 0)
                self.assertEqual(len(calls), 5)
                self.assertNotRegex(out + err, r"PRIVATE|example\.invalid|Traceback|HTTP 999")
                self.assertIn("5 attempts", err)
                self.assertLess(len(err), 400)

    def test_four_interruptions_then_the_fetch(self):
        rc, out, err, calls = Box(cached=False, fails=4).run()
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(calls), 5)
        self.assertIn("download interrupted (ConnectionError), resuming (4/5)...", out)

    def test_five_interruptions_fail(self):
        rc, out, err, calls = Box(cached=False, fails=5).run()
        self.assertNotEqual(rc, 0)
        self.assertEqual(len(calls), 5)
        self.assertIn("ConnectionError", err)

    def test_a_switch_resumes_too(self):
        # the image and video switches gave up at the first error
        rc, out, err, calls = Box(cached=False, fails=2).run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False, False, False])


class TheXetException(unittest.TestCase):
    def test_a_file_over_the_cdn_limit_is_fetched_with_xet(self):
        # (that it goes off again after: test_install_xet_retry, which reads the switch in-process)
        rc, out, err, calls = Box(cached=False, too_large=True).run()
        self.assertEqual(rc, 0, err)
        self.assertIn("a file is over the classic CDN limit; retrying this repo with Xet", out)
        self.assertEqual([c["xet_off"] for c in calls], [True, False])

    def test_any_other_error_is_not_retried_with_xet(self):
        rc, out, err, calls = Box(cached=False, fails=1).run()
        self.assertEqual(rc, 0, err)
        self.assertTrue(all(c["xet_off"] for c in calls))
        self.assertNotIn("Xet", out)


class Room(unittest.TestCase):
    def test_no_room_stops_before_the_first_byte(self):
        rc, out, err, calls = Box(cached=False).run("--offline-first", "--need-gb", "34", "--free-gb", "10")
        self.assertNotEqual(rc, 0)
        self.assertIn("10 GiB free in the cache, and org/model needs about 34 GB more: free some space first", err)
        self.assertEqual([c["local"] for c in calls], [True], "nothing asked of the network")

    def test_what_the_cache_holds_comes_off_the_need(self):
        # counted in bytes: the need in GB (10^9), the free side in df -BG's GiB; 30 GiB held of
        # 34 GB leave 1.79 GB to fetch
        rc, out, err, calls = Box(cached=False, blobs_gib=30).run("--offline-first", "--need-gb", "34", "--free-gb", "1")
        self.assertIn("needs about 2 GB more", err)
        rc, out, err, calls = Box(cached=False, blobs_gib=30).run("--offline-first", "--need-gb", "34", "--free-gb", "2")
        self.assertEqual(rc, 0, err)

    def test_kolibris_partial_fetch_is_charged_what_it_lacks(self):
        # a Kolibri FP8 fetch (79 GB) stopped at 70 GB: 9 GB remain, which 12 GiB free hold; GiB
        # held taken off GB needed charged it 14 (found in review, 2026-10-14)
        rc, out, err, calls = Box(cached=False, blobs_bytes=70 * 10**9).run(
            "--offline-first", "--need-gb", "79", "--free-gb", "12")
        self.assertEqual(rc, 0, err)
        rc, out, err, calls = Box(cached=False, blobs_bytes=70 * 10**9).run(
            "--offline-first", "--need-gb", "79", "--free-gb", "8")
        self.assertIn("8 GiB free in the cache, and org/model needs about 9 GB more", err)

    def test_a_free_space_df_could_not_say_checks_nothing(self):
        # dl_free_gb answers "" when df cannot: the copies before took that as no check
        rc, out, err, calls = Box(cached=False).run("--offline-first", "--need-gb", "34", "--free-gb", "")
        self.assertEqual(rc, 0, err)
        self.assertEqual([c["local"] for c in calls], [True, False])

    def test_a_whole_snapshot_needs_no_room_without_offline_first_either(self):
        """On a cache with no links (exFAT, a share), the blobs say nothing of it (found in review, 2026-11-30)."""
        rc, out, err, calls = Box(["model.safetensors"]).run("--need-gb", "100", "--free-gb", "2")
        self.assertEqual(rc, 0, err)
        rc, out, err, calls = Box(["config.json"]).run("--need-gb", "100", "--free-gb", "2")
        self.assertNotEqual(rc, 0, "the witness: not whole, it is refused")

    def test_a_whole_snapshot_needs_no_room(self):
        rc, out, err, calls = Box(["model.safetensors"]).run("--offline-first", "--need-gb", "34", "--free-gb", "1")
        self.assertEqual(rc, 0, err)

    # By the Hub's own sizes, when it gives them: what is missing of THIS revision. A pin that moved in the same
    # repository had its old revision, whole in the cache, taken for what was to come, and the disk filled instead of
    # being refused before the first byte (found in an audit, 2026-11-30).
    TREE = json.dumps([["model-00001-of-00002.safetensors", "a" * 64, 20 * 10**9],
                       ["model-00002-of-00002.safetensors", "b" * 64, 14 * 10**9], ["README.md", "c" * 40, 5000]])

    def tree(self, held=(), **kw):
        b = Box(cached=False, **kw)
        b.env["FAKE_TREE"] = self.TREE
        for blob, size in held:
            (b.cache / "blobs").mkdir(parents=True, exist_ok=True)
            with open(b.cache / "blobs" / blob, "wb") as f:
                f.truncate(size)
        return b

    def test_another_revision_whole_in_the_cache_does_not_count(self):
        b = self.tree(held=[("d" * 64, 33 * 10**9)])            # the old revision's, 33 GB of it
        rc, out, err, calls = b.run("--offline-first", "--need-gb", "34", "--free-gb", "2")
        self.assertNotEqual(rc, 0)
        self.assertIn("2 GiB free in the cache, and org/model needs about 35 GB more: free some space first", err)
        self.assertEqual([c["local"] for c in calls], [True], "nothing asked of the network")

    def test_what_this_revision_shares_with_another_is_not_asked_again(self):
        # a new revision that changed one shard of two: 14 GB to come, and 16 GiB free hold it
        b = self.tree(held=[("a" * 64, 20 * 10**9), ("d" * 64, 14 * 10**9)])
        rc, out, err, calls = b.run("--offline-first", "--need-gb", "34", "--free-gb", "14")
        self.assertEqual(rc, 0, err)
        rc, out, err, calls = self.tree(held=[("a" * 64, 20 * 10**9)]).run("--offline-first", "--free-gb", "13")
        self.assertIn("needs about 15 GB more", err)

    def test_a_readme_to_come_does_not_ask_for_gigabytes(self):
        b = self.tree(held=[("a" * 64, 20 * 10**9), ("b" * 64, 14 * 10**9)])
        rc, out, err, calls = b.run("--offline-first", "--need-gb", "34", "--free-gb", "1")
        self.assertEqual(rc, 0, err)

    def test_the_disk_is_measured_where_the_caller_gave_nothing(self):
        # install.sh and the vLLM lanes' installers give neither number: measured here, on the cache's disk
        b = self.tree()
        b.env["FAKE_FREE"] = str(30 * 10**9)
        rc, out, err, calls = b.run()
        self.assertNotEqual(rc, 0)
        self.assertIn("27 GiB free in the cache, and org/model needs about 35 GB more", err)
        self.assertEqual([c["local"] for c in calls], [True], "nothing asked of the network")
        b.env["FAKE_FREE"] = str(36 * 10**9)
        rc, out, err, calls = b.run()
        self.assertEqual(rc, 0, err)

    def test_only_what_the_patterns_cover_is_asked(self):
        rc, out, err, calls = self.tree().run("--offline-first", "--allow", "*-00002-of-*.safetensors", "--free-gb", "15")
        self.assertEqual(rc, 0, err)

    def test_a_partial_blob_comes_off_what_is_asked(self):
        b = self.tree(held=[("a" * 64 + ".1a2b3c4d.incomplete", 19 * 10**9), ("b" * 64, 14 * 10**9)])
        rc, out, err, calls = b.run("--offline-first", "--free-gb", "1")
        self.assertEqual(rc, 0, err)


class RefsMain(unittest.TestCase):
    def test_pin_points_it_at_the_commit_fetched(self):
        for old in (None, OTHER, "garbage"):
            with self.subTest(old=old):
                b = Box(["model.safetensors"], refs=old)
                rc, out, err, _ = b.run("--refs-main", "pin")
                self.assertEqual(rc, 0, err)
                self.assertEqual(b.ref(), SHA)
                self.assertIn(f"refs/main -> {SHA[:12]}", out)

    def test_pin_moves_nothing_for_a_branch(self):
        b = Box(["model.safetensors"], refs=OTHER)
        rc, out, err, _ = b.run("--refs-main", "pin", rev="main")
        self.assertEqual(rc, 0, err)
        self.assertEqual(b.ref(), OTHER)

    def test_fill_writes_a_missing_or_broken_ref_and_keeps_a_commit(self):
        for old, want in ((None, SHA), ("garbage", SHA), (OTHER, OTHER)):
            with self.subTest(old=old):
                b = Box(["model.safetensors"], refs=old)
                rc, out, err, _ = b.run("--offline-first", "--refs-main", "fill")
                self.assertEqual(rc, 0, err)
                self.assertEqual(b.ref(), want)

    def test_without_the_option_refs_is_left_alone(self):
        b = Box(["model.safetensors"])
        rc, _, err, _ = b.run("--offline-first")
        self.assertEqual(rc, 0, err)
        self.assertIsNone(b.ref())


if __name__ == "__main__":
    unittest.main()

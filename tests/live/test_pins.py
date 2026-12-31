"""Reproducible, read-only checks of Live's pins: no network, no file writes."""

import ast
import importlib.util
import json
import re
import sys
import unittest
from collections import defaultdict
from functools import cache
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "install.sh"
DIGEST = r"\A[0-9a-f]{64}\Z"
COMMIT = r"(?P<rev>[0-9a-f]{40})"
# Allowed hosts and the URL shape that pins a fixed revision there.
# A new host fails until it gets a rule, which forces a review of its pinning.
IMMUTABLE = {
    "huggingface.co": rf"/[^/]+/[^/]+/resolve/{COMMIT}/.+",
    "raw.githubusercontent.com": rf"/[^/]+/[^/]+/{COMMIT}/.+",
    "codeload.github.com": rf"/[^/]+/[^/]+/tar\.gz/{COMMIT}",
    "github.com": r"/[^/]+/[^/]+/releases/download/(?P<rev>(?!latest/)[^/]+)/[^/]+",
    "static.rust-lang.org": r"/dist/(?P<rev>\d{4}-\d{2}-\d{2})/[^/]+",
}
PERMISSIVE = {"Apache-2.0", "MIT", "BSD-2-Clause", "BSD-3-Clause", "ISC", "Zlib"}
REQUIREMENT = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)==(?P<version>[^\s;=]+)"
    r"(?P<hashes>(?:\s+--hash=sha256:[0-9a-f]{64})+)"
)
INSTALL_FLAGS = ("--only-binary=:all:", "--require-hashes", "--no-deps")

LIVE = ROOT / "servers/live"


def assignments(tree):
    return {
        t.id: n.value
        for n in tree.body
        if isinstance(n, ast.Assign)
        for t in n.targets
        if isinstance(t, ast.Name)
    }


def opencode():
    values = assignments(ast.parse((LIVE / "live_client.py").read_text()))
    return values["URL"], {
        k: ast.literal_eval(values[k]) for k in ("VERSION", "ARCHIVE", "BINARY")
    }


@cache
def voices():
    path = LIVE / "speechlang.py"
    spec = importlib.util.spec_from_file_location("live_voices_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = previous
    return mod


@cache
def assets():
    return json.loads((LIVE / "assets.json").read_text(encoding="utf-8"))


def entries():
    return [e for v in assets().values() if isinstance(v, list) for e in v]


@cache
def requirements():
    files = {
        p: p.read_text(encoding="utf-8").splitlines()
        for p in sorted(LIVE.rglob("*.txt"))
    }
    files = {
        p: lines for p, lines in files.items() if any("--hash=" in l for l in lines)
    }
    assert files, "no hashed requirement file"
    return files


def parsed(line):
    m = REQUIREMENT.fullmatch(line.strip())
    return m and (
        re.sub(r"[-_.]+", "-", m["name"]).lower(),
        m["version"],
        tuple(re.findall(r"[0-9a-f]{64}", m["hashes"])),
    )


def requirement_lines():
    for path, lines in requirements().items():
        for line in lines:
            if line.strip() and not line.lstrip().startswith("#"):
                yield path, line


@cache
def script_pins():
    """{prefix: (version, sha256)} for each OpenCode default pinned by the main script."""
    if not SCRIPT.is_file():
        return {}
    text = SCRIPT.read_text(encoding="utf-8")
    pin = r'^(\w*OPENCODE\w*)_{0}="\$\{{\1_{0}:-([^}}]+)\}}"'
    ver = dict(re.findall(pin.format("VERSION"), text, re.MULTILINE))
    sha = dict(re.findall(pin.format("SHA256"), text, re.MULTILINE))
    return {k: (v, sha.get(k)) for k, v in ver.items()}


class PinTest(unittest.TestCase):
    def check_artifact(self, item):
        self.assertIs(type(item.get("size")), int)
        self.assertGreater(item["size"], 0)
        self.assertRegex(item.get("sha256", ""), DIGEST)

    def test_asset_entries(self):
        self.assertEqual(assets().get("format"), 1)
        self.assertTrue(entries())
        for item in entries():
            with self.subTest(path=item.get("path")):
                self.assertLessEqual(
                    {"id", "license", "path", "url", "size", "sha256"}, item.keys()
                )
                self.check_artifact(item)
                if "compressed" in item:
                    self.check_artifact(item["compressed"])
                path = Path(item["path"])
                self.assertFalse(path.is_absolute() or ".." in path.parts)
                for term in re.split(r"\s+(?:OR|AND)\s+", item["license"]):
                    self.assertIn(term, PERMISSIVE)
                if "reuse" in item:
                    self.assertEqual(Path(item["reuse"]).name, item["reuse"])
                    self.assertEqual(Path(item["reuse"]).suffix, path.suffix)

    def test_immutable_revisions(self):
        revisions, licenses = defaultdict(set), defaultdict(set)
        for item in entries():
            url = urlsplit(item["url"])
            with self.subTest(url=item["url"]):
                self.assertEqual(url.scheme, "https")
                self.assertFalse(url.query or url.fragment or url.port)
                self.assertIn(url.hostname, IMMUTABLE)
                match = re.fullmatch(IMMUTABLE[url.hostname], url.path)
                self.assertIsNotNone(match)
                revisions[item["id"]].add(match["rev"])
                licenses[item["id"]].add(item["license"])
        for name in revisions:
            self.assertEqual(len(revisions[name]), 1, f"{name} mixes revisions")
            self.assertEqual(len(licenses[name]), 1, f"{name} mixes licenses")

    def test_links_match_paths(self):
        for key in ("path", "url"):
            values = [item[key] for item in entries()]
            self.assertEqual(len(values), len(set(values)), f"duplicate {key}")
        for item in entries():
            name = Path(item["path"]).name + (".gz" if "compressed" in item else "")
            remote = urlsplit(item["url"]).path
            with self.subTest(path=item["path"]):
                if remote.rsplit("/", 1)[-1] != name:
                    # Only archives may be renamed locally; keep project and format.
                    stem, _, kind = name.partition(".")
                    self.assertRegex(kind, r"\Atar\.(gz|xz|bz2|zst)\Z")
                    self.assertIn(stem, remote)
                    self.assertIn(kind, remote)

    def test_each_hash_identifies_one_artifact(self):
        owners = defaultdict(set)
        for item in entries():
            owners[item["sha256"]].add(item["path"])
            if "compressed" in item:
                owners[item["compressed"]["sha256"]].add(item["url"])
        _, pins = opencode()
        owners[pins["ARCHIVE"]["sha256"]].add("opencode archive " + pins["VERSION"])
        owners[pins["BINARY"]["sha256"]].add("opencode binary " + pins["VERSION"])
        for version, sha in script_pins().values():
            owners[sha].add("opencode archive " + version)
        for _, line in requirement_lines():
            if req := parsed(line):
                for sha in req[2]:
                    owners[sha].add(f"{req[0]}=={req[1]}")
        for sha, who in owners.items():
            self.assertEqual(len(who), 1, f"{sha} is shared by {sorted(who)}")

    def test_requirements_are_exact_and_hashed(self):
        headers, seen = set(), {}
        for path, lines in requirements().items():
            with self.subTest(file=path.name):
                comments = [l for l in lines if l.lstrip().startswith("#")]
                self.assertTrue(
                    comments and all(f in comments[0] for f in INSTALL_FLAGS)
                )
                headers.add(comments[0])
                names = []
                for line in (l for p, l in requirement_lines() if p == path):
                    req = parsed(line)
                    self.assertIsNotNone(req, line)
                    names.append(req[0])
                    self.assertEqual(seen.setdefault(req[:2], req[2]), req[2], line)
                self.assertEqual(len(names), len(set(names)), "duplicate project")
        self.assertEqual(len(headers), 1, "files target different platforms")

    def test_wheel_budgets_match_requirement_files(self):
        wheels, stems = assets().get("wheels", {}), [p.stem for p in requirements()]
        self.assertTrue(wheels)
        for key, size in wheels.items():
            self.assertIs(type(size), int)
            self.assertGreater(size, 0)
            self.assertEqual(sum(key in s for s in stems), 1, key)
        for stem in stems:
            self.assertEqual(sum(k in stem for k in wheels), 1, stem)

    def test_opencode_pin(self):
        url, pins = opencode()
        self.assertRegex(pins["VERSION"], r"\A\d+\.\d+\.\d+\Z")
        for key in ("ARCHIVE", "BINARY"):
            self.check_artifact(pins[key])
        self.assertIsInstance(url, ast.JoinedStr)
        self.assertRegex(
            ast.unparse(url),
            r"\Af['\"]https://github\.com/[^/]+/[^/]+/releases/download/v?\{VERSION\}/",
        )

    def test_main_script_agrees_with_live(self):
        _, pins = opencode()
        for version, sha in script_pins().values():
            self.assertRegex(sha or "", DIGEST, version)
        major = pins["VERSION"].split(".")[0]
        same = {k: v for k, v in script_pins().items() if v[0].split(".")[0] == major}
        if not same:
            self.skipTest(f"{SCRIPT.name} pins no OpenCode {major}.x")
        for name, (version, sha) in same.items():
            with self.subTest(pin=name):
                self.assertEqual(version, pins["VERSION"])
                self.assertEqual(sha, pins["ARCHIVE"]["sha256"])

    def test_voice_index(self):
        mod = voices()
        listed = [v for p in mod.PROFILES.values() for v in p.voices]
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(set(mod.VOICES), set(listed))
        self.assertEqual(set(mod.SYNTH_LANG), {v[0] for v in listed})
        self.assertIn(mod.voice(), mod.VOICES)
        stems = {Path(e["path"]).stem for e in entries()}
        for lang, profile in mod.PROFILES.items():
            with self.subTest(lang=lang):
                self.assertIn(profile.package, stems)
                self.assertIn(lang, profile.package.split("-"))
                for name in profile.voices:
                    self.assertRegex(name, r"\A[a-z][fm]_[a-z]+\Z")
                    self.assertEqual(mod.SYNTH_LANG[name[0]].split("-")[0], lang)
        samples = defaultdict(set)
        for mp3 in (ROOT / "dashboard/static/live/samples").glob("*.mp3"):
            self.assertGreater(mp3.stat().st_size, 0, mp3)
            samples[mp3.parent].add(mp3.stem)
        self.assertIn(set(listed), list(samples.values()), "missing voice samples")
        for folder, names in samples.items():
            self.assertLessEqual(names, set(listed), f"orphan samples in {folder}")


if __name__ == "__main__":
    unittest.main()

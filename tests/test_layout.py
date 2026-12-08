#!/usr/bin/env python3
"""The repository by role (v1.64.2): its root holds the twelve files a reader and an installer need first and one folder
per role, and every path the repository cites from its root exists.

132 files sat at the root: a visitor scrolled past them before the README, where SGLang, vLLM or Unsloth show ten to
eighteen (counted on GitHub, 2026-12-08). The scripts, units, servers, clients, benches and tools went into their
folders, and the lines that cite them were rewritten (1,778 lines of 361 files by one table of the moves, the rest by
hand): a citation left behind is a script that runs nothing, a unit that starts nothing, a link that leads nowhere. Each
path cited from the root, or from the citing file's own folder, is held here (a variable, a glob or a placeholder in it
leaves it out)."""
import fnmatch
import pathlib
import re
import subprocess
import unittest

REPO = pathlib.Path(__file__).resolve().parents[1]
ROOT_FILES = {"README.md", "LICENSE", "CHANGELOG.md", "CITATION.cff", "CODE_OF_CONDUCT.md", "CONTRIBUTING.md",
              "SECURITY.md", ".gitignore", "get.sh", "install.sh", "uninstall.sh", "switch-model.sh"}
ROOT_DIRS = {".github", "bench", "clients", "dashboard", "docs", "images", "lanes", "servers", "systemd", "tests", "tools"}
ROLE = "|".join(sorted(ROOT_DIRS - {".github"}))
PATH = r"[A-Za-z0-9_][A-Za-z0-9_./-]*(?![A-Za-z0-9_./$*{<\[\\-])"   # a variable, a glob, a placeholder or a regex after it: no path
# bases that name the repository's root: what follows them is a path from it
CITES = [re.compile(p) for p in (
    r"\$\{?REPO_DIR\}?/(" + PATH + ")",
    r"\{REPO\}/(" + PATH + ")",
    r"~/dgx-spark-qwen38/(" + PATH + ")",
    r"\$HOME/dgx-spark-qwen38/(" + PATH + ")",
    r"\b(?:REPO|REPO_DIR)\s*/\s*[\"'](" + PATH + r")[\"']",
    r"(?<![\w./~-])\./((?:" + ROLE + r")/" + PATH + ")",
    # the repository's own links to its files on main (a page, a doc, a release note to come), which a move breaks too
    r"github\.com/hasso5703/(?:alzeo|dgx-spark-qwen38)/(?:blob|tree)/main/(" + PATH + ")",
    r"raw\.githubusercontent\.com/hasso5703/(?:alzeo|dgx-spark-qwen38)/main/(" + PATH + ")",
    # shellcheck follows a sourced library by this path, from the root it runs at (the CI's): one it does not find makes
    # every variable the library reads look unused (115 warnings at the first CI of v1.64.2's tree)
    r"# shellcheck source=(" + PATH + ")",
)]
# the folders v1.64.2 moved, named at the start of a path: a command or a page that names them so leads nowhere. What a
# box already installed keeps (two templates' comments, two files of the CVE extra) is left as it is, not rewritten for
# a comment; this file's samples, and the CHANGELOG's history, too
OLD_FOLDERS = re.compile(r"(?<![\w./~-])(evals|extras|flash-sglang|image-sglang)/")
OLD_FOLDERS_KEPT = {"CHANGELOG.md", "tests/test_layout.py", "tests/layout.py", "systemd/qwen38-flash-launch.sh.template",
                    "systemd/qwen38-image-h3.service.template", "tools/extras/cve-2026-98432/99-cve-2026-98432.conf",
                    "tools/extras/cve-2026-98432/nftables-cve-2026-98432.conf"}
# bases that name the citing file's own folder (lanes.sh's _lanes_dir names lanes/, wherever it is called from): what
# follows them is a path from that folder
REL = r"(?:\.\./)*" + PATH
OWN = [re.compile(p) for p in (
    r'\$\(dirname "\$\{BASH_SOURCE\[0\]\}"\)/(' + REL + ")",
    r'\$\(dirname "\$0"\)/(' + REL + ")",
    r"os\.path\.join\(os\.path\.dirname\(os\.path\.abspath\(__file__\)\),\s*[\"'](" + REL + r")[\"']",
    r"Path\(__file__\)(?:\.resolve\(\))?\.parent\s*/\s*[\"'](" + REL + r")[\"']",
)]
LANES_DIR = re.compile(r"\$\(_lanes_dir\)/(" + REL + ")")
# HERE, in a script or a module: the folder it names, read from its own definition (the lanes' installers: the root, their
# folder's parent; the cockpit's scripts: dashboard/); the libraries the installers source (vllm-lane.sh...), which define
# none, take theirs, the root
HERE_SH = re.compile(r'\$\{?HERE\}?/(' + REL + ")")
HERE_PY = re.compile(r"\bHERE\s*/\s*[\"'](" + REL + r")[\"']")


def ignored(path):
    """A path the repository ignores (.gitignore): one a run makes, a bench's results, a virtualenv. Read here rather than
    asked of git, as the suite also runs in a copy of the tracked files with no repository around it."""
    pats = [ln.strip().rstrip("/") for ln in (REPO / ".gitignore").read_text().splitlines() if ln.strip() and not ln.startswith("#")]
    parts = pathlib.PurePosixPath(path).parts
    return any(fnmatch.fnmatch(x, pat) for pat in pats for x in parts)


def here_of(f, text):
    """The folder HERE names in the file f (a path from the root), or None when it names none this reading knows."""
    m = re.search(r'^\s*HERE="\$\(cd "\$\(dirname "\$\{BASH_SOURCE\[0\]\}"\)(/\.\.)?" && pwd\)"', text, re.M)
    if m:
        return (REPO / f).parent.parent if m.group(1) else (REPO / f).parent
    m = re.search(r"^HERE\s*=\s*(?:pathlib\.)?Path\(__file__\)\.resolve\(\)\.(?:parents\[(\d)\]|parent\b)", text, re.M)
    if m:
        return (REPO / f).parents[int(m.group(1))] if m.group(1) else (REPO / f).parent
    if f.startswith("lanes/") and f.endswith(".sh") and "HERE" in text:
        return REPO
    return None
LINK = re.compile(r"\]\((?!https?:|mailto:|#|/)([^)#\s]+)(?:#[^)\s]*)?\)")


def tracked():
    """The repository's files: git's list, or, in an export with no repository around it (tests-touches.py runs the suite
    in a copy of the tracked files), the files themselves, less what a run leaves (__pycache__, a virtualenv)."""
    r = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True)
    if r.returncode == 0 and r.stdout:
        names = r.stdout.splitlines()
    else:
        skip = {".git", "__pycache__", ".venv", ".venv-test", "node_modules"}
        names = [p.relative_to(REPO).as_posix() for p in REPO.rglob("*")
                 if p.is_file() and not skip & set(p.relative_to(REPO).parts) and p.suffix != ".pyc"]
    return sorted(f for f in names if (REPO / f).is_file())


class TheRootHoldsWhatAReaderNeedsFirst(unittest.TestCase):
    def test_twelve_files_and_a_folder_per_role(self):
        top = {f.split("/")[0] for f in tracked()}
        files = {x for x in top if (REPO / x).is_file()}
        dirs = {x for x in top if (REPO / x).is_dir()}
        self.assertEqual(sorted(files - ROOT_FILES), [], "a file came back to the root: give it its folder")
        self.assertEqual(sorted(ROOT_FILES - files), [], "a root file is gone")
        self.assertEqual(sorted(dirs ^ ROOT_DIRS), [], "the folders of the root are the roles")


def case_clashes(paths):
    """The paths, files or folders, that another differs from by case alone: a disk that ignores case (macOS, Windows)
    keeps one of them in a clone."""
    seen, clash = {}, set()
    for f in paths:
        parts = f.split("/")
        for i in range(1, len(parts) + 1):
            p = "/".join(parts[:i])
            if seen.setdefault(p.lower(), p) != p:
                clash.add(f"{seen[p.lower()]} and {p}")
    return sorted(clash)


class NoTwoPathsDifferByCaseAlone(unittest.TestCase):
    def test_a_clone_on_a_disk_that_ignores_case_keeps_every_file(self):
        """v1.64.2 put ARCHITECTURE.md into docs/, beside architecture.md: a clone on macOS or Windows kept one of the
        two. The map of the code became docs/repo-map.md."""
        self.assertEqual(case_clashes(tracked()), [])

    def test_the_reading_finds_a_file_or_a_folder(self):
        self.assertEqual(case_clashes(["docs/architecture.md", "docs/ARCHITECTURE.md", "Docs/x.md", "README.md"]),
                         ["docs and Docs", "docs/architecture.md and docs/ARCHITECTURE.md"])


class EveryPathCitedFromTheRootExists(unittest.TestCase):
    def test_none_leads_nowhere(self):
        missing, read = [], {"root": 0, "own": 0, "link": 0}
        for f in tracked():
            if f in ("CHANGELOG.md", "tests/test_layout.py"):
                continue      # each release's notes say the paths of their day; this file's samples are wrong on purpose
            try:
                text = (REPO / f).read_text()
            except (UnicodeDecodeError, OSError):
                continue
            for rx in CITES:
                for m in rx.finditer(text):
                    path = m.group(1).rstrip(".:,;")
                    line = text[text.rfind(chr(10), 0, m.start()) + 1:text.find(chr(10), m.end())]
                    if path.startswith(".venv") or "assertFalse" in line and ".exists()" in line:
                        continue      # a local virtualenv, or a test that holds a file is gone
                    read["root"] += 1
                    if not (REPO / path).exists():
                        missing.append(f"{f}:{text.count(chr(10), 0, m.start()) + 1} {path}")
            # a test's own folder did not move, and the scripts its strings hold run from a folder of its own
            here = None if f.startswith(("tests/", "dashboard/tests/")) else here_of(f, text)
            for rx, base in [] if f.startswith(("tests/", "dashboard/tests/")) else \
                    [(rx, (REPO / f).parent) for rx in OWN] + [(LANES_DIR, REPO / "lanes")] \
                    + ([(HERE_SH, here), (HERE_PY, here)] if here is not None else []):
                for m in rx.finditer(text):
                    read["own"] += 1
                    if not (base / m.group(1).rstrip(".:,;")).exists() and not ignored(m.group(1)):
                        missing.append(f"{f}:{text.count(chr(10), 0, m.start()) + 1} {m.group(1)} (from its folder)")
            if f.endswith(".md"):
                here = (REPO / f).parent
                prose = re.sub(r"`[^`]*`", lambda c: " " * len(c.group(0)), text)   # a link in code is no link
                for m in LINK.finditer(prose):
                    target = m.group(1)
                    if re.search(r"[$*{<]", target):
                        continue
                    read["link"] += 1
                    if not (here / target).exists():
                        missing.append(f"{f}:{text.count(chr(10), 0, m.start()) + 1} link {target}")
        self.assertEqual(missing, [], "a path cited from the root that does not exist")
        # a reading that finds nothing passes on nothing: on 2026-12-08 it read 2,039 paths cited from the root, 149 from a
        # file's own folder or the one its HERE names, and 454 links; a little less than half of each is the floor
        for kind, floor in (("root", 900), ("own", 70), ("link", 200)):
            self.assertGreaterEqual(read[kind], floor, f"the reading of the {kind} citations finds almost nothing")

    def test_no_path_starts_with_a_folder_that_moved(self):
        found = []
        for f in tracked():
            if f in OLD_FOLDERS_KEPT:
                continue
            try:
                text = (REPO / f).read_text()
            except (UnicodeDecodeError, OSError):
                continue
            found += [f"{f}:{text.count(chr(10), 0, m.start()) + 1} {m.group(0)}" for m in OLD_FOLDERS.finditer(text)]
        self.assertEqual(found, [], "a path that starts with a folder of the root that moved (evals/ is bench/evals/...)")

    def test_the_reading_finds_a_path_that_is_not_there(self):
        """The reading itself: an old place of a moved file is caught, a variable or a config copy is left out."""
        text = ('. "$REPO_DIR/lanes.sh"\npython3 "$REPO_DIR/lanes/boxmem.py"\ncp "$CONFIG_DIR/lanes.sh" x\n'
                'p = REPO / "install-ocr.sh"\nq = REPO / "lanes/install-ocr.sh"\n[a](../BENCHMARKS.md)\n./lanes/run.sh\n'
                '[b](https://github.com/hasso5703/alzeo/blob/main/BENCHMARKS.md#one) '
                '[c](https://github.com/hasso5703/alzeo/blob/main/docs/BENCHMARKS.md)\n# shellcheck source=vllm-lane.sh\n')
        found = [m.group(1) for rx in CITES for m in rx.finditer(text)]
        self.assertEqual(sorted(p for p in found if not (REPO / p).exists()), ["BENCHMARKS.md", "install-ocr.sh", "lanes.sh", "vllm-lane.sh"])
        self.assertEqual([m.group(1) for m in OLD_FOLDERS.finditer("cp extras/opencode/a.js x; tools/extras/b; images/image-sglang/c")], ["extras"])
        self.assertIn("docs/BENCHMARKS.md", found)
        self.assertIn("lanes/run.sh", found)

    def test_a_path_from_here_is_read_from_where_here_is(self):
        """A lane's installer sources its library as "$HERE/lanes/vllm-lane.sh", HERE being the root: written
        "$HERE/vllm-lane.sh" it dies at its first line, which no reading of the root's citations saw (second review of
        v1.64.2)."""
        inst = "lanes/install-kolibri.sh"
        text = (REPO / inst).read_text()
        self.assertEqual(here_of(inst, text), REPO)
        self.assertEqual(here_of("dashboard/install-agent.sh", (REPO / "dashboard/install-agent.sh").read_text()), REPO / "dashboard")
        self.assertEqual(here_of("dashboard/cockpit.py", (REPO / "dashboard/cockpit.py").read_text()), REPO / "dashboard")
        self.assertEqual(here_of("clients/pair-probe.py", (REPO / "clients/pair-probe.py").read_text()), REPO)
        broken = '. "$HERE/vllm-lane.sh"\n. "$HERE/lanes/vllm-lane.sh"\n'
        self.assertEqual([m.group(1) for m in HERE_SH.finditer(broken) if not (REPO / m.group(1)).exists()], ["vllm-lane.sh"])

    def test_a_path_from_the_files_own_folder_is_read_too(self):
        """lanes.sh calls boxmem.py beside it through _lanes_dir, its own folder: the relayout made it lanes/boxmem.py
        from there, lanes/lanes/boxmem.py, which no test of the root's citations saw."""
        text = ('python3 -I "$(_lanes_dir)/lanes/boxmem.py" class\n. "$(dirname "${BASH_SOURCE[0]}")/../lanes/lanes.sh"\n'
                'p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hf-progress.py")\n')
        self.assertEqual([m.group(1) for m in LANES_DIR.finditer(text)], ["lanes/boxmem.py"])
        self.assertFalse((REPO / "lanes" / "lanes/boxmem.py").exists())
        self.assertEqual([m.group(1) for rx in OWN for m in rx.finditer(text)], ["../lanes/lanes.sh", "hf-progress.py"])


if __name__ == "__main__":
    unittest.main()

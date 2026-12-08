"""Where a file of the repository sits since v1.64.2, which put each into the folder of its role: the tests ask here by
name, rather than writing each place again (tests/test_layout.py holds the root and every path cited from it)."""
import pathlib
import shutil

REPO = pathlib.Path(__file__).resolve().parents[1]
# where the root's files and folders went (docs/ held its pages before; dashboard/ and tests/ took none)
ROLES = ("lanes", "clients", "servers", "systemd", "tools", "bench", "images", "docs")
# the folders that took the root's scripts, units and programs, none below them: a glob of the root's files reads these
FILE_ROLES = ("lanes", "clients", "servers", "systemd", "tools", "bench")


def where(name):
    """The path of `name` (a name, or a path from the old root such as evals/humaneval.py) from the root: itself when it
    is there, else under the role folder that holds it (names are unique across them); `name` unchanged when none
    does, so that the caller fails with it."""
    name = str(name)
    if (REPO / name).exists():
        return name
    for d in ROLES:
        if (REPO / d / name).exists():
            return f"{d}/{name}"
    return name


def path(name):
    """REPO / where(name)."""
    return REPO / where(name)


def place(dest, name, src=None):
    """Copy the repository's `name` (or `src`) into the fake repository `dest` at its place there, its folder made: a
    script run from `dest` finds its neighbours where the real repository has them."""
    target = pathlib.Path(dest) / where(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src if src is not None else path(name), target)
    return target


def mkfile(p):
    """`p` with its folder made: a fake repository writes a file at its place (lanes/, clients/...) before running."""
    p = pathlib.Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def mirror(dest, blank=(), replace=None):
    """A view of the repository at `dest` that a test may write in: each entry a symlink to the real one, but the files
    of `blank` (names or paths from the root) written empty and those of `replace` holding its text (None: not there),
    in real folders all the way down to them. A folder linked whole would take a write into the real repository
    (v1.64.2: a test emptied lanes/install-video.sh through one)."""
    dest = pathlib.Path(dest)
    files = {where(k): v for k, v in (replace or {}).items()}
    files.update({where(b): "" for b in blank})
    put = set()

    def build(src, dst, rel):
        dst.mkdir(parents=True, exist_ok=True)
        for e in src.iterdir():
            r = rel + e.name
            if r in files:
                put.add(r)
                if files[r] is not None:
                    (dst / e.name).write_text(files[r])
            elif any(b.startswith(r + "/") for b in files):
                build(e, dst / e.name, r + "/")
            else:
                (dst / e.name).symlink_to(e)
    build(REPO, dest, "")
    if set(files) - put:
        # a name the repository does not have (mistyped, or a file not there yet) would leave the view whole, silently
        raise ValueError(f"mirror: not in the repository: {sorted(set(files) - put)}")
    return dest


def copy_root(dest, keep=True):
    """Copy into the fake repository `dest` what a script reads beside itself: the root's files and those its folders of
    roles took (glob("*")), each at its place; one already there is kept (keep=True)."""
    for q in glob("*"):
        target = pathlib.Path(dest) / q.relative_to(REPO)
        if keep and target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(q, target)


def glob(pattern):
    """REPO.glob(pattern) as it read before v1.64.2: the root's own files and those its folders of roles took, not
    below them, in the order of their names."""
    found = {q for d in ("",) + FILE_ROLES for q in (REPO / d).glob(pattern) if q.is_file()}
    return sorted(found, key=lambda q: (q.name, str(q)))

"""Read the static 27B checkpoint from a service without running its command."""

import re
import shlex
import sys
from pathlib import Path
from typing import NamedTuple


class Checkpoint(NamedTuple):
    repo: str
    revision: str
    cache: str
    template: str


def _command(text):
    # The generated unit uses bash -c with a continued argument. A whole
    # comment between two such lines does not end the continuation.
    lines = "\n".join(line for line in text.splitlines()
                      if line.strip() and not line.lstrip().startswith(("#", ";")))
    lines = lines.replace("\\\n", " ")
    starts = []
    section = None
    for line in lines.splitlines():
        if line.lstrip().startswith("["):
            section = line.strip()
        start = re.match(r"[ \t]*ExecStart[ \t]*=(.*)", line)
        if start and section in (None, "[Service]"):
            starts.append(start[1])
    if len(starts) != 1 or "\\" in starts[0] or "\ufffd" in starts[0]:
        raise ValueError("expected one static ExecStart")
    words = shlex.split(starts[0])
    if words and Path(words[0]).name in ("bash", "sh"):
        if len(words) != 3 or words[1] != "-c":
            raise ValueError("unsupported shell wrapper")
        words = shlex.split(words[2])
    return words


def _option(args, name):
    values = []
    for i, word in enumerate(args):
        if word == name:
            if i + 1 == len(args) or args[i + 1].startswith("-"):
                raise ValueError(f"missing value for {name}")
            values.append(args[i + 1])
        elif word.startswith(name + "="):
            values.append(word[len(name) + 1:])
    if len(values) > 1 or values == [""]:
        raise ValueError(f"ambiguous or empty {name}")
    return values[0] if values else ""


def read(text: str) -> Checkpoint:
    words = _command(text)
    args = words[words.index("sglang.launch_server") + 1:] if "sglang.launch_server" in words else words
    if any(re.search(r"[$`;&|<>#%]", arg) or arg == "--" for arg in args):
        raise ValueError("unsupported expansion or compound command")
    repo = _option(args, "--model-path")
    revision = _option(args, "--revision")
    # These are emitted again as unquoted arguments. A local path's custom
    # mount is absent from the replacement unit and has no Hub config to patch.
    if not re.fullmatch(r"\w[\w.-]*(?:/\w[\w.-]*)?", repo, re.ASCII) or ".." in repo:
        raise ValueError("expected a Hub repository in --model-path, not a local path or expression")
    if revision and (".." in revision or not re.fullmatch(r"\w[\w.+-]*(?:/\w[\w.+-]*)*", revision, re.ASCII)):
        raise ValueError("expected a static --revision")
    cache = ""
    for i, word in enumerate(words):
        if "/root/.cache/huggingface" not in word:
            continue
        mount = re.fullmatch(r"(/[^:|$`%\n]+):/root/\.cache/huggingface(?::r[ow])?", word)
        if cache or not mount or not i or words[i - 1] != "-v":
            raise ValueError("ambiguous or unsupported Hub cache mount")
        cache = re.sub(r"/+", "/", mount[1])
    return Checkpoint(repo, revision, cache, _option(args, "--chat-template"))


if __name__ == "__main__":
    try:
        checkpoint = read(Path(sys.argv[1]).read_text())
    except (OSError, ValueError) as exc:
        sys.exit(f"Cannot identify the 27B checkpoint: {exc}")
    print(checkpoint.repo, checkpoint.revision, checkpoint.cache, sep="|")

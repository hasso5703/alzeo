"""Evidence about the current OpenCode turn. No command bodies, arguments or stdout."""

from collections import Counter, deque
import shlex, re
from memory import tool_label
import speechlang as sl

# Limit summaries to public tool names and recognizable utilities. Do not copy
# arbitrary user text, paths or model descriptions into status announcements.
_PROGRAMS = frozenset(
    "ls cat head tail rg grep find sort du df free ps stat wc git python python3 node npm bash date uname lscpu nvidia-smi curl docker systemctl pwd sed awk jq ss".split()
)


def name_of(name, inputs):
    if name == "skill" and isinstance(inputs, dict):
        label = tool_label(name, inputs).partition(" · ")[2]
        return label if re.fullmatch(r"[\w.-]{1,60}", label) else None
    if name != "shell" or not isinstance(inputs, dict):
        return None
    cmd = inputs.get("command")
    if not isinstance(cmd, str) or len(cmd) > 4096:
        return None
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        first = next(lexer, None)
    except ValueError:
        return None
    return first if first in _PROGRAMS else None


class Ledger:
    def __init__(self):
        self.open = {}
        self.counts = Counter()
        self.closed = Counter()
        self.failed = Counter()
        self.last = deque(maxlen=8)
        self.serial = 0
        self.done_ids = set()

    def start(self, name, ref, inputs):
        if ref in self.open or ref in self.done_ids:
            return False
        self.serial += 1
        self.counts[name] += 1
        self.open[ref] = (self.serial, name, name_of(name, inputs))
        return True

    def finish(self, name, ref, ok):
        if ref in self.done_ids:
            return False
        if ref not in self.open:
            self.start(name, ref, {})
        n, seen, program = self.open.pop(ref)
        self.done_ids.add(ref)
        self.closed[seen] += 1
        if not ok:
            self.failed[seen] += 1
        self.last.append((n, seen, program, "ok" if ok else "error"))
        return True

    def info(self):
        if not self.serial:
            return {}

        def render(item):
            n, kind, program, status = item
            return str(n) + ". " + kind + (" (" + program + ")" if program else "") + " " + status

        return {
            "started": self.serial,
            "returned": sum(self.closed.values()),
            "failed": sum(self.failed.values()),
            "active": len(self.open),
            "tools": {
                k: {"started": self.counts[k], "returned": self.closed[k], "failed": self.failed[k]}
                for k in sorted(self.counts)
            },
            "running": [render((*v, "active")) for v in list(self.open.values())[-5:]],
            "recent results": [render(x) for x in self.last],
        }

    def pending(self):
        n = self.counts["shell"]
        k = self.closed["shell"]
        if n < 2 or k == n or len(self.open) != n - k or sl.lang() not in ("fr", "en"):
            return ""
        if sl.lang() == "fr":
            line = f"OpenCode a lancé {n} appels au terminal. "
            if k == 0:
                return line + "Ils sont encore en cours."
            return (
                line
                + ("Un a répondu" if k == 1 else f"{k} ont répondu")
                + (
                    ", un est encore en cours."
                    if n - k == 1
                    else f", {n - k} sont encore en cours."
                )
            )
        return (
            f"OpenCode started {n} terminal calls. {k} returned and {n - k} "
            + ("is" if n - k == 1 else "are")
            + " still running."
        )

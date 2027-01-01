from literal import clip as clip
import speechlang as sl

"""Volatile single-session evidence. Search public turns, never prompts or private reasoning."""
import asyncio as a, sqlite3, re
from dataclasses import dataclass
from pathlib import Path
from collections import deque
import numpy as np
from embedding import embed

FRENCH = {
    "user": "demande",
    "visible": "réponse de travail",
    "oral": "échange vocal",
    "tool": "résultat outil",
    "task": "consigne",
    "steer": "précision reçue",
    "question": "question posée à la personne",
    "answer": "réponse utilisateur",
    "event": "événement",
    "shared": "échanges reçus avec la demande",
}
TOOLS = {
    "shell": "terminal",
    "read": "lecture",
    "write": "écriture",
    "edit": "modification",
    "skill": "compétence",
    "glob": "recherche de fichiers",
    "grep": "recherche de texte",
    "webfetch": "lecture web",
    "websearch_web_search": "recherche web",
    "subagent": "sous-agent",
    "question": "question",
    "parole_mode": "mode vocal",
    "parole_retrouver": "mémoire de la conversation",
    "execute": "exécution",
}
STOP = set(
    "au aux avant avec ai as avais avait avions avez ca ce ces cet cette comment de debut des du dans derniere dit donnes donne est etre et fait faire faut il initial je la le les lui mais me moi mon ma nous on ou par pas plus pour pourquoi quand que quel quels quelle quelles qui quoi sais sa se si son sur te toi ton ta tu un une va veux vous etais etait deja alors encore maintenant appelle notre celui peux peut premier premiere dernier finalement choisi quelle dit parler raconte montre voir rappelle dis rappelle rappelle rappelle moi travailler travaille depuis qu elle ils es trouve est plutot ensuite vraiment souvenir souviens reviens sujet precedent anterieur aussi toujours exactement justement met mettre combien moi dire appele faisait nom avais utilise choix disais choisir avais retenu etions appel faisait notre avait finale quelle".split()
)


def norm(s):
    return sl.normalized(s)


def terms(txt):
    all = norm(txt).split()
    return list(
        dict.fromkeys([w for w in all if (sl.lang() != "fr" or w not in STOP) and len(w) > 1])
    )[:12]


RE_COLOR = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
SENSITIVE = re.compile(
    r"(?i)authorization\s*[:=]|api[-_ ]?key|token\s*[:=]|mot de passe\s*[:=]|private key|password\s*[:=]|secret\s*[:=]|bearer\s+\S+"
)
OPAQUE = re.compile(r"(?i)https?://\S+[?]\S+|[A-Za-z0-9=_/-]{48,}")


def safe(t):
    # A long absolute path or a URL can otherwise erase the entire finding.
    # Never retain part of the word. Credential labels still hide whole lines.
    def line_text(line):
        if SENSITIVE.search(line):
            return "[masqué]"
        if OPAQUE.search(line):
            line = re.sub(
                r"(?i)(?<!\S)(?:https?://|/)\S+",
                lambda m: "[masqué]" if OPAQUE.search(m[0]) else m[0],
                line,
            )
            if OPAQUE.search(line):
                return "[masqué]"
        return line

    t = RE_COLOR.sub("", t)
    return " ".join(" ".join(line_text(line) for line in t.splitlines()).split())


def tool_label(name, inputs):
    result = TOOLS.get(name, "outil")
    if name in ("read", "write", "edit", "skill"):
        name = (
            (inputs.get("id") if name == "skill" else None)
            or inputs.get("filePath")
            or inputs.get("path")
            or inputs.get("name")
        )
        if isinstance(name, str):
            label = Path(name).name
            if (
                re.fullmatch(r"[\w. -]{1,66}", label)
                and not SENSITIVE.search(label)
                and not OPAQUE.search(label)
            ):
                result += " · " + label
    return result


def brief_content(c):
    plain = "\n".join(
        x["text"]
        for x in c
        if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str)
    )
    if len(plain) > 12000:
        plain = plain[:5000] + "\n[…]\n" + plain[-6000:]
    return safe(plain)


@dataclass(slots=True)
class Reply:
    """Last public answer of one job, shared by its requests and corrections."""

    row: int | None = None


class Memory:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.execute("pragma temp_store=memory")
        self.db.execute(
            "create virtual table entries using fts5(role unindexed, note, topic unindexed, tokenize='unicode61 remove_diacritics 2')"
        )
        self.last = 0
        self.topic = ""
        self.reply = Reply()
        self.replies = {}
        self.latest = deque(maxlen=2)
        self.recent = deque(maxlen=7)
        self.oral = deque(maxlen=4)
        self.ids = deque(maxlen=16384)
        self.vectors = deque(maxlen=16384)
        self.todo = a.Queue(maxsize=2048)
        self.working = None
        self.closed = False
        self.compactions = 0
        self.lag = False

    def add(self, role, text):
        if self.closed or not text:
            return
        text = clip(safe(text), 12288)
        if not text:
            return
        if role == "task":
            self.topic = clip(text, 110)
            self.reply = Reply()
        if role == "oral":
            self.oral.append(clip(text, 850))
        elif role != "event":
            self.recent.append((role, clip(text, 240)))
        cursor = self.db.execute(
            "insert into entries(role,note,topic) values(?,?,?)",
            (role, text, self.topic if role not in ("oral", "task") else ""),
        )
        self.last = cursor.lastrowid
        if role in ("task", "steer"):
            self.replies[self.last] = self.reply
        elif role == "visible":
            if self.reply.row is None:
                self.latest.append(self.reply)
            self.reply.row = self.last
        if self.last > 48000 and self.last % 512 == 0:
            lo, hi = max(65, self.last - 48512), self.last - 48000
            self.db.execute("delete from entries where rowid between ? and ?", (lo, hi))
            for i in range(lo, hi + 1):
                self.replies.pop(i, None)
        if role != "event" and not self.todo.full():
            self.todo.put_nowait((self.last, "passage: " + clip(text, 400)))
            if self.working is None or self.working.done():
                self.working = a.create_task(self._loop())
        return self.last

    async def _loop(self):
        while not self.closed and not self.todo.empty():
            rows = [self.todo.get_nowait() for _ in range(min(6, self.todo.qsize()))]
            try:
                vectors = await embed([r[1] for r in rows])
                for (id, _), v in zip(rows, vectors):
                    self.ids.append(id)
                    self.vectors.append(v)
            except Exception:
                self.lag = True
            finally:
                for _ in rows:
                    self.todo.task_done()

    async def close(self):
        self.closed = True
        if self.working:
            self.working.cancel()
            await a.gather(self.working, return_exceptions=True)
        self.db.close()
        self.ids.clear()
        self.vectors.clear()
        self.oral.clear()
        self.recent.clear()

    def entry(self, n):
        return self.db.execute(
            "select rowid,role,note,topic from entries where rowid=?", (n,)
        ).fetchone()

    async def find(self, text, n=8):
        if self.closed or not self.last:
            return []
        words = terms(text)
        ranked = {}

        def boost(i, val):
            if i:
                ranked[i] = ranked.get(i, 0) + val

        if words:
            expr = " OR ".join('"' + w + '"' + ("*" if len(w) >= 5 else "") for w in words)
            for i, (idx,) in enumerate(
                self.db.execute(
                    "select rowid from entries where entries match ? and role!='event' order by rank limit 18",
                    (expr,),
                )
            ):
                boost(idx, 1 / (i + 2))
            for order in ("asc", "desc"):
                for (idx,) in self.db.execute(
                    "select rowid from entries where entries match ? and role in ('task','steer','user','answer') order by rowid "
                    + order
                    + " limit 2",
                    (expr,),
                ):
                    boost(idx, 0.34)
        try:
            q = (await embed(["query: " + text[:420]]))[0]
            if self.ids:
                v = np.asarray(self.vectors, dtype="f") @ q
                for i, idx in enumerate(np.argsort(-v)[:14]):
                    if v[idx] > 0.66:
                        boost(self.ids[int(idx)], 0.92 / (2 + i))
        except Exception:
            self.lag = True
        for i in [*ranked]:
            row = self.entry(i)
            if row:
                if row[1] in ("task", "steer", "answer"):
                    boost(i, 0.075)
                if row[1] == "oral":
                    boost(i, -0.18)  # Prefer the tool or worker over a later paraphrase.
                if words:
                    hit = len(set(words) & set(norm(row[2]).split()))
                    boost(i, hit / len(words) * 0.55)
        selected = sorted(ranked, key=lambda i: -ranked[i])[:n]
        if selected and len(selected) < n:
            selected += list(range(max(1, selected[0] - 1), min(self.last, selected[0] + 1) + 1))
        return [v for i in dict.fromkeys(selected) if (v := self.entry(i))]

    async def context(self, text, deep=False):
        rows = await self.find(text, 10 if deep else 4)
        rank = {row[0]: i for i, row in enumerate(rows)}
        if self.last:
            tail = self.db.execute(
                "select rowid,role,note,topic from entries where role!='event' order by rowid desc limit ?",
                (5 if deep else 3,),
            ).fetchall()
            # A request like "run the test and tell me the color" can rank
            # highly while its short answer has no matching words at all.
            # Pair by job, never by title or proximity to an unrelated tool.
            evidence = {r[0]: r for r in rows + tail}
            # Select by relevance before rendering chronologically. A paired
            # answer shares the rank of the request even if it matches no word.
            linked = []
            for i in evidence:
                if ref := self.replies.get(i):
                    linked.append(ref)
                    if i in rank and ref.row:
                        rank[ref.row] = min(rank[i], rank.get(ref.row, rank[i]))
            for ref in [*linked, *self.latest]:
                if ref.row and ref.row not in evidence:
                    if row := self.entry(ref.row):
                        evidence[ref.row] = row
            rows = sorted(evidence.values())
        return [
            {
                "n": i,
                "source": FRENCH[k],
                "rank": rank.get(i, len(rank)),
                "fait": clip(v, 520 if deep or k == "visible" and i in rank else 200),
                **({"task": topic} if topic else {}),
            }
            for i, k, v, topic in rows
        ]

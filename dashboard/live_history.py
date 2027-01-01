"""User-visible Live history only. No audio, prompts, tool inputs or diagnostic data."""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import sqlite3
import time

ID = re.compile(r"[0-9a-f]{32}")
PAGE = 150


def visible(event):
    """Project to a display record, not a replayable request."""
    kind = event.get("k")
    if kind not in {
        "user",
        "receipt",
        "part",
        "correction",
        "boundary",
        "updated",
        "tool",
        "file",
        "result",
        "note",
        "mode",
        "error",
    }:
        return None
    data = {"k": kind}
    for key in (
        "id",
        "text",
        "name",
        "role",
        "label",
        "ok",
        "voice",
        "ref",
        "unconfirmed",
        "replaces",
    ):
        value = event.get(key)
        if isinstance(value, str):
            data[key] = value[:8192]
        elif isinstance(value, (bool, int)):
            data[key] = value
    return data


def append(rows, event):
    """Coalesce adjacent token deltas for the same speaker and turn. A sentence that completes an unfinished one
    takes its place: a restored page shows one bubble, as the live page did."""
    if event["k"] == "user" and isinstance(event.get("replaces"), int):
        # rows is a list here and a bounded deque in the session channel (servers/live/channel.py): no slicing
        for old in [r for r in rows if r["k"] == "user" and r.get("id") == event["replaces"]]:
            rows.remove(old)
    if rows and event["k"] == "part" and rows[-1]["k"] == "part":
        last = rows[-1]
        if (event.get("id"), event.get("role")) == (last.get("id"), last.get("role")):
            text = last.get("text", "") + event.get("text", "")
            if len(text) <= 8192:
                rows[-1] = {**last, "text": text}
                return
    rows.append(event)


class History:
    def __init__(self, home):
        self.home = home
        self.path = home / "history.sqlite3"

    @contextlib.contextmanager
    def connect(self, *, create=False):
        if create:
            self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
            with contextlib.suppress(FileExistsError):
                os.close(os.open(self.path, os.O_EXCL | os.O_CREAT | os.O_RDWR, 0o600))
        if self.path.is_symlink() or not self.path.is_file():
            raise FileNotFoundError("Live history unavailable")
        with contextlib.closing(
            sqlite3.connect(self.path.as_uri() + "?mode=rw", timeout=3, uri=True)
        ) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            if create:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS conversations (
                        id TEXT PRIMARY KEY, started INTEGER NOT NULL, voice TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS entries (
                        n INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                        event TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS by_session ON entries(session,n);
                """)
            with db:
                yield db

    def write(self, conversation, started, voice, events):
        if not events:
            return
        with self.connect(create=True) as db:
            db.execute(
                "INSERT OR IGNORE INTO conversations VALUES (?,?,?)",
                (conversation, started, voice),
            )
            db.executemany(
                "INSERT INTO entries(session,event) VALUES (?,?)",
                ((conversation, json.dumps(ev, ensure_ascii=False)) for ev in events),
            )

    def list(self, offset=0):
        if not self.path.exists():
            return {"sessions": [], "more": False}
        if type(offset) is not int or offset < 0 or offset > 10000000:
            raise ValueError("Invalid history page")
        with self.connect() as db:
            records = db.execute(
                "SELECT id,started,voice FROM conversations ORDER BY started DESC,id DESC LIMIT 51 OFFSET ?",
                (offset,),
            ).fetchall()
        return {
            "sessions": [
                {"id": i, "started": at, "voice": voice}
                for i, at, voice in records[:50]
            ],
            "more": len(records) > 50,
        }

    def page(self, ident, after=0):
        if (
            not isinstance(ident, str)
            or not ID.fullmatch(ident)
            or type(after) is not int
            or not 0 <= after < 2**63
        ):
            raise ValueError("Invalid conversation")
        with self.connect() as db:
            rows = db.execute(
                "SELECT n,event FROM entries WHERE session=? AND n>? ORDER BY n LIMIT ?",
                (ident, after, PAGE + 1),
            ).fetchall()
        return {
            "entries": [json.loads(e) for _, e in rows[:PAGE]],
            "next": rows[PAGE - 1][0] if len(rows) > PAGE else None,
        }

    def forget(self, ident):
        if not isinstance(ident, str) or not ID.fullmatch(ident):
            raise ValueError("Invalid conversation")
        with self.connect() as db:
            deleted = db.execute(
                "DELETE FROM conversations WHERE id=?", (ident,)
            ).rowcount
        return {"deleted": deleted == 1}


class Writer:
    """Bounded, asynchronous writes outside the realtime audio loop."""

    def __init__(self, home, voice):
        self.history = History(home)
        self.id = secrets.token_hex(16)
        self.started = int(time.time())
        self.voice = voice
        self.pending = []
        self.failed = False

    def add(self, event):
        if len(self.pending) < 512:
            append(self.pending, event)
        else:
            self.failed = True

    async def flush(self):
        import asyncio

        if not self.pending:
            return
        chunk, self.pending = self.pending, []
        try:
            await asyncio.to_thread(
                self.history.write, self.id, self.started, self.voice, chunk
            )
        except (OSError, ValueError, sqlite3.Error):
            self.failed = True

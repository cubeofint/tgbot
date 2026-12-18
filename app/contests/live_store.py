"""Local SQLite backend for live draws. One connection per event loop."""
import json
import secrets
import sqlite3

from app.contests import rules


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS live_runs (
    run INTEGER PRIMARY KEY,
    actor INTEGER NOT NULL,
    config TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    results TEXT
);
CREATE TABLE IF NOT EXISTS live_entries (
    run INTEGER NOT NULL REFERENCES live_runs(run),
    ticket INTEGER NOT NULL,
    uid TEXT NOT NULL,
    player TEXT NOT NULL,
    excluded INTEGER NOT NULL DEFAULT 0,
    inviter INTEGER,
    code TEXT NOT NULL UNIQUE,
    PRIMARY KEY (run, ticket),
    UNIQUE (run, uid),
    UNIQUE (run, player),
    FOREIGN KEY (run, inviter) REFERENCES live_entries(run, ticket)
);
"""


class LocalStore:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    async def create(self, run: int, actor: int, config: dict):
        with self.db:
            raw = json.dumps(config)
            inserted = self.db.execute("""
                INSERT INTO live_runs(run, actor, config) VALUES(?,?,?)
                ON CONFLICT(run) DO NOTHING""", (run, actor, raw))
            if not inserted.rowcount:
                row = self.db.execute("SELECT actor, config FROM live_runs WHERE run=?",
                                      (run,)).fetchone()
                if actor != row["actor"] or json.loads(row["config"]) != json.loads(raw):
                    raise ValueError("Run already exists with different actor or configuration")

    async def load(self, run):
        row = self.db.execute("SELECT config FROM live_runs WHERE run=?", (run,)).fetchone()
        return json.loads(row["config"]) if row else None

    async def owner(self, run: int) -> int | None:
        row = self.db.execute("SELECT actor FROM live_runs WHERE run=?", (run,)).fetchone()
        return row["actor"] if row else None

    async def paused(self, run: int) -> bool | None:
        row = self.db.execute("SELECT paused FROM live_runs WHERE run=?", (run,)).fetchone()
        return bool(row["paused"]) if row else None

    def _active(self, run):
        return self.db.execute("""
            SELECT actor, config FROM live_runs
            WHERE run=? AND paused=0 AND results IS NULL""", (run,)).fetchone()

    async def register(self, run: int, uid: str, player: str, now: int,
                       code: str | None = None) -> int | str:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self._active(run)
            if not row:
                return "closed"
            config = json.loads(row["config"])
            if not config["start"] <= now < config["end"]:
                return "closed"
            if any(not isinstance(s, str) or not s.strip() for s in (uid, player)):
                return "unlinked"
            old = self.db.execute("""
                SELECT ticket, uid, player, excluded FROM live_entries
                WHERE run=? AND (uid=? OR player=?)""", (run, uid, player)).fetchone()
            if old:
                if old["uid"] != uid or old["player"] != player:
                    return "conflict"
                return "excluded" if old["excluded"] else old["ticket"]
            return self.db.execute("""
                INSERT INTO live_entries(run, ticket, uid, player, inviter, code)
                SELECT ?, coalesce(max(ticket),0)+1, ?, ?,
                       (SELECT ticket FROM live_entries WHERE run=? AND code=? AND excluded=0), ?
                FROM live_entries WHERE run=? RETURNING ticket""",
                (run, uid, player, run, code, secrets.token_urlsafe(18), run)).fetchone()[0]

    def _entries(self, run):
        rows = self.db.execute("""
            SELECT ticket, uid, player, excluded, inviter, code
            FROM live_entries WHERE run=? ORDER BY ticket""", (run,))
        return [dict(row, excluded=bool(row["excluded"])) for row in rows]

    async def entries(self, run):
        return self._entries(run)

    async def save(self, run, actor, now, expected: list[dict], results: dict, *, guard=None, seal=None) -> bool:
        # Acquire the writer lock before checking the snapshot across both tables.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self._active(run)
            if not row or actor != row["actor"] or now < json.loads(row["config"])["end"]:
                return False
            if self._entries(run) != expected or (guard and not guard()):
                return False
            self.db.execute("UPDATE live_runs SET results=? WHERE run=?",
                            (json.dumps(results), run))
            # The journal can share this file. Pass our writer so the cutoff and
            # draw commit together and no second writer blocks on our own lock.
            if seal:
                seal(self.db)
        return True

    async def result(self, run):
        row = self.db.execute("SELECT results FROM live_runs WHERE run=?", (run,)).fetchone()
        return json.loads(row["results"]) if row and row["results"] is not None else None

    async def resolve(self, code):
        row = self.db.execute("SELECT run FROM live_entries WHERE code=?", (code,)).fetchone()
        return row["run"] if row else None

    async def due(self, now) -> list[tuple[int, int]]:
        rows = self.db.execute("""
            SELECT run, actor, config FROM live_runs
            WHERE paused=0 AND results IS NULL ORDER BY run""")
        due = []
        for run, actor, raw in rows:
            config = json.loads(raw)
            if (config.get("mode") == "Автоматически" and config["end"] <= now
                    and not rules.manual(config)):
                due.append((run, actor))
        return due

    async def exclude(self, run, actor, ticket, value: bool) -> bool:
        with self.db:
            return self.db.execute("""
                UPDATE live_entries SET excluded=? WHERE run=? AND ticket=?
                AND EXISTS (SELECT 1 FROM live_runs WHERE run=? AND actor=? AND results IS NULL)
                """, (value, run, ticket, run, actor)).rowcount == 1

    async def pause(self, run, actor, value: bool) -> bool:
        with self.db:
            return self.db.execute("""
                UPDATE live_runs SET paused=? WHERE run=? AND actor=? AND results IS NULL
                """, (value, run, actor)).rowcount == 1

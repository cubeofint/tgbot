"""Pending player intents, durable before dispatch. One consumer process per state file."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Intent:
    uid: str
    payload: str
    run: int
    at: float
    attempts: int


class Intake:
    def __init__(self, db, now):
        self.db = db
        self.now = now
        db.executescript("""
        CREATE TABLE IF NOT EXISTS contest_intake(
            uid TEXT NOT NULL, payload TEXT NOT NULL, run INTEGER NOT NULL,
            at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL,
            PRIMARY KEY(uid, payload));
        CREATE INDEX IF NOT EXISTS intake_due ON contest_intake(due);
        CREATE INDEX IF NOT EXISTS intake_run ON contest_intake(run, at);
        """)

    def get(self, uid, payload):
        row = self.db.execute("""SELECT uid,payload,run,at,attempts
            FROM contest_intake WHERE uid=? AND payload=?""", (uid, payload)).fetchone()
        return Intent(*row) if row else None

    def accept(self, uid, payload, run, at):
        # A duplicate never overwrites the original timestamp or the retry state.
        with self.db:
            self.db.execute("""INSERT OR IGNORE INTO contest_intake(uid,payload,run,at,due)
                VALUES(?,?,?,?,?)""", (uid, payload, run, at, self.now()))
            if run and payload.startswith("co_ref_"):
                self.db.execute("""UPDATE contest_intake SET run=?
                    WHERE uid=? AND payload=? AND run=0""", (run, uid, payload))
            return self.get(uid, payload)

    def defer(self, intent):
        delay = min(60, 2 ** min(6, intent.attempts + 1))
        with self.db:
            self.db.execute("""UPDATE contest_intake SET due=?, attempts=attempts+1
                WHERE uid=? AND payload=? AND at=?""",
                (self.now() + delay, intent.uid, intent.payload, intent.at))

    def done(self, intent):
        with self.db:
            self.db.execute("DELETE FROM contest_intake WHERE uid=? AND payload=? AND at=?",
                            (intent.uid, intent.payload, intent.at))

    def count(self, run, end=None):
        # An unresolved referral can belong to any open contest.
        return self.db.execute("""SELECT COUNT(*) FROM contest_intake
            WHERE run IN (0,?) AND at < ?""", (run, end if end is not None else 2**62)).fetchone()[0]

    def due(self, limit):
        rows = self.db.execute("""SELECT uid,payload,run,at,attempts FROM contest_intake
            WHERE due<=? ORDER BY due,rowid LIMIT ?""", (self.now(), limit))
        return [Intent(*row) for row in rows]

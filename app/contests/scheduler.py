"""Poll local demo runs. The panel owns the final checks and draw transaction."""
import json
import sqlite3

from app.contests import rules

SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_retries(
 run INTEGER PRIMARY KEY, retry_at REAL NOT NULL);
CREATE TRIGGER IF NOT EXISTS clear_demo_retry
AFTER UPDATE OF winners ON runs WHEN NEW.winners IS NOT NULL
BEGIN
 DELETE FROM demo_retries WHERE run=NEW.id;
END;
"""

RETRY_SECONDS = 60


def tick(panel) -> list[tuple[int, str]]:
    """Scan all eligible runs, including overdue ones from a previous session."""
    if not panel.demo or not isinstance(panel.db, sqlite3.Connection):
        return []
    now = panel.now()
    # Release the read cursor before finish_due starts its own transaction.
    rows = panel.db.execute("""
        SELECT r.id, r.data FROM runs r
        LEFT JOIN demo_retries t ON t.run=r.id
        WHERE r.winners IS NULL AND r.paused=0
          AND (t.retry_at IS NULL OR t.retry_at<=?)
        ORDER BY r.id""", (now,)).fetchall()
    results = []
    for run, data in rows:
        try:
            d = json.loads(data)
            if d.get("mode") != "Автоматически" or d["end"] > now or rules.manual(d):
                continue
            status = panel.finish_due(run)
        except Exception:
            # A corrupt record or failed check must not stop other draws.
            status = "error"
        if status in ("blocked", "error"):
            try:
                with panel.write():
                    panel.db.execute("""
                        INSERT INTO demo_retries(run,retry_at)
                        SELECT id,? FROM runs WHERE id=? AND winners IS NULL
                        ON CONFLICT(run) DO UPDATE SET retry_at=excluded.retry_at""",
                        (panel.now() + RETRY_SECONDS, run))
            except sqlite3.Error:
                status = "error"
        results.append((run, status))
    return results

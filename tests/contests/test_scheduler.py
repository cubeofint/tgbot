import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.contests.panel import Panel
from app.contests.scheduler import tick


class Scheduler(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "demo.sqlite"
        self.now = 1800000000
        self.panel = Panel(self.path, lambda: self.now, demo=True)
        self.addCleanup(lambda: self.panel.close())

    def reopen(self):
        self.panel.close()
        self.panel = Panel(self.path, lambda: self.now, demo=True)

    def add_run(self, paused=False, **changes):
        data = dict(title="Тест", mode="Автоматически", start=self.now-300,
                    end=self.now, prizes=["VIP"], groups=[], account=True, extra="")
        data.update(changes)
        with self.panel.write():
            return self.panel.db.execute(
                "INSERT INTO runs(actor,data,paused) VALUES(1,?,?)",
                (json.dumps(data), paused)).lastrowid

    def test_only_automatic_without_manual_checks(self):
        self.add_run(mode="Вручную")
        self.add_run(criteria={"repost": True})
        self.add_run(extra="Проверить фото")
        paused = self.add_run(paused=True)
        future = self.add_run(end=self.now+1)
        with patch.object(self.panel, "finish_due", return_value="finished") as finish:
            self.assertEqual(tick(self.panel), [])
            finish.assert_not_called()
        with self.panel.write():
            self.panel.db.execute("UPDATE runs SET paused=0 WHERE id=?", (paused,))
        self.assertEqual(tick(self.panel), [(paused, "finished")])
        self.now += 1
        self.assertEqual(tick(self.panel), [(future, "finished")])

    def test_restart_and_retry_without_duplicate_draw(self):
        run = self.add_run(end=self.now+1)
        with self.panel.write():
            self.panel.db.execute(
                "INSERT INTO tickets(run,ticket,uid,player,joined) VALUES(?,1,'42','Player',?)",
                (run, self.now))
            self.panel.db.execute(
                "INSERT INTO demo_conditions(run,ticket,scenario) VALUES(?,1,'error')", (run,))
        self.now += 100
        self.reopen()
        self.assertEqual(tick(self.panel), [(run, "blocked")])
        self.reopen()
        with self.panel.write():
            self.panel.db.execute("DELETE FROM demo_conditions WHERE run=?", (run,))
        self.now += 59
        self.assertEqual(tick(self.panel), [])
        self.now += 1
        self.assertEqual(tick(self.panel), [(run, "finished")])
        self.reopen()
        self.assertEqual(tick(self.panel), [])
        self.assertEqual(self.panel.db.execute("SELECT winners FROM runs").fetchone()[0], "[1]")
        self.assertEqual(self.panel.db.execute("SELECT * FROM demo_retries").fetchall(), [])

    def test_failure_does_not_starve_later_runs(self):
        failed = self.add_run()
        later = self.add_run()
        finish = self.panel.finish_due

        def faulty(run):
            if run == failed:
                raise RuntimeError("offline")
            return finish(run)

        with patch.object(self.panel, "finish_due", faulty):
            self.assertEqual(tick(self.panel), [(failed, "error"), (later, "finished")])
        self.assertEqual(tick(self.panel), [])
        self.now += 60
        self.assertEqual(tick(self.panel), [(failed, "finished")])

    def test_non_demo_is_inert(self):
        self.add_run()
        other = Panel(self.path, lambda: self.now)
        self.addCleanup(other.close)
        self.assertEqual(tick(other), [])

    def test_bad_json_is_isolated_and_throttled(self):
        broken = self.add_run()
        with self.panel.write():
            self.panel.db.execute("UPDATE runs SET data='{' WHERE id=?", (broken,))
        valid = self.add_run()
        self.assertEqual(tick(self.panel), [(broken, "error"), (valid, "finished")])
        self.assertEqual(tick(self.panel), [])

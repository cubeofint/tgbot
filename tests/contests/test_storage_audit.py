"""Storage fault injection. PostgreSQL cases use the disposable local CI cluster."""
import asyncio
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.contests.live_store import LocalStore
from app.contests.pg_store import PgStore
from tests.contests import test_pg_recheck as stand
from tests.contests.test_pg_store import PoolDouble


async def exercise_races(case, store, count):
    case.assertIsNone(await store.owner(1))
    case.assertIsNone(await store.paused(1))
    await store.create(1, 5, dict(start=10, end=20))
    case.assertEqual(await store.owner(1), 5)
    case.assertIs(await store.paused(1), False)
    # Three concurrent attempts for every identity, without assuming insertion order.
    ids = list(range(count)) * 3
    results = await asyncio.gather(*(
        store.register(1, str(uid), f"player-{uid}", 19) for uid in ids
    ))
    by_id = dict(zip(ids, results))
    case.assertEqual(sorted(by_id.values()), list(range(1, count + 1)))
    case.assertEqual(results, [by_id[uid] for uid in ids])
    case.assertEqual(len(await store.entries(1)), count)
    case.assertEqual(await store.register(1, "new", "player-1", 19), "conflict")
    case.assertEqual(await store.register(1, "1", "other", 19), "conflict")

    before = await store.entries(1)
    case.assertTrue(await store.pause(1, 5, True))
    case.assertFalse(await store.pause(1, 6, False))
    case.assertIs(await store.paused(1), True)
    case.assertEqual(await store.register(1, "late", "late", 19), "closed")
    case.assertFalse(await store.save(1, 5, 20, before, {"winners": [1]}))
    case.assertTrue(await store.pause(1, 5, False))
    case.assertIs(await store.paused(1), False)
    case.assertTrue(await store.exclude(1, 5, 1, True))
    case.assertFalse(await store.save(1, 5, 20, before, {"winners": [1]}))
    case.assertIsNone(await store.result(1))

    rows = await store.entries(1)
    draws = [{"winners": [i]} for i in range(2, 10)]
    saved = await asyncio.gather(*(store.save(1, 5, 20, rows, out) for out in draws))
    case.assertEqual(sum(saved), 1)
    case.assertEqual(await store.result(1), draws[saved.index(True)])
    case.assertFalse(await store.exclude(1, 5, 1, False))
    case.assertFalse(await store.pause(1, 5, True))


class StorageAudit(unittest.IsolatedAsyncioTestCase):
    async def test_sqlite_seal_failure_rolls_back_both_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "contest.sqlite"
            s = LocalStore(path)
            try:
                await s.create(1, 5, dict(start=10, end=20))
                s.db.execute("CREATE TABLE sealed_runs(run INTEGER PRIMARY KEY)")

                def fail(conn=None):
                    if conn is not None:
                        conn.execute("INSERT INTO sealed_runs VALUES (1)")
                    raise sqlite3.OperationalError("simulated journal failure")

                with self.assertRaises(sqlite3.OperationalError):
                    await s.save(1, 5, 20, [], {"winners": []}, seal=fail)
            finally:
                s.close()
            s = LocalStore(path)
            try:
                self.assertIsNone(await s.result(1))
                self.assertEqual(s.db.execute("SELECT COUNT(*) FROM sealed_runs").fetchone()[0], 0)
                self.assertTrue(await s.save(1, 5, 20, [], {"winners": []},
                                             seal=lambda c: c.execute("INSERT INTO sealed_runs VALUES (1)")))
                self.assertEqual(s.db.execute("SELECT COUNT(*) FROM sealed_runs").fetchone()[0], 1)
            finally:
                s.close()

    async def test_high_volume_and_stale_draw_sqlite(self):
        store = LocalStore(":memory:")
        self.addCleanup(store.close)
        await exercise_races(self, store, 100)

    async def test_high_volume_and_stale_draw_postgres_double(self):
        pool = PoolDouble()
        self.addCleanup(pool.db.close)
        await exercise_races(self, PgStore(pool), 100)


@unittest.skipUnless(stand.DSN, "requires disposable PostgreSQL")
class StoragePostgresAudit(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = stand.PostgresRecheck.asyncSetUp
    wait_for_update = stand.PostgresRecheck.wait_for_update

    async def test_high_volume_and_fault_recovery(self):
        store = PgStore(self.pool)
        await exercise_races(self, store, 100)
        await store.create(2, 5, dict(start=10, end=20))
        await store.register(2, "101", "player", 11)
        rows = await store.entries(2)
        result = {"winners": [1]}

        def fail_seal():
            raise sqlite3.OperationalError("simulated failure after UPDATE")

        with self.assertRaises(sqlite3.OperationalError):
            await store.save(2, 5, 21, rows, result, seal=fail_seal)
        self.assertIsNone(await store.result(2))
        # Stop the task during the SQL write, then prove no row locks or results leaked.
        async with self.pool.acquire() as blocker:
            async with blocker.transaction():
                await blocker.execute("LOCK TABLE coint_v3.runs IN SHARE MODE")
                task = asyncio.create_task(store.save(2, 5, 21, rows, result))
                try:
                    await self.wait_for_update(blocker.get_server_pid(), task)
                finally:
                    task.cancel()
                    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 8)
                self.assertTrue(task.cancelled())
        self.assertIsNone(await store.result(2))
        self.assertTrue(await asyncio.wait_for(store.save(2, 5, 21, rows, result), 8))
        self.assertEqual(await store.result(2), result)

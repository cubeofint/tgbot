"""Reproduce the final UPDATE race against an isolated, opt-in PostgreSQL database."""
import asyncio
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from app.contests.bridge import Bridge
from app.contests.coint_api import CointClient
from app.contests.pg_store import PgStore
from app.contests.rehearsal import FixtureBot, FixtureSite, comment, default_config, role
from tests.contests.test_pg_stand import DSN


@unittest.skipUnless(DSN, "set CONTESTS_TEST_PG_DSN for a disposable PostgreSQL server")
class PostgresRecheck(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import asyncpg

        url = urlsplit(DSN)
        self.assertIn(url.hostname, {"127.0.0.1", "localhost", "::1"})
        self.assertFalse(url.query or url.fragment)
        name = "contest_recheck_" + secrets.token_hex(10)
        admin = await asyncpg.connect(DSN)
        self.addAsyncCleanup(admin.close)
        await admin.execute("CREATE DATABASE " + name)
        self.addAsyncCleanup(admin.execute, "DROP DATABASE " + name)
        test_url = url._replace(path="/" + name).geturl()
        self.pool = await asyncpg.create_pool(test_url, min_size=3, max_size=5)
        self.addAsyncCleanup(self.pool.close)
        self.assertEqual(await self.pool.fetchval("SELECT current_database()"), name)
        ddl = Path(__file__).resolve().parents[2] / "app/contests/schema_v3.sql"
        await self.pool.execute(ddl.read_text(encoding="utf-8"))

    async def wait_for_update(self, blocker, draw):
        # Observe from a separate session so pg_stat_activity is fresh on each poll.
        sql = """SELECT EXISTS (
            SELECT 1 FROM pg_locks l JOIN pg_stat_activity a USING (pid)
            WHERE l.database = (SELECT oid FROM pg_database WHERE datname=current_database())
              AND l.relation = 'coint_v3.runs'::regclass
              AND l.mode = 'RowExclusiveLock' AND NOT l.granted
              AND $1::integer = ANY(pg_blocking_pids(l.pid))
              AND a.state = 'active' AND a.query ILIKE '%UPDATE coint_v3.runs SET results%'
        )"""
        async with asyncio.timeout(8):
            while not await self.pool.fetchval(sql, blocker):
                if draw.done():
                    self.fail(f"Draw ended before the UPDATE lock: {draw.result()}")
                await asyncio.sleep(.01)

    async def test_reply_during_blocked_update(self):
        for run, (auto, required) in enumerate(
                [(False, True), (False, False), (True, True), (True, False)], 1):
            with self.subTest(auto=auto, required=required), TemporaryDirectory() as tmp:
                store = PgStore(self.pool)
                site = FixtureSite()
                site.unlinked.clear()
                client = CointClient("https://example.invalid/lookup", "fixture", site.post)
                now = 100
                b = Bridge(Path(tmp) / "state.db", store, client, FixtureBot(), "local_bot",
                           "https://example.invalid/profile", role, now=lambda: now,
                           delivery=True, channels={-100: {1}})
                try:
                    cfg = dict(default_config(), start=80, end=200, prizes=["VIP"],
                               mode="Автоматически" if auto else "Вручную",
                               criteria={"comment": True} if required else {},
                               bonuses={} if required else {"comment": 2})
                    await b.stage(run, 1, cfg)
                    post = (await b.post(run, 1))[-1]
                    self.assertEqual((await b.engine.join(run, "101"))["ticket"], 1)
                    now = 211

                    async def finish():
                        if auto:
                            return (await b.engine.tick()).get(run)
                        return await b.finish(run, 1)

                    async with self.pool.acquire() as lock:
                        async with lock.transaction():
                            await lock.execute("LOCK TABLE coint_v3.runs IN SHARE MODE")
                            draw = asyncio.create_task(finish())
                            try:
                                await self.wait_for_update(lock.get_server_pid(), draw)
                                msg = comment(101, post, 199)
                                self.assertTrue(b.record(msg))
                                self.assertFalse(b.record(msg))
                                self.assertTrue(await b.comment(run, "101"))
                            except BaseException:
                                draw.cancel()
                                await asyncio.gather(draw, return_exceptions=True)
                                raise
                    status = await asyncio.wait_for(draw, 8)
                    if status != "finished":
                        self.assertIn(status, {"blocked", "skipped"})
                        self.assertIsNone(await store.result(run))
                        self.assertEqual(await finish(), "finished")
                    result = await store.result(run)
                    self.assertEqual(result["winners"], [1])
                    detail = result["details"]["1"]
                    self.assertEqual(detail["reason"], "ok")
                    self.assertEqual(detail["weight"], 1 if required else 3)
                    self.assertEqual(detail["bonus"], {} if required else {"comment": 2})
                    self.assertEqual(await b.finish(run, 1), "skipped")
                    self.assertNotIn(run, await b.engine.tick())
                    self.assertEqual(await store.result(run), result)
                finally:
                    b.close()

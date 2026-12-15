"""Only create/drop a new randomly named DB on an explicitly enabled local test server."""
import asyncio
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from urllib.parse import urlsplit

from app.contests.pg_store import PgStore
from app.contests.bridge import Bridge
from app.contests.coint_api import CointClient
from app.contests.rehearsal import FixtureBot, FixtureSite, comment, default_config, role

DSN = os.getenv("CONTESTS_TEST_PG_DSN")


@unittest.skipUnless(DSN, "set CONTESTS_TEST_PG_DSN for a disposable PostgreSQL server")
class Stand(unittest.IsolatedAsyncioTestCase):
    async def test_real_postgres_concurrency_restart_and_draw(self):
        import asyncpg

        url = urlsplit(DSN)
        self.assertIn(url.hostname, {"127.0.0.1", "localhost", "::1"})
        self.assertFalse(url.query or url.fragment)
        name = "contest_test_" + secrets.token_hex(10)
        admin = await asyncpg.connect(DSN)
        self.addAsyncCleanup(admin.close)
        await admin.execute("CREATE DATABASE " + name)
        self.addAsyncCleanup(admin.execute, "DROP DATABASE " + name)
        test_url = url._replace(path="/" + name).geturl()
        pool = await asyncpg.create_pool(test_url, min_size=1, max_size=6)
        self.addAsyncCleanup(pool.close)
        ddl = Path(__file__).resolve().parents[2] / "app/contests/schema_v3.sql"
        await pool.execute(ddl.read_text(encoding="utf-8"))
        store = PgStore(pool)
        bot, site = FixtureBot(), FixtureSite()
        site.unlinked.clear()
        client = CointClient("https://example.invalid/lookup", "fixture", site.post)
        now = 100
        with TemporaryDirectory() as tmp:
            def open_bridge():
                return Bridge(Path(tmp) / "state.db", store, client, bot, "local_bot",
                              "https://example.invalid/profile", role, now=lambda: now,
                              delivery=True, channels={-100: {1}})

            b = open_bridge()
            try:
                await b.stage(7, 1, dict(default_config(), start=80, end=200))
                post = (await b.post(7, 1))[-1]
                same = await asyncio.gather(*(b.engine.join(7, "101") for _ in range(4)))
                self.assertEqual([x["ticket"] for x in same], [1] * 4)
                await store.pause(7, 1, True)
                self.assertEqual((await b.engine.join(7, "102"))["status"], "closed")
                self.assertTrue((await store.runs_for(1, 0))[0]["paused"])
                await store.pause(7, 1, False)
                await asyncio.gather(*(b.engine.join(7, str(i), same[0]["code"])
                                       for i in range(102, 106)))
                self.assertEqual((await store.runs_for(1, 0))[0]["total"], 5)
                self.assertFalse(await store.runs_for(2, 0))
            finally:
                b.close()
            store = PgStore(pool)
            b = open_bridge()
            try:
                b.interrupt()
                now = 201
                self.assertTrue(b.record(comment(101, post, 199)))
                now = 215
                self.assertEqual(await b.finish(7, 1), "blocked")
                self.assertTrue(await b.review(7, 1))
                manual, auto = await asyncio.gather(b.finish(7, 1), b.engine.tick())
                self.assertEqual([manual, auto.get(7)].count("finished"), 1)
                result = await store.result(7)
                self.assertEqual(result["details"]["1"]["bonus"]["comment"], 1)
                self.assertEqual((await store.runs_for(1, 0))[0]["winners"], result["winners"])
                self.assertEqual(await b.finish(7, 1), "skipped")
                await store.create(8, 1, dict(default_config(), start=80, end=200))
                saved = await asyncio.gather(*(store.save(8, 1, now, [], {"winners": []})
                                               for _ in range(2)))
                self.assertEqual(sum(saved), 1)
            finally:
                b.close()

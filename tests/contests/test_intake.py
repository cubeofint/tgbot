"""Durable intake at the real adapter boundary, with a controllable clock."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace as NS

from app.contests.bridge import Bridge
from app.contests.rehearsal import event
from tests.contests import test_pg_recheck as stand
from app.contests.work import Work
from tests.contests import test_integration as integration
from tests.contests.test_queue_review import handler, private, Stop


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = integration.Flow.asyncSetUp

    async def prepare(self):
        await self.b.stage(7, 1, dict(self.config, criteria={}, bonuses={"friends": 1}))
        self.clock = 199

    async def dispatch(self, uid, payload="co_7"):
        call = handler(self.b)
        with self.assertRaises(Stop):
            await call(private(uid, "/start " + payload), NS(bot=NS(send_message=AsyncMock())))

    async def drain(self):
        async with asyncio.timeout(8):
            while self.b.work.pending or self.b.work.notices:
                await asyncio.sleep(.001)

    async def restart(self):
        await self.b.work.shutdown()
        path = self.b.db.execute("PRAGMA database_list").fetchone()[2]
        self.b.close()
        self.b = Bridge(path, self.store, self.client, self.bot, "example_contest_bot",
                        "https://example.invalid/profile", self.b.role, now=lambda: self.clock)
        self.addCleanup(self.b.close)
        self.addAsyncCleanup(self.b.work.shutdown)
        self.b.interrupt()

    async def test_site_failure_blocks_both_draws_and_preserves_original_time(self):
        await self.prepare()
        self.site.fail = True
        self.assertEqual((await self.b.engine.join(7, "101"))["status"], "retry")
        self.clock = 211
        self.assertFalse(await self.b.review(7, 1))
        self.assertEqual(await self.b.finish(7, 1), "blocked")
        self.assertEqual(await self.b.engine.tick(), {7: "blocked"})
        self.site.fail = False
        self.b.retry_pending()
        await self.drain()
        self.assertEqual(self.b.intake.count(7), 0)
        self.assertEqual(await self.b.engine.tick(), {7: "finished"})
        self.assertEqual((await self.store.result(7))["winners"], [1])

    async def test_recover_active_waiting_and_overflow_after_restart(self):
        await self.prepare()
        self.b.work = Work(limit=1, capacity=2)
        started = asyncio.Event()

        async def hold(*args):
            started.set()
            await asyncio.Event().wait()

        with patch.object(self.b.engine, "identity", hold):
            await self.dispatch(101)
            await asyncio.wait_for(started.wait(), 2)
            for uid in (102, 103, 101):
                await self.dispatch(uid)
            self.assertEqual(self.b.intake.count(7), 3)
            self.clock = 211
            await self.restart()
        self.assertEqual(self.b.intake.count(7), 3)
        self.assertFalse(await self.b.review(7, 1))
        self.assertEqual(await self.b.engine.tick(), {7: "blocked"})
        self.clock = 220
        self.b.retry_pending()
        await self.drain()
        self.assertEqual(sorted(e["uid"] for e in await self.store.entries(7)), ["101","102","103"])
        self.assertEqual(self.b.intake.count(7), 0)
        self.assertTrue(await self.b.review(7, 1))
        self.assertEqual(await self.b.finish(7, 1), "finished")

    async def test_referral_lookup_outage_and_notification_failure(self):
        await self.prepare()
        first = await self.b.engine.join(7, "101")
        with patch.object(self.store, "resolve", side_effect=ConnectionError):
            await self.dispatch(102, "co_ref_" + first["code"])
            await self.drain()
        self.clock = 212
        self.assertEqual(await self.b.finish(7, 1), "blocked")
        with patch.object(self.bot, "send_message", side_effect=TimeoutError):
            self.b.retry_pending()
            await self.drain()
        self.assertEqual(self.b.intake.count(7), 0)
        self.assertEqual((await self.store.entries(7))[1]["inviter"], 1)
        self.assertEqual(await self.b.finish(7, 1), "finished")
        self.assertEqual((await self.store.result(7))["details"]["1"]["weight"], 2)

    async def test_database_lost_ack_manual_retry_no_duplicate(self):
        await self.prepare()
        register = self.store.register

        async def lost(*args):
            await register(*args)
            raise ConnectionError

        with patch.object(self.store, "register", lost):
            await self.dispatch(101)
            await self.drain()
        self.assertEqual(self.b.intake.count(7), 1)
        self.clock = 211
        await self.dispatch(101)
        await self.drain()
        self.assertEqual(self.b.intake.count(7), 0)
        self.assertEqual(len(await self.store.entries(7)), 1)
        self.assertEqual((await self.b.engine.join(7, "102"))["status"], "closed")

    async def test_no_retry_for_ineligible_or_forged_requests(self):
        await self.prepare()
        self.site.unlinked.add(101)
        await self.dispatch(101)
        await self.dispatch(102, "co_ref_" + "Z" * 24)
        await self.drain()
        bad = private(104, "/start co_7")
        bad.to_dict = lambda: event(105, "/start co_7")
        await handler(self.b)(bad, NS())
        self.assertEqual(self.b.intake.count(7), 0)
        self.assertFalse(await self.store.entries(7))

    async def test_auto_retry_without_auto_draw(self):
        await self.prepare()
        self.site.fail = True
        await self.dispatch(101)
        await self.drain()
        self.assertEqual(self.b.intake.count(7), 1)
        self.site.fail = False
        self.clock = 215
        stop = asyncio.Event()
        task = asyncio.create_task(self.b.retry_loop(stop))
        try:
            async with asyncio.timeout(3):
                while self.b.intake.count(7):
                    await asyncio.sleep(.01)
        finally:
            stop.set()
            await task
            await self.drain()
        self.assertIsNone(await self.store.result(7))
        self.assertEqual(len(await self.store.entries(7)), 1)


    async def test_real_clock_replay_expired_and_paused(self):
        await self.prepare()
        self.site.fail = True
        await self.dispatch(101)
        await self.drain()
        self.site.fail = False
        self.clock = 211
        await self.store.pause(7, 1, True)
        self.b.retry_pending()
        await self.drain()
        self.assertEqual(self.b.intake.count(7), 1)
        await self.store.pause(7, 1, False)
        self.clock += 65
        self.b.retry_pending()
        await self.drain()
        self.assertEqual(self.b.intake.count(7), 0)
        self.assertEqual(len(await self.store.entries(7)), 1)

    async def test_deadline_crossed_during_authorization_prevents_send(self):
        await self.prepare()
        check = self.b.checks._admin_user

        async def late(chat, uid):
            if uid == 1:
                self.clock = 200
            return await check(chat, uid)

        with patch.object(self.b.checks, "_admin_user", late):
            with self.assertRaises(ValueError):
                await self.b.post(7, 1)
        self.assertFalse(self.bot.posts)


@unittest.skipUnless(stand.DSN, "requires disposable PostgreSQL")
class PostgresIntake(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = stand.PostgresRecheck.asyncSetUp

    async def test_restart_after_outage_with_pg_and_sqlite(self):
        from app.contests.pg_store import PgStore
        from app.contests.rehearsal import FixtureBot, FixtureSite, default_config, role
        from app.contests.coint_api import CointClient
        from tempfile import TemporaryDirectory
        from pathlib import Path

        site = FixtureSite()
        site.unlinked.clear()
        site.fail = True
        clock = 199
        store = PgStore(self.pool)
        client = CointClient("https://example.invalid/lookup", "fixture", site.post)

        with TemporaryDirectory() as tmp:
            def create():
                return Bridge(Path(tmp) / "state.db", store, client, FixtureBot(),
                              "example_contest_bot", "https://example.invalid/profile",
                              role, now=lambda: clock)

            first = create()
            try:
                await first.stage(7, 1, dict(default_config(), start=80, end=200,
                                             criteria={}, bonuses={}))
                self.assertEqual((await first.engine.join(7, "101"))["status"], "retry")
            finally:
                first.close()
            clock = 215
            second = create()
            try:
                second.interrupt()
                self.assertFalse(await second.review(7, 1))
                self.assertEqual(await second.engine.tick(), {7: "blocked"})
                site.fail = False
                second.retry_pending()
                async with asyncio.timeout(5):
                    while second.work.pending:
                        await asyncio.sleep(.01)
                self.assertEqual(await self.pool.fetchval(
                    "SELECT joined FROM coint_v3.entries WHERE run=7"), 199)
                self.assertTrue(await second.review(7, 1))
                self.assertEqual(await second.engine.tick(), {7: "finished"})
                self.assertEqual((await store.result(7))["winners"], [1])
            finally:
                await second.work.shutdown()
                second.close()

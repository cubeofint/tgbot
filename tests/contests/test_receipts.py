"""Additional interleavings beyond the three original regression cases."""
import asyncio
from contextlib import asynccontextmanager
import unittest
from unittest.mock import patch

from app.contests.bridge import Bridge
from app.contests.pg_store import PgStore
from app.contests.rehearsal import comment
from tests.contests import test_integration as integration
from tests.contests.test_pg_store import PoolDouble


class Receipts(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = integration.Flow.asyncSetUp

    async def prepare(self, run, required=True):
        cfg = dict(self.config, prizes=["VIP"], criteria={"comment": True} if required else {},
                   bonuses={} if required else {"comment": 2})
        await self.b.stage(run, 1, cfg)
        self.assertEqual((await self.b.engine.join(run, "101"))["ticket"], 1)

    def restart(self):
        path = self.b.db.execute("PRAGMA database_list").fetchone()[2]
        self.b.close()
        self.b = Bridge(path, self.store, self.client, self.bot, "example_contest_bot",
                        "https://example.invalid/profile", self.b.role,
                        now=lambda: self.clock, delivery=True, channels={-100: {1}})
        self.addCleanup(self.b.close)
        self.b.interrupt()

    async def test_parallel_posts_reversed_receipts_and_foreign_comments(self):
        await self.prepare(1)
        await self.prepare(2, required=False)
        gates = [asyncio.Event(), asyncio.Event()]
        visible = [asyncio.Event(), asyncio.Event()]
        send = self.bot.send_message

        async def delay(**kwargs):
            receipt = await send(**kwargs)
            i = receipt.message_id - 1
            visible[i].set()
            await gates[i].wait()
            return receipt

        with patch.object(self.bot, "send_message", delay):
            tasks = []
            try:
                for i in range(2):
                    tasks.append(asyncio.create_task(self.b.post(i + 1, 1)))
                    await asyncio.wait_for(visible[i].wait(), 2)
                self.assertFalse(self.b.db.in_transaction)
                for post in (1, 2, 99):
                    msg = comment(101 if post != 99 else 102, post, 199)
                    msg.message.message_id += post * 100
                    self.assertTrue(self.b.record(msg))
                    self.assertFalse(self.b.record(msg))
                self.assertFalse(self.b.record(comment(103, 1, 200)))
                foreign = comment(104, 1, 150)
                foreign.message.reply_to_message.forward_from_chat.id = -999
                self.assertFalse(self.b.record(foreign))
                self.clock = 211
                self.assertEqual(await self.b.finish(1, 1), "blocked")
                gates[1].set()
                self.assertEqual(await asyncio.wait_for(tasks[1], 2), [2])
                self.assertEqual((await self.b.engine.tick())[2], "finished")
                self.assertIsNone(await self.store.result(1))
            finally:
                for gate in gates:
                    gate.set()
                await asyncio.wait_for(asyncio.gather(*tasks), 2)
        self.assertEqual(await self.b.finish(1, 1), "finished")
        for run in (1, 2):
            result = await self.store.result(run)
            self.assertEqual(result["winners"], [1])
            self.assertEqual(result["details"]["1"]["weight"], 1 if run == 1 else 3)
        self.assertEqual(self.b.db.execute("SELECT COUNT(*) FROM tg_comments").fetchone()[0], 2)
        self.assertEqual(self.b.db.execute("SELECT COUNT(*) FROM early_replies").fetchone()[0], 0)

    async def test_uncertain_receipt_restart_and_reconcile_after_deadline(self):
        await self.prepare(7)

        async def lost(**kwargs):
            self.assertTrue(self.b.record(comment(101, 42, 105)))
            raise TimeoutError

        with patch.object(self.bot, "send_message", lost):
            with self.assertRaises(TimeoutError):
                await self.b.post(7, 1)
        self.restart()
        self.clock = 220
        self.assertEqual(await self.b.finish(7, 1), "blocked")
        with self.assertRaises(ValueError):
            await self.b.review(7, 1)
        self.assertIsNone(await self.store.result(7))
        self.b.publisher.resolve(7, "post", 1, message_id=42)
        self.assertTrue(await self.b.review(7, 1))
        self.assertEqual(await self.b.finish(7, 1), "finished")
        self.assertEqual((await self.store.result(7))["winners"], [1])
        self.assertFalse(self.bot.posts)

    async def test_commit_boundary_and_rollback(self):
        pool = PoolDouble()
        self.addCleanup(pool.db.close)
        self.store = self.b.store = self.b.engine.store = PgStore(pool)
        await self.prepare(7)
        post = (await self.b.post(7, 1))[-1]
        self.clock = 211
        original = pool.transaction
        msg = comment(101, post, 199)

        @asynccontextmanager
        async def failed_commit(**kwargs):
            async with original(**kwargs):
                yield
                self.assertFalse(self.b.record(msg))
                raise ConnectionError("commit interrupted")

        with patch.object(pool, "transaction", failed_commit):
            with self.assertRaises(ConnectionError):
                await self.b.finish(7, 1)
        self.assertIsNone(await self.store.result(7))
        self.assertTrue(self.b.record(msg))
        self.assertEqual(await self.b.finish(7, 1), "blocked")
        self.assertTrue(await self.b.review(7, 1))
        self.assertEqual(await self.b.finish(7, 1), "finished")
        self.restart()
        self.assertFalse(self.b.record(comment(102, post, 198)))
        self.assertEqual((await self.store.result(7))["winners"], [1])
        self.assertFalse(await self.b.review(7, 1))

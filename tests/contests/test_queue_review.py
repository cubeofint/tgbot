"""Regression tests for the shared dispatcher, deadlines and publication policy."""
import asyncio
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from app.contests.bootstrap import channel_access
from app.contests.bridge import install_players
from app.contests.rehearsal import comment, event
from app.contests.work import Work
from tests.contests import test_integration as integration
from tests.contests.test_boundary import Stop


def handler(bridge, console=None):
    app = Mock()
    tg = NS(Update=object, InlineKeyboardMarkup=NS(de_json=lambda raw, bot: raw))
    ext = NS(ApplicationHandlerStop=Stop, TypeHandler=lambda _, callback: callback)
    with patch.dict(sys.modules, {"telegram": tg, "telegram.ext": ext}):
        install_players(app, bridge, console)
    return app.add_handler.call_args.args[0]


def private(uid, text):
    return NS(effective_chat=NS(type="private", id=uid), callback_query=None,
              to_dict=lambda: event(uid, text))


class Queue(unittest.IsolatedAsyncioTestCase):
    async def test_order_limit_duplicate_shutdown(self):
        work = Work(limit=2, capacity=3)
        seen = []
        gate = asyncio.Event()

        async def hold():
            seen.append("first")
            await gate.wait()
            seen.append("released")

        async def next_job():
            seen.append("second")

        self.assertEqual(work.submit(1, "a", 1, hold), "accepted")
        self.assertEqual(work.submit(1, "a", 1, hold), "duplicate")
        work.submit(1, "b", 1, next_job)
        work.submit(2, "c", 1, hold)
        self.assertEqual(work.submit(3, "d", 1, next_job), "full")
        await asyncio.sleep(0)
        self.assertEqual(seen, ["first", "first"])
        gate.set()
        while work.pending:
            await asyncio.sleep(0)
        self.assertEqual(seen[-1], "second")
        gate.clear()
        work.submit(1, "a", 1, hold)
        work.submit(1, "b", 1, next_job)
        await asyncio.sleep(0)
        await work.shutdown()
        self.assertFalse(work.pending or work.active or work.waiting)
        self.assertEqual(seen[-1], "first")

    async def test_slow_api_does_not_hold_dispatcher(self):
        gate, entered = asyncio.Event(), asyncio.Event()

        async def lookup(data):
            entered.set()
            await gate.wait()

        b = NS(work=Work(), now=lambda: 100, record=Mock(), players=NS(handle=lookup))
        self.addAsyncCleanup(b.work.shutdown)
        route = handler(b)
        ctx = NS(bot=NS(send_message=AsyncMock()))
        with self.assertRaises(Stop):
            await asyncio.wait_for(route(private(5, "/link"), ctx), 1)
        await asyncio.wait_for(entered.wait(), 1)
        group = NS(effective_chat=NS(type="supergroup", id=-100))
        await route(group, ctx)
        b.record.assert_called_once_with(group)
        query = NS(answer=AsyncMock())
        callback = NS(effective_chat=NS(type="private", id=5), callback_query=query,
                      to_dict=lambda: {"callback_query": {"data": "co:retry:co_7"}})
        with self.assertRaises(Stop):
            await route(callback, ctx)
        await asyncio.sleep(0)
        query.answer.assert_awaited_once()
        self.assertFalse(gate.is_set())


class Deadlines(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = integration.Flow.asyncSetUp

    async def test_comment_deadline_and_join_queue(self):
        for run, required in [(1, True), (2, False)]:
            self.clock = 100
            cfg = dict(self.config, criteria={"comment": True} if required else {},
                       bonuses={} if required else {"comment": 2})
            await self.b.stage(run, 1, cfg)
            post = (await self.b.post(run, 1))[-1]
            self.clock = 199
            gate = asyncio.Event()

            async def submit():
                await gate.wait()
                self.assertIn("билет", (await self.b.players.handle(event(101, f"/start co_{run}")))["text"])

            self.b.work.submit(101, "join", self.clock, submit, run=run)
            self.clock = 201
            self.assertEqual(await self.b.finish(run, 1), "blocked")
            msg = comment(101, post, 199)
            msg.message.message_id += run * 100
            self.assertTrue(self.b.record(msg))
            self.assertFalse(self.b.record(msg))
            for t in (94, 200, 201):
                self.assertFalse(self.b.record(comment(102, post, t)))
            self.clock = 211
            self.assertEqual((await self.b.engine.tick())[run], "blocked")
            gate.set()
            while self.b.work.pending:
                await asyncio.sleep(0)
            self.b.backlog = lambda: True
            self.assertEqual(await self.b.finish(run, 1), "blocked")
            self.b.backlog = lambda: False
            manual, auto = await asyncio.gather(self.b.finish(run, 1), self.b.engine.tick())
            self.assertEqual([manual, auto.get(run)].count("finished"), 1)
            result = await self.store.result(run)
            self.assertEqual(result["winners"], [1])
            self.assertEqual(result["details"]["1"]["weight"], 1 if required else 3)

    async def test_late_comment_during_final_check_defers_snapshot(self):
        await self.b.stage(1, 1, self.config)
        post = (await self.b.post(1, 1))[-1]
        await self.b.engine.join(1, "101")
        self.clock = 212
        check = self.b.engine._check

        async def late(*args):
            result = await check(*args)
            self.assertTrue(self.b.record(comment(101, post, 199)))
            return result

        with patch.object(self.b.engine, "_check", late):
            self.assertEqual(await self.b.finish(1, 1), "blocked")
        self.assertIsNone(await self.store.result(1))
        self.assertEqual(await self.b.finish(1, 1), "finished")
        self.assertEqual((await self.store.result(1))["details"]["1"]["weight"], 2)

    async def test_delivery_interruption_requires_owner_review(self):
        await self.b.stage(1, 1, self.config)
        await self.b.post(1, 1)
        self.b.interrupt()
        self.clock = 212
        self.assertEqual(await self.b.finish(1, 1), "blocked")
        self.assertEqual(await self.b.engine.tick(), {1: "blocked"})
        with self.assertRaises(PermissionError):
            await self.b.review(1, 2)
        self.assertTrue(await self.b.review(1, 1))
        self.assertEqual(await self.b.finish(1, 1), "finished")

    async def test_publish_requires_both_grants_and_current_rights(self):
        settings = NS(CONTESTS_ALLOWED_CHANNEL_IDS="-100,-101",
                      CONTESTS_CHANNEL_ORGANIZERS="-100:1,-100:2")
        self.assertEqual(channel_access(settings), {-100: {1, 2}, -101: set()})
        await self.b.stage(1, 1, self.config)
        for access in ({}, {-101: {1}}, {-100: {2}}):
            self.b.channels = access
            with self.assertRaises(PermissionError):
                await self.b.post(1, 1)
        self.b.channels = channel_access(settings)
        preview = await self.console.handle(event(1, "/co_post 1"))
        confirm = event(1, "/co_confirm " + preview.split()[-1])
        with patch.object(self.b.checks, "_admin_user", side_effect=PermissionError):
            await self.console.handle(confirm)
        self.assertIn("недействительно", await self.console.handle(confirm))
        self.assertFalse(self.bot.posts)
        await self.b.post(1, 1)
        self.assertEqual(self.bot.posts[0]["chat_id"], -100)
        self.clock = 211
        await self.b.finish(1, 1)
        for override in (NS(status="administrator", can_post_messages=False), NS(status="member")):
            with patch.object(self.b.checks, "_admin_user", return_value=override):
                with self.assertRaises(PermissionError):
                    await self.b.results(1, 1, publish=True)
        with patch.object(self.bot, "get_chat", return_value=NS(type="channel", id=-101)):
            with self.assertRaises(PermissionError):
                await self.b.results(1, 1, publish=True)
        with patch.object(self.bot, "get_chat", side_effect=ValueError):
            with self.assertRaises(ValueError):
                await self.b.results(1, 1, publish=True)
        self.assertEqual(len(self.bot.posts), 1)
        await self.b.results(1, 1, publish=True)
        self.assertEqual(self.bot.posts[-1]["chat_id"], -100)
        self.assertEqual(len(self.bot.posts), 2)

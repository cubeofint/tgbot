"""Offline checks for cubeofint/tgbot PR 1. Run with pytest from repo root."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from importlib.util import find_spec

from app.contests.pg_store import PgStore
from app.contests.rehearsal import comment
from app.contests.telegram_panel import install
from tests.contests import test_integration as integration
from tests.contests.test_pg_store import PoolDouble


class Recheck(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = integration.Flow.asyncSetUp

    async def prepare(self):
        config = dict(self.config, criteria={"comment": True}, bonuses={})
        await self.b.stage(7, 1, config)

    async def assert_fair(self, status):
        result = await self.store.result(7)
        if result is None:
            self.assertIn(status, {"blocked", "skipped"})
        else:
            self.assertEqual(result["winners"], [1], result["details"])

    async def test_reply_while_telegram_confirmation_pending(self):
        await self.prepare()
        visible, ack = asyncio.Event(), asyncio.Event()
        send = self.bot.send_message

        async def delayed(**kwargs):
            receipt = await send(**kwargs)
            visible.set()
            await ack.wait()
            return receipt

        with patch.object(self.bot, "send_message", delayed):
            posting = asyncio.create_task(self.b.post(7, 1))
            try:
                await asyncio.wait_for(visible.wait(), 2)
                self.assertEqual((await self.b.engine.join(7, "101"))["ticket"], 1)
                self.clock = 101
                self.b.record(comment(101, len(self.bot.posts), 101))
            finally:
                ack.set()
                await asyncio.wait_for(posting, 2)
        self.clock = 211
        await self.assert_fair(await self.b.finish(7, 1))

    async def test_comment_while_result_update_waits(self):
        pool = PoolDouble()
        self.addCleanup(pool.db.close)
        self.store = self.b.store = self.b.engine.store = PgStore(pool)
        await self.prepare()
        post = (await self.b.post(7, 1))[-1]
        self.assertEqual((await self.b.engine.join(7, "101"))["ticket"], 1)
        self.clock = 211
        fetch = pool.fetchval
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(sql, *args):
            if "UPDATE coint_v3.runs SET results" in sql:
                entered.set()
                await release.wait()
            return await fetch(sql, *args)

        with patch.object(pool, "fetchval", delayed):
            task = asyncio.create_task(self.b.finish(7, 1))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                self.b.record(comment(101, post, 199))
            finally:
                release.set()
                status = await asyncio.wait_for(task, 2)
        await self.assert_fair(status)

    @unittest.skipUnless(find_spec("telegram"), "requires python-telegram-bot")
    async def test_panel_does_not_delay_timer_or_group(self):
        from telegram import Update, User
        from telegram.ext import Application, ExtBot, TypeHandler
        from app.services import permissions
        from captcha import CAPTCHA_TICK

        async def init(bot):
            bot._bot_user = User(500, "Local", True, username="local_bot")

        started, release = asyncio.Event(), asyncio.Event()
        seen = []

        async def slow_page(*args):
            started.set()
            await release.wait()
            return []

        async def observe(update, context):
            if update is CAPTCHA_TICK:
                seen.append("timer")
            elif update.effective_chat.type == "supergroup":
                seen.append("group")

        app = Application.builder().token("500:offline").build()
        with patch.object(ExtBot, "initialize", init), patch.object(
            ExtBot, "answer_callback_query", AsyncMock()
        ), patch.object(ExtBot, "edit_message_text", AsyncMock()), patch.object(
            permissions, "is_bot_owner", AsyncMock(return_value=True)
        ):
            store = AsyncMock()
            store.runs_for = slow_page
            panel = install(app, ":memory:", store=store)
            self.addCleanup(panel.close)
            app.add_handler(TypeHandler(object, observe), group=-1)
            async with app:
                await app.start()
                try:
                    view = await panel.dispatch_async(1, "owner", "/panel")
                    cb = next(v for row in view["rows"] for k, v in row if k == "Мои конкурсы")
                    user = {"id": 1, "first_name": "A", "is_bot": False}
                    message = {"chat": {"type": "private", "id": 1}, "date": 101,
                               "message_id": 1, "from": app.bot.bot.to_dict(), "text": "Panel"}
                    query = {"id": "abc", "chat_instance": "test", "message": message,
                             "from": user, "data": cb}
                    group = dict(message, chat={"type": "supergroup", "id": -200})
                    await app.update_queue.put(Update.de_json(
                        {"update_id": 1, "callback_query": query}, app.bot))
                    await asyncio.wait_for(started.wait(), 2)
                    await app.update_queue.put(CAPTCHA_TICK)
                    await app.update_queue.put(Update.de_json(
                        {"update_id": 2, "message": group}, app.bot))
                    await asyncio.sleep(0.25)
                    self.assertEqual(seen, ["timer", "group"])
                finally:
                    release.set()
                    await app.update_queue.join()
                    await app.stop()

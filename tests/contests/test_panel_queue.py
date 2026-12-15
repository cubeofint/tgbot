"""Run the real sequential PTB dispatcher with gated Telegram requests."""
import asyncio
from importlib.util import find_spec
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from app.contests.telegram_panel import install
from app.contests.work import Work


@skipUnless(find_spec("telegram"), "requires python-telegram-bot and host dependencies")
class PanelQueue(IsolatedAsyncioTestCase):
    async def test_slow_ack_and_edit_allow_moderation_and_preserve_order(self):
        from telegram import Update, User
        from telegram.ext import Application, ExtBot
        from app.handlers import registration
        from app.services import permissions
        from captcha import CAPTCHA_TICK

        async def init(bot):
            bot._bot_user = User(500, "Local", True, username="local_bot")

        release = asyncio.Event()
        ack_started, edit_started, replied = asyncio.Event(), asyncio.Event(), asyncio.Event()
        order = []

        async def slow_ack(*args, **kwargs):
            ack_started.set()
            await release.wait()

        async def slow_edit(*args, **kwargs):
            edit_started.set()
            await release.wait()
            order.append("edit")

        async def reply(*args, **kwargs):
            order.append("reply")
            replied.set()

        timer, callback, group = AsyncMock(), AsyncMock(), AsyncMock()
        store, work = AsyncMock(), Work()
        store.runs_for.return_value = []
        app = Application.builder().token("500:offline").build()
        with patch.object(ExtBot, "initialize", init), patch.multiple(
                ExtBot, answer_callback_query=slow_ack, edit_message_text=slow_edit,
                send_message=reply), patch.object(
                    permissions, "is_bot_owner", AsyncMock(return_value=True)), patch.multiple(
                registration, captcha_tick_handler=timer, callback_handler=callback,
                group_filter_handler=group, captcha_watch_messages=AsyncMock(),
                text_message_handler=AsyncMock()):
            registration.register_handlers(app)
            panel = install(app, ":memory:", store=store, work=work)
            self.addCleanup(panel.close)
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
                    public = dict(message, chat={"type": "supergroup", "id": -200},
                                  text="hello", **{"from": user})

                    def put(uid, **fields):
                        app.update_queue.put_nowait(Update.de_json(dict(update_id=uid, **fields), app.bot))

                    put(1, callback_query=query)
                    await asyncio.wait_for(ack_started.wait(), 1)
                    await asyncio.wait_for(edit_started.wait(), 1)
                    self.assertFalse(panel.db.in_transaction)
                    put(2, callback_query=dict(query, id="duplicate"))
                    put(3, message=dict(message, message_id=2, text="/panel", **{"from": user}))
                    app.update_queue.put_nowait(CAPTCHA_TICK)
                    put(4, message=public)
                    put(5, callback_query=dict(query, id="captcha", message=public,
                                               data="captcha:-200:1:0"))
                    await asyncio.wait_for(app.update_queue.join(), 1)
                    self.assertTrue(any(c.args[0] is CAPTCHA_TICK for c in timer.await_args_list))
                    group.assert_awaited_once()
                    callback.assert_awaited_once()
                    self.assertEqual(order, [])
                    self.assertEqual(len(work.pending), 2)
                    release.set()
                    await asyncio.wait_for(replied.wait(), 2)
                    self.assertEqual(order, ["edit", "reply"])
                    store.runs_for.assert_awaited_once()
                finally:
                    release.set()
                    await app.stop()
                    await work.shutdown()
                self.assertFalse(work.active or work.waiting or work.notices)

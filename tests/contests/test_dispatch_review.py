"""Sequential PTB 20.7 dispatcher with production handler groups and no network."""
import asyncio
from importlib.util import find_spec
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, Mock, patch

from app.contests.work import Work
from app.contests.bridge import install_players


@skipUnless(find_spec("telegram"), "requires python-telegram-bot and host dependencies")
class Dispatch(IsolatedAsyncioTestCase):
    async def test_lifecycle_and_shutdown_before_http_close(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from telegram.ext import Application
        from app.contests import bootstrap

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contest.sqlite"
            app = Application.builder().token("500:offline").build()
            db = NS(pool=NS(fetchval=AsyncMock()))
            cfg = NS(CONTESTS_ENABLED=False, CONTESTS_AUTO_DRAW=False,
                     CONTESTS_ENDPOINT="https://example.invalid/lookup",
                     CONTESTS_ACCOUNT_URL="https://example.invalid/profile",
                     CONTESTS_ORGANIZERS="1", CONTESTS_STATE_PATH=str(path),
                     CONTESTS_TOKEN=NS(get_secret_value=lambda: "x" * 40),
                     CONTESTS_SITE_FACTS="age", CONTESTS_PUBLICATION_ENABLED=False)
            await bootstrap.start(app, db, cfg, "local_bot")
            db.pool.fetchval.assert_not_awaited()
            self.assertFalse(path.exists())
            cfg.CONTESTS_ENABLED = True
            await bootstrap.start(app, db, cfg, "local_bot")
            runtime, session = app.bot_data[bootstrap.KEY]
            closed = []

            async def waiting():
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.append(session.closed)
                    runtime.bridge.db.execute("SELECT 1")

            runtime.bridge.work.submit(1, "link", 1, waiting)
            await asyncio.sleep(0)
            await bootstrap.stop(app)
            self.assertEqual(closed, [False])
            self.assertTrue(session.closed)
            self.assertFalse(runtime.bridge.work.active)

    async def test_captcha_timer_callback_and_group_while_site_is_slow(self):
        from telegram import Update, User
        from telegram.ext import Application, ExtBot
        from app.handlers import registration
        from captcha import CAPTCHA_TICK

        async def initialize(bot):
            bot._bot_user = User(500, "Local", True, username="local_bot")

        app = Application.builder().token("500:offline").build()
        started, release = asyncio.Event(), asyncio.Event()

        async def lookup(_):
            started.set()
            await release.wait()

        bridge = NS(work=Work(), record=Mock(), now=lambda: 10,
                    players=NS(handle=lookup))
        self.addAsyncCleanup(bridge.work.shutdown)
        timer, callback, group = AsyncMock(), AsyncMock(), AsyncMock()
        with patch.object(ExtBot, "initialize", initialize), patch.multiple(
                registration, captcha_tick_handler=timer, callback_handler=callback,
                group_filter_handler=group, captcha_watch_messages=AsyncMock(),
                text_message_handler=AsyncMock()):
            registration.register_handlers(app)
            install_players(app, bridge)
            async with app:
                user = {"id": 8, "first_name": "A", "is_bot": False}
                msg = {"date": 10, "message_id": 1, "from": user,
                       "chat": {"type": "private", "id": 8}, "text": "/link"}
                public = dict(msg, chat={"type": "supergroup", "id": -10}, text="hello")
                button = {"id": "abc", "chat_instance": "123", "message": public,
                          "from": user, "data": "captcha:-10:8:1"}

                async def dispatch(i, **body):
                    update = Update.de_json(dict(update_id=i, **body), app.bot)
                    await asyncio.wait_for(app.process_update(update), 2)

                await dispatch(1, message=msg)
                await asyncio.wait_for(started.wait(), 2)
                await app.process_update(CAPTCHA_TICK)
                await dispatch(2, message=public)
                await dispatch(3, callback_query=button)
                self.assertTrue(any(c.args[0] is CAPTCHA_TICK for c in timer.await_args_list))
                group.assert_awaited_once()
                callback.assert_awaited_once()
                self.assertFalse(release.is_set())
                release.set()
                await bridge.work.shutdown()

"""Opt-in assembly for a separate staging instance. Never starts the host bot."""
import asyncio
from functools import partial
from app.contests.bridge import Bridge, http_post, install_players
from app.contests.coint_api import CointClient
from app.contests.operator_console import Console
from app.contests.pg_store import PgStore
from app.contests.telegram_panel import install


class TelegramAdapter:
    def __init__(self,bot):
        self.bot=bot

    def __getattr__(self,key):
        return getattr(self.bot,key)

    async def _send(self,fn,kwargs):
        from telegram import InlineKeyboardMarkup
        if "reply_markup" in kwargs:
            kwargs["reply_markup"]=InlineKeyboardMarkup.de_json(kwargs["reply_markup"],self.bot)
        return await fn(**kwargs)

    async def send_message(self,**kwargs):
        return await self._send(self.bot.send_message,kwargs)

    async def send_photo(self,**kwargs):
        return await self._send(self.bot.send_photo,kwargs)


class Runtime:
    def __init__(self,application,pool,session,state_path,username,account_url,
                 endpoint,secret,organizers=(),*,allow_delivery=False,auto_draw=False,channels=None):
        from app.db import db
        from app.repositories import roles
        from app.services.permissions import is_bot_owner
        allowed=frozenset(organizers)

        async def resolve(uid):
            if await is_bot_owner(uid):
                return "owner"
            if await roles.is_ecosystem_staff(db,uid):
                return "staff"
            if uid in allowed:
                return "organizer"
            return None

        client=CointClient(endpoint,secret,partial(http_post,session))
        self.bridge=Bridge(state_path,PgStore(pool),client,TelegramAdapter(application.bot),
                           username,account_url,resolve,delivery=allow_delivery,channels=channels)
        self.bridge.backlog = lambda: not application.update_queue.empty()
        self.bridge.interrupt()

        async def polling_error(update, context):
            if update is None:
                self.bridge.interrupt()

        application.add_error_handler(polling_error)
        self.panel=install(application,state_path,allowed,store=self.bridge.store,
                           delivery=self.bridge.publisher.enabled,auto_draw=auto_draw,
                           work=self.bridge.work)
        self.console=Console(self.bridge,self.panel)
        install_players(application,self.bridge,self.console)
        self.stop=asyncio.Event()
        self.task=None
        self.intake_task = asyncio.create_task(self.bridge.retry_loop(self.stop), name="contest-intake")

    def start(self):
        if self.task is None:
            self.task=asyncio.create_task(self.bridge.loop(self.stop),name="coint-contests")

    async def close(self):
        self.stop.set()
        self.intake_task.cancel()
        await asyncio.gather(self.intake_task, return_exceptions=True)
        try:
            if self.task is not None:
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
            await self.bridge.work.shutdown()
        finally:
            self.bridge.close()
            self.panel.close()

"""Register Telegram handlers on the Application."""
from __future__ import annotations

import asyncio
import logging

from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ContextTypes,
    MessageHandler,
    TypeHandler,
    filters,
)

from app.api import start_api_server, stop_api_server
from app.db import db
from app.handlers.callbacks import callback_handler
from app.handlers.text_router import text_message_handler
from app.services.filters import group_filter_handler
from app.services.minecraft_monitor import start_minecraft_monitor_loop
from captcha import (
    captcha_tick_handler,
    captcha_watch_messages,
    new_chat_members_handler,
    start_captcha_tick_loop,
)
from config import settings
from logging_config import log_incoming_update

logger = logging.getLogger(__name__)


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error(
        "Unhandled exception while processing update %s",
        update,
        exc_info=context.error,
    )


async def post_init(application: Application) -> None:
    await db.connect()
    me = await application.bot.get_me()
    application.bot_data["bot_username"] = me.username
    logger.info("Bot started as @%s (%s)", me.username, settings.ECOSYSTEM_NAME)

    if not me.can_read_all_group_messages:
        logger.warning(
            "Group Privacy включён (can_read_all_group_messages=False). "
            "Бот не видит обычные сообщения в группах — отключите в @BotFather → "
            "Bot Settings → Group Privacy → Turn off."
        )

    if settings.LOGS_TOPIC_ID is not None:
        logger.info(
            "Moderation logs: chat_id=%s, topic message_thread_id=%s",
            settings.LOGS_CHANNEL_ID,
            settings.LOGS_TOPIC_ID,
        )
    else:
        logger.info(
            "Moderation logs: chat_id=%s (корневая тема / General)",
            settings.LOGS_CHANNEL_ID,
        )

    tick_task = application.create_task(
        start_captcha_tick_loop(application), name="captcha-tick-loop"
    )
    application.bot_data["captcha_tick_task"] = tick_task

    mc_task = application.create_task(
        start_minecraft_monitor_loop(application), name="minecraft-monitor-loop"
    )
    application.bot_data["minecraft_monitor_task"] = mc_task

    api_runner = await start_api_server()
    application.bot_data["api_runner"] = api_runner
    if settings.CONTESTS_ENABLED:
        from app.contests import bootstrap
        await bootstrap.start(application, db, settings, me.username)


async def post_stop(application: Application) -> None:
    # PTB still owns a usable Telegram client here. post_shutdown is a fallback.
    if settings.CONTESTS_ENABLED:
        from app.contests import bootstrap
        await bootstrap.stop(application)


async def post_shutdown(application: Application) -> None:
    for key in ("captcha_tick_task", "minecraft_monitor_task"):
        task = application.bot_data.get(key)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    await stop_api_server(application.bot_data.get("api_runner"))
    if settings.CONTESTS_ENABLED:
        from app.contests import bootstrap
        try:
            await bootstrap.stop(application)
        except Exception as exc:
            logger.error("Contest shutdown error: %s", type(exc).__name__)
    await db.disconnect()
    logger.info("Bot shutdown complete")


def register_handlers(application: Application) -> None:
    application.add_handler(TypeHandler(object, captcha_tick_handler), group=-1)
    application.add_handler(TypeHandler(Update, log_incoming_update), group=-1)
    application.add_handler(MessageHandler(filters.TEXT, text_message_handler), group=0)
    application.add_handler(CallbackQueryHandler(callback_handler), group=0)
    application.add_handler(
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, new_chat_members_handler),
        group=1,
    )
    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.StatusUpdate.ALL,
            captcha_watch_messages,
        ),
        group=2,
    )
    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.StatusUpdate.ALL,
            group_filter_handler,
        ),
        group=3,
    )
    application.add_error_handler(error_handler)

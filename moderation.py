"""Group moderation permissions and kick helpers."""
from __future__ import annotations

import logging
from typing import Optional

from telegram import Bot
from telegram.error import TelegramError

from app.db import db
from app.services import permissions as perms
from group_moderation import apply_group_kick
from message_cache import message_cache

logger = logging.getLogger(__name__)


async def is_bot_admin(user_id: int) -> bool:
    return await perms.is_bot_owner(user_id)


async def can_use_moderation_commands(user_id: int, chat_id: int) -> bool:
    return await perms.can_use_moderation_commands(db, user_id, chat_id)


async def is_telegram_chat_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    return await perms.is_telegram_chat_admin(bot, chat_id, user_id)


async def can_punish_target(
    bot: Bot,
    actor_id: int,
    chat_id: int,
    target_id: int,
) -> tuple[bool, Optional[str]]:
    return await perms.can_punish_target(db, bot, actor_id, chat_id, target_id)


async def delete_cached_user_messages(bot: Bot, chat_id: int, user_id: int) -> int:
    """Delete messages the bot has seen from this user. Returns count deleted."""
    ids = message_cache.pop_user_message_ids(chat_id, user_id)
    deleted = 0
    for mid in ids:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=mid)
            deleted += 1
        except TelegramError as exc:
            logger.debug("delete_message %s:%s: %s", chat_id, mid, exc)
    return deleted


async def kick_user_from_chat(
    bot: Bot,
    chat,
    user_id: int,
) -> tuple[Optional[str], int]:
    """
    Kick user and remove messages (Telegram revoke_messages + cached deletes).
    Returns (error_message, extra_deleted_from_cache).
    """
    error = await apply_group_kick(bot, chat, user_id, revoke_messages=True)
    extra = await delete_cached_user_messages(bot, chat.id, user_id)
    return error, extra

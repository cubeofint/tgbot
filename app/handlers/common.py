"""Shared handler helpers."""
from __future__ import annotations

from typing import Optional

from telegram import Update, User
from telegram.constants import ParseMode

from app.db import db
from user_format import format_date


async def reply_if_restricted(update: Update, user_id: int) -> bool:
    """Block banned/muted users from bot commands. Returns True if blocked."""
    message = update.message
    is_banned, ban_until = await db.get_ban_status(user_id)
    if is_banned:
        if message:
            if ban_until:
                text = (
                    "Вы временно заблокированы.\n\n"
                    f"Повторите после: {format_date(ban_until)}"
                )
            else:
                text = "Вы заблокированы и не можете пользоваться ботом."
            await message.reply_text(text, parse_mode=ParseMode.HTML)
        return True

    is_muted, mute_until = await db.is_muted(user_id)
    if is_muted:
        if message:
            await message.reply_text(
                f"🛑 Вы в муте.\n\nПовторите после: {format_date(mute_until)}",
                parse_mode=ParseMode.HTML,
            )
        return True
    return False


def reply_target_user(message) -> Optional[User]:
    replied = message.reply_to_message if message else None
    if replied and replied.from_user and not replied.from_user.is_bot:
        return replied.from_user
    return None

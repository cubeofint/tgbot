"""Formatted moderation logs for the admin channel."""
from __future__ import annotations

import html
import logging
from datetime import datetime
from typing import Optional

import pytz
from telegram import Bot, Chat, User
from telegram.error import TelegramError

from config import settings
from user_format import format_chat_html, format_date, format_user_html, format_user_ref

logger = logging.getLogger(__name__)

_ACTION_TITLES = {
    "mute": "Мут",
    "unmute": "Размут",
    "ban": "Бан",
    "unban": "Разбан",
    "kick": "Кик",
    "promote": "Повышение",
    "demote": "Понижение",
    "warn": "Варн",
    "warn_clear": "Снятие варнов",
    "settings": "Настройки",
    "report": "Репорт",
    "role_grant": "Роль выдана",
    "role_revoke": "Роль снята",
    "filter": "Фильтр",
}


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _now_local_str() -> str:
    tz = pytz.timezone(settings.TIMEZONE)
    return datetime.now(tz).strftime("%d.%m.%Y %H:%M")


def _actor_role_label(actor_id: int) -> str:
    if actor_id == settings.ADMIN_ID:
        return "админ бота"
    return "модератор"


async def send_moderation_log(
    bot: Bot,
    *,
    action: str,
    actor: User,
    target_id: int,
    chat: Optional[Chat] = None,
    target_user: Optional[User] = None,
    details: Optional[str] = None,
    until: Optional[int] = None,
    mute_until: Optional[int] = None,
) -> None:
    """Post a readable HTML log entry to LOGS_CHANNEL_ID."""
    title = _ACTION_TITLES.get(action, action)
    target_line = await format_user_ref(bot, target_id, target_user)
    actor_line = format_user_html(actor)

    lines = [
        f"🛑 <b>[LOG] {title}</b>",
        "",
        f"👤 <b>Кому:</b> {target_line}",
        f"👮 <b>Кто:</b> {actor_line} <i>({_actor_role_label(actor.id)})</i>",
    ]

    if chat:
        lines.append(f"💬 <b>Чат:</b> {format_chat_html(chat)}")

    if details:
        lines.append(f"📝 <b>Детали:</b> {_escape(details)}")

    until_ts = until if until is not None else mute_until
    if until_ts is not None:
        lines.append(f"⏱ <b>До:</b> <b>{_escape(format_date(until_ts))}</b>")
    elif action == "ban":
        lines.append("⏱ <b>Срок:</b> <b>навсегда</b>")

    lines.append(f"🕐 {_escape(_now_local_str())}")

    send_kwargs: dict = {
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if settings.LOGS_TOPIC_ID is not None:
        send_kwargs["message_thread_id"] = settings.LOGS_TOPIC_ID

    try:
        await bot.send_message(
            settings.LOGS_CHANNEL_ID,
            "\n".join(lines),
            **send_kwargs,
        )
    except TelegramError as exc:
        logger.error("Failed to send moderation log: %s", exc)

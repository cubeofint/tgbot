"""Human-readable HTML formatting for users and dates."""
from __future__ import annotations

import html
import logging
from datetime import datetime
from typing import Optional

import pytz
from telegram import Bot, Chat, User
from telegram.error import TelegramError

from config import settings

logger = logging.getLogger(__name__)

_MONTHS_RU = (
    "января",
    "февраля",
    "марта",
    "апреля",
    "мая",
    "июня",
    "июля",
    "августа",
    "сентября",
    "октября",
    "ноября",
    "декабря",
)


def format_date(timestamp: int) -> str:
    """Unix timestamp → «2 июня 2026, 11:58» в часовом поясе бота."""
    tz = pytz.timezone(settings.TIMEZONE)
    dt = datetime.fromtimestamp(timestamp, tz=tz)
    month = _MONTHS_RU[dt.month - 1]
    return f"{dt.day} {month} {dt.year}, {dt.strftime('%H:%M')}"


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def format_user_html(user: User, *, with_id: bool = True) -> str:
    """Имя (ссылка) · @username · id."""
    name = _escape(user.full_name or user.first_name or "?")
    parts = [f'<a href="tg://user?id={user.id}">{name}</a>']
    if user.username:
        parts.append(f"@{_escape(user.username)}")
    if with_id:
        parts.append(f"<code>{user.id}</code>")
    return " · ".join(parts)


async def format_user_ref(
    bot: Bot,
    user_id: int,
    user: Optional[User] = None,
    *,
    with_id: bool = True,
) -> str:
    """Подпись пользователя; при необходимости запрашивает getChat."""
    if user and user.id == user_id:
        return format_user_html(user, with_id=with_id)
    try:
        chat = await bot.get_chat(user_id)
        name = _escape(chat.full_name or chat.first_name or chat.title or "?")
        parts = [f'<a href="tg://user?id={user_id}">{name}</a>']
        if getattr(chat, "username", None):
            parts.append(f"@{_escape(chat.username)}")
        if with_id:
            parts.append(f"<code>{user_id}</code>")
        return " · ".join(parts)
    except TelegramError as exc:
        logger.debug("get_chat user %s: %s", user_id, exc)
        return f"<code>{user_id}</code>"


def format_chat_html(chat: Optional[Chat]) -> str:
    if not chat:
        return "—"
    title = _escape(chat.title or "Группа")
    return f"<b>{title}</b> · <code>{chat.id}</code>"

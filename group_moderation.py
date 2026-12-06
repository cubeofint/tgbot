"""Telegram group restrictions (mute/ban in chat, not only in bot DB)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from telegram import ChatPermissions
from telegram.constants import ChatType as TgChatType
from telegram.error import BadRequest, Forbidden, TelegramError

logger = logging.getLogger(__name__)

# No sending anything in the group
MUTED_PERMISSIONS = ChatPermissions(
    can_send_messages=False,
    can_send_polls=False,
    can_send_other_messages=False,
    can_add_web_page_previews=False,
    can_send_audios=False,
    can_send_documents=False,
    can_send_photos=False,
    can_send_videos=False,
    can_send_video_notes=False,
    can_send_voice_notes=False,
)


def is_group_chat(chat) -> bool:
    return chat is not None and chat.type in (TgChatType.GROUP, TgChatType.SUPERGROUP)


async def apply_group_mute(bot, chat, user_id: int, until_timestamp: int) -> Optional[str]:
    """
    Restrict user in supergroup until timestamp.
    Returns None on success, or Russian error message.
    """
    chat_id = chat.id
    chat_type = getattr(chat, "type", None)
    if chat_type == TgChatType.GROUP:
        return (
            "Это обычная группа: Telegram не даёт мутить участников. "
            "Преобразуйте чат в супергруппу (Настройки → тип группы) "
            "или создайте новую супергруппу."
        )

    try:
        until = datetime.fromtimestamp(until_timestamp, tz=timezone.utc)
        logger.debug(
            "restrict_chat_member chat=%s user=%s until=%s",
            chat_id,
            user_id,
            until.isoformat(),
        )
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=MUTED_PERMISSIONS,
            until_date=until,
            use_independent_chat_permissions=True,
        )
        logger.debug("restrict_chat_member OK chat=%s user=%s", chat_id, user_id)
        return None
    except Forbidden:
        return (
            "У бота нет прав ограничивать участников. "
            "Сделайте бота админом с правом «Блокировка пользователей»."
        )
    except BadRequest as exc:
        logger.warning("restrict_chat_member failed: %s", exc)
        return f"Telegram: {exc.message}"
    except TelegramError as exc:
        logger.error("restrict_chat_member error: %s", exc)
        return "Не удалось ограничить пользователя в группе."


async def apply_group_unmute(bot, chat, user_id: int) -> Optional[str]:
    """Restore default member permissions in supergroup."""
    chat_id = chat.id
    if getattr(chat, "type", None) == TgChatType.GROUP:
        return None
    try:
        logger.debug("unrestrict chat=%s user=%s", chat_id, user_id)
        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions.all_permissions(),
            use_independent_chat_permissions=True,
        )
        return None
    except Forbidden:
        return (
            "У бота нет прав. Сделайте бота админом с правом «Блокировка пользователей»."
        )
    except BadRequest as exc:
        logger.warning("unrestrict failed: %s", exc)
        return f"Telegram: {exc.message}"
    except TelegramError as exc:
        logger.error("unrestrict error: %s", exc)
        return "Не удалось снять ограничение в группе."


async def apply_group_ban(
    bot, chat, user_id: int, until_timestamp: Optional[int] = None
) -> Optional[str]:
    """
    Ban user in chat. If until_timestamp is set, Telegram auto-unbans after that time.
    """
    chat_id = chat.id
    try:
        kwargs: dict = {"chat_id": chat_id, "user_id": user_id}
        if until_timestamp:
            kwargs["until_date"] = datetime.fromtimestamp(
                until_timestamp, tz=timezone.utc
            )
        logger.debug(
            "ban_chat_member chat=%s user=%s until=%s",
            chat_id,
            user_id,
            until_timestamp,
        )
        await bot.ban_chat_member(**kwargs)
        return None
    except Forbidden:
        return "У бота нет прав банить. Назначьте бота админом."
    except BadRequest as exc:
        return f"Telegram: {exc.message}"
    except TelegramError as exc:
        logger.error("ban_chat_member error: %s", exc)
        return "Не удалось забанить в группе."


async def apply_group_kick(
    bot, chat, user_id: int, *, revoke_messages: bool = True
) -> Optional[str]:
    """Remove user from chat (ban + unban). Optionally delete their recent messages."""
    chat_id = chat.id
    try:
        logger.debug("kick chat=%s user=%s revoke=%s", chat_id, user_id, revoke_messages)
        await bot.ban_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            revoke_messages=revoke_messages,
        )
        await bot.unban_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            only_if_banned=True,
        )
        return None
    except Forbidden:
        return "У бота нет прав исключать участников. Назначьте бота админом."
    except BadRequest as exc:
        return f"Telegram: {exc.message}"
    except TelegramError as exc:
        logger.error("kick error: %s", exc)
        return "Не удалось исключить пользователя из группы."


async def apply_group_unban(bot, chat, user_id: int) -> Optional[str]:
    chat_id = chat.id
    try:
        logger.debug("unban_chat_member chat=%s user=%s", chat_id, user_id)
        await bot.unban_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            only_if_banned=True,
        )
        return None
    except Forbidden:
        return "У бота нет прав разбанивать."
    except BadRequest as exc:
        return f"Telegram: {exc.message}"
    except TelegramError as exc:
        logger.error("unban_chat_member error: %s", exc)
        return "Не удалось разбанить в группе."

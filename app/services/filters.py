"""Message filters: links, stop-words, active punishments."""
from __future__ import annotations

import logging
import re
from typing import Optional, TYPE_CHECKING

from telegram import Update
from telegram.ext import ContextTypes

from app.db import db
from app.domain.types import AuditAction, PunishmentScope
from app.repositories import audit as audit_repo
from app.repositories import chats as chats_repo
from app.repositories import punishments as punishments_repo
from app.services import permissions as perms
from group_moderation import apply_group_kick, is_group_chat

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

_URL_RE = re.compile(
    r"(https?://\S+|t\.me/\S+|www\.\S+)",
    re.IGNORECASE,
)


def _message_text(update: Update) -> str:
    message = update.message
    if not message:
        return ""
    return (message.text or message.caption or "").strip()


async def group_filter_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Enforce ecosystem punishments and chat filters in groups."""
    message = update.message
    if not message or not is_group_chat(message.chat):
        return
    user = update.effective_user
    if not user or user.is_bot:
        return

    chat = message.chat
    await chats_repo.upsert_chat(db, chat)

    if await perms.has_chat_moderation_power(db, user.id, chat.id):
        return

    # Active mute/ban (chat + ecosystem/global)
    ban = await punishments_repo.get_active_punishment(
        db, user.id, punishment_type="ban", chat_id=chat.id
    )
    if ban:
        try:
            await message.delete()
        except Exception:
            pass
        await apply_group_kick(context.bot, chat, user.id, revoke_messages=False)
        return

    mute = await punishments_repo.get_active_punishment(
        db, user.id, punishment_type="mute", chat_id=chat.id
    )
    if mute and mute.get("scope") in (
        PunishmentScope.ECOSYSTEM.value,
        PunishmentScope.GLOBAL.value,
    ):
        try:
            await message.delete()
        except Exception as exc:
            logger.debug("delete muted message: %s", exc)
        return

    settings_row = await chats_repo.get_chat_settings(db, chat.id)
    text = _message_text(update)
    if not text:
        return

    hit: Optional[str] = None
    if settings_row.get("filter_links") and _URL_RE.search(text):
        hit = "link"
    elif settings_row.get("filter_stopwords"):
        lowered = text.lower()
        for word in settings_row.get("stop_words") or []:
            if word and word in lowered:
                hit = f"stopword:{word}"
                break

    if not hit:
        return

    try:
        await message.delete()
    except Exception as exc:
        logger.debug("filter delete failed: %s", exc)
        return

    await audit_repo.write_audit(
        db,
        action=AuditAction.FILTER.value,
        actor_id=context.bot.id if context.bot else 0,
        target_id=user.id,
        chat_id=chat.id,
        scope=PunishmentScope.CHAT.value,
        details=hit,
    )
    logger.info("Filter hit chat=%s user=%s detail=%s", chat.id, user.id, hit)

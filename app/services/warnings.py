"""Warning service with optional auto-mute on limit."""
from __future__ import annotations

import html
from typing import Optional, TYPE_CHECKING

from telegram import Bot, Chat, User

from app.domain.types import AuditAction, PunishmentScope
from app.repositories import audit as audit_repo
from app.repositories import chats as chats_repo
from app.repositories import warnings as warnings_repo
from app.services import moderation as moderation_service
from mod_log import send_moderation_log
from utils import mute_until_after_days

if TYPE_CHECKING:
    from app.db.connection import Database


async def warn_user(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    target_user: Optional[User] = None,
    reason: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """
    Add a warning. Returns (reply_html, auto_mute_reply_or_none).
    """
    from user_format import format_user_ref

    count = await warnings_repo.add_warning(
        db,
        chat_id=chat.id,
        user_id=target_id,
        created_by=actor.id,
        reason=reason,
    )
    if count is None:
        return "Не удалось сохранить предупреждение (база данных).", None

    settings_row = await chats_repo.get_chat_settings(db, chat.id)
    limit = int(settings_row.get("warn_limit") or 3)

    target_line = await format_user_ref(bot, target_id, target_user)
    reason_line = (
        f"\nПричина: <i>{html.escape(reason, quote=False)}</i>" if reason else ""
    )
    text = (
        f"⚠️ {target_line} получил предупреждение "
        f"(<b>{count}</b>/<b>{limit}</b>).{reason_line}"
    )

    await audit_repo.write_audit(
        db,
        action=AuditAction.WARN.value,
        actor_id=actor.id,
        target_id=target_id,
        chat_id=chat.id,
        scope=PunishmentScope.CHAT.value,
        details=reason or f"{count}/{limit}",
    )
    await send_moderation_log(
        bot,
        action="warn",
        actor=actor,
        target_id=target_id,
        target_user=target_user,
        chat=chat,
        details=reason or f"{count}/{limit}",
    )

    auto_mute_msg = None
    if count >= limit:
        mute_until = mute_until_after_days(1)
        result = await moderation_service.mute_user(
            db,
            bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            mute_until=mute_until,
            label=f"автомут за {limit} варна",
            target_user=target_user,
            scope=PunishmentScope.CHAT,
            reason=f"warn_limit:{limit}",
        )
        auto_mute_msg = result.message
        text += f"\n\nЛимит варнов достигнут — мут на сутки."

    return text, auto_mute_msg


async def clear_user_warnings(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    target_user: Optional[User] = None,
) -> str:
    from user_format import format_user_ref

    cleared = await warnings_repo.clear_warnings(db, chat.id, target_id)
    target_line = await format_user_ref(bot, target_id, target_user)
    await audit_repo.write_audit(
        db,
        action=AuditAction.WARN_CLEAR.value,
        actor_id=actor.id,
        target_id=target_id,
        chat_id=chat.id,
        scope=PunishmentScope.CHAT.value,
        details=f"cleared={cleared}",
    )
    await send_moderation_log(
        bot,
        action="warn_clear",
        actor=actor,
        target_id=target_id,
        target_user=target_user,
        chat=chat,
        details=f"снято: {cleared}",
    )
    return f"✅ С {target_line} снято предупреждений: <b>{cleared}</b>."

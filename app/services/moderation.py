"""Moderation orchestration: DB punishments + Telegram chat actions + audit."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional, TYPE_CHECKING

from telegram import Bot, Chat, User

from app.domain.types import AuditAction, PunishmentScope, PunishmentType
from app.repositories import audit as audit_repo
from app.repositories import punishments as punishments_repo
from app.services import sync as sync_service
from group_moderation import (
    apply_group_ban,
    apply_group_kick,
    apply_group_mute,
    apply_group_unban,
    apply_group_unmute,
    is_group_chat,
)
from moderation import delete_cached_user_messages
from mod_log import send_moderation_log

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)

DB_UNAVAILABLE = "База данных недоступна. Действие не сохранено."


@dataclass
class ModerationResult:
    ok: bool
    message: str
    group_error: Optional[str] = None
    db_ok: bool = False


async def _audit_and_channel(
    db: "Database",
    bot: Bot,
    *,
    action: AuditAction,
    actor: User,
    target_id: int,
    target_user: Optional[User],
    chat: Optional[Chat],
    scope: PunishmentScope,
    details: Optional[str] = None,
    until: Optional[int] = None,
) -> None:
    await audit_repo.write_audit(
        db,
        action=action.value,
        actor_id=actor.id,
        target_id=target_id,
        chat_id=chat.id if chat else None,
        scope=scope.value,
        details=details,
        until_ts=until,
    )
    await send_moderation_log(
        bot,
        action=action.value,
        actor=actor,
        target_id=target_id,
        target_user=target_user,
        chat=chat,
        details=details,
        until=until,
    )


async def mute_user(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    mute_until: int,
    label: str,
    target_user: Optional[User] = None,
    scope: PunishmentScope = PunishmentScope.CHAT,
    reason: Optional[str] = None,
) -> ModerationResult:
    from user_format import format_date, format_user_ref

    group_error = None
    if is_group_chat(chat):
        group_error = await apply_group_mute(bot, chat, target_id, mute_until)

    await db.add_user(target_id)
    db_ok = await punishments_repo.apply_punishment(
        db,
        user_id=target_id,
        chat_id=chat.id if scope == PunishmentScope.CHAT else None,
        punishment_type=PunishmentType.MUTE.value,
        scope=scope.value,
        until_ts=mute_until,
        created_by=actor.id,
        reason=reason or label,
    )

    sync_note = ""
    if db_ok and scope in (PunishmentScope.GLOBAL, PunishmentScope.ECOSYSTEM):
        sync = await sync_service.sync_mute_across_chats(
            db,
            bot,
            user_id=target_id,
            mute_until=mute_until,
            exclude_chat_id=chat.id if is_group_chat(chat) else None,
        )
        sync_note = f"\n<i>{sync.summary_ru()}</i>"

    if group_error and not db_ok:
        return ModerationResult(
            ok=False,
            message=group_error or DB_UNAVAILABLE,
            group_error=group_error,
            db_ok=False,
        )

    if not db_ok and not group_error:
        return ModerationResult(ok=False, message=DB_UNAVAILABLE, db_ok=False)

    target_line = await format_user_ref(bot, target_id, target_user)
    lines = [
        f"🛑 {target_line} заглушён ({label}) до <b>{format_date(mute_until)}</b>",
    ]
    if scope == PunishmentScope.CHAT:
        lines.append("\n<i>Область: этот чат.</i>")
    else:
        lines.append(f"\n<i>Область: {scope.value}.</i>")

    if is_group_chat(chat) and not group_error:
        lines.append("\n<i>В группе не сможет писать до конца срока.</i>")
    elif group_error:
        lines.append(f"\n⚠️ В группе: {group_error}")
        if db_ok:
            lines.append("\n<i>В боте мут записан; в чате — нет.</i>")
    if sync_note:
        lines.append(sync_note)

    if db_ok or not group_error:
        await _audit_and_channel(
            db,
            bot,
            action=AuditAction.MUTE,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=chat,
            scope=scope,
            details=label,
            until=mute_until,
        )

    return ModerationResult(
        ok=True,
        message="\n".join(lines),
        group_error=group_error,
        db_ok=db_ok,
    )


async def unmute_user(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    target_user: Optional[User] = None,
    scope: PunishmentScope = PunishmentScope.CHAT,
) -> ModerationResult:
    from user_format import format_user_ref

    group_error = None
    if is_group_chat(chat):
        group_error = await apply_group_unmute(bot, chat, target_id)

    await db.add_user(target_id)
    db_ok = await punishments_repo.clear_punishment(
        db,
        user_id=target_id,
        punishment_type=PunishmentType.MUTE.value,
        scope=scope.value,
        chat_id=chat.id if scope == PunishmentScope.CHAT else None,
    )

    sync_note = ""
    if db_ok and scope in (PunishmentScope.GLOBAL, PunishmentScope.ECOSYSTEM):
        sync = await sync_service.sync_unmute_across_chats(
            db,
            bot,
            user_id=target_id,
            exclude_chat_id=chat.id if is_group_chat(chat) else None,
        )
        sync_note = f"\n<i>{sync.summary_ru()}</i>"

    if not db_ok and group_error:
        return ModerationResult(
            ok=False, message=group_error or DB_UNAVAILABLE, group_error=group_error
        )

    target_line = await format_user_ref(bot, target_id, target_user)
    text = f"✅ С {target_line} снят мут."
    if not db_ok:
        text += f"\n⚠️ {DB_UNAVAILABLE}"
    elif is_group_chat(chat) and not group_error:
        text += "\n<i>В группе снова может писать.</i>"
    elif group_error:
        text += f"\n⚠️ {group_error}"
    if sync_note:
        text += sync_note

    if db_ok:
        await _audit_and_channel(
            db,
            bot,
            action=AuditAction.UNMUTE,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=chat,
            scope=scope,
        )

    return ModerationResult(ok=True, message=text, group_error=group_error, db_ok=db_ok)


async def ban_user(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    target_user: Optional[User] = None,
    ban_until: Optional[int] = None,
    label: str = "навсегда",
    scope: PunishmentScope = PunishmentScope.CHAT,
    reason: Optional[str] = None,
) -> ModerationResult:
    from user_format import format_date, format_user_ref

    group_error = None
    if is_group_chat(chat):
        group_error = await apply_group_ban(
            bot, chat, target_id, until_timestamp=ban_until
        )

    await db.add_user(target_id)
    until_ts = int(ban_until) if ban_until else 0
    db_ok = await punishments_repo.apply_punishment(
        db,
        user_id=target_id,
        chat_id=chat.id if scope == PunishmentScope.CHAT else None,
        punishment_type=PunishmentType.BAN.value,
        scope=scope.value,
        until_ts=until_ts,
        created_by=actor.id,
        reason=reason or label,
    )

    sync_note = ""
    if db_ok and scope in (PunishmentScope.GLOBAL, PunishmentScope.ECOSYSTEM):
        sync = await sync_service.sync_ban_across_chats(
            db,
            bot,
            user_id=target_id,
            until_timestamp=ban_until,
            exclude_chat_id=chat.id if is_group_chat(chat) else None,
        )
        sync_note = f"\n<i>{sync.summary_ru()}</i>"

    target_line = await format_user_ref(bot, target_id, target_user)
    if ban_until:
        text = (
            f"⛔ {target_line} забанен ({label}) "
            f"до <b>{format_date(ban_until)}</b>."
        )
    else:
        text = f"⛔ {target_line} забанен навсегда."

    text += f"\n<i>Область: {scope.value}.</i>"

    if not db_ok:
        text = f"⚠️ Не удалось записать бан в БД для {target_line}."
        if not group_error and is_group_chat(chat):
            text += "\n<i>В группе действие могло примениться.</i>"
    elif is_group_chat(chat) and not group_error:
        if ban_until:
            text += "\n<i>Удалён из группы до конца срока.</i>"
        else:
            text += "\n<i>Удалён из группы.</i>"
    if group_error:
        text += f"\n⚠️ {group_error}"
        if db_ok:
            text += "\n<i>В боте бан записан; в чате — нет.</i>"
    if sync_note:
        text += sync_note

    if db_ok or not group_error:
        await _audit_and_channel(
            db,
            bot,
            action=AuditAction.BAN,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=chat,
            scope=scope,
            details=label,
            until=ban_until,
        )

    return ModerationResult(ok=True, message=text, group_error=group_error, db_ok=db_ok)


async def unban_user(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    target_user: Optional[User] = None,
    scope: PunishmentScope = PunishmentScope.CHAT,
) -> ModerationResult:
    from user_format import format_user_ref

    group_error = None
    if is_group_chat(chat):
        group_error = await apply_group_unban(bot, chat, target_id)

    db_ok = await punishments_repo.clear_punishment(
        db,
        user_id=target_id,
        punishment_type=PunishmentType.BAN.value,
        scope=scope.value,
        chat_id=chat.id if scope == PunishmentScope.CHAT else None,
    )

    sync_note = ""
    if db_ok and scope in (PunishmentScope.GLOBAL, PunishmentScope.ECOSYSTEM):
        sync = await sync_service.sync_unban_across_chats(
            db,
            bot,
            user_id=target_id,
            exclude_chat_id=chat.id if is_group_chat(chat) else None,
        )
        sync_note = f"\n<i>{sync.summary_ru()}</i>"

    target_line = await format_user_ref(bot, target_id, target_user)
    text = f"✅ {target_line} разбанен."
    if not db_ok:
        text += f"\n⚠️ {DB_UNAVAILABLE}"
    if group_error:
        text += f"\n⚠️ {group_error}"
    if sync_note:
        text += sync_note

    if db_ok:
        await _audit_and_channel(
            db,
            bot,
            action=AuditAction.UNBAN,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=chat,
            scope=scope,
        )

    return ModerationResult(ok=True, message=text, group_error=group_error, db_ok=db_ok)


async def kick_user(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    target_id: int,
    target_user: Optional[User] = None,
) -> ModerationResult:
    from user_format import format_user_ref

    if not is_group_chat(chat):
        return ModerationResult(ok=False, message="Кик работает только в группах.")

    kick_error = await apply_group_kick(bot, chat, target_id, revoke_messages=True)
    extra_deleted = await delete_cached_user_messages(bot, chat.id, target_id)

    target_line = await format_user_ref(bot, target_id, target_user)
    lines = [f"👢 {target_line} исключён из группы."]
    if kick_error:
        lines[0] = f"⚠️ {kick_error}"
    else:
        lines.append("<i>Недавние сообщения удалены через Telegram.</i>")
    if extra_deleted:
        lines.append(f"<i>Дополнительно удалено из кэша бота: {extra_deleted}.</i>")

    details = f"удалено из кэша: {extra_deleted}" if extra_deleted else None
    await _audit_and_channel(
        db,
        bot,
        action=AuditAction.KICK,
        actor=actor,
        target_id=target_id,
        target_user=target_user,
        chat=chat,
        scope=PunishmentScope.CHAT,
        details=details,
    )

    return ModerationResult(
        ok=kick_error is None,
        message="\n".join(lines),
        group_error=kick_error,
        db_ok=True,
    )

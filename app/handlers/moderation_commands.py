"""Reply-based moderation commands."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.db import db
from app.domain.types import AuditAction, EcosystemRole, PunishmentScope
from app.handlers.common import reply_target_user
from app.repositories import audit as audit_repo
from app.repositories import chats as chats_repo
from app.repositories import roles as roles_repo
from app.services import moderation as moderation_service
from app.services import permissions as perms
from app.services import reports as reports_service
from app.services import warnings as warnings_service
from config import settings
from group_moderation import is_group_chat
from message_cache import message_cache
from mod_log import send_moderation_log
from user_format import format_user_ref
from utils import (
    mute_until_after_days,
    parse_ecosystem_admin_action,
    parse_moderation_reply_action,
    parse_promote_action,
    parse_report_action,
    parse_report_mod_action,
    parse_warn_action,
)

logger = logging.getLogger(__name__)

MUTE_LABELS = {1: "сутки", 30: "месяц"}


async def handle_moderation_reply(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
) -> bool:
    """Process moderation reply. Returns True if handled."""
    message = update.message
    actor = update.effective_user
    chat = message.chat

    if not is_group_chat(chat):
        await message.reply_text("Модерация доступна только в группах.")
        return True

    await chats_repo.upsert_chat(db, chat)

    report_mod = parse_report_mod_action(text)
    if report_mod is not None:
        return await _handle_report_mod(update, context, report_mod)

    eco_action = parse_ecosystem_admin_action(text)
    if eco_action is not None:
        return await _handle_ecosystem_admin(update, context, eco_action)

    promote_action = parse_promote_action(text)
    if promote_action is not None:
        return await _handle_promote(update, context, promote_action)

    warn_action = parse_warn_action(text)
    if warn_action is not None:
        return await _handle_warn(update, context, warn_action)

    report_action = parse_report_action(text)
    if report_action is not None:
        return await _handle_report(update, context, report_action[1])

    action_data = parse_moderation_reply_action(text)
    if action_data is None:
        logger.debug("Moderation reply not recognized: %r", text)
        await message.reply_text(
            "Неизвестная команда. Напишите <b>админ</b> для списка фраз.",
            parse_mode=ParseMode.HTML,
        )
        return True

    if not await perms.can_use_moderation_commands(db, actor.id, chat.id):
        return True

    action, extra, scope = action_data

    if scope != PunishmentScope.CHAT:
        if not await perms.can_use_elevated_scope(db, actor.id):
            await message.reply_text(
                "Области <b>экосистема</b> / <b>глобально</b> доступны "
                "только администрации экосистемы.",
                parse_mode=ParseMode.HTML,
            )
            return True

    target_id = message_cache.resolve_reply_user_id(message)
    if target_id is None:
        await message.reply_text(
            "Не вижу, <b>кого</b> нужно модерировать.\n\n"
            "Ответьте на <b>новое</b> сообщение пользователя в этом чате.\n"
            "В @BotFather должен быть выключен <b>Group Privacy</b>.",
            parse_mode=ParseMode.HTML,
        )
        return True

    allowed, deny_reason = await perms.can_punish_target(
        db, context.bot, actor.id, chat.id, target_id
    )
    if not allowed:
        await message.reply_text(
            deny_reason or "Недостаточно прав для этого действия."
        )
        return True

    target_user = reply_target_user(message)

    if action == "mute_days":
        label = MUTE_LABELS.get(extra, f"{extra} дн.")
        result = await moderation_service.mute_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            mute_until=mute_until_after_days(extra),
            label=label,
            target_user=target_user,
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "mute_until":
        result = await moderation_service.mute_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            mute_until=extra,
            label=text,
            target_user=target_user,
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "unmute":
        result = await moderation_service.unmute_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "ban":
        result = await moderation_service.ban_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            ban_until=None,
            label="навсегда",
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "ban_days":
        label = MUTE_LABELS.get(extra, f"{extra} дн.")
        result = await moderation_service.ban_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            ban_until=mute_until_after_days(extra),
            label=label,
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "ban_until":
        result = await moderation_service.ban_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            ban_until=extra,
            label=text,
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "unban":
        result = await moderation_service.unban_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            scope=scope,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    if action == "kick":
        result = await moderation_service.kick_user(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
        )
        await message.reply_text(result.message, parse_mode=ParseMode.HTML)
        return True

    return False


async def _handle_ecosystem_admin(
    update: Update, context: ContextTypes.DEFAULT_TYPE, action: str
) -> bool:
    message = update.message
    actor = update.effective_user

    if not await perms.can_manage_ecosystem_admins(db, actor.id):
        await message.reply_text(
            "Назначать админов экосистемы может только владелец."
        )
        return True

    target_id = message_cache.resolve_reply_user_id(message)
    if target_id is None:
        await message.reply_text(
            "Ответьте на сообщение пользователя для назначения админа экосистемы."
        )
        return True

    if target_id == settings.ADMIN_ID:
        await message.reply_text("Владелец уже обладает всеми правами.")
        return True

    target_user = reply_target_user(message)
    await db.add_user(target_id)

    if action == "grant":
        ok = await roles_repo.grant_ecosystem_role(
            db, target_id, EcosystemRole.ADMIN.value, actor.id
        )
        if not ok:
            await message.reply_text("Не удалось сохранить роль (БД).")
            return True
        target_line = await format_user_ref(context.bot, target_id, target_user)
        await message.reply_text(
            f"✅ {target_line} назначен <b>админом экосистемы</b>.",
            parse_mode=ParseMode.HTML,
        )
        await audit_repo.write_audit(
            db,
            action=AuditAction.ROLE_GRANT.value,
            actor_id=actor.id,
            target_id=target_id,
            chat_id=message.chat.id if message.chat else None,
            scope=PunishmentScope.ECOSYSTEM.value,
            details="admin",
        )
        await send_moderation_log(
            context.bot,
            action="role_grant",
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=message.chat,
            details="ecosystem admin",
        )
        return True

    ok = await roles_repo.revoke_ecosystem_role(db, target_id)
    target_line = await format_user_ref(context.bot, target_id, target_user)
    if ok:
        await message.reply_text(
            f"✅ У {target_line} снята роль админа экосистемы.",
            parse_mode=ParseMode.HTML,
        )
        await audit_repo.write_audit(
            db,
            action=AuditAction.ROLE_REVOKE.value,
            actor_id=actor.id,
            target_id=target_id,
            chat_id=message.chat.id if message.chat else None,
            scope=PunishmentScope.ECOSYSTEM.value,
            details="admin",
        )
        await send_moderation_log(
            context.bot,
            action="role_revoke",
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=message.chat,
            details="ecosystem admin",
        )
    else:
        await message.reply_text("У пользователя не было роли админа экосистемы.")
    return True


async def _handle_promote(
    update: Update, context: ContextTypes.DEFAULT_TYPE, promote_action: str
) -> bool:
    message = update.message
    actor = update.effective_user
    chat = message.chat

    if not await perms.can_manage_chat_moderators(db, actor.id):
        await message.reply_text(
            "Назначать модераторов могут владелец и администраторы экосистемы."
        )
        return True

    target_id = message_cache.resolve_reply_user_id(message)
    if target_id is None:
        await message.reply_text(
            "Ответьте на сообщение пользователя, которого нужно повысить или понизить.",
            parse_mode=ParseMode.HTML,
        )
        return True

    if target_id == settings.ADMIN_ID:
        await message.reply_text("Администратор бота уже имеет все права.")
        return True

    target_user = reply_target_user(message)

    if promote_action == "promote":
        await db.add_user(target_id)
        ok = await _add_moderator_row(chat.id, target_id, actor.id)
        if ok:
            target_line = await format_user_ref(context.bot, target_id, target_user)
            await message.reply_text(
                f"✅ {target_line} назначен модератором этого чата.",
                parse_mode=ParseMode.HTML,
            )
            await audit_repo.write_audit(
                db,
                action=AuditAction.PROMOTE.value,
                actor_id=actor.id,
                target_id=target_id,
                chat_id=chat.id,
                scope=PunishmentScope.CHAT.value,
            )
            await send_moderation_log(
                context.bot,
                action="promote",
                actor=actor,
                target_id=target_id,
                target_user=target_user,
                chat=chat,
            )
        else:
            await message.reply_text("Не удалось сохранить модератора (база данных).")
        return True

    removed = await _remove_moderator_row(chat.id, target_id)
    if removed:
        target_line = await format_user_ref(context.bot, target_id, target_user)
        await message.reply_text(
            f"✅ {target_line} больше не модератор этого чата.",
            parse_mode=ParseMode.HTML,
        )
        await audit_repo.write_audit(
            db,
            action=AuditAction.DEMOTE.value,
            actor_id=actor.id,
            target_id=target_id,
            chat_id=chat.id,
            scope=PunishmentScope.CHAT.value,
        )
        await send_moderation_log(
            context.bot,
            action="demote",
            actor=actor,
            target_id=target_id,
            target_user=target_user,
            chat=chat,
        )
    else:
        await message.reply_text("Этот пользователь не был модератором.")
    return True


async def _add_moderator_row(chat_id: int, user_id: int, promoted_by: int) -> bool:
    if not db.pool:
        return False
    async with db.pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO group_moderators (chat_id, user_id, promoted_by, promoted_at)
            VALUES ($1, $2, $3, $4)
            ON CONFLICT (chat_id, user_id) DO UPDATE
            SET promoted_by = EXCLUDED.promoted_by,
                promoted_at = EXCLUDED.promoted_at
            """,
            chat_id,
            user_id,
            promoted_by,
            int(datetime.now().timestamp()),
        )
        return True


async def _remove_moderator_row(chat_id: int, user_id: int) -> bool:
    if not db.pool:
        return False
    async with db.pool.acquire() as conn:
        result = await conn.execute(
            "DELETE FROM group_moderators WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        )
        return result != "DELETE 0"


async def _handle_warn(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    warn_action: tuple[str, Optional[str]],
) -> bool:
    message = update.message
    actor = update.effective_user
    chat = message.chat
    kind, reason = warn_action

    if not await perms.can_use_moderation_commands(db, actor.id, chat.id):
        return True

    target_id = message_cache.resolve_reply_user_id(message)
    if target_id is None:
        await message.reply_text(
            "Ответьте на сообщение пользователя для варна.",
            parse_mode=ParseMode.HTML,
        )
        return True

    allowed, deny_reason = await perms.can_punish_target(
        db, context.bot, actor.id, chat.id, target_id
    )
    if not allowed:
        await message.reply_text(
            deny_reason or "Недостаточно прав для этого действия."
        )
        return True

    target_user = reply_target_user(message)
    await db.add_user(target_id)

    if kind == "clear":
        text = await warnings_service.clear_user_warnings(
            db,
            context.bot,
            chat=chat,
            actor=actor,
            target_id=target_id,
            target_user=target_user,
        )
        await message.reply_text(text, parse_mode=ParseMode.HTML)
        return True

    text, auto_mute = await warnings_service.warn_user(
        db,
        context.bot,
        chat=chat,
        actor=actor,
        target_id=target_id,
        target_user=target_user,
        reason=reason,
    )
    await message.reply_text(text, parse_mode=ParseMode.HTML)
    if auto_mute:
        await message.reply_text(auto_mute, parse_mode=ParseMode.HTML)
    return True


async def _handle_report(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    reason: Optional[str],
) -> bool:
    message = update.message
    reporter = update.effective_user
    chat = message.chat

    target_id = message_cache.resolve_reply_user_id(message)
    if target_id is None:
        await message.reply_text(
            "Ответьте на сообщение нарушителя фразой <b>репорт</b> или <b>жалоба</b>.",
            parse_mode=ParseMode.HTML,
        )
        return True

    if target_id == reporter.id:
        await message.reply_text("Нельзя отправить репорт на себя.")
        return True

    replied = message.reply_to_message
    msg_id = replied.message_id if replied else None
    target_user = reply_target_user(message)
    text = await reports_service.submit_report(
        db,
        context.bot,
        chat=chat,
        reporter=reporter,
        target_id=target_id,
        target_user=target_user,
        message_id=msg_id,
        reason=reason,
    )
    await message.reply_text(text, parse_mode=ParseMode.HTML)
    return True


async def _handle_report_mod(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    report_mod: tuple[str, Optional[int]],
) -> bool:
    message = update.message
    actor = update.effective_user
    chat = message.chat
    kind, report_id = report_mod

    if not await perms.can_use_moderation_commands(db, actor.id, chat.id):
        return True

    if kind == "list":
        text = await reports_service.format_open_reports(
            db, context.bot, chat_id=chat.id
        )
        await message.reply_text(text, parse_mode=ParseMode.HTML)
        return True

    if report_id is None:
        await message.reply_text("Укажите номер репорта, например: репорт закрыть 12")
        return True

    status = "resolved" if kind == "resolve" else "dismissed"
    text = await reports_service.close_report(
        db,
        context.bot,
        chat=chat,
        actor=actor,
        report_id=report_id,
        status=status,
    )
    await message.reply_text(text, parse_mode=ParseMode.HTML)
    return True

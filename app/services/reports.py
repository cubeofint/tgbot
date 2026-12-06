"""User report handling and moderator queue."""
from __future__ import annotations

import html
from typing import Optional, TYPE_CHECKING

from telegram import Bot, Chat, User

from app.domain.types import AuditAction, PunishmentScope
from app.repositories import audit as audit_repo
from app.repositories import chats as chats_repo
from app.repositories import reports as reports_repo
from mod_log import send_moderation_log
from user_format import format_date, format_user_ref

if TYPE_CHECKING:
    from app.db.connection import Database


async def submit_report(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    reporter: User,
    target_id: int,
    target_user: Optional[User] = None,
    message_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> str:
    settings_row = await chats_repo.get_chat_settings(db, chat.id)
    if not settings_row.get("reports_enabled", True):
        return "Репорты в этом чате отключены."

    report_id = await reports_repo.create_report(
        db,
        chat_id=chat.id,
        reporter_id=reporter.id,
        target_id=target_id,
        message_id=message_id,
        reason=reason,
    )
    if report_id is None:
        return "Не удалось сохранить репорт (база данных)."

    target_line = await format_user_ref(bot, target_id, target_user)
    reason_line = (
        f"\nПричина: <i>{html.escape(reason, quote=False)}</i>" if reason else ""
    )

    await audit_repo.write_audit(
        db,
        action=AuditAction.REPORT.value,
        actor_id=reporter.id,
        target_id=target_id,
        chat_id=chat.id,
        scope=PunishmentScope.CHAT.value,
        details=reason or f"report#{report_id}",
    )
    await send_moderation_log(
        bot,
        action="report",
        actor=reporter,
        target_id=target_id,
        target_user=target_user,
        chat=chat,
        details=reason or f"#{report_id}",
    )

    return (
        f"🚩 Репорт <b>#{report_id}</b> на {target_line} принят."
        f"{reason_line}\n"
        f"<i>Модераторы уведомлены. Очередь: «репорты».</i>"
    )


async def format_open_reports(
    db: "Database", bot: Bot, *, chat_id: int, limit: int = 15
) -> str:
    rows = await reports_repo.list_open_reports(db, chat_id, limit=limit)
    total = await reports_repo.count_open_reports(db, chat_id)
    if not rows:
        return "Открытых репортов в этом чате нет."

    lines = [f"<b>Открытые репорты</b> ({total}):", ""]
    for row in rows:
        target = await format_user_ref(bot, int(row["target_id"]), None, with_id=True)
        reason = html.escape(row["reason"] or "—", quote=False)
        when = format_date(int(row["created_at"]))
        lines.append(
            f"• <b>#{row['id']}</b> → {target}\n"
            f"  {reason} · <i>{when}</i>"
        )
    lines.append("")
    lines.append(
        "<i>Закрыть: «репорт закрыть 12» · Отклонить: «репорт отклонить 12»</i>"
    )
    return "\n".join(lines)


async def close_report(
    db: "Database",
    bot: Bot,
    *,
    chat: Chat,
    actor: User,
    report_id: int,
    status: str,
) -> str:
    row = await reports_repo.get_report(db, report_id)
    if not row:
        return f"Репорт #{report_id} не найден."
    if int(row["chat_id"]) != chat.id:
        return "Этот репорт относится к другому чату."
    if row["status"] != "open":
        return f"Репорт #{report_id} уже обработан ({row['status']})."

    ok = await reports_repo.resolve_report(
        db, report_id, resolved_by=actor.id, status=status
    )
    if not ok:
        return f"Не удалось обновить репорт #{report_id}."

    label = "закрыт" if status == "resolved" else "отклонён"
    await audit_repo.write_audit(
        db,
        action=AuditAction.REPORT.value,
        actor_id=actor.id,
        target_id=int(row["target_id"]),
        chat_id=chat.id,
        scope=PunishmentScope.CHAT.value,
        details=f"{status}#{report_id}",
    )
    await send_moderation_log(
        bot,
        action="report",
        actor=actor,
        target_id=int(row["target_id"]),
        chat=chat,
        details=f"{label} #{report_id}",
    )
    return f"✅ Репорт <b>#{report_id}</b> {label}."

"""Per-chat settings and filter control phrases."""
from __future__ import annotations

import html

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.db import db
from app.domain.types import AuditAction, PunishmentScope
from app.repositories import audit as audit_repo
from app.repositories import chats as chats_repo
from app.services import permissions as perms
from group_moderation import is_group_chat
from utils import parse_chat_settings_action


def _on(value: str) -> bool:
    return value == "on"


async def handle_chat_settings(
    update: Update, context: ContextTypes.DEFAULT_TYPE, text: str
) -> bool:
    parsed = parse_chat_settings_action(text)
    if parsed is None:
        return False

    message = update.message
    actor = update.effective_user
    chat = message.chat

    if not is_group_chat(chat):
        await message.reply_text("Настройки чата доступны только в группах.")
        return True

    if not await perms.can_manage_chat_settings(db, actor.id, chat.id):
        return True

    await chats_repo.upsert_chat(db, chat)
    action, value = parsed

    if action == "show":
        row = await chats_repo.get_chat_settings(db, chat.id)
        words = row.get("stop_words") or []
        words_preview = ", ".join(html.escape(w) for w in words[:20]) or "—"
        if len(words) > 20:
            words_preview += f" … (+{len(words) - 20})"
        text_out = (
            f"<b>Настройки чата</b> <code>{chat.id}</code>\n\n"
            f"Капча: <b>{'вкл' if row.get('captcha_enabled') else 'выкл'}</b>\n"
            f"Лимит варнов: <b>{row.get('warn_limit')}</b>\n"
            f"Фильтр ссылок: <b>{'вкл' if row.get('filter_links') else 'выкл'}</b>\n"
            f"Фильтр стоп-слов: <b>{'вкл' if row.get('filter_stopwords') else 'выкл'}</b>\n"
            f"Репорты: <b>{'вкл' if row.get('reports_enabled') else 'выкл'}</b>\n"
            f"Стоп-слова: {words_preview}"
        )
        await message.reply_text(text_out, parse_mode=ParseMode.HTML)
        return True

    ok = False
    detail = ""
    if action == "captcha":
        ok = await chats_repo.set_chat_setting(
            db, chat.id, captcha_enabled=_on(value or "off")
        )
        detail = f"captcha={'on' if _on(value or 'off') else 'off'}"
    elif action == "filter_links":
        ok = await chats_repo.set_chat_setting(
            db, chat.id, filter_links=_on(value or "off")
        )
        detail = f"filter_links={'on' if _on(value or 'off') else 'off'}"
    elif action == "filter_stopwords":
        ok = await chats_repo.set_chat_setting(
            db, chat.id, filter_stopwords=_on(value or "off")
        )
        detail = f"filter_stopwords={'on' if _on(value or 'off') else 'off'}"
    elif action == "warn_limit":
        limit = max(1, min(50, int(value or "3")))
        ok = await chats_repo.set_chat_setting(db, chat.id, warn_limit=limit)
        detail = f"warn_limit={limit}"
    elif action == "stopword_add":
        ok = await chats_repo.add_stop_word(db, chat.id, value or "")
        detail = f"stopword_add={value}"
    elif action == "stopword_del":
        ok = await chats_repo.remove_stop_word(db, chat.id, value or "")
        detail = f"stopword_del={value}"
    else:
        await message.reply_text("Неизвестная настройка.")
        return True

    if not ok:
        await message.reply_text("Не удалось сохранить настройки (БД).")
        return True

    await audit_repo.write_audit(
        db,
        action=AuditAction.SETTINGS.value,
        actor_id=actor.id,
        chat_id=chat.id,
        scope=PunishmentScope.CHAT.value,
        details=detail,
    )
    await message.reply_text(
        f"✅ Настройки обновлены: <code>{html.escape(detail)}</code>",
        parse_mode=ParseMode.HTML,
    )
    return True

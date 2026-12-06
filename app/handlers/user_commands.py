"""User-facing text commands."""
from __future__ import annotations

from datetime import datetime

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.db import db
from app.handlers.common import reply_if_restricted
from app.repositories import audit as audit_repo
from app.repositories import chats as chats_repo
from app.repositories import roles as roles_repo
from app.services import reports as reports_service
from app.services import permissions as perms
from app.services.minecraft_monitor import get_monitor, init_monitor_from_settings
from group_moderation import is_group_chat
from user_format import format_date, format_user_html


async def send_welcome(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    display_name = f"@{user.username}" if user.username else user.first_name

    if await reply_if_restricted(update, user.id):
        return

    await db.add_user(user.id)
    if update.effective_chat and is_group_chat(update.effective_chat):
        await chats_repo.upsert_chat(db, update.effective_chat)

    admin_msg = ""
    if await perms.is_bot_owner(user.id) or await roles_repo.is_ecosystem_staff(
        db, user.id
    ):
        admin_msg = "\n\n<b>Напишите «админ» — справка по модерации.</b>"

    await update.message.reply_text(
        f"<b>Здравствуйте, {display_name}!</b>\n\n"
        f"Напишите <b>помощь</b>, чтобы увидеть доступные действия."
        f"{admin_msg}",
        parse_mode=ParseMode.HTML,
    )


async def send_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if await reply_if_restricted(update, user.id):
        return

    lines = [
        "<b>Доступные фразы</b>",
        "",
        "<b>старт</b> — начало работы",
        "<b>помощь</b> — это сообщение",
        "<b>моя статистика</b> — профиль и статус",
        "<b>статистика</b> — то же самое",
        "",
        "В группе ответом на сообщение:",
        "<b>репорт</b> / <b>жалоба причина</b>",
    ]

    if await perms.is_bot_owner(user.id) or await roles_repo.is_ecosystem_staff(
        db, user.id
    ):
        lines.extend(
            [
                "",
                "<b>Для администрации</b>",
                "<b>админ</b> — справка по модерации",
                "<b>стат бот</b> — статистика бота",
                "",
                "Ответом на сообщение в группе:",
                "<b>мут сутки</b> / <b>бан</b> / <b>кик</b> / <b>варн</b>",
                "<b>повысить</b> / <b>понизить</b>",
            ]
        )

    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def _build_my_stats_text(user, *, chat=None) -> str:
    await db.add_user(user.id)
    record = await db.fetch_user(user.id)

    lines = [
        "≡ <b>Моя статистика</b>",
        "",
        "<b>Профиль</b>",
        f"- <ins>Аккаунт:</ins> {format_user_html(user)}",
    ]

    if record and record.get("registered_on"):
        reg_ts = int(record["registered_on"])
        lines.append(f"- <ins>В боте с:</ins> {format_date(reg_ts)}")
        days = max(0, (int(datetime.now().timestamp()) - reg_ts) // 86400)
        lines.append(f"- <ins>Дней в боте:</ins> {days}")

    lines.append("")
    lines.append("<b>Статус аккаунта</b>")
    is_banned, ban_until = await db.get_ban_status(user.id)
    if is_banned:
        if ban_until:
            lines.append(
                f"- ⛔ <ins>Временный бан</ins> до <b>{format_date(ban_until)}</b>"
            )
        else:
            lines.append("- ⛔ <ins>Заблокирован</ins> в боте")
    else:
        is_muted, mute_until = await db.is_muted(user.id)
        if is_muted:
            lines.append(f"- 🛑 <ins>Мут</ins> до <b>{format_date(mute_until)}</b>")
        else:
            lines.append("- ✅ <ins>Активен</ins>")

    if await perms.is_bot_owner(user.id):
        lines.append("- 👑 <ins>Владелец экосистемы</ins>")
    else:
        role = await roles_repo.get_ecosystem_role(db, user.id)
        if role == "admin":
            lines.append("- 🛡 <ins>Админ экосистемы</ins>")
        elif chat and is_group_chat(chat):
            if await db.is_group_moderator(chat.id, user.id):
                lines.append("- 👮 <ins>Модератор</ins> этой группы")

    lines.append("")
    lines.append(f"<i>Обновлено: {format_date(int(datetime.now().timestamp()))}</i>")
    return "\n".join(lines)


async def send_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if await reply_if_restricted(update, user.id):
        return

    wait_time = await db.check_antispam(user.id, "stats")
    if wait_time:
        await update.message.reply_text(
            f"[<u>АНТИСПАМ</u>] Повторите через <b>{wait_time}</b> с.",
            parse_mode=ParseMode.HTML,
        )
        return

    text = await _build_my_stats_text(user, chat=update.effective_chat)
    keyboard = [[InlineKeyboardButton("Обновить", callback_data="mystats")]]
    await update.message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def send_admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    is_owner = await perms.is_bot_owner(user.id)
    is_staff = await roles_repo.is_ecosystem_staff(db, user.id)
    is_mod = (
        chat
        and is_group_chat(chat)
        and await perms.can_use_moderation_commands(db, user.id, chat.id)
        and not is_owner
        and not is_staff
    )

    if not is_owner and not is_staff and not is_mod:
        return

    lines = [
        "<b>Модерация (ответом на сообщение)</b>\n\n",
        "<b>мут сутки</b> / <b>мут 10m</b> — мут в чате\n",
        "<b>бан</b> / <b>бан сутки</b> — бан в чате\n",
        "<b>размут</b> · <b>разбан</b> · <b>кик</b>\n",
        "<b>варн</b> / <b>варн причина</b> · <b>снять варны</b>\n",
        "\nОбласть (staff): добавьте слово в фразу\n",
        "<b>бан экосистема</b> · <b>мут глобально сутки</b>\n",
        "<b>разбан экосистема</b>\n",
    ]
    if is_owner or is_staff:
        lines.extend(
            [
                "\n<b>Администрация экосистемы:</b>\n",
                "<b>повысить</b> / <b>понизить</b> — модератор чата\n",
                "<b>админ экосистемы</b> / <b>снять админа</b> — роль staff\n",
                "<b>стат бот</b> — сводка\n",
                "<b>статус серверов</b> — Minecraft monitor\n",
            ]
        )
    lines.extend(
        [
            "\n<b>Настройки чата</b> (модераторы):\n",
            "<b>настройки чата</b>\n",
            "<b>капча вкл</b> / <b>капча выкл</b>\n",
            "<b>лимит варнов 3</b>\n",
            "<b>фильтр ссылок вкл</b> · <b>фильтр слов вкл</b>\n",
            "<b>стопслово добавить слово</b>\n",
            "\nПользователи: <b>репорт</b> / <b>жалоба причина</b> (ответом)\n",
            "<b>репорты</b> · <b>репорт закрыть N</b> · <b>репорт отклонить N</b>\n",
        ]
    )
    if not (is_owner or is_staff):
        lines.append(
            "\n<i>Модераторы не могут наказывать других модераторов и админов Telegram.</i>"
        )

    lines.append("\n<i>По умолчанию наказания — scope=chat.</i>")
    lines.append("<i>Бот — админ с блокировкой и удалением сообщений.</i>")

    await update.message.reply_text("".join(lines), parse_mode=ParseMode.HTML)


async def send_bot_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not (
        await perms.is_bot_owner(user.id)
        or await roles_repo.is_ecosystem_staff(db, user.id)
    ):
        return

    total_users = await db.get_total_users()
    total_banned = await db.get_total_banned()
    total_muted = await db.get_total_muted()
    total_chats = await chats_repo.count_chats(db)
    total_audit = await audit_repo.count_audit_events(db)

    await update.message.reply_text(
        f"≡ <b>Статистика бота</b>\n\n"
        f"- <ins>Пользователей:</ins> {total_users}\n"
        f"- <ins>Чатов:</ins> {total_chats}\n"
        f"- <ins>Активных банов:</ins> {total_banned}\n"
        f"- <ins>Активных мутов:</ins> {total_muted}\n"
        f"- <ins>Записей аудита:</ins> {total_audit}",
        parse_mode=ParseMode.HTML,
    )


async def send_reports_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    if not chat or not is_group_chat(chat):
        await update.message.reply_text("Список репортов доступен только в группе.")
        return
    if not await perms.can_use_moderation_commands(db, user.id, chat.id):
        return
    text = await reports_service.format_open_reports(
        db, context.bot, chat_id=chat.id
    )
    await update.message.reply_text(text, parse_mode=ParseMode.HTML)


async def send_mc_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not (
        await perms.is_bot_owner(user.id)
        or await roles_repo.is_ecosystem_staff(db, user.id)
    ):
        chat = update.effective_chat
        if not (
            chat
            and is_group_chat(chat)
            and await perms.can_use_moderation_commands(db, user.id, chat.id)
        ):
            return

    monitor = get_monitor() or init_monitor_from_settings()
    if monitor is None:
        await update.message.reply_text(
            "Мониторинг Minecraft выключен. "
            "Задайте MC_MONITOR_ENABLED=true и MC_MONITOR_SERVERS в .env."
        )
        return

    wait = await update.message.reply_text("Проверяю серверы через status-протокол…")
    text = await monitor.snapshot_text()
    try:
        await wait.edit_text(text, parse_mode=ParseMode.HTML)
    except Exception:
        await update.message.reply_text(text, parse_mode=ParseMode.HTML)


TEXT_HANDLERS = {
    "welcome": send_welcome,
    "help": send_help,
    "stats": send_stats,
    "admin_help": send_admin_help,
    "bot_stats": send_bot_stats,
    "reports_list": send_reports_list,
    "mc_status": send_mc_status,
}

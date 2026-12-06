"""Callback query handlers."""
from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

from app.db import db
from app.handlers.user_commands import _build_my_stats_text
from captcha import captcha_callback_handler
from user_format import format_date


async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query.data and query.data.startswith("cap:"):
        await captcha_callback_handler(update, context)
        return

    if query.data == "mystats":
        user = query.from_user
        is_banned, ban_until = await db.get_ban_status(user.id)
        if is_banned:
            if ban_until:
                await query.answer(
                    f"Временный бан до {format_date(ban_until)}",
                    show_alert=True,
                )
            else:
                await query.answer("Вы заблокированы.", show_alert=True)
            return

        is_muted, mute_until = await db.is_muted(user.id)
        if is_muted:
            await query.answer(
                f"Вы в муте до {format_date(mute_until)}",
                show_alert=True,
            )
            return

        wait_time = await db.check_antispam(user.id, "stats")
        if wait_time:
            await query.answer(
                f"Антиспам: подождите {wait_time} с.",
                show_alert=True,
            )
            return

        await query.answer()
        text = await _build_my_stats_text(
            user, chat=query.message.chat if query.message else None
        )
        keyboard = [[InlineKeyboardButton("Обновить", callback_data="mystats")]]
        await query.edit_message_text(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    await query.answer()

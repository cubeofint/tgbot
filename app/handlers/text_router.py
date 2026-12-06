"""Text message routing."""
from __future__ import annotations

from telegram import Update
from telegram.ext import ContextTypes

from app.db import db
from app.handlers.moderation_commands import handle_moderation_reply
from app.handlers.settings_commands import handle_chat_settings
from app.handlers.user_commands import TEXT_HANDLERS
from app.repositories import chats as chats_repo
from app.services import permissions as perms
from group_moderation import is_group_chat
from message_cache import message_cache
from utils import (
    is_moderation_reply_text,
    normalize_message_text,
    parse_chat_settings_action,
    parse_ecosystem_admin_action,
    parse_promote_action,
    parse_report_action,
    parse_report_mod_action,
    parse_warn_action,
    resolve_text_command,
)


def _bot_username(context: ContextTypes.DEFAULT_TYPE) -> str | None:
    return context.application.bot_data.get("bot_username")


def _looks_like_staff_command(text: str) -> bool:
    return (
        is_moderation_reply_text(text)
        or parse_promote_action(text) is not None
        or parse_warn_action(text) is not None
        or parse_report_action(text) is not None
        or parse_report_mod_action(text) is not None
        or parse_ecosystem_admin_action(text) is not None
        or parse_chat_settings_action(text) is not None
    )


async def text_message_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    message = update.message
    if not message or not message.text:
        return

    message_cache.remember(message)
    user = update.effective_user
    text = normalize_message_text(message.text, _bot_username(context))
    chat = message.chat

    if is_group_chat(chat):
        await chats_repo.upsert_chat(db, chat)

    if is_group_chat(chat) and parse_chat_settings_action(text) is not None:
        if await handle_chat_settings(update, context, text):
            return

    # Staff report queue (no reply required).
    if is_group_chat(chat) and parse_report_mod_action(text) is not None:
        if await perms.can_use_moderation_commands(db, user.id, chat.id):
            await handle_moderation_reply(update, context, text)
            return

    # Reports are available to regular users (reply).
    if is_group_chat(chat) and parse_report_action(text) is not None:
        await handle_moderation_reply(update, context, text)
        return

    if is_group_chat(chat) and await perms.can_use_moderation_commands(
        db, user.id, chat.id
    ):
        if _looks_like_staff_command(text):
            await handle_moderation_reply(update, context, text)
            return

    if await perms.is_bot_owner(user.id) and _looks_like_staff_command(text):
        await handle_moderation_reply(update, context, text)
        return

    action = resolve_text_command(text)
    if action:
        handler = TEXT_HANDLERS.get(action)
        if handler:
            await handler(update, context)

"""Permission checks for ecosystem / chat moderation."""
from __future__ import annotations

from typing import Optional, TYPE_CHECKING

from telegram import Bot
from telegram.constants import ChatMemberStatus
from telegram.error import TelegramError

from app.repositories import roles as roles_repo
from config import settings

if TYPE_CHECKING:
    from app.db.connection import Database


async def is_bot_owner(user_id: int) -> bool:
    return user_id == settings.ADMIN_ID


async def has_chat_moderation_power(
    db: "Database", user_id: int, chat_id: int
) -> bool:
    if await is_bot_owner(user_id):
        return True
    if await roles_repo.is_ecosystem_staff(db, user_id):
        return True
    return await roles_repo.is_chat_moderator_row(db, chat_id, user_id)


async def can_manage_chat_moderators(db: "Database", user_id: int) -> bool:
    if await is_bot_owner(user_id):
        return True
    return await roles_repo.is_ecosystem_staff(db, user_id)


async def can_manage_ecosystem_admins(db: "Database", user_id: int) -> bool:
    if await is_bot_owner(user_id):
        return True
    return await roles_repo.is_ecosystem_owner(db, user_id)


async def can_use_elevated_scope(db: "Database", user_id: int) -> bool:
    """global / ecosystem punishments — staff only."""
    if await is_bot_owner(user_id):
        return True
    return await roles_repo.is_ecosystem_staff(db, user_id)


async def can_manage_chat_settings(
    db: "Database", user_id: int, chat_id: int
) -> bool:
    return await has_chat_moderation_power(db, user_id, chat_id)


async def can_use_moderation_commands(
    db: "Database", user_id: int, chat_id: int
) -> bool:
    return await has_chat_moderation_power(db, user_id, chat_id)


async def is_telegram_chat_admin(bot: Bot, chat_id: int, user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id, user_id)
        return member.status in (
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.OWNER,
        )
    except TelegramError:
        return False


async def can_punish_target(
    db: "Database",
    bot: Bot,
    actor_id: int,
    chat_id: int,
    target_id: int,
) -> tuple[bool, Optional[str]]:
    if target_id == settings.ADMIN_ID or await is_bot_owner(target_id):
        return False, "Нельзя применить действие к администратору бота."

    if target_id == actor_id:
        return False, "Нельзя применить действие к себе."

    if await roles_repo.is_ecosystem_owner(db, target_id):
        return False, "Нельзя наказывать владельца экосистемы."

    if await is_bot_owner(actor_id) or await roles_repo.is_ecosystem_staff(
        db, actor_id
    ):
        return True, None

    if not await roles_repo.is_chat_moderator_row(db, chat_id, actor_id):
        return False, None

    if await roles_repo.is_chat_moderator_row(db, chat_id, target_id):
        return False, "Нельзя наказывать другого модератора."

    if await roles_repo.is_ecosystem_staff(db, target_id):
        return False, "Нельзя наказывать администратора экосистемы."

    if await is_telegram_chat_admin(bot, chat_id, target_id):
        return False, "Нельзя наказывать администратора Telegram в этом чате."

    return True, None

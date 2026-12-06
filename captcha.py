"""Math captcha for new group members."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Set, Tuple

from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup, Message, User
from telegram.constants import MessageEntityType, ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import Application, ContextTypes

from config import settings
from group_moderation import MUTED_PERMISSIONS, is_group_chat

logger = logging.getLogger(__name__)

PendingKey = Tuple[int, int]  # (chat_id, user_id)

CAPTCHA_CALLBACK_PREFIX = "cap"
CAPTCHA_API_TIMEOUT = 15.0
CAPTCHA_TICK_INTERVAL = 2.0

# Sentinel queued into Application.update_queue to run expiry checks in the handler pipeline.
CAPTCHA_TICK = object()


@dataclass
class PendingCaptcha:
    chat_id: int
    user: User
    correct_answer: int
    options: list[int]
    expires_at: float
    challenge_message_id: Optional[int] = None
    join_message_id: Optional[int] = None
    messages_to_delete: Set[int] = field(default_factory=set)

    @property
    def key(self) -> PendingKey:
        return (self.chat_id, self.user.id)


def _pending_map(context: ContextTypes.DEFAULT_TYPE) -> Dict[PendingKey, PendingCaptcha]:
    store = context.application.bot_data.setdefault("captcha_pending", {})
    return store


def _lock_for_key(context: ContextTypes.DEFAULT_TYPE, key: PendingKey) -> asyncio.Lock:
    locks: Dict[PendingKey, asyncio.Lock] = context.application.bot_data.setdefault(
        "captcha_locks", {}
    )
    return locks.setdefault(key, asyncio.Lock())


def generate_math_captcha() -> tuple[str, int, list[int]]:
    """Return question text, correct answer, and four button values (shuffled)."""
    a = random.randint(2, 12)
    b = random.randint(2, 12)
    if random.choice([True, False]):
        correct = a + b
        question = f"{a} + {b} = ?"
    else:
        if b > a:
            a, b = b, a
        correct = a - b
        question = f"{a} − {b} = ?"

    wrong = set()
    while len(wrong) < 3:
        candidate = correct + random.randint(-9, 9)
        if candidate != correct and candidate >= 0:
            wrong.add(candidate)
    options = list(wrong) + [correct]
    random.shuffle(options)
    return question, correct, options


def message_involves_user(message: Message, user: User) -> bool:
    """Message from user or containing @username / text mention."""
    if message.from_user and message.from_user.id == user.id:
        return True
    if not message.text and not message.caption:
        return False
    text = message.text or message.caption or ""
    entities = message.entities or message.caption_entities or []
    for ent in entities:
        if ent.type == MessageEntityType.TEXT_MENTION and ent.user and ent.user.id == user.id:
            return True
        if ent.type == MessageEntityType.MENTION and user.username:
            fragment = text[ent.offset : ent.offset + ent.length]
            if fragment.lower() == f"@{user.username}".lower():
                return True
    return False


def _captcha_keyboard(chat_id: int, user_id: int, options: list[int]) -> InlineKeyboardMarkup:
    # Callback carries button index only — correct answer stays server-side.
    buttons = [
        InlineKeyboardButton(
            str(value),
            callback_data=f"{CAPTCHA_CALLBACK_PREFIX}:{chat_id}:{user_id}:{idx}",
        )
        for idx, value in enumerate(options)
    ]
    return InlineKeyboardMarkup([buttons])


def _api_timeouts() -> dict:
    return {
        "read_timeout": CAPTCHA_API_TIMEOUT,
        "write_timeout": CAPTCHA_API_TIMEOUT,
        "connect_timeout": CAPTCHA_API_TIMEOUT,
    }


async def start_captcha_tick_loop(application: Application) -> None:
    """Enqueue periodic ticks (no Telegram API here — safe from background task)."""
    while True:
        await asyncio.sleep(CAPTCHA_TICK_INTERVAL)
        await application.update_queue.put(CAPTCHA_TICK)


async def captcha_tick_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Process expired captchas inside the normal update pipeline (avoids API deadlocks)."""
    if update is not CAPTCHA_TICK:
        return

    now = time.monotonic()
    pending = _pending_map(context)
    for key, state in list(pending.items()):
        if state.expires_at <= now:
            logger.info("Captcha timeout chat=%s user=%s", key[0], key[1])
            await _complete_captcha(context, key, success=False)


async def restrict_until_captcha(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> None:
    try:
        await asyncio.wait_for(
            context.bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                permissions=MUTED_PERMISSIONS,
                use_independent_chat_permissions=True,
                **_api_timeouts(),
            ),
            timeout=CAPTCHA_API_TIMEOUT + 2,
        )
    except asyncio.TimeoutError:
        logger.error("restrict_chat_member timed out chat=%s user=%s", chat_id, user_id)
    except TelegramError as exc:
        logger.warning("Could not restrict new member %s in %s: %s", user_id, chat_id, exc)


async def start_captcha_for_user(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user: User,
    *,
    join_message_id: Optional[int] = None,
) -> None:
    if user.is_bot:
        return
    if user.id == settings.ADMIN_ID:
        return

    pending = _pending_map(context)
    key = (chat_id, user.id)
    pending.pop(key, None)

    await restrict_until_captcha(context, chat_id, user.id)

    question, correct, options = generate_math_captcha()
    display = user.first_name
    if user.username:
        display += f" (@{user.username})"

    sent = await context.bot.send_message(
        chat_id=chat_id,
        text=(
            f"👋 {display}, решите пример за "
            f"<b>{settings.CAPTCHA_TIMEOUT_SECONDS}</b> сек., "
            f"иначе вы будете удалены из группы:\n\n"
            f"<b>{question}</b>"
        ),
        parse_mode=ParseMode.HTML,
        reply_markup=_captcha_keyboard(chat_id, user.id, options),
    )

    pending[key] = PendingCaptcha(
        chat_id=chat_id,
        user=user,
        correct_answer=correct,
        options=options,
        expires_at=time.monotonic() + settings.CAPTCHA_TIMEOUT_SECONDS,
        challenge_message_id=sent.message_id,
        join_message_id=join_message_id,
    )
    logger.info("Captcha started chat=%s user=%s answer=%s", chat_id, user.id, correct)


async def new_chat_members_handler(update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.message
    if not message or not is_group_chat(message.chat):
        return

    from app.db import db
    from app.repositories import chats as chats_repo

    await chats_repo.upsert_chat(db, message.chat)
    chat_settings = await chats_repo.get_chat_settings(db, message.chat.id)
    if not chat_settings.get("captcha_enabled", settings.CAPTCHA_ENABLED):
        return

    join_id = message.message_id
    for user in message.new_chat_members or []:
        await start_captcha_for_user(
            context,
            message.chat.id,
            user,
            join_message_id=join_id,
        )


async def captcha_watch_messages(update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remember messages to delete on failed captcha (from user or mentioning them)."""
    message = update.message
    if not message or not is_group_chat(message.chat):
        return

    pending = _pending_map(context)
    chat_id = message.chat.id
    for key, state in list(pending.items()):
        if key[0] != chat_id:
            continue
        if message_involves_user(message, state.user):
            state.messages_to_delete.add(message.message_id)


async def captcha_callback_handler(update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not query.data.startswith(f"{CAPTCHA_CALLBACK_PREFIX}:"):
        return

    parts = query.data.split(":")
    if len(parts) != 4:
        await query.answer()
        return

    _, chat_id_s, user_id_s, idx_s = parts
    chat_id, user_id, idx = int(chat_id_s), int(user_id_s), int(idx_s)

    if query.from_user.id != user_id:
        await query.answer("Это задание не для вас.", show_alert=True)
        return

    pending = _pending_map(context)
    state = pending.get((chat_id, user_id))
    if not state:
        await query.answer("Время вышло или вы уже прошли проверку.")
        return

    if idx < 0 or idx >= len(state.options):
        await query.answer("Некорректный ответ.", show_alert=True)
        return

    chosen = state.options[idx]
    if chosen != state.correct_answer:
        await query.answer("Неверно. Вы удалены из группы.", show_alert=True)
        await _complete_captcha(context, (chat_id, user_id), success=False)
        return

    await query.answer("Верно! Добро пожаловать.", show_alert=False)
    await _complete_captcha(context, (chat_id, user_id), success=True)


async def _delete_messages(context: ContextTypes.DEFAULT_TYPE, chat_id: int, ids: Set[int]) -> None:
    for mid in ids:
        if not mid:
            continue
        try:
            await asyncio.wait_for(
                context.bot.delete_message(
                    chat_id=chat_id,
                    message_id=mid,
                    **_api_timeouts(),
                ),
                timeout=CAPTCHA_API_TIMEOUT + 2,
            )
        except asyncio.TimeoutError:
            logger.warning("delete_message timed out %s:%s", chat_id, mid)
        except BadRequest as exc:
            logger.debug("delete_message %s:%s: %s", chat_id, mid, exc)
        except TelegramError as exc:
            logger.warning("delete_message %s:%s: %s", chat_id, mid, exc)


async def _kick_user(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    """Kick via ban+unban. Returns True if the user was removed."""
    try:
        await asyncio.wait_for(
            context.bot.ban_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                **_api_timeouts(),
            ),
            timeout=CAPTCHA_API_TIMEOUT + 2,
        )
        await asyncio.wait_for(
            context.bot.unban_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                only_if_banned=True,
                **_api_timeouts(),
            ),
            timeout=CAPTCHA_API_TIMEOUT + 2,
        )
        logger.info("Kicked user %s from chat %s (captcha timeout)", user_id, chat_id)
        return True
    except asyncio.TimeoutError:
        logger.error("Kick timed out chat=%s user=%s", chat_id, user_id)
        return False
    except TelegramError as exc:
        logger.error("Failed to kick %s from %s: %s", user_id, chat_id, exc)
        return False


async def _complete_captcha(
    context: ContextTypes.DEFAULT_TYPE,
    key: PendingKey,
    *,
    success: bool,
) -> None:
    pending = _pending_map(context)
    if key not in pending:
        return

    lock = _lock_for_key(context, key)
    async with lock:
        state = pending.pop(key, None)
        if state is None:
            return
        await _finish_captcha(context, state, success=success)


async def _finish_captcha(
    context: ContextTypes.DEFAULT_TYPE,
    state: PendingCaptcha,
    *,
    success: bool,
) -> None:
    to_delete: Set[int] = set(state.messages_to_delete)
    if state.challenge_message_id:
        to_delete.add(state.challenge_message_id)
    if state.join_message_id:
        to_delete.add(state.join_message_id)

    if success:
        try:
            await asyncio.wait_for(
                context.bot.restrict_chat_member(
                    chat_id=state.chat_id,
                    user_id=state.user.id,
                    permissions=ChatPermissions.all_permissions(),
                    use_independent_chat_permissions=True,
                    **_api_timeouts(),
                ),
                timeout=CAPTCHA_API_TIMEOUT + 2,
            )
        except asyncio.TimeoutError:
            logger.warning("Unrestrict after captcha timed out user=%s", state.user.id)
        except TelegramError as exc:
            logger.warning("Unrestrict after captcha: %s", exc)
        await _delete_messages(context, state.chat_id, to_delete)
        logger.info("Captcha passed chat=%s user=%s", state.chat_id, state.user.id)
        return

    await _delete_messages(context, state.chat_id, to_delete)
    kicked = await _kick_user(context, state.chat_id, state.user.id)

    notice = (
        f"⛔ {state.user.first_name} не прошёл проверку "
        f"за {settings.CAPTCHA_TIMEOUT_SECONDS} сек."
    )
    if kicked:
        notice += " и удалён из группы."
    else:
        notice += ". Не удалось удалить из группы — проверьте права бота."

    try:
        await asyncio.wait_for(
            context.bot.send_message(
                chat_id=state.chat_id,
                text=notice,
                **_api_timeouts(),
            ),
            timeout=CAPTCHA_API_TIMEOUT + 2,
        )
    except (asyncio.TimeoutError, TelegramError) as exc:
        logger.warning("Could not send captcha timeout notice: %s", exc)

    logger.info(
        "Captcha failed chat=%s user=%s kicked=%s",
        state.chat_id,
        state.user.id,
        kicked,
    )

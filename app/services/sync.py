"""Propagate elevated punishments across known ecosystem chats."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Optional, TYPE_CHECKING

from telegram import Bot
from telegram.error import RetryAfter, TelegramError

from app.repositories import chats as chats_repo
from group_moderation import (
    apply_group_ban,
    apply_group_mute,
    apply_group_unban,
    apply_group_unmute,
)

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)

# Pause between chats to reduce FloodWait risk.
_INTER_CHAT_DELAY = 0.35
_MAX_FLOOD_RETRIES = 3


@dataclass
class ChatRef:
    """Minimal chat stub for group_moderation helpers."""

    id: int
    type: str = "supergroup"


@dataclass
class SyncResult:
    attempted: int = 0
    succeeded: int = 0
    failed: int = 0
    skipped: int = 0
    errors: List[str] = field(default_factory=list)

    def summary_ru(self) -> str:
        return (
            f"синхронизация: ок {self.succeeded}/{self.attempted}, "
            f"ошибок {self.failed}, пропущено {self.skipped}"
        )


async def _call_with_flood_retry(coro_factory, *, label: str) -> Optional[str]:
    """Run Telegram op; return error string or None. Handles RetryAfter."""
    for attempt in range(_MAX_FLOOD_RETRIES):
        try:
            return await coro_factory()
        except RetryAfter as exc:
            wait = float(exc.retry_after) + 0.5
            logger.warning("%s FloodWait %.1fs (attempt %s)", label, wait, attempt + 1)
            await asyncio.sleep(wait)
        except TelegramError as exc:
            logger.warning("%s telegram error: %s", label, exc)
            return str(exc)
    return "FloodWait: превышено число повторов"


async def sync_ban_across_chats(
    db: "Database",
    bot: Bot,
    *,
    user_id: int,
    until_timestamp: Optional[int] = None,
    exclude_chat_id: Optional[int] = None,
) -> SyncResult:
    result = SyncResult()
    chat_ids = await chats_repo.list_chat_ids(db)
    for chat_id in chat_ids:
        if exclude_chat_id is not None and chat_id == exclude_chat_id:
            result.skipped += 1
            continue
        result.attempted += 1
        chat = ChatRef(id=chat_id)

        async def _op(c=chat):
            return await apply_group_ban(
                bot, c, user_id, until_timestamp=until_timestamp
            )

        err = await _call_with_flood_retry(
            _op, label=f"sync_ban chat={chat_id} user={user_id}"
        )
        if err:
            result.failed += 1
            if len(result.errors) < 5:
                result.errors.append(f"{chat_id}: {err}")
        else:
            result.succeeded += 1
        await asyncio.sleep(_INTER_CHAT_DELAY)
    return result


async def sync_unban_across_chats(
    db: "Database",
    bot: Bot,
    *,
    user_id: int,
    exclude_chat_id: Optional[int] = None,
) -> SyncResult:
    result = SyncResult()
    chat_ids = await chats_repo.list_chat_ids(db)
    for chat_id in chat_ids:
        if exclude_chat_id is not None and chat_id == exclude_chat_id:
            result.skipped += 1
            continue
        result.attempted += 1
        chat = ChatRef(id=chat_id)

        async def _op(c=chat):
            return await apply_group_unban(bot, c, user_id)

        err = await _call_with_flood_retry(
            _op, label=f"sync_unban chat={chat_id} user={user_id}"
        )
        if err:
            result.failed += 1
            if len(result.errors) < 5:
                result.errors.append(f"{chat_id}: {err}")
        else:
            result.succeeded += 1
        await asyncio.sleep(_INTER_CHAT_DELAY)
    return result


async def sync_mute_across_chats(
    db: "Database",
    bot: Bot,
    *,
    user_id: int,
    mute_until: int,
    exclude_chat_id: Optional[int] = None,
) -> SyncResult:
    result = SyncResult()
    chat_ids = await chats_repo.list_chat_ids(db)
    for chat_id in chat_ids:
        if exclude_chat_id is not None and chat_id == exclude_chat_id:
            result.skipped += 1
            continue
        result.attempted += 1
        chat = ChatRef(id=chat_id)

        async def _op(c=chat):
            return await apply_group_mute(bot, c, user_id, mute_until)

        err = await _call_with_flood_retry(
            _op, label=f"sync_mute chat={chat_id} user={user_id}"
        )
        # Ordinary groups return a Russian error string — count as skipped, not hard fail.
        if err and "обычная группа" in err:
            result.skipped += 1
            result.attempted -= 1
        elif err:
            result.failed += 1
            if len(result.errors) < 5:
                result.errors.append(f"{chat_id}: {err}")
        else:
            result.succeeded += 1
        await asyncio.sleep(_INTER_CHAT_DELAY)
    return result


async def sync_unmute_across_chats(
    db: "Database",
    bot: Bot,
    *,
    user_id: int,
    exclude_chat_id: Optional[int] = None,
) -> SyncResult:
    result = SyncResult()
    chat_ids = await chats_repo.list_chat_ids(db)
    for chat_id in chat_ids:
        if exclude_chat_id is not None and chat_id == exclude_chat_id:
            result.skipped += 1
            continue
        result.attempted += 1
        chat = ChatRef(id=chat_id)

        async def _op(c=chat):
            return await apply_group_unmute(bot, c, user_id)

        err = await _call_with_flood_retry(
            _op, label=f"sync_unmute chat={chat_id} user={user_id}"
        )
        if err:
            result.failed += 1
            if len(result.errors) < 5:
                result.errors.append(f"{chat_id}: {err}")
        else:
            result.succeeded += 1
        await asyncio.sleep(_INTER_CHAT_DELAY)
    return result

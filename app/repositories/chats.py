"""Chat registry and per-chat settings."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, TYPE_CHECKING

from config import settings

if TYPE_CHECKING:
    from app.db.connection import Database
    from telegram import Chat

logger = logging.getLogger(__name__)


def _defaults(chat_id: int) -> Dict[str, Any]:
    return {
        "chat_id": chat_id,
        "captcha_enabled": settings.CAPTCHA_ENABLED,
        "logs_enabled": True,
        "warn_limit": 3,
        "default_mute_seconds": 86400,
        "filter_links": False,
        "filter_stopwords": False,
        "stop_words": [],
        "reports_enabled": True,
    }


async def upsert_chat(db: "Database", chat: "Chat") -> bool:
    if not db.pool or chat is None:
        return False
    now = int(datetime.now().timestamp())
    try:
        async with db.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO chats (chat_id, title, chat_type, registered_on, updated_on)
                    VALUES ($1, $2, $3, $4, $4)
                    ON CONFLICT (chat_id) DO UPDATE
                    SET title = EXCLUDED.title,
                        chat_type = EXCLUDED.chat_type,
                        updated_on = EXCLUDED.updated_on
                    """,
                    chat.id,
                    chat.title,
                    chat.type,
                    now,
                )
                await conn.execute(
                    """
                    INSERT INTO chat_settings (chat_id, captcha_enabled, updated_on)
                    VALUES ($1, NULL, $2)
                    ON CONFLICT (chat_id) DO NOTHING
                    """,
                    chat.id,
                    now,
                )
            return True
    except Exception as e:
        logger.error("upsert_chat %s: %s", getattr(chat, "id", None), e)
        return False


async def get_chat_settings(db: "Database", chat_id: int) -> Dict[str, Any]:
    defaults = _defaults(chat_id)
    if not db.pool:
        return defaults

    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT * FROM chat_settings WHERE chat_id = $1", chat_id
        )
        if not row:
            return defaults
        data = dict(row)
        if data.get("captcha_enabled") is None:
            data["captcha_enabled"] = settings.CAPTCHA_ENABLED
        words = data.get("stop_words")
        if words is None:
            data["stop_words"] = []
        else:
            data["stop_words"] = list(words)
        for key, value in defaults.items():
            data.setdefault(key, value)
        return data


async def set_chat_setting(
    db: "Database",
    chat_id: int,
    *,
    captcha_enabled: Optional[bool] = None,
    logs_enabled: Optional[bool] = None,
    warn_limit: Optional[int] = None,
    default_mute_seconds: Optional[int] = None,
    filter_links: Optional[bool] = None,
    filter_stopwords: Optional[bool] = None,
    stop_words: Optional[List[str]] = None,
    reports_enabled: Optional[bool] = None,
) -> bool:
    if not db.pool:
        return False
    now = int(datetime.now().timestamp())
    try:
        async with db.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT chat_id FROM chat_settings WHERE chat_id = $1", chat_id
            )
            if not row:
                await conn.execute(
                    """
                    INSERT INTO chats (chat_id, title, chat_type, registered_on, updated_on)
                    VALUES ($1, NULL, NULL, $2, $2)
                    ON CONFLICT (chat_id) DO NOTHING
                    """,
                    chat_id,
                    now,
                )
                await conn.execute(
                    """
                    INSERT INTO chat_settings (chat_id, updated_on)
                    VALUES ($1, $2)
                    ON CONFLICT (chat_id) DO NOTHING
                    """,
                    chat_id,
                    now,
                )

            fields = []
            values: list[Any] = []
            idx = 1
            for name, value in (
                ("captcha_enabled", captcha_enabled),
                ("logs_enabled", logs_enabled),
                ("warn_limit", warn_limit),
                ("default_mute_seconds", default_mute_seconds),
                ("filter_links", filter_links),
                ("filter_stopwords", filter_stopwords),
                ("stop_words", stop_words),
                ("reports_enabled", reports_enabled),
            ):
                if value is not None:
                    fields.append(f"{name} = ${idx}")
                    values.append(value)
                    idx += 1

            if not fields:
                return True

            fields.append(f"updated_on = ${idx}")
            values.append(now)
            idx += 1
            values.append(chat_id)

            await conn.execute(
                f"UPDATE chat_settings SET {', '.join(fields)} WHERE chat_id = ${idx}",
                *values,
            )
            return True
    except Exception as e:
        logger.error("set_chat_setting %s: %s", chat_id, e)
        return False


async def add_stop_word(db: "Database", chat_id: int, word: str) -> bool:
    settings_row = await get_chat_settings(db, chat_id)
    words = list(settings_row.get("stop_words") or [])
    normalized = word.strip().lower()
    if not normalized or normalized in words:
        return await set_chat_setting(db, chat_id, stop_words=words)
    words.append(normalized)
    return await set_chat_setting(db, chat_id, stop_words=words)


async def remove_stop_word(db: "Database", chat_id: int, word: str) -> bool:
    settings_row = await get_chat_settings(db, chat_id)
    words = list(settings_row.get("stop_words") or [])
    normalized = word.strip().lower()
    words = [w for w in words if w != normalized]
    return await set_chat_setting(db, chat_id, stop_words=words)


async def count_chats(db: "Database") -> int:
    if not db.pool:
        return 0
    async with db.pool.acquire() as conn:
        return await conn.fetchval("SELECT COUNT(*) FROM chats")


async def list_chat_ids(db: "Database") -> List[int]:
    if not db.pool:
        return []
    async with db.pool.acquire() as conn:
        rows = await conn.fetch("SELECT chat_id FROM chats ORDER BY chat_id")
        return [int(r["chat_id"]) for r in rows]

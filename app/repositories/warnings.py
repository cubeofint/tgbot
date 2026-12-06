"""Per-chat warning points."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)


async def add_warning(
    db: "Database",
    *,
    chat_id: int,
    user_id: int,
    created_by: int,
    reason: Optional[str] = None,
) -> Optional[int]:
    """Add warning; return active count or None on failure."""
    if not db.pool:
        return None
    now = int(datetime.now().timestamp())
    try:
        async with db.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    INSERT INTO warnings (chat_id, user_id, reason, created_by, created_at, active)
                    VALUES ($1, $2, $3, $4, $5, TRUE)
                    """,
                    chat_id,
                    user_id,
                    reason,
                    created_by,
                    now,
                )
                count = await conn.fetchval(
                    """
                    SELECT COUNT(*) FROM warnings
                    WHERE chat_id = $1 AND user_id = $2 AND active = TRUE
                    """,
                    chat_id,
                    user_id,
                )
                return int(count)
    except Exception as e:
        logger.error("add_warning: %s", e)
        return None


async def clear_warnings(db: "Database", chat_id: int, user_id: int) -> int:
    if not db.pool:
        return 0
    try:
        async with db.pool.acquire() as conn:
            result = await conn.execute(
                """
                UPDATE warnings SET active = FALSE
                WHERE chat_id = $1 AND user_id = $2 AND active = TRUE
                """,
                chat_id,
                user_id,
            )
            # "UPDATE N"
            try:
                return int(result.split()[-1])
            except (IndexError, ValueError):
                return 0
    except Exception as e:
        logger.error("clear_warnings: %s", e)
        return 0


async def count_warnings(db: "Database", chat_id: int, user_id: int) -> int:
    if not db.pool:
        return 0
    async with db.pool.acquire() as conn:
        return int(
            await conn.fetchval(
                """
                SELECT COUNT(*) FROM warnings
                WHERE chat_id = $1 AND user_id = $2 AND active = TRUE
                """,
                chat_id,
                user_id,
            )
            or 0
        )


async def list_warnings(
    db: "Database", chat_id: int, user_id: int, limit: int = 10
) -> List[Dict[str, Any]]:
    if not db.pool:
        return []
    async with db.pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM warnings
            WHERE chat_id = $1 AND user_id = $2 AND active = TRUE
            ORDER BY created_at DESC
            LIMIT $3
            """,
            chat_id,
            user_id,
            limit,
        )
        return [dict(r) for r in rows]

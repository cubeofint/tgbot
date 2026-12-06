"""Scoped mute/ban punishments — single source of truth."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)


async def expire_stale(db: "Database") -> None:
    if not db.pool:
        return
    now = int(datetime.now().timestamp())
    async with db.pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE punishments
            SET active = FALSE
            WHERE active = TRUE
              AND until_ts > 0
              AND until_ts <= $1
            """,
            now,
        )


async def get_active_punishment(
    db: "Database",
    user_id: int,
    *,
    punishment_type: str,
    chat_id: Optional[int],
) -> Optional[Dict[str, Any]]:
    """
    Resolve active punishment.
    chat_id=None → global/ecosystem only.
    chat_id set → chat-scoped OR global/ecosystem.
    """
    if not db.pool:
        return None

    await expire_stale(db)
    now = int(datetime.now().timestamp())

    async with db.pool.acquire() as conn:
        if chat_id is None:
            row = await conn.fetchrow(
                """
                SELECT * FROM punishments
                WHERE user_id = $1
                  AND punishment_type = $2
                  AND active = TRUE
                  AND scope IN ('global', 'ecosystem')
                  AND (until_ts = 0 OR until_ts > $3)
                ORDER BY
                  CASE scope WHEN 'global' THEN 0 WHEN 'ecosystem' THEN 1 ELSE 2 END,
                  created_at DESC
                LIMIT 1
                """,
                user_id,
                punishment_type,
                now,
            )
        else:
            row = await conn.fetchrow(
                """
                SELECT * FROM punishments
                WHERE user_id = $1
                  AND punishment_type = $2
                  AND active = TRUE
                  AND (until_ts = 0 OR until_ts > $3)
                  AND (
                    scope IN ('global', 'ecosystem')
                    OR (scope = 'chat' AND chat_id = $4)
                  )
                ORDER BY
                  CASE scope
                    WHEN 'global' THEN 0
                    WHEN 'ecosystem' THEN 1
                    ELSE 2
                  END,
                  created_at DESC
                LIMIT 1
                """,
                user_id,
                punishment_type,
                now,
                chat_id,
            )
        return dict(row) if row else None


async def apply_punishment(
    db: "Database",
    *,
    user_id: int,
    chat_id: Optional[int],
    punishment_type: str,
    scope: str,
    until_ts: int,
    created_by: int,
    reason: Optional[str] = None,
) -> bool:
    if not db.pool:
        return False
    now = int(datetime.now().timestamp())
    try:
        async with db.pool.acquire() as conn:
            async with conn.transaction():
                if scope == "chat" and chat_id is not None:
                    await conn.execute(
                        """
                        UPDATE punishments
                        SET active = FALSE
                        WHERE user_id = $1
                          AND chat_id = $2
                          AND punishment_type = $3
                          AND scope = 'chat'
                          AND active = TRUE
                        """,
                        user_id,
                        chat_id,
                        punishment_type,
                    )
                elif scope in ("global", "ecosystem"):
                    await conn.execute(
                        """
                        UPDATE punishments
                        SET active = FALSE
                        WHERE user_id = $1
                          AND punishment_type = $2
                          AND scope = $3
                          AND active = TRUE
                        """,
                        user_id,
                        punishment_type,
                        scope,
                    )

                await conn.execute(
                    """
                    INSERT INTO punishments (
                        user_id, chat_id, punishment_type, scope,
                        until_ts, reason, active, created_by, created_at
                    )
                    VALUES ($1, $2, $3, $4, $5, $6, TRUE, $7, $8)
                    """,
                    user_id,
                    chat_id,
                    punishment_type,
                    scope,
                    until_ts,
                    reason,
                    created_by,
                    now,
                )
            return True
    except Exception as e:
        logger.error("apply_punishment failed: %s", e)
        return False


async def clear_punishment(
    db: "Database",
    *,
    user_id: int,
    punishment_type: str,
    scope: str,
    chat_id: Optional[int] = None,
) -> bool:
    if not db.pool:
        return False
    try:
        async with db.pool.acquire() as conn:
            if scope == "chat":
                result = await conn.execute(
                    """
                    UPDATE punishments
                    SET active = FALSE
                    WHERE user_id = $1
                      AND chat_id = $2
                      AND punishment_type = $3
                      AND scope = 'chat'
                      AND active = TRUE
                    """,
                    user_id,
                    chat_id,
                    punishment_type,
                )
            else:
                result = await conn.execute(
                    """
                    UPDATE punishments
                    SET active = FALSE
                    WHERE user_id = $1
                      AND punishment_type = $2
                      AND scope = $3
                      AND active = TRUE
                    """,
                    user_id,
                    punishment_type,
                    scope,
                )
            return not result.endswith(" 0")
    except Exception as e:
        logger.error("clear_punishment failed: %s", e)
        return False


async def count_active(
    db: "Database",
    *,
    punishment_type: str,
    scopes: Optional[tuple[str, ...]] = None,
) -> int:
    if not db.pool:
        return 0
    await expire_stale(db)
    now = int(datetime.now().timestamp())
    scopes = scopes or ("global", "ecosystem", "chat")
    async with db.pool.acquire() as conn:
        return int(
            await conn.fetchval(
                """
                SELECT COUNT(DISTINCT user_id) FROM punishments
                WHERE punishment_type = $1
                  AND active = TRUE
                  AND scope = ANY($2::text[])
                  AND (until_ts = 0 OR until_ts > $3)
                """,
                punishment_type,
                list(scopes),
                now,
            )
            or 0
        )

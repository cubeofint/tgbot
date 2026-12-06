"""Persistent moderation audit log."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)


async def write_audit(
    db: "Database",
    *,
    action: str,
    actor_id: int,
    target_id: Optional[int] = None,
    chat_id: Optional[int] = None,
    scope: Optional[str] = None,
    details: Optional[str] = None,
    until_ts: Optional[int] = None,
) -> bool:
    if not db.pool:
        return False
    try:
        async with db.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO audit_log (
                    action, actor_id, target_id, chat_id, scope, details, until_ts, created_at
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                """,
                action,
                actor_id,
                target_id,
                chat_id,
                scope,
                details,
                until_ts,
                int(datetime.now().timestamp()),
            )
            return True
    except Exception as e:
        logger.error("write_audit failed: %s", e)
        return False


async def count_audit_events(db: "Database") -> int:
    if not db.pool:
        return 0
    async with db.pool.acquire() as conn:
        return await conn.fetchval("SELECT COUNT(*) FROM audit_log")

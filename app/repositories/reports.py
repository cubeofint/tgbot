"""User reports repository."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)


async def create_report(
    db: "Database",
    *,
    chat_id: int,
    reporter_id: int,
    target_id: int,
    message_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> Optional[int]:
    if not db.pool:
        return None
    try:
        async with db.pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                INSERT INTO reports (
                    chat_id, reporter_id, target_id, message_id, reason, status, created_at
                )
                VALUES ($1, $2, $3, $4, $5, 'open', $6)
                RETURNING id
                """,
                chat_id,
                reporter_id,
                target_id,
                message_id,
                reason,
                int(datetime.now().timestamp()),
            )
            return int(row["id"]) if row else None
    except Exception as e:
        logger.error("create_report: %s", e)
        return None


async def get_report(db: "Database", report_id: int) -> Optional[Dict[str, Any]]:
    if not db.pool:
        return None
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM reports WHERE id = $1", report_id)
        return dict(row) if row else None


async def list_open_reports(
    db: "Database", chat_id: int, limit: int = 20
) -> List[Dict[str, Any]]:
    if not db.pool:
        return []
    async with db.pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT * FROM reports
            WHERE chat_id = $1 AND status = 'open'
            ORDER BY created_at DESC
            LIMIT $2
            """,
            chat_id,
            limit,
        )
        return [dict(r) for r in rows]


async def resolve_report(
    db: "Database",
    report_id: int,
    *,
    resolved_by: int,
    status: str,
) -> bool:
    if status not in ("resolved", "dismissed"):
        return False
    if not db.pool:
        return False
    try:
        async with db.pool.acquire() as conn:
            result = await conn.execute(
                """
                UPDATE reports
                SET status = $2,
                    resolved_by = $3,
                    resolved_at = $4
                WHERE id = $1 AND status = 'open'
                """,
                report_id,
                status,
                resolved_by,
                int(datetime.now().timestamp()),
            )
            return not result.endswith(" 0")
    except Exception as e:
        logger.error("resolve_report: %s", e)
        return False


async def count_open_reports(db: "Database", chat_id: Optional[int] = None) -> int:
    if not db.pool:
        return 0
    async with db.pool.acquire() as conn:
        if chat_id is None:
            return int(
                await conn.fetchval(
                    "SELECT COUNT(*) FROM reports WHERE status = 'open'"
                )
                or 0
            )
        return int(
            await conn.fetchval(
                "SELECT COUNT(*) FROM reports WHERE chat_id = $1 AND status = 'open'",
                chat_id,
            )
            or 0
        )

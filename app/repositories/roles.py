"""Ecosystem roles and chat moderators."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from app.db.connection import Database

logger = logging.getLogger(__name__)


async def get_ecosystem_role(db: "Database", user_id: int) -> Optional[str]:
    if not db.pool:
        return None
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT role FROM ecosystem_roles WHERE user_id = $1",
            user_id,
        )
        return row["role"] if row else None


async def is_ecosystem_staff(db: "Database", user_id: int) -> bool:
    role = await get_ecosystem_role(db, user_id)
    return role in ("owner", "admin")


async def is_ecosystem_owner(db: "Database", user_id: int) -> bool:
    from config import settings

    if user_id == settings.ADMIN_ID:
        return True
    role = await get_ecosystem_role(db, user_id)
    return role == "owner"


async def grant_ecosystem_role(
    db: "Database",
    user_id: int,
    role: str,
    granted_by: int,
) -> bool:
    if not db.pool:
        return False
    if role not in ("owner", "admin"):
        return False
    try:
        async with db.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO ecosystem_roles (user_id, role, granted_by, granted_at)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (user_id) DO UPDATE
                SET role = EXCLUDED.role,
                    granted_by = EXCLUDED.granted_by,
                    granted_at = EXCLUDED.granted_at
                """,
                user_id,
                role,
                granted_by,
                int(datetime.now().timestamp()),
            )
            return True
    except Exception as e:
        logger.error("grant_ecosystem_role: %s", e)
        return False


async def revoke_ecosystem_role(db: "Database", user_id: int) -> bool:
    if not db.pool:
        return False
    try:
        async with db.pool.acquire() as conn:
            result = await conn.execute(
                "DELETE FROM ecosystem_roles WHERE user_id = $1 AND role <> 'owner'",
                user_id,
            )
            return result != "DELETE 0"
    except Exception as e:
        logger.error("revoke_ecosystem_role: %s", e)
        return False


async def is_chat_moderator_row(db: "Database", chat_id: int, user_id: int) -> bool:
    if not db.pool:
        return False
    async with db.pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT 1 FROM group_moderators WHERE chat_id = $1 AND user_id = $2",
            chat_id,
            user_id,
        )
        return row is not None

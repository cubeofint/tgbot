"""PostgreSQL pool and compatibility façade used by legacy modules."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Dict, Optional

import asyncpg

from app.db.migrate import apply_migrations
from config import settings

logger = logging.getLogger(__name__)


class Database:
    def __init__(self) -> None:
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self) -> None:
        try:
            self.pool = await asyncpg.create_pool(
                settings.db_url,
                min_size=5,
                max_size=20,
                command_timeout=60,
            )
            logger.info("Database connection pool created")
            await apply_migrations(self.pool)
            await self._ensure_owner_role()
        except Exception as e:
            logger.warning(
                "Database connection failed: %s. Running without database.", e
            )
            self.pool = None

    async def disconnect(self) -> None:
        if self.pool:
            await self.pool.close()
            logger.info("Database connection pool closed")

    async def _ensure_owner_role(self) -> None:
        if not self.pool:
            return
        now = int(datetime.now().timestamp())
        async with self.pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO ecosystem_roles (user_id, role, granted_by, granted_at)
                VALUES ($1, 'owner', $1, $2)
                ON CONFLICT (user_id) DO UPDATE
                SET role = 'owner',
                    granted_by = EXCLUDED.granted_by
                """,
                settings.ADMIN_ID,
                now,
            )

    async def fetch_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        if not self.pool:
            return None
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM users WHERE user_id = $1", user_id
            )
            return dict(row) if row else None

    async def add_user(self, user_id: int) -> bool:
        if not self.pool:
            return False
        try:
            async with self.pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO users (
                        user_id, registered_on, is_banned, ban_timer, is_muted, mute_timer
                    )
                    VALUES ($1, $2, FALSE, 0, FALSE, 0)
                    ON CONFLICT (user_id) DO NOTHING
                    """,
                    user_id,
                    int(datetime.now().timestamp()),
                )
                return True
        except Exception as e:
            logger.error("Failed to add user %s: %s", user_id, e)
            return False

    async def get_ban_status(self, user_id: int) -> tuple[bool, int]:
        """Global/ecosystem ban from punishments (blocks bot commands)."""
        from app.repositories.punishments import get_active_punishment

        punishment = await get_active_punishment(
            self, user_id, punishment_type="ban", chat_id=None
        )
        if punishment:
            return True, int(punishment.get("until_ts") or 0)
        return False, 0

    async def is_banned(self, user_id: int) -> bool:
        banned, _ = await self.get_ban_status(user_id)
        return banned

    async def is_muted(self, user_id: int) -> tuple[bool, int]:
        """Global/ecosystem mute from punishments (blocks bot commands)."""
        from app.repositories.punishments import get_active_punishment

        punishment = await get_active_punishment(
            self, user_id, punishment_type="mute", chat_id=None
        )
        if punishment:
            return True, int(punishment.get("until_ts") or 0)
        return False, 0

    async def _update_flag(self, sql: str, *args: Any) -> bool:
        if not self.pool:
            return False
        try:
            async with self.pool.acquire() as conn:
                result = await conn.execute(sql, *args)
                return not result.endswith(" 0")
        except Exception as e:
            logger.error("DB update failed: %s", e)
            return False

    async def ban_user(self, user_id: int, until_timestamp: Optional[int] = None) -> bool:
        """Deprecated: use punishments.apply_punishment. Kept for compatibility."""
        from app.repositories.punishments import apply_punishment

        await self.add_user(user_id)
        return await apply_punishment(
            self,
            user_id=user_id,
            chat_id=None,
            punishment_type="ban",
            scope="global",
            until_ts=int(until_timestamp) if until_timestamp else 0,
            created_by=user_id,
            reason="legacy_ban_user",
        )

    async def unban_user(self, user_id: int) -> bool:
        from app.repositories.punishments import clear_punishment

        ok_g = await clear_punishment(
            self, user_id=user_id, punishment_type="ban", scope="global"
        )
        ok_e = await clear_punishment(
            self, user_id=user_id, punishment_type="ban", scope="ecosystem"
        )
        return ok_g or ok_e

    async def mute_user(self, user_id: int, until_timestamp: int) -> bool:
        from app.repositories.punishments import apply_punishment

        await self.add_user(user_id)
        return await apply_punishment(
            self,
            user_id=user_id,
            chat_id=None,
            punishment_type="mute",
            scope="global",
            until_ts=until_timestamp,
            created_by=user_id,
            reason="legacy_mute_user",
        )

    async def unmute_user(self, user_id: int) -> bool:
        from app.repositories.punishments import clear_punishment

        ok_g = await clear_punishment(
            self, user_id=user_id, punishment_type="mute", scope="global"
        )
        ok_e = await clear_punishment(
            self, user_id=user_id, punishment_type="mute", scope="ecosystem"
        )
        return ok_g or ok_e

    async def check_antispam(self, user_id: int, command_type: str = "default") -> Optional[int]:
        if not self.pool:
            return None
        if user_id == settings.ADMIN_ID:
            return None

        rate_limits = {
            "default": settings.ANTI_SPAM_TIMER,
            "stats": settings.RATE_LIMIT_STATS,
        }
        rate_limit = rate_limits.get(command_type, settings.ANTI_SPAM_TIMER)
        current_time = int(datetime.now().timestamp())

        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT last_checked_on FROM antispam WHERE user_id = $1",
                user_id,
            )

            if not row:
                await conn.execute(
                    "INSERT INTO antispam (user_id, last_checked_on) VALUES ($1, $2)",
                    user_id,
                    current_time,
                )
                return None

            time_passed = current_time - row["last_checked_on"]
            if time_passed > rate_limit:
                await conn.execute(
                    "UPDATE antispam SET last_checked_on = $2 WHERE user_id = $1",
                    user_id,
                    current_time,
                )
                return None

            return rate_limit - time_passed

    async def get_total_users(self) -> int:
        if not self.pool:
            return 0
        async with self.pool.acquire() as conn:
            return await conn.fetchval("SELECT COUNT(*) FROM users")

    async def get_total_banned(self) -> int:
        from app.repositories.punishments import count_active

        return await count_active(
            self, punishment_type="ban", scopes=("global", "ecosystem", "chat")
        )

    async def get_total_muted(self) -> int:
        from app.repositories.punishments import count_active

        return await count_active(
            self, punishment_type="mute", scopes=("global", "ecosystem", "chat")
        )

    async def add_group_moderator(
        self, chat_id: int, user_id: int, promoted_by: int
    ) -> bool:
        if not self.pool:
            return False
        try:
            async with self.pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO group_moderators (chat_id, user_id, promoted_by, promoted_at)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT (chat_id, user_id) DO UPDATE
                    SET promoted_by = EXCLUDED.promoted_by,
                        promoted_at = EXCLUDED.promoted_at
                    """,
                    chat_id,
                    user_id,
                    promoted_by,
                    int(datetime.now().timestamp()),
                )
                return True
        except Exception as e:
            logger.error("add_group_moderator %s:%s: %s", chat_id, user_id, e)
            return False

    async def remove_group_moderator(self, chat_id: int, user_id: int) -> bool:
        if not self.pool:
            return False
        try:
            async with self.pool.acquire() as conn:
                result = await conn.execute(
                    "DELETE FROM group_moderators WHERE chat_id = $1 AND user_id = $2",
                    chat_id,
                    user_id,
                )
                return result != "DELETE 0"
        except Exception as e:
            logger.error("remove_group_moderator %s:%s: %s", chat_id, user_id, e)
            return False

    async def is_group_moderator(self, chat_id: int, user_id: int) -> bool:
        from app.services.permissions import has_chat_moderation_power

        return await has_chat_moderation_power(self, user_id, chat_id)


db = Database()

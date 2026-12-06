"""Apply numbered SQL migrations from app/db/migrations."""
from __future__ import annotations

import logging
from pathlib import Path

import asyncpg

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


async def apply_migrations(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at BIGINT NOT NULL
            )
            """
        )
        rows = await conn.fetch("SELECT version FROM schema_migrations")
        applied = {row["version"] for row in rows}

        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        if not files:
            logger.warning("No migration files found in %s", MIGRATIONS_DIR)
            return

        for path in files:
            version = path.stem
            if version in applied:
                continue
            sql = path.read_text(encoding="utf-8")
            async with conn.transaction():
                await conn.execute(sql)
                await conn.execute(
                    """
                    INSERT INTO schema_migrations (version, applied_at)
                    VALUES ($1, EXTRACT(EPOCH FROM NOW())::BIGINT)
                    """,
                    version,
                )
            logger.info("Applied migration %s", version)

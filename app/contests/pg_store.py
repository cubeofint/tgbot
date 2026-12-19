"""Contest storage for an injected asyncpg pool. No connections on import."""
import json
import secrets
from contextlib import asynccontextmanager
from app.contests import rules


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False)


async def _entries(conn, run):
    rows = await conn.fetch(
        """SELECT ticket, uid, player, excluded, inviter, code
           FROM coint_v3.entries WHERE run=$1 ORDER BY ticket""", run)
    return [dict(row) for row in rows]


class _StaleDraw(Exception):
    """Raised inside the transaction so the provisional UPDATE rolls back."""


class PgStore:
    def __init__(self, pool):
        self.pool = pool

    @asynccontextmanager
    async def _locked(self, run):
        # All mutations of existing runs lock the same parent row first.
        async with self.pool.acquire() as conn:
            async with conn.transaction(isolation="read_committed"):
                row = await conn.fetchrow(
                    """SELECT actor, config::text AS config, closed_at, paused
                       FROM coint_v3.runs WHERE id=$1 FOR UPDATE""", run)
                yield conn, row

    async def create(self, run: int, actor: int, config: dict):
        data = _encode(config)
        inserted = await self.pool.fetchval(
            """INSERT INTO coint_v3.runs(id, actor, config) VALUES ($1,$2,$3::text::jsonb)
               ON CONFLICT(id) DO NOTHING RETURNING TRUE""", run, actor, data)
        if not inserted:
            row = await self.pool.fetchrow(
                "SELECT actor, config::text AS config FROM coint_v3.runs WHERE id=$1", run)
            if not row or row["actor"] != actor or json.loads(row["config"]) != json.loads(data):
                raise ValueError("Contest already exists with different actor or settings")

    async def load(self, run: int) -> dict | None:
        data = await self.pool.fetchval(
            "SELECT config::text FROM coint_v3.runs WHERE id=$1", run)
        return None if data is None else json.loads(data)

    async def owner(self, run: int) -> int | None:
        return await self.pool.fetchval("SELECT actor FROM coint_v3.runs WHERE id=$1", run)

    async def paused(self, run: int) -> bool | None:
        value = await self.pool.fetchval("SELECT paused FROM coint_v3.runs WHERE id=$1", run)
        return None if value is None else bool(value)

    async def entries(self, run: int) -> list[dict]:
        return await _entries(self.pool, run)

    async def runs_for(self, actor: int, page: int, size: int = 6) -> list[dict]:
        """One snapshot, with a lookahead row. Never load the per-player results."""
        rows = await self.pool.fetch(
            """SELECT r.id, r.paused, r.closed_at, r.config::text AS config,
                      r.results->>'winners' AS winners,
                      (SELECT COUNT(*) FROM coint_v3.entries e WHERE e.run=r.id) AS total
               FROM coint_v3.runs r WHERE r.actor=$1
               ORDER BY r.id DESC LIMIT $2 OFFSET $3""", actor, size + 1, page * size)
        return [dict(row, config=json.loads(row["config"]),
                     winners=json.loads(row["winners"]) if row["closed_at"] is not None else None)
                for row in rows]

    async def register(self, run: int, uid: str, player: str, now: int,
                       code: str | None = None) -> int | str:
        async with self._locked(run) as (conn, row):
            if row is None or row["closed_at"] is not None or row["paused"]:
                return "closed"
            config = json.loads(row["config"])
            if not config["start"] <= now < config["end"]:
                return "closed"
            if not all(isinstance(s, str) and s.strip() for s in (uid, player)):
                return "unlinked"
            old = await conn.fetchrow(
                """SELECT ticket, uid, player, excluded FROM coint_v3.entries
                   WHERE run=$1 AND (uid=$2 OR player=$3)""", run, uid, player)
            if old:
                if old["uid"] != uid or old["player"] != player:
                    return "conflict"
                return "excluded" if old["excluded"] else old["ticket"]
            inviter = None
            if code:
                inviter = await conn.fetchval(
                    """SELECT ticket FROM coint_v3.entries
                       WHERE run=$1 AND code=$2 AND NOT excluded""", run, code)
            return await conn.fetchval(
                """INSERT INTO coint_v3.entries(run,ticket,uid,player,joined,inviter,code)
                   SELECT $1, COALESCE(MAX(ticket),0)+1, $2, $3, $4, $5, $6
                   FROM coint_v3.entries WHERE run=$1 RETURNING ticket""",
                run, uid, player, now, inviter, secrets.token_urlsafe(18))

    async def resolve(self, code: str) -> int | None:
        return await self.pool.fetchval(
            "SELECT run FROM coint_v3.entries WHERE code=$1", code)

    async def save(self, run: int, actor: int, now: int, expected: list[dict],
                   results: dict, *, guard=None, seal=None) -> bool:
        try:
            async with self._locked(run) as (conn, row):
                if row is None or row["actor"] != actor or row["closed_at"] is not None:
                    return False
                if row["paused"] or now < json.loads(row["config"])["end"]:
                    return False
                if expected != await _entries(conn, run) or (guard and not guard()):
                    return False
                updated = await conn.fetchval(
                    """UPDATE coint_v3.runs SET results=$2::text::jsonb, closed_at=$3
                       WHERE id=$1 AND closed_at IS NULL RETURNING TRUE""",
                    run, _encode(results), now)
                if updated is not True:
                    return False
                # UPDATE may have waited on another transaction. Do not return False
                # inside the context: that would COMMIT the invalid snapshot.
                if guard and not guard():
                    raise _StaleDraw
                if seal:
                    seal()
            return True
        except _StaleDraw:
            return False

    async def result(self, run: int) -> dict | None:
        data = await self.pool.fetchval(
            "SELECT results::text FROM coint_v3.runs WHERE id=$1", run)
        return None if data is None else json.loads(data)

    async def due(self, now: int) -> list[tuple[int, int]]:
        rows = await self.pool.fetch(
            """SELECT id, actor, config::text AS config FROM coint_v3.runs
               WHERE closed_at IS NULL AND NOT paused
                 AND (config->>'end')::bigint <= $1 AND config->>'mode' = $2
               ORDER BY id""", now, "Автоматически")
        return [(r["id"], r["actor"]) for r in rows if not rules.manual(json.loads(r["config"]))]

    async def exclude(self, run: int, actor: int, ticket: int, value: bool) -> bool:
        async with self._locked(run) as (conn, row):
            if not row or row["actor"] != actor or row["closed_at"] is not None:
                return False
            return await conn.fetchval(
                """UPDATE coint_v3.entries SET excluded=$3
                   WHERE run=$1 AND ticket=$2 RETURNING TRUE""", run, ticket, value) is True

    async def pause(self, run: int, actor: int, value: bool) -> bool:
        return await self.pool.fetchval(
            """UPDATE coint_v3.runs SET paused=$3
               WHERE id=$1 AND actor=$2 AND closed_at IS NULL RETURNING TRUE""",
            run, actor, value) is True

"""Exercise store logic with an asyncpg-shaped SQLite test double."""
import json
import re
import sqlite3
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

from app.contests.pg_store import PgStore


class PoolDouble:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("btrim", 1, str.strip)
        self.db.create_function("jsonb_typeof", 1,
                                lambda s: "object" if s and isinstance(json.loads(s), dict) else None)
        ddl = (Path(__file__).resolve().parents[2]/"app/contests/schema_v3.sql").read_text(encoding="utf-8")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(ddl.replace("CREATE SCHEMA IF NOT EXISTS coint_v3;", "")
                              .replace("coint_v3.", ""))
        self.locks = 0

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self, *, isolation):
        assert isolation == "read_committed"
        with self.db:
            self.db.execute("BEGIN")
            yield

    def query(self, sql, args):
        if "FOR UPDATE" in sql:
            assert self.db.in_transaction
            self.locks += 1
        sql = sql.replace(" FOR UPDATE", "").replace("coint_v3.", "")
        sql = sql.replace("(config->>'end')::bigint", "CAST(config->>'end' AS INTEGER)")
        sql = sql.replace("::text", "").replace("::jsonb", "")
        sql = re.sub(r"\$(\d+)", r"?\1", sql)
        return self.db.execute(sql, args)

    async def fetch(self, sql, *args):
        return self.query(sql, args).fetchall()

    async def fetchrow(self, sql, *args):
        return self.query(sql, args).fetchone()

    async def fetchval(self, sql, *args):
        row = await self.fetchrow(sql, *args)
        if row:
            return bool(row[0]) if "RETURNING TRUE" in sql else row[0]


class TestPgStore(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pool = PoolDouble()
        self.addCleanup(self.pool.db.close)
        self.s = PgStore(self.pool)
        self.cfg = dict(start=10, end=20, mode="Автоматически")
        await self.s.create(1, 21, self.cfg)

    async def test_config(self):
        await self.s.create(1, 21, self.cfg)
        with self.assertRaises(ValueError):
            await self.s.create(1, 22, self.cfg)
        with self.assertRaises(ValueError):
            await self.s.create(1, 21, dict(self.cfg, end=25))
        self.assertEqual(await self.s.load(1), self.cfg)
        self.assertIsNone(await self.s.load(9))

    async def test_entries(self):
        register = self.s.register
        for now in (9, 20):
            self.assertEqual(await register(1, "u", "p", now), "closed")
        self.assertEqual(await register(1, " ", "p", 10), "unlinked")
        self.assertEqual(await register(1, "u", "p", 10), 1)
        code = (await self.s.entries(1))[0]["code"]
        self.assertEqual(await self.s.resolve(code), 1)
        self.assertEqual(await register(1, "u", "p", 11, code), 1)
        self.assertEqual(await register(1, "u", "q", 11), "conflict")
        self.assertEqual(await register(1, "v", "p", 11), "conflict")
        self.assertEqual(await register(1, "v", "q", 11, code), 2)
        self.assertFalse(await self.s.exclude(1, 22, 1, True))
        self.assertTrue(await self.s.exclude(1, 21, 1, True))
        self.assertEqual(await register(1, "u", "p", 11), "excluded")
        self.assertEqual(await register(1, "w", "r", 12, code), 3)
        rows = await self.s.entries(1)
        self.assertEqual([r["inviter"] for r in rows], [None, 1, None])
        self.assertTrue(self.pool.locks)

    async def test_schedule(self):
        await self.s.create(2, 22, dict(self.cfg, extra="manual"))
        await self.s.create(3, 23, dict(self.cfg, mode="Вручную"))
        self.assertEqual(await self.s.due(19), [])
        self.assertEqual(await self.s.due(20), [(1, 21)])
        self.assertFalse(await self.s.pause(1, 22, True))
        self.assertTrue(await self.s.pause(1, 21, True))
        self.assertEqual(await self.s.due(20), [])
        self.assertEqual(await self.s.register(1, "u", "p", 12), "closed")
        self.assertFalse(await self.s.save(1, 21, 20, [], {}))
        self.assertTrue(await self.s.pause(1, 21, False))
        self.assertEqual(await self.s.due(21), [(1, 21)])

    async def test_cas(self):
        await self.s.register(1, "u", "p", 10)
        before = await self.s.entries(1)
        await self.s.exclude(1, 21, 1, True)
        self.assertFalse(await self.s.save(1, 21, 20, before, {}))
        rows = await self.s.entries(1)
        self.assertFalse(await self.s.save(1, 22, 20, rows, {}))
        self.assertFalse(await self.s.save(1, 21, 19, rows, {}))
        self.assertIsNone(await self.s.result(1))
        self.assertTrue(await self.s.save(1, 21, 20, rows, {"winners": []}))
        self.assertFalse(await self.s.save(1, 21, 20, rows, {}))
        self.assertFalse(await self.s.exclude(1, 21, 1, False))
        self.assertFalse(await self.s.pause(1, 21, True))
        self.assertEqual(await self.s.due(21), [])
        self.assertEqual(await self.s.result(1), {"winners": []})

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app.contests.live_store import LocalStore


class StoreTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "panel.sqlite"
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE runs(id INTEGER)")
        db.execute("INSERT INTO runs VALUES (1)")
        db.commit()
        db.close()
        self.store = self.connect()
        self.config = dict(start=10, end=20, mode="Автоматически")
        await self.store.create(1, 5, self.config)

    def connect(self):
        store = LocalStore(self.path)
        self.addCleanup(store.close)
        return store

    async def test_creation(self):
        s = self.store
        self.assertIsNone(await s.load(2))
        await s.register(1, "id", "user", 10)
        await s.create(1, 5, dict(reversed(list(self.config.items()))))
        with self.assertRaises(ValueError):
            await s.create(1, 4, self.config)
        with self.assertRaises(ValueError):
            await s.create(1, 5, dict(self.config, end=30))
        other = self.connect()
        self.assertEqual(await other.load(1), self.config)
        self.assertEqual(len(await other.entries(1)), 1)
        self.assertEqual(other.db.execute("SELECT id FROM runs").fetchone()[0], 1)

    async def test_registration(self):
        s = self.store
        for now in (9, 20):
            self.assertEqual(await s.register(1, "u", "p", now), "closed")
        self.assertEqual(await s.register(2, "u", "p", 10), "closed")
        self.assertEqual(await s.register(1, " ", "p", 10), "unlinked")
        self.assertEqual(await s.register(1, "u", "", 10), "unlinked")
        self.assertEqual(await s.register(1, "u", "p", 10), 1)
        self.assertEqual(await s.register(1, "u", "p", 19), 1)
        self.assertEqual(await s.register(1, "u", "q", 19), "conflict")
        self.assertEqual(await s.register(1, "v", "p", 19), "conflict")
        self.assertFalse(await s.exclude(1, 4, 1, True))
        self.assertFalse(await s.exclude(1, 5, 2, True))
        self.assertTrue(await s.exclude(1, 5, 1, True))
        self.assertEqual(await s.register(1, "u", "p", 19), "excluded")
        self.assertTrue(await s.exclude(1, 5, 1, False))
        self.assertEqual(await s.register(1, "u", "p", 19), 1)

    async def test_referrals(self):
        s = self.store
        await s.create(2, 5, self.config)
        await s.register(1, "u", "p", 10)
        code = (await s.entries(1))[0]["code"]
        self.assertRegex(code, r"^[A-Za-z0-9_-]{24}$")
        self.assertEqual(await s.resolve(code), 1)
        self.assertIsNone(await s.resolve("invalid"))
        self.assertEqual(await s.register(2, "v", "q", 11, code), 1)
        self.assertIsNone((await s.entries(2))[0]["inviter"])
        self.assertEqual(await s.register(1, "v", "q", 11, code), 2)
        self.assertEqual(await s.register(1, "w", "r", 11, "invalid"), 3)
        self.assertEqual(await s.register(1, "w", "r", 11, code), 3)
        self.assertEqual([x["inviter"] for x in await s.entries(1)], [None, 1, None])

    async def test_due_and_pause(self):
        s = self.store
        await s.create(2, 5, dict(self.config, mode="Вручную"))
        await s.create(3, 5, dict(self.config, extra="check"))
        self.assertEqual(await s.due(19), [])
        self.assertEqual(await s.due(20), [(1, 5)])
        self.assertFalse(await s.pause(1, 4, True))
        self.assertTrue(await s.pause(1, 5, True))
        self.assertEqual(await s.due(20), [])
        self.assertEqual(await s.register(1, "u", "p", 15), "closed")
        self.assertFalse(await s.save(1, 5, 20, [], {}))
        self.assertTrue(await s.pause(1, 5, False))
        self.assertEqual(await s.due(21), [(1, 5)])

    async def test_save(self):
        s = self.store
        other = self.connect()
        await s.register(1, "u", "p", 15)
        snapshot = await s.entries(1)
        self.assertFalse(await s.save(1, 4, 20, snapshot, {}))
        self.assertFalse(await s.save(1, 5, 19, snapshot, {}))
        await other.exclude(1, 5, 1, True)
        self.assertFalse(await s.save(1, 5, 20, snapshot, {}))
        self.assertIsNone(await s.result(1))
        snapshot = await s.entries(1)
        self.assertTrue(await s.save(1, 5, 20, snapshot, {"winners": []}))
        self.assertFalse(await other.save(1, 5, 21, snapshot, {}))
        self.assertFalse(await other.exclude(1, 5, 1, False))
        self.assertFalse(await other.pause(1, 5, True))
        self.assertEqual(await other.register(1, "v", "q", 15), "closed")
        self.assertEqual(await other.due(21), [])
        self.assertEqual(await self.connect().result(1), {"winners": []})

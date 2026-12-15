import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.contests.panel import Panel, STALE
from app.contests.pg_store import PgStore
from app.contests.publication import Publisher
from app.contests.telegram_panel import route
from tests.contests.test_pg_store import PoolDouble


def button(view, name):
    return next(value for row in view["rows"] for label, value in row if label == name)


class LivePanel(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "panel.sqlite"
        self.pool = PoolDouble()
        self.addCleanup(self.pool.db.close)
        self.store = PgStore(self.pool)
        self.publisher = Publisher(self.path, None, "test_bot")
        self.addCleanup(self.publisher.close)
        self.now = 9
        self.panel = self.open_panel()
        self.addCleanup(lambda: self.panel.close())
        self.config = dict(start=10, end=20, title="Конкурс", mode="Вручную")
        await self.store.create(7, 42, self.config)

    def open_panel(self):
        return Panel(self.path, now=lambda: self.now, store=self.store, delivery=True, auto_draw=True)

    async def listing(self, actor=42):
        home = await self.panel.dispatch_async(actor, "organizer", "/panel")
        self.assertIn("Публикация включена", home["text"])
        self.assertIn("Авторозыгрыш включён", home["text"])
        self.assertNotIn("Демо", str(home))
        return await self.panel.dispatch_async(actor, "organizer", callback=button(home, "Мои конкурсы"))

    async def test_prepared_published_paused_closed_and_reloaded(self):
        first = (await self.listing())["text"]
        self.assertIn("№7 · Конкурс", first)
        self.assertIn("Запланирован", first)
        self.assertIn("подготовлен", first)
        self.now = 10
        await self.store.register(7, "uid", "player", self.now)
        with self.publisher.db as db:
            db.execute("INSERT INTO publication_queue VALUES(7,'post',1,'{}','sent',100)")
            db.execute("INSERT INTO publication_queue VALUES(7,'post',2,'{}','uncertain',NULL)")
        live = (await self.listing())["text"]
        self.assertIn("Идёт · Заявок 1", live)
        self.assertIn("проверь доставку", live)
        self.publisher.resolve(7, "post", 2, message_id=101)
        await self.store.pause(7, 42, True)
        self.assertIn("На паузе", (await self.listing())["text"])
        await self.store.pause(7, 42, False)
        self.now = 20
        self.assertIn("Ожидает итогов", (await self.listing())["text"])
        await self.store.save(7, 42, 20, await self.store.entries(7), {"winners": [1]})
        self.panel.close()
        self.panel = self.open_panel()
        closed = (await self.listing())["text"]
        for expected in ("Завершён", "Победители по местам — №1", "Анонс — опубликован", "Итоги — не отправлены"):
            self.assertIn(expected, closed)

    async def test_ownership_pagination_and_error(self):
        self.assertIn("Конкурсов пока нет", (await self.listing(43))["text"])
        for run in range(1, 7):
            await self.store.create(run, 42, self.config)
        await self.store.create(8, 43, dict(self.config, title="Чужой"))
        first = await self.listing()
        self.assertNotIn("Чужой", first["text"])
        self.assertNotIn("№1 ·", first["text"])
        key = button(first, "Дальше")
        self.assertEqual((await self.panel.dispatch_async(43, "staff", callback=key))["text"], STALE)
        second = await self.panel.dispatch_async(42, "staff", callback=key)
        self.assertIn("№1 ·", second["text"])
        self.assertNotIn("№7 ·", second["text"])
        self.store.runs_for = AsyncMock(side_effect=TimeoutError)
        self.assertIn("Не удалось загрузить", (await self.listing())["text"])

    async def test_plain_messages_skip_role_check(self):
        await self.listing()
        update = SimpleNamespace(effective_chat=SimpleNamespace(type="private", id=42),
                                 effective_user=SimpleNamespace(id=42, is_bot=False),
                                 message=SimpleNamespace(text="hello", photo=[]), callback_query=None)
        role = AsyncMock()
        self.assertFalse(await route(self.panel, update, role, lambda rows: rows))
        role.assert_not_awaited()

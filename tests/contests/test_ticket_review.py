import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.contests.bridge import Bridge
from app.contests.coint_api import CointClient
from app.contests.live_store import LocalStore
from app.contests.operator_console import Console
from app.contests.rehearsal import FixtureBot, FixtureSite, default_config, event


class TicketReview(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "contest.sqlite"
        self.site = FixtureSite()
        self.bot = FixtureBot()
        self.bot.get_chat = AsyncMock(return_value=SimpleNamespace(
            id=102, type="private", username="tester_102"))
        self.open_console()
        self.addCleanup(lambda: self.store.close())
        self.addCleanup(lambda: self.bridge.close())
        config = dict(default_config(), start=1, end=200, mode="Вручную",
                      criteria={"repost": True}, bonuses={"discord": 2})
        await self.store.create(7, 1, config)
        with self.bridge.db:
            self.bridge.db.execute("INSERT INTO bindings(run,actor) VALUES(7,1)")
        await self.store.register(7, "102", "internal-102", 100)

    def open_console(self):
        async def role(actor):
            return "organizer" if actor in (1, 2) else None
        self.store = LocalStore(self.path)
        self.bridge = Bridge(
            self.path, self.store, CointClient("https://example.invalid/lookup", "fixture", self.site.post),
            self.bot, "example_contest_bot", "https://example.invalid/profile", role, now=lambda: 300)
        self.console = Console(self.bridge, None)

    async def send(self, command, actor=1):
        return await self.console.handle(event(actor, command))

    async def test_decision_survives_restart_and_final_breakdown_is_private(self):
        listing = await self.send("/co_tickets 7 1")
        for value in ("Telegram ID 102", "нет решения", "/co_ticket 7 1"):
            self.assertIn(value, listing)
        card = await self.send("/co_ticket 7 1")
        for value in ("@tester_102", "Player_02", "ещё не проверены", "/co_approve 7 1"):
            self.assertIn(value, card)
        self.assertNotIn("internal-", card)
        await self.send("/co_reject 7 1")
        self.bridge.close()
        self.store.close()
        self.open_console()
        self.assertIn("отклонено", await self.send("/co_ticket 7 1"))
        await self.send("/co_approve 7 1")
        await self.send("/co_exclude 7 1")
        self.assertIn("/co_restore 7 1", await self.send("/co_ticket 7 1"))
        await self.send("/co_restore 7 1")
        self.assertEqual(await self.bridge.finish(7, 1), "finished")
        card = await self.send("/co_ticket 7 1")
        for value in ("Основной билет — 1", "Discord — +2", "шансов 3", "подтверждено"):
            self.assertIn(value, card)
        self.assertNotIn("/co_approve", card)
        for cmd in ("reject", "exclude", "restore", "approve"):
            self.assertIn("нельзя", await self.send(f"/co_{cmd} 7 1"))
        public = (await self.bridge.results(7, 1))[0]["text"]
        for value in ("102", "internal-", "проверка", "подтверждено"):
            self.assertNotIn(value, public)

    async def test_no_username_and_changed_binding(self):
        self.bot.get_chat.side_effect = TimeoutError
        self.site.changed.add(102)
        card = await self.send("/co_ticket 7 1")
        self.assertIn("Telegram ID 102", card)
        self.assertNotIn("Player_02", card)
        await self.send("/co_reject 7 1")
        self.assertEqual(await self.bridge.finish(7, 1), "finished")
        self.assertIn("Другой аккаунт COINT", await self.send("/co_ticket 7 1"))

    async def test_access_denied_before_lookups_and_mutations(self):
        for actor in (2, 3):
            for verb in ("tickets", "ticket", "approve", "reject", "exclude", "restore"):
                self.assertIn("Нет доступа", await self.send(f"/co_{verb} 7 1", actor))
        update = event(1, "/co_ticket 7 1")
        update["message"]["chat"]["type"] = "group"
        self.assertIsNone(await self.console.handle(update))
        self.bot.get_chat.assert_not_awaited()
        self.assertIsNone(await self.bridge.approval(7, 1))

    async def test_gap_requires_organizer_review(self):
        self.bridge.finish = AsyncMock(return_value="blocked")
        self.bridge.review = AsyncMock(return_value=True)
        token = (await self.send("/co_finish 7")).split()[-1]
        self.assertIn("/co_review 7", await self.send("/co_confirm " + token))
        self.assertIn("Нет доступа", await self.send("/co_review 7", 2))
        self.assertIn("снята", await self.send("/co_review 7"))
        self.bridge.review.assert_awaited_once_with(7, 1)

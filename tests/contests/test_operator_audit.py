"""Operator authorization, delayed callbacks and overlapping confirmations."""
import asyncio
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock

from app.contests.panel import ACCESS, STALE
from app.contests.rehearsal import event
from app.contests.telegram_panel import route
from tests.contests import test_integration as integration


class OperatorAudit(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = integration.Flow.asyncSetUp

    async def command(self, text, actor=1):
        return await self.console.handle(event(actor, text))

    async def prepare(self):
        await self.b.stage(7, 1, dict(self.config, criteria={"repost": True},
                                      mode="Вручную", bonuses={}))
        await self.store.register(7, "101", "internal-101", 100)

    async def test_old_token_does_not_consume_current_confirmation(self):
        await self.prepare()
        old = (await self.command("/co_post 7")).split()[-1]
        current = (await self.command("/co_post 7")).split()[-1]
        self.assertIn("недействительно", await self.command("/co_confirm " + old))
        replies = await asyncio.gather(*(self.command("/co_confirm " + current) for _ in range(3)))
        self.assertEqual(len(self.bot.posts), 1)
        self.assertEqual(sum("подтверждена" in r for r in replies), 1)
        self.assertEqual(sum("недействительно" in r for r in replies), 2)

    async def test_rejected_confirmation_does_not_revive_after_role_returns(self):
        await self.prepare()
        confirm = "/co_confirm " + (await self.command("/co_post 7")).split()[-1]
        role = self.b.role
        self.b.role = AsyncMock(return_value=None)
        self.assertIn("Нет доступа", await self.command(confirm))
        self.b.role = role
        self.assertIn("недействительно", await self.command(confirm))
        self.assertFalse(self.bot.posts)

    async def test_store_owner_mismatch_denies_ticket_access(self):
        await self.prepare()
        with self.store.db:
            self.store.db.execute("UPDATE live_runs SET actor=2 WHERE run=7")
        for actor in (1, 2):
            for verb in ("ticket", "tickets", "approve", "exclude"):
                self.assertIn("Нет доступа", await self.command(f"/co_{verb} 7 1", actor))
        self.assertIsNone(await self.b.approval(7, 1))
        self.assertFalse((await self.store.entries(7))[0]["excluded"])

    async def test_revoke_role_during_card_lookup_hides_identity(self):
        await self.prepare()
        started, release = asyncio.Event(), asyncio.Event()

        async def profile(*, chat_id):
            started.set()
            await release.wait()
            return NS(type="private", id=chat_id, username="private_name")

        self.bot.get_chat = profile
        task = asyncio.create_task(self.command("/co_ticket 7 1"))
        try:
            await asyncio.wait_for(started.wait(), 2)
            self.b.role = AsyncMock(return_value=None)
        finally:
            release.set()
            reply = await asyncio.wait_for(task, 2)
        self.assertIn("Нет доступа", reply)
        for value in ("Telegram ID", "private_name", "internal-101", "Player_01"):
            self.assertNotIn(value, reply)

    async def test_no_decision_change_during_draw_or_after_seal(self):
        await self.prepare()
        self.assertIn("сохранено", await self.command("/co_approve 7 1"))
        self.clock = 211
        started, release = asyncio.Event(), asyncio.Event()
        original = self.b.engine._check

        async def wait_for_draw(*args):
            result = await original(*args)
            started.set()
            await release.wait()
            return result

        self.b.engine._check = wait_for_draw
        task = asyncio.create_task(self.b.finish(7, 1))
        try:
            await asyncio.wait_for(started.wait(), 2)
            self.assertNotIn("сохранено", await self.command("/co_reject 7 1"))
            self.assertTrue(await self.b.approval(7, 1))
        finally:
            release.set()
            outcome = await asyncio.wait_for(task, 2)
        self.assertEqual(outcome, "finished")
        self.assertIn("нельзя", await self.command("/co_reject 7 1"))
        self.assertTrue(await self.b.approval(7, 1))
        self.assertEqual((await self.store.result(7))["winners"], [1])

    async def test_revoke_role_during_exclusion(self):
        await self.prepare()
        result = self.store.result

        async def revoke(run):
            self.b.role = AsyncMock(return_value=None)
            return await result(run)

        self.store.result = revoke
        self.assertIn("Нет доступа", await self.command("/co_exclude 7 1"))
        self.assertFalse((await self.store.entries(7))[0]["excluded"])

    async def test_revoke_role_during_manual_decision(self):
        await self.prepare()
        entries = self.store.entries

        async def revoke(run):
            self.b.role = AsyncMock(return_value=None)
            return await entries(run)

        self.store.entries = revoke
        self.assertIn("Нет доступа", await self.command("/co_approve 7 1"))
        self.assertIsNone(await self.b.approval(7, 1))

    async def test_revoke_role_while_loading_page_and_duplicate_button(self):
        started, release = asyncio.Event(), asyncio.Event()
        role = AsyncMock(return_value="organizer")

        async def slow_page(actor, page):
            started.set()
            await release.wait()
            return [dict(id=7, config=self.config, paused=False, total=1,
                         closed_at=None, winners=None)]

        self.panel.store = NS(runs_for=AsyncMock(side_effect=slow_page))
        view = await self.panel.dispatch_async(1, "organizer", "/panel")
        data = next(key for row in view["rows"] for label, key in row if label == "Мои конкурсы")
        msg = NS(edit_text=AsyncMock(), reply_text=AsyncMock())
        update = NS(effective_chat=NS(id=1, type="private"), effective_user=NS(id=1, is_bot=False),
                    callback_query=NS(message=msg, data=data, answer=AsyncMock()))
        task = asyncio.create_task(route(self.panel, update, role, lambda rows: rows))
        try:
            await asyncio.wait_for(started.wait(), 2)
            self.assertFalse(self.panel.db.in_transaction)
            duplicate = await self.panel.dispatch_async(1, "organizer", callback=data)
            self.assertEqual(duplicate["text"], STALE)
            role.return_value = None
        finally:
            release.set()
            await asyncio.wait_for(task, 2)
        self.panel.store.runs_for.assert_awaited_once()
        self.assertEqual(msg.edit_text.await_args.args[0], ACCESS)
        self.assertFalse(self.panel.active(1))

    async def test_only_owner_can_inspect_pending_and_review_cannot_discard(self):
        await self.prepare()
        self.b.intake = NS(count=Mock(return_value=4))
        self.b.review = AsyncMock(return_value=True)
        self.assertIn("Нет доступа", await self.command("/co_pending 7", 2))
        self.b.intake.count.assert_not_called()
        self.assertIn("4", await self.command("/co_pending 7"))
        self.assertIn("4", await self.command("/co_review 7"))
        self.b.review.assert_not_awaited()
        self.b.finish = AsyncMock(return_value="blocked")
        token = (await self.command("/co_finish 7")).split()[-1]
        reply = await self.command("/co_confirm " + token)
        self.assertIn("повторной проверки", reply)
        self.assertIn("/co_pending 7", reply)

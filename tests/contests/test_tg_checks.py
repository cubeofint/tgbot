import asyncio
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import AsyncMock, patch

from app.contests.tg_checks import CommentJournal, TelegramChecks


def member(uid=1, status="administrator", **kw):
    return Obj(user=Obj(id=uid), status=status, **kw)


class MembershipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = Obj(id=1, get_chat_member=AsyncMock(), get_chat=AsyncMock())
        self.checks = TelegramChecks(self.api)

    async def test_statuses(self):
        for status, flag, expected in [
                ("member", None, True), ("administrator", None, True),
                ("creator", None, True), ("left", None, False), ("kicked", None, False),
                ("restricted", True, True), ("restricted", False, False)]:
            self.api.get_chat_member.side_effect = [member(), member(9, status, is_member=flag)]
            self.assertIs(await self.checks.membership("@group", "9"), expected)
            self.api.get_chat_member.assert_called_with(chat_id="@group", user_id=9)

    async def test_uncertain(self):
        for result in [member(10), member(9, "unknown"), member(9, "restricted", is_member=1)]:
            self.api.get_chat_member.side_effect = [member(), result]
            with self.assertRaises(ValueError):
                await self.checks.membership("@group", "9")
        self.api.get_chat_member.side_effect = [member(1, "member")]
        with self.assertRaises(PermissionError):
            await self.checks.membership("@group", "9")

    async def test_retry(self):
        self.api.get_chat_member.side_effect = [member(), TimeoutError(), member(9)]
        with patch("app.contests.tg_checks.asyncio.sleep", new_callable=AsyncMock) as sleep:
            self.assertTrue(await self.checks.membership("@group", "9"))
            sleep.assert_awaited_once()

    async def test_timeout(self):
        async def stall(**kwargs):
            await asyncio.sleep(10)
        self.api.get_chat_member.side_effect = stall
        with self.assertRaises(TimeoutError):
            await TelegramChecks(self.api, timeout=.01, retries=0).membership("@group", "9")

    async def test_preflight(self):
        cfg = dict(groups=["@group"], target="@posts", bonuses={"comment": 1})
        channel = Obj(type="channel", id=-1, linked_chat_id=-2)
        group = Obj(type="supergroup", id=-2, linked_chat_id=-1)
        self.api.get_chat.side_effect = [channel, group, channel, channel, group]
        self.api.get_chat_member.return_value = member(can_post_messages=True)
        self.assertEqual(await self.checks.preflight(cfg), [])
        self.api.get_chat_member.side_effect = [RuntimeError("secret"), member(can_post_messages=False)]
        errors = await self.checks.preflight(cfg)
        self.assertEqual(len(errors), 2)
        self.assertNotIn("secret", str(errors))
        self.api.get_chat_member.side_effect = None
        group.linked_chat_id = -3
        self.assertEqual(len(await self.checks.preflight(cfg)), 1)


def event():
    chat = Obj(id=-2, type="supergroup")
    root = Obj(chat=chat, is_automatic_forward=True, forward_from_message_id=44,
               forward_from_chat=Obj(id=-1, type="channel"))
    return Obj(message=Obj(chat=chat, reply_to_message=root, from_user=Obj(id=9, is_bot=False),
                           message_id=100, text="да", date=datetime.fromtimestamp(10, timezone.utc)))


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.log = CommentJournal(self.db, -1, 44, -2, 10, 20)

    def test_scoped(self):
        self.assertTrue(self.log.record(event()))
        self.assertFalse(self.log.record(event()))
        self.assertTrue(self.log.has("9"))
        self.assertFalse(self.log.has("10"))
        for key in [(-3,44,-2,10,20), (-1,45,-2,10,20), (-1,44,-3,10,20), (-1,44,-2,11,20)]:
            self.assertFalse(CommentJournal(self.db, *key).has("9"))
        self.db.rollback()
        self.assertFalse(self.log.has("9"))

    def test_unrelated(self):
        for changes in [dict(chat=Obj(id=-3)), dict(sender_chat=Obj(id=-1)),
                        dict(from_user=Obj(id=9, is_bot=True)), dict(text="  "),
                        dict(reply_to_message=None), dict(forward_date=True),
                        dict(date=datetime.fromtimestamp(20, timezone.utc))]:
            update = event()
            vars(update.message).update(changes)
            self.assertFalse(self.log.record(update))
        for changes in [dict(is_automatic_forward=False), dict(forward_from_message_id=45),
                        dict(forward_from_chat=Obj(id=-5, type="channel")), dict(chat=Obj(id=-4))]:
            update = event()
            vars(update.message.reply_to_message).update(changes)
            self.assertFalse(self.log.record(update))
        self.assertFalse(self.log.record(Obj(edited_message=event().message)))
        self.assertFalse(self.log.has("9"))

import unittest
from unittest.mock import AsyncMock, call

from app.contests.player import PlayerRouter


CODE = "ab_-" * 6
ACCOUNT = "https://example.org/account"


def update(value, callback=False, kind="private", cid=13, bot=False):
    user = {"id": 13, "is_bot": bot}
    message = {"chat": {"type": kind, "id": cid}}
    if callback:
        return {"callback_query": {"from": user, "message": message, "data": value}}
    return {"message": {**message, "from": user, "text": value}}


def button(reply):
    return reply["reply_markup"]["inline_keyboard"][-1][0]["callback_data"]


class PlayerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = AsyncMock()
        self.handle = PlayerRouter(self.api, ACCOUNT, "@test_bot").handle

    async def test_ignore_unrelated_events(self):
        for event in [{}, {"callback_query": {"data": "co:ticket:1"}},
                      update("/start"), update("/start co_0"), update("/start co_-1"),
                      update("/start co_9223372036854775808"), update("/start co_1 extra"),
                      update("/start co_ref_" + CODE[:-1]), update("/start co_ref_" + CODE + "x"),
                      update("/admin"), update("/link", bot=True), update("/link", cid=42),
                      update("/link", kind="group"), update("co:ticket:4"),
                      update("co:ticket:4", True, "supergroup"), update("co:ticket:4", True, cid=5),
                      update("co:ticket:4", True, bot=True), update("/link", True),
                      update("other:retry:co_1", True), update("co:admin", True)]:
            self.assertIsNone(await self.handle(event), event)
        self.assertFalse(self.api.mock_calls)

    async def test_link(self):
        self.api.linked.side_effect = [False, True]
        first = await self.handle(update("/link"))
        self.assertEqual(first["reply_markup"]["inline_keyboard"][0][0]["url"], ACCOUNT)
        self.assertIn("привязан", (await self.handle(update("/link")))["text"])
        self.api.linked.assert_awaited_with("13")

    async def test_referral_survives_rechecks(self):
        self.api.resolve.return_value = 10
        self.api.join.side_effect = [
            {"status": "unlinked"}, {"status": "subscribe", "groups": ["@first", "@second"]},
            {"status": "retry"}, {"status": "registered", "ticket": 77, "code": "z"*24}]
        event = update("/start co_ref_" + CODE)
        for i in range(4):
            reply = await self.handle(event)
            self.assertEqual(reply["chat_id"], 13)
            if i == 1:
                self.assertIn("@first\n@second", reply["text"])
            self.assertLessEqual(len(button(reply).encode()), 64)
            event = update(button(reply), True)
        self.assertIn("77", reply["text"])
        self.assertIn("https://t.me/test_bot?start=co_ref_" + "z"*24, reply["text"])
        self.assertNotIn(CODE, reply["text"])
        self.assertEqual(self.api.join.await_args_list, [call(10, "13", CODE)] * 4)
        self.api.resolve.assert_awaited_with(CODE)
        self.api.ticket.return_value = {"status": "registered", "ticket": 77, "code": None}
        self.assertNotIn("https", (await self.handle(event))["text"])
        self.api.ticket.assert_awaited_once_with(10, "13")

    async def test_unknown_code(self):
        self.api.resolve.return_value = None
        reply = await self.handle(update("/start co_ref_" + CODE))
        self.assertIn("не найден", reply["text"])
        self.api.join.assert_not_awaited()

    async def test_ticket_retry_never_registers(self):
        self.api.ticket.side_effect = [{"status": "retry"}, {"status": "missing"}]
        reply = await self.handle(update("co:ticket:123", True))
        self.assertIn("Билета пока нет", (await self.handle(update(button(reply), True)))["text"])
        self.assertEqual(self.api.ticket.await_count, 2)
        self.api.join.assert_not_awaited()

    async def test_direct_entry(self):
        for status in ("closed", "conflict", "excluded", "unknown"):
            self.api.join.return_value = {"status": status}
            reply = await self.handle(update("/start co_123"))
            self.assertNotIn("reply_markup", reply)
            self.api.join.assert_awaited_with(123, "13", None)
        self.api.resolve.assert_not_awaited()

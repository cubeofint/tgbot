import asyncio
import json
import unittest
from unittest.mock import AsyncMock

from app.contests.coint_api import CointClient, CointProtocolError, CointTemporaryError


URL = "https://example.invalid/internal/v1/telegram/lookup"
LINK = {"telegramId": "123", "playerId": "42", "verified": True}
UNLINK = dict(LINK, playerId=None, verified=False)


class CointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.post = AsyncMock()
        self.client = CointClient(URL, "demo", self.post)

    async def lookup(self, data):
        self.post.return_value = (200, json.dumps(data).encode())
        return await self.client.lookup("123")

    async def test_contract(self):
        data = dict(LINK, nickname="Игрок", facts=dict(hours=0, age=2, recent=1,
                                                       discord=False, clean=True))
        self.assertEqual(await self.lookup(data), data)
        self.post.assert_awaited_once_with(URL, {"Authorization": "Bearer demo",
            "Content-Type": "application/json", "Accept": "application/json"}, {"telegramId": "123"})
        self.assertEqual(await self.lookup(LINK), dict(LINK, nickname=None, facts={}))
        self.assertEqual(await self.lookup(UNLINK), UNLINK)

    async def test_reject_inconsistent_data(self):
        for data in [None, [], {}, dict(LINK, telegramId="124"), dict(LINK, verified=1),
                     dict(LINK, playerId=" "), dict(LINK, playerId=42), dict(LINK, nickname=3),
                     dict(UNLINK, playerId="42"), dict(UNLINK, facts={"age": 1}),
                     {"telegramId": "123", "verified": False}]:
            with self.subTest(data=data), self.assertRaises(CointProtocolError):
                await self.lookup(data)
        for facts in [None, [], {"hours": True}, {"recent": -1}, {"clean": 0},
                      {"discord": "true"}, {"age": 1.5}, {"friends": 99}]:
            with self.subTest(facts=facts), self.assertRaises(CointProtocolError):
                await self.lookup(dict(LINK, facts=facts))

    async def test_bad_responses(self):
        for status in (301, 401, 403, 404, 408, 425, 429, 503):
            self.post.return_value = (status, json.dumps(UNLINK).encode())
            error = CointTemporaryError if status >= 408 else CointProtocolError
            with self.subTest(status=status), self.assertRaises(error):
                await self.client.lookup("123")
        for body in (b"{}", b"\xff", b"{", b" " * 16385,
                     b'{"verified":false,"verified":true,"telegramId":"123","playerId":"42"}'):
            self.post.return_value = (200, body)
            with self.assertRaises(CointProtocolError):
                await self.client.lookup("123")

    async def test_unavailable(self):
        self.post.side_effect = ConnectionError("demo")
        with self.assertRaises(CointTemporaryError) as caught:
            await self.client.lookup("123")
        self.assertNotIn("demo", str(caught.exception))

        async def stalled(*args):
            await asyncio.Event().wait()

        with self.assertRaises(CointTemporaryError):
            await CointClient(URL, "demo", stalled, timeout=0.01).lookup("123")
        self.post.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.client.lookup("123")

    async def test_inputs(self):
        for uid in (123, "0", "0123", "-123", "１２３", "123\n"):
            with self.assertRaises(ValueError):
                await self.client.lookup(uid)
        for url, token, timeout in [("http://example.invalid", "demo", 1),
                                    (URL, "demo\n", 1), (URL, "demo", 0)]:
            with self.assertRaises(ValueError):
                CointClient(url, token, self.post, timeout=timeout)
        self.post.assert_not_awaited()

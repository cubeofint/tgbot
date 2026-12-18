import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from app.contests.publication import Publisher, preview_post, preview_results


class PublicationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "queue.sqlite"
        self.bot = SimpleNamespace(
            send_photo=AsyncMock(return_value=SimpleNamespace(message_id=7)),
            send_message=AsyncMock(return_value={"message_id": 8}))
        self.config = dict(target="@channel", title="<test>", description="a & b",
                           prizes=["Gold", "Silver"], start=0, end=3600, groups=["@channel"])

    def publisher(self):
        pub = Publisher(self.path, self.bot, "@coint_bot", enabled=True)
        self.addCleanup(pub.close)
        return pub

    def test_preview(self):
        message, = preview_post(1, dict(self.config, photo="ABC_123"), "@coint_bot")
        self.assertIn("<test>", message["caption"])
        self.assertIsNone(message["parse_mode"])
        self.assertIn("03:00", message["caption"])
        button = message["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(button["url"], "https://t.me/coint_bot?start=co_1")
        for invalid in ("C:/x.jpg", "https://example.com", "../img", "file.jpg"):
            with self.assertRaises(ValueError):
                preview_post(1, dict(self.config, photo=invalid), "coint_bot")
        with self.assertRaises(ValueError):
            preview_post(1, dict(self.config, description="😀"*2050), "coint_bot")

    def test_results(self):
        for invalid in (None, "bad\nname", "1234567", "<b>"):
            message, = preview_results(1, self.config, dict(
                winners=[2, 1], nicknames={"2":"Alex_1", "1":invalid}, uid=1234567))
            self.assertIn("1 место — Alex_1 · билет №2\nПриз — Gold", message["text"])
            self.assertIn("2 место — билет №1\nПриз — Silver", message["text"])
            self.assertNotIn("1234567", message["text"])
        for invalid in ([2,2], [1,2,3], [0], [False]):
            with self.assertRaises(ValueError):
                preview_results(1, self.config, dict(winners=invalid))

    async def test_disabled(self):
        pub = Publisher(self.path, self.bot, "coint_bot")
        self.addCleanup(pub.close)
        self.assertEqual(await pub.publish(1, self.config), [])
        self.bot.send_message.assert_not_called()

    async def test_partial_delivery(self):
        config = dict(self.config, photo="ABC_123", description="😀"*320, prizes=["a"*50]*10)
        self.bot.send_message.side_effect = TimeoutError
        first = self.publisher()
        with self.assertRaises(TimeoutError):
            await first.publish(1, config)
        first.close()
        second = self.publisher()
        with self.assertRaises(RuntimeError):
            await second.publish(1, config)
        second.resolve(1, "post", 2, message_id=9)
        self.assertEqual(await second.publish(1, config), [7, 9])
        self.bot.send_photo.assert_awaited_once()
        self.bot.send_message.assert_awaited_once()
        self.assertNotIn("reply_markup", self.bot.send_photo.call_args.kwargs)
        self.assertIn("reply_markup", self.bot.send_message.call_args.kwargs)

    async def test_concurrent(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def send(**kwargs):
            entered.set()
            await release.wait()
            return {"message_id":8}
        self.bot.send_message.side_effect = send
        pub = self.publisher()
        task = asyncio.create_task(pub.publish(1, self.config))
        await asyncio.wait_for(entered.wait(), 2)
        other = self.publisher()
        with self.assertRaises(RuntimeError):
            await other.publish(1, self.config)
        release.set()
        self.assertEqual(await task, [8])
        self.assertEqual(await other.publish(1, self.config), [8])
        with self.assertRaises(RuntimeError):
            await other.publish(1, dict(self.config, title="changed"))
        self.bot.send_message.assert_awaited_once()
        await other.publish(1, self.config, dict(winners=[]))
        self.assertEqual(self.bot.send_message.await_count, 2)

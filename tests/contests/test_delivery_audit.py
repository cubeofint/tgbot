"""Adversarial provider responses and crash-safe Telegram delivery."""
import asyncio
from pathlib import Path
import ssl
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock

from app.contests.coint_api import CointClient, CointProtocolError, CointTemporaryError
from app.contests.publication import Publisher
from app.contests.rehearsal import default_config
from app.contests.tg_checks import TelegramChecks


class OutboxAudit(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "contest.sqlite"
        self.cfg = dict(default_config(), channel_id=-100, start=1, end=2)
        self.bot = NS(send_message=AsyncMock(), send_photo=AsyncMock())

    def open(self):
        pub = Publisher(self.path, self.bot, "example_bot", enabled=True)
        self.addCleanup(pub.close)
        return pub

    async def test_untrustworthy_receipts_survive_restart_as_uncertain(self):
        for run, receipt in enumerate((
            NS(message_id=7, chat=NS(id=-200, type="channel")),
            {"message_id": 8, "chat": {"id": -100, "type": "supergroup"}},
            {"message_id": 9}, {"message_id": True, "chat": {"type": "channel", "id": -100}},
            NS(message_id=0, chat=NS(type="channel", id=-100)),
            NS(message_id=10, chat=NS(type="channel", id=-100.0)),
        ), 1):
            with self.subTest(run=run):
                pub = self.open()
                self.bot.send_message.return_value = receipt
                with self.assertRaises((ValueError, RuntimeError)):
                    await pub.publish(run, self.cfg)
                pub.close()
                reopened = self.open()
                self.assertEqual(reopened.db.execute(
                    "SELECT state,message_id FROM publication_queue WHERE run=?", (run,)
                ).fetchone(), ("uncertain", None))
                with self.assertRaises(RuntimeError):
                    await reopened.publish(run, self.cfg)
                self.assertEqual(self.bot.send_message.await_count, run)
                reopened.close()

    async def test_receipt_identity_scoped_to_channel_including_manual_recovery(self):
        pub = self.open()
        self.bot.send_message.return_value = NS(message_id=10, chat=NS(type="channel", id=-100))
        self.assertEqual(await pub.publish(1, self.cfg), [10])
        with self.assertRaises(RuntimeError):
            await pub.publish(2, self.cfg)
        pub.close()
        pub = self.open()
        with self.assertRaises(RuntimeError):
            pub.resolve(2, "post", 1, message_id=10)
        pub.resolve(2, "post", 1, message_id=11)
        self.assertEqual(await pub.publish(2, self.cfg), [11])
        self.assertEqual(self.bot.send_message.await_count, 2)
        self.bot.send_message.return_value = {"message_id": 10, "chat": {"type": "channel", "id": -200}}
        self.assertEqual(await pub.publish(3, dict(self.cfg, channel_id=-200)), [10])

    async def test_cancelled_send_does_not_repeat_on_restart(self):
        entered = asyncio.Event()

        async def hold(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        self.bot.send_message.side_effect = hold
        pub = self.open()
        task = asyncio.create_task(pub.publish(1, self.cfg))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        pub.close()
        restarted = self.open()
        with self.assertRaises(RuntimeError):
            await restarted.publish(1, self.cfg)
        self.bot.send_message.assert_awaited_once()


class ProviderAudit(unittest.IsolatedAsyncioTestCase):
    async def test_untrusted_or_malformed_site_response_does_not_verify(self):
        send = AsyncMock()
        client = CointClient("https://example.invalid/lookup", "fixture", send)
        for error in (ssl.SSLCertVerificationError("fixture"), ValueError("fixture")):
            send.side_effect = error
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(CointProtocolError) as caught:
                    await client.lookup("1")
                self.assertNotIn("fixture", str(caught.exception))
        send.side_effect = None
        for extra in (b'"error":"unavailable"', b'"future":NaN', b'"future":Infinity'):
            send.return_value = (200, b'{"telegramId":"1","verified":true,"playerId":"p",' + extra + b'}')
            with self.subTest(extra=extra), self.assertRaises(CointProtocolError):
                await client.lookup("1")
        send.return_value = (429, b'{"telegramId":"1","playerId":null,"verified":false}')
        with self.assertRaises(CointTemporaryError):
            await client.lookup("1")

    async def test_discussion_ids_must_be_integers(self):
        api = NS(id=99, get_chat=AsyncMock(), get_chat_member=AsyncMock(
            return_value=NS(status="administrator", can_post_messages=True, user=NS(id=99))))
        checks = TelegramChecks(api)
        for group_id, linked in [(-200.0, -100), (-200, -100.0)]:
            api.get_chat.side_effect = [
                NS(type="channel", id=-100, linked_chat_id=-200),
                NS(type="supergroup", id=group_id, linked_chat_id=linked),
            ]
            with self.subTest(group_id=group_id, linked=linked), self.assertRaises(ValueError):
                await checks.discussion("@example_channel")

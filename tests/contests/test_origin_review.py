"""Telegram JSON fixtures for PR #1, review task 02."""
from datetime import datetime, timezone
from importlib.util import find_spec
import sqlite3
from types import SimpleNamespace
import unittest

from app.contests.tg_checks import CommentJournal


CHANNEL = {"id": -100101, "type": "channel", "title": "News"}
GROUP = {"id": -100102, "type": "supergroup", "title": "Discussion"}
ORIGIN = {"type": "channel", "chat": CHANNEL, "message_id": 45, "date": 90}
OLD = {"forward_from_chat": CHANNEL, "forward_from_message_id": 45}


def update_json(source):
    root = {"message_id": 1, "date": 95, "chat": GROUP, "is_automatic_forward": True,
            "sender_chat": CHANNEL, **source}
    msg = {"chat": GROUP, "message_id": 2, "text": "OK", "date": 105,
           "from": {"id": 29, "is_bot": False, "first_name": "Guest"},
           "reply_to_message": root}
    return {"update_id": 1001, "message": msg}


class CommentOrigins(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.journal = CommentJournal(self.db, CHANNEL["id"], 45, GROUP["id"], 100, 110)

    def test_attributes_and_api_kwargs_must_agree(self):
        chat = SimpleNamespace(**GROUP)
        origin = SimpleNamespace(type="channel", chat=SimpleNamespace(**CHANNEL), message_id=45)
        root = SimpleNamespace(chat=chat, is_automatic_forward=True, forward_origin=origin,
                               api_kwargs={"forward_origin": dict(ORIGIN, message_id=46)})
        msg = SimpleNamespace(chat=chat, message_id=2, reply_to_message=root, text="OK",
                              date=datetime.fromtimestamp(105, timezone.utc),
                              from_user=SimpleNamespace(id=29, is_bot=False))
        update = SimpleNamespace(message=msg)
        self.assertFalse(self.journal.record(update))
        root.api_kwargs["forward_origin"] = ORIGIN
        self.assertTrue(self.journal.record(update))
        del root.forward_origin
        msg.message_id = 3
        msg.api_kwargs = {"forward_origin": {"type": "user"}}
        self.assertFalse(self.journal.record(update))
        msg.api_kwargs = {}
        self.assertTrue(self.journal.record(update))

    @unittest.skipUnless(find_spec("telegram"), "requires python-telegram-bot")
    def test_update_from_json(self):
        from telegram import Update

        modern = {"forward_origin": ORIGIN}
        for source in (OLD, modern, {**OLD, **modern}):
            with self.subTest(source=source):
                update = Update.de_json(update_json(source), None)
                self.assertTrue(self.journal.record(update))
                self.assertFalse(self.journal.record(update))
                self.assertTrue(self.journal.has("29"))
                self.db.rollback()

        for changes in ({"type": "chat"}, {"message_id": 46}, {"message_id": "45"},
                        {"chat": dict(CHANNEL, id=-100103)}):
            source = {**OLD, "forward_origin": dict(ORIGIN, **changes)}
            self.assertFalse(self.journal.record(Update.de_json(update_json(source), None)))
        for changes in (modern, OLD, {"reply_to_message": {"message_id": 3, "chat": GROUP,
                                                          "date": 103, "text": "reply"}},
                        {"from": {"id": 29, "is_bot": True, "first_name": "Bot"}},
                        {"chat": dict(GROUP, id=-100103)}, {"text": "   "}):
            data = update_json(modern)
            data["message"].update(changes)
            self.assertFalse(self.journal.record(Update.de_json(data, None)))
        self.assertFalse(self.journal.has("29"))

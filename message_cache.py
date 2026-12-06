"""Cache message authors so moderation works when Telegram omits reply_to_message."""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from typing import Optional, Set

from telegram import Message

_MAX_ENTRIES = 3000
_MAX_MESSAGES_PER_USER = 500


class MessageAuthorCache:
    """Maps (chat_id, message_id) → user_id; tracks message ids per user for kick cleanup."""

    def __init__(self, max_entries: int = _MAX_ENTRIES) -> None:
        self._max_entries = max_entries
        self._authors: OrderedDict[tuple[int, int], int] = OrderedDict()
        self._user_messages: dict[tuple[int, int], OrderedDict[int, None]] = defaultdict(
            OrderedDict
        )

    def remember(self, message: Message) -> None:
        if not message.chat or not message.from_user or message.from_user.is_bot:
            return
        chat_id = message.chat.id
        user_id = message.from_user.id
        msg_id = message.message_id

        key = (chat_id, msg_id)
        self._authors[key] = user_id
        self._authors.move_to_end(key)
        while len(self._authors) > self._max_entries:
            self._authors.popitem(last=False)

        user_key = (chat_id, user_id)
        bucket = self._user_messages[user_key]
        bucket[msg_id] = None
        bucket.move_to_end(msg_id)
        while len(bucket) > _MAX_MESSAGES_PER_USER:
            bucket.popitem(last=False)

    def pop_user_message_ids(self, chat_id: int, user_id: int) -> Set[int]:
        """Return and clear cached message ids for user in chat."""
        bucket = self._user_messages.pop((chat_id, user_id), None)
        if not bucket:
            return set()
        return set(bucket.keys())

    def resolve_reply_user_id(self, message: Message) -> Optional[int]:
        """User id of the message being replied to, if known."""
        replied = message.reply_to_message
        if replied:
            if replied.from_user and not replied.from_user.is_bot:
                return replied.from_user.id
            if replied.sender_chat:
                return None

        if not message.chat:
            return None

        reply_id = None
        if message.api_kwargs:
            reply_id = message.api_kwargs.get("reply_to_message_id")

        if reply_id is not None:
            return self._authors.get((message.chat.id, reply_id))

        return None


message_cache = MessageAuthorCache()

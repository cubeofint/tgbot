"""Telegram read checks and local evidence from trusted discussion updates."""
import asyncio
from collections.abc import Mapping
from datetime import datetime
import re
import sqlite3


class _CheckError(ValueError):
    pass


class _RightsError(PermissionError):
    pass


def _uid(value):
    if not isinstance(value, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", value):
        raise _CheckError("Некорректный Telegram ID")
    return int(value)


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{0,31}", value):
        raise _CheckError("Ожидается @имя")
    return value


class TelegramChecks:
    def __init__(self, bot, *, timeout=5.0, retries=1):
        if not 0 < timeout <= 60 or type(retries) is not int or not 0 <= retries <= 3:
            raise _CheckError("Некорректный лимит запросов")
        self.bot, self.timeout, self.retries = bot, timeout, retries

    async def _read(self, method, **kwargs):
        for attempt in range(self.retries + 1):
            try:
                return await asyncio.wait_for(method(**kwargs), self.timeout)
            except Exception as exc:
                # PTB BadRequest also derives from NetworkError. Never retry it.
                kind = type(exc).__name__
                transient = isinstance(exc, (TimeoutError, ConnectionError)) or kind in (
                    "TimedOut", "NetworkError", "RetryAfter")
                if not transient or attempt == self.retries:
                    raise
                delay = getattr(exc, "retry_after", 0.25 * 2 ** attempt)
                if not 0 <= delay <= self.timeout:
                    raise
                await asyncio.sleep(delay)

    async def _member(self, chat, user):
        result = await self._read(self.bot.get_chat_member, chat_id=chat, user_id=user)
        if type(result.user.id) is not int or result.user.id != user:
            raise _CheckError("Ответ Telegram для другого пользователя")
        return result

    async def _admin(self, chat):
        return await self._admin_user(chat, self.bot.id)

    async def _admin_user(self, chat, user):
        member = await self._member(chat, user)
        if member.status not in ("administrator", "creator"):
            raise _RightsError("Нужны права администратора")
        return member

    async def membership(self, group: str, uid: str) -> bool:
        user = _uid(uid)
        await self._admin(_name(group))
        member = await self._member(group, user)
        if member.status in ("creator", "administrator", "member"):
            return True
        if member.status in ("left", "kicked"):
            return False
        if member.status == "restricted" and type(member.is_member) is bool:
            return member.is_member
        raise _CheckError("Неизвестный статус участника")

    async def _channel(self, target):
        channel = await self._read(self.bot.get_chat, chat_id=_name(target))
        if channel.type != "channel" or type(channel.id) is not int or channel.id >= 0:
            raise _CheckError("Для публикации нужен канал")
        member = await self._admin(channel.id)
        if member.status != "creator" and getattr(member, "can_post_messages", None) is not True:
            raise _RightsError("У бота нет права публиковать сообщения")
        return channel

    async def discussion(self, target: str) -> tuple[int, int]:
        channel = await self._channel(target)
        linked = getattr(channel, "linked_chat_id", None)
        if type(linked) is not int or linked >= 0 or linked == channel.id:
            raise _CheckError("Нет привязанной группы обсуждения")
        group = await self._read(self.bot.get_chat, chat_id=linked)
        if (type(group.id) is not int or group.id != linked or group.type != "supergroup"
                or type(group.linked_chat_id) is not int or group.linked_chat_id != channel.id):
            raise _CheckError("Связь группы с каналом не подтверждена")
        await self._admin(linked)
        return channel.id, linked

    async def preflight(self, config: dict) -> list[str]:
        issues = []
        groups = config.get("groups")
        if not isinstance(groups, list):
            issues.append("Подписки должны быть списком @имён")
            groups = []
        for index, name in enumerate(groups, 1):
            try:
                await self._admin(_name(name))
            except Exception as exc:
                issues.append(f"Подписка №{index} ({name}) — {_problem(exc)}")
        try:
            if any(config.get(key, {}).get("comment") for key in ("criteria", "bonuses")):
                await self.discussion(config["target"])
            else:
                await self._channel(config["target"])
        except Exception as exc:
            issues.append(f"Публикация и обсуждение — {_problem(exc)}")
        return issues


def _problem(exc):
    # Do not expose Telegram request URLs or error details in the panel.
    if type(exc) in (_RightsError, _CheckError):
        return str(exc)
    return f"проверка недоступна ({type(exc).__name__})"


def _field(obj, key):
    return obj.get(key) if isinstance(obj, Mapping) else getattr(obj, key, None)


def _values(msg, key):
    # PTB 20.7 stores fields it does not yet know in api_kwargs.
    for source in (msg, getattr(msg, "api_kwargs", None)):
        value = _field(source, key)
        if value is not None:
            yield value


def _forwarded(msg):
    keys = ("forward_origin", "forward_date", "forward_from", "forward_from_chat",
            "forward_from_message_id", "forward_sender_name", "forward_signature")
    return (getattr(msg, "is_automatic_forward", False)
            or any(value is not None for key in keys for value in _values(msg, key)))


def _matches_origin(root, channel, post):
    """Require every supplied representation to identify the same channel post."""
    def valid_chat(chat):
        cid = _field(chat, "id")
        return _field(chat, "type") == "channel" and type(cid) is int and cid == channel

    def valid_post(mid):
        return type(mid) is int and mid == post

    matched = False
    for origin in _values(root, "forward_origin"):
        if (_field(origin, "type") != "channel" or not valid_chat(_field(origin, "chat"))
                or not valid_post(_field(origin, "message_id"))):
            return False
        matched = True
    chats = list(_values(root, "forward_from_chat"))
    posts = list(_values(root, "forward_from_message_id"))
    if chats or posts:
        return bool(chats and posts) and all(map(valid_chat, chats)) and all(map(valid_post, posts))
    return matched


class CommentJournal:
    """Direct replies only. The caller owns the SQLite transaction."""
    def __init__(self, db: sqlite3.Connection, channel_id: int, post_id: int,
                 discussion_id: int, start: int, end: int):
        if (any(type(x) is not int for x in (channel_id, post_id, discussion_id, start, end))
                or not channel_id < 0 < post_id or discussion_id >= 0
                or discussion_id == channel_id or not 0 <= start < end):
            raise _CheckError("Некорректный пост, группа или окно конкурса")
        self.db = db
        self.key = channel_id, post_id, discussion_id
        self.start, self.end = start, end
        db.execute("""CREATE TABLE IF NOT EXISTS tg_comments(
            channel INTEGER NOT NULL, post INTEGER NOT NULL, discussion INTEGER NOT NULL,
            message INTEGER NOT NULL, uid INTEGER NOT NULL, sent INTEGER NOT NULL,
            PRIMARY KEY(discussion,message))""")
        db.execute("""CREATE INDEX IF NOT EXISTS tg_comments_user
                      ON tg_comments(channel,post,discussion,uid,sent)""")

    @staticmethod
    def evidence(update, channel, group, start, end):
        """Validate a direct reply without assuming Telegram acknowledged the post yet."""
        msg = getattr(update, "message", None)
        root = getattr(msg, "reply_to_message", None)
        user = getattr(msg, "from_user", None)
        if (not root or not user or user.is_bot is not False
                or type(user.id) is not int or user.id <= 0
                or getattr(msg, "sender_chat", None) is not None
                or _forwarded(msg)
                or not (getattr(msg, "text", None) or "").strip()
                or msg.chat.id != group or root.chat.id != group
                or msg.chat.type != "supergroup"
                or type(msg.message_id) is not int or msg.message_id <= 0
                or getattr(root, "is_automatic_forward", None) is not True):
            return None
        post = next(_values(root, "forward_from_message_id"), None)
        if post is None:
            post = _field(next(_values(root, "forward_origin"), None), "message_id")
        if type(post) is not int or post <= 0 or not _matches_origin(root, channel, post):
            return None
        if not isinstance(msg.date, datetime) or msg.date.utcoffset() is None:
            return None
        sent = int(msg.date.timestamp())
        if not start <= sent < end:
            return None
        return post, msg.message_id, user.id, sent

    def record(self, update) -> bool:
        channel, post, group = self.key
        evidence = self.evidence(update, channel, group, self.start, self.end)
        if evidence is None or evidence[0] != post:
            return False
        return self.db.execute("""INSERT INTO tg_comments
            (channel,post,discussion,message,uid,sent) VALUES(?,?,?,?,?,?)
            ON CONFLICT(discussion,message) DO NOTHING""",
            (*self.key, *evidence[1:])).rowcount == 1

    def has(self, uid: str) -> bool:
        return self.db.execute("""SELECT 1 FROM tg_comments WHERE
            channel=? AND post=? AND discussion=? AND uid=? AND sent>=? AND sent<? LIMIT 1""",
            (*self.key, _uid(uid), self.start, self.end)).fetchone() is not None

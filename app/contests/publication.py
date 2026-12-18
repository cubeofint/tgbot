"""Local Telegram publication outbox. No credentials or automatic dispatch."""
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3

from app.contests import bonuses
from app.contests import rules


def _positive(n):
    if type(n) is not int or not 0 < n < 2**63:
        raise ValueError("Expected a positive integer")
    return n


def _receipt(response, target):
    """A message id identifies a post only within the channel that sent it."""
    def field(obj, key):
        return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)

    if type(target) is int:
        chat = field(response, "chat")
        cid = field(chat, "id")
        if type(cid) is not int or cid != target or field(chat, "type") != "channel":
            raise RuntimeError("Cannot confirm Telegram delivery to the selected channel")
    return _positive(field(response, "message_id"))


def _date(value):
    return datetime.fromtimestamp(value, timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")


def _size(text):
    return len(text.encode("utf-16-le")) // 2


def _messages(config, text, photo="", button=None):
    target = config["target"]
    if not re.fullmatch(r"@[a-zA-Z][a-zA-Z0-9_]{4,31}", target):
        raise ValueError("Invalid public target")
    channel = config.get("channel_id", target)
    if "channel_id" in config and (type(channel) is not int or channel >= 0):
        raise ValueError("Invalid channel id")
    base = dict(chat_id=channel, parse_mode=None)
    if _size(text) > 4096:
        raise ValueError("Post exceeds 4096 UTF-16 units")
    if photo and not re.fullmatch(r"[a-zA-Z0-9_-]{1,512}", photo):
        raise ValueError("Expected Telegram file_id")
    if photo and _size(text) <= 1024:
        messages = [dict(base, photo=photo, caption=text)]
    else:
        messages = [dict(base, photo=photo)] if photo else []
        messages.append(dict(base, text=text))
    if button:
        messages[-1]["reply_markup"] = {"inline_keyboard": [[button]]}
    return messages


def preview_post(run, config, bot_username):
    name = bot_username.removeprefix("@")
    if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{4,31}", name):
        raise ValueError("Invalid bot username")
    url = f"https://t.me/{name}?start=co_{_positive(run)}"
    prizes = "\n".join(f"{i}. {p}" for i, p in enumerate(config["prizes"], 1))
    text = "\n\n".join(filter(None, [
        "🎁 " + config["title"], config["description"], "Призы\n" + prizes,
        "Условия участия\n" + rules.describe(rules.current(config)),
        bonuses.describe(config),
        f"С {_date(config['start'])} до {_date(config['end'])} МСК.",
    ]))
    return _messages(config, text, config.get("photo"), dict(text="Участвовать", url=url))


def preview_results(run, config, results):
    winners = results["winners"]
    if not isinstance(winners, list) or len(winners) > len(config["prizes"]):
        raise ValueError("Invalid winners")
    lines = [f"🏆 Итоги конкурса №{_positive(run)} «{config['title']}»"]
    seen = set()
    for place, ticket in enumerate(winners, 1):
        if _positive(ticket) in seen:
            raise ValueError("Duplicate ticket")
        seen.add(ticket)
        name = results.get("nicknames", {}).get(str(ticket))
        public = ""
        if isinstance(name, str) and re.fullmatch(r"[\w.-]{1,32}", name) and not name.isdecimal():
            public = name + " · "
        lines.append(f"{place} место — {public}билет №{ticket}\nПриз — {config['prizes'][place-1]}")
    if not winners:
        lines.append("Победителей нет.")
    return _messages(config, "\n\n".join(lines))


class Publisher:
    def __init__(self, path, bot, bot_username, *, enabled=False):
        self.bot, self.bot_username = bot, bot_username
        self.enabled = enabled is True
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS publication_queue(
            run INTEGER NOT NULL, kind TEXT NOT NULL, part INTEGER NOT NULL,
            payload TEXT NOT NULL, state TEXT NOT NULL, message_id INTEGER,
            PRIMARY KEY(run,kind,part))""")
        self.db.execute("""CREATE INDEX IF NOT EXISTS publication_receipts
                           ON publication_queue(message_id) WHERE state='sent'""")

    def close(self):
        self.db.close()

    def resolve(self, run, kind, part, *, message_id):
        """Only after checking the channel and stopping active senders."""
        state = "pending" if message_id is None else "sent"
        if message_id is not None:
            _positive(message_id)
        with self.db:
            # Serialize automatic receipts and manual reconciliation across senders.
            self.db.execute("BEGIN IMMEDIATE")
            key = (run, kind, part)
            row = self.db.execute("""SELECT payload FROM publication_queue
                WHERE run=? AND kind=? AND part=? AND state='uncertain'""", key).fetchone()
            if not row:
                raise RuntimeError("No uncertain delivery")
            target = json.loads(row[0]).get("chat_id")
            if message_id is not None and type(target) is int:
                used = self.db.execute("""SELECT payload FROM publication_queue
                    WHERE state='sent' AND message_id=?""", (message_id,))
                if any(json.loads(payload).get("chat_id") == target for payload, in used):
                    raise RuntimeError("Another publication has this channel receipt")
            self.db.execute("""UPDATE publication_queue SET state=?, message_id=?
                WHERE run=? AND kind=? AND part=?""", (state, message_id, *key))

    async def publish(self, run, config, results=None, *, guard=None, before_last=None):
        if not self.enabled:
            return []
        if guard:
            await guard()
        if results is None:
            kind, messages = "post", preview_post(run, config, self.bot_username)
        else:
            kind, messages = "results", preview_results(run, config, results)
        key = (run, kind)
        payloads = [json.dumps(m, sort_keys=True, ensure_ascii=False) for m in messages]
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            stored = self.db.execute("""SELECT payload FROM publication_queue
                WHERE run=? AND kind=? ORDER BY part""", key).fetchall()
            if not stored:
                self.db.executemany("""INSERT INTO publication_queue
                    VALUES(?,?,?,?,'pending',NULL)""",
                    [(*key, i, p) for i, p in enumerate(payloads, 1)])
            elif stored != [(p,) for p in payloads]:
                raise RuntimeError("Publication content changed")
        ids = []
        for i, message in enumerate(messages, 1):
            if i > 1 and guard:
                await guard()
            part = (*key, i)
            # Commit the reservation before any I/O. A crash requires human review.
            with self.db:
                claimed = self.db.execute("""UPDATE publication_queue SET state='uncertain'
                    WHERE run=? AND kind=? AND part=? AND state='pending'""", part).rowcount
                if not claimed:
                    state, mid = self.db.execute("""SELECT state,message_id FROM publication_queue
                        WHERE run=? AND kind=? AND part=?""", part).fetchone()
                    if state != "sent":
                        raise RuntimeError(f"Check delivery {part} before retrying")
            if claimed:
                if before_last and i == len(messages):
                    before_last()
                send = self.bot.send_photo if "photo" in message else self.bot.send_message
                response = await send(**message)
                mid = _receipt(response, message["chat_id"])
                self.resolve(*part, message_id=mid)
            ids.append(mid)
        return ids

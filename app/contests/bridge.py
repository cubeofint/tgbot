"""Integration boundary. No startup, credentials, polling or automatic publishing."""
import asyncio
import json
import sqlite3
import time

from app.contests.work import Work
from app.contests.intake import Intake
from app.contests.engine import Engine, validate
from app.contests.player import PlayerRouter
from app.contests.publication import Publisher, preview_post, preview_results
from app.contests.tg_checks import TelegramChecks, CommentJournal


async def http_post(session, endpoint, headers, payload):
    """Use a supplied aiohttp session. Never follow redirects with credentials."""
    async with session.post(endpoint,headers=headers,json=payload,allow_redirects=False) as response:
        body = bytearray()
        async for part in response.content.iter_chunked(4096):
            body.extend(part)
            if len(body)>16384:
                raise ValueError("Oversized COINT response")
        return response.status,bytes(body)


def read_draft(panel,actor,draft):
    row=panel.db.execute("SELECT data FROM drafts WHERE actor=? AND id=? AND ready=1",
                         (actor,draft)).fetchone()
    if not row:
        raise ValueError("Сначала подтверди свой черновик.")
    return json.loads(row["data"])


class Bridge:
    def __init__(self,path,store,coint,bot,username,account_url,role,*,now=time.time,delivery=False,channels=None):
        self.store,self.now,self.role,self.username=store,now,role,username
        self.db=sqlite3.connect(path, timeout=0.05)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS bindings(
          run INTEGER PRIMARY KEY, actor INTEGER NOT NULL, channel INTEGER, post INTEGER,
          discussion INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE IF NOT EXISTS sealed_runs(run INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS early_replies(
          run INTEGER NOT NULL, post INTEGER NOT NULL, message INTEGER NOT NULL,
          uid INTEGER NOT NULL, sent INTEGER NOT NULL, PRIMARY KEY(run,message));
        CREATE TABLE IF NOT EXISTS decisions(
          run INTEGER NOT NULL,ticket INTEGER NOT NULL,accepted INTEGER NOT NULL,
          PRIMARY KEY(run,ticket));
        """)
        self.channels = channels or {}
        self.publisher=Publisher(path,bot,username,enabled=delivery)
        self.checks=TelegramChecks(bot)
        self.engine=Engine(store,coint,self.checks,now=now,comment=self.comment,approval=self.approval)
        self.players=PlayerRouter(self.engine,account_url,username)
        self.work = Work()
        self.intake = Intake(self.db, now)
        self.engine.intake = self.intake
        self.storage_error = False
        self.backlog = lambda: False
        self.engine.ready = self.ready
        self.engine.sealed.update(r[0] for r in self.db.execute("SELECT run FROM sealed_runs"))
        self.engine.on_seal = self.seal
        self.engine.on_uncertain_commit = self.hold
        self.db.execute("CREATE TABLE IF NOT EXISTS delivery_gaps(run INTEGER PRIMARY KEY)")
        self.journals={}
        for rid,c,p,g,start,end in self.db.execute(
                "SELECT run,channel,post,discussion,start,end FROM bindings WHERE post IS NOT NULL").fetchall():
            self.journals[rid]=CommentJournal(self.db,c,p,g,start,end)

    def seal(self, run, connection=None):
        if connection is not None:
            filename = connection.execute("PRAGMA database_list").fetchone()[2]
            if filename and filename == self.db.execute("PRAGMA database_list").fetchone()[2]:
                connection.execute("INSERT OR IGNORE INTO sealed_runs VALUES(?)", (run,))
                return
        # Durable cutoff, including a process exit while PostgreSQL is committing.
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO sealed_runs VALUES(?)", (run,))

    def hold(self, run):
        self.storage_error = True
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO delivery_gaps VALUES(?)", (run,))
            self.db.execute("DELETE FROM sealed_runs WHERE run=?", (run,))
        self.storage_error = False

    def interrupt(self):
        # A polling interruption (including restart) may have lost evidence.
        self.storage_error = True
        with self.db:
            self.db.execute("""INSERT OR IGNORE INTO delivery_gaps
                SELECT run FROM bindings WHERE start IS NOT NULL AND start<=?""", (self.now(),))
        self.storage_error = False

    async def review(self, run, actor):
        await self.authorize(actor, run)
        sealed = run in self.engine.sealed
        if await self.store.result(run) is not None:
            return False
        await self.authorize(actor, run)
        if (self.intake.count(run) or run in self.engine._running
                or (not sealed and run in self.engine.sealed)):
            return False
        # A manual outbox reconciliation can arrive after the entry deadline.
        bound = False
        if self.pending(run):
            bound = self.bind_receipt(run)
            if not bound:
                raise ValueError("Сначала сверь доставку анонса")
        with self.db:
            reopened = self.db.execute("DELETE FROM sealed_runs WHERE run=?", (run,)).rowcount
            cleared = self.db.execute("DELETE FROM delivery_gaps WHERE run=?", (run,)).rowcount
        self.engine.sealed.discard(run)
        return bool(bound or reopened or cleared)

    def ready(self, run, d):
        if self.intake.count(run, d["end"]):
            return False
        if run in self.engine.sealed or self.storage_error or self.now() < d["end"] + 10 or self.backlog() or self.work.joining(run, d["end"]):
            return False
        if any(d.get(k, {}).get("comment") for k in ("criteria", "bonuses")) and run not in self.journals:
            return False
        return not self.db.execute("SELECT 1 FROM delivery_gaps WHERE run=?", (run,)).fetchone()

    def close(self):
        self.publisher.close()
        self.db.close()

    async def authorize(self,actor,run=None):
        if run is not None:
            local = self.db.execute("SELECT actor FROM bindings WHERE run=?", (run,)).fetchone()
            if not local or local[0] != actor or await self.store.owner(run) != actor:
                raise PermissionError("Чужой конкурс")
        if await self.role(actor) not in ("owner","staff","organizer"):
            raise PermissionError("Недостаточно прав")

    async def stage(self,run,actor,d):
        await self.authorize(actor)
        validate(d)
        if hasattr(self, "site_facts"):
            required = {"age","hours","clean","recent","discord"} & set(d.get("criteria",{}))
            from app.contests.settlement import enabled
            required.update(key for key in ("hours","discord") if enabled(d,key))
            missing = required - self.site_facts
            if missing:
                raise ValueError("Недоступные условия COINT: " + ", ".join(sorted(missing)))
        if d["end"]<=self.now():
            raise ValueError("Срок конкурса истёк")
        messages=preview_post(run,d,self.username)
        issues=await self.checks.preflight(d)
        if issues:
            raise ValueError("\n".join(issues))
        channel = await self.checks._channel(d["target"])
        d = dict(d, channel_id=channel.id)
        await self.store.create(run,actor,d)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO bindings(run,actor,start,end) VALUES(?,?,?,?)",(run,actor,d["start"],d["end"]))
        await self.authorize(actor,run)
        return messages

    def pending(self, run):
        return self.db.execute("""SELECT channel,discussion,start,end FROM bindings
            WHERE run=? AND channel IS NOT NULL AND post IS NULL""", (run,)).fetchone()

    def expect_post(self, run, channel, group):
        # Called synchronously after claiming the last outbox part, before network I/O.
        with self.db:
            self.db.execute("""UPDATE bindings SET channel=?,discussion=?
                WHERE run=? AND post IS NULL""", (channel, group, run))
            self.db.execute("DELETE FROM early_replies WHERE run=?", (run,))

    def bind_receipt(self, run):
        pending = self.pending(run)
        if not pending:
            return False
        receipt = self.db.execute("""SELECT state,message_id FROM publication_queue
            WHERE run=? AND kind='post' ORDER BY part DESC LIMIT 1""", (run,)).fetchone()
        if not receipt or receipt[0] != "sent":
            return False
        channel, group, start, end = pending
        post = receipt[1]
        with self.db:
            journal = CommentJournal(self.db, channel, post, group, start, end)
            self.db.execute("""INSERT OR IGNORE INTO tg_comments
                (channel,post,discussion,message,uid,sent)
                SELECT ?,post,?,message,uid,sent FROM early_replies
                WHERE run=? AND post=? AND sent>=? AND sent<?""",
                (channel, group, run, post, start, end))
            self.db.execute("DELETE FROM early_replies WHERE run=?", (run,))
            self.db.execute("UPDATE bindings SET post=? WHERE run=?", (post, run))
        self.journals[run] = journal
        return True

    async def publish(self, run, actor, d, result=None, *, before_last=None, discussion=None):
        target = d.get("channel_id")

        async def guard():
            await self.authorize(actor, run)
            if type(target) is not int or actor not in self.channels.get(target, ()):
                raise PermissionError("Канал не назначен организатору")
            channel = await self.checks._channel(d["target"])
            if channel.id != target:
                raise PermissionError("Канал изменился")
            if discussion is not None and getattr(channel, "linked_chat_id", None) != discussion:
                raise PermissionError("Изменилась группа обсуждения")
            member = await self.checks._admin_user(target, actor)
            await self.authorize(actor, run)
            if result is None and self.now() >= d["end"]:
                raise ValueError("Срок конкурса истёк")
            if member.status != "creator" and getattr(member, "can_post_messages", None) is not True:
                raise PermissionError("Нет права публикации")

        return await self.publisher.publish(run, d, result, guard=guard, before_last=before_last)

    async def post(self,run,actor):
        await self.authorize(actor,run)
        d=await self.store.load(run)
        if self.now()>=d["end"]:
            raise ValueError("Срок конкурса истёк")
        if await self.checks.preflight(d):
            raise PermissionError("Не удалось подтвердить права на публикацию")
        comments=any(d.get(k,{}).get("comment") for k in ("criteria","bonuses"))
        old = self.journals.get(run)
        if comments:
            channel,group=await self.checks.discussion(d["target"])
            if channel != d.get("channel_id"):
                raise PermissionError("Канал изменился")
            if old and (old.key[0]!=channel or old.key[2]!=group):
                raise ValueError("Изменилась привязка обсуждения")
        before_last = None
        if comments and not old:
            before_last = lambda: self.expect_post(run, channel, group)
        ids = await self.publish(run, actor, d, before_last=before_last, discussion=group if comments else None)
        if comments and ids and run not in self.journals:
            if not self.bind_receipt(run):
                raise RuntimeError("Не удалось подтвердить привязку поста")
        return ids

    def record(self, update):
        msg = getattr(update, "message", None)
        if not getattr(msg, "reply_to_message", None):
            return False
        with self.db:
            for run, journal in self.journals.items():
                if journal.key[2] != msg.chat.id or run in self.engine.sealed:
                    continue
                if journal.record(update):
                    if run in self.engine._running:
                        self.engine.changed.add(run)
                    return True
            # Multiple publications can be in flight in the same discussion.
            # Only the matching receipt can promote a candidate to evidence.
            buffered = False
            for run, channel, start, end in self.db.execute(
                    """SELECT run,channel,start,end FROM bindings
                       WHERE discussion=? AND post IS NULL""", (msg.chat.id,)):
                evidence = CommentJournal.evidence(update, channel, msg.chat.id, start, end)
                if evidence:
                    inserted = self.db.execute(
                        "INSERT OR IGNORE INTO early_replies VALUES(?,?,?,?,?)",
                        (run, *evidence)).rowcount
                    buffered |= bool(inserted)
            return buffered

    async def comment(self,run,uid):
        return self.journals[run].has(uid)

    async def decide(self,run,actor,ticket,accepted):
        await self.authorize(actor,run)
        if type(accepted) is not bool or not any(e["ticket"]==ticket for e in await self.store.entries(run)):
            raise ValueError("Проверь номер билета и решение")
        if await self.store.result(run) is not None or run in self.engine._running:
            raise ValueError("Проверка уже закрыта")
        await self.authorize(actor, run)
        if run in self.engine._running or run in self.engine.sealed:
            raise ValueError("Проверка уже закрыта")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO decisions VALUES(?,?,?)",(run,ticket,int(accepted)))

    async def approval(self,run,ticket):
        row=self.db.execute("SELECT accepted FROM decisions WHERE run=? AND ticket=?",(run,ticket)).fetchone()
        return bool(row[0]) if row else None

    async def finish(self,run,actor):
        await self.authorize(actor,run)
        return await self.engine.finish(run,actor)

    async def results(self,run,actor,*,publish=False):
        await self.authorize(actor,run)
        result=await self.store.result(run)
        if result is None:
            raise ValueError("Пока нет итогов")
        d=await self.store.load(run)
        if publish:
            return await self.publish(run,actor,d,result)
        return preview_results(run,d,result)

    async def replay(self, intent):
        current = self.intake.get(intent.uid, intent.payload)
        if current != intent:
            return
        try:
            async with asyncio.timeout(45):
                actor = int(intent.uid)
                data = {"message": {"chat": {"type": "private", "id": actor},
                                    "from": {"id": actor}, "text": "/start " + intent.payload}}
                reply = await self.players.handle(data)
                if self.intake.get(intent.uid, intent.payload) is None and reply:
                    await self.checks.bot.send_message(**reply, parse_mode=None)
        except Exception:
            # Delivery of a private reply is best effort. Never recreate a committed entry.
            if self.intake.get(intent.uid, intent.payload) == intent:
                self.intake.defer(intent)

    def retry_pending(self):
        for intent in self.intake.due(self.work.capacity):
            state = self.work.submit(int(intent.uid), intent.payload, intent.at,
                                     lambda i=intent: self.replay(i), run=intent.run)
            if state == "full":
                break

    async def retry_loop(self, stop):
        while not stop.is_set():
            try:
                self.retry_pending()
            except sqlite3.Error:
                self.storage_error = True
                import logging
                logging.getLogger(__name__).error("Contest intake unavailable")
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                pass

    async def loop(self,stop,interval=60):
        """Owned by the host application's lifecycle. Never sends a post."""
        while not stop.is_set():
            try:
                await self.engine.tick()
            except Exception:
                import logging
                logging.getLogger(__name__).warning("Contest storage unavailable. Will retry.")
            try:
                await asyncio.wait_for(stop.wait(),timeout=interval)
            except TimeoutError:
                pass


def install_players(application,bridge,console=None):
    """Register before the panel without swallowing moderation, captcha or stats."""
    from telegram import Update, InlineKeyboardMarkup
    from telegram.ext import ApplicationHandlerStop, TypeHandler

    async def handle(update,context):
        chat=update.effective_chat
        if not chat:
            return
        if chat.type=="supergroup":
            try:
                bridge.record(update)
            except Exception:
                # A failed evidence write must not consume a moderation event.
                try:
                    bridge.interrupt()
                except sqlite3.Error:
                    bridge.storage_error = True
            return
        if chat.type!="private":
            return
        data = update.to_dict()
        query = update.callback_query
        event = data.get("callback_query" if query else "message") or {}
        value = event.get("data" if query else "text")
        if not isinstance(value, str):
            return
        from app.contests.player import _START, _RETRY, _TICKET
        join = (_RETRY if query else _START).fullmatch(value)
        operator = not query and console is not None and value.startswith("/co_")
        if not (join or operator or (query and _TICKET.fullmatch(value))
                or (not query and value == "/link")):
            return

        async def send(text):
            await context.bot.send_message(chat_id=chat.id, text=text, parse_mode=None)

        async def job():
            try:
                async with asyncio.timeout(300 if operator else 45):
                    if operator:
                        text = await console.handle(data)
                        if text:
                            for pos in range(0, len(text), 2000):
                                await send(text[pos:pos+2000])
                        return
                    reply = await bridge.players.handle(data)
                    if reply:
                        if reply.get("reply_markup"):
                            reply["reply_markup"] = InlineKeyboardMarkup.de_json(
                                reply["reply_markup"], context.bot)
                        await context.bot.send_message(**reply, parse_mode=None)
            except Exception:
                async with asyncio.timeout(5):
                    await send("Не удалось подтвердить действие. Проверь состояние перед повтором.")

        run = None
        if join:
            run = 0 if join[1].startswith("co_ref_") else int(join[1][3:])
        when = bridge.now()
        if join and not query:
            date = getattr(getattr(update, "message", None), "date", None)
            if date is not None:
                when = date.timestamp()
        durable = join and hasattr(bridge, "intake")
        if durable:
            sender = event.get("from") or {}
            if (sender.get("id") != chat.id or sender.get("is_bot")
                    or not 0 < chat.id < 2**63 or run >= 2**63):
                return
            try:
                intent = bridge.intake.accept(str(chat.id), join[1], run, when)
                when = intent.at
            except sqlite3.Error:
                bridge.storage_error = True
                error = "Не удалось записать заявку. Повтори попытку позже."
                bridge.work.notice(lambda: query.answer(error) if query else send(error))
                raise ApplicationHandlerStop
        state = bridge.work.submit(chat.id, join[1] if join else value, when, job, run=run)
        notice = {"duplicate": "Проверка уже идёт.",
                  "full": "Очередь заполнена. Повтори попытку позже."}.get(state)
        if durable and state == "full":
            notice = "Заявка сохранена. Проверю её по очереди."
        if query:
            bridge.work.notice(lambda: query.answer(notice) if notice else query.answer())
        elif notice:
            bridge.work.notice(lambda: send(notice))
        raise ApplicationHandlerStop

    application.add_handler(TypeHandler(Update,handle),group=-3)

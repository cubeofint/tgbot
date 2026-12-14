"""Integration boundary. No startup, credentials, polling or automatic publishing."""
import asyncio
import json
import sqlite3
import time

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
    def __init__(self,path,store,coint,bot,username,account_url,role,*,now=time.time,delivery=False):
        self.store,self.now,self.role,self.username=store,now,role,username
        self.db=sqlite3.connect(path)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS bindings(
          run INTEGER PRIMARY KEY, actor INTEGER NOT NULL, channel INTEGER, post INTEGER,
          discussion INTEGER, start INTEGER, end INTEGER);
        CREATE TABLE IF NOT EXISTS decisions(
          run INTEGER NOT NULL,ticket INTEGER NOT NULL,accepted INTEGER NOT NULL,
          PRIMARY KEY(run,ticket));
        """)
        self.publisher=Publisher(path,bot,username,enabled=delivery)
        self.checks=TelegramChecks(bot)
        self.engine=Engine(store,coint,self.checks,now=now,comment=self.comment,approval=self.approval)
        self.players=PlayerRouter(self.engine,account_url,username)
        self.journals={}
        for rid,c,p,g,start,end in self.db.execute(
                "SELECT run,channel,post,discussion,start,end FROM bindings WHERE post IS NOT NULL").fetchall():
            self.journals[rid]=CommentJournal(self.db,c,p,g,start,end)

    def close(self):
        self.publisher.close()
        self.db.close()

    async def authorize(self,actor,run=None):
        if await self.role(actor) not in ("owner","staff","organizer"):
            raise PermissionError("Недостаточно прав")
        if run is not None and not self.db.execute(
                "SELECT 1 FROM bindings WHERE actor=? AND run=?",(actor,run)).fetchone():
            raise PermissionError("Чужой конкурс")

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
        await self.store.create(run,actor,d)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO bindings(run,actor) VALUES(?,?)",(run,actor))
        await self.authorize(actor,run)
        return messages

    async def post(self,run,actor):
        await self.authorize(actor,run)
        d=await self.store.load(run)
        if self.now()>=d["end"]:
            raise ValueError("Срок конкурса истёк")
        if await self.checks.preflight(d):
            raise PermissionError("Не удалось подтвердить права на публикацию")
        comments=any(d.get(k,{}).get("comment") for k in ("criteria","bonuses"))
        if comments:
            channel,group=await self.checks.discussion(d["target"])
            old=self.journals.get(run)
            if old and (old.key[0]!=channel or old.key[2]!=group):
                raise ValueError("Изменилась привязка обсуждения")
        ids=await self.publisher.publish(run,d)
        if comments and ids:
            with self.db:
                self.db.execute("""UPDATE bindings SET channel=?,post=?,discussion=?,start=?,end=?
                    WHERE run=?""",(channel,ids[-1],group,d["start"],d["end"],run))
            self.journals[run]=CommentJournal(self.db,channel,ids[-1],group,d["start"],d["end"])
        return ids

    def record(self,update):
        with self.db:
            return any(j.record(update) for j in self.journals.values()
                       if j.start <= self.now() < j.end)

    async def comment(self,run,uid):
        return self.journals[run].has(uid)

    async def decide(self,run,actor,ticket,accepted):
        await self.authorize(actor,run)
        if type(accepted) is not bool or not any(e["ticket"]==ticket for e in await self.store.entries(run)):
            raise ValueError("Проверь номер билета и решение")
        if run in self.engine._running or await self.store.result(run) is not None:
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
            return await self.publisher.publish(run,d,result)
        return preview_results(run,d,result)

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
            bridge.record(update)
            return
        if chat.type!="private":
            return
        data=update.to_dict()
        if console is not None:
            text=await console.handle(data)
            if text is not None:
                for pos in range(0,len(text),2000):
                    await context.bot.send_message(chat_id=chat.id,text=text[pos:pos+2000],parse_mode=None)
                raise ApplicationHandlerStop
        try:
            reply=await bridge.players.handle(data)
        except Exception:
            reply={"chat_id":chat.id,"text":"Проверка временно недоступна. Попробуй позже."}
        if reply is None:
            return
        if update.callback_query:
            await update.callback_query.answer()
        if reply.get("reply_markup"):
            reply["reply_markup"]=InlineKeyboardMarkup.de_json(reply["reply_markup"],context.bot)
        await context.bot.send_message(**reply,parse_mode=None)
        raise ApplicationHandlerStop

    application.add_handler(TypeHandler(Update,handle),group=-3)

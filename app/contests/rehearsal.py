"""Fully offline integration rehearsal using the same adapters as the bot."""
import asyncio
import json
import tempfile
from copy import deepcopy
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace as NS
from app.contests.bridge import Bridge
from app.contests.coint_api import CointClient
from app.contests.live_store import LocalStore
from app.contests.rules import manual


class FixtureBot:
    id=900
    def __init__(self):
        self.posts=[]
        self.left=set()
        self.admin=True

    async def get_chat_member(self,*,chat_id,user_id):
        admin=user_id in (1,self.id) and self.admin
        state="administrator" if admin else "left" if user_id in self.left else "member"
        return NS(user=NS(id=user_id),status=state,can_post_messages=admin)

    async def get_chat(self,*,chat_id):
        if chat_id==-200:
            return NS(id=-200,type="supergroup",linked_chat_id=-100)
        return NS(id=-100,type="channel",linked_chat_id=-200)

    async def send_message(self,**kwargs):
        self.posts.append(kwargs)
        return NS(message_id=len(self.posts), chat=NS(id=kwargs["chat_id"], type="channel"))

    send_photo=send_message


class FixtureSite:
    def __init__(self):
        self.unlinked={101}
        self.fail=False
        self.changed=set()
        self.facts={"age":365,"hours":12,"recent":1,"clean":True,"discord":True}

    async def post(self,endpoint,headers,payload):
        if self.fail:
            return 503,b""
        uid=payload["telegramId"]
        n=int(uid)
        data=dict(verified=False,telegramId=uid,playerId=None)
        if n not in self.unlinked:
            data.update(verified=True,playerId=("changed-" if n in self.changed else "internal-")+uid,
                        nickname=f"Player_{n-100:02}",facts=self.facts)
        return 200,json.dumps(data).encode()


def event(uid,text):
    return {"message":{"chat":{"type":"private","id":uid},"from":{"id":uid},"text":text}}


def retry(uid,reply):
    data=next(b["callback_data"] for row in reply["reply_markup"]["inline_keyboard"]
              for b in row if "callback_data" in b)
    return {"callback_query":{"data":data,"from":{"id":uid},
                              "message":{"chat":{"type":"private","id":uid}}}}


def comment(uid,post,now):
    group=NS(id=-200,type="supergroup")
    root=NS(chat=group,is_automatic_forward=True,forward_from_chat=NS(id=-100,type="channel"),
            forward_from_message_id=post)
    return NS(message=NS(chat=group,reply_to_message=root,from_user=NS(id=uid,is_bot=False),
                         message_id=uid,text="Участвую",date=datetime.fromtimestamp(now,timezone.utc)))


async def role(actor):
    return "owner" if actor==1 else None


def default_config():
    return dict(title="Фестиваль COINT",description="Зимний розыгрыш для игроков проекта.",
                target="@example_channel",groups=["@example_channel"],account=True,photo="",
                prizes=["VIP на месяц","VIP на неделю"],criteria={"hours":5},
                mode="Автоматически",extra="",bonuses={"friends":2,"comment":1,"cap":5})


async def rehearse(config=None):
    d=deepcopy(config if config is not None else default_config())
    clock=int(d.get("start",1800000000))
    if "start" not in d:
        d.update(start=clock-10,end=clock+120)
    if d.get("photo"):
        d["photo"]="offline_photo"
    bot,site=FixtureBot(),FixtureSite()
    bot.left.add(102)
    with tempfile.TemporaryDirectory(prefix="coint-local-") as tmp:
        path=Path(tmp)/"stand.sqlite"
        store=LocalStore(path)
        client=CointClient("https://example.invalid/lookup","fixture",site.post)
        bridge=Bridge(path,store,client,bot,"example_contest_bot","https://example.invalid/profile",
                      role,now=lambda:clock,delivery=True,channels={-100:{1}})
        try:
            await bridge.stage(7,1,d)
            ids=await bridge.post(7,1)
            start=bot.posts[-1]["reply_markup"]["inline_keyboard"][0][0]["url"].split("?start=")[1]
            handle=bridge.players.handle
            first=await handle(event(101,"/start "+start))
            log=["Локальная репетиция · данные вымышлены","1. Права канала проверены. Пост подготовлен.",
                 "2. Игрок без привязки\n"+first["text"]]
            site.unlinked.clear()
            joined=await handle(retry(101,first))
            log.append("3. После привязки\n"+joined["text"].splitlines()[0])
            invite=joined["text"].split("?start=")[1] if "?start=" in joined["text"] else start
            second=await handle(event(102,"/start "+invite))
            if d["groups"]:
                log.append("4. Игрок без подписки\n"+second["text"])
                bot.left.clear()
                await handle(retry(102,second))
            else:
                log.append("4. Подписка не требуется.")
            for uid in range(103,113):
                await handle(event(uid,"/start "+invite))
            await handle(event(102,"/start "+start))
            entries=await store.entries(7)
            if len(entries)!=12:
                raise RuntimeError("Нарушена нумерация участников")
            for e in entries:
                if manual(d):
                    await bridge.decide(7,1,e["ticket"],True)
                bridge.record(comment(int(e["uid"]),ids[-1],clock))
            log.append("5. Зарегистрировано 12 игроков. Повторный вход не добавил билет.")
            site.changed.add(112)
            if d["groups"]:
                bot.left.add(111)
            clock=d["end"]+11
            site.fail=True
            if await bridge.finish(7,1)!="blocked" or await store.result(7) is not None:
                raise RuntimeError("Ошибка проверки при сбое COINT")
            log.append("6. При сбое COINT розыгрыш отложен.")
            site.fail=False
            if d["mode"]=="Автоматически":
                outcome=(await bridge.engine.tick()).get(7)
            else:
                outcome=await bridge.finish(7,1)
            if outcome!="finished":
                raise RuntimeError("Итоги не получены")
            result=await store.result(7)
            reasons=[x["reason"] for x in result["details"].values()]
            log.append(f"7. После восстановления допущено {reasons.count('ok')} из 12. "
                       f"Сменили аккаунт — {reasons.count('changed')}, отписались — {reasons.count('left')}.")
            from app.contests.verification import LABELS
            from collections import Counter
            log.append("\n".join(f"{LABELS[k]} — {n}" for k,n in Counter(reasons).items()))
            log.append(f"Зачтено приглашений — {sum(x['friends'] for x in result['details'].values())}. "
                       f"Всего шансов — {sum(x['weight'] for x in result['details'].values())}.")
            if manual(d):
                log.append("Ручные условия в репетиции подтверждены для всех тестовых игроков.")
            log.append("8. Подготовленный пост\n"+bot.posts[-1].get("text",bot.posts[-1].get("caption","")))
            await bridge.results(7,1,publish=True)
            await bridge.results(7,1,publish=True)
            if len(bot.posts)!=len(ids)+1:
                raise RuntimeError("Повторная публикация")
            log.extend([bot.posts[-1]["text"],"Повторная отправка не создала дубликат. В Telegram ничего не отправлено."])
            return "\n\n".join(log)
        finally:
            bridge.close()
            store.close()


if __name__=="__main__":
    print(asyncio.run(rehearse()))

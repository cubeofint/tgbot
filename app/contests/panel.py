"""Local contest editor. No network calls, tokens, publishing or award operations."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import re
import sqlite3
import time
from app.contests import contests
from app.contests import verification
from app.contests import rules
from app.contests import bonuses
from app.contests import referrals
from app.contests import scheduler
from app.contests import settlement
from contextlib import contextmanager
from secrets import token_hex

MSK = timezone(timedelta(hours=3))
FMT = "%d.%m.%Y %H:%M"
FIELDS = [
    ("title", "Название", "Введи название конкурса до 70 символов."),
    ("description", "Описание", "Введи текст для игроков до 320 символов."),
    ("photo", "Изображение", "Отправь фотографию или выбери «Без изображения»."),
    ("target", "Место публикации", "Укажи @имя канала или группы для поста."),
    ("groups", "Подписки", "Укажи от 1 до 4 обязательных групп через пробел, например @coint_news."),
    ("account", "Участники", "Для участия нужны привязка COINT и подписка. Подтверди эти условия."),
    ("extra", "Дополнительные условия", "Введи до 100 символов. Эти условия проверяет организатор вручную."),
    ("prizes", "Призовые места", "Каждый приз с новой строки, от 1 до 10 мест. Первая строка — первое место."),
    ("start", "Начало", "Укажи будущую дату начала по Москве в формате ДД.ММ.ГГГГ ЧЧ:ММ."),
    ("end", "Окончание", "Укажи дату окончания по Москве в формате ДД.ММ.ГГГГ ЧЧ:ММ."),
    ("mode", "Подведение итогов", "Выбери способ подведения итогов. В локальном демо таймер работает, пока открыто окно."),
]
OPTIONS = {
    "photo": [("Без изображения", "")],
    "account": [("Только игроки с привязкой", True)],
    "extra": [("Нет дополнительных условий", "")],
    "mode": [("Вручную", "Вручную"), ("Автоматически", "Автоматически")],
}
ACCESS = "Доступ к панели ограничен."
STALE = "Это меню устарело. Открой панель заново."


def parse(key, text, photo):
    if key == "photo" and photo:
        return photo
    if key in ("account", "mode", "photo"):
        raise ValueError("Используй предложенную кнопку или отправь фото на шаге изображения.")
    if photo:
        raise ValueError("На этом шаге нужен текст.")
    if key in ("target", "groups"):
        names = list(dict.fromkeys(text.lower().split()))
        if not 1 <= len(names) <= (1 if key == "target" else 4) or not all(
                re.fullmatch(r"@[a-z][a-z0-9_]{4,31}", x) for x in names):
            raise ValueError("Проверь количество и формат публичных @имён.")
        return names if key == "groups" else names[0]
    if key in ("start", "end"):
        try:
            return int(datetime.strptime(text, FMT).replace(tzinfo=MSK).timestamp())
        except (ValueError, OverflowError, OSError):
            raise ValueError("Неверная дата. Пример — 25.12.2030 18:30.") from None
    if key == "prizes":
        rows = [s.strip() for s in text.splitlines() if s.strip()]
        if not 1 <= len(rows) <= 10 or any(len(s) > 50 for s in rows):
            raise ValueError("Нужно от 1 до 10 призов длиной до 50 символов каждый.")
        return rows
    if not text or len(text) > {"title":70, "description":320, "extra":100}[key]:
        raise ValueError("Проверь длину текста.")
    return text


def date(ts):
    return datetime.fromtimestamp(ts, MSK).strftime(FMT)


def complete(d):
    return all(key in d for key,_,_ in FIELDS) and "_rules" not in d


def preview(d):
    prizes = "\n".join(f"{i}. {p}" for i, p in enumerate(d["prizes"], 1))
    return "\n\n".join(filter(None, [
        "🎁 " + d["title"], d["description"], "🏆 Призы\n" + prizes,
        "Условия участия\n"+rules.describe(rules.current(d)),
        bonuses.describe(d),
        f"С {date(d['start'])} до {date(d['end'])} МСК.",
        "Нажми «Участвовать»."
    ]))


class Panel:
    def __init__(self, path, now=time.time, demo=False, *, store=None, delivery=False, auto_draw=False):
        self.now = now
        self.demo = demo
        self.store = store
        self.delivery = delivery
        self.auto_draw = auto_draw
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS drafts(
            id INTEGER PRIMARY KEY, actor INTEGER NOT NULL, data TEXT NOT NULL,
            ready INTEGER NOT NULL DEFAULT 0);
          CREATE INDEX IF NOT EXISTS by_actor ON drafts(actor,id);
          CREATE TABLE IF NOT EXISTS sessions(actor INTEGER PRIMARY KEY, state TEXT NOT NULL);
        """)
        self.db.executescript(contests.SCHEMA)
        if demo:
            self.db.executescript(verification.SCHEMA)
            self.db.executescript(referrals.SCHEMA + settlement.SCHEMA + scheduler.SCHEMA)

    def close(self):
        self.db.close()

    @contextmanager
    def write(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def finish_due(self,run_id):
        if not self.demo:
            return "skipped"
        with self.write():
            return settlement.finish_due(self.db,run_id,int(self.now()))

    def register(self,run,uid,player,subscribed,code=None):
        with self.write():
            if code is not None and not self.demo:
                raise ValueError("Local referrals only")
            return contests.register(self.db,run,uid,player,subscribed,self.now(),code)

    def register_from_start(self,payload,uid,player,subscribed):
        """Local adapter: all identity and subscription data must come from trusted services."""
        if not self.demo or not isinstance(payload,str) or not payload.startswith("co_ref_"):
            return "invalid"
        code = payload.removeprefix("co_ref_")
        with self.write():
            run = referrals.resolve(self.db,code)
            if run is None:
                return "invalid"
            return contests.register(self.db,run,uid,player,subscribed,self.now(),code)

    def active(self, actor):
        return bool(self.db.execute("SELECT 1 FROM sessions WHERE actor=?", (actor,)).fetchone())

    def expects_input(self, actor):
        row = self.db.execute("SELECT state FROM sessions WHERE actor=?", (actor,)).fetchone()
        return bool(row and json.loads(row[0]).get("screen") in ("input", "builder", "value", "bonusValue"))

    def delivery_status(self, run, kind):
        states = {row[0] for row in self.db.execute(
            "SELECT state FROM publication_queue WHERE run=? AND kind=?", (run, kind))}
        if not states:
            return "подготовлен" if kind == "post" else "не отправлены"
        if states == {"sent"}:
            return "опубликован" if kind == "post" else "опубликованы"
        if "uncertain" in states:
            return "проверь доставку"
        return "в очереди" if states == {"pending"} else "частичная отправка"

    def live_summary(self, row, now):
        run, d = row["id"], row["config"]
        if row["closed_at"] is not None:
            status = "Завершён"
        elif row["paused"]:
            status = "На паузе"
        elif now < d["start"]:
            status = "Запланирован"
        elif now < d["end"]:
            status = "Идёт"
        else:
            status = "Ожидает итогов"
        lines = [f"№{run} · {d['title']}", f"{status} · Заявок {row['total']}",
                 f"Анонс — {self.delivery_status(run, 'post')}"]
        if row["winners"] is not None:
            tickets = ", ".join(f"№{n}" for n in row["winners"])
            lines.append("Победители по местам — " + (tickets or "нет"))
            lines.append(f"Итоги — {self.delivery_status(run, 'results')}")
        return "\n".join(lines)

    async def dispatch_async(self, actor, role, text="", callback="", photo=None, *, refresh_role=None):
        # Validate and consume the callback before I/O, without holding a SQLite transaction.
        view = self.dispatch(actor, role, text, callback, photo)
        if not view or "live_page" not in view:
            return view
        page = view["live_page"]
        nav = []
        if page:
            nav.append(("Назад", f"runs.{page-1}"))
        try:
            async with asyncio.timeout(4):
                items = await self.store.runs_for(actor, page)
            now = int(self.now())
            cards = [self.live_summary(item, now) for item in items[:6]]
            body = "\n\n".join(cards) or "Конкурсов пока нет."
            if len(items) > 6:
                nav.append(("Дальше", f"runs.{page+1}"))
        except Exception:
            body = "Не удалось загрузить конкурсы. Проверь доступность базы и повтори запрос."
        # A long read can outlive the operator's permissions. Do not retain
        # the generated page or its buttons if the role can no longer be verified.
        if refresh_role is not None:
            try:
                role = await asyncio.wait_for(refresh_role(actor), 3)
            except Exception:
                role = None
        with self.write():
            row = self.db.execute("SELECT state FROM sessions WHERE actor=?", (actor,)).fetchone()
            state = json.loads(row[0]) if row else {}
            if state.get("nonce") != view["nonce"]:
                return {"text": STALE, "rows": []}
            if role not in ("owner", "staff", "organizer"):
                self.db.execute("DELETE FROM sessions WHERE actor=?", (actor,))
                return {"text": ACCESS, "rows": []}
            rows = ([nav] if nav else []) + [[("Обновить", f"runs.{page}")], [("Главное меню", "home")]]
            return self.save_view(actor, state, body, rows)

    def dispatch(self, actor, role, text="", callback="", photo=None, private=True):
        if not private:
            return None
        with self.write():
            if role not in ("owner", "staff", "organizer"):
                self.db.execute("DELETE FROM sessions WHERE actor=?", (actor,))
                return {"text":ACCESS, "rows":[]}
            row = self.db.execute("SELECT state FROM sessions WHERE actor=?", (actor,)).fetchone()
            s = json.loads(row[0]) if row else {}
            text = text.strip()
            action = ""
            if callback:
                token = callback.split(":", 2)
                if (len(token) != 3 or token[:2] != ["cp", s.get("nonce")] or
                        token[2] not in s.get("allowed", [])):
                    return {"text":STALE, "rows":[]}
                action = token[2]
            elif text.lower() in ("панель", "админ", "/panel"):
                action = "home"
            elif text.lower() in ("отмена", "/cancel"):
                action = "exit"
            elif not s or s["screen"] not in ("input","builder","value","bonusValue"):
                return None

            if action == "exit":
                self.db.execute("DELETE FROM sessions WHERE actor=?", (actor,))
                return {"text":"Панель закрыта. Черновики сохранены.", "rows":[]}
            if action == "home":
                s = {"screen":"home"}
            elif not self.demo and action.startswith("runs."):
                page = int(action.split(".")[1])
                state = {"screen": "live"}
                view = self.save_view(actor, state, "Загружаю конкурсы…", [])
                return dict(view, live_page=page, nonce=state["nonce"])
            elif self.demo and (action.startswith(("runs.","run.")) or action in ("launch","sample","trial","sprint") or "run" in s):
                body, rows = contests.manage(self.db,actor,s,action,int(self.now()),self.demo)
                return self.save_view(actor,s,body,rows)
            elif action == "quick" and self.demo:
                now = int(self.now())
                data = dict(title="Зимний фестиваль",description="Участвуй в розыгрыше COINT!",
                            photo="",target="@demo_group",prizes=["VIP на месяц","VIP на неделю"],
                            start=now+3600,end=now+86400,mode="Вручную")
                draft = self.db.execute("INSERT INTO drafts(actor,data) VALUES(?,?) RETURNING id",
                                        (actor,json.dumps(data))).fetchone()
                s = {"screen":"input","id":draft[0],"step":4}
            elif action == "new":
                draft = self.db.execute("INSERT INTO drafts(actor,data) VALUES(?, '{}') RETURNING id", (actor,)).fetchone()
                s = {"screen":"input", "id":draft[0], "step":0}
            elif action.startswith("list."):
                s = {"screen":"list", "page":int(action[5:])}
            elif action.startswith("open."):
                s = {"screen":"summary", "id":int(action[5:])}
            elif action.startswith("edit."):
                s.update(screen="input", step=int(action[5:]), editing=True)
            elif action == "back":
                s.update(screen="input",step=4 if s["step"]==7 else s["step"]-1)
            elif action in ("summary","preview"):
                s.update(screen=action, editing=False)

            d, ready = {}, False
            if "id" in s:
                draft = self.db.execute("SELECT * FROM drafts WHERE id=? AND actor=?", (s["id"],actor)).fetchone()
                if not draft:
                    return {"text":ACCESS,"rows":[]}
                d, ready = json.loads(draft["data"]), bool(draft["ready"])
            error = ""
            if action=="bonusDone":
                s.update(screen="summary",editing=False)
            elif action=="bonuses" or s["screen"] in ("bonuses","bonusValue"):
                if action=="bonuses":
                    s["screen"]="bonuses"
                elif action.startswith("bonus."):
                    s.update(screen="bonusValue",task=action.split(".")[1])
                elif s["screen"]=="bonusValue" and not action:
                    key=s["task"]
                    try:
                        amount=bonuses.parse(key,text)
                        if amount>1000:
                            raise ValueError("Для демо укажи не более 1000.")
                        if amount and not d.get("account",True) and (key in ("hours","discord","friends") or
                            (key=="cap" and any(d.get("bonuses",{}).get(k) for k in ("hours","discord","friends")))):
                            raise ValueError("Включи привязку COINT в условиях участия.")
                        d.setdefault("bonuses",{})[key]=amount
                        self.db.execute("UPDATE drafts SET data=?,ready=0 WHERE id=? AND actor=?",
                                        (json.dumps(d,ensure_ascii=False),s["id"],actor))
                        s["screen"]="bonuses"
                    except ValueError as ex:
                        error=str(ex)+"\n"
                if s["screen"]=="bonusValue":
                    return self.save_view(actor,s,error+bonuses.prompt(s["task"]),[[("Назад","bonuses")]])
                return self.save_view(actor,s,*bonuses.editor(d))
            if s["screen"]=="summary" and not complete(d):
                s.update(screen="input",step=4 if "_rules" in d else next(i for i,f in enumerate(FIELDS) if f[0] not in d),editing=False)
            if s["screen"]=="input" and s["step"] in (4,5,6):
                s.update(screen="builder",step=4)
            if s["screen"] in ("builder","value","configure"):
                return self.build_rules(actor,s,d,action,text)
            if action == "ready":
                if not complete(d) or d["start"] <= self.now() or d["end"] <= d["start"]:
                    error = "Проверь заполнение и даты. Начало должно быть в будущем."
                else:
                    self.db.execute("UPDATE drafts SET ready=1 WHERE id=? AND actor=?", (s["id"],actor))
                    ready = True
                s["screen"] = "summary"
            if s["screen"] == "input" and (not action or action.startswith("opt.")):
                key = FIELDS[s["step"]][0]
                try:
                    value = OPTIONS[key][int(action[4:])][1] if action else parse(key,text,photo)
                    if key=="mode" and value=="Автоматически" and rules.manual(d):
                        raise ValueError("Для репоста и своего условия нужны ручные итоги.")
                    if key == "start" and value <= self.now():
                        raise ValueError("Начало должно быть в будущем.")
                    if key == "end" and value <= d["start"]:
                        raise ValueError("Окончание должно быть позже начала.")
                    if key == "start" and value >= d.get("end", float("inf")):
                        d.pop("end")
                    d[key] = value
                    self.db.execute("UPDATE drafts SET data=?,ready=0 WHERE id=? AND actor=?",
                                    (json.dumps(d,ensure_ascii=False),s["id"],actor))
                    ready = False
                    if s.get("editing") or complete(d):
                        s.update(screen="summary", editing=False)
                    else:
                        s["step"] += 1
                except ValueError as ex:
                    error = str(ex)
            if s["screen"] == "summary" and not complete(d):
                s.update(screen="input",step=4 if "_rules" in d else next(i for i,f in enumerate(FIELDS) if f[0] not in d),editing=False)
            if s["screen"]=="input" and s["step"] in (4,5,6):
                s.update(screen="builder",step=4)
                return self.build_rules(actor,s,d,"","")
            body, rows = self.render(actor,s,d,ready)
            return self.save_view(actor,s,(error+"\n\n" if error else "")+body,rows,
                                  d.get("photo") if s["screen"] == "preview" else None)

    def build_rules(self,actor,s,d,action,text):
        error = ""
        values = d.get("_rules",rules.current(d))
        try:
            if action.startswith("rule."):
                k = action.split(".")[1]
                if k in values:
                    rules.change(values,k,None)
                elif k in rules.NUMBERS or k in ("extra","groups"):
                    s.update(screen="value",key=k)
                else:
                    rules.change(values,k,True)
            elif action=="configure":
                s["screen"]="configure"
            elif action.startswith("set."):
                s.update(screen="value",key=action.split(".")[1])
            elif action=="builder":
                s["screen"]="builder"
            elif s["screen"]=="value" and not action:
                k=s["key"]
                rules.change(values,k,rules.parse_value(k,text))
                s["screen"]="builder"
            elif action=="apply":
                if not values:
                    raise ValueError("Отметь хотя бы одно условие.")
                if "account" not in values and any(settlement.enabled(d,k) for k in ("friends","discord","hours")):
                    raise ValueError("Для выбранных бонусов нужна привязка COINT.")
                d.update(account=bool(values.get("account")),groups=values.get("groups",[]),
                         extra=values.get("extra",""),
                         criteria={k:v for k,v in values.items() if k not in ("account","groups","extra")})
                d.pop("_rules",None)
                if rules.manual(d) and d.get("mode")=="Автоматически":
                    d.pop("mode")
                if complete(d):
                    s.update(screen="summary",editing=False)
                else:
                    s.update(screen="input",step=next(i for i,f in enumerate(FIELDS) if f[0] not in d),editing=False)
        except ValueError as ex:
            error = str(ex)+"\n\n"
        if s["screen"] in ("builder","configure","value"):
            d["_rules"]=values
        self.db.execute("UPDATE drafts SET data=?,ready=0 WHERE id=? AND actor=?",
                        (json.dumps(d,ensure_ascii=False),s["id"],actor))
        if s["screen"]=="builder":
            body,rows=rules.editor(values)
            body="Шаг 5 · "+body
            rows.append([("← Назад","back"),("Сохранить и выйти","home")])
        elif s["screen"]=="value":
            body=rules.prompt(s["key"])
            rows=[[("Отмена","builder")]]
        elif s["screen"]=="configure":
            body="Выбери параметр. Чтобы добавить условие, отметь его в списке."
            rows=[[(rules.LABELS[k],"set."+k)] for k in values if k in rules.NUMBERS or k in ("groups","extra")]
            rows.append([("← К условиям","builder")])
        else:
            body,rows=self.render(actor,s,d,False)
        return self.save_view(actor,s,error+body,rows)

    def save_view(self,actor,s,text,rows,photo=None):
        s["nonce"] = token_hex(6)
        s["allowed"] = [a for line in rows for _,a in line]
        self.db.execute("INSERT INTO sessions(actor,state) VALUES(?,?) ON CONFLICT(actor) DO UPDATE SET state=excluded.state",(actor,json.dumps(s)))
        view = {"text":text,"photo":photo,
                "rows":[[(label,"cp:"+s["nonce"]+":"+a) for label,a in line] for line in rows]}
        if self.demo and s["screen"]=="home":
            view["rehearsal"]=0
        if self.demo and "trial" in s["allowed"]:
            view["rehearsal"]=s["id"]
        if self.demo and "results_post" in s["allowed"] and self.db.execute(
                "SELECT 1 FROM final_checks WHERE run=?",(s["run"],)).fetchone():
            view["export_run"] = s["run"]
        return view

    def render(self,actor,s,d,ready):
        screen = s["screen"]
        home = [("Главное меню","home")]
        drafts = [("Мои черновики","list.0")]
        if screen == "home":
            n = self.db.execute("SELECT count(*) FROM drafts WHERE actor=?", (actor,)).fetchone()[0]
            flags = "Публикация включена." if self.delivery else "Публикация отключена."
            if not self.demo:
                flags += " Авторозыгрыш включён." if self.auto_draw else " Авторозыгрыш отключён."
            return "COINT  ·  Управление конкурсами\n\nСоздай конкурс или продолжи заполнение черновика. Каждый шаг сохраняется автоматически.\n\n" + flags, [
                [("＋ Создать конкурс","new")],[(f"Мои черновики · {n}","list.0")],
                [("Мои конкурсы","runs.0")]] + ([[("Конструктор условий · пример","quick")],[("Демо с 12 участниками","sample")],[("Автодемо · итоги через 2 минуты","sprint")]] if self.demo else []) + [[("Выйти","exit")]]
        if screen == "list":
            page = s["page"]
            items = self.db.execute("SELECT * FROM drafts WHERE actor=? ORDER BY id DESC LIMIT 7 OFFSET ?",
                                    (actor,page*6)).fetchall()
            rows = []
            for item in items[:6]:
                title = json.loads(item["data"]).get("title","Без названия")
                label = ("✓ " if item["ready"] else "") + f"№{item['id']}  {title[:32]}"
                rows.append([(label,f"open.{item['id']}")])
            nav = []
            if page: nav.append(("Назад",f"list.{page-1}"))
            if len(items)>6: nav.append(("Дальше",f"list.{page+1}"))
            if nav: rows.append(nav)
            return ("Выбери черновик" if items else "Черновиков пока нет."), rows+[home]
        if screen == "input":
            i = s["step"]
            key,label,prompt = FIELDS[i]
            rows = [[(name,f"opt.{j}")] for j,(name,_) in enumerate(OPTIONS.get(key,[]))]
            if s.get("editing"): rows.append([("Не менять","summary")])
            elif i: rows.append([("← Назад","back")])
            rows.append([("Сохранить и выйти","home")])
            if key=="mode" and rules.manual(d):
                rows=[line for line in rows if line[0][1]!="opt.1"]
                prompt="Дополнительные условия требуют ручной проверки."
            return f"Шаг {i+1 if i<5 else i-1} из 9  ·  {label}\n\n{prompt}", rows
        if screen == "preview":
            return preview(d), [[("К настройкам","summary")],[("Подтвердить черновик","ready")]]
        label = "Готов к публикации" if ready and d["start"] > self.now() else "Черновик"
        body = (f"{label} №{s['id']} · {d['title']}\nПост в {d['target']} · Мест {len(d['prizes'])}\n"
                f"{date(d['start'])} — {date(d['end'])} МСК\nИтоги · {d['mode']}\n"
                "Ничего не опубликовано. Выбери поле для правки.")
        body+="\n\n"+rules.describe(rules.current(d))
        if bonuses.describe(d):
            body+="\n\n"+bonuses.describe(d)
        buttons = [("Условия участия" if i==4 else f[1],f"edit.{i}") for i,f in enumerate(FIELDS) if i not in (5,6)]
        buttons.insert(5,("Бонусные билеты","bonuses"))
        launch = [[("Запланировать локально","launch")]] if self.demo and ready and d["start"] > self.now() else []
        if ready and not self.demo:
            body += f"\n\nПодготовить копию для интеграции — /co_prepare {s['id']}. Команды — /co_help."
        if ready and self.demo:
            launch.append([("Тестовая копия · 12 игроков","trial")])
        return body, launch+[[("Предпросмотр поста","preview")]]+[buttons[i:i+2] for i in range(0,len(buttons),2)]+[drafts,home]

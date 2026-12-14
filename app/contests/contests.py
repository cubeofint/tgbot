"""Local runs. Entries come from fixtures or a trusted caller, never chat input."""
import json
from app.contests import bonuses
from app.contests import referrals
from app.contests import settlement
from app.contests import verification as checks
from app.contests import rules
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs(
 id INTEGER PRIMARY KEY, actor INTEGER NOT NULL, data TEXT NOT NULL,
 paused INTEGER NOT NULL DEFAULT 0, winners TEXT, closed_at INTEGER);
CREATE INDEX IF NOT EXISTS runs_actor ON runs(actor,id);
CREATE TABLE IF NOT EXISTS tickets(
 run INTEGER NOT NULL, ticket INTEGER NOT NULL, uid TEXT NOT NULL, player TEXT NOT NULL,
 joined INTEGER NOT NULL, excluded INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(run,ticket), UNIQUE(run,uid), UNIQUE(run,player));
"""

def register(db, run, uid, player, subscribed, now, code=None):
    """Caller holds BEGIN IMMEDIATE. subscribed is a verified set of group names."""
    row = db.execute("SELECT * FROM runs WHERE id=?", (run,)).fetchone()
    if not row or row["paused"] or row["winners"] is not None:
        return "closed"
    d = json.loads(row["data"])
    if not d["start"] <= now < d["end"]:
        return "closed"
    if not isinstance(uid,str) or not uid.strip():
        return "unlinked"
    if not d.get("account",True):
        existing = db.execute("SELECT player FROM tickets WHERE run=? AND uid=?",(run,uid)).fetchone()
        player = existing["player"] if existing else "Player_%02d" % db.execute(
            "SELECT coalesce(max(ticket),0)+1 FROM tickets WHERE run=?",(run,)).fetchone()[0]
    if not isinstance(player,str) or not player.strip():
        return "unlinked"
    if not set(d["groups"]).issubset(subscribed):
        return "subscribe"
    old = db.execute("SELECT * FROM tickets WHERE run=? AND (uid=? OR player=?)",
                     (run,uid,player)).fetchone()
    if old:
        if old["uid"] != uid or old["player"] != player:
            return "conflict"
        return "excluded" if old["excluded"] else old["ticket"]
    ticket = db.execute("""INSERT INTO tickets(run,ticket,uid,player,joined)
        SELECT ?, coalesce(max(ticket),0)+1,?,?,? FROM tickets WHERE run=?
        RETURNING ticket""",(run,uid,player,int(now),run)).fetchone()[0]
    if code and settlement.invites(d):
        # A bad invitation never invalidates an otherwise eligible registration.
        referrals.claim(db,run,code,ticket,now)
    return ticket


def status(row,d,now):
    if row["winners"] is not None:
        return "Завершён"
    if row["paused"]:
        return "На паузе"
    if now >= d["end"]:
        return "Регистрация закрыта"
    return "Запланирован" if now < d["start"] else "Регистрация открыта"


def stamp(seconds):
    return datetime.fromtimestamp(seconds,timezone(timedelta(hours=3))).strftime("%d.%m.%Y %H:%M")


def manage(db,actor,s,action,now,demo=False):
    """All commands are scoped to one actor, inside the panel transaction."""
    home = [("Главное меню","home")]
    back = [("К конкурсам","runs.0")]
    detail = [("К конкурсу","detail")]
    if action.startswith("runs."):
        page = int(action.split(".")[1])
        s.clear()
        s["screen"] = "runs"
        items = db.execute("SELECT * FROM runs WHERE actor=? ORDER BY id DESC LIMIT 7 OFFSET ?",
                           (actor,page*6)).fetchall()
        rows = []
        for item in items[:6]:
            d = json.loads(item["data"])
            rows.append([(f"{status(item,d,now)} · {d['title'][:24]}",f"run.{item['id']}")])
        nav = []
        if page: nav.append(("Назад",f"runs.{page-1}"))
        if len(items)>6: nav.append(("Дальше",f"runs.{page+1}"))
        if nav: rows.append(nav)
        return ("Мои конкурсы" if items else "Конкурсов пока нет. Создай и подтверди черновик."),rows+[home]
    if action in ("sample","trial","sprint") and demo:
        d = dict(title="Демо · Зимний фестиваль",start=now-3600,end=now+86400,
                 prizes=["VIP на месяц","VIP на неделю"],groups=["@demo_group"],target="@demo_group",
                 mode="Вручную",extra="",account=True)
        if action=="sprint":
            d.update(title="Демо · Бонусы и приглашения",mode="Автоматически",end=now+120,
                     bonuses={"comment":1,"discord":1,"friends":2,"hours":1,"cap":5})
        if action == "trial":
            draft = db.execute("SELECT data FROM drafts WHERE actor=? AND id=? AND ready=1",
                               (actor,s["id"])).fetchone()
            if not draft:
                return "Сначала подтверди черновик.",[home]
            d = json.loads(draft["data"])
            d.update(title="Демо · "+d["title"],start=now-3600,end=now+86400)
        rid = db.execute("INSERT INTO runs(actor,data) VALUES(?,?)",(actor,json.dumps(d))).lastrowid
        for i in range(1,13):
            code = referrals.code_for(db,rid,1) if action=="sprint" and i in (2,3) else None
            register(db,rid,f"test-{i}",f"Player_{i:02}",d["groups"],now-60*(13-i),code)
        if action=="sprint":
            db.execute("INSERT INTO demo_tasks VALUES(?,1,'comment')",(rid,))
        s.clear()
        s.update(run=rid,screen="detail")
    elif action == "launch":
        row = db.execute("SELECT * FROM drafts WHERE actor=? AND id=? AND ready=1",(actor,s["id"])).fetchone()
        if not row or json.loads(row["data"])["start"] <= now:
            return "Проверь даты и повторно подтверди черновик.",[home]
        rid = db.execute("INSERT INTO runs(actor,data) VALUES(?,?)",(actor,row["data"])).lastrowid
        db.execute("DELETE FROM drafts WHERE id=? AND actor=?",(s["id"],actor))
        s.clear()
        s.update(run=rid,screen="detail")
    elif action.startswith("run."):
        s.update(run=int(action.split(".")[1]),screen="detail")
    rid = s["run"]
    row = db.execute("SELECT * FROM runs WHERE id=? AND actor=?",(rid,actor)).fetchone()
    if not row:
        return "Конкурс недоступен.",[home]
    d = json.loads(row["data"])
    phase = status(row,d,now)
    closed = row["winners"] is not None
    title = f"№{rid} · {d['title']}"
    if action in ("pause","resume") and not closed and (now < d["end"] or action=="resume"):
        db.execute("UPDATE runs SET paused=? WHERE id=?",(int(action=="pause"),rid))
        row = db.execute("SELECT * FROM runs WHERE id=?",(rid,)).fetchone()
        phase = status(row,d,now)
    if action.startswith(("stop","finish","audit.","scenario.","simulate.","approve.")) and not demo:
        return "Тестовый розыгрыш доступен только в локальном демо.",[detail]
    if action.startswith("audit.") and demo:
        page = int(action.split(".")[1])
        if closed:
            saved = db.execute("SELECT report FROM final_checks WHERE run=?",(rid,)).fetchone()
            if not saved:
                return "Для этого розыгрыша отчёт не сохранялся.",[detail]
            report = json.loads(saved["report"])
        else:
            report,_ = settlement.calculate(db,rid,d)
        problems = [(k,v) for k,v in report.items() if v != "ok"]
        rows = [[(f"№{k} · {checks.LABELS[v]}",f"person.{k}")] for k,v in problems[page*5:page*5+5]]
        nav = []
        if page: nav.append(("Назад",f"audit.{page-1}"))
        if len(problems) > (page+1)*5: nav.append(("Дальше",f"audit.{page+1}"))
        if nav: rows.append(nav)
        label = "Итоговая проверка" if closed else "Проверка допуска · демо"
        return f"{label}\n{title}\n\n{checks.summary(report)}",rows+[detail]
    if action in ("stop","finish") and not closed and now >= d["start"]:
        report,details = settlement.calculate(db,rid,d)
        total = sum(v["weight"] for v in details.values())
        info = f"{title}\n\n{checks.summary(report)}\nВсего шансов — {total}\n\n"
        audit = [("Проверить участников","audit.0")]
        if checks.blocked(report):
            s.pop("snapshot",None)
            return info+"Розыгрыш приостановлен. Проверь отмеченные билеты и повтори проверку.",[
                audit,[("Повторить проверку","stop")],detail]
        fingerprint = checks.digest([report,details])
        if action == "stop" or s.get("snapshot") != fingerprint:
            s["snapshot"] = fingerprint
            note = "Состав участников изменился. " if action == "finish" else ""
            note += ("Победителей не будет. " if "ok" not in report.values() else "")
            return info+note+"Завершить регистрацию и зафиксировать итоги? Отменить результат нельзя.",[
                [("Подтвердить розыгрыш","finish")],audit,detail]
        settlement.save(db,rid,d,now,report,details,"manual")
        s.pop("snapshot",None)
        return manage(db,actor,s,"detail",now,demo)
    if demo and not closed and action.startswith(("reward.","task.","invite.","guest.")):
        parts=action.split(".")
        num=int(parts[1])
        live = not row["paused"] and d["start"]<=now<d["end"]
        if not live:
            return "Регистрация сейчас закрыта.",[detail]
        ticket = db.execute("SELECT excluded FROM tickets WHERE run=? AND ticket=?",(rid,num)).fetchone()
        if not ticket or ticket["excluded"]:
            return "Билет недоступен.",[detail]
        if parts[0] in ("invite","guest") and settlement.invites(d):
            code = referrals.code_for(db,rid,num)
            if not code:
                return "Для этого билета приглашения недоступны.",[detail]
            message = ""
            if parts[0]=="guest":
                i = db.execute("SELECT max(ticket)+1 FROM tickets WHERE run=?",(rid,)).fetchone()[0]
                guest = register(db,rid,f"test-{i}",f"Player_{i:02}",d["groups"],now,code)
                message = f"Создан тестовый участник №{guest}.\n\n" if type(guest) is int else "Не удалось создать билет.\n"
            link = referrals.link_for(db,rid,num,"cubeofint_bot")
            return message+f"Приглашение игрока №{num}\n\n{link}\n\nПример ссылки. Действующий бот не подключён. Не отправляй её игрокам.",[
                [("Добавить тестового друга",f"guest.{num}")],[("К билету",f"person.{num}")]]
        if parts[0]=="task" and parts[2] in ("comment","hours","discord") and settlement.enabled(d,parts[2]):
            args=(rid,num,parts[2])
            if not db.execute("DELETE FROM demo_tasks WHERE run=? AND ticket=? AND task=?",args).rowcount:
                db.execute("INSERT INTO demo_tasks VALUES(?,?,?)",args)
        tasks = {r[0] for r in db.execute("SELECT task FROM demo_tasks WHERE run=? AND ticket=?",(rid,num))}
        rows = [[(("☑ " if k in tasks else "☐ ")+bonuses.LABELS[k],f"task.{num}.{k}")]
                for k in ("comment","discord","hours") if settlement.enabled(d,k)
                and d.get("criteria",{}).get(k,0)<(5 if k=="hours" else 1)]
        _,details = settlement.calculate(db,rid,d)
        return "Демо · Выполненные задания\nОбязательные задания учитываются при проверке условий.\n\n"+settlement.describe(details[str(num)]),rows+[[("К билету",f"person.{num}")]]
    if demo and not closed and action.startswith(("scenario.","simulate.","approve.")):
        parts = action.split(".")
        num = int(parts[1])
        if not db.execute("SELECT 1 FROM tickets WHERE run=? AND ticket=?",(rid,num)).fetchone():
            return "Билет не найден.",[detail]
        if parts[0] == "scenario":
            enabled = {"ok","error",*d.get("criteria",{})}
            if d.get("account",True):
                enabled.update(("changed","unlinked"))
            if d["groups"]:
                enabled.add("left")
            buttons = [(name,f"simulate.{num}.{key}") for key,name in checks.SCENARIOS.items() if key in enabled]
            rows = [buttons[i:i+2] for i in range(0,len(buttons),2)]
            return f"Билет №{num} · Тестовые данные\n\nВыбери, что ответят имитации COINT и Telegram при следующей проверке.",rows+[[("К билету",f"person.{num}")]]
        if parts[0] == "simulate" and parts[2] in checks.SCENARIOS:
            db.execute("""INSERT INTO demo_conditions(run,ticket,scenario) VALUES(?,?,?)
                ON CONFLICT(run,ticket) DO UPDATE SET scenario=excluded.scenario,approved=0""",(rid,num,parts[2]))
        if parts[0] == "approve" and rules.manual(d):
            db.execute("""INSERT INTO demo_conditions(run,ticket,scenario,approved) VALUES(?,?,'ok',1)
                ON CONFLICT(run,ticket) DO UPDATE SET approved=1-approved""",(rid,num))
        return manage(db,actor,s,f"person.{num}",now,demo)
    if action.startswith(("person.","toggle.")):
        num = int(action.split(".")[1])
        entry = db.execute("SELECT * FROM tickets WHERE run=? AND ticket=?",(rid,num)).fetchone()
        if not entry:
            return "Билет не найден.",[detail]
        if action.startswith("toggle.") and not closed:
            db.execute("UPDATE tickets SET excluded=1-excluded WHERE run=? AND ticket=?",(rid,num))
            return manage(db,actor,s,f"person.{num}",now,demo)
        label = "Восстановить" if entry["excluded"] else "Исключить"
        state = "Исключён" if entry["excluded"] else "В списке"
        rows = [] if closed else [[(label,f"toggle.{num}")]]
        if demo and not closed:
            _,details=settlement.calculate(db,rid,d)
            state+="\n"+settlement.describe(details[str(num)])
            if not entry["excluded"] and phase=="Регистрация открыта":
                if any(settlement.enabled(d,key) for key in ("comment","discord","hours")):
                    rows.append([("Бонусные задания",f"reward.{num}")])
                if settlement.invites(d):
                    rows.append([("Пригласить друга",f"invite.{num}")])
            fixture = db.execute("SELECT * FROM demo_conditions WHERE run=? AND ticket=?",(rid,num)).fetchone()
            state += "\nДемо · " + checks.SCENARIOS[fixture["scenario"] if fixture else "ok"]
            rows.append([("Изменить тестовые данные",f"scenario.{num}")])
            if rules.manual(d):
                state += "\nУсловие · " + rules.manual(d)
                label = "Снять подтверждение" if fixture and fixture["approved"] else "Подтвердить условие"
                rows.append([(label,f"approve.{num}")])
        if demo and closed:
            saved = db.execute("SELECT report FROM final_checks WHERE run=?",(rid,)).fetchone()
            if saved:
                state = "Итог проверки · " + checks.LABELS[json.loads(saved["report"])[str(num)]]
            record=db.execute("SELECT details FROM draw_details WHERE run=?",(rid,)).fetchone()
            if record:
                state+="\n"+settlement.describe(json.loads(record[0])[str(num)])
        if demo:
            rows.append([("Отчёт о допуске","audit.0")])
        return (f"{title}\nБилет №{num} · {entry['player']}\n{stamp(entry['joined'])} МСК · {state}",
                rows+[[("К участникам",f"people.{(num-1)//6}")],detail])
    if action.startswith("people."):
        page = int(action.split(".")[1])
        entries = db.execute("SELECT * FROM tickets WHERE run=? ORDER BY ticket LIMIT 7 OFFSET ?",
                             (rid,page*6)).fetchall()
        rows = [[(f"№{e['ticket']} · {e['player']}" + (" · исключён" if e["excluded"] else ""),
                  f"person.{e['ticket']}")] for e in entries[:6]]
        nav = []
        if page: nav.append(("Назад",f"people.{page-1}"))
        if len(entries)>6: nav.append(("Дальше",f"people.{page+1}"))
        if nav: rows.append(nav)
        return (title if rows else "Заявок пока нет."),rows+[detail]
    totals = db.execute("SELECT count(*), coalesce(sum(excluded),0) FROM tickets WHERE run=?",(rid,)).fetchone()
    n,excluded = totals[0],totals[1]
    body = (f"{title}\n{phase} · {d['target']}\n{stamp(d['start'])} — {stamp(d['end'])} МСК\n\n"
            f"Участников {n}   ·   В списке {n-excluded}   ·   Исключено {excluded}\n"
            f"Призовых мест {len(d['prizes'])}   ·   Итоги по плану: {d['mode']}\n")
    if action=="conditions":
        return title+"\n\n"+rules.describe(rules.current(d))+"\n\n"+bonuses.describe(d),[detail]
    rows = [[("Участники","people.0"),("Условия","conditions"),("Обновить","detail")]]
    if demo:
        rows.append([("Отчёт о допуске" if closed else "Проверить участников","audit.0")])
    if closed:
        winners = json.loads(row["winners"])
        lines = []
        public = []
        for place, ticket in enumerate(winners, 1):
            entry = db.execute("SELECT player,uid FROM tickets WHERE run=? AND ticket=?",
                               (rid,ticket)).fetchone()
            name = entry["player"] if entry else "Игрок не найден"
            prize = d["prizes"][place-1]
            lines.append(f"{place}. {name} · Билет №{ticket} — {prize}")
            # Only fixture names are public until COINT provides a public nickname.
            fixture = (demo and entry and entry["uid"] == f"test-{ticket}"
                       and name == f"Player_{ticket:02}")
            label = f"{name} · Билет №{ticket}" if fixture else f"Билет №{ticket}"
            public.append(f"{place}. {label} — {prize}")
        if action == "results_post":
            post = f"🏆 Итоги конкурса «{d['title']}»\n\n"
            if public:
                post += "\n".join(public) + "\n\nПоздравляем победителей! Спасибо всем за участие."
            else:
                post += "К розыгрышу не допущено ни одного участника. Призы не разыграны."
            return post,[detail,home]
        body += "\nИтоги от " + stamp(row["closed_at"]) + " МСК\n"
        body += "\n".join(lines) or "Нет участников для розыгрыша."
        if demo:
            saved = db.execute("SELECT report FROM final_checks WHERE run=?",(rid,)).fetchone()
            if saved:
                eligible = list(json.loads(saved["report"]).values()).count("ok")
                body += f"\nДопущено к розыгрышу — {eligible} из {n}."
        rows.insert(0,[("Предпросмотр поста с итогами","results_post")])
    else:
        if now < d["end"] or row["paused"]:
            rows.append([("Возобновить","resume") if row["paused"] else ("Приостановить","pause")])
        if demo and now >= d["start"]:
            rows.append([("Подвести итоги","stop")])
    if demo:
        if closed:
            record = db.execute("SELECT source,details FROM draw_details WHERE run=?",(rid,)).fetchone()
            if record:
                details = json.loads(record["details"])
                body += "\nСпособ розыгрыша · "+("автоматически" if record["source"]=="auto" else "вручную")
            else:
                details = {}
        else:
            _,details = settlement.calculate(db,rid,d)
            if db.execute("SELECT 1 FROM demo_retries WHERE run=?",(rid,)).fetchone():
                body+="\nПроверка не завершена. Повтор через минуту."
        if details and (bonuses.describe(d) or settlement.invites(d)):
            extra=sum(sum(v["bonus"].values()) for v in details.values())
            body+=f"\nБонусных билетов — {extra}\nВсего шансов — {sum(v['weight'] for v in details.values())} · Приглашений — {sum(v['friends'] for v in details.values())}"
    return body+"\nПубликация отключена.",rows+[back,home]

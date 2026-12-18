"""Eligibility rules and offline fixtures. No network access."""
import hashlib
import csv
from app.contests import rules as conditions
import json
from collections import Counter

SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_conditions(
 run INTEGER NOT NULL, ticket INTEGER NOT NULL, scenario TEXT NOT NULL,
 approved INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(run,ticket));
CREATE TABLE IF NOT EXISTS final_checks(
 run INTEGER PRIMARY KEY, checked INTEGER NOT NULL, report TEXT NOT NULL);
"""

LABELS = {
    "ok": "Допущены",
    "excluded": "Исключены организатором",
    "left": "Нет подписки",
    "unlinked": "Нет привязки COINT",
    "changed": "Другой аккаунт COINT",
    "manual": "Нужна ручная проверка",
    "error": "Нет ответа сервиса",
}
SCENARIOS = {"ok":"Всё в порядке", "left":"Отписка", "unlinked":"Отвязка",
             "changed":"Смена аккаунта", "error":"Сбой сервиса"}
LABELS.update(conditions.FAILURES)
SCENARIOS.update(conditions.FAILURES)


def verify(entry, rules, lookup, membership, approved=False, facts=None):
    """Use a trusted account lookup and a group-specific membership response."""
    if entry["excluded"]:
        return "excluded"
    uid = entry["uid"]
    try:
        if rules.get("account",True):
            identity = lookup(uid)
            if identity["telegramId"] != uid:
                return "error"
            player = identity["playerId"]
            if identity["verified"] is False and player is None:
                return "unlinked"
            if identity["verified"] is not True or not isinstance(player,str) or not player.strip():
                return "error"
            if player != entry["player"]:
                return "changed"
        for group in rules["groups"]:
            member = membership(group,uid)
            if str(member["user"]["id"]) != uid:
                return "error"
            status = member["status"]
            if status in ("left","kicked"):
                return "left"
            if status == "restricted":
                if member.get("is_member") is False:
                    return "left"
                if member.get("is_member") is not True:
                    return "error"
            elif status not in ("member","creator","administrator"):
                return "error"
    except (TimeoutError,ConnectionError,KeyError,TypeError,AttributeError,ValueError):
        return "error"
    result = conditions.evaluate(rules.get("criteria",{}),facts or {})
    if result!="ok":
        return result
    return "manual" if conditions.manual(rules) and not approved else "ok"


def simulate(db,run,rules,*,base=False):
    if base:
        rules = {**rules,"criteria":{k:v for k,v in rules.get("criteria",{}).items() if k!="friends"}}
    fixtures = {r["ticket"]:r for r in db.execute(
        "SELECT * FROM demo_conditions WHERE run=?",(run,))}
    report = {}
    for row in db.execute("SELECT * FROM tickets WHERE run=? ORDER BY ticket",(run,)):
        condition = fixtures.get(row["ticket"])
        scenario = condition["scenario"] if condition else "ok"
        def lookup(uid):
            if scenario not in SCENARIOS or scenario == "error":
                raise TimeoutError()
            player = {"unlinked":None,"changed":"other-"+row["player"]}.get(scenario,row["player"])
            return {"telegramId":uid,"verified":player is not None,"playerId":player}
        def membership(group,uid):
            left = scenario == "left" and group == rules["groups"][-1]
            return {"status":"left" if left else "member","user":{"id":uid}}
        criteria = rules.get("criteria",{})
        facts = {k:(v if k in conditions.NUMBERS else True) for k,v in criteria.items()}
        if scenario=="recent":
            facts["recent"]=criteria.get("recent",0)+1
        elif scenario in ("hours","age","friends"):
            facts[scenario]=0
        elif scenario in ("discord","clean","comment"):
            facts[scenario]=False
        if not row["excluded"] and scenario=="error":
            report[str(row["ticket"])]="error"
        else:
            report[str(row["ticket"])] = verify(row,rules,lookup,membership,
                                              bool(condition and condition["approved"]),facts)
    return report


def digest(report):
    return hashlib.sha256(json.dumps(report,sort_keys=True).encode()).hexdigest()


def summary(report):
    counts = Counter(report.values())
    lines = [f"Проверено билетов — {len(report)}"]
    for key,label in LABELS.items():
        if counts[key] or key == "ok":
            lines.append(f"{label} — {counts[key]}")
    return "\n".join(lines)


def blocked(report):
    return bool({"error","manual"}.intersection(report.values()))


def export_results(db,actor,run,stream):
    """Write only final results. No personal IDs, nicknames or other free text."""
    row = db.execute("""SELECT r.winners,c.report FROM runs r JOIN final_checks c ON c.run=r.id
                        WHERE r.id=? AND r.actor=? AND r.winners IS NOT NULL""",
                     (run,actor)).fetchone()
    if not row:
        raise ValueError("Нет итогового отчёта для этого конкурса.")
    places = {ticket:i for i,ticket in enumerate(json.loads(row["winners"]),1)}
    writer = csv.writer(stream,delimiter=";")
    snapshot = db.execute("SELECT details FROM draw_details WHERE run=?",(run,)).fetchone()
    details = json.loads(snapshot["details"]) if snapshot else {}
    writer.writerow(["Конкурс","Билет","Результат проверки","Призовое место","Зачтено приглашений","Бонусные билеты","Всего шансов"])
    for ticket,code in json.loads(row["report"]).items():
        item = details.get(ticket,{})
        writer.writerow([run,int(ticket),LABELS[code],places.get(int(ticket),""),
                         item.get("friends",""),sum(item.get("bonus",{}).values()),item.get("weight",int(code=="ok"))])

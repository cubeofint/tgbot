"""Local SQLite draw. Both entry points hold the same write transaction."""
import json
from app.contests import bonuses
from app.contests import referrals
from app.contests import rules
from app.contests import verification

SCHEMA = """
CREATE TABLE IF NOT EXISTS demo_tasks(
 run INTEGER NOT NULL, ticket INTEGER NOT NULL, task TEXT NOT NULL,
 PRIMARY KEY(run,ticket,task));
CREATE TABLE IF NOT EXISTS draw_details(
 run INTEGER PRIMARY KEY, source TEXT NOT NULL, details TEXT NOT NULL);
"""


def enabled(d,key):
    b = d.get("bonuses",{})
    return b.get("cap",5)>0 and b.get(key,0)>0


def invites(d):
    return d.get("account",True) and (enabled(d,"friends") or d.get("criteria",{}).get("friends",0)>0)


def calculate(db,rid,d):
    report = verification.simulate(db,rid,d,base=True)
    eligible = {int(k) for k,v in report.items() if v=="ok"}
    counts = referrals.counts(db,rid,eligible) if invites(d) else {}
    criteria = d.get("criteria",{})
    actions = {(r["ticket"],r["task"]) for r in db.execute(
        "SELECT ticket,task FROM demo_tasks WHERE run=?",(rid,))}
    scenarios = {r["ticket"]:r["scenario"] for r in db.execute(
        "SELECT ticket,scenario FROM demo_conditions WHERE run=?",(rid,))}
    details = {}
    for key in report:
        num = int(key)
        friends = counts.get(num,0)
        scenario = scenarios.get(num)
        if scenario=="friends":
            friends = 0
        if report[key]=="ok" and friends < criteria.get("friends",0):
            report[key]="friends"
        facts = {"friends":friends}
        for task in ("discord","comment","hours"):
            required = criteria.get(task,0)
            met = required>=5 if task=="hours" else bool(required)
            done = ((num,task) in actions or met) and scenario!=task
            facts[task] = 5 if task=="hours" and done else (0 if task=="hours" else done)
        awards = bonuses.breakdown(d,facts) if report[key]=="ok" else {}
        details[key] = {"friends":friends,"bonus":awards,
                        "weight":int(report[key]=="ok")+sum(awards.values())}
    return report,details


def save(db,rid,d,now,report,details,source):
    if verification.blocked(report):
        raise ValueError("Unresolved checks")
    weights = {int(k):v["weight"] for k,v in details.items() if v["weight"]>0}
    winners = bonuses.draw(weights,len(d["prizes"]))
    changed = db.execute("UPDATE runs SET winners=?,closed_at=? WHERE id=? AND winners IS NULL",
                         (json.dumps(winners),now,rid)).rowcount
    if changed!=1:
        raise ValueError("Draw already saved")
    db.execute("INSERT INTO final_checks(run,checked,report) VALUES(?,?,?)",(rid,now,json.dumps(report)))
    db.execute("INSERT INTO draw_details VALUES(?,?,?)",(rid,source,json.dumps(details)))


def finish_due(db,rid,now):
    row = db.execute("SELECT * FROM runs WHERE id=? AND paused=0 AND winners IS NULL",(rid,)).fetchone()
    if not row:
        return "skipped"
    d = json.loads(row["data"])
    if d["mode"]!="Автоматически" or rules.manual(d) or now < d["end"]:
        return "skipped"
    report,details = calculate(db,rid,d)
    if verification.blocked(report):
        return "blocked"
    save(db,rid,d,now,report,details,"auto")
    return "finished"


def describe(item):
    lines = [f"Шансов в розыгрыше — {item['weight']}  ·  Зачтено приглашений — {item['friends']}"]
    lines.extend(f"{bonuses.LABELS[k]}  +{n}" for k,n in item["bonus"].items() if n)
    return "\n".join(lines)

"""Opaque Telegram referral codes and direct invitations for local contests."""
import json
import re
import secrets
from collections import Counter


SCHEMA = """
CREATE TABLE IF NOT EXISTS referral_codes(
 run INTEGER NOT NULL, ticket INTEGER NOT NULL, code TEXT NOT NULL UNIQUE,
 PRIMARY KEY(run,ticket),
 FOREIGN KEY(run,ticket) REFERENCES tickets(run,ticket));
CREATE TABLE IF NOT EXISTS referrals(
 run INTEGER NOT NULL, inviter INTEGER NOT NULL, guest INTEGER NOT NULL,
 PRIMARY KEY(run,guest), CHECK(inviter < guest),
 FOREIGN KEY(run,inviter) REFERENCES tickets(run,ticket),
 FOREIGN KEY(run,guest) REFERENCES tickets(run,ticket));
"""


def _settings(db, run, active=False):
    row = db.execute("SELECT data,paused,winners,closed_at FROM runs WHERE id=?",
                     (run,)).fetchone()
    if not row or (active and (row[1] or row[2] is not None or row[3] is not None)):
        return None
    data = json.loads(row[0])
    return data if data.get("account") is True else None


def _valid(uid, player, joined, excluded, data):
    return (not excluded and uid.strip() and player.strip()
            and data["start"] <= joined < data["end"])


def _ticket(db, run, ticket, data):
    row = db.execute("SELECT uid,player,joined,excluded FROM tickets WHERE run=? AND ticket=?",
                     (run,ticket)).fetchone()
    return row if row and _valid(*row,data) else None


def code_for(db, run, ticket):
    data = _settings(db,run,active=True)
    if not data or not _ticket(db,run,ticket,data):
        return ""
    db.execute("""INSERT INTO referral_codes(run,ticket,code) VALUES(?,?,?)
                  ON CONFLICT(run,ticket) DO NOTHING""",
               (run,ticket,secrets.token_urlsafe(18)))
    return db.execute("SELECT code FROM referral_codes WHERE run=? AND ticket=?",
                      (run,ticket)).fetchone()[0]


def link_for(db, run, ticket, bot_username):
    name = bot_username.removeprefix("@") if isinstance(bot_username,str) else ""
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}",name):
        return ""
    code = code_for(db,run,ticket)
    return f"https://t.me/{name}?start=co_ref_{code}" if code else ""


def _lookup(db, code):
    if isinstance(code,str) and re.fullmatch(r"[a-zA-Z0-9_-]{24}",code):
        return db.execute("SELECT run,ticket FROM referral_codes WHERE code=?",
                          (code,)).fetchone()


def resolve(db, code):
    row = _lookup(db,code)
    return row[0] if row else None


def claim(db, run, code, ticket, now):
    """Call only after a fresh ticket INSERT in the same BEGIN IMMEDIATE."""
    if not db.in_transaction:
        return "transaction"
    data = _settings(db,run,active=True)
    if not data or not data["start"] <= now < data["end"]:
        return "closed"
    row = _lookup(db,code)
    if not row or row[0] != run:
        return "invalid"
    inviter = row[1]
    if inviter == ticket:
        return "self"
    if type(ticket) is not int or inviter > ticket:
        return "order"
    parent = _ticket(db,run,inviter,data)
    guest = _ticket(db,run,ticket,data)
    if not parent or not guest:
        return "ineligible"
    if guest[2] != int(now) or parent[2] > guest[2]:
        return "order"
    if db.execute("SELECT 1 FROM tickets WHERE run=? AND ticket>?",(run,ticket)).fetchone():
        return "order"
    result = db.execute("""INSERT INTO referrals(run,inviter,guest) VALUES(?,?,?)
                           ON CONFLICT(run,guest) DO NOTHING""",(run,inviter,ticket))
    return "ok" if result.rowcount else "duplicate"


def counts(db, run, eligible: set[int]) -> dict[int,int]:
    """Count direct edges only. Increasing ticket numbers rule out cycles."""
    data = _settings(db,run)
    if not data or not eligible:
        return {}
    rows = db.execute("SELECT ticket,uid,player,joined,excluded FROM tickets WHERE run=?",
                      (run,))
    valid = {ticket for ticket,*fields in rows if ticket in eligible and _valid(*fields,data)}
    edges = db.execute("SELECT inviter,guest FROM referrals WHERE run=?",(run,))
    return dict(Counter(a for a,b in edges if a in valid and b in valid))

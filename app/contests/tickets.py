"""Private organizer views. Never pass these strings to the public outbox."""
import asyncio
import re

from app.contests import rules
from app.contests.verification import LABELS


async def _username(bridge, uid):
    chat = await bridge.checks.bot.get_chat(chat_id=int(uid))
    name = getattr(chat, "username", None)
    if (chat.type == "private" and str(chat.id) == uid and
            isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_]{1,32}", name)):
        return "@" + name


async def _nickname(bridge, entry):
    account = await bridge.engine.identity(entry["uid"])
    if account and account["playerId"] == entry["player"]:
        return account.get("nickname")


async def _optional(call):
    # A missing profile must never hide the stable Telegram ID or manual decision.
    try:
        return await asyncio.wait_for(call, timeout=4)
    except Exception:
        return None


def _status(entry, detail):
    if detail is None:
        return "исключён" if entry["excluded"] else "в списке"
    reason = detail["reason"]
    label = "допущен" if reason == "ok" else LABELS[reason]
    return f"{label} · шансов {detail['weight']}"


def _decision(value):
    return {True: "подтверждено", False: "отклонено", None: "нет решения"}[value]


async def review(bridge, actor, run, number, *, card):
    """Called after Console checks the private chat, role and contest ownership."""
    entries = await bridge.store.entries(run)
    if card:
        rows = [e for e in entries if e["ticket"] == number]
        if not rows:
            return "Билет не найден."
        username, nickname = await asyncio.gather(
            _optional(_username(bridge, rows[0]["uid"])),
            _optional(_nickname(bridge, rows[0])),
        )
    else:
        rows = entries[(number - 1) * 15:number * 15]
        if not rows:
            return "На этой странице нет билетов."

    manual = rules.manual(await bridge.store.load(run))
    result = await bridge.store.result(run)
    await bridge.authorize(actor, run)
    lines = [f"Конкурс №{run}"]
    if result is None:
        lines.append("Итоговые условия и бонусы ещё не проверены.")
    for row in rows:
        ticket = row["ticket"]
        detail = result["details"][str(ticket)] if result is not None else None
        lines.append(f"№{ticket} · Telegram ID {row['uid']} · {_status(row, detail)}")
        if manual:
            decision = await bridge.approval(run, ticket)
            lines.append("Ручная проверка — " + _decision(decision))
        if not card:
            lines.append(f"/co_ticket {run} {ticket}")
            continue
        lines.append(f"Telegram — {username or 'имя недоступно'}")
        saved = result.get("nicknames", {}).get(str(ticket)) if result else None
        lines.append(f"Игровой ник — {saved or nickname or 'недоступен'}")
        if not manual:
            lines.append("Ручная проверка не требуется.")
        if detail is not None:
            if detail["reason"] == "ok":
                lines.append("Основной билет — 1")
                for key, amount in detail["bonus"].items():
                    lines.append(f"{rules.LABELS[key]} — +{amount}")
                if not detail["bonus"]:
                    lines.append("Бонусов нет.")
            lines.append("Итоги сохранены. Изменять билет нельзя.")
            continue
        if manual:
            lines.extend([manual, f"Подтвердить — /co_approve {run} {ticket}",
                          f"Отклонить — /co_reject {run} {ticket}"])
        if row["excluded"]:
            lines.append(f"Восстановить — /co_restore {run} {ticket}")
        else:
            lines.append(f"Исключить — /co_exclude {run} {ticket}")
    if not card and number * 15 < len(entries):
        lines.append(f"Далее — /co_tickets {run} {number + 1}")
    return "\n".join(lines)

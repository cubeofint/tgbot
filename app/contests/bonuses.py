"""Optional tickets for verified contest activity."""
import secrets


LABELS = {
    "comment": "Комментарий под постом",
    "discord": "Привязка Discord",
    "hours": "От 5 часов в игре",
    "friends": "За каждого проверенного приглашённого игрока",
    "cap": "Лимит бонусов на игрока",
}
DEFAULT_CAP = 5


def describe(d):
    values = d.get("bonuses", {})
    cap = values.get("cap", DEFAULT_CAP)
    tasks = [f"• {label} — +{values[key]}" for key, label in LABELS.items()
             if key != "cap" and values.get(key, 0) > 0]
    if not tasks or cap <= 0:
        return ""
    return "\n".join(["Бонусные билеты", *tasks, f"Максимум на игрока — {cap} сверх основного билета."])


def breakdown(d, facts):
    values = d.get("bonuses", {})
    remaining = values.get("cap", DEFAULT_CAP)
    hours = facts.get("hours")
    friends = facts.get("friends")
    counts = {
        "comment": facts.get("comment") is True,
        "discord": facts.get("discord") is True,
        "hours": type(hours) is int and hours >= 5,
        "friends": friends if type(friends) is int else 0,
    }
    earned = {}
    for key, count in counts.items():
        if remaining <= 0:
            break
        rate = values.get(key, 0)
        if count > 0 and rate > 0:
            earned[key] = min(remaining, rate * count)
            remaining -= earned[key]
    return earned


def draw(weights: dict[int, int], places: int) -> list[int]:
    """Draw by integer ticket intervals, removing all tickets of each winner."""
    pool = {uid: weight for uid, weight in weights.items() if weight > 0}
    total = sum(pool.values())
    winners = []
    for _ in range(min(places, len(pool))):
        ticket = secrets.randbelow(total)
        for uid, weight in pool.items():
            if ticket < weight:
                break
            ticket -= weight
        winners.append(uid)
        total -= pool.pop(uid)
    return winners


def editor(d):
    values = d.get("bonuses", {})
    rows = []
    for key, label in LABELS.items():
        value = values.get(key, DEFAULT_CAP if key == "cap" else 0)
        rows.append([(f"{label} · {value}", "bonus." + key)])
    rows.append([("Готово →", "bonusDone")])
    return ("Бонусные билеты\nКаждый участник получает один основной билет. "
            "Выбери задание, чтобы указать число дополнительных билетов. "
            "Ноль отключает задание, нулевой лимит отключает все бонусы."), rows


def prompt(key):
    hint = "все бонусы" if key == "cap" else "это задание"
    return f"{LABELS[key]}. Введи целое число билетов от 0. Ноль отключает {hint}."


def parse(key, text):
    if key not in LABELS or not isinstance(text, str):
        raise ValueError("Проверь задание и число билетов.")
    text = text.strip()
    if not text.isascii() or not text.isdecimal():
        raise ValueError("Введи целое число от 0.")
    return int(text)

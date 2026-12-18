"""Shared definitions for the editor, player-facing text and verification."""
import re

LABELS = {
    "account":"Привязка COINT", "groups":"Подписка Telegram",
    "hours":"Игровое время", "age":"Возраст аккаунта",
    "recent":"Активность", "clean":"Нет блокировки",
    "discord":"Привязка Discord", "comment":"Комментарий",
    "friends":"Приглашения", "repost":"Репост вручную",
    "extra":"Своё условие",
}
NUMBERS = {
    "hours":("Минимум часов в игре",100000),
    "age":("Минимальный возраст аккаунта в днях",36500),
    "recent":("За сколько последних дней игрок должен был зайти на сервер",3650),
    "friends":("Минимум приглашённых подтверждённых игроков",1000),
}
DEPENDENT = {"hours","age","recent","clean","discord","friends"}
DESCRIPTIONS = {
    "account":"Привяжи Telegram к аккаунту COINT.",
    "groups":"Подпишись на {} и сохрани подписку до проверки.",
    "hours":"Наиграй не менее {} ч.",
    "age":"Возраст аккаунта COINT — от {} дн.",
    "recent":"Хотя бы один вход на сервер за последние {} дн.",
    "clean":"На аккаунте не должно быть действующей блокировки.",
    "discord":"Привяжи Discord к аккаунту COINT.",
    "comment":"Оставь комментарий под конкурсным постом.",
    "friends":"Пригласи игроков с подтверждённым аккаунтом COINT (минимум {}).",
    "repost":"Поделись конкурсным постом и предоставь подтверждение организатору.",
    "extra":"{}",
}
FAILURES = {
    "hours":"Недостаточно часов", "age":"Новый аккаунт", "recent":"Нет недавних входов",
    "clean":"Есть блокировка", "discord":"Нет Discord", "comment":"Нет комментария",
    "friends":"Мало приглашений",
}


def current(d):
    values = dict(d.get("criteria",{}))
    if d.get("account", True):
        values["account"] = True
    if d.get("groups", [d.get("target")]):
        values["groups"] = d.get("groups", [d.get("target")])
    if d.get("extra"):
        values["extra"] = d["extra"]
    return values


def manual(d):
    return "\n".join(filter(None,[
        "Проверь подтверждение репоста." if d.get("criteria",{}).get("repost") else "",
        d.get("extra","")]))


def describe(values):
    lines = []
    for key in LABELS:
        if key in values:
            v = values[key]
            if key == "groups":
                v = ", ".join(v)
            lines.append("• "+DESCRIPTIONS[key].format(v))
    return "\n".join(lines)


def prompt(key):
    if key in NUMBERS:
        title,limit = NUMBERS[key]
        return f"{title}. Введи целое число от 1 до {limit}."
    if key == "groups":
        return "Укажи от 1 до 4 публичных @имён через пробел. Подписка нужна на каждый канал или группу."
    return "Напиши условие для игроков (до 100 символов). Организатор проверяет его вручную."


def parse_value(key,text):
    if key in NUMBERS:
        if not re.fullmatch(r"[1-9][0-9]{0,5}",text) or int(text)>NUMBERS[key][1]:
            raise ValueError("Проверь значение.")
        return int(text)
    if key == "groups":
        names = list(dict.fromkeys(text.lower().split()))
        if not 1<=len(names)<=4 or not all(re.fullmatch(r"@[a-z][a-z0-9_]{4,31}",n) for n in names):
            raise ValueError("Проверь формат @имён.")
        return names
    if not text or len(text)>100:
        raise ValueError("Укажи от 1 до 100 символов.")
    return text


def change(values,key,value):
    if value is None:
        if key=="account" and DEPENDENT.intersection(values):
            raise ValueError("Сначала отключи условия, для которых нужен аккаунт COINT.")
        values.pop(key,None)
    else:
        values[key]=value
        if key in DEPENDENT:
            values["account"]=True


def editor(values):
    buttons=[]
    for k,label in LABELS.items():
        suffix = f" · {values[k]}" if k in values and k in NUMBERS else ""
        buttons.append((("☑ " if k in values else "☐ ")+label+suffix,"rule."+k))
    rows=[buttons[i:i+2] for i in range(0,len(buttons),2)]
    rows.append([("Изменить параметры","configure"),("Готово →","apply")])
    warning = "" if "account" in values else "\nВнимание! Участвовать смогут и люди без аккаунта COINT."
    return ("Условия участия · выбрано "+str(len(values))+warning+
            "\nВсе отмеченные условия обязательны.\n\n"+describe(values)),rows


def evaluate(criteria,facts):
    for key in FAILURES:
        if key not in criteria:
            continue
        value = facts.get(key)
        if key in NUMBERS:
            if type(value) is not int or value < 0:
                return "error"
            if key == "recent":
                if value > criteria[key]:
                    return key
            elif value < criteria[key]:
                return key
        elif type(value) is not bool:
            return "error"
        elif not value:
            return key
    return "ok"

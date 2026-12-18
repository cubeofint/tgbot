"""Telegram player replies. The caller owns delivery and callback acknowledgement."""
import re

from app.contests.engine import Engine


_RUN = r"[1-9][0-9]{0,18}"
_CODE = r"[A-Za-z0-9_-]{24}"
_START = re.compile(rf"/start (co_(?:{_RUN}|ref_{_CODE}))")
_RETRY = re.compile(rf"co:retry:(co_(?:{_RUN}|ref_{_CODE}))")
_TICKET = re.compile(rf"co:ticket:({_RUN})")
_MESSAGES = {
    "closed": "Регистрация на этот розыгрыш закрыта.",
    "conflict": "Не удалось подтвердить привязку. Проверь аккаунт командой /link.",
    "excluded": "Ты не можешь участвовать в этом розыгрыше.",
    "unknown": "Розыгрыш не найден. Проверь ссылку.",
    "missing": "Билета пока нет. Открой ссылку на розыгрыш для регистрации.",
}


def _reply(chat_id, text, *buttons):
    result = {"chat_id": chat_id, "text": text}
    if buttons:
        result["reply_markup"] = {"inline_keyboard": [[b] for b in buttons]}
    return result


class PlayerRouter:
    def __init__(self, engine, account_url, bot_username):
        self.engine = engine
        self.account = {"text": "Открыть личный кабинет COINT", "url": account_url}
        self.username = bot_username.removeprefix("@")

    async def handle(self, update: dict) -> dict | None:
        callback = "callback_query" in update
        event = update.get("callback_query" if callback else "message")
        if not isinstance(event, dict):
            return None
        message = event.get("message") if callback else event
        user = event.get("from")
        if not isinstance(message, dict) or not isinstance(user, dict):
            return None
        chat = message.get("chat")
        cid = user.get("id")
        if (type(cid) is not int or cid <= 0 or user.get("is_bot")
                or not isinstance(chat, dict) or chat.get("type") != "private"
                or type(chat.get("id")) is not int or chat["id"] != cid):
            return None
        value = event.get("data" if callback else "text")
        if not isinstance(value, str):
            return None
        uid = str(cid)
        if not callback and value == "/link":
            linked = await self.engine.linked(uid)
            text = ("Telegram привязан к аккаунту COINT." if linked else
                    "Привяжи Telegram в личном кабинете COINT и снова отправь /link.")
            return _reply(cid, text, self.account)

        ticket = _TICKET.fullmatch(value) if callback else None
        if ticket:
            run = int(ticket[1])
            if run > 2**63 - 1:
                return None
            result = await self.engine.ticket(run, uid)
            retry_data = value
        else:
            match = (_RETRY if callback else _START).fullmatch(value)
            if not match:
                return None
            payload = match[1]
            code = payload[7:] if payload.startswith("co_ref_") else None
            run = await self.engine.resolve(code) if code else int(payload[3:])
            if run is None:
                if isinstance(self.engine, Engine) and self.engine.intake is not None:
                    intent = self.engine.intake.get(uid, payload)
                    if intent:
                        self.engine.intake.done(intent)
                return _reply(cid, _MESSAGES["unknown"])
            if run > 2**63 - 1:
                return None
            result = await self.engine.join(run, uid, code)
            retry_data = "co:retry:" + payload

        status = result["status"]
        retry = {"text": "Проверить ещё раз", "callback_data": retry_data}
        if status == "registered":
            text = f"Твой билет № {result['ticket']} в розыгрыше № {run}."
            if result.get("code"):
                text += (f"\n\nПригласи друзей по своей ссылке\n"
                         f"https://t.me/{self.username}?start=co_ref_{result['code']}")
            return _reply(cid, text, {"text": "Мой билет", "callback_data": f"co:ticket:{run}"})
        if status == "unlinked":
            return _reply(cid, "Привяжи Telegram к аккаунту COINT и повтори проверку.",
                          self.account, retry)
        if status == "subscribe":
            groups = "\n".join(result["groups"])
            return _reply(cid, f"Подпишись и повтори проверку.\n\n{groups}", retry)
        if status == "retry":
            if not ticket and isinstance(self.engine, Engine) and self.engine.intake is not None:
                return _reply(cid, "Заявка сохранена. Проверка временно недоступна, повторю автоматически.", retry)
            return _reply(cid, "Проверка временно недоступна. Попробуй позже.", retry)
        return _reply(cid, _MESSAGES.get(status, _MESSAGES["unknown"]))

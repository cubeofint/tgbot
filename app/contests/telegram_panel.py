"""Optional adapter for cubeofint/tgbot. Not registered or run automatically."""
import asyncio
from app.contests.panel import Panel, STALE


async def route(panel, update, resolve_role, keyboard):
    chat, user = update.effective_chat, update.effective_user
    if not chat or chat.type != "private" or not user or user.is_bot or user.id != chat.id:
        return False
    query = update.callback_query
    message = query.message if query else update.message
    if not message:
        return False
    data = query.data if query else ""
    text = "" if query else (message.text or "").strip()
    photo = message.photo[-1].file_id if not query and message.photo else None
    if query:
        if not data or not data.startswith("cp:"):
            return False
    elif text.lower() not in ("панель","/panel"):
        if text.lower() == "/cancel":
            if not panel.active(user.id):
                return False
        elif text.startswith("/") or not panel.expects_input(user.id):
            return False
        if not text and not photo:
            return False
    if query:
        try:
            await asyncio.wait_for(query.answer(), 2)
        except Exception:
            # A stale callback can still be handled by the nonce check.
            pass
    try:
        role = await asyncio.wait_for(resolve_role(user.id), 3)
    except Exception:
        await message.reply_text("Не удалось проверить доступ к панели. Попробуй позже.")
        return True
    view = await panel.dispatch_async(user.id,role,text,data,photo)
    if not view:
        return False
    if view["text"] == STALE:
        await message.reply_text(STALE + " Команда /panel.")
        return True
    markup = keyboard(view["rows"]) if view["rows"] else None
    if view.get("photo"):
        await message.reply_photo(photo=view["photo"])
    if query and not view.get("photo"):
        await message.edit_text(view["text"],reply_markup=markup,parse_mode=None)
    else:
        await message.reply_text(view["text"],reply_markup=markup,parse_mode=None)
    return True


def install(application, path, organizers=(), *, store=None, delivery=False, auto_draw=False):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
    from telegram.ext import ApplicationHandlerStop, TypeHandler
    from app.db import db
    from app.repositories import roles
    from app.services.permissions import is_bot_owner

    panel = Panel(path, store=store, delivery=delivery, auto_draw=auto_draw)
    allowed = frozenset(organizers)

    async def resolve(uid):
        if await is_bot_owner(uid):
            return "owner"
        if await roles.is_ecosystem_staff(db,uid):
            return "staff"
        return "organizer" if uid in allowed else None

    def keyboard(rows):
        return InlineKeyboardMarkup([[InlineKeyboardButton(label,callback_data=data)
                                      for label,data in row] for row in rows])

    async def handle(update, context):
        if await route(panel,update,resolve,keyboard):
            raise ApplicationHandlerStop

    application.add_handler(TypeHandler(Update,handle),group=-2)
    return panel

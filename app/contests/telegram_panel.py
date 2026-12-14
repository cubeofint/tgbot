"""Optional adapter for cubeofint/tgbot. Not registered or run automatically."""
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
        if not panel.active(user.id) or text.startswith("/") and text.lower() != "/cancel":
            return False
        if not text and not photo:
            return False
    role = await resolve_role(user.id)
    view = panel.dispatch(user.id,role,text,data,photo)
    if not view:
        return False
    if query:
        await query.answer()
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


def install(application, path, organizers=()):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
    from telegram.ext import ApplicationHandlerStop, TypeHandler
    from app.db import db
    from app.repositories import roles
    from app.services.permissions import is_bot_owner

    panel = Panel(path)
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

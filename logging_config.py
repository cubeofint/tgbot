"""Central logging setup: console (brief) + file (app events only)."""
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from telegram import Update

from config import settings
from message_cache import message_cache

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

# PTB / HTTP — almost never useful in bot.log
_QUIET_LOGGER_PREFIXES = (
    "telegram",
    "httpx",
    "httpcore",
    "http11",
    "apscheduler",
    "asyncio",
)

# Our modules — respect LOG_FILE_LEVEL
_APP_LOGGERS = (
    "__main__",
    "database",
    "captcha",
    "group_moderation",
    "mod_log",
    "moderation",
    "user_format",
    "logging_config",
    "bot.updates",
    "app",
    "app.db",
    "app.db.connection",
    "app.db.migrate",
    "app.handlers",
    "app.services",
    "app.repositories",
    "app.api",
    "app.services.minecraft_monitor",
)


class RedactSecretsFilter(logging.Filter):
    """Remove bot token from log records (e.g. httpx URLs)."""

    def __init__(self, secret: str) -> None:
        super().__init__()
        self._secret = secret or ""

    def _redact(self, value: Any) -> Any:
        if not self._secret or not isinstance(value, str):
            return value
        return value.replace(self._secret, "***BOT_TOKEN***")

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self._redact(record.msg)
        if record.args:
            record.args = tuple(
                self._redact(arg) if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def _resolve_level(name: str, default: int) -> int:
    return getattr(logging, name.upper(), default)


def _silence_noisy_loggers() -> None:
    for prefix in _QUIET_LOGGER_PREFIXES:
        logging.getLogger(prefix).setLevel(logging.WARNING)


def _configure_app_loggers(level: int) -> None:
    for name in _APP_LOGGERS:
        logging.getLogger(name).setLevel(level)


def setup_logging() -> None:
    """Console: LOG_LEVEL. File: LOG_FILE_LEVEL for app code only; PTB/HTTP stay quiet."""
    console_level = _resolve_level(settings.LOG_LEVEL, logging.INFO)
    file_level = _resolve_level(settings.LOG_FILE_LEVEL, logging.INFO)

    root = logging.getLogger()
    root.setLevel(min(console_level, file_level))

    if root.handlers:
        return

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)
    secret_filter = RedactSecretsFilter(settings.BOT_TOKEN)

    if settings.LOG_TO_CONSOLE:
        console = logging.StreamHandler(sys.stdout)
        console.setFormatter(formatter)
        console.setLevel(console_level)
        console.addFilter(secret_filter)
        root.addHandler(console)

    log_path = Path(settings.LOG_FILE)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=settings.LOG_MAX_BYTES,
        backupCount=settings.LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(file_level)
    file_handler.addFilter(secret_filter)
    root.addHandler(file_handler)

    if settings.ERROR_LOGGING:
        error_path = Path(settings.LOG_ERROR_FILE)
        error_path.parent.mkdir(parents=True, exist_ok=True)
        error_handler = RotatingFileHandler(
            error_path,
            maxBytes=settings.LOG_MAX_BYTES,
            backupCount=settings.LOG_BACKUP_COUNT,
            encoding="utf-8",
        )
        error_handler.setFormatter(formatter)
        error_handler.setLevel(logging.ERROR)
        error_handler.addFilter(secret_filter)
        root.addHandler(error_handler)

    _silence_noisy_loggers()
    _configure_app_loggers(file_level)

    if settings.LOG_HTTP:
        logging.getLogger("httpx").setLevel(logging.DEBUG)
        logging.getLogger("httpcore").setLevel(logging.DEBUG)

    updates_level = logging.DEBUG if settings.LOG_INCOMING_UPDATES else logging.WARNING
    logging.getLogger("bot.updates").setLevel(updates_level)

    logging.getLogger(__name__).info(
        "Logging initialized (console=%s, file=%s → %s, incoming_updates=%s)",
        settings.LOG_LEVEL,
        settings.LOG_FILE_LEVEL,
        log_path.resolve(),
        settings.LOG_INCOMING_UPDATES,
    )


def describe_update(update: Update) -> str:
    """Human-readable one-line summary for debug logs."""
    parts = [f"update_id={update.update_id}"]

    user = update.effective_user
    if user:
        parts.append(f"user_id={user.id}")
        if user.username:
            parts.append(f"username=@{user.username}")

    chat = update.effective_chat
    if chat:
        parts.append(f"chat_id={chat.id}")
        parts.append(f"chat_type={chat.type}")
        if update.message and update.message.message_thread_id:
            parts.append(f"topic={update.message.message_thread_id}")

    if update.message:
        msg = update.message
        parts.append(f"msg_id={msg.message_id}")
        if msg.text:
            parts.append(f"text={msg.text!r}")
        elif msg.caption:
            parts.append(f"caption={msg.caption!r}")
        if msg.reply_to_message and msg.reply_to_message.from_user:
            parts.append(f"reply_to={msg.reply_to_message.from_user.id}")
        elif msg.api_kwargs and msg.api_kwargs.get("reply_to_message_id"):
            parts.append(f"reply_to_msg_id={msg.api_kwargs['reply_to_message_id']}")
    elif update.callback_query:
        parts.append(f"callback={update.callback_query.data!r}")

    return " | ".join(parts)


async def log_incoming_update(update: object, context: Any) -> None:
    """Cache message authors; optionally log Telegram updates (not internal ticks)."""
    if not isinstance(update, Update):
        return

    if update.message:
        message_cache.remember(update.message)

    if settings.LOG_INCOMING_UPDATES:
        logging.getLogger("bot.updates").debug(
            "Incoming update: %s", describe_update(update)
        )

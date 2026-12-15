"""Main entrypoint — thin Application bootstrap."""
from __future__ import annotations

import logging

from telegram import Update
from telegram.ext import Application

from app.handlers.registration import post_init, post_shutdown, post_stop, register_handlers
from config import settings
from logging_config import setup_logging

setup_logging()

logger = logging.getLogger(__name__)


def main() -> None:
    application = (
        Application.builder()
        .token(settings.BOT_TOKEN)
        .connection_pool_size(8)
        .get_updates_connection_pool_size(8)
        .post_init(post_init)
        .post_stop(post_stop)
        .post_shutdown(post_shutdown)
        .build()
    )

    register_handlers(application)
    logger.info("Starting bot polling (ecosystem moderation mode)...")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

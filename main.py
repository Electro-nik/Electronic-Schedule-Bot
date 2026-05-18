"""Entry point for Electronic Schedule Bot."""

from __future__ import annotations

import logging

from telegram.ext import Application

from config import BOT_TOKEN
from database import init_db
from handlers import error_handler, register_handlers


def setup_logging() -> None:
    """Configure application logging."""
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO,
    )


def validate_config() -> None:
    """Validate minimal required configuration."""
    if not BOT_TOKEN or BOT_TOKEN == "PASTE_YOUR_BOT_TOKEN_HERE":
        raise ValueError(
            "BOT_TOKEN не задано. Вкажіть токен у змінній середовища BOT_TOKEN."
        )


def main() -> None:
    """Run bot in polling mode."""
    setup_logging()
    validate_config()
    init_db()

    application = Application.builder().token(BOT_TOKEN).build()
    register_handlers(application)
    application.add_error_handler(error_handler)

    logging.info("Electronic Schedule Bot started.")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

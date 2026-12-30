"""Create the Matador bot without Discord dependencies."""

from __future__ import annotations

import logging

from matador import Bot

from .commands import register_all_commands
from .config import Settings

log = logging.getLogger("bixie_matator")


def create_bot(settings: Settings) -> Bot:
    """Build the Matador client and register this project's commands."""

    bot = Bot(
        settings.token,
        app=settings.app_id,
        test_server=settings.test_server_id,
        retries=3,
    )

    register_all_commands(bot)

    @bot.on("READY")
    async def on_ready(_event):
        log.info("Matator Gateway is ready.")

    return bot

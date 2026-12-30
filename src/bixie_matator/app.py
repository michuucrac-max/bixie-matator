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
        cached_servers = getattr(getattr(bot, "cache", None), "servers", {})
        cached_servers = cached_servers if isinstance(cached_servers, dict) else {}
        configured_server = str(settings.test_server_id or "").strip()
        loaded_ids = {
            str(server_id)
            for server_id in cached_servers.keys()
        }
        loaded_ids.update(
            str(server.get("id"))
            for server in cached_servers.values()
            if isinstance(server, dict) and server.get("id") is not None
        )
        test_server_loaded = (
            not configured_server or configured_server in loaded_ids
        )
        log.info(
            "Matator Gateway is ready; %d server(s) in cache; configured test server loaded: %s.",
            len(cached_servers),
            test_server_loaded,
        )
        if configured_server and not test_server_loaded:
            log.warning(
                "The configured MATADOR_TEST_SERVER_ID is not present in the READY cache. "
                "Commands can respond, but /import cannot safely reconcile existing roles and channels."
            )

    @bot.on("SERVER_UPDATE")
    async def on_server_update(event):
        if not isinstance(event, dict):
            return
        configured_server = str(settings.test_server_id or "").strip()
        if configured_server and str(event.get("id") or "") == configured_server:
            log.info(
                "Matador supplied SERVER_UPDATE for the configured test server; "
                "its role and channel cache is now available."
            )

    return bot

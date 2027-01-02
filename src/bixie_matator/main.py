"""Standalone process entry point for Bixie Matator and its optional web dashboard."""

from __future__ import annotations

import asyncio
import logging
import sys

from aiohttp import web
from dotenv import load_dotenv
from matador import ApiError

from .app import create_bot
from .config import Settings


async def _run_process(bot, settings: Settings) -> None:
    try:
        if not settings.dashboard_enabled:
            await bot.start()
            return

        from .web_dashboard import create_dashboard_app

        app = create_dashboard_app(bot, settings)
        runner = web.AppRunner(app, access_log=logging.getLogger("aiohttp.access"))
        await runner.setup()
        try:
            site = web.TCPSite(runner, settings.dashboard_host, settings.dashboard_port)
            await site.start()
            logging.getLogger("bixie_matator.web_dashboard").info(
                "Bixie Matator web dashboard listening on %s:%s",
                settings.dashboard_host,
                settings.dashboard_port,
            )
            await bot.start()
        finally:
            await runner.cleanup()
    finally:
        plugin_manager = getattr(bot, "plugin_manager", None)
        if plugin_manager is not None:
            await plugin_manager.close()


def run() -> None:
    load_dotenv()

    try:
        settings = Settings.from_env()
    except ValueError as error:
        print(f"Matator configuration error: {error}", file=sys.stderr)
        raise SystemExit(2) from error

    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    bot = create_bot(settings)
    logger = logging.getLogger("bixie_matator")
    logger.info("Starting the independent Bixie Matator process.")
    if settings.dashboard_enabled:
        logger.info("The authenticated web dashboard is enabled.")

    try:
        asyncio.run(_run_process(bot, settings))
    except KeyboardInterrupt:
        pass
    except ApiError as error:
        logger.error(
            "Matador API rejected a request (HTTP %s, code %s): %s",
            error.status,
            error.code,
            error.message,
        )
        raise SystemExit(1) from error


if __name__ == "__main__":
    run()

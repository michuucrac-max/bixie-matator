"""Standalone process entry point for Bixie Matator."""

from __future__ import annotations

import logging
import sys

from dotenv import load_dotenv
from matador import ApiError

from .app import create_bot
from .config import Settings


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
    logging.getLogger("bixie_matator").info(
        "Starting the independent Bixie Matator process."
    )

    try:
        bot.run()
    except ApiError as error:
        logging.getLogger("bixie_matator").error(
            "Matador API rejected a request (HTTP %s, code %s): %s",
            error.status,
            error.code,
            error.message,
        )
        raise SystemExit(1) from error


if __name__ == "__main__":
    run()

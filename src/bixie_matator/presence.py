"""Rotating custom profile statuses for the Matator bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any

from matador import ApiError

log = logging.getLogger("bixie_matator.presence")

DEFAULT_ROTATING_STATUSES = (
    "keeping your community cosy ✨",
    "try /help to see what I can do",
    "watching over the server 🐾",
    "making Matator a little brighter 💜",
    "powered by Bixie",
)


async def rotate_statuses(
    bot: Any,
    statuses: Sequence[str],
    interval_seconds: int = 60,
) -> None:
    """Rotate the bot's custom profile status without changing online presence."""
    values = tuple(str(item).strip()[:100] for item in statuses if str(item).strip())
    if not values:
        log.info("Matator custom status rotation is disabled.")
        return

    interval = max(15, min(3600, int(interval_seconds)))
    index = 0
    while True:
        status = values[index]
        try:
            await bot.account.edit_me(status=status)
            log.info(
                "Updated Matator custom status (%d/%d).",
                index + 1,
                len(values),
            )
        except asyncio.CancelledError:
            raise
        except ApiError as error:
            log.warning(
                "Matator rejected a custom status update (HTTP %s, code %s).",
                error.status,
                error.code,
            )
        except Exception:
            log.exception("Could not update the Matator custom status.")

        index = (index + 1) % len(values)
        await asyncio.sleep(interval)

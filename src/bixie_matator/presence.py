"""Rotating custom profile statuses for the Matator bot."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from time import monotonic
from typing import Any

from matador import ApiError

log = logging.getLogger("bixie_matator.presence")

_PROCESS_STARTED_AT = monotonic()

# Matator exposes one custom profile-status string. These mirror Bixie's
# rotating Discord copy, without pretending Matator supports Discord activity types.
DEFAULT_ROTATING_STATUSES = (
    "{servers} servidores · {members} miembros",
    "Explorando el océano de Bixie 🌊",
    "Las ideas de la comunidad · /help",
    "Las nuevas aventuras de la comunidad",
    "Compitiendo por una comunidad más bonita",
    "🌊 Nadando entre {members} personitas",
    "Creando nuevas aventuras",
    "Escuchando a quienes hacen crecer Bixie",
    "💜 Siempre cerca de tu comunidad",
    "Bixie está activa hace {uptime} min",
    "Acompañando a la comunidad en directo",
)
LEGACY_DEFAULT_ROTATING_STATUSES = (
    "keeping your community cosy ✨",
    "try /help to see what I can do",
    "watching over the server 🐾",
    "making Matator a little brighter 💜",
    "powered by Bixie",
)

DEFAULT_STATUS_INTERVAL_SECONDS = 30


def _cache_counts(bot: Any) -> tuple[int, str]:
    cache = getattr(bot, "cache", None)
    servers = getattr(cache, "servers", None)
    if not isinstance(servers, Mapping):
        return 0, "sin datos"

    member_ids: set[str] = set()
    complete = True
    for server in servers.values():
        if not isinstance(server, Mapping) or not isinstance(server.get("members"), list):
            complete = False
            continue
        for member in server["members"]:
            if not isinstance(member, Mapping):
                continue
            user = member.get("user")
            user_id = user.get("id") if isinstance(user, Mapping) else member.get("user_id")
            if user_id is not None:
                member_ids.add(str(user_id))

    return len(servers), str(len(member_ids)) if complete else "sin datos"


def render_status(template: str, bot: Any, *, now: float | None = None) -> str:
    """Resolve the placeholders shared with Bixie's Discord status rotation."""
    servers, members = _cache_counts(bot)
    elapsed = max(0.0, (monotonic() if now is None else now) - _PROCESS_STARTED_AT)
    values = {
        "servers": str(servers),
        "members": members,
        "uptime": str(int(elapsed // 60)),
    }
    rendered = str(template)
    for key, value in values.items():
        rendered = rendered.replace("{" + key + "}", value)
    return rendered.strip()[:100]


async def rotate_statuses(
    bot: Any,
    statuses: Sequence[str],
    interval_seconds: int = DEFAULT_STATUS_INTERVAL_SECONDS,
) -> None:
    """Rotate the bot's custom Matator profile status without changing online presence."""
    values = tuple(str(item).strip() for item in statuses if str(item).strip())
    if not values:
        log.info("Matator custom status rotation is disabled.")
        return

    interval = max(15, min(3600, int(interval_seconds)))
    index = 0
    while True:
        status = render_status(values[index], bot)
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

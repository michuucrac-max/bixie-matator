"""Create the Matador bot without Discord dependencies."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version as package_version

from matador import Bot

from .commands import register_all_commands
from bixiepl import PluginManager
from .commands.bridge import install_bridge_runtime
from .config import Settings
from .presence import rotate_statuses
from .profile_branding import apply_profile_banner

log = logging.getLogger("bixie_matator")


def _installed_matador_sdk_version() -> str:
    """Return the installed community SDK version for startup diagnostics."""

    try:
        return package_version("matador-chat")
    except PackageNotFoundError:
        return "not installed"


def _cached_server_diagnostics(bot) -> list[str]:
    """Describe cached server IDs and resource counts without exposing private data."""

    cache = getattr(bot, "cache", None)
    servers = getattr(cache, "servers", None) if cache is not None else None
    if not isinstance(servers, Mapping):
        return [f"cache unavailable ({type(servers).__name__})"]

    details = []
    for cache_id, server in servers.items():
        if not isinstance(server, Mapping):
            details.append(f"{cache_id} (invalid {type(server).__name__})")
            continue
        server_id = str(server.get("id") or cache_id)
        roles = server.get("roles")
        channels = server.get("channels")
        role_count = len(roles) if isinstance(roles, list) else "missing"
        channel_count = len(channels) if isinstance(channels, list) else "missing"
        details.append(
            f"{server_id} (roles={role_count}, channels={channel_count})"
        )
    return details or ["none"]


def _event_server_summary(event) -> str:
    """Summarise server objects included in a Gateway event."""

    if not isinstance(event, Mapping):
        return "event payload unavailable"
    servers = event.get("servers")
    if isinstance(servers, list):
        ids = [
            str(server.get("id"))
            for server in servers
            if isinstance(server, Mapping) and server.get("id") is not None
        ]
        return ", ".join(ids[:25]) or "none"
    server_id = event.get("id")
    if server_id is not None:
        roles = event.get("roles")
        channels = event.get("channels")
        return (
            f"{server_id} (roles={len(roles) if isinstance(roles, list) else 'missing'}, "
            f"channels={len(channels) if isinstance(channels, list) else 'missing'})"
        )
    return "no server IDs in event"


def create_bot(settings: Settings) -> Bot:
    """Build the Matador client and register this project's commands."""

    bot = Bot(
        settings.token,
        app=settings.app_id,
        test_server=settings.test_server_id,
        retries=3,
    )

    cache = getattr(bot, "cache", None)
    cache_supported = cache is not None and hasattr(cache, "servers")
    log.info(
        "Using matador-chat %s; Gateway cache support: %s.",
        _installed_matador_sdk_version(),
        cache_supported,
    )
    if not cache_supported:
        log.warning(
            "The installed matador-chat SDK does not expose Gateway cache support. "
            "The /import command requires matador-chat>=0.5.0,<0.6.0; refresh Matator's "
            "isolated dependencies and restart the process."
        )

    register_all_commands(bot)

    plugin_manager = PluginManager(bot)
    plugin_manager.register_management_commands()
    setattr(bot, "plugin_manager", plugin_manager)
    try:
        loaded_plugins = plugin_manager.load_enabled()
        log.info("BixiePL is ready; %d plugin(s) loaded.", len(loaded_plugins))
    except Exception:
        # A malformed plugin or plugin-state file must not prevent Matator core from starting.
        log.exception("BixiePL could not load its saved plugins; Matator core will continue.")
    install_bridge_runtime(bot)

    # Matador sends command and component actions through INTERACTION. The
    # SDK routes these to @bot.command/@bot.menu/@bot.button/@bot.form handlers.
    # Log only the route metadata, never answers, tokens or form values.
    @bot.on("INTERACTION")
    async def log_interaction_route(event):
        if not isinstance(event, Mapping):
            return
        raw_kind = str(event.get("kind") or "command").strip().casefold()
        route_kind = raw_kind if raw_kind in {"button", "menu", "form", "suggest"} else "command"
        name = str(event.get("name") or "")
        route_name = name.partition(":")[0]
        finder = getattr(bot, "_find_handler", None)
        registered = bool(finder(route_kind, name)) if callable(finder) else None
        log.info(
            "Matator interaction received: kind=%s route=%s registered=%s",
            route_kind,
            route_name[:80] or "(empty)",
            registered if registered is not None else "unknown",
        )
        if registered is False:
            log.warning(
                "Matator interaction has no registered Bixie handler: kind=%s route=%s registered=False",
                route_kind,
                route_name[:80] or "(empty)",
            )

    status_rotation_task: asyncio.Task | None = None
    profile_banner_applied = False

    @bot.on("READY")
    async def on_ready(event):
        nonlocal status_rotation_task, profile_banner_applied
        cached_servers = getattr(getattr(bot, "cache", None), "servers", {})
        cached_servers = cached_servers if isinstance(cached_servers, Mapping) else {}
        configured_server = str(settings.test_server_id or "").strip()
        loaded_ids = {
            str(server_id)
            for server_id in cached_servers.keys()
        }
        loaded_ids.update(
            str(server.get("id"))
            for server in cached_servers.values()
            if isinstance(server, Mapping) and server.get("id") is not None
        )
        test_server_loaded = (
            not configured_server or configured_server in loaded_ids
        )
        log.info(
            "Matator Gateway is ready; %d server(s) in cache; configured test server ID: %s; loaded: %s; READY payload server IDs: %s; cache details: %s.",
            len(cached_servers),
            configured_server or "not set",
            test_server_loaded,
            _event_server_summary(event),
            "; ".join(_cached_server_diagnostics(bot)),
        )
        if configured_server and not test_server_loaded:
            log.warning(
                "The configured MATADOR_TEST_SERVER_ID (%s) is not present in the READY cache. "
                "Commands can respond only where installed, but /import needs the destination server's "
                "roles and channels in this Gateway cache.",
                configured_server,
            )

        if settings.profile_banner_url and not profile_banner_applied:
            try:
                await apply_profile_banner(bot, settings.profile_banner_url)
                profile_banner_applied = True
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception(
                    "Could not apply the existing Bixie global profile banner to Matator. "
                    "The current banner was left unchanged."
                )
        elif not settings.profile_banner_url:
            log.warning(
                "BIXIE_MATATOR_PROFILE_BANNER_URL was not supplied; global profile banner sync was skipped. "
                "Start/reload Matator through Bixie's Matator control so Discord can refresh the saved image URL."
            )
        if not cached_servers:
            log.warning(
                "The READY event left Matator's server cache empty. Check whether the Matator bot "
                "application is a member of the intended destination server and whether the Gateway "
                "is delivering server snapshots."
            )

        if settings.rotating_statuses and (
            status_rotation_task is None or status_rotation_task.done()
        ):
            log.info(
                "Starting rotating Matator custom statuses: %d message(s), every %d seconds.",
                len(settings.rotating_statuses),
                settings.status_rotation_interval,
            )
            status_rotation_task = asyncio.create_task(
                rotate_statuses(
                    bot,
                    settings.rotating_statuses,
                    settings.status_rotation_interval,
                ),
                name="bixie-matator-status-rotation",
            )
        elif not settings.rotating_statuses:
            log.info("Matator rotating custom statuses are disabled.")

    @bot.on("SERVER_CREATE")
    async def on_server_create(event):
        if not isinstance(event, Mapping):
            return
        log.info(
            "Matator Gateway SERVER_CREATE received: %s; current cache: %s.",
            _event_server_summary(event),
            "; ".join(_cached_server_diagnostics(bot)),
        )

    @bot.on("SERVER_UPDATE")
    async def on_server_update(event):
        if not isinstance(event, Mapping):
            return
        log.info(
            "Matator Gateway SERVER_UPDATE received: %s; current cache: %s.",
            _event_server_summary(event),
            "; ".join(_cached_server_diagnostics(bot)),
        )

    return bot

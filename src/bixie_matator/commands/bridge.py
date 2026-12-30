"""Matator-native side of Bixie Relay.

The Matator process owns this configuration and Gateway listener. It talks to
the Discord process only through the authenticated localhost relay bridge.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

import aiohttp
from matador import Bot

from .roles import ADMIN_PERMISSION, extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.bridge")

MANAGE_SERVER_PERMISSION = 1 << 1
_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,100}$")
_STATE_LOCK = threading.RLock()
_POLLER_TASKS: dict[str, asyncio.Task] = {}


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "bridge.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read Bixie Relay configuration.")
        raise RuntimeError("The saved Relay configuration could not be read.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("The saved Relay configuration has an unsupported format.")
    if not isinstance(state.get("servers"), dict):
        raise RuntimeError("The saved Relay server map is invalid.")
    return state


def _write_state_unlocked(state: Mapping[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _read_state() -> dict[str, Any]:
    with _STATE_LOCK:
        return _read_state_unlocked()


def _change_server(server_id: str, config: dict[str, Any] | None) -> None:
    with _STATE_LOCK:
        state = _read_state_unlocked()
        if config is None:
            state["servers"].pop(server_id, None)
        else:
            state["servers"][server_id] = dict(config)
        _write_state_unlocked(state)


def _clean_id(value: Any, label: str) -> str:
    result = str(value or "").strip()
    if not _ID_PATTERN.fullmatch(result):
        raise ValueError(label + " is not a valid ID.")
    return result


def _channel_option_details(value: Any) -> tuple[str, str | None, str | None]:
    """Normalise Matator's channel option across ID, object and named-value payloads."""
    selected = value
    selected_server_id = None
    selected_name = None

    if isinstance(value, Mapping):
        selected_server_id = value.get("server_id") or value.get("guild_id")
        selected_name = value.get("name") or value.get("channel_name") or value.get("label")
        nested_server = value.get("server")
        if not selected_server_id and isinstance(nested_server, Mapping):
            selected_server_id = nested_server.get("id")
        for key in ("id", "channel_id", "value"):
            candidate = value.get(key)
            if candidate is not None and not isinstance(candidate, (Mapping, list, tuple)):
                selected = candidate
                break
        else:
            nested_channel = value.get("channel")
            if isinstance(nested_channel, Mapping):
                nested_id, nested_server, nested_name = _channel_option_details(nested_channel)
                return nested_id, str(selected_server_id or nested_server or "") or None, str(selected_name or nested_name or "") or None

    elif hasattr(value, "id"):
        selected = getattr(value, "id", None)
        selected_server_id = getattr(value, "server_id", None)
        selected_name = getattr(value, "name", None)

    raw = str(selected or "").strip()
    # Some channel pickers display and return "#channel-name" rather than the ID.
    name_hint = str(selected_name or "").strip()
    if raw.startswith("#"):
        name_hint = name_hint or raw[1:]
    return raw, str(selected_server_id or "").strip() or None, name_hint or None


def _resolve_setup_channel_id(
    selected_channel: Any,
    interaction_channel_id: Any,
    server_id: str,
    cache: Any,
) -> str:
    """Use the explicit channel selection, or the command's current channel when omitted."""
    value = selected_channel if selected_channel is not None else interaction_channel_id
    if value is None:
        raise ValueError("Run /bridge setup inside the Matator text channel you want to connect, or select a channel.")
    return _resolve_selected_channel_id(value, server_id, cache)


def _get_field(value: Any, key: str, default: Any = None) -> Any:
    """Read a field from either Matator's mapping payloads or SDK model objects."""
    if isinstance(value, Mapping):
        return value.get(key, default)
    try:
        return getattr(value, key)
    except (AttributeError, TypeError):
        return default


def _channel_records(value: Any) -> list[Any]:
    """Normalise channel collections returned as lists, tuples or ID-keyed mappings."""
    if isinstance(value, Mapping):
        return list(value.values())
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _resolve_selected_channel_id(value: Any, server_id: str, cache: Any) -> str:
    """Resolve a Matator channel selection and verify its ownership using the local server cache."""
    channel_reference, selected_server_id, selected_name = _channel_option_details(value)
    if selected_server_id and selected_server_id != str(server_id):
        raise ValueError("The selected Matator channel belongs to a different server.")

    if not channel_reference and not selected_name:
        raise ValueError("Select a Matator text channel from this server.")

    channel_id = None
    try:
        channel_id = _clean_id(channel_reference, "Matator channel ID") if channel_reference else None
    except ValueError:
        # A visible channel name is not an ID; resolve it only within the active server.
        selected_name = selected_name or channel_reference.lstrip("#").strip()

    server = None
    server_lookup = getattr(cache, "server", None) if cache is not None else None
    if callable(server_lookup):
        try:
            server = server_lookup(str(server_id))
        except (KeyError, LookupError, TypeError, ValueError):
            server = None
    if server is None:
        servers = getattr(cache, "servers", None) if cache is not None else None
        if isinstance(servers, Mapping):
            server = servers.get(str(server_id))
    if server is None:
        raise ValueError("Matator has not loaded this server into its channel cache yet. Try again after the server finishes loading.")

    channels = _channel_records(_get_field(server, "channels"))
    if not channels:
        raise ValueError("Matator's channel list is unavailable for this server.")

    server_object_id = str(_get_field(server, "id") or server_id)
    channel = None
    resolution = "id"

    def channel_id_of(item: Any) -> str:
        return str(_get_field(item, "id") or _get_field(item, "channel_id") or "")

    def channel_name_of(item: Any) -> str:
        return str(_get_field(item, "name") or "").strip()

    if channel_id:
        channel = next((item for item in channels if channel_id_of(item) == channel_id), None)

        # A global SDK lookup is accepted only when it explicitly confirms ownership.
        if channel is None and cache is not None:
            global_lookup = getattr(cache, "channel", None)
            if callable(global_lookup):
                try:
                    candidate = global_lookup(channel_id)
                except (KeyError, LookupError, TypeError, ValueError):
                    candidate = None
                if candidate is not None:
                    owner_id = (
                        _get_field(candidate, "server_id")
                        or _get_field(candidate, "guild_id")
                    )
                    nested_server = _get_field(candidate, "server")
                    if not owner_id and nested_server is not None:
                        owner_id = _get_field(nested_server, "id")
                    if str(owner_id or "") == str(server_id):
                        channel = candidate

    if channel is None and not selected_name and channel_reference:
        selected_name = channel_reference.lstrip("#").strip()

    if channel is None and selected_name:
        matches = [
            item for item in channels
            if channel_name_of(item).casefold() == selected_name.strip().lstrip("#").casefold()
        ]
        if len(matches) == 1:
            channel = matches[0]
            resolution = "name"
        elif len(matches) > 1:
            raise ValueError("That Matator channel name is ambiguous. Select the channel from the picker again.")

    if channel is None:
        servers = getattr(cache, "servers", None) if cache is not None else None
        other_server_id = None
        if isinstance(servers, Mapping) and channel_id:
            for cached_id, cached_server in servers.items():
                if str(cached_id) == str(server_id):
                    continue
                other_channels = _channel_records(_get_field(cached_server, "channels"))
                if any(channel_id_of(item) == channel_id for item in other_channels):
                    other_server_id = str(_get_field(cached_server, "id") or cached_id)
                    break

        if other_server_id:
            raise ValueError("The selected Matator channel belongs to a different server.")

        cached_channel_summary = [
            {
                "id": channel_id_of(item),
                "name": channel_name_of(item)[:80],
                "kind": str(_get_field(item, "kind") or _get_field(item, "type") or ""),
                "server_id": str(_get_field(item, "server_id") or _get_field(item, "guild_id") or ""),
            }
            for item in channels[:30]
        ]
        cached_servers = getattr(cache, "servers", None) if cache is not None else None
        cached_server_ids = list(cached_servers.keys())[:20] if isinstance(cached_servers, Mapping) else []
        log.warning(
            "Matator Relay could not resolve a selected channel in the active server cache "
            "(server_id=%s, selected_value=%s, selected_name=%s, server_object_id=%s, "
            "server_object_type=%s, cached_channels=%s, cached_channel_summary=%s, cached_server_ids=%s).",
            server_id,
            channel_reference[:100],
            (selected_name or "")[:100],
            server_object_id,
            type(server).__name__,
            len(channels),
            cached_channel_summary,
            cached_server_ids,
        )
        raise ValueError("Matator could not match the selected channel against this server's refreshed channel list. Reopen /bridge and select it again.")

    channel_server_id = (
        _get_field(channel, "server_id")
        or _get_field(channel, "guild_id")
        or server_object_id
    )
    nested_server = _get_field(channel, "server")
    if not _get_field(channel, "server_id") and not _get_field(channel, "guild_id") and nested_server is not None:
        channel_server_id = _get_field(nested_server, "id") or channel_server_id
    if str(channel_server_id) != str(server_id):
        raise ValueError("The selected Matator channel belongs to a different server.")

    resolved_id = _clean_id(channel_id_of(channel) or channel_id or "", "Matator channel ID")
    raw_kind = _get_field(channel, "kind") or _get_field(channel, "type") or ""
    channel_kind = str(getattr(raw_kind, "value", raw_kind)).strip().lower()
    if channel_kind in {"voice", "stage", "category", "forum", "media"}:
        raise ValueError("Choose a text channel that can receive messages.")

    log.info(
        "Resolved Matator Relay channel for server %s as channel %s using %s lookup.",
        server_id,
        resolved_id,
        resolution,
    )
    return resolved_id

def _validate_discord_invite(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw or len(raw) > 500:
        raise ValueError("Enter a valid Discord invite link.")
    parsed = urlparse(raw)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"discord.gg", "discord.com", "www.discord.com", "discordapp.com", "www.discordapp.com"}
        or parsed.username
        or parsed.password
        or parsed.port
    ):
        raise ValueError("Use an HTTPS Discord invite link from discord.gg or discord.com.")
    return raw


def _relay_settings() -> tuple[str, str]:
    base_url = os.environ.get("BIXIE_MATATOR_RELAY_URL", "").strip().rstrip("/")
    token = os.environ.get("BIXIE_MATATOR_RELAY_TOKEN", "").strip()
    if not base_url or not token:
        raise RuntimeError("Bixie Relay's authenticated local bridge is unavailable. Restart Matator from Bixie.")
    parsed = urlparse(base_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("Bixie Relay's local bridge address is not trusted.")
    return base_url, token


async def _relay_request(method: str, route: str, *, params=None, payload=None) -> dict[str, Any]:
    base_url, token = _relay_settings()
    timeout = aiohttp.ClientTimeout(total=12)
    headers = {"Authorization": "Bearer " + token}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        async with session.request(
            method,
            base_url + route,
            params=params,
            json=payload,
        ) as response:
            try:
                result = await response.json(content_type=None)
            except (aiohttp.ContentTypeError, json.JSONDecodeError):
                result = {}
            if response.status < 200 or response.status >= 300:
                detail = str(result.get("error") or "The Discord side rejected the Relay request.")
                raise RuntimeError(detail[:300])
            return result if isinstance(result, dict) else {}


def _authorise(interaction) -> str | None:
    data = interaction.data if isinstance(interaction.data, Mapping) else {}
    server_id = extract_server_id(data)
    if not server_id:
        return None
    permissions = extract_permission_mask(data)
    if permissions is None or not (permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION)):
        return None
    return server_id


def _config_for_server(server_id: str) -> dict[str, Any] | None:
    state = _read_state()
    config = state["servers"].get(str(server_id))
    return dict(config) if isinstance(config, dict) else None


async def _register_server_config(config: Mapping[str, Any]) -> dict[str, Any]:
    return await _relay_request(
        "POST",
        "/matator/config",
        payload={
            "matator_server_id": str(config["matator_server_id"]),
            "matator_channel_id": str(config["matator_channel_id"]),
            "discord_server_id": str(config["discord_server_id"]),
            "discord_invite_url": str(config["discord_invite_url"]),
        },
    )


async def _ensure_poller(bot: Bot, server_id: str) -> None:
    current = _POLLER_TASKS.get(server_id)
    if current and not current.done():
        return
    config = _config_for_server(server_id)
    if not config:
        return
    task = asyncio.create_task(_poll_discord_outbox(bot, server_id))
    _POLLER_TASKS[server_id] = task

    def clear_finished(done: asyncio.Task, key=server_id) -> None:
        if _POLLER_TASKS.get(key) is done:
            _POLLER_TASKS.pop(key, None)
        if not done.cancelled():
            error = done.exception()
            if error:
                log.warning("Relay outbox task for Matator server %s stopped: %s", key, error)

    task.add_done_callback(clear_finished)


async def _stop_poller(server_id: str) -> None:
    task = _POLLER_TASKS.pop(server_id, None)
    if task and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def _safe_message_text(value: Any) -> str:
    return (
        str(value or "")
        .replace("@everyone", "@\u200beveryone")
        .replace("@here", "@\u200bhere")
        .replace("<@", "<@\u200b")
        .strip()[:1800]
    )


async def _poll_discord_outbox(bot: Bot, server_id: str) -> None:
    while True:
        config = _config_for_server(server_id)
        if not config:
            return
        try:
            result = await _relay_request(
                "GET",
                "/outbox",
                params={"server_id": server_id},
            )
            messages = result.get("messages", [])
            for item in messages if isinstance(messages, list) else []:
                if not isinstance(item, Mapping):
                    continue
                message_id = str(item.get("id") or "")
                channel_id = str(item.get("channel_id") or "")
                if not message_id:
                    continue
                if channel_id != str(config["matator_channel_id"]):
                    await _relay_request("POST", "/ack", payload={"id": message_id})
                    continue
                content = _safe_message_text(item.get("content"))
                if not content:
                    await _relay_request("POST", "/ack", payload={"id": message_id})
                    continue
                username = str(item.get("username") or "Unknown user").replace("\n", " ")[:80]
                platform = str(item.get("platform") or "Discord")[:20]
                formatted = "[" + platform + "] " + username + ":\n" + content
                try:
                    await bot.messages.send(channel_id, formatted)
                except Exception:
                    log.exception("Could not deliver a queued Discord message to Matator server %s.", server_id)
                    break
                await _relay_request("POST", "/ack", payload={"id": message_id})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            log.warning("Relay polling for Matator server %s failed: %s", server_id, error)
        await asyncio.sleep(1.5)


async def _on_matator_message(bot: Bot, message: Any) -> None:
    if not isinstance(message, Mapping):
        return
    author = message.get("author")
    if not isinstance(author, Mapping):
        return
    author_id = str(author.get("id") or "")
    if not author_id or author.get("bot") or author.get("is_bot"):
        return
    bot_user = getattr(getattr(bot, "cache", None), "me", None)
    bot_id = str(bot_user.get("id") or "") if isinstance(bot_user, Mapping) else ""
    if bot_id and author_id == bot_id:
        return

    channel_id = str(message.get("channel_id") or "")
    if not channel_id:
        return
    state = _read_state()
    selected_server_id = ""
    selected_config = None
    event_server = message.get("server_id")
    server = message.get("server")
    if not event_server and isinstance(server, Mapping):
        event_server = server.get("id")
    if event_server is not None:
        candidate = state["servers"].get(str(event_server))
        if isinstance(candidate, dict) and str(candidate.get("matator_channel_id")) == channel_id:
            selected_server_id = str(event_server)
            selected_config = candidate
    if selected_config is None:
        for server_id, candidate in state["servers"].items():
            if isinstance(candidate, dict) and str(candidate.get("matator_channel_id")) == channel_id:
                selected_server_id = str(server_id)
                selected_config = candidate
                break
    if not selected_config:
        return

    content = _safe_message_text(message.get("content"))
    message_id = str(message.get("id") or "")
    if not content or not message_id or len(content) > 1800:
        return
    username = str(author.get("username") or author.get("name") or author.get("global_name") or author_id)
    try:
        await _relay_request(
            "POST",
            "/matator/message",
            payload={
                "matator_server_id": selected_server_id,
                "matator_channel_id": channel_id,
                "message_id": message_id,
                "user_id": author_id,
                "username": username[:80],
                "content": content,
            },
        )
    except Exception as error:
        log.warning("Could not relay Matator message %s: %s", message_id, error)


def install_bridge_runtime(bot: Bot) -> None:
    """Attach Matator Gateway handlers and re-register saved servers on READY."""

    @bot.on("READY")
    async def register_saved_bridge_servers(event):
        state = _read_state()
        for server_id, config in state["servers"].items():
            if not isinstance(config, dict):
                continue
            try:
                await _register_server_config(config)
                await _ensure_poller(bot, str(server_id))
                log.info("Bixie Relay restored for Matator server %s.", server_id)
            except Exception as error:
                log.warning("Could not restore Bixie Relay for Matator server %s: %s", server_id, error)

    @bot.on("MESSAGE_CREATE")
    async def relay_matator_message(message):
        await _on_matator_message(bot, message)


def register_bridge_commands(bot: Bot) -> None:
    """Register one Matator-native command for setup, status and disconnect."""

    @bot.command(
        "bridge",
        "Connect this Matator channel to one Discord channel through Bixie Relay",
        options=[
            {
                "name": "action",
                "about": "Choose setup, status or disconnect",
                "kind": "text",
                "required": True,
                # matador-chat 0.5.x defines choices as plain strings, not Discord-style maps.
                "choices": ["setup", "status", "disconnect"],
            },
            {
                "name": "matator_channel",
                "about": "Matator text channel for Discord messages; blank uses the current channel",
                "kind": "channel",
                "required": False,
            },
            {
                "name": "discord_invite",
                "about": "Discord server invite link (required for setup)",
                "kind": "text",
                "required": False,
            },
            {
                "name": "discord_server_id",
                "about": "Discord server ID (required for setup)",
                "kind": "text",
                "required": False,
            },
        ],
    )
    async def bridge(interaction, action, matator_channel=None, discord_invite=None, discord_server_id=None):
        server_id = _authorise(interaction)
        if not server_id:
            await interaction.reply(
                "You need Matador Admin or Manage server permission to configure Bixie Relay.",
                private=True,
            )
            return
        selected_action = str(action or "").strip().lower()
        if selected_action == "setup":
            try:
                channel_id = _resolve_setup_channel_id(matator_channel, getattr(interaction, "channel_id", None), server_id, getattr(bot, "cache", None))
                remote_invite = _validate_discord_invite(discord_invite)
                remote_server_id = _clean_id(discord_server_id, "Discord server ID")
            except ValueError as error:
                await interaction.reply(str(error), private=True)
                return
            config = {
                "matator_server_id": server_id,
                "matator_channel_id": channel_id,
                "discord_server_id": remote_server_id,
                "discord_invite_url": remote_invite,
            }
            await interaction.wait(content="Checking the Discord invite and Bixie's membership…", private=True)
            try:
                result = await _register_server_config(config)
                _change_server(server_id, config)
                await _ensure_poller(bot, server_id)
            except Exception as error:
                await interaction.edit("Bixie Relay setup failed: " + str(error)[:250])
                return
            active = bool(result.get("active"))
            await interaction.edit(
                "Bixie Relay is connected. Messages in the selected Matator channel will be shared with Discord."
                if active
                else "Matator channel saved. Now run /bridge setup in Discord, select the destination Discord channel, and use this Matator invite and server ID. Relay activates when both sides match."
            )
            return

        if selected_action == "status":
            config = _config_for_server(server_id)
            if not config:
                await interaction.reply(
                    "Bixie Relay is not configured in this Matador server. Run /bridge with action setup in the channel you want to connect.",
                    private=True,
                )
                return
            try:
                result = await _relay_request(
                    "GET",
                    "/status",
                    params={
                        "discord_server_id": config["discord_server_id"],
                        "matator_server_id": server_id,
                    },
                )
                status_text = "Connected" if result.get("active") else "Waiting for the Discord side to complete setup"
            except Exception as error:
                status_text = "Local relay unavailable: " + str(error)[:180]
            await interaction.reply(
                "Bixie Relay status\n"
                "Matator channel: " + str(config["matator_channel_id"]) + "\n"
                "Discord server ID: " + str(config["discord_server_id"]) + "\n"
                "Connection: " + status_text + "\n"
                "Cooldown: 5 seconds per user",
                private=True,
            )
            return

        if selected_action == "disconnect":
            config = _config_for_server(server_id)
            if not config:
                await interaction.reply("This Matador server has no Relay connection to disconnect.", private=True)
                return
            _change_server(server_id, None)
            await _stop_poller(server_id)
            try:
                await _relay_request(
                    "POST",
                    "/matator/disconnect",
                    payload={"matator_server_id": server_id},
                )
            except Exception as error:
                log.warning("Could not notify Discord about Matator Relay disconnect: %s", error)
            await interaction.reply("Bixie Relay has been disconnected for this Matador server.", private=True)
            return

        await interaction.reply("Choose setup, status or disconnect.", private=True)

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
from matador import ApiError, Bot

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
        label_es = {
            "Matator channel ID": "El ID del canal de Matator",
            "Discord server ID": "El ID del servidor de Discord",
        }.get(label, "El identificador")
        raise ValueError(label_es + " no es válido.")
    return result


def _interaction_field(value: Any, key: str, default: Any = None) -> Any:
    """Read an interaction field from mapping payloads or SDK model objects."""
    if isinstance(value, Mapping):
        return value.get(key, default)
    try:
        return getattr(value, key)
    except (AttributeError, TypeError):
        return default


def _resolve_interaction_channel_id(interaction: Any, server_id: str) -> str:
    """Use the channel where /bridge is invoked; interaction context binds it to this server."""
    data = _interaction_field(interaction, "data", {})
    channel_id = _interaction_field(interaction, "channel_id")
    if not channel_id and isinstance(data, Mapping):
        channel_id = data.get("channel_id")
        nested_channel = data.get("channel")
        if not channel_id and nested_channel is not None:
            channel_id = _interaction_field(nested_channel, "id")

    interaction_server_id = extract_server_id(data) if isinstance(data, Mapping) else None
    if interaction_server_id and str(interaction_server_id) != str(server_id):
        raise ValueError("El canal actual de Matator pertenece a un contexto de servidor diferente.")

    if not channel_id:
        raise ValueError("Ejecuta /bridge con la acción configurar dentro del canal de texto de Matator que quieras conectar.")

    resolved_id = _clean_id(channel_id, "Matator channel ID")
    channel = _interaction_field(interaction, "channel")
    channel_server_id = (
        _interaction_field(channel, "server_id")
        or _interaction_field(channel, "guild_id")
    )
    if channel_server_id and str(channel_server_id) != str(server_id):
        raise ValueError("El canal actual de Matator pertenece a otro servidor.")

    raw_kind = (
        _interaction_field(channel, "kind")
        or _interaction_field(channel, "type")
        or _interaction_field(interaction, "channel_type")
    )
    channel_kind = str(getattr(raw_kind, "value", raw_kind) or "").strip().lower()
    if channel_kind in {"voice", "stage", "category", "forum", "media"}:
        raise ValueError("Ejecuta /bridge con la acción configurar dentro de un canal de texto normal.")

    log.info(
        "Using Matator interaction channel %s for Relay setup in server %s.",
        resolved_id,
        server_id,
    )
    return resolved_id


def _validate_discord_invite(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw or len(raw) > 500:
        raise ValueError("Introduce un enlace de invitación de Discord válido.")
    parsed = urlparse(raw)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in {"discord.gg", "discord.com", "www.discord.com", "discordapp.com", "www.discordapp.com"}
        or parsed.username
        or parsed.password
        or parsed.port
    ):
        raise ValueError("Usa un enlace HTTPS de invitación de Discord de discord.gg o discord.com.")
    return raw


def _relay_settings() -> tuple[str, str]:
    base_url = os.environ.get("BIXIE_MATATOR_RELAY_URL", "").strip().rstrip("/")
    token = os.environ.get("BIXIE_MATATOR_RELAY_TOKEN", "").strip()
    if not base_url or not token:
        raise RuntimeError("El puente local autenticado de Bixie Relay no está disponible. Reinicia Matator desde Bixie.")
    parsed = urlparse(base_url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("La dirección del puente local de Bixie Relay no es de confianza.")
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
                detail = str(result.get("error") or "El extremo de Discord rechazó la solicitud de Relay.")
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


def _is_permanent_channel_access_error(error: ApiError) -> bool:
    """A 401/403/404 cannot succeed until credentials or channel access change."""
    return error.status in {401, 403, 404}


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
                except ApiError as error:
                    if _is_permanent_channel_access_error(error):
                        log.error(
                            "Bixie Relay delivery paused for Matator server %s and channel %s "
                            "(HTTP %s, %s). The queued message was kept. For 403/404, give the "
                            "Matator Bixie bot View Channel and Send Messages access in that "
                            "channel, then run /bridge setup again. Details: %s",
                            server_id,
                            channel_id,
                            error.status,
                            error.code or "api_error",
                            error.message or "no additional details",
                        )
                        return
                    log.warning(
                        "Could not deliver queued Discord message %s to Matator channel %s "
                        "(HTTP %s): %s",
                        message_id,
                        channel_id,
                        error.status,
                        error.message or error.code or "unknown API error",
                    )
                    break
                except Exception:
                    log.exception(
                        "Could not deliver queued Discord message %s to Matator server %s.",
                        message_id,
                        server_id,
                    )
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
        "Conecta este canal de Matator con un canal de Discord mediante Bixie Relay",
        options=[
            {
                "name": "action",
                "about": "Selecciona configurar, estado o desconectar",
                "kind": "text",
                "required": True,
                # matador-chat 0.5.x defines choices as plain strings, not Discord-style maps.
                "choices": ["configurar", "estado", "desconectar"],
            },
            {
                "name": "discord_invite",
                "about": "Enlace de invitación al servidor de Discord (obligatorio al configurar)",
                "kind": "text",
                "required": False,
            },
            {
                "name": "discord_server_id",
                "about": "ID del servidor de Discord (obligatorio al configurar)",
                "kind": "text",
                "required": False,
            },
        ],
    )
    async def bridge(interaction, action, discord_invite=None, discord_server_id=None):
        server_id = _authorise(interaction)
        if not server_id:
            await interaction.reply(
                "Necesitas el permiso Administrador o Gestionar servidor de Matator para configurar Bixie Relay.",
                private=True,
            )
            return
        selected_raw = str(action or "").strip().casefold()
        selected_action = {"configurar": "setup", "estado": "status", "desconectar": "disconnect"}.get(selected_raw, selected_raw)
        if selected_action == "setup":
            try:
                channel_id = _resolve_interaction_channel_id(interaction, server_id)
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
            await interaction.wait(content="Comprobando la invitación de Discord y la presencia de Bixie…", private=True)
            try:
                result = await _register_server_config(config)
                _change_server(server_id, config)
                await _ensure_poller(bot, server_id)
            except Exception as error:
                await interaction.edit("No se pudo configurar Bixie Relay: " + str(error)[:250])
                return
            active = bool(result.get("active"))
            await interaction.edit(
                "Bixie Relay está conectado. Los mensajes del canal de Matator seleccionado se compartirán con Discord."
                if active
                else "Se guardó el canal de Matator. Ahora ejecuta /bridge en Discord, selecciona el canal de destino y usa esta invitación y el ID del servidor Matator. Relay se activará cuando ambos extremos coincidan."
            )
            return

        if selected_action == "status":
            config = _config_for_server(server_id)
            if not config:
                await interaction.reply(
                    "Bixie Relay no está configurado en este servidor Matator. Ejecuta /bridge con la acción configurar en el canal que quieras conectar.",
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
                status_text = "Conectado" if result.get("active") else "Esperando a que se complete la configuración de Discord"
            except Exception as error:
                status_text = "El relay local no está disponible: " + str(error)[:180]
            await interaction.reply(
                "Estado de Bixie Relay\n"
                "Canal de Matator: " + str(config["matator_channel_id"]) + "\n"
                "ID del servidor de Discord: " + str(config["discord_server_id"]) + "\n"
                "Conexión: " + status_text + "\n"
                "Tiempo de espera: 5 segundos por usuario",
                private=True,
            )
            return

        if selected_action == "disconnect":
            config = _config_for_server(server_id)
            if not config:
                await interaction.reply("Este servidor Matator no tiene ninguna conexión Relay que desconectar.", private=True)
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
            await interaction.reply("Se desconectó Bixie Relay de este servidor Matator.", private=True)
            return

        await interaction.reply("Selecciona configurar, estado o desconectar.", private=True)

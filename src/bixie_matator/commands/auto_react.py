"""Persistent automatic reactions using Matator's native Gateway and Messages API."""

from __future__ import annotations

import json
import logging
import os
import threading
import unicodedata
from pathlib import Path
from typing import Any, Mapping

from matador import ApiError, Bot

from .roles import extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.auto_react")

ADMIN_PERMISSION = 1 << 0
MANAGE_SERVER_PERMISSION = 1 << 1
_STATE_LOCK = threading.RLock()
_MAX_RULES_PER_SERVER = 100
_MAX_REACTIONS_PER_MESSAGE = 3


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "auto-reactions.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read automatic reaction state.")
        raise RuntimeError("No se pudo leer la configuración de autorreacciones.") from error
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("servers"), dict):
        raise RuntimeError("La configuración de autorreacciones tiene un formato no compatible.")
    return state


def _write_state_unlocked(state: Mapping[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _read_state() -> dict[str, Any]:
    with _STATE_LOCK:
        return _read_state_unlocked()


def _change_server(server_id: str, change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        rules = state["servers"].setdefault(server_id, [])
        if not isinstance(rules, list):
            rules = []
            state["servers"][server_id] = rules
        result = change(rules)
        _write_state_unlocked(state)
        return result


def _server_id(interaction: Any) -> str | None:
    direct = getattr(interaction, "server_id", None)
    if direct:
        return str(direct)
    data = getattr(interaction, "data", None)
    return extract_server_id(data) if isinstance(data, Mapping) else None


def _authorise(interaction: Any) -> str | None:
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        data = {}
    server_id = _server_id(interaction)
    mask = extract_permission_mask(data)
    if not server_id or mask is None:
        return None
    if mask & ADMIN_PERMISSION or mask & MANAGE_SERVER_PERMISSION:
        return server_id
    return None


def _interaction_server_cache(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    if callable(getter):
        try:
            result = getter(server_id)
        except Exception:
            result = None
        if isinstance(result, Mapping):
            return result
    servers = getattr(cache, "servers", None)
    if isinstance(servers, Mapping) and isinstance(servers.get(server_id), Mapping):
        return servers[server_id]
    return None


def _valid_text_channel(bot: Any, server_id: str, channel_id: str) -> bool:
    server = _interaction_server_cache(bot, server_id)
    channels = server.get("channels") if isinstance(server, Mapping) else None
    if not isinstance(channels, list):
        return False
    return any(
        isinstance(item, Mapping)
        and str(item.get("id") or "") == channel_id
        and str(item.get("kind") or item.get("type") or "text").casefold()
        in {"text", "announcement", "forum"}
        for item in channels
    )


def _valid_emoji(value: Any) -> bool:
    emoji = str(value or "").strip()
    if not emoji or len(emoji) > 16 or any(char.isspace() for char in emoji):
        return False
    has_symbol = False
    for char in emoji:
        category = unicodedata.category(char)
        codepoint = ord(char)
        if category in {"So", "Sk"}:
            has_symbol = True
            continue
        if category in {"Mn", "Me", "Cf"} or codepoint in {0xFE0E, 0xFE0F, 0x20E3, 0x200D}:
            continue
        return False
    return has_symbol


def _event_server_id(bot: Any, event: Mapping[str, Any]) -> str:
    direct = event.get("server_id")
    if direct:
        return str(direct)
    channel_id = str(event.get("channel_id") or "")
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "channel", None)
    channel = getter(channel_id) if callable(getter) and channel_id else None
    if isinstance(channel, Mapping) and channel.get("server_id"):
        return str(channel["server_id"])
    servers = getattr(cache, "servers", None)
    if isinstance(servers, Mapping):
        for cached_server_id, server in servers.items():
            channels = server.get("channels", []) if isinstance(server, Mapping) else []
            if isinstance(channels, list) and any(
                isinstance(item, Mapping) and str(item.get("id") or "") == channel_id
                for item in channels
            ):
                return str(cached_server_id)
    return ""


async def _on_message(bot: Any, event: Any) -> None:
    if not isinstance(event, Mapping):
        return
    channel_id = str(event.get("channel_id") or "")
    message_id = str(event.get("id") or "")
    author = event.get("author")
    if not channel_id or not message_id or not isinstance(author, Mapping):
        return
    user_id = str(author.get("id") or "")
    if not user_id or author.get("bot") is True or author.get("is_bot") is True:
        return
    me = getattr(getattr(bot, "cache", None), "me", None)
    if isinstance(me, Mapping) and str(me.get("id") or "") == user_id:
        return

    server_id = _event_server_id(bot, event)
    if not server_id:
        return
    state = _read_state()
    rules = state["servers"].get(server_id, [])
    if not isinstance(rules, list) or not rules:
        return

    content = str(event.get("content") or "").casefold()
    applied = 0
    seen = set()
    for rule in rules:
        if not isinstance(rule, Mapping) or str(rule.get("channel_id") or "") != channel_id:
            continue
        emoji = str(rule.get("emoji") or "")
        keyword = str(rule.get("keyword") or "").casefold()
        key = (emoji, keyword)
        if not emoji or key in seen or (keyword and keyword not in content):
            continue
        seen.add(key)
        try:
            await bot.messages.react(channel_id, message_id, emoji)
            applied += 1
        except ApiError as error:
            log.debug(
                "Matator rejected automatic reaction (HTTP %s): server=%s channel=%s message=%s",
                error.status, server_id, channel_id, message_id,
            )
        except Exception:
            log.exception(
                "Could not add an automatic reaction: server=%s channel=%s message=%s",
                server_id, channel_id, message_id,
            )
        if applied >= _MAX_REACTIONS_PER_MESSAGE:
            break


def register_auto_react_commands(bot: Bot) -> None:
    """Register /autoreact with native action choices and persistent per-server rules."""

    @bot.command(
        "autoreact",
        "Gestiona las reacciones automáticas de mensajes",
        options=[
            {
                "name": "action",
                "about": "Añadir, retirar o consultar reglas",
                "kind": "text",
                "required": True,
                "choices": ["añadir", "retirar", "consultar"],
            },
            {"name": "channel", "about": "Canal donde se aplicará la regla", "kind": "channel"},
            {"name": "emoji", "about": "Emoji Unicode que Bixie añadirá", "kind": "text"},
            {"name": "keyword", "about": "Texto que debe aparecer; vacío significa todos los mensajes", "kind": "text"},
        ],
    )
    async def autoreact(interaction, action, channel=None, emoji=None, keyword=None):
        server_id = _authorise(interaction)
        if not server_id:
            await interaction.reply(
                "Necesitas Administrador o Administrar servidor para gestionar las autorreacciones.",
                private=True,
            )
            return
        selected_raw = str(action or "").strip().casefold()
        selected_action = {"añadir": "add", "retirar": "remove", "consultar": "list"}.get(selected_raw, selected_raw)
        channel_id = str(channel.get("id") or "") if isinstance(channel, Mapping) else str(channel or "")
        emoji_value = str(emoji or "").strip()
        keyword_value = str(keyword or "").strip()[:100]

        if selected_action == "list":
            rules = _read_state()["servers"].get(server_id, [])
            if not rules:
                await interaction.reply("No hay reglas de autorreacción configuradas en este servidor.", private=True)
                return
            lines = [
                f"{index}. #{str(item.get('channel_name') or item.get('channel_id'))} · {item.get('emoji')} · "
                + (f"si contiene «{item.get('keyword')}»" if item.get("keyword") else "todos los mensajes")
                for index, item in enumerate(rules, start=1) if isinstance(item, Mapping)
            ]
            await interaction.reply("Autorreacciones configuradas:\n" + "\n".join(lines[:100]), private=True)
            return

        if selected_action not in {"add", "remove"}:
            await interaction.reply("Selecciona añadir, retirar o consultar.", private=True)
            return
        if not channel_id or not _valid_text_channel(bot, server_id, channel_id):
            await interaction.reply("Selecciona un canal de texto válido de este servidor.", private=True)
            return
        if not _valid_emoji(emoji_value):
            await interaction.reply("Selecciona un único emoji Unicode válido.", private=True)
            return

        server = _interaction_server_cache(bot, server_id)
        channels = server.get("channels", []) if isinstance(server, Mapping) else []
        channel_name = next(
            (str(item.get("name") or channel_id) for item in channels
             if isinstance(item, Mapping) and str(item.get("id")) == channel_id),
            channel_id,
        )

        if selected_action == "add":
            def add_rule(rules):
                if len(rules) >= _MAX_RULES_PER_SERVER:
                    return "limit"
                if any(
                    isinstance(item, Mapping)
                    and str(item.get("channel_id")) == channel_id
                    and str(item.get("emoji")) == emoji_value
                    and str(item.get("keyword") or "").casefold() == keyword_value.casefold()
                    for item in rules
                ):
                    return "exists"
                rules.append({
                    "channel_id": channel_id,
                    "channel_name": channel_name,
                    "emoji": emoji_value,
                    "keyword": keyword_value,
                })
                return "added"
            result = _change_server(server_id, add_rule)
            messages = {
                "limit": f"Este servidor ya tiene el máximo de {_MAX_RULES_PER_SERVER} reglas.",
                "exists": "Esa regla de autorreacción ya existe.",
                "added": (
                    f"Regla guardada: añadir {emoji_value} en #{channel_name}"
                    + (f" cuando el mensaje contenga «{keyword_value}»." if keyword_value else " a cada mensaje.")
                ),
            }
            await interaction.reply(messages[result], private=True)
            return

        def remove_rule(rules):
            kept = [
                item for item in rules
                if not (
                    isinstance(item, Mapping)
                    and str(item.get("channel_id")) == channel_id
                    and str(item.get("emoji")) == emoji_value
                    and str(item.get("keyword") or "").casefold() == keyword_value.casefold()
                )
            ]
            removed = len(rules) - len(kept)
            rules[:] = kept
            return removed
        removed = _change_server(server_id, remove_rule)
        await interaction.reply(
            "La regla de autorreacción fue retirada." if removed else "No encontré esa regla.",
            private=True,
        )

    @bot.on("MESSAGE_CREATE")
    async def autoreact_message(event):
        await _on_message(bot, event)

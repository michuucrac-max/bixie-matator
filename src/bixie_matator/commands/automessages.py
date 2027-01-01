"""Per-channel automatic text replies for Bixie on Matator.

Responses are server-scoped, text-only, rate-limited per member and rule, and
never parse role/user/@everyone mentions. They are intended for simple help
phrases and server information, not mass notifications.
"""
from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from matador import Bot

from .roles import extract_permission_mask, extract_server_id, extract_option_id

log = logging.getLogger("bixie_matator.automessages")

ADMIN_PERMISSION = 1 << 0
MANAGE_SERVER_PERMISSION = 1 << 1
MAX_RULES_PER_SERVER = 100
MAX_TRIGGER_LENGTH = 100
MAX_RESPONSE_LENGTH = 1600
COOLDOWN_SECONDS = 30
_STATE_LOCK = threading.RLock()
_COOLDOWNS: dict[str, float] = {}


def _state_path() -> Path:
    return Path(os.environ.get("MATATOR_HOME", ".")).expanduser() / ".state" / "automessages.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read Matator automatic-reply state.")
        raise RuntimeError("No se pudo leer la configuración de respuestas automáticas.") from error
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("servers"), dict):
        raise RuntimeError("La configuración de respuestas automáticas tiene un formato no compatible.")
    return state


def _write_state_unlocked(state: Mapping[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _normalise_state() -> dict[str, Any]:
    with _STATE_LOCK:
        raw = _read_state_unlocked()
        result = _empty_state()
        for server_id, records in raw["servers"].items():
            if not isinstance(records, list):
                continue
            clean = []
            for record in records:
                if not isinstance(record, Mapping):
                    continue
                channel_id = str(record.get("channel_id") or "").strip()
                trigger = str(record.get("trigger") or "").strip()[:MAX_TRIGGER_LENGTH]
                response = str(record.get("response") or "").strip()[:MAX_RESPONSE_LENGTH]
                rule_id = str(record.get("id") or "").strip()
                if not channel_id or len(_normalise_text(trigger)) < 2 or not response or not rule_id:
                    continue
                clean.append({
                    "id": rule_id,
                    "channel_id": channel_id,
                    "trigger": trigger,
                    "response": response,
                    "role_id": str(record.get("role_id") or "") or None,
                    "created_at": max(0, int(record.get("created_at") or 0)),
                    "updated_at": max(0, int(record.get("updated_at") or 0)),
                })
            result["servers"][str(server_id)] = clean[:MAX_RULES_PER_SERVER]
        return result


def _read_state() -> dict[str, Any]:
    return _normalise_state()


def _change_server(server_id: str, change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        state.setdefault("servers", {})
        records = state["servers"].setdefault(str(server_id), [])
        if not isinstance(records, list):
            records = []
            state["servers"][str(server_id)] = records
        result = change(records)
        _write_state_unlocked(state)
        return result


def _normalise_text(value: Any) -> str:
    text = unicodedata.normalize("NFD", str(value or ""))
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    return " ".join(text.casefold().split())


def _safe_text(value: Any, limit: int) -> str:
    text = str(value or "").replace("@everyone", "everyone").replace("@here", "here")
    text = re.sub(r"<@!?&?\d+>", "[mención]", text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    return text.strip()[:limit]


def _context_server(interaction: Any) -> tuple[str | None, Mapping[str, Any]]:
    data = getattr(interaction, "data", None)
    data = data if isinstance(data, Mapping) else {}
    return extract_server_id(data), data


def _authorised(interaction: Any) -> str | None:
    server_id, data = _context_server(interaction)
    permissions = extract_permission_mask(data)
    if not server_id or permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
        return None
    return str(server_id)


def _cached_server(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    value = getter(server_id) if callable(getter) else None
    return value if isinstance(value, Mapping) else None


def _channel_record(bot: Any, server_id: str, channel_id: str) -> Mapping[str, Any] | None:
    server = _cached_server(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    return next((
        item for item in channels
        if isinstance(item, Mapping) and str(item.get("id") or "") == channel_id
    ), None) if isinstance(channels, list) else None


def _role_name(bot: Any, server_id: str, role_id: str | None) -> str:
    if not role_id:
        return ""
    server = _cached_server(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    role = next((
        item for item in roles
        if isinstance(item, Mapping) and str(item.get("id") or "") == role_id
    ), None) if isinstance(roles, list) else None
    return str(role.get("name") or "") if isinstance(role, Mapping) else ""


def _validate_text_channel(bot: Any, server_id: str, channel_id: str) -> bool:
    channel = _channel_record(bot, server_id, channel_id)
    return bool(channel and str(channel.get("kind") or "").casefold() in {"text", "announcement"})


def _format_response(rule: Mapping[str, Any], event: Mapping[str, Any], bot: Any, server_id: str) -> str:
    author = event.get("author")
    author = author if isinstance(author, Mapping) else {}
    username = _safe_text(author.get("global_name") or author.get("name") or author.get("username") or "miembro", 80)
    server = _cached_server(bot, server_id)
    server_name = _safe_text(server.get("name") if isinstance(server, Mapping) else "servidor", 100)
    role_name = _safe_text(_role_name(bot, server_id, str(rule.get("role_id") or "") or None), 80)
    body = str(rule.get("response") or "")
    body = re.sub(r"\{user\}", lambda _m: username, body, flags=re.IGNORECASE)
    body = re.sub(r"\{server\}", lambda _m: server_name, body, flags=re.IGNORECASE)
    body = re.sub(r"\{role\}", lambda _m: role_name, body, flags=re.IGNORECASE)
    return _safe_text(body, MAX_RESPONSE_LENGTH)


def _prune_cooldowns(now: float) -> None:
    expired = [key for key, then in _COOLDOWNS.items() if now - then >= COOLDOWN_SECONDS]
    for key in expired:
        _COOLDOWNS.pop(key, None)
    if len(_COOLDOWNS) > 10_000:
        _COOLDOWNS.clear()


def register_automessage_commands(bot: Bot) -> None:
    @bot.command(
        "automessage",
        "Configura respuestas automáticas por frase y canal",
        options=[
            {"name": "action", "about": "add, edit, remove o list", "kind": "text", "required": True,
             "choices": ["add", "edit", "remove", "list"]},
            {"name": "channel", "about": "Canal de texto donde se buscará la frase", "kind": "channel"},
            {"name": "phrase", "about": "Palabra o frase que activa la respuesta", "kind": "text"},
            {"name": "response", "about": "Respuesta; admite {user}, {server} y {role}", "kind": "text"},
            {"name": "role", "about": "Rol cuyo nombre sustituye {role}; no se menciona ni notifica", "kind": "role"},
        ],
    )
    async def automessage(interaction, action, channel=None, phrase=None, response=None, role=None):
        server_id = _authorised(interaction)
        if not server_id:
            await interaction.reply("Necesitas Administrador o Gestionar servidor de Matator para configurar respuestas automáticas.", private=True)
            return
        action_value = str(action or "").strip().casefold()
        records = _read_state()["servers"].get(server_id, [])
        if action_value == "list":
            if not records:
                await interaction.reply("No hay respuestas automáticas configuradas en este servidor.", private=True)
                return
            channels = {
                str(item.get("id")): str(item.get("name") or item.get("id"))
                for item in (_cached_server(bot, server_id) or {}).get("channels", [])
                if isinstance(item, Mapping)
            }
            lines = [
                f"{index}. **{item['trigger']}** · #{channels.get(item['channel_id'], item['channel_id'])} · {('Rol: ' + (_role_name(bot, server_id, item.get('role_id')) or 'no disponible')) if item.get('role_id') else 'Sin rol'}"
                for index, item in enumerate(records[:100], start=1)
            ]
            await interaction.reply("**Respuestas automáticas**\n" + "\n".join(lines), private=True)
            return

        channel_id = extract_option_id(channel)
        trigger = str(phrase or "").strip()[:MAX_TRIGGER_LENGTH]
        key = _normalise_text(trigger)
        if not channel_id or not _validate_text_channel(bot, server_id, channel_id):
            await interaction.reply("Selecciona un canal de texto o anuncios de este servidor.", private=True)
            return
        if len(key) < 2:
            await interaction.reply("La frase debe contener al menos dos caracteres.", private=True)
            return
        if action_value in {"add", "edit"}:
            response_value = str(response or "").strip()[:MAX_RESPONSE_LENGTH]
            if not response_value:
                await interaction.reply("Escribe una respuesta de hasta 1.600 caracteres.", private=True)
                return
            role_id = extract_option_id(role)
            if role is not None and (not role_id or not _role_name(bot, server_id, role_id)):
                await interaction.reply("Selecciona un rol que exista en este servidor Matator.", private=True)
                return
            now = int(time.time() * 1000)
            outcome = {"status": "missing"}
            def save(records_to_change):
                existing = next((
                    item for item in records_to_change
                    if isinstance(item, dict)
                    and str(item.get("channel_id")) == channel_id
                    and _normalise_text(item.get("trigger")) == key
                ), None)
                if action_value == "edit" and not existing:
                    outcome["status"] = "missing"
                    return
                if action_value == "add" and not existing and len(records_to_change) >= MAX_RULES_PER_SERVER:
                    outcome["status"] = "limit"
                    return
                if existing:
                    existing["response"] = response_value
                    existing["role_id"] = role_id
                    existing["updated_at"] = now
                    outcome["status"] = "updated"
                else:
                    records_to_change.append({
                        "id": f"auto-{secrets.token_urlsafe(7)}",
                        "channel_id": channel_id,
                        "trigger": trigger,
                        "response": response_value,
                        "role_id": role_id,
                        "created_at": now,
                        "updated_at": now,
                    })
                    outcome["status"] = "added"
            try:
                _change_server(server_id, save)
            except Exception:
                log.exception("Could not persist an automatic reply rule.")
                await interaction.reply("No se pudo guardar la respuesta automática.", private=True)
                return
            if outcome["status"] == "missing":
                await interaction.reply("No encontré esa regla en el canal seleccionado. Usa /automessage action:list para revisarla.", private=True)
            elif outcome["status"] == "limit":
                await interaction.reply(f"Este servidor alcanzó el máximo de {MAX_RULES_PER_SERVER} reglas.", private=True)
            else:
                action_text = "Respuesta añadida" if outcome["status"] == "added" else "Respuesta actualizada"
                await interaction.reply(f"{action_text} en <#{channel_id}> para «{trigger}».", private=True)
            return

        if action_value == "remove":
            removed = {"value": False}
            def delete(records_to_change):
                before = len(records_to_change)
                records_to_change[:] = [
                    item for item in records_to_change
                    if not (
                        isinstance(item, Mapping)
                        and str(item.get("channel_id")) == channel_id
                        and _normalise_text(item.get("trigger")) == key
                    )
                ]
                removed["value"] = len(records_to_change) != before
            try:
                _change_server(server_id, delete)
            except Exception:
                log.exception("Could not remove an automatic reply rule.")
                await interaction.reply("No se pudo eliminar la respuesta automática.", private=True)
                return
            await interaction.reply("Respuesta automática eliminada." if removed["value"] else "No encontré esa frase en el canal seleccionado.", private=True)
            return

        await interaction.reply("Selecciona add, edit, remove o list.", private=True)

    @bot.on("MESSAGE_CREATE")
    async def automatic_reply_on_message(event):
        if not isinstance(event, Mapping):
            return
        author = event.get("author")
        if not isinstance(author, Mapping) or author.get("bot") or author.get("is_bot"):
            return
        content = str(event.get("content") or "")
        normalised_content = _normalise_text(content)
        if len(normalised_content) < 2:
            return
        server_value = event.get("server_id")
        if not server_value and isinstance(event.get("server"), Mapping):
            server_value = event["server"].get("id")
        server_id = str(server_value or "")
        channel_id = str(event.get("channel_id") or "")
        user_id = str(author.get("id") or "")
        if not server_id or not channel_id or not user_id:
            return
        records = _read_state()["servers"].get(server_id, [])
        rule = next((
            item for item in records
            if str(item.get("channel_id")) == channel_id
            and _normalise_text(content).find(_normalise_text(item.get("trigger"))) >= 0
        ), None)
        if not rule:
            return
        now = time.monotonic()
        cooldown_key = f"{server_id}:{user_id}:{rule['id']}"
        _prune_cooldowns(now)
        last_sent = _COOLDOWNS.get(cooldown_key)
        if last_sent is not None and now - last_sent < COOLDOWN_SECONDS:
            return
        _COOLDOWNS[cooldown_key] = now
        body = _format_response(rule, event, bot, server_id)
        if not body:
            return
        try:
            await bot.messages.send(channel_id, content=body)
        except Exception:
            log.exception("Could not send automatic reply in Matator channel %s.", channel_id)


__all__ = ["_change_server", "_normalise_text", "_read_state", "register_automessage_commands"]

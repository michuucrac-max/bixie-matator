"""Opt-in, year-free birthday announcements for Matator servers."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from matador import ApiError, Bot

from .roles import extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.birthday")

ADMIN_PERMISSION = 1 << 0
MANAGE_SERVER_PERMISSION = 1 << 1
_WORKER_INTERVAL_SECONDS = 60
_STATE_LOCK = threading.RLock()


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "birthdays.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read birthday settings.")
        raise RuntimeError("The saved birthday data could not be read.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("The birthday data has an unsupported format.")
    if not isinstance(state.get("servers"), dict):
        raise RuntimeError("The birthday server map is invalid.")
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


def _change_server(server_id: str, change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        config = state["servers"].setdefault(server_id, {
            "channel_id": None,
            "timezone": "UTC",
            "members": {},
        })
        if not isinstance(config, dict):
            raise RuntimeError("The saved birthday settings for this server are invalid.")
        config.setdefault("channel_id", None)
        config.setdefault("timezone", "UTC")
        if not isinstance(config.get("members"), dict):
            config["members"] = {}
        result = change(config)
        _write_state_unlocked(state)
        return result


def _parse_month_day(value: Any) -> str | None:
    text = str(value or "").strip()
    try:
        parsed = datetime.strptime(f"2000-{text}", "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    return parsed.strftime("%m-%d")


def _manage_server_allowed(interaction: Any) -> str | None:
    data = getattr(interaction, "data", None)
    data = data if isinstance(data, Mapping) else {}
    server_id = extract_server_id(data)
    permissions = extract_permission_mask(data)
    if not server_id or permissions is None:
        return None
    if not permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
        return None
    return server_id


def _user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    return str(user.get("id") or "") if isinstance(user, Mapping) else ""


def _member_name(bot: Any, server_id: str, user_id: str) -> str:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    member = getter(server_id, user_id) if callable(getter) else None
    if isinstance(member, Mapping):
        user = member.get("user")
        if isinstance(user, Mapping):
            name = user.get("display_name") or user.get("global_name") or user.get("username") or user.get("name")
            if name:
                return str(name).replace("@", "")[:64]
        if member.get("nick"):
            return str(member["nick"]).replace("@", "")[:64]
    return "A community member"


def _server_today(config: Mapping[str, Any], *, now: float | None = None) -> date:
    zone_name = str(config.get("timezone") or "UTC")
    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return datetime.fromtimestamp(time.time() if now is None else now, zone).date()


async def _run_due_once(bot: Any, *, now: float | None = None) -> dict[str, int]:
    state = _read_state()
    result = {"sent": 0, "failed": 0}
    for server_id, config in state.get("servers", {}).items():
        if not isinstance(config, Mapping):
            continue
        channel_id = str(config.get("channel_id") or "")
        members = config.get("members")
        if not channel_id or not isinstance(members, Mapping):
            continue
        today = _server_today(config, now=now)
        today_key = today.isoformat()
        day_key = today.strftime("%m-%d")
        due = [
            str(user_id)
            for user_id, record in members.items()
            if isinstance(record, Mapping)
            and record.get("date") == day_key
            and record.get("last_announced") != today_key
        ]
        if not due:
            continue
        names = [_member_name(bot, str(server_id), user_id) for user_id in due]
        display_names = ", ".join(names[:20])
        if len(names) > 20:
            display_names += f" and {len(names) - 20} more"
        message = f"🎂 ¡Feliz cumpleaños, {display_names}! Que tengas un día estupendo."
        try:
            await bot.messages.send(channel_id, message)
        except ApiError as error:
            result["failed"] += 1
            log.warning(
                "Matator rejected birthday announcement for server %s (HTTP %s).",
                server_id,
                error.status,
            )
            continue
        except Exception:
            result["failed"] += 1
            log.exception("Birthday announcement failed for server %s.", server_id)
            continue

        def mark(config_to_update):
            for user_id in due:
                record = config_to_update["members"].get(user_id)
                if isinstance(record, dict) and record.get("date") == day_key:
                    record["last_announced"] = today_key
        _change_server(str(server_id), mark)
        result["sent"] += 1
    return result


async def _worker(bot: Any) -> None:
    while True:
        try:
            await _run_due_once(bot)
        except Exception:
            log.exception("Birthday worker could not process due announcements.")
        await asyncio.sleep(_WORKER_INTERVAL_SECONDS)


def _start_worker(bot: Any) -> None:
    existing = getattr(bot, "_bixie_birthday_worker", None)
    if existing is not None and not existing.done():
        return
    task = asyncio.create_task(_worker(bot), name="bixie-matator-birthday")
    setattr(bot, "_bixie_birthday_worker", task)


def register_birthday_commands(bot: Bot) -> None:
    """Register opt-in year-free birthdays and server announcement settings."""

    @bot.command(
        "birthday",
        "Guarda o elimina tu cumpleaños opcional y configura los avisos del servidor",
        options=[
            {"name": "action", "about": "set, remove, status, set-channel, clear-channel o set-timezone", "kind": "text", "required": True, "choices": ["set", "remove", "status", "set-channel", "clear-channel", "set-timezone"]},
            {"name": "date", "about": "Mes y día en formato MM-DD (sin año de nacimiento)", "kind": "text"},
            {"name": "channel", "about": "Canal de texto para los avisos de cumpleaños", "kind": "channel"},
            {"name": "timezone", "about": "Zona horaria IANA, por ejemplo America/Bogota", "kind": "text"},
        ],
    )
    async def birthday(interaction, action, date=None, channel=None, timezone=None):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, Mapping) else {}
        server_id = extract_server_id(data)
        user_id = _user_id(interaction)
        if not server_id:
            await interaction.reply("Se necesita un contexto de servidor Matator.", private=True)
            return
        action_raw = str(action or "").strip().casefold()
        action_value = {
            "guardar": "set",
            "eliminar": "remove",
            "consultar": "status",
            "configurar-canal": "set-channel",
            "borrar-canal": "clear-channel",
            "configurar-zona-horaria": "set-timezone",
        }.get(action_raw, action_raw)

        if action_value == "set":
            month_day = _parse_month_day(date)
            if not user_id or not month_day:
                await interaction.reply("Usa la fecha en formato MM-DD, por ejemplo 05-21. No se guarda el año.", private=True)
                return
            def save(config):
                config["members"][user_id] = {
                    "date": month_day,
                    "last_announced": None,
                }
            try:
                _change_server(server_id, save)
            except Exception:
                log.exception("Could not save an opt-in birthday.")
                await interaction.reply("No se pudo guardar la configuración de tu cumpleaños.", private=True)
                return
            await interaction.reply(
                f"Tu cumpleaños quedó guardado como **{month_day}** en este servidor. Solo se guarda el mes y el día; usa /birthday action:eliminar para eliminarlo.",
                private=True,
            )
            return

        if action_value == "remove":
            if not user_id:
                await interaction.reply("No pude verificar tu perfil de miembro de Matator.", private=True)
                return
            removed = False
            def remove(config):
                nonlocal removed
                removed = config["members"].pop(user_id, None) is not None
            try:
                _change_server(server_id, remove)
            except Exception:
                log.exception("Could not remove an opt-in birthday.")
                await interaction.reply("No se pudo eliminar la configuración de tu cumpleaños.", private=True)
                return
            await interaction.reply(
                "Se eliminó tu cumpleaños de este servidor." if removed else "No tienes un cumpleaños guardado en este servidor.",
                private=True,
            )
            return

        if action_value == "status":
            config = _read_state()["servers"].get(server_id, {})
            members = config.get("members", {}) if isinstance(config, Mapping) else {}
            record = members.get(user_id, {}) if isinstance(members, Mapping) else {}
            date_value = record.get("date") if isinstance(record, Mapping) else None
            channel_id = config.get("channel_id") if isinstance(config, Mapping) else None
            timezone_value = config.get("timezone", "UTC") if isinstance(config, Mapping) else "UTC"
            await interaction.reply(
                f"Tu fecha guardada: **{date_value or 'sin configurar'}**. "
                f"Canal de avisos: **{'configurado' if channel_id else 'desactivado'}**. "
                f"Zona horaria del servidor: **{timezone_value}**.",
                private=True,
            )
            return

        server_admin = _manage_server_allowed(interaction)
        if not server_admin:
            await interaction.reply("Necesitas el permiso Administrador o Gestionar servidor de Matator para cambiar los avisos de cumpleaños.", private=True)
            return

        if action_value == "set-channel":
            channel_id = str(channel.get("id") if isinstance(channel, Mapping) else channel or "").strip()
            if not channel_id:
                await interaction.reply("Selecciona un canal de texto para los avisos de cumpleaños.", private=True)
                return
            cache = getattr(bot, "cache", None)
            getter = getattr(cache, "server", None)
            server = getter(server_id) if callable(getter) else None
            channels = server.get("channels", []) if isinstance(server, Mapping) else []
            valid = any(
                isinstance(item, Mapping)
                and str(item.get("id")) == channel_id
                and str(item.get("kind") or "text").casefold() in {"text", "announcement"}
                for item in channels if isinstance(channels, list)
            )
            if not valid:
                await interaction.reply("Selecciona un canal de texto de la caché de este servidor Matator.", private=True)
                return
            await interaction.wait(content="Guardando el canal de avisos de cumpleaños…", private=True)
            try:
                _change_server(server_id, lambda config: config.update({"channel_id": channel_id}))
            except Exception:
                log.exception("Could not save birthday announcement channel.")
                await interaction.edit("No se pudo guardar el canal de cumpleaños.")
                return
            await interaction.edit("Los avisos de cumpleaños se publicarán en el canal seleccionado.")
            return

        if action_value == "clear-channel":
            if channel is not None:
                await interaction.reply("No indiques un canal al desactivar los avisos de cumpleaños.", private=True)
                return
            try:
                _change_server(server_id, lambda config: config.update({"channel_id": None}))
            except Exception:
                log.exception("Could not clear birthday announcement channel.")
                await interaction.reply("No se pudo borrar el canal de cumpleaños.", private=True)
                return
            await interaction.reply("Los avisos de cumpleaños quedaron desactivados en este servidor.", private=True)
            return

        if action_value == "set-timezone":
            zone_name = str(timezone or "").strip()
            if not zone_name:
                await interaction.reply("Indica una zona horaria IANA, por ejemplo America/Bogota.", private=True)
                return
            try:
                ZoneInfo(zone_name)
            except (ZoneInfoNotFoundError, ValueError):
                await interaction.reply("Esa zona horaria no está disponible. Usa una zona horaria IANA, por ejemplo America/Bogota o UTC.", private=True)
                return
            try:
                _change_server(server_id, lambda config: config.update({"timezone": zone_name}))
            except Exception:
                log.exception("Could not save birthday time zone.")
                await interaction.reply("No se pudo guardar la zona horaria de cumpleaños.", private=True)
                return
            await interaction.reply(f"Los avisos de cumpleaños usarán la zona horaria **{zone_name}**.", private=True)
            return

        await interaction.reply(
            "Choose guardar, eliminar, consultar, configurar-canal, borrar-canal o configurar-zona-horaria.",
            private=True,
        )

    @bot.on("READY")
    async def start_birthday_worker(_data):
        _start_worker(bot)


__all__ = [
    "_change_server",
    "_parse_month_day",
    "_read_state",
    "_run_due_once",
    "register_birthday_commands",
]

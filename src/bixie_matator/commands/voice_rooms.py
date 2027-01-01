"""Temporary voice rooms for Bixie on Matator.

The pinned SDK can create voice channels and manage their permission overwrites,
but its channel-create API has no category-parent argument. A moved member also
has to join the destination call themselves, so this feature tells them to join
the new room manually instead of claiming an automatic move.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from matador import ApiError, Bot, Permissions

from .roles import extract_option_id, extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.voice_rooms")

ADMIN_PERMISSION = int(Permissions.ADMINISTRATOR)
MANAGE_SERVER_PERMISSION = int(Permissions.MANAGE_SERVER)
VIEW_CHANNEL_BIT = int(Permissions.VIEW_CHANNELS)
CONNECT_BIT = int(Permissions.CONNECT)
PRIVATE_ROOM_BITS = Permissions.VIEW_CHANNELS | Permissions.CONNECT

_STATE_LOCK = threading.RLock()
_RUNTIME_ID = secrets.token_hex(8)
_VOICE_OCCUPANTS: dict[str, set[str]] = {}
_ROOM_CLEANUP_TASKS: dict[str, asyncio.Task] = {}
_EMPTY_ROOM_TTL_SECONDS = 300
_MAX_ROOMS_PER_SERVER = 100


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "voice-rooms.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _normalise_record(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    channel_id = str(value.get("channel_id") or "").strip()
    owner_id = str(value.get("owner_id") or "").strip()
    if not channel_id or not owner_id:
        return None
    allowed = value.get("allowed_user_ids", [])
    try:
        created_at = max(0, int(value.get("created_at") or 0))
    except (TypeError, ValueError):
        created_at = 0
    return {
        "channel_id": channel_id,
        "owner_id": owner_id,
        "name": str(value.get("name") or "voice-room")[:90],
        "visibility": "private" if value.get("visibility") == "private" else "public",
        "allowed_user_ids": list(dict.fromkeys(
            str(item).strip() for item in allowed
            if str(item).strip() and str(item).strip() != owner_id
        ))[:25] if isinstance(allowed, list) else [],
        "created_at": created_at,
        "runtime_id": str(value.get("runtime_id") or ""),
    }


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read temporary voice room state.")
        raise RuntimeError("No se pudo leer la configuración de salas de voz.") from error
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("servers"), dict):
        raise RuntimeError("La configuración de salas de voz tiene un formato no compatible.")
    return value


def _write_state_unlocked(value: Mapping[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _read_state() -> dict[str, Any]:
    with _STATE_LOCK:
        state = _read_state_unlocked()
        normalised = _empty_state()
        for server_id, raw in state["servers"].items():
            if not isinstance(raw, Mapping):
                continue
            rooms = raw.get("rooms", [])
            normalised["servers"][str(server_id)] = {
                "panel_channel_id": str(raw.get("panel_channel_id") or ""),
                "panel_message_id": str(raw.get("panel_message_id") or ""),
                "rooms": [
                    record for item in rooms if (record := _normalise_record(item))
                ][: _MAX_ROOMS_PER_SERVER] if isinstance(rooms, list) else [],
            }
        return normalised


def _change_state(change) -> Any:
    with _STATE_LOCK:
        state = _read_state_unlocked()
        state.setdefault("servers", {})
        result = change(state)
        _write_state_unlocked(state)
        return result


def _server_record(state: Mapping[str, Any], server_id: str) -> dict[str, Any]:
    servers = state.get("servers", {})
    record = servers.get(str(server_id), {}) if isinstance(servers, Mapping) else {}
    if not isinstance(record, Mapping):
        return {"panel_channel_id": "", "panel_message_id": "", "rooms": []}
    rooms = record.get("rooms", [])
    return {
        "panel_channel_id": str(record.get("panel_channel_id") or ""),
        "panel_message_id": str(record.get("panel_message_id") or ""),
        "rooms": [
            item for raw in rooms if (item := _normalise_record(raw))
        ] if isinstance(rooms, list) else [],
    }


def _context(interaction: Any) -> tuple[str | None, str | None, Mapping[str, Any]]:
    data = getattr(interaction, "data", None)
    data = data if isinstance(data, Mapping) else {}
    user = getattr(interaction, "user", None)
    user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
    return extract_server_id(data), user_id or None, data


def _cached_server(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    result = getter(server_id) if callable(getter) else None
    return result if isinstance(result, Mapping) else None


def _cached_channel(bot: Any, server_id: str, channel_id: str) -> Mapping[str, Any] | None:
    server = _cached_server(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    return next((
        item for item in channels
        if isinstance(item, Mapping) and str(item.get("id") or "") == str(channel_id)
    ), None) if isinstance(channels, list) else None


def _message_id(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(value.get("id") or value.get("message_id") or "")
    return str(getattr(value, "id", "") or "")


def _clean_room_name(value: Any) -> str:
    text = str(value or "").replace("@everyone", "everyone").replace("@here", "here")
    text = re.sub(r"[\x00-\x1f\x7f/\\]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:90] or "Sala temporal"


def _room_index(state: Mapping[str, Any], server_id: str, channel_id: str) -> dict[str, Any] | None:
    record = _server_record(state, server_id)
    return next((item for item in record["rooms"] if item["channel_id"] == channel_id), None)


def _store_panel(server_id: str, channel_id: str, message_id: str) -> None:
    def update(state):
        current = state["servers"].setdefault(str(server_id), {"panel_channel_id": "", "panel_message_id": "", "rooms": []})
        current["panel_channel_id"] = str(channel_id)
        current["panel_message_id"] = str(message_id)
        current.setdefault("rooms", [])
    _change_state(update)


def _voice_panel_payload():
    return {
        "cards": [{
            "title": "Bixie · Salas temporales de voz",
            "text": (
                "Crea una sala de voz pública o privada.\n\n"
                "• **Pública:** usa los permisos normales del servidor.\n"
                "• **Privada:** solo tú tendrás acceso al principio; puedes invitar a otras personas con "
                "/voice-rooms action:invite.\n\n"
                "El canal se crea en la raíz del servidor porque la API Matator actual no permite seleccionar "
                "una categoría. Después de crearlo, entra manualmente a la sala desde la lista de canales."
            ),
            "color": "#8b5cf6",
        }],
        "menus": [{
            "id": "bixie_voice_room_create",
            "hint": "Elige la visibilidad de tu sala",
            "choices": [
                {"value": "public", "label": "Crear sala pública"},
                {"value": "private", "label": "Crear sala privada"},
            ],
        }],
        "buttons": [],
    }


async def _delete_room(bot: Any, server_id: str, channel_id: str, *, reason: str) -> bool:
    state = _read_state()
    room = _room_index(state, server_id, channel_id)
    if not room:
        return False
    try:
        await bot.channels.delete(channel_id)
    except ApiError as error:
        if error.status != 404:
            log.warning("Matator rejected voice room deletion for %s (HTTP %s).", channel_id, error.status)
            return False
    except Exception:
        log.exception("Could not delete temporary voice room %s.", channel_id)
        return False

    def remove(current):
        server = current["servers"].get(server_id)
        if isinstance(server, dict):
            server["rooms"] = [
                item for item in server.get("rooms", [])
                if str(item.get("channel_id")) != channel_id
            ]
    try:
        _change_state(remove)
    except Exception:
        log.exception("Voice room %s was deleted but its local record could not be removed.", channel_id)
    _VOICE_OCCUPANTS.pop(channel_id, None)
    task = _ROOM_CLEANUP_TASKS.pop(channel_id, None)
    if task and task is not asyncio.current_task() and not task.done():
        task.cancel()
    log.info("Deleted temporary voice room %s for Matator server %s (%s).", channel_id, server_id, reason)
    return True


async def _expire_empty_room(bot: Any, server_id: str, channel_id: str, runtime_id: str) -> None:
    try:
        await asyncio.sleep(_EMPTY_ROOM_TTL_SECONDS)
        state = _read_state()
        room = _room_index(state, server_id, channel_id)
        if not room or room.get("runtime_id") != runtime_id:
            return
        if _VOICE_OCCUPANTS.get(channel_id):
            return
        await _delete_room(bot, server_id, channel_id, reason="sin miembros tras cinco minutos")
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("Could not expire empty temporary voice room %s.", channel_id)
    finally:
        current = _ROOM_CLEANUP_TASKS.get(channel_id)
        if current is asyncio.current_task():
            _ROOM_CLEANUP_TASKS.pop(channel_id, None)


async def _create_room(bot: Any, server_id: str, owner_id: str, owner_name: str, visibility: str) -> tuple[str, str]:
    state = _read_state()
    current = _server_record(state, server_id)
    if len(current["rooms"]) >= _MAX_ROOMS_PER_SERVER:
        raise ValueError(f"Este servidor alcanzó el límite de {_MAX_ROOMS_PER_SERVER} salas registradas.")
    existing = next((item for item in current["rooms"] if item["owner_id"] == owner_id), None)
    if existing:
        raise ValueError(f"Ya tienes una sala temporal registrada: {existing['name']} ({existing['channel_id']}).")

    name = _clean_room_name(f"Sala de {owner_name}")
    created = await bot.channels.create(server_id, name=name, kind="voice")
    channel_id = str(created.get("id") or "") if isinstance(created, Mapping) else ""
    if not channel_id:
        raise RuntimeError("Matator no devolvió el ID del nuevo canal de voz.")

    if visibility == "private":
        try:
            await bot.channels.set_overwrite(
                channel_id,
                server_id,
                member=False,
                allow=Permissions(0),
                deny=PRIVATE_ROOM_BITS,
            )
            await bot.channels.set_overwrite(
                channel_id,
                owner_id,
                member=True,
                allow=PRIVATE_ROOM_BITS,
                deny=Permissions(0),
            )
        except Exception:
            try:
                await bot.channels.delete(channel_id)
            except Exception:
                log.exception("Could not roll back a partially configured private voice room %s.", channel_id)
            raise

    record = {
        "channel_id": channel_id,
        "owner_id": owner_id,
        "name": name,
        "visibility": visibility,
        "allowed_user_ids": [],
        "created_at": int(time.time()),
        "runtime_id": _RUNTIME_ID,
    }
    try:
        def save_room(current_state):
            server = current_state["servers"].setdefault(server_id, {"panel_channel_id": "", "panel_message_id": "", "rooms": []})
            if any(str(item.get("owner_id")) == owner_id for item in server.get("rooms", []) if isinstance(item, Mapping)):
                raise ValueError("Ya tienes una sala temporal registrada.")
            server.setdefault("rooms", []).append(record)
        _change_state(save_room)
    except Exception:
        try:
            await bot.channels.delete(channel_id)
        except Exception:
            log.exception("Could not roll back unrecorded temporary voice room %s.", channel_id)
        raise

    task = asyncio.create_task(_expire_empty_room(bot, server_id, channel_id, _RUNTIME_ID))
    _ROOM_CLEANUP_TASKS[channel_id] = task
    return channel_id, name


async def _authorise_server_admin(interaction: Any) -> tuple[str | None, Mapping[str, Any]]:
    server_id, _user_id, data = _context(interaction)
    if not server_id:
        await interaction.reply("Este comando solo funciona dentro de un servidor Matator.", private=True)
        return None, data
    permissions = extract_permission_mask(data)
    if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
        await interaction.reply("Necesitas Administrador o Gestionar servidor de Matator para configurar el panel de salas de voz.", private=True)
        return None, data
    return server_id, data


def register_voice_room_commands(bot: Bot) -> None:
    @bot.command(
        "voice-rooms",
        "Publica un panel para crear salas de voz públicas o privadas",
        options=[
            {"name": "action", "about": "setup, status, disable, invite, remove-member o delete", "kind": "text", "required": True,
             "choices": ["setup", "status", "disable", "invite", "remove-member", "delete"]},
            {"name": "channel", "about": "Canal de voz que quieres administrar", "kind": "channel"},
            {"name": "member", "about": "Miembro que recibirá o perderá acceso a la sala privada", "kind": "person"},
        ],
    )
    async def voice_rooms(interaction, action, channel=None, member=None):
        action_value = str(action or "").strip().casefold()
        server_id, user_id, data = _context(interaction)
        if not server_id or not user_id:
            await interaction.reply("No pude verificar tu usuario y servidor Matator.", private=True)
            return

        if action_value in {"setup", "disable", "status"}:
            server_id, _data = await _authorise_server_admin(interaction)
            if not server_id:
                return
            state = _read_state()
            current = _server_record(state, server_id)
            if action_value == "status":
                room_lines = [
                    f"• {item['name']} · <#{item['channel_id']}> · {'privada' if item['visibility'] == 'private' else 'pública'} · propietario {item['owner_id']}"
                    for item in current["rooms"]
                ]
                panel = f"Panel: <#{current['panel_channel_id']}> ({'publicado' if current['panel_message_id'] else 'sin publicar'})." if current["panel_channel_id"] else "Panel: no configurado."
                await interaction.reply(
                    "**Salas de voz de Bixie**\n" + panel + "\n" +
                    ("\n".join(room_lines) if room_lines else "No hay salas temporales registradas."),
                    private=True,
                )
                return
            if action_value == "disable":
                if not current["panel_message_id"] or not current["panel_channel_id"]:
                    await interaction.reply("No hay un panel de salas de voz activo.", private=True)
                    return
                await interaction.wait(content="Desactivando el panel de salas de voz…", private=True)
                try:
                    await bot.messages.edit(
                        current["panel_channel_id"],
                        current["panel_message_id"],
                        content="El panel de salas temporales fue desactivado por la administración.",
                        cards=[],
                        menus=[],
                        buttons=[],
                    )
                    _change_state(lambda saved: saved["servers"].setdefault(server_id, {}).update({
                        "panel_channel_id": "",
                        "panel_message_id": "",
                    }))
                    await interaction.edit("El panel quedó desactivado. Las salas ya creadas se conservan hasta que queden vacías.")
                except Exception:
                    log.exception("Could not disable voice room panel.")
                    await interaction.edit("No se pudo desactivar el panel. La configuración guardada no cambió.")
                return

            channel_id = extract_option_id(channel) or str(getattr(interaction, "channel_id", "") or "")
            selected = _cached_channel(bot, server_id, channel_id)
            if not selected or str(selected.get("kind") or "").casefold() not in {"text", "announcement"}:
                await interaction.reply("Selecciona o utiliza un canal de texto de este servidor para publicar el panel.", private=True)
                return
            await interaction.wait(content="Publicando el panel de salas de voz…", private=True)
            try:
                payload = _voice_panel_payload()
                if current["panel_message_id"] and current["panel_channel_id"] == channel_id:
                    try:
                        await bot.messages.edit(channel_id, current["panel_message_id"], **payload)
                        message_id = current["panel_message_id"]
                    except ApiError as error:
                        if error.status != 404:
                            raise
                        message = await bot.messages.send(channel_id, **payload)
                        message_id = _message_id(message)
                else:
                    message = await bot.messages.send(channel_id, **payload)
                    message_id = _message_id(message)
                if not message_id:
                    raise RuntimeError("Matator no devolvió el ID del mensaje del panel.")
                _store_panel(server_id, channel_id, message_id)
                await interaction.edit(f"Panel de salas de voz publicado en <#{channel_id}>. Los miembros pueden crear una sala pública o privada.")
            except Exception:
                log.exception("Could not publish voice room panel.")
                await interaction.edit("No se pudo publicar el panel de salas de voz. La configuración anterior se conservó.")
            return

        channel_id = extract_option_id(channel)
        if action_value in {"invite", "remove-member"}:
            member_id = extract_option_id(member)
            if not channel_id or not member_id:
                await interaction.reply("Selecciona el canal de voz y el miembro.", private=True)
                return
            state = _read_state()
            room = _room_index(state, server_id, channel_id)
            if not room or room["visibility"] != "private":
                await interaction.reply("Ese canal no está registrado como una sala privada de Bixie.", private=True)
                return
            permissions = extract_permission_mask(data)
            is_admin = permissions is not None and bool(permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION))
            if room["owner_id"] != user_id and not is_admin:
                await interaction.reply("Solo quien creó la sala o la administración puede cambiar sus invitados.", private=True)
                return
            server = _cached_server(bot, server_id)
            members = server.get("members", []) if isinstance(server, Mapping) else []
            selected_member = next((
                item for item in members
                if isinstance(item, Mapping)
                and str(
                    (item.get("user") or {}).get("id")
                    if isinstance(item.get("user"), Mapping)
                    else item.get("id") or item.get("user_id") or ""
                ) == member_id
            ), None) if isinstance(members, list) else None
            if not selected_member:
                await interaction.reply("No encuentro al miembro en la caché de este servidor. Activa Server members en Matator y vuelve a intentarlo.", private=True)
                return
            await interaction.wait(content="Actualizando el acceso a la sala privada…", private=True)
            try:
                if action_value == "invite":
                    await bot.channels.set_overwrite(
                        channel_id,
                        member_id,
                        member=True,
                        allow=PRIVATE_ROOM_BITS,
                        deny=Permissions(0),
                    )
                else:
                    await bot.channels.delete_overwrite(channel_id, member_id)
                def update_room(saved):
                    server_record = saved.get("servers", {}).get(server_id)
                    raw_rooms = server_record.get("rooms", []) if isinstance(server_record, Mapping) else []
                    item = next((
                        record for record in raw_rooms
                        if isinstance(record, dict) and str(record.get("channel_id")) == channel_id
                    ), None) if isinstance(raw_rooms, list) else None
                    if not item:
                        raise ValueError("La sala ya no está registrada.")
                    allowed = list(item.get("allowed_user_ids", []))
                    if action_value == "invite":
                        if member_id not in allowed and len(allowed) >= 25:
                            raise ValueError("Una sala privada admite como máximo 25 invitados.")
                        if member_id not in allowed:
                            allowed.append(member_id)
                    if action_value == "remove-member":
                        allowed = [value for value in allowed if value != member_id]
                    item["allowed_user_ids"] = allowed[:25]
                _change_state(update_room)
                await interaction.edit(
                    "El miembro recibió acceso a la sala privada." if action_value == "invite"
                    else "Se retiró el acceso del miembro a la sala privada."
                )
            except Exception:
                log.exception("Could not change a private voice room member overwrite.")
                await interaction.edit("No se pudo actualizar el acceso. La configuración guardada se conservó.")
            return

        if action_value == "delete":
            if not channel_id:
                await interaction.reply("Selecciona una sala de voz de Bixie.", private=True)
                return
            room = _room_index(_read_state(), server_id, channel_id)
            if not room:
                await interaction.reply("Ese canal no está registrado como sala temporal de Bixie.", private=True)
                return
            permissions = extract_permission_mask(data)
            is_admin = permissions is not None and bool(permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION))
            if room["owner_id"] != user_id and not is_admin:
                await interaction.reply("Solo quien creó la sala o la administración puede eliminarla.", private=True)
                return
            await interaction.wait(content="Eliminando la sala temporal…", private=True)
            if await _delete_room(bot, server_id, channel_id, reason="eliminación solicitada"):
                await interaction.edit("La sala temporal quedó eliminada.")
            else:
                await interaction.edit("No se pudo eliminar la sala. No se retiró su registro.")
            return

        await interaction.reply("Acción no válida. Usa setup, status, disable, invite, remove-member o delete.", private=True)

    @bot.menu("bixie_voice_room_create")
    async def create_voice_room_from_panel(interaction):
        server_id, user_id, _data = _context(interaction)
        if not server_id or not user_id:
            await interaction.reply("No pude verificar tu usuario y servidor Matator.", private=True)
            return
        saved = _server_record(_read_state(), server_id)
        message = getattr(interaction, "message", None)
        message_id = _message_id(message)
        message_channel_id = str(
            (message.get("channel_id") if isinstance(message, Mapping) else getattr(message, "channel_id", "")) or
            getattr(interaction, "channel_id", "") or ""
        )
        if (
            not saved["panel_message_id"]
            or message_id != saved["panel_message_id"]
            or message_channel_id != saved["panel_channel_id"]
        ):
            await interaction.reply("Este panel ya no está activo. Pide a la administración que publique uno nuevo.", private=True)
            return
        visibility = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        if visibility not in {"public", "private"}:
            await interaction.reply("Selecciona una sala pública o privada.", private=True)
            return
        await interaction.wait(content="Creando tu sala temporal de voz…", private=True)
        user = getattr(interaction, "user", None)
        owner_name = (
            str(user.get("name") or user.get("username") or user.get("global_name") or "miembro")
            if isinstance(user, Mapping) else "miembro"
        )
        try:
            channel_id, room_name = await _create_room(bot, server_id, user_id, owner_name, visibility)
        except ApiError as error:
            await interaction.edit(f"Matator rechazó la creación de la sala (HTTP {error.status}). Comprueba que Bixie pueda gestionar canales.")
            return
        except (ValueError, RuntimeError) as error:
            await interaction.edit(str(error))
            return
        except Exception:
            log.exception("Could not create a Matator temporary voice room.")
            await interaction.edit("No se pudo crear tu sala. No se guardó ningún canal parcial.")
            return
        await interaction.edit(
            f"Tu sala {room_name} está lista: <#{channel_id}>. "
            + ("Es privada y solo tú puedes verla hasta que invites a otros miembros." if visibility == "private" else "Es pública y usa los permisos predeterminados del servidor.")
            + " Entra manualmente al canal desde la lista de voz. Si nadie entra durante cinco minutos, Bixie lo eliminará."
        )

    @bot.on("VOICE")
    async def voice_room_member_joined(event):
        if not isinstance(event, Mapping):
            return
        channel_id = str(event.get("channel_id") or "")
        user_id = str(event.get("user_id") or "")
        if not channel_id or not user_id:
            return
        state = _read_state()
        for server_id in state.get("servers", {}):
            room = _room_index(state, str(server_id), channel_id)
            if not room:
                continue
            _VOICE_OCCUPANTS.setdefault(channel_id, set()).add(user_id)
            task = _ROOM_CLEANUP_TASKS.pop(channel_id, None)
            if task and not task.done():
                task.cancel()
            break

    @bot.on("VOICE_END")
    async def voice_room_member_left(event):
        if not isinstance(event, Mapping):
            return
        channel_id = str(event.get("channel_id") or "")
        user_id = str(event.get("user_id") or "")
        if not channel_id or not user_id:
            return
        occupants = _VOICE_OCCUPANTS.get(channel_id)
        if occupants is None:
            return
        occupants.discard(user_id)
        if occupants:
            return
        state = _read_state()
        for server_id in state.get("servers", {}):
            room = _room_index(state, str(server_id), channel_id)
            if room and room.get("runtime_id") == _RUNTIME_ID:
                await _delete_room(bot, str(server_id), channel_id, reason="sala vacía")
                break


__all__ = [
    "_change_state",
    "_read_state",
    "register_voice_room_commands",
]

"""Reaction roles, join roles and live channel counters for Matator."""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Mapping

from matador import ApiError, Bot, Permissions

from ..chat_input import ChatInputBusy, ChatInputCancelled, ChatInputError, ChatInputTimeout, chat_input_session

from .roles import (
    ADMIN_PERMISSION,
    _authorise,
    extract_option_id,
    extract_permission_mask,
    extract_server_id,
)

log = logging.getLogger("bixie_matator.role_setup")

_DRAFT_TTL_SECONDS = 15 * 60
_MAX_PANEL_ROLES = 15
_MENU_PAGE_SIZE = 25
_DRAFTS: dict[str, dict[str, Any]] = {}
_COUNTER_DRAFTS: dict[str, dict[str, Any]] = {}
_COUNTER_DRAFT_TTL_SECONDS = 15 * 60
_STATE_LOCK = threading.RLock()

_COUNTERS = {
    "members": ("👥", "Miembros"),
    "humans": ("🧑", "Personas"),
    "bots": ("🤖", "Bots"),
    "channels": ("💬", "Canales"),
    "roles": ("🎭", "Roles"),
    "role": ("🏷️", "Miembros del rol"),
}
# Reaction and autoroles must never grant administrator or server/role management.
_PRIVILEGED_ROLE_BITS = (1 << 0) | (1 << 1) | (1 << 2)
MANAGE_SERVER_PERMISSION = 1 << 1


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "role-setup.json"


def _empty_state() -> dict[str, Any]:
    return {
        "version": 1,
        "reaction_panels": [],
        "autoroles": {},
        "counters": [],
    }


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read role-setup state at %s", path)
        raise RuntimeError("No se pudo leer la configuración guardada de roles.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("La configuración guardada de roles tiene un formato no compatible.")
    state.setdefault("reaction_panels", [])
    state.setdefault("autoroles", {})
    state.setdefault("counters", [])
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


def _change_state(change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        result = change(state)
        _write_state_unlocked(state)
        return result


async def _authorise_counter(interaction: Any) -> str | None:
    """Require Admin or Manage server before renaming a channel."""
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        data = {}
    server_id = extract_server_id(data)
    if not server_id:
        await interaction.reply(
            "No pude verificar el servidor Matator; no se modificó ningún canal.",
            private=True,
        )
        return None
    permission_mask = extract_permission_mask(data)
    if permission_mask is None or not permission_mask & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
        await interaction.reply(
            "Necesitas el permiso Administrador o Gestionar servidor de Matator para configurar los contadores de canales.",
            private=True,
        )
        return None
    return server_id


def _interaction_user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    if isinstance(user, Mapping):
        return str(user.get("id") or "")
    data = getattr(interaction, "data", None)
    if isinstance(data, Mapping) and isinstance(data.get("user"), Mapping):
        return str(data["user"].get("id") or "")
    return ""


def _interaction_server_id(interaction: Any) -> str:
    server_id = getattr(interaction, "server_id", None)
    if server_id:
        return str(server_id)
    data = getattr(interaction, "data", None)
    if isinstance(data, Mapping):
        value = data.get("server_id")
        if value:
            return str(value)
        server = data.get("server")
        if isinstance(server, Mapping) and server.get("id"):
            return str(server["id"])
    return ""


def _cached_server(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    if callable(getter):
        server = getter(server_id)
        if isinstance(server, Mapping):
            return server
    servers = getattr(cache, "servers", None)
    if isinstance(servers, Mapping):
        server = servers.get(server_id)
        if isinstance(server, Mapping):
            return server
    return None


def _available_roles(bot: Any, server_id: str) -> list[dict[str, str]]:
    server = _cached_server(bot, server_id)
    if not isinstance(server, Mapping):
        return []
    roles = server.get("roles")
    if not isinstance(roles, list):
        return []
    result = []
    for role in roles:
        if not isinstance(role, Mapping) or not role.get("id"):
            continue
        role_id = str(role["id"])
        name = str(role.get("name") or "Rol sin nombre")
        if role_id == server_id or name.casefold() == "@everyone":
            continue
        try:
            permissions = int(role.get("permissions") or 0)
        except (TypeError, ValueError):
            continue
        if permissions & _PRIVILEGED_ROLE_BITS:
            continue
        result.append({
            "id": role_id,
            "name": name[:90],
            "position": str(role.get("position", "0")),
        })
    result.sort(key=lambda item: (int(item["position"]) if item["position"].lstrip("-").isdigit() else 0, item["name"].casefold()))
    return result


def _role_name(bot: Any, server_id: str, role_id: str) -> str | None:
    return next(
        (role["name"] for role in _available_roles(bot, server_id) if role["id"] == role_id),
        None,
    )


def _prune_drafts() -> None:
    now = time.monotonic()
    expired = [
        token for token, draft in _DRAFTS.items()
        if now - float(draft.get("created_at", 0)) > _DRAFT_TTL_SECONDS
    ]
    for token in expired:
        _DRAFTS.pop(token, None)


def _get_draft(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_drafts()
    draft = _DRAFTS.get(token)
    if not draft:
        return None
    if draft["creator_id"] != _interaction_user_id(interaction):
        return None
    if draft["server_id"] != _interaction_server_id(interaction):
        return None
    return draft


def _emoji_key(value: Any) -> str:
    if isinstance(value, Mapping):
        value = value.get("name") or value.get("emoji") or value.get("id") or ""
    return str(value or "").strip()


def _emoji_match_key(value: Any) -> str:
    """Normalise optional Unicode variation selectors for Gateway matching."""
    emoji = unicodedata.normalize("NFC", _emoji_key(value))
    return "".join(character for character in emoji if ord(character) not in {0xFE0E, 0xFE0F})


def _valid_unicode_emoji(value: str) -> bool:
    """Accept a single emoji grapheme, including joined and flag emoji."""

    if not value or len(value) > 16 or any(char.isspace() for char in value):
        return False
    has_symbol = False
    for char in value:
        category = unicodedata.category(char)
        codepoint = ord(char)
        if category in {"So", "Sk"}:
            has_symbol = True
            continue
        if category in {"Mn", "Me", "Cf"} or codepoint in {0xFE0E, 0xFE0F, 0x20E3, 0x200D}:
            continue
        return False
    return has_symbol


def _picker_components(token: str, roles: list[dict[str, str]], page: int) -> list[dict[str, Any]]:
    start = page * _MENU_PAGE_SIZE
    subset = roles[start:start + _MENU_PAGE_SIZE]
    menus = [{
        "id": f"bixie_role_setup_pick:{token}",
        "hint": "Selecciona un rol",
        "choices": [{"value": role["id"], "label": role["name"]} for role in subset],
    }]
    actions = []
    if page > 0:
        actions.append({"value": "previous", "label": "Roles anteriores"})
    if start + _MENU_PAGE_SIZE < len(roles):
        actions.append({"value": "next", "label": "Roles siguientes"})
    actions.append({"value": "cancel", "label": "Cancelar configuración"})
    if actions:
        menus.append({
            "id": f"bixie_role_setup_page:{token}",
            "hint": "Más acciones para configurar roles",
            "choices": actions,
        })
    return menus


async def _show_role_picker(interaction: Any, bot: Any, token: str, *, update: bool = False) -> None:
    draft = _get_draft(interaction, token)
    if not draft:
        await interaction.reply("El borrador de este panel de roles venció o pertenece a otra persona. Ejecuta /role-setup otra vez.", private=True)
        return
    roles = _available_roles(bot, draft["server_id"])
    if not roles:
        await interaction.reply(
            "No puedo leer los roles del servidor de destino. Revisa la caché de Matator Gateway y reinicia el bot.",
            private=True,
        )
        return
    page = min(int(draft.get("role_page", 0)), max(0, (len(roles) - 1) // _MENU_PAGE_SIZE))
    draft["role_page"] = page
    menus = _picker_components(token, roles, page)
    content = (
        "Selecciona el rol que se asociará a un emoji. El panel asignará el rol cuando alguien reaccione "
        "y retirará el rol cuando quiten su reacción."
    )
    fields = {"menus": menus, "buttons": [], "private": True}
    if update:
        await interaction.update(content, **fields)
    else:
        await interaction.reply(content, **fields)


def _role_preview(draft: Mapping[str, Any]) -> str:
    lines = [
        "**Panel de roles por reacción**",
        "Reacciona con el emoji junto al rol para recibirlo. Retira la reacción para perder el rol.",
        "",
    ]
    lines.extend(f"{entry['emoji']}  {entry['role_name']}" for entry in draft["roles"])
    lines.extend(["", f"**{len(draft['roles'])}/{_MAX_PANEL_ROLES} roles configurados**"])
    return "\n".join(lines)


def _role_preview_menu(token: str) -> list[dict[str, Any]]:
    return [{
        "id": f"bixie_role_setup_action:{token}",
        "hint": "Elige qué hacer con este panel de roles por reacción",
        "choices": [
            {"value": "add", "label": "Añadir otro rol"},
            {"value": "publish", "label": "Publicar panel"},
            {"value": "cancel", "label": "Cancelar configuración"},
        ],
    }]


async def _show_role_preview(interaction: Any, token: str, draft: Mapping[str, Any], *, update: bool = False) -> None:
    fields = {
        "menus": _role_preview_menu(token),
        "buttons": [],
        "private": True,
    }
    if update:
        await interaction.update(_role_preview(draft), **fields)
    else:
        await interaction.reply(_role_preview(draft), **fields)


def _message_id(message: Any) -> str | None:
    if isinstance(message, Mapping):
        value = message.get("id")
    else:
        value = getattr(message, "id", None)
    return str(value) if value else None


async def _reaction_role_event(bot: Any, event: Mapping[str, Any], *, added: bool) -> None:
    channel_id = str(event.get("channel_id") or "")
    message_id = str(event.get("message_id") or "")
    user_id = str(event.get("user_id") or "")
    emoji = _emoji_key(event.get("emoji"))
    if not channel_id or not message_id or not user_id or not emoji:
        return

    me = getattr(getattr(bot, "cache", None), "me", None)
    if isinstance(me, Mapping) and str(me.get("id") or "") == user_id:
        return

    state = _read_state()
    panel = next(
        (
            item for item in state["reaction_panels"]
            if isinstance(item, Mapping)
            and str(item.get("channel_id")) == channel_id
            and str(item.get("message_id")) == message_id
        ),
        None,
    )
    if not panel:
        return
    entry = next(
        (
            item for item in panel.get("roles", [])
            if isinstance(item, Mapping)
            and _emoji_match_key(item.get("emoji")) == _emoji_match_key(emoji)
        ),
        None,
    )
    if not entry:
        log.debug("Reaction did not match a configured emoji: channel=%s message=%s emoji=%r", channel_id, message_id, emoji)
        return
    server_id = str(panel.get("server_id") or "")
    role_id = str(entry.get("role_id") or "")
    if not server_id or not role_id:
        return
    # Re-check role safety at event time as a role may have been made privileged
    # or removed after the panel was published.
    role_name = _role_name(bot, server_id, role_id)
    if not role_name:
        log.warning(
            "Skipped reaction role because the configured role is missing or privileged: server=%s role=%s message=%s",
            server_id, role_id, message_id,
        )
        return

    try:
        if added:
            await bot.members.add_role(server_id, user_id, role_id)
        else:
            await bot.members.remove_role(server_id, user_id, role_id)
        log.info(
            "Reaction role %s: server=%s message=%s emoji=%s role=%s user=%s",
            "added" if added else "removed",
            server_id,
            message_id,
            emoji,
            role_id,
            user_id,
        )
    except ApiError as error:
        log.warning("Matador rejected reaction role change (HTTP %s) for role %s.", error.status, role_id)
    except Exception:
        log.exception("Could not apply reaction role for message %s.", message_id)


async def _assign_autoroles(bot: Any, event: Mapping[str, Any]) -> None:
    server_id = str(event.get("server_id") or "")
    member = event.get("member")
    user = member.get("user") if isinstance(member, Mapping) else None
    user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
    if not server_id or not user_id:
        return
    me = getattr(getattr(bot, "cache", None), "me", None)
    if isinstance(me, Mapping) and str(me.get("id") or "") == user_id:
        return

    state = _read_state()
    role_ids = state["autoroles"].get(server_id, [])
    if not isinstance(role_ids, list) or not role_ids:
        return
    current_roles = set()
    for item in (member.get("roles", []) if isinstance(member, Mapping) else []):
        if isinstance(item, Mapping):
            item = item.get("id") or item.get("role_id")
        if item is not None:
            current_roles.add(str(item))
    for role_id in role_ids:
        role_id = str(role_id)
        if role_id in current_roles:
            continue
        try:
            await bot.members.add_role(server_id, user_id, role_id)
        except ApiError as error:
            log.warning("Could not assign autorole %s after MEMBER_JOIN (HTTP %s).", role_id, error.status)
        except Exception:
            log.exception("Could not assign autorole %s after MEMBER_JOIN.", role_id)


def _counter_members(server: Mapping[str, Any], bot: Any) -> list[Mapping[str, Any]] | None:
    members = server.get("members")
    if not isinstance(members, list):
        return None
    me = getattr(getattr(bot, "cache", None), "me", None)
    bot_id = str(me.get("id") or "") if isinstance(me, Mapping) else ""
    visible = [
        item for item in members
        if isinstance(item, Mapping)
        and str((item.get("user") or {}).get("id") or "") != bot_id
    ]
    if not visible:
        return None
    total = server.get("member_count")
    if total is not None:
        try:
            if len(members) < int(total):
                return None
        except (TypeError, ValueError):
            return None
    return [item for item in members if isinstance(item, Mapping)]


def _counter_value(bot: Any, server_id: str, kind: str, role_id: str | None = None) -> int | None:
    server = _cached_server(bot, server_id)
    if not isinstance(server, Mapping):
        return None
    if kind in {"members", "humans", "bots", "role"}:
        members = _counter_members(server, bot)
        if members is None:
            return None
        if kind == "members":
            return len(members)
        if kind == "humans":
            return sum(1 for item in members if not bool((item.get("user") or {}).get("bot") or (item.get("user") or {}).get("is_bot")))
        if kind == "bots":
            return sum(1 for item in members if bool((item.get("user") or {}).get("bot") or (item.get("user") or {}).get("is_bot")))
        if not role_id:
            return None
        count = 0
        for item in members:
            raw_roles = item.get("roles", [])
            role_ids = {
                str(role.get("id") or role.get("role_id") or "") if isinstance(role, Mapping) else str(role)
                for role in raw_roles if role is not None
            } if isinstance(raw_roles, list) else set()
            count += int(role_id in role_ids)
        return count
    if kind == "channels":
        channels = server.get("channels")
        if not isinstance(channels, list):
            return None
        return sum(
            1 for item in channels
            if isinstance(item, Mapping)
            and str(item.get("kind") or item.get("type") or "").casefold() not in {"category", "4"}
        )
    if kind == "roles":
        roles = server.get("roles")
        if not isinstance(roles, list):
            return None
        return sum(
            1 for item in roles
            if isinstance(item, Mapping)
            and str(item.get("id") or "") != server_id
            and str(item.get("name") or "").casefold() != "@everyone"
        )
    return None


def _counter_channels(bot: Any, server_id: str) -> list[dict[str, str]]:
    server = _cached_server(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    result = []
    for channel in channels if isinstance(channels, list) else []:
        if not isinstance(channel, Mapping):
            continue
        kind = str(channel.get("kind") or channel.get("type") or "text").casefold()
        channel_id = str(channel.get("id") or "")
        if not channel_id or kind not in {"text", "announcement", "forum"}:
            continue
        result.append({"id": channel_id, "name": str(channel.get("name") or channel_id)})
    return result


def _prune_counter_drafts() -> None:
    now = time.monotonic()
    for token, draft in list(_COUNTER_DRAFTS.items()):
        if now - float(draft.get("created_at", 0)) > _COUNTER_DRAFT_TTL_SECONDS:
            _COUNTER_DRAFTS.pop(token, None)


def _counter_draft_for(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_counter_drafts()
    draft = _COUNTER_DRAFTS.get(token)
    if not draft:
        return None
    if draft.get("user_id") != _interaction_user_id(interaction):
        return None
    if draft.get("server_id") != _interaction_server_id(interaction):
        return None
    return draft


async def _apply_counter(
    bot: Any,
    server_id: str,
    channel_id: str,
    kind: str,
    selected: Mapping[str, Any],
    *,
    created_by_bixie: bool = False,
    label: str | None = None,
    role_id: str | None = None,
    channel_kind: str | None = None,
) -> tuple[bool, str]:
    value = _counter_value(bot, server_id, kind, role_id)
    if value is not None and created_by_bixie and kind == "channels":
        server = _cached_server(bot, server_id)
        cached_channels = server.get("channels", []) if isinstance(server, Mapping) else []
        if not any(isinstance(item, Mapping) and str(item.get("id")) == channel_id for item in cached_channels):
            value += 1
    if value is None:
        if created_by_bixie:
            try:
                await bot.channels.delete(channel_id)
            except Exception:
                log.exception("Could not remove a new counter channel after its count became unavailable.")
        return False, (
            "No puedo leer un valor completo del contador desde la caché de Gateway. "
            "Para los contadores de miembros, activa **Miembros del servidor** en el portal de desarrolladores de Matator, reinicia Bixie Matator e inténtalo de nuevo."
        )

    previous = _read_state()
    existing = next(
        (
            item for item in previous["counters"]
            if isinstance(item, Mapping)
            and str(item.get("server_id")) == server_id
            and str(item.get("channel_id")) == channel_id
        ),
        None,
    )
    original_name = (
        str(existing.get("original_name") or selected.get("name") or "counter")
        if existing else str(selected.get("name") or "counter")
    )
    symbol, default_label = _COUNTERS[kind]
    counter_label = str(label or (existing or {}).get("label") or default_label).replace(":", "").strip()[:70] or default_label
    desired_name = f"{symbol} {counter_label}: {value}"[:100]

    try:
        await bot.channels.edit(channel_id, name=desired_name)
    except ApiError as error:
        log.warning("Matador rejected counter channel update (HTTP %s) for %s.", error.status, channel_id)
        if created_by_bixie:
            try:
                await bot.channels.delete(channel_id)
            except Exception:
                log.exception("Could not remove a new counter channel after its rename failed.")
        return False, f"Matator rechazó la actualización del canal contador (HTTP {error.status}). Revisa los permisos del bot en el canal."

    def save_counter(state):
        state["counters"] = [
            item for item in state["counters"]
            if not (
                str(item.get("server_id")) == server_id
                and str(item.get("channel_id")) == channel_id
            )
        ]
        state["counters"].append({
            "server_id": server_id,
            "channel_id": channel_id,
            "kind": kind,
            "label": counter_label,
            "role_id": role_id if kind == "role" else None,
            "channel_kind": channel_kind or (existing or {}).get("channel_kind") or str(selected.get("kind") or selected.get("type") or "text"),
            "original_name": original_name,
            "created_by_bixie": bool(created_by_bixie or (existing or {}).get("created_by_bixie", False)),
        })

    try:
        _change_state(save_counter)
    except Exception:
        log.exception("Could not persist a counter after the channel was renamed.")
        try:
            if created_by_bixie:
                await bot.channels.delete(channel_id)
            else:
                await bot.channels.edit(channel_id, name=original_name)
        except Exception:
            log.exception("Could not roll back a counter channel after storage failed.")
        return False, "El canal cambió, pero no se pudo guardar la configuración del contador. Se intentó restaurar el estado anterior."
    return True, f"Contador actualizado: **{desired_name}**."


async def _create_counter_channel(
    bot: Any,
    server_id: str,
    kind: str,
    label: str,
    channel_kind: str = "text",
    role_id: str | None = None,
) -> tuple[bool, str, str | None]:
    label = str(label or "").replace(":", "").strip()[:70]
    if not label:
        return False, "Escribe una etiqueta válida para el contador.", None
    if kind not in _COUNTERS:
        return False, "Ese tipo de contador no está disponible en Matator.", None
    if kind == "role" and not role_id:
        return False, "Selecciona el rol que quieres contar.", None
    if _counter_value(bot, server_id, kind, role_id) is None:
        return False, (
            "No puedo obtener una cifra completa desde la caché de Matator. "
            "Para miembros, personas, bots o miembros por rol, activa el acceso a miembros y comprueba que el Gateway entregue la lista."
        ), None
    if channel_kind not in {"text", "voice", "forum"}:
        return False, "El tipo de canal debe ser text, voice o forum.", None
    created = await bot.channels.create(server_id, name=f"{label}:0"[:100], kind=channel_kind)
    channel_id = str(created.get("id") or created.get("channel_id") or "") if isinstance(created, Mapping) else ""
    if not channel_id:
        raise RuntimeError("Matator no devolvió el ID del nuevo canal.")
    try:
        denied = Permissions.SEND_MESSAGES | Permissions.READ_HISTORY
        if channel_kind == "voice":
            denied |= Permissions.CONNECT
        await bot.channels.set_overwrite(
            channel_id, server_id, member=False,
            allow=Permissions.VIEW_CHANNELS, deny=denied,
        )
        selected = {"id": channel_id, "name": str(created.get("name") or f"{label}:0"), "kind": channel_kind}
        ok, message = await _apply_counter(
            bot, server_id, channel_id, kind, selected,
            created_by_bixie=True, label=label, role_id=role_id, channel_kind=channel_kind,
        )
        return ok, message, channel_id if ok else None
    except Exception:
        try:
            await bot.channels.delete(channel_id)
        except Exception:
            log.exception("Could not delete a counter channel after its setup failed.")
        raise


async def _refresh_server_counters(bot: Any, server_id: str) -> dict[str, Any]:
    """Refresh this server's live counters and report what the API accepted."""
    result = {"total": 0, "updated": 0, "unchanged": 0, "failed": 0, "unavailable": 0, "changed_channel_ids": []}
    if not server_id:
        return result
    state = _read_state()
    counters = [
        item for item in state["counters"]
        if isinstance(item, Mapping) and str(item.get("server_id")) == server_id
    ]
    result["total"] = len(counters)
    server = _cached_server(bot, server_id)
    if not server:
        result["unavailable"] = len(counters)
        return result
    channels = server.get("channels", [])
    by_id = {
        str(channel.get("id")): channel
        for channel in channels
        if isinstance(channel, Mapping) and channel.get("id")
    }
    for counter in counters:
        channel_id = str(counter.get("channel_id") or "")
        kind = str(counter.get("kind") or "")
        symbol, default_label = _COUNTERS.get(kind, ("", kind.title()))
        label = str(counter.get("label") or default_label)
        role_id = str(counter.get("role_id") or "") or None
        value = _counter_value(bot, server_id, kind, role_id)
        channel = by_id.get(channel_id)
        if value is None or not channel:
            result["unavailable"] += 1
            continue
        desired_name = f"{symbol} {label}: {value}"[:100]
        if str(channel.get("name") or "") == desired_name:
            result["unchanged"] += 1
            continue
        try:
            await bot.channels.edit(channel_id, name=desired_name)
            result["updated"] += 1
            result["changed_channel_ids"].append(channel_id)
        except ApiError as error:
            result["failed"] += 1
            log.warning("Could not update %s counter channel %s (HTTP %s).", kind, channel_id, error.status)
        except Exception:
            result["failed"] += 1
            log.exception("Could not update %s counter channel %s.", kind, channel_id)
    return result


def register_role_setup_commands(bot: Bot) -> None:
    """Register emoji reaction roles, join autoroles and live channel counters."""

    @bot.command("role-setup", "Crea un panel de roles por reacción mediante emojis")
    async def role_setup(interaction):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        creator_id = _interaction_user_id(interaction)
        if not channel_id or not creator_id:
            await interaction.reply("Ejecuta /role-setup en el canal del servidor donde quieras publicar el panel.", private=True)
            return
        _prune_drafts()
        token = secrets.token_urlsafe(9)
        _DRAFTS[token] = {
            "created_at": time.monotonic(),
            "creator_id": creator_id,
            "server_id": server_id,
            "channel_id": channel_id,
            "role_page": 0,
            "roles": [],
            "pending_role": None,
        }
        await _show_role_picker(interaction, bot, token)

    @bot.command("interactionrole", "Crea un panel de roles por reacción con controles nativos")
    async def interactionrole(interaction):
        await role_setup(interaction)

    @bot.menu("bixie_role_setup_pick")
    async def pick_reaction_role(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _get_draft(interaction, token)
        if not draft:
            await interaction.reply("El borrador de este panel de roles venció o pertenece a otra persona. Ejecuta /role-setup otra vez.", private=True)
            return
        selected = interaction.values[0] if getattr(interaction, "values", None) else None
        role_id = extract_option_id(selected)
        role_name = _role_name(bot, draft["server_id"], role_id or "")
        if not role_id or not role_name:
            await interaction.reply("Selecciona un rol que todavía exista en este servidor.", private=True)
            return
        if any(entry["role_id"] == role_id for entry in draft["roles"]):
            await _show_role_preview(interaction, token, draft)
            return
        if len(draft["roles"]) >= _MAX_PANEL_ROLES:
            await interaction.reply(f"Un panel de reacciones puede contener como máximo {_MAX_PANEL_ROLES} roles.", private=True)
            return
        draft["pending_role"] = {"role_id": role_id, "role_name": role_name}
        draft["created_at"] = time.monotonic()
        try:
            async with chat_input_session(
                interaction,
                bot,
                f"Configuración de roles · Emoji para {role_name}\nEnvía un emoji Unicode, como 🎮 o 🌸. No se admiten emojis personalizados.",
                timeout=90,
            ) as session:
                emoji = ""
                for _ in range(3):
                    candidate = _emoji_key(await session.ask(
                        f"¿Qué emoji debe representar a **{role_name}**?",
                        max_length=16,
                    ))
                    if not _valid_unicode_emoji(candidate):
                        await session.say("Ese no es un emoji Unicode compatible. Prueba con un solo emoji, como 🎮 o 🌸.")
                        continue
                    if any(entry["emoji"] == candidate for entry in draft["roles"]):
                        await session.say("Ese emoji ya se utiliza en este panel. Elige otro diferente.")
                        continue
                    emoji = candidate
                    break
                if not emoji:
                    raise ChatInputError("No se pudo aceptar un emoji único después de tres intentos.")
                draft["roles"].append({
                    "emoji": emoji,
                    "role_id": str(draft["pending_role"]["role_id"]),
                    "role_name": str(draft["pending_role"]["role_name"]),
                })
                draft["pending_role"] = None
                draft["created_at"] = time.monotonic()
                await bot.messages.send(
                    session.channel_id,
                    _role_preview(draft),
                    menus=_role_preview_menu(token),
                )
        except ChatInputCancelled:
            draft["pending_role"] = None
            await bot.messages.send(draft["channel_id"], "Se canceló la configuración del panel de roles por reacción.")
            _DRAFTS.pop(token, None)
        except (ChatInputBusy, ChatInputTimeout, ChatInputError) as error:
            draft["pending_role"] = None
            await bot.messages.send(draft["channel_id"], "La configuración del panel de roles por reacción se detuvo: " + str(error)[:350])
            _DRAFTS.pop(token, None)

    @bot.menu("bixie_role_setup_page")
    async def page_reaction_roles(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _get_draft(interaction, token)
        if not draft:
            await interaction.reply("El borrador de este panel de roles venció o pertenece a otra persona. Ejecuta /role-setup otra vez.", private=True)
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        if action == "cancel":
            _DRAFTS.pop(token, None)
            await interaction.update("Se canceló la configuración del panel de roles por reacción.", menus=[], buttons=[], private=True)
            return
        if action not in {"next", "previous"}:
            await interaction.reply("Selecciona Roles siguientes, Roles anteriores o Cancelar configuración.", private=True)
            return
        roles = _available_roles(bot, draft["server_id"])
        maximum = max(0, (len(roles) - 1) // _MENU_PAGE_SIZE)
        current = int(draft.get("role_page", 0))
        draft["role_page"] = min(maximum, max(0, current + (1 if action == "next" else -1)))
        await _show_role_picker(interaction, bot, token, update=True)

    @bot.menu("bixie_role_setup_cancel")
    async def cancel_reaction_roles(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        _DRAFTS.pop(token, None)
        await interaction.update("Se canceló la configuración del panel de roles por reacción.", menus=[], buttons=[], private=True)

    @bot.menu("bixie_role_setup_action")
    async def reaction_role_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        draft = _get_draft(interaction, token)
        if not draft:
            await interaction.reply("El borrador de este panel de roles venció o pertenece a otra persona. Ejecuta /role-setup otra vez.", private=True)
            return
        if action == "cancel":
            _DRAFTS.pop(token, None)
            await interaction.update("Se canceló la configuración del panel de roles por reacción.", menus=[], buttons=[], private=True)
            return
        if action == "add":
            if len(draft["roles"]) >= _MAX_PANEL_ROLES:
                await interaction.reply(f"Un panel puede contener como máximo {_MAX_PANEL_ROLES} roles.", private=True)
                return
            draft["role_page"] = 0
            await _show_role_picker(interaction, bot, token, update=True)
            return
        if action != "publish" or not draft["roles"]:
            await interaction.reply("Añade al menos un rol antes de publicar el panel.", private=True)
            return

        await interaction.wait(content="Publicando el panel de roles por reacción…", private=True)
        lines = [
            "Reacciona con el emoji junto al rol para recibirlo. Retira la reacción para perder el rol.",
            "",
        ]
        lines.extend(f"{entry['emoji']}  {entry['role_name']}" for entry in draft["roles"])
        try:
            message = await bot.messages.send(draft["channel_id"], "\n".join(lines))
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matator no devolvió el ID del nuevo mensaje del panel.")
            panel = {
                "server_id": draft["server_id"],
                "channel_id": draft["channel_id"],
                "message_id": message_id,
                "roles": list(draft["roles"]),
            }

            def save_panel(state):
                state["reaction_panels"] = [
                    item for item in state["reaction_panels"]
                    if not (
                        str(item.get("channel_id")) == panel["channel_id"]
                        and str(item.get("message_id")) == panel["message_id"]
                    )
                ]
                state["reaction_panels"].append(panel)

            _change_state(save_panel)
        except Exception:
            log.exception("Could not publish or save a reaction-role panel.")
            await interaction.edit(
                "No se pudo publicar ni guardar el panel. Revisa los permisos del bot en el canal e inténtalo de nuevo."
            )
            return

        seeded = 0
        for entry in draft["roles"]:
            try:
                await bot.messages.react(draft["channel_id"], message_id, entry["emoji"])
                seeded += 1
            except ApiError as error:
                log.warning("Could not add starter reaction %s (HTTP %s).", entry["emoji"], error.status)
            except Exception:
                log.exception("Could not add starter reaction %s.", entry["emoji"])

        _DRAFTS.pop(token, None)
        warning = "" if seeded == len(draft["roles"]) else (
            f"\nAñadí {seeded} de {len(draft['roles'])} reacciones iniciales. "
            "Las asociaciones de emojis guardadas siguen funcionando si un miembro añade manualmente una reacción que falte."
        )
        await interaction.edit(
            f"Se publicó el panel de roles por reacción. Los miembros pueden asignarse y retirarse roles mediante las reacciones.{warning}",
            buttons=[],
            menus=[],
        )

    @bot.on("REACTION_ADD")
    async def reaction_role_add(event):
        if isinstance(event, Mapping):
            await _reaction_role_event(bot, event, added=True)

    @bot.on("REACTION_REMOVE")
    async def reaction_role_remove(event):
        if isinstance(event, Mapping):
            await _reaction_role_event(bot, event, added=False)

    @bot.command(
        "autorole-add",
        "Asigna este rol automáticamente a los miembros que se unan a partir de ahora",
        options=[{"name": "role", "about": "Rol que se asignará a los nuevos miembros", "kind": "role", "required": True}],
    )
    async def autorole_add(interaction, role):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_id = extract_option_id(role)
        role_name = _role_name(bot, server_id, role_id or "")
        if not role_id or not role_name:
            await interaction.reply("Selecciona un rol existente en este servidor. El rol @everyone no puede ser un autorrol.", private=True)
            return

        def add_role(state):
            current = state["autoroles"].setdefault(server_id, [])
            if role_id in current:
                return False
            current.append(role_id)
            return True

        try:
            added = _change_state(add_role)
        except Exception:
            await interaction.reply("No se pudo guardar la configuración de autorroles.", private=True)
            return
        await interaction.reply(
            f"**{role_name}** will be assigned automatically to members who join from now on."
            if added else f"**{role_name}** is already configured as an autorole.",
            private=True,
        )

    @bot.command(
        "autorole-remove",
        "Deja de asignar este rol automáticamente a los nuevos miembros",
        options=[{"name": "role", "about": "Autorrol que quieres retirar", "kind": "role", "required": True}],
    )
    async def autorole_remove(interaction, role):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_id = extract_option_id(role)
        if not role_id:
            await interaction.reply("Selecciona un rol válido.", private=True)
            return

        def remove_role(state):
            current = state["autoroles"].get(server_id, [])
            if role_id not in current:
                return False
            state["autoroles"][server_id] = [item for item in current if item != role_id]
            return True

        try:
            removed = _change_state(remove_role)
        except Exception:
            await interaction.reply("No se pudo guardar la configuración de autorroles.", private=True)
            return
        await interaction.reply(
            "Se retiró ese autorrol. Los miembros actuales conservan el rol."
            if removed else "Ese rol no estaba configurado como autorrol.",
            private=True,
        )

    @bot.command("autorole-list", "Muestra los roles que se asignan automáticamente al entrar")
    async def autorole_list(interaction):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        state = _read_state()
        role_ids = state["autoroles"].get(server_id, [])
        names = [name for role_id in role_ids if (name := _role_name(bot, server_id, str(role_id)))]
        if not names:
            await interaction.reply("Este servidor no tiene autorroles configurados.", private=True)
            return
        await interaction.reply("**Autorroles para nuevos miembros**\n" + "\n".join(f"• {name}" for name in names), private=True)

    @bot.on("MEMBER_JOIN")
    async def assign_join_roles(event):
        if isinstance(event, Mapping):
            await _assign_autoroles(bot, event)

    @bot.command(
        "counter",
        "Crea y administra canales de estadísticas del servidor",
        options=[
            {"name": "action", "about": "Crear, editar, listar, eliminar o actualizar contadores", "kind": "text", "required": True,
             "choices": ["create", "edit", "list", "delete", "refresh"]},
            {"name": "kind", "about": "Dato que mostrará el contador", "kind": "text", "required": False,
             "choices": ["members", "people", "bots", "channels", "roles", "role"]},
            {"name": "label", "about": "Etiqueta que aparecerá antes de la cifra", "kind": "text", "required": False},
            {"name": "channel_type", "about": "Tipo de canal nuevo", "kind": "text", "required": False,
             "choices": ["text", "voice", "forum"]},
            {"name": "channel", "about": "Canal de contador que quieres editar o eliminar", "kind": "channel", "required": False},
            {"name": "role", "about": "Rol cuyos miembros contará el canal", "kind": "role", "required": False},
        ],
    )
    async def counter(interaction, action, kind=None, label=None, channel_type=None, channel=None, role=None):
        server_id = await _authorise_counter(interaction)
        if not server_id:
            return
        action_raw = str(action or "").strip().casefold()
        action = {"create": "crear", "edit": "editar", "list": "listar", "delete": "eliminar", "refresh": "actualizar"}.get(action_raw, action_raw)
        kind_map = {
            "members": "members", "miembros": "members",
            "people": "humans", "personas": "humans",
            "bots": "bots", "channels": "channels", "canales": "channels",
            "roles": "roles", "role": "role", "rol": "role",
        }
        state = _read_state()
        records = [
            item for item in state["counters"]
            if isinstance(item, Mapping) and str(item.get("server_id")) == server_id
        ]
        if action == "listar":
            if not records:
                await interaction.reply("Este servidor todavía no tiene contadores configurados.", private=True)
                return
            server = _cached_server(bot, server_id)
            channel_names = {
                str(item.get("id")): str(item.get("name") or item.get("id"))
                for item in (server.get("channels", []) if isinstance(server, Mapping) else [])
                if isinstance(item, Mapping) and item.get("id")
            }
            lines = [
                f"• {channel_names.get(str(item.get('channel_id')), str(item.get('channel_id')))} · "
                f"{item.get('label') or _COUNTERS.get(str(item.get('kind')), ('', 'Contador'))[1]} · {item.get('kind')}"
                for item in records
            ]
            await interaction.reply("**Contadores activos**\n" + "\n".join(lines), private=True)
            return
        if action == "actualizar":
            await interaction.wait(content="Actualizando las cifras de los contadores…", private=True)
            result = await _refresh_server_counters(bot, server_id)
            await interaction.edit(
                f"Actualización completada: {result['updated']} actualizados, {result['unchanged']} sin cambios, "
                f"{result['unavailable']} sin datos y {result['failed']} errores."
            )
            return

        channel_id = extract_option_id(channel)
        if action == "crear":
            kind_value = kind_map.get(str(kind or "").strip().casefold())
            label_value = str(label or "").replace(":", "").strip()[:70]
            channel_kind = str(channel_type or "text").strip().casefold()
            role_id = extract_option_id(role)
            if not kind_value or not label_value:
                await interaction.reply("Para crear un contador indica el tipo de dato y la etiqueta. El canal se creará automáticamente.", private=True)
                return
            if channel_kind not in {"text", "voice", "forum"}:
                await interaction.reply("El tipo de canal debe ser text, voice o forum.", private=True)
                return
            if kind_value == "role":
                server = _cached_server(bot, server_id)
                role_ids = {
                    str(item.get("id")) for item in (server.get("roles", []) if isinstance(server, Mapping) else [])
                    if isinstance(item, Mapping) and item.get("id")
                }
                if not role_id or role_id not in role_ids or role_id == server_id:
                    await interaction.reply("Para el contador por rol selecciona un rol válido de este servidor.", private=True)
                    return
            elif role_id:
                await interaction.reply("El campo de rol solo se utiliza cuando el tipo de contador es «rol».", private=True)
                return
            await interaction.wait(content="Creando un canal nuevo para el contador…", private=True)
            try:
                _ok, message, _new_channel_id = await _create_counter_channel(
                    bot, server_id, kind_value, label_value, channel_kind, role_id
                )
                await interaction.edit(message)
            except ApiError as error:
                await interaction.edit(f"Matator rechazó la creación del canal (HTTP {error.status}). Comprueba que Bixie tenga Gestionar canales.")
            except Exception:
                log.exception("Could not create a new counter channel.")
                await interaction.edit("No se pudo crear el canal contador. No se guardó ninguna configuración.")
            return
        if action == "editar":
            existing = next((item for item in records if str(item.get("channel_id")) == channel_id), None)
            if not existing or not channel_id:
                await interaction.reply("Selecciona un canal que ya esté registrado como contador.", private=True)
                return
            next_kind = kind_map.get(str(kind or "").strip().casefold()) if kind else str(existing.get("kind") or "")
            next_role = extract_option_id(role) or (str(existing.get("role_id") or "") or None)
            if next_kind == "role" and not next_role:
                await interaction.reply("Selecciona el rol que quieres contar.", private=True)
                return
            next_label = str(label or existing.get("label") or _COUNTERS.get(next_kind, ("", "Contador"))[1]).replace(":", "").strip()[:70]
            server = _cached_server(bot, server_id)
            selected = next((
                item for item in (server.get("channels", []) if isinstance(server, Mapping) else [])
                if isinstance(item, Mapping) and str(item.get("id")) == channel_id
            ), None)
            if not selected:
                await interaction.reply("No encuentro ese canal en la caché actual de Matator.", private=True)
                return
            await interaction.wait(content="Actualizando la configuración del contador…", private=True)
            try:
                _ok, message = await _apply_counter(
                    bot, server_id, channel_id, next_kind, selected,
                    created_by_bixie=bool(existing.get("created_by_bixie")),
                    label=next_label, role_id=next_role,
                    channel_kind=str(existing.get("channel_kind") or selected.get("kind") or "text"),
                )
                await interaction.edit(message)
            except ApiError as error:
                await interaction.edit(f"Matator rechazó la actualización (HTTP {error.status}).")
            except Exception:
                log.exception("Could not edit counter configuration.")
                await interaction.edit("No se pudo actualizar el contador; se conservaron los ajustes anteriores.")
            return
        if action == "eliminar":
            existing = next((item for item in records if str(item.get("channel_id")) == channel_id), None)
            if not existing or not channel_id:
                await interaction.reply("Selecciona un canal registrado como contador.", private=True)
                return
            original_name = str(existing.get("original_name") or "counter")
            server = _cached_server(bot, server_id)
            channel_record = next((
                item for item in (server.get("channels", []) if isinstance(server, Mapping) else [])
                if isinstance(item, Mapping) and str(item.get("id")) == channel_id
            ), None)
            active_name = str(channel_record.get("name") or "") if isinstance(channel_record, Mapping) else ""
            await interaction.wait(content="Retirando el contador y restaurando el nombre anterior…", private=True)
            try:
                if channel_record:
                    await bot.channels.edit(channel_id, name=original_name)
                try:
                    _change_state(lambda current: current.update({
                        "counters": [
                            item for item in current["counters"]
                            if not (str(item.get("server_id")) == server_id and str(item.get("channel_id")) == channel_id)
                        ]
                    }))
                except Exception:
                    if active_name:
                        await bot.channels.edit(channel_id, name=active_name)
                    raise
                await interaction.edit("Contador retirado. El canal se conservó y recuperó su nombre anterior.")
            except ApiError as error:
                await interaction.edit(f"Matator rechazó la restauración del canal (HTTP {error.status}); el contador sigue registrado.")
            except Exception:
                log.exception("Could not remove a counter.")
                await interaction.edit("No se pudo retirar el contador. Se conservó la configuración anterior.")
            return
        await interaction.reply("Acción no válida. Usa crear, editar, listar, eliminar o actualizar.", private=True)

    @bot.command(
        "counter-setup",
        "Crea un contador activo usando un canal de texto nuevo o existente",
        options=[
            {"name": "channel", "about": "Canal de texto existente (déjalo vacío para abrir el asistente)", "kind": "channel", "required": False},
            {"name": "kind", "about": "Tipo de contador", "kind": "text", "required": False,
             "choices": ["members", "channels", "roles"]},
        ],
    )
    async def counter_setup(interaction, channel=None, kind=None):
        server_id = await _authorise_counter(interaction)
        if not server_id:
            return
        channel_id = extract_option_id(channel)
        kind_raw = str(kind or "").strip().casefold()
        kind = {"miembros": "members", "canales": "channels"}.get(kind_raw, kind_raw)

        if channel is not None or kind:
            if not channel_id or kind not in _COUNTERS:
                await interaction.reply(
                    "Selecciona un canal de texto existente y un tipo de contador, o ejecuta /counter-setup sin opciones para abrir el asistente.",
                    private=True,
                )
                return
            selected = next(
                (item for item in _counter_channels(bot, server_id) if item["id"] == channel_id),
                None,
            )
            if not selected:
                await interaction.reply("Selecciona un canal de texto, anuncios o foro de este servidor de Matator.", private=True)
                return
            await interaction.wait(
                content="Configurando el contador en el canal seleccionado…",
                private=True,
            )
            try:
                ok, message = await _apply_counter(bot, server_id, channel_id, kind, selected)
            except Exception:
                log.exception("Could not configure an existing counter.")
                await interaction.edit("No se pudo configurar el contador. Se conservaron los ajustes anteriores.")
                return
            await interaction.edit(message)
            return

        _prune_counter_drafts()
        token = secrets.token_urlsafe(9)
        _COUNTER_DRAFTS[token] = {
            "created_at": time.monotonic(),
            "user_id": _interaction_user_id(interaction),
            "server_id": server_id,
            "kind": "",
        }
        await interaction.reply(
            "Bixie · Configuración del contador\nElige qué debe contar el canal.",
            menus=[{
                "id": f"bixie_counter_setup_kind:{token}",
                "hint": "Selecciona un tipo de contador",
                "choices": [
                    {"value": "miembros", "label": "👥 Cantidad de miembros"},
                    {"value": "canales", "label": "💬 Cantidad de canales"},
                    {"value": "roles", "label": "🎭 Cantidad de roles"},
                ],
            }],
            private=True,
        )

    @bot.menu("bixie_counter_setup_kind")
    async def choose_counter_kind(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _counter_draft_for(interaction, token)
        if not draft:
            await interaction.reply("La configuración del contador venció o pertenece a otra persona. Ejecuta /counter-setup otra vez.", private=True)
            return
        kind_raw = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        kind = {"miembros": "members", "canales": "channels"}.get(kind_raw, kind_raw)
        if kind not in _COUNTERS:
            await interaction.reply("Selecciona miembros, canales o roles.", private=True)
            return
        if _counter_value(bot, str(draft["server_id"]), kind) is None:
            await interaction.reply(
                "No puedo leer esa cantidad desde la caché de Gateway. Para contar miembros, activa **Miembros del servidor** en el portal de desarrolladores de Matator y reinicia Bixie Matator.",
                private=True,
            )
            return
        draft["kind"] = kind
        draft["created_at"] = time.monotonic()
        try:
            async with chat_input_session(interaction, bot, "Bixie · Crear contador", timeout=120) as session:
                label = await session.ask(
                    f"¿Qué etiqueta debe mostrar el contador de {_COUNTERS[kind][1].casefold()}? El canal se creará automáticamente.",
                    max_length=70,
                )
                await session.say("Creando el canal contador…")
                _ok, message, _channel_id = await _create_counter_channel(
                    bot, str(draft["server_id"]), kind, label, "text"
                )
                _COUNTER_DRAFTS.pop(token, None)
                await bot.messages.send(session.channel_id, message)
        except ChatInputCancelled:
            _COUNTER_DRAFTS.pop(token, None)
            await bot.messages.send(str(getattr(interaction, "channel_id", "") or ""), "Se canceló la configuración del contador.")
        except ChatInputBusy:
            await interaction.reply("Ya hay otra entrada de texto en curso. Termina la anterior e inténtalo de nuevo.", private=True)
        except ChatInputTimeout:
            _COUNTER_DRAFTS.pop(token, None)
            await bot.messages.send(str(getattr(interaction, "channel_id", "") or ""), "La configuración del contador venció.")
        except ChatInputError:
            _COUNTER_DRAFTS.pop(token, None)
            await bot.messages.send(str(getattr(interaction, "channel_id", "") or ""), "No se pudo completar la configuración del contador.")
        except ApiError as error:
            _COUNTER_DRAFTS.pop(token, None)
            await interaction.reply(f"Matator rechazó la creación del canal (HTTP {error.status}). Revisa los permisos de Bixie.", private=True)
        except Exception:
            _COUNTER_DRAFTS.pop(token, None)
            log.exception("Could not create a counter from the setup wizard.")
            await interaction.reply("No se pudo crear el canal contador.", private=True)

    @bot.menu("bixie_counter_setup_mode")
    async def choose_counter_mode(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _counter_draft_for(interaction, token)
        if not draft:
            await interaction.reply("La configuración del contador venció o pertenece a otra persona. Ejecuta /counter-setup otra vez.", private=True)
            return
        mode = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        if mode == "cancel":
            _COUNTER_DRAFTS.pop(token, None)
            await interaction.update("Se canceló la configuración del contador.", menus=[], buttons=[])
            return
        if mode == "create":
            try:
                async with chat_input_session(
                    interaction,
                    bot,
                    "Bixie · Counter Setup\nTell me the name for the new channel. The live count will be added automatically.",
                    timeout=120,
                ) as session:
                    name = await session.ask(
                        "What should the channel be called before the count is added?",
                        max_length=80,
                    )
                    server_id = str(draft["server_id"])
                    await session.say("Creando el canal del contador…")
                    channel_id = ""
                    try:
                        created = await bot.channels.create(server_id, name=name, kind="text")
                        channel_id = str(created.get("id") or "") if isinstance(created, Mapping) else ""
                        if not channel_id:
                            raise RuntimeError("Matator no devolvió el ID del nuevo canal.")
                        selected = {"id": channel_id, "name": name, "kind": "text"}
                        ok, message = await _apply_counter(
                            bot, server_id, channel_id, str(draft["kind"]), selected, created_by_bixie=True
                        )
                        if not ok:
                            await bot.messages.send(session.channel_id, message)
                            _COUNTER_DRAFTS.pop(token, None)
                            return
                    except ApiError as error:
                        log.warning("Matador rejected new counter channel creation (HTTP %s).", error.status)
                        await bot.messages.send(
                            session.channel_id,
                            f"Matator rechazó la creación del canal (HTTP {error.status}). Revisa los permisos del bot en el servidor.",
                        )
                        return
                    except Exception:
                        log.exception("Could not create or configure a new counter channel.")
                        if channel_id:
                            try:
                                await bot.channels.delete(channel_id)
                            except Exception:
                                log.exception("Could not clean up a failed new counter channel.")
                        await bot.messages.send(
                            session.channel_id,
                            "No se pudo crear el canal del contador. No se guardó ninguna configuración.",
                        )
                        return
                    _COUNTER_DRAFTS.pop(token, None)
                    await bot.messages.send(session.channel_id, message)
            except ChatInputCancelled:
                _COUNTER_DRAFTS.pop(token, None)
                await bot.messages.send(str(getattr(interaction, "channel_id", "") or ""), "Se canceló la configuración del contador.")
            except ChatInputBusy as error:
                await interaction.reply("Ya hay otra entrada de texto en curso. Termina la anterior e inténtalo de nuevo.", private=True)
            except ChatInputTimeout:
                _COUNTER_DRAFTS.pop(token, None)
                await bot.messages.send(str(getattr(interaction, "channel_id", "") or ""), "La configuración del contador venció porque no se recibió una respuesta.")
            except ChatInputError as error:
                _COUNTER_DRAFTS.pop(token, None)
                await bot.messages.send(str(getattr(interaction, "channel_id", "") or ""), "La configuración del contador se detuvo. Revisa los datos e inténtalo de nuevo.")
            return
        if mode != "existing":
            await interaction.reply("Selecciona un canal existente, crea uno nuevo o cancela.", private=True)
            return

        channels = _counter_channels(bot, str(draft["server_id"]))
        if not channels:
            await interaction.update(
                "No encontré un canal de texto, anuncios o foro existente. Crea un canal nuevo para el contador.",
                menus=[{
                    "id": f"bixie_counter_setup_mode:{token}",
                    "hint": "Configuración del contador",
                    "choices": [
                        {"value": "create", "label": "Crear un canal nuevo para el contador"},
                        {"value": "cancel", "label": "Cancelar configuración"},
                    ],
                }],
                buttons=[],
            )
            return
        await interaction.update(
            "Choose the channel to rename into a live counter. You can also create a new channel from the actions dropdown.",
            menus=[
                {
                    "id": f"bixie_counter_setup_channel:{token}",
                    "hint": "Selecciona un canal de texto existente",
                    "choices": [{"value": item["id"], "label": f"#{item['name']}"[:80]} for item in channels[:25]],
                },
                {
                    "id": f"bixie_counter_setup_mode:{token}",
                    "hint": "Más opciones de configuración del contador",
                    "choices": [
                        {"value": "create", "label": "Crear un canal nuevo para el contador"},
                        {"value": "cancel", "label": "Cancelar configuración"},
                    ],
                },
            ],
            buttons=[],
        )

    @bot.menu("bixie_counter_setup_channel")
    async def choose_existing_counter_channel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _counter_draft_for(interaction, token)
        if not draft:
            await interaction.reply("La configuración del contador venció o pertenece a otra persona. Ejecuta /counter-setup otra vez.", private=True)
            return
        channel_id = str((getattr(interaction, "values", []) or [""])[0])
        selected = next(
            (item for item in _counter_channels(bot, str(draft["server_id"])) if item["id"] == channel_id),
            None,
        )
        if not selected:
            await interaction.reply("Selecciona un canal de texto compatible de este servidor.", private=True)
            return
        await interaction.wait(
            content="Configurando el contador en el canal seleccionado…",
            update=True,
        )
        try:
            ok, message = await _apply_counter(
                bot, str(draft["server_id"]), channel_id, str(draft["kind"]), selected
            )
        except Exception:
            log.exception("Could not configure a selected counter channel.")
            await interaction.edit(
                "No se pudo configurar el contador. Se conservaron los ajustes anteriores.",
                buttons=[],
                menus=[],
            )
            return
        _COUNTER_DRAFTS.pop(token, None)
        await interaction.edit(message, buttons=[], menus=[])
    @bot.command(
        "counter-remove",
        "Detiene un contador y restaura el nombre anterior del canal",
        options=[{"name": "channel", "about": "Canal cuyo nombre quieres restaurar", "kind": "channel", "required": True}],
    )
    async def counter_remove(interaction, channel):
        server_id = await _authorise_counter(interaction)
        if not server_id:
            return
        channel_id = extract_option_id(channel)
        if not channel_id:
            await interaction.reply("Selecciona un canal válido.", private=True)
            return
        state = _read_state()
        existing = next(
            (
                item for item in state["counters"]
                if str(item.get("server_id")) == server_id
                and str(item.get("channel_id")) == channel_id
            ),
            None,
        )
        if not existing:
            await interaction.reply("Ese canal no está configurado como contador.", private=True)
            return

        original_name = str(existing.get("original_name") or "counter")
        counter_kind = str(existing.get("kind") or "members")
        value = _counter_value(bot, server_id, counter_kind, str(existing.get("role_id") or "") or None)
        old_label = (
            f"{_COUNTERS[counter_kind][0]} {existing.get('label') or _COUNTERS[counter_kind][1]}: {value}"[:100]
            if counter_kind in _COUNTERS and value is not None else None
        )
        await interaction.wait(
            content="Restaurando el nombre anterior y retirando el contador…",
            private=True,
        )
        try:
            await bot.channels.edit(channel_id, name=original_name)
            def remove_counter(current):
                current["counters"] = [
                    item for item in current["counters"]
                    if not (
                        str(item.get("server_id")) == server_id
                        and str(item.get("channel_id")) == channel_id
                    )
                ]
            _change_state(remove_counter)
        except ApiError as error:
            log.warning("Matador rejected counter restoration (HTTP %s) for %s.", error.status, channel_id)
            await interaction.edit(f"Matator rechazó el cambio de nombre del canal (HTTP {error.status}). El contador sigue configurado y puedes volver a intentarlo.")
            return
        except Exception:
            log.exception("No se pudo eliminar el contador por completo.")
            if old_label:
                try:
                    await bot.channels.edit(channel_id, name=old_label)
                except Exception:
                    log.exception("Could not restore the active counter name after removal failed.")
            await interaction.edit("No se pudo eliminar el contador por completo. Se conservó la configuración anterior siempre que fue posible.")
            return
        await interaction.edit("Se eliminó el contador y se restauró el nombre anterior del canal.")

    async def refresh_counter_event(event, *, server_key="server_id"):
        if isinstance(event, Mapping):
            server_id = str(event.get(server_key) or event.get("id") or "")
            if server_id:
                await _refresh_server_counters(bot, server_id)

    @bot.on("MEMBER_JOIN")
    async def update_counters_member_join(event):
        await refresh_counter_event(event)

    @bot.on("MEMBER_LEAVE")
    async def update_counters_member_leave(event):
        await refresh_counter_event(event)

    @bot.on("MEMBER_UPDATE")
    async def update_counters_member_update(event):
        await refresh_counter_event(event)

    @bot.on("CHANNEL_CREATE")
    async def update_counters_channel_create(event):
        await refresh_counter_event(event)

    @bot.on("CHANNEL_DELETE")
    async def update_counters_channel_delete(event):
        await refresh_counter_event(event)

    @bot.on("SERVER_UPDATE")
    async def update_counters_server(event):
        await refresh_counter_event(event, server_key="id")

    @bot.on("READY")
    async def refresh_counters_after_gateway_ready(event):
        state = _read_state()
        server_ids = {
            str(item.get("server_id"))
            for item in state["counters"]
            if isinstance(item, Mapping) and item.get("server_id")
        }
        for server_id in sorted(server_ids):
            await _refresh_server_counters(bot, server_id)

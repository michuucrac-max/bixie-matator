"""Matator channel permission overwrites and category inheritance.

This is deliberately separate from server/member role permissions. It models the
channel table shown in Matator: view, send, history, attachments, reactions,
everyone mentions, message management, channel management and invite creation.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from matador import ApiError, Bot, Permissions

from .roles import (
    ADMIN_PERMISSION,
    MANAGE_ROLES_PERMISSION,
    extract_option_id,
    extract_permission_mask,
    extract_server_id,
)

log = logging.getLogger("bixie_matator.channel_permissions")

MANAGE_CHANNELS_PERMISSION = int(Permissions.MANAGE_CHANNELS)
VIEW_CHANNEL_BIT = int(Permissions.VIEW_CHANNELS)

# The labels and bits correspond to Matador's channel permission table.
CHANNEL_PERMISSION_TABLE: dict[str, tuple[str, int]] = {
    "view_channel": ("Ver canal", int(Permissions.VIEW_CHANNELS)),
    "send_messages": ("Enviar mensajes", int(Permissions.SEND_MESSAGES)),
    "read_history": ("Leer historial", int(Permissions.READ_HISTORY)),
    "attach_files": ("Adjuntar archivos", int(Permissions.ATTACH_FILES)),
    "add_reactions": ("Añadir reacciones", int(Permissions.ADD_REACTIONS)),
    "mention_everyone": ("Mencionar a todos", int(Permissions.MENTION_EVERYONE)),
    "manage_messages": ("Gestionar mensajes", int(Permissions.MANAGE_MESSAGES)),
    "manage_channel": ("Gestionar canal", int(Permissions.MANAGE_CHANNELS)),
    "create_invites": ("Crear invitaciones", int(Permissions.CREATE_INVITES)),
}

_ACTIONS = [
    "list", "status", "set", "private", "allow-role",
    "remove-role", "public", "sync-category", "unsync-category",
]
_ACTION_CHOICES = [
    "consultar", "estado", "cambiar", "privatizar", "autorizar-rol",
    "retirar-rol", "hacer-publico", "sincronizar-categoria", "dejar-de-sincronizar",
]
_STATE_LOCK = threading.RLock()


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "channel-permissions.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "private_channels": {}, "synced_channels": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read channel permission state.")
        raise RuntimeError("The saved channel permission settings could not be read.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("The saved channel permission settings have an unsupported format.")
    if not isinstance(state.get("private_channels"), dict):
        raise RuntimeError("The saved private-channel map is invalid.")
    if not isinstance(state.get("synced_channels"), dict):
        raise RuntimeError("The saved category-sync map is invalid.")
    return state


def _read_state() -> dict[str, Any]:
    with _STATE_LOCK:
        return _read_state_unlocked()


def _change_state(change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        result = change(state)
        path = _state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(
            json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(temporary, path)
        return result


def _server_cache(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if isinstance(server, Mapping):
        return server
    servers = getattr(cache, "servers", None)
    server = servers.get(server_id) if isinstance(servers, Mapping) else None
    return server if isinstance(server, Mapping) else None


def _channel_record(bot: Any, server_id: str, channel_id: str) -> Mapping[str, Any] | None:
    server = _server_cache(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    for channel in channels if isinstance(channels, list) else []:
        if isinstance(channel, Mapping) and str(channel.get("id") or "") == channel_id:
            return channel
    return None


def _role_record(bot: Any, server_id: str, role_id: str) -> Mapping[str, Any] | None:
    server = _server_cache(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    if role_id == server_id:
        return {"id": server_id, "name": "@everyone"}
    for role in roles if isinstance(roles, list) else []:
        if isinstance(role, Mapping) and str(role.get("id") or "") == role_id:
            return role
    return None


def _channel_overwrites(channel: Mapping[str, Any]) -> list[dict[str, Any]]:
    values = channel.get("overwrites", [])
    if not isinstance(values, list):
        return []
    result = []
    for item in values:
        if not isinstance(item, Mapping):
            continue
        target = str(item.get("target") or "")
        if not target:
            continue
        try:
            allow = int(item.get("allow") or 0)
            deny = int(item.get("deny") or 0)
        except (TypeError, ValueError):
            continue
        result.append({
            "target": target,
            "member": bool(item.get("member", False)),
            "allow": allow,
            "deny": deny,
        })
    return result


def _overwrite_for(
    overwrites: list[Mapping[str, Any]],
    target: str,
    *,
    member: bool = False,
) -> Mapping[str, Any] | None:
    return next(
        (
            item for item in overwrites
            if str(item.get("target") or "") == target
            and bool(item.get("member", False)) is member
        ),
        None,
    )


def _key(target: str, member: bool) -> str:
    return ("member:" if member else "role:") + target


def _parse_masks(overwrite: Mapping[str, Any] | None) -> tuple[int, int]:
    if not overwrite:
        return 0, 0
    return int(overwrite.get("allow") or 0), int(overwrite.get("deny") or 0)


async def _write_overwrite(
    bot: Any,
    channel_id: str,
    target: str,
    *,
    member: bool,
    allow: int,
    deny: int,
    existed: bool,
    remove_if_empty: bool = True,
) -> None:
    if allow == 0 and deny == 0 and remove_if_empty:
        if existed:
            await bot.channels.delete_overwrite(channel_id, target)
        return
    await bot.channels.set_overwrite(
        channel_id,
        target,
        member=member,
        allow=Permissions(allow),
        deny=Permissions(deny),
    )


async def _rollback_overwrites(bot: Any, channel_id: str, changes: list[dict[str, Any]]) -> None:
    for item in reversed(changes):
        try:
            if item["existed"]:
                await _write_overwrite(
                    bot,
                    channel_id,
                    item["target"],
                    member=item["member"],
                    allow=item["allow"],
                    deny=item["deny"],
                    existed=True,
                    remove_if_empty=False,
                )
            else:
                await bot.channels.delete_overwrite(channel_id, item["target"])
        except Exception:
            log.exception(
                "Could not roll back channel overwrite for target %s on channel %s.",
                item["target"],
                channel_id,
            )


def _permission_state(allow: int, deny: int, bit: int) -> str:
    if allow & bit:
        return "PERMITIR"
    if deny & bit:
        return "DENEGAR"
    return "HEREDAR"


def _channel_label(channel: Mapping[str, Any]) -> str:
    name = str(channel.get("name") or channel.get("id") or "channel").strip()
    kind = str(channel.get("kind") or "text").casefold()
    prefix = "📁" if kind == "category" else "#"
    return f"{prefix}{name[:80]}"


def _authorise(interaction: Any) -> str | None:
    data = getattr(interaction, "data", None)
    data = data if isinstance(data, Mapping) else {}
    server_id = extract_server_id(data)
    permissions = extract_permission_mask(data)
    if not server_id or permissions is None:
        return None
    if not permissions & (ADMIN_PERMISSION | MANAGE_CHANNELS_PERMISSION):
        return None
    return server_id


def _backup_item(
    target: str,
    *,
    member: bool,
    existed: bool,
    allow: int = 0,
    deny: int = 0,
) -> dict[str, Any]:
    return {
        "target": target,
        "member": member,
        "existed": existed,
        "allow": allow,
        "deny": deny,
    }

def _private_backup_item(
    target: str,
    *,
    member: bool,
    existed: bool,
    allow: int = 0,
    deny: int = 0,
) -> dict[str, Any]:
    """Keep only the pre-private View channel state, preserving later edits to other bits."""
    return {
        "target": target,
        "member": member,
        "existed": existed,
        "allow": allow & VIEW_CHANNEL_BIT,
        "deny": deny & VIEW_CHANNEL_BIT,
    }


def _display_table(
    overwrites: list[Mapping[str, Any]],
    target: str,
    *,
    member: bool = False,
) -> list[str]:
    overwrite = _overwrite_for(overwrites, target, member=member)
    allow, deny = _parse_masks(overwrite)
    return [
        f"• {label}: **{_permission_state(allow, deny, bit)}**"
        for _name, (label, bit) in CHANNEL_PERMISSION_TABLE.items()
    ]


async def _copy_category_overwrites(
    bot: Any,
    server_id: str,
    category_id: str,
    channel_id: str,
) -> None:
    category = _channel_record(bot, server_id, category_id)
    channel = _channel_record(bot, server_id, channel_id)
    if not category or not channel:
        raise RuntimeError("La categoría o el canal secundario no está en la caché actual de Matator.")
    if str(category.get("kind") or "").casefold() != "category":
        raise ValueError("El canal superior no es una categoría de Matator.")

    desired = _channel_overwrites(category)
    current = _channel_overwrites(channel)
    desired_keys = {_key(item["target"], item["member"]) for item in desired}
    current_map = {_key(item["target"], item["member"]): item for item in current}
    changed: list[dict[str, Any]] = []

    try:
        for item in desired:
            current_item = current_map.get(_key(item["target"], item["member"]))
            if current_item and (
                current_item["allow"] == item["allow"]
                and current_item["deny"] == item["deny"]
            ):
                continue
            changed.append(_backup_item(
                item["target"],
                member=item["member"],
                existed=current_item is not None,
                allow=current_item["allow"] if current_item else 0,
                deny=current_item["deny"] if current_item else 0,
            ))
            await _write_overwrite(
                bot,
                channel_id,
                item["target"],
                member=item["member"],
                allow=item["allow"],
                deny=item["deny"],
                existed=current_item is not None,
                remove_if_empty=False,
            )

        for key, item in current_map.items():
            if key in desired_keys:
                continue
            changed.append(_backup_item(
                item["target"],
                member=item["member"],
                existed=True,
                allow=item["allow"],
                deny=item["deny"],
            ))
            await bot.channels.delete_overwrite(channel_id, item["target"])
    except Exception:
        await _rollback_overwrites(bot, channel_id, changed)
        raise


async def _sync_children_for_category(bot: Any, server_id: str, category_id: str) -> int:
    state = _read_state()
    children = [
        str(channel_id)
        for channel_id, record in state["synced_channels"].items()
        if isinstance(record, Mapping)
        and str(record.get("server_id") or "") == server_id
        and str(record.get("category_id") or "") == category_id
    ]
    updated = 0
    for channel_id in children:
        try:
            await _copy_category_overwrites(bot, server_id, category_id, channel_id)
            updated += 1
        except Exception:
            log.exception(
                "Could not propagate category permissions to child channel %s.",
                channel_id,
            )
    return updated


async def _apply_private_channel(
    bot: Any,
    server_id: str,
    channel_id: str,
    channel: Mapping[str, Any],
    role_id: str,
) -> None:
    state = _read_state()
    saved = state["private_channels"].get(channel_id)
    if isinstance(saved, Mapping) and str(saved.get("server_id") or "") == server_id:
        backup = [dict(item) for item in saved.get("backup", []) if isinstance(item, Mapping)]
        allowed_roles = list(map(str, saved.get("allowed_roles", [])))
    else:
        backup = []
        allowed_roles = []

    if role_id not in allowed_roles:
        allowed_roles.append(role_id)

    backups_by_key = {
        _key(str(item["target"]), bool(item["member"])): item
        for item in backup
        if item.get("target") is not None
    }
    overwrites = _channel_overwrites(channel)
    current_by_key = {
        _key(item["target"], item["member"]): item
        for item in overwrites
    }
    updates: dict[str, dict[str, Any]] = {}

    def preserve_and_queue(
        target: str,
        member: bool,
        allow: int,
        deny: int,
        existed: bool,
        *,
        original_allow: int | None = None,
        original_deny: int | None = None,
    ) -> None:
        key = _key(target, member)
        if key not in backups_by_key:
            snapshot = _private_backup_item(
                target,
                member=member,
                existed=existed,
                allow=allow if original_allow is None else original_allow,
                deny=deny if original_deny is None else original_deny,
            )
            backups_by_key[key] = snapshot
        updates[key] = {
            "target": target,
            "member": member,
            "allow": allow,
            "deny": deny,
            "existed": existed,
        }

    # Remove member-specific view overrides so that membership in an explicitly
    # allowed role, rather than a one-off member exception, controls visibility.
    for item in overwrites:
        target = item["target"]
        member = item["member"]
        allow = item["allow"]
        deny = item["deny"]
        original_allow, original_deny = allow, deny
        if member:
            allow &= ~VIEW_CHANNEL_BIT
            deny &= ~VIEW_CHANNEL_BIT
        elif target == server_id:
            allow &= ~VIEW_CHANNEL_BIT
            deny |= VIEW_CHANNEL_BIT
        elif target in allowed_roles:
            allow |= VIEW_CHANNEL_BIT
            deny &= ~VIEW_CHANNEL_BIT
        elif allow & VIEW_CHANNEL_BIT:
            allow &= ~VIEW_CHANNEL_BIT
            deny |= VIEW_CHANNEL_BIT
        else:
            continue
        preserve_and_queue(
            target,
            member,
            allow,
            deny,
            True,
            original_allow=original_allow,
            original_deny=original_deny,
        )

    # The server ID is Matador's @everyone role target.
    everyone_key = _key(server_id, False)
    if everyone_key not in updates:
        existing = current_by_key.get(everyone_key)
        original_allow, original_deny = _parse_masks(existing)
        allow = original_allow & ~VIEW_CHANNEL_BIT
        deny = original_deny | VIEW_CHANNEL_BIT
        preserve_and_queue(
            server_id,
            False,
            allow,
            deny,
            existing is not None,
            original_allow=original_allow,
            original_deny=original_deny,
        )

    # Add explicit view permission for the allowed role.
    allowed_key = _key(role_id, False)
    if allowed_key not in updates:
        existing = current_by_key.get(allowed_key)
        original_allow, original_deny = _parse_masks(existing)
        allow = original_allow | VIEW_CHANNEL_BIT
        deny = original_deny & ~VIEW_CHANNEL_BIT
        preserve_and_queue(
            role_id,
            False,
            allow,
            deny,
            existing is not None,
            original_allow=original_allow,
            original_deny=original_deny,
        )

    changed: list[dict[str, Any]] = []
    try:
        for key, item in updates.items():
            current = current_by_key.get(key)
            changed.append(_backup_item(
                item["target"],
                member=item["member"],
                existed=current is not None,
                allow=int(current.get("allow") or 0) if current else 0,
                deny=int(current.get("deny") or 0) if current else 0,
            ))
            await _write_overwrite(
                bot,
                channel_id,
                item["target"],
                member=item["member"],
                allow=item["allow"],
                deny=item["deny"],
                existed=item["existed"],
                remove_if_empty=True,
            )
    except Exception:
        await _rollback_overwrites(bot, channel_id, changed)
        raise

    def save(state_to_update):
        state_to_update["private_channels"][channel_id] = {
            "server_id": server_id,
            "allowed_roles": allowed_roles,
            "backup": list(backups_by_key.values()),
        }
        state_to_update["synced_channels"].pop(channel_id, None)
    _change_state(save)


async def _allow_private_role(
    bot: Any,
    server_id: str,
    channel_id: str,
    channel: Mapping[str, Any],
    role_id: str,
) -> None:
    state = _read_state()
    private = state["private_channels"].get(channel_id)
    if not isinstance(private, Mapping) or str(private.get("server_id") or "") != server_id:
        raise ValueError("Primero convierte este canal en privado desde el panel de permisos.")
    allowed = list(map(str, private.get("allowed_roles", [])))
    if role_id in allowed:
        raise ValueError("Ese rol ya tiene acceso a este canal privado.")

    backup = [dict(item) for item in private.get("backup", []) if isinstance(item, Mapping)]
    backup_map = {
        _key(str(item["target"]), bool(item["member"])): item
        for item in backup
        if item.get("target") is not None
    }
    overwrites = _channel_overwrites(channel)
    current = _overwrite_for(overwrites, role_id, member=False)
    if _key(role_id, False) not in backup_map:
        allow, deny = _parse_masks(current)
        backup_map[_key(role_id, False)] = _private_backup_item(
            role_id,
            member=False,
            existed=current is not None,
            allow=allow,
            deny=deny,
        )
    allow, deny = _parse_masks(current)
    allow |= VIEW_CHANNEL_BIT
    deny &= ~VIEW_CHANNEL_BIT
    await _write_overwrite(
        bot,
        channel_id,
        role_id,
        member=False,
        allow=allow,
        deny=deny,
        existed=current is not None,
        remove_if_empty=False,
    )
    allowed.append(role_id)

    def save(state_to_update):
        state_to_update["private_channels"][channel_id] = {
            "server_id": server_id,
            "allowed_roles": allowed,
            "backup": list(backup_map.values()),
        }
        state_to_update["synced_channels"].pop(channel_id, None)
    _change_state(save)


async def _remove_private_role(
    bot: Any,
    server_id: str,
    channel_id: str,
    channel: Mapping[str, Any],
    role_id: str,
) -> None:
    state = _read_state()
    private = state["private_channels"].get(channel_id)
    if not isinstance(private, Mapping) or str(private.get("server_id") or "") != server_id:
        raise ValueError("Bixie no administra este canal como privado.")
    allowed = list(map(str, private.get("allowed_roles", [])))
    if role_id not in allowed:
        raise ValueError("Ese rol no está en la lista de acceso de este canal.")

    backup = [dict(item) for item in private.get("backup", []) if isinstance(item, Mapping)]
    backup_map = {
        _key(str(item["target"]), bool(item["member"])): item
        for item in backup
        if item.get("target") is not None
    }
    overwrites = _channel_overwrites(channel)
    current = _overwrite_for(overwrites, role_id, member=False)
    if _key(role_id, False) not in backup_map:
        allow, deny = _parse_masks(current)
        backup_map[_key(role_id, False)] = _private_backup_item(
            role_id,
            member=False,
            existed=current is not None,
            allow=allow,
            deny=deny,
        )
    allow, deny = _parse_masks(current)
    allow &= ~VIEW_CHANNEL_BIT
    deny |= VIEW_CHANNEL_BIT
    await _write_overwrite(
        bot,
        channel_id,
        role_id,
        member=False,
        allow=allow,
        deny=deny,
        existed=current is not None,
        remove_if_empty=False,
    )
    allowed.remove(role_id)

    def save(state_to_update):
        state_to_update["private_channels"][channel_id] = {
            "server_id": server_id,
            "allowed_roles": allowed,
            "backup": list(backup_map.values()),
        }
        state_to_update["synced_channels"].pop(channel_id, None)
    _change_state(save)


async def _restore_public_channel(bot: Any, server_id: str, channel_id: str) -> None:
    state = _read_state()
    private = state["private_channels"].get(channel_id)
    if not isinstance(private, Mapping) or str(private.get("server_id") or "") != server_id:
        raise ValueError("Bixie no administra este canal como privado.")

    backup = [dict(item) for item in private.get("backup", []) if isinstance(item, Mapping)]
    channel = _channel_record(bot, server_id, channel_id)
    if not channel:
        raise ValueError("El canal ya no está disponible en la caché de Matator.")
    current = _channel_overwrites(channel)
    backup_map = {
        _key(str(item["target"]), bool(item["member"])): item
        for item in backup
        if item.get("target") is not None
    }
    current_map = {
        _key(item["target"], item["member"]): item
        for item in current
    }
    all_keys = set(backup_map) | set(current_map)
    try:
        for key in all_keys:
            item = backup_map.get(key)
            current_item = current_map.get(key)
            source = item or current_item
            if not source:
                continue
            target = str(source.get("target") or "")
            member = bool(source.get("member", False))
            current_allow, current_deny = _parse_masks(current_item)
            original_allow = int(item.get("allow") or 0) if item else 0
            original_deny = int(item.get("deny") or 0) if item else 0
            allow = (current_allow & ~VIEW_CHANNEL_BIT) | original_allow
            deny = (current_deny & ~VIEW_CHANNEL_BIT) | original_deny
            existed = bool(item.get("existed")) if item else current_item is not None
            await _write_overwrite(
                bot,
                channel_id,
                target,
                member=member,
                allow=allow,
                deny=deny,
                existed=existed or current_item is not None,
                remove_if_empty=True,
            )
    except Exception:
        log.exception("Could not restore all previous channel visibility rules.")
        raise

    def clear(state_to_update):
        state_to_update["private_channels"].pop(channel_id, None)
        state_to_update["synced_channels"].pop(channel_id, None)
    _change_state(clear)


async def _set_channel_permission(
    bot: Any,
    server_id: str,
    channel_id: str,
    channel: Mapping[str, Any],
    role_id: str,
    permission: str,
    mode: str,
) -> None:
    label, bit = CHANNEL_PERMISSION_TABLE[permission]
    if role_id != server_id and not _role_record(bot, server_id, role_id):
        raise ValueError("Selecciona un rol que exista en este servidor de Matator.")
    overwrites = _channel_overwrites(channel)
    existing = _overwrite_for(overwrites, role_id, member=False)
    allow, deny = _parse_masks(existing)
    if mode == "allow":
        allow |= bit
        deny &= ~bit
    elif mode == "deny":
        allow &= ~bit
        deny |= bit
    elif mode == "inherit":
        allow &= ~bit
        deny &= ~bit
    else:
        raise ValueError("Selecciona el modo permitir, denegar o heredar.")

    private = _read_state()["private_channels"].get(channel_id)
    private_update = None
    if permission == "view_channel" and isinstance(private, Mapping):
        if role_id == server_id:
            raise ValueError("Usa la acción hacer_publico o privatizar para cambiar la visibilidad de @everyone en un canal privado administrado.")
        allowed = list(map(str, private.get("allowed_roles", [])))
        if mode == "allow" and role_id not in allowed:
            allowed.append(role_id)
        elif mode != "allow" and role_id in allowed:
            allowed.remove(role_id)
        backup = [dict(item) for item in private.get("backup", []) if isinstance(item, Mapping)]
        backup_map = {
            _key(str(item["target"]), bool(item["member"])): item
            for item in backup
            if item.get("target") is not None
        }
        target_key = _key(role_id, False)
        if target_key not in backup_map:
            backup_map[target_key] = _private_backup_item(
                role_id,
                member=False,
                existed=existing is not None,
                allow=_parse_masks(existing)[0],
                deny=_parse_masks(existing)[1],
            )
        private_update = {
            "allowed_roles": allowed,
            "backup": list(backup_map.values()),
        }

    await _write_overwrite(
        bot,
        channel_id,
        role_id,
        member=False,
        allow=allow,
        deny=deny,
        existed=existing is not None,
        remove_if_empty=True,
    )
    def persist(state):
        state["synced_channels"].pop(channel_id, None)
        if private_update is not None:
            current_private = state["private_channels"].get(channel_id)
            if isinstance(current_private, dict):
                current_private.update(private_update)
    _change_state(persist)


def register_channel_permission_commands(bot: Bot, *, expose_legacy_command: bool = False) -> None:
    """Register category-sync events; channel management is exposed in /dashboard.

    The standalone slash command is retained only as an explicit compatibility
    opt-in for migration tests or deployments that still need the old interface.
    """
    command_decorator = (
        bot.command
        if expose_legacy_command
        else lambda *args, **kwargs: (lambda handler: handler)
    )

    @command_decorator(
        "channel-permissions",
        "Consulta y cambia permisos por canal, acceso privado por roles y herencia de categorías",
        options=[
            {
                "name": "action",
                "about": "Consultar, cambiar permisos, privatizar, restaurar y sincronizar categorías",
                "kind": "text",
                "required": True,
                "choices": _ACTION_CHOICES,
            },
            {"name": "channel", "about": "Canal o categoría cuyos permisos quieres modificar", "kind": "channel", "required": True},
            {"name": "role", "about": "Rol al que se aplicará el cambio o el acceso privado", "kind": "role"},
            {
                "name": "permission",
                "about": "Permiso que quieres modificar",
                "kind": "text",
                "choices": [
                    "ver_canal", "enviar_mensajes", "leer_historial", "adjuntar_archivos",
                    "anadir_reacciones", "mencionar_a_todos", "gestionar_mensajes",
                    "gestionar_canal", "crear_invitaciones",
                ],
            },
            {
                "name": "mode",
                "about": "Permitir, denegar o heredar este permiso",
                "kind": "text",
                "choices": ["permitir", "denegar", "heredar"],
            },
        ],
    )
    async def channel_permissions(interaction, action, channel=None, role=None, permission=None, mode=None):
        server_id = _authorise(interaction)
        if not server_id:
            await interaction.reply(
                "Necesitas un servidor Matator verificado y el permiso Administrador o Gestionar canales.",
                private=True,
            )
            return
        channel_id = extract_option_id(channel)
        if not channel_id:
            await interaction.reply("Selecciona un canal o categoría de este servidor de Matator.", private=True)
            return
        channel_record = _channel_record(bot, server_id, channel_id)
        if not channel_record:
            await interaction.reply("Ese canal no pertenece a la caché actual de este servidor de Matator.", private=True)
            return
        action_raw = str(action or "").strip().casefold()
        action_value = {
            "consultar": "list", "estado": "status", "cambiar": "set",
            "privatizar": "private", "autorizar-rol": "allow-role",
            "retirar-rol": "remove-role", "hacer-publico": "public",
            "sincronizar-categoria": "sync-category",
            "dejar-de-sincronizar": "unsync-category",
        }.get(action_raw, action_raw)
        if action_value not in _ACTIONS:
            await interaction.reply("Selecciona una acción válida para los permisos del canal.", private=True)
            return

        if action_value == "list":
            rows = [
                f"• `{key}` — {label}"
                for key, (label, _bit) in CHANNEL_PERMISSION_TABLE.items()
            ]
            await interaction.reply(
                f"**Tabla de permisos del canal · {_channel_label(channel_record)}**\n"
                + "\n".join(rows)
                + "\n\nPara modificar una regla, selecciona un rol, permiso y modo. "
                "Sin seleccionar un rol, la regla se aplica a @everyone.",
                private=True,
            )
            return

        if action_value == "status":
            role_id = extract_option_id(role) or server_id
            role_record = _role_record(bot, server_id, role_id)
            if not role_record:
                await interaction.reply("Selecciona un rol que exista en este servidor de Matator.", private=True)
                return
            target_name = str(role_record.get("name") or "@everyone")[:70]
            rows = _display_table(_channel_overwrites(channel_record), role_id)
            private = _read_state()["private_channels"].get(channel_id)
            sync = _read_state()["synced_channels"].get(channel_id)
            notes = []
            if isinstance(private, Mapping):
                names = []
                for allowed_id in private.get("allowed_roles", []):
                    record = _role_record(bot, server_id, str(allowed_id))
                    names.append(str(record.get("name") if record else allowed_id))
                notes.append("Canal privado · roles autorizados: " + (", ".join(names) or "ninguno"))
            if isinstance(sync, Mapping):
                category = _channel_record(bot, server_id, str(sync.get("category_id") or ""))
                notes.append("Sincronizado con la categoría " + (_channel_label(category) if category else str(sync.get("category_id"))))
            await interaction.reply(
                f"**Permisos del canal · {_channel_label(channel_record)}**\n"
                f"Rol: **{target_name}**\n"
                + "\n".join(rows)
                + (("\n\n" + "\n".join(notes)) if notes else ""),
                private=True,
            )
            return

        if action_value == "set":
            role_id = extract_option_id(role) or server_id
            if role_id != server_id and not _role_record(bot, server_id, role_id):
                await interaction.reply("Selecciona un rol que exista en este servidor de Matator.", private=True)
                return
            permission_raw = str(permission or "").strip().casefold()
            permission_key = {
                "ver_canal": "view_channel", "enviar_mensajes": "send_messages",
                "leer_historial": "read_history", "adjuntar_archivos": "attach_files",
                "anadir_reacciones": "add_reactions", "añadir_reacciones": "add_reactions",
                "mencionar_a_todos": "mention_everyone", "gestionar_mensajes": "manage_messages",
                "gestionar_canal": "manage_channel", "crear_invitaciones": "create_invites",
            }.get(permission_raw, permission_raw)
            mode_raw = str(mode or "").strip().casefold()
            mode_value = {"permitir": "allow", "denegar": "deny", "heredar": "inherit"}.get(mode_raw, mode_raw)
            if permission_key not in CHANNEL_PERMISSION_TABLE or mode_value not in {"allow", "deny", "inherit"}:
                await interaction.reply(
                    "Selecciona un permiso de la lista y elige permitir, denegar o heredar.",
                    private=True,
                )
                return
            await interaction.wait(content="Actualizando los permisos del canal…", private=True)
            try:
                await _set_channel_permission(
                    bot, server_id, channel_id, channel_record, role_id, permission_key, mode_value
                )
            except ApiError as error:
                log.warning("Matador rejected channel permission update (HTTP %s).", error.status)
                await interaction.edit(f"Matator rechazó la actualización de permisos del canal (HTTP {error.status}).")
                return
            except Exception as error:
                log.exception("Could not update a Matator channel permission.")
                await interaction.edit(str(error) or "No se pudieron actualizar los permisos del canal.")
                return
            target = _role_record(bot, server_id, role_id)
            target_name = str(target.get("name") or "@everyone") if target else "@everyone"
            label = CHANNEL_PERMISSION_TABLE[permission_key][0]
            await interaction.edit(f"**{label}** para **{target_name}** ahora está en modo **{ {'allow': 'PERMITIR', 'deny': 'DENEGAR', 'inherit': 'HEREDAR'}.get(mode_value, mode_value.upper()) }** en {_channel_label(channel_record)}.")
            return

        if action_value in {"private", "allow-role", "remove-role"}:
            role_id = extract_option_id(role)
            if not role_id or not _role_record(bot, server_id, role_id) or role_id == server_id:
                await interaction.reply("Selecciona un rol existente distinto de @everyone para el acceso privado.", private=True)
                return
            await interaction.wait(content="Actualizando el acceso al canal privado…", private=True)
            try:
                if action_value == "private":
                    await _apply_private_channel(bot, server_id, channel_id, channel_record, role_id)
                    result_text = "El canal ahora es privado. Solo los roles autorizados podrán verlo (los administradores pueden conservar el acceso)."
                elif action_value == "allow-role":
                    await _allow_private_role(bot, server_id, channel_id, channel_record, role_id)
                    result_text = "El rol seleccionado ya puede ver este canal privado."
                else:
                    await _remove_private_role(bot, server_id, channel_id, channel_record, role_id)
                    result_text = "Se retiró el rol seleccionado de la lista de acceso del canal privado."
            except ApiError as error:
                log.warning("Matador rejected private channel access update (HTTP %s).", error.status)
                await interaction.edit(f"Matator rechazó la actualización del canal privado (HTTP {error.status}).")
                return
            except Exception as error:
                log.exception("Could not update private Matator channel access.")
                await interaction.edit("Bixie no pudo completar la actualización del canal privado. Revisa los permisos del canal antes de volver a intentarlo.")
                return
            await interaction.edit(result_text)
            return

        if action_value == "public":
            await interaction.wait(content="Restaurando la visibilidad del canal…", private=True)
            try:
                await _restore_public_channel(bot, server_id, channel_id)
            except ApiError as error:
                log.warning("Matador rejected public channel restore (HTTP %s).", error.status)
                await interaction.edit(f"Matator rechazó la restauración de la visibilidad pública (HTTP {error.status}).")
                return
            except Exception as error:
                log.exception("Could not restore previous public channel permissions.")
                await interaction.edit(str(error) or "No se pudo restaurar el estado de permisos anterior del canal.")
                return
            await interaction.edit("Se restauraron las reglas de visibilidad anteriores y se eliminó la lista de acceso privado.")
            return

        if action_value == "sync-category":
            parent_id = str(channel_record.get("parent_id") or "")
            category = _channel_record(bot, server_id, parent_id) if parent_id else None
            if not category or str(category.get("kind") or "").casefold() != "category":
                await interaction.reply("Este canal no está dentro de una categoría disponible en la caché, así que no hay permisos que sincronizar.", private=True)
                return
            if channel_id in _read_state()["private_channels"]:
                await interaction.reply("Restaura primero la visibilidad anterior del canal antes de sincronizarlo con una categoría.", private=True)
                return
            await interaction.wait(content="Sincronizando los permisos del canal con su categoría…", private=True)
            try:
                await _copy_category_overwrites(bot, server_id, parent_id, channel_id)
                _change_state(lambda state: state["synced_channels"].update({
                    channel_id: {"server_id": server_id, "category_id": parent_id},
                }))
            except ApiError as error:
                log.warning("Matador rejected category permission sync (HTTP %s).", error.status)
                await interaction.edit(f"Matator rechazó la sincronización de permisos de categoría (HTTP {error.status}).")
                return
            except Exception as error:
                log.exception("Could not sync child channel permissions with its category.")
                await interaction.edit("No se pudieron sincronizar los permisos de la categoría. Revisa el acceso del bot e inténtalo de nuevo.")
                return
            await interaction.edit("El canal ahora sigue los permisos de su categoría. Los cambios de la categoría se copiarán cuando Matator notifique su actualización.")
            return

        if action_value == "unsync-category":
            existed = channel_id in _read_state()["synced_channels"]
            _change_state(lambda state: state["synced_channels"].pop(channel_id, None))
            await interaction.reply(
                "Se desactivó la sincronización. Los permisos actuales del canal no cambiaron."
                if existed else "Este canal no estaba registrado para sincronizarse con una categoría.",
                private=True,
            )
            return

    @bot.on("CHANNEL_CREATE")
    async def on_channel_change(event):
        if not isinstance(event, Mapping):
            return
        category_id = str(event.get("id") or event.get("channel_id") or "")
        server_id = str(event.get("server_id") or "")
        state = _read_state()
        if not category_id:
            return
        if server_id:
            matched = any(
                isinstance(record, Mapping)
                and str(record.get("server_id") or "") == server_id
                and str(record.get("category_id") or "") == category_id
                for record in state["synced_channels"].values()
            )
            if matched:
                count = await _sync_children_for_category(bot, server_id, category_id)
                if count:
                    log.info("Updated %s child channels after category %s changed.", count, category_id)
            return
        # Some Gateway snapshots omit server_id; resolve it from the cache.
        servers = getattr(getattr(bot, "cache", None), "servers", None)
        if isinstance(servers, Mapping):
            for cached_server_id in servers:
                cached_id = str(cached_server_id)
                matched = any(
                    isinstance(record, Mapping)
                    and str(record.get("server_id") or "") == cached_id
                    and str(record.get("category_id") or "") == category_id
                    for record in state["synced_channels"].values()
                )
                if matched:
                    count = await _sync_children_for_category(bot, cached_id, category_id)
                    if count:
                        log.info("Updated %s child channels after category %s changed.", count, category_id)
                    break


__all__ = [
    "CHANNEL_PERMISSION_TABLE",
    "MANAGE_CHANNELS_PERMISSION",
    "_apply_private_channel",
    "_copy_category_overwrites",
    "_read_state",
    "register_channel_permission_commands",
]

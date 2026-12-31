"""Safe native channel and role templates for Matator servers.

Templates create ordinary public channels and low-privilege roles only. They do
not create private support channels, edit permission overwrites, or grant staff
and moderation permissions.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from matador import ApiError, Bot

from .roles import (
    ADMIN_PERMISSION,
    MANAGE_ROLES_PERMISSION,
    extract_permission_mask,
    extract_server_id,
    validate_role_permission_mask,
)

MANAGE_CHANNELS_PERMISSION = 1 << 3

_CHANNEL_TEMPLATES: dict[str, list[tuple[str, str]]] = {
    "minimal": [
        ("general", "text"),
        ("announcements", "announcement"),
        ("voice-chat", "voice"),
    ],
    "community": [
        ("welcome", "text"),
        ("announcements", "announcement"),
        ("general", "text"),
        ("introductions", "text"),
        ("media", "text"),
        ("voice-chat", "voice"),
    ],
    "gaming": [
        ("general", "text"),
        ("looking-for-group", "text"),
        ("clips", "text"),
        ("voice-chat", "voice"),
        ("voice-2", "voice"),
    ],
    "support-public": [
        ("help", "text"),
        ("faq", "text"),
        ("support-chat", "text"),
    ],
}

_ROLE_BASE = (
    (1 << 10)  # VIEW_CHANNELS
    | (1 << 11)  # SEND_MESSAGES
    | (1 << 16)  # READ_HISTORY
    | (1 << 19)  # USE_APP_COMMANDS
)
_ROLE_TEMPLATES: dict[str, list[tuple[str, int]]] = {
    "minimal": [
        ("Member", _ROLE_BASE),
    ],
    "community": [
        ("Member", _ROLE_BASE | (1 << 18)),
        ("Community Helper", _ROLE_BASE | (1 << 14) | (1 << 18)),
    ],
    "creator": [
        ("Creator", _ROLE_BASE | (1 << 14) | (1 << 15) | (1 << 18)),
    ],
}


def _server_and_permissions(interaction: Any) -> tuple[str | None, int | None]:
    data = getattr(interaction, "data", None)
    data = data if isinstance(data, Mapping) else {}
    return extract_server_id(data), extract_permission_mask(data)


def _server_cache(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if isinstance(server, Mapping):
        return server
    servers = getattr(cache, "servers", None)
    server = servers.get(server_id) if isinstance(servers, Mapping) else None
    return server if isinstance(server, Mapping) else None


def _existing_names(bot: Any, server_id: str, key: str) -> set[str]:
    server = _server_cache(bot, server_id)
    values = server.get(key, []) if isinstance(server, Mapping) else []
    if not isinstance(values, list):
        return set()
    return {
        str(item.get("name") or "").strip().casefold()
        for item in values
        if isinstance(item, Mapping) and item.get("name")
    }


def _normalise_prefix(value: Any) -> str | None:
    text = str(value or "").strip().casefold()
    if not text:
        return ""
    text = re.sub(r"[^a-z0-9-]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    if not text or len(text) > 16:
        return None
    return text


def _apply_prefix(prefix: str, name: str, *, channel: bool) -> str:
    if not prefix:
        return name
    if channel:
        return f"{prefix}-{name}"[:100]
    return f"{prefix} {name}"[:100]


async def _reply_failure(interaction: Any, message: str) -> None:
    await interaction.reply(message, private=True)


def register_template_commands(bot: Bot) -> None:
    """Register channel-template and role-template as separate Matator commands."""

    @bot.command(
        "channel-template",
        "Crea un conjunto predefinido de canales públicos de Matator",
        options=[
            {"name": "action", "about": "consultar o aplicar", "kind": "text", "required": True},
            {"name": "template", "about": "básico, comunidad, videojuegos o soporte público", "kind": "text"},
            {"name": "prefix", "about": "Prefijo corto opcional para cada canal creado", "kind": "text"},
        ],
    )
    async def channel_template(interaction, action, template=None, prefix=None):
        server_id, permissions = _server_and_permissions(interaction)
        if not server_id:
            await _reply_failure(interaction, "I could not verify the current Matator server context.")
            return
        action_value = str(action or "").strip().casefold()
        if action_value == "list":
            await interaction.reply(
                "**Plantillas de canales**\n"
                "• minimal: general, announcements, voice-chat\n"
                "• community: welcome, announcements, general, introductions, media, voice-chat\n"
                "• gaming: general, looking-for-group, clips, voice-chat, voice-2\n"
                "• support-public: help, faq, support-chat\n\n"
                "All channels are created with Matator's default server permissions. "
                "No private support channel or permission overwrite is created.",
                private=True,
            )
            return
        if action_value != "apply":
            await _reply_failure(interaction, "Choose action consultar o aplicar.")
            return
        if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_CHANNELS_PERMISSION):
            await _reply_failure(interaction, "You need Matator Admin or Manage channels to apply a channel template.")
            return
        template_name = str(template or "").strip().casefold()
        items = _CHANNEL_TEMPLATES.get(template_name)
        if not items:
            await _reply_failure(interaction, "Choose básico, comunidad, videojuegos o soporte público.")
            return
        prefix_value = _normalise_prefix(prefix)
        if prefix_value is None:
            await _reply_failure(interaction, "The prefix must contain 1–16 letters, numbers or hyphens.")
            return

        existing = _existing_names(bot, server_id, "channels")
        planned = [
            (_apply_prefix(prefix_value, name, channel=True), kind)
            for name, kind in items
        ]
        duplicates = [name for name, _ in planned if name.casefold() in existing]
        pending = [(name, kind) for name, kind in planned if name.casefold() not in existing]
        if not pending:
            await interaction.reply(
                "Todos los nombres de canales de esta plantilla ya existen. No se creó nada.",
                private=True,
            )
            return

        await interaction.wait(content=f"Creando {len(pending)} canales de la plantilla {template_name}…", private=True)
        created: list[str] = []
        failed: str | None = None
        for name, kind in pending:
            try:
                await bot.channels.create(server_id, name=name, kind=kind)
            except ApiError as error:
                failed = f"Matador returned HTTP {error.status} while creating {name}."
                break
            except Exception:
                failed = f"Matador could not create {name}; the rest of the template was stopped."
                break
            created.append(name)

        lines = [f"Created: {', '.join(created) if created else 'none'}."]
        if duplicates:
            lines.append(f"Skipped existing: {', '.join(duplicates)}.")
        if failed:
            lines.append(f"Stopped: {failed}")
        lines.append("These are ordinary channels with Matador's default permissions.")
        await interaction.edit("\n".join(lines))

    @bot.command(
        "role-template",
        "Crea roles predefinidos de Matator con permisos limitados",
        options=[
            {"name": "action", "about": "consultar o aplicar", "kind": "text", "required": True},
            {"name": "template", "about": "básico, comunidad o creador", "kind": "text"},
            {"name": "prefix", "about": "Prefijo corto opcional para cada rol nuevo", "kind": "text"},
        ],
    )
    async def role_template(interaction, action, template=None, prefix=None):
        server_id, permissions = _server_and_permissions(interaction)
        if not server_id:
            await _reply_failure(interaction, "I could not verify the current Matator server context.")
            return
        action_value = str(action or "").strip().casefold()
        if action_value == "list":
            await interaction.reply(
                "**Plantillas de roles**\n"
                "• minimal: Member\n"
                "• community: Member, Community Helper\n"
                "• creator: Creator\n\n"
                "Templates only grant ordinary channel, message, history, reaction, embed, "
                "attachment and app-command permissions as needed. They never grant Admin, "
                "Manage server, Manage roles, moderation or channel-management permissions.",
                private=True,
            )
            return
        if action_value != "apply":
            await _reply_failure(interaction, "Choose action consultar o aplicar.")
            return
        if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_ROLES_PERMISSION):
            await _reply_failure(interaction, "You need Matator Admin or Manage roles to apply a role template.")
            return
        template_name = str(template or "").strip().casefold()
        items = _ROLE_TEMPLATES.get(template_name)
        if not items:
            await _reply_failure(interaction, "Choose básico, comunidad o creador.")
            return
        prefix_value = str(prefix or "").strip()
        if prefix_value and (len(prefix_value) > 24 or any(ord(char) < 32 for char in prefix_value)):
            await _reply_failure(interaction, "The role prefix must be 1–24 normal text characters.")
            return

        existing = _existing_names(bot, server_id, "roles")
        planned = [
            (_apply_prefix(prefix_value, name, channel=False), mask)
            for name, mask in items
        ]
        duplicates = [name for name, _ in planned if name.casefold() in existing]
        pending = [(name, mask) for name, mask in planned if name.casefold() not in existing]
        if not pending:
            await interaction.reply(
                "Todos los nombres de roles de esta plantilla ya existen. No se creó nada.",
                private=True,
            )
            return

        await interaction.wait(content=f"Creando {len(pending)} roles de la plantilla {template_name}…", private=True)
        created: list[str] = []
        failed: str | None = None
        for name, mask in pending:
            try:
                safe_mask = validate_role_permission_mask(mask)
                await bot.roles.create(server_id, name=name, permissions=str(safe_mask))
            except ApiError as error:
                failed = f"Matador returned HTTP {error.status} while creating {name}."
                break
            except (ValueError, TypeError):
                failed = f"The permission mask for {name} was rejected; the rest of the template was stopped."
                break
            except Exception:
                failed = f"Matador could not create {name}; the rest of the template was stopped."
                break
            created.append(name)

        lines = [f"Created: {', '.join(created) if created else 'none'}."]
        if duplicates:
            lines.append(f"Skipped existing: {', '.join(duplicates)}.")
        if failed:
            lines.append(f"Stopped: {failed}")
        lines.append("No privileged or moderation permissions were granted.")
        await interaction.edit("\n".join(lines))


__all__ = [
    "MANAGE_CHANNELS_PERMISSION",
    "register_template_commands",
]

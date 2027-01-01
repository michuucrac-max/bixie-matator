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
        ("anuncios", "announcement"),
        ("chat-voz", "voice"),
    ],
    "community": [
        ("bienvenida", "text"),
        ("anuncios", "announcement"),
        ("general", "text"),
        ("presentaciones", "text"),
        ("multimedia", "text"),
        ("chat-voz", "voice"),
    ],
    "gaming": [
        ("general", "text"),
        ("busqueda-de-grupo", "text"),
        ("clips", "text"),
        ("chat-voz", "voice"),
        ("voz-2", "voice"),
    ],
    "support-public": [
        ("ayuda", "text"),
        ("preguntas-frecuentes", "text"),
        ("chat-soporte", "text"),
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
        ("Miembro", _ROLE_BASE),
    ],
    "community": [
        ("Miembro", _ROLE_BASE | (1 << 18)),
        ("Ayudante de comunidad", _ROLE_BASE | (1 << 14) | (1 << 18)),
    ],
    "creator": [
        ("Creador", _ROLE_BASE | (1 << 14) | (1 << 15) | (1 << 18)),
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




async def apply_channel_template(
    bot: Any,
    server_id: str,
    template: str,
    prefix: str | None = None,
) -> dict[str, Any]:
    """Apply a channel template without needing a command interaction."""

    key = {
        "básico": "minimal",
        "basico": "minimal",
        "comunidad": "community",
        "videojuegos": "gaming",
        "soporte público": "support-public",
        "soporte-publico": "support-public",
    }.get(str(template or "").strip().casefold(), str(template or "").strip().casefold())
    items = _CHANNEL_TEMPLATES.get(key)
    if not items:
        raise ValueError("Selecciona básico, comunidad, videojuegos o soporte público.")
    prefix_value = _normalise_prefix(prefix)
    if prefix_value is None:
        raise ValueError("El prefijo debe contener entre 1 y 16 letras, números o guiones.")

    existing = _existing_names(bot, server_id, "channels")
    planned = [
        (_apply_prefix(prefix_value, name, channel=True), kind)
        for name, kind in items
    ]
    duplicates = [name for name, _ in planned if name.casefold() in existing]
    pending = [(name, kind) for name, kind in planned if name.casefold() not in existing]
    created: list[str] = []
    error: str | None = None
    for name, kind in pending:
        try:
            await bot.channels.create(server_id, name=name, kind=kind)
        except ApiError as exc:
            error = f"Matator devolvió HTTP {exc.status} al crear {name}."
            break
        except Exception:
            error = f"Matator no pudo crear {name}; se detuvo el resto de la plantilla."
            break
        created.append(name)
    return {
        "template": key,
        "created": created,
        "duplicates": duplicates,
        "error": error,
    }


async def apply_role_template(
    bot: Any,
    server_id: str,
    template: str,
    prefix: str | None = None,
) -> dict[str, Any]:
    """Apply a low-privilege role template without a command interaction."""

    key = str(template or "").strip().casefold()
    items = _ROLE_TEMPLATES.get(key)
    if not items:
        raise ValueError("Selecciona básico, comunidad o creador.")
    prefix_value = str(prefix or "").strip()
    if prefix_value and (len(prefix_value) > 24 or any(ord(char) < 32 for char in prefix_value)):
        raise ValueError("El prefijo del rol debe tener entre 1 y 24 caracteres de texto normales.")

    existing = _existing_names(bot, server_id, "roles")
    planned = [
        (_apply_prefix(prefix_value, name, channel=False), mask)
        for name, mask in items
    ]
    duplicates = [name for name, _ in planned if name.casefold() in existing]
    pending = [(name, mask) for name, mask in planned if name.casefold() not in existing]
    created: list[str] = []
    error: str | None = None
    for name, mask in pending:
        try:
            safe_mask = validate_role_permission_mask(mask)
            await bot.roles.create(server_id, name=name, permissions=str(safe_mask))
        except ApiError as exc:
            error = f"Matator devolvió HTTP {exc.status} al crear {name}."
            break
        except (ValueError, TypeError):
            error = f"Se rechazó la máscara de permisos para {name}; se detuvo el resto de la plantilla."
            break
        except Exception:
            error = f"Matator no pudo crear {name}; se detuvo el resto de la plantilla."
            break
        created.append(name)
    return {
        "template": key,
        "created": created,
        "duplicates": duplicates,
        "error": error,
    }

def register_template_commands(bot: Bot) -> None:
    """Register channel-template and role-template as separate Matator commands."""

    @bot.command(
        "channel-template",
        "Crea un conjunto predefinido de canales públicos de Matator",
        options=[
            {"name": "action", "about": "list o apply", "kind": "text", "required": True, "choices": ["list", "apply"]},
            {"name": "template", "about": "minimal, community, gaming o support-public", "kind": "text", "choices": ["minimal", "community", "gaming", "support-public"]},
            {"name": "prefix", "about": "Prefijo corto opcional para cada canal creado", "kind": "text"},
        ],
    )
    async def channel_template(interaction, action, template=None, prefix=None):
        server_id, permissions = _server_and_permissions(interaction)
        if not server_id:
            await _reply_failure(interaction, "No pude verificar el servidor actual de Matator.")
            return
        action_raw = str(action or "").strip().casefold()
        action_value = {"consultar": "list", "listar": "list", "aplicar": "apply"}.get(action_raw, action_raw)
        if action_value == "list":
            await interaction.reply(
                "**Plantillas de canales**\n"
                "• básico: general, anuncios, chat-voz\n"
                "• comunidad: bienvenida, anuncios, general, presentaciones, multimedia, chat-voz\n"
                "• videojuegos: general, busqueda-de-grupo, clips, chat-voz, voz-2\n"
                "• soporte-publico: ayuda, preguntas-frecuentes, chat-soporte\n\n"
                "Todos los canales se crean con los permisos predeterminados del servidor Matator. "
                "No se crea ningún canal de soporte privado ni se modifica la herencia de permisos.",
                private=True,
            )
            return
        if action_value != "apply":
            await _reply_failure(interaction, "Selecciona consultar o aplicar.")
            return
        if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_CHANNELS_PERMISSION):
            await _reply_failure(interaction, "Necesitas los permisos Administrador o Gestionar canales de Matator para aplicar una plantilla de canales.")
            return
        template_raw = str(template or "").strip().casefold()
        template_name = {"básico": "minimal", "basico": "minimal", "comunidad": "community", "videojuegos": "gaming", "soporte público": "support-public", "soporte-publico": "support-public", "creador": "creator"}.get(template_raw, template_raw)
        items = _CHANNEL_TEMPLATES.get(template_name)
        if not items:
            await _reply_failure(interaction, "Selecciona básico, comunidad, videojuegos o soporte público.")
            return
        prefix_value = _normalise_prefix(prefix)
        if prefix_value is None:
            await _reply_failure(interaction, "El prefijo debe contener entre 1 y 16 letras, números o guiones.")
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
                failed = f"Matator devolvió HTTP {error.status} al crear {name}."
                break
            except Exception:
                failed = f"Matator no pudo crear {name}; se detuvo el resto de la plantilla."
                break
            created.append(name)

        lines = [f"Creados: {', '.join(created) if created else 'ninguno'}."]
        if duplicates:
            lines.append(f"Ya existían y se omitieron: {', '.join(duplicates)}.")
        if failed:
            lines.append(f"Detenido: {failed}")
        lines.append("Son canales normales con los permisos predeterminados de Matator.")
        await interaction.edit("\n".join(lines))

    @bot.command(
        "role-template",
        "Crea roles predefinidos de Matator con permisos limitados",
        options=[
            {"name": "action", "about": "list o apply", "kind": "text", "required": True, "choices": ["list", "apply"]},
            {"name": "template", "about": "minimal, community o creator", "kind": "text", "choices": ["minimal", "community", "creator"]},
            {"name": "prefix", "about": "Prefijo corto opcional para cada rol nuevo", "kind": "text"},
        ],
    )
    async def role_template(interaction, action, template=None, prefix=None):
        server_id, permissions = _server_and_permissions(interaction)
        if not server_id:
            await _reply_failure(interaction, "No pude verificar el servidor actual de Matator.")
            return
        action_raw = str(action or "").strip().casefold()
        action_value = {"consultar": "list", "listar": "list", "aplicar": "apply"}.get(action_raw, action_raw)
        if action_value == "list":
            await interaction.reply(
                "**Plantillas de roles**\n"
                "• básico: Miembro\n"
                "• comunidad: Miembro, Ayudante de comunidad\n"
                "• creador: Creador\n\n"
                "Las plantillas solo conceden permisos normales de canal, mensajes, historial, reacciones, contenido enriquecido, "
                "archivos adjuntos y comandos de aplicación según corresponda. Nunca conceden permisos de Administrador, "
                "Gestionar servidor, Gestionar roles, moderación o administración de canales.",
                private=True,
            )
            return
        if action_value != "apply":
            await _reply_failure(interaction, "Selecciona consultar o aplicar.")
            return
        if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_ROLES_PERMISSION):
            await _reply_failure(interaction, "Necesitas los permisos Administrador o Gestionar roles de Matator para aplicar una plantilla de roles.")
            return
        template_name = str(template or "").strip().casefold()
        items = _ROLE_TEMPLATES.get(template_name)
        if not items:
            await _reply_failure(interaction, "Selecciona básico, comunidad o creador.")
            return
        prefix_value = str(prefix or "").strip()
        if prefix_value and (len(prefix_value) > 24 or any(ord(char) < 32 for char in prefix_value)):
            await _reply_failure(interaction, "El prefijo del rol debe tener entre 1 y 24 caracteres de texto normales.")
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
                failed = f"Matator devolvió HTTP {error.status} al crear {name}."
                break
            except (ValueError, TypeError):
                failed = f"Se rechazó la máscara de permisos para {name}; se detuvo el resto de la plantilla."
                break
            except Exception:
                failed = f"Matator no pudo crear {name}; se detuvo el resto de la plantilla."
                break
            created.append(name)

        lines = [f"Creados: {', '.join(created) if created else 'ninguno'}."]
        if duplicates:
            lines.append(f"Ya existían y se omitieron: {', '.join(duplicates)}.")
        if failed:
            lines.append(f"Detenido: {failed}")
        lines.append("No se concedieron permisos privilegiados ni de moderación.")
        await interaction.edit("\n".join(lines))


__all__ = [
    "MANAGE_CHANNELS_PERMISSION",
    "apply_channel_template",
    "apply_role_template",
    "register_template_commands",
]

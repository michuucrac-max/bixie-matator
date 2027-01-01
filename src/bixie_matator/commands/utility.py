"""Native utility commands for Bixie on Matador."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
from time import monotonic
from typing import Any

from matador import Bot


_PROCESS_STARTED_AT = monotonic()


def format_uptime(seconds: float) -> str:
    """Format a duration without exposing host or process details."""

    remaining = max(0, int(seconds))
    days, remaining = divmod(remaining, 86_400)
    hours, remaining = divmod(remaining, 3_600)
    minutes, seconds = divmod(remaining, 60)

    units = (
        (days, "día"),
        (hours, "hora"),
        (minutes, "minuto"),
        (seconds, "segundo"),
    )
    parts = [
        f"{value} {name}{'' if value == 1 else 's'}"
        for value, name in units
        if value
    ]
    return ", ".join(parts) if parts else "menos de un segundo"


def _read(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    try:
        return getattr(value, key)
    except (AttributeError, TypeError):
        return default


def _interaction_server_id(interaction: Any) -> str | None:
    server_id = _read(interaction, "server_id") or _read(interaction, "guild_id")
    data = _read(interaction, "data", {}) or {}
    if not server_id and isinstance(data, Mapping):
        server_id = data.get("server_id") or data.get("guild_id")
        nested = data.get("server")
        if not server_id and isinstance(nested, Mapping):
            server_id = nested.get("id")
    return str(server_id).strip() if server_id else None


def _storage_diagnostic() -> str:
    home = Path(os.environ.get("MATATOR_HOME", ".") or ".").expanduser()
    state_dir = home / ".state"
    try:
        if state_dir.exists():
            if not state_dir.is_dir():
                return "revisar: la ubicación de estado no es un directorio"
            if not os.access(state_dir, os.R_OK | os.W_OK):
                return "revisar: faltan permisos de lectura o escritura"
            try:
                file_count = sum(1 for item in state_dir.glob("*.json") if item.is_file())
            except OSError:
                file_count = None
            count_text = f" · {file_count} archivo(s) de estado" if file_count is not None else ""
            return "accesible" + count_text
        if home.is_dir() and os.access(home, os.W_OK):
            return "preparado; se inicializa al guardar la primera configuración"
        return "no accesible; revisa la ruta del disco persistente"
    except OSError:
        return "no se pudo inspeccionar el almacenamiento"


def build_diagnostics_report(bot: Any, interaction: Any = None) -> str:
    """Build a read-only support report without exposing secrets or server identifiers."""
    try:
        sdk = package_version("matador-chat")
    except PackageNotFoundError:
        sdk = "no detectada"

    cache = getattr(bot, "cache", None)
    servers = getattr(cache, "servers", None) if cache is not None else None
    if isinstance(servers, Mapping):
        cache_status = "disponible"
        server_count = str(len(servers))
        server_id = _interaction_server_id(interaction) if interaction is not None else None
        current = None
        if server_id:
            current = servers.get(server_id)
            if not isinstance(current, Mapping):
                current = next(
                    (item for item in servers.values()
                     if isinstance(item, Mapping) and str(item.get("id") or "") == server_id),
                    None,
                )
        if not server_id:
            current_status = "no detectado; ejecuta el comando en un servidor"
        elif not isinstance(current, Mapping):
            current_status = "pendiente de carga en la caché"
        else:
            channels = current.get("channels")
            roles = current.get("roles")
            members = current.get("members")
            channel_count = str(len(channels)) if isinstance(channels, list) else "no disponibles"
            role_count = str(len(roles)) if isinstance(roles, list) else "no disponibles"
            member_count = str(len(members)) if isinstance(members, list) else "no cargados"
            current_status = (
                f"cargado · canales {channel_count} · roles {role_count} · miembros {member_count}"
            )
    else:
        cache_status = "no disponible"
        server_count = "no disponible"
        current_status = "no disponible"

    uptime = format_uptime(monotonic() - _PROCESS_STARTED_AT)
    return "\n".join((
        "**Bixie · Diagnóstico de Matator**",
        f"Python: {sys.version_info.major}.{sys.version_info.minor}",
        f"SDK matador-chat: {sdk}",
        f"Tiempo activo: {uptime}",
        f"Gateway cache: {cache_status}",
        f"Servidores en caché: {server_count}",
        f"Servidor actual: {current_status}",
        f"Almacenamiento: {_storage_diagnostic()}",
        "",
        "Informe de solo lectura. No incluye tokens, IDs, nombres de miembros ni mensajes.",
        "Para soporte, comparte este informe junto con el comando que falló y la hora aproximada.",
    ))


def register_utility_commands(bot: Bot) -> None:
    """Register utility commands supported by the Matador SDK."""

    @bot.command("status", "Muestra el estado actual de Bixie en Matator")
    async def status(interaction):
        uptime = format_uptime(monotonic() - _PROCESS_STARTED_AT)
        await interaction.reply(
            "Bixie está en línea en Matator.\n"
            f"Tiempo activo del proceso: {uptime}.",
            private=True,
        )

    @bot.command("diagnostics", "Genera un informe privado y de solo lectura para soporte")
    async def diagnostics(interaction):
        await interaction.reply(build_diagnostics_report(bot, interaction), private=True)


    @bot.command("server", "Muestra un resumen de solo lectura de este servidor Matator")
    async def server(interaction):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, dict) else {}
        server_id = getattr(interaction, "server_id", None) or data.get("server_id")
        if not server_id and isinstance(data.get("server"), dict):
            server_id = data["server"].get("id")
        if not server_id:
            await interaction.reply("No pude verificar el servidor actual de Matator.", private=True)
            return
        cache = getattr(bot, "cache", None)
        server_data = None
        getter = getattr(cache, "server", None)
        if callable(getter):
            server_data = getter(str(server_id))
        if not isinstance(server_data, dict):
            servers = getattr(cache, "servers", None)
            server_data = servers.get(str(server_id)) if isinstance(servers, dict) else None
        if not isinstance(server_data, dict):
            await interaction.reply(
                "Este servidor no está disponible en la caché actual de Bixie. "
                "Espera a que se cargue la información del servidor e inténtalo de nuevo.",
                private=True,
            )
            return
        channels = server_data.get("channels") or []
        roles = server_data.get("roles") or []
        members = server_data.get("members")
        channel_counts = {}
        for channel in channels if isinstance(channels, list) else []:
            if not isinstance(channel, dict):
                continue
            kind = str(channel.get("kind") or "text").casefold()
            channel_counts[kind] = channel_counts.get(kind, 0) + 1
        channel_summary = ", ".join(
            f"{label}: {channel_counts.get(kind, 0)}"
            for kind, label in (
                ("text", "texto"),
                ("voice", "voz"),
                ("category", "categorías"),
                ("forum", "foros"),
                ("announcement", "anuncios"),
                ("stage", "escenarios"),
            )
            if channel_counts.get(kind, 0)
        ) or "No hay canales en la caché"
        member_summary = (
            str(len(members))
            if isinstance(members, list)
            else "no disponible (activa la opción de miembros del servidor en el portal de desarrolladores)"
        )
        name = str(server_data.get("name") or "Servidor Matator")[:100]
        await interaction.reply(
            f"**{name} · Resumen del servidor**\n"
            f"Canales: {len(channels) if isinstance(channels, list) else 0} ({channel_summary})\n"
            f"Roles: {len(roles) if isinstance(roles, list) else 0}\n"
            f"Miembros en caché: {member_summary}",
            private=True,
        )

    @bot.command("placeholders", "Muestra las variables disponibles en las plantillas de mensajes comunitarios")
    async def placeholders(interaction):
        await interaction.reply(
            "**Variables de mensajes comunitarios**\n"
            "{user} — nombre visible del miembro.\n"
            "{user_id} — ID del miembro en Matator.\n"
            "{server} — nombre del servidor Matator.\n\n"
            "Se admiten en las plantillas nativas de bienvenida y despedida "
            "configuradas con /community-setup. No son variables de Discord.",
            private=True,
        )

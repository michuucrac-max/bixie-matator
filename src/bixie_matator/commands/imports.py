"""Matator-native /import command for Servidor de Discord structure."""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import time
from collections.abc import Mapping
from typing import Any

from matador import ApiError, Bot

from .roles import ADMIN_PERMISSION, extract_permission_mask, extract_server_id
from ..discord_import import DiscordImportError, fetch_discord_snapshot, import_discord_structure
from ..chat_input import ChatInputBusy, ChatInputCancelled, ChatInputError, ChatInputTimeout, chat_input_session


log = logging.getLogger("bixie_matator.imports")

_PENDING_IMPORTS: dict[str, dict[str, Any]] = {}
_PENDING_TTL_SECONDS = 600


def _sort_integer(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _snapshot_digest(snapshot: Mapping[str, Any]) -> str:
    """Hash only imported data, with unordered Discord collections canonicalised.

    Discord cache iteration can return roles or permission overwrites in a
    different order between two reads. Their order is not part of the structure
    copied by this importer; positions and IDs are. Fields that are not imported
    (for example channel topics and role display flags) are deliberately omitted.
    """

    guild = snapshot.get("guild")
    guild_id = str(guild.get("id") or "") if isinstance(guild, Mapping) else ""

    roles = [
        {
            "id": str(role.get("id") or ""),
            "name": role.get("name"),
            "permissions": str(role.get("permissions", "0")),
            "colour": _sort_integer(role.get("colour")),
            "position": _sort_integer(role.get("position")),
            "managed": bool(role.get("managed")),
        }
        for role in snapshot.get("roles", [])
        if isinstance(role, Mapping)
    ]
    roles.sort(key=lambda role: (role["position"], role["id"]))

    channels = []
    for channel in snapshot.get("channels", []):
        if not isinstance(channel, Mapping):
            continue
        channels.append(
            {
                "id": str(channel.get("id") or ""),
                "name": channel.get("name"),
                "type": _sort_integer(channel.get("type")),
                "parent_id": str(channel.get("parent_id") or ""),
                "position": _sort_integer(channel.get("position")),
            }
        )
    channels.sort(key=lambda channel: (channel["position"], channel["id"]))

    importable_structure = {
        "guild_id": guild_id,
        "roles": roles,
        "channels": channels,
    }
    encoded = json.dumps(
        importable_structure,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _prune_pending_imports() -> None:
    now = time.monotonic()
    expired = [
        token for token, item in _PENDING_IMPORTS.items()
        if now - float(item.get("created_at", 0)) > _PENDING_TTL_SECONDS
    ]
    for token in expired:
        _PENDING_IMPORTS.pop(token, None)


async def _destination_server(interaction) -> str | None:
    data = interaction.data if isinstance(interaction.data, Mapping) else {}
    # The pinned SDK exposes server_id as a first-class Interaction attribute.
    # Prefer it over inspecting raw event data, while retaining compatibility
    # with older payloads that only include a nested server reference.
    sdk_server_id = getattr(interaction, "server_id", None)
    server_id = (
        str(sdk_server_id).strip()
        if sdk_server_id is not None and str(sdk_server_id).strip()
        else extract_server_id(data)
    )
    permission_mask = extract_permission_mask(data)

    if not server_id:
        await interaction.reply(
            "Ejecuta /import dentro del servidor Matator que recibirá la estructura importada.",
            private=True,
        )
        return None
    if permission_mask is None or not (permission_mask & ADMIN_PERMISSION):
        await interaction.reply(
            "Necesitas el permiso Administrador de Matator en el servidor de destino para importar su estructura.",
            private=True,
        )
        return None
    return server_id


def _snapshot_counts(snapshot: Mapping[str, Any]) -> dict[str, int]:
    guild_id = str((snapshot.get("guild") or {}).get("id") or "")
    roles = [
        role for role in snapshot.get("roles", [])
        if isinstance(role, Mapping)
        and str(role.get("id") or "") != guild_id
        and not role.get("managed")
    ]
    channels = [
        channel for channel in snapshot.get("channels", [])
        if isinstance(channel, Mapping)
    ]
    categories = [channel for channel in channels if int(channel.get("type", -1)) == 4]
    colour_count = sum(1 for role in roles if int(role.get("colour") or 0) > 0)
    return {
        "roles": len(roles),
        "channels": len(channels),
        "categories": len(categories),
        "colours": colour_count,
    }


def register_import_commands(bot: Bot) -> None:
    """Register Discord import with chat prompts and a dropdown confirmation."""

    def _read(value: Any, key: str, default: Any = None) -> Any:
        if isinstance(value, Mapping):
            return value.get(key, default)
        try:
            return getattr(value, key)
        except (AttributeError, TypeError):
            return default

    @bot.command(
        "import",
        "Importa roles, canales y categorías de Discord sin copiar permisos específicos de los canales",
    )
    async def import_server(interaction):
        destination_id = await _destination_server(interaction)
        if not destination_id:
            return
        channel_id = str(_read(interaction, "channel_id", "") or "")
        try:
            async with chat_input_session(
                interaction,
                bot,
                "Bixie · Importación de servidor de Discord\nTe pediré el enlace de invitación y el ID del servidor, verificaré el origen y después mostraré una vista previa.",
                timeout=240,
            ) as session:
                invite_url = await session.ask(
                    "1/2 · Pega el enlace de invitación del servidor de Discord.",
                    max_length=300,
                )
                source_guild_id = await session.ask(
                    "2/2 · Escribe el ID correspondiente del servidor de Discord.",
                    max_length=30,
                )
                if not invite_url or not source_guild_id:
                    raise ValueError("Se necesitan el enlace de invitación y el ID del servidor de Discord.")

                await session.say("Comprobando la invitación de Discord y el acceso de Bixie al servidor de origen…")
                snapshot = await fetch_discord_snapshot(invite_url, source_guild_id)
                _prune_pending_imports()
                token = secrets.token_urlsafe(9)
                user_id = str(_read(_read(interaction, "user", {}), "id", "") or "")
                _PENDING_IMPORTS[token] = {
                    "created_at": time.monotonic(),
                    "destination_server_id": destination_id,
                    "invite_url": invite_url,
                    "source_guild_id": source_guild_id,
                    "snapshot_digest": _snapshot_digest(snapshot),
                    "user_id": user_id,
                    "channel_id": session.channel_id,
                }
                counts = _snapshot_counts(snapshot)
                source_name = str(snapshot["guild"].get("name") or "Servidor de Discord")
                preview = (
                    f"**Origen:** {source_name}\n"
                    f"**ID del servidor de Discord:** {source_guild_id}\n"
                    "**Destino:** este servidor Matator\n\n"
                    "**Vista previa de la importación**\n"
                    f"• {counts['categories']} categorías\n"
                    f"• {counts['channels'] - counts['categories']} canales\n"
                    f"• {counts['roles']} roles\n"
                    f"• {counts['colours']} colores de roles por traducir\n"
                    "• Permisos por canal: no se importan (se aplican los valores predeterminados de Matator)\n\n"
                    "Bixie verificó que forma parte del servidor de Discord y que tiene permisos de Administrador. "
                    "Los permisos de roles se traducen, pero no se copian las excepciones de permisos específicas de cada canal. "
                    "Los canales y categorías nuevos utilizan los permisos predeterminados de Matator; revísalos antes de abrir el servidor. "
                    "No se copiarán miembros, mensajes ni hilos. El importador recuerda los ID de Matator que crea, "
                    "por lo que volver a ejecutar /import actualiza y reordena esos recursos en lugar de crear un segundo conjunto. "
                    "Los recursos de Matator que no estén relacionados se conservarán."
                )
                await bot.messages.send(
                    session.channel_id,
                    preview,
                    menus=[{
                        "id": f"bixie_import_decision:{token}",
                        "hint": "Confirma o cancela esta importación",
                        "choices": [
                            {"value": "confirm", "label": "Importar estructura"},
                            {"value": "cancel", "label": "Cancelar importación"},
                        ],
                    }],
                )
        except ChatInputCancelled:
            await bot.messages.send(channel_id, "Se canceló la importación de Discord.")
        except ChatInputBusy as error:
            await interaction.reply("Ya hay otra entrada de texto en curso. Termina la anterior e inténtalo de nuevo.", private=True)
        except ChatInputTimeout:
            await bot.messages.send(channel_id, "La configuración de importación de Discord venció porque no se recibió una respuesta.")
        except (ChatInputError, ValueError, DiscordImportError) as error:
            await bot.messages.send(channel_id, "No se pudo continuar con la importación de Discord. Revisa la invitación, el ID y los permisos del servidor.")
        except Exception:
            log.exception("No se pudo preparar la importación del servidor de Discord.")
            await bot.messages.send(channel_id, "No se pudo preparar la vista previa de la importación de Discord. Revisa el registro del proceso de Matator.")

    @bot.menu("bixie_import_decision")
    async def decide_import(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        _prune_pending_imports()
        pending = _PENDING_IMPORTS.get(token)
        if not pending:
            await interaction.reply(
                "La vista previa de esta importación venció. Ejecuta /import otra vez para crear una nueva.",
                private=True,
            )
            return
        user_id = str(_read(_read(interaction, "user", {}), "id", "") or "")
        channel_id = str(_read(interaction, "channel_id", "") or "")
        if pending.get("user_id") != user_id or pending.get("channel_id") != channel_id:
            await interaction.reply(
                "Solo la persona que creó esta vista previa puede confirmarla o cancelarla en el canal original.",
                private=True,
            )
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        if action == "cancel":
            _PENDING_IMPORTS.pop(token, None)
            await interaction.update("Se canceló la importación del servidor de Discord.")
            return
        if action != "confirm":
            await interaction.reply("Selecciona Importar estructura o Cancelar importación en el menú.", private=True)
            return

        destination_id = await _destination_server(interaction)
        if not destination_id:
            return
        if destination_id != pending["destination_server_id"]:
            await interaction.reply(
                "Esta vista previa pertenece a otro servidor Matator. Ejecuta /import en el servidor de destino correcto.",
                private=True,
            )
            return

        # Consume the confirmation before making API calls, preventing duplicate imports.
        _PENDING_IMPORTS.pop(token, None)
        log.info(
            "Import confirmation accepted: Matador destination server ID=%s; Discord source server ID=%s.",
            destination_id,
            pending["source_guild_id"],
        )
        await interaction.wait(content="Comprobando de nuevo el origen de Discord antes de importar…", private=True)
        try:
            latest_snapshot = await fetch_discord_snapshot(
                pending["invite_url"],
                pending["source_guild_id"],
            )
            if _snapshot_digest(latest_snapshot) != pending["snapshot_digest"]:
                await interaction.edit(
                    "La estructura de Discord cambió después de crear la vista previa. No se importó nada. Ejecuta /import otra vez para revisar la versión actual."
                )
                return
            report = await import_discord_structure(
                bot,
                destination_id,
                latest_snapshot,
            )
        except (DiscordImportError, ApiError) as error:
            await interaction.edit(
                f"La importación se detuvo: {str(getattr(error, 'message', error))[:500]}"
            )
            return
        except Exception:
            log.exception("The Discord import stopped unexpectedly.")
            await interaction.edit(
                "La importación se detuvo por un error inesperado. Revisa el registro del proceso de Matator antes de volver a intentarlo."
            )
            return

        summary = (
            "**Importación de Discord finalizada**\n"
            f"Roles creados: {report['roles_created']}\n"
            f"Roles existentes actualizados: {report['roles_updated']}\n"
            f"Roles de origen sin correspondencia (no recreados): {report['roles_missing']}\n"
            f"Orden de roles corregido: {'Sí' if report['roles_reordered'] else 'No'}\n"
            f"Canales creados: {report['channels_created']} "
            f"(incluidas {report['categories_created']} categorías)\n"
            f"Canales existentes actualizados: {report['channels_updated']} "
            f"(incluidas {report['categories_updated']} categorías)\n"
            f"Jerarquía y orden de canales corregidos: {'Sí' if report['channels_reordered'] else 'No'}\n"
            "Excepciones de permisos por canal copiadas: No (se aplican los valores predeterminados de Matator)\n"
            f"Colores de roles enviados a Matator: {report['role_colours_sent']}\n"
            f"Colores de roles omitidos por Matator: {report['role_colours_skipped']}\n"
            f"Bits de permisos de roles no compatibles omitidos: {report['unsupported_permissions']}\n"
            f"Canales sin su categoría de origen: {report['channels_without_parent']}\n"
            f"Recursos omitidos o fallidos: {report['failed_resources']}\n\n"
            "Existing destination channel permissions were left unchanged. Newly created channels and categories use Matador's default access settings. "
            "Revísalos antes de abrir el servidor. No se importaron miembros, mensajes ni hilos de Discord."
        )
        await interaction.edit(summary)

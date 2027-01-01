"""Native Matator server emoji management using uploaded image media."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from typing import Any

from matador import ApiError, Bot

from .roles import extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.emoji")

ADMIN_PERMISSION = 1 << 0
MANAGE_SERVER_PERMISSION = 1 << 1
_ALLOWED_IMAGE_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}
MAX_EMOJI_IMAGE_BYTES = 5 * 1024 * 1024


def _server_cache(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if isinstance(server, Mapping):
        return server
    servers = getattr(cache, "servers", None)
    server = servers.get(server_id) if isinstance(servers, Mapping) else None
    return server if isinstance(server, Mapping) else None


def _emoji_records(bot: Any, server_id: str) -> list[Mapping[str, Any]]:
    server = _server_cache(bot, server_id)
    records = server.get("emoji", []) if isinstance(server, Mapping) else []
    return [item for item in records if isinstance(item, Mapping)] if isinstance(records, list) else []


def _normalise_emoji_name(value: Any) -> str | None:
    name = str(value or "").strip().casefold()
    name = re.sub(r"[^a-z0-9_]+", "_", name).strip("_")
    if not 2 <= len(name) <= 32:
        return None
    return name


def _picture_name(value: Any) -> str:
    if isinstance(value, bytes):
        value = value.decode("utf-8", errors="strict")
    if not isinstance(value, str):
        raise ValueError("Matador did not return a readable media name.")
    picture = value.strip()
    if not picture.startswith("u-") or len(picture) < 4:
        raise ValueError("Matador returned an invalid uploaded image name.")
    return picture


def register_emoji_commands(bot: Bot) -> None:
    """Register server-scoped list, add and delete emoji actions."""

    @bot.command(
        "emoji",
        "Muestra, añade o elimina emojis personalizados de este servidor Matator",
        options=[
            {"name": "action", "about": "list, add o delete", "kind": "text", "required": True, "choices": ["list", "add", "delete"]},
            {"name": "name", "about": "Nombre del emoji que quieres añadir o eliminar", "kind": "text"},
        ],
    )
    async def emoji(interaction, action, name=None):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, Mapping) else {}
        server_id = extract_server_id(data)
        if not server_id:
            await interaction.reply("Ejecuta /emoji dentro de un servidor Matator.", private=True)
            return
        action_raw = str(action or "").strip().casefold()
        action_value = {"consultar": "list", "añadir": "add", "eliminar": "delete"}.get(action_raw, action_raw)
        records = _emoji_records(bot, server_id)

        if action_value == "list":
            if not records:
                await interaction.reply("No hay emojis personalizados en la caché actual de este servidor Matator.", private=True)
                return
            lines = [
                f"• {str(item.get('name') or 'unnamed')[:32]}"
                for item in records[:50]
            ]
            remaining = len(records) - len(lines)
            if remaining > 0:
                lines.append(f"…and {remaining} more.")
            await interaction.reply(
                "**Emojis del servidor Matator (caché)**\n" + "\n".join(lines),
                private=True,
            )
            return

        permissions = extract_permission_mask(data)
        if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
            await interaction.reply(
                "Necesitas el permiso Administrador o Gestionar servidor de Matator para añadir o eliminar emojis.",
                private=True,
            )
            return

        if action_value == "delete":
            emoji_name = _normalise_emoji_name(name)
            if not emoji_name:
                await interaction.reply("Indica un nombre de emoji válido (de 2 a 32 letras, números o guiones bajos).", private=True)
                return
            existing = next(
                (
                    str(item.get("name"))
                    for item in records
                    if str(item.get("name") or "").casefold() == emoji_name
                ),
                None,
            )
            if not existing:
                await interaction.reply(
                    "Ese nombre de emoji no está en la caché actual del servidor.",
                    private=True,
                )
                return
            await interaction.wait(content="Eliminando el emoji del servidor Matator…", private=True)
            try:
                await bot.servers.delete_emoji(server_id, existing)
            except ApiError as error:
                log.warning("Matador rejected emoji deletion (HTTP %s).", error.status)
                await interaction.edit(f"Matator rechazó la eliminación del emoji (HTTP {error.status}).")
                return
            except Exception:
                log.exception("Could not delete a Matator server emoji.")
                await interaction.edit("No se pudo eliminar el emoji. Revisa los permisos del servidor Matator.")
                return
            await interaction.edit(
                f"Matator aceptó la eliminación de **{existing}**. La caché del servidor se actualizará mediante SERVER_UPDATE."
            )
            return

        if action_value != "add":
            await interaction.reply("Selecciona consultar, añadir o eliminar.", private=True)
            return
        emoji_name = _normalise_emoji_name(name)
        if not emoji_name:
            await interaction.reply("Indica un nombre de emoji válido (de 2 a 32 letras, números o guiones bajos).", private=True)
            return
        if any(str(item.get("name") or "").casefold() == emoji_name for item in records):
            await interaction.reply("Ese nombre de emoji ya existe en la caché actual del servidor.", private=True)
            return

        user = getattr(interaction, "user", None)
        user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
        if not user_id:
            await interaction.reply("No pude verificar tu perfil de miembro de Matator.", private=True)
            return

        await interaction.wait(content="Abriendo un mensaje privado para recibir la imagen del emoji…", private=True)
        dm_id = ""
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matador did not return a direct-message channel.")
            await interaction.edit("Te envié un mensaje privado. Adjunta allí una imagen PNG, JPEG, WebP o GIF.")
            await bot.messages.send(
                dm_id,
                "Adjunta exactamente una imagen PNG, JPEG, WebP o GIF para el emoji. "
                "El límite de tamaño de la imagen es de 5 MiB. Escribe cancelar para detener el proceso.",
            )
            message = await bot.wait_for(
                "MESSAGE_CREATE",
                lambda item: (
                    isinstance(item, Mapping)
                    and str(item.get("channel_id") or "") == dm_id
                    and isinstance(item.get("author"), Mapping)
                    and str(item["author"].get("id") or "") == user_id
                    and not bool(item["author"].get("bot"))
                ),
                timeout=180,
            )
            if str(message.get("content") or "").strip().casefold() in {"cancel", "cancelar", "stop"}:
                await bot.messages.send(dm_id, "Se canceló la creación del emoji.")
                await interaction.edit("Se canceló la creación del emoji.")
                return
            files = message.get("files")
            if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], Mapping):
                await bot.messages.send(dm_id, "Envía exactamente una imagen adjunta en un formato compatible.")
                await interaction.edit("No se recibió una única imagen adjunta.")
                return
            file_info = files[0]
            file_id = str(file_info.get("id") or "").strip()
            filename = str(file_info.get("name") or "emoji-image")
            image_type = str(file_info.get("kind") or "").casefold()
            if image_type not in _ALLOWED_IMAGE_TYPES:
                raise ValueError("Solo se admiten imágenes PNG, JPEG, WebP y GIF.")
            try:
                declared_size = int(file_info.get("size") or 0)
            except (TypeError, ValueError):
                declared_size = 0
            if declared_size > MAX_EMOJI_IMAGE_BYTES:
                raise ValueError("La imagen del emoji debe ocupar 5 MiB o menos.")
            if not file_id:
                raise ValueError("La imagen enviada no incluye un ID de archivo de Matator.")

            image_bytes = await bot.files.get(file_id, filename)
            if not isinstance(image_bytes, (bytes, bytearray)):
                raise ValueError("Matator no devolvió los datos legibles de la imagen.")
            if len(image_bytes) > MAX_EMOJI_IMAGE_BYTES:
                raise ValueError("La imagen del emoji debe ocupar 5 MiB o menos.")

            media_response = await bot.files.upload_media(bytes(image_bytes), image_type)
            picture = _picture_name(media_response)
            await bot.servers.add_emoji(server_id, name=emoji_name, picture=picture)
            await bot.messages.send(
                dm_id,
                f"Matator aceptó el nuevo emoji **:{emoji_name}:**. "
                "La caché de emojis del servidor se actualizará mediante SERVER_UPDATE.",
            )
            await interaction.edit(
                f"Matator aceptó **:{emoji_name}:**. La caché del servidor se actualizará mediante SERVER_UPDATE."
            )
        except (asyncio.TimeoutError, TimeoutError):
            if dm_id:
                await bot.messages.send(dm_id, "La configuración del emoji venció porque no se recibió ninguna imagen.")
            await interaction.edit("La configuración del emoji venció. Ejecuta /emoji otra vez cuando la imagen esté lista.")
        except ApiError as error:
            log.warning("Matador rejected emoji operation (HTTP %s).", error.status)
            if dm_id:
                await bot.messages.send(dm_id, f"Matator rechazó la operación del emoji (HTTP {error.status}).")
            await interaction.edit(f"Matator rechazó la operación del emoji (HTTP {error.status}).")
        except (ValueError, TypeError) as error:
            message = str(error) if isinstance(error, ValueError) else "No se pudo procesar la imagen del emoji. Comprueba el formato y el tamaño e inténtalo de nuevo."
            if dm_id:
                await bot.messages.send(dm_id, message)
            await interaction.edit(message)
        except Exception:
            log.exception("No se pudo añadir un emoji al servidor Matator.")
            if dm_id:
                await bot.messages.send(dm_id, "No se pudo añadir el emoji. Comprueba la imagen e inténtalo de nuevo.")
            await interaction.edit("No se pudo añadir el emoji. Revisa los permisos de Matator y los formatos de imagen admitidos.")


__all__ = [
    "MAX_EMOJI_IMAGE_BYTES",
    "register_emoji_commands",
]

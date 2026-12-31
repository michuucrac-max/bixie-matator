"""Private-DM file relay into a verified Matator server text channel."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Mapping
from pathlib import PurePath
from typing import Any

from matador import ApiError, Bot

from .roles import extract_option_id, extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.uploads")

ADMIN_PERMISSION = 1 << 0
ATTACH_FILES_PERMISSION = 1 << 15
MAX_FILES = 3
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
UPLOAD_TIMEOUT_SECONDS = 180
_BLOCKED_EXTENSIONS = {
    ".apk", ".bat", ".cmd", ".com", ".dll", ".exe", ".jar", ".msi",
    ".ps1", ".scr", ".sh", ".vbs",
}


def _safe_filename(value: Any) -> str:
    raw = str(value or "").replace("\\", "/")
    name = PurePath(raw).name
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    name = re.sub(r"[^a-zA-Z0-9._() -]+", "_", name)
    name = name.strip(" .")
    return name[:120] or "upload.bin"


def _verified_destination(bot: Any, server_id: str, channel_id: str) -> bool:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if not isinstance(server, Mapping):
        servers = getattr(cache, "servers", None)
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    return any(
        isinstance(channel, Mapping)
        and str(channel.get("id") or "") == channel_id
        and str(channel.get("kind") or "text").casefold() in {"text", "announcement"}
        for channel in channels if isinstance(channels, list)
    )


def _uploader_name(bot: Any, server_id: str, user_id: str) -> str:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    member = getter(server_id, user_id) if callable(getter) else None
    if isinstance(member, Mapping):
        user = member.get("user")
        if isinstance(user, Mapping):
            value = user.get("display_name") or user.get("global_name") or user.get("username") or user.get("name")
            if value:
                return re.sub(r"[@\n\r]", "", str(value))[:64]
        if member.get("nick"):
            return re.sub(r"[@\n\r]", "", str(member["nick"]))[:64]
    return "a server member"


def _attachment_records(message: Any) -> list[Mapping[str, Any]]:
    if not isinstance(message, Mapping):
        return []
    records = message.get("files")
    if not isinstance(records, list):
        return []
    return [record for record in records if isinstance(record, Mapping)]


def register_upload_commands(bot: Bot) -> None:
    """Register the upload-file command backed by Matador's file API."""

    @bot.command(
        "upload-file",
        "Recibe hasta tres archivos por mensaje privado y compártelos en un canal de texto de Matator",
        options=[
            {"name": "channel", "about": "Canal de texto donde se publicarán los archivos", "kind": "channel", "required": True},
        ],
    )
    async def upload_file(interaction, channel=None):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, Mapping) else {}
        server_id = extract_server_id(data)
        permissions = extract_permission_mask(data)
        user = getattr(interaction, "user", None)
        user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
        channel_id = extract_option_id(channel)
        if not server_id or not user_id:
            await interaction.reply("Ejecuta /upload-file dentro de un servidor Matator.", private=True)
            return
        if permissions is None or not permissions & (ADMIN_PERMISSION | ATTACH_FILES_PERMISSION):
            await interaction.reply("Necesitas el permiso Administrador o Adjuntar archivos de Matator para usar esta función.", private=True)
            return
        if not channel_id or not _verified_destination(bot, server_id, channel_id):
            await interaction.reply("Selecciona un canal de texto o anuncios de este servidor Matator.", private=True)
            return

        await interaction.wait(
            content="Abriendo un mensaje privado para recibir tus archivos…",
            private=True,
        )
        dm_id = ""
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matador did not return a direct-message channel.")
            await interaction.edit("Te envié un mensaje privado. Adjunta tus archivos allí.")
            await bot.messages.send(
                dm_id,
                "Envía un mensaje con un máximo de tres archivos adjuntos. "
                "Bixie los copiará al canal seleccionado del servidor. "
                "Cada archivo puede ocupar hasta 8 MiB y el tamaño total no puede superar los 16 MiB. "
                "No se admiten archivos ejecutables. Escribe cancelar para detener el proceso.",
            )

            message = await bot.wait_for(
                "MESSAGE_CREATE",
                lambda item: (
                    isinstance(item, Mapping)
                    and str(item.get("channel_id") or "") == dm_id
                    and str((item.get("author") or {}).get("id") or "") == user_id
                    and not bool((item.get("author") or {}).get("bot"))
                ),
                timeout=UPLOAD_TIMEOUT_SECONDS,
            )
            if str(message.get("content") or "").strip().casefold() in {"cancel", "cancelar", "stop"}:
                await bot.messages.send(dm_id, "Se canceló la carga de archivos.")
                await interaction.edit("Se canceló la carga de archivos.")
                return
            records = _attachment_records(message)
            if not records:
                await bot.messages.send(dm_id, "No recibí ningún archivo adjunto. Ejecuta /upload-file otra vez para intentarlo de nuevo.")
                await interaction.edit("No se recibió ningún archivo adjunto.")
                return
            if len(records) > MAX_FILES:
                await bot.messages.send(dm_id, f"Envía como máximo {MAX_FILES} archivos a la vez.")
                await interaction.edit(f"Hay demasiados archivos: el límite es {MAX_FILES}.")
                return

            attachments: list[tuple[str, bytes]] = []
            total_size = 0
            for record in records:
                file_id = extract_option_id(record.get("id"))
                name = _safe_filename(record.get("name"))
                if not file_id:
                    raise ValueError("Uno de los archivos adjuntos no incluye un ID de archivo de Matator.")
                if PurePath(name).suffix.casefold() in _BLOCKED_EXTENSIONS:
                    raise ValueError(f"El archivo {name} tiene una extensión ejecutable y no se admite.")
                raw = await bot.files.get(file_id, name)
                if not isinstance(raw, (bytes, bytearray)):
                    raise ValueError(f"Matator no devolvió los datos legibles de {name}.")
                payload = bytes(raw)
                if len(payload) > MAX_FILE_BYTES:
                    raise ValueError(f"El archivo {name} supera los 8 MiB.")
                total_size += len(payload)
                if total_size > MAX_TOTAL_BYTES:
                    raise ValueError("El tamaño total de los archivos supera los 16 MiB.")
                attachments.append((name, payload))

            await bot.messages.send(
                channel_id,
                f"Archivos compartidos por {_uploader_name(bot, server_id, user_id)} mediante Bixie.",
                files=attachments,
            )
            await bot.messages.send(dm_id, f"Se compartieron {len(attachments)} archivo(s) en el canal seleccionado del servidor.")
            await interaction.edit(f"Se compartieron {len(attachments)} archivo(s) en el canal seleccionado.")
        except (asyncio.TimeoutError, TimeoutError):
            if dm_id:
                await bot.messages.send(dm_id, "La carga de archivos venció porque no se recibió ningún adjunto.")
            await interaction.edit("La carga venció. Ejecuta /upload-file otra vez cuando estés listo.")
        except ApiError as error:
            log.warning("Matador rejected file upload (HTTP %s).", error.status)
            if dm_id:
                await bot.messages.send(dm_id, f"Matator rechazó la transferencia de archivos (HTTP {error.status}).")
            await interaction.edit(f"Matator rechazó la transferencia de archivos (HTTP {error.status}).")
        except (ValueError, TypeError) as error:
            if dm_id:
                await bot.messages.send(dm_id, "No se pudo procesar uno de los archivos. Comprueba el formato y el tamaño e inténtalo de nuevo.")
            await interaction.edit("No se pudo procesar uno de los archivos. Comprueba el formato y el tamaño e inténtalo de nuevo.")
        except Exception:
            log.exception("No se pudo completar una transferencia de archivos de Matator.")
            if dm_id:
                await bot.messages.send(dm_id, "No se pudo completar la transferencia. Comprueba el archivo e inténtalo de nuevo.")
            await interaction.edit("No se pudo completar la transferencia. Revisa los permisos de archivos de Matator e inténtalo de nuevo.")


__all__ = [
    "ATTACH_FILES_PERMISSION",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_TOTAL_BYTES",
    "register_upload_commands",
]

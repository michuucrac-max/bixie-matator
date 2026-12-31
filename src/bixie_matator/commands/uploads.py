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
        "Privately receive up to three files and share them in a Matator text channel",
        options=[
            {"name": "channel", "about": "Text channel where the files will be published", "kind": "channel", "required": True},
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
            await interaction.reply("Run /upload-file inside a Matator server.", private=True)
            return
        if permissions is None or not permissions & (ADMIN_PERMISSION | ATTACH_FILES_PERMISSION):
            await interaction.reply("You need Matator Admin or Attach files permission to use this command.", private=True)
            return
        if not channel_id or not _verified_destination(bot, server_id, channel_id):
            await interaction.reply("Choose a text or announcement channel from this Matator server.", private=True)
            return

        await interaction.wait(
            content="Opening a private message for your file upload…",
            private=True,
        )
        dm_id = ""
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matador did not return a direct-message channel.")
            await interaction.edit("I sent you a private message. Attach your files there.")
            await bot.messages.send(
                dm_id,
                "Send one message with up to three attachments. "
                "Bixie will copy them to the selected server channel. "
                "Each file is limited to 8 MiB and the combined limit is 16 MiB. "
                "Executable files are not accepted. Type cancel to stop.",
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
                await bot.messages.send(dm_id, "File upload cancelled.")
                await interaction.edit("The file upload was cancelled.")
                return
            records = _attachment_records(message)
            if not records:
                await bot.messages.send(dm_id, "I did not receive an attachment. Run /upload-file again to retry.")
                await interaction.edit("No file attachment was received.")
                return
            if len(records) > MAX_FILES:
                await bot.messages.send(dm_id, f"Please send no more than {MAX_FILES} files at once.")
                await interaction.edit(f"Too many files: the limit is {MAX_FILES}.")
                return

            attachments: list[tuple[str, bytes]] = []
            total_size = 0
            for record in records:
                file_id = extract_option_id(record.get("id"))
                name = _safe_filename(record.get("name"))
                if not file_id:
                    raise ValueError("One of the attachments did not include a Matador file ID.")
                if PurePath(name).suffix.casefold() in _BLOCKED_EXTENSIONS:
                    raise ValueError(f"The file {name} has an executable file extension and was not accepted.")
                raw = await bot.files.get(file_id, name)
                if not isinstance(raw, (bytes, bytearray)):
                    raise ValueError(f"Matador did not return readable bytes for {name}.")
                payload = bytes(raw)
                if len(payload) > MAX_FILE_BYTES:
                    raise ValueError(f"The file {name} is larger than 8 MiB.")
                total_size += len(payload)
                if total_size > MAX_TOTAL_BYTES:
                    raise ValueError("The combined upload is larger than 16 MiB.")
                attachments.append((name, payload))

            await bot.messages.send(
                channel_id,
                f"Files shared by {_uploader_name(bot, server_id, user_id)} via Bixie.",
                files=attachments,
            )
            await bot.messages.send(dm_id, f"Uploaded {len(attachments)} file(s) to the selected server channel.")
            await interaction.edit(f"Uploaded {len(attachments)} file(s) to the selected channel.")
        except (asyncio.TimeoutError, TimeoutError):
            if dm_id:
                await bot.messages.send(dm_id, "The file upload expired because no attachment was received.")
            await interaction.edit("The upload expired. Run /upload-file again when you are ready.")
        except ApiError as error:
            log.warning("Matador rejected file upload (HTTP %s).", error.status)
            if dm_id:
                await bot.messages.send(dm_id, f"Matador rejected the file transfer (HTTP {error.status}).")
            await interaction.edit(f"Matador rejected the file transfer (HTTP {error.status}).")
        except (ValueError, TypeError) as error:
            if dm_id:
                await bot.messages.send(dm_id, str(error))
            await interaction.edit(str(error))
        except Exception:
            log.exception("Could not complete a Matator file transfer.")
            if dm_id:
                await bot.messages.send(dm_id, "The transfer could not be completed. Please check the file and try again.")
            await interaction.edit("The file transfer could not be completed. Check the Matator file permissions and try again.")


__all__ = [
    "ATTACH_FILES_PERMISSION",
    "MAX_FILE_BYTES",
    "MAX_FILES",
    "MAX_TOTAL_BYTES",
    "register_upload_commands",
]

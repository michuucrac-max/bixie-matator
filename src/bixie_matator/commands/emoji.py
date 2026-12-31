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
        "List, add or delete custom emojis in this Matator server",
        options=[
            {"name": "action", "about": "list, add or delete", "kind": "text", "required": True},
            {"name": "name", "about": "Emoji name for add or delete", "kind": "text"},
        ],
    )
    async def emoji(interaction, action, name=None):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, Mapping) else {}
        server_id = extract_server_id(data)
        if not server_id:
            await interaction.reply("Run /emoji inside a Matator server.", private=True)
            return
        action_value = str(action or "").strip().casefold()
        records = _emoji_records(bot, server_id)

        if action_value == "list":
            if not records:
                await interaction.reply("No custom emojis are present in the current Matator server cache.", private=True)
                return
            lines = [
                f"• {str(item.get('name') or 'unnamed')[:32]}"
                for item in records[:50]
            ]
            remaining = len(records) - len(lines)
            if remaining > 0:
                lines.append(f"…and {remaining} more.")
            await interaction.reply(
                "**Matator server emojis (cached)**\n" + "\n".join(lines),
                private=True,
            )
            return

        permissions = extract_permission_mask(data)
        if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
            await interaction.reply(
                "You need Matator Admin or Manage server to add or delete server emojis.",
                private=True,
            )
            return

        if action_value == "delete":
            emoji_name = _normalise_emoji_name(name)
            if not emoji_name:
                await interaction.reply("Provide a valid emoji name (2–32 letters, numbers or underscores).", private=True)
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
                    "That emoji name is not present in the current server cache.",
                    private=True,
                )
                return
            await interaction.wait(content="Deleting the Matator server emoji…", private=True)
            try:
                await bot.servers.delete_emoji(server_id, existing)
            except ApiError as error:
                log.warning("Matador rejected emoji deletion (HTTP %s).", error.status)
                await interaction.edit(f"Matador rejected emoji deletion (HTTP {error.status}).")
                return
            except Exception:
                log.exception("Could not delete a Matator server emoji.")
                await interaction.edit("The emoji could not be deleted. Check the Matator server permissions.")
                return
            await interaction.edit(
                f"Matador accepted deletion of **{existing}**. The server cache updates through SERVER_UPDATE."
            )
            return

        if action_value != "add":
            await interaction.reply("Choose action list, add or delete.", private=True)
            return
        emoji_name = _normalise_emoji_name(name)
        if not emoji_name:
            await interaction.reply("Provide a valid emoji name (2–32 letters, numbers or underscores).", private=True)
            return
        if any(str(item.get("name") or "").casefold() == emoji_name for item in records):
            await interaction.reply("That emoji name already exists in the current server cache.", private=True)
            return

        user = getattr(interaction, "user", None)
        user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
        if not user_id:
            await interaction.reply("I could not verify your Matator member context.", private=True)
            return

        await interaction.wait(content="Opening a private message for your emoji image…", private=True)
        dm_id = ""
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matador did not return a direct-message channel.")
            await interaction.edit("I sent you a private message. Attach one PNG, JPEG, WebP or GIF image there.")
            await bot.messages.send(
                dm_id,
                "Attach exactly one PNG, JPEG, WebP or GIF image for the emoji. "
                "The image limit is 5 MiB. Type cancel to stop.",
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
                await bot.messages.send(dm_id, "Emoji creation cancelled.")
                await interaction.edit("Emoji creation cancelled.")
                return
            files = message.get("files")
            if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], Mapping):
                await bot.messages.send(dm_id, "Please send exactly one supported image attachment.")
                await interaction.edit("No single image attachment was received.")
                return
            file_info = files[0]
            file_id = str(file_info.get("id") or "").strip()
            filename = str(file_info.get("name") or "emoji-image")
            image_type = str(file_info.get("kind") or "").casefold()
            if image_type not in _ALLOWED_IMAGE_TYPES:
                raise ValueError("Only PNG, JPEG, WebP and GIF images are supported.")
            try:
                declared_size = int(file_info.get("size") or 0)
            except (TypeError, ValueError):
                declared_size = 0
            if declared_size > MAX_EMOJI_IMAGE_BYTES:
                raise ValueError("The emoji image must be 5 MiB or smaller.")
            if not file_id:
                raise ValueError("The uploaded image did not include a Matador file ID.")

            image_bytes = await bot.files.get(file_id, filename)
            if not isinstance(image_bytes, (bytes, bytearray)):
                raise ValueError("Matador did not return readable image bytes.")
            if len(image_bytes) > MAX_EMOJI_IMAGE_BYTES:
                raise ValueError("The emoji image must be 5 MiB or smaller.")

            media_response = await bot.files.upload_media(bytes(image_bytes), image_type)
            picture = _picture_name(media_response)
            await bot.servers.add_emoji(server_id, name=emoji_name, picture=picture)
            await bot.messages.send(
                dm_id,
                f"Matador accepted the new emoji **:{emoji_name}:**. "
                "The server emoji cache will refresh through SERVER_UPDATE.",
            )
            await interaction.edit(
                f"Matador accepted **:{emoji_name}:**. The server cache will refresh through SERVER_UPDATE."
            )
        except (asyncio.TimeoutError, TimeoutError):
            if dm_id:
                await bot.messages.send(dm_id, "Emoji setup expired because no image was received.")
            await interaction.edit("Emoji setup expired. Run /emoji again when the image is ready.")
        except ApiError as error:
            log.warning("Matador rejected emoji operation (HTTP %s).", error.status)
            if dm_id:
                await bot.messages.send(dm_id, f"Matador rejected the emoji operation (HTTP {error.status}).")
            await interaction.edit(f"Matador rejected the emoji operation (HTTP {error.status}).")
        except (ValueError, TypeError) as error:
            if dm_id:
                await bot.messages.send(dm_id, str(error))
            await interaction.edit(str(error))
        except Exception:
            log.exception("Could not add a Matator server emoji.")
            if dm_id:
                await bot.messages.send(dm_id, "The emoji could not be added. Check the image and try again.")
            await interaction.edit("The emoji could not be added. Check Matator permissions and image support.")


__all__ = [
    "MAX_EMOJI_IMAGE_BYTES",
    "register_emoji_commands",
]

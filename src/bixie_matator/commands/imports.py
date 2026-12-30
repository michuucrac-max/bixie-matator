"""Matator-native /import command for Discord server structure."""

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
        overwrites = [
            {
                "id": str(overwrite.get("id") or ""),
                "type": _sort_integer(overwrite.get("type")),
                "allow": str(overwrite.get("allow", "0")),
                "deny": str(overwrite.get("deny", "0")),
            }
            for overwrite in channel.get("overwrites", [])
            if isinstance(overwrite, Mapping)
        ] if isinstance(channel.get("overwrites"), list) else []
        overwrites.sort(key=lambda overwrite: (overwrite["type"], overwrite["id"]))
        channels.append(
            {
                "id": str(channel.get("id") or ""),
                "name": channel.get("name"),
                "type": _sort_integer(channel.get("type")),
                "parent_id": str(channel.get("parent_id") or ""),
                "position": _sort_integer(channel.get("position")),
                "overwrites": overwrites,
            }
        )
    channels.sort(key=lambda channel: (channel["position"], channel["id"]))

    importable_structure = {
        "guild_id": guild_id,
        "everyone_permissions": str(snapshot.get("everyone_permissions", "0")),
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
            "Run /import inside the Matador server that should receive the imported structure.",
            private=True,
        )
        return None
    if permission_mask is None or not (permission_mask & ADMIN_PERMISSION):
        await interaction.reply(
            "You need the Matator Admin permission in this destination server to import its structure.",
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
    overwrite_count = sum(
        len(channel.get("overwrites", []))
        for channel in channels
        if isinstance(channel.get("overwrites"), list)
    )
    return {
        "roles": len(roles),
        "channels": len(channels),
        "categories": len(categories),
        "colours": colour_count,
        "overwrites": overwrite_count,
    }


def register_import_commands(bot: Bot) -> None:
    """Register the Discord-to-Matator import form and its confirmation buttons."""

    @bot.command(
        "import",
        "Import roles, channels and translated permissions from a Discord server",
    )
    async def import_server(interaction):
        destination_id = await _destination_server(interaction)
        if not destination_id:
            return
        await interaction.show_form(
            "bixie_discord_import_form",
            "Import a Discord server",
            [
                {
                    "id": "invite_url",
                    "label": "Discord server invite link",
                },
                {
                    "id": "guild_id",
                    "label": "Discord server ID",
                },
            ],
        )

    @bot.form("bixie_discord_import_form")
    async def inspect_source_server(interaction):
        destination_id = await _destination_server(interaction)
        if not destination_id:
            return

        options = interaction.options if isinstance(interaction.options, Mapping) else {}
        invite_url = str(options.get("invite_url") or "").strip()
        source_guild_id = str(options.get("guild_id") or "").strip()
        if not invite_url or not source_guild_id or len(invite_url) > 300 or len(source_guild_id) > 30:
            await interaction.reply(
                "Enter both a Discord invite link and the matching server ID.",
                private=True,
            )
            return

        await interaction.wait(
            content="Checking the Discord invite and Bixie's access to the source server…",
            private=True,
        )
        try:
            snapshot = await fetch_discord_snapshot(invite_url, source_guild_id)
        except DiscordImportError as error:
            await interaction.edit(str(error))
            return

        _prune_pending_imports()
        token = secrets.token_urlsafe(9)
        _PENDING_IMPORTS[token] = {
            "created_at": time.monotonic(),
            "destination_server_id": destination_id,
            "invite_url": invite_url,
            "source_guild_id": source_guild_id,
            "snapshot_digest": _snapshot_digest(snapshot),
        }
        counts = _snapshot_counts(snapshot)
        source_name = str(snapshot["guild"].get("name") or "Discord server")
        preview = (
            f"**Source:** {source_name}\n"
            f"**Discord server ID:** {source_guild_id}\n"
            "**Destination:** this Matador server\n\n"
            "**Import preview**\n"
            f"• {counts['categories']} categories\n"
            f"• {counts['channels'] - counts['categories']} channels\n"
            f"• {counts['roles']} roles\n"
            f"• {counts['colours']} role colours to translate\n"
            f"• {counts['overwrites']} channel permission entries to review\n\n"
            "Bixie has verified that it is a member of the Discord server and has Administrator there. "
            "No members, messages or threads will be copied. Member-specific channel permission exceptions cannot be recreated; affected channels will be kept with conservative default access and should be reviewed after import. "
            "The importer remembers the Matator IDs it creates. Re-running /import updates and reorders those resources instead of creating a second set. "
            "Review the destination before confirming; unrelated Matator resources will be retained."
        )
        await interaction.edit(
            preview,
            buttons=[
                {"id": f"bixie_import_confirm:{token}", "label": "Import structure", "main": True},
                {"id": f"bixie_import_cancel:{token}", "label": "Cancel"},
            ],
        )

    @bot.button("bixie_import_cancel")
    async def cancel_import(interaction):
        token = str(interaction.argument or "")
        _PENDING_IMPORTS.pop(token, None)
        await interaction.update("Discord server import cancelled.")

    @bot.button("bixie_import_confirm")
    async def confirm_import(interaction):
        token = str(interaction.argument or "")
        _prune_pending_imports()
        pending = _PENDING_IMPORTS.get(token)
        if not pending:
            await interaction.reply(
                "This import preview has expired. Run /import again to create a new one.",
                private=True,
            )
            return

        destination_id = await _destination_server(interaction)
        if not destination_id:
            return
        if destination_id != pending["destination_server_id"]:
            await interaction.reply(
                "This import preview belongs to a different Matador server. Run /import in the intended destination.",
                private=True,
            )
            return

        # Consume the confirmation before making API calls, preventing double-click duplicates.
        _PENDING_IMPORTS.pop(token, None)
        log.info(
            "Import confirmation accepted: Matador destination server ID=%s; Discord source server ID=%s.",
            destination_id,
            pending["source_guild_id"],
        )
        await interaction.wait(content="Rechecking the Discord source before importing…", private=True)
        try:
            latest_snapshot = await fetch_discord_snapshot(
                pending["invite_url"],
                pending["source_guild_id"],
            )
            if _snapshot_digest(latest_snapshot) != pending["snapshot_digest"]:
                await interaction.edit(
                    "The importable Discord structure changed after the preview was created. Nothing was imported. Run /import again to review the latest structure."
                )
                return
            report = await import_discord_structure(
                bot,
                destination_id,
                latest_snapshot,
            )
        except (DiscordImportError, ApiError) as error:
            await interaction.edit(
                f"The import stopped: {str(getattr(error, 'message', error))[:500]}"
            )
            return
        except Exception:
            await interaction.edit(
                "The import stopped because of an unexpected error. Check the Matator process log before retrying."
            )
            return

        summary = (
            "**Discord import finished**\n"
            f"Roles created: {report['roles_created']}\n"
            f"Existing roles updated: {report['roles_updated']}\n"
            f"Source roles not matched (not recreated): {report['roles_missing']}\n"
            f"Role order corrected: {'Yes' if report['roles_reordered'] else 'No'}\n"
            f"Channels created: {report['channels_created']} "
            f"(including {report['categories_created']} categories)\n"
            f"Existing channels updated: {report['channels_updated']} "
            f"(including {report['categories_updated']} categories)\n"
            f"Channel hierarchy and order corrected: {'Yes' if report['channels_reordered'] else 'No'}\n"
            f"Channel permission entries applied: {report['channel_overwrites_applied']}\n"
            f"Role colour values sent to Matador: {report['role_colours_sent']}\n"
            f"Role colours skipped by Matador: {report['role_colours_skipped']}\n"
            f"Unsupported role permission bits omitted: {report['unsupported_permissions']}\n"
            f"Unsupported channel permission bits omitted: {report['unsupported_channel_permissions']}\n"
            f"Member-specific overwrites skipped: {report['member_overwrites_skipped']}\n"
            f"Channels rejected to preserve access rules: {report['channels_rejected_for_access_rules']}\n"
            f"Other permission entries skipped: {report['channel_overwrites_skipped']}\n"
            f"Channels without their source category: {report['channels_without_parent']}\n"
            f"Resources skipped or failed: {report['failed_resources']}\n\n"
            "Member-specific channel exceptions were not copied. Affected channels were retained with default access denied for the affected permission bits; review their role permissions before opening them up. "
            "No Discord members, messages or threads were imported."
        )
        await interaction.edit(summary)

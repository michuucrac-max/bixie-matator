"""Discord-to-Matator snapshot retrieval and structure translation."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

import aiohttp
from matador import ApiError


# Discord permission bit index -> the documented Matator permission bit index.
# Unsupported Discord permissions are deliberately omitted, never guessed.
DISCORD_TO_MATATOR_PERMISSION_BITS = {
    0: 4,    # Create invites
    1: 5,    # Kick members
    2: 6,    # Ban members
    3: 0,    # Administrator -> Matator Admin
    4: 3,    # Manage channels
    5: 1,    # Manage server
    6: 18,   # Add reactions
    7: 8,    # View audit log
    9: 22,   # Stream -> Share screen and camera
    10: 10,  # View channel
    11: 11,  # Send messages
    13: 13,  # Manage messages (Matator bit 12 is unmapped)
    14: 14,  # Embed links
    15: 15,  # Attach files
    16: 16,  # Read history
    17: 17,  # Mention everyone
    20: 20,  # Connect
    21: 21,  # Speak
    22: 23,  # Mute members
    24: 24,  # Move members
    27: 26,  # Manage nicknames
    28: 2,   # Manage roles
    29: 9,   # Manage webhooks
    31: 19,  # Use app commands
    33: 25,  # Manage events
    40: 7,   # Moderate members -> Time out members
}

DISCORD_CHANNEL_KINDS = {
    0: "text",
    2: "voice",
    4: "category",
    5: "announcement",
    13: "stage",
    15: "forum",
    16: "forum",  # Matator has no separate media-channel kind.
}

MAX_IMPORT_ROLES = 250
MAX_IMPORT_CHANNELS = 500
MATATOR_VIEW_CHANNEL = 1 << 10
MATATOR_CONNECT = 1 << 20


class DiscordImportError(RuntimeError):
    """A safe, user-facing error from the Discord import integration."""


def _integer(value: Any, *, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def translate_discord_permissions(value: Any) -> tuple[int, int]:
    """Translate a Discord permission bitfield into Matator bits.

    Returns (translated_mask, unsupported_permission_count).
    """

    discord_mask = _integer(value, default=-1)
    if discord_mask < 0:
        raise ValueError("A source permission mask is invalid.")

    matator_mask = 0
    unsupported = 0
    bit = 0
    remaining = discord_mask
    while remaining:
        if remaining & 1:
            target_bit = DISCORD_TO_MATATOR_PERMISSION_BITS.get(bit)
            if target_bit is None:
                unsupported += 1
            else:
                matator_mask |= 1 << target_bit
        remaining >>= 1
        bit += 1
    return matator_mask, unsupported


def discord_colour_to_matator(value: Any) -> str | None:
    """Convert Discord's decimal RGB role colour to Matator's hex colour form."""

    colour = _integer(value)
    if colour <= 0:
        return None
    return f"#{colour & 0xFFFFFF:06X}"


def matator_channel_kind(discord_type: Any) -> str | None:
    return DISCORD_CHANNEL_KINDS.get(_integer(discord_type, default=-1))


def _optional_field_rejected(error: Exception, field: str) -> bool:
    status = getattr(error, "status", None)
    message = str(getattr(error, "message", error)).lower()
    return status in {400, 422} and (
        field.lower() in message
        or "unknown field" in message
        or "unexpected field" in message
    )


async def fetch_discord_snapshot(invite_url: str, guild_id: str) -> dict[str, Any]:
    """Ask Bixie's localhost-only Node bridge for a verified Discord snapshot."""

    endpoint = os.environ.get("BIXIE_DISCORD_IMPORT_URL", "").strip()
    token = os.environ.get("BIXIE_DISCORD_IMPORT_TOKEN", "").strip()
    if not endpoint or not token:
        raise DiscordImportError(
            "The local Discord import bridge is unavailable. Restart Bixie Discord and Matator, then try again."
        )
    if not endpoint.startswith("http://127.0.0.1:"):
        raise DiscordImportError("The Discord import bridge is not bound to localhost.")

    timeout = aiohttp.ClientTimeout(total=25, connect=3)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                endpoint,
                json={"invite_url": invite_url, "guild_id": guild_id},
                headers={"Authorization": f"Bearer {token}"},
            ) as response:
                try:
                    payload = await response.json(content_type=None)
                except Exception as error:
                    raise DiscordImportError("The local Discord bridge returned an invalid response.") from error
                if response.status != 200:
                    message = payload.get("error") if isinstance(payload, Mapping) else None
                    raise DiscordImportError(str(message or "Discord could not verify the source server."))
    except DiscordImportError:
        raise
    except (aiohttp.ClientError, TimeoutError) as error:
        raise DiscordImportError("Bixie could not reach its local Discord import bridge.") from error

    if not isinstance(payload, dict):
        raise DiscordImportError("The Discord import snapshot has an invalid format.")
    verified = payload.get("verified")
    if not isinstance(verified, Mapping) or not all(
        verified.get(key) is True
        for key in ("invite_guild_matches", "bixie_is_member", "bixie_has_administrator")
    ):
        raise DiscordImportError("The source server did not pass Bixie's Discord verification checks.")

    guild = payload.get("guild")
    roles = payload.get("roles")
    channels = payload.get("channels")
    if not isinstance(guild, Mapping) or str(guild.get("id") or "") != str(guild_id):
        raise DiscordImportError("The verified Discord server ID did not match the requested ID.")
    if not isinstance(roles, list) or not isinstance(channels, list):
        raise DiscordImportError("The Discord import snapshot is incomplete.")
    if len(roles) > MAX_IMPORT_ROLES or len(channels) > MAX_IMPORT_CHANNELS:
        raise DiscordImportError(
            f"This server exceeds the import limits ({MAX_IMPORT_ROLES} roles and {MAX_IMPORT_CHANNELS} channels)."
        )
    return payload


def _resource_id(result: Any) -> str | None:
    """Extract the ID from the API response without assuming one wrapper shape."""

    if isinstance(result, str) and result.strip():
        return result.strip()
    if not isinstance(result, Mapping):
        return None
    for key in ("id", "role_id", "channel_id"):
        value = result.get(key)
        if value:
            return str(value)
    for key in ("role", "channel", "data"):
        nested = result.get(key)
        found = _resource_id(nested)
        if found:
            return found
    return None


def _safe_resource_name(value: Any, fallback: str) -> str:
    name = str(value or "").strip()
    return (name or fallback)[:100]


async def _create_role(bot, destination_server_id: str, source_role: Mapping[str, Any]):
    source_permissions, unsupported = translate_discord_permissions(source_role.get("permissions", "0"))
    name = _safe_resource_name(source_role.get("name"), "Imported role")
    colour = discord_colour_to_matator(source_role.get("colour"))
    fields = {"name": name, "permissions": str(source_permissions)}

    colour_sent = False
    if colour:
        try:
            created = await bot.roles.create(destination_server_id, **fields, color=colour)
            colour_sent = True
        except ApiError as error:
            if not _optional_field_rejected(error, "color"):
                raise
            created = await bot.roles.create(destination_server_id, **fields)
    else:
        created = await bot.roles.create(destination_server_id, **fields)

    role_id = _resource_id(created)
    if not role_id:
        raise DiscordImportError(f"Matator did not return an ID for the role '{name}'.")
    return role_id, unsupported, colour_sent


async def _create_channel(
    bot,
    destination_server_id: str,
    source_channel: Mapping[str, Any],
    *,
    parent_id: str | None,
):
    kind = matator_channel_kind(source_channel.get("type"))
    if not kind:
        return None, False

    name = _safe_resource_name(source_channel.get("name"), "imported-channel")
    fields: dict[str, Any] = {"name": name, "kind": kind}
    if parent_id:
        fields["parent_id"] = parent_id

    try:
        created = await bot.channels.create(destination_server_id, **fields)
        parent_sent = bool(parent_id)
    except ApiError as error:
        if not parent_id or not _optional_field_rejected(error, "parent_id"):
            raise
        created = await bot.channels.create(
            destination_server_id,
            name=name,
            kind=kind,
        )
        parent_sent = False

    channel_id = _resource_id(created)
    if not channel_id:
        raise DiscordImportError(f"Matator did not return an ID for the channel '{name}'.")
    return channel_id, parent_sent


async def _apply_channel_overwrites(
    bot,
    destination_server_id: str,
    source_guild_id: str,
    destination_channel_id: str,
    source_overwrites: Any,
    role_map: Mapping[str, str],
    source_everyone_permissions: Any,
    channel_kind: str,
) -> tuple[bool, int, int, int]:
    """Apply translated overwrites without broadening channel access.

    Returns (access_rule_failed, applied_count, skipped_count, unsupported_count).
    The destination server ID is used as the Matator default-role reference;
    that convention still requires a live test against the configured server.
    """

    if not isinstance(source_overwrites, list):
        source_overwrites = []

    access_bits = [MATATOR_VIEW_CHANNEL]
    if channel_kind in {"voice", "stage"}:
        access_bits.append(MATATOR_CONNECT)
    access_mask = 0
    for bit in access_bits:
        access_mask |= bit

    source_base_mask, unsupported_base = translate_discord_permissions(
        source_everyone_permissions
    )
    valid_overwrites = [
        item for item in source_overwrites if isinstance(item, Mapping)
    ]
    invalid_overwrite_count = len(source_overwrites) - len(valid_overwrites)
    everyone_entry = next(
        (
            item for item in valid_overwrites
            if str(item.get("id") or "") == source_guild_id
            and _integer(item.get("type"), default=-1) == 0
        ),
        None,
    )

    # Every imported channel gets explicit default-role access bits. For voice
    # and stage channels, both visibility and the ability to connect are copied.
    if everyone_entry is None:
        everyone_allow = 0
        everyone_deny = 0
        for bit in access_bits:
            if source_base_mask & bit:
                everyone_allow |= bit
            else:
                everyone_deny |= bit
        source_overwrites = [
            *valid_overwrites,
            {
                "id": source_guild_id,
                "type": 0,
                "allow": str(everyone_allow),
                "deny": str(everyone_deny),
            },
        ]
    else:
        everyone_allow, _ = translate_discord_permissions(
            everyone_entry.get("allow", "0")
        )
        everyone_deny, _ = translate_discord_permissions(
            everyone_entry.get("deny", "0")
        )
        for bit in access_bits:
            if not ((everyone_allow | everyone_deny) & bit):
                if source_base_mask & bit:
                    everyone_allow |= bit
                else:
                    everyone_deny |= bit
        adjusted = dict(everyone_entry)
        adjusted["allow"] = str(everyone_allow)
        adjusted["deny"] = str(everyone_deny)
        source_overwrites = [
            adjusted if item is everyone_entry else item
            for item in valid_overwrites
        ]

    ordered = sorted(
        source_overwrites,
        key=lambda item: (
            0
            if str(item.get("id")) == source_guild_id
            and _integer(item.get("type")) == 0
            else 1
        ),
    )
    applied = 0
    skipped = invalid_overwrite_count
    unsupported_total = unsupported_base

    async def discard_unsafe_channel(message: str) -> tuple[bool, int, int, int]:
        try:
            await bot.channels.delete(destination_channel_id)
        except Exception as delete_error:
            raise DiscordImportError(
                f"{message} Matator could not remove channel {destination_channel_id}; "
                "check that channel manually before retrying."
            ) from delete_error
        return True, applied, skipped, unsupported_total

    for overwrite in ordered:
        if not isinstance(overwrite, Mapping):
            continue

        overwrite_type = _integer(overwrite.get("type"), default=-1)
        source_target_id = str(overwrite.get("id") or "")
        try:
            allow, unsupported_allow = translate_discord_permissions(
                overwrite.get("allow", "0")
            )
            deny, unsupported_deny = translate_discord_permissions(
                overwrite.get("deny", "0")
            )
        except ValueError:
            if source_target_id == source_guild_id:
                skipped += 1
                return await discard_unsafe_channel(
                    "The source default-role access rule was invalid."
                )
            skipped += 1
            continue

        unsupported_total += unsupported_allow + unsupported_deny
        # A deny takes precedence if the source contains contradictory bits.
        allow &= ~deny
        access_change = bool((allow | deny) & access_mask)

        # A member-specific access rule cannot be recreated because this import
        # deliberately does not copy members. Drop the channel rather than let
        # its visibility or voice connectivity become broader than the source.
        if overwrite_type == 1:
            skipped += 1
            if access_change:
                return await discard_unsafe_channel(
                    "A member-specific visibility or connection rule could not be imported."
                )
            continue
        if overwrite_type != 0:
            skipped += 1
            if access_change:
                return await discard_unsafe_channel(
                    "An unrecognised access rule could not be imported."
                )
            continue

        target_id = (
            destination_server_id
            if source_target_id == source_guild_id
            else role_map.get(source_target_id)
        )
        if not target_id:
            skipped += 1
            if access_change:
                return await discard_unsafe_channel(
                    "A role controlling channel visibility or connection was not imported."
                )
            continue

        try:
            await bot.channels.set_overwrite(
                destination_channel_id,
                target_id,
                target=target_id,
                member=False,
                allow=str(allow),
                deny=str(deny),
            )
            applied += 1
        except Exception:
            skipped += 1
            if access_change:
                return await discard_unsafe_channel(
                    "Matator rejected a role-based visibility or connection rule."
                )
            if source_target_id == source_guild_id:
                return await discard_unsafe_channel(
                    "Matator rejected the default-role channel permissions."
                )

    return False, applied, skipped, unsupported_total


async def import_discord_structure(
    bot,
    destination_server_id: str,
    snapshot: Mapping[str, Any],
) -> dict[str, int]:
    """Create the Discord roles/channels inside one Matator server.

    No members, messages, threads or member-specific overwrites are imported.
    Existing Matator resources are not deleted or edited.
    """

    guild = snapshot.get("guild")
    roles = snapshot.get("roles")
    channels = snapshot.get("channels")
    verified = snapshot.get("verified")
    everyone_permissions = snapshot.get("everyone_permissions")
    if not isinstance(guild, Mapping) or not isinstance(roles, list) or not isinstance(channels, list):
        raise DiscordImportError("The source snapshot is incomplete.")
    if not isinstance(verified, Mapping) or verified.get("bixie_has_administrator") is not True:
        raise DiscordImportError("Bixie has not verified Administrator access in the Discord source server.")

    source_guild_id = str(guild.get("id") or "")
    if not source_guild_id or not destination_server_id:
        raise DiscordImportError("The source or destination server ID is missing.")
    if len(roles) > MAX_IMPORT_ROLES or len(channels) > MAX_IMPORT_CHANNELS:
        raise DiscordImportError("The source server exceeds the import limits.")
    try:
        translate_discord_permissions(everyone_permissions)
    except ValueError as error:
        raise DiscordImportError(
            "The source @everyone permission baseline is missing or invalid."
        ) from error

    report = {
        "roles_created": 0,
        "channels_created": 0,
        "categories_created": 0,
        "channel_overwrites_applied": 0,
        "channel_overwrites_skipped": 0,
        "role_colours_sent": 0,
        "role_colours_skipped": 0,
        "unsupported_permissions": 0,
        "unsupported_channel_permissions": 0,
        "member_overwrites_skipped": 0,
        "channels_rejected_for_access_rules": 0,
        "channels_without_parent": 0,
        "failed_resources": 0,
    }

    # Matador's documented overwrite API accepts a role/member ID. This adapter
    # uses the server ID as its default-role reference and fails closed if rejected.
    role_map: dict[str, str] = {source_guild_id: destination_server_id}

    for source_role in sorted(
        (role for role in roles if isinstance(role, Mapping)),
        key=lambda role: _integer(role.get("position")),
    ):
        source_role_id = str(source_role.get("id") or "")
        if not source_role_id or source_role_id == source_guild_id or source_role.get("managed"):
            continue
        try:
            target_id, unsupported, colour_sent = await _create_role(
                bot, destination_server_id, source_role
            )
        except (ApiError, DiscordImportError, ValueError):
            report["failed_resources"] += 1
            continue
        role_map[source_role_id] = target_id
        report["roles_created"] += 1
        report["unsupported_permissions"] += unsupported
        if discord_colour_to_matator(source_role.get("colour")):
            if colour_sent:
                report["role_colours_sent"] += 1
            else:
                report["role_colours_skipped"] += 1

    category_map: dict[str, str] = {}

    supported = [
        channel for channel in channels
        if isinstance(channel, Mapping) and matator_channel_kind(channel.get("type"))
    ]
    source_channels_by_id = {str(channel.get("id")): channel for channel in supported if channel.get("id")}
    categories = sorted(
        [channel for channel in supported if matator_channel_kind(channel.get("type")) == "category"],
        key=lambda channel: _integer(channel.get("position")),
    )
    regular_channels = sorted(
        [channel for channel in supported if matator_channel_kind(channel.get("type")) != "category"],
        key=lambda channel: _integer(channel.get("position")),
    )

    async def create_and_configure_channel(source_channel: Mapping[str, Any], *, category: bool) -> str | None:
        source_channel_id = str(source_channel.get("id") or "")
        parent_source_id = str(source_channel.get("parent_id") or "")
        parent_target_id = category_map.get(parent_source_id) if parent_source_id else None
        parent_source = source_channels_by_id.get(parent_source_id) if parent_source_id else None

        try:
            target_channel_id, parent_sent = await _create_channel(
                bot,
                destination_server_id,
                source_channel,
                parent_id=parent_target_id,
            )
        except (ApiError, DiscordImportError):
            report["failed_resources"] += 1
            return None

        if parent_source_id and not parent_sent:
            report["channels_without_parent"] += 1

        # Discord category rules are inherited by synced channels. Replicate those
        # rules on the child as well, so a missing Matator parent_id cannot expose it.
        inherited = parent_source.get("overwrites", []) if isinstance(parent_source, Mapping) else []
        own = source_channel.get("overwrites", [])
        merged: dict[tuple[str, int], Mapping[str, Any]] = {}
        for overwrite in inherited if isinstance(inherited, list) else []:
            if isinstance(overwrite, Mapping):
                merged[(str(overwrite.get("id") or ""), _integer(overwrite.get("type"), default=-1))] = overwrite
        for overwrite in own if isinstance(own, list) else []:
            if isinstance(overwrite, Mapping):
                merged[(str(overwrite.get("id") or ""), _integer(overwrite.get("type"), default=-1))] = overwrite
        overwrites = list(merged.values())
        default_failed, applied, skipped, unsupported_overwrites = await _apply_channel_overwrites(
            bot,
            destination_server_id,
            source_guild_id,
            target_channel_id,
            overwrites,
            role_map,
            everyone_permissions,
            matator_channel_kind(source_channel.get("type")) or "text",
        )
        report["channel_overwrites_applied"] += applied
        report["channel_overwrites_skipped"] += skipped
        report["unsupported_channel_permissions"] += unsupported_overwrites

        member_overwrites = sum(
            1 for overwrite in overwrites
            if isinstance(overwrite, Mapping) and _integer(overwrite.get("type"), default=-1) == 1
        ) if isinstance(overwrites, list) else 0
        report["member_overwrites_skipped"] += member_overwrites

        if default_failed:
            report["failed_resources"] += 1
            report["channels_rejected_for_access_rules"] += 1
            return None

        report["channels_created"] += 1
        if category:
            report["categories_created"] += 1
        return target_channel_id

    for category in categories:
        target_id = await create_and_configure_channel(category, category=True)
        if target_id:
            category_map[str(category.get("id"))] = target_id

    for channel in regular_channels:
        await create_and_configure_channel(channel, category=False)

    return report

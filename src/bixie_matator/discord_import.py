"""Discord-to-Matator structure import, reconciliation and ordering."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from collections.abc import Mapping
from typing import Any

import aiohttp
from matador import ApiError


log = logging.getLogger("bixie_matator.discord_import")


# Discord permission bit index -> the documented Matator permission bit index.
# Unsupported permissions are deliberately omitted, never guessed.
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
_MANIFEST_VERSION = 1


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


def _manifest_path() -> Path:
    explicit = os.environ.get("BIXIE_MATATOR_IMPORT_STATE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    home = Path(
        os.environ.get("MATATOR_HOME")
        or Path(__file__).resolve().parents[2]
    ).expanduser()
    return home / ".state" / "discord-imports.json"


def _load_manifest() -> dict[str, Any]:
    path = _manifest_path()
    if not path.exists():
        return {"version": _MANIFEST_VERSION, "imports": {}}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise DiscordImportError(
            "The saved import map could not be read. No resources were changed, to prevent duplicates."
        ) from error
    if (
        not isinstance(value, dict)
        or value.get("version") != _MANIFEST_VERSION
        or not isinstance(value.get("imports"), dict)
    ):
        raise DiscordImportError(
            "The saved import map has an unsupported format. No resources were changed."
        )
    return value


def _save_manifest(manifest: Mapping[str, Any]) -> None:
    path = _manifest_path()
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(
            json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except OSError as error:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise DiscordImportError(
            "The import map could not be saved. Stop before retrying and check Matator's local state storage."
        ) from error


def _manifest_key(destination_server_id: str, source_guild_id: str) -> str:
    return f"{destination_server_id}:{source_guild_id}"


def _cached_server(bot: Any, destination_server_id: str) -> Mapping[str, Any]:
    """Find the destination server in Matador's READY/SERVER_UPDATE cache.

    Matador IDs are documented as text, but normalise cache keys and payload IDs
    as strings as well so a numeric JSON ID cannot make an otherwise loaded
    server appear to be missing.
    """

    wanted_id = str(destination_server_id).strip()
    cache = getattr(bot, "cache", None)
    servers = getattr(cache, "servers", None) if cache is not None else None
    getter = getattr(cache, "server", None) if cache is not None else None
    if cache is None or (
        not callable(getter) and not isinstance(servers, Mapping)
    ):
        log.error(
            "Import cannot access the Matador Gateway cache. The installed matador-chat SDK "
            "is too old or does not expose Cache; required range is >=0.5.0,<0.6.0."
        )
        raise DiscordImportError(
            "The installed matador-chat SDK does not provide the Gateway cache required by /import. "
            "Bixie Matator requires matador-chat>=0.5.0,<0.6.0. Refresh Matator's isolated "
            "dependencies and restart the process. No resources were changed."
        )

    server = None
    if callable(getter):
        try:
            server = getter(wanted_id)
        except (KeyError, TypeError, ValueError):
            server = None
        if server is None and wanted_id.isdigit():
            try:
                server = getter(int(wanted_id))
            except (KeyError, TypeError, ValueError):
                server = None

    if not isinstance(server, Mapping) and isinstance(servers, Mapping):
        server = servers.get(wanted_id)
        if server is None and wanted_id.isdigit():
            server = servers.get(int(wanted_id))
        if not isinstance(server, Mapping):
            server = next(
                (
                    candidate for candidate in servers.values()
                    if isinstance(candidate, Mapping)
                    and str(candidate.get("id") or "").strip() == wanted_id
                ),
                None,
            )

    if not isinstance(server, Mapping):
        cached_ids = (
            [str(server_id) for server_id in servers.keys()]
            if isinstance(servers, Mapping)
            else []
        )
        log.error(
            "Import cache lookup failed: requested destination server ID=%r; "
            "cache type=%s; cached server count=%d; cached server IDs=%s.",
            wanted_id,
            type(servers).__name__,
            len(cached_ids),
            ", ".join(cached_ids[:25]) or "none",
        )
        raise DiscordImportError(
            "Matador has not supplied destination server "
            f"{wanted_id} in its Gateway cache. No resources were changed. "
            "Check the Matator Gateway READY/SERVER_CREATE/SERVER_UPDATE diagnostics in the Altare console "
            "and compare the destination ID with the cached server IDs."
        )

    roles = server.get("roles")
    channels = server.get("channels")
    if not isinstance(roles, list) or not isinstance(channels, list):
        log.error(
            "Import cache entry is incomplete for destination server ID=%r: "
            "roles type=%s; channels type=%s.",
            wanted_id,
            type(roles).__name__,
            type(channels).__name__,
        )
        raise DiscordImportError(
            "Matador's cached destination server is missing its role or channel list. "
            "No resources were changed; check the SERVER_UPDATE diagnostics in the Altare console."
        )
    return server


def _resource_id(result: Any) -> str | None:
    """Extract the ID from an API response without assuming one wrapper shape."""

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


def _normalised_permission(value: Any) -> str | None:
    if value is None:
        return None
    parsed = _integer(value, default=-1)
    return str(parsed) if parsed >= 0 else None


def _normalised_colour(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        return discord_colour_to_matator(value)
    text = str(value).strip().upper()
    if not text:
        return None
    if not text.startswith("#"):
        text = f"#{text}"
    if len(text) == 7:
        try:
            int(text[1:], 16)
            return text
        except ValueError:
            return None
    return None


def _safe_resource_name(value: Any, fallback: str) -> str:
    name = str(value or "").strip()
    return (name or fallback)[:100]


def _importable_roles(snapshot_roles: list[Any], source_guild_id: str) -> list[Mapping[str, Any]]:
    return [
        role for role in snapshot_roles
        if isinstance(role, Mapping)
        and str(role.get("id") or "") != source_guild_id
        and not role.get("managed")
        and str(role.get("id") or "")
    ]


def _match_previous_roles(
    source_roles: list[Mapping[str, Any]],
    destination_roles: list[Any],
) -> dict[str, str]:
    """Adopt a prior import once, using unique name + translated permission matches."""

    available = [
        role for role in destination_roles
        if isinstance(role, Mapping) and str(role.get("id") or "")
    ]
    used: set[str] = set()
    mapping: dict[str, str] = {}

    for source_role in sorted(source_roles, key=lambda item: _integer(item.get("position"))):
        source_id = str(source_role.get("id") or "")
        source_name = _safe_resource_name(source_role.get("name"), "Imported role")
        expected_permissions, _ = translate_discord_permissions(
            source_role.get("permissions", "0")
        )
        same_name = [
            role for role in available
            if str(role.get("name") or "") == source_name
            and str(role.get("id")) not in used
        ]
        exact_permissions = [
            role for role in same_name
            if _normalised_permission(role.get("permissions")) == str(expected_permissions)
        ]
        candidates = exact_permissions or [
            role for role in same_name
            if _normalised_permission(role.get("permissions")) is None
        ]
        expected_colour = discord_colour_to_matator(source_role.get("colour"))
        if len(candidates) > 1 and expected_colour:
            colour_matches = [
                role for role in candidates
                if _normalised_colour(role.get("color", role.get("colour"))) == expected_colour
            ]
            if colour_matches:
                candidates = colour_matches
        if len(candidates) == 1:
            target_id = str(candidates[0]["id"])
            mapping[source_id] = target_id
            used.add(target_id)

    return mapping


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


async def _create_role(bot: Any, destination_server_id: str, source_role: Mapping[str, Any]):
    source_permissions, unsupported = translate_discord_permissions(
        source_role.get("permissions", "0")
    )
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


async def _update_role(
    bot: Any,
    destination_server_id: str,
    target_role_id: str,
    source_role: Mapping[str, Any],
) -> int:
    permissions, unsupported = translate_discord_permissions(
        source_role.get("permissions", "0")
    )
    fields = {
        "name": _safe_resource_name(source_role.get("name"), "Imported role"),
        "permissions": str(permissions),
        "color": discord_colour_to_matator(source_role.get("colour")),
        "hoist": bool(source_role.get("hoist")),
        "mentionable": bool(source_role.get("mentionable")),
    }
    await bot.roles.edit(destination_server_id, target_role_id, **fields)
    return unsupported


async def _apply_role_order(
    bot: Any,
    destination_server_id: str,
    destination_roles: list[Any],
    source_roles: list[Mapping[str, Any]],
    role_map: Mapping[str, str],
) -> bool:
    """Reorder imported roles from highest Discord rank to lowest, retaining other roles."""

    if not role_map:
        return False
    current_ids = [
        str(role.get("id"))
        for role in destination_roles
        if isinstance(role, Mapping)
        and role.get("id")
        and str(role.get("id")) != destination_server_id
    ]
    if not current_ids:
        current_ids = []

    desired_import_order = [
        role_map[str(role["id"])]
        for role in sorted(
            source_roles,
            key=lambda item: _integer(item.get("position")),
            reverse=True,
        )
        if str(role.get("id") or "") in role_map
    ]
    imported_ids = set(desired_import_order)
    slots = [index for index, role_id in enumerate(current_ids) if role_id in imported_ids]
    if slots:
        for index, role_id in zip(slots, desired_import_order):
            current_ids[index] = role_id
        present = set(current_ids)
        missing = [role_id for role_id in desired_import_order if role_id not in present]
        current_ids = missing + current_ids
    else:
        current_ids = desired_import_order + current_ids

    # The API takes the complete role-id array in display order.
    if not current_ids:
        return False
    await bot.roles.reorder(destination_server_id, body=current_ids)
    return True


async def _create_channel(
    bot: Any,
    destination_server_id: str,
    source_channel: Mapping[str, Any],
) -> str:
    kind = matator_channel_kind(source_channel.get("type"))
    if not kind:
        raise DiscordImportError("This Discord channel type is not supported by Matator.")
    name = _safe_resource_name(source_channel.get("name"), "imported-channel")
    created = await bot.channels.create(
        destination_server_id,
        name=name,
        kind=kind,
    )
    channel_id = _resource_id(created)
    if not channel_id:
        raise DiscordImportError(f"Matator did not return an ID for the channel '{name}'.")
    return channel_id


def _access_bits_for_channel(channel_kind: str) -> int:
    mask = MATATOR_VIEW_CHANNEL
    if channel_kind in {"voice", "stage"}:
        mask |= MATATOR_CONNECT
    return mask


async def _apply_channel_overwrites(
    bot: Any,
    destination_server_id: str,
    source_guild_id: str,
    destination_channel_id: str,
    source_overwrites: Any,
    role_map: Mapping[str, str],
    source_everyone_permissions: Any,
    channel_kind: str,
) -> tuple[bool, int, int, int]:
    """Apply role/default overwrites; retain channels when user-specific rules are omitted.

    Returns (default_rule_failed, applied_count, skipped_count, unsupported_count).
    Member-specific access exceptions cannot be represented without importing members.
    For those access bits, @everyone is denied by default; imported role grants can still
    provide access. Administrators must review these channels after the import.
    """

    if not isinstance(source_overwrites, list):
        source_overwrites = []

    access_mask = _access_bits_for_channel(channel_kind)
    access_bits = [
        bit for bit in (MATATOR_VIEW_CHANNEL, MATATOR_CONNECT)
        if access_mask & bit
    ]
    source_base_mask, unsupported_base = translate_discord_permissions(
        source_everyone_permissions
    )
    valid_overwrites = [item for item in source_overwrites if isinstance(item, Mapping)]
    skipped = len(source_overwrites) - len(valid_overwrites)
    unsupported_total = unsupported_base
    forced_default_deny = 0

    parsed_overwrites: list[tuple[Mapping[str, Any], int, int]] = []
    everyone_entry = None
    for item in valid_overwrites:
        target_id = str(item.get("id") or "")
        target_type = _integer(item.get("type"), default=-1)
        try:
            allow, unsupported_allow = translate_discord_permissions(item.get("allow", "0"))
            deny, unsupported_deny = translate_discord_permissions(item.get("deny", "0"))
        except ValueError:
            skipped += 1
            if target_id == source_guild_id and target_type == 0:
                return True, 0, skipped, unsupported_total
            continue
        unsupported_total += unsupported_allow + unsupported_deny
        allow &= ~deny
        parsed_overwrites.append((item, allow, deny))
        if target_type == 0 and target_id == source_guild_id:
            everyone_entry = (item, allow, deny)

    # Member exceptions and unmapped role access rules are deliberately omitted.
    # Keep the channel, but deny the affected access bits to the default role so
    # that dropping an individual rule does not turn the whole channel public.
    for item, allow, deny in parsed_overwrites:
        target_type = _integer(item.get("type"), default=-1)
        target_id = str(item.get("id") or "")
        access_change = (allow | deny) & access_mask
        if target_type == 1:
            forced_default_deny |= access_change
        elif target_type == 0 and target_id != source_guild_id:
            if target_id not in role_map:
                forced_default_deny |= access_change
        elif target_type != 0:
            forced_default_deny |= access_change

    if everyone_entry is None:
        everyone_allow = source_base_mask & access_mask
        everyone_deny = access_mask & ~source_base_mask
    else:
        _, everyone_allow, everyone_deny = everyone_entry
        for bit in access_bits:
            if not ((everyone_allow | everyone_deny) & bit):
                if source_base_mask & bit:
                    everyone_allow |= bit
                else:
                    everyone_deny |= bit

    everyone_allow &= ~forced_default_deny
    everyone_deny |= forced_default_deny
    ordered: list[tuple[str, int, int]] = [
        (destination_server_id, everyone_allow, everyone_deny)
    ]
    for item, allow, deny in parsed_overwrites:
        target_type = _integer(item.get("type"), default=-1)
        source_target_id = str(item.get("id") or "")
        if target_type != 0 or source_target_id == source_guild_id:
            if target_type == 1:
                skipped += 1
            elif target_type != 0:
                skipped += 1
            continue
        target_id = role_map.get(source_target_id)
        if not target_id:
            skipped += 1
            continue
        if forced_default_deny:
            # A missing member-specific exception cannot safely be represented.
            # Prevent a role-level channel allow from undoing the conservative
            # default deny for the affected visibility/connectivity bits.
            allow &= ~forced_default_deny
            deny |= forced_default_deny
        ordered.append((target_id, allow, deny))

    applied = 0
    for index, (target_id, allow, deny) in enumerate(ordered):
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
            if index == 0:
                return True, applied, skipped, unsupported_total

    return False, applied, skipped, unsupported_total


def _ordered_source_channels(
    source_channels: list[Mapping[str, Any]],
    channel_map: Mapping[str, str],
    category_map: Mapping[str, str],
) -> list[dict[str, str | None]]:
    """Return a top-to-bottom channel order with each category followed by its children."""

    by_id = {
        str(channel.get("id") or ""): channel
        for channel in source_channels
        if channel.get("id")
    }
    children: dict[str, list[Mapping[str, Any]]] = {}
    roots: list[Mapping[str, Any]] = []

    for channel in source_channels:
        parent_id = str(channel.get("parent_id") or "")
        if parent_id in category_map:
            children.setdefault(parent_id, []).append(channel)
        else:
            roots.append(channel)

    roots.sort(key=lambda item: (_integer(item.get("position")), str(item.get("id") or "")))
    for items in children.values():
        items.sort(key=lambda item: (_integer(item.get("position")), str(item.get("id") or "")))

    ordered: list[dict[str, str | None]] = []
    seen: set[str] = set()

    def add(channel: Mapping[str, Any], parent_target_id: str | None) -> None:
        source_id = str(channel.get("id") or "")
        target_id = channel_map.get(source_id)
        if not target_id or source_id in seen:
            return
        seen.add(source_id)
        ordered.append({"id": target_id, "parent_id": parent_target_id})

    for root in roots:
        root_id = str(root.get("id") or "")
        kind = matator_channel_kind(root.get("type"))
        add(root, None)
        if kind == "category":
            target_category = category_map.get(root_id)
            for child in children.get(root_id, []):
                add(child, target_category)

    # A malformed or unsupported parent reference must not hide a channel from the ordering pass.
    for channel in sorted(
        source_channels,
        key=lambda item: (_integer(item.get("position")), str(item.get("id") or "")),
    ):
        source_id = str(channel.get("id") or "")
        if source_id in seen:
            continue
        parent_source_id = str(channel.get("parent_id") or "")
        add(channel, category_map.get(parent_source_id))

    return ordered


async def _apply_channel_order(
    bot: Any,
    destination_server_id: str,
    destination_channels: list[Any],
    imported_order: list[dict[str, str | None]],
) -> bool:
    """Send the complete channel order while retaining unrelated destination channels."""

    imported_ids = {item["id"] for item in imported_order if item.get("id")}
    current = [
        {
            "id": str(channel.get("id")),
            "parent_id": (
                str(channel.get("parent_id"))
                if channel.get("parent_id") is not None
                else None
            ),
        }
        for channel in destination_channels
        if isinstance(channel, Mapping) and channel.get("id")
    ]
    slots = [
        index for index, item in enumerate(current)
        if item["id"] in imported_ids
    ]
    ordered_imported = [item for item in imported_order if item.get("id")]
    if slots:
        for index, item in zip(slots, ordered_imported):
            current[index] = item
        present = {item["id"] for item in current}
        missing = [item for item in ordered_imported if item["id"] not in present]
        current = missing + current
    else:
        current = ordered_imported + current

    if not current:
        return False
    await bot.channels.reorder(destination_server_id, body=current)
    return True


async def import_discord_structure(
    bot: Any,
    destination_server_id: str,
    snapshot: Mapping[str, Any],
) -> dict[str, int]:
    """Create once, then reconcile the same Discord source without making duplicates."""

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

    server_state = _cached_server(bot, destination_server_id)
    destination_roles = [
        role for role in server_state.get("roles", [])
        if isinstance(role, Mapping) and role.get("id")
    ]
    destination_channels = [
        channel for channel in server_state.get("channels", [])
        if isinstance(channel, Mapping) and channel.get("id")
    ]

    manifest = _load_manifest()
    key = _manifest_key(destination_server_id, source_guild_id)
    existing_record = manifest["imports"].get(key)
    has_saved_record = isinstance(existing_record, Mapping)
    record = dict(existing_record) if has_saved_record else {}
    raw_role_manifest = record.get("roles", {})
    raw_channel_manifest = record.get("channels", {})
    if not isinstance(raw_role_manifest, Mapping) or not isinstance(raw_channel_manifest, Mapping):
        raise DiscordImportError("The saved import map is invalid. No resources were changed.")
    role_manifest = dict(raw_role_manifest)
    channel_manifest = dict(raw_channel_manifest)

    source_roles = _importable_roles(roles, source_guild_id)
    source_channels = [
        channel for channel in channels
        if isinstance(channel, Mapping) and matator_channel_kind(channel.get("type"))
        and str(channel.get("id") or "")
    ]

    report = {
        "roles_created": 0,
        "roles_updated": 0,
        "roles_missing": 0,
        "roles_reordered": 0,
        "channels_created": 0,
        "channels_updated": 0,
        "categories_created": 0,
        "categories_updated": 0,
        "channels_reordered": 0,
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

    role_map: dict[str, str] = {source_guild_id: destination_server_id}
    destination_role_ids = {
        str(role.get("id")): role for role in destination_roles if role.get("id")
    }

    # A previous release created roles but did not keep an ID map. Adopt those roles
    # only when most of the source roles match uniquely by exact name and permissions.
    # This recognises the user's already-imported roles and prevents a second set.
    if role_manifest:
        for source_id, target_id in role_manifest.items():
            if str(target_id) in destination_role_ids:
                role_map[str(source_id)] = str(target_id)
    elif not has_saved_record:
        adopted = _match_previous_roles(source_roles, destination_roles)
        adoption_threshold = max(1, (len(source_roles) + 1) // 2) if source_roles else 1
        if len(adopted) >= adoption_threshold:
            role_map.update(adopted)
            role_manifest.update(adopted)

    reconciliation_mode = bool(role_manifest) or has_saved_record

    # First-time imports create roles. A reconciliation never creates additional roles:
    # unmatched source roles are reported instead of producing duplicates.
    if not reconciliation_mode:
        for source_role in sorted(source_roles, key=lambda item: _integer(item.get("position"))):
            source_role_id = str(source_role.get("id") or "")
            try:
                target_id, unsupported, colour_sent = await _create_role(
                    bot, destination_server_id, source_role
                )
            except (ApiError, DiscordImportError, ValueError):
                report["failed_resources"] += 1
                continue
            role_map[source_role_id] = target_id
            role_manifest[source_role_id] = target_id
            report["roles_created"] += 1
            report["unsupported_permissions"] += unsupported
            colour = discord_colour_to_matator(source_role.get("colour"))
            if colour:
                if colour_sent:
                    report["role_colours_sent"] += 1
                else:
                    report["role_colours_skipped"] += 1
            destination_roles.append({
                "id": target_id,
                "name": _safe_resource_name(source_role.get("name"), "Imported role"),
                "permissions": str(translate_discord_permissions(source_role.get("permissions", "0"))[0]),
                "color": colour,
                "position": 0,
            })
            destination_role_ids[target_id] = destination_roles[-1]
            manifest["imports"][key] = {"roles": role_manifest, "channels": channel_manifest}
            _save_manifest(manifest)

    else:
        for source_role in source_roles:
            source_role_id = str(source_role.get("id") or "")
            target_id = role_map.get(source_role_id)
            if not target_id:
                report["roles_missing"] += 1
                continue
            if target_id not in destination_role_ids:
                report["roles_missing"] += 1
                continue
            try:
                unsupported = await _update_role(
                    bot, destination_server_id, target_id, source_role
                )
            except (ApiError, DiscordImportError, ValueError):
                report["failed_resources"] += 1
                continue
            report["roles_updated"] += 1
            report["unsupported_permissions"] += unsupported
            colour = discord_colour_to_matator(source_role.get("colour"))
            if colour:
                report["role_colours_sent"] += 1
            destination_role_ids[target_id] = {
                **destination_role_ids[target_id],
                "name": _safe_resource_name(source_role.get("name"), "Imported role"),
                "permissions": str(translate_discord_permissions(source_role.get("permissions", "0"))[0]),
                "color": colour,
            }

    try:
        if await _apply_role_order(
            bot,
            destination_server_id,
            destination_roles,
            source_roles,
            role_map,
        ):
            report["roles_reordered"] = 1
    except Exception:
        report["failed_resources"] += 1

    # Keep the map available before channel work so a partial run can be resumed safely.
    manifest["imports"][key] = {"roles": role_manifest, "channels": channel_manifest}
    _save_manifest(manifest)

    category_source_ids = {
        str(channel.get("id"))
        for channel in source_channels
        if matator_channel_kind(channel.get("type")) == "category"
    }
    category_map: dict[str, str] = {}

    # Reuse saved channel IDs on every later run. The previous buggy version deleted
    # all channels when it encountered a member-only permission, so the first repair
    # run has no saved channel map and creates the missing channels exactly once.
    existing_channel_ids = {
        str(channel.get("id")) for channel in destination_channels if channel.get("id")
    }
    channel_map: dict[str, str] = {}
    for source_channel_id, target_channel_id in channel_manifest.items():
        target_channel_id = str(target_channel_id)
        if target_channel_id in existing_channel_ids:
            channel_map[str(source_channel_id)] = target_channel_id
    reused_channel_ids = set(channel_map)

    # Resume partial imports by creating only source channels that have no saved,
    # live destination ID. Successfully imported channels are never duplicated.
    categories = [
        channel for channel in source_channels
        if matator_channel_kind(channel.get("type")) == "category"
    ]
    regular_channels = [
        channel for channel in source_channels
        if matator_channel_kind(channel.get("type")) != "category"
    ]
    categories.sort(key=lambda item: (_integer(item.get("position")), str(item.get("id") or "")))
    regular_channels.sort(key=lambda item: (_integer(item.get("position")), str(item.get("id") or "")))

    for source_channel in [*categories, *regular_channels]:
        source_channel_id = str(source_channel.get("id") or "")
        if source_channel_id in channel_map:
            continue
        try:
            target_id = await _create_channel(
                bot, destination_server_id, source_channel
            )
        except (ApiError, DiscordImportError):
            report["failed_resources"] += 1
            continue
        channel_map[source_channel_id] = target_id
        channel_manifest[source_channel_id] = target_id
        destination_channels.append({
            "id": target_id,
            "name": _safe_resource_name(source_channel.get("name"), "imported-channel"),
            "kind": matator_channel_kind(source_channel.get("type")),
            "position": 0,
            "parent_id": None,
            "overwrites": [],
        })
        existing_channel_ids.add(target_id)
        report["channels_created"] += 1
        if matator_channel_kind(source_channel.get("type")) == "category":
            report["categories_created"] += 1
        manifest["imports"][key] = {"roles": role_manifest, "channels": channel_manifest}
        _save_manifest(manifest)

    for channel in source_channels:
        source_id = str(channel.get("id") or "")
        target_id = channel_map.get(source_id)
        if not target_id:
            report["failed_resources"] += 1
            continue
        if source_id in reused_channel_ids:
            try:
                await bot.channels.edit(
                    target_id,
                    name=_safe_resource_name(channel.get("name"), "imported-channel"),
                )
                report["channels_updated"] += 1
                if matator_channel_kind(channel.get("type")) == "category":
                    report["categories_updated"] += 1
            except Exception:
                report["failed_resources"] += 1

    for channel in source_channels:
        source_id = str(channel.get("id") or "")
        if matator_channel_kind(channel.get("type")) == "category" and source_id in channel_map:
            category_map[source_id] = channel_map[source_id]

    source_channels_by_id = {
        str(channel.get("id")): channel for channel in source_channels if channel.get("id")
    }

    for source_channel in source_channels:
        source_channel_id = str(source_channel.get("id") or "")
        target_channel_id = channel_map.get(source_channel_id)
        if not target_channel_id:
            continue
        parent_source_id = str(source_channel.get("parent_id") or "")
        parent_source = source_channels_by_id.get(parent_source_id)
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
        report["member_overwrites_skipped"] += sum(
            1 for overwrite in overwrites
            if isinstance(overwrite, Mapping)
            and _integer(overwrite.get("type"), default=-1) == 1
        )
        if default_failed:
            # Without a working default-role access rule, retaining the channel
            # could expose private content. Keep the fail-closed deletion here.
            try:
                await bot.channels.delete(target_channel_id)
            except Exception as delete_error:
                raise DiscordImportError(
                    f"Matator rejected the default access rule and could not remove channel "
                    f"{target_channel_id}; check it manually before retrying."
                ) from delete_error
            channel_map.pop(source_channel_id, None)
            channel_manifest.pop(source_channel_id, None)
            category_map.pop(source_channel_id, None)
            existing_channel_ids.discard(target_channel_id)
            destination_channels[:] = [
                channel for channel in destination_channels
                if str(channel.get("id") or "") != target_channel_id
            ]
            if source_channel_id in reused_channel_ids:
                report["channels_updated"] = max(0, report["channels_updated"] - 1)
                if matator_channel_kind(source_channel.get("type")) == "category":
                    report["categories_updated"] = max(0, report["categories_updated"] - 1)
            else:
                report["channels_created"] = max(0, report["channels_created"] - 1)
                if matator_channel_kind(source_channel.get("type")) == "category":
                    report["categories_created"] = max(0, report["categories_created"] - 1)
            report["channels_rejected_for_access_rules"] += 1
            report["failed_resources"] += 1
            continue

    for source_id in category_source_ids:
        if source_id not in category_map or source_id not in channel_map:
            continue

    ordered_channels = _ordered_source_channels(
        source_channels,
        channel_map,
        category_map,
    )
    for item in ordered_channels:
        source_channel = source_channels_by_id.get(
            next(
                (
                    source_id for source_id, target_id in channel_map.items()
                    if target_id == item["id"]
                ),
                "",
            )
        )
        if source_channel and source_channel.get("parent_id"):
            if not item.get("parent_id"):
                report["channels_without_parent"] += 1

    try:
        if await _apply_channel_order(
            bot,
            destination_server_id,
            destination_channels,
            ordered_channels,
        ):
            report["channels_reordered"] = 1
    except Exception:
        report["failed_resources"] += 1

    manifest["imports"][key] = {
        "roles": role_manifest,
        "channels": channel_map,
    }
    _save_manifest(manifest)
    return report

"""Matator-native role management commands."""

from __future__ import annotations

from typing import Any, Mapping

from matador import ApiError, Bot


ADMIN_PERMISSION = 1 << 0
MANAGE_ROLES_PERMISSION = 1 << 2

# Conservative allow-list from the checked Matator permission reference.
SAFE_ROLE_PERMISSIONS = sum(1 << bit for bit in (4, 10, 11, 14, 15, 16, 18, 19, 20, 21, 22))


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def extract_server_id(interaction_data: Mapping[str, Any]) -> str | None:
    """Read a Matator server ID from the raw interaction context."""

    server_id = interaction_data.get("server_id")
    if server_id:
        return str(server_id)
    server = interaction_data.get("server")
    if isinstance(server, Mapping) and server.get("id"):
        return str(server["id"])
    if isinstance(server, str) and server.strip():
        return server.strip()
    return None


def extract_permission_mask(interaction_data: Mapping[str, Any]) -> int | None:
    """Read a caller permission mask; unknown data never grants access."""

    member = _as_mapping(interaction_data.get("member"))
    candidates = (
        interaction_data.get("permissions"),
        interaction_data.get("permission_mask"),
        member.get("permissions"),
        member.get("permission_mask"),
    )
    for candidate in candidates:
        if isinstance(candidate, bool):
            continue
        if isinstance(candidate, int):
            return candidate if candidate >= 0 else None
        if isinstance(candidate, str):
            try:
                parsed = int(candidate, 0)
            except ValueError:
                continue
            return parsed if parsed >= 0 else None
    return None


def has_manage_roles(permission_mask: int | None) -> bool:
    """Only Matador Admin or Manage roles may use role-management commands."""

    if permission_mask is None:
        return False
    return bool(permission_mask & (ADMIN_PERMISSION | MANAGE_ROLES_PERMISSION))


def extract_option_id(value: Any) -> str | None:
    """Normalise a Matador person/role option to its ID."""

    if isinstance(value, Mapping):
        value = value.get("id") or value.get("user_id") or value.get("role_id")
    if value is None or isinstance(value, bool):
        return None
    result = str(value).strip()
    return result or None


def validate_role_permission_mask(value: Any) -> int:
    """Allow only the documented low-risk permission bits on newly created roles."""

    if value is None:
        return 0
    if isinstance(value, bool):
        raise ValueError("The permissions value must be a whole number.")
    try:
        mask = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("The permissions value must be a whole number.") from error
    if mask < 0 or (mask & ~SAFE_ROLE_PERMISSIONS):
        raise ValueError(
            "That permission set includes restricted or unmapped bits. "
            "Only the documented safe permission set is accepted for new roles."
        )
    return mask


async def _authorise(interaction) -> str | None:
    data = _as_mapping(interaction.data)
    server_id = extract_server_id(data)
    if not server_id:
        await interaction.reply(
            "I could not verify the Matador server context, so no role changes were made.",
            private=True,
        )
        return None

    permission_mask = extract_permission_mask(data)
    if not has_manage_roles(permission_mask):
        await interaction.reply(
            "You need the Matador Manage roles or Admin permission to use this command.",
            private=True,
        )
        return None
    return server_id


async def _finish(interaction, operation, success_message: str) -> None:
    await interaction.wait(content="Updating roles…", private=True)
    try:
        await operation()
    except ApiError as error:
        await interaction.edit(
            f"Matador rejected the role operation (HTTP {error.status}). "
            "Check the bot's server permissions and role hierarchy."
        )
    except (ValueError, TypeError):
        await interaction.edit("The role information was not valid. No changes were made.")
    except Exception:
        await interaction.edit("The role operation failed. No changes were made.")
    else:
        await interaction.edit(success_message)


def register_role_commands(bot: Bot) -> None:
    """Register role operations using Matador's native API and permission bits."""

    @bot.command(
        "role-create",
        "Create a role with no permissions unless a safe permission mask is supplied",
        options=[
            {"name": "name", "about": "Name for the new role", "kind": "text", "required": True},
            {"name": "permissions", "about": "Optional safe Matador permission mask", "kind": "number"},
        ],
    )
    async def role_create(interaction, name, permissions=None):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_name = str(name or "").strip()
        if not role_name or len(role_name) > 100:
            await interaction.reply("Role names must contain between 1 and 100 characters.", private=True)
            return
        try:
            mask = validate_role_permission_mask(permissions)
        except ValueError as error:
            await interaction.reply(str(error), private=True)
            return

        await _finish(
            interaction,
            lambda: bot.roles.create(server_id, name=role_name, permissions=str(mask)),
            f"Role **{role_name}** has been created.",
        )

    @bot.command(
        "role-rename",
        "Rename an existing role",
        options=[
            {"name": "role", "about": "Role to rename", "kind": "role", "required": True},
            {"name": "name", "about": "New role name", "kind": "text", "required": True},
        ],
    )
    async def role_rename(interaction, role, name):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_id = extract_option_id(role)
        role_name = str(name or "").strip()
        if not role_id or not role_name or len(role_name) > 100:
            await interaction.reply("Choose a valid role and a name of 1–100 characters.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.roles.edit(server_id, role_id, name=role_name),
            "The role has been renamed.",
        )

    @bot.command(
        "role-delete",
        "Delete a role after explicit confirmation",
        options=[
            {"name": "role", "about": "Role to delete", "kind": "role", "required": True},
            {"name": "confirm", "about": "Confirm that this role should be deleted", "kind": "flag", "required": True},
        ],
    )
    async def role_delete(interaction, role, confirm):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_id = extract_option_id(role)
        if not role_id:
            await interaction.reply("Choose a valid role.", private=True)
            return
        if confirm is not True:
            await interaction.reply("Set confirm to true to delete this role.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.roles.delete(server_id, role_id),
            "The role has been deleted.",
        )

    @bot.command(
        "role-assign",
        "Assign an existing role to a member",
        options=[
            {"name": "person", "about": "Member who should receive the role", "kind": "person", "required": True},
            {"name": "role", "about": "Role to assign", "kind": "role", "required": True},
        ],
    )
    async def role_assign(interaction, person, role):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        person_id, role_id = extract_option_id(person), extract_option_id(role)
        if not person_id or not role_id:
            await interaction.reply("Choose a valid member and role.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.members.add_role(server_id, person_id, role_id),
            "The role has been assigned.",
        )

    @bot.command(
        "role-remove",
        "Remove a role from a member",
        options=[
            {"name": "person", "about": "Member who should lose the role", "kind": "person", "required": True},
            {"name": "role", "about": "Role to remove", "kind": "role", "required": True},
        ],
    )
    async def role_remove(interaction, person, role):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        person_id, role_id = extract_option_id(person), extract_option_id(role)
        if not person_id or not role_id:
            await interaction.reply("Choose a valid member and role.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.members.remove_role(server_id, person_id, role_id),
            "The role has been removed from the member.",
        )


    @bot.command("roles", "List the roles visible in this Matator server")
    async def roles(interaction):
        data = _as_mapping(getattr(interaction, "data", None))
        server_id = extract_server_id(data)
        if not server_id:
            await interaction.reply("I could not verify the current Matator server context.", private=True)
            return
        cache = getattr(bot, "cache", None)
        server = None
        getter = getattr(cache, "server", None)
        if callable(getter):
            server = getter(server_id)
        if not isinstance(server, Mapping):
            servers = getattr(cache, "servers", None)
            server = servers.get(server_id) if isinstance(servers, Mapping) else None
        records = server.get("roles", []) if isinstance(server, Mapping) else []
        if not isinstance(records, list):
            await interaction.reply("Role data is unavailable in the current Matator cache.", private=True)
            return

        visible = [
            item for item in records
            if isinstance(item, Mapping)
            and item.get("id")
            and str(item.get("id")) != server_id
            and str(item.get("name") or "").casefold() != "@everyone"
        ]
        def position(item):
            try:
                return int(item.get("position") or 0)
            except (TypeError, ValueError):
                return 0
        visible.sort(key=position, reverse=True)
        if not visible:
            await interaction.reply("No additional roles are available in this server cache.", private=True)
            return
        lines = [
            f"{index}. {str(item.get('name') or 'Unnamed role')[:80]} "
            f"(position {position(item)})"
            for index, item in enumerate(visible[:20], start=1)
        ]
        remaining = len(visible) - len(lines)
        if remaining > 0:
            lines.append(f"…and {remaining} more.")
        await interaction.reply(
            f"**Server roles · {len(visible)} total**\\n" + "\\n".join(lines),
            private=True,
        )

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
        raise ValueError("El valor de permisos debe ser un número entero.")
    try:
        mask = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("El valor de permisos debe ser un número entero.") from error
    if mask < 0 or (mask & ~SAFE_ROLE_PERMISSIONS):
        raise ValueError(
            "Ese conjunto incluye permisos restringidos o sin asignar. "
            "Para los roles nuevos solo se admite el conjunto de permisos seguros documentado."
        )
    return mask


async def _authorise(interaction) -> str | None:
    data = _as_mapping(interaction.data)
    server_id = extract_server_id(data)
    if not server_id:
        await interaction.reply(
            "No pude verificar el servidor de Matator; no se modificó ningún rol.",
            private=True,
        )
        return None

    permission_mask = extract_permission_mask(data)
    if not has_manage_roles(permission_mask):
        await interaction.reply(
            "Necesitas el permiso Administrar roles o Administrador de Matator para usar esta función.",
            private=True,
        )
        return None
    return server_id


async def _finish(interaction, operation, success_message: str) -> None:
    await interaction.wait(content="Actualizando roles…", private=True)
    try:
        await operation()
    except ApiError as error:
        await interaction.edit(
            f"Matator rechazó la operación del rol (HTTP {error.status}). "
            "Revisa los permisos del bot en el servidor y la jerarquía de roles."
        )
    except (ValueError, TypeError):
        await interaction.edit("La información del rol no es válida. No se realizaron cambios.")
    except Exception:
        await interaction.edit("La operación del rol falló. No se realizaron cambios.")
    else:
        await interaction.edit(success_message)


def register_role_commands(bot: Bot) -> None:
    """Register role operations using Matador's native API and permission bits."""

    @bot.command(
        "role-create",
        "Crea un rol sin permisos, salvo que indiques una máscara de permisos segura",
        options=[
            {"name": "name", "about": "Nombre del rol nuevo", "kind": "text", "required": True},
            {"name": "permissions", "about": "Máscara opcional de permisos seguros de Matator", "kind": "number"},
        ],
    )
    async def role_create(interaction, name, permissions=None):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_name = str(name or "").strip()
        if not role_name or len(role_name) > 100:
            await interaction.reply("El nombre del rol debe tener entre 1 y 100 caracteres.", private=True)
            return
        try:
            mask = validate_role_permission_mask(permissions)
        except ValueError as error:
            await interaction.reply(str(error), private=True)
            return

        await _finish(
            interaction,
            lambda: bot.roles.create(server_id, name=role_name, permissions=str(mask)),
            f"Se creó el rol **{role_name}**.",
        )

    @bot.command(
        "role-rename",
        "Cambia el nombre de un rol existente",
        options=[
            {"name": "role", "about": "Rol al que quieres cambiar el nombre", "kind": "role", "required": True},
            {"name": "name", "about": "Nombre nuevo del rol", "kind": "text", "required": True},
        ],
    )
    async def role_rename(interaction, role, name):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_id = extract_option_id(role)
        role_name = str(name or "").strip()
        if not role_id or not role_name or len(role_name) > 100:
            await interaction.reply("Selecciona un rol válido y un nombre de entre 1 y 100 caracteres.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.roles.edit(server_id, role_id, name=role_name),
            "Se cambió el nombre del rol.",
        )

    @bot.command(
        "role-delete",
        "Elimina un rol después de confirmarlo",
        options=[
            {"name": "role", "about": "Rol que quieres eliminar", "kind": "role", "required": True},
            {"name": "confirm", "about": "Confirma que quieres eliminar este rol", "kind": "flag", "required": True},
        ],
    )
    async def role_delete(interaction, role, confirm):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        role_id = extract_option_id(role)
        if not role_id:
            await interaction.reply("Selecciona un rol válido.", private=True)
            return
        if confirm is not True:
            await interaction.reply("Activa la confirmación para eliminar este rol.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.roles.delete(server_id, role_id),
            "Se eliminó el rol.",
        )

    @bot.command(
        "role-assign",
        "Asigna un rol existente a un miembro",
        options=[
            {"name": "person", "about": "Miembro que recibirá el rol", "kind": "person", "required": True},
            {"name": "role", "about": "Rol que quieres asignar", "kind": "role", "required": True},
        ],
    )
    async def role_assign(interaction, person, role):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        person_id, role_id = extract_option_id(person), extract_option_id(role)
        if not person_id or not role_id:
            await interaction.reply("Selecciona un miembro y un rol válidos.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.members.add_role(server_id, person_id, role_id),
            "Se asignó el rol.",
        )

    @bot.command(
        "role-remove",
        "Retira un rol a un miembro",
        options=[
            {"name": "person", "about": "Miembro al que se le retirará el rol", "kind": "person", "required": True},
            {"name": "role", "about": "Rol que quieres retirar", "kind": "role", "required": True},
        ],
    )
    async def role_remove(interaction, person, role):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        person_id, role_id = extract_option_id(person), extract_option_id(role)
        if not person_id or not role_id:
            await interaction.reply("Selecciona un miembro y un rol válidos.", private=True)
            return
        await _finish(
            interaction,
            lambda: bot.members.remove_role(server_id, person_id, role_id),
            "Se retiró el rol al miembro.",
        )


    @bot.command("roles", "Muestra los roles visibles de este servidor de Matator")
    async def roles(interaction):
        data = _as_mapping(getattr(interaction, "data", None))
        server_id = extract_server_id(data)
        if not server_id:
            await interaction.reply("No pude verificar el servidor actual de Matator.", private=True)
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
            await interaction.reply("Los datos de los roles no están disponibles en la caché actual de Matator.", private=True)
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
            await interaction.reply("No hay más roles disponibles en la caché de este servidor.", private=True)
            return
        lines = [
            f"{index}. {str(item.get('name') or 'Rol sin nombre')[:80]} "
            f"(position {position(item)})"
            for index, item in enumerate(visible[:20], start=1)
        ]
        remaining = len(visible) - len(lines)
        if remaining > 0:
            lines.append(f"…y {remaining} más.")
        await interaction.reply(
            f"**Roles del servidor · {len(visible)} en total**\n" + "\n".join(lines),
            private=True,
        )

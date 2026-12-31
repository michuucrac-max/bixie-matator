"""Native Matator invite creation and listing."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from matador import ApiError, Bot, Permissions

from .roles import extract_permission_mask, extract_server_id

ADMIN_PERMISSION = int(Permissions.ADMINISTRATOR)
CREATE_INVITES_PERMISSION = int(Permissions.CREATE_INVITES)


def _can_manage_invites(mask: int | None) -> bool:
    return bool(mask is not None and mask & (ADMIN_PERMISSION | CREATE_INVITES_PERMISSION))


def _api_url(record: Mapping[str, Any]) -> str | None:
    value = record.get("url") or record.get("link")
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value.startswith(("https://", "http://")) else None


async def _invite_error(interaction: Any, error: ApiError, *, creating: bool) -> None:
    action = "create" if creating else "list"
    await interaction.edit(
        f"Matator rechazó la solicitud de {action} de invitación (HTTP {error.status}). "
        "Revisa los permisos de invitación del bot y su acceso al servidor."
    )


def register_invite_commands(bot: Bot) -> None:
    """Register native invite creation and read-only invite listing."""

    @bot.command("invite", "Crea una invitación al servidor mediante la API nativa de Matator")
    async def invite(interaction):
        data = getattr(interaction, "data", None)
        server_id = extract_server_id(data if isinstance(data, Mapping) else {})
        mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
        if not server_id:
            await interaction.reply("No pude verificar el servidor actual de Matator.", private=True)
            return
        if not _can_manage_invites(mask):
            await interaction.reply(
                "Necesitas el permiso Administrador o Crear invitaciones de Matator para crear una invitación.",
                private=True,
            )
            return

        await interaction.wait(content="Creando una invitación al servidor Matator…", private=True)
        try:
            response = await bot.invites.create(server_id)
        except ApiError as error:
            await _invite_error(interaction, error, creating=True)
            return
        except Exception:
            await interaction.edit("Matator no pudo crear la invitación. No se inventó ningún enlace.")
            return

        if not isinstance(response, Mapping):
            await interaction.edit("Matator devolvió una respuesta de invitación inesperada.")
            return
        url = _api_url(response)
        code = str(response.get("code") or "").strip()
        if url:
            await interaction.edit(f"**Invitación de Matator creada**\n{url}")
        elif code:
            await interaction.edit(
                f"Matator creó el código de invitación: **{code}**. "
                "La API no devolvió una dirección completa, así que Bixie no ha supuesto ninguna."
            )
        else:
            await interaction.edit(
                "Matator aceptó la solicitud de invitación, pero no devolvió un código o enlace legible. "
                "Revisa /invites antes de volver a intentarlo para evitar invitaciones duplicadas."
            )

    @bot.command("invites", "Muestra los códigos de invitación disponibles para este servidor Matator")
    async def invites(interaction):
        data = getattr(interaction, "data", None)
        server_id = extract_server_id(data if isinstance(data, Mapping) else {})
        mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
        if not server_id:
            await interaction.reply("No pude verificar el servidor actual de Matator.", private=True)
            return
        if not _can_manage_invites(mask):
            await interaction.reply(
                "Necesitas el permiso Administrador o Crear invitaciones de Matator para consultar las invitaciones.",
                private=True,
            )
            return
        await interaction.wait(content="Consultando las invitaciones del servidor Matator…", private=True)
        try:
            response = await bot.invites.list(server_id)
        except ApiError as error:
            await _invite_error(interaction, error, creating=False)
            return
        except Exception:
            await interaction.edit("Matator no pudo devolver la lista de invitaciones del servidor.")
            return

        records = response.get("invites", []) if isinstance(response, Mapping) else response
        if not isinstance(records, list):
            await interaction.edit("Matator devolvió una respuesta inesperada al consultar las invitaciones.")
            return
        if not records:
            await interaction.edit("La respuesta de Matator no contiene invitaciones para este servidor.")
            return

        lines = []
        for record in records[:10]:
            if not isinstance(record, Mapping):
                continue
            code = str(record.get("code") or "unknown code")[:80]
            url = _api_url(record)
            uses = record.get("uses")
            expiry = record.get("expires_at") or record.get("expires")
            details = []
            if uses is not None:
                details.append(f"uses: {str(uses)[:20]}")
            if expiry:
                details.append(f"expires: {str(expiry)[:40]}")
            lines.append(f"{url or code}" + (f" · {', '.join(details)}" if details else ""))
        if not lines:
            await interaction.edit("La respuesta de invitaciones de Matator no contenía entradas utilizables.")
            return
        remaining = len(records) - len(lines)
        if remaining > 0:
            lines.append(f"…and {remaining} more.")
        await interaction.edit("**Invitaciones del servidor Matator**\n" + "\n".join(lines))


__all__ = [
    "CREATE_INVITES_PERMISSION",
    "register_invite_commands",
]

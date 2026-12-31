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
        f"Matador rejected the invite {action} request (HTTP {error.status}). "
        "Check the bot's invite permissions and server access."
    )


def register_invite_commands(bot: Bot) -> None:
    """Register native invite creation and read-only invite listing."""

    @bot.command("invite", "Create a server invite using Matador's native invite API")
    async def invite(interaction):
        data = getattr(interaction, "data", None)
        server_id = extract_server_id(data if isinstance(data, Mapping) else {})
        mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
        if not server_id:
            await interaction.reply("I could not verify the current Matator server context.", private=True)
            return
        if not _can_manage_invites(mask):
            await interaction.reply(
                "You need Matator Admin or Create invites permission to create an invite.",
                private=True,
            )
            return

        await interaction.wait(content="Creating a Matator server invite…", private=True)
        try:
            response = await bot.invites.create(server_id)
        except ApiError as error:
            await _invite_error(interaction, error, creating=True)
            return
        except Exception:
            await interaction.edit("Matator could not create the invite. No link was invented.")
            return

        if not isinstance(response, Mapping):
            await interaction.edit("Matador returned an unexpected invite response.")
            return
        url = _api_url(response)
        code = str(response.get("code") or "").strip()
        if url:
            await interaction.edit(f"**Matator invite created**\n{url}")
        elif code:
            await interaction.edit(
                f"Matator created the invite code: **{code}**. "
                "The API did not return a complete URL, so Bixie has not guessed one."
            )
        else:
            await interaction.edit(
                "Matador accepted the invite request but returned no readable code or URL. "
                "Check /invites before retrying to avoid creating duplicates."
            )

    @bot.command("invites", "List invite codes available for this Matator server")
    async def invites(interaction):
        data = getattr(interaction, "data", None)
        server_id = extract_server_id(data if isinstance(data, Mapping) else {})
        mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
        if not server_id:
            await interaction.reply("I could not verify the current Matator server context.", private=True)
            return
        if not _can_manage_invites(mask):
            await interaction.reply(
                "You need Matator Admin or Create invites permission to list server invites.",
                private=True,
            )
            return
        await interaction.wait(content="Reading Matator server invites…", private=True)
        try:
            response = await bot.invites.list(server_id)
        except ApiError as error:
            await _invite_error(interaction, error, creating=False)
            return
        except Exception:
            await interaction.edit("Matator could not return the server invite list.")
            return

        records = response.get("invites", []) if isinstance(response, Mapping) else response
        if not isinstance(records, list):
            await interaction.edit("Matator returned an unexpected invite-list response.")
            return
        if not records:
            await interaction.edit("There are no invites in the Matator response for this server.")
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
            await interaction.edit("The Matator invite response contained no usable entries.")
            return
        remaining = len(records) - len(lines)
        if remaining > 0:
            lines.append(f"…and {remaining} more.")
        await interaction.edit("**Matator server invites**\n" + "\n".join(lines))


__all__ = [
    "CREATE_INVITES_PERMISSION",
    "register_invite_commands",
]

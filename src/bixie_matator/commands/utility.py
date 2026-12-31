"""Native utility commands for Bixie on Matador."""

from __future__ import annotations

from time import monotonic

from matador import Bot


_PROCESS_STARTED_AT = monotonic()


def format_uptime(seconds: float) -> str:
    """Format a duration without exposing host or process details."""

    remaining = max(0, int(seconds))
    days, remaining = divmod(remaining, 86_400)
    hours, remaining = divmod(remaining, 3_600)
    minutes, seconds = divmod(remaining, 60)

    units = (
        (days, "day"),
        (hours, "hour"),
        (minutes, "minute"),
        (seconds, "second"),
    )
    parts = [
        f"{value} {name}{'' if value == 1 else 's'}"
        for value, name in units
        if value
    ]
    return ", ".join(parts) if parts else "less than a second"


def register_utility_commands(bot: Bot) -> None:
    """Register utility commands supported by the Matador SDK."""

    @bot.command("status", "Show Bixie's current Matador runtime status")
    async def status(interaction):
        uptime = format_uptime(monotonic() - _PROCESS_STARTED_AT)
        await interaction.reply(
            "Bixie is online on Matador.\n"
            f"Process uptime: {uptime}.",
            private=True,
        )


    @bot.command("server", "Show a read-only summary of this Matator server")
    async def server(interaction):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, dict) else {}
        server_id = getattr(interaction, "server_id", None) or data.get("server_id")
        if not server_id and isinstance(data.get("server"), dict):
            server_id = data["server"].get("id")
        if not server_id:
            await interaction.reply("I could not verify the current Matator server context.", private=True)
            return
        cache = getattr(bot, "cache", None)
        server_data = None
        getter = getattr(cache, "server", None)
        if callable(getter):
            server_data = getter(str(server_id))
        if not isinstance(server_data, dict):
            servers = getattr(cache, "servers", None)
            server_data = servers.get(str(server_id)) if isinstance(servers, dict) else None
        if not isinstance(server_data, dict):
            await interaction.reply(
                "This server is not available in Bixie's current Gateway cache. "
                "Wait for the server snapshot to load and try again.",
                private=True,
            )
            return
        channels = server_data.get("channels") or []
        roles = server_data.get("roles") or []
        members = server_data.get("members")
        channel_counts = {}
        for channel in channels if isinstance(channels, list) else []:
            if not isinstance(channel, dict):
                continue
            kind = str(channel.get("kind") or "text").casefold()
            channel_counts[kind] = channel_counts.get(kind, 0) + 1
        channel_summary = ", ".join(
            f"{label}: {channel_counts.get(kind, 0)}"
            for kind, label in (
                ("text", "text"),
                ("voice", "voice"),
                ("category", "categories"),
                ("forum", "forums"),
                ("announcement", "announcements"),
                ("stage", "stage"),
            )
            if channel_counts.get(kind, 0)
        ) or "No channels in cache"
        member_summary = (
            str(len(members))
            if isinstance(members, list)
            else "unavailable (enable Server members in the developer portal)"
        )
        name = str(server_data.get("name") or "Matator server")[:100]
        await interaction.reply(
            f"**{name} · Server overview**\\n"
            f"Channels: {len(channels) if isinstance(channels, list) else 0} ({channel_summary})\\n"
            f"Roles: {len(roles) if isinstance(roles, list) else 0}\\n"
            f"Members in cache: {member_summary}",
            private=True,
        )

    @bot.command("placeholders", "List placeholders supported by community message templates")
    async def placeholders(interaction):
        await interaction.reply(
            "**Community message placeholders**\\n"
            "{user} — the member's displayed name.\\n"
            "{user_id} — the member's Matator user ID.\\n"
            "{server} — the Matator server name.\\n\\n"
            "These are supported in the native welcome and farewell templates "
            "configured with /community-setup. They are not Discord variables.",
            private=True,
        )

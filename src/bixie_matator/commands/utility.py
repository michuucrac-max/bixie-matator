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

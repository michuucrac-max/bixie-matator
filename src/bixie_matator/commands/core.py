"""Unique starter commands for Bixie on Matador."""

from __future__ import annotations

from matador import Bot


def register_core_commands(bot: Bot) -> None:
    """Register the starter command catalogue without duplicate names."""

    @bot.command("ping", "Check whether Bixie is responding on Matador")
    async def ping(interaction):
        await interaction.reply(
            "Pong! Bixie is responding on Matador.",
            private=True,
        )

    @bot.command("about", "About Bixie on Matador")
    async def about(interaction):
        await interaction.reply(
            "Bixie on Matador is an independent bot implementation. "
            "Its commands, events and data are separate from the Discord bot.",
            private=True,
        )

    @bot.command("help", "Show the available commands")
    async def help_command(interaction):
        await interaction.reply(
            "Bixie · Matador commands\n"
            "/ping — Check that the bot is responding.\n"
            "/about — Information about this Matador instance.\n"
            "/status — Show Bixie's current runtime status.\n"
            "/help — Show this command list.",
            private=True,
        )

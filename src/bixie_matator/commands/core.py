"""Small starter command catalogue for the Matador application."""

from __future__ import annotations

from matador import Bot


def register_core_commands(bot: Bot) -> None:
    """Register the complete starter command set for this project."""

    @bot.command("ping", "Check whether Bixie is responding on Matador")
    async def ping(interaction):
        await interaction.reply("Pong. Bixie is responding on Matador.", private=True)

    @bot.command("about", "Learn about Bixie on Matador")
    async def about(interaction):
        await interaction.reply(
            "Bixie on Matador is an independent implementation. "
            "Its commands, events and data are separate from the Discord bot.",
            private=True,
        )

    @bot.command("help", "Show the available starter commands")
    async def help_command(interaction):
        await interaction.reply(
            "Bixie · Matador commands\n"
            "/ping — Check whether the bot is responding.\n"
            "/about — Learn about this Matador instance.\n"
            "/help — Show this command list.",
            private=True,
        )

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
            "/about — Information about this Matator instance.\n"
            "/status — Show Bixie's current runtime status.\n"
            "/community-setup — Open the private community configuration panel.\n"
            "/community-test — Run read-only diagnostics on community settings.\n"
            "/suggest — Submit a community suggestion.\n"
            "/introduce — Publish a member introduction.\n"
            "/embed — Open the embed-card editor.\n"
            "/role-create — Create a role with safe permissions.\n"
            "/role-rename — Rename a role.\n"
            "/role-delete — Delete a role after confirmation.\n"
            "/role-assign — Assign a role to a member.\n"
            "/role-remove — Remove a role from a member.\n"
            "/role-setup — Create an emoji reaction-role panel.\n"
            "/autorole-add — Assign a role automatically to new members.\n"
            "/autorole-remove — Remove an automatic join role.\n"
            "/autorole-list — List automatic join roles.\n"
            "/counter-setup — Show a live member, channel or role count in a channel name.\n"
            "/counter-remove — Stop a live counter and restore the channel name.\n"
            "/import — Import Discord channels, categories and roles.\n"
            "/bridge — Connect a Matator channel with a Discord channel.\n"
            "/help — Show this command list.",
            private=True,
        )

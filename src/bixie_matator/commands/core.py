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
            "/welcome-setup / welcome-disable — Configure member greetings.\n"
            "/farewell-setup / farewell-disable — Configure departure messages.\n"
            "/verification-setup / verification-disable — Publish rules and verify members.\n"
            "/suggestion-setup / suggest — Configure and submit community suggestions.\n"
            "/suggestion-review — Accept or decline a suggestion.\n"
            "/introduction-setup / introduce — Configure and post member introductions.\n"
            "/community-poll — Create a native poll.\n"
            "/community-event — Create a scheduled server event.\n"
            "/community-announce — Publish a community announcement.\n"
            "/community-status — Show the community configuration.\n"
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
            "/help — Show this command list.",
            private=True,
        )

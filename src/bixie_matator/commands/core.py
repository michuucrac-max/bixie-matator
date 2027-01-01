"""Unique starter commands for Bixie on Matator."""

from __future__ import annotations

from matador import Bot


def register_core_commands(bot: Bot) -> None:
    """Register the starter command catalogue without duplicate names."""

    @bot.command("ping", "Comprueba si Bixie responde en Matator")
    async def ping(interaction):
        await interaction.reply(
            "¡Pong! Bixie está respondiendo en Matator.",
            private=True,
        )

    @bot.command("about", "Información sobre Bixie en Matator")
    async def about(interaction):
        await interaction.reply(
            "Bixie para Matator es una implementación comunitaria independiente. "
            "Sus comandos, eventos y datos están separados de los del bot de Discord.",
            private=True,
        )

    @bot.command("help", "Muestra los comandos disponibles en Matator")
    async def help_command(interaction):
        await interaction.reply(
            "**Bixie · Comandos de Matator**\n"
            "**Panel y utilidades**\n"
            "/dashboard · /tools · /social · /help · /ping · /about · /status · /diagnostics · /server · /placeholders\n\n"
            "**Comunidad y seguridad**\n"
            "/community-setup · /community-test · /community · /automessage · /verification · /anonymous · /confess · /suggest · /introduce · /birthday\n"
            "/security · /security-config · /security-toggle · /mod · /purge · /purgeall · /report · /autoreact\n"
            "/mod action:cases · /mod action:case value:1 · Historial de moderación por servidor\n\n"
            "**Comandos por texto · b; o b!**\n"
            "b;help · b!ping · b;diagnostico · b;purge 25 · b;purgeall 250 confirmar\n"
            "b;mod cases · b;mod case 1\n\n"
            "**Experiencia y perfiles**\n"
            "/experience · /rankup · /rank · /leaderboard · /profile\n"
            "Recompensas: /experience action:add-reward level:5 role:@Veteran · action:remove-reward · action:list-rewards\n\n"
            "**Tickets, economía y contadores**\n"
            "/ticket · /economy · /counter · /counter-setup · /counter-remove\n\n"
            "**Roles y permisos**\n"
            "/roles · /role-create · /role-rename · /role-delete · /role-assign · /role-remove\n"
            "/role-setup · /interactionrole · /autorole-add · /autorole-remove · /autorole-list\n"
            "/role-schedule · /channel-permissions · /role-template\n\n"
            "**Herramientas y conexiones**\n"
            "/embed · /emoji · /upload-file · /invite · /invites · /channel-template\n"
            "/import · /bridge · /voice · /voice-rooms · /giveaway · /babel\n\n"
            "Las acciones usan nombres en inglés como en Discord; las explicaciones y respuestas están en español. "
            "Los comandos y datos de Matator son independientes de los de Discord. Usa /dashboard para abrir los paneles visuales.",
            private=True,
        )

"""Catálogo inicial, único y en español para Bixie en Matador."""

from __future__ import annotations

from matador import Bot


def register_core_commands(bot: Bot) -> None:
    """Registrar el catálogo inicial sin nombres duplicados."""

    @bot.command("ping", "Comprueba si Bixie responde en Matador")
    async def ping(interaction):
        await interaction.reply(
            "¡Pong! Bixie está respondiendo en Matador.",
            private=True,
        )

    @bot.command("acerca", "Conoce Bixie en Matador")
    async def about(interaction):
        await interaction.reply(
            "Bixie en Matador es una implementación independiente. "
            "Sus comandos, eventos y datos están separados del bot de Discord.",
            private=True,
        )

    @bot.command("ayuda", "Muestra los comandos disponibles")
    async def help_command(interaction):
        await interaction.reply(
            "Bixie · Comandos de Matador\n"
            "/ping — Comprueba si el bot responde.\n"
            "/acerca — Información sobre esta instancia de Matador.\n"
            "/ayuda — Muestra esta lista de comandos.",
            private=True,
        )

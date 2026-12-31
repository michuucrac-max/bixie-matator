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

    @bot.command("help", "Muestra los comandos disponibles")
    async def help_command(interaction):
        await interaction.reply(
            "Bixie · Comandos de Matator\n"
            "/experience — Configura experiencia y anuncios de subida de nivel.\n"
            "/rankup — Activa, pausa o consulta el sistema de niveles.\n"
            "/rank — Consulta el rango de un miembro.\n"
            "/leaderboard — Muestra el top de experiencia del servidor.\n"
            "/profile — Muestra el perfil local de un miembro.\n"
            "/dashboard — Abre el panel central de administración y los permisos de canales.\n"
            "/ticket — Abre, consulta o cierra tickets privados; el dashboard publica el panel para miembros.\n"
            "/counter — Crea, edita, lista, elimina y actualiza canales contadores.\n"
            "/economy — Consulta saldo, recompensas, tienda, inventario e historial.\n"
            "/security — Consulta el estado de seguridad del servidor.\n"
            "/security-config — Configura filtros y canales de seguridad.\n"
            "/mod — Gestiona advertencias y acciones de moderación.\n"
            "/report — Envía un reporte privado a moderación.\n"
            "/autoreact — Configura reacciones automáticas por canal y palabra clave.\n"
            "/ping — Comprueba que Bixie responde.\n"
            "/about — Información sobre esta instancia de Matator.\n"
            "/status — Consulta el estado y tiempo activo del proceso.\n"
            "/server — Muestra un resumen del servidor Matator.\n"
            "/placeholders — Lista variables de plantillas comunitarias.\n"
            "/upload-file — Comparte adjuntos recibidos por mensaje privado.\n"
            "/emoji — Lista, añade o elimina emojis del servidor.\n"
            "/invite — Crea una invitación nativa de Matator.\n"
            "/invites — Lista las invitaciones del servidor.\n"
            "/community-setup — Configura bienvenida, despedida, verificación y comunidad.\n"
            "/community-test — Prueba funciones comunitarias y ejecuta diagnósticos.\n"
            "/suggest — Envía una sugerencia.\n"
            "/introduce — Publica una presentación.\n"
            "/birthday — Guarda o elimina tu cumpleaños y configura avisos.\n"
            "/embed — Abre el editor de tarjetas nativas.\n"
            "/role-create — Crea un rol con permisos seguros.\n"
            "/role-rename — Cambia el nombre de un rol.\n"
            "/role-delete — Elimina un rol después de confirmarlo.\n"
            "/role-assign — Asigna un rol a un miembro.\n"
            "/role-remove — Retira un rol de un miembro.\n"
            "/roles — Lista los roles del servidor.\n"
            "/role-setup — Crea un panel de roles por reacciones.\n"
            "/role-schedule — Programa altas o bajas de roles seguros.\n"
            "/channel-template — Crea conjuntos de canales predefinidos.\n"
            
            "/role-template — Crea conjuntos de roles con permisos seguros.\n"
            "/autorole-add — Configura un rol automático para nuevos miembros.\n"
            "/autorole-remove — Retira un rol de la lista de autoroles.\n"
            "/autorole-list — Consulta los autoroles configurados.\n"
            "/counter-setup — Crea un contador en un canal existente o nuevo.\n"
            "/counter-remove — Detiene un contador y restaura el nombre anterior.\n"
            "/import — Importa canales, categorías y roles desde Discord.\n"
            "/bridge — Conecta un canal de Matator con uno de Discord.\n"
            "/help — Muestra esta lista de comandos.",
            private=True,
        )

"""Interactive native Matator dashboard for Bixie.

The dashboard is a truthful index of working Matator features. It never calls
Discord handlers or presents unfinished modules as operational.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Mapping
from typing import Any

from matador import Bot

from .roles import extract_server_id

_SESSION_TTL_SECONDS = 15 * 60
_SESSIONS: dict[str, dict[str, Any]] = {}

_SECTIONS: dict[str, dict[str, str]] = {
    "community": {
        "title": "Comunidad",
        "status": "Disponible parcialmente",
        "text": (
            "Configuración: /community-setup\n"
            "Pruebas: /community-test\n"
            "Sugerencias: /suggest\n"
            "Presentaciones: /introduce\n"
            "Cumpleaños optativos: /birthday action:set, remove o status.\n\n"
            "Incluye bienvenida, despedida, CAPTCHA, sugerencias, presentaciones, "
            "encuestas, eventos y anuncios. Las invitaciones nativas usan /invite y /invites. "
            "Cumpleaños optativos: /birthday action:set, remove, status, set-channel, clear-channel y set-timezone. "
            "Solo guarda mes y día, permite retirarlo y anuncia en el canal configurado. "
            "Sorteos y automatizaciones adicionales siguen pendientes."
        ),
    },
    "security": {
        "title": "Seguridad",
        "status": "Disponible parcialmente",
        "text": (
            "Verificación CAPTCHA: /community-setup y /community-test feature:verification.\n"
            "Filtros nativos: /security y /security-config.\n"
            "Moderación: /mod. Reportes de miembros: /report.\n\n"
            "El motor nativo incluye anti-spam, filtros configurables de enlaces, "
            "invitaciones, mayúsculas, menciones, palabras bloqueadas y canal Honeypot. "
            "Las acciones automáticas eliminan el mensaje y generan un registro; "
            "no expulsan ni bloquean miembros automáticamente. La protección avanzada "
            "contra raids y las olas de sanciones siguen pendientes."
        ),
    },
    "roles": {
        "title": "Roles",
        "status": "Disponible parcialmente",
        "text": (
            "Lista de roles: /roles\nPlantillas seguras: /role-template action:list/apply\nCrear: /role-create\nRenombrar: /role-rename\n"
            "Asignar: /role-assign\nRetirar: /role-remove\n"
            "Eliminar: /role-delete\nPanel por reacción: /role-setup\n"
            "Autoroles: /autorole-add, /autorole-remove, /autorole-list\n"
            "Roles programados: /role-schedule action:add/remove/list/cancel.\n\n"
            "Las tareas se guardan por servidor, aceptan hasta siete días y revalidan "
            "miembro y rol antes de ejecutarse. No se pueden programar roles privilegiados. "
            "Las reglas por etiqueta aún no están migradas."
        ),
    },
    "experience": {
        "title": "Experiencia y niveles",
        "status": "Disponible parcialmente",
        "text": (
            "Activar o pausar XP: /rankup action:enable o /rankup action:disable.\n"
            "Configuración y anuncios: /experience action:status.\n"
            "Consultar rango: /rank. Clasificación: /leaderboard.\n\n"
            "Los mensajes válidos otorgan entre 15 y 25 XP, con un enfriamiento "
            "de 60 segundos por miembro. Los niveles usan una curva gradual y "
            "los datos se guardan por servidor Matator. Los anuncios de subida "
            "son opcionales y requieren elegir un canal. Las recompensas "
            "automáticas aún no están migradas."
        ),
    },
    "tickets": {
        "title": "Tickets",
        "status": "Pendiente de migración",
        "text": (
            "Los paneles de soporte, las solicitudes privadas y el seguimiento "
            "de tickets todavía no están implementados en Matator."
        ),
    },
    "server": {
        "title": "Servidor",
        "status": "Disponible parcialmente",
        "text": (
            "Resumen de caché del servidor: /server\n"
            "Importar estructura desde Discord: /import\n"
            "Conectar canales entre plataformas: /bridge\n"
            "Permisos por canal y categoría: /channel-permissions action:list/status/set\\n"
            "Invitaciones nativas: /invite y /invites\n\n"
            "El directorio público, los bumps globales y la identidad avanzada "
            "del perfil todavía no tienen equivalencia local confirmada."
        ),
    },
    "tools": {
        "title": "Herramientas",
        "status": "Disponible parcialmente",
        "text": (
            "Tarjetas nativas: /embed\n"
            "Plantillas públicas de canales: /channel-template action:list/apply\n"
            "Emojis del servidor: /emoji action:list/add/delete\n"
            "Contadores: /counter-setup y /counter-remove\n"
            "Diagnóstico de contadores: /community-test feature:counters\n\n"
            "Autorreacciones nativas: /autoreact. Variables de plantillas comunitarias: /placeholders. "
            "Las plantillas básicas de canales y roles, /upload-file y la gestión nativa de emojis ya están disponibles. Los emojis aceptan PNG, JPEG, WebP y GIF por DM."
        ),
    },
    "economy": {
        "title": "Economía",
        "status": "Pendiente de migración",
        "text": (
            "Saldo, inventario, tienda, banco, trabajos, misiones, objetos y "
            "colecciones todavía no están implementados en Matator. Las "
            "mecánicas de apuestas no forman parte de esta migración."
        ),
    },
    "social": {
        "title": "Social y perfiles",
        "status": "Disponible parcialmente",
        "text": (
            "Perfil básico del servidor: /profile [user].\n\n"
            "Muestra el nombre y los roles presentes en la caché de Matator, "
            "junto con el nivel y XP guardados por Bixie. La personalización "
            "visual, seguidores, novedades sociales y otras conexiones aún "
            "no están migradas."
        ),
    },
    "personal": {
        "title": "Funciones personales",
        "status": "Pendiente de verificación",
        "text": (
            "Las interacciones basadas en mensajes requieren adaptación. "
            "TTS y cualquier función de voz solo se habilitarán después de "
            "validar una ruta nativa compatible; no se simulará audio."
        ),
    },
    "bridge": {
        "title": "Bixie Bridge y Relay",
        "status": "Disponible",
        "text": (
            "Bixie Relay: /bridge\n"
            "Acciones: setup, status y disconnect.\n\n"
            "Relay conecta canales seleccionados de Discord y Matator. "
            "No es el toolkit de portabilidad Bixie Bridge."
        ),
    },
}

_MENU_CHOICES = [
    {"value": "community", "label": "Comunidad"},
    {"value": "security", "label": "Seguridad"},
    {"value": "roles", "label": "Roles"},
    {"value": "experience", "label": "Experiencia y niveles"},
    {"value": "tickets", "label": "Tickets"},
    {"value": "server", "label": "Servidor"},
    {"value": "tools", "label": "Herramientas"},
    {"value": "economy", "label": "Economía"},
    {"value": "social", "label": "Social"},
    {"value": "personal", "label": "Funciones personales"},
    {"value": "bridge", "label": "Bridge y Relay"},
]


def _user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    if isinstance(user, Mapping) and user.get("id") is not None:
        return str(user["id"])
    data = getattr(interaction, "data", None)
    if isinstance(data, Mapping):
        nested = data.get("user")
        if isinstance(nested, Mapping) and nested.get("id") is not None:
            return str(nested["id"])
    return ""


def _server_id(interaction: Any) -> str:
    direct = getattr(interaction, "server_id", None)
    if direct:
        return str(direct)
    data = getattr(interaction, "data", None)
    return extract_server_id(data) if isinstance(data, Mapping) else ""


def _prune_sessions() -> None:
    now = time.monotonic()
    for token, session in list(_SESSIONS.items()):
        if now - float(session.get("created_at", 0)) > _SESSION_TTL_SECONDS:
            _SESSIONS.pop(token, None)


def _session_for(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_sessions()
    session = _SESSIONS.get(token)
    if not session:
        return None
    if session.get("user_id") != _user_id(interaction):
        return None
    if session.get("server_id") != _server_id(interaction):
        return None
    session["created_at"] = time.monotonic()
    return session


def _server_summary(bot: Any, server_id: str) -> str:
    cache = getattr(bot, "cache", None)
    server = None
    getter = getattr(cache, "server", None)
    if callable(getter):
        try:
            server = getter(server_id)
        except Exception:
            server = None
    if not isinstance(server, Mapping):
        servers = getattr(cache, "servers", None)
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    if not isinstance(server, Mapping):
        return "No se pudo leer la caché de este servidor; los módulos seguirán validando su contexto antes de actuar."
    name = str(server.get("name") or "Servidor Matator")
    channels = server.get("channels")
    roles = server.get("roles")
    channel_count = len(channels) if isinstance(channels, list) else "no disponible"
    role_count = len(roles) if isinstance(roles, list) else "no disponible"
    return f"Servidor: {name}\nCanales en caché: {channel_count}\nRoles en caché: {role_count}"


async def _show_home(interaction: Any, bot: Any, token: str, *, update: bool) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply(
            "Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard para abrir uno nuevo.",
            private=True,
        )
        return
    cards = [{
        "title": "Bixie · Panel de control",
        "text": (
            _server_summary(bot, str(session["server_id"]))
            + "\n\nElige un módulo para ver sus comandos Matator disponibles y su estado real. "
            "Las secciones pendientes se muestran como pendientes; no ejecutan funciones ficticias."
        ),
        "color": "#7653c9",
    }]
    menu = [{
        "id": f"bixie_dashboard_section:{token}",
        "hint": "Selecciona un módulo",
        "choices": _MENU_CHOICES,
    }]
    if update:
        await interaction.update(cards=cards, menus=menu, buttons=[])
    else:
        await interaction.reply(cards=cards, menus=menu, buttons=[], private=True)


def register_dashboard_commands(bot: Bot) -> None:
    """Register the private, server-scoped Matator dashboard."""

    @bot.command("dashboard", "Abre el panel de control de Bixie en este servidor")
    async def dashboard(interaction):
        server_id = _server_id(interaction)
        user_id = _user_id(interaction)
        if not server_id or not user_id:
            await interaction.reply(
                "No pude verificar el usuario y el servidor Matator. No se abrió ningún panel.",
                private=True,
            )
            return
        _prune_sessions()
        token = secrets.token_urlsafe(9)
        _SESSIONS[token] = {
            "created_at": time.monotonic(),
            "user_id": user_id,
            "server_id": server_id,
        }
        await _show_home(interaction, bot, token, update=False)

    @bot.menu("bixie_dashboard_section")
    async def dashboard_section(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _session_for(interaction, token)
        if not session:
            await interaction.reply(
                "Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard para abrir uno nuevo.",
                private=True,
            )
            return
        selected = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        if selected in {"home", "back"}:
            await _show_home(interaction, bot, token, update=True)
            return
        section = _SECTIONS.get(selected)
        if not section:
            await interaction.reply("Selecciona un módulo válido del panel.", private=True)
            return
        await interaction.update(
            cards=[{
                "title": section["title"],
                "text": f"Estado: {section['status']}\n\n{section['text']}",
                "color": "#7653c9",
            }],
            menus=[{
                "id": f"bixie_dashboard_section:{token}",
                "hint": "Volver al panel o abrir otra sección",
                "choices": [
                    {"value": "back", "label": "Volver al panel"},
                    *_MENU_CHOICES,
                ],
            }],
            buttons=[],
        )

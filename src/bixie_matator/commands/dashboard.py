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
from .channel_permissions import (
    CHANNEL_PERMISSION_TABLE,
    MANAGE_CHANNELS_PERMISSION,
    _allow_private_role,
    _apply_private_channel,
    _authorise as _authorise_channel_permissions,
    _change_state as _change_permission_state,
    _channel_overwrites,
    _channel_label,
    _channel_record,
    _copy_category_overwrites,
    _display_table,
    _read_state as _read_permission_state,
    _remove_private_role,
    _restore_public_channel,
    _role_record,
    _server_cache as _permission_server_cache,
    _set_channel_permission,
)
from matador import ApiError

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
            "Cumpleaños opcionales: /birthday action:guardar, eliminar o consultar.\n\n"
            "Incluye bienvenida, despedida, CAPTCHA, sugerencias, presentaciones, "
            "encuestas, eventos y anuncios. Las invitaciones nativas usan /invite y /invites. "
            "Cumpleaños opcionales: /birthday action:guardar, eliminar, consultar, configurar-canal, borrar-canal y configurar-zona-horaria. "
            "Solo guarda mes y día, permite retirarlo y anuncia en el canal configurado. "
            "Sorteos y automatizaciones adicionales siguen pendientes."
        ),
    },
    "security": {
        "title": "Seguridad",
        "status": "Disponible parcialmente",
        "text": (
            "Verificación CAPTCHA: /community-setup y /community-test feature:verificación.\n"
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
            "Lista de roles: /roles\nPlantillas seguras: /role-template action:consultar/aplicar\nCrear: /role-create\nRenombrar: /role-rename\n"
            "Asignar: /role-assign\nRetirar: /role-remove\n"
            "Eliminar: /role-delete\nPanel por reacción: /role-setup\n"
            "Autoroles: /autorole-add, /autorole-remove, /autorole-list\n"
            "Roles programados: /role-schedule action:agregar/retirar/listar/cancelar.\n\n"
            "Las tareas se guardan por servidor, aceptan hasta siete días y revalidan "
            "miembro y rol antes de ejecutarse. No se pueden programar roles privilegiados. "
            "Las reglas por etiqueta aún no están migradas."
        ),
    },
    "experience": {
        "title": "Experiencia y niveles",
        "status": "Disponible parcialmente",
        "text": (
            "Activar o pausar XP: /rankup action:activar o /rankup action:pausar.\n"
            "Configuración y anuncios: /experience action:estado.\n"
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
            "Gestiona los permisos por canal y categoría desde «Canales y permisos» en este panel.\n"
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
            "Plantillas públicas de canales: /channel-template action:consultar/aplicar\n"
            "Emojis del servidor: /emoji action:consultar/añadir/eliminar\n"
            "Contadores: /counter-setup y /counter-remove\n"
            "Diagnóstico de contadores: /community-test feature:contadores\n\n"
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
            "Acciones: configurar, estado y desconectar.\n\n"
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
    {"value": "channel_permissions", "label": "Canales y permisos"},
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




_CHANNEL_PERMISSION_ACTIONS = [
    {"value": "configure", "label": "Modificar un permiso"},
    {"value": "private", "label": "Hacer privado (rol seleccionado)"},
    {"value": "allow_role", "label": "Dar acceso al rol seleccionado"},
    {"value": "remove_role", "label": "Quitar acceso al rol seleccionado"},
    {"value": "public", "label": "Restaurar la visibilidad anterior"},
    {"value": "sync", "label": "Sincronizar con la categoría"},
    {"value": "unsync", "label": "Dejar de sincronizar"},
]
_CHANNEL_PERMISSION_MODES = [
    {"value": "allow", "label": "Permitir"},
    {"value": "deny", "label": "Denegar"},
    {"value": "inherit", "label": "Heredar"},
]


def _channel_permission_navigation(token: str) -> dict[str, Any]:
    return {
        "id": f"bixie_dashboard_section:{token}",
        "hint": "Volver a otra sección del panel",
        "choices": [{"value": "back", "label": "Volver al panel"} , *_MENU_CHOICES],
    }


def _permission_session(interaction: Any) -> tuple[str, dict[str, Any]] | None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        return None
    if _authorise_channel_permissions(interaction) != str(session.get("server_id") or ""):
        return None
    return token, session


async def _show_channel_permission_panel(
    interaction: Any,
    bot: Any,
    token: str,
    *,
    notice: str | None = None,
    deferred: bool = False,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply(
            "Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard para abrir uno nuevo.",
            private=True,
        )
        return
    server_id = str(session["server_id"])
    if _authorise_channel_permissions(interaction) != server_id:
        await interaction.reply(
            "Necesitas el permiso Administrador o Gestionar canales en este servidor para administrar los permisos.",
            private=True,
        )
        return

    server = _permission_server_cache(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    channel_records = [
        item for item in channels
        if isinstance(item, Mapping) and item.get("id")
    ] if isinstance(channels, list) else []
    channel_choices = [
        {"value": str(item["id"]), "label": _channel_label(item)}
        for item in channel_records[:25]
    ]
    selected_channel_id = str(session.get("selected_channel") or "")
    channel_record = _channel_record(bot, server_id, selected_channel_id) if selected_channel_id else None

    menus: list[dict[str, Any]] = [{
        "id": f"bixie_channel_pick:{token}",
        "hint": "Selecciona un canal o una categoría",
        "choices": channel_choices or [{"value": "none", "label": "No hay canales disponibles en la caché"}],
    }, _channel_permission_navigation(token)]
    title = "Canales y permisos"
    if not channel_record:
        session.pop("selected_channel", None)
        session.pop("selected_target", None)
        text = (
            "Selecciona un canal o una categoría para consultar y editar sus permisos.\n"
            "Los cambios se aplican únicamente al servidor Matator actual."
        )
        if not channel_choices:
            text += "\nNo hay canales disponibles en la caché de Matator."
        elif len(channel_records) > 25:
            text += "\nSe muestran los primeros 25 canales disponibles en el selector."
        if notice:
            text = f"{notice}\n\n{text}"
        if deferred:
            await interaction.edit(
                cards=[{"title": title, "text": text, "color": "#7653c9"}],
                menus=menus,
                buttons=[],
            )
        else:
            await interaction.update(
                cards=[{"title": title, "text": text, "color": "#7653c9"}],
                menus=menus,
                buttons=[],
            )
        return

    role_records = server.get("roles", []) if isinstance(server, Mapping) else []
    role_choices = [{"value": server_id, "label": "@everyone"}]
    if isinstance(role_records, list):
        role_choices.extend(
            {"value": str(role["id"]), "label": str(role.get("name") or "Rol")[:80]}
            for role in role_records
            if isinstance(role, Mapping) and role.get("id") and str(role.get("id")) != server_id
        )
    target_id = str(session.get("selected_target") or server_id)
    if not _role_record(bot, server_id, target_id):
        target_id = server_id
        session["selected_target"] = server_id
    target = _role_record(bot, server_id, target_id) or {"name": "@everyone"}
    target_name = str(target.get("name") or "@everyone")[:80]
    rows = _display_table(_channel_overwrites(channel_record), target_id)
    state = _read_permission_state()
    private = state["private_channels"].get(selected_channel_id)
    sync = state["synced_channels"].get(selected_channel_id)
    notes: list[str] = []
    if isinstance(private, Mapping) and str(private.get("server_id") or "") == server_id:
        names = []
        for role_id in private.get("allowed_roles", []):
            record = _role_record(bot, server_id, str(role_id))
            names.append(str(record.get("name") if record else role_id))
        notes.append("Canal privado · roles con acceso: " + (", ".join(names) or "ninguno"))
    if isinstance(sync, Mapping):
        category = _channel_record(bot, server_id, str(sync.get("category_id") or ""))
        notes.append("Sincronizado con la categoría " + (_channel_label(category) if category else "guardada"))
    if channel_record.get("parent_id"):
        parent = _channel_record(bot, server_id, str(channel_record.get("parent_id")))
        if parent and str(parent.get("kind") or "").casefold() == "category":
            notes.append("Categoría superior: " + _channel_label(parent))
    text = (
        f"Canal: **{_channel_label(channel_record)}**\n"
        f"Rol seleccionado: **{target_name}**\n\n"
        + "\n".join(rows)
        + (("\n\n" + "\n".join(notes)) if notes else "")
        + "\n\nSelecciona otro rol o aplica una acción en los menús."
    )
    if notice:
        text = f"{notice}\n\n{text}"
    menus.extend([
        {
            "id": f"bixie_channel_target:{token}",
            "hint": "Selecciona el rol al que se aplicarán los permisos",
            "choices": role_choices[:25],
        },
        {
            "id": f"bixie_channel_action:{token}",
            "hint": "Elige qué quieres hacer con este canal",
            "choices": _CHANNEL_PERMISSION_ACTIONS,
        },
    ])
    if session.get("show_permission_menu"):
        menus.append({
            "id": f"bixie_channel_permission:{token}",
            "hint": "Selecciona el permiso que quieres modificar",
            "choices": [
                {"value": key, "label": label}
                for key, (label, _bit) in CHANNEL_PERMISSION_TABLE.items()
            ],
        })
    if session.get("selected_permission"):
        label = CHANNEL_PERMISSION_TABLE[str(session["selected_permission"])][0]
        text += f"\n\nPermiso elegido: **{label}**. Selecciona el resultado:"
        menus.append({
            "id": f"bixie_channel_mode:{token}",
            "hint": "Permitir, denegar o heredar este permiso",
            "choices": _CHANNEL_PERMISSION_MODES,
        })
    if len(role_choices) > 25:
        text += "\nEl selector muestra los primeros 25 roles."
    if deferred:
        await interaction.edit(
            cards=[{"title": title, "text": text, "color": "#7653c9"}],
            menus=menus,
            buttons=[],
        )
    else:
        await interaction.update(
            cards=[{"title": title, "text": text, "color": "#7653c9"}],
            menus=menus,
            buttons=[],
        )


async def _channel_permission_operation(
    interaction: Any,
    bot: Any,
    token: str,
    action: str,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply(
            "Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard para abrir uno nuevo.",
            private=True,
        )
        return
    server_id = str(session["server_id"])
    if _authorise_channel_permissions(interaction) != server_id:
        await interaction.reply(
            "Necesitas el permiso Administrador o Gestionar canales para cambiar permisos.",
            private=True,
        )
        return
    channel_id = str(session.get("selected_channel") or "")
    channel = _channel_record(bot, server_id, channel_id)
    if not channel:
        await interaction.reply("Selecciona un canal válido de este servidor.", private=True)
        return
    role_id = str(session.get("selected_target") or server_id)
    result = "No se realizó ningún cambio."
    deferred = action not in {"configure", "unsync"}
    if deferred:
        await interaction.wait(content="Actualizando los permisos del canal…", private=True)
    try:
        if action == "configure":
            session["show_permission_menu"] = True
            session.pop("selected_permission", None)
        elif action in {"private", "allow_role", "remove_role"}:
            if role_id == server_id or not _role_record(bot, server_id, role_id):
                raise ValueError("Selecciona un rol distinto de @everyone para esta acción.")
            if action == "private":
                await _apply_private_channel(bot, server_id, channel_id, channel, role_id)
                result = "El canal ahora es privado. Solo los roles autorizados podrán verlo; los administradores pueden conservar el acceso."
            elif action == "allow_role":
                await _allow_private_role(bot, server_id, channel_id, channel, role_id)
                result = "Se concedió acceso al rol seleccionado."
            else:
                await _remove_private_role(bot, server_id, channel_id, channel, role_id)
                result = "Se retiró el acceso del rol seleccionado."
        elif action == "public":
            await _restore_public_channel(bot, server_id, channel_id)
            result = "Se restauraron las reglas de visibilidad anteriores."
        elif action == "sync":
            parent_id = str(channel.get("parent_id") or "")
            category = _channel_record(bot, server_id, parent_id) if parent_id else None
            if not category or str(category.get("kind") or "").casefold() != "category":
                raise ValueError("Este canal no está dentro de una categoría disponible.")
            if channel_id in _read_permission_state()["private_channels"]:
                raise ValueError("Restaura primero la visibilidad del canal privado.")
            await _copy_category_overwrites(bot, server_id, parent_id, channel_id)
            _change_permission_state(lambda state: state["synced_channels"].update({
                channel_id: {"server_id": server_id, "category_id": parent_id},
            }))
            result = "El canal ahora hereda los permisos de su categoría. Los cambios posteriores de la categoría se copiarán automáticamente."
        elif action == "unsync":
            existed = channel_id in _read_permission_state()["synced_channels"]
            _change_permission_state(lambda state: state["synced_channels"].pop(channel_id, None))
            result = (
                "Se desactivó la sincronización. Los permisos actuales no cambiaron."
                if existed else "Este canal no tenía sincronización de categoría activa."
            )
        else:
            raise ValueError("Selecciona una acción válida del panel.")
    except ApiError as error:
        result = f"Matator rechazó el cambio (HTTP {error.status}). Revisa los permisos del bot."
    except Exception as error:
        result = str(error) or "No se pudo completar el cambio."
    if action != "configure":
        session.pop("show_permission_menu", None)
        session.pop("selected_permission", None)
    await _show_channel_permission_panel(interaction, bot, token, notice=result, deferred=deferred)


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
        if selected == "channel_permissions":
            session.pop("selected_channel", None)
            session.pop("selected_target", None)
            session.pop("show_permission_menu", None)
            session.pop("selected_permission", None)
            await _show_channel_permission_panel(interaction, bot, token)
            return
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

    @bot.menu("bixie_channel_pick")
    async def dashboard_channel_pick(interaction):
        context = _permission_session(interaction)
        if not context:
            await interaction.reply(
                "Este panel venció o no tienes permiso para administrar los canales de este servidor.",
                private=True,
            )
            return
        token, session = context
        selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
        channel = _channel_record(bot, str(session["server_id"]), selected)
        if not channel:
            await interaction.reply("Selecciona un canal válido de este servidor.", private=True)
            return
        session["selected_channel"] = selected
        session["selected_target"] = str(session["server_id"])
        session.pop("show_permission_menu", None)
        session.pop("selected_permission", None)
        await _show_channel_permission_panel(interaction, bot, token)

    @bot.menu("bixie_channel_target")
    async def dashboard_channel_target(interaction):
        context = _permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o no tienes permiso para administrar estos permisos.", private=True)
            return
        token, session = context
        selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
        server_id = str(session["server_id"])
        if not _role_record(bot, server_id, selected):
            await interaction.reply("Selecciona un rol válido de este servidor.", private=True)
            return
        session["selected_target"] = selected
        await _show_channel_permission_panel(interaction, bot, token)

    @bot.menu("bixie_channel_action")
    async def dashboard_channel_action(interaction):
        context = _permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o no tienes permiso para administrar estos permisos.", private=True)
            return
        token, _session = context
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _channel_permission_operation(interaction, bot, token, action)

    @bot.menu("bixie_channel_permission")
    async def dashboard_channel_permission(interaction):
        context = _permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o no tienes permiso para administrar estos permisos.", private=True)
            return
        token, session = context
        permission = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        if permission not in CHANNEL_PERMISSION_TABLE:
            await interaction.reply("Selecciona un permiso válido.", private=True)
            return
        session["selected_permission"] = permission
        session["show_permission_menu"] = False
        await _show_channel_permission_panel(interaction, bot, token)

    @bot.menu("bixie_channel_mode")
    async def dashboard_channel_mode(interaction):
        context = _permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o no tienes permiso para administrar estos permisos.", private=True)
            return
        token, session = context
        mode = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        permission = str(session.get("selected_permission") or "")
        server_id = str(session["server_id"])
        channel_id = str(session.get("selected_channel") or "")
        role_id = str(session.get("selected_target") or server_id)
        channel = _channel_record(bot, server_id, channel_id)
        if mode not in {"allow", "deny", "inherit"} or permission not in CHANNEL_PERMISSION_TABLE or not channel:
            await interaction.reply("La selección no es válida. Vuelve a elegir el canal, permiso y resultado.", private=True)
            return
        await interaction.wait(content="Actualizando el permiso del canal…", private=True)
        try:
            await _set_channel_permission(bot, server_id, channel_id, channel, role_id, permission, mode)
            label = CHANNEL_PERMISSION_TABLE[permission][0]
            mode_label = {"allow": "PERMITIR", "deny": "DENEGAR", "inherit": "HEREDAR"}[mode]
            notice = f"{label} para el rol seleccionado: **{mode_label}**."
        except ApiError as error:
            notice = f"Matator rechazó el cambio (HTTP {error.status}). Revisa los permisos del bot."
        except Exception as error:
            notice = str(error) or "No se pudo actualizar el permiso."
        session.pop("selected_permission", None)
        await _show_channel_permission_panel(interaction, bot, token, notice=notice, deferred=True)


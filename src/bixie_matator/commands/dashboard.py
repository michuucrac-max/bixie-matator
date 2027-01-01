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

from .roles import (
    ADMIN_PERMISSION as ROLE_ADMIN_PERMISSION,
    MANAGE_ROLES_PERMISSION,
    extract_permission_mask,
    extract_server_id,
    has_manage_roles,
)
from .experience import (
    _authorise_manage_server as _authorise_experience,
    _change_server as _change_experience_server,
    _channel_belongs_to_server as _experience_channel_belongs_to_server,
    _read_state as _read_experience_state,
)
from .auto_react import (
    _MAX_RULES_PER_SERVER,
    _authorise as _authorise_autoreact,
    _change_server as _change_autoreact_server,
    _read_state as _read_autoreact_state,
    _valid_emoji as _valid_autoreact_emoji,
    _valid_text_channel as _autoreact_valid_text_channel,
)
from .invites import (
    CREATE_INVITES_PERMISSION as INVITE_CREATE_PERMISSION,
    _api_url as _invite_api_url,
    _can_manage_invites,
)
from .templates import (
    MANAGE_CHANNELS_PERMISSION as TEMPLATE_MANAGE_CHANNELS_PERMISSION,
    apply_channel_template as _apply_channel_template,
    apply_role_template as _apply_role_template,
)
from .security import (
    MANAGE_SERVER as SECURITY_MANAGE_SERVER,
    _authorise as _authorise_security,
    _change_server as _change_security_server,
    _server_config as _security_server_config,
    _valid_text_channel as _security_valid_text_channel,
)
from .dashboard_extras import open_dashboard_extra, register_dashboard_extra_handlers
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
            "Filtros nativos: /security y /security-config. Estado general: /security-toggle action:activar/desactivar.\n"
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
        "status": "Disponible",
        "text": (
            "Panel de soporte privado: configura los roles de soporte, activa o pausa "
            "la apertura de tickets y elige un canal de registros. Los miembros pueden "
            "abrir un canal privado, consultar su estado y cerrarlo cuando terminen. "
            "El cierre conserva el canal para lectura; el registro no copia el contenido "
            "de las conversaciones."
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
            "Tarjetas enriquecidas, emojis nativos, transferencia de archivos y contadores "
            "se pueden abrir desde el panel de Herramientas. Usa /counter action:crear para crear "
            "un canal contador nuevo y /counter action:listar para consultarlos. Los comandos existentes se "
            "reutilizan y mantienen sus validaciones de permisos y tamaño.\n\n"
            "Las herramientas avanzadas y otras utilidades todavía pendientes se mostrarán "
            "como no disponibles hasta que tengan una implementación nativa."
        ),
    },
    "economy": {
        "title": "Economía",
        "status": "Disponible parcialmente",
        "text": (
            "Moneda virtual por servidor: saldo, recompensas de trabajo con enfriamiento, "
            "recompensa diaria, tienda, compras, inventario e historial de movimientos. "
            "Los administradores configuran recompensas y artículos desde este panel. "
            "Misiones avanzadas, bancos y colecciones quedan para una fase posterior."
        ),
    },
    "social": {
        "title": "Social y perfiles",
        "status": "Disponible parcialmente",
        "text": (
            "Consulta tu perfil o el de otro miembro desde este panel. "
            "Muestra nombre, roles, nivel y XP disponibles en la caché.\n\n"
            "La personalización visual, seguidores y novedades sociales aún no están migradas."
        ),
    },
    "personal": {
        "title": "Funciones personales",
        "status": "Disponible parcialmente",
        "text": (
            "Cumpleaños opcionales: guarda o elimina tu fecha MM-DD desde este panel. "
            "Los avisos del servidor permiten configurar canal y zona horaria. "
            "No se guarda el año de nacimiento.\n\n"
            "TTS y otras funciones de voz siguen pendientes de una ruta nativa compatible."
        ),
    },
    "bridge": {
        "title": "Bixie Bridge y Relay",
        "status": "Disponible",
        "text": (
            "Configura, consulta y desconecta Bixie Relay desde este panel. "
            "Relay conecta un canal de Matator con un servidor y canal de Discord.\n\n"
            "No es el toolkit de portabilidad Bixie Bridge."
        ),
    },
}

_MENU_CHOICES = [
    {"value": "community", "label": "Comunidad"},
    {"value": "security", "label": "Seguridad"},
    {"value": "roles", "label": "Roles"},
    {"value": "role_schedule", "label": "Programaciones de roles"},
    {"value": "experience", "label": "Experiencia y niveles"},
    {"value": "tickets", "label": "Tickets"},
    {"value": "server", "label": "Servidor"},
    {"value": "channel_permissions", "label": "Canales y permisos"},
    {"value": "templates", "label": "Plantillas"},
    {"value": "invites", "label": "Invitaciones"},
    {"value": "autoreact", "label": "Autorreacciones"},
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


# ── Interactive role administration ──────────────────────────────────────

_ROLE_ACTIONS = [
    {"value": "create", "label": "Crear rol"},
    {"value": "rename", "label": "Cambiar nombre"},
    {"value": "delete", "label": "Eliminar rol"},
    {"value": "refresh", "label": "Actualizar lista"},
]


def _role_permission_session(interaction: Any) -> tuple[str, dict[str, Any]] | None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        return None
    data = getattr(interaction, "data", None)
    permissions = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if _server_id(interaction) != str(session.get("server_id") or ""):
        return None
    if not has_manage_roles(permissions):
        return None
    return token, session


def _dashboard_role_records(bot: Any, server_id: str) -> list[Mapping[str, Any]]:
    server = _permission_server_cache(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    if not isinstance(roles, list):
        return []
    visible = [
        item for item in roles
        if isinstance(item, Mapping)
        and item.get("id")
        and str(item.get("id")) != server_id
        and str(item.get("name") or "").casefold() != "@everyone"
    ]

    def position(item: Mapping[str, Any]) -> int:
        try:
            return int(item.get("position") or 0)
        except (TypeError, ValueError):
            return 0

    visible.sort(key=position, reverse=True)
    return visible


def _dashboard_role_choices(records: list[Mapping[str, Any]]) -> list[dict[str, str]]:
    return [
        {
            "value": str(item["id"]),
            "label": str(item.get("name") or "Rol sin nombre")[:80],
        }
        for item in records[:25]
    ]


async def _show_roles_panel(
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
    data = getattr(interaction, "data", None)
    permissions = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if _server_id(interaction) != str(session.get("server_id") or "") or not has_manage_roles(permissions):
        await interaction.reply(
            "Necesitas el permiso Administrar roles o Administrador en este servidor Matator.",
            private=True,
        )
        return

    server_id = str(session["server_id"])
    records = _dashboard_role_records(bot, server_id)
    selected_id = str(session.get("selected_role") or "")
    selected = next((item for item in records if str(item.get("id")) == selected_id), None)
    if not selected:
        session.pop("selected_role", None)
        selected_id = ""
    role_choices = _dashboard_role_choices(records)
    menus: list[dict[str, Any]] = [
        {
            "id": f"bixie_dashboard_roles_pick:{token}",
            "hint": "Selecciona el rol que quieres administrar",
            "choices": role_choices or [{"value": "none", "label": "No hay roles disponibles"}],
        },
        _channel_permission_navigation(token),
    ]
    actions = [{"value": "create", "label": "Crear rol"}, {"value": "refresh", "label": "Actualizar lista"}]
    if selected:
        actions[1:1] = [
            {"value": "rename", "label": "Cambiar nombre"},
            {"value": "delete", "label": "Eliminar rol"},
        ]
    menus.append({
        "id": f"bixie_dashboard_roles_action:{token}",
        "hint": "Selecciona una acción para los roles",
        "choices": actions,
    })

    body = [
        f"Roles disponibles en la caché de Matator: **{len(records)}**.",
        "La administración de roles se limita a este servidor y requiere Administrar roles o Administrador.",
    ]
    if records:
        body.append("Roles: " + " · ".join(
            str(item.get("name") or "Rol sin nombre")[:64]
            for item in records[:8]
        ))
    if selected:
        raw_permissions = selected.get("permissions")
        permission_text = (
            str(raw_permissions)
            if raw_permissions is not None
            else "no disponible en la caché"
        )
        try:
            position = int(selected.get("position") or 0)
        except (TypeError, ValueError):
            position = 0
        body.extend([
            "",
            f"**Rol seleccionado:** {str(selected.get('name') or 'Rol sin nombre')[:100]}",
            f"Posición: {position}",
            f"Máscara nativa de permisos: {permission_text}",
            "",
            "El panel permite crear, renombrar y eliminar roles. La máscara se muestra como dato nativo y no se interpreta ni modifica aquí.",
        ])
    else:
        body.extend(["", "Selecciona un rol para ver sus datos o utiliza Crear rol para añadir uno nuevo."])
    if len(records) > 25:
        body.append(f"El selector muestra los primeros 25 roles de {len(records)}.")
    if session.get("pending_role_delete"):
        pending = next(
            (item for item in records if str(item.get("id")) == str(session["pending_role_delete"])),
            None,
        )
        if pending:
            body.extend([
                "",
                f"**Confirmación necesaria:** vas a eliminar el rol {str(pending.get('name') or 'seleccionado')[:80]}.",
            ])
            menus.append({
                "id": f"bixie_dashboard_roles_confirm:{token}",
                "hint": "Confirma o cancela la eliminación",
                "choices": [
                    {"value": "confirm", "label": "Confirmar eliminación"},
                    {"value": "cancel", "label": "Cancelar"},
                ],
            })
        else:
            session.pop("pending_role_delete", None)
    if notice:
        body.insert(0, notice)
    cards = [{
        "title": "Roles y permisos",
        "text": "\n".join(body),
        "color": "#7653c9",
    }]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _open_role_name_form(interaction: Any, token: str, *, rename: bool) -> None:
    role_id = ""
    title = "Crear rol"
    form_id = "bixie_dashboard_role_create"
    if rename:
        session = _session_for(interaction, token)
        role_id = str(session.get("selected_role") or "") if session else ""
        if not role_id:
            await interaction.reply("Selecciona primero el rol que quieres renombrar.", private=True)
            return
        title = "Cambiar nombre del rol"
        form_id = "bixie_dashboard_role_rename"
    if rename:
        await interaction.show_form(
            f"{form_id}:{token}",
            title,
            [{"id": "name", "label": "Nuevo nombre del rol"}],
        )
    else:
        await interaction.show_form(
            f"{form_id}:{token}",
            title,
            [{"id": "name", "label": "Nombre del rol"}],
        )


async def _submit_role_name(
    interaction: Any,
    bot: Any,
    *,
    rename: bool,
) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply(
            "Este formulario venció o pertenece a otra persona o servidor. Ejecuta /dashboard para abrir uno nuevo.",
            private=True,
        )
        return
    data = getattr(interaction, "data", None)
    permissions = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if _server_id(interaction) != str(session.get("server_id") or "") or not has_manage_roles(permissions):
        await interaction.reply("Necesitas Administrar roles o Administrador para cambiar roles.", private=True)
        return
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    name = str(options.get("name") or "").strip()
    if not name or len(name) > 100:
        await interaction.reply("El nombre debe tener entre 1 y 100 caracteres.", private=True)
        return

    server_id = str(session["server_id"])
    role_id = str(session.get("selected_role") or "")
    if rename and not any(str(item.get("id")) == role_id for item in _dashboard_role_records(bot, server_id)):
        await interaction.reply("El rol seleccionado ya no existe en la caché de este servidor.", private=True)
        return

    await interaction.wait(content="Guardando el rol…", update=True)
    try:
        if rename:
            await bot.roles.edit(server_id, role_id, name=name)
            notice = "Se solicitó el cambio de nombre del rol. La caché se actualizará cuando Matator envíe el evento correspondiente."
        else:
            await bot.roles.create(server_id, name=name, permissions="0")
            notice = "Se creó el rol sin permisos adicionales. La lista se actualizará cuando Matator sincronice la caché."
    except ApiError as error:
        notice = f"Matator rechazó la operación del rol (HTTP {error.status}). Revisa los permisos del bot y la jerarquía de roles."
    except Exception:
        notice = "No se pudo completar la operación del rol. No se confirmó ningún cambio."
    if not rename:
        session.pop("selected_role", None)
    await _show_roles_panel(interaction, bot, token, notice=notice, deferred=True)


# ── Interactive experience and security controls ─────────────────────────

def _dashboard_text_channels(bot: Any, server_id: str) -> list[Mapping[str, Any]]:
    server = _permission_server_cache(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    if not isinstance(channels, list):
        return []
    return [
        item for item in channels
        if isinstance(item, Mapping)
        and item.get("id")
        and str(item.get("kind") or item.get("type") or "text").casefold()
        in {"text", "announcement", "forum"}
    ]


def _dashboard_channel_name(bot: Any, server_id: str, channel_id: Any) -> str:
    target = str(channel_id or "")
    if not target:
        return "sin configurar"
    for channel in _dashboard_text_channels(bot, server_id):
        if str(channel.get("id")) == target:
            return "#" + str(channel.get("name") or target)
    return target


def _experience_permission_session(interaction: Any) -> tuple[str, dict[str, Any]] | None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        return None
    if _authorise_experience(interaction) != str(session.get("server_id") or ""):
        return None
    return token, session


async def _show_experience_panel(
    interaction: Any,
    bot: Any,
    token: str,
    *,
    notice: str | None = None,
    deferred: bool = False,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard otra vez.", private=True)
        return
    server_id = str(session["server_id"])
    if _authorise_experience(interaction) != server_id:
        await interaction.reply(
            "Necesitas el permiso Gestionar servidor o Administrador para configurar la experiencia.",
            private=True,
        )
        return
    try:
        config = _read_experience_state()["servers"].get(server_id, {})
    except Exception:
        config = {}
        notice = "No se pudo leer la configuración guardada de experiencia. No se realizó ningún cambio."
    channel_id = str(config.get("announce_channel_id") or "")
    channels = _dashboard_text_channels(bot, server_id)
    channel_choices = [
        {"value": str(item["id"]), "label": str(item.get("name") or item["id"])[:80]}
        for item in channels[:25]
        if str(item.get("kind") or item.get("type") or "text").casefold() in {"text", "announcement"}
    ]
    body = [
        f"Estado: **{'Activada' if config.get('enabled') else 'Pausada'}**",
        f"Canal de avisos de nivel: **{_dashboard_channel_name(bot, server_id, channel_id)}**",
        f"Miembros con datos de experiencia: **{len(config.get('members', {})) if isinstance(config.get('members'), Mapping) else 0}**",
        "",
        "Los mensajes válidos otorgan XP con el enfriamiento configurado en el módulo.",
    ]
    menus: list[dict[str, Any]] = [
        {
            "id": f"bixie_dashboard_experience_action:{token}",
            "hint": "Configura el sistema de experiencia",
            "choices": [
                {"value": "enable", "label": "Activar experiencia"},
                {"value": "disable", "label": "Pausar experiencia"},
                {"value": "choose_channel", "label": "Elegir canal de avisos"},
                {"value": "clear_channel", "label": "Quitar canal de avisos"},
            ],
        },
        _channel_permission_navigation(token),
    ]
    if session.get("choose_experience_channel"):
        menus.insert(0, {
            "id": f"bixie_dashboard_experience_channel:{token}",
            "hint": "Selecciona el canal donde se anunciarán las subidas de nivel",
            "choices": channel_choices or [{"value": "none", "label": "No hay canales de texto disponibles"}],
        })
        body.append("")
        body.append("Selecciona un canal de texto para los avisos de subida de nivel.")
        if len(channel_choices) > 25:
            body.append("Se muestran los primeros 25 canales.")
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Experiencia y niveles", "text": "\n".join(body), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _experience_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    session = _session_for(interaction, token)
    if not session or _authorise_experience(interaction) != str(session.get("server_id") or ""):
        await interaction.reply("Este panel venció o no tienes permiso para administrar la experiencia.", private=True)
        return
    server_id = str(session["server_id"])
    if action == "choose_channel":
        session["choose_experience_channel"] = True
        await _show_experience_panel(interaction, bot, token)
        return
    if action not in {"enable", "disable", "clear_channel"}:
        await interaction.reply("Selecciona una acción válida para la experiencia.", private=True)
        return
    await interaction.wait(content="Actualizando la configuración de experiencia…", update=True)
    try:
        def change(config):
            if action == "enable":
                config["enabled"] = True
            elif action == "disable":
                config["enabled"] = False
            else:
                config["announce_channel_id"] = None
            return dict(config)
        config = _change_experience_server(server_id, change)
        session.pop("choose_experience_channel", None)
        notice = (
            "La experiencia quedó activada." if action == "enable"
            else "La experiencia quedó pausada." if action == "disable"
            else "Se quitó el canal de avisos de nivel."
        )
    except Exception:
        config = {}
        notice = "No se pudo guardar la configuración de experiencia."
    await _show_experience_panel(interaction, bot, token, notice=notice, deferred=True)


async def _experience_channel_selected(interaction: Any, bot: Any, token: str) -> None:
    session = _session_for(interaction, token)
    if not session or _authorise_experience(interaction) != str(session.get("server_id") or ""):
        await interaction.reply("Este panel venció o no tienes permiso para administrar la experiencia.", private=True)
        return
    selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
    server_id = str(session["server_id"])
    if not _experience_channel_belongs_to_server(bot, server_id, selected):
        await interaction.reply("Selecciona un canal de texto válido de este servidor Matator.", private=True)
        return
    await interaction.wait(content="Guardando el canal de avisos…", update=True)
    try:
        _change_experience_server(
            server_id,
            lambda config: config.update({"announce_channel_id": selected}),
        )
        session.pop("choose_experience_channel", None)
        notice = "Se guardó el canal de avisos de subida de nivel."
    except Exception:
        notice = "No se pudo guardar el canal de avisos."
    await _show_experience_panel(interaction, bot, token, notice=notice, deferred=True)


_SECURITY_FILTER_LABELS = {
    "spam": "Antispam",
    "links": "Enlaces",
    "invites": "Invitaciones",
    "caps": "Mayúsculas",
    "mentions": "Menciones masivas",
    "blocked_words": "Palabras bloqueadas",
}
_SECURITY_ACTIONS = [
    {"value": "enable", "label": "Activar protección automática"},
    {"value": "disable", "label": "Pausar protección automática"},
    {"value": "toggle_spam", "label": "Alternar filtro antispam"},
    {"value": "toggle_links", "label": "Alternar filtro de enlaces"},
    {"value": "toggle_invites", "label": "Alternar filtro de invitaciones"},
    {"value": "toggle_caps", "label": "Alternar filtro de mayúsculas"},
    {"value": "toggle_mentions", "label": "Alternar filtro de menciones"},
    {"value": "toggle_blocked_words", "label": "Alternar palabras bloqueadas"},
    {"value": "choose_log", "label": "Elegir canal de registros"},
    {"value": "clear_log", "label": "Quitar canal de registros"},
    {"value": "choose_honeypot", "label": "Elegir canal Honeypot"},
    {"value": "clear_honeypot", "label": "Quitar canal Honeypot"},
]


async def _show_security_panel(
    interaction: Any,
    bot: Any,
    token: str,
    *,
    notice: str | None = None,
    deferred: bool = False,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard otra vez.", private=True)
        return
    server_id = str(session["server_id"])
    authorised = await _authorise_security(
        interaction,
        SECURITY_MANAGE_SERVER,
        "Necesitas el permiso Gestionar servidor o Administrador para configurar la seguridad.",
    )
    if authorised != server_id:
        return
    try:
        config = _security_server_config(server_id)
    except Exception:
        config = {}
        notice = "No se pudo leer la configuración de seguridad."
    rules = config.get("rules", {}) if isinstance(config.get("rules"), Mapping) else {}
    body = [
        f"Protección automática: **{'Activada' if config.get('enabled') else 'Pausada'}**",
    ]
    for key, label in _SECURITY_FILTER_LABELS.items():
        body.append(f"{label}: **{'Activado' if rules.get(key) else 'Desactivado'}**")
    body.extend([
        "",
        f"Canal de registros: **{_dashboard_channel_name(bot, server_id, config.get('log_channel_id'))}**",
        f"Canal Honeypot: **{_dashboard_channel_name(bot, server_id, config.get('honeypot_channel_id'))}**",
        "",
        "Los filtros automáticos eliminan el mensaje que infringe una regla y registran el motivo. No expulsan ni bloquean miembros automáticamente.",
    ])
    menus: list[dict[str, Any]] = [
        {
            "id": f"bixie_dashboard_security_action:{token}",
            "hint": "Configura la protección y sus filtros",
            "choices": _SECURITY_ACTIONS,
        },
        _channel_permission_navigation(token),
    ]
    if session.get("security_channel_target"):
        channels = _dashboard_text_channels(bot, server_id)
        choices = [
            {"value": str(item["id"]), "label": str(item.get("name") or item["id"])[:80]}
            for item in channels[:25]
        ]
        menus.insert(0, {
            "id": f"bixie_dashboard_security_channel:{token}",
            "hint": "Selecciona un canal de texto",
            "choices": choices or [{"value": "none", "label": "No hay canales de texto disponibles"}],
        })
        body.append("")
        body.append("Selecciona el canal de texto que quieres guardar.")
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Seguridad", "text": "\n".join(body), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _security_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    authorised = await _authorise_security(
        interaction,
        SECURITY_MANAGE_SERVER,
        "Necesitas el permiso Gestionar servidor o Administrador para cambiar la seguridad.",
    )
    if authorised != server_id:
        return
    if action == "choose_log":
        session["security_channel_target"] = "log_channel_id"
        await _show_security_panel(interaction, bot, token)
        return
    if action == "choose_honeypot":
        session["security_channel_target"] = "honeypot_channel_id"
        await _show_security_panel(interaction, bot, token)
        return
    if action not in {
        "enable", "disable", "clear_log", "clear_honeypot",
        "toggle_spam", "toggle_links", "toggle_invites", "toggle_caps",
        "toggle_mentions", "toggle_blocked_words",
    }:
        await interaction.reply("Selecciona una acción válida de seguridad.", private=True)
        return
    await interaction.wait(content="Actualizando la configuración de seguridad…", update=True)
    try:
        def change(config):
            if action == "enable":
                config["enabled"] = True
            elif action == "disable":
                config["enabled"] = False
            elif action == "clear_log":
                config["log_channel_id"] = ""
            elif action == "clear_honeypot":
                config["honeypot_channel_id"] = ""
            else:
                key = action.removeprefix("toggle_")
                config["rules"][key] = not bool(config["rules"].get(key))
        _change_security_server(server_id, change)
        messages = {
            "enable": "Se activó la protección automática.",
            "disable": "Se pausó la protección automática.",
            "clear_log": "Se quitó el canal de registros.",
            "clear_honeypot": "Se quitó el canal Honeypot.",
        }
        notice = messages.get(action, "Se actualizó el filtro de seguridad.")
    except Exception:
        notice = "No se pudo guardar la configuración de seguridad."
    await _show_security_panel(interaction, bot, token, notice=notice, deferred=True)


async def _security_channel_selected(interaction: Any, bot: Any, token: str) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    authorised = await _authorise_security(
        interaction,
        SECURITY_MANAGE_SERVER,
        "Necesitas el permiso Gestionar servidor o Administrador para configurar la seguridad.",
    )
    if authorised != server_id:
        return
    channel_id = str((getattr(interaction, "values", []) or [""])[0]).strip()
    target = str(session.get("security_channel_target") or "")
    if target not in {"log_channel_id", "honeypot_channel_id"}:
        await interaction.reply("Vuelve a elegir el destino del canal desde el panel de seguridad.", private=True)
        return
    if not _security_valid_text_channel(bot, server_id, channel_id):
        await interaction.reply("Selecciona un canal de texto válido de este servidor Matator.", private=True)
        return
    await interaction.wait(content="Guardando el canal de seguridad…", update=True)
    try:
        _change_security_server(
            server_id,
            lambda config: config.update({target: channel_id}),
        )
        session.pop("security_channel_target", None)
        notice = "Se guardó el canal de seguridad."
    except Exception:
        notice = "No se pudo guardar el canal de seguridad."
    await _show_security_panel(interaction, bot, token, notice=notice, deferred=True)






# ── Safe role and channel templates ──────────────────────────────────────

_TEMPLATE_CHOICES = [
    {"value": "channels:minimal", "label": "Canales · Básico"},
    {"value": "channels:community", "label": "Canales · Comunidad"},
    {"value": "channels:gaming", "label": "Canales · Videojuegos"},
    {"value": "channels:support-public", "label": "Canales · Soporte público"},
    {"value": "roles:minimal", "label": "Roles · Básico"},
    {"value": "roles:community", "label": "Roles · Comunidad"},
    {"value": "roles:creator", "label": "Roles · Creador"},
]
_TEMPLATE_LABELS = {item["value"]: item["label"] for item in _TEMPLATE_CHOICES}


async def _show_templates_panel(
    interaction: Any,
    token: str,
    *,
    notice: str | None = None,
    deferred: bool = False,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    pending = session.get("pending_template")
    body = [
        "Aplica estructuras predefinidas sin duplicar nombres que ya existan.",
        "Las plantillas de canales crean canales públicos normales; no cambian permisos ni crean canales privados.",
        "Las plantillas de roles solo incluyen permisos básicos. Nunca otorgan administración, moderación ni gestión de roles.",
        "",
        "Elige una plantilla para revisar y confirmar su aplicación.",
    ]
    menus: list[dict[str, Any]] = [
        {
            "id": f"bixie_dashboard_templates_pick:{token}",
            "hint": "Selecciona una plantilla",
            "choices": _TEMPLATE_CHOICES,
        },
        _channel_permission_navigation(token),
    ]
    if isinstance(pending, Mapping):
        key = f"{pending.get('kind')}:{pending.get('name')}"
        body.extend(["", f"**Plantilla seleccionada:** {_TEMPLATE_LABELS.get(key, key)}"])
        body.append("La aplicación creará solo los elementos que todavía no existan.")
        menus.insert(0, {
            "id": f"bixie_dashboard_templates_action:{token}",
            "hint": "Confirma la creación de los elementos",
            "choices": [
                {"value": "apply", "label": "Aplicar plantilla"},
                {"value": "cancel", "label": "Cancelar"},
            ],
        })
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Plantillas", "text": "\n".join(body), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _template_pick(interaction: Any, token: str, selected: str) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    kind, separator, name = selected.partition(":")
    valid = {item["value"] for item in _TEMPLATE_CHOICES}
    if not separator or selected not in valid or kind not in {"channels", "roles"}:
        await interaction.reply("Selecciona una plantilla disponible.", private=True)
        return
    session["pending_template"] = {"kind": kind, "name": name}
    await _show_templates_panel(interaction, token)


async def _template_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    pending = session.get("pending_template")
    if not isinstance(pending, Mapping):
        await interaction.reply("Selecciona primero una plantilla.", private=True)
        return
    if action == "cancel":
        session.pop("pending_template", None)
        await _show_templates_panel(interaction, token, notice="Se canceló la aplicación de la plantilla.")
        return
    if action != "apply":
        await interaction.reply("Selecciona aplicar o cancelar.", private=True)
        return

    server_id = str(session["server_id"])
    if _server_id(interaction) != server_id:
        await interaction.reply("El panel pertenece a otro servidor Matator.", private=True)
        return
    data = getattr(interaction, "data", None)
    permissions = extract_permission_mask(data if isinstance(data, Mapping) else {})
    kind = str(pending.get("kind") or "")
    name = str(pending.get("name") or "")
    if kind == "channels":
        if permissions is None or not permissions & (ROLE_ADMIN_PERMISSION | TEMPLATE_MANAGE_CHANNELS_PERMISSION):
            await interaction.reply("Necesitas Administrador o Gestionar canales para aplicar plantillas de canales.", private=True)
            return
    elif kind == "roles":
        if not has_manage_roles(permissions):
            await interaction.reply("Necesitas Administrador o Administrar roles para aplicar plantillas de roles.", private=True)
            return
    else:
        await interaction.reply("La plantilla seleccionada no es válida.", private=True)
        return

    await interaction.wait(content="Aplicando la plantilla seleccionada…", update=True)
    try:
        if kind == "channels":
            result = await _apply_channel_template(bot, server_id, name)
        else:
            result = await _apply_role_template(bot, server_id, name)
        created = result.get("created", [])
        duplicates = result.get("duplicates", [])
        error = result.get("error")
        details = [f"Elementos creados: {', '.join(created) if created else 'ninguno' }."]
        if duplicates:
            details.append("Ya existían y se omitieron: " + ", ".join(duplicates) + ".")
        if error:
            details.append("La operación se detuvo: " + str(error))
        elif not created:
            details.append("No fue necesario crear nada nuevo.")
        details.append("La plantilla no modifica permisos existentes.")
        notice = " ".join(details)
    except ValueError as error:
        notice = "No se aplicó la plantilla: " + str(error)
    except Exception:
        notice = "No se pudo aplicar la plantilla. Revisa los permisos y el estado del servidor Matator."
    session.pop("pending_template", None)
    await _show_templates_panel(interaction, token, notice=notice, deferred=True)





# ── Native Matator invites ───────────────────────────────────────────────

def _invite_permission_session(interaction: Any) -> tuple[str, dict[str, Any]] | None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        return None
    data = getattr(interaction, "data", None)
    mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if _server_id(interaction) != str(session.get("server_id") or ""):
        return None
    if not _can_manage_invites(mask):
        return None
    return token, session


def _invite_response_records(response: Any) -> list[Mapping[str, Any]] | None:
    records = response.get("invites", []) if isinstance(response, Mapping) else response
    if not isinstance(records, list):
        return None
    return [item for item in records if isinstance(item, Mapping)]


def _invite_records_text(records: list[Mapping[str, Any]] | None) -> str:
    if records is None:
        return "Matator devolvió una respuesta inesperada al consultar las invitaciones."
    if not records:
        return "No se encontraron invitaciones en la respuesta de Matator."
    lines: list[str] = []
    for record in records[:10]:
        url = _invite_api_url(record)
        code = str(record.get("code") or "").strip()
        destination = url or (f"Código: {code}" if code else "Invitación sin enlace legible")
        details = []
        if record.get("uses") is not None:
            details.append(f"Usos: {str(record.get('uses'))[:20]}")
        expiry = record.get("expires_at") or record.get("expires")
        if expiry:
            details.append(f"Caduca: {str(expiry)[:40]}")
        lines.append(destination + (f" · {' · '.join(details)}" if details else ""))
    if len(records) > len(lines):
        lines.append(f"…y {len(records) - len(lines)} invitaciones más.")
    return "\n".join(lines)


async def _show_invites_panel(
    interaction: Any,
    bot: Any,
    token: str,
    *,
    notice: str | None = None,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    data = getattr(interaction, "data", None)
    mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if _server_id(interaction) != server_id or not _can_manage_invites(mask):
        await interaction.reply(
            "Necesitas Administrador o Crear invitaciones para consultar y administrar invitaciones de Matator.",
            private=True,
        )
        return
    await interaction.wait(content="Consultando las invitaciones del servidor…", update=True)
    try:
        response = await bot.invites.list(server_id)
        invite_text = _invite_records_text(_invite_response_records(response))
    except ApiError as error:
        invite_text = f"Matator rechazó la consulta de invitaciones (HTTP {error.status})."
    except Exception:
        invite_text = "No se pudo consultar la lista de invitaciones de Matator."
    body = [
        invite_text,
        "",
        "Los enlaces y códigos se muestran únicamente cuando Matator los devuelve.",
    ]
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Invitaciones", "text": "\n".join(body), "color": "#7653c9"}]
    menus = [
        {
            "id": f"bixie_dashboard_invites_action:{token}",
            "hint": "Administra las invitaciones de este servidor",
            "choices": [
                {"value": "create", "label": "Crear invitación"},
                {"value": "refresh", "label": "Actualizar lista"},
            ],
        },
        _channel_permission_navigation(token),
    ]
    await interaction.edit(cards=cards, menus=menus, buttons=[])


async def _invite_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    data = getattr(interaction, "data", None)
    mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if _server_id(interaction) != server_id or not _can_manage_invites(mask):
        await interaction.reply(
            "Necesitas Administrador o Crear invitaciones para administrar invitaciones de Matator.",
            private=True,
        )
        return
    if action == "refresh":
        await _show_invites_panel(interaction, bot, token)
        return
    if action != "create":
        await interaction.reply("Selecciona crear invitación o actualizar lista.", private=True)
        return
    await interaction.wait(content="Creando una invitación de Matator…", update=True)
    created_text = "Matator aceptó la solicitud de invitación."
    try:
        response = await bot.invites.create(server_id)
        if isinstance(response, Mapping):
            url = _invite_api_url(response)
            code = str(response.get("code") or "").strip()
            if url:
                created_text = "Invitación creada: " + url
            elif code:
                created_text = "Matator creó el código de invitación: " + code
            else:
                created_text = "Matator aceptó la solicitud, pero no devolvió un enlace o código legible."
        else:
            created_text = "Matator devolvió una respuesta de invitación inesperada."
    except ApiError as error:
        created_text = f"Matator rechazó la creación de la invitación (HTTP {error.status})."
    except Exception:
        created_text = "No se pudo crear la invitación. No se inventó ningún enlace."

    try:
        listing = await bot.invites.list(server_id)
        invite_text = _invite_records_text(_invite_response_records(listing))
    except Exception:
        invite_text = "No se pudo actualizar la lista de invitaciones."
    cards = [{
        "title": "Invitaciones",
        "text": created_text + "\n\n" + invite_text,
        "color": "#7653c9",
    }]
    menus = [
        {
            "id": f"bixie_dashboard_invites_action:{token}",
            "hint": "Administra las invitaciones de este servidor",
            "choices": [
                {"value": "create", "label": "Crear invitación"},
                {"value": "refresh", "label": "Actualizar lista"},
            ],
        },
        _channel_permission_navigation(token),
    ]
    await interaction.edit(cards=cards, menus=menus, buttons=[])




# ── Automatic reactions inside the main dashboard ────────────────────────

def _autoreact_permission_session(interaction: Any) -> tuple[str, dict[str, Any]] | None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        return None
    if _authorise_autoreact(interaction) != str(session.get("server_id") or ""):
        return None
    return token, session


def _autoreact_rule_label(rule: Mapping[str, Any], index: int) -> str:
    channel = str(rule.get("channel_name") or rule.get("channel_id") or "canal")
    emoji = str(rule.get("emoji") or "")
    keyword = str(rule.get("keyword") or "")
    condition = f" · contiene {keyword}" if keyword else " · todos los mensajes"
    return f"{index + 1}. #{channel} · {emoji}{condition}"[:100]


async def _show_autoreact_panel(
    interaction: Any,
    bot: Any,
    token: str,
    *,
    notice: str | None = None,
    deferred: bool = False,
) -> None:
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard otra vez.", private=True)
        return
    server_id = str(session["server_id"])
    if _authorise_autoreact(interaction) != server_id:
        await interaction.reply(
            "Necesitas Administrador o Gestionar servidor para configurar las autorreacciones.",
            private=True,
        )
        return
    try:
        rules = _read_autoreact_state()["servers"].get(server_id, [])
        if not isinstance(rules, list):
            rules = []
    except Exception:
        rules = []
        notice = "No se pudo leer la configuración guardada de autorreacciones."

    body = [
        f"Reglas configuradas: **{len(rules)} de {_MAX_RULES_PER_SERVER}**.",
        "Las reacciones se aplican solo en el canal elegido y pueden depender de una palabra clave.",
    ]
    for index, rule in enumerate(rules[:10], start=1):
        if isinstance(rule, Mapping):
            label = str(rule.get("channel_name") or rule.get("channel_id") or "canal")
            emoji = str(rule.get("emoji") or "")
            keyword = str(rule.get("keyword") or "")
            body.append(
                f"{index}. #{label} · {emoji} · "
                + (f"contiene «{keyword}»" if keyword else "todos los mensajes")
            )
    if len(rules) > 10:
        body.append(f"Se muestran las primeras 10 de {len(rules)} reglas.")
    if not rules:
        body.append("Todavía no hay autorreacciones configuradas.")

    menus: list[dict[str, Any]] = [
        {
            "id": f"bixie_dashboard_autoreact_action:{token}",
            "hint": "Administra las reglas de autorreacción",
            "choices": [
                {"value": "add", "label": "Añadir regla"},
                {"value": "remove", "label": "Retirar regla"},
                {"value": "refresh", "label": "Actualizar lista"},
            ],
        },
        _channel_permission_navigation(token),
    ]

    if session.get("autoreact_choose_channel"):
        channels = [
            item for item in _dashboard_text_channels(bot, server_id)
            if str(item.get("kind") or item.get("type") or "text").casefold()
            in {"text", "announcement", "forum"}
        ]
        channel_choices = [
            {"value": str(item["id"]), "label": str(item.get("name") or item["id"])[:80]}
            for item in channels[:25]
        ]
        menus.insert(0, {
            "id": f"bixie_dashboard_autoreact_channel:{token}",
            "hint": "Selecciona dónde se aplicará la reacción",
            "choices": channel_choices or [{"value": "none", "label": "No hay canales de texto disponibles"}],
        })
        body.append("")
        body.append("Selecciona un canal de texto para la nueva regla.")
        if len(channels) > 25:
            body.append("El selector muestra los primeros 25 canales.")

    if session.get("autoreact_remove_mode") and rules:
        page_size = 23
        page_count = max(1, (len(rules) + page_size - 1) // page_size)
        page = max(0, min(int(session.get("autoreact_page") or 0), page_count - 1))
        session["autoreact_page"] = page
        start = page * page_size
        visible = rules[start:start + page_size]
        choices: list[dict[str, str]] = []
        remove_options: dict[str, dict[str, str]] = {}
        for offset, item in enumerate(visible):
            if not isinstance(item, Mapping):
                continue
            global_index = start + offset
            key = str(global_index)
            snapshot = {
                "channel_id": str(item.get("channel_id") or ""),
                "channel_name": str(item.get("channel_name") or ""),
                "emoji": str(item.get("emoji") or ""),
                "keyword": str(item.get("keyword") or ""),
            }
            remove_options[key] = snapshot
            choices.append({
                "value": key,
                "label": _autoreact_rule_label(item, global_index)[:100],
            })
        if page > 0:
            choices.append({"value": "__previous__", "label": "Página anterior"})
        if page + 1 < page_count:
            choices.append({"value": "__next__", "label": "Página siguiente"})
        session["autoreact_remove_options"] = remove_options
        menus.insert(0, {
            "id": f"bixie_dashboard_autoreact_remove:{token}",
            "hint": f"Selecciona la regla que quieres retirar · página {page + 1} de {page_count}",
            "choices": choices or [{"value": "none", "label": "No hay reglas disponibles"}],
        })
        body.append("")
        body.append(f"Selecciona una regla para retirarla · página {page + 1} de {page_count}.")

    if notice:
        body.insert(0, notice)
    cards = [{"title": "Autorreacciones", "text": "\n".join(body), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _autoreact_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    session = _session_for(interaction, token)
    if not session or _authorise_autoreact(interaction) != str(session.get("server_id") or ""):
        await interaction.reply("Este panel venció o no tienes permiso para administrar las autorreacciones.", private=True)
        return
    if action == "refresh":
        await _show_autoreact_panel(interaction, bot, token)
        return
    if action == "add":
        session["autoreact_choose_channel"] = True
        session.pop("autoreact_remove_mode", None)
        session.pop("autoreact_remove_options", None)
        await _show_autoreact_panel(interaction, bot, token)
        return
    if action == "remove":
        session.pop("autoreact_choose_channel", None)
        session.pop("autoreact_channel_id", None)
        session["autoreact_remove_mode"] = True
        session["autoreact_page"] = 0
        await _show_autoreact_panel(interaction, bot, token)
        return
    await interaction.reply("Selecciona una acción válida para las autorreacciones.", private=True)


async def _autoreact_channel_selected(interaction: Any, bot: Any, token: str) -> None:
    session = _session_for(interaction, token)
    if not session or _authorise_autoreact(interaction) != str(session.get("server_id") or ""):
        await interaction.reply("Este panel venció o no tienes permiso para administrar las autorreacciones.", private=True)
        return
    channel_id = str((getattr(interaction, "values", []) or [""])[0]).strip()
    server_id = str(session["server_id"])
    if not _autoreact_valid_text_channel(bot, server_id, channel_id):
        await interaction.reply("Selecciona un canal de texto válido de este servidor Matator.", private=True)
        return
    session["autoreact_channel_id"] = channel_id
    session["autoreact_channel_name"] = _dashboard_channel_name(bot, server_id, channel_id).lstrip("#")
    session.pop("autoreact_choose_channel", None)
    await interaction.show_form(
        f"bixie_dashboard_autoreact_add:{token}",
        "Añadir autorreacción",
        [
            {"id": "emoji", "label": "Emoji Unicode"},
            {"id": "keyword", "label": "Palabra clave o * para todos los mensajes"},
        ],
    )


async def _submit_autoreact_form(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    session = _session_for(interaction, token)
    if not session:
        await interaction.reply("Este formulario venció o pertenece a otra persona o servidor. Ejecuta /dashboard otra vez.", private=True)
        return
    server_id = str(session["server_id"])
    if _authorise_autoreact(interaction) != server_id:
        await interaction.reply("Necesitas Administrador o Gestionar servidor para configurar las autorreacciones.", private=True)
        return
    channel_id = str(session.get("autoreact_channel_id") or "")
    if not _autoreact_valid_text_channel(bot, server_id, channel_id):
        await interaction.reply("El canal seleccionado ya no está disponible. Vuelve a elegirlo desde el panel.", private=True)
        return
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    emoji = str(options.get("emoji") or "").strip()
    keyword_raw = str(options.get("keyword") or "").strip()
    keyword = "" if keyword_raw == "*" else keyword_raw
    if not _valid_autoreact_emoji(emoji):
        await interaction.reply("Indica un único emoji Unicode válido.", private=True)
        return
    if not keyword_raw or len(keyword) > 100:
        await interaction.reply("La palabra clave debe tener entre 1 y 100 caracteres; utiliza * para todos los mensajes.", private=True)
        return

    await interaction.wait(content="Guardando la regla de autorreacción…", update=True)
    try:
        def add_rule(rules):
            if len(rules) >= _MAX_RULES_PER_SERVER:
                return "limit"
            if any(
                isinstance(item, Mapping)
                and str(item.get("channel_id")) == channel_id
                and str(item.get("emoji")) == emoji
                and str(item.get("keyword") or "").casefold() == keyword.casefold()
                for item in rules
            ):
                return "exists"
            rules.append({
                "channel_id": channel_id,
                "channel_name": str(session.get("autoreact_channel_name") or channel_id),
                "emoji": emoji,
                "keyword": keyword,
            })
            return "added"
        result = _change_autoreact_server(server_id, add_rule)
        notice = {
            "added": "Se guardó la nueva regla de autorreacción.",
            "exists": "Esa regla ya existe en este servidor.",
            "limit": f"Este servidor ya alcanzó el máximo de {_MAX_RULES_PER_SERVER} reglas.",
        }[result]
    except Exception:
        notice = "No se pudo guardar la regla de autorreacción."
    session.pop("autoreact_channel_id", None)
    session.pop("autoreact_channel_name", None)
    session.pop("autoreact_remove_mode", None)
    session.pop("autoreact_remove_options", None)
    await _show_autoreact_panel(interaction, bot, token, notice=notice, deferred=True)


async def _autoreact_remove_selected(interaction: Any, bot: Any, token: str) -> None:
    session = _session_for(interaction, token)
    if not session or _authorise_autoreact(interaction) != str(session.get("server_id") or ""):
        await interaction.reply("Este panel venció o no tienes permiso para administrar las autorreacciones.", private=True)
        return
    selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
    if selected == "__previous__":
        session["autoreact_page"] = max(0, int(session.get("autoreact_page") or 0) - 1)
        await _show_autoreact_panel(interaction, bot, token)
        return
    if selected == "__next__":
        session["autoreact_page"] = int(session.get("autoreact_page") or 0) + 1
        await _show_autoreact_panel(interaction, bot, token)
        return
    remove_options = session.get("autoreact_remove_options")
    snapshot = remove_options.get(selected) if isinstance(remove_options, Mapping) else None
    if not isinstance(snapshot, Mapping):
        await interaction.reply("Selecciona una regla de la lista actual.", private=True)
        return
    server_id = str(session["server_id"])
    await interaction.wait(content="Retirando la regla de autorreacción…", update=True)
    try:
        def remove_rule(rules):
            for index, item in enumerate(rules):
                if (
                    isinstance(item, Mapping)
                    and str(item.get("channel_id") or "") == str(snapshot.get("channel_id") or "")
                    and str(item.get("emoji") or "") == str(snapshot.get("emoji") or "")
                    and str(item.get("keyword") or "").casefold() == str(snapshot.get("keyword") or "").casefold()
                ):
                    rules.pop(index)
                    return True
            return False
        removed = _change_autoreact_server(server_id, remove_rule)
        notice = "Se retiró la regla de autorreacción." if removed else "La regla ya no existe; la lista se actualizó."
    except Exception:
        notice = "No se pudo retirar la regla de autorreacción."
    session.pop("autoreact_remove_options", None)
    await _show_autoreact_panel(interaction, bot, token, notice=notice, deferred=True)





async def _open_dashboard_entry(interaction: Any, bot: Bot, section: str | None = None) -> None:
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
    if section:
        opened = await open_dashboard_extra(interaction, bot, token, section)
        if opened:
            return
    await _show_home(interaction, bot, token, update=False)


def register_dashboard_commands(bot: Bot) -> None:
    """Register the private, server-scoped Matator dashboard and its Discord-style entry points."""

    @bot.command("dashboard", "Abre el panel de control de Bixie en este servidor")
    async def dashboard(interaction):
        await _open_dashboard_entry(interaction, bot)

    @bot.command("tools", "Abre directamente las herramientas de Bixie en Matator")
    async def tools(interaction):
        await _open_dashboard_entry(interaction, bot, "tools")

    @bot.command("social", "Abre el centro social y los perfiles disponibles en Matator")
    async def social(interaction):
        await _open_dashboard_entry(interaction, bot, "social")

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
        if selected == "roles":
            session.pop("selected_role", None)
            session.pop("pending_role_delete", None)
            await _show_roles_panel(interaction, bot, token)
            return
        if selected == "experience":
            session.pop("choose_experience_channel", None)
            await _show_experience_panel(interaction, bot, token)
            return
        if selected == "security":
            session.pop("security_channel_target", None)
            await _show_security_panel(interaction, bot, token)
            return
        if selected == "community":
            from .community import (
                _authorise_manage_server as _authorise_community,
                open_community_dashboard,
            )
            authorised = await _authorise_community(interaction)
            if authorised != str(session.get("server_id") or ""):
                return
            await open_community_dashboard(
                interaction,
                authorised,
                parent_dashboard_token=token,
            )
            return
        if selected == "templates":
            session.pop("pending_template", None)
            await _show_templates_panel(interaction, token)
            return
        if selected == "invites":
            await _show_invites_panel(interaction, bot, token)
            return
        if selected == "autoreact":
            session.pop("autoreact_choose_channel", None)
            session.pop("autoreact_remove_mode", None)
            session.pop("autoreact_remove_options", None)
            await _show_autoreact_panel(interaction, bot, token)
            return
        if selected in {"personal", "role_schedule", "bridge", "tools", "social", "server", "tickets", "economy"}:
            await open_dashboard_extra(interaction, bot, token, selected)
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



    @bot.menu("bixie_dashboard_roles_pick")
    async def dashboard_roles_pick(interaction):
        context = _role_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador en este servidor.", private=True)
            return
        token, session = context
        selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
        server_id = str(session["server_id"])
        if not any(str(item.get("id")) == selected for item in _dashboard_role_records(bot, server_id)):
            await interaction.reply("Selecciona un rol que exista en este servidor Matator.", private=True)
            return
        session["selected_role"] = selected
        session.pop("pending_role_delete", None)
        await _show_roles_panel(interaction, bot, token)

    @bot.menu("bixie_dashboard_roles_action")
    async def dashboard_roles_action(interaction):
        context = _role_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador en este servidor.", private=True)
            return
        token, session = context
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        selected_role = str(session.get("selected_role") or "")
        if action == "refresh":
            await _show_roles_panel(interaction, bot, token)
        elif action == "create":
            await _open_role_name_form(interaction, token, rename=False)
        elif action == "rename":
            if not selected_role:
                await interaction.reply("Selecciona primero el rol que quieres renombrar.", private=True)
                return
            await _open_role_name_form(interaction, token, rename=True)
        elif action == "delete":
            if not selected_role or not any(
                str(item.get("id")) == selected_role
                for item in _dashboard_role_records(bot, str(session["server_id"]))
            ):
                await interaction.reply("Selecciona un rol que todavía exista.", private=True)
                return
            session["pending_role_delete"] = selected_role
            await _show_roles_panel(interaction, bot, token)
        else:
            await interaction.reply("Selecciona una acción válida para los roles.", private=True)

    @bot.form("bixie_dashboard_role_create")
    async def dashboard_role_create(interaction):
        await _submit_role_name(interaction, bot, rename=False)

    @bot.form("bixie_dashboard_role_rename")
    async def dashboard_role_rename(interaction):
        await _submit_role_name(interaction, bot, rename=True)

    @bot.menu("bixie_dashboard_roles_confirm")
    async def dashboard_roles_confirm(interaction):
        context = _role_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador en este servidor.", private=True)
            return
        token, session = context
        selected = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        role_id = str(session.get("pending_role_delete") or "")
        server_id = str(session["server_id"])
        role = next(
            (item for item in _dashboard_role_records(bot, server_id) if str(item.get("id")) == role_id),
            None,
        )
        if selected == "cancel":
            session.pop("pending_role_delete", None)
            await _show_roles_panel(interaction, bot, token, notice="Se canceló la eliminación.")
            return
        if selected != "confirm" or not role:
            await interaction.reply("La confirmación no es válida o el rol ya no existe.", private=True)
            return
        await interaction.wait(content="Eliminando el rol…", update=True)
        try:
            await bot.roles.delete(server_id, role_id)
            notice = "Se solicitó eliminar el rol. Matator actualizará la lista cuando sincronice la caché."
        except ApiError as error:
            notice = f"Matator rechazó la eliminación (HTTP {error.status}). Revisa la jerarquía y los permisos del bot."
        except Exception:
            notice = "No se pudo eliminar el rol. No se confirmó ningún cambio."
        session.pop("pending_role_delete", None)
        session.pop("selected_role", None)
        await _show_roles_panel(interaction, bot, token, notice=notice, deferred=True)

    @bot.menu("bixie_dashboard_experience_action")
    async def dashboard_experience_action(interaction):
        context = _experience_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Gestionar servidor o Administrador.", private=True)
            return
        token, _session = context
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _experience_action(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_experience_channel")
    async def dashboard_experience_channel(interaction):
        context = _experience_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Gestionar servidor o Administrador.", private=True)
            return
        token, _session = context
        await _experience_channel_selected(interaction, bot, token)

    @bot.menu("bixie_dashboard_invites_action")
    async def dashboard_invites_action(interaction):
        context = _invite_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrador o Crear invitaciones.", private=True)
            return
        token, _session = context
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _invite_action(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_templates_pick")
    async def dashboard_templates_pick(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _session_for(interaction, token)
        if not session:
            await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _template_pick(interaction, token, selected)

    @bot.menu("bixie_dashboard_templates_action")
    async def dashboard_templates_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        if not _session_for(interaction, token):
            await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _template_action(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_autoreact_action")
    async def dashboard_autoreact_action(interaction):
        context = _autoreact_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrador o Gestionar servidor.", private=True)
            return
        token, _session = context
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _autoreact_action(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_autoreact_channel")
    async def dashboard_autoreact_channel(interaction):
        context = _autoreact_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrador o Gestionar servidor.", private=True)
            return
        token, _session = context
        await _autoreact_channel_selected(interaction, bot, token)

    @bot.form("bixie_dashboard_autoreact_add")
    async def dashboard_autoreact_add(interaction):
        await _submit_autoreact_form(interaction, bot)

    @bot.menu("bixie_dashboard_autoreact_remove")
    async def dashboard_autoreact_remove(interaction):
        context = _autoreact_permission_session(interaction)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrador o Gestionar servidor.", private=True)
            return
        token, _session = context
        await _autoreact_remove_selected(interaction, bot, token)

    @bot.menu("bixie_dashboard_security_action")
    async def dashboard_security_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _session_for(interaction, token)
        if not session:
            await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        await _security_action(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_security_channel")
    async def dashboard_security_channel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _session_for(interaction, token)
        if not session:
            await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
            return
        await _security_channel_selected(interaction, bot, token)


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

    register_dashboard_extra_handlers(bot)

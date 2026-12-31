"""Dashboard adapters for native Matator modules.

These handlers expose existing operations through native menus and forms.
Tickets and Economy are implemented in their own server-scoped command modules.
They do not call Discord command handlers.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from matador import ApiError

from . import birthday as birthday_module
from . import bridge as bridge_module
from . import role_schedule as role_schedule_module
from . import emoji as emoji_module
from .roles import (
    ADMIN_PERMISSION,
    MANAGE_ROLES_PERMISSION,
    extract_option_id,
    extract_permission_mask,
    has_manage_roles,
    _authorise as _authorise_roles,
)


def _dashboard_helpers():
    from .dashboard import (
        _channel_permission_navigation,
        _dashboard_channel_name,
        _dashboard_text_channels,
        _session_for,
        _server_id,
        _user_id,
    )
    return {
        "channel_nav": _channel_permission_navigation,
        "channel_name": _dashboard_channel_name,
        "channels": _dashboard_text_channels,
        "session": _session_for,
        "server_id": _server_id,
        "user_id": _user_id,
    }


def _context(interaction: Any, token: str):
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    return (token, session) if session else None


def _server_cache(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    if callable(getter):
        try:
            value = getter(server_id)
        except Exception:
            value = None
        if isinstance(value, Mapping):
            return value
    servers = getattr(cache, "servers", None)
    value = servers.get(server_id) if isinstance(servers, Mapping) else None
    return value if isinstance(value, Mapping) else None


def _text_channel_choices(bot: Any, server_id: str, *, allow_forum: bool = False) -> list[dict[str, str]]:
    server = _server_cache(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    if not isinstance(channels, list):
        return []
    allowed = {"text", "announcement"}
    if allow_forum:
        allowed.add("forum")
    return [
        {
            "value": str(item["id"]),
            "label": str(item.get("name") or item["id"])[:80],
        }
        for item in channels
        if isinstance(item, Mapping)
        and item.get("id")
        and str(item.get("kind") or item.get("type") or "text").casefold() in allowed
    ][:25]


async def _show_module_panel(interaction: Any, bot: Any, token: str, title: str, body: str, menu_id: str, choices, *, extra_menus=None) -> None:
    helpers = _dashboard_helpers()
    if not helpers["session"](interaction, token):
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor. Ejecuta /dashboard otra vez.", private=True)
        return
    menus = [{
        "id": f"{menu_id}:{token}",
        "hint": "Selecciona una acción",
        "choices": choices,
    }, helpers["channel_nav"](token)]
    if extra_menus:
        menus = list(extra_menus) + menus
    await interaction.update(
        cards=[{"title": title, "text": body, "color": "#7653c9"}],
        menus=menus,
        buttons=[],
    )


# ── Personal settings: opt-in birthdays ─────────────────────────────────

async def _show_personal_panel(interaction: Any, bot: Any, token: str, *, notice: str | None = None, deferred: bool = False) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    user_id = helpers["user_id"](interaction)
    try:
        state = birthday_module._read_state()
        config = state.get("servers", {}).get(server_id, {})
    except Exception:
        config = {}
        notice = "No se pudo leer la configuración personal de cumpleaños."
    members = config.get("members", {}) if isinstance(config, Mapping) else {}
    record = members.get(user_id, {}) if isinstance(members, Mapping) else {}
    saved_date = str(record.get("date") or "sin configurar") if isinstance(record, Mapping) else "sin configurar"
    timezone_name = str(config.get("timezone") or "UTC") if isinstance(config, Mapping) else "UTC"
    channel_id = str(config.get("channel_id") or "") if isinstance(config, Mapping) else ""
    channel_name = helpers["channel_name"](bot, server_id, channel_id) if channel_id else "desactivados"
    body = [
        f"Tu cumpleaños opcional: **{saved_date}**",
        "Solo se guarda el mes y el día (MM-DD). No se almacena el año de nacimiento.",
        "",
        f"Canal de avisos del servidor: **{channel_name}**",
        f"Zona horaria del servidor: **{timezone_name}**",
        "",
        "Puedes guardar o eliminar tu fecha en cualquier momento.",
    ]
    menus: list[dict[str, Any]] = [
        {
            "id": f"bixie_dashboard_birthday_action:{token}",
            "hint": "Configura tu cumpleaños o los avisos del servidor",
            "choices": [
                {"value": "set_date", "label": "Guardar o cambiar mi cumpleaños"},
                {"value": "remove_date", "label": "Eliminar mi cumpleaños"},
                {"value": "set_timezone", "label": "Configurar zona horaria del servidor"},
                {"value": "set_channel", "label": "Elegir canal de avisos"},
                {"value": "clear_channel", "label": "Desactivar avisos"},
            ],
        },
        helpers["channel_nav"](token),
    ]
    if session.get("birthday_choose_channel"):
        channel_choices = _text_channel_choices(bot, server_id)
        menus.insert(0, {
            "id": f"bixie_dashboard_birthday_channel:{token}",
            "hint": "Selecciona el canal para los anuncios de cumpleaños",
            "choices": channel_choices or [{"value": "none", "label": "No hay canales de texto disponibles"}],
        })
        body.append("")
        body.append("Selecciona un canal de texto del servidor.")
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Funciones personales · Cumpleaños", "text": "\n".join(body), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _birthday_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    user_id = helpers["user_id"](interaction)
    if action == "set_date":
        await interaction.show_form(
            f"bixie_dashboard_birthday_date:{token}",
            "Guardar cumpleaños",
            [{"id": "date", "label": "Mes y día (MM-DD), sin año"}],
        )
        return
    if action == "set_timezone":
        if birthday_module._manage_server_allowed(interaction) != server_id:
            await interaction.reply("Necesitas Administrador o Gestionar servidor para cambiar la zona horaria.", private=True)
            return
        await interaction.show_form(
            f"bixie_dashboard_birthday_timezone:{token}",
            "Zona horaria de cumpleaños",
            [{"id": "timezone", "label": "Zona horaria IANA, por ejemplo America/Bogota"}],
        )
        return
    if action == "set_channel":
        if birthday_module._manage_server_allowed(interaction) != server_id:
            await interaction.reply("Necesitas Administrador o Gestionar servidor para cambiar el canal de avisos.", private=True)
            return
        session["birthday_choose_channel"] = True
        await _show_personal_panel(interaction, bot, token)
        return
    if action == "clear_channel":
        if birthday_module._manage_server_allowed(interaction) != server_id:
            await interaction.reply("Necesitas Administrador o Gestionar servidor para desactivar los avisos.", private=True)
            return
        await interaction.wait(content="Desactivando los avisos de cumpleaños…", update=True)
        try:
            birthday_module._change_server(server_id, lambda config: config.update({"channel_id": None}))
            notice = "Se desactivaron los avisos de cumpleaños de este servidor."
        except Exception:
            notice = "No se pudo desactivar el canal de cumpleaños."
        await _show_personal_panel(interaction, bot, token, notice=notice, deferred=True)
        return
    if action == "remove_date":
        if not user_id:
            await interaction.reply("No pude verificar tu perfil de Matator.", private=True)
            return
        await interaction.wait(content="Eliminando tu cumpleaños…", update=True)
        try:
            removed = False
            def remove(config):
                nonlocal removed
                removed = config["members"].pop(user_id, None) is not None
            birthday_module._change_server(server_id, remove)
            notice = "Se eliminó tu cumpleaños." if removed else "No tenías un cumpleaños guardado en este servidor."
        except Exception:
            notice = "No se pudo eliminar tu cumpleaños."
        await _show_personal_panel(interaction, bot, token, notice=notice, deferred=True)
        return
    await interaction.reply("Selecciona una acción válida de cumpleaños.", private=True)


async def _birthday_date_submit(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    user_id = helpers["user_id"](interaction)
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    month_day = birthday_module._parse_month_day(options.get("date"))
    if not user_id or not month_day:
        await interaction.reply("Usa MM-DD, por ejemplo 05-21. No incluyas el año.", private=True)
        return
    await interaction.wait(content="Guardando tu cumpleaños…", update=True)
    try:
        birthday_module._change_server(
            str(session["server_id"]),
            lambda config: config["members"].update({
                user_id: {"date": month_day, "last_announced": None},
            }),
        )
        notice = f"Tu cumpleaños quedó guardado como **{month_day}**. Solo se almacenó el mes y el día."
    except Exception:
        notice = "No se pudo guardar tu cumpleaños."
    await _show_personal_panel(interaction, bot, token, notice=notice, deferred=True)


async def _birthday_timezone_submit(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if birthday_module._manage_server_allowed(interaction) != server_id:
        await interaction.reply("Necesitas Administrador o Gestionar servidor para cambiar la zona horaria.", private=True)
        return
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    zone_name = str(options.get("timezone") or "").strip()
    try:
        ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError, ValueError):
        await interaction.reply("Indica una zona IANA válida, por ejemplo America/Bogota o UTC.", private=True)
        return
    await interaction.wait(content="Guardando la zona horaria…", update=True)
    try:
        birthday_module._change_server(server_id, lambda config: config.update({"timezone": zone_name}))
        notice = f"Los avisos usarán la zona horaria **{zone_name}**."
    except Exception:
        notice = "No se pudo guardar la zona horaria."
    await _show_personal_panel(interaction, bot, token, notice=notice, deferred=True)


async def _birthday_channel_selected(interaction: Any, bot: Any, token: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session or birthday_module._manage_server_allowed(interaction) != str(session.get("server_id") or ""):
        await interaction.reply("Este panel venció o necesitas Administrador o Gestionar servidor.", private=True)
        return
    server_id = str(session["server_id"])
    selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
    if selected not in {item["value"] for item in _text_channel_choices(bot, server_id)}:
        await interaction.reply("Selecciona un canal de texto válido de este servidor Matator.", private=True)
        return
    await interaction.wait(content="Guardando el canal de cumpleaños…", update=True)
    try:
        birthday_module._change_server(server_id, lambda config: config.update({"channel_id": selected}))
        session.pop("birthday_choose_channel", None)
        notice = "Se guardó el canal de avisos de cumpleaños."
    except Exception:
        notice = "No se pudo guardar el canal de cumpleaños."
    await _show_personal_panel(interaction, bot, token, notice=notice, deferred=True)


# ── Scheduled role changes ──────────────────────────────────────────────

def _role_schedule_permission(interaction: Any, token: str):
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        return None
    return (token, session) if has_manage_roles(extract_permission_mask(
        getattr(interaction, "data", {}) if isinstance(getattr(interaction, "data", None), Mapping) else {}
    )) else None


def _safe_schedule_roles(bot: Any, server_id: str) -> list[Mapping[str, Any]]:
    server = _server_cache(bot, server_id)
    records = server.get("roles", []) if isinstance(server, Mapping) else []
    if not isinstance(records, list):
        return []
    return [
        role for role in records
        if isinstance(role, Mapping)
        and role.get("id")
        and role_schedule_module._safe_role(bot, server_id, str(role["id"]))
    ]


async def _show_role_schedule_panel(interaction: Any, bot: Any, token: str, *, notice: str | None = None, deferred: bool = False) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if not has_manage_roles(extract_permission_mask(
        getattr(interaction, "data", {}) if isinstance(getattr(interaction, "data", None), Mapping) else {}
    )):
        await interaction.reply("Necesitas Administrar roles o Administrador para consultar las programaciones.", private=True)
        return
    try:
        records = role_schedule_module._schedule_list(server_id)
    except Exception:
        records = []
        notice = "No se pudieron leer las programaciones guardadas."
    lines = [
        f"Programaciones pendientes o fallidas: **{len(records)}**.",
        "Los cambios se ejecutan una sola vez y vuelven a comprobar el miembro y el rol antes de aplicarse.",
        "Solo se admiten roles sin permisos privilegiados y demoras de 1 a 10.080 minutos.",
    ]
    for record in records[:10]:
        role = role_schedule_module._safe_role(bot, server_id, str(record.get("role_id") or ""))
        role_name = role_schedule_module._clean_label(role.get("name")) if role else "Rol no disponible"
        due = datetime.fromtimestamp(float(record.get("due_at") or 0), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        action = "asignar" if record.get("action") == "add" else "retirar"
        status = "pendiente" if record.get("status") == "pending" else "fallido"
        lines.append(f"• {record.get('id')} · {action} {role_name} · miembro {record.get('user_id')} · {due} · {status}")
    if not records:
        lines.append("No hay programaciones pendientes ni fallidas.")
    choices = [
        {"value": "add", "label": "Programar asignación de rol"},
        {"value": "remove", "label": "Programar retirada de rol"},
        {"value": "cancel", "label": "Cancelar una programación"},
        {"value": "refresh", "label": "Actualizar lista"},
    ]
    menus = [{
        "id": f"bixie_dashboard_schedule_action:{token}",
        "hint": "Administra los cambios de roles programados",
        "choices": choices,
    }, helpers["channel_nav"](token)]
    if session.get("schedule_cancel_mode"):
        pending = [item for item in records if item.get("status") == "pending"]
        menus.insert(0, {
            "id": f"bixie_dashboard_schedule_cancel:{token}",
            "hint": "Selecciona una programación pendiente para cancelarla",
            "choices": [
                {"value": str(item.get("id")), "label": f"{item.get('id')} · {item.get('action')} · {item.get('user_id')}"[:100]}
                for item in pending[:25]
            ] or [{"value": "none", "label": "No hay cambios pendientes"}],
        })
        lines.append("Selecciona una programación pendiente para cancelarla.")
    if session.get("schedule_role_picker"):
        roles = _safe_schedule_roles(bot, server_id)
        menus.insert(0, {
            "id": f"bixie_dashboard_schedule_role:{token}",
            "hint": "Selecciona el rol sin permisos privilegiados",
            "choices": [
                {"value": str(role["id"]), "label": str(role.get("name") or "Rol")[:80]}
                for role in roles[:25]
            ] or [{"value": "none", "label": "No hay roles disponibles"}],
        })
        lines.append("Selecciona un rol para completar la programación.")
    if notice:
        lines.insert(0, notice)
    cards = [{"title": "Programaciones de roles", "text": "\n".join(lines), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _schedule_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    context = _role_schedule_permission(interaction, token)
    if not context:
        await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador.", private=True)
        return
    _, session = context
    if action == "refresh":
        await _show_role_schedule_panel(interaction, bot, token)
        return
    if action in {"add", "remove"}:
        session["schedule_action"] = action
        session.pop("schedule_cancel_mode", None)
        await interaction.show_form(
            f"bixie_dashboard_schedule_member:{token}",
            "Programar cambio de rol",
            [
                {"id": "member_id", "label": "ID del miembro de Matator"},
                {"id": "minutes", "label": "Minutos hasta ejecutar (1–10.080)"},
            ],
        )
        return
    if action == "cancel":
        session["schedule_cancel_mode"] = True
        session.pop("schedule_role_picker", None)
        await _show_role_schedule_panel(interaction, bot, token)
        return
    await interaction.reply("Selecciona una acción válida.", private=True)


async def _schedule_member_submit(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    context = _role_schedule_permission(interaction, token)
    if not context:
        await interaction.reply("Este formulario venció o necesitas Administrar roles o Administrador.", private=True)
        return
    _, session = context
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    member_id = str(options.get("member_id") or "").strip()
    try:
        minutes = int(str(options.get("minutes") or "").strip())
    except (TypeError, ValueError):
        minutes = 0
    if not member_id or not 1 <= minutes <= 10_080:
        await interaction.reply("Indica un ID de miembro y una demora entre 1 y 10.080 minutos.", private=True)
        return
    server_id = str(session["server_id"])
    if not role_schedule_module._member(bot, server_id, member_id):
        await interaction.reply("No puedo verificar ese miembro en la caché actual de Matator.", private=True)
        return
    await interaction.wait(content="Validando el miembro y preparando la selección de rol…", update=True)
    session["schedule_member_id"] = member_id
    session["schedule_minutes"] = minutes
    session["schedule_role_picker"] = True
    await _show_role_schedule_panel(interaction, bot, token, deferred=True)


async def _schedule_role_selected(interaction: Any, bot: Any, token: str) -> None:
    context = _role_schedule_permission(interaction, token)
    if not context:
        await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador.", private=True)
        return
    _, session = context
    server_id = str(session["server_id"])
    role_id = str((getattr(interaction, "values", []) or [""])[0]).strip()
    role = role_schedule_module._safe_role(bot, server_id, role_id)
    member_id = str(session.get("schedule_member_id") or "")
    minutes = int(session.get("schedule_minutes") or 0)
    action = str(session.get("schedule_action") or "")
    if not role or not role_schedule_module._member(bot, server_id, member_id) or action not in {"add", "remove"} or not 1 <= minutes <= 10_080:
        await interaction.reply("La selección ya no es válida. Vuelve a iniciar la programación.", private=True)
        return
    actor = _dashboard_helpers()["user_id"](interaction)
    await interaction.wait(content="Guardando el cambio de rol programado…", update=True)
    try:
        record = role_schedule_module._add_schedule(
            server_id,
            member_id,
            role_id,
            action,
            time.time() + minutes * 60,
            actor,
        )
        notice = f"Se programó {'asignar' if action == 'add' else 'retirar'} **{role.get('name') or 'el rol'}** en {minutes} minutos. ID: {record['id']}."
    except Exception:
        notice = "No se pudo guardar la programación."
    for key in ("schedule_member_id", "schedule_minutes", "schedule_action", "schedule_role_picker"):
        session.pop(key, None)
    await _show_role_schedule_panel(interaction, bot, token, notice=notice, deferred=True)


async def _schedule_cancel_selected(interaction: Any, bot: Any, token: str) -> None:
    context = _role_schedule_permission(interaction, token)
    if not context:
        await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador.", private=True)
        return
    _, session = context
    schedule_id = str((getattr(interaction, "values", []) or [""])[0]).strip()
    if schedule_id == "none":
        await interaction.reply("No hay programaciones pendientes para cancelar.", private=True)
        return
    server_id = str(session["server_id"])
    changed = False
    def cancel(state):
        nonlocal changed
        for item in state.get("schedules", []):
            if (
                isinstance(item, dict)
                and str(item.get("id")) == schedule_id
                and str(item.get("server_id")) == server_id
                and item.get("status") == "pending"
            ):
                item["status"] = "cancelled"
                changed = True
                break
    await interaction.wait(content="Cancelando la programación…", update=True)
    try:
        role_schedule_module._change_state(cancel)
        notice = "Se canceló la programación." if changed else "La programación ya no estaba pendiente."
    except Exception:
        notice = "No se pudo cancelar la programación."
    session.pop("schedule_cancel_mode", None)
    await _show_role_schedule_panel(interaction, bot, token, notice=notice, deferred=True)


# ── Bixie Relay ──────────────────────────────────────────────────────────

async def _show_bridge_panel(interaction: Any, bot: Any, token: str, *, notice: str | None = None, deferred: bool = False) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if bridge_module._authorise(interaction) != server_id:
        await interaction.reply("Necesitas Administrador o Gestionar servidor para consultar la configuración de Relay.", private=True)
        return
    config = bridge_module._config_for_server(server_id)
    body = ["Conecta un canal de Matator con un servidor y canal de Discord mediante Bixie Relay."]
    if config:
        body.extend([
            "",
            "Estado local: **configurado**",
            f"Canal de Matator: **{config.get('matator_channel_id') or 'no disponible'}**",
            f"Servidor de Discord: **{config.get('discord_server_id') or 'no disponible'}**",
            f"Invitación: **{config.get('discord_invite_url') or 'no disponible'}**",
        ])
    else:
        body.extend(["", "Estado local: **sin configurar**"])
    if session.get("bridge_disconnect_pending"):
        body.extend(["", "Confirma la desconexión de este servidor Matator."])
    choices = [
        {"value": "configure", "label": "Configurar o reemplazar conexión"},
        {"value": "status", "label": "Consultar estado de Relay"},
    ]
    if config:
        choices.append({"value": "disconnect", "label": "Desconectar Relay"})
    menus = [{
        "id": f"bixie_dashboard_bridge_action:{token}",
        "hint": "Administra la conexión entre Matator y Discord",
        "choices": choices,
    }, helpers["channel_nav"](token)]
    if session.get("bridge_disconnect_pending"):
        menus.insert(0, {
            "id": f"bixie_dashboard_bridge_confirm:{token}",
            "hint": "Confirma o cancela la desconexión",
            "choices": [
                {"value": "confirm", "label": "Confirmar desconexión"},
                {"value": "cancel", "label": "Cancelar"},
            ],
        })
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Bixie Bridge · Relay", "text": "\n".join(body), "color": "#7653c9"}]
    if deferred:
        await interaction.edit(cards=cards, menus=menus, buttons=[])
    else:
        await interaction.update(cards=cards, menus=menus, buttons=[])


async def _bridge_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if bridge_module._authorise(interaction) != server_id:
        await interaction.reply("Necesitas Administrador o Gestionar servidor para administrar Relay.", private=True)
        return
    if action == "configure":
        await interaction.show_form(
            f"bixie_dashboard_bridge_config:{token}",
            "Configurar Bixie Relay",
            [
                {"id": "discord_invite", "label": "Invitación HTTPS del servidor de Discord"},
                {"id": "discord_server_id", "label": "ID del servidor de Discord"},
            ],
        )
        return
    if action == "status":
        await interaction.wait(content="Consultando el estado de Bixie Relay…", update=True)
        config = bridge_module._config_for_server(server_id)
        if not config:
            notice = "Relay todavía no está configurado en este servidor."
        else:
            try:
                result = await bridge_module._relay_request(
                    "GET",
                    "/status",
                    params={
                        "discord_server_id": str(config["discord_server_id"]),
                        "matator_server_id": server_id,
                    },
                )
                notice = "Relay está conectado." if result.get("active") else "La configuración local existe; Relay está esperando el extremo de Discord."
            except Exception as error:
                notice = "No se pudo consultar Relay: " + str(error)[:180]
        await _show_bridge_panel(interaction, bot, token, notice=notice, deferred=True)
        return
    if action == "disconnect":
        if not bridge_module._config_for_server(server_id):
            await interaction.reply("No hay una conexión Relay configurada.", private=True)
            return
        session["bridge_disconnect_pending"] = True
        await _show_bridge_panel(interaction, bot, token)
        return
    await interaction.reply("Selecciona configurar, consultar estado o desconectar.", private=True)


async def _bridge_config_submit(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if bridge_module._authorise(interaction) != server_id:
        await interaction.reply("Necesitas Administrador o Gestionar servidor para configurar Relay.", private=True)
        return
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    try:
        remote_invite = bridge_module._validate_discord_invite(options.get("discord_invite"))
        remote_server_id = bridge_module._clean_id(options.get("discord_server_id"), "Discord server ID")
        current_channel_id = str(getattr(interaction, "channel_id", "") or "")
        cache = _server_cache(bot, server_id)
        channel_records = cache.get("channels", []) if isinstance(cache, Mapping) else []
        channel = next(
            (item for item in channel_records if isinstance(item, Mapping) and str(item.get("id") or "") == current_channel_id),
            None,
        )
        if not channel:
            raise ValueError("No pude verificar el canal actual de Matator en este servidor.")
        channel_context = SimpleNamespace(
            channel_id=current_channel_id,
            data={"server_id": server_id},
            channel=channel,
        )
        matator_channel_id = bridge_module._resolve_interaction_channel_id(channel_context, server_id)
        config = {
            "matator_server_id": server_id,
            "matator_channel_id": matator_channel_id,
            "discord_server_id": remote_server_id,
            "discord_invite_url": remote_invite,
        }
    except ValueError as error:
        await interaction.reply(str(error), private=True)
        return
    await interaction.wait(content="Comprobando la invitación y configurando Bixie Relay…", update=True)
    try:
        result = await bridge_module._register_server_config(config)
        bridge_module._change_server(server_id, config)
        await bridge_module._ensure_poller(bot, server_id)
        notice = (
            "Bixie Relay quedó conectado."
            if result.get("active")
            else "Se guardó el extremo de Matator. Falta completar la configuración del lado de Discord para activar Relay."
        )
    except Exception as error:
        notice = "No se pudo configurar Relay: " + str(error)[:220]
    await _show_bridge_panel(interaction, bot, token, notice=notice, deferred=True)


async def _bridge_confirm_disconnect(interaction: Any, bot: Any, token: str, action: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if bridge_module._authorise(interaction) != server_id:
        await interaction.reply("Necesitas Administrador o Gestionar servidor para desconectar Relay.", private=True)
        return
    if action == "cancel":
        session.pop("bridge_disconnect_pending", None)
        await _show_bridge_panel(interaction, bot, token, notice="Se canceló la desconexión.")
        return
    if action != "confirm":
        await interaction.reply("Selecciona confirmar o cancelar.", private=True)
        return
    await interaction.wait(content="Desconectando Bixie Relay…", update=True)
    try:
        bridge_module._change_server(server_id, None)
        await bridge_module._stop_poller(server_id)
        try:
            await bridge_module._relay_request(
                "POST",
                "/matator/disconnect",
                payload={"matator_server_id": server_id},
            )
        except Exception:
            pass
        notice = "Se desconectó Bixie Relay de este servidor Matator."
    except Exception:
        notice = "No se pudo completar la desconexión local de Relay."
    session.pop("bridge_disconnect_pending", None)
    await _show_bridge_panel(interaction, bot, token, notice=notice, deferred=True)


# ── Tools: reuse existing native handlers ───────────────────────────────

async def _show_tools_panel(interaction: Any, bot: Any, token: str, *, notice: str | None = None, deferred: bool = False) -> None:
    helpers = _dashboard_helpers()
    if not helpers["session"](interaction, token):
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    body = (
        "Accesos a herramientas Matator ya implementadas. Cada operación reutiliza su módulo nativo y vuelve a validar permisos.\n\n"
        "• Tarjetas enriquecidas: crea y publica tarjetas.\n"
        "• Emojis: consulta, añade por mensaje privado o elimina.\n"
        "• Archivos: transfiere hasta los límites del módulo mediante mensaje privado.\n"
        "• Contadores: crea o administra contadores de miembros, canales y roles."
    )
    if notice:
        body = notice + "\n\n" + body
    payload = {
        "cards": [{"title": "Herramientas", "text": body, "color": "#7653c9"}],
        "menus": [{
            "id": f"bixie_dashboard_tools_action:{token}",
            "hint": "Selecciona una herramienta",
            "choices": [
                {"value": "embed", "label": "Crear tarjeta enriquecida"},
                {"value": "emoji_list", "label": "Consultar emojis"},
                {"value": "emoji_add", "label": "Añadir emoji"},
                {"value": "emoji_delete", "label": "Eliminar emoji"},
                {"value": "upload", "label": "Compartir archivos"},
                {"value": "counter", "label": "Configurar contadores"},
            ],
        }, helpers["channel_nav"](token)],
        "buttons": [],
    }
    if deferred:
        await interaction.edit(**payload)
    else:
        await interaction.update(**payload)


async def _dispatch_command(bot: Any, interaction: Any, name: str, **options: Any) -> None:
    handler = getattr(bot, "_handlers", {}).get(("command", name))
    if not callable(handler):
        await interaction.reply("Esta herramienta no está registrada en el proceso actual de Bixie Matator.", private=True)
        return
    await handler(interaction, **options)


async def _tools_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    if action == "embed":
        await _dispatch_command(bot, interaction, "embed")
        return
    if action == "emoji_list":
        await _dispatch_command(bot, interaction, "emoji", action="consultar")
        return
    if action == "emoji_add":
        await interaction.show_form(
            f"bixie_dashboard_tools_emoji_add:{token}",
            "Añadir emoji",
            [{"id": "name", "label": "Nombre del emoji (2–32 letras, números o guiones bajos)"}],
        )
        return
    if action == "emoji_delete":
        await _show_emoji_delete_panel(interaction, bot, token)
        return
    if action == "upload":
        server_id = str(session["server_id"])
        choices = _text_channel_choices(bot, server_id)
        await interaction.update(
            cards=[{"title": "Compartir archivos", "text": "Selecciona un canal de texto del servidor. Bixie abrirá un mensaje privado para recibir los archivos.", "color": "#7653c9"}],
            menus=[{
                "id": f"bixie_dashboard_tools_upload_channel:{token}",
                "hint": "Selecciona el canal de destino",
                "choices": choices or [{"value": "none", "label": "No hay canales de texto disponibles"}],
            }, helpers["channel_nav"](token)],
            buttons=[],
        )
        return
    if action == "counter":
        await _dispatch_command(bot, interaction, "counter-setup")
        return
    await interaction.reply("Selecciona una herramienta disponible.", private=True)


async def _tools_emoji_add_submit(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    if not _context(interaction, token):
        await interaction.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    name = emoji_module._normalise_emoji_name(options.get("name"))
    if not name:
        await interaction.reply("El nombre debe contener entre 2 y 32 letras, números o guiones bajos.", private=True)
        return
    await _dispatch_command(bot, interaction, "emoji", action="añadir", name=name)


async def _show_emoji_delete_panel(interaction: Any, bot: Any, token: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if not emoji_module._emoji_records(bot, server_id):
        await interaction.reply("No hay emojis en la caché actual de este servidor.", private=True)
        return
    emojis = emoji_module._emoji_records(bot, server_id)
    session["emoji_delete_pending"] = None
    await interaction.update(
        cards=[{"title": "Eliminar emoji", "text": "Selecciona un emoji de la caché actual. Bixie pedirá confirmación antes de eliminarlo.", "color": "#7653c9"}],
        menus=[{
            "id": f"bixie_dashboard_tools_emoji_pick:{token}",
            "hint": "Selecciona el emoji que quieres eliminar",
            "choices": [
                {"value": str(item.get("name") or ""), "label": str(item.get("name") or "Emoji")[:80]}
                for item in emojis[:25]
            ],
        }, helpers["channel_nav"](token)],
        buttons=[],
    )


async def _tools_emoji_pick(interaction: Any, bot: Any, token: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    selected = str((getattr(interaction, "values", []) or [""])[0]).strip()
    existing = {
        str(item.get("name") or "")
        for item in emoji_module._emoji_records(bot, server_id)
    }
    if selected not in existing:
        await interaction.reply("Selecciona un emoji que todavía exista en este servidor.", private=True)
        return
    session["emoji_delete_pending"] = selected
    await interaction.update(
        cards=[{"title": "Confirmar eliminación", "text": f"¿Quieres eliminar **:{selected}:** de este servidor Matator?", "color": "#7653c9"}],
        menus=[{
            "id": f"bixie_dashboard_tools_emoji_confirm:{token}",
            "hint": "Confirma o cancela la eliminación",
            "choices": [
                {"value": "confirm", "label": "Confirmar eliminación"},
                {"value": "cancel", "label": "Cancelar"},
            ],
        }, helpers["channel_nav"](token)],
        buttons=[],
    )


async def _tools_emoji_confirm(interaction: Any, bot: Any, token: str, action: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    name = str(session.get("emoji_delete_pending") or "")
    if action == "cancel":
        session.pop("emoji_delete_pending", None)
        await _show_tools_panel(interaction, bot, token, notice="Se canceló la eliminación del emoji.")
        return
    if action != "confirm" or not name:
        await interaction.reply("La confirmación no es válida.", private=True)
        return
    data = getattr(interaction, "data", None)
    permissions = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if permissions is None or not permissions & (ADMIN_PERMISSION | (1 << 1)):
        await interaction.reply("Necesitas Administrador o Gestionar servidor para eliminar emojis.", private=True)
        return
    server_id = str(session["server_id"])
    still_exists = any(
        str(item.get("name") or "") == name
        for item in emoji_module._emoji_records(bot, server_id)
    )
    if not still_exists:
        await interaction.reply("Ese emoji ya no existe en la caché del servidor.", private=True)
        return
    await interaction.wait(content="Eliminando el emoji…", update=True)
    try:
        await bot.servers.delete_emoji(server_id, name)
        notice = f"Matator aceptó eliminar **:{name}:**. La caché se actualizará con SERVER_UPDATE."
    except ApiError as error:
        notice = f"Matator rechazó la eliminación (HTTP {error.status})."
    except Exception:
        notice = "No se pudo eliminar el emoji. Revisa los permisos del servidor."
    session.pop("emoji_delete_pending", None)
    await _show_tools_panel(interaction, bot, token, notice=notice, deferred=True)


async def _tools_upload_channel(interaction: Any, bot: Any, token: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    channel_id = str((getattr(interaction, "values", []) or [""])[0]).strip()
    valid = {item["value"] for item in _text_channel_choices(bot, str(session["server_id"]))}
    if channel_id not in valid:
        await interaction.reply("Selecciona un canal de texto válido de este servidor.", private=True)
        return
    await _dispatch_command(bot, interaction, "upload-file", channel=channel_id)


# ── Social profiles ─────────────────────────────────────────────────────

async def _show_social_panel(interaction: Any, bot: Any, token: str) -> None:
    helpers = _dashboard_helpers()
    await _show_module_panel(
        interaction,
        bot,
        token,
        "Social y perfiles",
        "Estado: Disponible parcialmente. Perfil básico disponible mediante /profile: nombre, roles, nivel y XP almacenados por Bixie. La personalización visual, seguidores y novedades sociales todavía no están migradas.",
        "bixie_dashboard_social_action",
        [
            {"value": "self", "label": "Ver mi perfil"},
            {"value": "member", "label": "Consultar perfil por ID de miembro"},
        ],
    )


async def _social_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    if not _context(interaction, token):
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    if action == "self":
        await _dispatch_command(bot, interaction, "profile")
        return
    if action == "member":
        await interaction.show_form(
            f"bixie_dashboard_social_member:{token}",
            "Consultar perfil",
            [{"id": "member_id", "label": "ID del miembro de Matator"}],
        )
        return
    await interaction.reply("Selecciona una acción de perfil válida.", private=True)


async def _social_member_submit(interaction: Any, bot: Any) -> None:
    token = str(getattr(interaction, "argument", "") or "")
    if not _context(interaction, token):
        await interaction.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    options = getattr(interaction, "options", None)
    options = options if isinstance(options, Mapping) else {}
    member_id = str(options.get("member_id") or "").strip()
    if not member_id:
        await interaction.reply("Indica el ID de un miembro.", private=True)
        return
    await _dispatch_command(bot, interaction, "profile", user=member_id)



# ── Server summary and Discord structure import ──────────────────────────

async def _show_server_panel(interaction: Any, bot: Any, token: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    server = _server_cache(bot, server_id)
    name = str(server.get("name") or "Servidor Matator") if isinstance(server, Mapping) else "Servidor Matator"
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    body = [
        f"Servidor: **{name}**",
        f"Canales en caché: **{len(channels) if isinstance(channels, list) else 'no disponible'}**",
        f"Roles en caché: **{len(roles) if isinstance(roles, list) else 'no disponible'}**",
        "",
        "La importación desde Discord muestra una vista previa y exige confirmación antes de modificar este servidor Matator.",
    ]
    await interaction.update(
        cards=[{"title": "Servidor", "text": "\n".join(body), "color": "#7653c9"}],
        menus=[{
            "id": f"bixie_dashboard_server_action:{token}",
            "hint": "Selecciona una acción del servidor",
            "choices": [
                {"value": "refresh", "label": "Actualizar resumen"},
                {"value": "import", "label": "Importar estructura desde Discord"},
            ],
        }, helpers["channel_nav"](token)],
        buttons=[],
    )


async def _server_action(interaction: Any, bot: Any, token: str, action: str) -> None:
    helpers = _dashboard_helpers()
    session = helpers["session"](interaction, token)
    if not session:
        await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    if action == "refresh":
        await _show_server_panel(interaction, bot, token)
        return
    if action == "import":
        handler = getattr(bot, "_handlers", {}).get(("command", "import"))
        if not callable(handler):
            await interaction.reply("La herramienta de importación no está registrada en este proceso.", private=True)
            return
        await handler(interaction)
        return
    await interaction.reply("Selecciona actualizar resumen o importar desde Discord.", private=True)



# ── Section routing and component registration ──────────────────────────

async def open_dashboard_extra(interaction: Any, bot: Any, token: str, section: str) -> bool:
    if section == "personal":
        await _show_personal_panel(interaction, bot, token)
    elif section == "role_schedule":
        await _show_role_schedule_panel(interaction, bot, token)
    elif section == "bridge":
        await _show_bridge_panel(interaction, bot, token)
    elif section == "tools":
        await _show_tools_panel(interaction, bot, token)
    elif section == "social":
        await _show_social_panel(interaction, bot, token)
    elif section == "server":
        await _show_server_panel(interaction, bot, token)
    elif section == "tickets":
        from .tickets import open_ticket_dashboard
        await open_ticket_dashboard(interaction, bot, token)
    elif section == "economy":
        from .economy import open_economy_dashboard
        await open_economy_dashboard(interaction, bot, token)
    else:
        return False
    return True


def register_dashboard_extra_handlers(bot: Any) -> None:
    @bot.menu("bixie_dashboard_birthday_action")
    async def birthday_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        if not _context(interaction, token):
            await interaction.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _birthday_action(interaction, bot, token, action)

    @bot.form("bixie_dashboard_birthday_date")
    async def birthday_date_form(interaction):
        await _birthday_date_submit(interaction, bot)

    @bot.form("bixie_dashboard_birthday_timezone")
    async def birthday_timezone_form(interaction):
        await _birthday_timezone_submit(interaction, bot)

    @bot.menu("bixie_dashboard_birthday_channel")
    async def birthday_channel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        await _birthday_channel_selected(interaction, bot, token)

    @bot.menu("bixie_dashboard_schedule_action")
    async def schedule_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        context = _role_schedule_permission(interaction, token)
        if not context:
            await interaction.reply("Este panel venció o necesitas Administrar roles o Administrador.", private=True)
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _schedule_action(interaction, bot, token, action)

    @bot.form("bixie_dashboard_schedule_member")
    async def schedule_member_form(interaction):
        await _schedule_member_submit(interaction, bot)

    @bot.menu("bixie_dashboard_schedule_role")
    async def schedule_role(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        await _schedule_role_selected(interaction, bot, token)

    @bot.menu("bixie_dashboard_schedule_cancel")
    async def schedule_cancel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        await _schedule_cancel_selected(interaction, bot, token)

    @bot.menu("bixie_dashboard_bridge_action")
    async def bridge_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _bridge_action(interaction, bot, token, action)

    @bot.form("bixie_dashboard_bridge_config")
    async def bridge_config_form(interaction):
        await _bridge_config_submit(interaction, bot)

    @bot.menu("bixie_dashboard_bridge_confirm")
    async def bridge_confirm(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _bridge_confirm_disconnect(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_tools_action")
    async def tools_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _tools_action(interaction, bot, token, action)

    @bot.form("bixie_dashboard_tools_emoji_add")
    async def tools_emoji_add(interaction):
        await _tools_emoji_add_submit(interaction, bot)

    @bot.menu("bixie_dashboard_tools_emoji_pick")
    async def tools_emoji_pick(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        await _tools_emoji_pick(interaction, bot, token)

    @bot.menu("bixie_dashboard_tools_emoji_confirm")
    async def tools_emoji_confirm(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _tools_emoji_confirm(interaction, bot, token, action)

    @bot.menu("bixie_dashboard_tools_upload_channel")
    async def tools_upload_channel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        await _tools_upload_channel(interaction, bot, token)

    @bot.menu("bixie_dashboard_social_action")
    async def social_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _social_action(interaction, bot, token, action)

    @bot.form("bixie_dashboard_social_member")
    async def social_member_form(interaction):
        await _social_member_submit(interaction, bot)


    @bot.menu("bixie_dashboard_server_action")
    async def server_action(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).strip()
        await _server_action(interaction, bot, token, action)

    from .tickets import register_ticket_dashboard_handlers
    from .economy import register_economy_dashboard_handlers
    register_ticket_dashboard_handlers(bot)
    register_economy_dashboard_handlers(bot)

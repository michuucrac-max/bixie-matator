"""Private support tickets for Matator, scoped and persisted per server."""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from matador import ApiError, Bot, Permissions
from .roles import extract_permission_mask

ADMIN = 1 << 0
MANAGE_SERVER = 1 << 1
MANAGE_CHANNELS = 1 << 3
TICKET_ACCESS = Permissions.VIEW_CHANNELS | Permissions.SEND_MESSAGES | Permissions.READ_HISTORY | Permissions.ATTACH_FILES
_DEFAULT_TICKET_TYPES = {
    "afiliaciones": {"label": "Afiliaciones", "description": "Consultas sobre afiliaciones", "emoji": "🔗"},
    "reportes": {"label": "Reportes", "description": "Reportar un usuario o una situación", "emoji": "🛡️"},
    "otro": {"label": "Otro", "description": "Cualquier otra solicitud", "emoji": "📨"},
    "pedir_rol": {"label": "Pedir rol", "description": "Solicitar un rol del servidor", "emoji": "🏷️"},
    "reclamar_recompensa": {"label": "Reclamar recompensa", "description": "Reclamar una recompensa pendiente", "emoji": "🎁"},
}
_LOCK = threading.RLock()


class TicketError(ValueError):
    pass


def _path() -> Path:
    return Path(os.environ.get("MATATOR_HOME", ".")).expanduser() / ".state" / "tickets.json"


def _defaults() -> dict[str, Any]:
    return {
        "enabled": False, "staff_roles": [], "log_channel_id": None,
        "panel_channel_id": None, "panel_message_id": None,
        "ticket_types": {key: dict(value) for key, value in _DEFAULT_TICKET_TYPES.items()},
        "tickets": {}, "open_by_member": {},
    }


def _read_unlocked() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return {"version": 1, "servers": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("No se pudo leer el estado de tickets.") from error
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("servers"), dict):
        raise RuntimeError("El estado de tickets tiene un formato no compatible.")
    return data


def _write_unlocked(data: Mapping[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


def _normalise(config: dict[str, Any]) -> dict[str, Any]:
    for key, value in _defaults().items():
        config.setdefault(key, value)
    if not isinstance(config.get("staff_roles"), list):
        config["staff_roles"] = []
    if not isinstance(config.get("tickets"), dict):
        config["tickets"] = {}
    if not isinstance(config.get("open_by_member"), dict):
        config["open_by_member"] = {}
    if not isinstance(config.get("ticket_types"), dict):
        config["ticket_types"] = {key: dict(value) for key, value in _DEFAULT_TICKET_TYPES.items()}
    else:
        merged_types = {key: dict(value) for key, value in _DEFAULT_TICKET_TYPES.items()}
        for raw_key, raw_value in config["ticket_types"].items():
            key = str(raw_key or "").strip().casefold()
            if not re.fullmatch(r"[a-z0-9_-]{1,32}", key) or not isinstance(raw_value, Mapping):
                continue
            base = merged_types.get(key, {"label": key.replace("_", " ").title(), "description": "Solicita ayuda al equipo.", "emoji": "🎟️"})
            base.update({
                "label": (str(raw_value.get("label") or base["label"]).strip()[:80] or key),
                "description": (str(raw_value.get("description") or base["description"]).strip()[:100] or "Solicita ayuda al equipo."),
                "emoji": (str(raw_value.get("emoji") or base["emoji"]).strip()[:100] or "🎟️"),
            })
            merged_types[key] = base
        config["ticket_types"] = dict(list(merged_types.items())[:25])
    return config


def _read_state() -> dict[str, Any]:
    with _LOCK:
        return _read_unlocked()


def _change(server_id: str, callback):
    with _LOCK:
        data = _read_unlocked()
        config = data["servers"].setdefault(server_id, _defaults())
        if not isinstance(config, dict):
            raise RuntimeError("La configuración de tickets no es válida.")
        _normalise(config)
        result = callback(config)
        _write_unlocked(data)
        return result


def _server_id(ctx: Any) -> str:
    value = getattr(ctx, "server_id", None)
    if value:
        return str(value)
    data = getattr(ctx, "data", None)
    return str(data.get("server_id") or "") if isinstance(data, Mapping) else ""


def _user_id(ctx: Any) -> str:
    user = getattr(ctx, "user", None)
    if isinstance(user, Mapping) and user.get("id"):
        return str(user["id"])
    data = getattr(ctx, "data", None)
    nested = data.get("user") if isinstance(data, Mapping) else None
    return str(nested.get("id") or "") if isinstance(nested, Mapping) else ""


def _channel_id(ctx: Any) -> str:
    value = getattr(ctx, "channel_id", None)
    if value:
        return str(value)
    data = getattr(ctx, "data", None)
    return str(data.get("channel_id") or "") if isinstance(data, Mapping) else ""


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


def _roles(bot: Any, server_id: str) -> list[Mapping[str, Any]]:
    server = _server_cache(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    return [item for item in roles if isinstance(item, Mapping) and item.get("id")] if isinstance(roles, list) else []


def _text_channels(bot: Any, server_id: str) -> list[Mapping[str, Any]]:
    server = _server_cache(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    return [
        item for item in channels if isinstance(item, Mapping) and item.get("id")
        and str(item.get("kind") or item.get("type") or "text").casefold() in {"text", "announcement"}
    ] if isinstance(channels, list) else []


def _config(server_id: str) -> dict[str, Any]:
    value = _read_state()["servers"].get(server_id)
    return _normalise(dict(value)) if isinstance(value, Mapping) else _defaults()


def _public_ticket_panel_payload(config: Mapping[str, Any]) -> dict[str, Any]:
    choices = [
        {"value": key, "label": f"{item.get('emoji') or '🎟️'} {item.get('label') or key}"[:100]}
        for key, item in config.get("ticket_types", {}).items()
        if isinstance(item, Mapping)
    ][:25]
    description = (
        "Elige el motivo de tu solicitud. Bixie abrirá un canal privado para ti y el equipo de soporte."
        if config.get("enabled") else
        "El panel está publicado, pero la apertura de tickets está pausada. Un administrador puede activarla desde el dashboard."
    )
    return {
        "cards": [{
            "title": "🎟️ Centro de soporte",
            "text": description + "\n\nNo compartas contraseñas, códigos de acceso ni datos privados.",
            "color": "#7653c9",
        }],
        "menus": [{
            "id": "bixie_ticket_public_type",
            "hint": "Selecciona el motivo de tu solicitud",
            "choices": choices or [{"value": "otro", "label": "📨 Otra consulta"}],
        }],
        "buttons": [],
    }


async def _publish_public_ticket_panel(bot: Any, server_id: str) -> tuple[str, str]:
    config = _config(server_id)
    channel_id = str(config.get("panel_channel_id") or "")
    valid_channels = {str(item["id"]) for item in _text_channels(bot, server_id)}
    if not channel_id or channel_id not in valid_channels:
        raise TicketError("Selecciona un canal de texto válido para publicar el panel.")
    payload = _public_ticket_panel_payload(config)
    message_id = str(config.get("panel_message_id") or "")
    message = None
    if message_id:
        try:
            message = await bot.messages.edit(channel_id, message_id, **payload)
        except ApiError as error:
            if error.status != 404:
                raise
    if not message:
        message = await bot.messages.send(channel_id, **payload)
    new_message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
    if not new_message_id:
        raise TicketError("Matator no devolvió el ID del panel publicado.")
    try:
        _change(server_id, lambda cfg: cfg.update({"panel_channel_id": channel_id, "panel_message_id": new_message_id}))
    except Exception:
        try:
            await bot.messages.delete(channel_id, new_message_id)
        except Exception:
            pass
        raise
    return channel_id, new_message_id


def _is_admin(ctx: Any, server_id: str) -> bool:
    if _server_id(ctx) != server_id:
        return False
    data = getattr(ctx, "data", None)
    mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
    return bool(mask is not None and mask & (ADMIN | MANAGE_SERVER | MANAGE_CHANNELS))


def _member_roles(ctx: Any) -> set[str]:
    data = getattr(ctx, "data", None)
    member = data.get("member") if isinstance(data, Mapping) else None
    values = member.get("roles") if isinstance(member, Mapping) else None
    result = set()
    for value in values if isinstance(values, list) else []:
        if isinstance(value, Mapping):
            value = value.get("id")
        if value is not None:
            result.add(str(value))
    return result


def _staff(ctx: Any, config: Mapping[str, Any]) -> bool:
    data = getattr(ctx, "data", None)
    mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
    if mask is not None and mask & (ADMIN | MANAGE_SERVER):
        return True
    return bool(_member_roles(ctx).intersection(map(str, config.get("staff_roles", []))))


def _slug(value: Any) -> str:
    return (re.sub(r"[^a-z0-9-]+", "-", str(value or "").casefold()).strip("-") or "miembro")[:16]


async def _create_ticket(bot: Any, ctx: Any, server_id: str, reason: str, ticket_type: str = "otro") -> tuple[str, str]:
    user_id = _user_id(ctx)
    if not user_id:
        raise TicketError("No pude verificar tu cuenta de Matator.")
    config = _config(server_id)
    if not config["enabled"]:
        raise TicketError("Los tickets están pausados en este servidor.")
    ticket_type = str(ticket_type or "otro").strip().casefold()
    type_record = config["ticket_types"].get(ticket_type)
    if not isinstance(type_record, Mapping):
        raise TicketError("Ese tipo de solicitud ya no está disponible.")
    type_label = str(type_record.get("label") or ticket_type)
    current = str(config["open_by_member"].get(user_id) or "")
    existing = config["tickets"].get(current)
    if isinstance(existing, Mapping) and existing.get("status") == "open":
        raise TicketError(f"Ya tienes un ticket abierto: {existing.get('channel_name') or current} ({current}).")
    valid_role_ids = {str(role["id"]) for role in _roles(bot, server_id)}
    staff_roles = [str(role) for role in config["staff_roles"] if str(role) in valid_role_ids]
    if not staff_roles:
        raise TicketError("No hay roles de soporte válidos. Pide a un administrador que revise el dashboard.")
    if not callable(getattr(bot.channels, "create", None)) or not callable(getattr(bot.channels, "set_overwrite", None)):
        raise TicketError("El SDK conectado no ofrece creación de canales y permisos privados.")
    user = getattr(ctx, "user", None)
    username = user.get("username") or user.get("name") if isinstance(user, Mapping) else "miembro"
    channel_name = f"ticket-{_slug(username)}-{secrets.token_hex(2)}"
    channel_id = ""
    try:
        created = await bot.channels.create(server_id, name=channel_name, kind="text")
        if isinstance(created, Mapping):
            channel_id = str(created.get("id") or created.get("channel_id") or "")
        if not channel_id:
            raise TicketError("Matator no devolvió un ID de canal verificable.")
        # Deny @everyone first; if any subsequent permission fails, delete the channel.
        await bot.channels.set_overwrite(channel_id, server_id, member=False, allow=Permissions(0), deny=Permissions.VIEW_CHANNELS)
        for role_id in staff_roles:
            await bot.channels.set_overwrite(channel_id, role_id, member=False, allow=TICKET_ACCESS, deny=Permissions(0))
        await bot.channels.set_overwrite(channel_id, user_id, member=True, allow=TICKET_ACCESS, deny=Permissions(0))
        await bot.messages.send(
            channel_id,
            f"Ticket de soporte · {type_label}\\nSolicitante: {username}\\nMotivo: {reason or 'No se indicó un motivo.'}\\n\\n"
            "El equipo responderá aquí. Cuando termines, usa /ticket action:cerrar.",
            buttons=[{"id": f"bixie_ticket_close:{channel_id}", "label": "Cerrar ticket"}],
        )
        created_at = int(time.time())
        def save(cfg):
            if not cfg["enabled"]:
                raise TicketError("El sistema se pausó mientras se creaba el ticket.")
            if cfg["open_by_member"].get(user_id):
                raise TicketError("Ya tienes otro ticket abierto.")
            cfg["tickets"][channel_id] = {
                "channel_id": channel_id, "channel_name": channel_name, "member_id": user_id,
                "status": "open", "reason": reason[:300], "ticket_type": ticket_type,
                "ticket_type_label": type_label, "created_at": created_at,
                "closed_at": None, "closed_by": None,
            }
            cfg["open_by_member"][user_id] = channel_id
        _change(server_id, save)
        log_channel = str(config.get("log_channel_id") or "")
        if log_channel:
            try:
                await bot.messages.send(log_channel, f"Ticket abierto · {channel_name} ({channel_id}) · solicitante {user_id}")
            except Exception:
                pass
        return channel_id, channel_name
    except Exception as error:
        if channel_id:
            try:
                await bot.channels.delete(channel_id)
            except Exception as cleanup_error:
                raise TicketError(
                    f"No se pudo asegurar la privacidad del ticket temporal {channel_id} ni confirmar su eliminación. "
                    "Un administrador debe revisar ese canal."
                ) from cleanup_error
        raise


async def _close_ticket(bot: Any, server_id: str, channel_id: str, actor_id: str, reason: str = "") -> str:
    config = _config(server_id)
    record = config["tickets"].get(channel_id)
    if not isinstance(record, Mapping) or record.get("status") != "open":
        raise TicketError("No hay un ticket abierto registrado en este canal.")
    owner_id = str(record.get("member_id") or "")
    await bot.channels.set_overwrite(
        channel_id, owner_id, member=True,
        allow=Permissions.VIEW_CHANNELS | Permissions.READ_HISTORY,
        deny=Permissions.SEND_MESSAGES,
    )
    closed_at = int(time.time())
    def save(cfg):
        current = cfg["tickets"].get(channel_id)
        if not isinstance(current, dict) or current.get("status") != "open":
            raise TicketError("El ticket ya fue cerrado.")
        current.update({"status": "closed", "closed_at": closed_at, "closed_by": actor_id, "close_reason": reason[:200]})
        if cfg["open_by_member"].get(owner_id) == channel_id:
            cfg["open_by_member"].pop(owner_id, None)
    try:
        _change(server_id, save)
    except Exception:
        # Keep a failed persistence operation from leaving the owner unable to reply.
        try:
            await bot.channels.set_overwrite(
                channel_id, owner_id, member=True, allow=TICKET_ACCESS, deny=Permissions(0),
            )
        except Exception:
            pass
        raise
    try:
        await bot.messages.send(channel_id, "Este ticket se marcó como cerrado." + (f" Motivo: {reason[:200]}" if reason else ""))
    except Exception:
        pass
    log_channel = str(config.get("log_channel_id") or "")
    if log_channel:
        try:
            await bot.messages.send(log_channel, f"Ticket cerrado · {record.get('channel_name') or channel_id} ({channel_id}) · solicitante {owner_id} · cierre por {actor_id}")
        except Exception:
            pass
    return str(record.get("channel_name") or channel_id)


async def _command(ctx: Any, bot: Any, action: str, reason: str = "") -> None:
    server_id, user_id = _server_id(ctx), _user_id(ctx)
    if not server_id or not user_id:
        await ctx.reply("Este comando solo funciona dentro de un servidor Matator.", private=True)
        return
    action = str(action or "").strip().casefold()
    action = {"open": "abrir", "close": "cerrar", "status": "estado"}.get(action, action)
    if action == "abrir":
        await ctx.wait(content="Creando tu canal privado de soporte…", private=True)
        try:
            channel_id, name = await _create_ticket(bot, ctx, server_id, str(reason or "").strip()[:300])
            await ctx.edit(f"Ticket creado: {name} · ID {channel_id}. Solo tú y soporte pueden verlo.")
        except ApiError as error:
            await ctx.edit(f"Matator rechazó la operación (HTTP {error.status}). Comprueba que Bixie pueda crear canales y gestionar permisos.")
        except TicketError as error:
            await ctx.edit(str(error))
        except Exception:
            await ctx.edit("No se pudo crear el ticket de forma segura; no se dejó un canal público como sustituto.")
        return
    config = _config(server_id)
    if action == "estado":
        channel_id = str(config["open_by_member"].get(user_id) or "")
        record = config["tickets"].get(channel_id) if channel_id else None
        if isinstance(record, Mapping) and record.get("status") == "open":
            await ctx.reply(f"Tu ticket sigue abierto: {record.get('channel_name') or channel_id} ({channel_id}).", private=True)
        else:
            await ctx.reply("No tienes tickets abiertos en este servidor.", private=True)
        return
    if action == "cerrar":
        channel_id = _channel_id(ctx)
        record = config["tickets"].get(channel_id)
        if not isinstance(record, Mapping):
            await ctx.reply("Ejecuta este comando dentro del canal del ticket que quieres cerrar.", private=True)
            return
        if user_id != str(record.get("member_id") or "") and not _staff(ctx, config):
            await ctx.reply("Solo quien abrió el ticket o el equipo de soporte puede cerrarlo.", private=True)
            return
        await ctx.wait(content="Cerrando el ticket…", private=True)
        try:
            name = await _close_ticket(bot, server_id, channel_id, user_id, str(reason or ""))
            await ctx.edit(f"El ticket {name} quedó cerrado. El historial sigue disponible para lectura.")
        except ApiError as error:
            await ctx.edit(f"Matator rechazó el cierre (HTTP {error.status}).")
        except Exception:
            await ctx.edit("No se pudo cerrar el ticket; no se actualizó su estado guardado.")
        return
    await ctx.reply("Selecciona abrir, cerrar o estado.", private=True)


def _dashboard_helpers():
    from .dashboard import _channel_permission_navigation, _session_for
    return _channel_permission_navigation, _session_for


async def _show_panel(ctx: Any, bot: Any, token: str, notice: str | None = None, deferred: bool = False) -> None:
    channel_nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    config = _config(server_id)
    admin = _is_admin(ctx, server_id)
    opened = [item for item in config["tickets"].values() if isinstance(item, Mapping) and item.get("status") == "open"]
    body = [
        f"Estado: {'Activado' if config['enabled'] else 'Pausado'}",
        f"Roles de soporte: {len(config['staff_roles'])}",
        f"Canal de registros: {config.get('log_channel_id') or 'No configurado'}",
        f"Panel público: {config.get('panel_channel_id') or 'No configurado'}",
        f"Tipos disponibles: {len(config.get('ticket_types', {}))}",
        f"Tickets abiertos: {len(opened)}",
        "",
        "Cada solicitud crea un canal privado. El acceso se concede al solicitante y a los roles de soporte.",
        "Bixie necesita permisos para crear canales y gestionar permisos de canal.",
    ]
    for record in opened[:8]:
        body.append(f"• {record.get('channel_name') or record.get('channel_id')} · solicitante {record.get('member_id')}")
    if len(opened) > 8:
        body.append(f"Se muestran 8 de {len(opened)} tickets abiertos.")
    choices = [{"value": "open", "label": "Abrir un ticket"}, {"value": "refresh", "label": "Actualizar"}]
    menus = [{"id": f"bixie_dashboard_ticket_action:{token}", "hint": "Acciones de soporte", "choices": choices}, channel_nav(token)]
    if admin:
        choices.extend([
            {"value": "enable", "label": "Activar tickets"}, {"value": "disable", "label": "Pausar tickets"},
            {"value": "roles", "label": "Configurar roles de soporte"}, {"value": "log", "label": "Elegir canal de registros"},
            {"value": "clear_log", "label": "Quitar canal de registros"},
            {"value": "panel_channel", "label": "Elegir canal y publicar panel"},
            {"value": "publish_panel", "label": "Actualizar panel público"},
            {"value": "close_picker", "label": "Cerrar un ticket abierto"},
        ])
        if session.get("ticket_choose_roles"):
            selected = set(map(str, config["staff_roles"]))
            menus.insert(0, {"id": f"bixie_dashboard_ticket_roles:{token}", "hint": "Selecciona para añadir o retirar un rol", "choices": [
                {"value": str(role["id"]), "label": ("✓ " if str(role["id"]) in selected else "+ ") + str(role.get("name") or role["id"])[:90]}
                for role in _roles(bot, server_id) if str(role["id"]) != server_id
            ][:25] or [{"value": "none", "label": "No hay roles disponibles"}]})
        if session.get("ticket_choose_log"):
            menus.insert(0, {"id": f"bixie_dashboard_ticket_log:{token}", "hint": "Canal de registros", "choices": [
                {"value": str(ch["id"]), "label": str(ch.get("name") or ch["id"])[:90]}
                for ch in _text_channels(bot, server_id)[:25]
            ] or [{"value": "none", "label": "No hay canales de texto"}]})
        if session.get("ticket_choose_panel"):
            menus.insert(0, {"id": f"bixie_dashboard_ticket_panel_channel:{token}", "hint": "Canal donde se publicará el panel público", "choices": [
                {"value": str(ch["id"]), "label": "#" + str(ch.get("name") or ch["id"])[:88]}
                for ch in _text_channels(bot, server_id)[:25]
            ] or [{"value": "none", "label": "No hay canales de texto disponibles"}]})
        if session.get("ticket_close_picker"):
            menus.insert(0, {"id": f"bixie_dashboard_ticket_close:{token}", "hint": "Selecciona el ticket que deseas cerrar", "choices": [
                {"value": str(record.get("channel_id") or ""), "label": f"{record.get('channel_name') or 'ticket'} · {str(record.get('member_id') or '')[-12:]}"[:100]}
                for record in opened[:25]
            ] or [{"value": "none", "label": "No hay tickets abiertos"}]})
        pending = session.get("ticket_pending_close")
        if isinstance(pending, Mapping):
            menus.insert(0, {"id": f"bixie_dashboard_ticket_confirm:{token}", "hint": "Confirma el cierre del ticket", "choices": [
                {"value": "confirm", "label": f"Cerrar {pending.get('channel_name') or 'ticket'}"},
                {"value": "cancel", "label": "Cancelar"},
            ]})
    else:
        body.append("También puedes usar /ticket action:abrir.")
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Tickets · Soporte privado", "text": "\\n".join(body), "color": "#7653c9"}]
    if deferred:
        await ctx.edit(cards=cards, menus=menus, buttons=[])
    else:
        await ctx.update(cards=cards, menus=menus, buttons=[])


async def open_ticket_dashboard(ctx: Any, bot: Any, token: str) -> None:
    await _show_panel(ctx, bot, token)


async def _dashboard_action(ctx: Any, bot: Any, token: str, action: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if action == "open":
        await ctx.show_form(f"bixie_dashboard_ticket_open:{token}", "Abrir ticket", [{"id": "reason", "label": "¿Qué necesitas?", "long": True}])
        return
    if action == "refresh":
        await _show_panel(ctx, bot, token)
        return
    if not _is_admin(ctx, server_id):
        await ctx.reply("Necesitas Administrador, Gestionar servidor o Gestionar canales para esta configuración.", private=True)
        return
    if action == "enable":
        valid = {str(role["id"]) for role in _roles(bot, server_id)}
        staff = [str(role) for role in _config(server_id)["staff_roles"] if str(role) in valid]
        if not staff:
            await ctx.reply("Añade al menos un rol de soporte válido antes de activar los tickets.", private=True)
            return
        _change(server_id, lambda cfg: cfg.update({"enabled": True, "staff_roles": staff}))
        await _show_panel(ctx, bot, token, "Tickets quedó activado.")
    elif action == "disable":
        _change(server_id, lambda cfg: cfg.update({"enabled": False}))
        await _show_panel(ctx, bot, token, "Se pausó la apertura de tickets; los existentes siguen disponibles.")
    elif action == "roles":
        session["ticket_choose_roles"] = True
        session.pop("ticket_choose_log", None)
        await _show_panel(ctx, bot, token)
    elif action == "log":
        session["ticket_choose_log"] = True
        session.pop("ticket_choose_roles", None)
        await _show_panel(ctx, bot, token)
    elif action == "clear_log":
        _change(server_id, lambda cfg: cfg.update({"log_channel_id": None}))
        await _show_panel(ctx, bot, token, "Se quitó el canal de registros.")
    elif action == "panel_channel":
        session["ticket_choose_panel"] = True
        session.pop("ticket_choose_roles", None)
        session.pop("ticket_choose_log", None)
        await _show_panel(ctx, bot, token)
    elif action == "publish_panel":
        try:
            channel_id, _message_id = await _publish_public_ticket_panel(bot, server_id)
            await _show_panel(ctx, bot, token, f"Panel público publicado o actualizado en el canal {channel_id}.")
        except ApiError as error:
            await _show_panel(ctx, bot, token, f"Matator rechazó la publicación del panel (HTTP {error.status}). Revisa los permisos del bot en el canal.")
        except Exception as error:
            await _show_panel(ctx, bot, token, "No se pudo publicar el panel: " + str(error)[:160])
    elif action == "close_picker":
        session["ticket_close_picker"] = True
        session.pop("ticket_pending_close", None)
        await _show_panel(ctx, bot, token)
    else:
        await ctx.reply("Selecciona una acción válida.", private=True)


async def _dashboard_roles(ctx: Any, bot: Any, token: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció.", private=True)
        return
    server_id = str(session["server_id"])
    selected = str((getattr(ctx, "values", []) or [""])[0])
    valid = {str(role["id"]) for role in _roles(bot, server_id)}
    if not _is_admin(ctx, server_id) or not session.get("ticket_choose_roles") or selected not in valid or selected == server_id:
        await ctx.reply("Selecciona un rol existente y verifica tus permisos.", private=True)
        return
    def toggle(cfg):
        roles = list(map(str, cfg["staff_roles"]))
        if selected in roles:
            roles.remove(selected)
            return "retirado"
        if len(roles) >= 10:
            return "limit"
        roles.append(selected)
        cfg["staff_roles"] = roles
        return "añadido"
    result = _change(server_id, toggle)
    await _show_panel(ctx, bot, token, "Rol añadido." if result == "añadido" else "Rol retirado." if result == "retirado" else "Máximo: 10 roles de soporte.")


async def _dashboard_panel_channel(ctx: Any, bot: Any, token: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció.", private=True)
        return
    server_id = str(session["server_id"])
    selected = str((getattr(ctx, "values", []) or [""])[0])
    valid = {str(ch["id"]) for ch in _text_channels(bot, server_id)}
    if not _is_admin(ctx, server_id) or not session.get("ticket_choose_panel") or selected not in valid:
        await ctx.reply("Selecciona un canal de texto válido y verifica tus permisos.", private=True)
        return
    _change(server_id, lambda cfg: cfg.update({"panel_channel_id": selected, "panel_message_id": None}))
    session.pop("ticket_choose_panel", None)
    try:
        await _publish_public_ticket_panel(bot, server_id)
        await _show_panel(ctx, bot, token, f"Panel público publicado en el canal {selected}.")
    except ApiError as error:
        await _show_panel(ctx, bot, token, f"El canal quedó guardado, pero Matator rechazó la publicación (HTTP {error.status}). Revisa los permisos del bot.")
    except Exception as error:
        await _show_panel(ctx, bot, token, "El canal quedó guardado, pero no se publicó el panel: " + str(error)[:140])


async def _dashboard_log(ctx: Any, bot: Any, token: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció.", private=True)
        return
    server_id = str(session["server_id"])
    selected = str((getattr(ctx, "values", []) or [""])[0])
    valid = {str(ch["id"]) for ch in _text_channels(bot, server_id)}
    if not _is_admin(ctx, server_id) or not session.get("ticket_choose_log") or selected not in valid:
        await ctx.reply("Selecciona un canal de texto válido y verifica tus permisos.", private=True)
        return
    _change(server_id, lambda cfg: cfg.update({"log_channel_id": selected}))
    session.pop("ticket_choose_log", None)
    await _show_panel(ctx, bot, token, "Canal de registros guardado.")



async def _dashboard_close_pick(ctx: Any, bot: Any, token: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció.", private=True)
        return
    server_id = str(session["server_id"])
    channel_id = str((getattr(ctx, "values", []) or [""])[0])
    record = _config(server_id)["tickets"].get(channel_id)
    if not _is_admin(ctx, server_id) or not session.get("ticket_close_picker") or not isinstance(record, Mapping) or record.get("status") != "open":
        await ctx.reply("Selecciona un ticket abierto de la lista actual.", private=True)
        return
    session["ticket_pending_close"] = {
        "channel_id": channel_id,
        "channel_name": str(record.get("channel_name") or channel_id),
    }
    await _show_panel(ctx, bot, token)


async def _dashboard_close_confirm(ctx: Any, bot: Any, token: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció.", private=True)
        return
    server_id = str(session["server_id"])
    if not _is_admin(ctx, server_id):
        await ctx.reply("No tienes permiso para cerrar tickets desde el dashboard.", private=True)
        return
    action = str((getattr(ctx, "values", []) or [""])[0])
    pending = session.get("ticket_pending_close")
    if action == "cancel":
        session.pop("ticket_pending_close", None)
        await _show_panel(ctx, bot, token, "Se canceló el cierre del ticket.")
        return
    if action != "confirm" or not isinstance(pending, Mapping):
        await ctx.reply("Selecciona confirmar o cancelar.", private=True)
        return
    channel_id = str(pending.get("channel_id") or "")
    await ctx.wait(content="Cerrando el ticket seleccionado…", update=True)
    try:
        name = await _close_ticket(bot, server_id, channel_id, _user_id(ctx), "Cerrado desde el dashboard")
        notice = f"Se cerró el ticket {name}."
    except Exception:
        notice = "No se pudo cerrar el ticket seleccionado."
    session.pop("ticket_pending_close", None)
    await _show_panel(ctx, bot, token, notice, deferred=True)

async def _dashboard_open_form(ctx: Any, bot: Any) -> None:
    token = str(getattr(ctx, "argument", "") or "")
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este formulario venció.", private=True)
        return
    options = getattr(ctx, "options", None)
    options = options if isinstance(options, Mapping) else {}
    await ctx.wait(content="Creando un canal privado de soporte…", update=True)
    try:
        channel_id, name = await _create_ticket(bot, ctx, str(session["server_id"]), str(options.get("reason") or "").strip()[:300])
        notice = f"Ticket creado: {name} · ID {channel_id}. Solo tú y soporte pueden verlo."
    except ApiError as error:
        notice = f"Matator rechazó la operación (HTTP {error.status}). Comprueba los permisos de Bixie."
    except TicketError as error:
        notice = str(error)
    except Exception:
        notice = "No se pudo crear el ticket de forma segura."
    await _show_panel(ctx, bot, token, notice, deferred=True)


def register_ticket_dashboard_handlers(bot: Any) -> None:
    @bot.menu("bixie_dashboard_ticket_action")
    async def action(ctx):
        await _dashboard_action(ctx, bot, str(getattr(ctx, "argument", "") or ""), str((getattr(ctx, "values", []) or [""])[0]))
    @bot.menu("bixie_dashboard_ticket_roles")
    async def roles(ctx):
        await _dashboard_roles(ctx, bot, str(getattr(ctx, "argument", "") or ""))
    @bot.menu("bixie_dashboard_ticket_log")
    async def log(ctx):
        await _dashboard_log(ctx, bot, str(getattr(ctx, "argument", "") or ""))
    @bot.menu("bixie_dashboard_ticket_panel_channel")
    async def panel_channel(ctx):
        await _dashboard_panel_channel(ctx, bot, str(getattr(ctx, "argument", "") or ""))
    @bot.menu("bixie_ticket_public_type")
    async def public_ticket_type(ctx):
        server_id = _server_id(ctx)
        config = _config(server_id) if server_id else _defaults()
        message = getattr(ctx, "message", None)
        message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
        channel_id = _channel_id(ctx)
        selected = str((getattr(ctx, "values", []) or [""])[0]).casefold()
        if not server_id or channel_id != str(config.get("panel_channel_id") or "") or message_id != str(config.get("panel_message_id") or ""):
            await ctx.reply("Este panel ya no está activo. Pide a un administrador que publique el panel actual.", private=True)
            return
        type_record = config.get("ticket_types", {}).get(selected)
        if not isinstance(type_record, Mapping):
            await ctx.reply("Selecciona un tipo de solicitud válido.", private=True)
            return
        if not config.get("enabled"):
            await ctx.reply("La apertura de tickets está pausada en este servidor.", private=True)
            return
        await ctx.show_form(
            f"bixie_ticket_public_open:{selected}",
            "Abrir · " + str(type_record.get("label") or selected),
            [{"id": "reason", "label": "Describe tu solicitud", "long": True}],
        )
    @bot.form("bixie_ticket_public_open")
    async def public_ticket_open(ctx):
        server_id = _server_id(ctx)
        selected = str(getattr(ctx, "argument", "") or "").casefold()
        options = getattr(ctx, "options", None)
        options = options if isinstance(options, Mapping) else {}
        reason = str(options.get("reason") or "").strip()[:300]
        await ctx.wait(content="Creando tu canal privado de soporte…", private=True)
        try:
            channel_id, name = await _create_ticket(bot, ctx, server_id, reason, selected)
            await ctx.edit(f"Ticket creado: {name} · ID {channel_id}. Solo tú y soporte pueden verlo.")
        except ApiError as error:
            await ctx.edit(f"Matator rechazó la operación (HTTP {error.status}). Comprueba que Bixie pueda crear canales y gestionar permisos.")
        except TicketError as error:
            await ctx.edit(str(error))
        except Exception:
            await ctx.edit("No se pudo crear el ticket de forma segura. No se dejó un canal público como sustituto.")
    @bot.button("bixie_ticket_close")
    async def public_ticket_close(ctx):
        server_id = _server_id(ctx)
        channel_id = str(getattr(ctx, "argument", "") or "")
        user_id = _user_id(ctx)
        config = _config(server_id) if server_id else _defaults()
        record = config["tickets"].get(channel_id)
        if not isinstance(record, Mapping) or record.get("status") != "open":
            await ctx.reply("Este ticket ya no está abierto.", private=True)
            return
        if user_id != str(record.get("member_id") or "") and not _staff(ctx, config):
            await ctx.reply("Solo quien abrió el ticket o el equipo de soporte puede cerrarlo.", private=True)
            return
        await ctx.wait(content="Cerrando el ticket…", private=True)
        try:
            name = await _close_ticket(bot, server_id, channel_id, user_id, "Cerrado desde el ticket")
            await ctx.edit(f"El ticket {name} quedó cerrado. El historial sigue disponible para lectura.")
        except ApiError as error:
            await ctx.edit(f"Matator rechazó el cierre (HTTP {error.status}).")
        except Exception:
            await ctx.edit("No se pudo cerrar el ticket; no se actualizó su estado guardado.")
    @bot.form("bixie_dashboard_ticket_open")
    async def open_form(ctx):
        await _dashboard_open_form(ctx, bot)
    @bot.menu("bixie_dashboard_ticket_close")
    async def close_pick(ctx):
        await _dashboard_close_pick(ctx, bot, str(getattr(ctx, "argument", "") or ""))
    @bot.menu("bixie_dashboard_ticket_confirm")
    async def close_confirm(ctx):
        await _dashboard_close_confirm(ctx, bot, str(getattr(ctx, "argument", "") or ""))


def register_ticket_commands(bot: Bot) -> None:
    @bot.command(
        "ticket",
        "Abre, consulta o cierra un ticket privado de soporte",
        options=[
            {"name": "action", "about": "open, close o status", "kind": "text", "required": True, "choices": ["open", "close", "status"]},
            {"name": "reason", "about": "Motivo de apertura o cierre", "kind": "text"},
        ],
    )
    async def ticket(ctx, action, reason=None):
        await _command(ctx, bot, action, reason or "")

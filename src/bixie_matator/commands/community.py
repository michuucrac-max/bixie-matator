"""Persistent community features for Bixie on Matator.

This module stays Matator-native: it uses Matator Gateway events, messages,
buttons, native polls and planned-server-events endpoints. Its state is kept
separately from the Discord bot and is scoped by Matator server ID.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from matador import ApiError, Bot

from .roles import extract_option_id, extract_permission_mask, extract_server_id
from ..chat_input import ChatInputBusy, ChatInputCancelled, ChatInputError, ChatInputTimeout, chat_input_session

log = logging.getLogger("bixie_matator.community")

ADMIN_PERMISSION = 1 << 0
MANAGE_SERVER_PERMISSION = 1 << 1
_PRIVILEGED_ROLE_BITS = ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION | (1 << 2)
_DRAFT_TTL_SECONDS = 15 * 60
_MAX_SUGGESTIONS_PER_SERVER = 250
_DEFAULT_CARD_COLOUR = "#8b5cf6"
_ANONYMOUS_COOLDOWNS: dict[str, float] = {}

_DRAFTS: dict[str, dict[str, Any]] = {}
_STATE_LOCK = threading.RLock()


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "community.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read community configuration.")
        raise RuntimeError("No se pudo leer la configuración comunitaria guardada.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("La configuración comunitaria guardada tiene un formato no compatible.")
    if not isinstance(state.get("servers"), dict):
        raise RuntimeError("El registro de servidores comunitarios no es válido.")
    return state


def _write_state_unlocked(state: Mapping[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _read_state() -> dict[str, Any]:
    with _STATE_LOCK:
        return _read_state_unlocked()


def _change_server(server_id: str, change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        config = state["servers"].setdefault(server_id, {})
        result = change(config)
        _write_state_unlocked(state)
        return result


def _server_config(server_id: str) -> dict[str, Any]:
    state = _read_state()
    value = state["servers"].get(server_id, {})
    return value if isinstance(value, dict) else {}


def _interaction_user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    if isinstance(user, Mapping):
        return str(user.get("id") or "")
    return ""


def _interaction_server_id(interaction: Any) -> str:
    direct = getattr(interaction, "server_id", None)
    if direct:
        return str(direct)
    data = getattr(interaction, "data", None)
    return extract_server_id(data) if isinstance(data, Mapping) else None


async def _authorise_manage_server(interaction: Any) -> str | None:
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        data = {}
    server_id = _interaction_server_id(interaction)
    if not server_id:
        await interaction.reply(
            "No pude verificar el servidor Matator; no se modificó la configuración comunitaria.",
            private=True,
        )
        return None
    permission_mask = extract_permission_mask(data)
    if permission_mask is None or not permission_mask & (
        ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION
    ):
        await interaction.reply(
            "Necesitas el permiso Administrador o Gestionar servidor de Matator para configurar las funciones comunitarias.",
            private=True,
        )
        return None
    return server_id


def _cached_server(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    if callable(getter):
        result = getter(server_id)
        if isinstance(result, Mapping):
            return result
    servers = getattr(cache, "servers", None)
    if isinstance(servers, Mapping) and isinstance(servers.get(server_id), Mapping):
        return servers[server_id]
    return None


def _valid_channel(bot: Any, server_id: str, value: Any) -> str | None:
    channel_id = extract_option_id(value)
    server = _cached_server(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    if not channel_id or not isinstance(channels, list):
        return None
    if any(
        isinstance(channel, Mapping)
        and str(channel.get("id")) == channel_id
        and str(channel.get("kind") or "text").casefold() in {"text", "announcement", "forum"}
        for channel in channels
    ):
        return channel_id
    return None


def _valid_automation_role(bot: Any, server_id: str, value: Any) -> tuple[str, str] | None:
    role_id = extract_option_id(value)
    server = _cached_server(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    if not role_id or not isinstance(roles, list):
        return None
    for role in roles:
        if not isinstance(role, Mapping) or str(role.get("id")) != role_id:
            continue
        if str(role.get("name") or "").casefold() == "@everyone":
            return None
        try:
            permissions = int(role.get("permissions") or 0)
        except (TypeError, ValueError):
            return None
        if permissions & _PRIVILEGED_ROLE_BITS:
            return None
        return role_id, str(role.get("name") or "Verificado")
    return None


def _message_id(message: Any) -> str | None:
    if isinstance(message, Mapping):
        value = message.get("id")
    else:
        value = getattr(message, "id", None)
    return str(value) if value else None


def _message_object(interaction: Any) -> Mapping[str, Any]:
    message = getattr(interaction, "message", None)
    if isinstance(message, Mapping):
        return message
    return {}


def _prune_drafts() -> None:
    now = time.monotonic()
    for token in [
        token for token, draft in _DRAFTS.items()
        if now - float(draft.get("created_at", 0)) > _DRAFT_TTL_SECONDS
    ]:
        _DRAFTS.pop(token, None)


def _draft_for(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_drafts()
    draft = _DRAFTS.get(token)
    if not draft:
        return None
    if draft["user_id"] != _interaction_user_id(interaction):
        return None
    if draft["server_id"] != _interaction_server_id(interaction):
        return None
    return draft


def _server_name(bot: Any, server_id: str) -> str:
    server = _cached_server(bot, server_id)
    if isinstance(server, Mapping):
        return str(server.get("name") or "esta comunidad")
    return "esta comunidad"


def _member_name(member: Any) -> str:
    if isinstance(member, Mapping):
        user = member.get("user")
        if isinstance(user, Mapping):
            return str(user.get("name") or user.get("username") or user.get("global_name") or user.get("id") or "Nuevo miembro")
    return "Nuevo miembro"


def _render_template(template: str, *, user: str, user_id: str, server: str) -> str:
    result = str(template)
    for key, value in {
        "{user}": user,
        "{user_id}": user_id,
        "{server}": server,
    }.items():
        result = result.replace(key, value)
    return result[:2000]


def _suggestion_record(state: Mapping[str, Any], server_id: str, channel_id: str, message_id: str) -> dict[str, Any] | None:
    server = state.get("servers", {}).get(server_id, {})
    records = server.get("suggestions", []) if isinstance(server, Mapping) else []
    if not isinstance(records, list):
        return None
    for item in records:
        if (
            isinstance(item, dict)
            and str(item.get("channel_id")) == channel_id
            and str(item.get("message_id")) == message_id
        ):
            return item
    return None


def _suggestion_card(record: Mapping[str, Any]) -> dict[str, Any]:
    votes = record.get("votes", {})
    if not isinstance(votes, Mapping):
        votes = {}
    up = sum(1 for value in votes.values() if value == "up")
    down = sum(1 for value in votes.values() if value == "down")
    status_value = str(record.get("status") or "open").casefold()
    status_label = {"open": "Abierta", "accepted": "Aceptada", "declined": "Rechazada"}.get(
        status_value, status_value.title()
    )
    return {
        "title": f"Sugerencia de la comunidad · {status_label}",
        "text": str(record.get("text") or ""),
        "color": _DEFAULT_CARD_COLOUR if status_value == "open" else "#16a34a" if status_value == "accepted" else "#64748b",
        "fields": [
            {"name": "Enviada por", "value": str(record.get("author_name") or "Miembro de la comunidad")},
            {"name": "Votos", "value": f"👍 {up}  ·  👎 {down}"},
        ],
    }


def _suggestion_buttons(message_id: str, votes: Mapping[str, Any]) -> list[dict[str, Any]]:
    up = sum(1 for value in votes.values() if value == "up")
    down = sum(1 for value in votes.values() if value == "down")
    return [
        {"id": "bixie_suggestion_vote:up", "label": f"👍 {up}"},
        {"id": "bixie_suggestion_vote:down", "label": f"👎 {down}"},
    ]


def _parse_aware_datetime(value: Any) -> int:
    raw = str(value or "").strip()
    if not raw:
        raise ValueError("Indica una fecha de inicio o fin en formato ISO 8601, incluida la diferencia horaria UTC.")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as error:
        raise ValueError("Usa ISO 8601, por ejemplo 2026-12-30T18:00:00-05:00.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("La fecha y hora deben incluir la diferencia respecto a UTC, por ejemplo -05:00 o +00:00.")
    return int(parsed.timestamp())



_SETUP_SESSIONS: dict[str, dict[str, Any]] = {}
_ACTIVE_CAPTCHAS: dict[str, dict[str, Any]] = {}
_ACTIVE_CAPTCHA_KEYS: dict[tuple[str, str, str], str] = {}
_VERIFY_COOLDOWNS: dict[tuple[str, str, str], float] = {}

_SETUP_TTL_SECONDS = 15 * 60
_BUTTON_WORD_DISPLAY_SECONDS = 4
_MAX_VERIFICATION_PANELS = 20
_VERIFICATION_WORDS = (
    "BOSQUE", "CAMINO", "LUCERO", "MUSICA", "PLANETA", "GIRASOL",
    "NARANJA", "VENTANA", "MARIPOSA", "ESTRELLA", "LIBELULA",
    "MONTANA", "COCODRILO", "CARACOLA", "VOLCANES", "GALAXIAS",
    "CEREZAS", "PANTALON", "CUADERNO", "TECLADO", "PRIMAVERA",
    "MARINERO", "ESPEJOS", "CASCADA", "LINTERNA", "BRUJULA",
    "TORMENTA", "CAMPANA", "MISTERIO", "RELAMPAGO", "COMETAS",
    "CANGREJO", "MONEDAS", "CARAMELO", "ANIMALES", "JARDINES",
    "ORQUIDEA", "PLANETAS", "PINGUINO", "BIBLIOTECA",
)
_VERIFICATION_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _token() -> str:
    return secrets.token_urlsafe(9)


def _new_setup_session(interaction: Any, server_id: str) -> str:
    _prune_setup_sessions()
    token = _token()
    _SETUP_SESSIONS[token] = {
        "created_at": time.monotonic(),
        "user_id": _interaction_user_id(interaction),
        "server_id": server_id,
        "section": "",
        "selected_panel_id": "",
    }
    return token


def _prune_setup_sessions() -> None:
    now = time.monotonic()
    for token, session in list(_SETUP_SESSIONS.items()):
        if now - float(session.get("created_at", 0)) > _SETUP_TTL_SECONDS:
            _SETUP_SESSIONS.pop(token, None)


def _setup_session(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_setup_sessions()
    session = _SETUP_SESSIONS.get(token)
    if not session:
        return None
    if session.get("user_id") != _interaction_user_id(interaction):
        return None
    if session.get("server_id") != _interaction_server_id(interaction):
        return None
    return session


def _new_draft(interaction: Any, kind: str, **values: Any) -> str:
    _prune_drafts()
    token = _token()
    _DRAFTS[token] = {
        "kind": kind,
        "created_at": time.monotonic(),
        "user_id": _interaction_user_id(interaction),
        "server_id": _interaction_server_id(interaction),
        **values,
    }
    return token


def _channel_choices(bot: Any, server_id: str) -> list[dict[str, str]]:
    server = _cached_server(bot, server_id)
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    choices = []
    for channel in channels if isinstance(channels, list) else []:
        if not isinstance(channel, Mapping):
            continue
        kind = str(channel.get("kind") or "text").casefold()
        if kind not in {"text", "announcement", "forum"}:
            continue
        channel_id = str(channel.get("id") or "")
        if not channel_id:
            continue
        name = str(channel.get("name") or channel_id).replace("#", "")[:70]
        choices.append({"value": channel_id, "label": f"#{name}"[:80]})
    return choices[:25]


def _safe_role_choices(bot: Any, server_id: str) -> list[dict[str, str]]:
    server = _cached_server(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    choices = []
    for role in roles if isinstance(roles, list) else []:
        if not isinstance(role, Mapping):
            continue
        role_id = str(role.get("id") or "")
        info = _valid_automation_role(bot, server_id, {"id": role_id})
        if not role_id or not info:
            continue
        name = str(role.get("name") or "Verified")[:75]
        choices.append({"value": role_id, "label": name})
    return choices[:25]


def _verification_panels(config: Mapping[str, Any]) -> list[dict[str, Any]]:
    panels = config.get("verification_panels")
    if isinstance(panels, list):
        return [dict(item) for item in panels if isinstance(item, Mapping) and item.get("enabled", True)]
    # Adopt a panel created by the previous rules-only implementation. Its old
    # message stays valid, but future clicks now start a CAPTCHA challenge.
    legacy = config.get("verification")
    if isinstance(legacy, Mapping) and legacy.get("message_id") and legacy.get("channel_id"):
        return [{
            "id": "legacy",
            "name": "Panel de verificación anterior",
            "channel_id": str(legacy.get("channel_id")),
            "message_id": str(legacy.get("message_id")),
            "role_id": str(legacy.get("role_id") or ""),
            "role_name": str(legacy.get("role_name") or "Verified"),
            "title": str(legacy.get("title") or "Comunidad rules"),
            "rules": "",
            "method": "buttons",
            "expires_seconds": 300,
            "max_attempts": 5,
            "enabled": True,
        }]
    return []


def _panel_by_id(config: Mapping[str, Any], panel_id: str) -> dict[str, Any] | None:
    return next(
        (item for item in _verification_panels(config) if str(item.get("id")) == panel_id),
        None,
    )


def _panel_by_message(config: Mapping[str, Any], message_id: str) -> dict[str, Any] | None:
    return next(
        (item for item in _verification_panels(config) if str(item.get("message_id")) == message_id),
        None,
    )


def _captcha_key(server_id: str, user_id: str, panel_id: str) -> tuple[str, str, str]:
    return server_id, user_id, panel_id


def _clear_captcha(nonce: str) -> None:
    challenge = _ACTIVE_CAPTCHAS.pop(nonce, None)
    if challenge:
        key = _captcha_key(
            str(challenge.get("server_id") or ""),
            str(challenge.get("user_id") or ""),
            str(challenge.get("panel_id") or ""),
        )
        if _ACTIVE_CAPTCHA_KEYS.get(key) == nonce:
            _ACTIVE_CAPTCHA_KEYS.pop(key, None)


def _captcha_menu(nonce: str, choices: list[str]) -> list[dict[str, Any]]:
    return [{
        "id": f"bixie_community_captcha_choice:{nonce}",
        "hint": "Selecciona la siguiente letra",
        "choices": [
            {"value": str(index), "label": letter}
            for index, letter in enumerate(choices)
        ],
    }]


def _schedule_button_word_hide(interaction: Any, nonce: str) -> None:
    async def hide_word() -> None:
        await asyncio.sleep(_BUTTON_WORD_DISPLAY_SECONDS)
        current = _ACTIVE_CAPTCHAS.get(nonce)
        if not current or current.get("method") != "buttons":
            return
        try:
            await interaction.edit(
                "La palabra está oculta. Selecciona sus letras en el menú y en el orden original.",
                menus=_captcha_menu(nonce, current.get("choices", [])),
                buttons=[],
            )
        except Exception:
            log.debug("Could not hide a private CAPTCHA word after its display period.")

    asyncio.create_task(hide_word())


def _make_button_challenge() -> dict[str, Any]:
    word = secrets.choice(_VERIFICATION_WORDS)
    sequence = list(word)
    choices = list(dict.fromkeys(sequence))
    decoys = [letter for letter in _VERIFICATION_ALPHABET if letter not in choices]
    target = min(len(_VERIFICATION_ALPHABET), max(10, len(choices) + 3))
    while len(choices) < target and decoys:
        choices.append(decoys.pop(secrets.randbelow(len(decoys))))
    secrets.SystemRandom().shuffle(choices)
    return {"word": word, "sequence": sequence, "choices": choices}


def _normalise_captcha_method(value: Any) -> str:
    method = str(value or "").strip().casefold()
    return method if method in {"code", "math", "buttons"} else ""


def _member_has_role(bot: Any, server_id: str, user_id: str, role_id: str) -> bool:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    member = getter(server_id, user_id) if callable(getter) else None
    if not isinstance(member, Mapping):
        server = _cached_server(bot, server_id)
        members = server.get("members", []) if isinstance(server, Mapping) else []
        member = next(
            (
                item for item in members if isinstance(item, Mapping)
                and str(item.get("id") or item.get("user_id") or "") == user_id
            ),
            None,
        ) if isinstance(members, list) else None
    roles = member.get("roles", []) if isinstance(member, Mapping) else []
    return role_id in {str(value) for value in roles} if isinstance(roles, list) else False


async def _assign_verification_role(bot: Any, panel: Mapping[str, Any], server_id: str, user_id: str) -> tuple[bool, str]:
    current = _panel_by_id(_server_config(server_id), str(panel.get("id") or ""))
    if (
        not current
        or not current.get("enabled", True)
        or str(current.get("message_id") or "") != str(panel.get("message_id") or "")
        or str(current.get("role_id") or "") != str(panel.get("role_id") or "")
    ):
        return False, "Este panel de verificación se desactivó o cambió antes de que terminara el desafío."
    role_info = _valid_automation_role(bot, server_id, str(current.get("role_id") or ""))
    if not role_info:
        return False, "El rol de verificación ya no está disponible o no es seguro asignarlo."
    try:
        await bot.members.add_role(server_id, user_id, role_info[0])
    except ApiError as error:
        log.warning("Matador rejected a verification role (HTTP %s).", error.status)
        return False, f"Matator rechazó la asignación del rol (HTTP {error.status}). Contacta con un moderador."
    except Exception:
        log.exception("No se pudo asignar un rol de verificación CAPTCHA.")
        return False, "La respuesta fue correcta, pero no se pudo asignar el rol. Contacta con un moderador."
    return True, role_info[1]


def _suggestion_menus(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    if str(record.get("status") or "open") != "open":
        return []
    votes = record.get("votes", {})
    if not isinstance(votes, Mapping):
        votes = {}
    up = sum(1 for value in votes.values() if value == "up")
    down = sum(1 for value in votes.values() if value == "down")
    return [
        {
            "id": "bixie_suggestion_vote",
            "hint": "Emite o retira tu voto",
            "choices": [
                {"value": "up", "label": f"👍 A favor · {up}"},
                {"value": "down", "label": f"👎 En contra · {down}"},
            ],
        },
        {
            "id": "bixie_suggestion_review",
            "hint": "Acciones de revisión de moderación",
            "choices": [
                {"value": "accepted", "label": "Aceptar sugerencia"},
                {"value": "declined", "label": "Rechazar sugerencia"},
            ],
        },
    ]


def _community_card(title: str, text: str, fields: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    card: dict[str, Any] = {"title": title, "text": text, "color": _DEFAULT_CARD_COLOUR}
    if fields:
        card["fields"] = fields[:10]
    return [card]


def _dashboard_choices() -> list[dict[str, str]]:
    return [
        {"value": "welcome", "label": "Mensajes de bienvenida"},
        {"value": "farewell", "label": "Mensajes de despedida"},
        {"value": "verification", "label": "Verificación CAPTCHA"},
        {"value": "suggestions", "label": "Sugerencias"},
        {"value": "introductions", "label": "Presentaciones"},
        {"value": "activities", "label": "Encuestas, eventos y anuncios"},
        {"value": "anonymous", "label": "Mensajes anónimos"},
        {"value": "confessions", "label": "Confesiones anónimas"},
    ]


async def _show_dashboard(interaction: Any, token: str, *, update: bool = True) -> None:
    cards = _community_card(
        "Bixie · Configuración de comunidad",
        "Selecciona una sección para configurarla. Este panel privado reúne las opciones que antes estaban repartidas en varios comandos. "
        "Los cambios solo se aplican a este servidor Matator.",
    )
    choices = _dashboard_choices()
    setup = _SETUP_SESSIONS.get(token, {})
    if setup.get("parent_dashboard_token"):
        choices.append({"value": "back_main", "label": "Volver al panel general"})
    menu = [{
        "id": f"bixie_community_section:{token}",
        "hint": "Selecciona una sección de la comunidad",
        "choices": choices,
    }]
    if update:
        await interaction.update(cards=cards, menus=menu, buttons=[])
    else:
        await interaction.reply(cards=cards, menus=menu, private=True)


def _community_navigation_menu(token: str, choices: list[tuple[str, str]]) -> list[dict[str, Any]]:
    menu_choices = [{"value": value, "label": label} for value, label in choices]
    setup = _SETUP_SESSIONS.get(token, {})
    if setup.get("parent_dashboard_token"):
        menu_choices.append({"value": "back_main", "label": "Volver al panel general"})
    return [{
        "id": f"bixie_community_navigation:{token}",
        "hint": "Selecciona una acción de configuración comunitaria",
        "choices": menu_choices,
    }]


async def _show_section(interaction: Any, token: str, session: dict[str, Any]) -> None:
    section = str(session.get("section") or "")
    config = _server_config(str(session["server_id"]))
    if section in {"anonymous", "confessions"}:
        setting = config.get(section) if isinstance(config.get(section), Mapping) else {}
        channel_id = str(setting.get("channel_id") or "")
        channel = _valid_channel(interaction.bot, str(session["server_id"]), {"id": channel_id}) if channel_id else None
        channel_record = None
        if channel:
            server_record = _cached_server(interaction.bot, str(session["server_id"]))
            channels = server_record.get("channels", []) if isinstance(server_record, Mapping) else []
            channel_record = next(
                (item for item in channels if isinstance(item, Mapping) and str(item.get("id")) == channel),
                None,
            ) if isinstance(channels, list) else None
            if not isinstance(channel_record, Mapping) or str(channel_record.get("kind") or "text").casefold() not in {"text", "announcement"}:
                channel = None
        label = "Mensajes anónimos" if section == "anonymous" else "Confesiones anónimas"
        cooldown_default = 30 if section == "anonymous" else 120
        cooldown = int(setting.get("cooldown_seconds") or cooldown_default)
        status = "Activado" if setting.get("enabled") is True else "Desactivado"
        channel_label = f"<#{channel}>" if channel else "Sin configurar"
        await interaction.update(
            cards=_community_card(
                "Configuración de comunidad · " + label,
                f"Canal: **{channel_label}**\nEstado: **{status}**\nPausa por persona: **{cooldown} segundos**\n\n"
                "Los mensajes se publican sin identificar al remitente en la tarjeta pública y sin guardar su ID junto al texto. "
                "Las menciones se neutralizan para evitar notificaciones.",
            ),
            menus=_community_navigation_menu(token, [
                ("configure", "Seleccionar canal"),
                ("enable", "Activar"),
                ("disable", "Desactivar"),
                ("back", "Volver a la configuración de comunidad"),
            ]),
            buttons=[],
        )
        return

    if section == "verification":
        panels = _verification_panels(config)
        summary = "\\n".join(
            f"• {item.get('name') or 'Panel CAPTCHA'} — { {'buttons': 'secuencia de palabras', 'code': 'código privado', 'math': 'prueba matemática'}.get(str(item.get('method') or 'buttons'), 'método no disponible') } — "
            f"{item.get('role_name') or 'rol de verificación'}"
            for item in panels
        ) or "Todavía no hay paneles CAPTCHA configurados."
        menus = _community_navigation_menu(token, [
            ("verification_new", "Crear panel CAPTCHA"),
            ("verification_disable_all", "Desactivar todos los paneles"),
            ("back", "Volver a la configuración de comunidad"),
        ])
        if panels:
            menus.append({
                "id": f"bixie_community_panel_manage:{token}",
                "hint": "Selecciona un panel CAPTCHA para administrar",
                "choices": [
                    {"value": str(item.get("id")), "label": str(item.get("name") or "Panel CAPTCHA")[:80]}
                    for item in panels[:25]
                ],
            })
        await interaction.update(
            cards=_community_card(
                "Configuración de comunidad · Verificación CAPTCHA",
                "Cada panel tiene su propio canal, rol seguro, método de desafío, tiempo de expiración y límite de intentos. "
                "Los miembros deben completar el desafío antes de que Bixie asigne el rol de verificación.\\n\\n" + summary,
            ),
            menus=menus,
            buttons=[],
        )
        return

    descriptions = {
        "welcome": "Envía un mensaje automático cuando se une un miembro. Variables: {user}, {user_id}, {server}.",
        "farewell": "Envía un mensaje automático cuando un miembro se va. El evento proporciona {user_id} y {server}.",
        "suggestions": "Selecciona dónde podrán enviar sugerencias privadas los miembros. Las votaciones y decisiones de moderación se gestionan desde cada tarjeta.",
        "introductions": "Selecciona dónde podrán publicar su presentación los miembros. Sus respuestas se recopilan de forma privada por mensaje directo.",
        "activities": "Crea una encuesta nativa de Matator, programa un evento del servidor o publica un anuncio.",
    }
    labels = {
        "welcome": "Mensajes de bienvenida",
        "farewell": "Mensajes de despedida",
        "suggestions": "Sugerencias",
        "introductions": "Presentaciones",
        "activities": "Actividades de la comunidad",
    }
    if section == "activities":
        await interaction.update(
            cards=_community_card(labels[section], descriptions[section]),
            menus=_community_navigation_menu(token, [
                ("activity_poll", "Crear encuesta"),
                ("activity_event", "Crear evento"),
                ("activity_announce", "Publicar anuncio"),
                ("back", "Volver"),
            ]),
            buttons=[],
        )
        return

    key = {
        "welcome": "welcome",
        "farewell": "farewell",
        "suggestions": "suggestion_channel_id",
        "introductions": "introduction_channel_id",
    }[section]
    current = config.get(key)
    channel_id = str(current.get("channel_id") or "") if isinstance(current, Mapping) else str(current or "")
    server = _cached_server(interaction.bot, str(session["server_id"])) if getattr(interaction, "bot", None) else None
    channel_name = channel_id
    if isinstance(server, Mapping):
        for channel in server.get("channels", []) if isinstance(server.get("channels"), list) else []:
            if isinstance(channel, Mapping) and str(channel.get("id")) == channel_id:
                channel_name = "#" + str(channel.get("name") or channel_id)
                break
    status = f"Actualmente activado en {channel_name}." if channel_id else "Sin configurar."
    await interaction.update(
        cards=_community_card(labels.get(section, "Comunidad"), descriptions.get(section, "") + "\\n\\n" + status),
        menus=_community_navigation_menu(token, [
            ("configure", "Configurar"),
            ("disable", "Desactivar"),
            ("back", "Volver"),
        ]),
        buttons=[],
    )


async def _start_channel_picker(interaction: Any, bot: Any, kind: str, **values: Any) -> None:
    server_id = _interaction_server_id(interaction)
    if not server_id:
        await interaction.reply("No se pudo verificar el servidor Matator.", private=True)
        return
    choices = _channel_choices(bot, server_id)
    if not choices:
        await interaction.update(
            cards=_community_card("No se encontraron canales de texto", "No encontré un canal de texto seleccionable en este servidor."),
            buttons=[],
            menus=[],
        )
        return
    token = _new_draft(interaction, kind, **values)
    await interaction.update(
        cards=_community_card(
            "Configuración de comunidad · Selecciona un canal",
            "Selecciona un canal de texto de este servidor Matator. No se admiten canales de voz ni categorías.",
        ),
        menus=[{
            "id": f"bixie_community_channel:{token}",
            "hint": "Selecciona un canal",
            "choices": choices,
        }],
        buttons=[],
    )


async def _start_role_picker(interaction: Any, bot: Any, token: str, draft: dict[str, Any]) -> None:
    choices = _safe_role_choices(bot, str(draft["server_id"]))
    if not choices:
        await interaction.update(
            cards=_community_card(
                "No hay roles de verificación seguros",
                "Crea un rol sin permisos de Administrador, Gestionar servidor o Gestionar roles y vuelve a abrir la configuración de comunidad.",
            ),
            menus=[],
            buttons=[],
        )
        _DRAFTS.pop(token, None)
        return
    await interaction.update(
        cards=_community_card(
            "Configuración de comunidad · Selecciona el rol de verificación",
            "Solo se puede asignar automáticamente un rol sin permisos privilegiados de este servidor.",
        ),
        menus=[{
            "id": f"bixie_community_role:{token}",
            "hint": "Selecciona el rol de verificación",
            "choices": choices,
        }],
        buttons=[],
    )


async def _start_method_picker(interaction: Any, token: str) -> None:
    await interaction.update(
        cards=_community_card(
            "Configuración de comunidad · Método CAPTCHA",
            "Elige cómo se verificarán los miembros. Los desafíos de código y matemáticas se envían por mensaje directo; el desafío de palabras utiliza un menú privado.",
        ),
        menus=[{
            "id": f"bixie_community_method:{token}",
            "hint": "Selecciona un método CAPTCHA",
            "choices": [
                {"value": "code", "label": "Código privado de seis dígitos"},
                {"value": "math", "label": "Prueba matemática privada"},
                {"value": "buttons", "label": "Secuencia de palabras · menú"},
            ],
        }],
        buttons=[],
    )


async def _run_setup_chat(interaction: Any, bot: Any, token: str, draft: dict[str, Any]) -> None:
    """Recopila los datos de configuración en el canal de Matator mediante mensajes normales."""
    kind = str(draft.get("kind") or "")
    server_id = str(draft.get("server_id") or "")
    channel_id = str(draft.get("channel_id") or "")
    try:
        async with chat_input_session(
            interaction,
            bot,
            "Bixie · Configuración de comunidad\nTe haré algunas preguntas en este canal. Solo la persona que inició esta configuración puede responder.",
            timeout=240,
        ) as session:
            if kind in {"welcome", "farewell"}:
                prompt = (
                    "Escribe la plantilla de mensaje para los nuevos miembros. Variables: {user}, {user_id}, {server}."
                    if kind == "welcome"
                    else "Escribe la plantilla de mensaje para los miembros que se van. Variables: {user_id}, {server}."
                )
                template = await session.ask(prompt, max_length=1500)
                _change_server(server_id, lambda config: config.update({
                    kind: {"channel_id": channel_id, "message": template}
                }))
                _DRAFTS.pop(token, None)
                await session.say(f"Los mensajes de {('bienvenida' if kind == 'welcome' else 'despedida')} quedaron activados en el canal seleccionado.")
                return

            if kind == "verification":
                name = await session.ask("1/5 · Escribe un nombre corto para este panel de verificación.", max_length=64)
                title = await session.ask("2/5 · ¿Qué título debe aparecer en la tarjeta de reglas?", max_length=100)
                rules = await session.ask("3/5 · Escribe las reglas que los miembros deben leer antes de verificarse.", max_length=3500)
                expires_raw = await session.ask(
                    "4/5 · ¿Cuántos segundos debe durar cada desafío? Escribe un número entre 60 y 1800.",
                    max_length=5,
                )
                attempts_raw = await session.ask(
                    "5/5 · ¿Cuántos intentos tendrá cada miembro? Escribe un número entre 1 y 10.",
                    max_length=2,
                )
                try:
                    expires = int(expires_raw)
                    attempts = int(attempts_raw)
                except ValueError as error:
                    raise ChatInputError("El tiempo de expiración y la cantidad de intentos deben ser números enteros.") from error
                if not 60 <= expires <= 1800 or not 1 <= attempts <= 10:
                    raise ChatInputError("La expiración debe ser de 60 a 1.800 segundos y los intentos deben estar entre 1 y 10.")
                method = _normalise_captcha_method(draft.get("method"))
                if not method:
                    raise ChatInputError("El método CAPTCHA seleccionado no está disponible. Inicia la configuración de nuevo.")
                panels = _verification_panels(_server_config(server_id))
                if len(panels) >= _MAX_VERIFICATION_PANELS:
                    raise ChatInputError(
                        f"Este servidor alcanzó el límite de {_MAX_VERIFICATION_PANELS} paneles CAPTCHA activos. Desactiva uno antes de crear otro."
                    )
                panel = {
                    "id": secrets.token_hex(8),
                    "name": name,
                    "channel_id": channel_id,
                    "role_id": str(draft["role_id"]),
                    "role_name": str(draft["role_name"]),
                    "title": title,
                    "rules": rules,
                    "method": method,
                    "expires_seconds": expires,
                    "max_attempts": attempts,
                    "message_id": "",
                    "enabled": True,
                    "created_at": int(time.time()),
                }
                await session.say("Publicando la tarjeta de reglas y el menú de verificación…")
                message = await bot.messages.send(
                    channel_id,
                    cards=[{
                        "title": title,
                        "text": rules,
                        "color": _DEFAULT_CARD_COLOUR,
                        "fields": [{
                            "name": "Verificación",
                            "value": f"Completa el CAPTCHA de tipo { {'buttons': 'secuencia de palabras', 'code': 'código privado', 'math': 'prueba matemática'}.get(str(panel['method']), 'no disponible') } para recibir **{panel['role_name']}**.",
                        }],
                    }],
                    menus=[{
                        "id": "bixie_community_verify",
                        "hint": "Iniciar el desafío de verificación",
                        "choices": [{"value": "start", "label": "Verificar"}],
                    }],
                    buttons=[],
                )
                message_id = _message_id(message)
                if not message_id:
                    raise RuntimeError("Matator no devolvió el ID del mensaje.")
                panel["message_id"] = message_id

                def save_panel(config):
                    current_panels = _verification_panels(config)
                    if len(current_panels) >= _MAX_VERIFICATION_PANELS:
                        raise ValueError("Este servidor ya tiene la cantidad máxima de paneles CAPTCHA activos.")
                    config["verification_panels"] = current_panels + [panel]
                    config.pop("verification", None)

                _change_server(server_id, save_panel)
                _DRAFTS.pop(token, None)
                await session.say(
                    f"Se publicó el panel CAPTCHA **{name}**. Los miembros deben superar el desafío para recibir **{panel['role_name']}**."
                )
                return

            if kind == "poll":
                question = await session.ask("¿Qué pregunta debe hacer la encuesta?", max_length=250)
                raw_choices = await session.ask(
                    "Escribe entre 2 y 10 opciones separadas por | (por ejemplo: Gatos | Perros | Ambos).",
                    max_length=1000,
                )
                choices = [item.strip() for item in raw_choices.split("|") if item.strip()]
                if not 2 <= len(choices) <= 10 or len({value.casefold() for value in choices}) != len(choices):
                    raise ChatInputError("Una encuesta necesita entre 2 y 10 opciones únicas. Separa cada opción con |.")
                hours_raw = await session.ask("¿Cuántas horas debe durar la encuesta? Escribe un número entre 1 y 168.", max_length=3)
                try:
                    hours = int(hours_raw)
                except ValueError as error:
                    raise ChatInputError("La duración de la encuesta debe ser un número entero de horas.") from error
                if not 1 <= hours <= 168:
                    raise ChatInputError("La duración de la encuesta debe estar entre 1 y 168 horas.")
                await bot.messages.send(
                    channel_id,
                    poll={"question": question, "choices": choices, "hours": hours},
                )
                _DRAFTS.pop(token, None)
                await session.say("Se publicó tu encuesta nativa de Matator.")
                return

            if kind == "announce":
                title = await session.ask("¿Qué título debe tener el anuncio?", max_length=100)
                message_text = await session.ask("Escribe el texto del anuncio.", max_length=3500)
                await bot.messages.send(
                    channel_id,
                    cards=[{"title": title, "text": message_text, "color": _DEFAULT_CARD_COLOUR}],
                )
                _DRAFTS.pop(token, None)
                await session.say("Se publicó el anuncio de la comunidad.")
                return

            if kind == "event":
                name = await session.ask("¿Cómo se llamará el evento del servidor Matator?", max_length=100)
                starts_raw = await session.ask(
                    "¿Cuándo comienza? Usa ISO 8601 e incluye la diferencia horaria UTC, por ejemplo 2026-12-30T18:00:00-05:00.",
                    max_length=40,
                )
                ends_raw = await session.ask(
                    "¿Cuándo termina? Usa ISO 8601 e incluye la diferencia horaria UTC.",
                    max_length=40,
                )
                place = await session.ask("¿Dónde se realizará? Escribe una ubicación o el nombre de un canal.", max_length=200)
                starts = _parse_aware_datetime(starts_raw)
                ends = _parse_aware_datetime(ends_raw)
                if ends <= starts:
                    raise ChatInputError("La hora de finalización debe ser posterior a la hora de inicio.")
                if starts <= int(time.time()):
                    raise ChatInputError("El evento debe comenzar en el futuro.")
                await session.say("Creando el evento del servidor Matator…")
                await bot.events.create(server_id, name=name, starts=starts, ends=ends, place=place)
                _DRAFTS.pop(token, None)
                await session.say(f"Se creó el evento del servidor **{name}**.")
                return

            raise ChatInputError("No se reconoce esa acción de configuración de comunidad.")
    except ChatInputCancelled:
        _DRAFTS.pop(token, None)
        await bot.messages.send(channel_id or str(getattr(interaction, "channel_id", "") or ""), "Se canceló la configuración de comunidad.")
    except ChatInputBusy as error:
        await interaction.reply("Ya hay otra entrada de texto en curso. Termina la anterior e inténtalo de nuevo.", private=True)
    except ChatInputTimeout:
        _DRAFTS.pop(token, None)
        await bot.messages.send(channel_id or str(getattr(interaction, "channel_id", "") or ""), "La configuración de comunidad venció porque no se recibió una respuesta.")
    except (ChatInputError, ValueError) as error:
        _DRAFTS.pop(token, None)
        await bot.messages.send(channel_id or str(getattr(interaction, "channel_id", "") or ""), "La configuración de comunidad se detuvo. Revisa los datos e inténtalo de nuevo.")
    except Exception:
        _DRAFTS.pop(token, None)
        log.exception("Comunidad chat setup failed for kind %s.", kind)
        await bot.messages.send(channel_id or str(getattr(interaction, "channel_id", "") or ""), "No se pudo completar la configuración de comunidad. Revisa el registro del proceso de Matator.")


async def _send_test_dm(bot: Any, user_id: str, *, content: str | None = None, cards=None) -> str:
    """Abre el canal de mensajes directos de la persona que hizo la solicitud y envía la prueba."""
    dm = await bot.dms.open(users=[user_id])
    dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
    if not dm_id:
        raise RuntimeError("Matator no devolvió un canal de mensajes directos.")
    fields = {"cards": cards} if cards is not None else {}
    await bot.messages.send(dm_id, content, **fields)
    return dm_id


async def _test_community_feature(interaction: Any, bot: Any, server_id: str, feature: str) -> None:
    """Run one real feature test while keeping destructive side effects out of scope."""
    user_id = _interaction_user_id(interaction)
    user = getattr(interaction, "user", None)
    user_name = str(user.get("name") or user.get("username") or user.get("global_name") or user_id) if isinstance(user, Mapping) else user_id
    server_name = _server_name(bot, server_id)
    config = _server_config(server_id)

    if feature in {"welcome", "farewell"}:
        setting = config.get(feature)
        if not isinstance(setting, Mapping):
            await interaction.reply(f"{('Los mensajes de bienvenida' if feature == 'welcome' else 'Los mensajes de despedida')} todavía no están configurados en este servidor.", private=True)
            return
        channel_id = _valid_channel(bot, server_id, setting.get("channel_id"))
        template = str(setting.get("message") or "")
        if not channel_id or not template:
            await interaction.reply(f"Falta el canal o mensaje configurado para { {'welcome': 'bienvenida', 'farewell': 'despedida', 'suggestions': 'sugerencias', 'introductions': 'presentaciones'}.get(feature, feature) }. Revisa la configuración de comunidad.", private=True)
            return
        # A real join has a member profile; a leave event only gives us the user ID.
        rendered_user = _member_name({"user": user}) if feature == "welcome" else user_id
        rendered = _render_template(
            template,
            user=rendered_user,
            user_id=user_id,
            server=server_name,
        )
        await interaction.wait(content=f"Enviando por privado tu mensaje configurado de { {'welcome': 'bienvenida', 'farewell': 'despedida'}.get(feature, feature) }…", private=True)
        try:
            await _send_test_dm(bot, user_id, content=rendered)
        except Exception:
            log.exception("La prueba comunitaria no pudo enviar la vista previa de %s por mensaje directo.", feature)
            await interaction.edit(f"No pude enviarte la prueba de { {'welcome': 'bienvenida', 'farewell': 'despedida'}.get(feature, feature) } por mensaje directo. Revisa la configuración de mensajes directos de Matator y el acceso del bot.")
            return
        server = _cached_server(bot, server_id)
        channels = server.get("channels", []) if isinstance(server, Mapping) else []
        channel_name = next(
            (str(item.get("name") or channel_id) for item in channels
             if isinstance(item, Mapping) and str(item.get("id")) == channel_id),
            channel_id,
        )
        await interaction.edit(
            f"Tu mensaje configurado de { {'welcome': 'bienvenida', 'farewell': 'despedida'}.get(feature, feature) } se envió por mensaje directo. "
            f"Se generó con los datos de tu cuenta; el destino habitual es **#{channel_name}**. "
            "No se publicó ningún mensaje de prueba."
        )
        return

    if feature == "verification":
        panels = _verification_panels(config)
        if not panels:
            await interaction.reply("No hay un panel de verificación CAPTCHA activo para probar. Crea uno primero en la configuración de comunidad.", private=True)
            return
        panel = panels[0]
        channel_id = _valid_channel(bot, server_id, panel.get("channel_id"))
        role_info = _valid_automation_role(bot, server_id, panel.get("role_id"))
        method = _normalise_captcha_method(panel.get("method"))
        if not channel_id or not role_info or not method or not panel.get("message_id"):
            await interaction.reply("El primer panel CAPTCHA activo está incompleto o utiliza un rol no seguro. Revisa la configuración de comunidad.", private=True)
            return
        try:
            messages = await bot.messages.list(channel_id, around=str(panel["message_id"]))
            if not any(_message_id(item) == str(panel["message_id"]) for item in (messages or [])):
                await interaction.reply("No se encontró el mensaje del panel CAPTCHA configurado. Vuelve a publicarlo desde la configuración de comunidad.", private=True)
                return
        except Exception:
            log.exception("La prueba comunitaria no pudo leer el panel CAPTCHA configurado.")
            await interaction.reply("No pude leer el panel CAPTCHA configurado. Revisa el acceso del bot al canal.", private=True)
            return
        try:
            expires_seconds = max(60, min(1800, int(panel.get("expires_seconds") or 300)))
            max_attempts = max(1, min(10, int(panel.get("max_attempts") or 5)))
        except (TypeError, ValueError):
            await interaction.reply("El tiempo de expiración o el límite de intentos del CAPTCHA no es válido. Configura de nuevo el panel.", private=True)
            return

        nonce = secrets.token_hex(8)
        test_panel_id = f"test-{panel.get('id') or 'panel'}"
        key = _captcha_key(server_id, user_id, test_panel_id)
        existing_nonce = _ACTIVE_CAPTCHA_KEYS.get(key)
        existing = _ACTIVE_CAPTCHAS.get(existing_nonce or "")
        if existing and time.monotonic() < float(existing.get("expires_at", 0)):
            await interaction.reply("Ya tienes una prueba CAPTCHA abierta. Complétala o deja que expire antes de iniciar otra.", private=True)
            return
        if existing_nonce:
            _clear_captcha(existing_nonce)

        challenge: dict[str, Any] = {
            "nonce": nonce,
            "server_id": server_id,
            "user_id": user_id,
            "panel_id": test_panel_id,
            "role_id": role_info[0],
            "method": method,
            "attempts_left": max_attempts,
            "expires_at": time.monotonic() + expires_seconds,
            "key": key,
            "panel": dict(panel),
            "test_only": True,
        }

        if method == "buttons":
            challenge.update(_make_button_challenge())
            challenge["progress"] = 0
            challenge["ready_at"] = time.monotonic() + _BUTTON_WORD_DISPLAY_SECONDS
            _ACTIVE_CAPTCHAS[nonce] = challenge
            _ACTIVE_CAPTCHA_KEYS[key] = nonce
            await interaction.reply(
                f"**PRUEBA CAPTCHA · {panel.get('name') or 'Panel de verificación'}**\n"
                f"Memoriza esta palabra: **{challenge['word']}**. Desaparecerá en unos instantes; reconstruye la secuencia usando el menú.\n"
                "Superar esta prueba no asignará ningún rol.",
                menus=_captcha_menu(nonce, challenge["choices"]),
                buttons=[],
                private=True,
            )
            _schedule_button_word_hide(interaction, nonce)
            return

        if method == "code":
            answer = f"{secrets.randbelow(900000) + 100000:06d}"
            prompt = (
                "**Prueba CAPTCHA de Bixie**\n"
                f"Tu código de prueba es: {answer}\n"
                f"Responde con los seis dígitos antes de que pasen {expires_seconds} segundos. "
                "Completar esta prueba no asignará ningún rol."
            )
        elif method == "math":
            left = secrets.randbelow(9) + 2
            right = secrets.randbelow(9) + 2
            answer = str(left + right)
            prompt = (
                "**Prueba CAPTCHA de Bixie**\n"
                f"Resuelve: {left} + {right} = ?\n"
                f"Responde con el resultado antes de que pasen {expires_seconds} segundos. "
                "Completar esta prueba no asignará ningún rol."
            )
        else:
            await interaction.reply("El sistema de pruebas no admite este método CAPTCHA.", private=True)
            return

        challenge["answer"] = answer
        await interaction.wait(content="Abriendo una prueba CAPTCHA privada…", private=True)
        dm_id = ""
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matator no devolvió un canal de mensajes directos.")
            challenge["dm_channel_id"] = dm_id
            _ACTIVE_CAPTCHAS[nonce] = challenge
            _ACTIVE_CAPTCHA_KEYS[key] = nonce
            await bot.messages.send(dm_id, prompt)
        except Exception:
            _clear_captcha(nonce)
            log.exception("La prueba comunitaria no pudo enviar una prueba CAPTCHA privada.")
            await interaction.edit("No pude enviarte la prueba CAPTCHA por mensaje directo. Revisa la configuración de mensajes directos de Matator.")
            return
        await interaction.edit(
            f"La prueba CAPTCHA de tipo **{ {'buttons': 'secuencia de palabras', 'code': 'código privado', 'math': 'prueba matemática'}.get(method, 'no disponible') }** para **{panel.get('name') or 'el primer panel activo'}** se envió por mensaje directo. "
            "Responde allí para completarla; no se asignará ningún rol."
        )
        return

    if feature in {"suggestions", "introductions"}:
        key = "suggestion_channel_id" if feature == "suggestions" else "introduction_channel_id"
        channel_id = _valid_channel(bot, server_id, config.get(key))
        if not channel_id:
            await interaction.reply(f"{'Las sugerencias' if feature == 'suggestions' else 'Las presentaciones'} no tienen un canal de texto válido configurado. Revisa la configuración de comunidad.", private=True)
            return
        if feature == "suggestions":
            card = {
                "title": "[PRUEBA BIXIE] Sugerencia de la comunidad",
                "text": "Tarjeta de prueba temporal. No es una sugerencia real y no se guarda en la base de datos de sugerencias.",
                "color": _DEFAULT_CARD_COLOUR,
                "fields": [{"name": "Enviada por", "value": user_name}, {"name": "Votos", "value": "👍 0  ·  👎 0"}],
            }
        else:
            card = {
                "title": f"[PRUEBA BIXIE] Conoce a {user_name}"[:100],
                "text": "Tarjeta de presentación temporal. No se guarda como presentación de un miembro.",
                "color": _DEFAULT_CARD_COLOUR,
            }
        await interaction.wait(content=f"Probando la publicación de { {'suggestions': 'sugerencias', 'introductions': 'presentaciones'}.get(feature, feature) } en el canal…", private=True)
        try:
            message = await bot.messages.send(channel_id, cards=[card])
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matator no devolvió el ID del mensaje de prueba.")
        except Exception:
            log.exception("La prueba comunitaria no pudo publicar una tarjeta temporal de %s.", feature)
            await interaction.edit(f"No se pudo publicar la tarjeta de prueba de { {'suggestions': 'sugerencias', 'introductions': 'presentaciones'}.get(feature, feature) }. Revisa el canal configurado y el permiso del bot para enviar mensajes.")
            return
        try:
            await bot.messages.delete(channel_id, message_id)
        except Exception:
            log.exception("Prueba comunitaria published but could not remove its temporary %s card.", feature)
            await interaction.edit(
                f"La tarjeta de prueba de { {'suggestions': 'sugerencias', 'introductions': 'presentaciones'}.get(feature, feature) } se publicó, así que el envío funciona, pero Matator no permitió eliminarla. "
                f"La tarjeta de prueba, claramente identificada, permanece en el canal {channel_id} (mensaje {message_id})."
            )
            return
        await interaction.edit(
            f"El canal de { {'suggestions': 'sugerencias', 'introductions': 'presentaciones'}.get(feature, feature) } aceptó una tarjeta de prueba temporal y Bixie la eliminó correctamente. "
            "No se creó ningún registro de sugerencia ni de presentación."
        )
        return

    if feature == "reaction-roles":
        try:
            from .role_setup import _available_roles, _read_state as read_role_state
            role_state = read_role_state()
            panels = [
                item for item in role_state.get("reaction_panels", [])
                if isinstance(item, Mapping) and str(item.get("server_id")) == server_id
            ]
            if not panels:
                await interaction.reply("Este servidor no tiene ningún panel de roles por reacción configurado.", private=True)
                return
            panel = panels[0]
            channel_id = str(panel.get("channel_id") or "")
            message_id = str(panel.get("message_id") or "")
            entries = panel.get("roles", [])
            available = {str(item.get("id")) for item in _available_roles(bot, server_id)}
            entry = next(
                (item for item in entries if isinstance(item, Mapping)
                 and str(item.get("role_id") or "") in available and str(item.get("emoji") or "")),
                None,
            )
            if not _valid_channel(bot, server_id, channel_id) or not message_id or not entry:
                await interaction.reply("Al primer panel de roles por reacción le falta el canal, el mensaje o una asociación con un rol seguro.", private=True)
                return
            messages = await bot.messages.list(channel_id, around=message_id)
            if not any(_message_id(item) == message_id for item in (messages or [])):
                await interaction.reply("No se encontró el mensaje configurado de roles por reacción. Vuelve a crear el panel con /role-setup.", private=True)
                return
            emoji = str(entry["emoji"])
            await interaction.wait(content="Comprobando el acceso a las reacciones del panel configurado…", private=True)
            await bot.messages.react(channel_id, message_id, emoji)
            try:
                await bot.messages.unreact(channel_id, message_id, emoji)
            except Exception:
                log.exception("The reaction-role test could not remove its temporary bot reaction.")
                await interaction.edit(
                    f"Matator aceptó la reacción de prueba **{emoji}**, pero Bixie no pudo retirarla. "
                    "La reacción del bot puede permanecer en el panel. No se modificó ningún rol de miembro."
                )
                return
            await interaction.edit(
                f"El mensaje configurado de roles por reacción aceptó y eliminó una reacción de prueba (**{emoji}**). "
                "Esta prueba comprueba el panel y la API de reacciones; no asigna ni retira roles de miembros."
            )
        except Exception:
            log.exception("Prueba comunitaria could not exercise the reaction-role panel.")
            await interaction.edit("La prueba de roles por reacción falló. Revisa el panel guardado, el acceso al canal y los permisos de reacciones de Matator.")
        return

    if feature == "counters":
        deferred = False
        try:
            from .role_setup import _read_state as read_role_state, _refresh_server_counters
            role_state = read_role_state()
            counters = [
                item for item in role_state.get("counters", [])
                if isinstance(item, Mapping) and str(item.get("server_id")) == server_id
            ]
            if not counters:
                await interaction.reply("Este servidor no tiene contadores activos configurados. Ejecuta /counter-setup primero.", private=True)
                return
            server = _cached_server(bot, server_id)
            channels = server.get("channels", []) if isinstance(server, Mapping) else []
            original_names = {
                str(channel.get("id")): str(channel.get("name") or "")
                for channel in channels
                if isinstance(channel, Mapping) and channel.get("id")
            }
            await interaction.wait(content="Probando la actualización de los contadores…", private=True)
            deferred = True
            result = await _refresh_server_counters(bot, server_id)
            restored = 0
            restore_failed = 0
            # Exercise the real channel-rename path, then restore every original name.
            # A test must not leave a counter or channel name changed afterwards.
            for channel_id in result.get("changed_channel_ids", []):
                channel_id = str(channel_id)
                original_name = original_names.get(channel_id)
                if not channel_id or original_name is None:
                    continue
                try:
                    # Use the pre-test snapshot rather than Gateway cache, which may lag behind PATCH.
                    await bot.channels.edit(channel_id, name=original_name)
                    restored += 1
                except Exception:
                    restore_failed += 1
                    log.exception("Prueba comunitaria could not restore counter channel %s after testing.", channel_id)
            total = int(result.get("total", 0))
            updated = int(result.get("updated", 0))
            unchanged = int(result.get("unchanged", 0))
            failed = int(result.get("failed", 0))
            unavailable = int(result.get("unavailable", 0))
            summary = (
                f"Prueba de contadores finalizada: se actualizaron los nombres de **{updated}** canales, **{unchanged}** ya estaban al día, "
                f"**{failed}** actualizaciones fueron rechazadas y **{unavailable}** contadores no estaban disponibles. "
                f"Nombres originales restaurados: **{restored}**; errores al restaurar: **{restore_failed}**. "
                f"Contadores configurados comprobados: **{total}**."
            )
            if restore_failed:
                summary += " Revisa manualmente los nombres de los canales afectados."
            await interaction.edit(summary)
        except Exception:
            log.exception("Prueba comunitaria could not refresh live counters.")
            message = "La prueba de contadores falló. Revisa el estado de los contadores, la caché de Gateway y los permisos de los canales."
            if deferred:
                await interaction.edit(message)
            else:
                await interaction.reply(message, private=True)
        return

    if feature == "embed":
        try:
            from .embeds import build_embed_card
            card = build_embed_card({
                "title": "Bixie · Prueba de tarjetas",
                "description": "Esta prueba privada comprueba el creador de tarjetas y el envío de mensajes de Matator.",
                "colour": _DEFAULT_CARD_COLOUR,
                "field_name": "Resultado",
                "field_value": "No se publicó ninguna tarjeta en un canal del servidor.",
            })
            await interaction.wait(content="Enviando una prueba privada de tarjeta enriquecida…", private=True)
            await _send_test_dm(bot, user_id, cards=[card])
        except Exception:
            log.exception("Prueba comunitaria could not send an embed-card test.")
            await interaction.edit("La prueba de tarjetas enriquecidas falló. Revisa el creador de tarjetas y el acceso a mensajes directos.")
            return
        await interaction.edit("La tarjeta enriquecida se creó y se envió por mensaje directo. No se publicó nada en un canal del servidor.")
        return

    await interaction.reply(
        "Elige una función: bienvenida, despedida, verificación, sugerencias, presentaciones, roles por reacción, contadores o tarjetas. "
        "Ejecuta /community-test sin indicar una función para revisar la configuración guardada.",
        private=True,
    )


async def open_community_dashboard(
    interaction: Any,
    server_id: str,
    *,
    parent_dashboard_token: str | None = None,
) -> None:
    """Open the existing community setup panel from the main dashboard or a command."""

    token = _new_setup_session(interaction, str(server_id))
    if parent_dashboard_token:
        _SETUP_SESSIONS[token]["parent_dashboard_token"] = str(parent_dashboard_token)
    await _show_dashboard(interaction, token, update=True)


def register_community_commands(bot: Bot) -> None:
    """Register a compact setup dashboard, diagnostics and member-facing actions."""

    # ── One private setup dashboard ────────────────────────────────────────

    @bot.command("community-setup", "Abre el panel privado de configuración de comunidad")
    async def community_setup(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        token = _new_setup_session(interaction, server_id)
        await _show_dashboard(interaction, token, update=False)

    @bot.menu("bixie_community_section")
    async def select_community_section(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _setup_session(interaction, token)
        if not session:
            await interaction.reply("Este panel de configuración de comunidad venció o pertenece a otra persona. Ejecuta /community-setup otra vez.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0])
        if selected == "back_main":
            parent_token = str(session.get("parent_dashboard_token") or "")
            if not parent_token:
                await interaction.reply("No hay un panel general al que volver.", private=True)
                return
            from .dashboard import _show_home
            await _show_home(interaction, bot, parent_token, update=True)
            return
        if selected not in {item["value"] for item in _dashboard_choices()}:
            await interaction.reply("Selecciona una sección del menú de configuración de comunidad.", private=True)
            return
        session["section"] = selected
        await _show_section(interaction, token, session)

    @bot.menu("bixie_community_navigation")
    async def community_navigation(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        session = _setup_session(interaction, token)
        if not token or not session:
            await interaction.reply("Este panel de configuración de comunidad venció o pertenece a otra persona. Ejecuta /community-setup otra vez.", private=True)
            return
        section = str(session.get("section") or "")
        server_id = str(session["server_id"])

        if action == "back":
            await _show_dashboard(interaction, token)
            return
        if action == "back_main":
            parent_token = str(session.get("parent_dashboard_token") or "")
            if not parent_token:
                await interaction.reply("No hay un panel general al que volver.", private=True)
                return
            from .dashboard import _show_home
            await _show_home(interaction, bot, parent_token, update=True)
            return
        if action == "configure":
            await _start_channel_picker(interaction, bot, section)
            return
        if action in {"enable", "disable"} and section in {"anonymous", "confessions"}:
            current = _server_config(server_id).get(section, {})
            current = current if isinstance(current, Mapping) else {}
            if action == "enable":
                channel_id = _valid_channel(bot, server_id, {"id": current.get("channel_id")})
                channel_record = None
                if channel_id:
                    server_record = _cached_server(bot, server_id)
                    channels = server_record.get("channels", []) if isinstance(server_record, Mapping) else []
                    channel_record = next(
                        (item for item in channels if isinstance(item, Mapping) and str(item.get("id")) == channel_id),
                        None,
                    ) if isinstance(channels, list) else None
                if not isinstance(channel_record, Mapping) or str(channel_record.get("kind") or "text").casefold() not in {"text", "announcement"}:
                    await interaction.reply("Selecciona un canal de texto válido antes de activar esta función.", private=True)
                    return
            _change_server(server_id, lambda config: config.setdefault(section, {}).update({"enabled": action == "enable"}))
            session["section"] = section
            await _show_section(interaction, token, session)
            return
        if action == "disable":
            keys = {
                "welcome": "welcome",
                "farewell": "farewell",
                "suggestions": "suggestion_channel_id",
                "introductions": "introduction_channel_id",
            }
            key = keys.get(section)
            if key:
                _change_server(server_id, lambda config: config.pop(key, None))
            await interaction.update(
                cards=_community_card("Configuración de comunidad", f"{section.title()} has been disabled for this server."),
                menus=_community_navigation_menu(token, [("back", "Volver a la configuración de comunidad")]),
                buttons=[],
            )
            return
        if action == "verification_new":
            await _start_channel_picker(interaction, bot, "verification")
            return
        if action == "verification_disable_all":
            def clear_verification(config):
                config["verification_panels"] = []
                config.pop("verification", None)
            _change_server(server_id, clear_verification)
            await interaction.update(
                cards=_community_card("Verificación CAPTCHA disabled", "All active verification panels have been disabled. Their old messages no longer grant roles."),
                menus=_community_navigation_menu(token, [("back", "Volver a la configuración de comunidad")]),
                buttons=[],
            )
            return
        if action == "activity_event":
            draft_token = _new_draft(interaction, "event")
            draft = _DRAFTS[draft_token]
            await _run_setup_chat(interaction, bot, draft_token, draft)
            return
        if action == "activity_poll":
            await _start_channel_picker(interaction, bot, "poll")
            return
        if action == "activity_announce":
            await _start_channel_picker(interaction, bot, "announce")
            return
        await interaction.reply("Esa acción de configuración de comunidad no está disponible.", private=True)

    @bot.menu("bixie_community_channel")
    async def select_community_channel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("Este paso de configuración venció o pertenece a otra persona. Ejecuta /community-setup otra vez.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0])
        channel_id = _valid_channel(bot, str(draft["server_id"]), {"id": selected})
        if not channel_id:
            await interaction.reply("Selecciona un canal de texto de este servidor Matator.", private=True)
            return
        draft["channel_id"] = channel_id
        kind = str(draft["kind"])
        if kind == "verification":
            await _start_role_picker(interaction, bot, token, draft)
        elif kind in {"welcome", "farewell", "poll", "announce"}:
            await _run_setup_chat(interaction, bot, token, draft)
        elif kind == "suggestions":
            _change_server(str(draft["server_id"]), lambda config: config.update({"suggestion_channel_id": channel_id}))
            _DRAFTS.pop(token, None)
            await interaction.update(
                cards=_community_card("Sugerencias configured", "Members can now use /suggest. Submissions are collected privately and published in this channel."),
                buttons=[],
                menus=[],
            )
        elif kind in {"anonymous", "confessions"}:
            server_record = _cached_server(bot, str(draft["server_id"]))
            channels = server_record.get("channels", []) if isinstance(server_record, Mapping) else []
            selected_channel = next(
                (item for item in channels if isinstance(item, Mapping) and str(item.get("id")) == channel_id),
                None,
            ) if isinstance(channels, list) else None
            if not isinstance(selected_channel, Mapping) or str(selected_channel.get("kind") or "text").casefold() not in {"text", "announcement"}:
                await interaction.reply("Los mensajes anónimos solo se pueden publicar en canales de texto o anuncios.", private=True)
                return
            defaults = {"enabled": False, "channel_id": channel_id, "cooldown_seconds": 30 if kind == "anonymous" else 120}
            def save_anonymous_channel(config):
                existing = config.get(kind)
                existing = dict(existing) if isinstance(existing, Mapping) else {}
                existing.update(defaults)
                existing["channel_id"] = channel_id
                config[kind] = existing
            _change_server(str(draft["server_id"]), save_anonymous_channel)
            _DRAFTS.pop(token, None)
            label = "Mensajes anónimos" if kind == "anonymous" else "Confesiones anónimas"
            await interaction.update(
                cards=_community_card(label + " · Canal guardado", f"Canal seleccionado: <#{channel_id}>. Activa la función desde el panel para permitir envíos."),
                buttons=[],
                menus=[],
            )
        elif kind == "introductions":
            _change_server(str(draft["server_id"]), lambda config: config.update({"introduction_channel_id": channel_id}))
            _DRAFTS.pop(token, None)
            await interaction.update(
                cards=_community_card("Presentaciones configured", "Members can now use /introduce. Their form responses will be published in this channel."),
                buttons=[],
                menus=[],
            )
        else:
            await interaction.reply("No se reconoce este paso de configuración.", private=True)

    @bot.menu("bixie_community_role")
    async def select_community_role(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "verification":
            await interaction.reply("Este paso de configuración de verificación venció. Vuelve a abrir la configuración de comunidad.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0])
        info = _valid_automation_role(bot, str(draft["server_id"]), {"id": selected})
        if not info:
            await interaction.reply("Selecciona un rol sin permisos privilegiados de este servidor Matator.", private=True)
            return
        draft["role_id"], draft["role_name"] = info
        await _start_method_picker(interaction, token)

    @bot.menu("bixie_community_method")
    async def select_captcha_method(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "verification":
            await interaction.reply("Este paso de configuración CAPTCHA venció. Vuelve a abrir la configuración de comunidad.", private=True)
            return
        method = _normalise_captcha_method((getattr(interaction, "values", []) or [""])[0])
        if not method:
            await interaction.reply("Selecciona uno de los métodos CAPTCHA disponibles.", private=True)
            return
        draft["method"] = method
        await _run_setup_chat(interaction, bot, token, draft)

    @bot.menu("bixie_community_panel_manage")
    async def manage_verification_panel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _setup_session(interaction, token)
        if not session or session.get("section") != "verification":
            await interaction.reply("Este panel de configuración de comunidad venció. Ejecuta /community-setup otra vez.", private=True)
            return
        panel_id = str((getattr(interaction, "values", []) or [""])[0])
        panel = _panel_by_id(_server_config(str(session["server_id"])), panel_id)
        if not panel:
            await interaction.reply("Ese panel de verificación ya no está activo.", private=True)
            return
        session["selected_panel_id"] = panel_id
        await interaction.update(
            cards=_community_card(
                f"Panel CAPTCHA · {panel.get('name') or 'Sin nombre'}",
                f"Canal: {panel.get('channel_id')}\nRol de verificación: {panel.get('role_name')}\nMétodo: {panel.get('method')}\n"
                f"Expiración: {panel.get('expires_seconds')} segundos\nIntentos: {panel.get('max_attempts')}",
            ),
            menus=[{
                "id": f"bixie_community_panel_action:{token}:{panel_id}",
                "hint": "Selecciona una acción para este panel",
                "choices": [{"value": "disable", "label": "Desactivar este panel"}],
            }, *_community_navigation_menu(token, [("back", "Volver a la configuración")])],
            buttons=[],
        )

    @bot.menu("bixie_community_panel_action")
    async def disable_verification_panel(interaction):
        raw = str(getattr(interaction, "argument", "") or "")
        token, separator, panel_id = raw.partition(":")
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        session = _setup_session(interaction, token)
        if action != "disable" or not separator or not session or session.get("section") != "verification":
            await interaction.reply("Este panel de configuración de comunidad venció. Ejecuta /community-setup otra vez.", private=True)
            return
        server_id = str(session["server_id"])
        removed = {"value": False}
        def remove_panel(config):
            panels = _verification_panels(config)
            updated = [item for item in panels if str(item.get("id")) != panel_id]
            removed["value"] = len(updated) != len(panels)
            config["verification_panels"] = updated
            config.pop("verification", None)
        _change_server(server_id, remove_panel)
        await interaction.update(
            cards=_community_card(
                "Panel de verificación desactivado" if removed["value"] else "El panel ya estaba inactivo",
                "El mensaje del panel anterior ya no iniciará desafíos CAPTCHA ni asignará roles.",
            ),
            menus=_community_navigation_menu(token, [("back", "Volver a la configuración de comunidad")]),
            buttons=[],
        )

    @bot.command(
        "verification",
        "Configura y administra los paneles CAPTCHA de verificación",
        options=[
            {"name": "action", "about": "setup, status, panel o disable", "kind": "text", "required": True,
             "choices": ["setup", "status", "panel", "disable"]},
            {"name": "panel_id", "about": "ID del panel mostrado por status; opcional para desactivar todos", "kind": "text"},
        ],
    )
    async def verification(interaction, action, panel_id=None):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        action_value = str(action or "").strip().casefold()
        config = _server_config(server_id)
        panels = _verification_panels(config)
        selected_id = str(panel_id or "").strip()

        if action_value == "status":
            if not panels:
                await interaction.reply("No hay paneles CAPTCHA activos en este servidor. Usa /verification action:setup para configurar uno.", private=True)
                return
            lines = [
                f"• **{str(item.get('name') or 'Panel CAPTCHA')}** · ID `{item.get('id')}` · canal `{item.get('channel_id')}` · rol {item.get('role_name') or 'sin rol'} · método {item.get('method') or 'no disponible'}"
                for item in panels[:20]
            ]
            await interaction.reply("**Paneles CAPTCHA activos**\\n" + "\\n".join(lines), private=True)
            return

        if action_value == "disable":
            if selected_id and selected_id.casefold() != "all":
                if not _panel_by_id(config, selected_id):
                    await interaction.reply("No encontré ese panel CAPTCHA. Ejecuta /verification action:status para consultar sus IDs.", private=True)
                    return
                def remove_one(current):
                    current["verification_panels"] = [
                        item for item in _verification_panels(current)
                        if str(item.get("id")) != selected_id
                    ]
                    current.pop("verification", None)
                _change_server(server_id, remove_one)
                await interaction.reply(f"Se desactivó el panel CAPTCHA `{selected_id}`. Su mensaje ya no inicia desafíos ni asigna roles.", private=True)
                return
            def clear_all(current):
                current["verification_panels"] = []
                current.pop("verification", None)
            _change_server(server_id, clear_all)
            await interaction.reply("Se desactivaron todos los paneles CAPTCHA de este servidor. Los mensajes anteriores ya no conceden roles.", private=True)
            return

        if action_value not in {"setup", "panel"}:
            await interaction.reply("Selecciona setup, status, panel o disable.", private=True)
            return

        token = _new_setup_session(interaction, server_id)
        session = _SETUP_SESSIONS[token]
        session["section"] = "verification"
        if action_value == "panel" and selected_id:
            selected = _panel_by_id(config, selected_id)
            if not selected:
                await interaction.reply("No encontré ese panel CAPTCHA. Ejecuta /verification action:status para consultar sus IDs.", private=True)
                return
            menus = [{
                "id": f"bixie_community_panel_action:{token}:{selected_id}",
                "hint": "Selecciona una acción para este panel",
                "choices": [{"value": "disable", "label": "Desactivar este panel"}],
            }, *_community_navigation_menu(token, [("back", "Volver a la configuración de verificación")])]
            await interaction.reply(
                cards=_community_card(
                    f"Panel CAPTCHA · {selected.get('name') or 'Sin nombre'}",
                    f"Canal: {selected.get('channel_id')}\\nRol de verificación: {selected.get('role_name')}\\nMétodo: {selected.get('method')}\\n"
                    f"Expiración: {selected.get('expires_seconds')} segundos\\nIntentos: {selected.get('max_attempts')}\\nID: `{selected_id}`",
                ),
                menus=menus,
                private=True,
            )
            return

        summary = "\\n".join(
            f"• {item.get('name') or 'Panel CAPTCHA'} · ID `{item.get('id')}` · {item.get('role_name') or 'sin rol'}"
            for item in panels
        ) or "Todavía no hay paneles CAPTCHA configurados."
        menus = _community_navigation_menu(token, [
            ("verification_new", "Crear panel CAPTCHA"),
            ("verification_disable_all", "Desactivar todos los paneles"),
            ("back", "Volver a la configuración de comunidad"),
        ])
        if panels:
            menus.append({
                "id": f"bixie_community_panel_manage:{token}",
                "hint": "Selecciona un panel CAPTCHA para administrar",
                "choices": [
                    {"value": str(item.get("id")), "label": str(item.get("name") or "Panel CAPTCHA")[:80]}
                    for item in panels[:25]
                ],
            })
        await interaction.reply(
            cards=_community_card(
                "Bixie · Verificación CAPTCHA",
                "Configura el canal, el rol seguro, el método CAPTCHA, el tiempo de expiración y el límite de intentos.\\n\\n" + summary,
            ),
            menus=menus,
            private=True,
        )

    # ── Prueba comunitaria: real per-feature tests plus optional diagnostics ───

    @bot.command(
        "community-test",
        "Prueba una función comunitaria configurada o revisa todos los ajustes",
        options=[{
            "name": "feature",
            "about": "Función que quieres probar; déjalo vacío para ejecutar el diagnóstico completo",
            "kind": "text",
            "required": False,
            "choices": ["welcome", "goodbye", "verification", "suggestions", "introductions", "reaction-roles", "counters", "embed"],
        }],
    )
    async def community_test(interaction, feature=None):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        feature_raw = str(feature or "").strip().casefold()
        feature = {
            "bienvenida": "welcome",
            "despedida": "farewell",
            "goodbye": "farewell",
            "verificación": "verification",
            "verificacion": "verification",
            "sugerencias": "suggestions",
            "presentaciones": "introductions",
            "roles-por-reacción": "reaction-roles",
            "roles-por-reaccion": "reaction-roles",
            "contadores": "counters",
            "tarjetas": "embed",
        }.get(feature_raw, feature_raw)
        if feature:
            await _test_community_feature(interaction, bot, server_id, feature)
            return

        await interaction.wait(content="Comprobando las funciones comunitarias de Bixie y los recursos guardados…", private=True)
        try:
            from .embeds import build_embed_card
            from .role_setup import (
                _COUNTERS as ROLE_COUNTERS,
                _available_roles as available_reaction_roles,
                _counter_value as get_counter_value,
                _read_state as read_role_setup_state,
            )

            config = _server_config(server_id)
            server = _cached_server(bot, server_id)
            checks: list[tuple[str, str, str]] = []

            def add_check(label: str, passed: bool | None, details: str) -> None:
                status = "SKIP" if passed is None else "PASS" if passed else "FAIL"
                checks.append((label, status, details))

            if isinstance(server, Mapping):
                add_check("Caché del servidor Matator", True, "El servidor actual está presente en la caché de Gateway.")
            else:
                add_check("Caché del servidor Matator", False, "El servidor actual no está en la caché de Gateway.")

            async def check_published_message(label: str, channel_id: str, message_id: str) -> None:
                if not channel_id or not message_id:
                    add_check(label, False, "Falta el canal o el ID del mensaje guardado.")
                    return
                try:
                    messages = await bot.messages.list(channel_id, around=message_id)
                    found = any(_message_id(item) == message_id for item in (messages or []))
                    add_check(
                        label,
                        found,
                        "Se puede obtener el mensaje guardado desde Matator." if found
                        else "Matator no devolvió el mensaje guardado. Es posible que se haya eliminado o que el bot no pueda verlo.",
                    )
                except ApiError as error:
                    add_check(label, False, f"Matator rechazó la solicitud de lectura (HTTP {error.status}). Revisa el acceso al canal.")
                except Exception:
                    log.exception("Prueba comunitaria could not read message %s in channel %s.", message_id, channel_id)
                    add_check(label, False, "El bot no pudo leer el mensaje guardado de Matator.")

            for key, label in (("welcome", "Mensajes de bienvenida"), ("farewell", "Mensajes de despedida")):
                value = config.get(key)
                if isinstance(value, Mapping):
                    valid = _valid_channel(bot, server_id, value.get("channel_id"))
                    add_check(
                        label,
                        bool(valid),
                        "El canal de texto configurado existe." if valid else "El canal de texto configurado no existe o no es compatible.",
                    )
                else:
                    add_check(label, None, "Sin configurar.")

            for key, label in (("suggestion_channel_id", "Sugerencias"), ("introduction_channel_id", "Presentaciones")):
                value = config.get(key)
                if value:
                    valid = _valid_channel(bot, server_id, value)
                    add_check(
                        label,
                        bool(valid),
                        "El canal de texto configurado existe." if valid else "El canal de texto configurado no existe o no es compatible.",
                    )
                else:
                    add_check(label, None, "Sin configurar.")

            verification_panels = _verification_panels(config)
            if not verification_panels:
                add_check("Verificación CAPTCHA", None, "No hay paneles de verificación activos configurados.")
            else:
                for index, panel in enumerate(verification_panels[:20], start=1):
                    valid_channel = _valid_channel(bot, server_id, panel.get("channel_id"))
                    valid_role = _valid_automation_role(bot, server_id, panel.get("role_id"))
                    method = _normalise_captcha_method(panel.get("method"))
                    try:
                        expires_value = int(panel.get("expires_seconds") or 0)
                        attempts_value = int(panel.get("max_attempts") or 0)
                    except (TypeError, ValueError):
                        expires_value = attempts_value = 0
                    valid_limits = 60 <= expires_value <= 1800 and 1 <= attempts_value <= 10
                    valid_record = bool(valid_channel and valid_role and method and valid_limits and panel.get("message_id"))
                    add_check(
                        f"Panel CAPTCHA {index}: {panel.get('name') or 'Sin nombre'}",
                        valid_record,
                        f"Canal: {'correcto' if valid_channel else 'no disponible'}; rol de recompensa: {'seguro' if valid_role else 'no disponible o privilegiado'}; "
                        f"método: {method or 'no válido'}; límites: {'correctos' if valid_limits else 'no válidos'}.",
                    )
                    if valid_channel and panel.get("message_id"):
                        await check_published_message(
                            f"Mensaje publicado del panel CAPTCHA {index}",
                            str(panel["channel_id"]),
                            str(panel["message_id"]),
                        )
                if len(verification_panels) > 20:
                    add_check("Lista de paneles CAPTCHA", False, "Se encontraron más de 20 registros activos; revisa los datos guardados.")

            suggestions = config.get("suggestions", [])
            if isinstance(suggestions, list) and suggestions:
                checked_suggestions = 0
                for item in reversed(suggestions):
                    if not isinstance(item, Mapping) or not item.get("message_id") or not item.get("channel_id"):
                        continue
                    checked_suggestions += 1
                    await check_published_message(
                        f"Tarjeta de sugerencia reciente {checked_suggestions}",
                        str(item["channel_id"]),
                        str(item["message_id"]),
                    )
                    if checked_suggestions >= 3:
                        break
            else:
                add_check("Tarjetas de sugerencias", None, "No hay tarjetas de sugerencias guardadas que se puedan revisar.")

            try:
                _read_state()
                add_check("Comunidad storage", True, "Se puede leer la configuración comunitaria de este servidor.")
            except Exception:
                log.exception("Prueba comunitaria could not read community state.")
                add_check("Comunidad storage", False, "No se pudo leer el archivo de estado de la comunidad.")

            # Check the actual role-reaction state and the corresponding Gateway handlers.
            try:
                role_state = read_role_setup_state()
                reaction_panels = [
                    item for item in role_state.get("reaction_panels", [])
                    if isinstance(item, Mapping) and str(item.get("server_id")) == server_id
                ]
                reaction_handlers = (
                    bool(bot._events.get("REACTION_ADD"))
                    and bool(bot._events.get("REACTION_REMOVE"))
                    and ("command", "role-setup") in bot._handlers
                )
                add_check(
                    "Sistema de roles por reacción",
                    reaction_handlers,
                    "El comando de configuración de roles y los dos controladores de reacciones de Gateway están registrados."
                    if reaction_handlers else "Falta el comando de configuración de roles o algún controlador de reacciones de Gateway.",
                )
                available_roles = {item["id"] for item in available_reaction_roles(bot, server_id)}
                if not reaction_panels:
                    add_check("Paneles de roles por reacción", None, "No hay paneles de roles por reacción configurados en este servidor.")
                else:
                    for index, panel in enumerate(reaction_panels[:10], start=1):
                        channel_id = str(panel.get("channel_id") or "")
                        message_id = str(panel.get("message_id") or "")
                        channel_ok = bool(_valid_channel(bot, server_id, channel_id))
                        entries = panel.get("roles", [])
                        safe = isinstance(entries, list) and bool(entries) and all(
                            isinstance(entry, Mapping) and str(entry.get("role_id") or "") in available_roles
                            for entry in entries
                        )
                        add_check(
                            f"Reaction-role panel {index}",
                            bool(channel_ok and safe and message_id),
                            f"Canal: {'correcto' if channel_ok else 'no disponible'}; roles asociados: "
                            f"{'presentes y sin permisos privilegiados' if safe else 'ausentes, vacíos o privilegiados'}; "
                            f"ID del mensaje: {'guardado' if message_id else 'no disponible'}.",
                        )
                        if channel_ok and message_id:
                            await check_published_message(
                                f"Mensaje publicado del panel de roles por reacción {index}",
                                channel_id,
                                message_id,
                            )
                    if len(reaction_panels) > 10:
                        add_check("Revisión de paneles de roles por reacción", None, "Solo se comprobaron los primeros 10 paneles para limitar el diagnóstico.")
            except Exception:
                log.exception("Prueba comunitaria could not inspect reaction-role state.")
                add_check("Estado de los roles por reacción", False, "No se pudo leer la configuración de roles por reacción.")

            # Counters are checked against live Gateway counts and channel names.
            try:
                role_state = read_role_setup_state()
                counters = [
                    item for item in role_state.get("counters", [])
                    if isinstance(item, Mapping) and str(item.get("server_id")) == server_id
                ]
                counter_handlers = (
                    ("command", "counter-setup") in bot._handlers
                    and ("command", "counter-remove") in bot._handlers
                    and bool(bot._events.get("READY"))
                    and bool(bot._events.get("SERVER_UPDATE"))
                )
                add_check(
                    "Sistema de contadores",
                    counter_handlers,
                    "Los comandos de configuración y eliminación de contadores y sus eventos de actualización están registrados."
                    if counter_handlers else "Faltan comandos de contadores o eventos de actualización.",
                )
                if not counters:
                    add_check("Live counters", None, "No hay contadores configurados en este servidor.")
                else:
                    channels_by_id = {
                        str(item.get("id")): item
                        for item in (server.get("channels", []) if isinstance(server, Mapping) else [])
                        if isinstance(item, Mapping) and item.get("id")
                    }
                    for index, counter in enumerate(counters[:10], start=1):
                        channel_id = str(counter.get("channel_id") or "")
                        kind = str(counter.get("kind") or "")
                        channel = channels_by_id.get(channel_id)
                        value = get_counter_value(bot, server_id, kind)
                        valid_kind = kind in ROLE_COUNTERS
                        expected = (
                            f"{ROLE_COUNTERS[kind][0]} {ROLE_COUNTERS[kind][1]}: {value}"[:100]
                            if valid_kind and value is not None else ""
                        )
                        current_name = str(channel.get("name") or "") if channel else ""
                        channel_exists = channel is not None
                        current = bool(channel_exists and valid_kind and value is not None and current_name == expected)
                        add_check(
                            f"Counter {index}: {kind or 'unknown'}",
                            current if channel_exists else False,
                            f"Canal: {'correcto' if channel_exists else 'no disponible'}; cantidad: "
                            f"{str(value) if value is not None else 'no disponible'}; "
                            f"name: {'actualizado' if current else 'desactualizado o no válido'}.",
                        )
                    if len(counters) > 10:
                        add_check("Revisión de contadores", None, "Solo se comprobaron los primeros 10 contadores para limitar el diagnóstico.")
            except Exception:
                log.exception("Prueba comunitaria could not inspect counter state.")
                add_check("Estado de los contadores", False, "No se pudo leer la configuración guardada de contadores.")

            # Validate the embed-card builder locally; do not publish a test card.
            try:
                card = build_embed_card({"title": "Diagnóstico de Bixie", "description": "Validación local de la tarjeta."})
                embed_ok = ("command", "embed") in bot._handlers and bool(card.get("title") and card.get("text"))
                add_check(
                    "Creador de tarjetas enriquecidas",
                    embed_ok,
                    "El comando /embed está registrado y los datos de la tarjeta de Matator superan la validación local."
                    if embed_ok else "El comando /embed o el creador de tarjetas no está disponible.",
                )
            except Exception:
                log.exception("Prueba comunitaria could not validate the embed builder.")
                add_check("Creador de tarjetas enriquecidas", False, "Falló la validación local de los datos de la tarjeta.")

            configured = [status for _, status, _ in checks if status in {"PASS", "FAIL", "WARN"}]
            passed_count = sum(1 for status in configured if status == "PASS")
            failed_count = sum(1 for status in configured if status == "FAIL")
            warning_count = sum(1 for status in configured if status == "WARN")
            skipped_count = sum(1 for _, status, _ in checks if status == "SKIP")
            summary = (
                f"Correctos: {passed_count} · Errores: {failed_count} · "
                f"Avisos: {warning_count} · Sin configurar: {skipped_count}"
            )
            diagnostic_lines = [
                f"{ {'SKIP': 'SIN CONFIGURAR', 'PASS': 'CORRECTO', 'FAIL': 'ERROR', 'WARN': 'AVISO'}.get(status, status) } · {label}: {detail}"
                for label, status, detail in checks
            ]
            fields = []
            for start in range(0, len(diagnostic_lines), 8):
                fields.append({
                    "name": f"Diagnósticos {start + 1}–{min(start + 8, len(diagnostic_lines))}",
                    "value": "\n".join(diagnostic_lines[start:start + 8])[:1000],
                })
            if len(fields) > 10:
                fields = fields[:9] + [{
                    "name": "Diagnósticos adicionales",
                    "value": f"Se omitieron {len(diagnostic_lines) - 72} resultados adicionales. Revisa cada módulo para más detalles.",
                }]
            await interaction.edit(
                cards=[{
                    "title": "Bixie · Prueba comunitaria",
                    "text": summary + "\n\nLas comprobaciones consultan los mensajes de panel guardados en Matator. Esta prueba es de solo lectura: no publica mensajes, asigna roles, cambia nombres de canales ni modifica permisos. No garantiza que Matator acepte futuros cambios de roles o envíos de mensajes.",
                    "color": "#16a34a" if not failed_count and not warning_count else "#d97706" if not failed_count else "#dc2626",
                    "fields": fields,
                }],
            )
        except Exception:
            log.exception("Prueba comunitaria failed.")
            await interaction.edit("La prueba comunitaria no pudo completarse. Revisa Gateway de Matator, el acceso a la API y los registros de configuración.")
    # ── Bienvenida and farewell Gateway events ────────────────────────────────

    @bot.on("MEMBER_JOIN")
    async def send_welcome(event):
        if not isinstance(event, Mapping):
            return
        server_id = str(event.get("server_id") or "")
        member = event.get("member")
        user = member.get("user") if isinstance(member, Mapping) else None
        user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
        if not server_id or not user_id:
            return
        welcome = _server_config(server_id).get("welcome")
        if not isinstance(welcome, Mapping):
            return
        channel_id = str(welcome.get("channel_id") or "")
        template = str(welcome.get("message") or "")
        if not channel_id or not template:
            return
        try:
            await bot.messages.send(
                channel_id,
                _render_template(template, user=_member_name(member), user_id=user_id, server=_server_name(bot, server_id)),
            )
        except ApiError as error:
            log.warning("Matador rejected a welcome message (HTTP %s).", error.status)
        except Exception:
            log.exception("Could not send a welcome message.")

    @bot.on("MEMBER_LEAVE")
    async def send_farewell(event):
        if not isinstance(event, Mapping):
            return
        server_id = str(event.get("server_id") or "")
        user_id = str(event.get("user_id") or "")
        if not server_id or not user_id:
            return
        farewell = _server_config(server_id).get("farewell")
        if not isinstance(farewell, Mapping):
            return
        channel_id = str(farewell.get("channel_id") or "")
        template = str(farewell.get("message") or "")
        if not channel_id or not template:
            return
        try:
            await bot.messages.send(
                channel_id,
                _render_template(template, user=user_id, user_id=user_id, server=_server_name(bot, server_id)),
            )
        except ApiError as error:
            log.warning("Matador rejected a farewell message (HTTP %s).", error.status)
        except Exception:
            log.exception("Could not send a farewell message.")

    # ── Multi-panel Verificación CAPTCHA (native Matator implementation) ──

    @bot.menu("bixie_community_verify")
    async def start_member_verification(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        message = _message_object(interaction)
        message_id = str(message.get("id") or "")
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        if action != "start":
            await interaction.reply("Selecciona Verificar en el menú para iniciar el desafío.", private=True)
            return
        if not server_id or not user_id or not message_id:
            await interaction.reply("No se pudo identificar este panel de verificación.", private=True)
            return
        config = _server_config(server_id)
        panel = _panel_by_message(config, message_id)
        if not panel or str(panel.get("channel_id")) != channel_id:
            await interaction.reply("Este panel de verificación ya no está activo.", private=True)
            return
        role_info = _valid_automation_role(bot, server_id, str(panel.get("role_id") or ""))
        if not role_info:
            await interaction.reply("Falta el rol de verificación o no es seguro asignarlo. Contacta con un moderador.", private=True)
            return
        if _member_has_role(bot, server_id, user_id, role_info[0]):
            await interaction.reply("Ya completaste esta verificación.", private=True)
            return
        panel_id = str(panel.get("id") or "")
        key = _captcha_key(server_id, user_id, panel_id)
        active_nonce = _ACTIVE_CAPTCHA_KEYS.get(key)
        active = _ACTIVE_CAPTCHAS.get(active_nonce or "")
        if active and time.monotonic() < float(active.get("expires_at", 0)):
            await interaction.reply("Ya tienes un desafío CAPTCHA abierto. Complétalo antes de iniciar otro.", private=True)
            return
        if active_nonce:
            if active:
                _VERIFY_COOLDOWNS[key] = time.monotonic() + 15
            _clear_captcha(active_nonce)
        cooldown = _VERIFY_COOLDOWNS.get(key, 0) - time.monotonic()
        if cooldown > 0:
            await interaction.reply(f"Espera {int(cooldown) + 1} segundos antes de iniciar otro desafío.", private=True)
            return

        method = _normalise_captcha_method(panel.get("method"))
        if method in {"code", "math"}:
            for other_nonce, other in list(_ACTIVE_CAPTCHAS.items()):
                if other.get("method") not in {"code", "math"} or other.get("user_id") != user_id:
                    continue
                if time.monotonic() < float(other.get("expires_at", 0)):
                    await interaction.reply(
                        "Ya tienes un CAPTCHA privado abierto en tus mensajes directos. Complétalo o deja que expire antes de iniciar otro.",
                        private=True,
                    )
                    return
                _VERIFY_COOLDOWNS[other["key"]] = time.monotonic() + 15
                _clear_captcha(other_nonce)
        expires_seconds = max(60, min(1800, int(panel.get("expires_seconds") or 300)))
        max_attempts = max(1, min(10, int(panel.get("max_attempts") or 5)))
        nonce = secrets.token_hex(8)
        challenge: dict[str, Any] = {
            "nonce": nonce,
            "server_id": server_id,
            "user_id": user_id,
            "panel_id": panel_id,
            "role_id": role_info[0],
            "method": method,
            "attempts_left": max_attempts,
            "expires_at": time.monotonic() + expires_seconds,
            "key": key,
            "panel": dict(panel),
        }
        if method == "buttons":
            challenge.update(_make_button_challenge())
            challenge["progress"] = 0
            challenge["ready_at"] = time.monotonic() + _BUTTON_WORD_DISPLAY_SECONDS
            _ACTIVE_CAPTCHAS[nonce] = challenge
            _ACTIVE_CAPTCHA_KEYS[key] = nonce
            await interaction.reply(
                f"Memoriza esta palabra: **{challenge['word']}**. Desaparecerá en unos instantes; reconstruye la secuencia en el orden correcto usando el menú.",
                menus=_captcha_menu(nonce, challenge["choices"]),
                buttons=[],
                private=True,
            )
            _schedule_button_word_hide(interaction, nonce)
            return

        if method not in {"code", "math"}:
            await interaction.reply("Este método CAPTCHA no está disponible. Contacta con un moderador.", private=True)
            return
        if method == "code":
            answer = f"{secrets.randbelow(900000) + 100000:06d}"
            prompt = "Tu código de verificación de Bixie es: " + answer + "\nEscribe los seis dígitos en este mensaje directo. Caduca en " + str(expires_seconds) + " segundos."
        else:
            left = secrets.randbelow(9) + 2
            right = secrets.randbelow(9) + 2
            answer = str(left + right)
            prompt = f"Completa esta verificación de Bixie: {left} + {right} = ?\nResponde con el resultado en este mensaje directo. Caduca en {expires_seconds} segundos."
        challenge["answer"] = answer
        await interaction.wait(content="Abriendo un mensaje privado de verificación…", private=True)
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matador did not return a direct-message channel.")
            challenge["dm_channel_id"] = dm_id
            _ACTIVE_CAPTCHAS[nonce] = challenge
            _ACTIVE_CAPTCHA_KEYS[key] = nonce
            await bot.messages.send(dm_id, prompt)
        except Exception:
            _clear_captcha(nonce)
            log.exception("Could not open or send a private CAPTCHA message.")
            await interaction.edit("No pude enviarte un mensaje directo. Revisa la configuración de mensajes directos de Matator e inténtalo de nuevo.")
            return
        await interaction.edit("Te envié el CAPTCHA por mensaje directo. Responde allí antes de que caduque.")

    @bot.menu("bixie_community_captcha_choice")
    async def answer_button_captcha(interaction):
        nonce = str(getattr(interaction, "argument", "") or "")
        choice_raw = str((getattr(interaction, "values", []) or [""])[0])
        challenge = _ACTIVE_CAPTCHAS.get(nonce)
        user_id = _interaction_user_id(interaction)
        server_id = _interaction_server_id(interaction)
        if not nonce or not challenge or challenge.get("method") != "buttons":
            await interaction.reply("Este desafío CAPTCHA ya no está disponible. Inicia otro desde el panel de verificación.", private=True)
            return
        if challenge.get("user_id") != user_id or challenge.get("server_id") != server_id:
            await interaction.reply("Este CAPTCHA pertenece a otro miembro o servidor.", private=True)
            return
        try:
            index = int(choice_raw)
        except ValueError:
            await interaction.reply("La opción seleccionada del menú CAPTCHA no es válida.", private=True)
            return
        choices = challenge.get("choices", [])
        sequence = challenge.get("sequence", [])
        if not isinstance(choices, list) or not isinstance(sequence, list) or not choice_raw.isdigit() or not 0 <= index < len(choices):
            await interaction.reply("La opción CAPTCHA no es válida.", private=True)
            return
        if time.monotonic() >= float(challenge.get("expires_at", 0)):
            _clear_captcha(nonce)
            await interaction.update("Este CAPTCHA caducó. Inicia un nuevo desafío desde el panel de verificación.", buttons=[])
            return
        if time.monotonic() < float(challenge.get("ready_at", 0)):
            await interaction.reply("Espera a que desaparezca la palabra antes de responder.", private=True)
            return
        progress = int(challenge.get("progress", 0))
        if progress >= len(sequence):
            await interaction.reply("Este CAPTCHA ya se completó.", private=True)
            return
        if choices[index] != sequence[progress]:
            challenge["attempts_left"] = max(0, int(challenge.get("attempts_left", 0)) - 1)
            challenge["progress"] = 0
            if challenge["attempts_left"] <= 0:
                _VERIFY_COOLDOWNS[challenge["key"]] = time.monotonic() + 60
                _clear_captcha(nonce)
                await interaction.update("Se agotaron los intentos del CAPTCHA. Podrás intentarlo de nuevo en 60 segundos.", buttons=[])
                return
            challenge["ready_at"] = time.monotonic() + _BUTTON_WORD_DISPLAY_SECONDS
            await interaction.update(
                f"La secuencia no es correcta. Intentos restantes: {challenge['attempts_left']}. "
                f"Memoriza la palabra otra vez: **{challenge['word']}**",
                menus=_captcha_menu(nonce, choices),
                buttons=[],
            )
            _schedule_button_word_hide(interaction, nonce)
            return
        challenge["progress"] = progress + 1
        if challenge["progress"] < len(sequence):
            await interaction.update(
                f"Letras correctas: {challenge['progress']}/{len(sequence)}. Selecciona la siguiente letra.",
                menus=_captcha_menu(nonce, choices),
                buttons=[],
            )
            return

        if challenge.get("test_only"):
            _clear_captcha(nonce)
            await interaction.update(
                "La prueba CAPTCHA se superó correctamente. El flujo funciona; no se asignó ni modificó ningún rol.",
                buttons=[],
            )
            return
        await interaction.wait(
            content="CAPTCHA correcto. Asignando el rol de verificación…",
            update=True,
        )
        ok, result = await _assign_verification_role(
            bot,
            challenge["panel"],
            str(challenge["server_id"]),
            str(challenge["user_id"]),
        )
        _clear_captcha(nonce)
        if not ok:
            await interaction.edit(result, buttons=[], menus=[])
            return
        await interaction.edit(
            f"Verificación completada. Recibiste **{result}**.",
            buttons=[],
            menus=[],
        )

    @bot.on("MESSAGE_CREATE")
    async def process_private_captcha_answer(event):
        if not isinstance(event, Mapping):
            return
        author = event.get("author")
        if not isinstance(author, Mapping):
            return
        user_id = str(author.get("id") or "")
        channel_id = str(event.get("channel_id") or "")
        content = str(event.get("content") or "").strip()
        if not user_id or not channel_id or not content:
            return
        bot_user = getattr(getattr(bot, "cache", None), "me", None)
        if isinstance(bot_user, Mapping) and str(bot_user.get("id") or "") == user_id:
            return
        challenge = next(
            (
                item for item in _ACTIVE_CAPTCHAS.values()
                if item.get("method") in {"code", "math"}
                and item.get("user_id") == user_id
                and item.get("dm_channel_id") == channel_id
            ),
            None,
        )
        if not challenge:
            return
        nonce = str(challenge.get("nonce") or "")
        if time.monotonic() >= float(challenge.get("expires_at", 0)):
            key = challenge["key"]
            _VERIFY_COOLDOWNS[key] = time.monotonic() + 15
            _clear_captcha(nonce)
            await bot.messages.send(channel_id, "Ese CAPTCHA caducó. Inicia un nuevo desafío desde el panel de verificación del servidor.")
            return
        answer = "".join(content.split())
        if secrets.compare_digest(answer, str(challenge.get("answer") or "")):
            if challenge.get("test_only"):
                _clear_captcha(nonce)
                await bot.messages.send(
                    channel_id,
                    "La prueba CAPTCHA se superó correctamente. El flujo privado funciona; no se asignó ni modificó ningún rol.",
                )
                return
            ok, result = await _assign_verification_role(
                bot,
                challenge["panel"],
                str(challenge["server_id"]),
                user_id,
            )
            if ok:
                _clear_captcha(nonce)
                await bot.messages.send(channel_id, f"Verificación completada. Recibiste **{result}**.")
            else:
                _clear_captcha(nonce)
                await bot.messages.send(channel_id, result)
            return
        challenge["attempts_left"] = max(0, int(challenge.get("attempts_left", 0)) - 1)
        remaining = challenge["attempts_left"]
        if remaining <= 0:
            _VERIFY_COOLDOWNS[challenge["key"]] = time.monotonic() + 60
            _clear_captcha(nonce)
            await bot.messages.send(channel_id, "Se agotaron los intentos del CAPTCHA. Podrás iniciar un nuevo desafío en 60 segundos.")
        else:
            await bot.messages.send(channel_id, f"Esa respuesta no es correcta. Intentos restantes: {remaining}. Inténtalo de nuevo en este mensaje directo.")

    # ── Member-facing suggestions and introductions ────────────────────────

    async def _open_private_submission(interaction, intro: str, prompt: str, *, label: str) -> tuple[str, str, str] | None:
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        if not server_id or not user_id:
            await interaction.reply(f"Ejecuta /{label} dentro de un servidor Matator.", private=True)
            return None
        dm_id = ""
        await interaction.wait(
            content="Abriendo un mensaje privado para recibir tu envío…",
            private=True,
        )
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matator no devolvió un canal de mensajes directos.")
            await interaction.edit("Te envié un mensaje privado. Continúa la configuración allí.")
            async with chat_input_session(
                interaction,
                bot,
                intro,
                timeout=240,
                channel_id=dm_id,
                announce=False,
            ) as session:
                answer = await session.ask(prompt, max_length=1500)
                return server_id, answer, dm_id
        except ChatInputCancelled:
            if dm_id:
                await bot.messages.send(dm_id, f"Se canceló la configuración de {label}.")
        except ChatInputBusy as error:
            if dm_id:
                await bot.messages.send(dm_id, "Ya hay otra entrada de texto en curso. Termina la anterior e inténtalo de nuevo.")
            else:
                await interaction.edit("No se pudo continuar con el envío privado. Inténtalo de nuevo.")
        except ChatInputTimeout:
            if dm_id:
                await bot.messages.send(dm_id, f"La configuración de {label} venció porque no se recibió una respuesta.")
        except Exception:
            log.exception("Could not collect a private %s submission.", label)
            if dm_id:
                await bot.messages.send(dm_id, f"No pude terminar la configuración de {label}. Inténtalo de nuevo más tarde.")
            else:
                await interaction.edit("No pude abrir un mensaje privado. Revisa la configuración de mensajes directos de Matator.")
        return None

    @bot.command(
        "community",
        "Prueba una función comunitaria, como el comando /community test de Discord",
        options=[{"name": "action", "about": "test", "kind": "text", "required": True, "choices": ["test"]},
                 {"name": "feature", "about": "Función comunitaria que quieres probar", "kind": "text",
                  "choices": ["welcome", "goodbye", "verification", "suggestions", "introductions", "reaction-roles", "counters", "embed"]}],
    )
    async def community(interaction, action, feature=None):
        if str(action or "").strip().casefold() != "test":
            await interaction.reply("Selecciona la acción test.", private=True)
            return
        await community_test(interaction, feature)

    async def _publish_anonymous(interaction, *, kind: str, message: str) -> None:
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        if not server_id or not user_id:
            await interaction.reply("Este comando solo funciona dentro de un servidor Matator.", private=True)
            return
        config = _server_config(server_id)
        setting = config.get(kind, {})
        setting = setting if isinstance(setting, Mapping) else {}
        label = "mensajes anónimos" if kind == "anonymous" else "confesiones anónimas"
        if setting.get("enabled") is not True:
            await interaction.reply(f"Las {label} están desactivadas o aún no se configuraron en este servidor.", private=True)
            return
        channel_id = _valid_channel(bot, server_id, {"id": setting.get("channel_id")})
        server_record = _cached_server(bot, server_id)
        channels = server_record.get("channels", []) if isinstance(server_record, Mapping) else []
        channel_record = next(
            (item for item in channels if isinstance(item, Mapping) and str(item.get("id")) == str(channel_id)),
            None,
        ) if isinstance(channels, list) and channel_id else None
        if not isinstance(channel_record, Mapping) or str(channel_record.get("kind") or "text").casefold() not in {"text", "announcement"}:
            await interaction.reply(f"El canal de {label} ya no existe o no es un canal de texto. Avisa a la administración.", private=True)
            return
        body = str(message or "").strip()
        if not body:
            await interaction.reply("Escribe un mensaje antes de enviarlo.", private=True)
            return
        if len(body) > 1800:
            await interaction.reply("El mensaje no puede superar los 1.800 caracteres.", private=True)
            return
        body = body.replace("@everyone", "@\u200beveryone").replace("@here", "@\u200bhere")
        body = body.replace("<@", "[mención ").replace(">", "]")
        default_cooldown = 30 if kind == "anonymous" else 120
        minimum, maximum = (10, 600) if kind == "anonymous" else (30, 1800)
        cooldown = min(maximum, max(minimum, int(setting.get("cooldown_seconds") or default_cooldown)))
        cooldown_key = f"{server_id}:{user_id}:{kind}"
        now = time.monotonic()
        for key, sent_at in list(_ANONYMOUS_COOLDOWNS.items()):
            if now - sent_at >= 1800:
                _ANONYMOUS_COOLDOWNS.pop(key, None)
        last_sent = _ANONYMOUS_COOLDOWNS.get(cooldown_key)
        remaining = cooldown - (now - last_sent) if last_sent is not None else 0
        if remaining > 0:
            await interaction.reply(f"Espera {int(remaining + 0.999)} segundos antes de volver a publicar.", private=True)
            return
        title = str(setting.get("title") or ("Mensaje anónimo" if kind == "anonymous" else "Confesión anónima"))[:100]
        footer = str(setting.get("footer") or "Bixie · Comunidad")[:150]
        card = _community_card(title, body, [{"name": "Bixie · Comunidad", "value": footer}])
        await interaction.wait(content="Publicando tu mensaje sin mostrar tu identidad…", private=True)
        try:
            await bot.messages.send(channel_id, cards=card)
        except Exception:
            log.exception("No se pudo publicar un mensaje anónimo en Matator.")
            await interaction.edit("No se pudo publicar el mensaje. No se guardó el texto ni se aplicó el tiempo de espera.")
            return
        _ANONYMOUS_COOLDOWNS[cooldown_key] = now
        await interaction.edit("Tu mensaje se publicó sin mostrar tu identidad. El texto no se guardó junto a tu ID.")

    @bot.command(
        "anonymous",
        "Publica un mensaje anónimo en el canal configurado de este servidor",
        options=[{"name": "message", "about": "Texto que se publicará sin mostrar tu identidad", "kind": "text", "required": True}],
    )
    async def anonymous(interaction, message):
        await _publish_anonymous(interaction, kind="anonymous", message=message)

    @bot.command(
        "confess",
        "Publica una confesión anónima en el canal configurado",
        options=[{"name": "message", "about": "Texto de la confesión; no se mostrará tu identidad", "kind": "text", "required": True}],
    )
    async def confess(interaction, message):
        await _publish_anonymous(interaction, kind="confessions", message=message)

    @bot.command("suggest", "Envía una sugerencia a la comunidad mediante un mensaje privado")
    async def suggest(interaction):
        server_id = _interaction_server_id(interaction)
        if not server_id:
            await interaction.reply("Ejecuta /suggest dentro de un servidor Matator.", private=True)
            return
        destination = str(_server_config(server_id).get("suggestion_channel_id") or "")
        if not destination:
            await interaction.reply("Las sugerencias todavía no están configuradas en este servidor.", private=True)
            return
        result = await _open_private_submission(
            interaction,
            "Bixie · Sugerencia privada",
            "¿Qué te gustaría sugerir a esta comunidad?",
            label="suggest",
        )
        if not result:
            return
        confirmed_server_id, suggestion_text, dm_id = result
        if confirmed_server_id != server_id:
            await interaction.edit("El contexto del servidor cambió. No se envió nada.")
            return
        author = getattr(interaction, "user", None)
        author_name = str(author.get("name") or author.get("username") or "Miembro de la comunidad") if isinstance(author, Mapping) else "Miembro de la comunidad"
        try:
            message = await bot.messages.send(
                destination,
                cards=[{
                    "title": "Sugerencia de la comunidad · Abierta",
                    "text": suggestion_text,
                    "color": _DEFAULT_CARD_COLOUR,
                    "fields": [
                        {"name": "Enviada por", "value": author_name},
                        {"name": "Votos", "value": "👍 0  ·  👎 0"},
                    ],
                }],
                menus=_suggestion_menus({"status": "open", "votes": {}}),
                buttons=[],
            )
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matator no devolvió el ID del mensaje de sugerencia.")

            def save_suggestion(config):
                records = config.setdefault("suggestions", [])
                records.append({
                    "channel_id": destination,
                    "message_id": message_id,
                    "text": suggestion_text,
                    "author_id": _interaction_user_id(interaction),
                    "author_name": author_name,
                    "status": "open",
                    "votes": {},
                    "created_at": int(time.time()),
                })
                del records[:-_MAX_SUGGESTIONS_PER_SERVER]
            _change_server(server_id, save_suggestion)
            await bot.messages.send(dm_id, "Tu sugerencia se envió al canal de la comunidad. ¡Gracias!")
        except Exception:
            log.exception("Could not publish or store a community suggestion.")
            await bot.messages.send(dm_id, "No se pudo publicar tu sugerencia. Inténtalo de nuevo más tarde.")

    @bot.menu("bixie_suggestion_vote")
    async def vote_suggestion(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        message_id = str(_message_object(interaction).get("id") or "")
        choice = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        if choice not in {"up", "down"} or not server_id or not user_id or not channel_id or not message_id:
            await interaction.reply("No se pudo identificar el voto de esa sugerencia.", private=True)
            return
        await interaction.wait(
            content="Guardando tu voto…",
            update=True,
        )
        result: dict[str, Any] = {"record": None}

        def record_vote(config):
            record = next(
                (item for item in config.get("suggestions", [])
                 if isinstance(item, dict)
                 and str(item.get("channel_id")) == channel_id
                 and str(item.get("message_id")) == message_id),
                None,
            )
            if not record or str(record.get("status") or "open") != "open":
                return
            votes = record.setdefault("votes", {})
            if votes.get(user_id) == choice:
                votes.pop(user_id, None)
            else:
                votes[user_id] = choice
            result["record"] = dict(record)

        _change_server(server_id, record_vote)
        record = result["record"]
        if not record:
            await interaction.edit("Esta sugerencia está cerrada o ya no está registrada.", cards=[], menus=[], buttons=[])
            return
        try:
            await interaction.edit(
                cards=[_suggestion_card(record)],
                menus=_suggestion_menus(record),
                buttons=[],
            )
        except Exception:
            log.exception("Could not update a community suggestion vote.")
            try:
                await bot.messages.send(
                    channel_id,
                    "El voto se guardó, pero Bixie no pudo actualizar la tarjeta de sugerencia.",
                )
            except Exception:
                log.exception("Could not send a fallback notice after a suggestion vote update failed.")

    @bot.menu("bixie_suggestion_review")
    async def review_suggestion(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        message_id = str(_message_object(interaction).get("id") or "")
        status = str((getattr(interaction, "values", []) or [""])[0]).strip().casefold()
        if status not in {"accepted", "declined"} or not channel_id or not message_id:
            await interaction.reply("La acción de revisión de esa sugerencia no es válida.", private=True)
            return
        await interaction.wait(
            content="Guardando la decisión de moderación…",
            update=True,
        )
        result: dict[str, Any] = {"record": None}

        def update_status(config):
            record = next(
                (item for item in config.get("suggestions", [])
                 if isinstance(item, dict)
                 and str(item.get("channel_id")) == channel_id
                 and str(item.get("message_id")) == message_id),
                None,
            )
            if record:
                record["status"] = status
                record["reviewed_at"] = int(time.time())
                result["record"] = dict(record)

        _change_server(server_id, update_status)
        record = result["record"]
        if not record:
            await interaction.edit("Esta sugerencia ya no está registrada.", cards=[], menus=[], buttons=[])
            return
        try:
            await interaction.edit(cards=[_suggestion_card(record)], menus=[], buttons=[])
        except Exception:
            log.exception("Could not update a reviewed community suggestion.")
            try:
                await bot.messages.send(
                    channel_id,
                    "La decisión sobre la sugerencia se guardó, pero Bixie no pudo actualizar la tarjeta.",
                )
            except Exception:
                log.exception("Could not send a fallback notice after a suggestion review update failed.")

    @bot.command("introduce", "Comparte una presentación mediante un mensaje privado")
    async def introduce(interaction):
        server_id = _interaction_server_id(interaction)
        if not server_id:
            await interaction.reply("Ejecuta /introduce dentro de un servidor Matator.", private=True)
            return
        destination = str(_server_config(server_id).get("introduction_channel_id") or "")
        if not destination:
            await interaction.reply("Las presentaciones todavía no están configuradas en este servidor.", private=True)
            return
        result = await _open_private_submission(
            interaction,
            "Bixie · Presentación privada",
            "Escribe la presentación que quieras compartir con la comunidad.",
            label="introduce",
        )
        if not result:
            return
        confirmed_server_id, introduction_text, dm_id = result
        if confirmed_server_id != server_id:
            await interaction.reply("El contexto del servidor cambió. No se publicó nada.", private=True)
            return
        author = getattr(interaction, "user", None)
        name = str(author.get("name") or author.get("username") or "Miembro de la comunidad") if isinstance(author, Mapping) else "Miembro de la comunidad"
        try:
            await bot.messages.send(
                destination,
                cards=[{"title": f"Conoce a {name[:70]}", "text": introduction_text, "color": _DEFAULT_CARD_COLOUR}],
            )
            await bot.messages.send(dm_id, "¡Tu presentación se publicó! Te damos la bienvenida a la comunidad.")
        except Exception:
            log.exception("Could not publish a member introduction.")
            await bot.messages.send(dm_id, "No se pudo publicar tu presentación. Inténtalo de nuevo más tarde.")


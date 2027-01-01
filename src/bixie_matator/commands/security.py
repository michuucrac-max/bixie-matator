"""Native security, moderation and report tools for Bixie on Matator.

Only Matator Gateway events and matador-chat API methods are used here.
Automatic filters delete the offending message and log the reason; they do
not silently escalate to kicks or bans.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit

from matador import ApiError, Bot

from .roles import extract_option_id, extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.security")

ADMIN = 1 << 0
MANAGE_SERVER = 1 << 1
KICK_MEMBERS = 1 << 5
BAN_MEMBERS = 1 << 6
TIME_OUT_MEMBERS = 1 << 7
MANAGE_MESSAGES = 1 << 13

_STATE_LOCK = threading.RLock()
_SPAM_TRACKER: dict[tuple[str, str], deque[tuple[float, str]]] = defaultdict(deque)
_URL_RE = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_INVITE_RE = re.compile(
    r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite|matador\.chat/invite)/[A-Za-z0-9-]+",
    re.IGNORECASE,
)


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "security.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read security state.")
        raise RuntimeError("No se pudo leer la configuración de seguridad guardada.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("La configuración de seguridad tiene una versión no compatible.")
    if not isinstance(state.get("servers"), dict):
        raise RuntimeError("El registro de servidores de seguridad no es válido.")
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


def _default_server() -> dict[str, Any]:
    return {
        "enabled": False,
        "rules": {
            "spam": True,
            "links": False,
            "invites": True,
            "caps": False,
            "mentions": True,
            "blocked_words": True,
        },
        "spam_limit": 6,
        "spam_window_seconds": 8,
        "max_mentions": 5,
        "caps_min_characters": 12,
        "caps_percent": 80,
        "blocked_words": [],
        "allowed_domains": [],
        "exempt_channels": [],
        "exempt_roles": [],
        "honeypot_channel_id": "",
        "log_channel_id": "",
        "warnings": [],
        "reports": [],
        "next_report": 1,
        "cases": [],
        "next_case": 1,
    }


def _server_config(server_id: str) -> dict[str, Any]:
    state = _read_state()
    config = state["servers"].get(server_id)
    if not isinstance(config, dict):
        return _default_server()
    defaults = _default_server()
    for key, value in defaults.items():
        config.setdefault(key, value.copy() if isinstance(value, (dict, list)) else value)
    for key, value in defaults["rules"].items():
        config["rules"].setdefault(key, value)
    return config


def _change_server(server_id: str, change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        config = state["servers"].setdefault(server_id, _default_server())
        if not isinstance(config, dict):
            config = _default_server()
            state["servers"][server_id] = config
        defaults = _default_server()
        for key, value in defaults.items():
            config.setdefault(key, value.copy() if isinstance(value, (dict, list)) else value)
        for key, value in defaults["rules"].items():
            config["rules"].setdefault(key, value)
        result = change(config)
        _write_state_unlocked(state)
        return result


def _append_case(
    config: dict[str, Any],
    action: str,
    target_id: str,
    moderator_id: str,
    reason: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one durable per-server moderation case to the security state."""

    case_id = max(1, int(config.get("next_case") or 1))
    entry = {
        "id": case_id,
        "action": str(action)[:80],
        "target_id": str(target_id or ""),
        "moderator_id": str(moderator_id or ""),
        "reason": str(reason or "Sin motivo indicado")[:500],
        "created_at": int(time.time()),
    }
    if details:
        entry["details"] = dict(details)
    cases = config.setdefault("cases", [])
    cases.append(entry)
    config["cases"] = cases[-1000:]
    config["next_case"] = case_id + 1
    return entry


def record_moderation_case(
    server_id: str,
    action: str,
    target_id: str,
    moderator_id: str,
    reason: str,
    details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist a moderation action in the server's local audit history."""

    return _change_server(
        str(server_id),
        lambda config: _append_case(
            config, action, target_id, moderator_id, reason, details
        ),
    )


def _interaction_user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    if isinstance(user, Mapping) and user.get("id") is not None:
        return str(user["id"])
    data = getattr(interaction, "data", None)
    if isinstance(data, Mapping) and isinstance(data.get("user"), Mapping):
        return str(data["user"].get("id") or "")
    return ""


def _interaction_server_id(interaction: Any) -> str:
    direct = getattr(interaction, "server_id", None)
    if direct:
        return str(direct)
    data = getattr(interaction, "data", None)
    return extract_server_id(data) if isinstance(data, Mapping) else None


async def _authorise(interaction: Any, permission: int, message: str) -> str | None:
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        data = {}
    server_id = _interaction_server_id(interaction)
    mask = extract_permission_mask(data)
    if not server_id or mask is None:
        await interaction.reply(
            "No pude verificar el servidor o tus permisos de Matator. No se modificó nada.",
            private=True,
        )
        return None
    if not (mask & ADMIN or mask & permission):
        await interaction.reply(message, private=True)
        return None
    return server_id


def _id_from(value: Any) -> str:
    result = extract_option_id(value)
    return result or ""


def _cached_server(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    if callable(getter):
        try:
            result = getter(server_id)
        except Exception:
            result = None
        if isinstance(result, Mapping):
            return result
    servers = getattr(cache, "servers", None)
    if isinstance(servers, Mapping) and isinstance(servers.get(server_id), Mapping):
        return servers[server_id]
    return None


def _valid_text_channel(bot: Any, server_id: str, channel_id: str) -> bool:
    server = _cached_server(bot, server_id)
    channels = server.get("channels") if isinstance(server, Mapping) else None
    if not isinstance(channels, list):
        return False
    return any(
        isinstance(item, Mapping)
        and str(item.get("id") or "") == channel_id
        and str(item.get("kind") or item.get("type") or "text").casefold()
        in {"text", "announcement", "forum"}
        for item in channels
    )


def _valid_role(bot: Any, server_id: str, role_id: str) -> bool:
    server = _cached_server(bot, server_id)
    roles = server.get("roles") if isinstance(server, Mapping) else None
    if not isinstance(roles, list):
        return False
    return any(
        isinstance(item, Mapping)
        and str(item.get("id") or "") == role_id
        and str(item.get("name") or "").casefold() != "@everyone"
        for item in roles
    )


def _normalise_text(value: Any) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).casefold().strip()


def _normalise_domain(value: Any) -> str:
    raw = str(value or "").strip().casefold()
    if not raw or len(raw) > 253 or any(char in raw for char in "/?#@"):
        return ""
    try:
        parsed = urlsplit("https://" + raw)
        host = (parsed.hostname or "").encode("idna").decode("ascii").casefold()
    except (UnicodeError, ValueError):
        return ""
    if not host or "." not in host or parsed.port is not None:
        return ""
    if any(not part or len(part) > 63 for part in host.split(".")):
        return ""
    return host


async def _send_log(bot: Any, config: Mapping[str, Any], content: str) -> None:
    channel_id = str(config.get("log_channel_id") or "")
    if not channel_id:
        return
    try:
        await bot.messages.send(channel_id, content[:1800])
    except ApiError as error:
        log.warning("Matator rejected a security log (HTTP %s).", error.status)
    except Exception:
        log.exception("Could not send a security log.")


def _security_summary(config: Mapping[str, Any]) -> str:
    rules = config.get("rules", {})
    enabled = bool(config.get("enabled"))
    lines = [
        "Estado general: " + ("ACTIVADO" if enabled else "DESACTIVADO"),
        "Anti-spam: " + ("activado" if rules.get("spam") else "desactivado"),
        "Filtro de enlaces: " + ("activado" if rules.get("links") else "desactivado"),
        "Filtro de invitaciones: " + ("activado" if rules.get("invites") else "desactivado"),
        "Filtro de mayúsculas: " + ("activado" if rules.get("caps") else "desactivado"),
        "Límite de menciones: " + ("activado" if rules.get("mentions") else "desactivado"),
        "Palabras bloqueadas: " + ("activadas" if rules.get("blocked_words") else "desactivadas"),
        "Canal Honeypot: " + ("configurado" if config.get("honeypot_channel_id") else "sin configurar"),
        "Canal de registros: " + ("configurado" if config.get("log_channel_id") else "sin configurar"),
        f"Palabras bloqueadas guardadas: {len(config.get('blocked_words', []))}",
        f"Dominios permitidos: {len(config.get('allowed_domains', []))}",
        f"Canales exentos: {len(config.get('exempt_channels', []))}",
        f"Roles exentos: {len(config.get('exempt_roles', []))}",
    ]
    return "\n".join(lines)


def _server_for_message(bot: Any, message: Mapping[str, Any]) -> str:
    direct = message.get("server_id")
    if direct:
        return str(direct)
    channel_id = str(message.get("channel_id") or "")
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "channel", None)
    channel = getter(channel_id) if callable(getter) and channel_id else None
    if isinstance(channel, Mapping) and channel.get("server_id"):
        return str(channel["server_id"])
    servers = getattr(cache, "servers", None)
    if isinstance(servers, Mapping):
        for cached_server_id, server in servers.items():
            channels = server.get("channels", []) if isinstance(server, Mapping) else []
            if isinstance(channels, list) and any(
                isinstance(item, Mapping) and str(item.get("id") or "") == channel_id
                for item in channels
            ):
                return str(cached_server_id)
    return ""


def _member_roles(bot: Any, server_id: str, user_id: str) -> set[str]:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    member = getter(server_id, user_id) if callable(getter) else None
    roles = member.get("roles", []) if isinstance(member, Mapping) else []
    result = set()
    for role in roles if isinstance(roles, list) else []:
        if isinstance(role, Mapping):
            role = role.get("id") or role.get("role_id")
        if role:
            result.add(str(role))
    return result


def _message_violation(
    bot: Any,
    server_id: str,
    message: Mapping[str, Any],
    config: Mapping[str, Any],
) -> str | None:
    channel_id = str(message.get("channel_id") or "")
    if channel_id and channel_id in set(map(str, config.get("exempt_channels", []))):
        return None
    user = message.get("author")
    if not isinstance(user, Mapping):
        return None
    user_id = str(user.get("id") or "")
    if not user_id:
        return None
    me = getattr(getattr(bot, "cache", None), "me", None)
    if isinstance(me, Mapping) and str(me.get("id") or "") == user_id:
        return None
    if user.get("bot") is True or user.get("is_bot") is True:
        return None
    exempt_roles = set(map(str, config.get("exempt_roles", [])))
    if exempt_roles.intersection(_member_roles(bot, server_id, user_id)):
        return None

    if channel_id and channel_id == str(config.get("honeypot_channel_id") or ""):
        return "Honeypot: mensaje publicado en el canal trampa"

    content = str(message.get("content") or "")
    normalised = _normalise_text(content)
    rules = config.get("rules", {})
    if rules.get("blocked_words"):
        for word in config.get("blocked_words", []):
            term = _normalise_text(word)
            if term and term in normalised:
                return "Palabra bloqueada: " + str(word)[:80]

    if rules.get("invites") and _INVITE_RE.search(content):
        return "Invitación a otro servidor"

    if rules.get("links"):
        allowed = set(map(str, config.get("allowed_domains", [])))
        for raw_url in _URL_RE.findall(content):
            try:
                host = (urlsplit(raw_url).hostname or "").encode("idna").decode("ascii").casefold()
            except (UnicodeError, ValueError):
                host = ""
            if host and not any(host == domain or host.endswith("." + domain) for domain in allowed):
                return "Enlace de dominio no permitido"

    if rules.get("mentions"):
        mentions = message.get("mentions")
        count = len(mentions) if isinstance(mentions, (list, tuple)) else 0
        if message.get("mention_everyone") is True or count > int(config.get("max_mentions", 5)):
            return "Exceso de menciones"

    if rules.get("caps"):
        letters = [char for char in content if char.isalpha()]
        if len(letters) >= int(config.get("caps_min_characters", 12)):
            upper = sum(1 for char in letters if char.isupper())
            ratio = (upper / len(letters)) * 100
            if ratio >= int(config.get("caps_percent", 80)):
                return "Exceso de mayúsculas"

    if rules.get("spam"):
        now = time.monotonic()
        key = (server_id, user_id)
        bucket = _SPAM_TRACKER[key]
        window = max(2, min(60, int(config.get("spam_window_seconds", 8))))
        limit = max(3, min(20, int(config.get("spam_limit", 6))))
        while bucket and now - bucket[0][0] > window:
            bucket.popleft()
        if not bucket:
            _SPAM_TRACKER.pop(key, None)
            bucket = _SPAM_TRACKER.setdefault(key, deque())
        bucket.append((now, normalised[:300]))
        if len(bucket) >= limit:
            _SPAM_TRACKER.pop(key, None)
            return "Ráfaga de mensajes: supera el límite anti-spam"
    return None


async def _handle_message(bot: Any, message: Any) -> None:
    if not isinstance(message, Mapping):
        return
    # A prefix invocation is a command, not content for AutoMod filters.
    command_text = str(message.get("content") or "").lstrip().casefold()
    if command_text.startswith(("b;", "b!", "bix ", "bixie ")):
        return
    server_id = _server_for_message(bot, message)
    if not server_id:
        return
    config = _server_config(server_id)
    if not config.get("enabled"):
        return
    reason = _message_violation(bot, server_id, message, config)
    if not reason:
        return
    channel_id = str(message.get("channel_id") or "")
    message_id = str(message.get("id") or "")
    if not channel_id or not message_id:
        return
    author = message.get("author") if isinstance(message.get("author"), Mapping) else {}
    user_id = str(author.get("id") or "unknown")
    try:
        await bot.messages.delete(channel_id, message_id)
    except ApiError as error:
        log.warning(
            "Matator rejected automatic message deletion (HTTP %s): server=%s channel=%s message=%s rule=%s",
            error.status, server_id, channel_id, message_id, reason,
        )
        return
    except Exception:
        log.exception("Could not delete a message flagged by security filters.")
        return
    log.info(
        "Security filter removed a message: server=%s channel=%s user=%s reason=%s",
        server_id, channel_id, user_id, reason,
    )
    await _send_log(
        bot,
        config,
        f"🛡️ Filtro de seguridad\nRegla: {reason}\nUsuario ID: {user_id}\nCanal ID: {channel_id}\nMensaje ID: {message_id}",
    )


def register_security_commands(bot: Bot) -> None:
    """Register security configuration, moderation and member-report commands."""

    @bot.command("security", "Consulta el estado del sistema de seguridad de este servidor")
    async def security(interaction):
        server_id = await _authorise(
            interaction,
            MANAGE_SERVER,
            "Necesitas el permiso Gestionar servidor o Administrador de Matator para consultar la configuración de seguridad.",
        )
        if not server_id:
            return
        config = _server_config(server_id)
        await interaction.reply(
            cards=[{
                "title": "Bixie · Centro de seguridad",
                "text": _security_summary(config)
                    + "\n\nConfigura los filtros con /security-config y activa o pausa el sistema con /security-toggle. "
                    "El modo automático solo elimina el mensaje detectado y registra el motivo; "
                    "no expulsa ni bloquea miembros automáticamente.",
                "color": "#7653c9",
            }],
            private=True,
        )

    @bot.command(
        "security-config",
        "Configura los filtros y canales del sistema de seguridad",
        options=[
            {
                "name": "action", "about": "Acción de configuración",
                "kind": "text", "required": True,
                "choices": [
                    "spam-on", "spam-off", "links-on", "links-off", "invites-on", "invites-off",
                    "caps-on", "caps-off", "mentions-on", "mentions-off", "blocked-on", "blocked-off",
                    "honeypot-set", "honeypot-clear", "log-set", "log-clear",
                    "blocked-add", "blocked-remove", "allow-domain-add", "allow-domain-remove",
                    "exempt-channel-add", "exempt-channel-remove", "exempt-role-add", "exempt-role-remove",
                ],
            },
            {"name": "channel", "about": "Canal para el Honeypot, los registros o las excepciones", "kind": "channel"},
            {"name": "role", "about": "Rol exento de los filtros de seguridad", "kind": "role"},
            {"name": "value", "about": "Palabra o dominio que quieres añadir o retirar", "kind": "text"},
        ],
    )
    async def security_config(interaction, action, channel=None, role=None, value=None):
        server_id = await _authorise(
            interaction,
            MANAGE_SERVER,
            "Necesitas el permiso Gestionar servidor o Administrador de Matator para cambiar la configuración de seguridad.",
        )
        if not server_id:
            return
        action_raw = str(action or "").strip().casefold()
        action = {
            "activar": "enable", "desactivar": "disable",
            "spam-activar": "spam-on", "spam-desactivar": "spam-off",
            "enlaces-activar": "links-on", "enlaces-desactivar": "links-off",
            "invitaciones-activar": "invites-on", "invitaciones-desactivar": "invites-off",
            "mayúsculas-activar": "caps-on", "mayúsculas-desactivar": "caps-off",
            "menciones-activar": "mentions-on", "menciones-desactivar": "mentions-off",
            "palabras-bloqueadas-activar": "blocked-on", "palabras-bloqueadas-desactivar": "blocked-off",
            "honeypot-configurar": "honeypot-set", "honeypot-borrar": "honeypot-clear",
            "registro-configurar": "log-set", "registro-borrar": "log-clear",
            "palabra-bloqueada-añadir": "blocked-add", "palabra-bloqueada-retirar": "blocked-remove",
            "dominio-permitido-añadir": "allow-domain-add", "dominio-permitido-retirar": "allow-domain-remove",
            "canal-exento-añadir": "exempt-channel-add", "canal-exento-retirar": "exempt-channel-remove",
            "rol-exento-añadir": "exempt-role-add", "rol-exento-retirar": "exempt-role-remove",
        }.get(action_raw, action_raw)
        channel_id = _id_from(channel)
        role_id = _id_from(role)
        text_value = str(value or "").strip()

        if action in {"honeypot-set", "log-set", "exempt-channel-add", "exempt-channel-remove"}:
            if not channel_id or not _valid_text_channel(bot, server_id, channel_id):
                await interaction.reply("Selecciona un canal de texto válido de este servidor.", private=True)
                return
        if action in {"exempt-role-add", "exempt-role-remove"}:
            if not role_id or not _valid_role(bot, server_id, role_id):
                await interaction.reply("Selecciona un rol válido de este servidor.", private=True)
                return
        if action in {"blocked-add", "blocked-remove"}:
            if not text_value or len(text_value) > 80:
                await interaction.reply("La palabra o frase debe contener entre 1 y 80 caracteres.", private=True)
                return
        if action in {"allow-domain-add", "allow-domain-remove"}:
            domain = _normalise_domain(text_value)
            if not domain:
                await interaction.reply("Escribe un dominio válido, por ejemplo example.com, sin protocolo ni ruta.", private=True)
                return
            text_value = domain

        def update(config):
            rules = config["rules"]
            if action == "enable":
                config["enabled"] = True
            elif action == "disable":
                config["enabled"] = False
            elif action.endswith("-on") or action.endswith("-off"):
                key, suffix = action.rsplit("-", 1)
                rule_key = {
                    "spam": "spam", "links": "links", "invites": "invites",
                    "caps": "caps", "mentions": "mentions", "blocked": "blocked_words",
                }.get(key)
                if not rule_key:
                    raise ValueError("Filtro desconocido.")
                rules[rule_key] = suffix == "on"
            elif action == "honeypot-set":
                config["honeypot_channel_id"] = channel_id
            elif action == "honeypot-clear":
                config["honeypot_channel_id"] = ""
            elif action == "log-set":
                config["log_channel_id"] = channel_id
            elif action == "log-clear":
                config["log_channel_id"] = ""
            elif action == "blocked-add":
                if text_value.casefold() not in {item.casefold() for item in config["blocked_words"]}:
                    config["blocked_words"].append(text_value)
            elif action == "blocked-remove":
                config["blocked_words"] = [item for item in config["blocked_words"] if item.casefold() != text_value.casefold()]
            elif action == "allow-domain-add":
                if text_value not in config["allowed_domains"]:
                    config["allowed_domains"].append(text_value)
            elif action == "allow-domain-remove":
                config["allowed_domains"] = [item for item in config["allowed_domains"] if item != text_value]
            elif action == "exempt-channel-add":
                if channel_id not in config["exempt_channels"]:
                    config["exempt_channels"].append(channel_id)
            elif action == "exempt-channel-remove":
                config["exempt_channels"] = [item for item in config["exempt_channels"] if item != channel_id]
            elif action == "exempt-role-add":
                if role_id not in config["exempt_roles"]:
                    config["exempt_roles"].append(role_id)
            elif action == "exempt-role-remove":
                config["exempt_roles"] = [item for item in config["exempt_roles"] if item != role_id]
            else:
                raise ValueError("Selecciona una acción de seguridad válida.")
        try:
            _change_server(server_id, update)
        except (ValueError, OSError, RuntimeError) as error:
            await interaction.reply("No se pudo guardar la configuración: " + str(error)[:180], private=True)
            return
        await interaction.reply(
            "Configuración de seguridad actualizada. Consulta /security para ver el estado.",
            private=True,
        )

    @bot.command(
        "security-toggle",
        "Activa o desactiva todo el sistema de seguridad",
        options=[{
            "name": "action",
            "about": "Estado general del sistema de seguridad",
            "kind": "text",
            "required": True,
            "choices": ["enable", "disable"],
        }],
    )
    async def security_toggle(interaction, action):
        await security_config(interaction, action)

    @bot.command(
        "mod",
        "Gestiona advertencias y acciones de moderación de Matator",
        options=[
            {
                "name": "action", "about": "Acción de moderación",
                "kind": "text", "required": True,
                "choices": [
                    "warn", "warnings", "clear-warnings", "timeout", "untimeout",
                    "kick", "ban", "unban", "purge", "cases", "case", "reports", "resolve-report",
                ],
            },
            {"name": "member", "about": "Miembro afectado", "kind": "person"},
            {"name": "reason", "about": "Motivo de la acción", "kind": "text"},
            {"name": "minutes", "about": "Duración del silencio temporal en minutos (1–40.320)", "kind": "number"},
            {"name": "amount", "about": "Cantidad de mensajes a eliminar (1–50)", "kind": "number"},
            {"name": "value", "about": "Número del reporte para resolver", "kind": "text"},
            {"name": "confirm", "about": "Confirma la acción irreversible", "kind": "flag"},
        ],
    )
    async def moderation(interaction, action, member=None, reason=None, minutes=None, amount=None, value=None, confirm=None):
        action_raw = str(action or "").strip().casefold()
        action = {
            "advertir": "warn", "advertencias": "warnings", "borrar-advertencias": "clear-warnings",
            "silenciar": "timeout", "retirar-silencio": "untimeout", "expulsar": "kick",
            "banear": "ban", "desbanear": "unban", "purgar": "purge",
            "reportes": "reports", "resolver-reporte": "resolve-report",
            "historial": "cases", "casos": "cases", "caso": "case",
        }.get(action_raw, action_raw)
        permission = {
            "warn": MANAGE_SERVER, "warnings": MANAGE_SERVER, "clear-warnings": MANAGE_SERVER,
            "timeout": TIME_OUT_MEMBERS, "untimeout": TIME_OUT_MEMBERS,
            "kick": KICK_MEMBERS, "ban": BAN_MEMBERS, "unban": BAN_MEMBERS,
            "purge": MANAGE_MESSAGES, "cases": MANAGE_SERVER, "case": MANAGE_SERVER,
            "reports": MANAGE_SERVER, "resolve-report": MANAGE_SERVER,
        }.get(action)
        if permission is None:
            await interaction.reply("Selecciona una acción de moderación válida.", private=True)
            return
        server_id = await _authorise(
            interaction,
            permission,
            "No tienes el permiso de Matator necesario para esta acción.",
        )
        if not server_id:
            return
        member_id = _id_from(member)
        moderator_id = _interaction_user_id(interaction)
        reason_text = str(reason or "").strip()[:500]

        if action == "cases":
            cases = _server_config(server_id).get("cases", [])
            if not cases:
                await interaction.reply("Todavía no hay acciones de moderación guardadas en este servidor.", private=True)
                return
            lines = [
                f"#{item.get('id')} · {item.get('action')} · objetivo {item.get('target_id') or 'canal'} · "
                f"moderador {item.get('moderator_id')} · "
                f"{datetime.fromtimestamp(int(item.get('created_at', 0)), timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
                for item in cases[-15:]
            ]
            await interaction.reply("**Historial de moderación (últimos 15)**\n" + "\n".join(lines), private=True)
            return

        if action == "case":
            case_id = str(value or "").strip()
            if not case_id.isdigit():
                await interaction.reply("Indica el número de expediente en value.", private=True)
                return
            entry = next(
                (item for item in _server_config(server_id).get("cases", [])
                 if str(item.get("id")) == case_id),
                None,
            )
            if not entry:
                await interaction.reply(f"No existe el expediente #{case_id}.", private=True)
                return
            details = entry.get("details") if isinstance(entry.get("details"), Mapping) else {}
            await interaction.reply(
                f"**Expediente #{entry.get('id')} · {entry.get('action')}**\n"
                f"Objetivo: {entry.get('target_id') or 'Canal/servidor'}\n"
                f"Moderador: {entry.get('moderator_id')}\n"
                f"Motivo: {entry.get('reason') or 'Sin motivo indicado'}\n"
                f"Fecha: {datetime.fromtimestamp(int(entry.get('created_at', 0)), timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}\n"
                f"Detalles: {json.dumps(details, ensure_ascii=False)[:700]}",
                private=True,
            )
            return

        if action in {"warn", "warnings", "clear-warnings", "timeout", "untimeout", "kick", "ban", "unban"} and not member_id:
            await interaction.reply("Selecciona el miembro para esta acción.", private=True)
            return
        if action in {"warn", "timeout", "kick", "ban"} and not reason_text:
            await interaction.reply("Escribe un motivo para esta acción.", private=True)
            return
        if action in {"kick", "ban", "clear-warnings", "purge"} and confirm is not True:
            await interaction.reply("Esta acción necesita confirmación explícita (confirm:true) para continuar.", private=True)
            return

        if action == "warn":
            def add_warning(config):
                created_at = int(time.time())
                config["warnings"].append({
                    "user_id": member_id,
                    "reason": reason_text,
                    "moderator_id": moderator_id,
                    "created_at": created_at,
                })
                config["warnings"] = config["warnings"][-1000:]
                _append_case(config, "warn", member_id, moderator_id, reason_text)
            try:
                _change_server(server_id, add_warning)
            except Exception:
                log.exception("Could not save a moderation warning.")
                await interaction.reply("No se pudo guardar la advertencia. No se aplicó ninguna sanción.", private=True)
                return
            await _send_log(bot, _server_config(server_id), f"⚠️ Advertencia\nMiembro ID: {member_id}\nModerador ID: {moderator_id}\nMotivo: {reason_text}")
            await interaction.reply("Advertencia registrada correctamente.", private=True)
            return

        if action == "warnings":
            warnings = [
                item for item in _server_config(server_id).get("warnings", [])
                if str(item.get("user_id")) == member_id
            ]
            if not warnings:
                await interaction.reply("Este miembro no tiene advertencias registradas.", private=True)
                return
            lines = [
                f"{index}. {datetime.fromtimestamp(int(item.get('created_at', 0)), timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} · {str(item.get('reason') or '')[:180]}"
                for index, item in enumerate(warnings[-15:], start=max(1, len(warnings) - 14))
            ]
            await interaction.reply("Advertencias de este miembro:\n" + "\n".join(lines), private=True)
            return

        if action == "clear-warnings":
            def clear_warnings(config):
                before = len(config["warnings"])
                config["warnings"] = [item for item in config["warnings"] if str(item.get("user_id")) != member_id]
                removed = before - len(config["warnings"])
                _append_case(config, "clear-warnings", member_id, moderator_id,
                             reason_text or "Limpieza de advertencias",
                             {"removed": removed})
                return removed
            removed = _change_server(server_id, clear_warnings)
            await interaction.reply(f"Se eliminaron {removed} advertencia(s) registradas.", private=True)
            return

        if action == "timeout":
            try:
                duration = int(float(minutes))
            except (TypeError, ValueError):
                duration = 0
            if not 1 <= duration <= 40320:
                await interaction.reply("La duración debe estar entre 1 y 40.320 minutos.", private=True)
                return
            await interaction.wait(content="Aplicando la restricción temporal…", private=True)
            try:
                await bot.members.edit(server_id, member_id, quiet=duration)
            except ApiError as error:
                await interaction.edit(f"Matator rechazó el silencio temporal (HTTP {error.status}). Revisa los permisos y la jerarquía de roles.")
                return
            except Exception:
                log.exception("Could not apply Matator member timeout.")
                await interaction.edit("No se pudo aplicar el silencio temporal. No se realizó ninguna otra acción.")
                return
            record_moderation_case(server_id, "timeout", member_id, moderator_id, reason_text, {"minutes": duration})
            await _send_log(bot, _server_config(server_id), f"⏱️ Timeout\nMiembro ID: {member_id}\nDuración: {duration} min\nMotivo: {reason_text}\nModerador ID: {moderator_id}")
            await interaction.edit(f"Silencio temporal aplicado durante {duration} minuto(s).")
            return

        if action == "untimeout":
            await interaction.wait(content="Retirando la restricción temporal…", private=True)
            try:
                await bot.members.edit(server_id, member_id, quiet=0)
            except ApiError as error:
                await interaction.edit(f"Matator rechazó la operación (HTTP {error.status}).")
                return
            except Exception:
                log.exception("Could not remove Matator member timeout.")
                await interaction.edit("No se pudo retirar el silencio temporal.")
                return
            record_moderation_case(server_id, "untimeout", member_id, moderator_id, reason_text or "Silencio temporal retirado")
            await _send_log(bot, _server_config(server_id), f"🔓 Silencio temporal retirado\nMiembro ID: {member_id}\nModerador ID: {moderator_id}")
            await interaction.edit("Se retiró el silencio temporal.")
            return

        if action in {"kick", "ban", "unban"}:
            await interaction.wait(content="Ejecutando la acción de moderación…", private=True)
            try:
                if action == "kick":
                    await bot.members.kick(server_id, member_id)
                elif action == "ban":
                    await bot.members.ban(server_id, member_id, reason=reason_text)
                else:
                    await bot.members.unban(server_id, member_id)
            except ApiError as error:
                await interaction.edit(f"Matator rechazó la acción (HTTP {error.status}). Revisa permisos y jerarquía.")
                return
            except Exception:
                log.exception("Matator moderation action failed.")
                await interaction.edit("La acción de moderación no se pudo completar.")
                return
            label = {"kick": "Miembro expulsado", "ban": "Miembro baneado", "unban": "Baneo retirado"}[action]
            record_moderation_case(server_id, action, member_id, moderator_id, reason_text or label)
            await _send_log(bot, _server_config(server_id), f"🛡️ {label}\nMiembro ID: {member_id}\nMotivo: {reason_text or 'No indicado'}\nModerador ID: {moderator_id}")
            await interaction.edit(label + ".")
            return

        if action == "purge":
            try:
                count = int(float(amount))
            except (TypeError, ValueError):
                count = 10
            if not 1 <= count <= 50:
                await interaction.reply("Solo puedes eliminar entre 1 y 50 mensajes por operación.", private=True)
                return
            channel_id = str(getattr(interaction, "channel_id", "") or "")
            if not channel_id:
                await interaction.reply("Ejecuta /mod con la acción purgar dentro de un canal de texto.", private=True)
                return
            await interaction.wait(content=f"Eliminando hasta {count} mensajes…", private=True)
            deleted = 0
            try:
                recent = await bot.messages.list(channel_id)
                for item in (recent or [])[:count]:
                    message_id = str(item.get("id") or "") if isinstance(item, Mapping) else ""
                    if not message_id:
                        continue
                    await bot.messages.delete(channel_id, message_id)
                    deleted += 1
            except ApiError as error:
                if deleted:
                    try:
                        record_moderation_case(
                            server_id, "purge", channel_id, moderator_id,
                            "Limpieza parcial de mensajes",
                            {"deleted": deleted, "requested": count, "partial": True},
                        )
                    except Exception:
                        log.exception("Could not persist the partial Matator purge case.")
                await interaction.edit(f"Matator rechazó la limpieza (HTTP {error.status}). Se eliminaron {deleted} mensaje(s) antes del error.")
                return
            except Exception:
                if deleted:
                    try:
                        record_moderation_case(
                            server_id, "purge", channel_id, moderator_id,
                            "Limpieza parcial de mensajes",
                            {"deleted": deleted, "requested": count, "partial": True},
                        )
                    except Exception:
                        log.exception("Could not persist the partial Matator purge case.")
                log.exception("Matator message cleanup failed.")
                await interaction.edit("La limpieza no se completó. Se guardó el resultado parcial cuando fue posible.")
                return
            record_moderation_case(server_id, "purge", channel_id, moderator_id, "Limpieza de mensajes", {"deleted": deleted, "requested": count})
            await _send_log(bot, _server_config(server_id), f"🧹 Limpieza de mensajes\nCanal ID: {channel_id}\nEliminados: {deleted}\nModerador ID: {moderator_id}")
            await interaction.edit(f"Se eliminaron {deleted} mensaje(s).")
            return

        if action == "reports":
            reports = _server_config(server_id).get("reports", [])
            open_reports = [item for item in reports if item.get("status") == "open"]
            if not open_reports:
                await interaction.reply("No hay reportes pendientes.", private=True)
                return
            lines = [
                f"#{item['id']} · usuario {item.get('author_id')} · objetivo {item.get('target_id') or 'sin seleccionar'} · {str(item.get('reason') or '')[:160]}"
                for item in open_reports[-15:]
            ]
            await interaction.reply("Reportes pendientes:\n" + "\n".join(lines), private=True)
            return

        if action == "resolve-report":
            report_id = str(value or "").strip()
            if not report_id.isdigit():
                await interaction.reply("Indica el número de reporte que quieres resolver en value.", private=True)
                return
            def resolve_report(config):
                for record in config["reports"]:
                    if str(record.get("id")) == report_id and record.get("status") == "open":
                        record["status"] = "resolved"
                        record["resolved_by"] = moderator_id
                        record["resolved_at"] = int(time.time())
                        return True
                return False
            resolved = _change_server(server_id, resolve_report)
            await interaction.reply("El reporte se marcó como resuelto." if resolved else "No encontré un reporte abierto con ese número.", private=True)
            return

    @bot.command(
        "report",
        "Envía un reporte privado al equipo de moderación",
        options=[
            {"name": "reason", "about": "Describe lo que ocurrió", "kind": "text", "required": True},
            {"name": "member", "about": "Miembro relacionado con el reporte", "kind": "person"},
        ],
    )
    async def report(interaction, reason, member=None):
        server_id = _interaction_server_id(interaction)
        author_id = _interaction_user_id(interaction)
        channel_id = str(getattr(interaction, "channel_id", "") or "")
        reason_text = str(reason or "").strip()
        if not server_id or not author_id or not reason_text or len(reason_text) > 1000:
            await interaction.reply("El reporte necesita un servidor válido y un motivo de hasta 1.000 caracteres.", private=True)
            return
        target_id = _id_from(member)
        def add_report(config):
            record_id = int(config.get("next_report", 1))
            config["next_report"] = record_id + 1
            config["reports"].append({
                "id": record_id,
                "author_id": author_id,
                "target_id": target_id,
                "channel_id": channel_id,
                "reason": reason_text,
                "created_at": int(time.time()),
                "status": "open",
            })
            config["reports"] = config["reports"][-250:]
            return record_id
        try:
            report_id = _change_server(server_id, add_report)
        except Exception:
            log.exception("Could not save a member report.")
            await interaction.reply("No se pudo guardar el reporte. Inténtalo de nuevo más tarde.", private=True)
            return
        await _send_log(
            bot,
            _server_config(server_id),
            f"🚩 Nuevo reporte #{report_id}\nReportado por ID: {author_id}\nMiembro relacionado: {target_id or 'no indicado'}\nCanal ID: {channel_id}\nMotivo: {reason_text[:900]}",
        )
        await interaction.reply(f"Tu reporte #{report_id} fue recibido de forma privada.", private=True)

    @bot.on("MESSAGE_CREATE")
    async def on_security_message(message):
        await _handle_message(bot, message)

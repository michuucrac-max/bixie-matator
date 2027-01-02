"""Authenticated web dashboard for the independent Bixie Matator bot."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiohttp import web
from cryptography.fernet import Fernet, InvalidToken
from matador import ApiError, OAuthApp, Permissions

from .discord_import import import_discord_structure

from .commands import auto_react, automessages, birthday, bridge, channel_permissions, community, economy, embeds, emoji, experience, giveaways, imports, invites, role_schedule, role_setup, security, templates, tickets, uploads, utility, voice_rooms
from .commands.roles import extract_option_id

log = logging.getLogger("bixie_matator.web_dashboard")

SESSION_COOKIE = "bixie_matator_web"
STATE_COOKIE = "bixie_matator_oauth_state"
VERIFIER_COOKIE = "bixie_matator_oauth_verifier"
SESSION_MAX_AGE = 30 * 24 * 60 * 60
ADMIN_BITS = (1 << 0) | (1 << 1)
MANAGE_ROLES_BIT = 1 << 2
MANAGE_CHANNELS_BIT = 1 << 3
_STATIC = Path(__file__).with_name("static")


def _json(data: Any, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


def _int_mask(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(str(value), 0))
    except (TypeError, ValueError):
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0


def _normalise_servers(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, Mapping):
        raw = raw.get("servers", raw.get("data", []))
    if isinstance(raw, Mapping):
        raw = list(raw.values())
    if not isinstance(raw, list):
        return []
    result = []
    for server in raw:
        if not isinstance(server, Mapping) or not server.get("id"):
            continue
        result.append({
            "id": str(server["id"]),
            "name": str(server.get("name") or "Servidor Matator")[:100],
            "icon": str(server.get("icon") or ""),
            "owner": bool(server.get("owner")),
            "permissions": _int_mask(server.get("permissions")),
        })
    return result


def _server_permission(server: Mapping[str, Any]) -> int:
    return _int_mask(server.get("permissions"))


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


def _cached_choices(bot: Any, server_id: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    server = _server_cache(bot, server_id)
    raw_channels = server.get("channels", []) if isinstance(server, Mapping) else []
    raw_roles = server.get("roles", []) if isinstance(server, Mapping) else []
    channels = [
        {"id": str(item["id"]), "name": str(item.get("name") or item["id"]), "kind": str(item.get("kind") or item.get("type") or "text")}
        for item in raw_channels
        if isinstance(item, Mapping) and item.get("id")
    ] if isinstance(raw_channels, list) else []
    roles = [
        {"id": str(item["id"]), "name": str(item.get("name") or item["id"])}
        for item in raw_roles
        if isinstance(item, Mapping) and item.get("id")
    ] if isinstance(raw_roles, list) else []
    return channels, roles


def _valid_channel(bot: Any, server_id: str, channel_id: Any, *, kinds: set[str] | None = None) -> bool:
    value = str(channel_id or "")
    if not value:
        return False
    channels, _roles = _cached_choices(bot, server_id)
    allowed = kinds or {"text", "announcement"}
    return any(item["id"] == value and item["kind"].casefold() in allowed for item in channels)


def _valid_role(bot: Any, server_id: str, role_id: Any) -> bool:
    value = str(role_id or "")
    if not value or value == server_id:
        return False
    _channels, roles = _cached_choices(bot, server_id)
    return any(item["id"] == value for item in roles)


def _state_config(state: Mapping[str, Any], server_id: str) -> dict[str, Any]:
    servers = state.get("servers", {})
    value = servers.get(server_id) if isinstance(servers, Mapping) else None
    return dict(value) if isinstance(value, Mapping) else {}


def _dashboard_session_paths() -> tuple[Path, Path]:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    state_dir = home / ".state"
    return state_dir / "dashboard-sessions.enc", state_dir / "dashboard-session.key"


def _dashboard_session_cipher() -> Fernet:
    store_path, key_path = _dashboard_session_paths()
    key_path.parent.mkdir(parents=True, exist_ok=True)
    if not key_path.exists():
        if store_path.exists():
            raise RuntimeError(
                "La clave de las sesiones de Matator no está disponible. "
                "Se conserva el archivo cifrado para evitar invalidar las sesiones silenciosamente."
            )
        generated_key = Fernet.generate_key()
        try:
            descriptor = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            key = key_path.read_bytes().strip()
        else:
            with os.fdopen(descriptor, "wb") as key_file:
                key_file.write(generated_key + b"\n")
                key_file.flush()
                os.fsync(key_file.fileno())
            key = generated_key
    else:
        key = key_path.read_bytes().strip()
    try:
        os.chmod(key_path, 0o600)
        return Fernet(key)
    except (OSError, ValueError) as error:
        raise RuntimeError("No se pudo abrir la clave cifrada de las sesiones de Matator.") from error


_SESSION_FIELDS = (
    "user",
    "access_token",
    "refresh_token",
    "access_expires_at",
    "expires_at",
    "csrf_token",
    "servers_cache",
)


def _load_dashboard_sessions() -> dict[str, dict[str, Any]]:
    store_path, _key_path = _dashboard_session_paths()
    if not store_path.exists():
        return {}
    try:
        decrypted = _dashboard_session_cipher().decrypt(store_path.read_bytes())
        payload = json.loads(decrypted.decode("utf-8"))
    except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError, OSError) as error:
        raise RuntimeError(
            "No se pudieron recuperar las sesiones cifradas de Matator. "
            "El archivo se conserva para evitar cerrar las sesiones por accidente."
        ) from error
    if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("sessions"), dict):
        raise RuntimeError("El archivo de sesiones de Matator tiene un formato no compatible.")

    now = time.time()
    restored: dict[str, dict[str, Any]] = {}
    for session_id, record in payload["sessions"].items():
        if not isinstance(record, dict):
            continue
        try:
            if float(record.get("expires_at", 0)) <= now:
                continue
        except (TypeError, ValueError):
            continue
        if not isinstance(record.get("user"), dict) or not record.get("access_token"):
            continue
        session = {field: record.get(field) for field in _SESSION_FIELDS}
        session["refresh_lock"] = asyncio.Lock()
        restored[str(session_id)] = session
    return restored


async def _persist_dashboard_sessions(app: web.Application) -> None:
    async with app["dashboard_sessions_lock"]:
        now = time.time()
        sessions = {}
        for session_id, session in app["dashboard_sessions"].items():
            if not isinstance(session, dict):
                continue
            try:
                if float(session.get("expires_at", 0)) <= now:
                    continue
            except (TypeError, ValueError):
                continue
            sessions[str(session_id)] = {field: session.get(field) for field in _SESSION_FIELDS}

        payload = json.dumps(
            {"version": 1, "sessions": sessions},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        encrypted = _dashboard_session_cipher().encrypt(payload)
        store_path, _key_path = _dashboard_session_paths()
        store_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = store_path.with_name(store_path.name + "." + secrets.token_hex(6) + ".tmp")
        descriptor = os.open(str(temporary_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as session_file:
                session_file.write(encrypted)
                session_file.flush()
                os.fsync(session_file.fileno())
            os.replace(temporary_path, store_path)
            os.chmod(store_path, 0o600)
        finally:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def _session_from(request: web.Request) -> dict[str, Any] | None:
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return None
    sessions = request.app["dashboard_sessions"]
    session = sessions.get(token)
    if not isinstance(session, dict):
        return None
    if float(session.get("expires_at", 0)) <= time.time():
        sessions.pop(token, None)
        return None
    return session


async def _active_session(request: web.Request) -> dict[str, Any]:
    session = _session_from(request)
    if not session:
        raise web.HTTPUnauthorized(text="Inicia sesión con Matator para continuar.")
    if float(session.get("access_expires_at", 0)) <= time.time() + 60:
        lock = session["refresh_lock"]
        async with lock:
            if float(session.get("access_expires_at", 0)) <= time.time() + 60:
                refresh_token = str(session.get("refresh_token") or "")
                session_id = request.cookies.get(SESSION_COOKIE, "")
                if not refresh_token:
                    request.app["dashboard_sessions"].pop(session_id, None)
                    await _persist_dashboard_sessions(request.app)
                    raise web.HTTPUnauthorized(text="La sesión venció. Inicia sesión de nuevo.")
                try:
                    refreshed = await request.app["oauth"].refresh(refresh_token)
                except Exception:
                    request.app["dashboard_sessions"].pop(session_id, None)
                    await _persist_dashboard_sessions(request.app)
                    raise web.HTTPUnauthorized(text="La sesión venció. Inicia sesión de nuevo.")
                session["access_token"] = str(refreshed.get("access_token") or "")
                session["refresh_token"] = str(refreshed.get("refresh_token") or refresh_token)
                session["access_expires_at"] = time.time() + int(refreshed.get("expires_in") or 3600)
                session["servers_cache"] = None
                # Save a rotated refresh token before another process restart.
                await _persist_dashboard_sessions(request.app)
    return session


def _require_csrf(request: web.Request, session: Mapping[str, Any]) -> None:
    supplied = str(request.headers.get("X-CSRF-Token") or "")
    expected = str(session.get("csrf_token") or "")
    if not supplied or not expected or not hmac.compare_digest(supplied, expected):
        raise web.HTTPForbidden(text="La validación de seguridad de la sesión no coincide.")


async def _user_servers(request: web.Request, session: dict[str, Any]) -> list[dict[str, Any]]:
    cached = session.get("servers_cache")
    if isinstance(cached, Mapping) and float(cached.get("expires_at", 0)) > time.time():
        return list(cached.get("servers") or [])
    try:
        raw = await request.app["oauth"].servers(str(session["access_token"]))
    except ApiError as error:
        if error.status in (401, 403):
            session["access_expires_at"] = 0
            raise web.HTTPUnauthorized(text="La sesión de Matator venció. Inicia sesión de nuevo.")
        raise
    servers = _normalise_servers(raw)
    session["servers_cache"] = {"servers": servers, "expires_at": time.time() + 20}
    return servers


async def _require_server(
    request: web.Request,
    session: dict[str, Any],
    server_id: str,
    permission_bits: int = ADMIN_BITS,
) -> dict[str, Any]:
    servers = await _user_servers(request, session)
    record = next((item for item in servers if item["id"] == server_id), None)
    if not record:
        raise web.HTTPForbidden(text="Tu cuenta no tiene acceso a este servidor Matator.")
    if not record.get("owner") and not (_server_permission(record) & permission_bits):
        raise web.HTTPForbidden(text="Necesitas permisos de administración para modificar este módulo.")
    return record


def _dashboard_snapshot(bot: Any, server_id: str, server_access: Mapping[str, Any]) -> dict[str, Any]:
    channels, roles = _cached_choices(bot, server_id)
    security_config = security._server_config(server_id)
    community_config = community._server_config(server_id)
    experience_config = _state_config(experience._read_state(), server_id)
    ticket_config = tickets._config(server_id)
    economy_config = economy._config(server_id)
    autoreact_rules = auto_react._read_state()["servers"].get(server_id, [])
    birthday_config = _state_config(birthday._read_state(), server_id)
    automessage_rules = automessages._read_state()["servers"].get(server_id, [])
    scheduled_roles = role_schedule._schedule_list(server_id)
    voice_record = voice_rooms._server_record(voice_rooms._read_state(), server_id)
    relay_config = bridge._config_for_server(server_id)
    giveaway_records = giveaways._read_state()["servers"].get(server_id, [])
    role_setup_state = role_setup._read_state()
    server_emoji = emoji._emoji_records(bot, server_id)
    server_role_ids = role_setup_state.get("autoroles", {}).get(server_id, [])
    server_role_names = {
        str(item.get("id") or ""): str(item.get("name") or item.get("id") or "")
        for item in roles if isinstance(item, Mapping) and item.get("id")
    }
    reaction_panels = [
        {
            "channel_id": str(item.get("channel_id") or ""),
            "message_id": str(item.get("message_id") or ""),
            "roles": [
                {
                    "emoji": str(entry.get("emoji") or ""),
                    "role_id": str(entry.get("role_id") or ""),
                    "role_name": str(entry.get("role_name") or ""),
                }
                for entry in item.get("roles", [])
                if isinstance(entry, Mapping)
            ],
        }
        for item in role_setup_state.get("reaction_panels", [])
        if isinstance(item, Mapping) and str(item.get("server_id") or "") == server_id
    ][:50]
    counter_records = [
        {"channel_id": str(item.get("channel_id") or ""), "kind": str(item.get("kind") or ""),
         "label": str(item.get("label") or ""), "role_id": str(item.get("role_id") or ""),
         "original_name": str(item.get("original_name") or ""), "channel_kind": str(item.get("channel_kind") or "text")}
        for item in role_setup_state.get("counters", [])
        if isinstance(item, Mapping) and str(item.get("server_id") or "") == server_id
    ][:100]

    welcome = community_config.get("welcome")
    farewell = community_config.get("farewell")
    return {
        "server": {
            "id": server_id,
            "name": str(server_access.get("name") or "Servidor Matator"),
            "icon": str(server_access.get("icon") or ""),
            "owner": bool(server_access.get("owner")),
        },
        "channels": channels,
        "roles": roles,
        "channel_permissions": [
            {
                "id": item["id"],
                "name": item["name"],
                "kind": item["kind"],
                "overwrites": [
                    {
                        "target": entry["target"],
                        "member": bool(entry["member"]),
                        "allow": int(entry["allow"]),
                        "deny": int(entry["deny"]),
                    }
                    for entry in channel_permissions._channel_overwrites(item)
                ],
            }
            for item in (
                _server_cache(bot, server_id).get("channels", [])
                if isinstance(_server_cache(bot, server_id), Mapping)
                and isinstance(_server_cache(bot, server_id).get("channels", []), list)
                else []
            )
            if isinstance(item, Mapping) and item.get("id")
        ],
        "security": {
            "enabled": bool(security_config.get("enabled")),
            "rules": dict(security_config.get("rules") or {}),
            "spam_limit": int(security_config.get("spam_limit") or 6),
            "max_mentions": int(security_config.get("max_mentions") or 5),
            "spam_window_seconds": int(security_config.get("spam_window_seconds") or 8),
            "caps_min_characters": int(security_config.get("caps_min_characters") or 12),
            "caps_percent": int(security_config.get("caps_percent") or 80),
            "blocked_words": list(security_config.get("blocked_words") or [])[:100],
            "allowed_domains": list(security_config.get("allowed_domains") or [])[:100],
            "honeypot_channel_id": str(security_config.get("honeypot_channel_id") or ""),
            "log_channel_id": str(security_config.get("log_channel_id") or ""),
            "exempt_channels": list(security_config.get("exempt_channels") or [])[:100],
            "exempt_roles": list(security_config.get("exempt_roles") or [])[:100],
        },
        "moderation": {
            "warnings": [dict(item) for item in security_config.get("warnings", []) if isinstance(item, Mapping)][-100:],
            "cases": [dict(item) for item in security_config.get("cases", []) if isinstance(item, Mapping)][-100:],
            "reports": [dict(item) for item in security_config.get("reports", []) if isinstance(item, Mapping)][-250:],
            "open_reports": sum(1 for item in security_config.get("reports", []) if isinstance(item, Mapping) and item.get("status") == "open"),
        },
        "community": {
            "welcome": dict(welcome) if isinstance(welcome, Mapping) else None,
            "farewell": dict(farewell) if isinstance(farewell, Mapping) else None,
            "suggestion_channel_id": str(community_config.get("suggestion_channel_id") or ""),
            "introduction_channel_id": str(community_config.get("introduction_channel_id") or ""),
            "verification_panels": len(community._verification_panels(community_config)),
            "verification_list": [
                {"id": str(item.get("id") or ""), "name": str(item.get("name") or "Panel CAPTCHA"),
                 "channel_id": str(item.get("channel_id") or ""), "role_name": str(item.get("role_name") or ""),
                 "method": str(item.get("method") or "buttons"), "enabled": bool(item.get("enabled", True))}
                for item in community._verification_panels(community_config)
            ][:20],
            "anonymous": {
                "enabled": bool((community_config.get("anonymous") or {}).get("enabled")) if isinstance(community_config.get("anonymous"), Mapping) else False,
                "channel_id": str((community_config.get("anonymous") or {}).get("channel_id") or "") if isinstance(community_config.get("anonymous"), Mapping) else "",
                "cooldown_seconds": int((community_config.get("anonymous") or {}).get("cooldown_seconds") or 30) if isinstance(community_config.get("anonymous"), Mapping) else 30,
            },
            "confessions": {
                "enabled": bool((community_config.get("confessions") or {}).get("enabled")) if isinstance(community_config.get("confessions"), Mapping) else False,
                "channel_id": str((community_config.get("confessions") or {}).get("channel_id") or "") if isinstance(community_config.get("confessions"), Mapping) else "",
                "cooldown_seconds": int((community_config.get("confessions") or {}).get("cooldown_seconds") or 120) if isinstance(community_config.get("confessions"), Mapping) else 120,
            },
            "suggestions": len(community_config.get("suggestions") or []),
            "suggestion_list": [
                {
                    "channel_id": str(item.get("channel_id") or ""),
                    "message_id": str(item.get("message_id") or ""),
                    "text": str(item.get("text") or "")[:2000],
                    "author_id": str(item.get("author_id") or ""),
                    "author_name": str(item.get("author_name") or "Miembro de la comunidad"),
                    "status": str(item.get("status") or "open"),
                    "up_votes": sum(1 for value in (item.get("votes") or {}).values() if value == "up") if isinstance(item.get("votes"), Mapping) else 0,
                    "down_votes": sum(1 for value in (item.get("votes") or {}).values() if value == "down") if isinstance(item.get("votes"), Mapping) else 0,
                    "created_at": int(item.get("created_at") or 0),
                    "reviewed_at": int(item.get("reviewed_at") or 0),
                }
                for item in community_config.get("suggestions", [])
                if isinstance(item, Mapping)
            ][-100:],
        },
        "experience": {
            "enabled": bool(experience_config.get("enabled")),
            "announce_channel_id": str(experience_config.get("announce_channel_id") or ""),
            "level_rewards": [
                {"level": int(level), "role_id": str(item.get("role_id") or ""), "role_name": str(item.get("role_name") or "")}
                for level, item in sorted((experience_config.get("level_rewards") or {}).items(), key=lambda pair: int(pair[0]) if str(pair[0]).isdigit() else 10_000)
                if str(level).isdigit() and isinstance(item, Mapping) and item.get("role_id")
            ],
            "members_count": len(experience_config.get("members", {})) if isinstance(experience_config.get("members"), Mapping) else 0,
        },
        "tickets": {
            "enabled": bool(ticket_config.get("enabled")),
            "staff_roles": list(ticket_config.get("staff_roles") or []),
            "log_channel_id": str(ticket_config.get("log_channel_id") or ""),
            "panel_channel_id": str(ticket_config.get("panel_channel_id") or ""),
            "panel_message_id": str(ticket_config.get("panel_message_id") or ""),
            "ticket_types": {str(key): dict(value) for key, value in (ticket_config.get("ticket_types") or {}).items() if isinstance(value, Mapping)},
            "open_tickets": [
                {
                    "channel_id": str(item.get("channel_id") or key),
                    "channel_name": str(item.get("channel_name") or key),
                    "member_id": str(item.get("member_id") or ""),
                    "created_at": int(item.get("created_at") or 0),
                }
                for key, item in ticket_config.get("tickets", {}).items()
                if isinstance(item, Mapping) and item.get("status") == "open"
            ][:50],
        },
        "economy": {
            "enabled": bool(economy_config.get("enabled")),
            "currency_name": str(economy_config.get("currency_name") or "Bixcoins"),
            "work_reward": int(economy_config.get("work_reward") or 25),
            "work_cooldown_seconds": int(economy_config.get("work_cooldown_seconds") or 3600),
            "daily_reward": int(economy_config.get("daily_reward") or 100),
            "accounts_count": len(economy_config.get("accounts", {})) if isinstance(economy_config.get("accounts"), Mapping) else 0,
            "shop": [
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("name") or ""),
                    "description": str(item.get("description") or ""),
                    "price": int(item.get("price") or 0),
                }
                for item in economy_config.get("shop", [])
                if isinstance(item, Mapping)
            ][:50],
        },
        "autoreact": [
            {
                "channel_id": str(item.get("channel_id") or ""),
                "channel_name": str(item.get("channel_name") or ""),
                "emoji": str(item.get("emoji") or ""),
                "keyword": str(item.get("keyword") or ""),
            }
            for item in autoreact_rules
            if isinstance(item, Mapping)
        ][:100] if isinstance(autoreact_rules, list) else [],
        "birthday": {
            "channel_id": str(birthday_config.get("channel_id") or ""),
            "timezone": str(birthday_config.get("timezone") or "UTC"),
            "members_count": len(birthday_config.get("members", {})) if isinstance(birthday_config.get("members"), Mapping) else 0,
        },
        "automessages": [
            {"id": str(item.get("id") or ""), "channel_id": str(item.get("channel_id") or ""), "trigger": str(item.get("trigger") or ""), "response": str(item.get("response") or ""), "role_id": str(item.get("role_id") or "")}
            for item in automessage_rules if isinstance(item, Mapping)
        ][:100] if isinstance(automessage_rules, list) else [],
        "role_schedules": [
            {"id": str(item.get("id") or ""), "member_id": str(item.get("user_id") or ""), "role_id": str(item.get("role_id") or ""), "action": str(item.get("action") or ""), "due_at": int(float(item.get("due_at") or 0)), "status": str(item.get("status") or ""), "attempts": int(item.get("attempts") or 0), "last_error": str(item.get("last_error") or "")[:180]}
            for item in scheduled_roles if isinstance(item, Mapping)
        ][:100],
        "voice_rooms": {
            "panel_channel_id": str(voice_record.get("panel_channel_id") or ""),
            "panel_message_id": str(voice_record.get("panel_message_id") or ""),
            "rooms": [
                {"channel_id": str(item.get("channel_id") or ""), "owner_id": str(item.get("owner_id") or ""), "name": str(item.get("name") or ""), "visibility": str(item.get("visibility") or "public"), "created_at": int(item.get("created_at") or 0), "allowed_user_ids": list(item.get("allowed_user_ids") or [])}
                for item in voice_record.get("rooms", []) if isinstance(item, Mapping)
            ][:100],
        },
        "bridge": {
            "configured": bool(relay_config),
            "matator_channel_id": str((relay_config or {}).get("matator_channel_id") or ""),
            "discord_server_id": str((relay_config or {}).get("discord_server_id") or ""),
            "discord_invite_url": str((relay_config or {}).get("discord_invite_url") or ""),
        },
        "templates": {
            "channel_templates": sorted(templates._CHANNEL_TEMPLATES),
            "role_templates": sorted(templates._ROLE_TEMPLATES),
        },
        "invites": {"available": True},
        "giveaways": [
            {"message_id": str(item.get("message_id") or ""), "channel_id": str(item.get("channel_id") or ""),
             "prize": str(item.get("prize") or ""), "ends_at": int(item.get("ends_at") or 0),
             "winner_count": int(item.get("winner_count") or 1), "entrants_count": len(item.get("entrants", [])) if isinstance(item.get("entrants"), list) else 0,
             "status": str(item.get("status") or "active"), "winner_ids": list(item.get("winner_ids") or [])[:10]}
            for item in giveaway_records if isinstance(item, Mapping)
        ][:100],
        "emojis": [{"name": str(item.get("name") or "")[:32], "animated": bool(item.get("animated"))}
                   for item in server_emoji if item.get("name")][:200],
        "role_setup": {
            "autoroles": [{"role_id": str(role_id), "role_name": server_role_names.get(str(role_id), str(role_id))}
                          for role_id in server_role_ids],
            "reaction_panels": reaction_panels,
            "counters": counter_records,
        },
    }


def _require_boolean(payload: Mapping[str, Any], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"El campo {key} debe ser verdadero o falso.")
    return value


def _clean_text_list(value: Any, *, limit: int, max_length: int, label: str) -> list[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"La lista de {label} no es válida.")
    result = []
    seen = set()
    for raw in value:
        text = str(raw or "").strip()
        if not text or len(text) > max_length:
            raise ValueError(f"Cada elemento de {label} debe tener entre 1 y {max_length} caracteres.")
        marker = text.casefold()
        if marker not in seen:
            result.append(text)
            seen.add(marker)
    return result



async def _save_channels(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    allowed_kinds = {"text", "announcement", "voice", "forum", "category"}

    def clean_name(value: Any) -> str:
        name = str(value or "").strip()
        if not name or len(name) > 100:
            raise ValueError("El nombre del canal debe tener entre 1 y 100 caracteres.")
        if any(ord(char) < 32 or char in {"@", "#", "/", "\\", ":"} for char in name):
            raise ValueError("El nombre del canal contiene caracteres no permitidos.")
        return name

    cache = _server_cache(bot, server_id)
    cached_channels = cache.get("channels", []) if isinstance(cache, Mapping) else []
    cached_channels = [item for item in cached_channels if isinstance(item, Mapping)]

    if action == "create":
        name = clean_name(payload.get("name"))
        kind = str(payload.get("kind") or "text").strip().casefold()
        if kind not in allowed_kinds:
            raise ValueError("Selecciona un tipo de canal válido.")
        if any(str(item.get("name") or "").casefold() == name.casefold() for item in cached_channels):
            raise ValueError("Ya existe un canal con ese nombre en la caché actual.")
        created = await bot.channels.create(server_id, name=name, kind=kind)
        channel_id = str(created.get("id") or created.get("channel_id") or "") if isinstance(created, Mapping) else ""
        if not channel_id:
            raise RuntimeError("Matator no devolvió el ID del nuevo canal.")
        return {"action": "create", "channel_id": channel_id, "name": name, "kind": kind}

    channel_id = str(payload.get("channel_id") or "").strip()
    if not _valid_channel(bot, server_id, channel_id, kinds=allowed_kinds):
        raise ValueError("Selecciona un canal que pertenezca a este servidor.")
    existing = next((item for item in cached_channels if str(item.get("id") or "") == channel_id), None)
    if not isinstance(existing, Mapping):
        raise ValueError("No se pudo verificar el canal en la caché actual de Matator.")

    if action == "rename":
        name = clean_name(payload.get("name"))
        if any(
            str(item.get("id") or "") != channel_id
            and str(item.get("name") or "").casefold() == name.casefold()
            for item in cached_channels
        ):
            raise ValueError("Ya existe otro canal con ese nombre.")
        await bot.channels.edit(channel_id, name=name)
        return {"action": "rename", "channel_id": channel_id, "name": name}

    if action == "delete":
        if payload.get("confirm") is not True:
            raise ValueError("Confirma la eliminación del canal.")
        if str(existing.get("kind") or existing.get("type") or "").casefold() == "category":
            category_id = channel_id
            children = [
                str(item.get("name") or item.get("id") or "canal")
                for item in cached_channels
                if str(item.get("parent_id") or item.get("parentId") or "") == category_id
            ]
            if children:
                raise ValueError("No se puede eliminar una categoría que todavía contiene canales. Mueve o elimina primero sus canales.")
        await bot.channels.delete(channel_id)
        return {"action": "delete", "channel_id": channel_id}

    raise ValueError("Selecciona crear, renombrar o eliminar un canal.")

async def _save_roles(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "create":
        name = str(payload.get("name") or "").strip()
        if not name or len(name) > 100:
            raise ValueError("El nombre del rol debe tener entre 1 y 100 caracteres.")
        await bot.roles.create(server_id, name=name, permissions=Permissions(0))
        return {"action": "create", "name": name}
    role_id = str(payload.get("role_id") or "").strip()
    if not _valid_role(bot, server_id, role_id):
        raise ValueError("Selecciona un rol existente de este servidor.")
    if action == "rename":
        name = str(payload.get("name") or "").strip()
        if not name or len(name) > 100:
            raise ValueError("El nombre del rol debe tener entre 1 y 100 caracteres.")
        await bot.roles.edit(server_id, role_id, name=name)
        return {"action": "rename", "role_id": role_id, "name": name}
    if action == "delete":
        if payload.get("confirm") is not True:
            raise ValueError("Confirma la eliminación del rol.")
        await bot.roles.delete(server_id, role_id)
        return {"action": "delete", "role_id": role_id}
    if action in {"assign", "remove"}:
        member_id = str(payload.get("member_id") or "").strip()
        if not member_id:
            raise ValueError("Escribe el ID del miembro al que quieres cambiar el rol.")
        if action == "assign":
            await bot.members.add_role(server_id, member_id, role_id)
        else:
            await bot.members.remove_role(server_id, member_id, role_id)
        return {"action": action, "role_id": role_id, "member_id": member_id}
    raise ValueError("Selecciona crear, renombrar, eliminar, asignar o retirar un rol.")


async def _save_channel_permissions(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    channel_id = str(payload.get("channel_id") or "").strip()
    role_id = str(payload.get("role_id") or server_id).strip()
    permission = str(payload.get("permission") or "").strip()
    mode = str(payload.get("mode") or "").strip().casefold()
    if not _valid_channel(bot, server_id, channel_id, kinds={"text", "announcement", "forum", "category"}):
        raise ValueError("Selecciona un canal o categoría de este servidor.")
    if role_id != server_id and not _valid_role(bot, server_id, role_id):
        raise ValueError("Selecciona un rol válido o @everyone.")
    if permission not in channel_permissions.CHANNEL_PERMISSION_TABLE:
        raise ValueError("Selecciona un permiso de canal válido.")
    if mode not in {"allow", "deny", "inherit"}:
        raise ValueError("Selecciona permitir, denegar o heredar.")
    channel = channel_permissions._channel_record(bot, server_id, channel_id)
    if not isinstance(channel, Mapping):
        raise ValueError("No se pudo verificar el canal en la caché actual de Matator.")
    await channel_permissions._set_channel_permission(
        bot, server_id, channel_id, channel, role_id, permission, mode,
    )


def _save_security(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    current = security._server_config(server_id)
    enabled = _require_boolean(payload, "enabled") if "enabled" in payload else bool(current.get("enabled"))
    rules = dict(current.get("rules") or {})
    if "rules" in payload:
        incoming = payload["rules"]
        if not isinstance(incoming, Mapping):
            raise ValueError("Las reglas de seguridad no tienen un formato válido.")
        for key, value in incoming.items():
            if key not in {"spam", "links", "invites", "caps", "mentions", "blocked_words"} or not isinstance(value, bool):
                raise ValueError("Se recibió un filtro desconocido o un valor no válido.")
            rules[key] = value

    blocked = _clean_text_list(payload["blocked_words"], limit=100, max_length=80, label="palabras bloqueadas") if "blocked_words" in payload else None
    domains = None
    if "allowed_domains" in payload:
        raw_domains = _clean_text_list(payload["allowed_domains"], limit=100, max_length=253, label="dominios permitidos")
        domains = []
        for value in raw_domains:
            normalised = security._normalise_domain(value)
            if not normalised:
                raise ValueError(f"El dominio «{value}» no es válido.")
            domains.append(normalised)

    channel_fields = {}
    for key in ("honeypot_channel_id", "log_channel_id"):
        if key in payload:
            value = str(payload.get(key) or "").strip()
            if value and not security._valid_text_channel(bot, server_id, value):
                raise ValueError(f"El canal de {key} no pertenece a este servidor o no es de texto.")
            channel_fields[key] = value

    exempt_channels = None
    if "exempt_channels" in payload:
        exempt_channels = _clean_text_list(payload["exempt_channels"], limit=100, max_length=100, label="canales exentos")
        if any(not security._valid_text_channel(bot, server_id, item) for item in exempt_channels):
            raise ValueError("Todos los canales exentos deben pertenecer a este servidor.")
    exempt_roles = None
    if "exempt_roles" in payload:
        exempt_roles = _clean_text_list(payload["exempt_roles"], limit=100, max_length=100, label="roles exentos")
        if any(not security._valid_role(bot, server_id, item) for item in exempt_roles):
            raise ValueError("Todos los roles exentos deben pertenecer a este servidor.")

    def change(config):
        config["enabled"] = enabled
        config["rules"] = rules
        if blocked is not None:
            config["blocked_words"] = blocked
        if domains is not None:
            config["allowed_domains"] = domains
        for key, minimum, maximum in (
            ("spam_limit", 2, 30),
            ("max_mentions", 1, 25),
            ("spam_window_seconds", 2, 120),
            ("caps_min_characters", 5, 100),
            ("caps_percent", 50, 100),
        ):
            if key in payload:
                value = payload[key]
                if isinstance(value, bool):
                    raise ValueError(f"{key} debe ser un número entero.")
                try:
                    number = int(value)
                except (TypeError, ValueError):
                    raise ValueError(f"{key} debe ser un número entero.")
                if str(value).strip() != str(number) or not minimum <= number <= maximum:
                    raise ValueError(f"{key} debe estar entre {minimum} y {maximum}.")
                config[key] = number
        config.update(channel_fields)
        if exempt_channels is not None:
            config["exempt_channels"] = exempt_channels
        if exempt_roles is not None:
            config["exempt_roles"] = exempt_roles
    security._change_server(server_id, change)


def _save_experience(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    current = experience._read_state()["servers"].get(server_id, {})
    enabled = _require_boolean(payload, "enabled") if "enabled" in payload else bool(current.get("enabled"))
    channel_id = str(payload.get("announce_channel_id", current.get("announce_channel_id") or "") or "").strip()
    if channel_id and not experience._channel_belongs_to_server(bot, server_id, channel_id):
        raise ValueError("El canal de avisos debe ser un canal de texto de este servidor.")
    level_rewards = None
    if "level_rewards" in payload:
        raw_rewards = payload["level_rewards"]
        if not isinstance(raw_rewards, list) or len(raw_rewards) > 20:
            raise ValueError("Configura hasta 20 recompensas por nivel.")
        level_rewards = {}
        used_roles = set()
        for item in raw_rewards:
            if not isinstance(item, Mapping):
                raise ValueError("Una recompensa de nivel tiene un formato inválido.")
            level = experience._normalise_reward_level(item.get("level"))
            role_id = str(item.get("role_id") or "").strip()
            safe_role = experience._safe_reward_role(bot, server_id, {"id": role_id})
            if not safe_role:
                raise ValueError("Cada recompensa necesita un rol de este servidor sin permisos privilegiados.")
            if str(level) in level_rewards or role_id in used_roles:
                raise ValueError("No repitas niveles ni roles en las recompensas.")
            level_rewards[str(level)] = {"role_id": role_id, "role_name": safe_role["name"]}
            used_roles.add(role_id)
    def change(config):
        config["enabled"] = enabled
        config["announce_channel_id"] = channel_id or None
        if level_rewards is not None:
            config["level_rewards"] = level_rewards
    experience._change_server(server_id, change)


def _save_tickets(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    current = tickets._config(server_id)
    enabled = _require_boolean(payload, "enabled") if "enabled" in payload else bool(current.get("enabled"))
    staff_roles = list(map(str, current.get("staff_roles") or []))
    if "staff_roles" in payload:
        raw = payload["staff_roles"]
        if not isinstance(raw, list) or len(raw) > 10:
            raise ValueError("Selecciona hasta 10 roles de soporte.")
        staff_roles = []
        for role_id in raw:
            role_id = str(role_id or "").strip()
            if not role_id or role_id in staff_roles or not _valid_role(bot, server_id, role_id):
                raise ValueError("Uno de los roles seleccionados no pertenece a este servidor.")
            staff_roles.append(role_id)
    if enabled and not staff_roles:
        raise ValueError("Añade al menos un rol de soporte antes de activar los tickets.")
    log_channel = str(payload.get("log_channel_id", current.get("log_channel_id") or "") or "").strip()
    if log_channel and not _valid_channel(bot, server_id, log_channel):
        raise ValueError("El canal de registros debe ser un canal de texto de este servidor.")
    panel_channel = str(payload.get("panel_channel_id", current.get("panel_channel_id") or "") or "").strip()
    if panel_channel and not _valid_channel(bot, server_id, panel_channel):
        raise ValueError("El canal del panel debe ser un canal de texto de este servidor.")
    ticket_types = current.get("ticket_types") or tickets._defaults()["ticket_types"]
    if "ticket_types" in payload:
        raw_types = payload["ticket_types"]
        if not isinstance(raw_types, Mapping) or not 1 <= len(raw_types) <= 25:
            raise ValueError("Configura entre 1 y 25 tipos de ticket.")
        ticket_types = {}
        for raw_key, raw_value in raw_types.items():
            key = str(raw_key or "").strip().casefold()
            if not key or len(key) > 32 or not key.replace("_", "").replace("-", "").isalnum() or not isinstance(raw_value, Mapping):
                raise ValueError("Cada tipo de ticket necesita una clave simple y válida.")
            label = str(raw_value.get("label") or "").strip()
            description = str(raw_value.get("description") or "").strip()
            emoji = str(raw_value.get("emoji") or "🎟️").strip()
            if not label or len(label) > 80 or len(description) > 100 or not emoji or len(emoji) > 100:
                raise ValueError("Revisa el nombre, descripción y emoji de cada tipo de ticket.")
            ticket_types[key] = {"label": label, "description": description, "emoji": emoji}
    tickets._change(server_id, lambda config: config.update({
        "enabled": enabled,
        "staff_roles": staff_roles,
        "log_channel_id": log_channel or None,
        "panel_channel_id": panel_channel or None,
        "ticket_types": ticket_types,
    }))


def _save_economy(server_id: str, payload: Mapping[str, Any]) -> None:
    current = economy._config(server_id)
    enabled = _require_boolean(payload, "enabled") if "enabled" in payload else bool(current.get("enabled"))
    changes: dict[str, Any] = {"enabled": enabled}
    if "currency_name" in payload:
        name = str(payload.get("currency_name") or "").strip()
        if not 1 <= len(name) <= 20 or any(ord(char) < 32 for char in name):
            raise ValueError("El nombre de la moneda debe tener entre 1 y 20 caracteres.")
        changes["currency_name"] = name
    for field, minimum, maximum in (
        ("work_reward", 1, economy.MAX_REWARD),
        ("daily_reward", 1, economy.MAX_REWARD),
        ("work_cooldown_minutes", 5, 1440),
    ):
        if field in payload:
            value = payload[field]
            if isinstance(value, bool):
                raise ValueError(f"{field} debe ser un número entero.")
            try:
                number = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{field} debe ser un número entero.")
            if str(value).strip() != str(number) or not minimum <= number <= maximum:
                raise ValueError(f"{field} debe estar entre {minimum} y {maximum}.")
            target = "work_cooldown_seconds" if field == "work_cooldown_minutes" else field
            changes[target] = number * 60 if field == "work_cooldown_minutes" else number

    if "shop_add" in payload:
        item = payload["shop_add"]
        if not isinstance(item, Mapping):
            raise ValueError("El artículo de tienda no tiene un formato válido.")
        name = str(item.get("name") or "").strip()
        description = str(item.get("description") or "").strip()
        price = item.get("price")
        if not name or len(name) > 40 or len(description) > 120:
            raise ValueError("El nombre debe tener hasta 40 caracteres y la descripción hasta 120.")
        if isinstance(price, bool):
            raise ValueError("El precio debe ser un número entero positivo.")
        try:
            price = int(price)
        except (TypeError, ValueError):
            raise ValueError("El precio debe ser un número entero positivo.")
        if not 1 <= price <= economy.MAX_REWARD:
            raise ValueError(f"El precio debe estar entre 1 y {economy.MAX_REWARD}.")
        if len(current.get("shop", [])) >= economy.MAX_ITEMS:
            raise ValueError("La tienda alcanzó su límite de artículos.")
        if any(str(entry.get("name") or "").casefold() == name.casefold() for entry in current["shop"] if isinstance(entry, Mapping)):
            raise ValueError("Ya existe un artículo con ese nombre.")
        changes["shop"] = list(current["shop"]) + [{
            "id": secrets.token_hex(3), "name": name, "description": description, "price": price,
        }]
    if "shop_remove" in payload:
        item_id = str(payload.get("shop_remove") or "").strip()
        if not item_id or not any(str(entry.get("id")) == item_id for entry in current.get("shop", []) if isinstance(entry, Mapping)):
            raise ValueError("Ese artículo ya no existe.")
        changes["shop"] = [entry for entry in current["shop"] if not (isinstance(entry, Mapping) and str(entry.get("id")) == item_id)]
    economy._change(server_id, lambda config: config.update(changes))


def _save_community(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    changes: dict[str, Any] = {}
    for key in ("welcome", "farewell"):
        if key not in payload:
            continue
        value = payload[key]
        if value is None or value is False:
            changes[key] = None
            continue
        if not isinstance(value, Mapping):
            raise ValueError(f"La configuración de {key} no es válida.")
        channel_id = str(value.get("channel_id") or "").strip()
        message = str(value.get("message") or "").strip()
        if not _valid_channel(bot, server_id, channel_id):
            raise ValueError(f"El canal de {key} debe ser un canal de texto de este servidor.")
        if not message or len(message) > 1500:
            raise ValueError(f"El mensaje de {key} debe tener entre 1 y 1500 caracteres.")
        if "@everyone" in message.casefold() or "@here" in message.casefold():
            raise ValueError("Los mensajes comunitarios no pueden incluir menciones masivas.")
        changes[key] = {"channel_id": channel_id, "message": message}

    for key in ("suggestion_channel_id", "introduction_channel_id"):
        if key not in payload:
            continue
        channel_id = str(payload.get(key) or "").strip()
        if channel_id and not _valid_channel(bot, server_id, channel_id):
            raise ValueError(f"El canal {key} debe pertenecer a este servidor.")
        changes[key] = channel_id or None

    for key, default_cooldown in (("anonymous", 30), ("confessions", 120)):
        if key not in payload:
            continue
        raw = payload.get(key)
        if raw is None or raw is False:
            changes[key] = None
            continue
        if not isinstance(raw, Mapping):
            raise ValueError(f"La configuración de {key} no es válida.")
        channel_id = str(raw.get("channel_id") or "").strip()
        enabled = bool(raw.get("enabled"))
        if channel_id and not _valid_channel(bot, server_id, channel_id):
            raise ValueError(f"El canal de {key} debe ser de texto o anuncios en este servidor.")
        if enabled and not channel_id:
            raise ValueError(f"Selecciona un canal antes de activar {key}.")
        try:
            cooldown = int(raw.get("cooldown_seconds", default_cooldown))
        except (TypeError, ValueError):
            raise ValueError("El enfriamiento debe ser un número entero de segundos.")
        if not 5 <= cooldown <= 86_400:
            raise ValueError("El enfriamiento debe estar entre 5 y 86.400 segundos.")
        changes[key] = {"enabled": enabled, "channel_id": channel_id or None, "cooldown_seconds": cooldown}
    community._change_server(server_id, lambda config: config.update(changes))


def _save_autoreact(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    if "rules" not in payload:
        raise ValueError("Falta la lista de reglas.")
    raw_rules = payload["rules"]
    if not isinstance(raw_rules, list) or len(raw_rules) > auto_react._MAX_RULES_PER_SERVER:
        raise ValueError(f"Se admiten hasta {auto_react._MAX_RULES_PER_SERVER} reglas por servidor.")
    channels, _roles = _cached_choices(bot, server_id)
    channel_names = {item["id"]: item["name"] for item in channels}
    clean = []
    seen = set()
    for item in raw_rules:
        if not isinstance(item, Mapping):
            raise ValueError("Una regla de autorreacción tiene un formato no válido.")
        channel_id = str(item.get("channel_id") or "").strip()
        emoji = str(item.get("emoji") or "").strip()
        keyword = str(item.get("keyword") or "").strip()
        if channel_id not in channel_names:
            raise ValueError("Cada autorreacción necesita un canal de texto de este servidor.")
        if not auto_react._valid_emoji(emoji):
            raise ValueError(f"El emoji «{emoji}» no es válido.")
        if len(keyword) > 100:
            raise ValueError("Las palabras clave admiten hasta 100 caracteres.")
        key = (channel_id, emoji, keyword.casefold())
        if key in seen:
            continue
        seen.add(key)
        clean.append({
            "channel_id": channel_id,
            "channel_name": channel_names[channel_id],
            "emoji": emoji,
            "keyword": keyword,
        })
    auto_react._change_server(server_id, lambda rules: rules.__setitem__(slice(None), clean))


def _save_birthday(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    current = _state_config(birthday._read_state(), server_id)
    channel_id = str(payload.get("channel_id", current.get("channel_id") or "") or "").strip()
    timezone = str(payload.get("timezone", current.get("timezone") or "UTC") or "UTC").strip()
    if channel_id and not _valid_channel(bot, server_id, channel_id):
        raise ValueError("Selecciona un canal de texto de este servidor.")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Escribe una zona horaria IANA válida, por ejemplo America/Bogota.")
    birthday._change_server(server_id, lambda config: config.update({
        "channel_id": channel_id or None,
        "timezone": timezone,
    }))


async def _session_me(request: web.Request) -> web.Response:
    session = await _active_session(request)
    servers = await _user_servers(request, session)
    manageable = [
        {
            "id": item["id"],
            "name": item["name"],
            "icon": item["icon"],
            "owner": item["owner"],
        }
        for item in servers
        if item.get("owner") or (_server_permission(item) & ADMIN_BITS)
    ]
    return _json({
        "user": session["user"],
        "servers": manageable,
        "csrf_token": session["csrf_token"],
    })



def _save_automessages(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    raw_rules = payload.get("rules")
    if not isinstance(raw_rules, list) or len(raw_rules) > automessages.MAX_RULES_PER_SERVER:
        raise ValueError(f"Se admiten hasta {automessages.MAX_RULES_PER_SERVER} respuestas automáticas.")
    existing = automessages._read_state()["servers"].get(server_id, [])
    by_id = {str(item.get("id")): item for item in existing if isinstance(item, Mapping)}
    clean = []
    seen = set()
    now = int(time.time() * 1000)
    for item in raw_rules:
        if not isinstance(item, Mapping):
            raise ValueError("Una respuesta automática tiene un formato inválido.")
        channel_id = str(item.get("channel_id") or "").strip()
        trigger = str(item.get("trigger") or "").strip()[:automessages.MAX_TRIGGER_LENGTH]
        response = str(item.get("response") or "").strip()
        role_id = str(item.get("role_id") or "").strip()
        if not _valid_channel(bot, server_id, channel_id):
            raise ValueError("Cada respuesta necesita un canal de texto de este servidor.")
        if len(automessages._normalise_text(trigger)) < 2:
            raise ValueError("Cada frase activadora debe contener al menos dos caracteres.")
        if not response or len(response) > automessages.MAX_RESPONSE_LENGTH:
            raise ValueError("Cada respuesta debe contener entre 1 y 1.600 caracteres.")
        if role_id and not _valid_role(bot, server_id, role_id):
            raise ValueError("Un rol de respuesta automática no pertenece a este servidor.")
        key = (channel_id, automessages._normalise_text(trigger))
        if key in seen:
            raise ValueError("No repitas la misma frase activadora en un canal.")
        seen.add(key)
        old_id = str(item.get("id") or "")
        old = by_id.get(old_id, {})
        clean.append({
            "id": old_id if old_id in by_id else "auto-" + secrets.token_urlsafe(7),
            "channel_id": channel_id,
            "trigger": trigger,
            "response": automessages._safe_text(response, automessages.MAX_RESPONSE_LENGTH),
            "role_id": role_id or None,
            "created_at": int(old.get("created_at") or now),
            "updated_at": now,
        })
    automessages._change_server(server_id, lambda records: records.__setitem__(slice(None), clean))


def _save_role_schedule(bot: Any, server_id: str, actor_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "cancel":
        schedule_id = str(payload.get("schedule_id") or "").strip()
        if not schedule_id:
            raise ValueError("Selecciona una programación para cancelar.")
        cancelled = {"value": False}
        def cancel(state):
            for item in state.get("schedules", []):
                if isinstance(item, dict) and str(item.get("id") or "") == schedule_id and str(item.get("server_id") or "") == server_id and item.get("status") == "pending":
                    item["status"] = "cancelled"
                    cancelled["value"] = True
                    break
        role_schedule._change_state(cancel)
        if not cancelled["value"]:
            raise ValueError("No existe una programación pendiente con ese ID en este servidor.")
        return {"cancelled": schedule_id}
    if action != "add":
        raise ValueError("Selecciona agregar o cancelar.")
    member_id = str(payload.get("member_id") or "").strip()
    role_id = str(payload.get("role_id") or "").strip()
    role_action = str(payload.get("role_action") or "add").strip().casefold()
    minutes = payload.get("minutes")
    if not member_id or not role_id:
        raise ValueError("Selecciona un miembro y un rol.")
    if role_action not in {"add", "remove"}:
        raise ValueError("La acción debe ser asignar o retirar.")
    if isinstance(minutes, bool):
        raise ValueError("El tiempo debe ser un número entero de minutos.")
    try:
        delay = int(minutes)
    except (TypeError, ValueError):
        raise ValueError("El tiempo debe ser un número entero de minutos.")
    if str(minutes).strip() != str(delay) or not 1 <= delay <= 10_080:
        raise ValueError("El tiempo debe estar entre 1 y 10.080 minutos.")
    if not role_schedule._member(bot, server_id, member_id):
        raise ValueError("No pude verificar al miembro en la caché actual de Matator.")
    if not role_schedule._safe_role(bot, server_id, role_id):
        raise ValueError("El rol no existe o tiene permisos privilegiados; no se programó el cambio.")
    return role_schedule._add_schedule(
        server_id, member_id, role_id, role_action,
        time.time() + delay * 60, actor_id,
    )


async def _save_templates(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    target = str(payload.get("target") or "").strip().casefold()
    template_name = str(payload.get("template") or "").strip().casefold()
    prefix = str(payload.get("prefix") or "").strip()
    if target == "channels":
        if not template_name:
            raise ValueError("Selecciona una plantilla de canales.")
        return await templates.apply_channel_template(bot, server_id, template_name, prefix)
    if target == "roles":
        if not template_name:
            raise ValueError("Selecciona una plantilla de roles.")
        return await templates.apply_role_template(bot, server_id, template_name, prefix)
    raise ValueError("Selecciona si quieres aplicar una plantilla de canales o roles.")


async def _save_invites(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "create":
        response = await bot.invites.create(server_id)
        records = [response] if isinstance(response, Mapping) else []
    elif action == "list":
        response = await bot.invites.list(server_id)
        records = response.get("invites", []) if isinstance(response, Mapping) else response
        if not isinstance(records, list):
            raise RuntimeError("Matator devolvió una lista de invitaciones no válida.")
    else:
        raise ValueError("Selecciona crear o consultar invitaciones.")
    result = []
    for item in records[:30]:
        if not isinstance(item, Mapping):
            continue
        url = invites._api_url(item)
        result.append({
            "code": str(item.get("code") or "")[:100],
            "url": url or "",
            "uses": item.get("uses"),
            "expires_at": str(item.get("expires_at") or item.get("expires") or "")[:60],
        })
    return {"invites": result, "created": action == "create"}


async def _save_voice_rooms(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    current = voice_rooms._server_record(voice_rooms._read_state(), server_id)
    if action == "disable":
        channel_id = current["panel_channel_id"]
        message_id = current["panel_message_id"]
        if not channel_id or not message_id:
            raise ValueError("No hay un panel de salas de voz publicado.")
        await bot.messages.edit(channel_id, message_id, content="El panel de salas temporales fue desactivado por la administración.", cards=[], menus=[], buttons=[])
        def clear(state):
            record = state.setdefault("servers", {}).setdefault(server_id, {"panel_channel_id": "", "panel_message_id": "", "rooms": []})
            record["panel_channel_id"] = ""
            record["panel_message_id"] = ""
        voice_rooms._change_state(clear)
        return {"disabled": True}
    if action != "publish":
        raise ValueError("Selecciona publicar o desactivar el panel de salas de voz.")
    channel_id = str(payload.get("channel_id") or "").strip()
    if not _valid_channel(bot, server_id, channel_id):
        raise ValueError("Selecciona un canal de texto válido de este servidor.")
    message = None
    if current["panel_message_id"] and current["panel_channel_id"] == channel_id:
        try:
            message = await bot.messages.edit(channel_id, current["panel_message_id"], **voice_rooms._voice_panel_payload())
        except ApiError as error:
            if error.status != 404:
                raise
    if not message:
        message = await bot.messages.send(channel_id, **voice_rooms._voice_panel_payload())
    message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
    if not message_id:
        raise RuntimeError("Matator no devolvió el ID del panel de salas de voz.")
    voice_rooms._store_panel(server_id, channel_id, message_id)
    return {"published": True, "channel_id": channel_id, "message_id": message_id}


async def _save_bridge(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    current = bridge._config_for_server(server_id)
    if action == "disconnect":
        if not current:
            raise ValueError("Este servidor Matator no tiene una conexión Relay configurada.")
        bridge._change_server(server_id, None)
        await bridge._stop_poller(server_id)
        try:
            await bridge._relay_request("POST", "/matator/disconnect", payload={"matator_server_id": server_id})
        except Exception:
            log.info("Relay remote disconnect did not complete; local configuration was removed.")
        return {"configured": False}
    if action == "configure":
        channel_id = str(payload.get("matator_channel_id") or "").strip()
        if not _valid_channel(bot, server_id, channel_id):
            raise ValueError("Selecciona un canal de texto válido de Matator.")
        discord_server_id = bridge._clean_id(payload.get("discord_server_id"), "Discord server ID")
        invite_url = bridge._validate_discord_invite(payload.get("discord_invite_url"))
        config = {
            "matator_server_id": server_id,
            "matator_channel_id": channel_id,
            "discord_server_id": discord_server_id,
            "discord_invite_url": invite_url,
        }
        result = await bridge._register_server_config(config)
        bridge._change_server(server_id, config)
        await bridge._ensure_poller(bot, server_id)
        return {"configured": True, "active": bool(result.get("active"))}
    if action == "status":
        if not current:
            return {"configured": False, "active": False}
        result = await bridge._relay_request(
            "GET", "/status",
            params={"discord_server_id": str(current["discord_server_id"]), "matator_server_id": server_id},
        )
        return {"configured": True, "active": bool(result.get("active"))}
    raise ValueError("Selecciona configurar, consultar o desconectar Relay.")


async def _save_giveaway(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "create":
        channel_id = str(payload.get("channel_id") or "").strip()
        prize = str(payload.get("prize") or "").strip()
        minutes = payload.get("minutes")
        winners = payload.get("winners", 1)
        for value, label in ((minutes, "La duración"), (winners, "La cantidad de ganadores")):
            if isinstance(value, bool):
                raise ValueError(label + " debe ser un número entero.")
            try:
                parsed = int(value)
            except (TypeError, ValueError):
                raise ValueError(label + " debe ser un número entero.")
            if str(value).strip() != str(parsed):
                raise ValueError(label + " debe ser un número entero.")
            if label == "La duración":
                minutes = parsed
            else:
                winners = parsed
        record = await giveaways._create(bot, server_id, channel_id, prize, minutes, winners)
        return {"created": record}
    if action == "finish":
        message_id = str(payload.get("message_id") or "").strip()
        if not message_id:
            raise ValueError("Selecciona un sorteo activo para finalizar.")
        result = await giveaways._finish(bot, server_id, message_id)
        if not result:
            raise ValueError("No existe un sorteo activo con ese ID en este servidor.")
        return {"finished": result["record"], "message_updated": result["message_error"] is None}
    raise ValueError("Selecciona crear o finalizar un sorteo.")


async def _save_embed(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    channel_id = str(payload.get("channel_id") or "").strip()
    if not _valid_channel(bot, server_id, channel_id, kinds={"text", "announcement"}):
        raise ValueError("Selecciona un canal de texto o anuncios de este servidor.")
    options = dict(payload)
    for key in ("title", "description", "field_name", "field_value"):
        if key in options:
            options[key] = str(options.get(key) or "").replace("@everyone", "@ everyone").replace("@here", "@ here")
    card = embeds.build_embed_card(options)
    message = await bot.messages.send(channel_id, cards=[card])
    message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
    if not message_id:
        raise RuntimeError("Matator no devolvió el ID del mensaje publicado.")
    return {"channel_id": channel_id, "message_id": message_id, "card": card}


async def _save_emoji(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action != "delete":
        raise ValueError("Selecciona eliminar un emoji. Para añadirlo, usa la carga de imagen del dashboard.")
    name = emoji._normalise_emoji_name(payload.get("name"))
    if not name:
        raise ValueError("El nombre debe contener entre 2 y 32 letras, números o guiones bajos.")
    records = emoji._emoji_records(bot, server_id)
    existing = next((str(item.get("name") or "") for item in records if str(item.get("name") or "").casefold() == name), None)
    if not existing:
        raise ValueError("No existe ese emoji en la caché actual del servidor.")
    await bot.servers.delete_emoji(server_id, existing)
    return {"deleted": existing}


async def _upload_emoji(request: web.Request) -> web.Response:
    session = await _active_session(request)
    _require_csrf(request, session)
    server_id = request.match_info["server_id"]
    server_access = await _require_server(request, session, server_id, ADMIN_BITS)
    reader = await request.multipart()
    name = ""
    image_bytes = None
    image_type = ""
    while part := await reader.next():
        if part.name == "name":
            name = (await part.text()).strip()
        elif part.name == "image":
            if image_bytes is not None:
                raise web.HTTPBadRequest(text="Adjunta una sola imagen.")
            image_type = str(part.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if image_type not in emoji._ALLOWED_IMAGE_TYPES:
                raise web.HTTPBadRequest(text="Usa una imagen PNG, JPEG, WebP o GIF.")
            image_bytes = await part.read(decode=False)
            if not image_bytes or len(image_bytes) > emoji.MAX_EMOJI_IMAGE_BYTES:
                raise web.HTTPBadRequest(text="La imagen debe ocupar entre 1 byte y 5 MiB.")
        else:
            await part.release()
    normalised_name = emoji._normalise_emoji_name(name)
    if not normalised_name:
        raise web.HTTPBadRequest(text="El nombre debe contener entre 2 y 32 letras, números o guiones bajos.")
    if image_bytes is None:
        raise web.HTTPBadRequest(text="Adjunta una imagen para el emoji.")
    signatures = {
        "image/png": image_bytes.startswith(bytes((137, 80, 78, 71, 13, 10, 26, 10))),
        "image/jpeg": image_bytes.startswith(bytes((255, 216, 255))),
        "image/gif": image_bytes.startswith((b"GIF87a", b"GIF89a")),
        "image/webp": image_bytes.startswith(b"RIFF") and image_bytes[8:12] == b"WEBP",
    }
    if not signatures.get(image_type, False):
        raise web.HTTPBadRequest(text="El contenido del archivo no coincide con su tipo de imagen.")
    existing = emoji._emoji_records(request.app["bot"], server_id)
    if any(str(item.get("name") or "").casefold() == normalised_name for item in existing):
        raise web.HTTPBadRequest(text="Ya existe un emoji con ese nombre en este servidor.")
    try:
        media = await request.app["bot"].files.upload_media(image_bytes, image_type)
        picture = emoji._picture_name(media)
        await request.app["bot"].servers.add_emoji(server_id, name=normalised_name, picture=picture)
    except ApiError as error:
        log.warning("Matator rejected dashboard emoji upload (HTTP %s).", error.status)
        raise web.HTTPBadGateway(text=f"Matator rechazó la carga del emoji (HTTP {error.status}).")
    except ValueError as error:
        raise web.HTTPBadRequest(text=str(error))
    except Exception:
        log.exception("Dashboard emoji upload failed.")
        raise web.HTTPInternalServerError(text="No se pudo añadir el emoji.")
    refreshed = _dashboard_snapshot(request.app["bot"], server_id, server_access)
    return _json({"ok": True, "dashboard": refreshed, "result": {"created": normalised_name}})


async def _save_role_setup(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    state = role_setup._read_state()
    if action == "reaction_panel_create":
        channel_id = str(payload.get("channel_id") or "").strip()
        if not _valid_channel(bot, server_id, channel_id):
            raise ValueError("Selecciona un canal de texto válido para publicar el panel.")
        raw_roles = payload.get("roles")
        if not isinstance(raw_roles, list) or not 1 <= len(raw_roles) <= role_setup._MAX_PANEL_ROLES:
            raise ValueError(f"Configura entre 1 y {role_setup._MAX_PANEL_ROLES} roles.")
        entries = []
        seen_roles = set()
        seen_emojis = set()
        for item in raw_roles:
            if not isinstance(item, Mapping):
                raise ValueError("Una asociación de emoji y rol tiene un formato incorrecto.")
            role_id = str(item.get("role_id") or "").strip()
            role_name = role_setup._role_name(bot, server_id, role_id)
            emoji_value = role_setup._emoji_key(item.get("emoji"))
            emoji_key = role_setup._emoji_match_key(emoji_value)
            if not role_name:
                raise ValueError("Todos los roles deben existir en este servidor y carecer de permisos privilegiados.")
            if not role_setup._valid_unicode_emoji(emoji_value):
                raise ValueError("Usa un único emoji Unicode válido por cada rol.")
            if role_id in seen_roles or emoji_key in seen_emojis:
                raise ValueError("No repitas roles ni emojis dentro del mismo panel.")
            seen_roles.add(role_id)
            seen_emojis.add(emoji_key)
            entries.append({"emoji": emoji_value, "role_id": role_id, "role_name": role_name})
        title = str(payload.get("title") or "Panel de roles").strip()[:100]
        lines = [
            title,
            "Reacciona con el emoji junto al rol para recibirlo. Retira la reacción para perder el rol.",
            "",
        ]
        lines.extend(f"{entry['emoji']}  {entry['role_name']}" for entry in entries)
        message = await bot.messages.send(channel_id, "\n".join(lines))
        message_id = role_setup._message_id(message)
        if not message_id:
            raise RuntimeError("Matator no devolvió el ID del nuevo panel de roles.")
        panel = {"server_id": server_id, "channel_id": channel_id, "message_id": message_id, "roles": entries}
        def save_panel(state):
            state.setdefault("reaction_panels", [])
            state["reaction_panels"] = [
                item for item in state["reaction_panels"]
                if not (
                    str(item.get("server_id") or "") == server_id
                    and str(item.get("channel_id") or "") == channel_id
                    and str(item.get("message_id") or "") == message_id
                )
            ]
            state["reaction_panels"].append(panel)
        role_setup._change_state(save_panel)
        seeded = 0
        for entry in entries:
            try:
                await bot.messages.react(channel_id, message_id, entry["emoji"])
                seeded += 1
            except Exception:
                log.exception("Could not seed dashboard reaction role emoji %s.", entry["emoji"])
        return {"created": True, "channel_id": channel_id, "message_id": message_id, "seeded_reactions": seeded, "total_reactions": len(entries)}
    if action == "reaction_panel_delete":
        message_id = str(payload.get("message_id") or "").strip()
        state = role_setup._read_state()
        existing = next((
            item for item in state.get("reaction_panels", [])
            if isinstance(item, Mapping)
            and str(item.get("server_id") or "") == server_id
            and str(item.get("message_id") or "") == message_id
        ), None)
        if not message_id or not existing:
            raise ValueError("Selecciona un panel de roles de este servidor.")
        def remove_panel(current):
            current["reaction_panels"] = [
                item for item in current.get("reaction_panels", [])
                if not (
                    str(item.get("server_id") or "") == server_id
                    and str(item.get("message_id") or "") == message_id
                )
            ]
        role_setup._change_state(remove_panel)
        try:
            await bot.messages.edit(
                str(existing.get("channel_id") or ""), message_id,
                content="Este panel de roles por reacción fue desactivado por la administración.",
                cards=[], menus=[], buttons=[],
            )
        except Exception:
            log.info("Reaction-role panel %s was disabled in state, but its public message could not be edited.", message_id)
        return {"disabled": message_id}
    if action in {"autorole_add", "autorole_remove"}:
        role_id = str(payload.get("role_id") or "").strip()
        role_name = role_setup._role_name(bot, server_id, role_id)
        if not role_id or not role_name:
            raise ValueError("Selecciona un rol existente y seguro de este servidor.")
        def change(current):
            roles = current.setdefault("autoroles", {}).setdefault(server_id, [])
            if action == "autorole_add":
                if role_id not in roles:
                    roles.append(role_id)
            else:
                current["autoroles"][server_id] = [item for item in roles if str(item) != role_id]
        role_setup._change_state(change)
        return {"action": action, "role_id": role_id, "role_name": role_name}
    if action == "counter_create":
        kind = str(payload.get("kind") or "").strip().casefold()
        label = str(payload.get("label") or "").strip()
        channel_kind = str(payload.get("channel_kind") or "text").strip().casefold()
        role_id = str(payload.get("role_id") or "").strip() or None
        if kind not in role_setup._COUNTERS:
            raise ValueError("Selecciona un tipo de contador válido.")
        if kind == "role" and (not role_id or not role_setup._role_name(bot, server_id, role_id)):
            raise ValueError("Selecciona un rol existente para el contador.")
        if kind != "role":
            role_id = None
        ok, message, channel_id = await role_setup._create_counter_channel(
            bot, server_id, kind, label, channel_kind, role_id,
        )
        if not ok:
            raise ValueError(message)
        return {"created": True, "channel_id": channel_id, "message": message}
    if action == "counter_delete":
        channel_id = str(payload.get("channel_id") or "").strip()
        existing = next((
            item for item in state.get("counters", [])
            if isinstance(item, Mapping) and str(item.get("server_id") or "") == server_id
            and str(item.get("channel_id") or "") == channel_id
        ), None)
        if not existing or not channel_id:
            raise ValueError("Selecciona un contador de este servidor.")
        original_name = str(existing.get("original_name") or "counter")
        server = role_setup._cached_server(bot, server_id)
        channels = server.get("channels", []) if isinstance(server, Mapping) else []
        current = next((item for item in channels if isinstance(item, Mapping) and str(item.get("id") or "") == channel_id), None)
        if current:
            await bot.channels.edit(channel_id, name=original_name)
        def remove_counter(current_state):
            current_state["counters"] = [
                item for item in current_state.get("counters", [])
                if not (str(item.get("server_id") or "") == server_id and str(item.get("channel_id") or "") == channel_id)
            ]
        role_setup._change_state(remove_counter)
        return {"removed": channel_id, "restored_name": original_name}
    if action == "counter_refresh":
        result = await role_setup._refresh_server_counters(bot, server_id)
        return result
    raise ValueError("Selecciona una acción de autorroles o contadores.")




async def _save_community_action(bot: Any, server_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "verification_create":
        channel_id = str(payload.get("channel_id") or "").strip()
        role_id = str(payload.get("role_id") or "").strip()
        role_info = community._valid_automation_role(bot, server_id, {"id": role_id})
        if not _valid_channel(bot, server_id, channel_id):
            raise ValueError("Selecciona un canal de texto o anuncios válido para el panel CAPTCHA.")
        if not role_info:
            raise ValueError("Selecciona un rol de verificación seguro, sin permisos privilegiados.")
        name = str(payload.get("name") or "").strip()
        title = str(payload.get("title") or "").strip()
        rules_text = str(payload.get("rules") or "").strip()
        method = community._normalise_captcha_method(payload.get("method"))
        try:
            expires = int(payload.get("expires_seconds", 300))
            attempts = int(payload.get("max_attempts", 5))
        except (TypeError, ValueError):
            raise ValueError("La expiración y los intentos deben ser números enteros.")
        if not name or len(name) > 64 or not title or len(title) > 100:
            raise ValueError("El nombre debe tener hasta 64 caracteres y el título hasta 100.")
        if len(rules_text) > 3500:
            raise ValueError("Las reglas admiten hasta 3.500 caracteres.")
        if not method or not 60 <= expires <= 1800 or not 1 <= attempts <= 10:
            raise ValueError("Elige un método CAPTCHA, una expiración entre 60 y 1.800 segundos y entre 1 y 10 intentos.")
        config = community._server_config(server_id)
        current_panels = community._verification_panels(config)
        if len(current_panels) >= community._MAX_VERIFICATION_PANELS:
            raise ValueError(f"Este servidor ya tiene el máximo de {community._MAX_VERIFICATION_PANELS} paneles CAPTCHA.")
        panel = {
            "id": secrets.token_hex(8), "name": name, "channel_id": channel_id,
            "role_id": role_info[0], "role_name": role_info[1], "title": title,
            "rules": rules_text, "method": method, "expires_seconds": expires,
            "max_attempts": attempts, "message_id": "", "enabled": True,
            "created_at": int(time.time()),
        }
        message = await bot.messages.send(
            channel_id,
            cards=[{
                "title": title, "text": rules_text, "color": community._DEFAULT_CARD_COLOUR,
                "fields": [{
                    "name": "Verificación",
                    "value": f"Completa el CAPTCHA de tipo { {'buttons': 'secuencia de palabras', 'code': 'código privado', 'math': 'prueba matemática'}.get(method, 'no disponible') } para recibir **{role_info[1]}**.",
                }],
            }],
            menus=[{
                "id": "bixie_community_verify",
                "hint": "Iniciar el desafío de verificación",
                "choices": [{"value": "start", "label": "Verificar"}],
            }],
            buttons=[],
        )
        message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
        if not message_id:
            raise RuntimeError("Matator no devolvió el ID del mensaje del panel CAPTCHA.")
        panel["message_id"] = message_id
        def save_panel(config_value):
            panels = community._verification_panels(config_value)
            if len(panels) >= community._MAX_VERIFICATION_PANELS:
                raise ValueError("Se alcanzó el máximo de paneles CAPTCHA activos.")
            config_value["verification_panels"] = panels + [panel]
            config_value.pop("verification", None)
        community._change_server(server_id, save_panel)
        return {"created": panel}
    if action in {"verification_disable", "verification_disable_all"}:
        panel_id = str(payload.get("panel_id") or "").strip()
        removed = {"count": 0}
        def disable_panels(config_value):
            current = community._verification_panels(config_value)
            if action == "verification_disable_all":
                removed["count"] = len(current)
                updated = []
            else:
                updated = [item for item in current if str(item.get("id") or "") != panel_id]
                removed["count"] = len(current) - len(updated)
                if not removed["count"]:
                    raise ValueError("No encontré ese panel CAPTCHA activo en este servidor.")
            config_value["verification_panels"] = updated
            config_value.pop("verification", None)
        community._change_server(server_id, disable_panels)
        return {"disabled": removed["count"]}
    if action == "poll":
        channel_id = str(payload.get("channel_id") or "").strip()
        question = str(payload.get("question") or "").strip()
        raw_choices = payload.get("choices")
        choices = [str(item).strip().replace("@everyone", "@ everyone").replace("@here", "@ here") for item in raw_choices] if isinstance(raw_choices, list) else [item.strip().replace("@everyone", "@ everyone").replace("@here", "@ here") for item in str(raw_choices or "").split("|")]
        choices = [item for item in choices if item]
        try:
            hours = int(payload.get("hours", 24))
        except (TypeError, ValueError):
            raise ValueError("La duración de la encuesta debe ser un número entero.")
        if not _valid_channel(bot, server_id, channel_id):
            raise ValueError("Selecciona un canal de texto o anuncios de este servidor.")
        if not 1 <= len(question) <= 250 or not 2 <= len(choices) <= 10 or any(len(item) > 80 for item in choices):
            raise ValueError("Una encuesta necesita una pregunta y entre 2 y 10 opciones de hasta 80 caracteres.")
        if len({item.casefold() for item in choices}) != len(choices):
            raise ValueError("Las opciones de la encuesta deben ser únicas.")
        if not 1 <= hours <= 168:
            raise ValueError("La duración debe estar entre 1 y 168 horas.")
        await bot.messages.send(channel_id, poll={"question": question, "choices": choices, "hours": hours})
        return {"published": True, "type": "poll"}
    if action == "announce":
        channel_id = str(payload.get("channel_id") or "").strip()
        title = str(payload.get("title") or "").strip()
        text_value = str(payload.get("text") or "").strip().replace("@everyone", "@ everyone").replace("@here", "@ here")
        if not _valid_channel(bot, server_id, channel_id) or not 1 <= len(title) <= 100 or not 1 <= len(text_value) <= 3500:
            raise ValueError("Selecciona un canal de texto y completa un título y un texto de anuncio válidos.")
        await bot.messages.send(channel_id, cards=[{"title": title, "text": text_value, "color": community._DEFAULT_CARD_COLOUR}])
        return {"published": True, "type": "announcement"}
    if action == "suggestion_review":
        channel_id = str(payload.get("channel_id") or "").strip()
        message_id = str(payload.get("message_id") or "").strip()
        status = str(payload.get("status") or "").strip().casefold()
        if status not in {"accepted", "declined"}:
            raise ValueError("Selecciona aceptar o rechazar la sugerencia.")
        if not _valid_channel(bot, server_id, channel_id, kinds={"text", "announcement"}):
            raise ValueError("El canal de la sugerencia no pertenece a este servidor.")
        result: dict[str, Any] = {"record": None}
        def review(config_value):
            record = next((
                item for item in config_value.get("suggestions", [])
                if isinstance(item, dict)
                and str(item.get("channel_id") or "") == channel_id
                and str(item.get("message_id") or "") == message_id
                and str(item.get("status") or "open") == "open"
            ), None)
            if record is None:
                return
            record["status"] = status
            record["reviewed_at"] = int(time.time())
            result["record"] = dict(record)
        community._change_server(server_id, review)
        record = result["record"]
        if not record:
            raise ValueError("La sugerencia no existe, ya fue revisada o no pertenece a este servidor.")
        try:
            await bot.messages.edit(
                channel_id,
                message_id,
                cards=[community._suggestion_card(record)],
                menus=[],
                buttons=[],
            )
        except Exception:
            log.exception("Community suggestion review was saved but the public card could not be updated.")
        return {"reviewed": True, "status": status, "message_id": message_id}
    if action == "event":
        name = str(payload.get("name") or "").strip()
        place = str(payload.get("place") or "").strip()
        try:
            starts = community._parse_aware_datetime(payload.get("starts_at"))
            ends = community._parse_aware_datetime(payload.get("ends_at"))
        except (TypeError, ValueError) as error:
            raise ValueError("Usa fechas ISO 8601 con zona horaria, por ejemplo 2027-01-02T18:00:00-05:00.") from error
        if not name or len(name) > 100 or not place or len(place) > 200:
            raise ValueError("El evento necesita un nombre y una ubicación de hasta 200 caracteres.")
        if starts <= int(time.time()) or ends <= starts:
            raise ValueError("El evento debe comenzar en el futuro y terminar después de su inicio.")
        await bot.events.create(server_id, name=name, starts=starts, ends=ends, place=place)
        return {"created": True, "name": name}
    raise ValueError("Acción comunitaria no reconocida.")


async def _save_import(bot: Any, server_id: str, user_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "preview":
        invite_url = str(payload.get("invite_url") or "").strip()
        source_server_id = str(payload.get("source_server_id") or "").strip()
        if not invite_url or len(invite_url) > 300 or not source_server_id or len(source_server_id) > 30 or not source_server_id.isdigit():
            raise ValueError("Escribe una invitación válida de Discord y el ID numérico del servidor de origen.")
        snapshot = await imports.fetch_discord_snapshot(invite_url, source_server_id)
        imports._prune_pending_imports()
        token = secrets.token_urlsafe(12)
        imports._PENDING_IMPORTS[token] = {
            "created_at": time.monotonic(),
            "destination_server_id": server_id,
            "invite_url": invite_url,
            "source_guild_id": source_server_id,
            "snapshot_digest": imports._snapshot_digest(snapshot),
            "user_id": user_id,
            "channel_id": "dashboard:" + server_id,
        }
        counts = imports._snapshot_counts(snapshot)
        guild = snapshot.get("guild") if isinstance(snapshot.get("guild"), Mapping) else {}
        return {
            "preview": {
                "token": token,
                "source_name": str(guild.get("name") or "Servidor de Discord")[:100],
                "source_server_id": source_server_id,
                "counts": counts,
                "channels_without_permissions": True,
            }
        }
    token = str(payload.get("token") or "").strip()
    imports._prune_pending_imports()
    pending = imports._PENDING_IMPORTS.get(token)
    if not token or not isinstance(pending, Mapping):
        raise ValueError("La vista previa venció. Genera una nueva antes de importar.")
    if str(pending.get("destination_server_id") or "") != server_id or str(pending.get("user_id") or "") != user_id:
        raise ValueError("Esta vista previa pertenece a otra persona o servidor.")
    if action == "cancel":
        imports._PENDING_IMPORTS.pop(token, None)
        return {"cancelled": True}
    if action != "confirm":
        raise ValueError("Selecciona vista previa, confirmar o cancelar.")
    imports._PENDING_IMPORTS.pop(token, None)
    latest = await imports.fetch_discord_snapshot(
        str(pending["invite_url"]),
        str(pending["source_guild_id"]),
    )
    if imports._snapshot_digest(latest) != str(pending.get("snapshot_digest") or ""):
        raise ValueError("La estructura de Discord cambió después de la vista previa. No se importó nada; genera una nueva vista previa.")
    report = await import_discord_structure(bot, server_id, latest)
    return {"report": report}


async def _upload_files(request: web.Request) -> web.Response:
    session = await _active_session(request)
    _require_csrf(request, session)
    server_id = request.match_info["server_id"]
    server_access = await _require_server(request, session, server_id, ADMIN_BITS)
    bot = request.app["bot"]
    reader = await request.multipart()
    channel_id = ""
    attachments: list[tuple[str, bytes]] = []
    total_size = 0
    while part := await reader.next():
        if part.name == "channel_id":
            channel_id = str(await part.text()).strip()
            continue
        if part.name != "files":
            await part.release()
            continue
        if len(attachments) >= uploads.MAX_FILES:
            raise web.HTTPBadRequest(text=f"Puedes subir un máximo de {uploads.MAX_FILES} archivos.")
        name = uploads._safe_filename(part.filename or "upload.bin")
        if Path(name).suffix.casefold() in uploads._BLOCKED_EXTENSIONS:
            raise web.HTTPBadRequest(text=f"El archivo {name} tiene una extensión ejecutable y no se admite.")
        raw = await part.read(decode=False)
        if not raw:
            raise web.HTTPBadRequest(text=f"El archivo {name} está vacío.")
        if len(raw) > uploads.MAX_FILE_BYTES:
            raise web.HTTPBadRequest(text=f"El archivo {name} supera los 8 MiB.")
        total_size += len(raw)
        if total_size > uploads.MAX_TOTAL_BYTES:
            raise web.HTTPBadRequest(text="El tamaño total de los archivos supera los 16 MiB.")
        attachments.append((name, bytes(raw)))
    if not uploads._verified_destination(bot, server_id, channel_id):
        raise web.HTTPBadRequest(text="Selecciona un canal de texto o anuncios de este servidor.")
    if not attachments:
        raise web.HTTPBadRequest(text="Adjunta al menos un archivo.")
    try:
        await bot.messages.send(
            channel_id,
            "Archivos compartidos mediante el dashboard de Bixie.",
            files=attachments,
        )
    except ApiError as error:
        log.warning("Matator rejected dashboard file upload (HTTP %s).", error.status)
        raise web.HTTPBadGateway(text=f"Matator rechazó la transferencia (HTTP {error.status}).")
    refreshed = _dashboard_snapshot(bot, server_id, server_access)
    return _json({"ok": True, "dashboard": refreshed, "result": {"uploaded": len(attachments), "channel_id": channel_id}})


async def _dashboard_diagnostics(request: web.Request) -> web.Response:
    session = await _active_session(request)
    server_id = request.match_info["server_id"]
    server_access = await _require_server(request, session, server_id, ADMIN_BITS)
    report = utility.build_diagnostics_report(request.app["bot"], {"server_id": server_id})
    snapshot = _dashboard_snapshot(request.app["bot"], server_id, server_access)
    return _json({"ok": True, "report": report, "dashboard": snapshot})



async def _save_moderation(bot: Any, server_id: str, actor_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    action = str(payload.get("action") or "").strip().casefold()
    member_id = str(payload.get("member_id") or "").strip()
    reason = str(payload.get("reason") or "").strip()[:500]
    if action == "warnings":
        selected = [dict(item) for item in security._server_config(server_id).get("warnings", []) if isinstance(item, Mapping) and str(item.get("user_id") or "") == member_id]
        return {"warnings": selected[-100:]}
    if action == "warn":
        if not member_id or not reason:
            raise ValueError("Selecciona un miembro y escribe el motivo de la advertencia.")
        def add_warning(config):
            config.setdefault("warnings", []).append({
                "user_id": member_id,
                "reason": reason,
                "moderator_id": actor_id,
                "created_at": int(time.time()),
            })
            config["warnings"] = config["warnings"][-1000:]
            security._append_case(config, "warn", member_id, actor_id, reason)
        security._change_server(server_id, add_warning)
        await security._send_log(bot, security._server_config(server_id), f"⚠️ Advertencia\nMiembro ID: {member_id}\nModerador ID: {actor_id}\nMotivo: {reason}")
        return {"action": "warn", "member_id": member_id}
    if action == "clear-warnings":
        if not member_id or payload.get("confirm") is not True:
            raise ValueError("Selecciona un miembro y confirma la limpieza de sus advertencias.")
        def clear_warnings(config):
            before = len(config.get("warnings", []))
            config["warnings"] = [item for item in config.get("warnings", []) if str(item.get("user_id") or "") != member_id]
            removed = before - len(config["warnings"])
            security._append_case(config, "clear-warnings", member_id, actor_id, reason or "Limpieza de advertencias", {"removed": removed})
            return removed
        removed = security._change_server(server_id, clear_warnings)
        return {"action": action, "removed": removed, "member_id": member_id}
    if action in {"timeout", "untimeout", "kick", "ban", "unban"}:
        if not member_id:
            raise ValueError("Escribe el ID del miembro.")
        if action in {"kick", "ban", "unban"} and payload.get("confirm") is not True:
            raise ValueError("Confirma la acción de moderación antes de continuar.")
        if action in {"timeout", "kick", "ban"} and not reason:
            raise ValueError("Escribe un motivo para esta acción.")
        if action == "timeout":
            try:
                minutes = int(payload.get("minutes"))
            except (TypeError, ValueError):
                raise ValueError("La duración debe ser un número entero de minutos.")
            if isinstance(payload.get("minutes"), bool) or not 1 <= minutes <= 40_320:
                raise ValueError("La duración debe estar entre 1 y 40.320 minutos.")
            await bot.members.edit(server_id, member_id, quiet=minutes)
            security.record_moderation_case(server_id, "timeout", member_id, actor_id, reason, {"minutes": minutes})
            label = f"Silencio temporal aplicado durante {minutes} minuto(s)."
        elif action == "untimeout":
            await bot.members.edit(server_id, member_id, quiet=0)
            security.record_moderation_case(server_id, "untimeout", member_id, actor_id, reason or "Silencio temporal retirado")
            label = "Se retiró el silencio temporal."
        elif action == "kick":
            await bot.members.kick(server_id, member_id)
            security.record_moderation_case(server_id, "kick", member_id, actor_id, reason)
            label = "Miembro expulsado."
        elif action == "ban":
            await bot.members.ban(server_id, member_id, reason=reason)
            security.record_moderation_case(server_id, "ban", member_id, actor_id, reason)
            label = "Miembro baneado."
        else:
            await bot.members.unban(server_id, member_id)
            security.record_moderation_case(server_id, "unban", member_id, actor_id, reason or "Baneo retirado")
            label = "Baneo retirado."
        await security._send_log(bot, security._server_config(server_id), f"🛡️ {action}\nMiembro ID: {member_id}\nMotivo: {reason or 'No indicado'}\nModerador ID: {actor_id}")
        return {"action": action, "member_id": member_id, "message": label}
    if action == "purge":
        channel_id = str(payload.get("channel_id") or "").strip()
        if payload.get("confirm") is not True:
            raise ValueError("Confirma la limpieza de mensajes antes de continuar.")
        if not _valid_channel(bot, server_id, channel_id, kinds={"text", "announcement"}):
            raise ValueError("Selecciona un canal de texto o anuncios de este servidor.")
        try:
            amount = int(payload.get("amount"))
        except (TypeError, ValueError):
            raise ValueError("La cantidad debe ser un número entero.")
        if isinstance(payload.get("amount"), bool) or not 1 <= amount <= 50:
            raise ValueError("Solo puedes eliminar entre 1 y 50 mensajes por operación.")
        deleted = 0
        try:
            recent = await bot.messages.list(channel_id)
            for item in (recent or [])[:amount]:
                message_id = str(item.get("id") or "") if isinstance(item, Mapping) else ""
                if not message_id:
                    continue
                await bot.messages.delete(channel_id, message_id)
                deleted += 1
        except Exception:
            if deleted:
                security.record_moderation_case(server_id, "purge", channel_id, actor_id, "Limpieza parcial de mensajes", {"deleted": deleted, "requested": amount, "partial": True})
            raise
        security.record_moderation_case(server_id, "purge", channel_id, actor_id, "Limpieza de mensajes", {"deleted": deleted, "requested": amount})
        await security._send_log(bot, security._server_config(server_id), f"🧹 Limpieza de mensajes\nCanal ID: {channel_id}\nEliminados: {deleted}\nModerador ID: {actor_id}")
        return {"action": "purge", "deleted": deleted, "requested": amount}
    if action == "resolve-report":
        report_id = str(payload.get("report_id") or "").strip()
        if not report_id.isdigit():
            raise ValueError("Selecciona un número de reporte válido.")
        if payload.get("confirm") is not True:
            raise ValueError("Confirma que quieres marcar el reporte como resuelto.")
        def resolve_report(config):
            record = next((item for item in config.get("reports", []) if isinstance(item, dict) and str(item.get("id")) == report_id and item.get("status") == "open"), None)
            if not record:
                return False
            record["status"] = "resolved"
            record["resolved_by"] = actor_id
            record["resolved_at"] = int(time.time())
            security._append_case(config, "resolve-report", str(record.get("target_id") or ""), actor_id, reason or f"Reporte #{report_id} resuelto", {"report_id": report_id})
            return True
        resolved = security._change_server(server_id, resolve_report)
        if not resolved:
            raise ValueError("No encontré un reporte abierto con ese número.")
        return {"action": action, "report_id": report_id, "resolved": True}
    raise ValueError("Selecciona una acción de moderación disponible.")

async def _server_dashboard(request: web.Request) -> web.Response:
    session = await _active_session(request)
    server_id = request.match_info["server_id"]
    server_access = await _require_server(request, session, server_id)
    snapshot = _dashboard_snapshot(request.app["bot"], server_id, server_access)
    return _json(snapshot)


async def _save_module(request: web.Request) -> web.Response:
    session = await _active_session(request)
    _require_csrf(request, session)
    server_id = request.match_info["server_id"]
    module = request.match_info["module"]
    permission_bits = (
        MANAGE_ROLES_BIT if module == "roles"
        else MANAGE_CHANNELS_BIT if module in {"permissions", "channels"}
        else ADMIN_BITS
    )
    server_access = await _require_server(request, session, server_id, ADMIN_BITS | permission_bits)
    try:
        payload = await request.json()
    except (ValueError, web.HTTPBadRequest):
        raise web.HTTPBadRequest(text="El cuerpo de la solicitud debe ser JSON.")
    if not isinstance(payload, Mapping):
        raise web.HTTPBadRequest(text="El cuerpo de la solicitud debe ser un objeto JSON.")
    bot = request.app["bot"]
    action_result = None
    try:
        if module == "channels":
            action_result = await _save_channels(bot, server_id, payload)
        elif module == "roles":
            action_result = await _save_roles(bot, server_id, payload)
        elif module == "permissions":
            await _save_channel_permissions(bot, server_id, payload)
        elif module == "security":
            _save_security(bot, server_id, payload)
        elif module == "experience":
            _save_experience(bot, server_id, payload)
        elif module == "tickets":
            if payload.get("action") == "close":
                channel_id = str(payload.get("channel_id") or "")
                if not channel_id:
                    raise ValueError("Selecciona un ticket válido.")
                await tickets._close_ticket(bot, server_id, channel_id, str(session["user"]["id"]), "Cerrado desde el dashboard web")
            elif payload.get("action") == "publish":
                channel_id, message_id = await tickets._publish_public_ticket_panel(bot, server_id)
                action_result = {"published": True, "channel_id": channel_id, "message_id": message_id}
            else:
                _save_tickets(bot, server_id, payload)
        elif module == "economy":
            _save_economy(server_id, payload)
        elif module == "community":
            if payload.get("action"):
                action_result = await _save_community_action(bot, server_id, payload)
            else:
                _save_community(bot, server_id, payload)
        elif module == "autoreact":
            _save_autoreact(bot, server_id, payload)
        elif module == "birthday":
            _save_birthday(bot, server_id, payload)
        elif module == "automessages":
            _save_automessages(bot, server_id, payload)
        elif module == "role_schedule":
            action_result = _save_role_schedule(bot, server_id, str(session["user"]["id"]), payload)
        elif module == "templates":
            action_result = await _save_templates(bot, server_id, payload)
        elif module == "invites":
            action_result = await _save_invites(bot, server_id, payload)
        elif module == "voice_rooms":
            action_result = await _save_voice_rooms(bot, server_id, payload)
        elif module == "bridge":
            action_result = await _save_bridge(bot, server_id, payload)
        elif module == "giveaways":
            action_result = await _save_giveaway(bot, server_id, payload)
        elif module == "embeds":
            action_result = await _save_embed(bot, server_id, payload)
        elif module == "emoji":
            action_result = await _save_emoji(bot, server_id, payload)
        elif module == "role_setup":
            action_result = await _save_role_setup(bot, server_id, payload)
        elif module == "import":
            action_result = await _save_import(bot, server_id, str(session["user"]["id"]), payload)
        elif module == "moderation":
            action_result = await _save_moderation(bot, server_id, str(session["user"]["id"]), payload)
        else:
            raise web.HTTPNotFound(text="Este módulo no tiene controles web.")
    except web.HTTPException:
        raise
    except (ValueError, RuntimeError) as error:
        raise web.HTTPBadRequest(text=str(error))
    except ApiError as error:
        log.warning("Dashboard operation rejected by Matator (HTTP %s) for module %s.", error.status, module)
        raise web.HTTPBadGateway(text=f"Matator rechazó la operación (HTTP {error.status}).")
    except Exception:
        log.exception("Dashboard update failed for module %s.", module)
        raise web.HTTPInternalServerError(text="No se pudo guardar el módulo. No se aplicaron cambios adicionales.")
    refreshed = _dashboard_snapshot(bot, server_id, server_access)
    return _json({"ok": True, "dashboard": refreshed, "result": action_result})


async def _login(request: web.Request) -> web.Response:
    oauth = request.app["oauth"]
    started = oauth.start("identify", "servers")
    response = web.HTTPFound(started.url)
    secure = request.app["secure_cookies"]
    for name, value in ((STATE_COOKIE, started.state), (VERIFIER_COOKIE, started.verifier)):
        response.set_cookie(name, value, httponly=True, secure=secure, samesite="Lax", max_age=600, path="/")
    raise response


async def _oauth_callback(request: web.Request) -> web.Response:
    oauth = request.app["oauth"]
    state = request.cookies.get(STATE_COOKIE, "")
    verifier = request.cookies.get(VERIFIER_COOKIE, "")
    try:
        tokens = await oauth.finish(request.query, state, verifier)
        access_token = str(tokens.get("access_token") or "")
        refresh_token = str(tokens.get("refresh_token") or "")
        if not access_token:
            raise ValueError("Matator no devolvió un token de acceso.")
        user = await oauth.me(access_token)
        await oauth.servers(access_token)
    except Exception as error:
        log.warning("Matator OAuth sign-in failed: %s", type(error).__name__)
        raise web.HTTPFound(request.app["dashboard_home_path"] + "?auth=failed")
    session_id = secrets.token_urlsafe(36)
    request.app["dashboard_sessions"][session_id] = {
        "user": {
            "id": str(user.get("id") or ""),
            "name": str(user.get("name") or user.get("preferred_username") or "Usuario Matator"),
            "username": str(user.get("preferred_username") or ""),
            "picture": str(user.get("picture") or ""),
        },
        "access_token": access_token,
        "refresh_token": refresh_token,
        "access_expires_at": time.time() + int(tokens.get("expires_in") or 3600),
        "expires_at": time.time() + SESSION_MAX_AGE,
        "csrf_token": secrets.token_urlsafe(32),
        "refresh_lock": asyncio.Lock(),
        "servers_cache": None,
    }
    # Persist the encrypted session before sending its browser cookie.
    await _persist_dashboard_sessions(request.app)
    response = web.HTTPFound(request.app["dashboard_home_path"])
    secure = request.app["secure_cookies"]
    response.set_cookie(SESSION_COOKIE, session_id, httponly=True, secure=secure, samesite="Lax", max_age=SESSION_MAX_AGE, path="/")
    for name in (STATE_COOKIE, VERIFIER_COOKIE):
        response.del_cookie(name, path="/")
    raise response


async def _logout(request: web.Request) -> web.Response:
    session = await _active_session(request)
    _require_csrf(request, session)
    token = request.cookies.get(SESSION_COOKIE, "")
    try:
        refresh = str(session.get("refresh_token") or "")
        if refresh:
            await request.app["oauth"].revoke(refresh)
    except Exception:
        log.info("Matator token revocation did not complete during dashboard logout.")
    request.app["dashboard_sessions"].pop(token, None)
    await _persist_dashboard_sessions(request.app)
    response = _json({"ok": True})
    response.del_cookie(SESSION_COOKIE, path="/")
    return response


async def _index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(_STATIC / "index.html", headers={"Cache-Control": "no-cache"})


async def _health(request: web.Request) -> web.Response:
    return _json({"name": "Bixie Matator Dashboard", "status": "ready"})


@web.middleware
async def _security_headers(request: web.Request, handler):
    response = await handler(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
        "connect-src 'self'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
    )
    return response


async def _cleanup(app: web.Application) -> None:
    # Persist active sessions and any rotated refresh tokens before shutdown.
    try:
        await _persist_dashboard_sessions(app)
    except Exception:
        log.exception("Could not persist Matator dashboard sessions during shutdown.")
    await app["oauth"].close()


def create_dashboard_app(bot: Any, settings: Any, *, oauth: Any = None) -> web.Application:
    """Create the aiohttp website; OAuth is enabled only when configured."""

    if not getattr(settings, "dashboard_enabled", False):
        raise ValueError("Configure MATATOR_DASHBOARD_URL and MATADOR_APP_ID to enable the web dashboard.")
    base_url = str(settings.dashboard_base_url).rstrip("/")
    redirect_uri = base_url + "/auth/callback"
    base_path = urlsplit(base_url).path.rstrip("/")
    oauth_client = oauth or OAuthApp(
        str(settings.dashboard_oauth_client_id),
        redirect_uri,
        secret=settings.dashboard_oauth_client_secret,
    )
    app = web.Application(middlewares=[_security_headers], client_max_size=17 * 1024 * 1024)
    app["bot"] = bot
    app["oauth"] = oauth_client
    app["dashboard_sessions_lock"] = asyncio.Lock()
    app["dashboard_sessions"] = _load_dashboard_sessions()
    app["dashboard_base_path"] = base_path
    app["dashboard_home_path"] = base_path + "/" if base_path else "/"
    app["secure_cookies"] = base_url.startswith("https://")
    app.router.add_get("/", _index)
    app.router.add_get("/health", _health)
    app.router.add_get("/auth/login", _login)
    app.router.add_get("/auth/callback", _oauth_callback)
    app.router.add_get("/api/me", _session_me)
    app.router.add_get("/api/servers/{server_id}/dashboard", _server_dashboard)
    app.router.add_post("/api/servers/{server_id}/emoji/upload", _upload_emoji)
    app.router.add_post("/api/servers/{server_id}/uploads", _upload_files)
    app.router.add_post("/api/servers/{server_id}/{module}", _save_module)
    app.router.add_get("/api/servers/{server_id}/diagnostics", _dashboard_diagnostics)
    app.router.add_post("/api/logout", _logout)
    app.router.add_static("/static/", str(_STATIC), show_index=False)
    app.on_cleanup.append(_cleanup)
    return app

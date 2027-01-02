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

from .commands import auto_react, birthday, channel_permissions, community, economy, experience, security, tickets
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
                key_file.write(generated_key + b"\\n")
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
            "blocked_words": list(security_config.get("blocked_words") or [])[:100],
            "allowed_domains": list(security_config.get("allowed_domains") or [])[:100],
            "honeypot_channel_id": str(security_config.get("honeypot_channel_id") or ""),
            "log_channel_id": str(security_config.get("log_channel_id") or ""),
            "exempt_channels": list(security_config.get("exempt_channels") or [])[:100],
            "exempt_roles": list(security_config.get("exempt_roles") or [])[:100],
        },
        "community": {
            "welcome": dict(welcome) if isinstance(welcome, Mapping) else None,
            "farewell": dict(farewell) if isinstance(farewell, Mapping) else None,
            "suggestion_channel_id": str(community_config.get("suggestion_channel_id") or ""),
            "introduction_channel_id": str(community_config.get("introduction_channel_id") or ""),
            "verification_panels": len(community_config.get("verification_panels") or []),
            "suggestions": len(community_config.get("suggestions") or []),
        },
        "experience": {
            "enabled": bool(experience_config.get("enabled")),
            "announce_channel_id": str(experience_config.get("announce_channel_id") or ""),
            "members_count": len(experience_config.get("members", {})) if isinstance(experience_config.get("members"), Mapping) else 0,
        },
        "tickets": {
            "enabled": bool(ticket_config.get("enabled")),
            "staff_roles": list(ticket_config.get("staff_roles") or []),
            "log_channel_id": str(ticket_config.get("log_channel_id") or ""),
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


async def _save_roles(bot: Any, server_id: str, payload: Mapping[str, Any]) -> None:
    action = str(payload.get("action") or "").strip().casefold()
    if action == "create":
        name = str(payload.get("name") or "").strip()
        if not name or len(name) > 100:
            raise ValueError("El nombre del rol debe tener entre 1 y 100 caracteres.")
        await bot.roles.create(server_id, name=name, permissions=Permissions(0))
        return
    role_id = str(payload.get("role_id") or "").strip()
    if not _valid_role(bot, server_id, role_id):
        raise ValueError("Selecciona un rol existente de este servidor.")
    if action == "rename":
        name = str(payload.get("name") or "").strip()
        if not name or len(name) > 100:
            raise ValueError("El nombre del rol debe tener entre 1 y 100 caracteres.")
        await bot.roles.edit(server_id, role_id, name=name)
        return
    if action == "delete":
        if payload.get("confirm") is not True:
            raise ValueError("Confirma la eliminación del rol.")
        await bot.roles.delete(server_id, role_id)
        return
    raise ValueError("Selecciona crear, renombrar o eliminar un rol.")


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
    experience._change_server(server_id, lambda config: config.update({
        "enabled": enabled,
        "announce_channel_id": channel_id or None,
    }))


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
    tickets._change(server_id, lambda config: config.update({
        "enabled": enabled,
        "staff_roles": staff_roles,
        "log_channel_id": log_channel or None,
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
        else MANAGE_CHANNELS_BIT if module == "permissions"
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
    try:
        if module == "roles":
            await _save_roles(bot, server_id, payload)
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
            else:
                _save_tickets(bot, server_id, payload)
        elif module == "economy":
            _save_economy(server_id, payload)
        elif module == "community":
            _save_community(bot, server_id, payload)
        elif module == "autoreact":
            _save_autoreact(bot, server_id, payload)
        elif module == "birthday":
            _save_birthday(bot, server_id, payload)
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
    return _json({"ok": True, "dashboard": refreshed})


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
    app = web.Application(middlewares=[_security_headers], client_max_size=256 * 1024)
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
    app.router.add_post("/api/servers/{server_id}/{module}", _save_module)
    app.router.add_post("/api/logout", _logout)
    app.router.add_static("/static/", str(_STATIC), show_index=False)
    app.on_cleanup.append(_cleanup)
    return app

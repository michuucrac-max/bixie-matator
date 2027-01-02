"""Prefix-message command adapter for Bixie on Matator.

Matator application commands remain native slash commands. This listener adds
an independent b;/b! text-command route that invokes the same registered
handlers with a small message-backed interaction adapter.
"""

from __future__ import annotations

import inspect
import logging
import re
import shlex
from collections.abc import Mapping
from typing import Any

from matador import ApiError, Bot

from .roles import extract_option_id, extract_permission_mask
from .security import (
    ADMIN,
    MANAGE_MESSAGES,
    MANAGE_SERVER,
    _server_config,
    _valid_text_channel,
    _send_log,
    record_moderation_case,
)

log = logging.getLogger("bixie_matator.prefix")

_PREFIXES = ("b;", "b!", "bixie ", "bix ")
_COMMAND_ALIASES = {
    "ayuda": "help",
    "latencia": "ping",
    "diagnostico": "diagnostics",
    "diagnóstico": "diagnostics",
    "diag": "diagnostics",
    "informacion": "about",
    "información": "about",
    "seguridad": "security",
    "moderacion": "mod",
    "moderación": "mod",
    "limpiar": "purge",
    "limpiar-todo": "purgeall",
    "limpiar_todo": "purgeall",
}
_OPTION_ALIASES = {
    "usuario": "member",
    "miembro": "member",
    "motivo": "reason",
    "cantidad": "amount",
    "confirmar": "confirm",
    "minutos": "minutes",
    "valor": "value",
    "nivel": "level",
    "rol": "role",
}
_CONFIRM_WORDS = {"confirmar", "confirm", "yes", "si", "sí", "true"}
_FALSE_WORDS = {"false", "no", "off", "0", "falso"}
_MENTION_RE = re.compile(r"^<@!?(\d+)>$")
_CHANNEL_RE = re.compile(r"^<#(\d+)>$")
_ROLE_RE = re.compile(r"^<@&(\d+)>$")


def _read(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    try:
        return getattr(value, key)
    except (AttributeError, TypeError):
        return default


def _mask(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str):
        try:
            parsed = int(value, 0)
        except ValueError:
            try:
                parsed = int(value)
            except ValueError:
                return None
        return parsed if parsed >= 0 else None
    return None


def _server_for_channel(bot: Any, channel_id: str) -> str | None:
    cache = getattr(bot, "cache", None)
    channel_getter = getattr(cache, "channel", None)
    if callable(channel_getter):
        channel = channel_getter(channel_id)
        server_id = _read(channel, "server_id")
        if server_id:
            return str(server_id)
    servers = _read(cache, "servers", {})
    if isinstance(servers, Mapping):
        for server_id, server in servers.items():
            channels = _read(server, "channels", [])
            if isinstance(channels, list) and any(
                str(_read(channel, "id", "")) == channel_id for channel in channels
            ):
                return str(_read(server, "id", server_id))
    return None


def _permission_mask_for_member(bot: Any, server_id: str, user_id: str, message: Any = None) -> int | None:
    """Calculate a member's Matator permission mask from the READY cache."""

    explicit = _mask(_read(message, "permissions"))
    if explicit is not None:
        return explicit
    raw_member = _read(message, "member", {})
    explicit = _mask(_read(raw_member, "permissions"))
    if explicit is not None:
        return explicit

    cache = getattr(bot, "cache", None)
    server_getter = getattr(cache, "server", None)
    server = server_getter(server_id) if callable(server_getter) else None
    if not isinstance(server, Mapping):
        servers = _read(cache, "servers", {})
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    if not isinstance(server, Mapping):
        return None

    owner_id = str(server.get("owner_id") or server.get("owner") or "")
    if isinstance(server.get("owner"), Mapping):
        owner_id = str(server["owner"].get("id") or owner_id)
    if owner_id and owner_id == user_id:
        return ADMIN

    member_getter = getattr(cache, "member", None)
    member = member_getter(server_id, user_id) if callable(member_getter) else None
    if not isinstance(member, Mapping):
        return None
    direct = _mask(member.get("permissions"))
    if direct is not None:
        return direct

    member_roles = member.get("roles") or member.get("role_ids") or []
    role_ids = {
        str(role.get("id")) if isinstance(role, Mapping) else str(role)
        for role in member_roles
        if role is not None
    }
    role_ids.add(server_id)  # @everyone role
    result = 0
    roles = server.get("roles") or []
    for role in roles:
        if not isinstance(role, Mapping):
            continue
        role_id = str(role.get("id") or "")
        if role_id in role_ids or str(role.get("name") or "").casefold() == "@everyone":
            role_mask = _mask(role.get("permissions"))
            if role_mask is not None:
                result |= role_mask
    return result


class PrefixInteraction:
    """Minimal interaction-compatible response object for message commands."""

    def __init__(
        self,
        bot: Bot,
        message: Any,
        server_id: str | None,
        permissions: int | None,
        command_name: str,
        options: Mapping[str, Any] | None = None,
    ):
        self.bot = bot
        self.message = message
        self.server_id = server_id
        self.channel_id = str(_read(message, "channel_id", "") or "")
        self.user = _read(message, "author", {}) or {}
        self.name = command_name
        self.kind = "command"
        self.options = dict(options or {})
        self.values: list[Any] = []
        self.target = None
        self.argument = ""
        self.is_prefix = True
        self.data = {
            "server_id": server_id,
            "channel_id": self.channel_id,
            "user": self.user,
            "permissions": permissions,
        }
        self._pending_message_id: str | None = None

    async def reply(self, content: str | None = None, **fields: Any) -> Any:
        fields.pop("private", None)
        fields.pop("ephemeral", None)
        if content is None:
            content = fields.pop("content", None)
        reply_to = str(_read(self.message, "id", "") or "")
        if reply_to:
            fields.setdefault("reply_to", reply_to)
        return await self.bot.messages.send(self.channel_id, content, **fields)

    async def wait(self, content: str | None = None, **fields: Any) -> Any:
        result = await self.reply(content, **fields)
        self._pending_message_id = str(_read(result, "id", "") or "") or None
        return result

    async def edit(self, content: str | None = None, **fields: Any) -> Any:
        if content is None:
            content = fields.pop("content", None)
        fields.pop("private", None)
        if self._pending_message_id:
            return await self.bot.messages.edit(
                self.channel_id, self._pending_message_id, content, **fields
            )
        return await self.reply(content, **fields)

    async def update(self, content: str | None = None, **fields: Any) -> Any:
        return await self.edit(content, **fields)

    async def answer(self, **fields: Any) -> Any:
        return await self.reply(**fields)

    async def delete(self) -> Any:
        if not self._pending_message_id:
            return None
        return await self.bot.messages.delete(self.channel_id, self._pending_message_id)


def _resolve_member_option(bot: Any, server_id: str, value: Any) -> dict[str, str]:
    """Resolve a numeric ID or an unambiguous cached member name to a Matator ID."""

    candidate = extract_option_id(value)
    if not candidate:
        raise ValueError("Selecciona un miembro válido o escribe su ID.")
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if not isinstance(server, Mapping):
        servers = _read(cache, "servers", {})
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    if not isinstance(server, Mapping):
        if candidate.isdigit():
            return {"id": candidate}
        raise ValueError("No pude resolver el miembro porque el servidor aún no está en la caché.")

    members = server.get("members") or []
    direct = [
        item for item in members
        if isinstance(item, Mapping)
        and str(_read(_read(item, "user", {}), "id", "") or "") == candidate
    ]
    if len(direct) == 1:
        return {"id": candidate}

    normalized = candidate.lstrip("@").casefold()
    matches = []
    for item in members:
        if not isinstance(item, Mapping):
            continue
        user = item.get("user") if isinstance(item.get("user"), Mapping) else {}
        names = {
            str(user.get(key) or "").casefold()
            for key in ("username", "name", "display_name", "global_name")
        }
        names.add(str(item.get("nick") or "").casefold())
        names.discard("")
        if normalized in names:
            member_id = str(user.get("id") or item.get("user_id") or "")
            if member_id:
                matches.append(member_id)

    unique_ids = list(dict.fromkeys(matches))
    if len(unique_ids) == 1:
        return {"id": unique_ids[0]}
    if len(unique_ids) > 1:
        raise ValueError("Ese nombre coincide con varios miembros; usa su ID de Matator.")
    if candidate.isdigit():
        return {"id": candidate}
    raise ValueError(
        "No encontré ese miembro en la caché de Matator. Usa un nombre visible o su ID."
    )


def _convert_option(option: Mapping[str, Any], value: Any) -> Any:
    if value is None:
        return None
    kind = str(option.get("kind") or "text").casefold()
    text = str(value).strip()

    if kind in {"person", "role", "channel", "message"}:
        match = _MENTION_RE.fullmatch(text)
        if kind == "channel":
            match = _CHANNEL_RE.fullmatch(text) or match
        elif kind == "role":
            match = _ROLE_RE.fullmatch(text) or match
        identifier = match.group(1) if match else text.strip("<>@!#&")
        if not identifier:
            raise ValueError(f"El valor de {option.get('name')} no contiene un ID válido.")
        return {"id": identifier}

    if kind == "number":
        try:
            number = float(text)
        except ValueError as error:
            raise ValueError(f"{option.get('name')} debe ser un número.") from error
        return int(number) if number.is_integer() else number

    if kind == "flag":
        normalized = text.casefold()
        if normalized in _CONFIRM_WORDS:
            return True
        if normalized in _FALSE_WORDS:
            return False
        raise ValueError(f"{option.get('name')} debe ser sí o no.")

    return text


def _option_key(key_text: str, option_definitions: Mapping[str, Any]) -> str:
    """Resolve English or Spanish option names against this command's schema."""

    normalized = key_text.casefold()
    key = _OPTION_ALIASES.get(normalized, key_text.replace("-", "_"))
    if key not in option_definitions and normalized in {"usuario", "miembro"}:
        if "person" in option_definitions:
            return "person"
    return key


def _parse_options(
    definition: Mapping[str, Any],
    raw_tokens: list[str],
) -> dict[str, Any]:
    option_defs = [
        option for option in definition.get("options", [])
        if isinstance(option, Mapping) and option.get("name")
    ]
    by_name = {str(option["name"]): option for option in option_defs}
    named: dict[str, Any] = {}
    positional: list[str] = []
    tokens = list(raw_tokens)
    index = 0

    while index < len(tokens):
        token = tokens[index]
        if token.startswith("--"):
            key_text = token[2:]
            if "=" in key_text:
                key_text, value = key_text.split("=", 1)
                next_value: Any = value
            else:
                key = _option_key(key_text, by_name)
                option = by_name.get(key)
                if option and str(option.get("kind") or "").casefold() == "flag":
                    next_value = True
                elif index + 1 < len(tokens) and not tokens[index + 1].startswith("--"):
                    index += 1
                    next_value = tokens[index]
                else:
                    next_value = True
            key = _option_key(key_text, by_name)
            if key not in by_name:
                raise ValueError(f"No conozco la opción --{key_text}.")
            named[key] = next_value
        elif token.casefold() in _CONFIRM_WORDS and "confirm" in by_name:
            named["confirm"] = True
        elif token.casefold() in _FALSE_WORDS and "confirm" in by_name:
            named["confirm"] = False
        else:
            positional.append(token)
        index += 1

    cursor = 0
    for option in option_defs:
        name = str(option["name"])
        if name in named:
            continue
        if cursor >= len(positional):
            continue
        kind = str(option.get("kind") or "text").casefold()
        remaining = positional[cursor:]
        if kind == "text" and (
            name in {"reason", "value", "message", "description", "text", "response"}
            or not any(
                str(later.get("kind") or "text").casefold() != "flag"
                for later in option_defs[option_defs.index(option) + 1:]
            )
        ):
            named[name] = " ".join(remaining)
            cursor = len(positional)
        else:
            named[name] = positional[cursor]
            cursor += 1

    parsed: dict[str, Any] = {}
    for option in option_defs:
        name = str(option["name"])
        value = named.get(name)
        if value is None:
            if option.get("required"):
                raise ValueError(f"Falta el argumento obligatorio {name}.")
            continue
        parsed[name] = _convert_option(option, value)
        choices = option.get("choices")
        if choices and str(parsed[name]) not in {str(choice) for choice in choices}:
            raise ValueError(
                f"{name} debe ser uno de estos valores: {', '.join(map(str, choices))}."
            )
    return parsed


def _prefix_parts(message: Any) -> tuple[str, list[str]] | None:
    raw = str(_read(message, "content", "") or "").strip()
    if not raw:
        return None
    lowered = raw.casefold()
    rest = None
    for prefix in _PREFIXES:
        if lowered.startswith(prefix):
            rest = raw[len(prefix):].strip()
            break
    if rest is None:
        return None
    if not rest:
        return None
    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()
    if not tokens:
        return None
    name = tokens.pop(0).casefold()
    name = _COMMAND_ALIASES.get(name, name)
    return name, tokens


async def _run_purge(
    bot: Bot,
    interaction: PrefixInteraction,
    *,
    amount: int,
    target_id: str | None = None,
    purge_all: bool = False,
) -> None:
    server_id = str(interaction.server_id or "")
    channel_id = str(interaction.channel_id or "")
    moderator_id = str(_read(interaction.user, "id", "") or "")
    maximum = 1000 if purge_all else 50
    if not 1 <= amount <= maximum:
        await interaction.reply(
            f"La cantidad debe estar entre 1 y {maximum} mensajes."
        )
        return
    if not server_id or not _valid_text_channel(bot, server_id, channel_id):
        await interaction.reply("Ejecuta este comando dentro de un canal de texto de un servidor Matator.")
        return

    actor_permissions = _permission_mask_for_member(bot, server_id, moderator_id, interaction.message)
    if actor_permissions is None or not (actor_permissions & (ADMIN | MANAGE_MESSAGES)):
        await interaction.reply("Necesitas el permiso Gestionar mensajes de Matator para usar purge.")
        return

    cached_me = _read(getattr(bot, "cache", None), "me", {}) or {}
    bot_id = str(_read(cached_me, "id", "") or "")
    bot_permissions = _permission_mask_for_member(bot, server_id, bot_id)
    if bot_permissions is not None and not (bot_permissions & (ADMIN | MANAGE_MESSAGES)):
        await interaction.reply("Bixie necesita el permiso Gestionar mensajes para limpiar este canal.")
        return

    await interaction.wait(content=f"Revisando el historial y eliminando hasta {amount} mensaje(s)…")
    before = None
    scanned = 0
    deleted = 0
    partial_error: str | None = None
    excluded_id = str(_read(interaction.message, "id", "") or "")
    while scanned < 5000 and deleted < amount:
        try:
            page = await bot.messages.list(channel_id, before=before)
        except Exception as error:
            partial_error = str(error)
            break
        if not page:
            break
        last_id = str(_read(page[-1], "id", "") or "")
        if not last_id or last_id == before:
            partial_error = "La paginación no avanzó."
            break
        before = last_id
        for item in page:
            scanned += 1
            item_id = str(_read(item, "id", "") or "")
            author = _read(item, "author", {}) or {}
            author_id = str(_read(author, "id", "") or "")
            if not item_id or item_id == excluded_id or (target_id and author_id != target_id):
                continue
            try:
                await bot.messages.delete(channel_id, item_id)
                deleted += 1
            except Exception as error:
                partial_error = str(error)
                break
            if deleted >= amount:
                break
        if partial_error or len(page) < 20:
            break

    reason = "Limpieza masiva de mensajes" if purge_all else "Limpieza de mensajes"
    details = {
        "deleted": deleted,
        "requested": amount,
        "scanned": scanned,
        "target_user_id": target_id,
        "partial": bool(partial_error),
    }
    try:
        entry = record_moderation_case(
            server_id, "purgeall" if purge_all else "purge",
            channel_id, moderator_id, reason, details,
        )
    except Exception:
        log.exception("Could not persist the Matator purge audit case.")
        await interaction.edit(
            f"Se eliminaron {deleted} mensaje(s), pero no pude guardar el expediente. "
            "Revisa el almacenamiento de seguridad."
        )
        return

    await _send_log(
        bot,
        _server_config(server_id),
        f"🧹 {reason}\nCanal ID: {channel_id}\nEliminados: {deleted}/{amount}\n"
        f"Moderador ID: {moderator_id}\nExpediente: #{entry['id']}",
    )
    suffix = " Se alcanzó el límite de revisión." if scanned >= 5000 else ""
    if partial_error:
        suffix += " La limpieza se detuvo al producirse un error."
        log.warning("Matator purge stopped after a partial result: %s", partial_error)
    await interaction.edit(
        f"Se eliminaron **{deleted}** mensaje(s). Expediente #{entry['id']}."
        + suffix
    )


def register_prefix_commands(bot: Bot) -> None:
    """Register standalone purge commands and the b;/b! message-command router."""

    @bot.command(
        "purge",
        "Elimina mensajes recientes de este canal; requiere Gestionar mensajes.",
        options=[
            {"name": "amount", "about": "Cantidad de mensajes (1–50)", "kind": "number", "required": True},
            {"name": "member", "about": "Limita la limpieza a un miembro", "kind": "person"},
        ],
    )
    async def purge(interaction, amount, member=None):
        try:
            count = int(float(amount))
        except (TypeError, ValueError):
            count = 0
        await _run_purge(
            bot,
            interaction,
            amount=count,
            target_id=extract_option_id(member) if member else None,
            purge_all=False,
        )

    @bot.command(
        "purgeall",
        "Limpia hasta 1.000 mensajes del historial accesible del canal.",
        options=[
            {"name": "amount", "about": "Cantidad máxima a eliminar (1–1.000)", "kind": "number", "required": True},
            {"name": "confirm", "about": "Confirma la limpieza masiva", "kind": "flag", "required": True},
        ],
    )
    async def purgeall(interaction, amount, confirm):
        try:
            count = int(float(amount))
        except (TypeError, ValueError):
            count = 0
        if confirm is not True:
            await interaction.reply("La limpieza masiva necesita confirm:true.")
            return
        await _run_purge(bot, interaction, amount=count, purge_all=True)

    @bot.on("MESSAGE_CREATE")
    async def on_prefix_message(message):
        author = _read(message, "author", {}) or {}
        if _read(author, "bot", False):
            return
        cached_me = _read(getattr(bot, "cache", None), "me", {}) or {}
        own_id = str(_read(cached_me, "id", "") or "")
        if own_id and str(_read(author, "id", "")) == own_id:
            return
        parsed = _prefix_parts(message)
        if not parsed:
            return
        command_name, tokens = parsed
        handler = getattr(bot, "_handlers", {}).get(("command", command_name))
        definition = next(
            (item for item in getattr(bot, "_definitions", []) if item.get("name") == command_name),
            None,
        )
        channel_id = str(_read(message, "channel_id", "") or "")
        server_id = str(_read(message, "server_id", "") or "") or _server_for_channel(bot, channel_id)
        user_id = str(_read(author, "id", "") or "")
        permissions = (
            _permission_mask_for_member(bot, server_id, user_id, message)
            if server_id else None
        )

        if command_name == "mod" and tokens and tokens[0].casefold() in {"purge", "purgar"}:
            # Friendly prefix form: b;mod purge 20 confirmar.
            raw = tokens[1:]
            amount_token = next((item for item in raw if item.isdigit()), "10")
            confirm = any(item.casefold() in _CONFIRM_WORDS for item in raw)
            options = {
                "action": "purge",
                "amount": int(amount_token),
                "confirm": confirm,
            }
            tokens = []
        elif command_name == "mod" and tokens and tokens[0].casefold() in {"case", "caso"}:
            options = {"action": "case", "value": tokens[1] if len(tokens) > 1 else ""}
            tokens = []
        elif command_name == "mod" and tokens and tokens[0].casefold() in {"cases", "casos", "history", "historial"}:
            options = {"action": "cases"}
            tokens = []
        else:
            options = None

        if not handler:
            await bot.messages.send(
                channel_id,
                f"No conozco el comando **{command_name}**. Usa **b;help** para consultar los comandos disponibles.",
                reply_to=str(_read(message, "id", "") or ""),
            )
            return

        interaction = PrefixInteraction(
            bot, message, server_id, permissions, command_name, options
        )
        try:
            if options is None:
                if definition is None:
                    raise ValueError("El comando no tiene una definición disponible.")
                options = _parse_options(definition, tokens)
            for member_option in ("member", "person"):
                if member_option in options and options[member_option] is not None and server_id:
                    options[member_option] = _resolve_member_option(
                        bot, server_id, options[member_option]
                    )
            handler_parameters = inspect.signature(handler).parameters
            for name, parameter in handler_parameters.items():
                if name == "interaction" or name in options:
                    continue
                if parameter.default is parameter.empty:
                    options[name] = None
            await handler(interaction, **options)
        except ValueError as error:
            await interaction.reply(
                f"{error}\nEjemplo: **b;{command_name}** con sus argumentos."
            )
        except ApiError as error:
            await interaction.reply(
                f"Matator rechazó el comando (HTTP {error.status}). Revisa tus permisos y vuelve a intentarlo."
            )
        except Exception:
            log.exception("Matator prefix command failed: %s", command_name)
            await interaction.reply("No pude completar ese comando. Revisa los argumentos y permisos.")

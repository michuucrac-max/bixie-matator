"""Matator-native server experience, levels and leaderboards.

XP is isolated by Matator server, awarded from MESSAGE_CREATE with a per-member
cooldown, and stored atomically under MATATOR_HOME. This module does not import
or share Discord command definitions or storage.
"""

from __future__ import annotations

import json
import logging
import math
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from matador import ApiError, Bot

from .roles import extract_option_id, extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.experience")

ADMIN_PERMISSION = 1 << 0
MANAGE_SERVER_PERMISSION = 1 << 1
MANAGE_ROLES_PERMISSION = 1 << 2
PRIVILEGED_ROLE_PERMISSION_BITS = ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION | MANAGE_ROLES_PERMISSION
MAX_CONFIGURABLE_REWARD_LEVEL = 100
XP_COOLDOWN_SECONDS = 60
MIN_MESSAGE_LENGTH = 3
MIN_XP_PER_MESSAGE = 15
MAX_XP_PER_MESSAGE = 25
BASE_LEVEL_XP = 100
MAX_LEADERBOARD_ENTRIES = 10
_STATE_LOCK = threading.RLock()


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "experience.json"


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return _empty_state()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read experience state.")
        raise RuntimeError("The saved experience data could not be read.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("The saved experience data has an unsupported format.")
    if not isinstance(state.get("servers"), dict):
        raise RuntimeError("The saved experience server map is invalid.")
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
        config = state["servers"].setdefault(server_id, {
            "enabled": False,
            "announce_channel_id": None,
            "members": {},
        })
        if not isinstance(config, dict):
            raise RuntimeError("The saved experience settings for this server are invalid.")
        config.setdefault("enabled", False)
        config.setdefault("announce_channel_id", None)
        if not isinstance(config.get("members"), dict):
            config["members"] = {}
        config.setdefault("level_rewards", {})
        if not isinstance(config.get("level_rewards"), dict):
            raise RuntimeError("The saved experience reward map is invalid.")
        result = change(config)
        _write_state_unlocked(state)
        return result


def _server_id_from_message(bot: Any, message: Mapping[str, Any]) -> str | None:
    direct = message.get("server_id")
    if direct:
        return str(direct)
    channel_id = message.get("channel_id")
    if not channel_id:
        return None
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server_of", None)
    if callable(getter):
        server_id = getter(str(channel_id))
        return str(server_id) if server_id else None
    return None


def level_for_xp(total_xp: int) -> int:
    """Levels use a quadratic curve: level N starts at 100 × N² XP."""

    return math.isqrt(max(0, int(total_xp)) // BASE_LEVEL_XP)


def xp_for_next_level(level: int) -> int:
    return BASE_LEVEL_XP * (max(0, int(level)) + 1) ** 2


def _authorise_manage_server(interaction: Any) -> str | None:
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        data = {}
    server_id = extract_server_id(data)
    if not server_id:
        return None
    permissions = extract_permission_mask(data)
    if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION):
        return None
    return server_id


def _authorise_manage_reward_roles(interaction: Any) -> str | None:
    """Reward configuration can grant roles, so require Admin or Manage roles."""
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        data = {}
    server_id = extract_server_id(data)
    if not server_id:
        return None
    permissions = extract_permission_mask(data)
    if permissions is None or not permissions & (ADMIN_PERMISSION | MANAGE_ROLES_PERMISSION):
        return None
    return server_id


def _normalise_reward_level(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("El nivel debe ser un número entero entre 1 y 100.")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("El nivel debe ser un número entero entre 1 y 100.") from error
    if not math.isfinite(number) or not number.is_integer() or not 1 <= number <= MAX_CONFIGURABLE_REWARD_LEVEL:
        raise ValueError(f"El nivel debe ser un número entero entre 1 y {MAX_CONFIGURABLE_REWARD_LEVEL}.")
    return int(number)


def _safe_reward_role(bot: Any, server_id: str, value: Any) -> dict[str, str] | None:
    """Resolve a cached Matator role and reject default or privileged roles."""
    role_id = extract_option_id(value)
    if not role_id or role_id == server_id:
        return None
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if not isinstance(server, Mapping):
        servers = getattr(cache, "servers", None)
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    roles = server.get("roles") if isinstance(server, Mapping) else None
    if not isinstance(roles, list):
        return None
    for role in roles:
        if not isinstance(role, Mapping) or str(role.get("id") or "") != role_id:
            continue
        if str(role.get("name") or "").casefold() == "@everyone":
            return None
        raw_permissions = role.get("permissions", 0)
        if isinstance(raw_permissions, bool):
            return None
        try:
            permissions = int(raw_permissions, 0) if isinstance(raw_permissions, str) else int(raw_permissions)
        except (TypeError, ValueError):
            return None
        if permissions < 0 or permissions & PRIVILEGED_ROLE_PERMISSION_BITS:
            return None
        return {"id": role_id, "name": str(role.get("name") or "Rol sin nombre")[:90]}
    return None


def _reward_marker(level: int, role_id: str) -> str:
    return f"{int(level)}:{role_id}"


def _mark_reward_as_granted(server_id: str, user_id: str, level: int, role_id: str) -> None:
    marker = _reward_marker(level, role_id)

    def update(config):
        record = config.get("members", {}).get(user_id)
        if not isinstance(record, dict):
            return
        granted = record.get("rewarded_rewards")
        if not isinstance(granted, list):
            granted = []
            record["rewarded_rewards"] = granted
        if marker not in granted:
            granted.append(marker)

    _change_server(server_id, update)


def _channel_belongs_to_server(bot: Any, server_id: str, channel_id: str) -> bool:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if not isinstance(server, Mapping):
        servers = getattr(cache, "servers", None)
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    return any(
        isinstance(channel, Mapping)
        and str(channel.get("id")) == channel_id
        and str(channel.get("kind") or "text").casefold() in {"text", "announcement"}
        for channel in channels
    )


def _member_name(bot: Any, server_id: str, user_id: str) -> str:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    member = getter(server_id, user_id) if callable(getter) else None
    if not isinstance(member, Mapping):
        return "Member"
    user = member.get("user")
    if isinstance(user, Mapping):
        name = user.get("display_name") or user.get("global_name") or user.get("username") or user.get("name")
        return str(name or "Member")[:64]
    return str(member.get("nick") or "Member")[:64]


def _award_message(bot: Any, message: Mapping[str, Any], *, now: float | None = None):
    if not isinstance(message, Mapping):
        return None
    author = message.get("author")
    if not isinstance(author, Mapping):
        return None
    user_id = str(author.get("id") or "")
    content = str(message.get("content") or "").strip()
    if not user_id or len(content) < MIN_MESSAGE_LENGTH:
        return None
    if author.get("bot") or author.get("is_bot"):
        return None
    bot_id = getattr(getattr(bot, "cache", None), "me", None)
    if isinstance(bot_id, Mapping) and user_id == str(bot_id.get("id") or ""):
        return None
    server_id = _server_id_from_message(bot, message)
    if not server_id:
        return None

    timestamp = time.time() if now is None else float(now)
    result = None

    def update(config):
        nonlocal result
        if not config.get("enabled", False):
            return None
        members = config.setdefault("members", {})
        record = members.get(user_id)
        if not isinstance(record, dict):
            record = {"xp": 0, "messages": 0, "last_award_at": 0, "rewarded_rewards": []}
        rewarded = record.get("rewarded_rewards")
        if not isinstance(rewarded, list):
            rewarded = []
            record["rewarded_rewards"] = rewarded
        last_award = float(record.get("last_award_at") or 0)
        if timestamp - last_award < XP_COOLDOWN_SECONDS:
            return None
        amount = MIN_XP_PER_MESSAGE + secrets.randbelow(
            MAX_XP_PER_MESSAGE - MIN_XP_PER_MESSAGE + 1
        )
        old_level = level_for_xp(int(record.get("xp") or 0))
        record["xp"] = max(0, int(record.get("xp") or 0)) + amount
        record["messages"] = max(0, int(record.get("messages") or 0)) + 1
        record["last_award_at"] = timestamp
        new_level = level_for_xp(record["xp"])
        members[user_id] = record
        pending_rewards = []
        configured_rewards = config.get("level_rewards", {})
        if isinstance(configured_rewards, Mapping):
            for raw_level, reward in configured_rewards.items():
                if not isinstance(reward, Mapping):
                    continue
                try:
                    reward_level = int(raw_level)
                except (TypeError, ValueError):
                    continue
                role_id = str(reward.get("role_id") or "")
                if not role_id or reward_level < 1 or reward_level > new_level:
                    continue
                marker = _reward_marker(reward_level, role_id)
                if marker in rewarded:
                    continue
                pending_rewards.append({
                    "level": reward_level,
                    "role_id": role_id,
                    "role_name": str(reward.get("role_name") or "Rol"),
                    "marker": marker,
                })
            pending_rewards.sort(key=lambda item: (item["level"], item["role_id"]))
        result = {
            "server_id": server_id,
            "user_id": user_id,
            "amount": amount,
            "xp": record["xp"],
            "messages": record["messages"],
            "old_level": old_level,
            "new_level": new_level,
            "level_up": new_level > old_level,
            "announce_channel_id": config.get("announce_channel_id"),
            "pending_rewards": pending_rewards,
        }
        return result

    _change_server(server_id, update)
    return result


async def _on_message_create(bot: Any, message: Mapping[str, Any]) -> None:
    try:
        awarded = _award_message(bot, message)
        if not awarded:
            return

        # Each role grant is isolated; one failed API call cannot suppress the
        # remaining rewards or the normal level-up announcement.
        for reward in awarded.get("pending_rewards", []):
            try:
                members_api = getattr(bot, "members", None)
                add_role = getattr(members_api, "add_role", None)
                if not callable(add_role):
                    raise RuntimeError("Matator member role API is unavailable.")
                await add_role(awarded["server_id"], awarded["user_id"], reward["role_id"])
                _mark_reward_as_granted(
                    awarded["server_id"], awarded["user_id"], reward["level"], reward["role_id"]
                )
            except ApiError as error:
                log.warning(
                    "Matator rejected level %s reward role assignment for server %s (HTTP %s). It will be retried after the next XP award.",
                    reward.get("level"), awarded["server_id"], error.status,
                )
            except Exception:
                log.exception(
                    "Could not grant Matator level %s reward role in server %s. It will be retried after the next XP award.",
                    reward.get("level"), awarded["server_id"],
                )

        if not awarded.get("level_up"):
            return
        channel_id = awarded.get("announce_channel_id")
        if not channel_id:
            return
        name = _member_name(bot, awarded["server_id"], awarded["user_id"])
        await bot.messages.send(
            str(channel_id),
            f"✨ ¡{name} alcanzó el nivel {awarded['new_level']}! "
            f"Ahora tiene {awarded['xp']} XP.",
        )
    except ApiError as error:
        log.warning("Matador rejected an experience level-up message (HTTP %s).", error.status)
    except Exception:
        log.exception("Could not process a Matator experience message.")


async def _show_rank(interaction: Any, bot: Any, server_id: str, user_id: str) -> None:
    state = _read_state()
    config = state["servers"].get(server_id, {})
    record = config.get("members", {}).get(user_id, {}) if isinstance(config, Mapping) else {}
    xp = max(0, int(record.get("xp") or 0)) if isinstance(record, Mapping) else 0
    messages = max(0, int(record.get("messages") or 0)) if isinstance(record, Mapping) else 0
    level = level_for_xp(xp)
    next_level = xp_for_next_level(level)
    progress = xp - (BASE_LEVEL_XP * level * level)
    needed = max(0, next_level - xp)
    name = _member_name(bot, server_id, user_id)
    await interaction.reply(
        f"**{name} · Nivel {level}**\n"
        f"Experiencia: **{xp}** · Faltan {needed} XP para el nivel {level + 1}\n"
        f"Mensajes contabilizados: **{messages}**",
        private=True,
    )


def register_experience_commands(bot: Bot) -> None:
    """Register server-scoped XP controls, member rank and leaderboard commands."""

    @bot.command(
        "experience",
        "Configura XP, avisos y recompensas de rol por nivel en Matator",
        options=[
            {"name": "action", "about": "status, enable, disable, set-channel, clear-channel, add-reward, remove-reward o list-rewards", "kind": "text", "choices": ["status", "enable", "disable", "set-channel", "clear-channel", "add-reward", "remove-reward", "list-rewards"]},
            {"name": "announcement_channel", "about": "Canal de texto para los avisos de subida de nivel", "kind": "channel"},
            {"name": "level", "about": "Nivel de la recompensa (1–100)", "kind": "number"},
            {"name": "role", "about": "Rol seguro que se asignará al alcanzar el nivel", "kind": "role"},
        ],
    )
    async def experience(interaction, action="status", announcement_channel=None, level=None, role=None):
        action_raw = str(action or "status").strip().casefold()
        action_value = {
            "estado": "status", "activar": "enable", "pausar": "disable",
            "configurar-canal": "set-channel", "borrar-canal": "clear-channel",
            "agregar-recompensa": "add-reward", "quitar-recompensa": "remove-reward",
            "listar-recompensas": "list-rewards",
        }.get(action_raw, action_raw)

        reward_actions = {"add-reward", "remove-reward", "list-rewards"}
        if action_value in reward_actions:
            server_id = _authorise_manage_reward_roles(interaction)
            permission_message = "Necesitas el permiso Administrador o Gestionar roles de Matator para administrar recompensas."
        else:
            server_id = _authorise_manage_server(interaction)
            permission_message = "Necesitas un servidor Matator verificable y el permiso Administrador o Gestionar servidor."
        if not server_id:
            await interaction.reply(permission_message, private=True)
            return

        if action_value == "list-rewards":
            try:
                rewards = _read_state()["servers"].get(server_id, {}).get("level_rewards", {})
            except Exception:
                log.exception("Could not read Matator level rewards.")
                await interaction.reply("No se pudieron leer las recompensas de nivel guardadas.", private=True)
                return
            if not isinstance(rewards, Mapping) or not rewards:
                await interaction.reply("Este servidor todavía no tiene recompensas de nivel configuradas.", private=True)
                return
            entries = []
            for raw_level, item in rewards.items():
                if not isinstance(item, Mapping):
                    continue
                try:
                    reward_level = _normalise_reward_level(raw_level)
                except ValueError:
                    continue
                entries.append((reward_level, str(item.get("role_name") or "Rol sin nombre")[:90]))
            entries.sort(key=lambda item: item[0])
            await interaction.reply(
                "**Recompensas de nivel de Matator**\n" +
                "\n".join(f"Nivel **{lvl}** → **{name}**" for lvl, name in entries),
                private=True,
            )
            return

        if action_value in {"add-reward", "remove-reward"}:
            try:
                selected_level = _normalise_reward_level(level)
            except ValueError as error:
                await interaction.reply(str(error), private=True)
                return
            selected_role = _safe_reward_role(bot, server_id, role) if action_value == "add-reward" else None
            if action_value == "add-reward" and not selected_role:
                await interaction.reply(
                    "Selecciona un rol existente y seguro de este servidor. No se permiten @everyone ni roles con Administrador, Gestionar servidor o Gestionar roles.",
                    private=True,
                )
                return
            if action_value == "add-reward" and not callable(getattr(getattr(bot, "members", None), "add_role", None)):
                await interaction.reply("La API de roles de miembro de Matator no está disponible; no se guardó la recompensa.", private=True)
                return

            await interaction.wait(content="Actualizando las recompensas de nivel…", private=True)
            try:
                if action_value == "add-reward":
                    def add_reward(config):
                        rewards = config.setdefault("level_rewards", {})
                        key = str(selected_level)
                        if key in rewards:
                            return False
                        role_id = selected_role["id"]
                        rewards[key] = {"role_id": role_id, "role_name": selected_role["name"]}
                        # Do not grant a newly configured reward to members
                        # who already passed that level before it was created.
                        for record in config.get("members", {}).values():
                            if not isinstance(record, dict):
                                continue
                            try:
                                already_at_level = level_for_xp(int(record.get("xp") or 0)) >= selected_level
                            except (TypeError, ValueError):
                                continue
                            if already_at_level:
                                granted = record.get("rewarded_rewards")
                                if not isinstance(granted, list):
                                    granted = []
                                    record["rewarded_rewards"] = granted
                                marker = _reward_marker(selected_level, role_id)
                                if marker not in granted:
                                    granted.append(marker)
                        return True

                    saved = _change_server(server_id, add_reward)
                    if not saved:
                        await interaction.edit(f"Ya existe una recompensa para el nivel {selected_level}. Elimínala primero para sustituirla.")
                        return
                    await interaction.edit(
                        f"Se guardó **{selected_role['name']}** como recompensa del nivel **{selected_level}**. Se asignará al alcanzarlo; los miembros que ya superaron ese nivel no la recibirán retroactivamente."
                    )
                    return

                removed = _change_server(
                    server_id,
                    lambda config: config.setdefault("level_rewards", {}).pop(str(selected_level), None) is not None,
                )
                if not removed:
                    await interaction.edit(f"No había ninguna recompensa configurada para el nivel {selected_level}.")
                else:
                    await interaction.edit(
                        f"Se quitó la recompensa del nivel {selected_level}. Los roles ya asignados a miembros no se retiraron."
                    )
                return
            except Exception:
                log.exception("Could not update Matator level rewards.")
                await interaction.edit("No se pudo guardar la configuración de recompensas de nivel.")
                return

        if action_value not in {"status", "enable", "disable", "set-channel", "clear-channel"}:
            await interaction.reply("Selecciona una acción válida de experiencia o de recompensas de nivel.", private=True)
            return
        channel_id = extract_option_id(announcement_channel) if announcement_channel is not None else None
        if action_value == "set-channel":
            if not channel_id or not _channel_belongs_to_server(bot, server_id, channel_id):
                await interaction.reply("Selecciona un canal de texto de este servidor Matator.", private=True)
                return
        if action_value == "set-channel" and not channel_id:
            await interaction.reply("Selecciona el canal de avisos que quieres guardar.", private=True)
            return
        if action_value == "clear-channel" and announcement_channel is not None:
            await interaction.reply("No indiques un canal al borrar los avisos.", private=True)
            return

        await interaction.wait(content="Actualizando la configuración de experiencia…", private=True)
        def change(config):
            if action_value == "enable":
                config["enabled"] = True
            elif action_value == "disable":
                config["enabled"] = False
            elif action_value == "set-channel":
                config["announce_channel_id"] = channel_id
            elif action_value == "clear-channel":
                config["announce_channel_id"] = None
            return dict(config)
        try:
            config = _change_server(server_id, change)
        except Exception:
            log.exception("Could not update Matator experience settings.")
            await interaction.edit("No se pudo guardar la configuración de experiencia.")
            return
        announce = config.get("announce_channel_id")
        count = len(config.get("members", {}))
        reward_count = len(config.get("level_rewards", {}))
        await interaction.edit(
            f"La experiencia está **{'activada' if config.get('enabled') else 'pausada'}**. "
            f"Miembros registrados: **{count}**. "
            f"Avisos de subida de nivel: **{'configurados' if announce else 'desactivados'}**. "
            f"Recompensas de nivel: **{reward_count}**."
        )

    @bot.command(
        "rankup",
        "Activa, pausa o consulta el sistema de experiencia y niveles del servidor",
        options=[
            {"name": "action", "about": "enable, disable o status", "kind": "text", "choices": ["enable", "disable", "status"]},
        ],
    )
    async def rankup(interaction, action="status"):
        action_raw = str(action or "status").strip().casefold()
        action_value = {"estado": "status", "activar": "enable", "pausar": "disable"}.get(action_raw, action_raw)
        if action_value == "status":
            server_id = extract_server_id(interaction.data if isinstance(interaction.data, Mapping) else {})
            if not server_id:
                await interaction.reply("No pude verificar el servidor Matator.", private=True)
                return
            config = _read_state()["servers"].get(server_id, {})
            await interaction.reply(
                f"La experiencia está **{'activada' if config.get('enabled') else 'pausada'}** "
                "en este servidor.",
                private=True,
            )
            return
        if action_value not in {"enable", "disable"}:
            await interaction.reply("Selecciona activar, pausar o estado.", private=True)
            return
        server_id = _authorise_manage_server(interaction)
        if not server_id:
            await interaction.reply(
                "Necesitas un servidor Matator verificable y el permiso Administrador o Gestionar servidor.",
                private=True,
            )
            return
        await interaction.wait(content="Actualizando el sistema de niveles…", private=True)
        try:
            _change_server(
                server_id,
                lambda config: config.update({"enabled": action_value == "enable"}),
            )
        except Exception:
            log.exception("Could not update Matator rank settings.")
            await interaction.edit("No se pudo guardar la configuración de niveles.")
            return
        await interaction.edit(f"El sistema de experiencia quedó **{'activado' if action_value == 'enable' else 'pausado'}**.")

    @bot.command(
        "rank",
        "Consulta tu rango o el de otro miembro en Matator",
        options=[
            {"name": "user", "about": "Miembro cuyo rango quieres consultar", "kind": "person"},
        ],
    )
    async def rank(interaction, user=None):
        data = interaction.data if isinstance(interaction.data, Mapping) else {}
        server_id = extract_server_id(data)
        actor = getattr(interaction, "user", None)
        actor_id = str(actor.get("id") or "") if isinstance(actor, Mapping) else ""
        target_id = extract_option_id(user) if user is not None else actor_id
        if not server_id or not target_id:
            await interaction.reply("Se necesita un servidor Matator y un contexto de miembro.", private=True)
            return
        await _show_rank(interaction, bot, server_id, target_id)

    @bot.command(
        "leaderboard",
        "Muestra los miembros con más experiencia en Matator",
        options=[
            {"name": "limit", "about": "Cantidad de miembros que quieres mostrar (1–10)", "kind": "number"},
        ],
    )
    async def leaderboard(interaction, limit=10):
        data = interaction.data if isinstance(interaction.data, Mapping) else {}
        server_id = extract_server_id(data)
        if not server_id:
            await interaction.reply("Se necesita un contexto de servidor Matator.", private=True)
            return
        try:
            amount = int(limit if limit is not None else 10)
        except (TypeError, ValueError):
            amount = 10
        amount = max(1, min(MAX_LEADERBOARD_ENTRIES, amount))
        config = _read_state()["servers"].get(server_id, {})
        members = config.get("members", {}) if isinstance(config, Mapping) else {}
        ranked = sorted(
            (
                (str(user_id), max(0, int(record.get("xp") or 0)))
                for user_id, record in members.items()
                if isinstance(record, Mapping)
            ),
            key=lambda item: (-item[1], item[0]),
        )[:amount]
        if not ranked:
            await interaction.reply("Todavía no hay registros de experiencia en este servidor.", private=True)
            return
        lines = []
        for position, (user_id, xp) in enumerate(ranked, start=1):
            name = _member_name(bot, server_id, user_id)
            lines.append(f"**{position}. {name}** — Nivel {level_for_xp(xp)} · {xp} XP")
        await interaction.reply("**Clasificación de experiencia de Matator**\n" + "\n".join(lines), private=True)

    @bot.on("MESSAGE_CREATE")
    async def on_message_create(message):
        await _on_message_create(bot, message)


__all__ = [
    "XP_COOLDOWN_SECONDS",
    "_award_message",
    "_change_server",
    "_empty_state",
    "_on_message_create",
    "_read_state",
    "level_for_xp",
    "register_experience_commands",
    "xp_for_next_level",
]

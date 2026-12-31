"""Matator-native member profiles backed by the Gateway cache and Bixie XP."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from matador import Bot

from .experience import _read_state, level_for_xp
from .roles import extract_option_id, extract_server_id


def _interaction_user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    if isinstance(user, Mapping):
        return str(user.get("id") or "")
    data = getattr(interaction, "data", None)
    nested = data.get("user") if isinstance(data, Mapping) else None
    return str(nested.get("id") or "") if isinstance(nested, Mapping) else ""


def _cached_member(bot: Any, server_id: str, user_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    if callable(getter):
        member = getter(server_id, user_id)
        if isinstance(member, Mapping):
            return member
    return None


def _cached_role_names(bot: Any, server_id: str, member: Mapping[str, Any]) -> list[str]:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if not isinstance(server, Mapping):
        servers = getattr(cache, "servers", None)
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    role_records = server.get("roles", []) if isinstance(server, Mapping) else []
    if not isinstance(role_records, list):
        return []
    role_names = {
        str(role.get("id")): str(role.get("name") or "Role")
        for role in role_records
        if isinstance(role, Mapping) and role.get("id")
    }
    role_ids = member.get("roles", [])
    if not isinstance(role_ids, list):
        return []
    return [
        role_names[role_id]
        for role_id in map(str, role_ids)
        if role_id in role_names and role_id != server_id
    ][:10]


def _xp_record(server_id: str, user_id: str) -> tuple[int, int]:
    state = _read_state()
    servers = state.get("servers", {})
    config = servers.get(server_id, {}) if isinstance(servers, Mapping) else {}
    members = config.get("members", {}) if isinstance(config, Mapping) else {}
    record = members.get(user_id, {}) if isinstance(members, Mapping) else {}
    if not isinstance(record, Mapping):
        return 0, 0
    try:
        xp = max(0, int(record.get("xp") or 0))
        messages = max(0, int(record.get("messages") or 0))
    except (TypeError, ValueError):
        return 0, 0
    return xp, messages


def register_profile_commands(bot: Bot) -> None:
    """Register a read-only member profile command for the current server."""

    @bot.command(
        "profile",
        "Muestra el perfil de un miembro en Matator y su experiencia de Bixie",
        options=[
            {"name": "user", "about": "Miembro cuyo perfil quieres consultar", "kind": "person"},
        ],
    )
    async def profile(interaction, user=None):
        data = getattr(interaction, "data", None)
        data = data if isinstance(data, Mapping) else {}
        server_id = extract_server_id(data)
        actor_id = _interaction_user_id(interaction)
        target_id = extract_option_id(user) if user is not None else actor_id
        if not server_id or not target_id:
            await interaction.reply(
                "Se necesita un servidor Matator y un contexto de miembro.",
                private=True,
            )
            return

        member = _cached_member(bot, server_id, target_id)
        if not member:
            await interaction.reply(
                "No encuentro a este miembro en la caché actual de Matator. "
                "Activa la opción de miembros del servidor en el portal de desarrolladores y vuelve a conectar Bixie.",
                private=True,
            )
            return
        user_data = member.get("user")
        user_data = user_data if isinstance(user_data, Mapping) else {}
        name = str(
            member.get("nick")
            or user_data.get("display_name")
            or user_data.get("global_name")
            or user_data.get("username")
            or user_data.get("name")
            or "Miembro de Matator"
        )[:80]
        xp, messages = _xp_record(server_id, target_id)
        level = level_for_xp(xp)
        roles = _cached_role_names(bot, server_id, member)
        roles_text = ", ".join(roles) if roles else "Sin roles adicionales en la caché"
        await interaction.reply(
            f"**{name} · Perfil del miembro**\n"
            f"Nivel: **{level}** · Experiencia: **{xp} XP**\n"
            f"Messages counted by Bixie: **{messages}**\n"
            f"Roles: {roles_text}",
            private=True,
        )


__all__ = ["register_profile_commands"]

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
        raise RuntimeError("The saved community configuration could not be read.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("The saved community configuration has an unsupported format.")
    if not isinstance(state.get("servers"), dict):
        raise RuntimeError("The saved community server map is invalid.")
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
            "I could not verify the Matator server context, so no community settings were changed.",
            private=True,
        )
        return None
    permission_mask = extract_permission_mask(data)
    if permission_mask is None or not permission_mask & (
        ADMIN_PERMISSION | MANAGE_SERVER_PERMISSION
    ):
        await interaction.reply(
            "You need Matator Admin or Manage server to configure community features.",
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
        return role_id, str(role.get("name") or "Verified")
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
        return str(server.get("name") or "this community")
    return "this community"


def _member_name(member: Any) -> str:
    if isinstance(member, Mapping):
        user = member.get("user")
        if isinstance(user, Mapping):
            return str(user.get("name") or user.get("username") or user.get("global_name") or user.get("id") or "A new member")
    return "A new member"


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
    status = str(record.get("status") or "Open").title()
    return {
        "title": f"Community suggestion · {status}",
        "text": str(record.get("text") or ""),
        "color": _DEFAULT_CARD_COLOUR if status == "Open" else "#16a34a" if status == "Accepted" else "#64748b",
        "fields": [
            {"name": "Submitted by", "value": str(record.get("author_name") or "Community member")},
            {"name": "Votes", "value": f"👍 {up}  ·  👎 {down}"},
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
        raise ValueError("Enter a start/end time in ISO 8601 format, including its UTC offset.")
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as error:
        raise ValueError("Use ISO 8601, for example 2026-12-30T18:00:00-05:00.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("The date/time must include a UTC offset, such as -05:00 or +00:00.")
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
            "name": "Previous verification panel",
            "channel_id": str(legacy.get("channel_id")),
            "message_id": str(legacy.get("message_id")),
            "role_id": str(legacy.get("role_id") or ""),
            "role_name": str(legacy.get("role_name") or "Verified"),
            "title": str(legacy.get("title") or "Community rules"),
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
        "hint": "Choose the next letter",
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
                "The word is hidden. Select its letters in the original order.",
                menus=_captcha_menu(nonce, current.get("choices", [])),\n                buttons=[],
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
        return False, "This verification panel was disabled or changed before the challenge finished."
    role_info = _valid_automation_role(bot, server_id, str(current.get("role_id") or ""))
    if not role_info:
        return False, "The verification role is no longer available or is not safe to assign."
    try:
        await bot.members.add_role(server_id, user_id, role_info[0])
    except ApiError as error:
        log.warning("Matador rejected a verification role (HTTP %s).", error.status)
        return False, f"Matador rejected the role assignment (HTTP {error.status}). Please contact a moderator."
    except Exception:
        log.exception("Could not assign a CAPTCHA verification role.")
        return False, "The answer was correct, but the role could not be assigned. Please contact a moderator."
    return True, role_info[1]


def _suggestion_controls(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    if str(record.get("status") or "open") != "open":
        return []
    votes = record.get("votes", {})
    if not isinstance(votes, Mapping):
        votes = {}
    up = sum(1 for value in votes.values() if value == "up")
    down = sum(1 for value in votes.values() if value == "down")
    return [
        {"id": "bixie_suggestion_vote:up", "label": f"👍 {up}"},
        {"id": "bixie_suggestion_vote:down", "label": f"👎 {down}"},
        {"id": "bixie_suggestion_review:accepted", "label": "Accept"},
        {"id": "bixie_suggestion_review:declined", "label": "Decline"},
    ]


def _community_card(title: str, text: str, fields: list[dict[str, str]] | None = None) -> list[dict[str, Any]]:
    card: dict[str, Any] = {"title": title, "text": text, "color": _DEFAULT_CARD_COLOUR}
    if fields:
        card["fields"] = fields[:10]
    return [card]


def _dashboard_choices() -> list[dict[str, str]]:
    return [
        {"value": "welcome", "label": "Welcome messages"},
        {"value": "farewell", "label": "Farewell messages"},
        {"value": "verification", "label": "CAPTCHA verification"},
        {"value": "suggestions", "label": "Suggestions"},
        {"value": "introductions", "label": "Introductions"},
        {"value": "activities", "label": "Polls, events and announcements"},
    ]


async def _show_dashboard(interaction: Any, token: str, *, update: bool = True) -> None:
    cards = _community_card(
        "Bixie · Community Setup",
        "Choose a section to configure. This private control panel replaces the old collection of separate setup commands. "
        "Changes apply only to this Matator server.",
    )
    menu = [{
        "id": f"bixie_community_section:{token}",
        "hint": "Choose a community section",
        "choices": _dashboard_choices(),
    }]
    if update:
        await interaction.update(cards=cards, menus=menu, buttons=[])
    else:
        await interaction.reply(cards=cards, menus=menu, private=True)


async def _show_section(interaction: Any, token: str, session: dict[str, Any]) -> None:
    section = str(session.get("section") or "")
    config = _server_config(str(session["server_id"]))
    navigation_id = f"bixie_community_navigation:{token}"

    if section == "verification":
        panels = _verification_panels(config)
        summary = "\n".join(
            f"• {item.get('name') or 'CAPTCHA panel'} — {item.get('method', 'buttons')} — "
            f"{item.get('role_name') or 'verified role'}"
            for item in panels
        ) or "No CAPTCHA panels are configured yet."
        menus = [{
            "id": navigation_id,
            "hint": "Choose a verification action",
            "choices": [
                {"value": "verification_new", "label": "Create CAPTCHA panel"},
                {"value": "verification_disable_all", "label": "Disable all panels"},
                {"value": "back", "label": "Back to sections"},
            ],
        }]
        if panels:
            menus.append({
                "id": f"bixie_community_panel_manage:{token}",
                "hint": "Manage an existing panel",
                "choices": [
                    {"value": str(item.get("id")), "label": str(item.get("name") or "CAPTCHA panel")[:80]}
                    for item in panels[:25]
                ],
            })
        await interaction.update(
            cards=_community_card(
                "Community Setup · CAPTCHA verification",
                "Each panel has its own channel, safe role, challenge method, expiry and attempt limit. "
                "Members must complete the challenge before Bixie assigns the verified role.\n\n" + summary,
            ),
            menus=menus,
            buttons=[],
        )
        return

    descriptions = {
        "welcome": "Send an automatic message when a member joins. Placeholders: {user}, {user_id}, {server}.",
        "farewell": "Send an automatic message when a member leaves. The leave event reliably provides {user_id} and {server}.",
        "suggestions": "Choose where members can submit suggestions. Submissions are published in the configured community channel.",
        "introductions": "Choose where members can publish an introduction after writing it in chat.",
        "activities": "Create a native Matator poll, schedule a server event or publish an announcement.",
    }
    labels = {
        "welcome": "Welcome messages",
        "farewell": "Farewell messages",
        "suggestions": "Suggestions",
        "introductions": "Introductions",
        "activities": "Community activities",
    }
    if section == "activities":
        await interaction.update(
            cards=_community_card(labels[section], descriptions[section]),
            menus=[{
                "id": navigation_id,
                "hint": "Choose a community activity",
                "choices": [
                    {"value": "activity_poll", "label": "Create poll"},
                    {"value": "activity_event", "label": "Create server event"},
                    {"value": "activity_announce", "label": "Publish announcement"},
                    {"value": "back", "label": "Back to sections"},
                ],
            }],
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
    status = f"Currently enabled in {channel_name}." if channel_id else "Not configured."
    await interaction.update(
        cards=_community_card(labels.get(section, "Community"), descriptions.get(section, "") + "\n\n" + status),
        menus=[{
            "id": navigation_id,
            "hint": "Choose what to do",
            "choices": [
                {"value": "configure", "label": "Configure"},
                {"value": "disable", "label": "Disable"},
                {"value": "back", "label": "Back to sections"},
            ],
        }],
        buttons=[],
    )

async def _start_channel_picker(interaction: Any, bot: Any, kind: str, **values: Any) -> None:
    server_id = _interaction_server_id(interaction)
    if not server_id:
        await interaction.reply("The Matator server context could not be verified.", private=True)
        return
    choices = _channel_choices(bot, server_id)
    if not choices:
        await interaction.update(
            cards=_community_card("No text channels found", "I could not find a selectable text channel in this server."),
            buttons=[],
            menus=[],
        )
        return
    token = _new_draft(interaction, kind, **values)
    await interaction.update(
        cards=_community_card(
            "Community Setup · Choose a channel",
            "Select a text channel from this Matator server. Voice and category channels are not accepted.",
        ),
        menus=[{
            "id": f"bixie_community_channel:{token}",
            "hint": "Select a channel",
            "choices": choices,
        }],
        buttons=[],
    )


async def _start_role_picker(interaction: Any, bot: Any, token: str, draft: dict[str, Any]) -> None:
    choices = _safe_role_choices(bot, str(draft["server_id"]))
    if not choices:
        await interaction.update(
            cards=_community_card(
                "No safe verification roles",
                "Create a role without Admin, Manage server or Manage roles permissions, then run Community Setup again.",
            ),
            menus=[],
            buttons=[],
        )
        _DRAFTS.pop(token, None)
        return
    await interaction.update(
        cards=_community_card(
            "Community Setup · Choose the verified role",
            "Only a non-privileged role from this server can be assigned automatically.",
        ),
        menus=[{
            "id": f"bixie_community_role:{token}",
            "hint": "Select the verified role",
            "choices": choices,
        }],
        buttons=[],
    )


async def _start_method_picker(interaction: Any, token: str) -> None:
    await interaction.update(
        cards=_community_card(
            "Community Setup · CAPTCHA method",
            "Choose how members will verify. Code and maths challenges are sent by direct message; the word challenge uses a private dropdown.",
        ),
        menus=[{
            "id": f"bixie_community_method:{token}",
            "hint": "Choose a CAPTCHA method",
            "choices": [
                {"value": "code", "label": "Private six-digit code"},
                {"value": "math", "label": "Private maths challenge"},
                {"value": "buttons", "label": "Word sequence · dropdown"},
            ],
        }],
        buttons=[],
    )


async def _start_setup_form(interaction: Any, bot: Any, token: str, draft: dict[str, Any]) -> None:
    """Collect community setup values as public, sequential chat replies."""
    kind = str(draft.get("kind") or "")
    channel_id = str(getattr(interaction, "channel_id", "") or "")
    try:
        async with chat_input_session(
            interaction,
            bot,
            "Bixie · Community Setup\nI will ask for the settings one at a time. You can type 'cancel' whenever you want to stop.",
            timeout=240,
        ) as chat:
            if kind in {"welcome", "farewell"}:
                prompt = "Write the message template. Supported placeholders: {user}, {user_id}, {server}."
                template = await chat.ask(prompt, max_length=1500)
                _change_server(str(draft["server_id"]), lambda config: config.update({
                    kind: {"channel_id": str(draft["channel_id"]), "message": template}
                }))
                _DRAFTS.pop(token, None)
                await chat.say(f"{kind.title()} messages are enabled in the selected channel.")
                return

            if kind == "verification":
                if len(_verification_panels(_server_config(str(draft["server_id"])))) >= _MAX_VERIFICATION_PANELS:
                    raise ChatInputError("This server already has 20 active CAPTCHA panels. Disable one before creating another.")
                name = await chat.ask("1/5 · What should this CAPTCHA panel be called?", max_length=64)
                title = await chat.ask("2/5 · Enter the title shown above the rules.", max_length=100)
                rules = await chat.ask("3/5 · Write the rules members must read.", max_length=3500)
                expires_raw = await chat.ask("4/5 · Challenge expiry in seconds (60–1,800).", max_length=4)
                attempts_raw = await chat.ask("5/5 · Maximum attempts (1–10).", max_length=2)
                try:
                    expires = int(expires_raw)
                    attempts = int(attempts_raw)
                except ValueError as error:
                    raise ChatInputError("Expiry and attempts must be whole numbers. Run setup again.") from error
                if not 60 <= expires <= 1800 or not 1 <= attempts <= 10:
                    raise ChatInputError("Expiry must be 60–1,800 seconds and attempts must be 1–10. Run setup again.")
                method = _normalise_captcha_method(draft.get("method"))
                if not method:
                    raise ChatInputError("The selected CAPTCHA method is not valid. Start setup again.")
                panel = {
                    "id": secrets.token_hex(8),
                    "name": name,
                    "channel_id": str(draft["channel_id"]),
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
                await chat.say("Publishing your rules and CAPTCHA panel…")
                message = await bot.messages.send(
                    panel["channel_id"],
                    cards=[{
                        "title": title,
                        "text": rules,
                        "color": _DEFAULT_CARD_COLOUR,
                        "fields": [{
                            "name": "Verification",
                            "value": f"Complete the {method} CAPTCHA to receive **{panel['role_name']}**.",
                        }],
                    }],
                    menus=[{
                        "id": "bixie_community_verify",
                        "hint": "Start verification",
                        "choices": [{"value": "verify", "label": "Verify"}],
                    }],
                )
                message_id = _message_id(message)
                if not message_id:
                    raise RuntimeError("Matador did not return a verification panel message ID.")
                panel["message_id"] = message_id

                def save_panel(config):
                    panels = _verification_panels(config)
                    if len(panels) >= _MAX_VERIFICATION_PANELS:
                        raise ValueError("This server already has the maximum number of active CAPTCHA panels.")
                    config["verification_panels"] = panels + [panel]
                    config.pop("verification", None)

                _change_server(str(draft["server_id"]), save_panel)
                _DRAFTS.pop(token, None)
                await chat.say(
                    f"CAPTCHA panel **{name}** published. Members must pass the challenge before receiving **{panel['role_name']}**."
                )
                return

            if kind == "poll":
                question = await chat.ask("1/3 · What is the poll question?", max_length=250)
                raw_choices = await chat.ask("2/3 · Enter 2–10 choices separated by | (a vertical bar).", max_length=1500)
                choices = [item.strip() for item in raw_choices.split("|") if item.strip()]
                if not 2 <= len(choices) <= 10 or len({value.casefold() for value in choices}) != len(choices):
                    raise ChatInputError("A poll needs 2–10 unique choices separated by |. Start the setup again.")
                hours_raw = await chat.ask("3/3 · How many hours should the poll remain open? Enter 1–168.", max_length=3)
                try:
                    hours = int(hours_raw)
                except ValueError as error:
                    raise ChatInputError("The poll duration must be a whole number of hours.") from error
                if not 1 <= hours <= 168:
                    raise ChatInputError("The poll duration must be between 1 and 168 hours.")
                await chat.say("Publishing your Matator poll…")
                await bot.messages.send(
                    str(draft["channel_id"]),
                    poll={"question": question, "choices": choices, "hours": hours},
                )
                _DRAFTS.pop(token, None)
                await chat.say("Your native Matator poll has been published.")
                return

            if kind == "announce":
                title = await chat.ask("1/2 · Enter the announcement title.", max_length=100)
                message = await chat.ask("2/2 · Write the announcement.", max_length=3500)
                await chat.say("Publishing your announcement…")
                await bot.messages.send(
                    str(draft["channel_id"]),
                    cards=[{"title": title, "text": message, "color": _DEFAULT_CARD_COLOUR}],
                )
                _DRAFTS.pop(token, None)
                await chat.say("Your community announcement has been published.")
                return

            raise ChatInputError("That Community Setup option is not available.")
    except ChatInputCancelled:
        _DRAFTS.pop(token, None)
        if channel_id:
            await bot.messages.send(channel_id, "Community setup cancelled.")
    except ChatInputBusy as error:
        await interaction.reply(str(error), private=True)
    except ChatInputTimeout:
        _DRAFTS.pop(token, None)
        if channel_id:
            await bot.messages.send(channel_id, "Community setup expired because no answer was received.")
    except (ChatInputError, ValueError) as error:
        _DRAFTS.pop(token, None)
        if channel_id:
            await bot.messages.send(channel_id, "Community setup stopped: " + str(error)[:450])
        log.info("Community setup stopped for %s: %s", kind, error)
    except Exception:
        _DRAFTS.pop(token, None)
        log.exception("Chat-based community setup failed for %s.", kind)
        if channel_id:
            await bot.messages.send(channel_id, "Community setup could not be completed. Check the Matator process log.")


async def _start_activity_event_setup(interaction: Any, bot: Any) -> None:
    """Create a scheduled Matator event using ordinary chat replies."""
    server_id = _interaction_server_id(interaction)
    channel_id = str(getattr(interaction, "channel_id", "") or "")
    if not server_id or not channel_id:
        await interaction.reply("Run Community Setup inside a Matator server channel.", private=True)
        return
    try:
        async with chat_input_session(
            interaction,
            bot,
            "Bixie · Create server event\nI will ask for the name, start time, end time and location.",
            timeout=240,
        ) as chat:
            name = await chat.ask("1/4 · What is the event name?", max_length=100)
            starts_raw = await chat.ask(
                "2/4 · When does it start? Use ISO 8601 and include your UTC offset, for example 2027-01-02T18:00:00-05:00.",
                max_length=50,
            )
            ends_raw = await chat.ask(
                "3/4 · When does it end? Use ISO 8601 and include your UTC offset.",
                max_length=50,
            )
            place = await chat.ask("4/4 · Enter the location or channel name.", max_length=200)
            starts = _parse_aware_datetime(starts_raw)
            ends = _parse_aware_datetime(ends_raw)
            if ends <= starts:
                raise ChatInputError("The end time must be later than the start time.")
            if starts <= int(time.time()):
                raise ChatInputError("The event must start in the future.")
            await chat.say("Creating your Matator server event…")
            await bot.events.create(server_id, name=name, starts=starts, ends=ends, place=place)
            await chat.say(f"Server event **{name}** has been created.")
    except ChatInputCancelled:
        await bot.messages.send(channel_id, "Server event setup cancelled.")
    except ChatInputBusy as error:
        await interaction.reply(str(error), private=True)
    except ChatInputTimeout:
        await bot.messages.send(channel_id, "Server event setup expired because no answer was received.")
    except (ChatInputError, ValueError) as error:
        await bot.messages.send(channel_id, "Server event setup stopped: " + str(error)[:450])
    except Exception:
        log.exception("Could not create a chat-configured Matator event.")
        await bot.messages.send(channel_id, "The server event could not be created. Check the Matator process log.")



async def _send_test_dm(bot: Any, user_id: str, *, content: str | None = None, cards=None) -> str:
    """Open the caller's direct-message channel and send a test payload."""
    dm = await bot.dms.open(users=[user_id])
    dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
    if not dm_id:
        raise RuntimeError("Matator did not return a direct-message channel.")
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
            await interaction.reply(f"{feature.title()} is not configured in this server yet.", private=True)
            return
        channel_id = _valid_channel(bot, server_id, setting.get("channel_id"))
        template = str(setting.get("message") or "")
        if not channel_id or not template:
            await interaction.reply(f"The configured {feature} channel or message is missing. Review Community Setup.", private=True)
            return
        # A real join has a member profile; a leave event only gives us the user ID.
        rendered_user = _member_name({"user": user}) if feature == "welcome" else user_id
        rendered = _render_template(
            template,
            user=rendered_user,
            user_id=user_id,
            server=server_name,
        )
        await interaction.wait(content=f"Sending your configured {feature} message privately…", private=True)
        try:
            await _send_test_dm(bot, user_id, content=rendered)
        except Exception:
            log.exception("Community Test could not send the %s preview by direct message.", feature)
            await interaction.edit(f"I could not send the {feature} test by direct message. Check your Matator DM settings and bot access.")
            return
        server = _cached_server(bot, server_id)
        channels = server.get("channels", []) if isinstance(server, Mapping) else []
        channel_name = next(
            (str(item.get("name") or channel_id) for item in channels
             if isinstance(item, Mapping) and str(item.get("id")) == channel_id),
            channel_id,
        )
        await interaction.edit(
            f"Your configured {feature} message was sent to your direct messages. "
            f"It was rendered with your account details; the normal destination is **#{channel_name}**. "
            "No public test message was posted."
        )
        return

    if feature == "verification":
        panels = _verification_panels(config)
        if not panels:
            await interaction.reply("CAPTCHA verification has no active panel to test. Create one in Community Setup first.", private=True)
            return
        panel = panels[0]
        channel_id = _valid_channel(bot, server_id, panel.get("channel_id"))
        role_info = _valid_automation_role(bot, server_id, panel.get("role_id"))
        method = _normalise_captcha_method(panel.get("method"))
        if not channel_id or not role_info or not method or not panel.get("message_id"):
            await interaction.reply("The first active CAPTCHA panel is incomplete or uses an unsafe role. Review Community Setup.", private=True)
            return
        try:
            messages = await bot.messages.list(channel_id, around=str(panel["message_id"]))
            if not any(_message_id(item) == str(panel["message_id"]) for item in (messages or [])):
                await interaction.reply("The configured CAPTCHA panel message could not be found. Republish it from Community Setup.", private=True)
                return
        except Exception:
            log.exception("Community Test could not read the configured CAPTCHA panel.")
            await interaction.reply("I could not read the configured CAPTCHA panel. Check the bot's channel access.", private=True)
            return
        try:
            expires_seconds = max(60, min(1800, int(panel.get("expires_seconds") or 300)))
            max_attempts = max(1, min(10, int(panel.get("max_attempts") or 5)))
        except (TypeError, ValueError):
            await interaction.reply("The CAPTCHA expiry or attempt limit is invalid. Reconfigure the panel.", private=True)
            return

        nonce = secrets.token_hex(8)
        test_panel_id = f"test-{panel.get('id') or 'panel'}"
        key = _captcha_key(server_id, user_id, test_panel_id)
        existing_nonce = _ACTIVE_CAPTCHA_KEYS.get(key)
        existing = _ACTIVE_CAPTCHAS.get(existing_nonce or "")
        if existing and time.monotonic() < float(existing.get("expires_at", 0)):
            await interaction.reply("You already have a CAPTCHA test open. Finish it or let it expire first.", private=True)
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
                f"**CAPTCHA TEST · {panel.get('name') or 'Verification panel'}**\n"
                f"Memorise this word: **{challenge['word']}**. It will disappear shortly; rebuild it using the buttons.\n"
                "Passing this test will not assign a role.",
                menus=_captcha_menu(nonce, challenge["choices"]),\n                buttons=[],
                private=True,
            )
            _schedule_button_word_hide(interaction, nonce)
            return

        if method == "code":
            answer = f"{secrets.randbelow(900000) + 100000:06d}"
            prompt = (
                "**Bixie CAPTCHA test**\n"
                f"Your test code is: {answer}\n"
                f"Reply with the six digits within {expires_seconds} seconds. "
                "Completing this test will not assign a role."
            )
        elif method == "math":
            left = secrets.randbelow(9) + 2
            right = secrets.randbelow(9) + 2
            answer = str(left + right)
            prompt = (
                "**Bixie CAPTCHA test**\n"
                f"Complete: {left} + {right} = ?\n"
                f"Reply with the result within {expires_seconds} seconds. "
                "Completing this test will not assign a role."
            )
        else:
            await interaction.reply("This CAPTCHA method is not supported by the test runner.", private=True)
            return

        challenge["answer"] = answer
        await interaction.wait(content="Opening a private CAPTCHA test…", private=True)
        try:
            dm = await bot.dms.open(users=[user_id])
            dm_id = str(dm.get("id") or dm.get("channel_id") or "") if isinstance(dm, Mapping) else ""
            if not dm_id:
                raise RuntimeError("Matator did not return a direct-message channel.")
            challenge["dm_channel_id"] = dm_id
            _ACTIVE_CAPTCHAS[nonce] = challenge
            _ACTIVE_CAPTCHA_KEYS[key] = nonce
            await bot.messages.send(dm_id, prompt)
        except Exception:
            _clear_captcha(nonce)
            log.exception("Community Test could not send a private CAPTCHA test.")
            await interaction.edit("I could not send the CAPTCHA test by DM. Check your Matator direct-message settings.")
            return
        await interaction.edit(
            f"The **{method}** CAPTCHA test for **{panel.get('name') or 'the first active panel'}** was sent by DM. "
            "Reply there to complete it; no role will be assigned."
        )
        return

    if feature in {"suggestions", "introductions"}:
        key = "suggestion_channel_id" if feature == "suggestions" else "introduction_channel_id"
        channel_id = _valid_channel(bot, server_id, config.get(key))
        if not channel_id:
            await interaction.reply(f"{feature.title()} is not configured with a valid text channel. Review Community Setup.", private=True)
            return
        if feature == "suggestions":
            card = {
                "title": "[BIXIE TEST] Community suggestion",
                "text": "Temporary test card. This is not a real suggestion and is not stored in the suggestion database.",
                "color": _DEFAULT_CARD_COLOUR,
                "fields": [{"name": "Submitted by", "value": user_name}, {"name": "Votes", "value": "👍 0  ·  👎 0"}],
            }
        else:
            card = {
                "title": f"[BIXIE TEST] Meet {user_name}"[:100],
                "text": "Temporary test introduction card. It is not saved as a member introduction.",
                "color": _DEFAULT_CARD_COLOUR,
            }
        await interaction.wait(content=f"Testing {feature} channel publishing…", private=True)
        try:
            message = await bot.messages.send(channel_id, cards=[card])
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matator did not return a message ID for the test card.")
        except Exception:
            log.exception("Community Test could not publish a temporary %s card.", feature)
            await interaction.edit(f"The {feature} test card could not be published. Check the configured channel and the bot's send-message permission.")
            return
        try:
            await bot.messages.delete(channel_id, message_id)
        except Exception:
            log.exception("Community Test published but could not remove its temporary %s card.", feature)
            await interaction.edit(
                f"The {feature} test card was published, so sending works, but Matator would not remove it. "
                f"The clearly marked test card remains in channel {channel_id} (message {message_id})."
            )
            return
        await interaction.edit(
            f"The {feature} channel accepted a temporary test card and Bixie removed it successfully. "
            "No suggestion or introduction record was created."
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
                await interaction.reply("No reaction-role panel is configured in this server.", private=True)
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
                await interaction.reply("The first reaction-role panel is missing its channel, message or a safe role mapping.", private=True)
                return
            messages = await bot.messages.list(channel_id, around=message_id)
            if not any(_message_id(item) == message_id for item in (messages or [])):
                await interaction.reply("The configured reaction-role message could not be found. Rebuild the panel with /role-setup.", private=True)
                return
            emoji = str(entry["emoji"])
            await interaction.wait(content="Checking reaction access on the configured panel…", private=True)
            await bot.messages.react(channel_id, message_id, emoji)
            try:
                await bot.messages.unreact(channel_id, message_id, emoji)
            except Exception:
                log.exception("The reaction-role test could not remove its temporary bot reaction.")
                await interaction.edit(
                    f"Matador accepted the test reaction **{emoji}**, but Bixie could not remove it. "
                    "The bot reaction may remain on the panel. No member role was changed."
                )
                return
            await interaction.edit(
                f"The configured reaction-role message accepted and removed a test reaction (**{emoji}**). "
                "This checks the panel and reaction API; it does not grant or remove a member role."
            )
        except Exception:
            log.exception("Community Test could not exercise the reaction-role panel.")
            await interaction.edit("The reaction-role test failed. Check the saved panel, channel access and Matator reaction permissions.")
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
                await interaction.reply("No live counters are configured in this server. Run /counter-setup first.", private=True)
                return
            server = _cached_server(bot, server_id)
            channels = server.get("channels", []) if isinstance(server, Mapping) else []
            original_names = {
                str(channel.get("id")): str(channel.get("name") or "")
                for channel in channels
                if isinstance(channel, Mapping) and channel.get("id")
            }
            await interaction.wait(content="Testing the live counter refresh…", private=True)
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
                    log.exception("Community Test could not restore counter channel %s after testing.", channel_id)
            total = int(result.get("total", 0))
            updated = int(result.get("updated", 0))
            unchanged = int(result.get("unchanged", 0))
            failed = int(result.get("failed", 0))
            unavailable = int(result.get("unavailable", 0))
            summary = (
                f"Counter test finished: **{updated}** channel name(s) refreshed, **{unchanged}** already current, "
                f"**{failed}** update(s) rejected and **{unavailable}** counter(s) unavailable. "
                f"Original names restored: **{restored}**; restore failures: **{restore_failed}**. "
                f"Checked **{total}** configured counter(s)."
            )
            if restore_failed:
                summary += " Check the affected channel names manually."
            await interaction.edit(summary)
        except Exception:
            log.exception("Community Test could not refresh live counters.")
            message = "The counter test failed. Check the counter state, Gateway cache and channel permissions."
            if deferred:
                await interaction.edit(message)
            else:
                await interaction.reply(message, private=True)
        return

    if feature == "embed":
        try:
            from .embeds import build_embed_card
            card = build_embed_card({
                "title": "Bixie · Embed test",
                "description": "This private test checks the Matator card builder and message endpoint.",
                "colour": _DEFAULT_CARD_COLOUR,
                "field_name": "Result",
                "field_value": "No card was published in a server channel.",
            })
            await interaction.wait(content="Sending a private embed-card test…", private=True)
            await _send_test_dm(bot, user_id, cards=[card])
        except Exception:
            log.exception("Community Test could not send an embed-card test.")
            await interaction.edit("The embed-card test failed. Check the card builder and direct-message access.")
            return
        await interaction.edit("The embed card was built and sent to your direct messages. Nothing was published in a server channel.")
        return

    await interaction.reply(
        "Choose a feature: welcome, farewell, verification, suggestions, introductions, reaction-roles, counters or embed. "
        "Run /community-test without a feature to inspect the saved configuration.",
        private=True,
    )


def register_community_commands(bot: Bot) -> None:
    """Register a compact setup dashboard, diagnostics and member-facing actions."""

    # ── One private setup dashboard ────────────────────────────────────────

    @bot.command("community-setup", "Open the private community configuration panel")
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
            await interaction.reply("This Community Setup panel expired or belongs to another member. Run /community-setup again.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0])
        if selected not in {item["value"] for item in _dashboard_choices()}:
            await interaction.reply("Choose a section from the Community Setup menu.", private=True)
            return
        session["section"] = selected
        await _show_section(interaction, token, session)

    @bot.button("bixie_community_navigation")
    async def community_navigation(interaction):
        raw = str(getattr(interaction, "argument", "") or "")
        token, separator, action = raw.partition(":")
        session = _setup_session(interaction, token)
        if not separator or not session:
            await interaction.reply("This Community Setup panel expired or belongs to another member. Run /community-setup again.", private=True)
            return
        section = str(session.get("section") or "")
        server_id = str(session["server_id"])

        if action == "back":
            await _show_dashboard(interaction, token)
            return
        if action == "configure":
            await _start_channel_picker(interaction, bot, section)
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
                cards=_community_card("Community Setup", f"{section.title()} has been disabled for this server."),
                buttons=[{"id": f"bixie_community_navigation:{token}:back", "label": "Back"}],
                menus=[],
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
                cards=_community_card("CAPTCHA verification disabled", "All active verification panels have been disabled. Their old messages no longer grant roles."),
                buttons=[{"id": f"bixie_community_navigation:{token}:back", "label": "Back"}],
                menus=[],
            )
            return
        if action == "activity_event":
            draft_token = _new_draft(interaction, "event")
            draft = _DRAFTS[draft_token]
            await interaction.show_form(
                f"bixie_community_setup_form:{draft_token}",
                "Community Setup · Server event",
                [
                    {"id": "name", "label": "Event name"},
                    {"id": "starts", "label": "Start time · ISO 8601 with UTC offset"},
                    {"id": "ends", "label": "End time · ISO 8601 with UTC offset"},
                    {"id": "place", "label": "Location or channel"},
                ],
            )
            return
        if action == "activity_poll":
            await _start_channel_picker(interaction, bot, "poll")
            return
        if action == "activity_announce":
            await _start_channel_picker(interaction, bot, "announce")
            return
        await interaction.reply("That Community Setup action is not available.", private=True)

    @bot.menu("bixie_community_channel")
    async def select_community_channel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This setup step expired or belongs to another member. Run /community-setup again.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0])
        channel_id = _valid_channel(bot, str(draft["server_id"]), {"id": selected})
        if not channel_id:
            await interaction.reply("Choose a text channel from this Matator server.", private=True)
            return
        draft["channel_id"] = channel_id
        kind = str(draft["kind"])
        if kind == "verification":
            await _start_role_picker(interaction, bot, token, draft)
        elif kind in {"welcome", "farewell", "poll", "announce"}:
            await _start_setup_form(interaction, token, draft)
        elif kind == "suggestions":
            _change_server(str(draft["server_id"]), lambda config: config.update({"suggestion_channel_id": channel_id}))
            _DRAFTS.pop(token, None)
            await interaction.update(
                cards=_community_card("Suggestions configured", "Members can now use /suggest. Submissions are collected privately and published in this channel."),
                buttons=[],
                menus=[],
            )
        elif kind == "introductions":
            _change_server(str(draft["server_id"]), lambda config: config.update({"introduction_channel_id": channel_id}))
            _DRAFTS.pop(token, None)
            await interaction.update(
                cards=_community_card("Introductions configured", "Members can now use /introduce. Their form responses will be published in this channel."),
                buttons=[],
                menus=[],
            )
        else:
            await interaction.reply("That setup step is not recognised.", private=True)

    @bot.menu("bixie_community_role")
    async def select_community_role(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "verification":
            await interaction.reply("This verification setup step expired. Run Community Setup again.", private=True)
            return
        selected = str((getattr(interaction, "values", []) or [""])[0])
        info = _valid_automation_role(bot, str(draft["server_id"]), {"id": selected})
        if not info:
            await interaction.reply("Choose a non-privileged role from this Matator server.", private=True)
            return
        draft["role_id"], draft["role_name"] = info
        await _start_method_picker(interaction, token)

    @bot.menu("bixie_community_method")
    async def select_captcha_method(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "verification":
            await interaction.reply("This CAPTCHA setup step expired. Run Community Setup again.", private=True)
            return
        method = _normalise_captcha_method((getattr(interaction, "values", []) or [""])[0])
        if not method:
            await interaction.reply("Choose one of the available CAPTCHA methods.", private=True)
            return
        draft["method"] = method
        await _start_setup_form(interaction, token, draft)

    @bot.menu("bixie_community_panel_manage")
    async def manage_verification_panel(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        session = _setup_session(interaction, token)
        if not session or session.get("section") != "verification":
            await interaction.reply("This Community Setup panel expired. Run /community-setup again.", private=True)
            return
        panel_id = str((getattr(interaction, "values", []) or [""])[0])
        panel = _panel_by_id(_server_config(str(session["server_id"])), panel_id)
        if not panel:
            await interaction.reply("That verification panel is no longer active.", private=True)
            return
        session["selected_panel_id"] = panel_id
        await interaction.update(
            cards=_community_card(
                f"CAPTCHA panel · {panel.get('name') or 'Unnamed'}",
                f"Channel: {panel.get('channel_id')}\nVerified role: {panel.get('role_name')}\nMethod: {panel.get('method')}\n"
                f"Expiry: {panel.get('expires_seconds')} seconds\nAttempts: {panel.get('max_attempts')}",
            ),
            buttons=[
                {"id": f"bixie_community_panel_disable:{token}:{panel_id}", "label": "Disable this panel"},
                {"id": f"bixie_community_navigation:{token}:back", "label": "Back to setup"},
            ],
            menus=[],
        )

    @bot.button("bixie_community_panel_disable")
    async def disable_verification_panel(interaction):
        raw = str(getattr(interaction, "argument", "") or "")
        token, separator, panel_id = raw.partition(":")
        session = _setup_session(interaction, token)
        if not separator or not session or session.get("section") != "verification":
            await interaction.reply("This Community Setup panel expired. Run /community-setup again.", private=True)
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
                "Verification panel disabled" if removed["value"] else "Panel already inactive",
                "The old panel message will no longer start a CAPTCHA or assign a role.",
            ),
            buttons=[{"id": f"bixie_community_navigation:{token}:back", "label": "Back"}],
            menus=[],
        )

    @bot.form("bixie_community_setup_form")
    async def submit_community_setup_form(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This setup form expired or belongs to another member. Run /community-setup again.", private=True)
            return
        kind = str(draft.get("kind") or "")
        options = getattr(interaction, "options", {})
        options = options if isinstance(options, Mapping) else {}

        if kind in {"welcome", "farewell"}:
            template = str(options.get("message") or "").strip()
            if not template or len(template) > 1500:
                await interaction.reply("Enter a message of 1–1,500 characters.", private=True)
                return
            _change_server(str(draft["server_id"]), lambda config: config.update({
                kind: {"channel_id": str(draft["channel_id"]), "message": template}
            }))
            _DRAFTS.pop(token, None)
            await interaction.reply(f"{kind.title()} messages are enabled in the selected channel.", private=True)
            return

        if kind == "verification":
            name = str(options.get("name") or "").strip()[:64]
            title = str(options.get("title") or "").strip()[:100]
            rules = str(options.get("rules") or "").strip()
            if not name or not title or not rules or len(rules) > 3500:
                await interaction.reply("Enter a panel name, a title and 1–3,500 characters of rules.", private=True)
                return
            try:
                expires = int(str(options.get("expires") or "300").strip())
                attempts = int(str(options.get("attempts") or "5").strip())
            except (TypeError, ValueError):
                await interaction.reply("Expiry and attempts must be whole numbers.", private=True)
                return
            if not 60 <= expires <= 1800 or not 1 <= attempts <= 10:
                await interaction.reply("Expiry must be 60–1,800 seconds and attempts must be 1–10.", private=True)
                return
            panel_id = secrets.token_hex(8)
            panel = {
                "id": panel_id,
                "name": name,
                "channel_id": str(draft["channel_id"]),
                "role_id": str(draft["role_id"]),
                "role_name": str(draft["role_name"]),
                "title": title,
                "rules": rules,
                "method": _normalise_captcha_method(draft.get("method")),
                "expires_seconds": expires,
                "max_attempts": attempts,
                "message_id": "",
                "enabled": True,
                "created_at": int(time.time()),
            }
            if not panel["method"]:
                await interaction.reply("The CAPTCHA method is not valid. Start setup again.", private=True)
                return
            existing_panels = _verification_panels(_server_config(str(draft["server_id"])))
            if len(existing_panels) >= _MAX_VERIFICATION_PANELS:
                await interaction.reply("This server has reached the limit of 20 active CAPTCHA panels. Disable one before creating another.", private=True)
                return
            await interaction.wait(content="Publishing your rules and CAPTCHA panel…", private=True)
            try:
                message = await bot.messages.send(
                    panel["channel_id"],
                    cards=[{
                        "title": title,
                        "text": rules,
                        "color": _DEFAULT_CARD_COLOUR,
                        "fields": [{
                            "name": "Verification",
                            "value": f"Complete the {panel['method']} CAPTCHA to receive **{panel['role_name']}**.",
                        }],
                    }],
                    buttons=[{"id": "bixie_community_verify", "label": "Verify", "main": True}],
                )
                message_id = _message_id(message)
                if not message_id:
                    raise RuntimeError("Matador did not return a message ID.")
                panel["message_id"] = message_id
                def save_panel(config):
                    panels = _verification_panels(config)
                    if len(panels) >= _MAX_VERIFICATION_PANELS:
                        raise ValueError("This server already has the maximum number of active CAPTCHA panels.")
                    config["verification_panels"] = panels + [panel]
                    config.pop("verification", None)
                _change_server(str(draft["server_id"]), save_panel)
            except Exception as error:
                log.exception("Could not publish or save a CAPTCHA panel.")
                await interaction.edit(f"The CAPTCHA panel could not be saved: {str(error)[:180]}")
                return
            _DRAFTS.pop(token, None)
            await interaction.edit(
                f"CAPTCHA panel **{name}** published in the selected channel. Members must pass the challenge before receiving **{panel['role_name']}**."
            )
            return

        if kind == "poll":
            question = str(options.get("question") or "").strip()
            raw_choices = str(options.get("choices") or "")
            choices = [item.strip() for item in raw_choices.split("|") if item.strip()]
            try:
                hours = int(str(options.get("hours") or "24").strip())
            except (TypeError, ValueError):
                hours = 0
            if not question or len(question) > 250 or not 2 <= len(choices) <= 10 or len({v.casefold() for v in choices}) != len(choices) or not 1 <= hours <= 168:
                await interaction.reply("Use a question of up to 250 characters, 2–10 unique choices separated by |, and a duration of 1–168 hours.", private=True)
                return
            await interaction.wait(content="Publishing your Matator poll…", private=True)
            try:
                await bot.messages.send(
                    str(draft["channel_id"]),
                    poll={"question": question, "choices": choices, "hours": hours},
                )
            except Exception:
                log.exception("Could not publish a native Matator poll.")
                await interaction.edit("The poll could not be published. Check the bot's channel permissions.")
                return
            _DRAFTS.pop(token, None)
            await interaction.edit("Your native Matator poll has been published.")
            return

        if kind == "announce":
            title = str(options.get("title") or "").strip()
            message = str(options.get("message") or "").strip()
            if not title or len(title) > 100 or not message or len(message) > 3500:
                await interaction.reply("Use a title of 1–100 characters and a message of 1–3,500 characters.", private=True)
                return
            await interaction.wait(content="Publishing your announcement…", private=True)
            try:
                await bot.messages.send(
                    str(draft["channel_id"]),
                    cards=[{"title": title, "text": message, "color": _DEFAULT_CARD_COLOUR}],
                )
            except Exception:
                log.exception("Could not publish a community announcement.")
                await interaction.edit("The announcement could not be published.")
                return
            _DRAFTS.pop(token, None)
            await interaction.edit("Your community announcement has been published.")
            return

        if kind == "event":
            name = str(options.get("name") or "").strip()
            place = str(options.get("place") or "").strip()
            if not name or len(name) > 100 or not place or len(place) > 200:
                await interaction.reply("Event names must be 1–100 characters and places 1–200 characters.", private=True)
                return
            try:
                starts = _parse_aware_datetime(options.get("starts"))
                ends = _parse_aware_datetime(options.get("ends"))
                if ends <= starts:
                    raise ValueError("The end time must be later than the start time.")
                if starts <= int(time.time()):
                    raise ValueError("The event must start in the future.")
            except ValueError as error:
                await interaction.reply(str(error), private=True)
                return
            await interaction.wait(content="Creating your Matator server event…", private=True)
            try:
                await bot.events.create(str(draft["server_id"]), name=name, starts=starts, ends=ends, place=place)
            except Exception:
                log.exception("Could not create a Matator server event.")
                await interaction.edit("The server event could not be created.")
                return
            _DRAFTS.pop(token, None)
            await interaction.edit(f"Server event **{name}** has been created.")
            return

        await interaction.reply("That Community Setup form is not recognised.", private=True)

    # ── Community Test: real per-feature tests plus optional diagnostics ───

    @bot.command(
        "community-test",
        "Run a real test of one configured community feature, or inspect all settings",
        options=[{
            "name": "feature",
            "about": "Feature to exercise; leave blank to run the full diagnostic",
            "kind": "text",
            "required": False,
            "choices": ["welcome", "farewell", "verification", "suggestions", "introductions", "reaction-roles", "counters", "embed"],
        }],
    )
    async def community_test(interaction, feature=None):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        feature = str(feature or "").strip().casefold()
        if feature:
            await _test_community_feature(interaction, bot, server_id, feature)
            return

        await interaction.wait(content="Checking Bixie community features and saved resources…", private=True)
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
                add_check("Matator server cache", True, "The current server is present in the Gateway cache.")
            else:
                add_check("Matator server cache", False, "The current server is missing from the Gateway cache.")

            async def check_published_message(label: str, channel_id: str, message_id: str) -> None:
                if not channel_id or not message_id:
                    add_check(label, False, "The channel or saved message ID is missing.")
                    return
                try:
                    messages = await bot.messages.list(channel_id, around=message_id)
                    found = any(_message_id(item) == message_id for item in (messages or []))
                    add_check(
                        label,
                        found,
                        "The saved message can be fetched from Matador." if found
                        else "Matador did not return the saved message. It may have been deleted or is not visible to the bot.",
                    )
                except ApiError as error:
                    add_check(label, False, f"Matador rejected the read request (HTTP {error.status}). Check channel access.")
                except Exception:
                    log.exception("Community Test could not read message %s in channel %s.", message_id, channel_id)
                    add_check(label, False, "The bot could not read the saved message from Matador.")

            for key, label in (("welcome", "Welcome messages"), ("farewell", "Farewell messages")):
                value = config.get(key)
                if isinstance(value, Mapping):
                    valid = _valid_channel(bot, server_id, value.get("channel_id"))
                    add_check(
                        label,
                        bool(valid),
                        "The configured text channel exists." if valid else "The configured text channel is missing or unsupported.",
                    )
                else:
                    add_check(label, None, "Not configured.")

            for key, label in (("suggestion_channel_id", "Suggestions"), ("introduction_channel_id", "Introductions")):
                value = config.get(key)
                if value:
                    valid = _valid_channel(bot, server_id, value)
                    add_check(
                        label,
                        bool(valid),
                        "The configured text channel exists." if valid else "The configured text channel is missing or unsupported.",
                    )
                else:
                    add_check(label, None, "Not configured.")

            verification_panels = _verification_panels(config)
            if not verification_panels:
                add_check("CAPTCHA verification", None, "No active verification panels are configured.")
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
                        f"CAPTCHA panel {index}: {panel.get('name') or 'Unnamed'}",
                        valid_record,
                        f"Channel: {'OK' if valid_channel else 'missing'}; reward role: {'safe' if valid_role else 'missing or privileged'}; "
                        f"method: {method or 'invalid'}; limits: {'OK' if valid_limits else 'invalid'}.",
                    )
                    if valid_channel and panel.get("message_id"):
                        await check_published_message(
                            f"CAPTCHA panel {index} published message",
                            str(panel["channel_id"]),
                            str(panel["message_id"]),
                        )
                if len(verification_panels) > 20:
                    add_check("CAPTCHA panel list", False, "More than 20 active records were found; review the saved state.")

            suggestions = config.get("suggestions", [])
            if isinstance(suggestions, list) and suggestions:
                checked_suggestions = 0
                for item in reversed(suggestions):
                    if not isinstance(item, Mapping) or not item.get("message_id") or not item.get("channel_id"):
                        continue
                    checked_suggestions += 1
                    await check_published_message(
                        f"Recent suggestion card {checked_suggestions}",
                        str(item["channel_id"]),
                        str(item["message_id"]),
                    )
                    if checked_suggestions >= 3:
                        break
            else:
                add_check("Suggestion cards", None, "No saved suggestion cards are available to inspect.")

            try:
                _read_state()
                add_check("Community storage", True, "The server-scoped community configuration can be read.")
            except Exception:
                log.exception("Community Test could not read community state.")
                add_check("Community storage", False, "The community state file could not be read.")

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
                    "Reaction-role engine",
                    reaction_handlers,
                    "The role setup command and both reaction Gateway handlers are registered."
                    if reaction_handlers else "The role setup command or reaction Gateway handlers are missing.",
                )
                available_roles = {item["id"] for item in available_reaction_roles(bot, server_id)}
                if not reaction_panels:
                    add_check("Reaction-role panels", None, "No reaction-role panels are configured in this server.")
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
                            f"Channel: {'OK' if channel_ok else 'missing'}; mapped roles: "
                            f"{'present and non-privileged' if safe else 'missing, empty or privileged'}; "
                            f"message ID: {'saved' if message_id else 'missing'}.",
                        )
                        if channel_ok and message_id:
                            await check_published_message(
                                f"Reaction-role panel {index} published message",
                                channel_id,
                                message_id,
                            )
                    if len(reaction_panels) > 10:
                        add_check("Reaction-role panel scan", None, "Only the first 10 panels were checked to keep diagnostics bounded.")
            except Exception:
                log.exception("Community Test could not inspect reaction-role state.")
                add_check("Reaction-role state", False, "The reaction-role configuration could not be read.")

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
                    "Counter engine",
                    counter_handlers,
                    "Counter setup/removal commands and refresh events are registered."
                    if counter_handlers else "Counter commands or refresh events are missing.",
                )
                if not counters:
                    add_check("Live counters", None, "No counters are configured in this server.")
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
                            f"Channel: {'OK' if channel_exists else 'missing'}; count: "
                            f"{str(value) if value is not None else 'unavailable'}; "
                            f"name: {'up to date' if current else 'stale or invalid'}.",
                        )
                    if len(counters) > 10:
                        add_check("Counter scan", None, "Only the first 10 counters were checked to keep diagnostics bounded.")
            except Exception:
                log.exception("Community Test could not inspect counter state.")
                add_check("Counter state", False, "The saved counter configuration could not be read.")

            # Validate the embed-card builder locally; do not publish a test card.
            try:
                card = build_embed_card({"title": "Bixie diagnostic", "description": "Local card validation."})
                embed_ok = ("command", "embed") in bot._handlers and bool(card.get("title") and card.get("text"))
                add_check(
                    "Embed-card builder",
                    embed_ok,
                    "The /embed command is registered and a Matator card payload passes local validation."
                    if embed_ok else "The /embed command or card payload builder is unavailable.",
                )
            except Exception:
                log.exception("Community Test could not validate the embed builder.")
                add_check("Embed-card builder", False, "The local embed-card payload validation failed.")

            configured = [status for _, status, _ in checks if status in {"PASS", "FAIL", "WARN"}]
            passed_count = sum(1 for status in configured if status == "PASS")
            failed_count = sum(1 for status in configured if status == "FAIL")
            warning_count = sum(1 for status in configured if status == "WARN")
            skipped_count = sum(1 for _, status, _ in checks if status == "SKIP")
            summary = (
                f"Passed: {passed_count} · Failed: {failed_count} · "
                f"Warnings: {warning_count} · Not configured: {skipped_count}"
            )
            diagnostic_lines = [
                f"{status} · {label}: {detail}"
                for label, status, detail in checks
            ]
            fields = []
            for start in range(0, len(diagnostic_lines), 8):
                fields.append({
                    "name": f"Diagnostics {start + 1}–{min(start + 8, len(diagnostic_lines))}",
                    "value": "\n".join(diagnostic_lines[start:start + 8])[:1000],
                })
            if len(fields) > 10:
                fields = fields[:9] + [{
                    "name": "Additional diagnostics",
                    "value": f"{len(diagnostic_lines) - 72} additional result(s) omitted. Review individual modules for more details.",
                }]
            await interaction.edit(
                cards=[{
                    "title": "Bixie · Community Test",
                    "text": summary + "\n\nLive checks fetch saved panel messages from Matator. This test is read-only: it does not publish messages, assign roles, rename channels or modify permissions. It cannot prove that Matator will accept future role changes or message sends.",
                    "color": "#16a34a" if not failed_count and not warning_count else "#d97706" if not failed_count else "#dc2626",
                    "fields": fields,
                }],
            )
        except Exception:
            log.exception("Community Test failed.")
            await interaction.edit("Community Test could not complete. Check the Matator Gateway, API access and saved configuration logs.")
    # ── Welcome and farewell Gateway events ────────────────────────────────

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

    # ── Multi-panel CAPTCHA verification (native Matator implementation) ──

    @bot.button("bixie_community_verify")
    async def start_member_verification(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        message = _message_object(interaction)
        message_id = str(message.get("id") or "")
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        if not server_id or not user_id or not message_id:
            await interaction.reply("This verification panel could not be identified.", private=True)
            return
        config = _server_config(server_id)
        panel = _panel_by_message(config, message_id)
        if not panel or str(panel.get("channel_id")) != channel_id:
            await interaction.reply("This verification panel is no longer active.", private=True)
            return
        role_info = _valid_automation_role(bot, server_id, str(panel.get("role_id") or ""))
        if not role_info:
            await interaction.reply("The verification role is missing or is not safe to assign. Contact a moderator.", private=True)
            return
        if _member_has_role(bot, server_id, user_id, role_info[0]):
            await interaction.reply("You have already completed this verification.", private=True)
            return
        panel_id = str(panel.get("id") or "")
        key = _captcha_key(server_id, user_id, panel_id)
        active_nonce = _ACTIVE_CAPTCHA_KEYS.get(key)
        active = _ACTIVE_CAPTCHAS.get(active_nonce or "")
        if active and time.monotonic() < float(active.get("expires_at", 0)):
            await interaction.reply("You already have a CAPTCHA challenge open. Finish that challenge before starting another.", private=True)
            return
        if active_nonce:
            if active:
                _VERIFY_COOLDOWNS[key] = time.monotonic() + 15
            _clear_captcha(active_nonce)
        cooldown = _VERIFY_COOLDOWNS.get(key, 0) - time.monotonic()
        if cooldown > 0:
            await interaction.reply(f"Please wait {int(cooldown) + 1} seconds before starting another challenge.", private=True)
            return

        method = _normalise_captcha_method(panel.get("method"))
        if method in {"code", "math"}:
            for other_nonce, other in list(_ACTIVE_CAPTCHAS.items()):
                if other.get("method") not in {"code", "math"} or other.get("user_id") != user_id:
                    continue
                if time.monotonic() < float(other.get("expires_at", 0)):
                    await interaction.reply(
                        "You already have a private CAPTCHA open in your direct messages. Finish it or let it expire before starting another.",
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
                f"Memorise this word: **{challenge['word']}**. It will disappear shortly; then rebuild it using the buttons in the correct order.",
                buttons=_captcha_buttons(nonce, challenge["choices"]),
                private=True,
            )
            _schedule_button_word_hide(interaction, nonce)
            return

        if method not in {"code", "math"}:
            await interaction.reply("This CAPTCHA method is not available. Contact a moderator.", private=True)
            return
        if method == "code":
            answer = f"{secrets.randbelow(900000) + 100000:06d}"
            prompt = "Your Bixie verification code is: " + answer + "\nEnter the six digits in this direct message. It expires in " + str(expires_seconds) + " seconds."
        else:
            left = secrets.randbelow(9) + 2
            right = secrets.randbelow(9) + 2
            answer = str(left + right)
            prompt = f"Complete this Bixie verification: {left} + {right} = ?\nReply with the result in this direct message. It expires in {expires_seconds} seconds."
        challenge["answer"] = answer
        await interaction.wait(content="Opening a private verification message…", private=True)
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
            await interaction.edit("I could not send you a direct message. Check your Matador direct-message settings and try again.")
            return
        await interaction.edit("Your CAPTCHA was sent by direct message. Reply there before it expires.")

    @bot.button("bixie_community_captcha_choice")
    async def answer_button_captcha(interaction):
        raw = str(getattr(interaction, "argument", "") or "")
        nonce, separator, choice_raw = raw.partition(":")
        challenge = _ACTIVE_CAPTCHAS.get(nonce)
        user_id = _interaction_user_id(interaction)
        server_id = _interaction_server_id(interaction)
        if not separator or not challenge or challenge.get("method") != "buttons":
            await interaction.reply("This CAPTCHA challenge is no longer available. Start again from the verification panel.", private=True)
            return
        if challenge.get("user_id") != user_id or challenge.get("server_id") != server_id:
            await interaction.reply("This CAPTCHA belongs to another member or server.", private=True)
            return
        try:
            index = int(choice_raw)
        except ValueError:
            await interaction.reply("That CAPTCHA button is not valid.", private=True)
            return
        choices = challenge.get("choices", [])
        sequence = challenge.get("sequence", [])
        if not isinstance(choices, list) or not isinstance(sequence, list) or not 0 <= index < len(choices):
            await interaction.reply("That CAPTCHA button is not valid.", private=True)
            return
        if time.monotonic() >= float(challenge.get("expires_at", 0)):
            _clear_captcha(nonce)
            await interaction.update("This CAPTCHA expired. Start a new challenge from the verification panel.", buttons=[])
            return
        if time.monotonic() < float(challenge.get("ready_at", 0)):
            await interaction.reply("Wait until the word has disappeared before answering.", private=True)
            return
        progress = int(challenge.get("progress", 0))
        if progress >= len(sequence):
            await interaction.reply("This CAPTCHA has already been completed.", private=True)
            return
        if choices[index] != sequence[progress]:
            challenge["attempts_left"] = max(0, int(challenge.get("attempts_left", 0)) - 1)
            challenge["progress"] = 0
            if challenge["attempts_left"] <= 0:
                _VERIFY_COOLDOWNS[challenge["key"]] = time.monotonic() + 60
                _clear_captcha(nonce)
                await interaction.update("The CAPTCHA attempts are exhausted. You can try again in 60 seconds.", buttons=[])
                return
            challenge["ready_at"] = time.monotonic() + _BUTTON_WORD_DISPLAY_SECONDS
            await interaction.update(
                f"That sequence was not correct. Attempts remaining: {challenge['attempts_left']}. "
                f"Memorise the word again: **{challenge['word']}**",
                menus=_captcha_menu(nonce, choices),\n                buttons=[],
            )
            _schedule_button_word_hide(interaction, nonce)
            return
        challenge["progress"] = progress + 1
        if challenge["progress"] < len(sequence):
            await interaction.update(
                f"Correct letters: {challenge['progress']}/{len(sequence)}. Choose the next letter.",
                buttons=_captcha_buttons(nonce, choices),
            )
            return

        if challenge.get("test_only"):
            _clear_captcha(nonce)
            await interaction.update(
                "CAPTCHA test passed. The challenge flow works; no member role was assigned or changed.",
                buttons=[],
            )
            return
        ok, result = await _assign_verification_role(
            bot,
            challenge["panel"],
            str(challenge["server_id"]),
            str(challenge["user_id"]),
        )
        _clear_captcha(nonce)
        if not ok:
            await interaction.update(result, buttons=[])
            return
        await interaction.update(f"Verification complete. You have received **{result}**.", buttons=[])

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
            await bot.messages.send(channel_id, "That CAPTCHA has expired. Start a new challenge from the server verification panel.")
            return
        answer = "".join(content.split())
        if secrets.compare_digest(answer, str(challenge.get("answer") or "")):
            if challenge.get("test_only"):
                _clear_captcha(nonce)
                await bot.messages.send(
                    channel_id,
                    "CAPTCHA test passed. The private challenge flow works; no member role was assigned or changed.",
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
                await bot.messages.send(channel_id, f"Verification complete. You have received **{result}**.")
            else:
                _clear_captcha(nonce)
                await bot.messages.send(channel_id, result)
            return
        challenge["attempts_left"] = max(0, int(challenge.get("attempts_left", 0)) - 1)
        remaining = challenge["attempts_left"]
        if remaining <= 0:
            _VERIFY_COOLDOWNS[challenge["key"]] = time.monotonic() + 60
            _clear_captcha(nonce)
            await bot.messages.send(channel_id, "The CAPTCHA attempts are exhausted. You can start a new challenge in 60 seconds.")
        else:
            await bot.messages.send(channel_id, f"That answer is not correct. Attempts remaining: {remaining}. Try again in this direct message.")

    # ── Member-facing suggestions and introductions ────────────────────────

    @bot.command("suggest", "Submit a community suggestion privately")
    async def suggest(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        if not server_id or not user_id:
            await interaction.reply("Run /suggest inside a Matator server.", private=True)
            return
        channel_id = str(_server_config(server_id).get("suggestion_channel_id") or "")
        if not channel_id:
            await interaction.reply("Suggestions are not configured in this server yet.", private=True)
            return
        token = _new_draft(interaction, "suggestion", channel_id=channel_id)
        await interaction.show_form(
            f"bixie_suggestion_submit:{token}",
            "Community suggestion",
            [{"id": "suggestion", "label": "What would you like to suggest?", "long": True}],
        )

    @bot.form("bixie_suggestion_submit")
    async def submit_suggestion(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "suggestion":
            await interaction.reply("This suggestion form expired or belongs to another member. Run /suggest again.", private=True)
            return
        text = str((getattr(interaction, "options", {}) or {}).get("suggestion") or "").strip()
        if not text or len(text) > 1500:
            await interaction.reply("A suggestion must contain 1–1,500 characters.", private=True)
            return
        author = getattr(interaction, "user", None)
        author_name = str(author.get("name") or author.get("username") or "Community member") if isinstance(author, Mapping) else "Community member"
        await interaction.wait(content="Submitting your suggestion…", private=True)
        try:
            message = await bot.messages.send(
                str(draft["channel_id"]),
                cards=[{
                    "title": "Community suggestion · Open",
                    "text": text,
                    "color": _DEFAULT_CARD_COLOUR,
                    "fields": [
                        {"name": "Submitted by", "value": author_name},
                        {"name": "Votes", "value": "👍 0  ·  👎 0"},
                    ],
                }],
                buttons=[
                    {"id": "bixie_suggestion_vote:up", "label": "👍 0"},
                    {"id": "bixie_suggestion_vote:down", "label": "👎 0"},
                    {"id": "bixie_suggestion_review:accepted", "label": "Accept"},
                    {"id": "bixie_suggestion_review:declined", "label": "Decline"},
                ],
            )
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matador did not return a suggestion message ID.")
            def save_suggestion(config):
                records = config.setdefault("suggestions", [])
                records.append({
                    "channel_id": str(draft["channel_id"]),
                    "message_id": message_id,
                    "text": text,
                    "author_id": str(draft["user_id"]),
                    "author_name": author_name,
                    "status": "open",
                    "votes": {},
                    "created_at": int(time.time()),
                })
                del records[:-_MAX_SUGGESTIONS_PER_SERVER]
            _change_server(str(draft["server_id"]), save_suggestion)
        except Exception:
            log.exception("Could not submit or store a community suggestion.")
            await interaction.edit("The suggestion could not be published or saved. Please try again later.")
            return
        _DRAFTS.pop(token, None)
        await interaction.edit("Your suggestion has been submitted to the community channel. Thank you!")

    @bot.button("bixie_suggestion_vote")
    async def vote_suggestion(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        message_id = str(_message_object(interaction).get("id") or "")
        choice = str(getattr(interaction, "argument", "") or "").strip().casefold()
        if choice not in {"up", "down"} or not server_id or not user_id or not channel_id or not message_id:
            await interaction.reply("That suggestion vote could not be identified.", private=True)
            return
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
            await interaction.reply("This suggestion is closed or is no longer registered.", private=True)
            return
        try:
            await interaction.update(
                cards=[_suggestion_card(record)],
                buttons=_suggestion_controls(record),
            )
        except Exception:
            log.exception("Could not update a community suggestion vote.")
            await interaction.reply("Your vote was recorded, but the card could not be refreshed.", private=True)

    @bot.button("bixie_suggestion_review")
    async def review_suggestion(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        message_id = str(_message_object(interaction).get("id") or "")
        status = str(getattr(interaction, "argument", "") or "").strip().casefold()
        if status not in {"accepted", "declined"} or not channel_id or not message_id:
            await interaction.reply("That suggestion review action is not valid.", private=True)
            return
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
            await interaction.reply("This suggestion is no longer registered.", private=True)
            return
        try:
            await interaction.update(cards=[_suggestion_card(record)], buttons=[])
        except Exception:
            await interaction.reply("The suggestion status was saved, but the card could not be refreshed.", private=True)

    @bot.command("introduce", "Share a member introduction privately")
    async def introduce(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        if not server_id or not user_id:
            await interaction.reply("Run /introduce inside a Matator server.", private=True)
            return
        channel_id = str(_server_config(server_id).get("introduction_channel_id") or "")
        if not channel_id:
            await interaction.reply("Introductions are not configured in this server yet.", private=True)
            return
        token = _new_draft(interaction, "introduction", channel_id=channel_id)
        await interaction.show_form(
            f"bixie_introduction_submit:{token}",
            "Member introduction",
            [{"id": "introduction", "label": "Tell the community about yourself", "long": True}],
        )

    @bot.form("bixie_introduction_submit")
    async def submit_introduction(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "introduction":
            await interaction.reply("This introduction form expired or belongs to another member. Run /introduce again.", private=True)
            return
        text = str((getattr(interaction, "options", {}) or {}).get("introduction") or "").strip()
        if not text or len(text) > 1500:
            await interaction.reply("An introduction must contain 1–1,500 characters.", private=True)
            return
        author = getattr(interaction, "user", None)
        name = str(author.get("name") or author.get("username") or "Community member") if isinstance(author, Mapping) else "Community member"
        await interaction.wait(content="Publishing your introduction…", private=True)
        try:
            await bot.messages.send(
                str(draft["channel_id"]),
                cards=[{"title": f"Meet {name[:70]}", "text": text, "color": _DEFAULT_CARD_COLOUR}],
            )
        except Exception:
            log.exception("Could not publish a member introduction.")
            await interaction.edit("Your introduction could not be published. Please try again later.")
            return
        _DRAFTS.pop(token, None)
        await interaction.edit("Your introduction has been published. Welcome to the community!")

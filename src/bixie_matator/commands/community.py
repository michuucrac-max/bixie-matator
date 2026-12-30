"""Persistent community features for Bixie on Matator.

This module stays Matator-native: it uses Matator Gateway events, messages,
buttons, native polls and planned-server-events endpoints. Its state is kept
separately from the Discord bot and is scoped by Matator server ID.
"""

from __future__ import annotations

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
        isinstance(channel, Mapping) and str(channel.get("id")) == channel_id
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


def register_community_commands(bot: Bot) -> None:
    """Register welcome, rules, suggestions, introductions, polls and events."""

    # ── Welcome and farewell ──────────────────────────────────────────────

    @bot.command(
        "welcome-setup",
        "Configure the channel and message used when a member joins",
        options=[
            {"name": "channel", "about": "Channel for new-member greetings", "kind": "channel", "required": True},
            {"name": "message", "about": "Use {user}, {user_id} and {server} as placeholders", "kind": "text", "required": True},
        ],
    )
    async def welcome_setup(interaction, channel, message):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        template = str(message or "").strip()
        if not channel_id or not template or len(template) > 1500:
            await interaction.reply("Choose a channel in this server and enter a message of 1–1,500 characters.", private=True)
            return
        try:
            _change_server(server_id, lambda config: config.update({
                "welcome": {"channel_id": channel_id, "message": template}
            }))
        except Exception:
            await interaction.reply("I could not save the welcome configuration.", private=True)
            return
        await interaction.reply("Welcome messages are now enabled in the selected channel.", private=True)

    @bot.command(
        "welcome-disable",
        "Disable automatic welcome messages for this server",
    )
    async def welcome_disable(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        _change_server(server_id, lambda config: config.pop("welcome", None))
        await interaction.reply("Automatic welcome messages have been disabled.", private=True)

    @bot.command(
        "farewell-setup",
        "Configure the channel and message used when a member leaves",
        options=[
            {"name": "channel", "about": "Channel for departure messages", "kind": "channel", "required": True},
            {"name": "message", "about": "Use {user_id} and {server} as placeholders", "kind": "text", "required": True},
        ],
    )
    async def farewell_setup(interaction, channel, message):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        template = str(message or "").strip()
        if not channel_id or not template or len(template) > 1500:
            await interaction.reply("Choose a channel in this server and enter a message of 1–1,500 characters.", private=True)
            return
        try:
            _change_server(server_id, lambda config: config.update({
                "farewell": {"channel_id": channel_id, "message": template}
            }))
        except Exception:
            await interaction.reply("I could not save the farewell configuration.", private=True)
            return
        await interaction.reply("Farewell messages are now enabled in the selected channel.", private=True)

    @bot.command(
        "farewell-disable",
        "Disable automatic farewell messages for this server",
    )
    async def farewell_disable(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        _change_server(server_id, lambda config: config.pop("farewell", None))
        await interaction.reply("Automatic farewell messages have been disabled.", private=True)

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
        content = _render_template(
            template,
            user=_member_name(member),
            user_id=user_id,
            server=_server_name(bot, server_id),
        )
        try:
            await bot.messages.send(channel_id, content)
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
        content = _render_template(
            template,
            user=user_id,
            user_id=user_id,
            server=_server_name(bot, server_id),
        )
        try:
            await bot.messages.send(channel_id, content)
        except ApiError as error:
            log.warning("Matador rejected a farewell message (HTTP %s).", error.status)
        except Exception:
            log.exception("Could not send a farewell message.")

    # ── Rules and role verification ──────────────────────────────────────

    @bot.command(
        "verification-setup",
        "Publish a rules card with a button that assigns the verified role",
        options=[
            {"name": "channel", "about": "Channel for the rules and verification card", "kind": "channel", "required": True},
            {"name": "role", "about": "Safe role to assign after acceptance", "kind": "role", "required": True},
            {"name": "title", "about": "Rules card title", "kind": "text", "required": True},
        ],
    )
    async def verification_setup(interaction, channel, role, title):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        role_info = _valid_automation_role(bot, server_id, role)
        title_text = str(title or "").strip()
        if not channel_id or not role_info or not title_text or len(title_text) > 100:
            await interaction.reply(
                "Choose a channel and a non-privileged role from this server. The title limit is 100 characters.",
                private=True,
            )
            return
        role_id, role_name = role_info
        _prune_drafts()
        token = secrets.token_urlsafe(9)
        _DRAFTS[token] = {
            "kind": "verification",
            "created_at": time.monotonic(),
            "user_id": _interaction_user_id(interaction),
            "server_id": server_id,
            "channel_id": channel_id,
            "role_id": role_id,
            "role_name": role_name,
            "title": title_text,
        }
        await interaction.show_form(
            f"bixie_verification_rules:{token}",
            "Community setup · Rules",
            [{"id": "rules", "label": "Rules shown before verification", "long": True}],
        )

    @bot.form("bixie_verification_rules")
    async def publish_verification_rules(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "verification":
            await interaction.reply("This verification setup expired or belongs to someone else. Run /verification-setup again.", private=True)
            return
        rules_text = str(interaction.options.get("rules") or "").strip()
        if not rules_text or len(rules_text) > 3500:
            await interaction.reply("Rules must contain 1–3,500 characters. Start /verification-setup again to retry.", private=True)
            return
        await interaction.wait(content="Publishing the rules and verification card…", private=True)
        try:
            message = await bot.messages.send(
                draft["channel_id"],
                cards=[{
                    "title": draft["title"],
                    "text": rules_text,
                    "color": _DEFAULT_CARD_COLOUR,
                    "fields": [{"name": "Verification", "value": f"Select the button below to accept and receive **{draft['role_name']}**."}],
                }],
                buttons=[{"id": "bixie_community_verify", "label": "I agree · Verify", "main": True}],
            )
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matador did not return a message ID.")
            _change_server(draft["server_id"], lambda config: config.update({
                "verification": {
                    "channel_id": draft["channel_id"],
                    "message_id": message_id,
                    "role_id": draft["role_id"],
                    "role_name": draft["role_name"],
                    "title": draft["title"],
                }
            }))
        except Exception:
            log.exception("Could not publish or save the verification card.")
            await interaction.edit("The verification card could not be published and saved. Check the bot's channel permissions.")
            return
        _DRAFTS.pop(token, None)
        await interaction.edit(f"Rules and verification card published. The button assigns **{draft['role_name']}** after a member accepts.")

    @bot.button("bixie_community_verify")
    async def verify_member(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        message = _message_object(interaction)
        message_id = str(message.get("id") or "")
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        config = _server_config(server_id or "")
        verification = config.get("verification")
        if (
            not server_id or not user_id or not isinstance(verification, Mapping)
            or str(verification.get("message_id")) != message_id
            or str(verification.get("channel_id")) != channel_id
        ):
            await interaction.reply("This verification panel is no longer active.", private=True)
            return
        role_id = str(verification.get("role_id") or "")
        role_info = _valid_automation_role(bot, server_id, role_id)
        if not role_info:
            await interaction.reply("The verification role is no longer available or is not safe to assign.", private=True)
            return
        await interaction.wait(content="Verifying your membership…", private=True)
        try:
            await bot.members.add_role(server_id, user_id, role_id)
        except ApiError as error:
            await interaction.edit(
                f"Matador rejected the verification role (HTTP {error.status}). Check the bot's role hierarchy."
            )
            return
        except Exception:
            log.exception("Could not assign a verification role.")
            await interaction.edit("Verification could not be completed. Please contact a moderator.")
            return
        await interaction.edit(f"You're verified and have received **{role_info[1]}**.")

    @bot.command("verification-disable", "Disable the active rules and verification panel")
    async def verification_disable(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        _change_server(server_id, lambda config: config.pop("verification", None))
        await interaction.reply("The active verification panel has been disabled. Its old message will no longer assign a role.", private=True)

    # ── Suggestions ──────────────────────────────────────────────────────

    @bot.command(
        "suggestion-setup",
        "Choose the channel where community suggestions will be published",
        options=[{"name": "channel", "about": "Suggestions channel", "kind": "channel", "required": True}],
    )
    async def suggestion_setup(interaction, channel):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        if not channel_id:
            await interaction.reply("Choose a channel from this Matator server.", private=True)
            return
        _change_server(server_id, lambda config: config.update({"suggestion_channel_id": channel_id}))
        await interaction.reply("The community suggestions channel has been configured.", private=True)

    @bot.command("suggestion-disable", "Disable community suggestions for this server")
    async def suggestion_disable(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        _change_server(server_id, lambda config: config.pop("suggestion_channel_id", None))
        await interaction.reply("New suggestions have been disabled. Existing suggestion cards remain available.", private=True)

    @bot.command("suggest", "Submit a community suggestion privately")
    async def suggest(interaction):
        server_id = _interaction_server_id(interaction)
        user_id = _interaction_user_id(interaction)
        if not server_id or not user_id:
            await interaction.reply("Run /suggest inside a Matator server.", private=True)
            return
        config = _server_config(server_id)
        channel_id = str(config.get("suggestion_channel_id") or "")
        if not channel_id:
            await interaction.reply("Suggestions are not configured in this server yet.", private=True)
            return
        _prune_drafts()
        token = secrets.token_urlsafe(9)
        _DRAFTS[token] = {
            "kind": "suggestion",
            "created_at": time.monotonic(),
            "user_id": user_id,
            "server_id": server_id,
            "channel_id": channel_id,
        }
        await interaction.show_form(
            f"bixie_suggestion_submit:{token}",
            "Community suggestion",
            [{"id": "suggestion", "label": "What would you like to suggest?", "long": True}],
        )

    @bot.form("bixie_suggestion_submit")
    async def submit_suggestion(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "suggestion":
            await interaction.reply("This suggestion form expired or belongs to someone else. Run /suggest again.", private=True)
            return
        suggestion_text = str(interaction.options.get("suggestion") or "").strip()
        if not suggestion_text or len(suggestion_text) > 1500:
            await interaction.reply("A suggestion must contain 1–1,500 characters.", private=True)
            return
        server_id = draft["server_id"]
        author = getattr(interaction, "user", None)
        author_name = str(author.get("name") or author.get("username") or "Community member") if isinstance(author, Mapping) else "Community member"
        try:
            await interaction.wait(content="Submitting your suggestion…", private=True)
            message = await bot.messages.send(
                draft["channel_id"],
                cards=[{
                    "title": "Community suggestion · Open",
                    "text": suggestion_text,
                    "color": _DEFAULT_CARD_COLOUR,
                    "fields": [
                        {"name": "Submitted by", "value": author_name},
                        {"name": "Votes", "value": "👍 0  ·  👎 0"},
                    ],
                }],
                buttons=[
                    {"id": "bixie_suggestion_vote:up", "label": "👍 0"},
                    {"id": "bixie_suggestion_vote:down", "label": "👎 0"},
                ],
            )
            message_id = _message_id(message)
            if not message_id:
                raise RuntimeError("Matador did not return a suggestion message ID.")

            def save_suggestion(config):
                suggestions = config.setdefault("suggestions", [])
                suggestions.append({
                    "channel_id": draft["channel_id"],
                    "message_id": message_id,
                    "text": suggestion_text,
                    "author_id": draft["user_id"],
                    "author_name": author_name,
                    "status": "open",
                    "votes": {},
                    "created_at": int(time.time()),
                })
                del suggestions[:-_MAX_SUGGESTIONS_PER_SERVER]
            _change_server(server_id, save_suggestion)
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
        result = {"found": False, "status": "open", "votes": {}}

        def record_vote(config):
            record = next(
                (
                    item for item in config.get("suggestions", [])
                    if isinstance(item, dict)
                    and str(item.get("channel_id")) == channel_id
                    and str(item.get("message_id")) == message_id
                ),
                None,
            )
            if not record:
                return
            result["found"] = True
            result["status"] = str(record.get("status") or "open")
            if result["status"] != "open":
                return
            votes = record.setdefault("votes", {})
            if votes.get(user_id) == choice:
                votes.pop(user_id, None)
            else:
                votes[user_id] = choice
            result["votes"] = dict(votes)

        _change_server(server_id, record_vote)
        if not result["found"]:
            await interaction.reply("This suggestion is no longer registered.", private=True)
            return
        if result["status"] != "open":
            await interaction.reply(f"This suggestion is already {result['status']}. Voting is closed.", private=True)
            return
        latest = _read_state()
        record = _suggestion_record(latest, server_id, channel_id, message_id)
        if not record:
            await interaction.reply("This suggestion is no longer available.", private=True)
            return
        await interaction.update(
            cards=[_suggestion_card(record)],
            buttons=_suggestion_buttons(message_id, result["votes"]),
        )

    @bot.command(
        "suggestion-review",
        "Accept or decline a community suggestion",
        options=[
            {"name": "channel", "about": "The suggestions channel", "kind": "channel", "required": True},
            {"name": "message_id", "about": "Message ID of the suggestion card", "kind": "text", "required": True},
            {"name": "status", "about": "Decision", "kind": "text", "required": True, "choices": ["accepted", "declined", "open"]},
        ],
    )
    async def suggestion_review(interaction, channel, message_id, status):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        message_id = str(message_id or "").strip()
        status = str(status or "").strip().casefold()
        if not channel_id or not message_id or status not in {"accepted", "declined", "open"}:
            await interaction.reply("Choose the correct channel, message ID and status.", private=True)
            return
        record = _suggestion_record(_read_state(), server_id, channel_id, message_id)
        if not record:
            await interaction.reply("I could not find that suggestion in this server.", private=True)
            return

        def update_status(config):
            suggestion = next(
                item for item in config.get("suggestions", [])
                if str(item.get("channel_id")) == channel_id and str(item.get("message_id")) == message_id
            )
            suggestion["status"] = status

        _change_server(server_id, update_status)
        updated = _suggestion_record(_read_state(), server_id, channel_id, message_id)
        if not updated:
            await interaction.reply("The suggestion status was saved, but its card could not be loaded.", private=True)
            return
        await interaction.wait(content="Updating the suggestion card…", private=True)
        try:
            buttons = _suggestion_buttons(message_id, updated.get("votes", {})) if status == "open" else []
            await bot.messages.edit(channel_id, message_id, cards=[_suggestion_card(updated)], buttons=buttons)
        except ApiError as error:
            await interaction.edit(f"The decision was saved, but Matador could not update the card (HTTP {error.status}).")
            return
        except Exception:
            log.exception("Could not update a reviewed suggestion card.")
            await interaction.edit("The decision was saved, but the original suggestion card could not be updated.")
            return
        await interaction.edit(f"Suggestion status changed to **{status}**.")

    # ── Introductions ────────────────────────────────────────────────────

    @bot.command(
        "introduction-setup",
        "Choose the channel for member introductions",
        options=[{"name": "channel", "about": "Introductions channel", "kind": "channel", "required": True}],
    )
    async def introduction_setup(interaction, channel):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        if not channel_id:
            await interaction.reply("Choose a channel from this Matator server.", private=True)
            return
        _change_server(server_id, lambda config: config.update({"introduction_channel_id": channel_id}))
        await interaction.reply("The member introduction channel has been configured.", private=True)

    @bot.command("introduction-disable", "Disable member introductions")
    async def introduction_disable(interaction):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        _change_server(server_id, lambda config: config.pop("introduction_channel_id", None))
        await interaction.reply("The introduction feature has been disabled.", private=True)

    @bot.command("introduce", "Share an introduction with the community")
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
        _prune_drafts()
        token = secrets.token_urlsafe(9)
        _DRAFTS[token] = {
            "kind": "introduction",
            "created_at": time.monotonic(),
            "user_id": user_id,
            "server_id": server_id,
            "channel_id": channel_id,
        }
        await interaction.show_form(
            f"bixie_introduction_submit:{token}",
            "Your community introduction",
            [{"id": "introduction", "label": "Tell the community about yourself", "long": True}],
        )

    @bot.form("bixie_introduction_submit")
    async def submit_introduction(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft or draft.get("kind") != "introduction":
            await interaction.reply("This introduction form expired or belongs to someone else. Run /introduce again.", private=True)
            return
        introduction = str(interaction.options.get("introduction") or "").strip()
        if not introduction or len(introduction) > 1500:
            await interaction.reply("An introduction must contain 1–1,500 characters.", private=True)
            return
        user = getattr(interaction, "user", None)
        name = str(user.get("name") or user.get("username") or "Community member") if isinstance(user, Mapping) else "Community member"
        await interaction.wait(content="Publishing your introduction…", private=True)
        try:
            await bot.messages.send(
                draft["channel_id"],
                cards=[{
                    "title": f"Meet {name}",
                    "text": introduction,
                    "color": _DEFAULT_CARD_COLOUR,
                }],
            )
        except Exception:
            log.exception("Could not publish a member introduction.")
            await interaction.edit("Your introduction could not be published. Please try again later.")
            return
        _DRAFTS.pop(token, None)
        await interaction.edit("Your introduction has been published. Welcome to the community!")

    # ── Native polls and planned events ──────────────────────────────────

    @bot.command(
        "community-poll",
        "Create a native Matator poll",
        options=[
            {"name": "question", "about": "Poll question", "kind": "text", "required": True},
            {"name": "choices", "about": "Two to ten choices, separated by |", "kind": "text", "required": True},
            {"name": "hours", "about": "Poll duration in hours (1–168)", "kind": "number"},
        ],
    )
    async def community_poll(interaction, question, choices, hours=24):
        server_id = _interaction_server_id(interaction)
        channel_id = str(getattr(interaction, "channel_id", None) or "")
        question_text = str(question or "").strip()
        options = [item.strip() for item in str(choices or "").split("|") if item.strip()]
        try:
            duration = int(hours if hours is not None else 24)
        except (TypeError, ValueError):
            duration = 0
        if not server_id or not channel_id:
            await interaction.reply("Run /community-poll in a Matator server channel.", private=True)
            return
        if not question_text or len(question_text) > 200 or len(options) < 2 or len(options) > 10 or len(set(options)) != len(options):
            await interaction.reply("Enter a question (1–200 characters) and 2–10 unique choices separated by |.", private=True)
            return
        if any(len(item) > 100 for item in options):
            await interaction.reply("Each poll choice must be 100 characters or fewer.", private=True)
            return
        if not 1 <= duration <= 168:
            await interaction.reply("Poll duration must be between 1 and 168 hours.", private=True)
            return
        try:
            await interaction.wait(content="Creating your poll…", private=True)
            await bot.messages.send(
                channel_id,
                poll={"question": question_text, "choices": options, "hours": duration},
            )
        except ApiError as error:
            await interaction.edit(f"Matador rejected the poll (HTTP {error.status}).")
            return
        except Exception:
            log.exception("Could not create a community poll.")
            await interaction.edit("The poll could not be created.")
            return
        await interaction.edit("Your community poll has been published.")

    @bot.command(
        "community-event",
        "Create a planned Matator server event",
        options=[
            {"name": "name", "about": "Event name", "kind": "text", "required": True},
            {"name": "starts", "about": "Start time in ISO 8601 with UTC offset", "kind": "text", "required": True},
            {"name": "ends", "about": "End time in ISO 8601 with UTC offset", "kind": "text", "required": True},
            {"name": "place", "about": "Event location or channel name", "kind": "text", "required": True},
        ],
    )
    async def community_event(interaction, name, starts, ends, place):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        event_name = str(name or "").strip()
        event_place = str(place or "").strip()
        if not event_name or len(event_name) > 100 or not event_place or len(event_place) > 200:
            await interaction.reply("Event names must be 1–100 characters and places 1–200 characters.", private=True)
            return
        try:
            start_timestamp = _parse_aware_datetime(starts)
            end_timestamp = _parse_aware_datetime(ends)
            if end_timestamp <= start_timestamp:
                raise ValueError("The end time must be later than the start time.")
            if start_timestamp <= int(time.time()):
                raise ValueError("The event must start in the future.")
        except ValueError as error:
            await interaction.reply(str(error), private=True)
            return
        await interaction.wait(content="Creating the server event…", private=True)
        try:
            await bot.events.create(
                server_id,
                name=event_name,
                starts=start_timestamp,
                ends=end_timestamp,
                place=event_place,
            )
        except ApiError as error:
            await interaction.edit(f"Matador rejected the event (HTTP {error.status}).")
            return
        except Exception:
            log.exception("Could not create a Matator server event.")
            await interaction.edit("The server event could not be created.")
            return
        await interaction.edit(f"Server event **{event_name}** has been created.")

    # ── Announcements and status ─────────────────────────────────────────

    @bot.command(
        "community-announce",
        "Publish a community announcement card",
        options=[
            {"name": "channel", "about": "Announcement destination", "kind": "channel", "required": True},
            {"name": "title", "about": "Announcement title", "kind": "text", "required": True},
            {"name": "message", "about": "Announcement message", "kind": "text", "required": True},
        ],
    )
    async def community_announce(interaction, channel, title, message):
        server_id = await _authorise_manage_server(interaction)
        if not server_id:
            return
        channel_id = _valid_channel(bot, server_id, channel)
        title_text = str(title or "").strip()
        message_text = str(message or "").strip()
        if not channel_id or not title_text or len(title_text) > 100 or not message_text or len(message_text) > 3500:
            await interaction.reply("Choose a channel in this server, a title of up to 100 characters and a message of up to 3,500.", private=True)
            return
        await interaction.wait(content="Publishing your announcement…", private=True)
        try:
            await bot.messages.send(
                channel_id,
                cards=[{"title": title_text, "text": message_text, "color": _DEFAULT_CARD_COLOUR}],
            )
        except Exception:
            log.exception("Could not publish a community announcement.")
            await interaction.edit("The announcement could not be published.")
            return
        await interaction.edit("Your community announcement has been published.")

    @bot.command("community-status", "Show which community features are configured")
    async def community_status(interaction):
        server_id = _interaction_server_id(interaction)
        if not server_id:
            await interaction.reply("Run /community-status inside a Matator server.", private=True)
            return
        config = _server_config(server_id)
        lines = ["**Community configuration**"]
        for key, label in (
            ("welcome", "Welcome messages"),
            ("farewell", "Farewell messages"),
            ("verification", "Rules and verification"),
            ("suggestion_channel_id", "Suggestions"),
            ("introduction_channel_id", "Introductions"),
        ):
            value = config.get(key)
            enabled = bool(value)
            if key in {"suggestion_channel_id", "introduction_channel_id"}:
                enabled = bool(value)
            lines.append(f"• {label}: {'enabled' if enabled else 'not configured'}")
        lines.append(f"• Suggestions stored: {len(config.get('suggestions', []))}")
        await interaction.reply("\n".join(lines), private=True)

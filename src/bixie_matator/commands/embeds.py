"""Matator-native embed-card creation with a compact, mobile-friendly wizard."""

from __future__ import annotations

import re
import secrets
import time
from typing import Any, Mapping

from matador import Bot

_HEX_COLOUR = re.compile(r"^#?[0-9a-fA-F]{6}$")
DEFAULT_COLOUR = "#8b5cf6"
_DRAFT_TTL_SECONDS = 15 * 60
_DRAFTS: dict[str, dict[str, Any]] = {}


def build_embed_card(options: Mapping[str, Any]) -> dict[str, Any]:
    """Validate form values and build the documented Matador card payload."""

    title = str(options.get("title") or "").strip()
    description = str(options.get("description") or "").strip()
    colour = str(options.get("colour") or DEFAULT_COLOUR).strip()

    if not title:
        raise ValueError("A title is required.")
    if len(title) > 256:
        raise ValueError("The title must be 256 characters or fewer.")
    if len(description) > 4_000:
        raise ValueError("The description must be 4,000 characters or fewer.")
    if not _HEX_COLOUR.fullmatch(colour):
        raise ValueError("Use a six-digit hexadecimal colour, for example #8b5cf6.")

    card: dict[str, Any] = {
        "title": title,
        "color": colour if colour.startswith("#") else f"#{colour}",
    }
    if description:
        card["text"] = description

    field_name = str(options.get("field_name") or "").strip()
    field_value = str(options.get("field_value") or "").strip()
    if bool(field_name) != bool(field_value):
        raise ValueError("Complete both field name and field value, or leave both empty.")
    if field_name:
        if len(field_name) > 256:
            raise ValueError("The field name must be 256 characters or fewer.")
        if len(field_value) > 1_000:
            raise ValueError("The field value must be 1,000 characters or fewer.")
        card["fields"] = [{"name": field_name, "value": field_value}]

    if "text" not in card and "fields" not in card:
        raise ValueError("Add a description or at least one field.")
    return card


def _prune_embed_drafts() -> None:
    """Discard abandoned drafts without keeping user input indefinitely."""

    now = time.monotonic()
    expired = [
        token for token, draft in _DRAFTS.items()
        if now - float(draft.get("created_at", 0)) > _DRAFT_TTL_SECONDS
    ]
    for token in expired:
        _DRAFTS.pop(token, None)


def _user_id(interaction: Any) -> str:
    user = getattr(interaction, "user", None)
    if isinstance(user, Mapping):
        return str(user.get("id") or "")
    return ""


def _draft_for(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_embed_drafts()
    draft = _DRAFTS.get(token)
    if not draft:
        return None
    if draft["user_id"] != _user_id(interaction):
        return None
    if draft["channel_id"] != str(getattr(interaction, "channel_id", None) or ""):
        return None
    return draft


async def _show_form(interaction: Any, form_id: str, title: str, fields: list[dict[str, Any]]) -> None:
    """Open a private form; each screen contains only one or two small inputs."""

    # Match the SDK's documented form helper used by /import. Forms are
    # private interaction UI already; passing private=True alongside form
    # causes Matador to reject the component response on some clients.
    await interaction.show_form(form_id, title, fields)


def _preview_card(draft: Mapping[str, Any]) -> dict[str, Any]:
    card: dict[str, Any] = {
        "title": draft["title"],
        "color": draft["colour"],
    }
    if draft.get("description"):
        card["text"] = draft["description"]
    if draft.get("field_name") and draft.get("field_value"):
        card["fields"] = [{
            "name": draft["field_name"],
            "value": draft["field_value"],
        }]
    return card


def _editor_buttons(token: str, draft: Mapping[str, Any]) -> list[dict[str, Any]]:
    field_action = "edit_field" if draft.get("field_name") else "add_field"
    return [
        {"id": f"bixie_embed_action:{token}:edit_title", "label": "Edit title"},
        {"id": f"bixie_embed_action:{token}:edit_description", "label": "Edit description"},
        {"id": f"bixie_embed_action:{token}:colour", "label": "Colour"},
        {"id": f"bixie_embed_action:{token}:{field_action}", "label": "Add field" if field_action == "add_field" else "Edit field"},
        {"id": f"bixie_embed_action:{token}:publish", "label": "Publish card", "main": True},
        {"id": f"bixie_embed_action:{token}:cancel", "label": "Cancel"},
    ]


async def _show_editor(
    interaction: Any,
    token: str,
    draft: Mapping[str, Any],
    *,
    update: bool = False,
    notice: str | None = None,
) -> None:
    content = "Review your card below. You can change any part before publishing."
    if notice:
        content = f"{notice}\n\n{content}"
    fields = {
        "cards": [_preview_card(draft)],
        "buttons": _editor_buttons(token, draft),
        "private": True,
    }
    if update:
        await interaction.update(content, **fields)
    else:
        await interaction.reply(content, **fields)


def register_embed_commands(bot: Bot) -> None:
    """Register the compact, step-by-step /embed card builder."""

    @bot.command("embed", "Create an embed card using a short, step-by-step editor")
    async def create_embed(interaction):
        if not interaction.channel_id or not _user_id(interaction):
            await interaction.reply(
                "Run /embed in a channel so I know where to publish the card.",
                private=True,
            )
            return
        await _show_form(
            interaction,
            "bixie_embed_title",
            "Embed builder · Title",
            [{"id": "title", "label": "Card title"}],
        )

    @bot.form("bixie_embed_title")
    async def set_title(interaction):
        title = str(interaction.options.get("title") or "").strip()
        if not title or len(title) > 256:
            await interaction.reply(
                "Enter a title with 1–256 characters, then run /embed again.",
                private=True,
            )
            return

        user_id = _user_id(interaction)
        channel_id = str(interaction.channel_id or "")
        if not user_id or not channel_id:
            await interaction.reply(
                "I could not identify the person or channel for this draft. Run /embed in a server channel.",
                private=True,
            )
            return

        _prune_embed_drafts()
        token = secrets.token_urlsafe(9)
        _DRAFTS[token] = {
            "created_at": time.monotonic(),
            "user_id": user_id,
            "channel_id": channel_id,
            "title": title,
            "description": "",
            "colour": DEFAULT_COLOUR,
            "field_name": "",
            "field_value": "",
        }
        await interaction.reply(
            "The title has been saved. Continue to the description step.",
            buttons=[{"id": f"bixie_embed_action:{token}:continue_description", "label": "Continue to description", "main": True}],
            private=True,
        )

    @bot.form("bixie_embed_description")
    async def set_description(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return
        description = str(interaction.options.get("description") or "").strip()
        if len(description) > 4_000:
            await interaction.reply("The description must be 4,000 characters or fewer. Reopen /embed to start again.", private=True)
            return
        draft["description"] = description
        draft["created_at"] = time.monotonic()
        await _show_editor(interaction, token, draft)

    @bot.button("bixie_embed_action")
    async def edit_embed(interaction):
        token, separator, action = interaction.argument.partition(":")
        draft = _draft_for(interaction, token)
        if not separator or not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return

        if action == "continue_description":
            await _show_form(
                interaction,
                f"bixie_embed_description:{token}",
                "Embed builder · Description",
                [{"id": "description", "label": "Description (optional)", "long": True}],
            )
            return

        if action == "continue_field_value":
            await _show_form(
                interaction,
                f"bixie_embed_field_value:{token}",
                "Embed builder · Field value",
                [{"id": "field_value", "label": "Field value", "long": True}],
            )
            return

        if action == "cancel":
            _DRAFTS.pop(token, None)
            await interaction.update("Embed draft cancelled.", cards=[], buttons=[], private=True)
            return

        if action == "publish":
            try:
                card = build_embed_card(draft)
            except ValueError as error:
                await _show_editor(interaction, token, draft, update=True, notice=str(error))
                return
            await interaction.wait(content="Publishing your card…", private=True)
            try:
                await bot.messages.send(draft["channel_id"], cards=[card])
            except Exception:
                await interaction.edit(
                    "I could not publish the card. Check that I can send messages in this channel, then try again.",
                    cards=[_preview_card(draft)],
                    buttons=_editor_buttons(token, draft),
                )
                return
            _DRAFTS.pop(token, None)
            await interaction.edit("Your card has been published.", cards=[], buttons=[])
            return

        if action in {"edit_title", "edit_description", "colour", "add_field", "edit_field"}:
            if action in {"add_field", "edit_field"}:
                # Never let a half-edited field publish with an old value.
                draft["field_name"] = ""
                draft["field_value"] = ""
            form_details = {
                "edit_title": (
                    f"bixie_embed_title_edit:{token}",
                    "Embed builder · Title",
                    [{"id": "title", "label": "Card title"}],
                ),
                "edit_description": (
                    f"bixie_embed_description_edit:{token}",
                    "Embed builder · Description",
                    [{"id": "description", "label": "Description (optional)", "long": True}],
                ),
                "colour": (
                    f"bixie_embed_colour:{token}",
                    "Embed builder · Colour",
                    [{"id": "colour", "label": "Hex colour (optional; default #8b5cf6)"}],
                ),
                "add_field": (
                    f"bixie_embed_field_name:{token}",
                    "Embed builder · Field name",
                    [{"id": "field_name", "label": "Field name"}],
                ),
                "edit_field": (
                    f"bixie_embed_field_name:{token}",
                    "Embed builder · Field name",
                    [{"id": "field_name", "label": "Field name"}],
                ),
            }
            form_id, title, fields = form_details[action]
            await _show_form(interaction, form_id, title, fields)
            return

        await interaction.reply("That embed editor action is not recognised.", private=True)

    @bot.form("bixie_embed_title_edit")
    async def edit_title_form(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return
        title = str(interaction.options.get("title") or "").strip()
        if not title or len(title) > 256:
            await interaction.reply("The title must contain 1–256 characters. Open the title editor again.", private=True)
            return
        draft["title"] = title
        draft["created_at"] = time.monotonic()
        await _show_editor(interaction, token, draft)

    @bot.form("bixie_embed_description_edit")
    async def edit_description_form(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return
        description = str(interaction.options.get("description") or "").strip()
        if len(description) > 4_000:
            await interaction.reply("The description must be 4,000 characters or fewer.", private=True)
            return
        draft["description"] = description
        draft["created_at"] = time.monotonic()
        await _show_editor(interaction, token, draft)

    @bot.form("bixie_embed_colour")
    async def set_colour(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return
        colour = str(interaction.options.get("colour") or DEFAULT_COLOUR).strip()
        if not _HEX_COLOUR.fullmatch(colour):
            await interaction.reply("Use a six-digit hexadecimal colour, for example #8b5cf6.", private=True)
            return
        draft["colour"] = colour if colour.startswith("#") else f"#{colour}"
        draft["created_at"] = time.monotonic()
        await _show_editor(interaction, token, draft)

    @bot.form("bixie_embed_field_name")
    async def set_field_name(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return
        field_name = str(interaction.options.get("field_name") or "").strip()
        if not field_name or len(field_name) > 256:
            await interaction.reply("The field name must contain 1–256 characters.", private=True)
            return
        draft["field_name"] = field_name
        draft["created_at"] = time.monotonic()
        await interaction.reply(
            "The field name has been saved. Continue to enter its value.",
            buttons=[{"id": f"bixie_embed_action:{token}:continue_field_value", "label": "Continue to field value", "main": True}],
            private=True,
        )

    @bot.form("bixie_embed_field_value")
    async def set_field_value(interaction):
        token = interaction.argument
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply("This embed draft expired or belongs to someone else. Run /embed again.", private=True)
            return
        field_value = str(interaction.options.get("field_value") or "").strip()
        if not field_value or len(field_value) > 1_000:
            await interaction.reply("The field value must contain 1–1,000 characters.", private=True)
            return
        draft["field_value"] = field_value
        draft["created_at"] = time.monotonic()
        await _show_editor(interaction, token, draft)

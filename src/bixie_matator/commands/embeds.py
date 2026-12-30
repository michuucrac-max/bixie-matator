"""Matator-native embed-card creation."""

from __future__ import annotations

import re
from typing import Any, Mapping

from matador import Bot

_HEX_COLOUR = re.compile(r"^#?[0-9a-fA-F]{6}$")
DEFAULT_COLOUR = "#8b5cf6"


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


def register_embed_commands(bot: Bot) -> None:
    """Register the interactive /embed card builder."""

    @bot.command("embed", "Open the editor to create and publish an embed card")
    async def create_embed(interaction):
        await interaction.show_form(
            "bixie_embed_create",
            "Create an embed",
            [
                {"id": "title", "label": "Title"},
                {"id": "description", "label": "Description", "long": True},
                {"id": "colour", "label": "Colour (six-digit hex; optional)"},
                {"id": "field_name", "label": "Field name (optional)"},
                {"id": "field_value", "label": "Field value (optional)", "long": True},
            ],
        )

    @bot.form("bixie_embed_create")
    async def publish_embed(interaction):
        channel_id = interaction.channel_id
        if not channel_id:
            await interaction.reply(
                "I could not identify the channel for this form. Please run /embed in a server channel.",
                private=True,
            )
            return

        try:
            card = build_embed_card(interaction.options)
        except ValueError as error:
            await interaction.reply(str(error), private=True)
            return

        await interaction.wait(content="Publishing your embed…", private=True)
        try:
            await bot.messages.send(channel_id, cards=[card])
        except Exception:
            await interaction.edit(
                "I could not publish the embed. Check that I can send messages in this channel."
            )
            return
        await interaction.edit("Your embed has been published.")

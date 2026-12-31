"""Matator-native embed-card creation with a chat-first wizard and dropdown actions."""

from __future__ import annotations

import re
import secrets
import time
from typing import Any, Mapping

from matador import Bot

from ..chat_input import (
    ChatInputBusy,
    ChatInputCancelled,
    ChatInputError,
    ChatInputTimeout,
    chat_input_session,
)

_HEX_COLOUR = re.compile(r"^#?[0-9a-fA-F]{6}$")
DEFAULT_COLOUR = "#8b5cf6"
_DRAFT_TTL_SECONDS = 15 * 60
_DRAFTS: dict[str, dict[str, Any]] = {}


def build_embed_card(options: Mapping[str, Any]) -> dict[str, Any]:
    """Validate chat answers and build a documented Matador card payload."""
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


def _read(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    try:
        return getattr(value, key)
    except (AttributeError, TypeError):
        return default


def _user_id(interaction: Any) -> str:
    return str(_read(_read(interaction, "user", {}), "id", "") or "")


def _channel_id(interaction: Any) -> str:
    channel_id = _read(interaction, "channel_id")
    if not channel_id:
        channel = _read(interaction, "channel")
        channel_id = _read(channel, "id") if channel is not None else None
    return str(channel_id or "")


def _draft_for(interaction: Any, token: str) -> dict[str, Any] | None:
    _prune_embed_drafts()
    draft = _DRAFTS.get(token)
    if not draft:
        return None
    if draft["user_id"] != _user_id(interaction):
        return None
    if draft["channel_id"] != _channel_id(interaction):
        return None
    return draft


def register_embed_commands(bot: Bot) -> None:
    """Register /embed using public chat prompts and a final dropdown."""

    @bot.command("embed", "Create an embed card by answering a few chat questions")
    async def create_embed(interaction):
        if not _channel_id(interaction) or not _user_id(interaction):
            await interaction.reply(
                "Run /embed in a server text channel so I know where to create the card.",
                private=True,
            )
            return

        try:
            async with chat_input_session(
                interaction,
                bot,
                "Bixie · Embed builder\nI will ask for the title, description, colour and an optional field.",
                timeout=180,
            ) as session:
                title = await session.ask(
                    "1/4 · What should the card title be?",
                    max_length=256,
                )
                description = await session.ask(
                    "2/4 · Write the card description. Send `skip` to leave it empty.",
                    max_length=4_000,
                    allow_empty=True,
                )
                if description.casefold() == "skip":
                    description = ""
                colour = await session.ask(
                    f"3/4 · Enter a six-digit hexadecimal colour (for example {DEFAULT_COLOUR}), or send `skip` for the default.",
                    max_length=7,
                    allow_empty=True,
                )
                if not colour or colour.casefold() == "skip":
                    colour = DEFAULT_COLOUR
                field_name = await session.ask(
                    "4/4 · Optional field name. Send `skip` to finish without a field.",
                    max_length=256,
                    allow_empty=True,
                )
                field_value = ""
                if field_name and field_name.casefold() != "skip":
                    field_value = await session.ask(
                        "Write the value for that field.",
                        max_length=1_000,
                    )
                else:
                    field_name = ""

                card = build_embed_card({
                    "title": title,
                    "description": "" if description.casefold() == "skip" else description,
                    "colour": colour,
                    "field_name": field_name,
                    "field_value": field_value,
                })
                token = secrets.token_urlsafe(9)
                _prune_embed_drafts()
                _DRAFTS[token] = {
                    "created_at": time.monotonic(),
                    "user_id": session.user_id,
                    "channel_id": session.channel_id,
                    "card": card,
                }
                await bot.messages.send(
                    session.channel_id,
                    "Review your card. Choose **Publish** or **Cancel** from the dropdown.",
                    cards=[card],
                    menus=[{
                        "id": f"bixie_embed_publish:{token}",
                        "hint": "Choose what to do with this card",
                        "choices": [
                            {"value": "publish", "label": "Publish card"},
                            {"value": "cancel", "label": "Cancel draft"},
                        ],
                    }],
                )
        except ChatInputCancelled:
            await bot.messages.send(_channel_id(interaction), "Embed setup cancelled.")
        except ChatInputBusy as error:
            await interaction.reply(str(error), private=True)
        except ChatInputTimeout:
            await bot.messages.send(_channel_id(interaction), "Embed setup expired because no answer was received.")
        except (ChatInputError, ValueError) as error:
            await bot.messages.send(_channel_id(interaction), "Embed setup stopped: " + str(error)[:500])
        except Exception:
            import logging
            logging.getLogger("bixie_matator.embeds").exception("Chat-based embed setup failed.")
            await bot.messages.send(_channel_id(interaction), "I could not finish the embed setup. Check the Matator process log and try again.")


    @bot.menu("bixie_embed_publish")
    async def publish_or_cancel_embed(interaction):
        token = str(getattr(interaction, "argument", "") or "")
        draft = _draft_for(interaction, token)
        if not draft:
            await interaction.reply(
                "This embed draft expired or belongs to someone else. Run /embed again.",
                private=True,
            )
            return
        action = str((getattr(interaction, "values", []) or [""])[0]).casefold()
        if action == "cancel":
            _DRAFTS.pop(token, None)
            await interaction.update("Embed draft cancelled.", cards=[], menus=[])
            return
        if action != "publish":
            await interaction.reply("Choose Publish card or Cancel draft from the dropdown.", private=True)
            return
        await interaction.wait(
            content="Publicando la tarjeta…",
            update=True,
        )
        try:
            await bot.messages.send(
                str(draft["channel_id"]),
                cards=[draft["card"]],
            )
        except Exception:
            import logging
            logging.getLogger("bixie_matator.embeds").exception("Could not publish an embed card.")
            await interaction.edit(
                "I could not publish the card. Check that Bixie can send messages in this channel.",
                cards=[],
                menus=[],
                buttons=[],
            )
            return
        _DRAFTS.pop(token, None)
        await interaction.edit("Your card has been published.", cards=[], menus=[], buttons=[])

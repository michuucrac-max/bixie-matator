"""Scoped text-input sessions for Matator configuration and member workflows.

A session accepts messages only from the person who opened it and only in the
channel assigned to that session. Private sessions can be routed to a DM.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Mapping

_ACTIVE_SESSIONS: set[tuple[str, str, str]] = set()


class ChatInputError(RuntimeError):
    """Base error for a guided chat-input session."""


class ChatInputCancelled(ChatInputError):
    """The member typed the cancellation keyword."""


class ChatInputBusy(ChatInputError):
    """The same member already has a setup session open in this channel."""


class ChatInputTimeout(ChatInputError):
    """The member did not answer within the allowed time."""


def _read(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    try:
        return getattr(value, key)
    except (AttributeError, TypeError):
        return default


def _interaction_identity(interaction: Any) -> tuple[str, str, str]:
    user = _read(interaction, "user", {}) or {}
    data = _read(interaction, "data", {}) or {}
    server_id = _read(interaction, "server_id") or _read(interaction, "guild_id")
    if not server_id:
        server_id = _read(data, "server_id") or _read(data, "guild_id")
    channel_id = _read(interaction, "channel_id") or _read(interaction, "channel")
    if isinstance(channel_id, Mapping):
        channel_id = channel_id.get("id")
    user_id = _read(user, "id")
    if not user_id or not channel_id:
        raise ChatInputError("I could not identify this chat. Run the command again in a server text channel.")
    return str(server_id or ""), str(channel_id), str(user_id)


class ChatInputSession:
    def __init__(
        self,
        interaction: Any,
        bot: Any,
        identity: tuple[str, str, str],
        timeout: int,
        *,
        private: bool = False,
    ):
        self.interaction = interaction
        self.bot = bot
        self.server_id, self.channel_id, self.user_id = identity
        self.timeout = max(15, min(int(timeout), 600))
        self.private = bool(private)

    async def say(self, content: str) -> None:
        await self.bot.messages.send(self.channel_id, str(content)[:1900])

    async def ask(
        self,
        prompt: str,
        *,
        min_length: int = 1,
        max_length: int = 1800,
        allow_empty: bool = False,
        timeout: int | None = None,
        attempts: int = 3,
    ) -> str:
        visibility = (
            "Reply here in this private chat. Only you and Bixie can read your answers. "
            if self.private
            else "Reply here in this channel. Your answer is visible to people who can read it. "
        )
        await self.say(
            str(prompt).rstrip()
            + "\n\n"
            + visibility
            + "Type cancel at any step to stop."
        )
        for _ in range(max(1, int(attempts))):
            try:
                message = await self.bot.wait_for(
                    "MESSAGE_CREATE",
                    lambda item: (
                        str(_read(item, "channel_id", "")) == self.channel_id
                        and str(_read(_read(item, "author", {}), "id", "")) == self.user_id
                        and not bool(_read(_read(item, "author", {}), "bot", False))
                    ),
                    timeout=self.timeout if timeout is None else max(15, min(int(timeout), 600)),
                )
            except (asyncio.TimeoutError, TimeoutError) as error:
                raise ChatInputTimeout("The setup timed out because no answer was received.") from error

            value = str(_read(message, "content", "") or "").strip()
            if value.casefold() in {"cancel", "cancelar", "stop", "exit"}:
                raise ChatInputCancelled("Setup cancelled.")
            if not value and not allow_empty:
                await self.say("Please send a text answer, or type cancel to stop.")
                continue
            if len(value) < min_length and not (allow_empty and not value):
                await self.say(f"That answer is too short. Please send at least {min_length} characters.")
                continue
            if len(value) > max_length:
                await self.say(f"That answer is too long. Please keep it under {max_length} characters.")
                continue
            return value
        raise ChatInputError("I could not accept that answer after several attempts. Start the setup again.")


@asynccontextmanager
async def chat_input_session(
    interaction: Any,
    bot: Any,
    intro: str,
    *,
    timeout: int = 180,
    channel_id: str | None = None,
    announce: bool = True,
) -> AsyncIterator[ChatInputSession]:
    identity = _interaction_identity(interaction)
    if channel_id:
        identity = (identity[0], str(channel_id), identity[2])
    if identity in _ACTIVE_SESSIONS:
        raise ChatInputBusy("You already have a Bixie setup waiting for an answer in this chat.")

    _ACTIVE_SESSIONS.add(identity)
    session = ChatInputSession(interaction, bot, identity, timeout, private=not announce)
    try:
        intro_text = (
            str(intro).strip()
            + "\n\n**Chat setup** · I will ask one question at a time. "
        )
        if announce:
            intro_text += (
                "Reply here with your answer; messages are visible in this channel. "
                "Type cancel to stop."
            )
            await interaction.reply(intro_text)
        else:
            intro_text += "Reply here with your answer. Type cancel to stop."
            await bot.messages.send(session.channel_id, intro_text)
        yield session
    finally:
        _ACTIVE_SESSIONS.discard(identity)

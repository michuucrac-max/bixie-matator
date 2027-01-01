"""Native Matator voice-call join, status and leave commands."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from matador import ApiError, Bot

log = logging.getLogger("bixie_matator.voice")

_ACTIVE_CALLS: dict[int, Any] = {}


def _server_id(interaction: Any) -> str:
    value = getattr(interaction, "server_id", None)
    if value:
        return str(value)
    data = getattr(interaction, "data", None)
    if isinstance(data, Mapping):
        value = data.get("server_id")
        if value:
            return str(value)
    return ""


def _channel_id(value: Any) -> str:
    if isinstance(value, Mapping):
        return str(value.get("id") or value.get("value") or "").strip()
    return str(value or "").strip()


def _cached_voice_channel(bot: Any, server_id: str, channel_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    if not isinstance(server, Mapping):
        servers = getattr(cache, "servers", None)
        server = servers.get(server_id) if isinstance(servers, Mapping) else None
    if not isinstance(server, Mapping):
        return None
    channels = server.get("channels", [])
    if not isinstance(channels, list):
        return None
    return next(
        (
            channel for channel in channels
            if isinstance(channel, Mapping)
            and str(channel.get("id") or "") == channel_id
            and str(channel.get("kind") or "").casefold() == "voice"
        ),
        None,
    )


def register_voice_commands(bot: Bot) -> None:
    """Register Matator's native WebRTC call controls."""

    @bot.command(
        "voice",
        "Conecta a Bixie a un canal de voz de Matator o administra su conexión",
        options=[
            {
                "name": "action",
                "about": "join, leave o status",
                "kind": "text",
                "required": True,
                "choices": ["join", "leave", "status"],
            },
            {
                "name": "channel",
                "about": "Canal de voz Matator al que se conectará Bixie",
                "kind": "channel",
            },
        ],
    )
    async def voice(interaction, action, channel=None):
        action_value = str(action or "").strip().casefold()
        if action_value not in {"join", "leave", "status"}:
            await interaction.reply("Selecciona join, leave o status.", private=True)
            return

        server_id = _server_id(interaction)
        if not server_id:
            await interaction.reply("Este comando solo funciona dentro de un servidor Matator.", private=True)
            return

        active = _ACTIVE_CALLS.get(id(bot))
        if active is not None and bool(getattr(active, "ended", False)):
            _ACTIVE_CALLS.pop(id(bot), None)
            active = None

        if action_value == "status":
            if active is None:
                await interaction.reply("Bixie no está conectada a ningún canal de voz de Matator.", private=True)
                return
            channel_id = str(getattr(active, "channel", "") or "")
            channel_record = _cached_voice_channel(bot, server_id, channel_id)
            channel_name = str(channel_record.get("name") or channel_id) if channel_record else channel_id
            await interaction.reply(
                f"Bixie mantiene una conexión de voz activa en **{channel_name}**.",
                private=True,
            )
            return

        if action_value == "leave":
            if active is None:
                await interaction.reply("Bixie no tiene una conexión de voz activa.", private=True)
                return
            await interaction.wait(content="Desconectando a Bixie del canal de voz…", private=True)
            try:
                await active.leave()
                _ACTIVE_CALLS.pop(id(bot), None)
                await interaction.edit("Bixie se desconectó del canal de voz.")
            except ApiError as error:
                await interaction.edit(
                    f"Matator rechazó la desconexión (HTTP {error.status})."
                )
            except Exception:
                log.exception("Could not leave the Matator voice call.")
                await interaction.edit("No se pudo completar la desconexión de voz.")
            return

        channel_id = _channel_id(channel)
        if not channel_id:
            await interaction.reply("Selecciona el canal de voz Matator al que quieres conectar a Bixie.", private=True)
            return
        channel_record = _cached_voice_channel(bot, server_id, channel_id)
        if not channel_record:
            await interaction.reply(
                "Selecciona un canal de voz que pertenezca a este servidor Matator. Los canales de texto no son válidos.",
                private=True,
            )
            return
        if active is not None and str(getattr(active, "channel", "")) == channel_id:
            await interaction.reply(
                f"Bixie ya está conectada a **{str(channel_record.get('name') or channel_id)}**.",
                private=True,
            )
            return

        await interaction.wait(
            content=f"Conectando a Bixie a **{str(channel_record.get('name') or 'el canal de voz')}**…",
            private=True,
        )
        try:
            call = await bot.voice.connect(channel_id)
            _ACTIVE_CALLS[id(bot)] = call
            await interaction.edit(
                f"Bixie se conectó al canal de voz **{str(channel_record.get('name') or channel_id)}**. "
                "Matator permite una llamada activa por bot; conectar a otro canal reemplaza la conexión anterior."
            )
        except ImportError:
            await interaction.edit(
                "La función de voz no está instalada en este proceso. Actualiza Matator para instalar el extra WebRTC."
            )
        except ApiError as error:
            await interaction.edit(
                f"Matator rechazó la conexión de voz (HTTP {error.status}). Comprueba el acceso de Bixie al canal."
            )
        except Exception as error:
            log.exception("Could not connect Bixie to Matator voice channel %s.", channel_id)
            await interaction.edit(
                "No se pudo conectar a ese canal de voz: " + str(error)[:250]
            )


if __name__ == "__main__":
    pass

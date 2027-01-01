"""Matator command for contributing to the shared Bixie Babel Tower.

Contributions are sent through the authenticated localhost Bixie Relay bridge.
Matator account IDs are converted to stable pseudonymous IDs by the Discord
process before the shared tower stores the block.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from typing import Any

from matador import Bot

from . import bridge as relay_bridge
from .roles import extract_server_id

log = logging.getLogger("bixie_matator.babel")

_ALLOWED_SHAPES = ["sheet", "heart", "circle", "puppy", "flower"]
_COLOR_PATTERN = re.compile(r"^#[0-9a-fA-F]{6}$")
_MAX_MESSAGE_LENGTH = 180


def _page_url() -> str:
    base = str(os.environ.get("BIXIE_BABEL_URL") or "https://bixie.go.altare.global").strip().rstrip("/")
    if not base.startswith("https://"):
        base = "https://bixie.go.altare.global"
    return base + "/babel"


def _context(interaction: Any) -> tuple[str | None, str | None, str]:
    data = getattr(interaction, "data", None)
    server_id = extract_server_id(data) if isinstance(data, Mapping) else None
    user = getattr(interaction, "user", None)
    user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
    username = "Miembro"
    if isinstance(user, Mapping):
        username = str(
            user.get("global_name") or user.get("display_name") or
            user.get("name") or user.get("username") or "Miembro"
        )
    return server_id, user_id or None, username[:80]


def register_babel_commands(bot: Bot) -> None:
    @bot.command(
        "babel",
        "Consulta la Torre de Babel global o añade un bloque desde Matator",
        options=[
            {"name": "message", "about": "Texto breve para añadir a la Torre (máximo 180 caracteres)", "kind": "text", "required": False},
            {"name": "shape", "about": "Forma del bloque", "kind": "text", "required": False,
             "choices": _ALLOWED_SHAPES},
            {"name": "color", "about": "Color hexadecimal del bloque, por ejemplo #8B5CF6", "kind": "text", "required": False},
        ],
    )
    async def babel(interaction, message=None, shape=None, color=None):
        page_url = _page_url()
        if message is None or not str(message).strip():
            await interaction.reply(
                cards=[{
                    "title": "🗼 La Torre de Babel",
                    "text": (
                        "La Torre es una construcción global compartida con la web de Bixie. "
                        "Puedes recorrer sus bloques o contribuir desde esta página:\\n"
                        + page_url
                        + "\\n\\nPara añadir un bloque desde Matator, vuelve a ejecutar /babel con el texto que quieras compartir. "
                        "Los aportes desde Matator requieren que este servidor tenga Bixie Relay conectado."
                    ),
                    "color": "#8b5cf6",
                }],
                private=True,
            )
            return

        server_id, user_id, username = _context(interaction)
        if not server_id or not user_id:
            await interaction.reply("No pude verificar tu usuario y servidor Matator.", private=True)
            return
        config = relay_bridge._config_for_server(str(server_id))
        if not config:
            await interaction.reply(
                "Primero conecta este servidor con Discord mediante /bridge action:setup. "
                "La Torre de Babel usa la conexión autenticada para llegar al almacenamiento global.",
                private=True,
            )
            return

        message_value = str(message).strip()
        if not 1 <= len(message_value) <= _MAX_MESSAGE_LENGTH:
            await interaction.reply("El texto debe contener entre 1 y 180 caracteres.", private=True)
            return
        shape_value = str(shape or "sheet").strip().casefold()
        if shape_value not in _ALLOWED_SHAPES:
            await interaction.reply("Selecciona una forma válida para el bloque.", private=True)
            return
        color_value = str(color or "#8b5cf6").strip()
        if not _COLOR_PATTERN.fullmatch(color_value):
            await interaction.reply("El color debe usar el formato hexadecimal #RRGGBB, por ejemplo #8B5CF6.", private=True)
            return

        await interaction.wait(content="Enviando tu bloque a la Torre de Babel global…", private=True)
        try:
            result = await relay_bridge._relay_request(
                "POST",
                "/matator/babel",
                payload={
                    "matator_server_id": str(server_id),
                    "user_id": str(user_id),
                    "username": username,
                    "message": message_value,
                    "shape": shape_value,
                    "color": color_value.upper(),
                },
            )
        except Exception as error:
            log.warning("Matator Babel contribution failed: %s", error)
            await interaction.edit(
                "No se pudo conectar con la Torre global. Comprueba que el puente Bixie Relay siga activo y vuelve a intentarlo."
            )
            return

        if not result.get("ok"):
            error_code = str(result.get("error") or "")
            if error_code == "cooldown":
                remaining_ms = max(0, int(result.get("remaining_ms") or 0))
                seconds = max(1, (remaining_ms + 999) // 1000)
                minutes = max(1, (seconds + 59) // 60)
                await interaction.edit(
                    f"Ya aportaste recientemente a la Torre. El cooldown global termina en aproximadamente {minutes} minuto(s)."
                )
                return
            if error_code in {"invalid_user", "empty_message"}:
                await interaction.edit("La Torre no aceptó el texto o la identidad de la cuenta Matator.")
                return
            await interaction.edit(
                "El puente rechazó la contribución. Verifica que ambos lados de Bixie Relay estén conectados y que el servidor siga registrado."
            )
            return

        block_number = result.get("block_number")
        total_blocks = result.get("total_blocks")
        details = f"Tu bloque se añadió a la Torre de Babel global. Número: **#{block_number}**."
        if total_blocks:
            details += f" Bloques en la Torre: **{total_blocks}**."
        details += f"\\nPuedes verlo aquí: {page_url}"
        await interaction.edit(details)


__all__ = ["register_babel_commands"]

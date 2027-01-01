"""Free, no-entry-fee community giveaways for Bixie on Matator."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from matador import ApiError, Bot, Permissions
from .roles import extract_option_id, extract_permission_mask, extract_server_id

log = logging.getLogger("bixie_matator.giveaways")
ADMIN = int(Permissions.ADMINISTRATOR)
MANAGE_SERVER = int(Permissions.MANAGE_SERVER)
MAX_MINUTES = 10_080
MAX_WINNERS = 10
MAX_ENTRANTS = 5_000
LOCK = threading.RLock()
WORKERS: dict[int, asyncio.Task] = {}


def _path() -> Path:
    return Path(os.environ.get("MATATOR_HOME", ".")).expanduser() / ".state" / "giveaways.json"


def _empty() -> dict[str, Any]:
    return {"version": 1, "servers": {}}


def _read_raw() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return _empty()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read giveaway state.")
        raise RuntimeError("No se pudo leer la configuración de sorteos.") from error
    if not isinstance(value, dict) or value.get("version") != 1 or not isinstance(value.get("servers"), dict):
        raise RuntimeError("La configuración de sorteos tiene un formato no compatible.")
    return value


def _write(value: Mapping[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def _read_state() -> dict[str, Any]:
    with LOCK:
        state = _read_raw()
        result = _empty()
        for server_id, records in state["servers"].items():
            if not isinstance(records, list):
                continue
            clean = []
            for item in records:
                if not isinstance(item, Mapping):
                    continue
                message_id = str(item.get("message_id") or "")
                channel_id = str(item.get("channel_id") or "")
                prize = str(item.get("prize") or "").strip()[:160]
                if not message_id or not channel_id or not prize:
                    continue
                try:
                    ends_at = max(0, int(item.get("ends_at") or 0))
                    winner_count = max(1, min(MAX_WINNERS, int(item.get("winner_count") or 1)))
                    created_at = max(0, int(item.get("created_at") or 0))
                    ended_at = max(0, int(item.get("ended_at") or 0))
                except (TypeError, ValueError):
                    continue
                entrants = item.get("entrants", [])
                winner_ids = item.get("winner_ids", [])
                clean.append({
                    "message_id": message_id,
                    "channel_id": channel_id,
                    "prize": prize,
                    "ends_at": ends_at,
                    "winner_count": winner_count,
                    "entrants": list(dict.fromkeys(str(x) for x in entrants if str(x)))[:MAX_ENTRANTS]
                        if isinstance(entrants, list) else [],
                    "winner_ids": list(dict.fromkeys(str(x) for x in winner_ids if str(x)))[:MAX_WINNERS]
                        if isinstance(winner_ids, list) else [],
                    "status": "ended" if item.get("status") == "ended" else "active",
                    "created_at": created_at,
                    "ended_at": ended_at,
                })
            result["servers"][str(server_id)] = clean
        return result


def _change(change):
    with LOCK:
        state = _read_raw()
        state.setdefault("servers", {})
        result = change(state)
        _write(state)
        return result


def _context(interaction: Any) -> tuple[str | None, str | None]:
    data = getattr(interaction, "data", None)
    server_id = extract_server_id(data) if isinstance(data, Mapping) else None
    user = getattr(interaction, "user", None)
    user_id = str(user.get("id") or "") if isinstance(user, Mapping) else ""
    return server_id, user_id or None


def _admin(interaction: Any) -> str | None:
    data = getattr(interaction, "data", None)
    if not isinstance(data, Mapping):
        return None
    server_id = extract_server_id(data)
    permissions = extract_permission_mask(data)
    if not server_id or permissions is None or not permissions & (ADMIN | MANAGE_SERVER):
        return None
    return str(server_id)


def _cached_channel(bot: Any, server_id: str, channel_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    server = getter(server_id) if callable(getter) else None
    channels = server.get("channels", []) if isinstance(server, Mapping) else []
    return next((
        channel for channel in channels
        if isinstance(channel, Mapping) and str(channel.get("id") or "") == channel_id
    ), None) if isinstance(channels, list) else None


def _find_raw(state: Mapping[str, Any], server_id: str, message_id: str) -> dict[str, Any] | None:
    records = state.get("servers", {}).get(server_id, [])
    if not isinstance(records, list):
        return None
    return next((
        item for item in records
        if isinstance(item, dict) and str(item.get("message_id") or "") == message_id
    ), None)


def _card(record: Mapping[str, Any], *, ended: bool = False) -> list[dict[str, Any]]:
    entrants = record.get("entrants", [])
    count = len(entrants) if isinstance(entrants, list) else 0
    if ended:
        winners = record.get("winner_ids", [])
        winner_text = ", ".join(str(value) for value in winners) if winners else "No hubo participantes."
        description = (
            f"Premio: {record['prize']}\\nEstado: Finalizado\\nParticipantes: {count}\\n"
            f"Ganador(es), ID: {winner_text}\\n\\nSorteo gratuito, sin pagos ni apuestas."
        )
        title = "🎉 Sorteo finalizado"
    else:
        description = (
            f"Premio: {record['prize']}\\nGanadores: {record['winner_count']}\\n"
            f"Finaliza: <t:{int(record['ends_at']) // 1000}:R>\\nParticipantes: {count}\\n\\n"
            "Pulsa el botón para participar gratis. Una participación por persona; no se requieren monedas ni pagos."
        )
        title = "🎁 Sorteo de la comunidad"
    return [{"title": title, "text": description, "color": "#8b5cf6"}]


def _button(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    count = len(record.get("entrants", [])) if isinstance(record.get("entrants"), list) else 0
    return [{"id": f"bixie_giveaway_join:{record['message_id']}", "label": f"Participar gratis ({count})", "main": True}]


async def _finish(bot: Any, server_id: str, message_id: str) -> dict[str, Any] | None:
    now = int(time.time() * 1000)

    def update(state):
        record = _find_raw(state, server_id, message_id)
        if not record or record.get("status") != "active":
            return None
        entrants = list(dict.fromkeys(str(value) for value in record.get("entrants", []) if str(value)))
        winner_count = min(max(1, int(record.get("winner_count") or 1)), len(entrants))
        winners = secrets.SystemRandom().sample(entrants, winner_count) if winner_count else []
        record["status"] = "ended"
        record["winner_ids"] = winners
        record["ended_at"] = now
        return dict(record)

    record = _change(update)
    if not record:
        return None
    message_error = None
    try:
        await bot.messages.edit(record["channel_id"], record["message_id"], cards=_card(record, ended=True), buttons=[])
    except Exception as error:
        message_error = error
        log.warning("Giveaway %s ended in state storage but its public message could not be updated: %s", message_id, error)
    return {"record": record, "message_error": message_error}


async def _expiry_worker(bot: Bot) -> None:
    try:
        while True:
            now = int(time.time() * 1000)
            state = _read_state()
            for server_id, records in state.get("servers", {}).items():
                for record in records if isinstance(records, list) else []:
                    if isinstance(record, Mapping) and record.get("status") == "active" and int(record.get("ends_at") or 0) <= now:
                        try:
                            await _finish(bot, str(server_id), str(record.get("message_id") or ""))
                        except Exception:
                            log.exception("Automatic giveaway finalization failed.")
            await asyncio.sleep(15)
    except asyncio.CancelledError:
        raise


def _start_worker(bot: Bot) -> None:
    key = id(bot)
    current = WORKERS.get(key)
    if current and not current.done():
        return
    task = asyncio.create_task(_expiry_worker(bot))
    WORKERS[key] = task

    def clear(done):
        if WORKERS.get(key) is done:
            WORKERS.pop(key, None)
        if not done.cancelled() and done.exception():
            log.error("Giveaway worker stopped: %s", done.exception())
    task.add_done_callback(clear)


async def _create(bot: Any, server_id: str, channel_id: str, prize: str, minutes: int, winner_count: int) -> dict[str, Any]:
    channel = _cached_channel(bot, server_id, channel_id)
    if not channel:
        raise ValueError("Selecciona un canal de este servidor Matator.")
    if str(channel.get("kind") or "").casefold() not in {"text", "announcement"}:
        raise ValueError("Los sorteos solo se pueden publicar en canales de texto o anuncios.")
    if not 1 <= len(prize) <= 160:
        raise ValueError("El premio debe contener entre 1 y 160 caracteres.")
    if not 1 <= minutes <= MAX_MINUTES:
        raise ValueError(f"La duración debe estar entre 1 y {MAX_MINUTES} minutos.")
    if not 1 <= winner_count <= MAX_WINNERS:
        raise ValueError(f"El número de ganadores debe estar entre 1 y {MAX_WINNERS}.")
    records = _read_state()["servers"].get(server_id, [])
    if sum(1 for item in records if item.get("status") == "active") >= 20:
        raise ValueError("Este servidor ya tiene 20 sorteos activos.")

    now = int(time.time() * 1000)
    record = {
        "message_id": "pending",
        "channel_id": channel_id,
        "prize": prize,
        "ends_at": now + minutes * 60_000,
        "winner_count": winner_count,
        "entrants": [],
        "winner_ids": [],
        "status": "active",
        "created_at": now,
        "ended_at": 0,
    }
    message = await bot.messages.send(
        channel_id,
        cards=_card(record),
        buttons=[{"id": "bixie_giveaway_join:pending", "label": "Participar gratis (0)", "main": True}],
    )
    message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
    if not message_id:
        raise RuntimeError("Matator no devolvió el ID del mensaje del sorteo.")
    record["message_id"] = message_id
    try:
        await bot.messages.edit(channel_id, message_id, cards=_card(record), buttons=_button(record))

        def save(state):
            server_records = state["servers"].setdefault(server_id, [])
            if sum(1 for item in server_records if isinstance(item, Mapping) and item.get("status") == "active") >= 20:
                raise ValueError("Este servidor ya tiene 20 sorteos activos.")
            server_records.append(record)

        _change(save)
    except Exception:
        try:
            await bot.messages.delete(channel_id, message_id)
        except Exception:
            log.exception("Could not delete an untracked giveaway message.")
        raise
    return record


def register_giveaway_commands(bot: Bot) -> None:
    @bot.command(
        "giveaway",
        "Administra sorteos comunitarios gratuitos",
        options=[
            {"name": "action", "about": "start, end o list", "kind": "text", "required": True, "choices": ["start", "end", "list"]},
            {"name": "channel", "about": "Canal de texto donde publicar el sorteo", "kind": "channel"},
            {"name": "prize", "about": "Descripción del premio (sin pagos ni apuestas)", "kind": "text"},
            {"name": "minutes", "about": "Duración en minutos (1–10080)", "kind": "number"},
            {"name": "winners", "about": "Cantidad de ganadores (1–10; predeterminado 1)", "kind": "number"},
            {"name": "message_id", "about": "ID del mensaje del sorteo que quieres finalizar", "kind": "text"},
        ],
    )
    async def giveaway(interaction, action, channel=None, prize=None, minutes=None, winners=None, message_id=None):
        action_value = str(action or "").strip().casefold()
        server_id = _context(interaction)[0]
        if not server_id:
            await interaction.reply("Este comando solo funciona dentro de un servidor Matator.", private=True)
            return
        if action_value == "list":
            active = [item for item in _read_state()["servers"].get(server_id, []) if item.get("status") == "active"]
            if not active:
                await interaction.reply("No hay sorteos activos en este servidor.", private=True)
                return
            lines = [
                f"- {item['prize']} · mensaje {item['message_id']} · {len(item.get('entrants', []))} participantes · finaliza <t:{int(item['ends_at']) // 1000}:R>"
                for item in active[:20]
            ]
            await interaction.reply("**Sorteos activos**\\n" + "\\n".join(lines), private=True)
            return

        authorised_server = _admin(interaction)
        if not authorised_server:
            await interaction.reply("Necesitas Administrador o Gestionar servidor de Matator para administrar sorteos.", private=True)
            return
        await interaction.wait(content="Procesando la configuración del sorteo…", private=True)

        if action_value == "start":
            channel_id = extract_option_id(channel)
            prize_value = str(prize or "").strip()
            try:
                duration_value = int(minutes)
                winner_value = 1 if winners is None else int(winners)
                if isinstance(minutes, float) and not minutes.is_integer():
                    raise ValueError("La duración debe ser un número entero.")
                if isinstance(winners, float) and not winners.is_integer():
                    raise ValueError("La cantidad de ganadores debe ser un número entero.")
                record = await _create(bot, server_id, channel_id or "", prize_value, duration_value, winner_value)
            except (TypeError, ValueError) as error:
                await interaction.edit(str(error) or "Revisa los datos del sorteo.")
                return
            except ApiError as error:
                await interaction.edit(f"Matator rechazó la publicación (HTTP {error.status}). Comprueba los permisos del canal.")
                return
            except Exception:
                log.exception("Could not create a giveaway.")
                await interaction.edit("No se pudo publicar el sorteo. No se guardó como activo.")
                return
            await interaction.edit(
                f"Sorteo publicado en <#{record['channel_id']}>. Finaliza <t:{record['ends_at'] // 1000}:R>. La participación es gratuita."
            )
            return

        if action_value == "end":
            selected = str(message_id or "").strip()
            if not selected:
                await interaction.edit("Indica el ID del mensaje del sorteo que quieres finalizar.")
                return
            try:
                result = await _finish(bot, server_id, selected)
            except Exception:
                log.exception("Could not finish a giveaway.")
                await interaction.edit("No se pudo cerrar el sorteo. Su estado guardado no cambió.")
                return
            if not result:
                await interaction.edit("No encontré un sorteo activo con ese ID en este servidor.")
                return
            record = result["record"]
            winner_text = ", ".join(record.get("winner_ids", [])) if record.get("winner_ids") else "ninguno"
            suffix = " El mensaje público no se pudo actualizar, pero el resultado quedó guardado." if result["message_error"] else ""
            await interaction.edit(f"Sorteo finalizado. Ganadores (IDs): {winner_text}.{suffix}")
            return

        await interaction.edit("Selecciona start, end o list.")

    @bot.button("bixie_giveaway_join")
    async def join_giveaway(interaction):
        server_id, user_id = _context(interaction)
        message_id = str(getattr(interaction, "argument", "") or "").strip()
        message = getattr(interaction, "message", None)
        actual_message_id = str(message.get("id") or "") if isinstance(message, Mapping) else ""
        channel_id = str(getattr(interaction, "channel_id", "") or "")
        if not server_id or not user_id or not message_id or actual_message_id != message_id:
            await interaction.reply("No pude validar el sorteo original. Abre el mensaje y vuelve a intentarlo.", private=True)
            return
        await interaction.wait(content="Registrando tu participación gratuita…", private=True)
        now = int(time.time() * 1000)

        def add_entry(state):
            record = _find_raw(state, str(server_id), message_id)
            if not record or str(record.get("channel_id") or "") != channel_id or record.get("status") != "active":
                return ("closed", 0)
            if int(record.get("ends_at") or 0) <= now:
                return ("expired", len(record.get("entrants", [])))
            entrants = record.setdefault("entrants", [])
            if user_id in entrants:
                return ("already", len(entrants))
            if len(entrants) >= MAX_ENTRANTS:
                return ("limit", len(entrants))
            entrants.append(user_id)
            return ("joined", len(entrants))

        try:
            status, count = _change(add_entry)
        except Exception:
            log.exception("Could not persist a giveaway entry.")
            await interaction.edit("No se pudo guardar tu participación; no quedaste inscrito.")
            return

        if status == "joined":
            record = next((item for item in _read_state()["servers"].get(str(server_id), []) if item["message_id"] == message_id), None)
            try:
                if record:
                    await bot.messages.edit(channel_id, message_id, cards=_card(record), buttons=_button(record))
                await interaction.edit(f"Tu participación quedó registrada. Participantes: {count}.")
            except Exception:
                log.warning("Giveaway entry was stored but the public panel could not refresh.")
                await interaction.edit("Tu participación quedó guardada, pero no pude refrescar el panel.")
        elif status == "already":
            await interaction.edit("Ya estás participando en este sorteo.")
        elif status == "expired":
            await _finish(bot, str(server_id), message_id)
            await interaction.edit("El plazo terminó y el sorteo se está cerrando.")
        elif status == "limit":
            await interaction.edit("Este sorteo alcanzó su límite de participantes.")
        else:
            await interaction.edit("Este sorteo ya no está disponible.")

    @bot.on("READY")
    async def start_giveaway_worker(_event):
        _start_worker(bot)


__all__ = ["_change", "_read_state", "register_giveaway_commands"]

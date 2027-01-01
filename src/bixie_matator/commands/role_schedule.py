"""Persistent, one-time role scheduling for Matator servers.

Only non-privileged roles can be scheduled. The worker revalidates the member
and role immediately before applying a change and retries transient API errors
a bounded number of times.
"""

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

from matador import ApiError, Bot

from .roles import _authorise, extract_option_id

log = logging.getLogger("bixie_matator.role_schedule")

_MAX_DELAY_MINUTES = 10_080
_RETRY_SECONDS = 120
_MAX_ATTEMPTS = 3
_WORKER_INTERVAL_SECONDS = 15
_PRIVILEGED_ROLE_BITS = (1 << 0) | (1 << 1) | (1 << 2)
_STATE_LOCK = threading.RLock()


def _state_path() -> Path:
    home = Path(os.environ.get("MATATOR_HOME", ".")).expanduser()
    return home / ".state" / "role-schedules.json"


def _read_state_unlocked() -> dict[str, Any]:
    path = _state_path()
    if not path.exists():
        return {"version": 1, "schedules": []}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        log.exception("Could not read scheduled role changes.")
        raise RuntimeError("The saved role schedules could not be read.") from error
    if not isinstance(state, dict) or state.get("version") != 1:
        raise RuntimeError("The saved role schedule file has an unsupported format.")
    if not isinstance(state.get("schedules"), list):
        raise RuntimeError("The saved role schedule list is invalid.")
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


def _change_state(change):
    with _STATE_LOCK:
        state = _read_state_unlocked()
        result = change(state)
        _write_state_unlocked(state)
        return result


def _server(bot: Any, server_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "server", None)
    result = getter(server_id) if callable(getter) else None
    if isinstance(result, Mapping):
        return result
    servers = getattr(cache, "servers", None)
    result = servers.get(server_id) if isinstance(servers, Mapping) else None
    return result if isinstance(result, Mapping) else None


def _member(bot: Any, server_id: str, user_id: str) -> Mapping[str, Any] | None:
    cache = getattr(bot, "cache", None)
    getter = getattr(cache, "member", None)
    result = getter(server_id, user_id) if callable(getter) else None
    return result if isinstance(result, Mapping) else None


def _safe_role(bot: Any, server_id: str, role_id: str) -> Mapping[str, Any] | None:
    server = _server(bot, server_id)
    roles = server.get("roles", []) if isinstance(server, Mapping) else []
    if not isinstance(roles, list):
        return None
    for role in roles:
        if not isinstance(role, Mapping) or str(role.get("id") or "") != role_id:
            continue
        if role_id == server_id or str(role.get("name") or "").casefold() == "@everyone":
            return None
        try:
            permissions = int(role.get("permissions") or 0)
        except (TypeError, ValueError):
            return None
        if permissions & _PRIVILEGED_ROLE_BITS:
            return None
        return role
    return None


def _clean_label(value: Any) -> str:
    return str(value or "").replace("\n", " ").replace("\r", " ").strip()[:80]


def _add_schedule(
    server_id: str,
    user_id: str,
    role_id: str,
    action: str,
    due_at: float,
    requested_by: str,
) -> dict[str, Any]:
    schedule = {
        "id": secrets.token_urlsafe(6),
        "server_id": server_id,
        "user_id": user_id,
        "role_id": role_id,
        "action": action,
        "due_at": float(due_at),
        "requested_by": requested_by,
        "status": "pending",
        "attempts": 0,
    }

    def change(state):
        schedules = state["schedules"]
        schedules.append(schedule)
        state["schedules"] = schedules[-500:]
        return dict(schedule)

    return _change_state(change)


async def _run_due_once(bot: Any, *, now: float | None = None) -> dict[str, int]:
    current = time.time() if now is None else float(now)
    state = _read_state()
    due = [
        dict(item)
        for item in state["schedules"]
        if isinstance(item, Mapping)
        and item.get("status") == "pending"
        and float(item.get("due_at") or 0) <= current
    ]
    result = {"applied": 0, "failed": 0, "retry": 0}

    for item in due:
        server_id = str(item.get("server_id") or "")
        user_id = str(item.get("user_id") or "")
        role_id = str(item.get("role_id") or "")
        action = str(item.get("action") or "")
        schedule_id = str(item.get("id") or "")
        if not all((server_id, user_id, role_id, schedule_id)) or action not in {"add", "remove"}:
            outcome = "failed"
            reason = "The saved schedule is incomplete or invalid."
        elif not _member(bot, server_id, user_id):
            outcome = "failed"
            reason = "The member is no longer available in the server cache."
        elif not _safe_role(bot, server_id, role_id):
            outcome = "failed"
            reason = "The role is missing or has privileged permissions."
        else:
            try:
                if action == "add":
                    await bot.members.add_role(server_id, user_id, role_id)
                else:
                    await bot.members.remove_role(server_id, user_id, role_id)
                outcome = "applied"
                reason = ""
            except ApiError as error:
                log.warning(
                    "Matator rejected scheduled role change %s (HTTP %s).",
                    schedule_id,
                    error.status,
                )
                outcome = "retry"
                reason = f"Matator API returned HTTP {error.status}."
            except Exception:
                log.exception("Scheduled role change %s failed.", schedule_id)
                outcome = "retry"
                reason = "The Matator role operation failed."

        def update(state):
            record = next(
                (entry for entry in state["schedules"]
                 if isinstance(entry, dict) and str(entry.get("id")) == schedule_id),
                None,
            )
            if not record or record.get("status") != "pending":
                return
            if outcome == "applied":
                record["status"] = "applied"
                record["completed_at"] = current
                record.pop("last_error", None)
            elif outcome == "retry":
                record["attempts"] = int(record.get("attempts") or 0) + 1
                record["last_error"] = reason
                if record["attempts"] >= _MAX_ATTEMPTS:
                    record["status"] = "failed"
                else:
                    record["due_at"] = current + _RETRY_SECONDS
            else:
                record["status"] = "failed"
                record["last_error"] = reason

        _change_state(update)
        reported_outcome = outcome
        if outcome == "retry" and int(item.get("attempts") or 0) + 1 >= _MAX_ATTEMPTS:
            reported_outcome = "failed"
        result[reported_outcome] += 1

    return result


async def _worker(bot: Any) -> None:
    while True:
        try:
            await _run_due_once(bot)
        except Exception:
            log.exception("Scheduled role worker could not process due items.")
        await asyncio.sleep(_WORKER_INTERVAL_SECONDS)


def _start_worker(bot: Any) -> None:
    existing = getattr(bot, "_bixie_role_schedule_worker", None)
    if existing is not None and not existing.done():
        return
    task = asyncio.create_task(_worker(bot), name="bixie-matator-role-schedule")
    setattr(bot, "_bixie_role_schedule_worker", task)


def _schedule_list(server_id: str) -> list[dict[str, Any]]:
    return [
        dict(item)
        for item in _read_state()["schedules"]
        if isinstance(item, Mapping)
        and str(item.get("server_id")) == server_id
        and item.get("status") in {"pending", "failed"}
    ]


def register_role_schedule_commands(bot: Bot) -> None:
    """Register safe, one-time scheduled role additions and removals."""

    @bot.command(
        "role-schedule",
        "Programa la asignación o retirada segura de un rol en este servidor Matator",
        options=[
            {"name": "action", "about": "add, remove, list o cancel", "kind": "text", "required": True, "choices": ["add", "remove", "list", "cancel"]},
            {"name": "member", "about": "Miembro al que se aplicará el cambio programado", "kind": "person"},
            {"name": "role", "about": "Rol sin permisos privilegiados que quieres asignar o retirar", "kind": "role"},
            {"name": "minutes", "about": "Tiempo de espera antes del cambio (1–10.080 minutos)", "kind": "number"},
            {"name": "schedule_id", "about": "ID de la programación que quieres cancelar", "kind": "text"},
        ],
    )
    async def role_schedule(interaction, action, member=None, role=None, minutes=None, schedule_id=None):
        server_id = await _authorise(interaction)
        if not server_id:
            return
        action_raw = str(action or "").strip().casefold()
        action_value = {"agregar": "add", "retirar": "remove", "listar": "list", "cancelar": "cancel"}.get(action_raw, action_raw)
        if action_value == "list":
            pending = _schedule_list(server_id)
            if not pending:
                await interaction.reply("No hay cambios de roles pendientes ni fallidos en este servidor.", private=True)
                return
            lines = []
            for item in pending[:10]:
                role_info = _safe_role(bot, server_id, str(item.get("role_id") or ""))
                role_name = _clean_label(role_info.get("name")) if role_info else "Rol no disponible"
                due = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(float(item.get("due_at") or 0)))
                lines.append(
                    f"{item.get('id')} · { {'add': 'asignar', 'remove': 'retirar'}.get(str(item.get('action')), str(item.get('action'))) } {role_name} · "
                    f"miembro {item.get('user_id')} · {due} · { {'pending': 'pendiente', 'failed': 'fallido', 'completed': 'completado'}.get(str(item.get('status')), str(item.get('status'))) }"
                )
            await interaction.reply("**Cambios de roles programados**\n" + "\n".join(lines), private=True)
            return

        if action_value == "cancel":
            target_id = str(schedule_id or "").strip()
            if not target_id:
                await interaction.reply("Indica el ID de la programación para cancelar un cambio de rol pendiente.", private=True)
                return
            cancelled = False
            def cancel(state):
                nonlocal cancelled
                for item in state["schedules"]:
                    if (
                        isinstance(item, dict)
                        and str(item.get("id")) == target_id
                        and str(item.get("server_id")) == server_id
                        and item.get("status") == "pending"
                    ):
                        item["status"] = "cancelled"
                        cancelled = True
                        break
            try:
                _change_state(cancel)
            except Exception:
                log.exception("Could not cancel a scheduled role change.")
                await interaction.reply("No se pudo actualizar la programación.", private=True)
                return
            await interaction.reply(
                "Se canceló el cambio de rol." if cancelled else
                "No existe ningún cambio pendiente con ese ID en este servidor.",
                private=True,
            )
            return

        if action_value not in {"add", "remove"}:
            await interaction.reply("Selecciona agregar, retirar, listar o cancelar.", private=True)
            return
        user_id = extract_option_id(member)
        role_id = extract_option_id(role)
        try:
            delay = int(minutes)
            if isinstance(minutes, bool) or float(minutes) != delay:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            delay = 0
        if not user_id or not role_id or not 1 <= delay <= _MAX_DELAY_MINUTES:
            await interaction.reply(
                "Para agregar o retirar, selecciona un miembro y un rol, e indica entre 1 y 10.080 minutos.",
                private=True,
            )
            return
        if not _member(bot, server_id, user_id):
            await interaction.reply(
                "No puedo verificar a ese miembro en la caché de Matator de este servidor.",
                private=True,
            )
            return
        role_record = _safe_role(bot, server_id, role_id)
        if not role_record:
            await interaction.reply(
                "Ese rol no existe o tiene permisos privilegiados. Solo se pueden programar roles existentes sin permisos privilegiados.",
                private=True,
            )
            return
        actor = getattr(interaction, "user", None)
        requested_by = str(actor.get("id") or "") if isinstance(actor, Mapping) else ""
        await interaction.wait(content="Guardando el cambio de rol programado…", private=True)
        try:
            record = _add_schedule(
                server_id,
                user_id,
                role_id,
                action_value,
                time.time() + delay * 60,
                requested_by,
            )
        except Exception:
            log.exception("Could not save a scheduled role change.")
            await interaction.edit("No se pudo guardar el cambio de rol programado.")
            return
        await interaction.edit(
            f"Se programó la acción { {'add': 'asignar', 'remove': 'retirar'}.get(action_value, action_value) } del rol {_clean_label(role_record.get('name'))} "
            f"para el miembro {user_id} dentro de {delay} minutos. ID de la programación: {record['id']}."
        )

    @bot.on("READY")
    async def start_role_schedule_worker(_data):
        _start_worker(bot)


__all__ = [
    "_add_schedule",
    "_read_state",
    "_run_due_once",
    "_safe_role",
    "register_role_schedule_commands",
]

"""Server-scoped virtual currency, rewards, shop, inventory and transaction history."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from matador import Bot
from .roles import extract_option_id, extract_permission_mask

ADMIN = 1 << 0
MANAGE_SERVER = 1 << 1
MAX_BALANCE = 2_000_000_000
MAX_REWARD = 100_000
MAX_ITEMS = 50
DAILY_COOLDOWN = 24 * 60 * 60
_LOCK = threading.RLock()


class EconomyError(ValueError):
    pass


def _path() -> Path:
    return Path(os.environ.get("MATATOR_HOME", ".")).expanduser() / ".state" / "economy.json"


def _defaults() -> dict[str, Any]:
    return {
        "enabled": False, "currency_name": "Bixcoins", "work_reward": 25,
        "work_cooldown_seconds": 3600, "daily_reward": 100, "shop": [],
        "accounts": {}, "ledger": [],
    }


def _read_unlocked() -> dict[str, Any]:
    path = _path()
    if not path.exists():
        return {"version": 1, "servers": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError("No se pudieron leer los datos de Economía.") from error
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("servers"), dict):
        raise RuntimeError("Los datos de Economía tienen un formato no compatible.")
    return data


def _write_unlocked(data: Mapping[str, Any]) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, path)


def _normalise(config: dict[str, Any]) -> dict[str, Any]:
    for key, value in _defaults().items():
        config.setdefault(key, value)
    if not isinstance(config.get("shop"), list):
        config["shop"] = []
    if not isinstance(config.get("accounts"), dict):
        config["accounts"] = {}
    if not isinstance(config.get("ledger"), list):
        config["ledger"] = []
    return config


def _read_state() -> dict[str, Any]:
    with _LOCK:
        return _read_unlocked()


def _change(server_id: str, callback):
    with _LOCK:
        data = _read_unlocked()
        config = data["servers"].setdefault(server_id, _defaults())
        if not isinstance(config, dict):
            raise RuntimeError("La configuración de Economía no es válida.")
        _normalise(config)
        result = callback(config)
        _write_unlocked(data)
        return result


def _server_id(ctx: Any) -> str:
    direct = getattr(ctx, "server_id", None)
    if direct:
        return str(direct)
    data = getattr(ctx, "data", None)
    return str(data.get("server_id") or "") if isinstance(data, Mapping) else ""


def _user_id(ctx: Any) -> str:
    user = getattr(ctx, "user", None)
    if isinstance(user, Mapping) and user.get("id"):
        return str(user["id"])
    data = getattr(ctx, "data", None)
    nested = data.get("user") if isinstance(data, Mapping) else None
    return str(nested.get("id") or "") if isinstance(nested, Mapping) else ""


def _is_admin(ctx: Any, server_id: str) -> bool:
    if _server_id(ctx) != server_id:
        return False
    data = getattr(ctx, "data", None)
    mask = extract_permission_mask(data if isinstance(data, Mapping) else {})
    return bool(mask is not None and mask & (ADMIN | MANAGE_SERVER))


def _config(server_id: str) -> dict[str, Any]:
    value = _read_state()["servers"].get(server_id)
    return _normalise(dict(value)) if isinstance(value, Mapping) else _defaults()


def _account(config: dict[str, Any], user_id: str) -> dict[str, Any]:
    account = config["accounts"].setdefault(user_id, {
        "balance": 0, "inventory": {}, "last_work": 0, "last_daily": 0,
    })
    if not isinstance(account, dict):
        raise RuntimeError("La cuenta de Economía no es válida.")
    account.setdefault("balance", 0)
    account.setdefault("inventory", {})
    account.setdefault("last_work", 0)
    account.setdefault("last_daily", 0)
    if not isinstance(account["inventory"], dict):
        account["inventory"] = {}
    return account


def _record(config: dict[str, Any], user_id: str, kind: str, amount: int, description: str) -> None:
    config["ledger"].append({
        "member_id": user_id, "kind": kind, "amount": amount,
        "description": description[:120], "at": int(time.time()),
    })
    del config["ledger"][:-250]


def _money(config: Mapping[str, Any], amount: int) -> str:
    return f"{amount:,} {config.get('currency_name') or 'Bixcoins'}"


def _find_item(config: Mapping[str, Any], selector: str) -> Mapping[str, Any] | None:
    value = selector.strip().casefold()
    return next((
        entry for entry in config.get("shop", [])
        if isinstance(entry, Mapping)
        and value in {str(entry.get("id") or "").casefold(), str(entry.get("name") or "").casefold()}
    ), None)


async def _command(ctx: Any, action: str, item: str = "", member: Any = None, amount: Any = None) -> None:
    server_id, user_id = _server_id(ctx), _user_id(ctx)
    if not server_id or not user_id:
        await ctx.reply("Este comando solo funciona dentro de un servidor Matator.", private=True)
        return
    action_raw = str(action or "").strip().casefold()
    action = {"balance": "saldo", "work": "trabajar", "daily": "diario", "inventory": "inventario", "shop": "tienda", "buy": "comprar", "history": "historial", "grant": "conceder"}.get(action_raw, action_raw)
    config = _config(server_id)

    if action == "conceder":
        if not _is_admin(ctx, server_id):
            await ctx.reply("Solo Administrador o Gestionar servidor puede conceder moneda virtual.", private=True)
            return
        target = extract_option_id(member)
        try:
            if isinstance(amount, bool):
                raise ValueError("boolean is not an amount")
            grant = int(amount)
            integral = not isinstance(amount, float) or amount.is_integer()
        except (TypeError, ValueError):
            grant, integral = 0, False
        if not target or not integral or not 1 <= grant <= MAX_REWARD:
            await ctx.reply(f"Selecciona un miembro y una cantidad entera entre 1 y {MAX_REWARD}.", private=True)
            return
        if not config["enabled"]:
            await ctx.reply("Activa Economía desde el dashboard antes de conceder moneda.", private=True)
            return
        def give(cfg):
            account = _account(cfg, target)
            account["balance"] = min(MAX_BALANCE, int(account["balance"]) + grant)
            _record(cfg, target, "concesión", grant, f"Concedido por {user_id}")
            return account["balance"]
        balance = _change(server_id, give)
        await ctx.reply(f"Se concedieron {_money(config, grant)}. Nuevo saldo: {_money(config, balance)}.", private=True)
        return

    if not config["enabled"]:
        await ctx.reply("Economía está pausada en este servidor. Un administrador puede activarla desde /dashboard.", private=True)
        return

    if action == "saldo":
        balance = int(_account(config, user_id)["balance"])
        await ctx.reply(f"Tu saldo: **{_money(config, balance)}**.", private=True)
        return

    if action == "inventario":
        account = _account(config, user_id)
        products = {str(entry.get("id")): entry for entry in config["shop"] if isinstance(entry, Mapping)}
        lines = [
            f"• {products.get(str(key), {}).get('name', key)}: {int(count)}"
            for key, count in account["inventory"].items() if int(count or 0) > 0
        ]
        await ctx.reply("**Tu inventario**\\n" + ("\\n".join(lines) if lines else "Todavía está vacío."), private=True)
        return

    if action == "tienda":
        products = [entry for entry in config["shop"] if isinstance(entry, Mapping)]
        lines = [
            f"• {entry.get('name')} · {_money(config, int(entry.get('price') or 0))} · ID {entry.get('id')}"
            + (f"\\n  {entry.get('description')}" if entry.get("description") else "")
            for entry in products[:25]
        ]
        await ctx.reply(
            "**Tienda del servidor**\\n" + ("\\n".join(lines) if lines else "La tienda todavía no tiene artículos.")
            + "\\n\\nCompra con /economy action:comprar item:ID.",
            private=True,
        )
        return

    if action == "historial":
        history = [
            entry for entry in config["ledger"]
            if isinstance(entry, Mapping) and str(entry.get("member_id")) == user_id
        ][-10:]
        lines = [
            f"• {entry.get('kind')}: {int(entry.get('amount') or 0):+,} · {entry.get('description') or ''}"
            for entry in reversed(history)
        ]
        await ctx.reply("**Tus últimos movimientos**\\n" + ("\\n".join(lines) if lines else "Todavía no hay movimientos."), private=True)
        return

    if action in {"trabajar", "diario"}:
        now = int(time.time())
        def earn(cfg):
            account = _account(cfg, user_id)
            if action == "trabajar":
                cooldown = max(300, int(cfg.get("work_cooldown_seconds") or 3600))
                remaining = cooldown - (now - int(account.get("last_work") or 0))
                reward = int(cfg.get("work_reward") or 25)
                if remaining > 0:
                    return {"ok": False, "remaining": remaining}
                account["last_work"] = now
            else:
                remaining = DAILY_COOLDOWN - (now - int(account.get("last_daily") or 0))
                reward = int(cfg.get("daily_reward") or 100)
                if remaining > 0:
                    return {"ok": False, "remaining": remaining}
                account["last_daily"] = now
            account["balance"] = min(MAX_BALANCE, int(account["balance"]) + reward)
            _record(cfg, user_id, action, reward, "Recompensa por actividad")
            return {"ok": True, "reward": reward, "balance": account["balance"]}
        outcome = _change(server_id, earn)
        if not outcome["ok"]:
            minutes = max(1, (int(outcome["remaining"]) + 59) // 60)
            await ctx.reply(f"Ya recibiste esta recompensa. Vuelve a intentarlo en aproximadamente {minutes} min.", private=True)
        else:
            await ctx.reply(
                f"Recibiste **{_money(config, outcome['reward'])}**. Nuevo saldo: **{_money(config, outcome['balance'])}**.",
                private=True,
            )
        return

    if action == "comprar":
        product = _find_item(config, str(item or ""))
        if not product:
            await ctx.reply("No encontré ese artículo. Consulta /economy action:tienda para ver los IDs.", private=True)
            return
        product_id, price = str(product.get("id") or ""), int(product.get("price") or 0)
        def purchase(cfg):
            account = _account(cfg, user_id)
            if int(account["balance"]) < price:
                return {"ok": False}
            account["balance"] -= price
            account["inventory"][product_id] = int(account["inventory"].get(product_id) or 0) + 1
            _record(cfg, user_id, "compra", -price, str(product.get("name") or product_id))
            return {"ok": True, "balance": account["balance"]}
        outcome = _change(server_id, purchase)
        if not outcome["ok"]:
            await ctx.reply("No tienes saldo suficiente para comprar ese artículo.", private=True)
        else:
            await ctx.reply(f"Compraste **{product.get('name')}**. Saldo restante: **{_money(config, outcome['balance'])}**.", private=True)
        return

    await ctx.reply("Acciones: saldo, trabajar, diario, inventario, tienda, comprar, historial y conceder.", private=True)


def _dashboard_helpers():
    from .dashboard import _channel_permission_navigation, _session_for
    return _channel_permission_navigation, _session_for


async def _show_panel(ctx: Any, token: str, notice: str | None = None, deferred: bool = False) -> None:
    channel_nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if not _is_admin(ctx, server_id):
        await ctx.reply("La administración de Economía requiere Administrador o Gestionar servidor. Usa /economy para tus acciones personales.", private=True)
        return
    config = _config(server_id)
    items = [entry for entry in config["shop"] if isinstance(entry, Mapping)]
    body = [
        f"Estado: {'Activada' if config['enabled'] else 'Pausada'}",
        f"Moneda: {config.get('currency_name') or 'Bixcoins'}",
        f"Recompensa por trabajo: {int(config['work_reward'])} cada {max(5, int(config['work_cooldown_seconds']) // 60)} min",
        f"Recompensa diaria: {int(config['daily_reward'])}",
        f"Artículos en tienda: {len(items)} de {MAX_ITEMS}",
        f"Cuentas registradas: {len(config['accounts'])}",
        "",
        "Saldos, recompensas, compras e inventarios usan moneda virtual propia de este servidor.",
        "No hay apuestas ni premios pagados. Misiones avanzadas y colecciones quedan para otra fase.",
    ]
    for entry in items[:8]:
        body.append(f"• {entry.get('name')} · {int(entry.get('price') or 0)} · ID {entry.get('id')}")
    menus = [{
        "id": f"bixie_dashboard_economy_action:{token}",
        "hint": "Configura Economía",
        "choices": [
            {"value": "enable", "label": "Activar Economía"},
            {"value": "disable", "label": "Pausar Economía"},
            {"value": "configure", "label": "Configurar recompensas"},
            {"value": "add_item", "label": "Añadir artículo a la tienda"},
            {"value": "remove_item", "label": "Retirar artículo de la tienda"},
            {"value": "refresh", "label": "Actualizar panel"},
        ],
    }, channel_nav(token)]
    if session.get("economy_remove_items"):
        menus.insert(0, {
            "id": f"bixie_dashboard_economy_remove:{token}",
            "hint": "Selecciona el artículo que deseas retirar",
            "choices": [
                {"value": str(entry.get("id")), "label": f"{entry.get('name')} · {int(entry.get('price') or 0)}"[:100]}
                for entry in items[:25]
            ] or [{"value": "none", "label": "La tienda está vacía"}],
        })
    if notice:
        body.insert(0, notice)
    cards = [{"title": "Economía · Administración", "text": "\\n".join(body), "color": "#7653c9"}]
    if deferred:
        await ctx.edit(cards=cards, menus=menus, buttons=[])
    else:
        await ctx.update(cards=cards, menus=menus, buttons=[])


async def open_economy_dashboard(ctx: Any, bot: Any, token: str) -> None:
    await _show_panel(ctx, token)


async def _dashboard_action(ctx: Any, token: str, action: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if not _is_admin(ctx, server_id):
        await ctx.reply("No tienes permiso para administrar Economía.", private=True)
        return
    if action == "refresh":
        await _show_panel(ctx, token)
    elif action == "enable":
        _change(server_id, lambda cfg: cfg.update({"enabled": True}))
        await _show_panel(ctx, token, "Economía quedó activada.")
    elif action == "disable":
        _change(server_id, lambda cfg: cfg.update({"enabled": False}))
        await _show_panel(ctx, token, "Economía quedó pausada; se conservaron los saldos y los inventarios.")
    elif action == "configure":
        await ctx.show_form(f"bixie_dashboard_economy_config:{token}", "Configurar recompensas", [
            {"id": "work_reward", "label": "Recompensa por trabajo (1 a 100000)"},
            {"id": "cooldown_minutes", "label": "Enfriamiento en minutos (5 a 1440)"},
            {"id": "daily_reward", "label": "Recompensa diaria (1 a 100000)"},
        ])
    elif action == "add_item":
        await ctx.show_form(f"bixie_dashboard_economy_add:{token}", "Añadir artículo", [
            {"id": "name", "label": "Nombre (hasta 40 caracteres)"},
            {"id": "description", "label": "Descripción breve (hasta 120 caracteres)"},
            {"id": "price", "label": "Precio en moneda virtual"},
        ])
    elif action == "remove_item":
        session["economy_remove_items"] = True
        await _show_panel(ctx, token)
    else:
        await ctx.reply("Selecciona una acción válida de Economía.", private=True)


async def _config_submit(ctx: Any) -> None:
    token = str(getattr(ctx, "argument", "") or "")
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if not _is_admin(ctx, server_id):
        await ctx.reply("No tienes permiso para cambiar las recompensas.", private=True)
        return
    options = getattr(ctx, "options", None)
    options = options if isinstance(options, Mapping) else {}
    try:
        work = int(options.get("work_reward"))
        cooldown = int(options.get("cooldown_minutes"))
        daily = int(options.get("daily_reward"))
    except (TypeError, ValueError):
        await ctx.reply("Las cantidades deben ser números enteros.", private=True)
        return
    if not (1 <= work <= MAX_REWARD and 5 <= cooldown <= 1440 and 1 <= daily <= MAX_REWARD):
        await ctx.reply("Uno o más valores están fuera de los límites indicados.", private=True)
        return
    _change(server_id, lambda cfg: cfg.update({
        "work_reward": work, "work_cooldown_seconds": cooldown * 60, "daily_reward": daily,
    }))
    await _show_panel(ctx, token, "Se guardaron las recompensas.", deferred=True)


async def _add_item_submit(ctx: Any) -> None:
    token = str(getattr(ctx, "argument", "") or "")
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este formulario venció o pertenece a otra persona o servidor.", private=True)
        return
    server_id = str(session["server_id"])
    if not _is_admin(ctx, server_id):
        await ctx.reply("No tienes permiso para administrar la tienda.", private=True)
        return
    options = getattr(ctx, "options", None)
    options = options if isinstance(options, Mapping) else {}
    name = str(options.get("name") or "").strip()
    description = str(options.get("description") or "").strip()
    try:
        price = int(options.get("price"))
    except (TypeError, ValueError):
        price = 0
    if not name or len(name) > 40 or len(description) > 120 or not 1 <= price <= MAX_REWARD:
        await ctx.reply(f"Nombre (1-40), descripción (0-120) y precio (1-{MAX_REWARD}) son obligatorios.", private=True)
        return
    def add(cfg):
        if len(cfg["shop"]) >= MAX_ITEMS:
            return "limit"
        if any(isinstance(entry, Mapping) and str(entry.get("name") or "").casefold() == name.casefold() for entry in cfg["shop"]):
            return "exists"
        cfg["shop"].append({"id": secrets.token_hex(3), "name": name, "description": description, "price": price})
        return "added"
    outcome = _change(server_id, add)
    notice = {"added": f"Se añadió {name} a la tienda.", "exists": "Ya existe un artículo con ese nombre.", "limit": f"La tienda admite un máximo de {MAX_ITEMS} artículos."}[outcome]
    await _show_panel(ctx, token, notice, deferred=True)


async def _remove_item(ctx: Any, token: str) -> None:
    _nav, session_for = _dashboard_helpers()
    session = session_for(ctx, token)
    if not session:
        await ctx.reply("Este panel venció.", private=True)
        return
    server_id = str(session["server_id"])
    item_id = str((getattr(ctx, "values", []) or [""])[0])
    if not _is_admin(ctx, server_id) or not session.get("economy_remove_items") or not item_id or item_id == "none":
        await ctx.reply("No puedes retirar ese artículo.", private=True)
        return
    def remove(cfg):
        before = len(cfg["shop"])
        cfg["shop"] = [entry for entry in cfg["shop"] if not (isinstance(entry, Mapping) and str(entry.get("id")) == item_id)]
        return before != len(cfg["shop"])
    removed = _change(server_id, remove)
    session.pop("economy_remove_items", None)
    notice = "Artículo retirado. Las unidades que ya están en inventarios se conservaron." if removed else "Ese artículo ya no existe."
    await _show_panel(ctx, token, notice)


def register_economy_dashboard_handlers(bot: Any) -> None:
    @bot.menu("bixie_dashboard_economy_action")
    async def action(ctx):
        await _dashboard_action(ctx, str(getattr(ctx, "argument", "") or ""), str((getattr(ctx, "values", []) or [""])[0]))
    @bot.form("bixie_dashboard_economy_config")
    async def config_form(ctx):
        await _config_submit(ctx)
    @bot.form("bixie_dashboard_economy_add")
    async def add_form(ctx):
        await _add_item_submit(ctx)
    @bot.menu("bixie_dashboard_economy_remove")
    async def remove(ctx):
        await _remove_item(ctx, str(getattr(ctx, "argument", "") or ""))


def register_economy_commands(bot: Bot) -> None:
    @bot.command(
        "economy",
        "Consulta saldo, trabaja, reclama recompensas, compra o administra moneda virtual",
        options=[
            {"name": "action", "about": "Saldo, trabajar, diario, inventario, tienda, comprar, historial o conceder", "kind": "text", "required": True,
             "choices": ["balance", "work", "daily", "inventory", "shop", "buy", "history", "grant"]},
            {"name": "item", "about": "ID o nombre del artículo", "kind": "text"},
            {"name": "member", "about": "Miembro que recibirá la concesión", "kind": "person"},
            {"name": "amount", "about": "Cantidad positiva de moneda virtual", "kind": "number"},
        ],
    )
    async def economy(ctx, action, item=None, member=None, amount=None):
        await _command(ctx, action, item or "", member, amount)

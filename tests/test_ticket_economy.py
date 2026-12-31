import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import tickets, economy


class FakeInteraction:
    def __init__(self, user_id="member-1", server_id="server-1", channel_id="general", permissions=None, roles=None):
        self.user = {"id": user_id, "username": "Test Member"}
        self.server_id = server_id
        self.channel_id = channel_id
        self.data = {"server_id": server_id, "user": self.user, "member": {"roles": list(roles or [])}}
        if permissions is not None:
            self.data["permissions"] = str(permissions)
        self.replies = []
        self.waits = []
        self.edits = []
        self.updates = []
        self.forms = []
        self.values = []
        self.options = {}
        self.message = None
        self.argument = ""

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))

    async def show_form(self, form_id, title, fields):
        self.forms.append((form_id, title, fields))


class FakeChannels:
    def __init__(self):
        self.created = []
        self.overwrites = []
        self.deleted = []
        self.fail_overwrite_at = None

    async def create(self, server_id, *, name, kind):
        self.created.append((server_id, name, kind))
        return {"id": "ticket-channel-1", "name": name, "kind": kind}

    async def set_overwrite(self, channel_id, target, **fields):
        self.overwrites.append((channel_id, target, fields))
        if self.fail_overwrite_at == len(self.overwrites):
            raise RuntimeError("permission update failed")

    async def delete(self, channel_id):
        self.deleted.append(channel_id)


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.edited = []
        self.deleted = []

    async def send(self, channel_id, content=None, **fields):
        self.sent.append((channel_id, content, fields))
        return {"id": f"message-{len(self.sent)}"}

    async def edit(self, channel_id, message_id, content=None, **fields):
        self.edited.append((channel_id, message_id, content, fields))
        return {"id": message_id}

    async def delete(self, channel_id, message_id):
        self.deleted.append((channel_id, message_id))


class TicketCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env.start()
        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        self.channels = FakeChannels()
        self.messages = FakeMessages()
        self.bot.channels = self.channels
        self.bot.messages = self.messages
        self.bot.cache = type("Cache", (), {
            "servers": {
                "server-1": {
                    "roles": [{"id": "server-1", "name": "@everyone"}, {"id": "support-role", "name": "Soporte"}],
                    "channels": [{"id": "support-panel", "name": "tickets", "kind": "text"}],
                }
            }
        })()
        tickets.register_ticket_commands(self.bot)
        tickets.register_ticket_dashboard_handlers(self.bot)
        tickets._change("server-1", lambda cfg: cfg.update({"enabled": True, "staff_roles": ["support-role"]}))

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_open_creates_a_private_channel_before_saving_ticket(self):
        ctx = FakeInteraction()
        handler = self.bot._handlers[("command", "ticket")]
        asyncio.run(handler(ctx, "abrir", "Necesito ayuda"))

        self.assertTrue(ctx.waits)
        self.assertIn("Ticket creado", ctx.edits[-1][0])
        self.assertEqual(self.channels.created[0][2], "text")
        everyone = self.channels.overwrites[0]
        self.assertEqual(everyone[1], "server-1")
        self.assertTrue(int(everyone[2]["deny"]) & (1 << 10))
        self.assertEqual(self.channels.overwrites[1][1], "support-role")
        self.assertEqual(self.channels.overwrites[2][1], "member-1")
        saved = tickets._config("server-1")
        record = saved["tickets"]["ticket-channel-1"]
        self.assertEqual(record["status"], "open")
        self.assertEqual(saved["open_by_member"]["member-1"], "ticket-channel-1")
        self.assertTrue(self.messages.sent)
        self.assertEqual(self.messages.sent[0][2]["buttons"][0]["id"], "bixie_ticket_close:ticket-channel-1")
        self.assertEqual(record["ticket_type"], "otro")

    def test_public_ticket_panel_publishes_a_select_menu_and_persists_message_id(self):
        tickets._change("server-1", lambda cfg: cfg.update({"panel_channel_id": "support-panel", "enabled": True}))
        channel_id, message_id = asyncio.run(tickets._publish_public_ticket_panel(self.bot, "server-1"))
        self.assertEqual(channel_id, "support-panel")
        self.assertEqual(message_id, "message-1")
        panel_payload = self.messages.sent[0][2]
        self.assertIn("bixie_ticket_public_type", panel_payload["menus"][0]["id"])
        self.assertIn("reportes", {item["value"] for item in panel_payload["menus"][0]["choices"]})
        self.assertEqual(tickets._config("server-1")["panel_message_id"], "message-1")

    def test_public_panel_selection_opens_a_form_and_submits_a_private_ticket(self):
        tickets._change("server-1", lambda cfg: cfg.update({
            "panel_channel_id": "support-panel", "panel_message_id": "panel-42", "enabled": True,
        }))
        selection = FakeInteraction(channel_id="support-panel")
        selection.values = ["reportes"]
        selection.message = {"id": "panel-42"}
        asyncio.run(self.bot._handlers[("menu", "bixie_ticket_public_type")](selection))
        self.assertEqual(selection.forms[0][0], "bixie_ticket_public_open:reportes")

        submission = FakeInteraction()
        submission.argument = "reportes"
        submission.options = {"reason": "Quiero informar de un problema"}
        asyncio.run(self.bot._handlers[("form", "bixie_ticket_public_open")](submission))
        saved = tickets._config("server-1")["tickets"]["ticket-channel-1"]
        self.assertEqual(saved["ticket_type"], "reportes")
        self.assertIn("Ticket creado", submission.edits[-1][0])
        self.assertTrue(submission.waits)

    def test_public_ticket_close_button_allows_the_owner_to_close_the_ticket(self):
        opener = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "ticket")](opener, "abrir", "Consulta"))
        close = FakeInteraction(channel_id="ticket-channel-1")
        close.argument = "ticket-channel-1"
        asyncio.run(self.bot._handlers[("button", "bixie_ticket_close")](close))
        self.assertEqual(tickets._config("server-1")["tickets"]["ticket-channel-1"]["status"], "closed")
        self.assertIn("quedó cerrado", close.edits[-1][0])

    def test_failed_private_permission_setup_deletes_the_channel_and_saves_nothing(self):
        self.channels.fail_overwrite_at = 1
        ctx = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "ticket")](ctx, "abrir", "Privado"))

        self.assertEqual(self.channels.deleted, ["ticket-channel-1"])
        self.assertFalse(tickets._config("server-1")["tickets"])
        self.assertIn("No se pudo crear el ticket", ctx.edits[-1][0])

    def test_only_ticket_owner_or_support_can_close_and_owner_keeps_read_access(self):
        opener = FakeInteraction()
        handler = self.bot._handlers[("command", "ticket")]
        asyncio.run(handler(opener, "abrir", "Consulta"))

        intruder = FakeInteraction(user_id="member-2", channel_id="ticket-channel-1")
        asyncio.run(handler(intruder, "cerrar", ""))
        self.assertIn("Solo quien abrió", intruder.replies[-1][0])
        self.assertEqual(tickets._config("server-1")["tickets"]["ticket-channel-1"]["status"], "open")

        owner = FakeInteraction(channel_id="ticket-channel-1")
        asyncio.run(handler(owner, "cerrar", "Resuelto"))
        saved = tickets._config("server-1")
        self.assertEqual(saved["tickets"]["ticket-channel-1"]["status"], "closed")
        self.assertNotIn("member-1", saved["open_by_member"])
        close_overwrite = self.channels.overwrites[-1][2]
        self.assertTrue(int(close_overwrite["allow"]) & (1 << 16))
        self.assertTrue(int(close_overwrite["deny"]) & (1 << 11))


class EconomyCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env.start()
        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        economy.register_economy_commands(self.bot)
        economy._change("server-1", lambda cfg: cfg.update({"enabled": True}))

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_work_reward_has_a_cooldown_and_daily_reward_is_separate(self):
        handler = self.bot._handlers[("command", "economy")]
        member = FakeInteraction()
        asyncio.run(handler(member, "trabajar", "", None, None))
        first_balance = economy._config("server-1")["accounts"]["member-1"]["balance"]
        self.assertEqual(first_balance, 25)

        asyncio.run(handler(member, "trabajar", "", None, None))
        self.assertEqual(economy._config("server-1")["accounts"]["member-1"]["balance"], first_balance)
        self.assertIn("Ya recibiste", member.replies[-1][0])

        asyncio.run(handler(member, "diario", "", None, None))
        self.assertEqual(economy._config("server-1")["accounts"]["member-1"]["balance"], first_balance + 100)

    def test_shop_purchase_updates_balance_inventory_and_history_atomically(self):
        economy._change("server-1", lambda cfg: (
            cfg["accounts"].update({"member-1": {"balance": 75, "inventory": {}, "last_work": 0, "last_daily": 0}}),
            cfg["shop"].append({"id": "badge-1", "name": "Insignia", "description": "Una insignia", "price": 30}),
        ))
        handler = self.bot._handlers[("command", "economy")]
        ctx = FakeInteraction()
        asyncio.run(handler(ctx, "comprar", "badge-1", None, None))

        account = economy._config("server-1")["accounts"]["member-1"]
        self.assertEqual(account["balance"], 45)
        self.assertEqual(account["inventory"]["badge-1"], 1)
        self.assertEqual(economy._config("server-1")["ledger"][-1]["amount"], -30)

    def test_admin_grant_is_limited_and_server_accounts_are_isolated(self):
        handler = self.bot._handlers[("command", "economy")]
        admin = FakeInteraction(user_id="admin-1", permissions=(1 << 0))
        asyncio.run(handler(admin, "conceder", "", {"id": "member-2"}, 40))
        self.assertEqual(economy._config("server-1")["accounts"]["member-2"]["balance"], 40)

        other_server = FakeInteraction(user_id="member-2", server_id="server-2")
        self.assertEqual(economy._config("server-2")["accounts"], {})
        asyncio.run(handler(other_server, "saldo", "", None, None))
        self.assertIn("Economía está pausada", other_server.replies[-1][0])
        self.assertEqual(economy._config("server-1")["accounts"]["member-2"]["balance"], 40)


if __name__ == "__main__":
    unittest.main()

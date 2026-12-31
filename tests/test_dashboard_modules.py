import asyncio
import unittest

from matador import Bot
from bixie_matator.commands.dashboard import _SESSIONS, register_dashboard_commands


class FakeInteraction:
    def __init__(self, *, permissions=0, values=None, argument="", user_id="member-1", server_id="server-1"):
        self.user = {"id": user_id}
        self.server_id = server_id
        self.data = {"server_id": server_id, "permissions": str(permissions)}
        self.values = values or []
        self.argument = argument
        self.replies = []
        self.updates = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))


class DashboardModuleTests(unittest.TestCase):
    def setUp(self):
        _SESSIONS.clear()
        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        self.bot.cache = type("Cache", (), {
            "servers": {
                "server-1": {
                    "name": "Pruebas",
                    "roles": [{"id": "server-1", "name": "@everyone"}, {"id": "support", "name": "Soporte"}],
                    "channels": [{"id": "general", "name": "general", "kind": "text"}],
                }
            }
        })()
        register_dashboard_commands(self.bot)

    def test_tickets_section_opens_the_native_support_configuration(self):
        start = FakeInteraction(permissions=1 << 3)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        section = FakeInteraction(permissions=1 << 3, values=["tickets"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](section))

        self.assertEqual(section.updates[0][1]["cards"][0]["title"], "Tickets · Soporte privado")
        self.assertIn("bixie_dashboard_ticket_action", section.updates[0][1]["menus"][0]["id"])

    def test_economy_section_opens_native_reward_and_shop_controls(self):
        start = FakeInteraction(permissions=1 << 1)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        section = FakeInteraction(permissions=1 << 1, values=["economy"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](section))

        self.assertEqual(section.updates[0][1]["cards"][0]["title"], "Economía · Administración")
        self.assertIn("bixie_dashboard_economy_action", section.updates[0][1]["menus"][0]["id"])


if __name__ == "__main__":
    unittest.main()

import asyncio
import unittest

from matador import Bot, Permissions

from bixie_matator.commands.dashboard import (
    _SESSIONS,
    register_dashboard_commands,
)


class FakeInteraction:
    def __init__(self, *, user_id="member-1", server_id="server-1", values=None, argument="", permissions=None):
        self.user = {"id": user_id}
        self.server_id = server_id
        self.data = {"server_id": server_id}
        if permissions is not None:
            self.data["permissions"] = str(int(permissions))
        self.values = values or []
        self.argument = argument
        self.replies = []
        self.updates = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))


class DashboardTests(unittest.TestCase):
    def setUp(self):
        _SESSIONS.clear()
        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        register_dashboard_commands(self.bot)

    def test_registers_one_native_dashboard_command_and_menu(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(names, ["dashboard"])
        self.assertIn(("command", "dashboard"), self.bot._handlers)
        self.assertIn(("menu", "bixie_dashboard_section"), self.bot._handlers)
        for menu_name in (
            "bixie_channel_pick",
            "bixie_channel_target",
            "bixie_channel_action",
            "bixie_channel_permission",
            "bixie_channel_mode",
        ):
            self.assertIn(("menu", menu_name), self.bot._handlers)

    def test_dashboard_opens_a_private_home_panel_with_all_sections(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](interaction))

        self.assertEqual(len(interaction.replies), 1)
        _, fields = interaction.replies[0]
        self.assertTrue(fields["private"])
        self.assertEqual(fields["cards"][0]["title"], "Bixie · Panel de control")
        menu = fields["menus"][0]
        self.assertEqual(menu["id"].split(":", 1)[0], "bixie_dashboard_section")
        labels = [choice["label"] for choice in menu["choices"]]
        self.assertIn("Seguridad", labels)
        self.assertIn("Economía", labels)
        self.assertIn("Funciones personales", labels)
        self.assertIn("Canales y permisos", labels)

    def test_channel_permissions_open_inside_dashboard_not_an_extra_slash_command(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(
            values=["channel_permissions"],
            argument=token,
            permissions=Permissions.ADMINISTRATOR,
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        self.assertFalse(select.replies)
        self.assertEqual(len(select.updates), 1)
        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Canales y permisos")
        self.assertIn("Selecciona un canal o una categoría", card["text"])
        menu_ids = [item["id"].split(":", 1)[0] for item in select.updates[0][1]["menus"]]
        self.assertIn("bixie_channel_pick", menu_ids)
        self.assertIn("bixie_dashboard_section", menu_ids)

    def test_section_menu_displays_real_security_coverage(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        menu_id = start.replies[0][1]["menus"][0]["id"]
        token = menu_id.split(":", 1)[1]

        select = FakeInteraction(values=["security"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        self.assertEqual(len(select.updates), 1)
        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Seguridad")
        self.assertIn("Disponible parcialmente", card["text"])
        self.assertIn("/security-config", card["text"])
        self.assertIn("/community-setup", card["text"])
        self.assertIn("Honeypot", card["text"])

    def test_section_menu_displays_native_experience_coverage(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["experience"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Experiencia y niveles")
        self.assertIn("Disponible parcialmente", card["text"])
        self.assertIn("/rankup", card["text"])
        self.assertIn("/leaderboard", card["text"])
        self.assertIn("60 segundos", card["text"])

    def test_section_menu_lists_safe_role_scheduling(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["roles"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertIn("/role-schedule", card["text"])
        self.assertIn("privilegiados", card["text"])

    def test_section_menu_displays_native_member_profile_coverage(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["social"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Social y perfiles")
        self.assertIn("Disponible parcialmente", card["text"])
        self.assertIn("/profile", card["text"])
        self.assertIn("seguidores", card["text"])

    def test_community_dashboard_lists_opt_in_birthdays(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["community"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertIn("/birthday", card["text"])
        self.assertIn("Solo guarda mes y día", card["text"])
        self.assertIn("Sorteos", card["text"])

    def test_dashboard_session_cannot_be_used_by_another_user(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        intruder = FakeInteraction(user_id="member-2", values=["roles"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](intruder))

        self.assertEqual(len(intruder.replies), 1)
        self.assertIn("pertenece a otra persona", intruder.replies[0][0])
        self.assertFalse(intruder.updates)

    def test_dashboard_session_cannot_be_used_in_another_server(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        other_server = FakeInteraction(server_id="server-2", values=["roles"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](other_server))

        self.assertEqual(len(other_server.replies), 1)
        self.assertIn("otra persona o servidor", other_server.replies[0][0])
        self.assertFalse(other_server.updates)


if __name__ == "__main__":
    unittest.main()

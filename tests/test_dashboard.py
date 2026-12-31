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
        self.waits = []
        self.edits = []
        self.forms = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))

    async def show_form(self, form_id, title, fields):
        self.forms.append((form_id, title, fields))


class DashboardTests(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from unittest.mock import patch

        _SESSIONS.clear()
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        self.bot.cache = type("Cache", (), {"servers": {
            "server-1": {
                "id": "server-1",
                "name": "Dashboard test",
                "roles": [
                    {"id": "server-1", "name": "@everyone", "permissions": "0"},
                    {"id": "role-1", "name": "Miembro", "position": 1, "permissions": "16"},
                ],
                "channels": [
                    {"id": "channel-1", "name": "general", "kind": "text"},
                    {"id": "channel-2", "name": "anuncios", "kind": "announcement"},
                ],
            }
        }})()
        register_dashboard_commands(self.bot)

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def test_registers_one_native_dashboard_command_and_menu(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(names, ["dashboard"])
        self.assertIn(("command", "dashboard"), self.bot._handlers)
        self.assertIn(("menu", "bixie_dashboard_section"), self.bot._handlers)
        self.assertIn(("form", "bixie_dashboard_role_create"), self.bot._handlers)
        self.assertIn(("form", "bixie_dashboard_role_rename"), self.bot._handlers)
        for menu_name in (
            "bixie_channel_pick",
            "bixie_channel_target",
            "bixie_channel_action",
            "bixie_channel_permission",
            "bixie_channel_mode",
            "bixie_dashboard_roles_pick",
            "bixie_dashboard_roles_action",
            "bixie_dashboard_roles_confirm",
            "bixie_dashboard_experience_action",
            "bixie_dashboard_experience_channel",
            "bixie_dashboard_security_action",
            "bixie_dashboard_security_channel",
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

    def test_security_opens_an_interactive_panel_with_filter_and_channel_controls(self):
        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["security"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Seguridad")
        self.assertIn("Protección automática", card["text"])
        menu_ids = [item["id"].split(":", 1)[0] for item in select.updates[0][1]["menus"]]
        self.assertIn("bixie_dashboard_security_action", menu_ids)

    def test_experience_opens_an_interactive_panel_with_activation_and_channel_controls(self):
        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["experience"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Experiencia y niveles")
        self.assertIn("Estado:", card["text"])
        menu_ids = [item["id"].split(":", 1)[0] for item in select.updates[0][1]["menus"]]
        self.assertIn("bixie_dashboard_experience_action", menu_ids)

    def test_roles_opens_an_interactive_role_administration_panel(self):
        start = FakeInteraction(permissions=4)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["roles"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        card = select.updates[0][1]["cards"][0]
        self.assertEqual(card["title"], "Roles y permisos")
        self.assertIn("Miembro", card["text"])
        menu_ids = [item["id"].split(":", 1)[0] for item in select.updates[0][1]["menus"]]
        self.assertIn("bixie_dashboard_roles_pick", menu_ids)
        self.assertIn("bixie_dashboard_roles_action", menu_ids)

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

    def test_main_dashboard_opens_the_interactive_community_panel_and_can_return(self):
        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        main_token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]

        select = FakeInteraction(values=["community"], argument=main_token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](select))

        community_menu = select.updates[0][1]["menus"][0]
        self.assertEqual(community_menu["id"].split(":", 1)[0], "bixie_community_section")
        labels = [choice["label"] for choice in community_menu["choices"]]
        self.assertIn("Mensajes de bienvenida", labels)
        self.assertIn("Volver al panel general", labels)
        community_token = community_menu["id"].split(":", 1)[1]

        back = FakeInteraction(values=["back_main"], argument=community_token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_community_section")](back))
        self.assertEqual(back.updates[0][1]["cards"][0]["title"], "Bixie · Panel de control")



    def test_dashboard_can_activate_experience_from_its_menu(self):
        from bixie_matator.commands.experience import _read_state

        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["experience"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))

        activate = FakeInteraction(values=["enable"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_experience_action")](activate))

        self.assertTrue(_read_state()["servers"]["server-1"]["enabled"])
        self.assertTrue(activate.waits)
        self.assertTrue(activate.edits)

    def test_dashboard_can_choose_a_level_announcement_channel(self):
        from bixie_matator.commands.experience import _read_state

        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["experience"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        choose = FakeInteraction(values=["choose_channel"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_experience_action")](choose))
        selected = FakeInteraction(values=["channel-1"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_experience_channel")](selected))

        self.assertEqual(_read_state()["servers"]["server-1"]["announce_channel_id"], "channel-1")

    def test_dashboard_can_toggle_a_security_filter(self):
        from bixie_matator.commands.security import _server_config

        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["security"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        toggle = FakeInteraction(values=["toggle_links"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_security_action")](toggle))

        self.assertTrue(_server_config("server-1")["rules"]["links"])
        self.assertTrue(toggle.waits)
        self.assertTrue(toggle.edits)

    def test_dashboard_role_creation_opens_a_native_form_and_checks_manage_roles(self):
        start = FakeInteraction(permissions=4)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["roles"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        create = FakeInteraction(values=["create"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_roles_action")](create))

        self.assertEqual(len(create.forms), 1)
        self.assertEqual(create.forms[0][0], f"bixie_dashboard_role_create:{token}")
        self.assertEqual(create.forms[0][2][0]["id"], "name")

    def test_dashboard_role_management_rejects_users_without_manage_roles(self):
        start = FakeInteraction(permissions=0)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        denied = FakeInteraction(values=["roles"], argument=token, permissions=0)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](denied))

        self.assertEqual(len(denied.replies), 1)
        self.assertIn("Administrar roles", denied.replies[0][0])
        self.assertFalse(denied.updates)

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

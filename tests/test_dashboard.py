import asyncio
import unittest

from matador import Bot, Permissions

from bixie_matator.commands.dashboard import (
    _SESSIONS,
    register_dashboard_commands,
)


class FakeInteraction:
    def __init__(self, *, user_id="member-1", server_id="server-1", values=None, argument="", permissions=None, options=None):
        self.user = {"id": user_id}
        self.server_id = server_id
        self.data = {"server_id": server_id}
        if permissions is not None:
            self.data["permissions"] = str(int(permissions))
        self.values = values or []
        self.options = options or {}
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
        self.bot.channels = type("Channels", (), {"create": self._fake_channel_create})()
        self.bot.roles = type("Roles", (), {"create": self._fake_role_create})()
        self.bot.invites = type("Invites", (), {
            "create": self._fake_invite_create,
            "list": self._fake_invite_list,
        })()
        self.created_invites = []
        self.invite_records = [
            {"code": "test-code", "url": "https://matador.chat/invite/test-code", "uses": 1},
        ]
        self.created_channels = []
        self.created_roles = []
        self.bot.cache = type("Cache", (), {
            "servers": {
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
            },
            "member": lambda _cache, server_id, user_id: (
                {"user": {"id": user_id, "username": "Test member"}}
                if server_id == "server-1" and user_id == "member-1" else None
            ),
        })()
        register_dashboard_commands(self.bot)

    async def _fake_channel_create(self, server_id, *, name, kind):
        self.created_channels.append((server_id, name, kind))

    async def _fake_role_create(self, server_id, *, name, permissions):
        self.created_roles.append((server_id, name, permissions))

    async def _fake_invite_create(self, server_id):
        self.created_invites.append(server_id)
        return {"code": "new-code", "url": "https://matador.chat/invite/new-code"}

    async def _fake_invite_list(self, server_id):
        return {"invites": list(self.invite_records)}

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def test_tools_and_social_commands_open_their_native_panels(self):
        async def run():
            tools_interaction = FakeInteraction()
            await self.bot._handlers[("command", "tools")](tools_interaction)
            self.assertTrue(tools_interaction.updates)
            self.assertEqual(tools_interaction.updates[-1][1]["cards"][0]["title"], "Herramientas")

            social_interaction = FakeInteraction()
            await self.bot._handlers[("command", "social")](social_interaction)
            self.assertTrue(social_interaction.updates)
            self.assertEqual(social_interaction.updates[-1][1]["cards"][0]["title"], "Social y perfiles")

        asyncio.run(run())

    def test_registers_one_native_dashboard_command_and_menu(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(names, ["dashboard", "tools", "social"])
        self.assertIn(("command", "dashboard"), self.bot._handlers)
        self.assertIn(("command", "tools"), self.bot._handlers)
        self.assertIn(("command", "social"), self.bot._handlers)
        self.assertIn(("menu", "bixie_dashboard_section"), self.bot._handlers)
        self.assertIn(("form", "bixie_dashboard_role_create"), self.bot._handlers)
        self.assertIn(("form", "bixie_dashboard_role_rename"), self.bot._handlers)
        self.assertIn(("form", "bixie_dashboard_autoreact_add"), self.bot._handlers)
        for form_name in (
            "bixie_dashboard_birthday_date",
            "bixie_dashboard_birthday_timezone",
            "bixie_dashboard_schedule_member",
            "bixie_dashboard_bridge_config",
            "bixie_dashboard_tools_emoji_add",
            "bixie_dashboard_social_member",
        ):
            self.assertIn(("form", form_name), self.bot._handlers)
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
            "bixie_dashboard_autoreact_action",
            "bixie_dashboard_autoreact_channel",
            "bixie_dashboard_autoreact_remove",
            "bixie_dashboard_templates_pick",
            "bixie_dashboard_templates_action",
            "bixie_dashboard_invites_action",
            "bixie_dashboard_birthday_action",
            "bixie_dashboard_birthday_channel",
            "bixie_dashboard_schedule_action",
            "bixie_dashboard_schedule_role",
            "bixie_dashboard_schedule_cancel",
            "bixie_dashboard_bridge_action",
            "bixie_dashboard_bridge_confirm",
            "bixie_dashboard_tools_action",
            "bixie_dashboard_tools_emoji_pick",
            "bixie_dashboard_tools_emoji_confirm",
            "bixie_dashboard_tools_upload_channel",
            "bixie_dashboard_social_action",
            "bixie_dashboard_server_action",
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
        from bixie_matator.commands.community import register_community_commands

        register_community_commands(self.bot)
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



    def test_templates_panel_confirms_and_applies_channel_template(self):
        start = FakeInteraction(permissions=8)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["templates"], argument=token, permissions=8)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        pick = FakeInteraction(values=["channels:minimal"], argument=token, permissions=8)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_templates_pick")](pick))
        confirm = FakeInteraction(values=["apply"], argument=token, permissions=8)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_templates_action")](confirm))

        self.assertEqual(
            [item[1] for item in self.created_channels],
            ["chat-voz"],
        )
        self.assertIn(
            "Ya existían y se omitieron",
            confirm.edits[0][1]["cards"][0]["text"],
        )
        self.assertTrue(confirm.waits)
        self.assertTrue(confirm.edits)

    def test_templates_panel_rejects_channel_template_without_manage_channels(self):
        start = FakeInteraction(permissions=0)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["templates"], argument=token, permissions=0)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        pick = FakeInteraction(values=["channels:minimal"], argument=token, permissions=0)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_templates_pick")](pick))
        confirm = FakeInteraction(values=["apply"], argument=token, permissions=0)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_templates_action")](confirm))

        self.assertFalse(self.created_channels)
        self.assertEqual(len(confirm.replies), 1)
        self.assertIn("Gestionar canales", confirm.replies[0][0])

    def test_templates_panel_applies_only_safe_role_template(self):
        self.bot.cache.servers["server-1"]["roles"] = [
            {"id": "server-1", "name": "@everyone", "permissions": "0"},
        ]
        start = FakeInteraction(permissions=4)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["templates"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        pick = FakeInteraction(values=["roles:minimal"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_templates_pick")](pick))
        confirm = FakeInteraction(values=["apply"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_templates_action")](confirm))

        self.assertEqual(len(self.created_roles), 1)
        self.assertEqual(self.created_roles[0][1], "Miembro")
        self.assertEqual(self.created_roles[0][2], str( (1 << 10) | (1 << 11) | (1 << 16) | (1 << 19) ))

    def test_invites_panel_lists_real_matator_invites_and_creates_on_request(self):
        from bixie_matator.commands.invites import CREATE_INVITES_PERMISSION

        permissions = CREATE_INVITES_PERMISSION
        start = FakeInteraction(permissions=permissions)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["invites"], argument=token, permissions=permissions)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        self.assertIn("https://matador.chat/invite/test-code", open_panel.edits[0][1]["cards"][0]["text"])

        create = FakeInteraction(values=["create"], argument=token, permissions=permissions)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_invites_action")](create))
        self.assertEqual(self.created_invites, ["server-1"])
        self.assertIn("https://matador.chat/invite/new-code", create.edits[0][1]["cards"][0]["text"])

    def test_invites_panel_rejects_members_without_invite_permission(self):
        start = FakeInteraction(permissions=0)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        denied = FakeInteraction(values=["invites"], argument=token, permissions=0)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](denied))

        self.assertEqual(len(denied.replies), 1)
        self.assertFalse(self.created_invites)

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



    def test_autoreactions_open_inside_dashboard_and_add_a_rule_with_a_form(self):
        from bixie_matator.commands.auto_react import _read_state

        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["autoreact"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        self.assertEqual(open_panel.updates[0][1]["cards"][0]["title"], "Autorreacciones")

        add = FakeInteraction(values=["add"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_autoreact_action")](add))
        choose_channel = FakeInteraction(values=["channel-1"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_autoreact_channel")](choose_channel))
        self.assertEqual(choose_channel.forms[0][0], f"bixie_dashboard_autoreact_add:{token}")

        submit = FakeInteraction(
            argument=token,
            permissions=2,
            options={"emoji": "👍", "keyword": "hello"},
        )
        asyncio.run(self.bot._handlers[("form", "bixie_dashboard_autoreact_add")](submit))
        rules = _read_state()["servers"]["server-1"]
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["channel_id"], "channel-1")
        self.assertEqual(rules[0]["emoji"], "👍")
        self.assertEqual(rules[0]["keyword"], "hello")

    def test_autoreaction_dashboard_removes_only_the_selected_rule(self):
        from bixie_matator.commands.auto_react import _change_server, _read_state

        _change_server("server-1", lambda rules: rules.extend([
            {"channel_id": "channel-1", "channel_name": "general", "emoji": "👍", "keyword": "hello"},
            {"channel_id": "channel-2", "channel_name": "anuncios", "emoji": "⭐", "keyword": ""},
        ]))
        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["autoreact"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        remove = FakeInteraction(values=["remove"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_autoreact_action")](remove))

        remove_menu = next(
            menu for menu in remove.updates[0][1]["menus"]
            if menu["id"].split(":", 1)[0] == "bixie_dashboard_autoreact_remove"
        )
        select = FakeInteraction(
            values=[remove_menu["choices"][0]["value"]],
            argument=token,
            permissions=2,
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_autoreact_remove")](select))

        remaining = _read_state()["servers"]["server-1"]
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["emoji"], "⭐")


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


    def test_server_panel_exposes_summary_and_confirmed_import_command(self):
        start = FakeInteraction(permissions=1)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        panel = FakeInteraction(values=["server"], argument=token, permissions=1)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](panel))

        self.assertEqual(panel.updates[0][1]["cards"][0]["title"], "Servidor")
        server_menu = panel.updates[0][1]["menus"][0]
        self.assertEqual(server_menu["id"].split(":", 1)[0], "bixie_dashboard_server_action")
        self.assertIn("import", [choice["value"] for choice in server_menu["choices"]])

    def test_personal_panel_allows_an_opt_in_birthday_and_keeps_only_month_day(self):
        from bixie_matator.commands import birthday

        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["personal"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        action = FakeInteraction(values=["set_date"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_birthday_action")](action))
        self.assertEqual(action.forms[0][0], f"bixie_dashboard_birthday_date:{token}")

        submit = FakeInteraction(argument=token, options={"date": "05-21"})
        asyncio.run(self.bot._handlers[("form", "bixie_dashboard_birthday_date")](submit))
        saved = birthday._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertEqual(saved, {"date": "05-21", "last_announced": None})

    def test_role_schedule_panel_creates_a_safe_scheduled_role_change(self):
        from bixie_matator.commands import role_schedule

        start = FakeInteraction(permissions=4)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["role_schedule"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        add = FakeInteraction(values=["add"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_schedule_action")](add))
        submit = FakeInteraction(
            argument=token,
            permissions=4,
            options={"member_id": "member-1", "minutes": "30"},
        )
        asyncio.run(self.bot._handlers[("form", "bixie_dashboard_schedule_member")](submit))
        select_role = FakeInteraction(values=["role-1"], argument=token, permissions=4)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_schedule_role")](select_role))

        schedules = role_schedule._read_state()["schedules"]
        self.assertEqual(len(schedules), 1)
        self.assertEqual(schedules[0]["server_id"], "server-1")
        self.assertEqual(schedules[0]["user_id"], "member-1")
        self.assertEqual(schedules[0]["role_id"], "role-1")
        self.assertEqual(schedules[0]["action"], "add")
        self.assertEqual(schedules[0]["status"], "pending")

    def test_bridge_panel_opens_setup_form_without_connecting_until_submitted(self):
        start = FakeInteraction(permissions=2)
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        open_panel = FakeInteraction(values=["bridge"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](open_panel))
        choose = FakeInteraction(values=["configure"], argument=token, permissions=2)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_bridge_action")](choose))

        self.assertEqual(choose.forms[0][0], f"bixie_dashboard_bridge_config:{token}")
        self.assertFalse(choose.waits)

    def test_tools_panel_is_a_real_menu_and_social_profile_panel_is_available(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "dashboard")](start))
        token = start.replies[0][1]["menus"][0]["id"].split(":", 1)[1]
        tools = FakeInteraction(values=["tools"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](tools))
        tools_menu = tools.updates[0][1]["menus"][0]
        self.assertEqual(tools_menu["id"].split(":", 1)[0], "bixie_dashboard_tools_action")
        tool_actions = [choice["value"] for choice in tools_menu["choices"]]
        self.assertIn("upload", tool_actions)
        self.assertIn("emoji_add", tool_actions)

        social = FakeInteraction(values=["social"], argument=token)
        asyncio.run(self.bot._handlers[("menu", "bixie_dashboard_section")](social))
        social_menu = social.updates[0][1]["menus"][0]
        self.assertEqual(social_menu["id"].split(":", 1)[0], "bixie_dashboard_social_action")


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

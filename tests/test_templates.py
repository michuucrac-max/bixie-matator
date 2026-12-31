import unittest
from types import SimpleNamespace

from matador import Bot

from bixie_matator.commands.templates import (
    MANAGE_CHANNELS_PERMISSION,
    register_template_commands,
)
from bixie_matator.commands.roles import ADMIN_PERMISSION, MANAGE_ROLES_PERMISSION, SAFE_ROLE_PERMISSIONS


class FakeCache:
    def server(self, server_id):
        if server_id != "server-1":
            return None
        return {
            "channels": [
                {"id": "channel-1", "name": "general", "kind": "text"},
            ],
            "roles": [
                {"id": "role-1", "name": "@everyone"},
                {"id": "role-2", "name": "Miembro"},
            ],
        }


class FakeChannels:
    def __init__(self, *, fail_on=None):
        self.created = []
        self.fail_on = fail_on

    async def create(self, server_id, **fields):
        if fields["name"] == self.fail_on:
            raise RuntimeError("API denied")
        self.created.append((server_id, fields))
        return {"id": f"new-{len(self.created)}", **fields}


class FakeRoles:
    def __init__(self):
        self.created = []

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))
        return {"id": f"role-new-{len(self.created)}", **fields}


class FakeInteraction:
    def __init__(self, permissions=ADMIN_PERMISSION):
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class TemplateCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = FakeCache()
        bot.channels = FakeChannels()
        bot.roles = FakeRoles()
        register_template_commands(bot)
        return bot

    async def test_channel_template_creates_only_missing_channels(self):
        bot = self.make_bot()
        interaction = FakeInteraction(MANAGE_CHANNELS_PERMISSION)
        await bot._handlers[("command", "channel-template")](
            interaction, action="apply", template="minimal"
        )

        created_names = [fields["name"] for _, fields in bot.channels.created]
        self.assertEqual(created_names, ["anuncios", "chat-voz"])
        self.assertEqual(bot.channels.created[0][1]["kind"], "announcement")
        self.assertEqual(bot.channels.created[1][1]["kind"], "voice")
        self.assertTrue(interaction.waits)
        self.assertIn("Ya existían y se omitieron: general", interaction.edits[0][0])

    async def test_channel_template_prefix_is_normalised_and_failure_stops_batch(self):
        bot = self.make_bot()
        bot.channels.fail_on = "team-anuncios"
        interaction = FakeInteraction(ADMIN_PERMISSION | MANAGE_CHANNELS_PERMISSION)
        await bot._handlers[("command", "channel-template")](
            interaction, action="apply", template="minimal", prefix="Team!"
        )

        self.assertEqual([fields["name"] for _, fields in bot.channels.created], ["team-general"])
        self.assertIn("Detenido:", interaction.edits[0][0])
        self.assertIn("permisos predeterminados", interaction.edits[0][0])

    async def test_channel_template_requires_manage_channels(self):
        bot = self.make_bot()
        interaction = FakeInteraction(permissions=MANAGE_ROLES_PERMISSION)
        await bot._handlers[("command", "channel-template")](
            interaction, action="apply", template="gaming"
        )
        self.assertIn("Gestionar canales", interaction.replies[0][0])
        self.assertFalse(bot.channels.created)

    async def test_role_template_creates_only_safe_permissions_and_skips_duplicates(self):
        bot = self.make_bot()
        interaction = FakeInteraction(MANAGE_ROLES_PERMISSION)
        await bot._handlers[("command", "role-template")](
            interaction, action="apply", template="community"
        )
        self.assertEqual([fields["name"] for _, fields in bot.roles.created], ["Ayudante de comunidad"])
        mask = int(bot.roles.created[0][1]["permissions"])
        self.assertTrue(mask & SAFE_ROLE_PERMISSIONS == mask)
        self.assertFalse(mask & ((1 << 0) | (1 << 1) | (1 << 2) | (1 << 3)))
        self.assertIn("Ya existían y se omitieron: Miembro", interaction.edits[0][0])

    async def test_role_template_requires_manage_roles(self):
        bot = self.make_bot()
        interaction = FakeInteraction(permissions=MANAGE_CHANNELS_PERMISSION)
        await bot._handlers[("command", "role-template")](
            interaction, action="apply", template="creator"
        )
        self.assertIn("Gestionar roles", interaction.replies[0][0])
        self.assertFalse(bot.roles.created)

    async def test_list_actions_are_read_only(self):
        bot = self.make_bot()
        channels = FakeInteraction()
        roles = FakeInteraction()
        await bot._handlers[("command", "channel-template")](channels, action="list")
        await bot._handlers[("command", "role-template")](roles, action="list")
        self.assertIn("soporte-publico", channels.replies[0][0])
        self.assertIn("Creador", roles.replies[0][0])
        self.assertFalse(bot.channels.created)
        self.assertFalse(bot.roles.created)

    def test_module_registers_two_native_template_commands(self):
        bot = self.make_bot()
        self.assertEqual(
            [item["name"] for item in bot._definitions],
            ["channel-template", "role-template"],
        )
        self.assertEqual(
            set(bot._handlers),
            {("command", "channel-template"), ("command", "role-template")},
        )


if __name__ == "__main__":
    unittest.main()

import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import register_all_commands
from bixie_matator.commands import security as security_module


MANAGE_MESSAGES = 1 << 13


class FakeCache:
    def __init__(self):
        self.me = {"id": "bixie-bot"}
        self.servers = {
            "server-1": {
                "id": "server-1",
                "owner_id": "owner-id",
                "channels": [
                    {"id": "general", "server_id": "server-1", "kind": "text", "name": "general"},
                ],
                "roles": [
                    {"id": "server-1", "name": "@everyone", "permissions": "0"},
                    {"id": "bot-role", "name": "Bixie", "permissions": str(MANAGE_MESSAGES)},
                ],
                "members": [
                    {"user": {"id": "bixie-bot"}, "roles": ["bot-role"]},
                    {"user": {"id": "owner-id", "username": "Owner"}, "roles": []},
                    {"user": {"id": "member-a", "username": "ExampleMember"}, "roles": []},
                    {"user": {"id": "member-b", "username": "AnotherMember"}, "roles": []},
                ],
            }
        }

    def server(self, server_id):
        return self.servers.get(server_id)

    def channel(self, channel_id):
        for server in self.servers.values():
            for channel in server["channels"]:
                if channel["id"] == channel_id:
                    return channel
        return None

    def member(self, server_id, user_id):
        server = self.servers.get(server_id, {})
        for member in server.get("members", []):
            if member.get("user", {}).get("id") == user_id:
                return member
        return None


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.edited = []
        self.deleted = []
        self.history = [
            {"id": "history-1", "author": {"id": "member-a"}},
            {"id": "history-2", "author": {"id": "member-b"}},
            {"id": "history-3", "author": {"id": "member-a"}},
        ]

    async def send(self, channel_id, content=None, **fields):
        self.sent.append((channel_id, content, fields))
        return {"id": f"sent-{len(self.sent)}"}

    async def edit(self, channel_id, message_id, content=None, **fields):
        self.edited.append((channel_id, message_id, content, fields))
        return {"id": message_id}

    async def list(self, channel_id, *, before=None, after=None, around=None):
        if before:
            return []
        return list(self.history)

    async def delete(self, channel_id, message_id):
        self.deleted.append((channel_id, message_id))
        self.history = [item for item in self.history if item["id"] != message_id]


class FakeMembers:
    def __init__(self):
        self.added_roles = []
        self.removed_roles = []

    async def add_role(self, server_id, member_id, role_id):
        self.added_roles.append((server_id, member_id, role_id))

    async def remove_role(self, server_id, member_id, role_id):
        self.removed_roles.append((server_id, member_id, role_id))


class PrefixCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp.cleanup)

        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        self.bot.members = FakeMembers()
        register_all_commands(self.bot)
        self.handler = self.bot._events["MESSAGE_CREATE"][-1]

    def test_prefix_router_dispatches_existing_registered_command(self):
        @self.bot.command(
            "echo",
            "Echo test",
            options=[{"name": "text", "about": "Text to echo", "kind": "text", "required": True}],
        )
        async def echo(interaction, text):
            await interaction.reply("Echo: " + text)

        asyncio.run(self.handler({
            "id": "command-1",
            "server_id": "server-1",
            "channel_id": "general",
            "content": 'b;echo "hello community"',
            "author": {"id": "owner-id", "bot": False},
        }))

        self.assertEqual(self.bot.messages.sent[-1][1], "Echo: hello community")
        self.assertEqual(self.bot.messages.sent[-1][2]["reply_to"], "command-1")

    def test_prefix_router_accepts_bang_alias_and_ignores_other_bots(self):
        asyncio.run(self.handler({
            "id": "bot-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b!ping",
            "author": {"id": "other-bot", "bot": True},
        }))
        self.assertEqual(self.bot.messages.sent, [])

        asyncio.run(self.handler({
            "id": "command-2",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b!ping",
            "author": {"id": "owner-id", "bot": False},
        }))
        self.assertIn("Pong", self.bot.messages.sent[-1][1])

    def test_spanish_diagnostics_alias_uses_matator_support_report(self):
        asyncio.run(self.handler({
            "id": "diagnostics-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;diagnostico",
            "author": {"id": "owner-id", "bot": False},
        }))

        response = self.bot.messages.sent[-1][1]
        self.assertIn("Diagnóstico de Matator", response)
        self.assertIn("Gateway cache: disponible", response)
        self.assertNotIn("server-1", response)

    def test_prefix_purge_deletes_messages_and_persists_audit_case(self):
        asyncio.run(self.handler({
            "id": "purge-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;purge 2",
            "author": {"id": "owner-id", "bot": False},
        }))

        self.assertEqual(
            self.bot.messages.deleted,
            [("general", "history-1"), ("general", "history-2")],
        )
        state = security_module._read_state()
        cases = state["servers"]["server-1"]["cases"]
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["action"], "purge")
        self.assertEqual(cases[0]["details"]["deleted"], 2)

    def test_prefix_purge_resolves_cached_member_names(self):
        asyncio.run(self.handler({
            "id": "purge-member-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;purge 1 @ExampleMember",
            "author": {"id": "owner-id", "bot": False},
        }))

        self.assertEqual(self.bot.messages.deleted, [("general", "history-1")])
        cases = security_module._read_state()["servers"]["server-1"]["cases"]
        self.assertEqual(cases[0]["details"]["target_user_id"], "member-a")

    def test_role_assign_prefix_resolves_cached_person_names(self):
        asyncio.run(self.handler({
            "id": "role-assign-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;role-assign @ExampleMember <@&bot-role>",
            "author": {"id": "owner-id", "bot": False},
        }))

        self.assertEqual(
            self.bot.members.added_roles,
            [("server-1", "member-a", "bot-role")],
        )

    def test_role_remove_prefix_accepts_spanish_member_alias_for_person_option(self):
        asyncio.run(self.handler({
            "id": "role-remove-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;role-remove --miembro AnotherMember --rol bot-role",
            "author": {"id": "owner-id", "bot": False},
        }))

        self.assertEqual(
            self.bot.members.removed_roles,
            [("server-1", "member-b", "bot-role")],
        )

    def test_purgeall_requires_explicit_confirmation_and_is_bounded(self):
        asyncio.run(self.handler({
            "id": "purgeall-command",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;purgeall 3",
            "author": {"id": "owner-id", "bot": False},
        }))
        self.assertEqual(self.bot.messages.deleted, [])

        asyncio.run(self.handler({
            "id": "purgeall-confirmed",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "b;purgeall 3 confirmar",
            "author": {"id": "owner-id", "bot": False},
        }))
        self.assertEqual(len(self.bot.messages.deleted), 3)
        cases = security_module._read_state()["servers"]["server-1"]["cases"]
        self.assertEqual(cases[-1]["action"], "purgeall")
        self.assertEqual(cases[-1]["details"]["deleted"], 3)


if __name__ == "__main__":
    unittest.main()

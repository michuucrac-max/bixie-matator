import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

import bixie_matator.commands.experience as experience
from bixie_matator.commands.profile import register_profile_commands


class FakeCache:
    def __init__(self):
        self.server_record = {
            "roles": [
                {"id": "server-1", "name": "@everyone"},
                {"id": "role-1", "name": "Community"},
            ],
        }

    def member(self, server_id, user_id):
        if server_id != "server-1" or user_id != "member-1":
            return None
        return {
            "user": {"id": user_id, "username": "ExampleMember"},
            "nick": "Example",
            "roles": ["role-1"],
        }

    def server(self, server_id):
        return self.server_record if server_id == "server-1" else None


class FakeInteraction:
    def __init__(self, user_id="member-1", options=None):
        self.user = {"id": user_id}
        self.data = {"server_id": "server-1"}
        self.options = options or {}
        self.replies = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))


class ProfileCommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = Bot("test-token", app="test-application", test_server="test-server")
        self.bot.cache = FakeCache()
        register_profile_commands(self.bot)

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    async def test_profile_uses_native_member_and_experience_cache(self):
        experience._change_server(
            "server-1",
            lambda config: config.update({
                "members": {
                    "member-1": {"xp": 400, "messages": 23},
                },
            }),
        )
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "profile")](interaction)

        response, fields = interaction.replies[0]
        self.assertTrue(fields["private"])
        self.assertIn("Example", response)
        self.assertIn("Nivel: **2**", response)
        self.assertIn("400 XP", response)
        self.assertIn("Community", response)

    async def test_profile_can_show_another_member_selected_by_picker(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "profile")](interaction, user={"id": "member-1"})
        self.assertIn("Example", interaction.replies[0][0])

    async def test_profile_refuses_members_missing_from_gateway_cache(self):
        interaction = FakeInteraction(user_id="unknown-member")
        await self.bot._handlers[("command", "profile")](interaction)
        self.assertIn("No encuentro a este miembro", interaction.replies[0][0])
        self.assertTrue(interaction.replies[0][1]["private"])

    def test_module_registers_one_native_profile_command(self):
        self.assertEqual(
            [item["name"] for item in self.bot._definitions],
            ["profile"],
        )
        self.assertIn(("command", "profile"), self.bot._handlers)


if __name__ == "__main__":
    unittest.main()

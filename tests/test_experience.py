import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from matador import Bot

import bixie_matator.commands.experience as experience


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-1"}
        self.members = {
            "member-1": {"user": {"id": "member-1", "username": "ExampleMember"}},
        }

    def server_of(self, channel_id):
        return "server-1" if channel_id == "general" else None

    def member(self, server_id, user_id):
        return self.members.get(user_id)


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content):
        self.sent.append((channel_id, content))


class FakeMembers:
    def __init__(self):
        self.added = []
        self.failures = 0

    async def add_role(self, server_id, user_id, role_id):
        if self.failures:
            self.failures -= 1
            raise RuntimeError("temporary role API failure")
        self.added.append((server_id, user_id, role_id))


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-1"}
        self.members = {
            "member-1": {"user": {"id": "member-1", "username": "ExampleMember"}},
        }
        self.servers = {
            "server-1": {
                "id": "server-1",
                "roles": [
                    {"id": "everyone", "name": "@everyone", "permissions": "0"},
                    {"id": "reward-role", "name": "Veteran", "permissions": "0"},
                    {"id": "admin-role", "name": "Admin", "permissions": "1"},
                    {"id": "manage-server-role", "name": "Server Manager", "permissions": "2"},
                    {"id": "manage-roles-role", "name": "Role Manager", "permissions": "4"},
                    {"id": "invalid-role", "name": "Unknown permissions", "permissions": "unknown"},
                ],
            },
        }

    def server_of(self, channel_id):
        return "server-1" if channel_id == "general" else None

    def server(self, server_id):
        return self.servers.get(server_id)

    def member(self, server_id, user_id):
        return self.members.get(user_id)


class FakeInteraction:
    def __init__(self, permissions="5"):
        self.server_id = "server-1"
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.replies = []
        self.edits = []
        self.waits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class ExperienceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = SimpleNamespace(cache=FakeCache(), messages=FakeMessages(), members=FakeMembers())

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def enable_experience(self):
        experience._change_server(
            "server-1",
            lambda config: config.update({"enabled": True, "announce_channel_id": "announcements"}),
        )

    def test_quadratic_level_curve_and_next_threshold(self):
        self.assertEqual(experience.level_for_xp(0), 0)
        self.assertEqual(experience.level_for_xp(99), 0)
        self.assertEqual(experience.level_for_xp(100), 1)
        self.assertEqual(experience.level_for_xp(399), 1)
        self.assertEqual(experience.level_for_xp(400), 2)
        self.assertEqual(experience.xp_for_next_level(2), 900)

    def test_message_awards_xp_only_when_enabled(self):
        message = {
            "id": "message-1",
            "channel_id": "general",
            "author": {"id": "member-1", "username": "ExampleMember"},
            "content": "A useful community message",
        }
        self.assertIsNone(experience._award_message(self.bot, message, now=1000))
        self.enable_experience()
        with patch.object(experience.secrets, "randbelow", return_value=0):
            awarded = experience._award_message(self.bot, message, now=1000)
        self.assertEqual(awarded["amount"], experience.MIN_XP_PER_MESSAGE)
        self.assertEqual(awarded["xp"], experience.MIN_XP_PER_MESSAGE)
        self.assertEqual(awarded["messages"], 1)
        self.assertFalse(awarded["level_up"])

    def test_cooldown_prevents_repeated_awards(self):
        self.enable_experience()
        message = {
            "channel_id": "general",
            "author": {"id": "member-1"},
            "content": "Another valid message",
        }
        with patch.object(experience.secrets, "randbelow", return_value=10):
            first = experience._award_message(self.bot, message, now=1000)
            second = experience._award_message(self.bot, message, now=1000 + 20)
        self.assertIsNotNone(first)
        self.assertIsNone(second)
        record = experience._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertEqual(record["messages"], 1)

    def test_bot_short_and_direct_messages_are_ignored(self):
        self.enable_experience()
        cases = [
            {"channel_id": "general", "author": {"id": "member-1", "bot": True}, "content": "Hello there"},
            {"channel_id": "general", "author": {"id": "member-1"}, "content": "ok"},
            {"channel_id": "unknown-dm", "author": {"id": "member-1"}, "content": "Hello there"},
            {"channel_id": "general", "author": {"id": "bot-1"}, "content": "Hello there"},
        ]
        for message in cases:
            self.assertIsNone(experience._award_message(self.bot, message, now=1000))
        self.assertFalse(experience._read_state()["servers"]["server-1"]["members"])

    def test_reward_config_rejects_default_privileged_unknown_and_foreign_roles(self):
        self.assertIsNone(experience._safe_reward_role(self.bot, "server-1", {"id": "everyone"}))
        self.assertIsNone(experience._safe_reward_role(self.bot, "server-1", {"id": "admin-role"}))
        self.assertIsNone(experience._safe_reward_role(self.bot, "server-1", {"id": "manage-server-role"}))
        self.assertIsNone(experience._safe_reward_role(self.bot, "server-1", {"id": "manage-roles-role"}))
        self.assertIsNone(experience._safe_reward_role(self.bot, "server-1", {"id": "invalid-role"}))
        self.assertIsNone(experience._safe_reward_role(self.bot, "server-1", {"id": "foreign-role"}))
        self.assertEqual(
            experience._safe_reward_role(self.bot, "server-1", {"id": "reward-role"}),
            {"id": "reward-role", "name": "Veteran"},
        )

    def test_reward_level_requires_an_integer_in_supported_range(self):
        for value in (None, True, 0, 101, 2.5, "not-a-number"):
            with self.assertRaises(ValueError):
                experience._normalise_reward_level(value)
        self.assertEqual(experience._normalise_reward_level("5"), 5)

    async def test_reward_configuration_does_not_retroactively_reward_existing_members(self):
        self.enable_experience()
        experience._change_server(
            "server-1",
            lambda config: config["members"].update({
                "member-1": {"xp": 400, "messages": 10, "last_award_at": 0}
            }),
        )
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache, bot.messages, bot.members = self.bot.cache, self.bot.messages, self.bot.members
        experience.register_experience_commands(bot)
        interaction = FakeInteraction()
        await bot._handlers[("command", "experience")](
            interaction, action="add-reward", level=2, role={"id": "reward-role"}
        )
        saved = experience._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertIn("2:reward-role", saved["rewarded_rewards"])
        message = {
            "channel_id": "general",
            "author": {"id": "member-1"},
            "content": "A message after reward setup",
        }
        with patch.object(experience.secrets, "randbelow", return_value=10):
            awarded = experience._award_message(self.bot, message, now=1000)
        self.assertEqual(awarded["new_level"], 2)
        self.assertEqual(awarded["pending_rewards"], [])

    async def test_reward_command_requires_manage_roles_and_supports_add_list_remove(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache, bot.messages, bot.members = self.bot.cache, self.bot.messages, self.bot.members
        experience.register_experience_commands(bot)
        handler = bot._handlers[("command", "experience")]

        denied = FakeInteraction(permissions="2")
        await handler(denied, action="add-reward", level=5, role={"id": "reward-role"})
        self.assertIn("Gestionar roles", denied.replies[-1][0])
        self.assertNotIn(
            "5",
            experience._read_state().get("servers", {}).get("server-1", {}).get("level_rewards", {}),
        )

        add = FakeInteraction()
        await handler(add, action="add-reward", level=5, role={"id": "reward-role"})
        self.assertIn("5", experience._read_state()["servers"]["server-1"]["level_rewards"])
        listing = FakeInteraction()
        await handler(listing, action="list-rewards")
        self.assertIn("Veteran", listing.replies[-1][0])
        remove = FakeInteraction()
        await handler(remove, action="remove-reward", level=5)
        self.assertNotIn("5", experience._read_state()["servers"]["server-1"]["level_rewards"])

    def test_reward_is_pending_when_member_crosses_its_level(self):
        self.enable_experience()
        experience._change_server(
            "server-1",
            lambda config: (
                config["members"].update({
                    "member-1": {"xp": 90, "messages": 1, "last_award_at": 0}
                }),
                config.setdefault("level_rewards", {}).update({
                    "1": {"role_id": "reward-role", "role_name": "Veteran"}
                }),
            ),
        )
        message = {"channel_id": "general", "author": {"id": "member-1"}, "content": "A message that reaches level one"}
        with patch.object(experience.secrets, "randbelow", return_value=10):
            awarded = experience._award_message(self.bot, message, now=1000)
        self.assertTrue(awarded["level_up"])
        self.assertEqual(awarded["pending_rewards"][0]["level"], 1)
        self.assertEqual(awarded["pending_rewards"][0]["role_id"], "reward-role")

    async def test_pending_level_reward_is_assigned_and_persisted(self):
        self.enable_experience()
        experience._change_server(
            "server-1",
            lambda config: (
                config["members"].update({
                    "member-1": {"xp": 90, "messages": 1, "last_award_at": 0}
                }),
                config.setdefault("level_rewards", {}).update({
                    "1": {"role_id": "reward-role", "role_name": "Veteran"}
                }),
            ),
        )
        message = {"channel_id": "general", "author": {"id": "member-1"}, "content": "A message that reaches level one"}
        with patch.object(experience.secrets, "randbelow", return_value=0):
            await experience._on_message_create(self.bot, message)
        self.assertEqual(self.bot.members.added, [("server-1", "member-1", "reward-role")])
        saved = experience._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertIn("1:reward-role", saved["rewarded_rewards"])

    async def test_failed_reward_is_retried_and_does_not_block_level_announcement(self):
        self.enable_experience()
        experience._change_server(
            "server-1",
            lambda config: (
                config["members"].update({
                    "member-1": {"xp": 90, "messages": 1, "last_award_at": 0}
                }),
                config.setdefault("level_rewards", {}).update({
                    "1": {"role_id": "reward-role", "role_name": "Veteran"}
                }),
            ),
        )
        message = {"channel_id": "general", "author": {"id": "member-1", "username": "ExampleMember"}, "content": "A message that reaches level one"}
        self.bot.members.failures = 1
        with patch.object(experience.time, "time", return_value=1000), patch.object(experience.secrets, "randbelow", return_value=10):
            await experience._on_message_create(self.bot, message)
        saved = experience._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertNotIn("1:reward-role", saved.get("rewarded_rewards", []))
        self.assertEqual(len(self.bot.messages.sent), 1)

        with patch.object(experience.time, "time", return_value=1061), patch.object(experience.secrets, "randbelow", return_value=10):
            await experience._on_message_create(self.bot, message)
        saved = experience._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertIn("1:reward-role", saved["rewarded_rewards"])
        self.assertEqual(self.bot.members.added, [("server-1", "member-1", "reward-role")])

    async def test_level_up_announces_only_to_configured_channel(self):
        self.enable_experience()
        with patch.object(experience, "_award_message", return_value={
            "server_id": "server-1",
            "user_id": "member-1",
            "amount": 25,
            "xp": 400,
            "old_level": 1,
            "new_level": 2,
            "level_up": True,
            "announce_channel_id": "announcements",
        }):
            await experience._on_message_create(self.bot, {})
        self.assertEqual(len(self.bot.messages.sent), 1)
        self.assertEqual(self.bot.messages.sent[0][0], "announcements")
        self.assertIn("ExampleMember", self.bot.messages.sent[0][1])

    def test_module_registers_unique_native_commands_and_gateway_handler(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        experience.register_experience_commands(bot)
        self.assertEqual(
            [item["name"] for item in bot._definitions],
            ["experience", "rankup", "rank", "leaderboard"],
        )
        experience_options = next(item for item in bot._definitions if item["name"] == "experience")["options"]
        actions = next(item for item in experience_options if item["name"] == "action")["choices"]
        self.assertEqual(actions, ["status", "enable", "disable", "set-channel", "clear-channel", "add-reward", "remove-reward", "list-rewards"])
        self.assertTrue(all(("command", name) in bot._handlers for name in (
            "experience", "rankup", "rank", "leaderboard"
        )))
        self.assertEqual(len(bot._events["MESSAGE_CREATE"]), 1)


if __name__ == "__main__":
    unittest.main()

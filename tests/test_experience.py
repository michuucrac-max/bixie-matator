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


class ExperienceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = SimpleNamespace(cache=FakeCache(), messages=FakeMessages())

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
        self.assertTrue(all(("command", name) in bot._handlers for name in (
            "experience", "rankup", "rank", "leaderboard"
        )))
        self.assertEqual(len(bot._events["MESSAGE_CREATE"]), 1)


if __name__ == "__main__":
    unittest.main()

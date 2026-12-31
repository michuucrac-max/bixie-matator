import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import auto_react as auto_react_module
from bixie_matator.commands.auto_react import register_auto_react_commands


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-user"}
        self.servers = {
            "server-1": {
                "id": "server-1",
                "channels": [
                    {"id": "general", "server_id": "server-1", "kind": "text", "name": "general"},
                    {"id": "other", "server_id": "server-1", "kind": "text", "name": "other"},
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


class FakeMessages:
    def __init__(self):
        self.reactions = []

    async def react(self, channel_id, message_id, emoji):
        self.reactions.append((channel_id, message_id, emoji))


class FakeInteraction:
    def __init__(self, *, permissions="3"):
        self.user = {"id": "admin-user"}
        self.server_id = "server-1"
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.replies = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))


class AutoReactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp.cleanup)

        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        register_auto_react_commands(self.bot)

    def test_registers_one_native_autoreact_command_and_message_event(self):
        self.assertEqual([item["name"] for item in self.bot._definitions], ["autoreact"])
        self.assertIn(("command", "autoreact"), self.bot._handlers)
        self.assertEqual(len(self.bot._events["MESSAGE_CREATE"]), 1)

    def test_add_rule_persists_per_server_and_applies_native_reaction(self):
        handler = self.bot._handlers[("command", "autoreact")]
        interaction = FakeInteraction()
        asyncio.run(handler(
            interaction,
            action="add",
            channel={"id": "general"},
            emoji="🌸",
            keyword="hello",
        ))
        self.assertIn("Regla guardada", interaction.replies[-1][0])

        rule = auto_react_module._read_state()["servers"]["server-1"][0]
        self.assertEqual(rule["channel_id"], "general")
        self.assertEqual(rule["emoji"], "🌸")
        self.assertEqual(rule["keyword"], "hello")

        event = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(event({
            "id": "message-1",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "Hello everyone",
            "author": {"id": "member-1"},
        }))
        self.assertEqual(self.bot.messages.reactions, [("general", "message-1", "🌸")])

    def test_keyword_mismatch_wrong_channel_and_bot_messages_are_ignored(self):
        auto_react_module._change_server("server-1", lambda rules: rules.append({
            "channel_id": "general",
            "emoji": "🎮",
            "keyword": "game",
        }))
        event = self.bot._events["MESSAGE_CREATE"][0]
        for message in (
            {"id": "1", "server_id": "server-1", "channel_id": "general", "content": "hello", "author": {"id": "member"}},
            {"id": "2", "server_id": "server-1", "channel_id": "other", "content": "game", "author": {"id": "member"}},
            {"id": "3", "server_id": "server-1", "channel_id": "general", "content": "game", "author": {"id": "bot-2", "bot": True}},
        ):
            asyncio.run(event(message))
        self.assertEqual(self.bot.messages.reactions, [])

    def test_event_resolves_server_from_cached_channel_when_server_id_is_omitted(self):
        self.bot.cache.servers["server-1"]["channels"][0].pop("server_id", None)
        auto_react_module._change_server("server-1", lambda rules: rules.append({
            "channel_id": "general",
            "emoji": "💜",
            "keyword": "",
        }))
        event = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(event({
            "id": "message-cache-fallback",
            "channel_id": "general",
            "content": "hello",
            "author": {"id": "member-1"},
        }))
        self.assertEqual(self.bot.messages.reactions, [("general", "message-cache-fallback", "💜")])

    def test_remove_rule_and_list_are_functional(self):
        auto_react_module._change_server("server-1", lambda rules: rules.append({
            "channel_id": "general",
            "channel_name": "general",
            "emoji": "✨",
            "keyword": "",
        }))
        handler = self.bot._handlers[("command", "autoreact")]
        listing = FakeInteraction()
        asyncio.run(handler(listing, action="list"))
        self.assertIn("✨", listing.replies[-1][0])

        remove = FakeInteraction()
        asyncio.run(handler(
            remove,
            action="remove",
            channel={"id": "general"},
            emoji="✨",
        ))
        self.assertIn("retirada", remove.replies[-1][0])
        self.assertEqual(auto_react_module._read_state()["servers"]["server-1"], [])

    def test_autoreact_configuration_requires_manage_server(self):
        handler = self.bot._handlers[("command", "autoreact")]
        interaction = FakeInteraction(permissions="0")
        asyncio.run(handler(
            interaction,
            action="add",
            channel={"id": "general"},
            emoji="🌸",
        ))
        self.assertIn("Administrar servidor", interaction.replies[-1][0])
        self.assertEqual(auto_react_module._read_state()["servers"], {})


if __name__ == "__main__":
    unittest.main()

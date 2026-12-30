import unittest
from types import SimpleNamespace

from matador import Bot

from bixie_matator.commands.bridge import (
    _clean_id,
    _resolve_selected_channel_id,
    _resolve_setup_channel_id,
    _safe_message_text,
    _validate_discord_invite,
    register_bridge_commands,
)


class BridgeCommandTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        register_bridge_commands(self.bot)

    def test_registers_one_command_with_three_actions(self):
        self.assertEqual([item["name"] for item in self.bot._definitions], ["bridge"])
        self.assertIn(("command", "bridge"), self.bot._handlers)
        options = self.bot._definitions[0]["options"]
        self.assertEqual(options[0]["name"], "action")
        self.assertEqual(
            options[0]["choices"],
            ["setup", "status", "disconnect"],
        )
        self.assertTrue(all(isinstance(choice, str) for choice in options[0]["choices"]))
        self.assertEqual(options[1]["name"], "matator_channel")
        self.assertEqual(options[1]["kind"], "channel")
        self.assertFalse(options[1]["required"])

    def test_validates_selected_matator_channel_belongs_to_current_server(self):
        class FakeCache:
            def server(self, server_id):
                return {
                    "id": server_id,
                    "channels": [
                        {"id": "123456789012345678", "server_id": server_id, "name": "general", "kind": "text"},
                        {"id": "123456789012345681", "server_id": server_id, "name": "discord-chat", "kind": "text"},
                        {"id": "123456789012345679", "server_id": "another-server", "kind": "text"},
                        {"id": "123456789012345680", "server_id": server_id, "kind": "voice"},
                    ],
                }

        cache = FakeCache()
        self.assertEqual(
            _resolve_selected_channel_id("123456789012345678", "current-server", cache),
            "123456789012345678",
        )
        self.assertEqual(
            _resolve_setup_channel_id(None, "123456789012345678", "current-server", cache),
            "123456789012345678",
        )
        self.assertEqual(
            _resolve_selected_channel_id(
                {"id": "123456789012345678", "server_id": "current-server", "name": "general"},
                "current-server",
                cache,
            ),
            "123456789012345678",
        )
        self.assertEqual(
            _resolve_selected_channel_id("general", "current-server", cache),
            "123456789012345678",
        )
        self.assertEqual(
            _resolve_selected_channel_id("discord-chat", "current-server", cache),
            "123456789012345681",
        )
        with self.assertRaisesRegex(ValueError, "different server"):
            _resolve_selected_channel_id("123456789012345679", "current-server", cache)
        with self.assertRaisesRegex(ValueError, "text channel"):
            _resolve_selected_channel_id("123456789012345680", "current-server", cache)
        with self.assertRaisesRegex(ValueError, "Select a Matator text channel"):
            _resolve_selected_channel_id(None, "current-server", cache)

    def test_resolves_channel_from_sdk_model_objects(self):
        channel_id = "123456789012345682"
        server = SimpleNamespace(
            id="current-server",
            channels=[
                SimpleNamespace(
                    id=channel_id,
                    server_id="current-server",
                    name="discord-chat",
                    kind="text",
                )
            ],
        )
        cache = SimpleNamespace(server=lambda server_id: server if server_id == "current-server" else None)
        self.assertEqual(
            _resolve_selected_channel_id(channel_id, "current-server", cache),
            channel_id,
        )

    def test_bridge_option_descriptions_fit_matator_limit(self):
        options = self.bot._definitions[0]["options"]
        self.assertTrue(all(len(str(option.get("about", ""))) <= 100 for option in options))
        self.assertLessEqual(len(options[0]["choices"]), 25)

    def test_validates_discord_invite_hosts_and_server_ids(self):
        self.assertEqual(
            _validate_discord_invite("https://discord.gg/example-code"),
            "https://discord.gg/example-code",
        )
        self.assertEqual(_clean_id("123456789012345678", "Discord server ID"), "123456789012345678")
        with self.assertRaises(ValueError):
            _validate_discord_invite("https://example.com/invite")
        with self.assertRaises(ValueError):
            _clean_id("bad id", "Discord server ID")

    def test_neutralises_mention_tokens_and_limits_message_length(self):
        text = _safe_message_text("@everyone hello <@123456789>")
        self.assertNotIn("@everyone", text)
        self.assertNotIn("<@123456789>", text)
        self.assertLessEqual(len(_safe_message_text("x" * 2000)), 1800)


if __name__ == "__main__":
    unittest.main()

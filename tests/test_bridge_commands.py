import unittest
from types import SimpleNamespace

from matador import Bot

from bixie_matator.commands.bridge import (
    _clean_id,
    _resolve_interaction_channel_id,
    _is_permanent_channel_access_error,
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

    def test_registers_bridge_without_matator_channel_picker(self):
        self.assertEqual([item["name"] for item in self.bot._definitions], ["bridge"])
        self.assertIn(("command", "bridge"), self.bot._handlers)
        options = self.bot._definitions[0]["options"]
        self.assertEqual(
            [option["name"] for option in options],
            ["action", "discord_invite", "discord_server_id"],
        )
        self.assertEqual(
            options[0]["choices"],
            ["configurar", "estado", "desconectar"],
        )
        self.assertTrue(all(isinstance(choice, str) for choice in options[0]["choices"]))
        self.assertTrue(all(len(str(option.get("about", ""))) <= 100 for option in options))

    def test_uses_channel_where_bridge_command_is_invoked(self):
        interaction = SimpleNamespace(
            channel_id="131879655748665344",
            data={"server_id": "131752838555500544"},
            channel=SimpleNamespace(
                id="131879655748665344",
                server_id="131752838555500544",
                kind="text",
            ),
        )
        self.assertEqual(
            _resolve_interaction_channel_id(interaction, "131752838555500544"),
            "131879655748665344",
        )

    def test_rejects_interaction_channel_from_different_server(self):
        interaction = SimpleNamespace(
            channel_id="131879655748665344",
            data={"server_id": "another-server"},
            channel=SimpleNamespace(server_id="another-server", kind="text"),
        )
        with self.assertRaisesRegex(ValueError, "servidor diferente"):
            _resolve_interaction_channel_id(interaction, "131752838555500544")

    def test_rejects_non_text_interaction_channel(self):
        interaction = SimpleNamespace(
            channel_id="131879655748665344",
            data={"server_id": "131752838555500544"},
            channel=SimpleNamespace(server_id="131752838555500544", kind="voice"),
        )
        with self.assertRaisesRegex(ValueError, "canal de texto normal"):
            _resolve_interaction_channel_id(interaction, "131752838555500544")

    def test_requires_bridge_setup_to_run_inside_a_channel(self):
        interaction = SimpleNamespace(
            channel_id=None,
            data={"server_id": "131752838555500544"},
        )
        with self.assertRaisesRegex(ValueError, "Ejecuta /bridge con la acción configurar"):
            _resolve_interaction_channel_id(interaction, "131752838555500544")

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

    def test_permanent_matator_channel_access_errors_pause_delivery(self):
        from matador import ApiError

        for status in (401, 403, 404):
            error = ApiError(status, "not_found", "not visible", "POST /channels/{}/messages")
            self.assertTrue(_is_permanent_channel_access_error(error))

        temporary = ApiError(500, "server_error", "temporary failure", "POST /channels/{}/messages")
        self.assertFalse(_is_permanent_channel_access_error(temporary))

    def test_neutralises_mention_tokens_and_limits_message_length(self):
        text = _safe_message_text("@everyone hello <@123456789>")
        self.assertNotIn("@everyone", text)
        self.assertNotIn("<@123456789>", text)
        self.assertLessEqual(len(_safe_message_text("x" * 2000)), 1800)


if __name__ == "__main__":
    unittest.main()

import asyncio
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import babel as babel_module


class FakeInteraction:
    def __init__(self, *, user_id="member-1", server_id="matator-server-1", username="Bixie Member"):
        self.data = {"server_id": server_id}
        self.user = {"id": user_id, "global_name": username}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class BabelCommandTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("test-token", app="test-application", test_server="server-1")
        babel_module.register_babel_commands(self.bot)

    def test_registers_public_babel_command_and_optional_shape_choices(self):
        definition = self.bot._definitions[0]
        self.assertEqual(definition["name"], "babel")
        message = next(option for option in definition["options"] if option["name"] == "message")
        shape = next(option for option in definition["options"] if option["name"] == "shape")
        self.assertFalse(message.get("required", False))
        self.assertEqual(shape["choices"], ["sheet", "heart", "circle", "puppy", "flower"])

    def test_without_message_opens_the_global_web_tower(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "babel")](interaction))
        self.assertTrue(interaction.replies[0][1]["private"])
        self.assertIn("https://bixie.go.altare.global/babel", interaction.replies[0][1]["cards"][0]["text"])

    def test_contribution_requires_a_configured_bridge(self):
        interaction = FakeInteraction()
        with patch.object(babel_module.relay_bridge, "_config_for_server", return_value=None):
            asyncio.run(self.bot._handlers[("command", "babel")](interaction, message="A block"))
        self.assertIn("/bridge action:setup", interaction.replies[-1][0])
        self.assertFalse(interaction.waits)

    def test_contribution_uses_authenticated_relay_and_reports_global_result(self):
        interaction = FakeInteraction(user_id="matator-user-123")
        with patch.object(babel_module.relay_bridge, "_config_for_server", return_value={"matator_server_id":"matator-server-1"}), \
             patch.object(babel_module.relay_bridge, "_relay_request", return_value=__import__("asyncio").coroutines.CoroWrapper if False else None):
            pass
        async def fake_request(method, route, *, payload=None, params=None):
            self.assertEqual(method, "POST")
            self.assertEqual(route, "/matator/babel")
            self.assertEqual(payload["matator_server_id"], "matator-server-1")
            self.assertEqual(payload["user_id"], "matator-user-123")
            self.assertEqual(payload["shape"], "heart")
            return {"ok": True, "block_number": 19, "total_blocks": 219, "page_url": "https://bixie.go.altare.global/babel"}
        with patch.object(babel_module.relay_bridge, "_config_for_server", return_value={"matator_server_id":"matator-server-1"}), \
             patch.object(babel_module.relay_bridge, "_relay_request", side_effect=fake_request):
            awaitable = self.bot._handlers[("command", "babel")](interaction, message="Hello Babel", shape="heart", color="#abcdef")
            asyncio.run(awaitable)
        self.assertTrue(interaction.waits)
        self.assertIn("#19", interaction.edits[-1][0])
        self.assertIn("219", interaction.edits[-1][0])

    def test_invalid_color_is_rejected_before_relay(self):
        interaction = FakeInteraction()
        with patch.object(babel_module.relay_bridge, "_config_for_server", return_value={"ok": True}), \
             patch.object(babel_module.relay_bridge, "_relay_request") as relay:
            asyncio.run(self.bot._handlers[("command", "babel")](interaction, message="Hello", color="red"))
        self.assertIn("#RRGGBB", interaction.replies[-1][0])
        relay.assert_not_called()


if __name__ == "__main__":
    unittest.main()

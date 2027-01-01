import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands.automessages import _read_state, register_automessage_commands


class FakeCache:
    def server(self, server_id):
        if server_id != "server-1":
            return None
        return {
            "name": "Bixie Community",
            "channels": [
                {"id": "general", "name": "general", "kind": "text"},
                {"id": "voice", "name": "voice", "kind": "voice"},
            ],
            "roles": [{"id": "helper", "name": "Helper"}],
        }


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content=None, **fields):
        self.sent.append({"channel_id": channel_id, "content": content, **fields})
        return {"id": f"message-{len(self.sent)}"}


class FakeInteraction:
    def __init__(self, *, user_id="admin", permissions="3"):
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.user = {"id": user_id}
        self.replies = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))


class AutoMessageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env.start()
        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        register_automessage_commands(self.bot)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_registers_command_and_gateway_handler(self):
        self.assertIn(("command", "automessage"), self.bot._handlers)
        self.assertIn("MESSAGE_CREATE", self.bot._events)
        definition = next(item for item in self.bot._definitions if item["name"] == "automessage")
        action = next(item for item in definition["options"] if item["name"] == "action")
        self.assertEqual(action["choices"], ["add", "edit", "remove", "list"])

    def test_add_rule_persists_channel_phrase_response_and_role(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "automessage")](
            interaction, action="add", channel={"id": "general"}, phrase="hola",
            response="Hola {user}, bienvenido a {server}. Tu equipo es {role}.",
            role={"id": "helper"}
        ))
        records = _read_state()["servers"]["server-1"]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["channel_id"], "general")
        self.assertEqual(records[0]["trigger"], "hola")
        self.assertEqual(records[0]["role_id"], "helper")
        self.assertIn("Respuesta añadida", interaction.replies[-1][0])

    def test_event_matches_phrase_and_expands_placeholders_without_pinging(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "automessage")](
            interaction, action="add", channel={"id": "general"}, phrase="hola",
            response="Hola {user}, bienvenido a {server}. Tu equipo es {role}.",
            role={"id": "helper"}
        ))
        event = {
            "server_id": "server-1",
            "channel_id": "general",
            "content": "¡Hola! Necesito ayuda",
            "author": {"id": "member-1", "name": "María"},
        }
        asyncio.run(self.bot._events["MESSAGE_CREATE"][0](event))
        self.assertEqual(len(self.bot.messages.sent), 1)
        self.assertEqual(
            self.bot.messages.sent[0]["content"],
            "Hola María, bienvenido a Bixie Community. Tu equipo es Helper."
        )
        self.assertNotIn("<@", self.bot.messages.sent[0]["content"])

    def test_rule_is_limited_to_its_channel_and_user_cooldown(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "automessage")](
            interaction, action="add", channel={"id": "general"}, phrase="help",
            response="Use /help."
        ))
        event = {"server_id": "server-1", "channel_id": "general", "content": "help", "author": {"id": "member-1", "name": "R"}}
        asyncio.run(self.bot._events["MESSAGE_CREATE"][0](event))
        asyncio.run(self.bot._events["MESSAGE_CREATE"][0](event))
        self.assertEqual(len(self.bot.messages.sent), 1)
        other_channel = {**event, "channel_id": "other"}
        asyncio.run(self.bot._events["MESSAGE_CREATE"][0](other_channel))
        self.assertEqual(len(self.bot.messages.sent), 1)

    def test_only_server_managers_can_add_or_remove_rules(self):
        denied = FakeInteraction(user_id="member-1", permissions="0")
        asyncio.run(self.bot._handlers[("command", "automessage")](
            denied, action="add", channel={"id": "general"}, phrase="hello", response="Hi"
        ))
        self.assertIn("Gestionar servidor", denied.replies[-1][0])
        self.assertFalse(_read_state()["servers"])

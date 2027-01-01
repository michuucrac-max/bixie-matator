import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands.giveaways import _read_state, register_giveaway_commands


class FakeCache:
    def server(self, server_id):
        if server_id != "server-1":
            return None
        return {"channels": [
            {"id": "general", "name": "general", "kind": "text"},
            {"id": "voice", "name": "voice", "kind": "voice"},
        ]}


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.edited = []
        self.deleted = []
        self.next_id = 0

    async def send(self, channel_id, content=None, **fields):
        self.next_id += 1
        item = {"id": f"message-{self.next_id}", "channel_id": channel_id, "content": content, **fields}
        self.sent.append(item)
        return item

    async def edit(self, channel_id, message_id, content=None, **fields):
        item = {"channel_id": channel_id, "message_id": message_id, "content": content, **fields}
        self.edited.append(item)
        return item

    async def delete(self, channel_id, message_id):
        self.deleted.append((channel_id, message_id))


class FakeInteraction:
    def __init__(self, *, user_id="admin", permissions="3", channel_id="general", message=None, argument=""):
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.user = {"id": user_id}
        self.channel_id = channel_id
        self.message = message
        self.argument = argument
        self.replies = []
        self.edits = []
        self.waits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class GiveawayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env.start()
        self.bot = Bot("test-token", app="test-application", test_server="server-1")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        register_giveaway_commands(self.bot)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _start(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "giveaway")](
            interaction, action="start", channel={"id": "general"},
            prize="Kit de bienvenida", minutes=60, winners=2
        ))
        return interaction

    def test_start_publishes_free_entry_panel_and_persists_message_id(self):
        result = self._start()
        record = _read_state()["servers"]["server-1"][0]
        self.assertEqual(record["message_id"], "message-1")
        self.assertEqual(record["prize"], "Kit de bienvenida")
        self.assertEqual(record["status"], "active")
        self.assertEqual(self.bot.messages.sent[0]["buttons"][0]["id"], "bixie_giveaway_join:pending")
        self.assertEqual(self.bot.messages.edited[0]["buttons"][0]["id"], "bixie_giveaway_join:message-1")
        self.assertIn("gratuita", result.edits[-1][0])

    def test_member_can_enter_once_and_entry_count_is_updated(self):
        self._start()
        first = FakeInteraction(user_id="member-1", permissions="0", argument="message-1", message={"id": "message-1"})
        asyncio.run(self.bot._handlers[("button", "bixie_giveaway_join")](first))
        self.assertEqual(_read_state()["servers"]["server-1"][0]["entrants"], ["member-1"])
        self.assertIn("Participantes: 1", self.bot.messages.edited[-1]["cards"][0]["text"])

        again = FakeInteraction(user_id="member-1", permissions="0", argument="message-1", message={"id": "message-1"})
        asyncio.run(self.bot._handlers[("button", "bixie_giveaway_join")](again))
        self.assertEqual(_read_state()["servers"]["server-1"][0]["entrants"], ["member-1"])
        self.assertIn("Ya estás participando", again.edits[-1][0])

    def test_end_selects_distinct_winners_and_removes_the_join_button(self):
        self._start()
        for member_id in ("member-1", "member-2", "member-3"):
            entry = FakeInteraction(user_id=member_id, permissions="0", argument="message-1", message={"id": "message-1"})
            asyncio.run(self.bot._handlers[("button", "bixie_giveaway_join")](entry))
        end = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "giveaway")](
            end, action="end", message_id="message-1"
        ))
        record = _read_state()["servers"]["server-1"][0]
        self.assertEqual(record["status"], "ended")
        self.assertEqual(len(record["winner_ids"]), 2)
        self.assertEqual(len(set(record["winner_ids"])), 2)
        self.assertEqual(self.bot.messages.edited[-1]["buttons"], [])
        self.assertIn("Sorteo finalizado", self.bot.messages.edited[-1]["cards"][0]["title"])

    def test_non_admin_cannot_start_giveaways(self):
        interaction = FakeInteraction(user_id="member-1", permissions="0")
        asyncio.run(self.bot._handlers[("command", "giveaway")](
            interaction, action="start", channel={"id": "general"}, prize="Premio", minutes=60
        ))
        self.assertIn("Administrador", interaction.replies[-1][0])
        self.assertFalse(self.bot.messages.sent)

    def test_voice_channel_cannot_be_used_for_a_giveaway(self):
        interaction = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "giveaway")](
            interaction, action="start", channel={"id": "voice"}, prize="Premio", minutes=60
        ))
        self.assertIn("canales de texto", interaction.edits[-1][0])
        self.assertFalse(self.bot.messages.sent)

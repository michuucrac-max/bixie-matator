import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot, Permissions

from bixie_matator.commands.voice_rooms import _read_state, register_voice_room_commands


class FakeCache:
    def __init__(self):
        self.servers = {
            "server-1": {
                "id": "server-1",
                "channels": [{"id": "panel-text", "kind": "text", "name": "voice-rooms"}],
                "members": [
                    {"user": {"id": "member-1", "name": "Owner"}, "roles": []},
                    {"user": {"id": "member-2", "name": "Guest"}, "roles": []},
                ],
            }
        }

    def server(self, server_id):
        return self.servers.get(server_id)


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.edited = []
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


class FakeChannels:
    def __init__(self):
        self.created = []
        self.overwrites = []
        self.deleted = []
        self.next_id = 0

    async def create(self, server_id, *, name, kind):
        self.next_id += 1
        item = {"id": f"voice-{self.next_id}", "server_id": server_id, "name": name, "kind": kind}
        self.created.append(item)
        return item

    async def set_overwrite(self, channel_id, target, **fields):
        self.overwrites.append((channel_id, target, fields))

    async def delete_overwrite(self, channel_id, target):
        self.overwrites.append((channel_id, target, None))

    async def delete(self, channel_id):
        self.deleted.append(channel_id)


class FakeInteraction:
    def __init__(self, *, bot, user_id="admin", permissions="3", channel_id="panel-text",
                 message=None, values=None):
        self.bot = bot
        self.user = {"id": user_id, "name": "Owner"}
        self.data = {
            "server_id": "server-1",
            "permissions": permissions,
            "user": self.user,
            "channel_id": channel_id,
        }
        self.channel_id = channel_id
        self.message = message
        self.values = list(values or [])
        self.replies = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.replies.append((content, {"wait": True, **fields}))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class VoiceRoomTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.env.start()
        self.bot = Bot("test-token", app="test-application", test_server="server-1")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        self.bot.channels = FakeChannels()
        register_voice_room_commands(self.bot)

    def tearDown(self):
        self.env.stop()
        self.temporary.cleanup()

    def test_setup_publishes_a_public_panel_in_a_text_channel(self):
        interaction = FakeInteraction(bot=self.bot, user_id="admin", permissions=str(int(Permissions.MANAGE_SERVER)))
        asyncio.run(self.bot._handlers[("command", "voice-rooms")](interaction, action="setup"))
        state = _read_state()["servers"]["server-1"]
        self.assertEqual(state["panel_channel_id"], "panel-text")
        self.assertEqual(state["panel_message_id"], "message-1")
        self.assertEqual(self.bot.messages.sent[0]["menus"][0]["choices"][0]["value"], "public")

    def _publish_and_create(self, visibility):
        setup = FakeInteraction(bot=self.bot, user_id="admin", permissions=str(int(Permissions.MANAGE_SERVER)))
        asyncio.run(self.bot._handlers[("command", "voice-rooms")](setup, action="setup"))
        click = FakeInteraction(
            bot=self.bot, user_id="member-1", permissions="0",
            message={"id": "message-1", "channel_id": "panel-text"},
            values=[visibility],
        )
        asyncio.run(self.bot._handlers[("menu", "bixie_voice_room_create")](click))
        return click

    def test_private_room_creation_sets_only_owner_access_and_persists(self):
        click = self._publish_and_create("private")
        state = _read_state()["servers"]["server-1"]
        self.assertEqual(len(state["rooms"]), 1)
        room = state["rooms"][0]
        self.assertEqual(room["visibility"], "private")
        self.assertEqual(room["owner_id"], "member-1")
        self.assertEqual(self.bot.channels.created[0]["kind"], "voice")
        self.assertEqual(self.bot.channels.overwrites[0][1], "server-1")
        self.assertFalse(self.bot.channels.overwrites[0][2]["member"])
        self.assertEqual(self.bot.channels.overwrites[0][2]["deny"], Permissions.VIEW_CHANNELS | Permissions.CONNECT)
        self.assertEqual(self.bot.channels.overwrites[1][1], "member-1")
        self.assertEqual(self.bot.channels.overwrites[1][2]["allow"], Permissions.VIEW_CHANNELS | Permissions.CONNECT)
        self.assertIn("Entra manualmente", click.edits[-1][0])

    def test_private_room_owner_can_invite_a_cached_member(self):
        self._publish_and_create("private")
        invite = FakeInteraction(bot=self.bot, user_id="member-1", permissions="0")
        asyncio.run(self.bot._handlers[("command", "voice-rooms")](invite, action="invite", channel={"id": "voice-1"}, member={"id": "member-2"}))
        room = _read_state()["servers"]["server-1"]["rooms"][0]
        self.assertEqual(room["allowed_user_ids"], ["member-2"])
        self.assertEqual(self.bot.channels.overwrites[-1][1], "member-2")

    def test_voice_events_clean_up_a_room_created_in_this_process(self):
        self._publish_and_create("public")

        async def run_events():
            await self.bot._events["VOICE"][0]({"channel_id": "voice-1", "user_id": "member-1"})
            await self.bot._events["VOICE_END"][0]({"channel_id": "voice-1", "user_id": "member-1"})

        asyncio.run(run_events())
        self.assertIn("voice-1", self.bot.channels.deleted)
        self.assertEqual(_read_state()["servers"]["server-1"]["rooms"], [])

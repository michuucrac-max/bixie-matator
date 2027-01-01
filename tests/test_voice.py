import asyncio
import unittest

from matador import Bot

from bixie_matator.commands.voice import _ACTIVE_CALLS, register_voice_commands


class FakeCall:
    def __init__(self, channel):
        self.channel = channel
        self.ended = False
        self.left = False

    async def leave(self):
        self.left = True
        self.ended = True


class FakeVoice:
    def __init__(self):
        self.calls = []

    async def connect(self, channel):
        call = FakeCall(channel)
        self.calls.append(call)
        return call


class FakeInteraction:
    def __init__(self, *, action=None, channel=None, server_id="server-1"):
        self.server_id = server_id
        self.data = {"server_id": server_id}
        self.user = {"id": "member-1"}
        self.options = {"action": action, "channel": channel}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class VoiceCommandTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        self.bot.voice = FakeVoice()
        self.bot.cache.servers = {
            "server-1": {
                "id": "server-1",
                "channels": [
                    {"id": "voice-1", "name": "General Voice", "kind": "voice"},
                    {"id": "text-1", "name": "general", "kind": "text"},
                ],
            },
            "server-2": {
                "id": "server-2",
                "channels": [
                    {"id": "voice-2", "name": "Other Voice", "kind": "voice"},
                ],
            },
        }
        register_voice_commands(self.bot)

    def tearDown(self):
        _ACTIVE_CALLS.pop(id(self.bot), None)

    def test_join_connects_only_to_a_voice_channel_in_the_current_server(self):
        interaction = FakeInteraction(action="join", channel={"id": "voice-1"})
        asyncio.run(self.bot._handlers[("command", "voice")](interaction, action="join", channel={"id": "voice-1"}))
        self.assertEqual([call.channel for call in self.bot.voice.calls], ["voice-1"])
        self.assertEqual(interaction.waits[0][1]["private"], True)
        self.assertIn("General Voice", interaction.edits[-1][0])

    def test_join_rejects_text_channels_and_channels_from_other_servers(self):
        for channel_id in ("text-1", "voice-2"):
            interaction = FakeInteraction(action="join", channel=channel_id)
            asyncio.run(self.bot._handlers[("command", "voice")](interaction, action="join", channel=channel_id))
            self.assertTrue(interaction.replies)
            self.assertFalse(self.bot.voice.calls)

    def test_status_reports_active_call_and_leave_disconnects_it(self):
        async def run():
            join = FakeInteraction()
            await self.bot._handlers[("command", "voice")](join, action="join", channel="voice-1")
            status = FakeInteraction()
            await self.bot._handlers[("command", "voice")](status, action="status")
            self.assertIn("General Voice", status.replies[-1][0])
            leave = FakeInteraction()
            await self.bot._handlers[("command", "voice")](leave, action="leave")
            self.assertTrue(self.bot.voice.calls[0].left)
            self.assertIn("desconectó", leave.edits[-1][0])
            self.assertNotIn(id(self.bot), _ACTIVE_CALLS)

        asyncio.run(run())

    def test_join_requires_a_voice_channel_selection(self):
        interaction = FakeInteraction(action="join")
        asyncio.run(self.bot._handlers[("command", "voice")](interaction, action="join"))
        self.assertIn("Selecciona el canal de voz", interaction.replies[-1][0])
        self.assertFalse(self.bot.voice.calls)

    def test_registers_one_native_voice_command_with_discord_style_actions(self):
        self.assertEqual([item["name"] for item in self.bot._definitions], ["voice"])
        definition = self.bot._definitions[0]
        action = next(option for option in definition["options"] if option["name"] == "action")
        self.assertEqual(action["choices"], ["join", "leave", "status"])
        self.assertIn(("command", "voice"), self.bot._handlers)


if __name__ == "__main__":
    unittest.main()

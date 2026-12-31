import asyncio
import unittest

from bixie_matator.chat_input import (
    ChatInputCancelled,
    chat_input_session,
)


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content=None, **fields):
        self.sent.append({"channel_id": channel_id, "content": content, **fields})


class FakeBot:
    def __init__(self, messages):
        self.messages = messages
        self.events = []

    async def wait_for(self, event_name, check=None, *, timeout=None):
        if event_name != "MESSAGE_CREATE":
            raise AssertionError(f"Unexpected event: {event_name}")
        while self.events:
            event = self.events.pop(0)
            if check is None or check(event):
                return event
        raise asyncio.TimeoutError


class FakeInteraction:
    def __init__(self):
        self.server_id = "server-1"
        self.channel_id = "public-channel"
        self.user = {"id": "user-1"}
        self.replies = []

    async def reply(self, content=None, **fields):
        self.replies.append({"content": content, **fields})


class ChatInputTests(unittest.TestCase):
    def test_public_session_only_accepts_the_invoking_member_in_the_same_channel(self):
        messages = FakeMessages()
        bot = FakeBot(messages)
        interaction = FakeInteraction()
        bot.events.extend([
            {"channel_id": "public-channel", "author": {"id": "other-user"}, "content": "wrong person"},
            {"channel_id": "another-channel", "author": {"id": "user-1"}, "content": "wrong channel"},
            {"channel_id": "public-channel", "author": {"id": "user-1"}, "content": "Welcome everyone!"},
        ])

        async def run():
            async with chat_input_session(interaction, bot, "Setup", timeout=30) as session:
                answer = await session.ask("Write a welcome message.")
                self.assertEqual(answer, "Welcome everyone!")
                self.assertFalse(session.private)

        asyncio.run(run())
        self.assertIn("visible in this channel", interaction.replies[0]["content"])
        self.assertEqual(messages.sent[0]["channel_id"], "public-channel")

    def test_private_session_routes_prompts_to_dm_and_marks_answers_private(self):
        messages = FakeMessages()
        bot = FakeBot(messages)
        interaction = FakeInteraction()
        bot.events.append({
            "channel_id": "dm-user-1",
            "author": {"id": "user-1"},
            "content": "Add a monthly art night.",
        })

        async def run():
            async with chat_input_session(
                interaction,
                bot,
                "Private submission",
                channel_id="dm-user-1",
                announce=False,
                timeout=30,
            ) as session:
                self.assertTrue(session.private)
                answer = await session.ask("What should we suggest?")
                self.assertEqual(answer, "Add a monthly art night.")

        asyncio.run(run())
        self.assertEqual(interaction.replies, [])
        self.assertEqual(messages.sent[0]["channel_id"], "dm-user-1")
        self.assertIn("Only you and Bixie can read", messages.sent[1]["content"])

    def test_cancel_keyword_ends_the_session(self):
        messages = FakeMessages()
        bot = FakeBot(messages)
        interaction = FakeInteraction()
        bot.events.append({
            "channel_id": "public-channel",
            "author": {"id": "user-1"},
            "content": "cancel",
        })

        async def run():
            async with chat_input_session(interaction, bot, "Setup", timeout=30) as session:
                with self.assertRaises(ChatInputCancelled):
                    await session.ask("Enter your answer.")

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()

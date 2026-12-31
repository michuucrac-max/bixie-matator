import asyncio
import time
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands.embeds import _DRAFTS, build_embed_card, register_embed_commands


class FakeInteraction:
    def __init__(self, *, values=None, argument="", user_id="user-1", channel_id="channel-1"):
        self.argument = argument
        self.values = values or []
        self.user = {"id": user_id}
        self.channel_id = channel_id
        self.replies = []
        self.updates = []
        self.waits = []
        self.edits = []

    async def wait(self, **fields):
        self.waits.append(fields)

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content=None, **fields):
        message = {"id": f"message-{len(self.sent) + 1}", "channel_id": channel_id, "content": content, **fields}
        self.sent.append(message)
        return message


class FakeChatSession:
    def __init__(self, answers, *, channel_id="channel-1", user_id="user-1"):
        self.answers = list(answers)
        self.channel_id = channel_id
        self.user_id = user_id
        self.prompts = []

    async def ask(self, prompt, **kwargs):
        self.prompts.append((prompt, kwargs))
        return self.answers.pop(0)

    async def say(self, content):
        self.prompts.append((content, {}))


class EmbedCommandTests(unittest.TestCase):
    def setUp(self):
        _DRAFTS.clear()

    def test_builds_a_basic_card(self):
        self.assertEqual(
            build_embed_card({"título": "Welcome", "description": "Hello there", "colour": "8b5cf6"}),
            {"título": "Welcome", "text": "Hello there", "color": "#8b5cf6"},
        )

    def test_builds_a_card_with_a_field(self):
        card = build_embed_card({
            "título": "Rules",
            "field_name": "Be kind",
            "field_value": "Treat other members respectfully.",
        })
        self.assertEqual(
            card["fields"],
            [{"name": "Be kind", "value": "Treat other members respectfully."}],
        )
        self.assertEqual(card["color"], "#8b5cf6")

    def test_requires_title_and_content(self):
        with self.assertRaisesRegex(ValueError, "título"):
            build_embed_card({"description": "No title"})
        with self.assertRaisesRegex(ValueError, "descripción o al menos un campo"):
            build_embed_card({"título": "Empty"})

    def test_rejects_invalid_colour_and_partial_field(self):
        with self.assertRaisesRegex(ValueError, "hexadecimal"):
            build_embed_card({"título": "Title", "description": "Text", "colour": "purple"})
        with self.assertRaisesRegex(ValueError, "nombre y el valor del campo"):
            build_embed_card({"título": "Title", "description": "Text", "field_name": "Name"})

    def test_registers_chat_command_and_dropdown_publish_handler(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_embed_commands(bot)

        self.assertEqual([item["name"] for item in bot._definitions], ["embed"])
        self.assertEqual(
            set(bot._handlers),
            {
                ("command", "embed"),
                ("menu", "bixie_embed_publish"),
            },
        )
        self.assertFalse(any(kind in {"button", "form"} for kind, _ in bot._handlers))

    def test_embed_is_built_from_chat_answers_then_published_from_dropdown(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.messages = FakeMessages()
        register_embed_commands(bot)
        start = FakeInteraction()
        session = FakeChatSession(["Welcome", "Hello there", "#8b5cf6", "skip"])

        @asynccontextmanager
        async def fake_session(interaction, _bot, intro, **kwargs):
            await interaction.reply(intro)
            yield session

        with patch("bixie_matator.commands.embeds.chat_input_session", fake_session):
            asyncio.run(bot._handlers[("command", "embed")](start))

        self.assertEqual(len(session.prompts), 4)
        self.assertEqual(len(bot.messages.sent), 1)
        preview = bot.messages.sent[0]
        self.assertEqual(preview["channel_id"], "channel-1")
        self.assertEqual(preview["cards"][0], {
            "título": "Welcome",
            "color": "#8b5cf6",
            "text": "Hello there",
        })
        self.assertEqual(preview["menus"][0]["choices"][0]["value"], "publish")
        token = preview["menus"][0]["id"].split(":")[1]
        self.assertIn(token, _DRAFTS)

        publish = FakeInteraction(argument=token, values=["publish"])
        asyncio.run(bot._handlers[("menu", "bixie_embed_publish")](publish))
        self.assertEqual(len(bot.messages.sent), 2)
        self.assertEqual(bot.messages.sent[1]["cards"][0]["título"], "Welcome")
        self.assertTrue(publish.waits[-1].get("update"))
        self.assertEqual(publish.edits[-1][0], "Tu tarjeta se publicó.")
        self.assertNotIn(token, _DRAFTS)

    def test_dropdown_cancel_discards_the_draft(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.messages = FakeMessages()
        register_embed_commands(bot)
        _DRAFTS["draft-token"] = {
            "created_at": time.monotonic(),
            "user_id": "user-1",
            "channel_id": "channel-1",
            "card": {"título": "Draft", "text": "Not published", "color": "#8b5cf6"},
        }
        cancel = FakeInteraction(argument="draft-token", values=["cancel"])
        asyncio.run(bot._handlers[("menu", "bixie_embed_publish")](cancel))
        self.assertNotIn("draft-token", _DRAFTS)
        self.assertEqual(bot.messages.sent, [])
        self.assertEqual(cancel.updates[-1][0], "Se canceló el borrador de la tarjeta.")

    def test_draft_is_bound_to_the_person_and_channel_that_started_it(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.messages = FakeMessages()
        register_embed_commands(bot)
        _DRAFTS["draft-token"] = {
            "created_at": time.monotonic(),
            "user_id": "user-1",
            "channel_id": "channel-1",
            "card": {"título": "Draft", "text": "Private", "color": "#8b5cf6"},
        }

        attacker = FakeInteraction(argument="draft-token", values=["publish"], user_id="user-2")
        asyncio.run(bot._handlers[("menu", "bixie_embed_publish")](attacker))
        self.assertIn("venció o pertenece a otra persona", attacker.replies[0][0])
        self.assertEqual(bot.messages.sent, [])


if __name__ == "__main__":
    unittest.main()

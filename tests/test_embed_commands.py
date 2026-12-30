import unittest

from matador import Bot

from bixie_matator.commands.embeds import _DRAFTS, build_embed_card, register_embed_commands


class FakeInteraction:
    def __init__(self, *, options=None, argument="", user_id="user-1", channel_id="channel-1"):
        self.options = options or {}
        self.argument = argument
        self.user = {"id": user_id}
        self.channel_id = channel_id
        self.answers = []
        self.replies = []
        self.updates = []
        self.edits = []
        self.waits = []

    async def answer(self, **fields):
        self.answers.append(fields)

    async def show_form(self, form_id, title, fields):
        self.answers.append({"form": {"id": form_id, "title": title, "fields": fields}})

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))

    async def wait(self, **fields):
        self.waits.append(fields)

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, **fields):
        self.sent.append((channel_id, fields))


class EmbedCommandTests(unittest.TestCase):
    def setUp(self):
        _DRAFTS.clear()

    def test_builds_a_basic_card(self):
        self.assertEqual(
            build_embed_card({"title": "Welcome", "description": "Hello there", "colour": "8b5cf6"}),
            {"title": "Welcome", "text": "Hello there", "color": "#8b5cf6"},
        )

    def test_builds_a_card_with_a_field(self):
        card = build_embed_card({
            "title": "Rules",
            "field_name": "Be kind",
            "field_value": "Treat other members respectfully.",
        })
        self.assertEqual(
            card["fields"],
            [{"name": "Be kind", "value": "Treat other members respectfully."}],
        )
        self.assertEqual(card["color"], "#8b5cf6")

    def test_requires_title_and_content(self):
        with self.assertRaisesRegex(ValueError, "title"):
            build_embed_card({"description": "No title"})
        with self.assertRaisesRegex(ValueError, "description or at least one field"):
            build_embed_card({"title": "Empty"})

    def test_rejects_invalid_colour_and_partial_field(self):
        with self.assertRaisesRegex(ValueError, "hexadecimal"):
            build_embed_card({"title": "Title", "description": "Text", "colour": "purple"})
        with self.assertRaisesRegex(ValueError, "both field"):
            build_embed_card({"title": "Title", "description": "Text", "field_name": "Name"})

    def test_registers_compact_embed_wizard_handlers(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_embed_commands(bot)

        self.assertEqual([item["name"] for item in bot._definitions], ["embed"])
        self.assertIn(("command", "embed"), bot._handlers)
        for form_name in (
            "bixie_embed_title",
            "bixie_embed_description",
            "bixie_embed_title_edit",
            "bixie_embed_description_edit",
            "bixie_embed_colour",
            "bixie_embed_field_name",
            "bixie_embed_field_value",
        ):
            self.assertIn(("form", form_name), bot._handlers)
        self.assertIn(("button", "bixie_embed_action"), bot._handlers)

    def test_wizard_uses_a_single_small_input_then_shows_a_private_preview(self):
        import asyncio

        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_embed_commands(bot)

        start = FakeInteraction()
        asyncio.run(bot._handlers[("command", "embed")](start))
        first_form = start.answers[0]
        self.assertNotIn("private", first_form)
        self.assertEqual(len(first_form["form"]["fields"]), 1)
        self.assertEqual(first_form["form"]["fields"][0]["id"], "title")

        title = FakeInteraction(options={"title": "Welcome"})
        asyncio.run(bot._handlers[("form", "bixie_embed_title")](title))
        self.assertFalse(title.answers)
        self.assertIn("saved", title.replies[0][0].lower())
        continuation = title.replies[0][1]["buttons"][0]["id"]
        token = continuation.split(":")[1]
        self.assertTrue(token)

        open_description = FakeInteraction(argument=f"{token}:continue_description")
        asyncio.run(bot._handlers[("button", "bixie_embed_action")](open_description))
        description_form = open_description.answers[0]
        self.assertNotIn("private", description_form)
        self.assertEqual(len(description_form["form"]["fields"]), 1)
        self.assertTrue(description_form["form"]["fields"][0]["long"])

        description = FakeInteraction(
            options={"description": "Hello there"},
            argument=token,
        )
        asyncio.run(bot._handlers[("form", "bixie_embed_description")](description))
        preview = description.replies[0][1]
        self.assertTrue(preview["private"])
        self.assertEqual(preview["cards"][0]["title"], "Welcome")
        self.assertEqual(preview["cards"][0]["text"], "Hello there")
        self.assertEqual(len(preview["buttons"]), 6)

    def test_field_is_added_in_two_short_forms_and_publish_sends_the_card(self):
        import asyncio

        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.messages = FakeMessages()
        register_embed_commands(bot)

        title = FakeInteraction(options={"title": "Rules"})
        asyncio.run(bot._handlers[("form", "bixie_embed_title")](title))
        token = title.replies[0][1]["buttons"][0]["id"].split(":")[1]
        open_description = FakeInteraction(argument=f"{token}:continue_description")
        asyncio.run(bot._handlers[("button", "bixie_embed_action")](open_description))

        description = FakeInteraction(options={"description": ""}, argument=token)
        asyncio.run(bot._handlers[("form", "bixie_embed_description")](description))

        add_field = FakeInteraction(argument=f"{token}:add_field")
        asyncio.run(bot._handlers[("button", "bixie_embed_action")](add_field))
        field_name_form = add_field.answers[0]["form"]
        self.assertEqual(len(field_name_form["fields"]), 1)
        self.assertEqual(field_name_form["fields"][0]["id"], "field_name")

        field_name = FakeInteraction(options={"field_name": "Rules"}, argument=token)
        asyncio.run(bot._handlers[("form", "bixie_embed_field_name")](field_name))
        self.assertFalse(field_name.answers)
        self.assertIn("saved", field_name.replies[0][0].lower())
        open_field_value = FakeInteraction(argument=f"{token}:continue_field_value")
        asyncio.run(bot._handlers[("button", "bixie_embed_action")](open_field_value))
        field_value_form = open_field_value.answers[0]["form"]
        self.assertEqual(len(field_value_form["fields"]), 1)
        self.assertTrue(field_value_form["fields"][0]["long"])

        field_value = FakeInteraction(options={"field_value": "Be kind."}, argument=token)
        asyncio.run(bot._handlers[("form", "bixie_embed_field_value")](field_value))
        self.assertEqual(
            field_value.replies[0][1]["cards"][0]["fields"],
            [{"name": "Rules", "value": "Be kind."}],
        )

        publish = FakeInteraction(argument=f"{token}:publish")
        asyncio.run(bot._handlers[("button", "bixie_embed_action")](publish))
        self.assertEqual(
            bot.messages.sent,
            [("channel-1", {"cards": [{
                "title": "Rules",
                "color": "#8b5cf6",
                "fields": [{"name": "Rules", "value": "Be kind."}],
            }]})],
        )
        self.assertNotIn(token, _DRAFTS)
        self.assertTrue(publish.waits)
        self.assertEqual(publish.edits[-1][0], "Your card has been published.")

    def test_editing_a_field_clears_the_old_value_before_replacement(self):
        import asyncio
        import time

        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_embed_commands(bot)
        _DRAFTS["draft-token"] = {
            "created_at": time.monotonic(),
            "user_id": "user-1",
            "channel_id": "channel-1",
            "title": "Rules",
            "description": "Read this",
            "colour": "#8b5cf6",
            "field_name": "Old field",
            "field_value": "Old value",
        }

        edit = FakeInteraction(argument="draft-token:edit_field")
        asyncio.run(bot._handlers[("button", "bixie_embed_action")](edit))

        self.assertEqual(_DRAFTS["draft-token"]["field_name"], "")
        self.assertEqual(_DRAFTS["draft-token"]["field_value"], "")
        self.assertEqual(edit.answers[0]["form"]["fields"][0]["id"], "field_name")

    def test_draft_is_bound_to_the_person_and_channel_that_started_it(self):
        import asyncio

        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_embed_commands(bot)
        title = FakeInteraction(options={"title": "Welcome"})
        asyncio.run(bot._handlers[("form", "bixie_embed_title")](title))
        token = title.replies[0][1]["buttons"][0]["id"].split(":")[1]

        attacker = FakeInteraction(
            options={"description": "Not my draft"},
            argument=token,
            user_id="user-2",
        )
        asyncio.run(bot._handlers[("form", "bixie_embed_description")](attacker))
        self.assertIn("expired or belongs to someone else", attacker.replies[0][0])
        self.assertEqual(_DRAFTS[token]["description"], "")


if __name__ == "__main__":
    unittest.main()

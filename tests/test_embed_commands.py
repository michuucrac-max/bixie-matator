import unittest

from matador import Bot

from bixie_matator.commands.embeds import build_embed_card, register_embed_commands


class EmbedCommandTests(unittest.TestCase):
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

    def test_registers_embed_command_and_form_handler(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_embed_commands(bot)

        self.assertEqual([item["name"] for item in bot._definitions], ["embed"])
        self.assertIn(("command", "embed"), bot._handlers)
        self.assertIn(("form", "bixie_embed_create"), bot._handlers)


if __name__ == "__main__":
    unittest.main()

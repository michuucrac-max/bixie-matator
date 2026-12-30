import unittest

from matador import Bot

from bixie_matator.commands.core import register_core_commands


class CoreCommandTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        register_core_commands(self.bot)

    def test_starter_commands_are_unique_and_in_english(self):
        names = [definition["name"] for definition in self.bot._definitions]

        self.assertEqual(names, ["ping", "about", "help"])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            set(self.bot._handlers),
            {("command", "ping"), ("command", "about"), ("command", "help")},
        )

    def test_every_starter_command_has_a_specific_description(self):
        descriptions = [definition.get("about", "") for definition in self.bot._definitions]

        self.assertTrue(all(descriptions))
        self.assertIn("Check whether", descriptions[0])
        self.assertIn("About Bixie", descriptions[1])
        self.assertIn("Show the available", descriptions[2])

    def test_translated_legacy_names_are_not_registered(self):
        names = {definition["name"] for definition in self.bot._definitions}

        self.assertNotIn("acerca", names)
        self.assertNotIn("ayuda", names)


if __name__ == "__main__":
    unittest.main()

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

    def test_starter_commands_are_unique_and_in_spanish(self):
        names = [definition["name"] for definition in self.bot._definitions]

        self.assertEqual(names, ["ping", "acerca", "ayuda"])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            set(self.bot._handlers),
            {("command", "ping"), ("command", "acerca"), ("command", "ayuda")},
        )

    def test_every_starter_command_has_a_spanish_description(self):
        descriptions = [definition.get("about", "") for definition in self.bot._definitions]

        self.assertTrue(all(descriptions))
        self.assertIn("Comprueba", descriptions[0])
        self.assertIn("Conoce", descriptions[1])
        self.assertIn("Muestra", descriptions[2])

    def test_legacy_english_names_are_not_registered(self):
        names = {definition["name"] for definition in self.bot._definitions}

        self.assertNotIn("about", names)
        self.assertNotIn("help", names)


if __name__ == "__main__":
    unittest.main()

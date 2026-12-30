import unittest

from matador import Bot

from bixie_matator.commands.core import register_core_commands


class CoreCommandTests(unittest.TestCase):
    def test_starter_commands_are_registered_once(self):
        bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )

        register_core_commands(bot)

        names = [definition["name"] for definition in bot._definitions]
        self.assertEqual(names, ["ping", "about", "help"])
        self.assertEqual(len(names), len(set(names)))

    def test_every_starter_command_has_a_description(self):
        bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )

        register_core_commands(bot)

        self.assertTrue(
            all(definition.get("about") for definition in bot._definitions)
        )


if __name__ == "__main__":
    unittest.main()

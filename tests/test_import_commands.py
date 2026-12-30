import unittest

from matador import Bot

from bixie_matator.commands.imports import register_import_commands


class ImportCommandTests(unittest.TestCase):
    def test_registers_import_form_and_private_confirmation_buttons(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_import_commands(bot)

        self.assertEqual([item["name"] for item in bot._definitions], ["import"])
        self.assertEqual(
            set(bot._handlers),
            {
                ("command", "import"),
                ("form", "bixie_discord_import_form"),
                ("button", "bixie_import_confirm"),
                ("button", "bixie_import_cancel"),
            },
        )


if __name__ == "__main__":
    unittest.main()

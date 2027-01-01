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

    def test_starter_commands_are_unique_with_native_english_identifiers(self):
        names = [definition["name"] for definition in self.bot._definitions]

        self.assertEqual(names, ["ping", "about", "help"])
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(
            set(self.bot._handlers),
            {("command", "ping"), ("command", "about"), ("command", "help")},
        )

    def test_every_starter_command_has_a_specific_spanish_description(self):
        descriptions = [definition.get("about", "") for definition in self.bot._definitions]

        self.assertTrue(all(descriptions))
        self.assertIn("Comprueba si Bixie responde", descriptions[0])
        self.assertIn("Información sobre Bixie", descriptions[1])
        self.assertIn("Muestra los comandos", descriptions[2])

    def test_help_includes_new_role_setup_features(self):
        class Interaction:
            def __init__(self):
                self.replies = []

            async def reply(self, content, **fields):
                self.replies.append((content, fields))

        import asyncio

        interaction = Interaction()
        asyncio.run(self.bot._handlers[("command", "help")](interaction))
        help_text = interaction.replies[0][0]
        for command in (
            "/dashboard",
            "/community-setup",
            "/community-test",
            "/verification",
            "/voice-rooms",
            "/giveaway",
            "/automessage",
            "/anonymous",
            "/confess",
            "/babel",
            "/suggest",
            "/introduce",
            "/role-setup",
            "/autorole-add",
            "/autorole-remove",
            "/counter-setup",
            "/counter-remove",
        ):
            self.assertIn(command, help_text)

    def test_translated_legacy_names_are_not_registered(self):
        names = {definition["name"] for definition in self.bot._definitions}

        self.assertNotIn("acerca", names)
        self.assertNotIn("ayuda", names)


if __name__ == "__main__":
    unittest.main()

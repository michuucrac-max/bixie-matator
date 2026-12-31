import unittest

from matador import Bot

from bixie_matator.commands.utility import (
    format_uptime,
    register_utility_commands,
)


class UtilityCommandTests(unittest.TestCase):
    def test_uptime_formats_compact_units(self):
        self.assertEqual(format_uptime(0), "menos de un segundo")
        self.assertEqual(format_uptime(1), "1 segundo")
        self.assertEqual(format_uptime(61), "1 minuto, 1 segundo")
        self.assertEqual(format_uptime(3_661), "1 hora, 1 minuto, 1 segundo")
        self.assertEqual(format_uptime(86_400), "1 día")

    def test_negative_uptime_is_clamped(self):
        self.assertEqual(format_uptime(-10), "menos de un segundo")

    def test_utility_module_registers_status_once(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_utility_commands(bot)

        self.assertEqual(
            [definition["name"] for definition in bot._definitions],
            ["status", "server", "placeholders"],
        )
        self.assertEqual(set(bot._handlers), {("command", "status"), ("command", "server"), ("command", "placeholders")})


    def test_server_command_reports_only_cached_server_data_privately(self):
        from types import SimpleNamespace
        import asyncio

        class Cache:
            def server(self, server_id):
                self.requested = server_id
                return {
                    "name": "Test server",
                    "channels": [{"kind": "text"}, {"kind": "voice"}],
                    "roles": [{"id": "r1"}],
                    "members": [{"user": {"id": "u1"}}],
                }

        class Interaction:
            server_id = "server-1"
            data = {"server_id": "server-1"}

            def __init__(self):
                self.replies = []

            async def reply(self, content=None, **fields):
                self.replies.append((content, fields))

        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_utility_commands(bot)
        bot.cache = Cache()
        interaction = Interaction()
        asyncio.run(bot._handlers[("command", "server")](interaction))

        self.assertEqual(bot.cache.requested, "server-1")
        self.assertTrue(interaction.replies[0][1]["private"])
        self.assertIn("Test server", interaction.replies[0][0])
        self.assertIn("texto: 1", interaction.replies[0][0])
        self.assertIn("Miembros en caché: 1", interaction.replies[0][0])

    def test_placeholders_command_lists_only_supported_community_variables(self):
        import asyncio

        class Interaction:
            def __init__(self):
                self.replies = []

            async def reply(self, content=None, **fields):
                self.replies.append((content, fields))

        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_utility_commands(bot)
        interaction = Interaction()
        asyncio.run(bot._handlers[("command", "placeholders")](interaction))

        response = interaction.replies[0][0]
        self.assertIn("{user}", response)
        self.assertIn("{user_id}", response)
        self.assertIn("{server}", response)
        self.assertTrue(interaction.replies[0][1]["private"])


if __name__ == "__main__":
    unittest.main()

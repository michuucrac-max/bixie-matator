import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands.utility import (
    build_diagnostics_report,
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
            ["status", "diagnostics", "server", "placeholders"],
        )
        self.assertEqual(
            set(bot._handlers),
            {("command", "status"), ("command", "diagnostics"), ("command", "server"), ("command", "placeholders")},
        )


    def test_diagnostics_command_is_private_and_does_not_create_or_expose_state(self):
        with tempfile.TemporaryDirectory() as home, patch.dict(
            os.environ,
            {"MATATOR_HOME": home, "MATADOR_TOKEN": "must-never-appear"},
        ):
            bot = Bot("test-token", app="test-application", test_server="test-server")
            register_utility_commands(bot)
            bot.cache = SimpleNamespace(servers={
                "server-1": {
                    "id": "server-1",
                    "channels": [{"id": "channel-a"}, {"id": "channel-b"}],
                    "roles": [{"id": "role-a"}],
                    "members": [{"user": {"id": "member-a"}}],
                },
            })

            class Interaction:
                server_id = "server-1"
                data = {"server_id": "server-1"}

                def __init__(self):
                    self.replies = []

                async def reply(self, content=None, **fields):
                    self.replies.append((content, fields))

            interaction = Interaction()
            import asyncio
            asyncio.run(bot._handlers[("command", "diagnostics")](interaction))

            report, fields = interaction.replies[0]
            self.assertTrue(fields["private"])
            self.assertIn("Diagnóstico de Matator", report)
            self.assertIn("Gateway cache: disponible", report)
            self.assertIn("Servidor actual: cargado", report)
            self.assertIn("canales 2", report)
            self.assertIn("roles 1", report)
            self.assertIn("miembros 1", report)
            self.assertIn("preparado; se inicializa", report)
            self.assertNotIn("must-never-appear", report)
            self.assertNotIn("server-1", report)
            self.assertNotIn(home, report)
            self.assertFalse((Path(home) / ".state").exists())

    def test_diagnostics_report_handles_missing_gateway_cache(self):
        report = build_diagnostics_report(SimpleNamespace(cache=None))
        self.assertIn("Gateway cache: no disponible", report)
        self.assertIn("Servidores en caché: no disponible", report)
        self.assertIn("Servidor actual: no disponible", report)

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

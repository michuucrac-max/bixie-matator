import unittest

from matador import Bot

from bixie_matator.commands.utility import (
    format_uptime,
    register_utility_commands,
)


class UtilityCommandTests(unittest.TestCase):
    def test_uptime_formats_compact_units(self):
        self.assertEqual(format_uptime(0), "less than a second")
        self.assertEqual(format_uptime(1), "1 second")
        self.assertEqual(format_uptime(61), "1 minute, 1 second")
        self.assertEqual(format_uptime(3_661), "1 hour, 1 minute, 1 second")
        self.assertEqual(format_uptime(86_400), "1 day")

    def test_negative_uptime_is_clamped(self):
        self.assertEqual(format_uptime(-10), "less than a second")

    def test_utility_module_registers_status_once(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_utility_commands(bot)

        self.assertEqual(
            [definition["name"] for definition in bot._definitions],
            ["status", "server", "placeholders"],
        )
        self.assertEqual(set(bot._handlers), {("command", "status"), ("command", "server"), ("command", "placeholders")})


if __name__ == "__main__":
    unittest.main()

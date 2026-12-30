import unittest

from bixie_matator.config import Settings


class SettingsTests(unittest.TestCase):
    def test_test_server_allows_development_registration(self):
        settings = Settings.from_env(
            {
                "MATADOR_TOKEN": "test-token",
                "MATADOR_TEST_SERVER_ID": "server-123",
            }
        )

        self.assertEqual(settings.token, "test-token")
        self.assertEqual(settings.test_server_id, "server-123")
        self.assertFalse(settings.allow_global_commands)

    def test_global_registration_requires_explicit_opt_in(self):
        with self.assertRaisesRegex(ValueError, "MATADOR_TEST_SERVER_ID"):
            Settings.from_env({"MATADOR_TOKEN": "test-token"})

    def test_explicit_global_registration_is_accepted(self):
        settings = Settings.from_env(
            {
                "MATADOR_TOKEN": "test-token",
                "MATADOR_ALLOW_GLOBAL_COMMANDS": "true",
            }
        )

        self.assertIsNone(settings.test_server_id)
        self.assertTrue(settings.allow_global_commands)

    def test_test_server_takes_precedence_over_global_flag(self):
        settings = Settings.from_env(
            {
                "MATADOR_TOKEN": "test-token",
                "MATADOR_TEST_SERVER_ID": "server-123",
                "MATADOR_ALLOW_GLOBAL_COMMANDS": "true",
            }
        )

        self.assertEqual(settings.test_server_id, "server-123")

    def test_token_is_required(self):
        with self.assertRaisesRegex(ValueError, "MATADOR_TOKEN"):
            Settings.from_env({"MATADOR_TEST_SERVER_ID": "server-123"})


if __name__ == "__main__":
    unittest.main()

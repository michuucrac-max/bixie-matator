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

    def test_default_rotating_statuses_are_enabled(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
        })

        self.assertGreaterEqual(len(settings.rotating_statuses), 3)
        self.assertEqual(settings.status_rotation_interval, 30)

    def test_legacy_five_status_environment_is_migrated_to_new_defaults(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_ROTATING_STATUSES": (
                "keeping your community cosy ✨ | "
                "try /help to see what I can do | "
                "watching over the server 🐾 | "
                "making Matator a little brighter 💜 | "
                "powered by Bixie"
            ),
            "MATATOR_STATUS_INTERVAL": "60",
        })

        self.assertEqual(len(settings.rotating_statuses), 11)
        self.assertEqual(settings.status_rotation_interval, 30)

    def test_profile_banner_url_is_read_from_bixie_process_environment(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "BIXIE_MATATOR_PROFILE_BANNER_URL": "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?signature=valid",
        })
        self.assertEqual(
            settings.profile_banner_url,
            "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?signature=valid",
        )

    def test_rotating_statuses_can_be_customised_from_environment(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_ROTATING_STATUSES": "Hello Matator | Playing with Bixie | Hello Matator",
            "MATATOR_STATUS_INTERVAL": "90",
        })

        self.assertEqual(
            settings.rotating_statuses,
            ("Hello Matator", "Playing with Bixie"),
        )
        self.assertEqual(settings.status_rotation_interval, 90)

    def test_rotating_statuses_can_be_disabled(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_ROTATING_STATUSES": "off",
        })

        self.assertEqual(settings.rotating_statuses, ())

    def test_status_interval_is_clamped_and_invalid_values_use_default(self):
        low = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_STATUS_INTERVAL": "1",
        })
        invalid = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_STATUS_INTERVAL": "not-a-number",
        })

        self.assertEqual(low.status_rotation_interval, 15)
        self.assertEqual(invalid.status_rotation_interval, 30)

    def test_web_dashboard_uses_matator_app_id_and_can_be_enabled(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_APP_ID": "oauth-client",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_DASHBOARD_URL": "https://matator.example.com/",
        })
        self.assertTrue(settings.dashboard_enabled)
        self.assertEqual(settings.dashboard_oauth_client_id, "oauth-client")
        self.assertEqual(settings.dashboard_base_url, "https://matator.example.com")
        self.assertEqual(settings.dashboard_port, 10000)

    def test_web_dashboard_stays_disabled_without_public_url(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
        })
        self.assertFalse(settings.dashboard_enabled)

    def test_web_dashboard_reads_environment_port_and_optional_oauth_secret(self):
        settings = Settings.from_env({
            "MATADOR_TOKEN": "test-token",
            "MATADOR_TEST_SERVER_ID": "server-123",
            "MATATOR_DASHBOARD_URL": "http://localhost:10000",
            "MATATOR_DASHBOARD_OAUTH_CLIENT_ID": "client",
            "MATATOR_DASHBOARD_OAUTH_CLIENT_SECRET": "secret",
            "PORT": "12345",
        })
        self.assertEqual(settings.dashboard_port, 12345)
        self.assertEqual(settings.dashboard_oauth_client_secret, "secret")

    def test_token_is_required(self):
        with self.assertRaisesRegex(ValueError, "MATADOR_TOKEN"):
            Settings.from_env({"MATADOR_TEST_SERVER_ID": "server-123"})


if __name__ == "__main__":
    unittest.main()

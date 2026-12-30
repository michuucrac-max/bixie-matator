import unittest

from matador import Bot

from bixie_matator.commands import register_all_commands


class CommandRegistryTests(unittest.TestCase):
    def setUp(self):
        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        register_all_commands(self.bot)

    def test_all_command_modules_register_a_unique_catalogue(self):
        names = [definition["name"] for definition in self.bot._definitions]

        self.assertEqual(
            names,
            [
                "ping", "about", "help",
                "welcome-setup", "welcome-disable", "farewell-setup", "farewell-disable",
                "verification-setup", "verification-disable",
                "suggestion-setup", "suggestion-disable", "suggest", "suggestion-review",
                "introduction-setup", "introduction-disable", "introduce",
                "community-poll", "community-event", "community-announce", "community-status",
                "status", "embed",
                "role-create", "role-rename", "role-delete",
                "role-assign", "role-remove",
                "role-setup", "autorole-add", "autorole-remove", "autorole-list",
                "counter-setup", "counter-remove", "import",
            ],
        )
        self.assertEqual(len(names), len(set(names)))

    def test_every_command_and_component_has_one_handler(self):
        expected = {
            ("command", "ping"),
            ("command", "about"),
            ("command", "help"),
            ("command", "welcome-setup"),
            ("command", "welcome-disable"),
            ("command", "farewell-setup"),
            ("command", "farewell-disable"),
            ("command", "verification-setup"),
            ("command", "verification-disable"),
            ("command", "suggestion-setup"),
            ("command", "suggestion-disable"),
            ("command", "suggest"),
            ("command", "suggestion-review"),
            ("command", "introduction-setup"),
            ("command", "introduction-disable"),
            ("command", "introduce"),
            ("command", "community-poll"),
            ("command", "community-event"),
            ("command", "community-announce"),
            ("command", "community-status"),
            ("command", "status"),
            ("command", "embed"),
            ("command", "role-create"),
            ("command", "role-rename"),
            ("command", "role-delete"),
            ("command", "role-assign"),
            ("command", "role-remove"),
            ("command", "role-setup"),
            ("command", "autorole-add"),
            ("command", "autorole-remove"),
            ("command", "autorole-list"),
            ("command", "counter-setup"),
            ("command", "counter-remove"),
            ("command", "import"),
            ("button", "bixie_community_verify"),
            ("form", "bixie_verification_rules"),
            ("form", "bixie_suggestion_submit"),
            ("button", "bixie_suggestion_vote"),
            ("form", "bixie_introduction_submit"),
            ("menu", "bixie_role_setup_pick"),
            ("button", "bixie_role_setup_page"),
            ("button", "bixie_role_setup_cancel"),
            ("button", "bixie_role_setup_action"),
            ("form", "bixie_role_setup_emoji"),
            ("form", "bixie_embed_title"),
            ("form", "bixie_embed_description"),
            ("form", "bixie_embed_title_edit"),
            ("form", "bixie_embed_description_edit"),
            ("form", "bixie_embed_colour"),
            ("form", "bixie_embed_field_name"),
            ("form", "bixie_embed_field_value"),
            ("button", "bixie_embed_action"),
            ("form", "bixie_discord_import_form"),
            ("button", "bixie_import_confirm"),
            ("button", "bixie_import_cancel"),
        }
        self.assertEqual(set(self.bot._handlers), expected)
        self.assertEqual(len(self.bot._handlers), len(expected))

    def test_status_is_a_matator_native_command(self):
        status = next(
            definition for definition in self.bot._definitions
            if definition["name"] == "status"
        )
        self.assertIn("Matador", status["about"])


if __name__ == "__main__":
    unittest.main()

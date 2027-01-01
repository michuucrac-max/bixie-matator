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
                "ping", "about", "help", "experience", "rankup", "rank", "leaderboard", "profile", "dashboard", "tools", "social", "security", "security-config", "security-toggle", "mod", "report", "autoreact",
                "community-setup", "verification", "community-test", "community", "anonymous", "confess", "suggest", "introduce", "birthday",
                "status", "diagnostics", "server", "placeholders", "upload-file", "emoji", "invite", "invites", "embed",
                "role-create", "role-rename", "role-delete",
                "role-assign", "role-remove", "roles",
                "role-setup", "interactionrole", "autorole-add", "autorole-remove", "autorole-list",
                "counter", "counter-setup", "counter-remove", "channel-permissions", "role-schedule", "channel-template", "role-template", "import",  "bridge", "ticket", "economy", "voice-rooms", "voice", "giveaway", "automessage", "babel", "purge", "purgeall",
            ],
        )
        self.assertEqual(len(names), len(set(names)))

    def test_registered_command_choice_lists_never_exceed_matator_limit(self):
        for definition in self.bot._definitions:
            for option in definition.get("options", []):
                choices = option.get("choices", [])
                self.assertLessEqual(
                    len(choices),
                    25,
                    f"{definition['name']}.{option.get('name')} has {len(choices)} choices",
                )

    def test_discord_style_action_choices_are_registered(self):
        definitions = {item["name"]: item for item in self.bot._definitions}
        def choices(command, option="action"):
            record = next(item for item in definitions[command].get("options", []) if item.get("name") == option)
            return record.get("choices", [])

        self.assertEqual(choices("autoreact"), ["add", "remove", "list"])
        self.assertEqual(choices("rankup"), ["enable", "disable", "status"])
        self.assertEqual(choices("experience"), ["status", "enable", "disable", "set-channel", "clear-channel", "add-reward", "remove-reward", "list-rewards"])
        self.assertEqual(choices("ticket"), ["open", "close", "status"])
        self.assertEqual(choices("bridge"), ["setup", "status", "disconnect"])
        self.assertEqual(choices("role-schedule"), ["add", "remove", "list", "cancel"])
        self.assertEqual(choices("counter"), ["create", "edit", "list", "delete", "refresh"])
        self.assertEqual(choices("economy"), ["balance", "work", "daily", "inventory", "shop", "buy", "history", "grant"])
        self.assertEqual(choices("channel-permissions"), ["list", "status", "set", "private", "allow-role", "remove-role", "public", "sync-category", "unsync-category"])
        self.assertEqual(choices("community"), ["test"])
        self.assertEqual(choices("verification"), ["setup", "status", "panel", "disable"])
        self.assertEqual(choices("voice-rooms"), ["setup", "status", "disable", "invite", "remove-member", "delete"])
        self.assertEqual(choices("voice"), ["join", "leave", "status"])
        self.assertEqual(choices("giveaway"), ["start", "end", "list"])
        self.assertEqual(choices("automessage"), ["add", "edit", "remove", "list"])
        self.assertEqual(choices("babel", "shape"), ["sheet", "heart", "circle", "puppy", "flower"])
        self.assertEqual(choices("emoji"), ["list", "add", "delete"])
        self.assertEqual(choices("channel-template", "template"), ["minimal", "community", "gaming", "support-public"])
        self.assertEqual(choices("role-template", "template"), ["minimal", "community", "creator"])

    def test_every_command_and_component_has_one_handler(self):
        expected = {
            ("command", "ping"),
            ("command", "about"),
            ("command", "help"),
            ("command", "experience"),
            ("command", "rankup"),
            ("command", "rank"),
            ("command", "leaderboard"),
            ("command", "profile"),
            ("command", "dashboard"),
            ("command", "tools"),
            ("command", "social"),
            ("command", "security"),
            ("command", "security-config"),
            ("command", "security-toggle"),
            ("command", "mod"),
            ("command", "report"),
            ("command", "purge"),
            ("command", "purgeall"),
            ("command", "autoreact"),
            ("command", "community-setup"),
            ("command", "community-test"),
            ("command", "community"),
            ("command", "anonymous"),
            ("command", "confess"),
            ("command", "verification"),
            ("command", "suggest"),
            ("command", "introduce"),
            ("command", "birthday"),
            ("command", "status"),
            ("command", "diagnostics"),
            ("command", "server"),
            ("command", "placeholders"),
            ("command", "upload-file"),
            ("command", "emoji"),
            ("command", "invite"),
            ("command", "invites"),
            ("command", "embed"),
            ("command", "role-create"),
            ("command", "role-rename"),
            ("command", "role-delete"),
            ("command", "role-assign"),
            ("command", "role-remove"),
            ("command", "roles"),
            ("command", "role-setup"),
            ("command", "interactionrole"),
            ("command", "channel-permissions"),
            ("command", "role-schedule"),
            ("command", "channel-template"),
            ("command", "role-template"),
            ("command", "autorole-add"),
            ("command", "autorole-remove"),
            ("command", "autorole-list"),
            ("command", "counter"),
            ("command", "counter-setup"),
            ("command", "counter-remove"),
            ("command", "import"),
            ("command", "bridge"),
            ("command", "voice-rooms"),
            ("command", "voice"),
            ("command", "giveaway"),
            ("command", "automessage"),
            ("command", "babel"),
            ("button", "bixie_giveaway_join"),
            ("command", "ticket"),
            ("command", "economy"),
            ("menu", "bixie_dashboard_section"),
            ("menu", "bixie_dashboard_roles_pick"),
            ("menu", "bixie_dashboard_roles_action"),
            ("menu", "bixie_dashboard_roles_confirm"),
            ("form", "bixie_dashboard_role_create"),
            ("form", "bixie_dashboard_role_rename"),
            ("menu", "bixie_dashboard_experience_action"),
            ("menu", "bixie_dashboard_experience_channel"),
            ("menu", "bixie_dashboard_security_action"),
            ("menu", "bixie_dashboard_security_channel"),
            ("menu", "bixie_dashboard_autoreact_action"),
            ("menu", "bixie_dashboard_autoreact_channel"),
            ("menu", "bixie_dashboard_autoreact_remove"),
            ("menu", "bixie_dashboard_templates_pick"),
            ("menu", "bixie_dashboard_templates_action"),
            ("menu", "bixie_dashboard_invites_action"),
            ("menu", "bixie_dashboard_birthday_action"),
            ("menu", "bixie_dashboard_birthday_channel"),
            ("form", "bixie_dashboard_birthday_date"),
            ("form", "bixie_dashboard_birthday_timezone"),
            ("menu", "bixie_dashboard_schedule_action"),
            ("menu", "bixie_dashboard_schedule_role"),
            ("menu", "bixie_dashboard_schedule_cancel"),
            ("form", "bixie_dashboard_schedule_member"),
            ("menu", "bixie_dashboard_bridge_action"),
            ("menu", "bixie_dashboard_bridge_confirm"),
            ("form", "bixie_dashboard_bridge_config"),
            ("menu", "bixie_dashboard_tools_action"),
            ("form", "bixie_dashboard_tools_emoji_add"),
            ("menu", "bixie_dashboard_tools_emoji_pick"),
            ("menu", "bixie_dashboard_tools_emoji_confirm"),
            ("menu", "bixie_dashboard_tools_upload_channel"),
            ("menu", "bixie_dashboard_social_action"),
            ("menu", "bixie_dashboard_server_action"),
            ("form", "bixie_dashboard_social_member"),
            ("menu", "bixie_dashboard_ticket_action"),
            ("menu", "bixie_dashboard_ticket_roles"),
            ("menu", "bixie_dashboard_ticket_log"),
            ("menu", "bixie_dashboard_ticket_panel_channel"),
            ("menu", "bixie_ticket_public_type"),
            ("form", "bixie_ticket_public_open"),
            ("button", "bixie_ticket_close"),
            ("menu", "bixie_dashboard_ticket_close"),
            ("menu", "bixie_dashboard_ticket_confirm"),
            ("form", "bixie_dashboard_ticket_open"),
            ("menu", "bixie_dashboard_economy_action"),
            ("form", "bixie_dashboard_economy_config"),
            ("form", "bixie_dashboard_economy_add"),
            ("menu", "bixie_dashboard_economy_remove"),
            ("form", "bixie_dashboard_autoreact_add"),
            ("menu", "bixie_channel_pick"),
            ("menu", "bixie_channel_target"),
            ("menu", "bixie_channel_action"),
            ("menu", "bixie_channel_permission"),
            ("menu", "bixie_channel_mode"),
            ("command", "dashboard"),
            ("menu", "bixie_counter_setup_kind"),
            ("menu", "bixie_counter_setup_mode"),
            ("menu", "bixie_counter_setup_channel"),
            ("menu", "bixie_community_section"),
            ("menu", "bixie_community_navigation"),
            ("menu", "bixie_community_channel"),
            ("menu", "bixie_community_role"),
            ("menu", "bixie_community_method"),
            ("menu", "bixie_community_panel_manage"),
            ("menu", "bixie_community_panel_action"),
            ("menu", "bixie_community_verify"),
            ("menu", "bixie_community_captcha_choice"),
            ("menu", "bixie_suggestion_vote"),
            ("menu", "bixie_suggestion_review"),
            ("menu", "bixie_role_setup_pick"),
            ("menu", "bixie_role_setup_page"),
            ("menu", "bixie_role_setup_cancel"),
            ("menu", "bixie_role_setup_action"),
            ("menu", "bixie_embed_publish"),
            ("menu", "bixie_import_decision"),
            ("menu", "bixie_voice_room_create"),
        }
        self.assertEqual(set(self.bot._handlers), expected)
        self.assertEqual(len(self.bot._handlers), len(expected))
        self.assertEqual({kind for kind, _ in self.bot._handlers if kind == "button"}, {"button"})
        self.assertEqual(
            sum(kind == "form" for kind, _ in self.bot._handlers),
            13,
        )

    def test_status_is_a_matator_native_command(self):
        status = next(
            definition for definition in self.bot._definitions
            if definition["name"] == "status"
        )
        self.assertIn("Matator", status["about"])


if __name__ == "__main__":
    unittest.main()

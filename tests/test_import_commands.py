import copy
import unittest

from matador import Bot

from bixie_matator.commands.imports import (
    _destination_server,
    _snapshot_digest,
    register_import_commands,
)


class ImportCommandTests(unittest.TestCase):
    def test_snapshot_digest_ignores_channel_permissions_but_detects_imported_changes(self):
        first = {
            "guild": {"id": "server-1", "name": "Bixie's Heaven"},
            "everyone_permissions": "1024",
            "roles": [
                {
                    "id": "role-b",
                    "name": "Staff",
                    "permissions": "8",
                    "colour": 255,
                    "position": 1,
                    "managed": False,
                    "hoist": False,
                    "mentionable": False,
                },
                {
                    "id": "role-a",
                    "name": "Members",
                    "permissions": "0",
                    "colour": 0,
                    "position": 1,
                    "managed": False,
                    "hoist": True,
                    "mentionable": True,
                },
            ],
            "channels": [
                {
                    "id": "channel-b",
                    "name": "general",
                    "type": 0,
                    "parent_id": "category-1",
                    "position": 2,
                    "topic": "A topic not imported into Matator",
                    "overwrites": [
                        {"id": "role-b", "type": 0, "allow": "1024", "deny": "0"},
                        {"id": "server-1", "type": 0, "allow": "0", "deny": "1024"},
                    ],
                },
                {
                    "id": "category-1",
                    "name": "Community",
                    "type": 4,
                    "parent_id": None,
                    "position": 1,
                    "overwrites": [],
                },
            ],
        }

        reordered = copy.deepcopy(first)
        reordered["roles"].reverse()
        reordered["channels"].reverse()
        reordered["channels"][1]["overwrites"].reverse()
        # Metadata not used by the importer must not invalidate a preview.
        reordered["guild"]["name"] = "A renamed preview label"
        reordered["channels"][1]["topic"] = "A changed topic"

        changed = copy.deepcopy(first)
        changed["channels"][0]["overwrites"][0]["allow"] = "2048"

        changed_role = copy.deepcopy(first)
        changed_role["roles"][0]["colour"] = 65280

        self.assertEqual(_snapshot_digest(first), _snapshot_digest(reordered))
        # Channel overwrites and the @everyone baseline are intentionally not imported.
        self.assertEqual(_snapshot_digest(first), _snapshot_digest(changed))
        changed_baseline = copy.deepcopy(first)
        changed_baseline["everyone_permissions"] = "0"
        self.assertEqual(_snapshot_digest(first), _snapshot_digest(changed_baseline))
        # Role permission and colour changes still affect the import preview.
        changed_role["roles"][0]["permissions"] = "16"
        self.assertNotEqual(_snapshot_digest(first), _snapshot_digest(changed_role))
        changed_role_colour = copy.deepcopy(first)
        changed_role_colour["roles"][0]["colour"] = 65280
        self.assertNotEqual(_snapshot_digest(first), _snapshot_digest(changed_role_colour))

    def test_destination_server_uses_matador_interaction_server_id(self):
        class Interaction:
            server_id = "1578155596480249927"
            data = {"permissions": 1}
            replies = []

            async def reply(self, *args, **kwargs):
                self.replies.append((args, kwargs))

        interaction = Interaction()
        server_id = __import__("asyncio").run(_destination_server(interaction))

        self.assertEqual(server_id, "1578155596480249927")
        self.assertEqual(interaction.replies, [])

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

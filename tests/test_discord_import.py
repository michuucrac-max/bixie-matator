import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from bixie_matator.discord_import import (
    DiscordImportError,
    _cached_server,
    discord_colour_to_matator,
    import_discord_structure,
    matator_channel_kind,
    translate_discord_permissions,
)


class FakeCache:
    def __init__(self, server):
        self._server = server

    def server(self, server_id):
        return self._server if server_id == "destination-server" else None


class FakeRoles:
    def __init__(self):
        self.created = []
        self.updated = []
        self.reorders = []

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))
        return {"id": f"mat-role-{len(self.created)}"}

    async def edit(self, server_id, role_id, **fields):
        self.updated.append((server_id, role_id, fields))

    async def reorder(self, server_id, body=None, **fields):
        self.reorders.append((server_id, body if body is not None else fields))


class FakeChannels:
    def __init__(self, *, fail_default_overwrite=False):
        self.created = []
        self.updated = []
        self.overwrites = []
        self.deleted = []
        self.reorders = []
        self.fail_default_overwrite = fail_default_overwrite

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))
        return {"id": f"mat-channel-{len(self.created)}"}

    async def edit(self, channel_id, **fields):
        self.updated.append((channel_id, fields))

    async def set_overwrite(self, channel_id, target_id, **fields):
        if self.fail_default_overwrite and target_id == "destination-server":
            raise RuntimeError("default role overwrite rejected")
        self.overwrites.append((channel_id, target_id, fields))

    async def delete(self, channel_id):
        self.deleted.append(channel_id)

    async def reorder(self, server_id, body=None, **fields):
        self.reorders.append((server_id, body if body is not None else fields))


class FakeBot:
    def __init__(
        self,
        *,
        roles=None,
        channels=None,
        fail_default_overwrite=False,
    ):
        self.roles = FakeRoles()
        self.channels = FakeChannels(fail_default_overwrite=fail_default_overwrite)
        self.cache = FakeCache({
            "roles": list(roles or []),
            "channels": list(channels or []),
        })


def make_snapshot(*, roles=None, channels=None, everyone_permissions="0"):
    source_guild_id = "12345678901234567"
    return {
        "verified": {
            "invite_guild_matches": True,
            "bixie_is_member": True,
            "bixie_has_administrator": True,
        },
        "guild": {"id": source_guild_id, "name": "Source community"},
        "everyone_permissions": str(everyone_permissions),
        "roles": [
            {
                "id": source_guild_id,
                "name": "@everyone",
                "permissions": "0",
                "colour": 0,
                "position": 0,
            },
            *(roles or []),
        ],
        "channels": channels or [],
    }


class DiscordImportTranslationTests(unittest.TestCase):
    def test_cached_server_lookup_explains_legacy_sdk_without_cache(self):
        class LegacyBot:
            pass

        with self.assertRaisesRegex(DiscordImportError, "matador-chat>=0.5.0,<0.6.0"):
            _cached_server(LegacyBot(), "destination-server")

    def test_cached_server_lookup_matches_numeric_gateway_ids(self):
        class NumericKeyCache:
            servers = {
                1578155596480249927: {
                    "id": 1578155596480249927,
                    "roles": [{"id": "role-1"}],
                    "channels": [{"id": "channel-1"}],
                }
            }

            def server(self, server_id):
                return self.servers.get(server_id)

        class BotWithNumericCache:
            cache = NumericKeyCache()

        server = _cached_server(BotWithNumericCache(), "1578155596480249927")
        self.assertEqual(server["id"], 1578155596480249927)
        self.assertEqual(server["roles"][0]["id"], "role-1")
        self.assertEqual(server["channels"][0]["id"], "channel-1")

    def test_cached_server_lookup_fails_closed_when_gateway_lists_are_missing(self):
        class IncompleteCache:
            def server(self, server_id):
                return {"id": server_id}

            servers = {}

        class BotWithIncompleteCache:
            cache = IncompleteCache()

        from bixie_matator.discord_import import DiscordImportError
        with self.assertRaises(DiscordImportError):
            _cached_server(BotWithIncompleteCache(), "destination-server")

    def test_maps_known_permission_bits_and_counts_unmapped_bits(self):
        source = (1 << 3) | (1 << 28) | (1 << 10) | (1 << 12)
        translated, unsupported = translate_discord_permissions(str(source))

        expected = (1 << 0) | (1 << 2) | (1 << 10)
        self.assertEqual(translated, expected)
        self.assertEqual(unsupported, 1)

    def test_converts_decimal_rgb_to_matator_hex_colours(self):
        self.assertIsNone(discord_colour_to_matator(0))
        self.assertEqual(discord_colour_to_matator(0xFF0000), "#FF0000")
        self.assertEqual(discord_colour_to_matator(0x123456), "#123456")

    def test_maps_supported_discord_channel_types(self):
        self.assertEqual(matator_channel_kind(0), "text")
        self.assertEqual(matator_channel_kind(4), "category")
        self.assertEqual(matator_channel_kind(13), "stage")
        self.assertEqual(matator_channel_kind(16), "forum")
        self.assertIsNone(matator_channel_kind(11))

    def test_first_import_reorders_roles_and_channels_and_sets_category_parent(self):
        bot = FakeBot(
            channels=[{
                "id": "existing-channel",
                "name": "old-room",
                "kind": "text",
                "position": 0,
                "parent_id": None,
            }]
        )
        source_guild_id = "12345678901234567"
        snapshot = make_snapshot(
            roles=[
                {
                    "id": "source-role-low",
                    "name": "Members",
                    "permissions": "0",
                    "colour": 0,
                    "position": 1,
                    "managed": False,
                },
                {
                    "id": "source-role-high",
                    "name": "Moderators",
                    "permissions": str(1 << 28),
                    "colour": 0xFF0000,
                    "position": 10,
                    "managed": False,
                },
            ],
            channels=[
                {
                    "id": "source-category",
                    "name": "Staff",
                    "type": 4,
                    "parent_id": None,
                    "position": 0,
                    "overwrites": [
                        {
                            "id": source_guild_id,
                            "type": 0,
                            "allow": "0",
                            "deny": str(1 << 10),
                        },
                        {
                            "id": "source-role-high",
                            "type": 0,
                            "allow": str(1 << 10),
                            "deny": "0",
                        },
                    ],
                },
                {
                    "id": "source-private-room",
                    "name": "staff-chat",
                    "type": 0,
                    "parent_id": "source-category",
                    "position": 1,
                    "overwrites": [],
                },
            ],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["roles_created"], 2)
        self.assertEqual(report["roles_reordered"], 1)
        self.assertEqual(report["channels_created"], 2)
        self.assertEqual(report["categories_created"], 1)
        self.assertEqual(report["channels_reordered"], 1)
        self.assertEqual(report["channels_without_parent"], 0)
        self.assertEqual(bot.roles.created[1][1]["color"], "#FF0000")
        role_order = bot.roles.reorders[0][1]
        self.assertEqual(role_order, ["mat-role-2", "mat-role-1"])
        self.assertTrue(all("parent_id" not in fields for _, fields in bot.channels.created))
        channel_order = bot.channels.reorders[0][1]
        self.assertEqual(
            channel_order,
            [
                {"id": "existing-channel", "parent_id": None},
                {"id": "mat-channel-1", "parent_id": None},
                {"id": "mat-channel-2", "parent_id": "mat-channel-1"},
            ],
        )

    def test_existing_roles_are_updated_not_duplicated_and_default_role_keeps_its_slot(self):
        destination_roles = [
            {"id": "destination-server", "name": "@everyone", "permissions": "0", "position": 0},
            {"id": "role-low", "name": "Members", "permissions": "0", "position": 1},
            {"id": "role-high", "name": "Moderators", "permissions": "4", "position": 2},
            {"id": "role-other", "name": "Other", "permissions": "0", "position": 3},
        ]
        bot = FakeBot(roles=destination_roles)
        snapshot = make_snapshot(
            roles=[
                {
                    "id": "source-role-low",
                    "name": "Members",
                    "permissions": "0",
                    "colour": 0,
                    "position": 1,
                    "managed": False,
                },
                {
                    "id": "source-role-high",
                    "name": "Moderators",
                    "permissions": str(1 << 28),
                    "colour": 0xFF0000,
                    "position": 10,
                    "managed": False,
                },
            ],
            channels=[],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["roles_created"], 0)
        self.assertEqual(report["roles_updated"], 2)
        self.assertEqual(report["roles_missing"], 0)
        self.assertEqual(len(bot.roles.created), 0)
        self.assertEqual(len(bot.roles.updated), 2)
        self.assertEqual(
            bot.roles.reorders[0][1],
            ["role-high", "role-low", "role-other"],
        )

    def test_reconciliation_adopts_existing_roles_and_does_not_create_unmatched_roles(self):
        destination_roles = [
            {"id": "existing-role-a", "name": "Members", "permissions": "0", "position": 1},
            {"id": "existing-role-b", "name": "Moderators", "permissions": "4", "position": 2},
        ]
        bot = FakeBot(roles=destination_roles)
        snapshot = make_snapshot(
            roles=[
                {
                    "id": "source-role-a",
                    "name": "Members",
                    "permissions": "0",
                    "colour": 0,
                    "position": 1,
                    "managed": False,
                },
                {
                    "id": "source-role-b",
                    "name": "Moderators",
                    "permissions": str(1 << 28),
                    "colour": 0xFF0000,
                    "position": 10,
                    "managed": False,
                },
                {
                    "id": "source-role-c",
                    "name": "Missing role",
                    "permissions": "0",
                    "colour": 0,
                    "position": 20,
                    "managed": False,
                },
            ],
            channels=[],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["roles_created"], 0)
        self.assertEqual(report["roles_updated"], 2)
        self.assertEqual(report["roles_missing"], 1)
        self.assertEqual(bot.roles.created, [])

    def test_member_specific_access_is_skipped_but_channel_is_kept_private_by_default(self):
        bot = FakeBot()
        snapshot = make_snapshot(
            everyone_permissions=str(1 << 10),
            channels=[{
                "id": "member-private-room",
                "name": "private",
                "type": 0,
                "parent_id": None,
                "position": 0,
                "overwrites": [
                    {"id": "member-1", "type": 1, "allow": "0", "deny": str(1 << 10)}
                ],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(report["channels_rejected_for_access_rules"], 0)
        self.assertEqual(report["member_overwrites_skipped"], 1)
        self.assertEqual(bot.channels.deleted, [])
        self.assertEqual(bot.channels.overwrites[0][2]["allow"], "0")
        self.assertEqual(bot.channels.overwrites[0][2]["deny"], str(1 << 10))

    def test_member_specific_exception_cannot_be_overridden_by_role_channel_allow(self):
        bot = FakeBot()
        source_guild_id = "12345678901234567"
        view_channel = 1 << 10
        snapshot = make_snapshot(
            everyone_permissions=str(view_channel),
            roles=[{
                "id": "source-staff",
                "name": "Staff",
                "permissions": "0",
                "colour": 0,
                "position": 1,
                "managed": False,
            }],
            channels=[{
                "id": "member-private-room",
                "name": "staff-room",
                "type": 0,
                "parent_id": None,
                "position": 0,
                "overwrites": [
                    {
                        "id": "source-staff",
                        "type": 0,
                        "allow": str(view_channel),
                        "deny": "0",
                    },
                    {
                        "id": "member-1",
                        "type": 1,
                        "allow": "0",
                        "deny": str(view_channel),
                    },
                ],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(report["member_overwrites_skipped"], 1)
        self.assertEqual(bot.channels.deleted, [])
        everyone = next(item for item in bot.channels.overwrites if item[1] == "destination-server")
        staff = next(item for item in bot.channels.overwrites if item[1] == "mat-role-1")
        self.assertEqual(everyone[2]["deny"], str(view_channel))
        self.assertEqual(staff[2]["allow"], "0")
        self.assertEqual(staff[2]["deny"], str(view_channel))

    def test_missing_role_access_rule_keeps_channel_and_denies_default_access(self):
        bot = FakeBot()
        snapshot = make_snapshot(
            everyone_permissions=str(1 << 10),
            channels=[{
                "id": "external-role-private-room",
                "name": "restricted",
                "type": 0,
                "parent_id": None,
                "position": 0,
                "overwrites": [
                    {"id": "missing-role", "type": 0, "allow": "0", "deny": str(1 << 10)}
                ],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(report["channels_rejected_for_access_rules"], 0)
        self.assertEqual(bot.channels.deleted, [])
        self.assertEqual(bot.channels.overwrites[0][2]["deny"], str(1 << 10))

    def test_default_role_visibility_is_explicit_when_source_has_no_channel_overwrite(self):
        bot = FakeBot()
        snapshot = make_snapshot(
            everyone_permissions=str(1 << 10),
            channels=[{
                "id": "public-room",
                "name": "general",
                "type": 0,
                "parent_id": None,
                "position": 0,
                "overwrites": [],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(bot.channels.overwrites[0][1], "destination-server")
        self.assertEqual(bot.channels.overwrites[0][2]["allow"], str(1 << 10))
        self.assertEqual(bot.channels.overwrites[0][2]["deny"], "0")

    def test_voice_channel_translates_default_connect_and_view_permissions(self):
        source_mask = (1 << 10) | (1 << 20)
        bot = FakeBot()
        snapshot = make_snapshot(
            everyone_permissions=str(source_mask),
            channels=[{
                "id": "voice-lounge",
                "name": "Lounge",
                "type": 2,
                "parent_id": None,
                "position": 0,
                "overwrites": [],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        expected = str((1 << 10) | (1 << 20))
        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(bot.channels.overwrites[0][2]["allow"], expected)
        self.assertEqual(bot.channels.overwrites[0][2]["deny"], "0")

    def test_rerunning_import_updates_mapped_roles_and_channels_without_creating_duplicates(self):
        snapshot = make_snapshot(
            roles=[{
                "id": "source-role",
                "name": "Members",
                "permissions": "0",
                "colour": 0,
                "position": 1,
                "managed": False,
            }],
            channels=[{
                "id": "source-channel",
                "name": "general",
                "type": 0,
                "parent_id": None,
                "position": 0,
                "overwrites": [],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            first_bot = FakeBot()
            first_report = asyncio.run(
                import_discord_structure(first_bot, "destination-server", snapshot)
            )
            self.assertEqual(first_report["roles_created"], 1)
            self.assertEqual(first_report["channels_created"], 1)

            second_bot = FakeBot(
                roles=[{
                    "id": "mat-role-1",
                    "name": "Members",
                    "permissions": "0",
                    "color": None,
                    "position": 1,
                }],
                channels=[{
                    "id": "mat-channel-1",
                    "name": "general",
                    "kind": "text",
                    "parent_id": None,
                    "position": 0,
                    "overwrites": [],
                }],
            )
            second_report = asyncio.run(
                import_discord_structure(second_bot, "destination-server", snapshot)
            )

        self.assertEqual(second_report["roles_created"], 0)
        self.assertEqual(second_report["roles_updated"], 1)
        self.assertEqual(second_report["channels_created"], 0)
        self.assertEqual(second_report["channels_updated"], 1)
        self.assertEqual(len(second_bot.roles.created), 0)
        self.assertEqual(len(second_bot.channels.created), 0)
        self.assertEqual(second_bot.channels.updated, [("mat-channel-1", {"name": "general"})])

    def test_default_permission_failure_deletes_channel_to_avoid_exposing_it(self):
        bot = FakeBot(fail_default_overwrite=True)
        snapshot = make_snapshot(
            everyone_permissions="0",
            channels=[{
                "id": "private-room",
                "name": "private",
                "type": 0,
                "parent_id": None,
                "position": 0,
                "overwrites": [],
            }],
        )

        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ,
            {"BIXIE_MATATOR_IMPORT_STATE": os.path.join(directory, "state.json")},
        ):
            report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 0)
        self.assertEqual(report["failed_resources"], 1)
        self.assertEqual(bot.channels.deleted, ["mat-channel-1"])

    def test_invalid_default_permission_baseline_stops_before_creating_resources(self):
        bot = FakeBot()
        snapshot = make_snapshot(channels=[])
        snapshot.pop("everyone_permissions")

        with self.assertRaises(Exception):
            asyncio.run(import_discord_structure(bot, "destination-server", snapshot))
        self.assertEqual(bot.roles.created, [])


if __name__ == "__main__":
    unittest.main()

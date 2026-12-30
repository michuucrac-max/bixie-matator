import unittest

from bixie_matator.discord_import import (
    discord_colour_to_matator,
    import_discord_structure,
    matator_channel_kind,
    translate_discord_permissions,
)


class FakeRoles:
    def __init__(self):
        self.created = []
        self.deleted = []

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))
        return {"id": f"mat-role-{len(self.created)}"}

    async def delete(self, server_id, role_id):
        self.deleted.append((server_id, role_id))


class FakeChannels:
    def __init__(self, *, fail_default_overwrite=False):
        self.created = []
        self.overwrites = []
        self.deleted = []
        self.fail_default_overwrite = fail_default_overwrite

    async def create(self, server_id, **fields):
        self.created.append((server_id, fields))
        return {"id": f"mat-channel-{len(self.created)}"}

    async def set_overwrite(self, channel_id, target_id, **fields):
        if self.fail_default_overwrite and target_id == "destination-server":
            raise RuntimeError("default role overwrite rejected")
        self.overwrites.append((channel_id, target_id, fields))

    async def delete(self, channel_id):
        self.deleted.append(channel_id)


class FakeBot:
    def __init__(self, *, fail_default_overwrite=False):
        self.roles = FakeRoles()
        self.channels = FakeChannels(fail_default_overwrite=fail_default_overwrite)


class DiscordImportTranslationTests(unittest.TestCase):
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

    def test_imports_roles_colours_categories_channels_and_inherited_overwrites(self):
        bot = FakeBot()
        source_guild_id = "12345678901234567"
        snapshot = {
            "verified": {
                "invite_guild_matches": True,
                "bixie_is_member": True,
                "bixie_has_administrator": True,
            },
            "guild": {"id": source_guild_id, "name": "Source community"},
            "everyone_permissions": "0",
            "roles": [
                {
                    "id": source_guild_id,
                    "name": "@everyone",
                    "permissions": "0",
                    "colour": 0,
                    "position": 0,
                },
                {
                    "id": "source-role-mod",
                    "name": "Moderators",
                    "permissions": str(1 << 28),
                    "colour": 0xFF0000,
                    "position": 1,
                },
            ],
            "channels": [
                {
                    "id": "source-category",
                    "name": "Staff",
                    "type": 4,
                    "parent_id": None,
                    "position": 0,
                    "overwrites": [
                        {"id": source_guild_id, "type": 0, "allow": "0", "deny": str(1 << 10)},
                        {"id": "source-role-mod", "type": 0, "allow": str(1 << 10), "deny": "0"},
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
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["roles_created"], 1)
        self.assertEqual(report["categories_created"], 1)
        self.assertEqual(report["channels_created"], 2)
        self.assertEqual(report["role_colours_sent"], 1)
        self.assertEqual(len(bot.channels.overwrites), 4)
        self.assertEqual(bot.roles.created[0][1]["color"], "#FF0000")
        child_fields = bot.channels.created[1][1]
        self.assertEqual(child_fields["parent_id"], "mat-channel-1")
        self.assertEqual(bot.channels.overwrites[2][1], "destination-server")
        self.assertEqual(bot.channels.overwrites[2][2]["deny"], str(1 << 10))

    def test_default_role_visibility_is_explicit_when_source_has_no_channel_overwrite(self):
        source_guild_id = "12345678901234567"
        bot = FakeBot()
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "everyone_permissions": str(1 << 10),
            "roles": [{"id": source_guild_id, "permissions": str(1 << 10), "colour": 0}],
            "channels": [{
                "id": "public-room",
                "name": "general",
                "type": 0,
                "parent_id": None,
                "overwrites": [],
            }],
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(len(bot.channels.overwrites), 1)
        channel_id, target_id, payload = bot.channels.overwrites[0]
        self.assertEqual(channel_id, "mat-channel-1")
        self.assertEqual(target_id, "destination-server")
        self.assertEqual(payload["allow"], str(1 << 10))
        self.assertEqual(payload["deny"], "0")

    def test_private_by_default_source_creates_an_explicit_view_deny(self):
        source_guild_id = "12345678901234567"
        bot = FakeBot()
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "everyone_permissions": "0",
            "roles": [{"id": source_guild_id, "permissions": "0", "colour": 0}],
            "channels": [{
                "id": "private-room",
                "name": "staff",
                "type": 0,
                "parent_id": None,
                "overwrites": [],
            }],
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(bot.channels.overwrites[0][2]["allow"], "0")
        self.assertEqual(bot.channels.overwrites[0][2]["deny"], str(1 << 10))

    def test_voice_channel_translates_default_connect_and_view_permissions(self):
        source_guild_id = "12345678901234567"
        bot = FakeBot()
        source_mask = (1 << 10) | (1 << 20)
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "everyone_permissions": str(source_mask),
            "roles": [{"id": source_guild_id, "permissions": str(source_mask), "colour": 0}],
            "channels": [{
                "id": "voice-lounge",
                "name": "Lounge",
                "type": 2,
                "parent_id": None,
                "overwrites": [],
            }],
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        expected = str((1 << 10) | (1 << 20))
        self.assertEqual(report["channels_created"], 1)
        self.assertEqual(bot.channels.overwrites[0][2]["allow"], expected)
        self.assertEqual(bot.channels.overwrites[0][2]["deny"], "0")

    def test_member_specific_visibility_rule_rejects_channel_instead_of_broadening_access(self):
        source_guild_id = "12345678901234567"
        bot = FakeBot()
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "everyone_permissions": str(1 << 10),
            "roles": [{"id": source_guild_id, "permissions": str(1 << 10), "colour": 0}],
            "channels": [{
                "id": "member-private-room",
                "name": "private",
                "type": 0,
                "parent_id": None,
                "overwrites": [
                    {"id": "member-1", "type": 1, "allow": "0", "deny": str(1 << 10)}
                ],
            }],
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 0)
        self.assertEqual(report["channels_rejected_for_access_rules"], 1)
        self.assertEqual(report["member_overwrites_skipped"], 1)
        self.assertEqual(bot.channels.deleted, ["mat-channel-1"])

    def test_visibility_overwrite_for_role_that_was_not_imported_rejects_channel(self):
        source_guild_id = "12345678901234567"
        bot = FakeBot()
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "everyone_permissions": str(1 << 10),
            "roles": [{"id": source_guild_id, "permissions": str(1 << 10), "colour": 0}],
            "channels": [{
                "id": "external-role-private-room",
                "name": "restricted",
                "type": 0,
                "parent_id": None,
                "overwrites": [
                    {"id": "missing-role", "type": 0, "allow": "0", "deny": str(1 << 10)}
                ],
            }],
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 0)
        self.assertEqual(report["channels_rejected_for_access_rules"], 1)
        self.assertEqual(bot.channels.deleted, ["mat-channel-1"])

    def test_invalid_default_permission_baseline_stops_before_creating_resources(self):
        source_guild_id = "12345678901234567"
        bot = FakeBot()
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "roles": [{"id": source_guild_id, "permissions": "0", "colour": 0}],
            "channels": [],
        }

        import asyncio
        from bixie_matator.discord_import import DiscordImportError
        with self.assertRaises(DiscordImportError):
            asyncio.run(import_discord_structure(bot, "destination-server", snapshot))
        self.assertEqual(bot.roles.created, [])

    def test_private_channel_is_deleted_when_default_privacy_rule_cannot_be_applied(self):
        bot = FakeBot(fail_default_overwrite=True)
        source_guild_id = "12345678901234567"
        snapshot = {
            "verified": {"bixie_has_administrator": True},
            "guild": {"id": source_guild_id},
            "everyone_permissions": "0",
            "roles": [{"id": source_guild_id, "permissions": "0", "colour": 0}],
            "channels": [{
                "id": "private-room",
                "name": "private",
                "type": 0,
                "parent_id": None,
                "overwrites": [
                    {"id": source_guild_id, "type": 0, "allow": "0", "deny": str(1 << 10)}
                ],
            }],
        }

        import asyncio
        report = asyncio.run(import_discord_structure(bot, "destination-server", snapshot))

        self.assertEqual(report["channels_created"], 0)
        self.assertEqual(report["failed_resources"], 1)
        self.assertEqual(bot.channels.deleted, ["mat-channel-1"])


if __name__ == "__main__":
    unittest.main()

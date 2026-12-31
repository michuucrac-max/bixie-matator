import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot, Permissions

from bixie_matator.commands.channel_permissions import (
    CHANNEL_PERMISSION_TABLE,
    MANAGE_CHANNELS_PERMISSION,
    _copy_category_overwrites,
    _read_state,
    register_channel_permission_commands,
)


class FakeCache:
    def __init__(self):
        self.servers = {
            "server-1": {
                "id": "server-1",
                "name": "Permission test",
                "roles": [
                    {"id": "server-1", "name": "@everyone", "permissions": "0"},
                    {"id": "role-allowed", "name": "Allowed", "permissions": "0"},
                    {"id": "role-other", "name": "Other", "permissions": "0"},
                    {"id": "role-extra", "name": "Extra", "permissions": "0"},
                ],
                "channels": [
                    {
                        "id": "category-1",
                        "name": "📌│EMPIEZA AQUÍ",
                        "kind": "category",
                        "overwrites": [
                            {
                                "target": "server-1",
                                "member": False,
                                "allow": str(int(Permissions.VIEW_CHANNELS)),
                                "deny": "0",
                            },
                            {
                                "target": "role-allowed",
                                "member": False,
                                "allow": str(int(Permissions.SEND_MESSAGES)),
                                "deny": "0",
                            },
                        ],
                    },
                    {
                        "id": "channel-1",
                        "name": "welcome",
                        "kind": "text",
                        "parent_id": "category-1",
                        "overwrites": [
                            {
                                "target": "server-1",
                                "member": False,
                                "allow": "0",
                                "deny": str(int(Permissions.VIEW_CHANNELS)),
                            },
                            {
                                "target": "role-extra",
                                "member": False,
                                "allow": str(int(Permissions.VIEW_CHANNELS)),
                                "deny": "0",
                            },
                        ],
                    },
                    {
                        "id": "channel-public",
                        "name": "general",
                        "kind": "text",
                        "parent_id": None,
                        "overwrites": [
                            {
                                "target": "role-allowed",
                                "member": False,
                                "allow": str(int(Permissions.VIEW_CHANNELS | Permissions.SEND_MESSAGES)),
                                "deny": "0",
                            },
                            {
                                "target": "member-1",
                                "member": True,
                                "allow": str(int(Permissions.VIEW_CHANNELS)),
                                "deny": "0",
                            },
                        ],
                    },
                ],
            },
        }

    def server(self, server_id):
        return self.servers.get(str(server_id))


class FakeChannels:
    def __init__(self, cache):
        self.cache = cache
        self.set_calls = []
        self.delete_calls = []
        self.fail_on_set_target = None
        self.failed_once = False

    def _channel(self, channel_id):
        for server in self.cache.servers.values():
            for channel in server["channels"]:
                if str(channel["id"]) == str(channel_id):
                    return channel
        raise AssertionError(f"Unknown test channel: {channel_id}")

    async def set_overwrite(self, channel_id, target, *, member, allow, deny):
        self.set_calls.append((channel_id, target, member, int(allow), int(deny)))
        if str(target) == str(self.fail_on_set_target) and not self.failed_once:
            self.failed_once = True
            raise RuntimeError("simulated Matator rejection")
        channel = self._channel(channel_id)
        overwrites = channel.setdefault("overwrites", [])
        current = next(
            (
                item for item in overwrites
                if str(item.get("target")) == str(target)
                and bool(item.get("member", False)) is bool(member)
            ),
            None,
        )
        payload = {
            "target": str(target),
            "member": bool(member),
            "allow": str(int(allow)),
            "deny": str(int(deny)),
        }
        if current is None:
            overwrites.append(payload)
        else:
            current.update(payload)

    async def delete_overwrite(self, channel_id, target):
        self.delete_calls.append((channel_id, target))
        channel = self._channel(channel_id)
        channel["overwrites"] = [
            item for item in channel.get("overwrites", [])
            if str(item.get("target")) != str(target)
        ]


class FakeInteraction:
    def __init__(self, *, permissions=MANAGE_CHANNELS_PERMISSION):
        self.data = {"server_id": "server-1", "permissions": str(permissions)}
        self.user = {"id": "admin-1"}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class ChannelPermissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = Bot("test-token", app="test-application", test_server="test-server")
        self.bot.cache = FakeCache()
        self.bot.channels = FakeChannels(self.bot.cache)
        register_channel_permission_commands(self.bot, expose_legacy_command=True)

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def get_overwrite(self, channel_id, target, *, member=False):
        channel = next(
            item
            for item in self.bot.cache.servers["server-1"]["channels"]
            if item["id"] == channel_id
        )
        return next(
            (
                item for item in channel.get("overwrites", [])
                if item["target"] == target and bool(item["member"]) is bool(member)
            ),
            None,
        )

    async def test_standard_registration_keeps_permission_management_inside_dashboard(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_channel_permission_commands(bot)
        self.assertNotIn(("command", "channel-permissions"), bot._handlers)
        self.assertIn(("channel", "CHANNEL_CREATE"), bot._handlers)

    async def test_permission_table_matches_matador_channel_settings_not_server_role_table(self):
        expected = {
            "view_channel": Permissions.VIEW_CHANNELS,
            "send_messages": Permissions.SEND_MESSAGES,
            "read_history": Permissions.READ_HISTORY,
            "attach_files": Permissions.ATTACH_FILES,
            "add_reactions": Permissions.ADD_REACTIONS,
            "mention_everyone": Permissions.MENTION_EVERYONE,
            "manage_messages": Permissions.MANAGE_MESSAGES,
            "manage_channel": Permissions.MANAGE_CHANNELS,
            "create_invites": Permissions.CREATE_INVITES,
        }
        self.assertEqual(
            {key: bit for key, (_label, bit) in CHANNEL_PERMISSION_TABLE.items()},
            {key: int(value) for key, value in expected.items()},
        )
        self.assertEqual(MANAGE_CHANNELS_PERMISSION, int(Permissions.MANAGE_CHANNELS))

    async def test_spanish_permission_options_map_to_native_bits(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="cambiar",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
            permission="enviar_mensajes",
            mode="denegar",
        )

        overwrite = self.get_overwrite("channel-public", "role-allowed")
        self.assertEqual(
            int(overwrite["deny"]) & int(Permissions.SEND_MESSAGES),
            int(Permissions.SEND_MESSAGES),
        )
        self.assertIn("DENEGAR", interaction.edits[-1][0])

    async def test_set_denies_channel_manage_without_changing_role_permissions(self):
        role_before = self.bot.cache.servers["server-1"]["roles"][1]["permissions"]
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="set",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
            permission="manage_channel",
            mode="deny",
        )

        overwrite = self.get_overwrite("channel-public", "role-allowed")
        self.assertEqual(
            int(overwrite["deny"]) & int(Permissions.MANAGE_CHANNELS),
            int(Permissions.MANAGE_CHANNELS),
        )
        self.assertEqual(
            int(overwrite["allow"]) & int(Permissions.SEND_MESSAGES),
            int(Permissions.SEND_MESSAGES),
        )
        self.assertEqual(
            self.bot.cache.servers["server-1"]["roles"][1]["permissions"],
            role_before,
        )
        self.assertTrue(interaction.waits)
        self.assertIn("DENEGAR", interaction.edits[-1][0])

    async def test_set_without_role_applies_to_everyone_only(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="set",
            channel={"id": "channel-public"},
            permission="send_messages",
            mode="deny",
        )
        everyone = self.get_overwrite("channel-public", "server-1")
        self.assertTrue(int(everyone["deny"]) & int(Permissions.SEND_MESSAGES))
        role_rule = self.get_overwrite("channel-public", "role-allowed")
        self.assertTrue(int(role_rule["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertTrue(int(role_rule["allow"]) & int(Permissions.SEND_MESSAGES))

    async def test_inherit_removes_only_selected_bit_and_preserves_other_channel_bits(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="set",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
            permission="view_channel",
            mode="inherit",
        )
        overwrite = self.get_overwrite("channel-public", "role-allowed")
        self.assertEqual(int(overwrite["allow"]) & int(Permissions.VIEW_CHANNELS), 0)
        self.assertTrue(int(overwrite["allow"]) & int(Permissions.SEND_MESSAGES))

    async def test_private_channel_denies_everyone_and_allows_only_selected_roles(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="private",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
        )

        everyone = self.get_overwrite("channel-public", "server-1")
        allowed = self.get_overwrite("channel-public", "role-allowed")
        member = self.get_overwrite("channel-public", "member-1", member=True)
        self.assertTrue(int(everyone["deny"]) & int(Permissions.VIEW_CHANNELS))
        self.assertTrue(int(allowed["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertIsNone(member)
        saved = _read_state()["private_channels"]["channel-public"]
        self.assertEqual(saved["allowed_roles"], ["role-allowed"])
        self.assertIn("privado", interaction.edits[-1][0].lower())
        self.assertIn("solo los roles autorizados", interaction.edits[-1][0].lower())

    async def test_private_channel_converts_old_role_allow_and_restores_previous_visibility(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="private",
            channel={"id": "channel-public"},
            role={"id": "role-other"},
        )
        other = self.get_overwrite("channel-public", "role-allowed")
        allowed = self.get_overwrite("channel-public", "role-other")
        self.assertTrue(int(other["deny"]) & int(Permissions.VIEW_CHANNELS))
        self.assertTrue(int(allowed["allow"]) & int(Permissions.VIEW_CHANNELS))

        public = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            public,
            action="public",
            channel={"id": "channel-public"},
        )
        restored = self.get_overwrite("channel-public", "role-allowed")
        member = self.get_overwrite("channel-public", "member-1", member=True)
        everyone = self.get_overwrite("channel-public", "server-1")
        self.assertTrue(int(restored["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertTrue(int(restored["allow"]) & int(Permissions.SEND_MESSAGES))
        self.assertTrue(int(member["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertIsNone(everyone)
        self.assertNotIn("channel-public", _read_state()["private_channels"])

    async def test_failed_private_update_rolls_back_all_previous_masks(self):
        self.bot.channels.fail_on_set_target = "role-other"
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="private",
            channel={"id": "channel-public"},
            role={"id": "role-other"},
        )

        restored_role = self.get_overwrite("channel-public", "role-allowed")
        restored_member = self.get_overwrite("channel-public", "member-1", member=True)
        everyone = self.get_overwrite("channel-public", "server-1")
        self.assertTrue(int(restored_role["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertTrue(int(restored_role["allow"]) & int(Permissions.SEND_MESSAGES))
        self.assertEqual(int(restored_role["deny"]), 0)
        self.assertTrue(int(restored_member["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertIsNone(everyone)
        self.assertNotIn("channel-public", _read_state()["private_channels"])
        self.assertIn("no pudo completar", interaction.edits[-1][0].lower())

    async def test_allow_and_remove_role_update_private_access_list(self):
        start = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            start,
            action="private",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
        )
        add = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            add,
            action="allow-role",
            channel={"id": "channel-public"},
            role={"id": "role-other"},
        )
        self.assertTrue(int(self.get_overwrite("channel-public", "role-other")["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertEqual(_read_state()["private_channels"]["channel-public"]["allowed_roles"], ["role-allowed", "role-other"])

        remove = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            remove,
            action="remove-role",
            channel={"id": "channel-public"},
            role={"id": "role-other"},
        )
        self.assertTrue(int(self.get_overwrite("channel-public", "role-other")["deny"]) & int(Permissions.VIEW_CHANNELS))
        self.assertEqual(_read_state()["private_channels"]["channel-public"]["allowed_roles"], ["role-allowed"])

    async def test_non_view_permission_changes_survive_private_then_public_toggle(self):
        make_private = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            make_private,
            action="private",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
        )
        change = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            change,
            action="set",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
            permission="send_messages",
            mode="deny",
        )
        make_public = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            make_public,
            action="public",
            channel={"id": "channel-public"},
        )
        restored = self.get_overwrite("channel-public", "role-allowed")
        self.assertTrue(int(restored["allow"]) & int(Permissions.VIEW_CHANNELS))
        self.assertTrue(int(restored["deny"]) & int(Permissions.SEND_MESSAGES))

    async def test_category_sync_copies_overwrites_and_updates_when_category_changes(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="sync-category",
            channel={"id": "channel-1"},
        )
        self.assertEqual(
            _read_state()["synced_channels"]["channel-1"],
            {"server_id": "server-1", "category_id": "category-1"},
        )
        everyone = self.get_overwrite("channel-1", "server-1")
        self.assertEqual(int(everyone["allow"]), int(Permissions.VIEW_CHANNELS))

        category = next(
            item for item in self.bot.cache.servers["server-1"]["channels"]
            if item["id"] == "category-1"
        )
        category["overwrites"] = [{
            "target": "server-1",
            "member": False,
            "allow": "0",
            "deny": str(int(Permissions.VIEW_CHANNELS | Permissions.SEND_MESSAGES)),
        }]
        event = self.bot._events["CHANNEL_CREATE"][0]
        await event({"id": "category-1", "server_id": "server-1"})
        child_everyone = self.get_overwrite("channel-1", "server-1")
        self.assertEqual(
            int(child_everyone["deny"]),
            int(Permissions.VIEW_CHANNELS | Permissions.SEND_MESSAGES),
        )
        self.assertIsNone(self.get_overwrite("channel-1", "role-extra"))

    async def test_unsync_keeps_current_overwrites_but_stops_future_category_updates(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="sync-category",
            channel={"id": "channel-1"},
        )
        unsync = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            unsync,
            action="unsync-category",
            channel={"id": "channel-1"},
        )
        self.assertNotIn("channel-1", _read_state()["synced_channels"])

        category = next(
            item for item in self.bot.cache.servers["server-1"]["channels"]
            if item["id"] == "category-1"
        )
        category["overwrites"] = [{
            "target": "server-1",
            "member": False,
            "allow": "0",
            "deny": str(int(Permissions.VIEW_CHANNELS)),
        }]
        event = self.bot._events["CHANNEL_CREATE"][0]
        await event({"id": "category-1", "server_id": "server-1"})
        child_everyone = self.get_overwrite("channel-1", "server-1")
        self.assertEqual(int(child_everyone["allow"]), int(Permissions.VIEW_CHANNELS))

    async def test_permission_management_requires_manage_channels_or_admin(self):
        interaction = FakeInteraction(permissions=int(Permissions.MANAGE_ROLES))
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="set",
            channel={"id": "channel-public"},
            permission="send_messages",
            mode="deny",
        )
        self.assertIn("Gestionar canales", interaction.replies[0][0])
        self.assertFalse(self.bot.channels.set_calls)

    async def test_channel_from_another_server_is_rejected(self):
        interaction = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            interaction,
            action="set",
            channel={"id": "outside-channel"},
            permission="send_messages",
            mode="deny",
        )
        self.assertIn("no pertenece", interaction.replies[0][0])
        self.assertFalse(self.bot.channels.set_calls)

    async def test_list_and_status_report_the_channel_permission_table(self):
        listing = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            listing,
            action="list",
            channel={"id": "channel-public"},
        )
        for label, _bit in CHANNEL_PERMISSION_TABLE.values():
            self.assertIn(label, listing.replies[0][0])

        status = FakeInteraction()
        await self.bot._handlers[("command", "channel-permissions")](
            status,
            action="status",
            channel={"id": "channel-public"},
            role={"id": "role-allowed"},
        )
        self.assertIn("Rol: **Allowed**", status.replies[0][0])
        self.assertIn("Ver canal: **PERMITIR**", status.replies[0][0])
        self.assertIn("Enviar mensajes: **PERMITIR**", status.replies[0][0])

    def test_legacy_compatibility_command_registers_only_when_requested(self):
        self.assertEqual([item["name"] for item in self.bot._definitions], ["channel-permissions"])
        self.assertIn(("command", "channel-permissions"), self.bot._handlers)
        self.assertEqual(len(self.bot._events["CHANNEL_CREATE"]), 1)


if __name__ == "__main__":
    unittest.main()

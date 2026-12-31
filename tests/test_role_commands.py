import unittest

from matador import Bot

from bixie_matator.commands.roles import (
    ADMIN_PERMISSION,
    MANAGE_ROLES_PERMISSION,
    SAFE_ROLE_PERMISSIONS,
    extract_option_id,
    extract_permission_mask,
    extract_server_id,
    has_manage_roles,
    register_role_commands,
    validate_role_permission_mask,
)


class RoleCommandTests(unittest.TestCase):
    def test_extracts_matator_server_context(self):
        self.assertEqual(extract_server_id({"server_id": "srv-1"}), "srv-1")
        self.assertEqual(extract_server_id({"server": {"id": "srv-2"}}), "srv-2")
        self.assertIsNone(extract_server_id({}))

    def test_extracts_permission_mask_and_fails_closed(self):
        self.assertEqual(extract_permission_mask({"permissions": "4"}), 4)
        self.assertEqual(extract_permission_mask({"member": {"permissions": "1"}}), 1)
        self.assertIsNone(extract_permission_mask({}))
        self.assertFalse(has_manage_roles(None))
        self.assertFalse(has_manage_roles(0))

    def test_only_admin_or_manage_roles_can_manage_roles(self):
        self.assertTrue(has_manage_roles(ADMIN_PERMISSION))
        self.assertTrue(has_manage_roles(MANAGE_ROLES_PERMISSION))
        self.assertFalse(has_manage_roles(1 << 1))

    def test_normalises_role_and_person_options(self):
        self.assertEqual(extract_option_id("role-1"), "role-1")
        self.assertEqual(extract_option_id({"id": "person-1"}), "person-1")
        self.assertEqual(extract_option_id({"role_id": "role-2"}), "role-2")
        self.assertIsNone(extract_option_id(None))

    def test_new_roles_only_receive_safe_permission_bits(self):
        self.assertEqual(validate_role_permission_mask(None), 0)
        self.assertEqual(validate_role_permission_mask(str(SAFE_ROLE_PERMISSIONS)), SAFE_ROLE_PERMISSIONS)
        with self.assertRaisesRegex(ValueError, "permisos restringidos o sin asignar"):
            validate_role_permission_mask(1)
        with self.assertRaisesRegex(ValueError, "permisos restringidos o sin asignar"):
            validate_role_permission_mask(1 << 12)

    def test_registers_distinct_role_commands(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_role_commands(bot)

        names = [item["name"] for item in bot._definitions]
        self.assertEqual(
            names,
            ["role-create", "role-rename", "role-delete", "role-assign", "role-remove", "roles"],
        )
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(("command", name) in bot._handlers for name in names))


    def test_roles_command_lists_cached_roles_without_exposing_ids_or_masks(self):
        import asyncio

        class Cache:
            def server(self, server_id):
                return {
                    "roles": [
                        {"id": "server-1", "name": "@everyone", "position": 0, "permissions": "0"},
                        {"id": "role-high", "name": "Moderator", "position": 8, "permissions": "4"},
                        {"id": "role-low", "name": "Member", "position": 1, "permissions": "0"},
                    ],
                }

        class Interaction:
            data = {"server_id": "server-1"}

            def __init__(self):
                self.replies = []

            async def reply(self, content=None, **fields):
                self.replies.append((content, fields))

        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = Cache()
        register_role_commands(bot)
        interaction = Interaction()
        asyncio.run(bot._handlers[("command", "roles")](interaction))

        response, fields = interaction.replies[0]
        self.assertTrue(fields["private"])
        self.assertLess(response.index("Moderator"), response.index("Member"))
        self.assertNotIn("role-high", response)
        self.assertNotIn("permissions", response)
        self.assertNotIn("@everyone", response)


if __name__ == "__main__":
    unittest.main()

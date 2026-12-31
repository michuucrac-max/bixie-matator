import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import role_setup
from bixie_matator.commands.role_setup import register_role_setup_commands


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-id"}
        self.servers = {
            "server-1": {
                "id": "server-1",
                "member_count": 2,
                "members": [
                    {"user": {"id": "bot-id", "bot": True}, "roles": []},
                    {"user": {"id": "member-1", "bot": False}, "roles": ["role-1"]},
                ],
                "channels": [],
                "roles": [
                    {"id": "server-1", "name": "@everyone"},
                    {"id": "role-1", "name": "Miembros", "permissions": "0"},
                ],
            }
        }

    def server(self, server_id):
        return self.servers.get(server_id)


class FakeChannels:
    def __init__(self, cache):
        self.cache = cache
        self.created = []
        self.overwrites = []
        self.edited = []
        self.deleted = []

    async def create(self, server_id, *, name, kind):
        channel_id = f"counter-{len(self.created) + 1}"
        channel = {"id": channel_id, "name": name, "kind": kind}
        self.created.append((server_id, name, kind))
        self.cache.servers[server_id]["channels"].append(channel)
        return channel

    async def set_overwrite(self, channel_id, target, **fields):
        self.overwrites.append((channel_id, target, fields))

    async def edit(self, channel_id, **fields):
        self.edited.append((channel_id, fields))
        for channel in self.cache.servers["server-1"]["channels"]:
            if channel["id"] == channel_id:
                channel.update(fields)
                return channel
        raise RuntimeError("channel not found")

    async def delete(self, channel_id):
        self.deleted.append(channel_id)
        self.cache.servers["server-1"]["channels"] = [
            item for item in self.cache.servers["server-1"]["channels"]
            if item["id"] != channel_id
        ]


class FakeInteraction:
    def __init__(self):
        self.user = {"id": "admin-1"}
        self.server_id = "server-1"
        self.data = {"server_id": "server-1", "permissions": "3"}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class CounterCommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)
        self.bot = Bot("test-token", app="test-app", test_server="server-1")
        self.cache = FakeCache()
        self.bot.cache = self.cache
        self.channels = FakeChannels(self.cache)
        self.bot.channels = self.channels
        register_role_setup_commands(self.bot)

    def test_create_counter_creates_new_channel_and_sets_read_only_permissions(self):
        ctx = FakeInteraction()
        handler = self.bot._handlers[("command", "counter")]
        asyncio.run(handler(
            ctx, action="crear", kind="miembros", label="Miembros activos",
            channel_type="voice", channel=None, role=None,
        ))

        self.assertEqual(self.channels.created[0][2], "voice")
        channel_id, target, permissions = self.channels.overwrites[0]
        self.assertEqual((channel_id, target), ("counter-1", "server-1"))
        self.assertTrue(int(permissions["allow"]) & (1 << 10))
        self.assertTrue(int(permissions["deny"]) & (1 << 20))
        self.assertEqual(self.cache.servers["server-1"]["channels"][0]["name"], "👥 Miembros activos: 2")
        saved = role_setup._read_state()["counters"][0]
        self.assertEqual(saved["kind"], "members")
        self.assertEqual(saved["label"], "Miembros activos")
        self.assertEqual(saved["channel_kind"], "voice")
        self.assertIn("Contador actualizado", ctx.edits[-1][0])

    def test_role_counter_counts_members_assigned_to_the_selected_role(self):
        ctx = FakeInteraction()
        handler = self.bot._handlers[("command", "counter")]
        asyncio.run(handler(
            ctx, action="crear", kind="rol", label="Equipo", channel_type="text",
            channel=None, role={"id": "role-1"},
        ))
        saved = role_setup._read_state()["counters"][0]
        self.assertEqual(saved["kind"], "role")
        self.assertEqual(saved["role_id"], "role-1")
        self.assertEqual(self.cache.servers["server-1"]["channels"][0]["name"], "🏷️ Equipo: 1")

    def test_edit_and_delete_reuse_the_existing_counter_channel(self):
        ctx = FakeInteraction()
        handler = self.bot._handlers[("command", "counter")]
        asyncio.run(handler(
            ctx, action="crear", kind="miembros", label="Miembros", channel_type="text",
            channel=None, role=None,
        ))
        edit = FakeInteraction()
        asyncio.run(handler(
            edit, action="editar", kind=None, label="Comunidad", channel_type=None,
            channel={"id": "counter-1"}, role=None,
        ))
        self.assertEqual(self.cache.servers["server-1"]["channels"][0]["name"], "👥 Comunidad: 2")

        remove = FakeInteraction()
        asyncio.run(handler(
            remove, action="eliminar", kind=None, label=None, channel_type=None,
            channel={"id": "counter-1"}, role=None,
        ))
        self.assertEqual(self.cache.servers["server-1"]["channels"][0]["name"], "Miembros:0")
        self.assertFalse(role_setup._read_state()["counters"])


if __name__ == "__main__":
    unittest.main()

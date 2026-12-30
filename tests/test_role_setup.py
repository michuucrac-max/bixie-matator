import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands.role_setup import (
    _counter_value,
    _read_state,
    _valid_unicode_emoji,
    register_role_setup_commands,
)


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-user"}
        self.servers = {
            "server-1": {
                "id": "server-1",
                "roles": [
                    {"id": "server-1", "name": "@everyone", "position": 0},
                    {"id": "role-1", "name": "Members", "position": 1},
                    {"id": "role-2", "name": "Games", "position": 2},
                    {"id": "role-admin", "name": "Server Admin", "position": 3, "permissions": "1"},
                    {"id": "role-manager", "name": "Role Manager", "position": 4, "permissions": "4"},
                ],
                "channels": [
                    {"id": "channel-1", "kind": "text", "name": "roles"},
                    {"id": "category-1", "kind": "category", "name": "Community"},
                ],
                "members": [
                    {"user": {"id": "bot-user"}},
                    {"user": {"id": "member-1"}},
                ],
            }
        }

    def server(self, server_id):
        return self.servers.get(server_id)


class FakeMessages:
    def __init__(self):
        self.sent = []
        self.reactions = []

    async def send(self, channel_id, content=None, **fields):
        self.sent.append((channel_id, content, fields))
        return {"id": "panel-message-1", "channel_id": channel_id}

    async def react(self, channel_id, message_id, emoji):
        self.reactions.append((channel_id, message_id, emoji))


class FakeMembers:
    def __init__(self):
        self.added = []
        self.removed = []

    async def add_role(self, server_id, user_id, role_id):
        self.added.append((server_id, user_id, role_id))

    async def remove_role(self, server_id, user_id, role_id):
        self.removed.append((server_id, user_id, role_id))


class FakeChannels:
    def __init__(self):
        self.edited = []

    async def edit(self, channel_id, **fields):
        self.edited.append((channel_id, fields))


class FakeInteraction:
    def __init__(
        self,
        *,
        options=None,
        values=None,
        argument="",
        user_id="admin-user",
        channel_id="roles-channel",
    ):
        self.options = options or {}
        self.values = values or []
        self.argument = argument
        self.user = {"id": user_id}
        self.server_id = "server-1"
        self.channel_id = channel_id
        self.data = {"server_id": "server-1", "permissions": "1"}
        self.replies = []
        self.updates = []
        self.forms = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def update(self, content=None, **fields):
        self.updates.append((content, fields))

    async def show_form(self, form_id, title, fields):
        self.forms.append({"id": form_id, "title": title, "fields": fields})

    async def wait(self, **fields):
        self.waits.append(fields)

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class RoleSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp.cleanup)

        self.bot = Bot("test-token", app="test-application", test_server="test-server")
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        self.bot.members = FakeMembers()
        self.bot.channels = FakeChannels()
        register_role_setup_commands(self.bot)

    def test_registers_reaction_role_autorole_and_counter_commands(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(
            names,
            [
                "role-setup",
                "autorole-add",
                "autorole-remove",
                "autorole-list",
                "counter-setup",
                "counter-remove",
            ],
        )
        self.assertIn("REACTION_ADD", self.bot._events)
        self.assertIn("REACTION_REMOVE", self.bot._events)
        self.assertIn("MEMBER_JOIN", self.bot._events)
        self.assertIn("MEMBER_LEAVE", self.bot._events)

    def test_reaction_role_picker_excludes_privileged_roles(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "role-setup")](start))
        labels = [choice["label"] for choice in start.replies[0][1]["menus"][0]["choices"]]
        self.assertEqual(labels, ["Members", "Games"])
        
    def test_counter_type_is_a_native_choice_and_ready_refreshes_counters(self):
        counter = next(
            item for item in self.bot._definitions if item["name"] == "counter-setup"
        )
        kind = next(option for option in counter["options"] if option["name"] == "kind")
        self.assertEqual(kind["choices"], ["members", "channels", "roles"])

        from bixie_matator.commands.role_setup import _change_state
        _change_state(lambda state: state["counters"].append({
            "server_id": "server-1",
            "channel_id": "channel-1",
            "kind": "channels",
            "original_name": "channels",
        }))
        ready = self.bot._events["READY"][0]
        asyncio.run(ready({"servers": [{"id": "server-1"}]}))
        self.assertEqual(
            self.bot.channels.edited,
            [("channel-1", {"name": "💬 Channels: 1"})],
        )

    def test_role_setup_builds_a_real_emoji_reaction_panel(self):
        start = FakeInteraction()
        asyncio.run(self.bot._handlers[("command", "role-setup")](start))

        menu = start.replies[0][1]["menus"][0]
        self.assertEqual(menu["choices"][0]["value"], "role-1")
        token = menu["id"].partition(":")[2]
        self.assertTrue(token)

        pick = FakeInteraction(argument=token, values=["role-1"])
        asyncio.run(self.bot._handlers[("menu", "bixie_role_setup_pick")](pick))
        self.assertEqual(pick.forms[0]["fields"][0]["id"], "emoji")

        emoji = FakeInteraction(options={"emoji": "🎮"}, argument=token)
        asyncio.run(self.bot._handlers[("form", "bixie_role_setup_emoji")](emoji))
        self.assertIn("🎮  Members", emoji.replies[0][0])

        publish = FakeInteraction(argument=f"{token}:publish")
        asyncio.run(self.bot._handlers[("button", "bixie_role_setup_action")](publish))

        self.assertEqual(
            self.bot.messages.sent,
            [(
                "roles-channel",
                "React with the emoji beside a role to receive it. Remove your reaction to remove the role.\n\n🎮  Members",
                {},
            )],
        )
        self.assertEqual(
            self.bot.messages.reactions,
            [("roles-channel", "panel-message-1", "🎮")],
        )
        panel_state = _read_state()["reaction_panels"][0]
        self.assertEqual(panel_state["server_id"], "server-1")
        self.assertEqual(panel_state["roles"][0]["role_id"], "role-1")
        self.assertTrue(publish.edits)
        self.assertIn("panel published", publish.edits[-1][0].lower())

    def test_reaction_add_and_remove_apply_the_mapped_role(self):
        from bixie_matator.commands.role_setup import _change_state

        _change_state(lambda state: state["reaction_panels"].append({
            "server_id": "server-1",
            "channel_id": "roles-channel",
            "message_id": "panel-message-1",
            "roles": [{"emoji": "🎮", "role_id": "role-1", "role_name": "Members"}],
        }))
        add = self.bot._events["REACTION_ADD"][0]
        remove = self.bot._events["REACTION_REMOVE"][0]

        asyncio.run(add({
            "channel_id": "roles-channel",
            "message_id": "panel-message-1",
            "user_id": "member-1",
            "emoji": "🎮",
        }))
        asyncio.run(remove({
            "channel_id": "roles-channel",
            "message_id": "panel-message-1",
            "user_id": "member-1",
            "emoji": "🎮",
        }))

        self.assertEqual(self.bot.members.added, [("server-1", "member-1", "role-1")])
        self.assertEqual(self.bot.members.removed, [("server-1", "member-1", "role-1")])

    def test_autorole_add_is_applied_on_member_join(self):
        add_command = self.bot._handlers[("command", "autorole-add")]
        interaction = FakeInteraction(options={"role": {"id": "role-2"}})
        asyncio.run(add_command(interaction, role={"id": "role-2"}))

        self.assertIn("Games", interaction.replies[0][0])
        join = self.bot._events["MEMBER_JOIN"][0]
        asyncio.run(join({
            "server_id": "server-1",
            "member": {
                "user": {"id": "member-2"},
                "roles": [],
            },
        }))
        self.assertIn(("server-1", "member-2", "role-2"), self.bot.members.added)

    def test_counter_commands_require_manage_server_not_only_manage_roles(self):
        setup = self.bot._handlers[("command", "counter-setup")]

        denied = FakeInteraction()
        denied.data["permissions"] = "4"  # Manage roles only
        asyncio.run(setup(denied, channel={"id": "channel-1"}, kind="channels"))
        self.assertIn("Manage server", denied.replies[0][0])
        self.assertEqual(self.bot.channels.edited, [])

        allowed = FakeInteraction()
        allowed.data["permissions"] = "2"  # Manage server
        asyncio.run(setup(allowed, channel={"id": "channel-1"}, kind="channels"))
        self.assertIn("configured", allowed.replies[0][0].lower())
        self.assertEqual(
            self.bot.channels.edited,
            [("channel-1", {"name": "💬 Channels: 1"})],
        )

    def test_counters_use_cached_members_channels_and_roles(self):
        self.assertEqual(_counter_value(self.bot, "server-1", "members"), 2)
        self.assertEqual(_counter_value(self.bot, "server-1", "channels"), 1)
        self.assertEqual(_counter_value(self.bot, "server-1", "roles"), 4)

    def test_member_counter_refuses_a_cache_that_only_contains_the_bot(self):
        self.bot.cache.servers["server-1"]["members"] = [{"user": {"id": "bot-user"}}]
        self.assertIsNone(_counter_value(self.bot, "server-1", "members"))

    def test_unicode_emoji_validation(self):
        self.assertTrue(_valid_unicode_emoji("🎮"))
        self.assertTrue(_valid_unicode_emoji("👩‍💻"))
        self.assertTrue(_valid_unicode_emoji("🇨🇴"))
        self.assertFalse(_valid_unicode_emoji("not an emoji"))
        self.assertFalse(_valid_unicode_emoji("🎮 🎲"))


if __name__ == "__main__":
    unittest.main()

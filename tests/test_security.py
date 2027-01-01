import asyncio
from unittest import TestCase
import os
import tempfile
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import security as security_module
from bixie_matator.commands.security import register_security_commands


class FakeCache:
    def __init__(self):
        self.me = {"id": "bot-user"}
        self.servers = {
            "server-1": {
                "id": "server-1",
                "name": "Test server",
                "channels": [
                    {"id": "general", "server_id": "server-1", "kind": "text", "name": "general"},
                    {"id": "honeypot", "server_id": "server-1", "kind": "text", "name": "honeypot"},
                    {"id": "mod-log", "server_id": "server-1", "kind": "text", "name": "mod-log"},
                ],
                "roles": [
                    {"id": "member-role", "name": "Member", "permissions": "0"},
                ],
                "members": [
                    {"user": {"id": "member-1"}, "roles": ["member-role"]},
                ],
            }
        }

    def server(self, server_id):
        return self.servers.get(server_id)

    def channel(self, channel_id):
        for server in self.servers.values():
            for channel in server["channels"]:
                if channel["id"] == channel_id:
                    return channel
        return None

    def member(self, server_id, user_id):
        server = self.servers.get(server_id, {})
        for member in server.get("members", []):
            if member.get("user", {}).get("id") == user_id:
                return member
        return None


class FakeMessages:
    def __init__(self):
        self.deleted = []
        self.sent = []
        self.listed = []

    async def delete(self, channel_id, message_id):
        self.deleted.append((channel_id, message_id))

    async def send(self, channel_id, content=None, **fields):
        self.sent.append((channel_id, content, fields))
        return {"id": f"sent-{len(self.sent)}"}

    async def list(self, channel_id):
        self.listed.append(channel_id)
        return [{"id": f"message-{index}"} for index in range(20)]


class FakeMembers:
    def __init__(self):
        self.edits = []
        self.kicked = []
        self.banned = []
        self.unbanned = []

    async def edit(self, server_id, member_id, **fields):
        self.edits.append((server_id, member_id, fields))

    async def kick(self, server_id, member_id):
        self.kicked.append((server_id, member_id))

    async def ban(self, server_id, member_id, **fields):
        self.banned.append((server_id, member_id, fields))

    async def unban(self, server_id, member_id):
        self.unbanned.append((server_id, member_id))


class FakeInteraction:
    def __init__(self, *, options=None, user_id="admin-user", permissions="3", channel_id="general"):
        self.options = options or {}
        self.user = {"id": user_id}
        self.server_id = "server-1"
        self.channel_id = channel_id
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.replies = []
        self.edits = []
        self.waits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class SecurityTests(TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env_patch = patch.dict(os.environ, {"MATATOR_HOME": self.temp.name})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        self.addCleanup(self.temp.cleanup)
        security_module._SPAM_TRACKER.clear()

        self.bot = Bot(
            "test-token",
            app="test-application",
            test_server="test-server",
        )
        self.bot.cache = FakeCache()
        self.bot.messages = FakeMessages()
        self.bot.members = FakeMembers()
        register_security_commands(self.bot)

    def test_registers_native_security_moderation_and_report_commands(self):
        names = [item["name"] for item in self.bot._definitions]
        self.assertEqual(names, ["security", "security-config", "security-toggle", "mod", "report"])
        self.assertIn("MESSAGE_CREATE", self.bot._events)

    def test_all_registered_command_choice_lists_respect_matator_limit(self):
        for definition in self.bot._definitions:
            for option in definition.get("options", []):
                choices = option.get("choices", [])
                self.assertLessEqual(
                    len(choices),
                    25,
                    f"{definition['name']}.{option.get('name')} has {len(choices)} choices",
                )

    def test_security_toggle_command_preserves_enable_and_disable_actions(self):
        handler = self.bot._handlers[("command", "security-toggle")]
        interaction = FakeInteraction()
        asyncio.run(handler(interaction, action="activar"))
        self.assertTrue(security_module._server_config("server-1")["enabled"])
        asyncio.run(handler(interaction, action="desactivar"))
        self.assertFalse(security_module._server_config("server-1")["enabled"])

    def test_security_configuration_requires_manage_server(self):
        interaction = FakeInteraction(permissions="0")
        handler = self.bot._handlers[("command", "security-config")]
        asyncio.run(handler(interaction, action="enable"))
        self.assertIn("Gestionar servidor", interaction.replies[-1][0])
        self.assertFalse(security_module._server_config("server-1")["enabled"])

    def test_enable_and_honeypot_configuration_are_saved_per_server(self):
        enable = FakeInteraction()
        handler = self.bot._handlers[("command", "security-config")]
        asyncio.run(handler(enable, action="enable"))
        set_honeypot = FakeInteraction()
        asyncio.run(handler(set_honeypot, action="honeypot-set", channel={"id": "honeypot"}))

        config = security_module._server_config("server-1")
        self.assertTrue(config["enabled"])
        self.assertEqual(config["honeypot_channel_id"], "honeypot")

        state = security_module._read_state()
        self.assertIn("server-1", state["servers"])
        self.assertNotIn("discord-server-1", state["servers"])

    def test_honeypot_removes_messages_and_logs_without_auto_banning(self):
        security_module._change_server("server-1", lambda config: config.update({
            "enabled": True,
            "honeypot_channel_id": "honeypot",
            "log_channel_id": "mod-log",
        }))
        handler = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(handler({
            "id": "message-1",
            "server_id": "server-1",
            "channel_id": "honeypot",
            "content": "hello",
            "author": {"id": "member-1"},
        }))

        self.assertEqual(self.bot.messages.deleted, [("honeypot", "message-1")])
        self.assertEqual(len(self.bot.messages.sent), 1)
        self.assertIn("Honeypot", self.bot.messages.sent[0][1])
        self.assertEqual(self.bot.members.kicked, [])
        self.assertEqual(self.bot.members.banned, [])

    def test_blocked_words_are_filtered_when_enabled(self):
        security_module._change_server("server-1", lambda config: config.update({
            "enabled": True,
            "blocked_words": ["badword"],
        }))
        handler = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(handler({
            "id": "message-2",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "This contains BADWORD.",
            "author": {"id": "member-1"},
        }))
        self.assertEqual(self.bot.messages.deleted, [("general", "message-2")])

    def test_exempt_channel_and_bot_messages_are_ignored(self):
        security_module._change_server("server-1", lambda config: config.update({
            "enabled": True,
            "blocked_words": ["blocked"],
            "exempt_channels": ["general"],
        }))
        handler = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(handler({
            "id": "message-3",
            "server_id": "server-1",
            "channel_id": "general",
            "content": "blocked",
            "author": {"id": "member-1"},
        }))
        asyncio.run(handler({
            "id": "message-4",
            "server_id": "server-1",
            "channel_id": "honeypot",
            "content": "blocked",
            "author": {"id": "another-bot", "bot": True},
        }))
        self.assertEqual(self.bot.messages.deleted, [])

    def test_security_event_resolves_server_from_cached_channel_when_event_omits_server_id(self):
        self.bot.cache.servers["server-1"]["channels"][0].pop("server_id", None)
        security_module._change_server("server-1", lambda config: config.update({
            "enabled": True,
            "blocked_words": ["blocked"],
        }))
        handler = self.bot._events["MESSAGE_CREATE"][0]
        asyncio.run(handler({
            "id": "message-cache-fallback",
            "channel_id": "general",
            "content": "blocked",
            "author": {"id": "member-1"},
        }))
        self.assertEqual(self.bot.messages.deleted, [("general", "message-cache-fallback")])

    def test_spam_filter_uses_per_member_window_and_resets_after_trigger(self):
        security_module._change_server("server-1", lambda config: config.update({
            "enabled": True,
            "spam_limit": 3,
            "spam_window_seconds": 8,
        }))
        handler = self.bot._events["MESSAGE_CREATE"][0]
        for index in range(3):
            asyncio.run(handler({
                "id": f"spam-{index}",
                "server_id": "server-1",
                "channel_id": "general",
                "content": f"message {index}",
                "author": {"id": "member-1"},
            }))
        self.assertEqual(self.bot.messages.deleted, [("general", "spam-2")])

    def test_report_is_saved_and_returned_privately(self):
        handler = self.bot._handlers[("command", "report")]
        interaction = FakeInteraction(user_id="member-1")
        asyncio.run(handler(interaction, reason="Please review this behaviour", member={"id": "member-2"}))

        self.assertIn("reporte #1", interaction.replies[-1][0].lower())
        reports = security_module._server_config("server-1")["reports"]
        self.assertEqual(reports[0]["author_id"], "member-1")
        self.assertEqual(reports[0]["target_id"], "member-2")
        self.assertEqual(reports[0]["status"], "open")

    def test_warn_is_persisted_and_can_be_listed(self):
        handler = self.bot._handlers[("command", "mod")]
        warn = FakeInteraction()
        asyncio.run(handler(warn, action="warn", member={"id": "member-1"}, reason="Repeated disruption"))
        self.assertIn("Advertencia registrada", warn.replies[-1][0])

        listing = FakeInteraction()
        asyncio.run(handler(listing, action="warnings", member={"id": "member-1"}))
        self.assertIn("Repeated disruption", listing.replies[-1][0])

    def test_moderation_actions_are_saved_as_durable_server_cases(self):
        handler = self.bot._handlers[("command", "mod")]
        warn = FakeInteraction()
        asyncio.run(handler(warn, action="warn", member={"id": "member-1"}, reason="Repeated disruption"))

        state = security_module._read_state()
        cases = state["servers"]["server-1"]["cases"]
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["action"], "warn")
        self.assertEqual(cases[0]["target_id"], "member-1")
        self.assertEqual(cases[0]["reason"], "Repeated disruption")
        self.assertEqual(state["servers"]["server-1"]["next_case"], 2)

    def test_timeout_uses_native_matator_quiet_field(self):
        handler = self.bot._handlers[("command", "mod")]
        interaction = FakeInteraction()
        asyncio.run(handler(
            interaction,
            action="timeout",
            member={"id": "member-1"},
            reason="Short cooling-off period",
            minutes=15,
        ))
        self.assertEqual(
            self.bot.members.edits,
            [("server-1", "member-1", {"quiet": 15})],
        )
        self.assertIn("Silencio temporal aplicado", interaction.edits[-1][0])

    def test_purge_requires_confirmation_and_is_bounded_to_fifty(self):
        handler = self.bot._handlers[("command", "mod")]
        rejected = FakeInteraction()
        asyncio.run(handler(rejected, action="purge", amount=100, confirm=False))
        self.assertIn("confirm:true", rejected.replies[-1][0])
        self.assertFalse(self.bot.messages.listed)

        accepted = FakeInteraction()
        asyncio.run(handler(accepted, action="purge", amount=50, confirm=True))
        self.assertEqual(self.bot.messages.listed, ["general"])
        self.assertEqual(len(self.bot.messages.deleted), 20)
        self.assertIn("Se eliminaron 20", accepted.edits[-1][0])
        cases = security_module._read_state()["servers"]["server-1"]["cases"]
        self.assertTrue(any(item["action"] == "purge" and item["details"]["deleted"] == 20 for item in cases))


if __name__ == "__main__":
    import unittest
    unittest.main()

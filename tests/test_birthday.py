import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import birthday


class FakeCache:
    def member(self, server_id, user_id):
        if server_id == "server-1" and user_id == "member-1":
            return {"user": {"id": user_id, "username": "ExampleMember"}}
        return None

    def server(self, server_id):
        if server_id != "server-1":
            return None
        return {
            "channels": [
                {"id": "birthdays", "name": "birthdays", "kind": "text"},
                {"id": "voice-1", "name": "voice", "kind": "voice"},
            ],
        }


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content):
        self.sent.append((channel_id, content))


class FakeInteraction:
    def __init__(self, *, action, date=None, channel=None, timezone=None, permissions=0):
        self.user = {"id": "member-1"}
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.options = {
            "action": action,
            "date": date,
            "channel": channel,
            "timezone": timezone,
        }
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class BirthdayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATADOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = SimpleNamespace(cache=FakeCache(), messages=FakeMessages())

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def test_month_day_parser_never_accepts_or_stores_a_birth_year(self):
        self.assertEqual(birthday._parse_month_day("02-29"), "02-29")
        self.assertEqual(birthday._parse_month_day("12-31"), "12-31")
        self.assertIsNone(birthday._parse_month_day("02-30"))
        self.assertIsNone(birthday._parse_month_day("2000-01-01"))
        self.assertIsNone(birthday._parse_month_day(""))

    async def test_opt_in_is_private_and_stores_only_month_and_day(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = self.bot.cache
        birthday.register_birthday_commands(bot)
        interaction = FakeInteraction(action="set", date="05-21")

        await bot._handlers[("command", "birthday")](interaction, action="set", date="05-21")

        saved = birthday._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertEqual(saved, {"date": "05-21", "last_announced": None})
        self.assertNotIn("year", saved)
        self.assertTrue(interaction.replies[0][1]["private"])

    async def test_remove_deletes_the_opt_in_record(self):
        birthday._change_server(
            "server-1",
            lambda config: config["members"].update({
                "member-1": {"date": "05-21", "last_announced": None},
            }),
        )
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = self.bot.cache
        birthday.register_birthday_commands(bot)
        interaction = FakeInteraction(action="remove")

        await bot._handlers[("command", "birthday")](interaction, action="remove")

        self.assertNotIn("member-1", birthday._read_state()["servers"]["server-1"]["members"])
        self.assertIn("eliminó", interaction.replies[0][0])

    async def test_announcement_is_sent_once_for_the_local_server_day(self):
        birthday._change_server(
            "server-1",
            lambda config: (
                config.update({"channel_id": "birthdays", "timezone": "America/Bogota"}),
                config["members"].update({
                    "member-1": {"date": "12-31", "last_announced": None},
                }),
            ),
        )
        now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc).timestamp()

        first = await birthday._run_due_once(self.bot, now=now)
        second = await birthday._run_due_once(self.bot, now=now + 60)

        self.assertEqual(first, {"sent": 1, "failed": 0})
        self.assertEqual(second, {"sent": 0, "failed": 0})
        self.assertEqual(len(self.bot.messages.sent), 1)
        self.assertEqual(self.bot.messages.sent[0][0], "birthdays")
        self.assertIn("ExampleMember", self.bot.messages.sent[0][1])
        saved = birthday._read_state()["servers"]["server-1"]["members"]["member-1"]
        self.assertEqual(saved["last_announced"], "2026-12-31")

    async def test_no_message_is_sent_without_a_configured_channel(self):
        birthday._change_server(
            "server-1",
            lambda config: (
                config.update({"channel_id": None, "timezone": "UTC"}),
                config["members"].update({
                    "member-1": {"date": "12-31", "last_announced": None},
                }),
            ),
        )
        now = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc).timestamp()
        result = await birthday._run_due_once(self.bot, now=now)
        self.assertEqual(result, {"sent": 0, "failed": 0})
        self.assertFalse(self.bot.messages.sent)

    async def test_channel_configuration_requires_manage_server_and_valid_text_channel(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = self.bot.cache
        birthday.register_birthday_commands(bot)

        denied = FakeInteraction(action="set-channel", channel={"id": "birthdays"}, permissions=0)
        await bot._handlers[("command", "birthday")](
            denied, action="set-channel", channel={"id": "birthdays"}
        )
        self.assertIn("Gestionar servidor", denied.replies[0][0])

        allowed = FakeInteraction(
            action="set-channel",
            channel={"id": "birthdays"},
            permissions=birthday.MANAGE_SERVER_PERMISSION,
        )
        await bot._handlers[("command", "birthday")](
            allowed, action="set-channel", channel={"id": "birthdays"}
        )
        self.assertEqual(
            birthday._read_state()["servers"]["server-1"]["channel_id"],
            "birthdays",
        )
        self.assertTrue(allowed.waits)
        self.assertTrue(allowed.edits)

        invalid = FakeInteraction(
            action="set-channel",
            channel={"id": "voice-1"},
            permissions=birthday.MANAGE_SERVER_PERMISSION,
        )
        await bot._handlers[("command", "birthday")](
            invalid, action="set-channel", channel={"id": "voice-1"}
        )
        self.assertIn("canal de texto", invalid.replies[0][0])

    async def test_time_zone_is_validated_before_persisting(self):
        birthday._change_server(
            "server-1",
            lambda config: config.update({"timezone": "UTC"}),
        )
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = self.bot.cache
        birthday.register_birthday_commands(bot)

        invalid = FakeInteraction(
            action="set-timezone",
            timezone="Mars/Olympus",
            permissions=birthday.MANAGE_SERVER_PERMISSION,
        )
        await bot._handlers[("command", "birthday")](
            invalid, action="set-timezone", timezone="Mars/Olympus"
        )
        self.assertIn("zona horaria", invalid.replies[0][0])
        self.assertEqual(birthday._read_state()["servers"]["server-1"]["timezone"], "UTC")

        valid = FakeInteraction(
            action="set-timezone",
            timezone="America/Bogota",
            permissions=birthday.MANAGE_SERVER_PERMISSION,
        )
        await bot._handlers[("command", "birthday")](
            valid, action="set-timezone", timezone="America/Bogota"
        )
        self.assertEqual(birthday._read_state()["servers"]["server-1"]["timezone"], "America/Bogota")

    def test_module_registers_command_and_one_ready_worker(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        birthday.register_birthday_commands(bot)
        self.assertEqual([item["name"] for item in bot._definitions], ["birthday"])
        self.assertIn(("command", "birthday"), bot._handlers)
        self.assertEqual(len(bot._events["READY"]), 1)


if __name__ == "__main__":
    unittest.main()

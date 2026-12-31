import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from matador import Bot

from bixie_matator.commands import role_schedule


class FakeCache:
    def __init__(self):
        self.server_record = {
            "roles": [
                {"id": "server-1", "name": "@everyone", "permissions": "0"},
                {"id": "helper", "name": "Helper", "permissions": "0"},
                {"id": "admin", "name": "Administrator", "permissions": "1"},
            ],
        }
        self.member_record = {"user": {"id": "member-1"}, "roles": []}

    def server(self, server_id):
        return self.server_record if server_id == "server-1" else None

    def member(self, server_id, user_id):
        if server_id == "server-1" and user_id == "member-1":
            return self.member_record
        return None


class FakeMembers:
    def __init__(self):
        self.added = []
        self.removed = []

    async def add_role(self, server_id, user_id, role_id):
        self.added.append((server_id, user_id, role_id))

    async def remove_role(self, server_id, user_id, role_id):
        self.removed.append((server_id, user_id, role_id))


class RoleScheduleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {"MATATOR_HOME": self.temporary.name})
        self.environment.start()
        self.bot = SimpleNamespace(cache=FakeCache(), members=FakeMembers())

    def tearDown(self):
        self.environment.stop()
        self.temporary.cleanup()

    def add_due_schedule(self, action="add", role_id="helper", user_id="member-1"):
        return role_schedule._add_schedule(
            "server-1",
            user_id,
            role_id,
            action,
            1000,
            "moderator-1",
        )

    async def test_due_add_schedule_applies_once_and_marks_completed(self):
        record = self.add_due_schedule()
        result = await role_schedule._run_due_once(self.bot, now=1000)

        self.assertEqual(result["applied"], 1)
        self.assertEqual(self.bot.members.added, [("server-1", "member-1", "helper")])
        saved = role_schedule._read_state()["schedules"][0]
        self.assertEqual(saved["id"], record["id"])
        self.assertEqual(saved["status"], "applied")
        self.assertEqual(saved["completed_at"], 1000)

        second = await role_schedule._run_due_once(self.bot, now=2000)
        self.assertEqual(second["applied"], 0)
        self.assertEqual(len(self.bot.members.added), 1)

    async def test_due_remove_schedule_removes_role(self):
        self.add_due_schedule(action="remove")
        result = await role_schedule._run_due_once(self.bot, now=1000)
        self.assertEqual(result["applied"], 1)
        self.assertEqual(self.bot.members.removed, [("server-1", "member-1", "helper")])

    async def test_privileged_role_is_rejected_and_never_applied(self):
        self.add_due_schedule(role_id="admin")
        result = await role_schedule._run_due_once(self.bot, now=1000)
        self.assertEqual(result["failed"], 1)
        self.assertFalse(self.bot.members.added)
        self.assertEqual(role_schedule._read_state()["schedules"][0]["status"], "failed")

    async def test_missing_member_is_failed_closed(self):
        self.add_due_schedule(user_id="unknown-member")
        result = await role_schedule._run_due_once(self.bot, now=1000)
        self.assertEqual(result["failed"], 1)
        self.assertFalse(self.bot.members.added)

    async def test_transient_error_retries_then_stops_after_three_attempts(self):
        self.add_due_schedule()
        async def fail(*_args):
            raise RuntimeError("temporary API error")
        self.bot.members.add_role = fail

        first = await role_schedule._run_due_once(self.bot, now=1000)
        self.assertEqual(first["retry"], 1)
        saved = role_schedule._read_state()["schedules"][0]
        self.assertEqual(saved["attempts"], 1)
        self.assertEqual(saved["due_at"], 1120)

        second = await role_schedule._run_due_once(self.bot, now=1120)
        third = await role_schedule._run_due_once(self.bot, now=1240)
        self.assertEqual(second["retry"], 1)
        self.assertEqual(third["failed"], 1)
        saved = role_schedule._read_state()["schedules"][0]
        self.assertEqual(saved["attempts"], 3)
        self.assertEqual(saved["status"], "failed")

    def test_module_registers_one_native_command_and_ready_worker(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        role_schedule.register_role_schedule_commands(bot)
        self.assertEqual([item["name"] for item in bot._definitions], ["role-schedule"])
        self.assertIn(("command", "role-schedule"), bot._handlers)
        self.assertEqual(len(bot._events["READY"]), 1)


if __name__ == "__main__":
    unittest.main()

import asyncio
import unittest
from unittest.mock import patch

from bixie_matator.presence import (
    DEFAULT_ROTATING_STATUSES,
    DEFAULT_STATUS_INTERVAL_SECONDS,
    render_status,
    rotate_statuses,
)


class StopRotation(Exception):
    pass


class FakeAccount:
    def __init__(self):
        self.statuses = []

    async def edit_me(self, **fields):
        self.statuses.append(fields)


class FakeBot:
    def __init__(self):
        self.account = FakeAccount()
        self.cache = type("Cache", (), {
            "servers": {
                "server-1": {
                    "members": [
                        {"user": {"id": "member-1"}},
                        {"user": {"id": "member-2"}},
                    ],
                },
                "server-2": {
                    "members": [
                        {"user": {"id": "member-2"}},
                        {"user": {"id": "member-3"}},
                    ],
                },
            },
        })()


class PresenceTests(unittest.TestCase):
    def test_default_status_list_mirrors_the_expanded_bixie_rotation(self):
        self.assertGreaterEqual(len(DEFAULT_ROTATING_STATUSES), 10)
        self.assertEqual(len(DEFAULT_ROTATING_STATUSES), len(set(DEFAULT_ROTATING_STATUSES)))
        self.assertEqual(DEFAULT_STATUS_INTERVAL_SECONDS, 30)
        self.assertTrue(any("{servers}" in status for status in DEFAULT_ROTATING_STATUSES))
        self.assertTrue(any("{members}" in status for status in DEFAULT_ROTATING_STATUSES))
        self.assertTrue(any("{uptime}" in status for status in DEFAULT_ROTATING_STATUSES))

    def test_shared_placeholders_are_resolved_from_matator_cache(self):
        bot = FakeBot()
        with patch("bixie_matator.presence._PROCESS_STARTED_AT", 0):
            rendered = render_status("{servers} servidores · {members} miembros · {uptime} min", bot, now=125)
        self.assertEqual(rendered, "2 servidores · 3 miembros · 2 min")

    def test_member_count_is_marked_unavailable_when_any_server_cache_is_incomplete(self):
        bot = FakeBot()
        bot.cache.servers["server-2"]["members"] = None
        rendered = render_status("{members} miembros", bot)
        self.assertEqual(rendered, "sin datos miembros")

    def test_statuses_rotate_in_order_using_the_native_account_api(self):
        bot = FakeBot()
        waits = 0

        async def stop_after_two_updates(seconds):
            nonlocal waits
            self.assertEqual(seconds, 60)
            waits += 1
            if waits == 2:
                raise StopRotation

        async def run():
            with patch("bixie_matator.presence.asyncio.sleep", side_effect=stop_after_two_updates):
                with self.assertRaises(StopRotation):
                    await rotate_statuses(bot, ("First status", "Second status"), 60)

        asyncio.run(run())
        self.assertEqual(
            bot.account.statuses,
            [{"status": "First status"}, {"status": "Second status"}],
        )

    def test_empty_status_list_does_not_call_the_api(self):
        bot = FakeBot()
        asyncio.run(rotate_statuses(bot, (), 30))
        self.assertEqual(bot.account.statuses, [])

    def test_statuses_are_trimmed_and_limited_to_one_hundred_characters(self):
        bot = FakeBot()

        async def stop_after_one_update(seconds):
            raise StopRotation

        async def run():
            with patch("bixie_matator.presence.asyncio.sleep", side_effect=stop_after_one_update):
                with self.assertRaises(StopRotation):
                    await rotate_statuses(bot, ("  " + "x" * 120 + "  ",), 30)

        asyncio.run(run())
        self.assertEqual(bot.account.statuses, [{"status": "x" * 100}])


if __name__ == "__main__":
    unittest.main()

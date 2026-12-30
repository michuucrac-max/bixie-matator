import asyncio
import unittest
from unittest.mock import patch

from bixie_matator.presence import DEFAULT_ROTATING_STATUSES, rotate_statuses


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


class PresenceTests(unittest.TestCase):
    def test_default_status_list_contains_several_distinct_messages(self):
        self.assertGreaterEqual(len(DEFAULT_ROTATING_STATUSES), 3)
        self.assertEqual(len(DEFAULT_ROTATING_STATUSES), len(set(DEFAULT_ROTATING_STATUSES)))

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
        asyncio.run(rotate_statuses(bot, (), 60))
        self.assertEqual(bot.account.statuses, [])

    def test_statuses_are_trimmed_and_limited_to_one_hundred_characters(self):
        bot = FakeBot()
        waits = 0

        async def stop_after_one_update(seconds):
            nonlocal waits
            waits += 1
            raise StopRotation

        async def run():
            with patch("bixie_matator.presence.asyncio.sleep", side_effect=stop_after_one_update):
                with self.assertRaises(StopRotation):
                    await rotate_statuses(bot, ("  " + "x" * 120 + "  ",), 60)

        asyncio.run(run())
        self.assertEqual(bot.account.statuses, [{"status": "x" * 100}])


if __name__ == "__main__":
    unittest.main()

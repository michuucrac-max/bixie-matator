import unittest
from types import SimpleNamespace

from matador import Bot

from bixie_matator.commands.invites import (
    CREATE_INVITES_PERMISSION,
    register_invite_commands,
)


class FakeInvites:
    def __init__(self, create_response=None, list_response=None):
        self.create_response = create_response or {"code": "ABCD1234"}
        self.list_response = list_response if list_response is not None else []
        self.created_for = []
        self.listed_for = []

    async def create(self, server_id):
        self.created_for.append(server_id)
        return self.create_response

    async def list(self, server_id):
        self.listed_for.append(server_id)
        return self.list_response


class FakeInteraction:
    def __init__(self, permissions=CREATE_INVITES_PERMISSION):
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class InviteCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self, invites):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.invites = invites
        register_invite_commands(bot)
        return bot

    async def test_invite_uses_url_returned_by_native_api(self):
        api = FakeInvites({"code": "ABCD1234", "url": "https://matador.example/i/ABCD1234"})
        bot = self.make_bot(api)
        interaction = FakeInteraction()

        await bot._handlers[("command", "invite")](interaction)

        self.assertEqual(api.created_for, ["server-1"])
        self.assertEqual(interaction.waits[0][1]["private"], True)
        self.assertIn("https://matador.example/i/ABCD1234", interaction.edits[0][0])

    async def test_invite_does_not_invent_url_when_api_returns_only_code(self):
        bot = self.make_bot(FakeInvites({"code": "ABCD1234"}))
        interaction = FakeInteraction()

        await bot._handlers[("command", "invite")](interaction)

        self.assertIn("ABCD1234", interaction.edits[0][0])
        self.assertIn("has not guessed one", interaction.edits[0][0])
        self.assertNotIn("https://", interaction.edits[0][0])

    async def test_invites_list_uses_only_values_returned_by_api(self):
        api = FakeInvites(list_response=[
            {"code": "ONE23456", "uses": 2},
            {"code": "TWO23456", "url": "https://matador.example/i/TWO23456"},
        ])
        bot = self.make_bot(api)
        interaction = FakeInteraction()

        await bot._handlers[("command", "invites")](interaction)

        self.assertEqual(api.listed_for, ["server-1"])
        self.assertIn("ONE23456", interaction.edits[0][0])
        self.assertIn("https://matador.example/i/TWO23456", interaction.edits[0][0])

    async def test_invite_commands_require_create_invites_or_admin(self):
        bot = self.make_bot(FakeInvites())
        interaction = FakeInteraction(permissions=1 << 2)

        await bot._handlers[("command", "invite")](interaction)

        self.assertIn("Create invites permission", interaction.replies[0][0])
        self.assertFalse(interaction.waits)

    def test_module_registers_two_native_invite_commands(self):
        bot = self.make_bot(FakeInvites())
        self.assertEqual([item["name"] for item in bot._definitions], ["invite", "invites"])
        self.assertEqual(
            set(bot._handlers),
            {("command", "invite"), ("command", "invites")},
        )


if __name__ == "__main__":
    unittest.main()

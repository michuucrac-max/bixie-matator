import asyncio
import unittest
from types import SimpleNamespace

from matador import Bot

from bixie_matator.commands.uploads import (
    ATTACH_FILES_PERMISSION,
    MAX_FILE_BYTES,
    _safe_filename,
    register_upload_commands,
)


class FakeCache:
    def server(self, server_id):
        if server_id != "server-1":
            return None
        return {
            "channels": [
                {"id": "general", "kind": "text"},
                {"id": "voice-1", "kind": "voice"},
            ],
        }

    def member(self, server_id, user_id):
        return {"user": {"username": "ExampleMember"}} if (server_id, user_id) == ("server-1", "member-1") else None


class FakeDMs:
    async def open(self, users):
        return {"id": "dm-1", "users": users}


class FakeFiles:
    def __init__(self, payload=b"file-data"):
        self.payload = payload
        self.downloaded = []

    async def get(self, file_id, name):
        self.downloaded.append((file_id, name))
        return self.payload


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content=None, **fields):
        self.sent.append((channel_id, content, fields))
        return {"id": f"message-{len(self.sent)}"}


class FakeInteraction:
    def __init__(self, permissions=ATTACH_FILES_PERMISSION):
        self.data = {"server_id": "server-1", "permissions": permissions}
        self.user = {"id": "member-1"}
        self.replies = []
        self.waits = []
        self.edits = []

    async def reply(self, content=None, **fields):
        self.replies.append((content, fields))

    async def wait(self, content=None, **fields):
        self.waits.append((content, fields))

    async def edit(self, content=None, **fields):
        self.edits.append((content, fields))


class UploadCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self, *, payload=b"file-data", incoming=None):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = FakeCache()
        bot.dms = FakeDMs()
        bot.files = FakeFiles(payload)
        bot.messages = FakeMessages()

        async def wait_for(event, check=None, timeout=None):
            self.assertEqual(event, "MESSAGE_CREATE")
            self.assertEqual(timeout, 180)
            if isinstance(incoming, BaseException):
                raise incoming
            self.assertTrue(check(incoming))
            return incoming

        bot.wait_for = wait_for
        register_upload_commands(bot)
        return bot

    async def test_private_file_is_downloaded_and_forwarded_with_attribution(self):
        incoming = {
            "channel_id": "dm-1",
            "author": {"id": "member-1", "bot": False},
            "content": "",
            "files": [{"id": "file-1", "name": "image.png", "kind": "image/png", "size": 9}],
        }
        bot = self.make_bot(incoming=incoming)
        interaction = FakeInteraction()
        await bot._handlers[("command", "upload-file")](interaction, channel={"id": "general"})

        self.assertEqual(bot.files.downloaded, [("file-1", "image.png")])
        publication = next(item for item in bot.messages.sent if item[0] == "general")
        self.assertIn("ExampleMember", publication[1])
        self.assertEqual(publication[2]["files"], [("image.png", b"file-data")])
        self.assertTrue(interaction.waits[0][1]["private"])
        self.assertIn("Se compartieron 1 archivo", interaction.edits[-1][0])

    async def test_upload_requires_attach_files_or_admin(self):
        incoming = {"channel_id": "dm-1", "author": {"id": "member-1"}, "files": []}
        bot = self.make_bot(incoming=incoming)
        interaction = FakeInteraction(permissions=1 << 2)
        await bot._handlers[("command", "upload-file")](interaction, channel={"id": "general"})
        self.assertIn("Adjuntar archivos", interaction.replies[0][0])
        self.assertFalse(bot.messages.sent)

    async def test_destination_must_be_a_text_channel_in_same_server(self):
        bot = self.make_bot()
        interaction = FakeInteraction()
        await bot._handlers[("command", "upload-file")](interaction, channel={"id": "voice-1"})
        self.assertIn("canal de texto o anuncios", interaction.replies[0][0])
        self.assertFalse(interaction.waits)

    async def test_executable_files_are_rejected_before_download(self):
        incoming = {
            "channel_id": "dm-1",
            "author": {"id": "member-1"},
            "files": [{"id": "file-1", "name": "installer.exe"}],
        }
        bot = self.make_bot(incoming=incoming)
        interaction = FakeInteraction()
        await bot._handlers[("command", "upload-file")](interaction, channel={"id": "general"})
        self.assertFalse(bot.files.downloaded)
        self.assertIn("extensión ejecutable", interaction.edits[-1][0])

    async def test_file_size_limit_is_enforced(self):
        incoming = {
            "channel_id": "dm-1",
            "author": {"id": "member-1"},
            "files": [{"id": "file-1", "name": "large.png"}],
        }
        bot = self.make_bot(payload=b"x" * (MAX_FILE_BYTES + 1), incoming=incoming)
        interaction = FakeInteraction()
        await bot._handlers[("command", "upload-file")](interaction, channel={"id": "general"})
        self.assertIn("supera los 8 MiB", interaction.edits[-1][0])
        self.assertFalse(any(item[0] == "general" for item in bot.messages.sent))

    async def test_upload_timeout_is_reported(self):
        bot = self.make_bot(incoming=asyncio.TimeoutError())
        interaction = FakeInteraction()
        await bot._handlers[("command", "upload-file")](interaction, channel={"id": "general"})
        self.assertIn("venció", interaction.edits[-1][0])

    def test_filename_cannot_escape_paths_or_keep_control_characters(self):
        self.assertEqual(_safe_filename("../../safe name.png"), "safe name.png")
        self.assertEqual(_safe_filename("..\\folder\\photo.png"), "photo.png")
        self.assertNotIn("\n", _safe_filename("bad\nname.png"))

    def test_module_registers_one_native_upload_command(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_upload_commands(bot)
        self.assertEqual([item["name"] for item in bot._definitions], ["upload-file"])
        self.assertIn(("command", "upload-file"), bot._handlers)


if __name__ == "__main__":
    unittest.main()

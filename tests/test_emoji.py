import asyncio
import unittest
from types import SimpleNamespace

from matador import Bot

from bixie_matator.commands.emoji import (
    MAX_EMOJI_IMAGE_BYTES,
    register_emoji_commands,
)


class FakeCache:
    def __init__(self):
        self.record = {
            "emoji": [
                {"id": "emoji-1", "name": "wave", "picture": "u-wave"},
            ],
        }

    def server(self, server_id):
        return self.record if server_id == "server-1" else None


class FakeDMs:
    async def open(self, users):
        return {"id": "dm-1", "users": users}


class FakeFiles:
    def __init__(self, data=b"image-data", picture=b"u-new-picture"):
        self.data = data
        self.picture = picture
        self.downloaded = []
        self.uploaded = []

    async def get(self, file_id, name):
        self.downloaded.append((file_id, name))
        return self.data

    async def upload_media(self, data, content_type):
        self.uploaded.append((data, content_type))
        return self.picture


class FakeServers:
    def __init__(self):
        self.added = []
        self.deleted = []

    async def add_emoji(self, server_id, **fields):
        self.added.append((server_id, fields))

    async def delete_emoji(self, server_id, emoji):
        self.deleted.append((server_id, emoji))


class FakeMessages:
    def __init__(self):
        self.sent = []

    async def send(self, channel_id, content=None, **fields):
        self.sent.append((channel_id, content, fields))


class FakeInteraction:
    def __init__(self, permissions=(1 << 1)):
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


class EmojiCommandTests(unittest.IsolatedAsyncioTestCase):
    def make_bot(self, incoming=None, *, file_data=b"image-data", picture=b"u-new-picture"):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        bot.cache = FakeCache()
        bot.dms = FakeDMs()
        bot.files = FakeFiles(file_data, picture)
        bot.servers = FakeServers()
        bot.messages = FakeMessages()

        async def wait_for(event, check=None, timeout=None):
            self.assertEqual(event, "MESSAGE_CREATE")
            self.assertEqual(timeout, 180)
            if isinstance(incoming, BaseException):
                raise incoming
            self.assertTrue(check(incoming))
            return incoming

        bot.wait_for = wait_for
        register_emoji_commands(bot)
        return bot

    async def test_add_emoji_downloads_private_gif_and_uses_uploaded_media_name(self):
        incoming = {
            "channel_id": "dm-1",
            "author": {"id": "member-1", "bot": False},
            "files": [{
                "id": "file-1",
                "name": "animated.gif",
                "kind": "image/gif",
                "size": 10,
            }],
        }
        bot = self.make_bot(incoming)
        interaction = FakeInteraction()
        await bot._handlers[("command", "emoji")](interaction, action="add", name="Bixie Dance")

        self.assertEqual(bot.files.downloaded, [("file-1", "animated.gif")])
        self.assertEqual(bot.files.uploaded, [(b"image-data", "image/gif")])
        self.assertEqual(
            bot.servers.added,
            [("server-1", {"name": "bixie_dance", "picture": "u-new-picture"})],
        )
        self.assertIn("SERVER_UPDATE", interaction.edits[-1][0])

    async def test_add_emoji_requires_admin_or_manage_server(self):
        bot = self.make_bot()
        interaction = FakeInteraction(permissions=1 << 2)
        await bot._handlers[("command", "emoji")](interaction, action="add", name="new")
        self.assertIn("Gestionar servidor", interaction.replies[0][0])
        self.assertFalse(interaction.waits)

    async def test_add_emoji_rejects_non_image_before_media_upload(self):
        incoming = {
            "channel_id": "dm-1",
            "author": {"id": "member-1"},
            "files": [{"id": "file-1", "name": "document.pdf", "kind": "application/pdf", "size": 100}],
        }
        bot = self.make_bot(incoming)
        interaction = FakeInteraction()
        await bot._handlers[("command", "emoji")](interaction, action="add", name="new")
        self.assertFalse(bot.files.downloaded)
        self.assertFalse(bot.files.uploaded)
        self.assertIn("Solo se admiten imágenes PNG, JPEG, WebP y GIF", interaction.edits[-1][0])

    async def test_add_emoji_checks_image_size_limit(self):
        incoming = {
            "channel_id": "dm-1",
            "author": {"id": "member-1"},
            "files": [{
                "id": "file-1", "name": "too-large.png",
                "kind": "image/png", "size": MAX_EMOJI_IMAGE_BYTES + 1,
            }],
        }
        bot = self.make_bot(incoming)
        interaction = FakeInteraction()
        await bot._handlers[("command", "emoji")](interaction, action="add", name="new")
        self.assertFalse(bot.files.downloaded)
        self.assertIn("5 MiB", interaction.edits[-1][0])

    async def test_existing_emoji_name_is_not_duplicated(self):
        bot = self.make_bot()
        interaction = FakeInteraction()
        await bot._handlers[("command", "emoji")](interaction, action="add", name="wave")
        self.assertIn("ya existe", interaction.replies[0][0])
        self.assertFalse(interaction.waits)

    async def test_list_reads_cached_emoji_names_privately(self):
        bot = self.make_bot()
        interaction = FakeInteraction(permissions=0)
        await bot._handlers[("command", "emoji")](interaction, action="list")
        self.assertTrue(interaction.replies[0][1]["private"])
        self.assertIn("wave", interaction.replies[0][0])

    async def test_delete_uses_known_cached_emoji_name(self):
        bot = self.make_bot()
        interaction = FakeInteraction()
        await bot._handlers[("command", "emoji")](interaction, action="delete", name="wave")
        self.assertEqual(bot.servers.deleted, [("server-1", "wave")])
        self.assertTrue(interaction.waits)
        self.assertIn("SERVER_UPDATE", interaction.edits[-1][0])

    async def test_delete_refuses_unknown_names(self):
        bot = self.make_bot()
        interaction = FakeInteraction()
        await bot._handlers[("command", "emoji")](interaction, action="delete", name="unknown")
        self.assertIn("no está en la caché", interaction.replies[0][0])
        self.assertFalse(bot.servers.deleted)

    def test_module_registers_one_native_emoji_command(self):
        bot = Bot("test-token", app="test-application", test_server="test-server")
        register_emoji_commands(bot)
        self.assertEqual([item["name"] for item in bot._definitions], ["emoji"])
        self.assertIn(("command", "emoji"), bot._handlers)


if __name__ == "__main__":
    unittest.main()

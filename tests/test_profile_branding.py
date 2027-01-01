import unittest
from unittest.mock import AsyncMock, patch

from bixie_matator.profile_branding import (
    _validate_source_url,
    apply_profile_banner,
)


class FakeFiles:
    def __init__(self):
        self.uploads = []

    async def upload_media(self, data, content_type):
        self.uploads.append((data, content_type))
        return "u-bixie-profile-banner"


class FakeAccount:
    def __init__(self):
        self.updates = []

    async def edit_me(self, **fields):
        self.updates.append(fields)


class FakeBot:
    def __init__(self):
        self.files = FakeFiles()
        self.account = FakeAccount()


class ProfileBrandingTests(unittest.IsolatedAsyncioTestCase):
    def test_source_url_must_be_a_discord_attachment(self):
        parsed = _validate_source_url(
            "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok"
        )
        self.assertEqual(parsed.hostname, "cdn.discordapp.com")
        with self.assertRaisesRegex(ValueError, "CDN de Discord"):
            _validate_source_url("https://example.com/banner.gif")

    async def test_banner_is_uploaded_and_applied_to_global_matator_profile(self):
        bot = FakeBot()
        image = b"GIF89a-test-image"
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(image, "image/gif")),
        ):
            result = await apply_profile_banner(
                bot,
                "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
            )

        self.assertEqual(bot.files.uploads, [(image, "image/gif")])
        self.assertEqual(bot.account.updates, [{"banner": "u-bixie-profile-banner"}])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["bytes"], len(image))
        self.assertEqual(result["content_type"], "image/gif")

    async def test_missing_media_name_does_not_change_profile(self):
        bot = FakeBot()
        bot.files.upload_media = AsyncMock(return_value="")
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(b"gif", "image/gif")),
        ):
            with self.assertRaisesRegex(RuntimeError, "identificador"):
                await apply_profile_banner(
                    bot,
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
                )
        self.assertEqual(bot.account.updates, [])


if __name__ == "__main__":
    unittest.main()

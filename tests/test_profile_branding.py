import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageSequence

from bixie_matator.profile_branding import (
    _detect_image_content_type,
    _validate_source_url,
    apply_profile_banner,
    prepare_profile_banner,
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
        self.banner = ""

    async def edit_me(self, **fields):
        self.updates.append(fields)
        self.banner = fields.get("banner", self.banner)
        return {"banner": self.banner}

    async def me(self):
        return {"banner": self.banner}


class FakeBot:
    def __init__(self):
        self.files = FakeFiles()
        self.account = FakeAccount()


def make_gif(size=(508, 335)):
    frames = [
        Image.new("RGBA", size, (80, 40, 160, 255)),
        Image.new("RGBA", size, (100, 60, 180, 255)),
    ]
    output = BytesIO()
    frames[0].save(
        output,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=[80, 120],
        loop=0,
        disposal=2,
    )
    return output.getvalue()


class ProfileBrandingTests(unittest.IsolatedAsyncioTestCase):
    def test_image_format_is_detected_from_bytes_not_the_filename(self):
        self.assertEqual(
            _detect_image_content_type(b"GIF89a\\x00\\x00"),
            "image/gif",
        )
        self.assertEqual(
            _detect_image_content_type(b"\\x89PNG\\r\\n\\x1a\\nrest"),
            "image/png",
        )
        self.assertEqual(
            _detect_image_content_type(b"\\xff\\xd8\\xffrest"),
            "image/jpeg",
        )
        self.assertEqual(
            _detect_image_content_type(b"RIFF1234WEBPrest"),
            "image/webp",
        )
        self.assertIsNone(
            _detect_image_content_type(b"<!doctype html><html>expired</html>")
        )

    def test_source_url_must_be_a_discord_attachment(self):
        parsed = _validate_source_url(
            "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok"
        )
        self.assertEqual(parsed.hostname, "cdn.discordapp.com")
        with self.assertRaisesRegex(ValueError, "CDN de Discord"):
            _validate_source_url("https://example.com/banner.gif")

    def test_small_animated_gif_is_upscaled_without_losing_frames_or_timing(self):
        prepared, dimensions = prepare_profile_banner(make_gif(), "image/gif")
        image = Image.open(BytesIO(prepared))
        self.assertEqual(image.format, "GIF")
        self.assertEqual(image.size, (680, 449))
        self.assertEqual(image.n_frames, 2)
        self.assertEqual(dimensions["original_width"], 508)
        self.assertEqual(dimensions["original_height"], 335)
        self.assertEqual(dimensions["width"], 680)
        self.assertEqual(dimensions["height"], 449)
        self.assertEqual(dimensions["frames"], 2)
        durations = [frame.info.get("duration") for frame in ImageSequence.Iterator(image)]
        self.assertEqual(durations, [80, 120])

    def test_image_already_large_enough_is_not_reencoded(self):
        source = make_gif((800, 300))
        prepared, dimensions = prepare_profile_banner(source, "image/gif")
        self.assertEqual(prepared, source)
        self.assertEqual(dimensions["width"], 800)
        self.assertEqual(dimensions["height"], 300)
        self.assertEqual(dimensions["frames"], 2)

    async def test_banner_is_uploaded_applied_and_confirmed_on_global_matator_profile(self):
        bot = FakeBot()
        image = make_gif()
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(image, "image/gif")),
        ):
            result = await apply_profile_banner(
                bot,
                "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
            )

        uploaded, content_type = bot.files.uploads[0]
        prepared = Image.open(BytesIO(uploaded))
        self.assertEqual(content_type, "image/gif")
        self.assertEqual(prepared.size, (680, 449))
        self.assertEqual(prepared.n_frames, 2)
        self.assertEqual(bot.account.updates, [{"banner": "u-bixie-profile-banner"}])
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["content_type"], "image/gif")
        self.assertEqual(result["width"], 680)
        self.assertEqual(result["height"], 449)
        self.assertEqual(result["frames"], 2)

    async def test_missing_media_name_does_not_change_profile(self):
        bot = FakeBot()
        bot.files.upload_media = AsyncMock(return_value="")
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(make_gif(), "image/gif")),
        ):
            with self.assertRaisesRegex(RuntimeError, "identificador"):
                await apply_profile_banner(
                    bot,
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
                )
        self.assertEqual(bot.account.updates, [])

    async def test_api_returning_the_previous_banner_is_not_reported_as_success(self):
        bot = FakeBot()
        bot.account.banner = "old-profile-banner"
        bot.account.edit_me = AsyncMock()
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(make_gif(), "image/gif")),
        ):
            with self.assertRaisesRegex(RuntimeError, "banner anterior"):
                await apply_profile_banner(
                    bot,
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
                )
        self.assertEqual(bot.account.banner, "old-profile-banner")

    async def test_unconfirmed_banner_is_reported_as_failure(self):
        bot = FakeBot()
        bot.account.me = AsyncMock(return_value={"banner": ""})
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(make_gif(), "image/gif")),
        ):
            with self.assertRaisesRegex(RuntimeError, "no confirmó"):
                await apply_profile_banner(
                    bot,
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
                )


if __name__ == "__main__":
    unittest.main()

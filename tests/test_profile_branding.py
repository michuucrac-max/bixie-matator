import unittest
from io import BytesIO
from unittest.mock import AsyncMock, patch

from PIL import Image, ImageSequence

from bixie_matator.profile_branding import (
    _detect_image_content_type,
    _validate_source_url,
    apply_profile_banner,
    download_profile_banner,
    prepare_profile_banner,
)


class FakeFiles:
    def __init__(self):
        self.uploads = []

    async def upload_media(self, data, content_type):
        self.uploads.append((data, content_type))
        return "u-bixie-profile-banner"


class FakeBot:
    def __init__(self):
        self.files = FakeFiles()
        self.requests = []
        self.patch_response = {"banner": "u-bixie-profile-banner"}

    async def request(self, method, route, **options):
        self.requests.append((method, route, options))
        return self.patch_response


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


class FakeContent:
    def __init__(self, chunks):
        self.chunks = chunks

    async def iter_chunked(self, chunk_size):
        for chunk in self.chunks:
            yield chunk


class FakeResponse:
    status = 200
    url = "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif"

    def __init__(self, chunks, declared_size):
        self.content = FakeContent(chunks)
        self.headers = {
            "Content-Length": str(declared_size),
            "Content-Type": "image/gif",
        }

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class FakeSession:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    def get(self, source_url, allow_redirects=True):
        return self.response


class ProfileBrandingTests(unittest.IsolatedAsyncioTestCase):
    def test_image_format_is_detected_from_bytes_not_the_filename(self):
        self.assertEqual(
            _detect_image_content_type(b"GIF89a\x00\x00"),
            "image/gif",
        )
        self.assertEqual(
            _detect_image_content_type(b"\x89PNG\r\n\x1a\nrest"),
            "image/png",
        )
        self.assertEqual(
            _detect_image_content_type(b"\xff\xd8\xffrest"),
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

    async def test_download_reads_the_entire_gif_across_multiple_chunks(self):
        source = make_gif((800, 300))
        chunks = [source[:17], source[17:113], source[113:]]
        session = FakeSession(FakeResponse(chunks, len(source)))
        with patch(
            "bixie_matator.profile_branding.aiohttp.ClientSession",
            return_value=session,
        ):
            downloaded, content_type = await download_profile_banner(
                "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok"
            )

        self.assertEqual(downloaded, source)
        self.assertEqual(content_type, "image/gif")

    async def test_download_rejects_a_response_shorter_than_content_length(self):
        source = make_gif((800, 300))
        session = FakeSession(FakeResponse([source[:-10]], len(source)))
        with patch(
            "bixie_matator.profile_branding.aiohttp.ClientSession",
            return_value=session,
        ):
            with self.assertRaisesRegex(RuntimeError, "llegó incompleta"):
                await download_profile_banner(
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok"
                )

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
        self.assertEqual(
            bot.requests,
            [("PATCH", "/me", {"body": {"banner": "u-bixie-profile-banner"}})],
        )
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
        self.assertEqual(bot.requests, [])

    async def test_patch_response_without_banner_is_not_reported_as_success(self):
        bot = FakeBot()
        bot.patch_response = {}
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(make_gif(), "image/gif")),
        ):
            with self.assertRaisesRegex(RuntimeError, "PATCH /me"):
                await apply_profile_banner(
                    bot,
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
                )
        self.assertEqual(
            bot.requests,
            [("PATCH", "/me", {"body": {"banner": "u-bixie-profile-banner"}})],
        )

    async def test_patch_response_with_empty_banner_is_not_reported_as_success(self):
        bot = FakeBot()
        bot.patch_response = {"banner": ""}
        with patch(
            "bixie_matator.profile_branding.download_profile_banner",
            new=AsyncMock(return_value=(make_gif(), "image/gif")),
        ):
            with self.assertRaisesRegex(RuntimeError, "PATCH /me"):
                await apply_profile_banner(
                    bot,
                    "https://cdn.discordapp.com/attachments/1578097808995782769/1586470292425806035/banner.gif?sig=ok",
                )



if __name__ == "__main__":
    unittest.main()

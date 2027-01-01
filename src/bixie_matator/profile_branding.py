"""Apply Bixie's existing animated profile banner to the Matator bot account."""

from __future__ import annotations

import logging
import mimetypes
from urllib.parse import urlsplit

import aiohttp

log = logging.getLogger("bixie_matator.branding")

MAX_BANNER_BYTES = 10 * 1024 * 1024
_ALLOWED_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def _validate_source_url(value: str):
    parsed = urlsplit(str(value or "").strip())
    if (
        parsed.scheme != "https"
        or parsed.hostname != "cdn.discordapp.com"
        or not parsed.path.startswith("/attachments/")
        or len(parsed.path.split("/")) < 5
    ):
        raise ValueError("El banner debe ser un adjunto HTTPS del CDN de Discord.")
    return parsed


async def download_profile_banner(source_url: str) -> tuple[bytes, str]:
    """Download one known Bixie Discord attachment with strict host and size limits."""
    parsed = _validate_source_url(source_url)
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(source_url, allow_redirects=True) as response:
            final_url = urlsplit(str(response.url))
            if final_url.scheme != "https" or final_url.hostname != parsed.hostname:
                raise ValueError("La descarga del banner salió del CDN de Discord.")
            if response.status != 200:
                raise RuntimeError(f"Discord CDN respondió HTTP {response.status} al descargar el banner.")
            try:
                declared_size = int(response.headers.get("Content-Length", "0"))
            except (TypeError, ValueError):
                declared_size = 0
            if declared_size > MAX_BANNER_BYTES:
                raise ValueError("El GIF del banner supera el límite de 10 MB.")

            content_type = str(response.headers.get("Content-Type", "")).split(";", 1)[0].strip().lower()
            if content_type not in _ALLOWED_TYPES:
                guessed, _ = mimetypes.guess_type(final_url.path)
                content_type = guessed if guessed in _ALLOWED_TYPES else ""
            if not content_type:
                raise ValueError("El adjunto del banner no es PNG, JPEG, WebP o GIF.")

            data = await response.content.read(MAX_BANNER_BYTES + 1)
            if not data:
                raise ValueError("El adjunto del banner está vacío.")
            if len(data) > MAX_BANNER_BYTES:
                raise ValueError("El GIF del banner supera el límite de 10 MB.")
            return data, content_type


async def apply_profile_banner(bot, source_url: str) -> dict[str, object]:
    """Upload the existing Bixie banner and set it on the global Matator bot profile."""
    data, content_type = await download_profile_banner(source_url)
    media_name = await bot.files.upload_media(data, content_type)
    if not isinstance(media_name, str) or not media_name.strip():
        raise RuntimeError("Matator no devolvió el identificador de la imagen subida.")
    await bot.account.edit_me(banner=media_name.strip())
    log.info(
        "Applied the existing Bixie profile banner to Matator (%d bytes, %s).",
        len(data),
        content_type,
    )
    return {"status": "applied", "bytes": len(data), "content_type": content_type}

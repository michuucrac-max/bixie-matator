"""Apply Bixie's existing animated profile banner to the Matator bot account."""

from __future__ import annotations

import logging
from io import BytesIO
from math import ceil
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, ImageSequence, UnidentifiedImageError

log = logging.getLogger("bixie_matator.branding")

MAX_BANNER_BYTES = 8 * 1024 * 1024
# Keep the shared Bixie banner compatible with the 680 px profile-banner
# width used by the source platform, without cropping or stretching its art.
MIN_BANNER_WIDTH = 680
MIN_BANNER_HEIGHT = 240
_ALLOWED_TYPES = {"image/png", "image/jpeg", "image/webp", "image/gif"}


def _detect_image_content_type(data: bytes) -> str | None:
    """Identify supported image formats from their binary signatures, not filenames."""
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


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
                raise ValueError("El GIF del banner supera el límite de 8 MB.")

            response_content_type = (
                str(response.headers.get("Content-Type", ""))
                .split(";", 1)[0]
                .strip()
                .lower()
            )

            # Stream the complete response. StreamReader.read(n) may return
            # fewer than n bytes as soon as some data is available; treating
            # that partial chunk as the whole GIF caused Pillow's truncated-file
            # error during frame decoding.
            chunks: list[bytes] = []
            downloaded_size = 0
            async for chunk in response.content.iter_chunked(64 * 1024):
                downloaded_size += len(chunk)
                if downloaded_size > MAX_BANNER_BYTES:
                    raise ValueError("El GIF del banner supera el límite de 8 MB.")
                chunks.append(chunk)

            data = b"".join(chunks)
            if not data:
                raise ValueError("El adjunto del banner está vacío.")
            if declared_size and len(data) != declared_size:
                raise RuntimeError(
                    "La descarga del banner llegó incompleta: "
                    f"Discord anunció {declared_size} bytes y se recibieron {len(data)}."
                )

            # Discord can return an HTML error document for an unavailable signed
            # attachment URL. Never trust the ".gif" suffix to relabel that page
            # as an image; inspect the actual bytes before Pillow receives them.
            detected_content_type = _detect_image_content_type(data)
            if detected_content_type not in _ALLOWED_TYPES:
                raise ValueError(
                    "Discord CDN no entregó una imagen válida "
                    f"(HTTP {response.status}, Content-Type: "
                    f"{response_content_type or 'ausente'}, {len(data)} bytes). "
                    "El enlace del adjunto puede haber caducado o la respuesta puede "
                    "ser una página de error; vuelve a obtener el adjunto desde el canal de imágenes."
                )

            if (
                response_content_type in _ALLOWED_TYPES
                and response_content_type != detected_content_type
            ):
                log.warning(
                    "The Discord banner response declared %s but its file signature is %s; "
                    "using the detected format.",
                    response_content_type,
                    detected_content_type,
                )

            return data, detected_content_type


def prepare_profile_banner(data: bytes, content_type: str) -> tuple[bytes, dict[str, int]]:
    """Validate dimensions and upscale small images while preserving aspect ratio and GIF frames."""
    try:
        image = Image.open(BytesIO(data))
    except (UnidentifiedImageError, OSError) as error:
        raise ValueError("El archivo del banner no es una imagen válida.") from error

    with image:
        image_format = str(image.format or "").upper()
        width, height = image.size
        frame_count = int(getattr(image, "n_frames", 1))
        if image_format not in {"PNG", "JPEG", "WEBP", "GIF"}:
            raise ValueError("El formato real del banner no es PNG, JPEG, WebP o GIF.")
        if width < 1 or height < 1:
            raise ValueError("El banner tiene dimensiones inválidas.")
        if width * height > 40_000_000 or frame_count > 600:
            raise ValueError("El banner supera los límites de procesamiento de imagen.")

        scale = max(
            1.0,
            MIN_BANNER_WIDTH / width,
            MIN_BANNER_HEIGHT / height,
        )
        if scale == 1.0:
            return data, {
                "original_width": width,
                "original_height": height,
                "width": width,
                "height": height,
                "frames": frame_count,
            }

        target_size = (ceil(width * scale), ceil(height * scale))
        durations: list[int] = []
        resized_frames: list[Image.Image] = []

        if image_format == "GIF" or frame_count > 1:
            for frame in ImageSequence.Iterator(image):
                duration = frame.info.get("duration", image.info.get("duration", 100))
                durations.append(max(20, int(duration)))
                resized_frames.append(
                    frame.convert("RGBA").resize(target_size, Image.Resampling.LANCZOS)
                )

            output = BytesIO()
            options = {
                "save_all": True,
                "append_images": resized_frames[1:],
                "duration": durations,
                "loop": image.info.get("loop", 0),
            }
            if image_format == "GIF":
                resized_frames[0].save(
                    output,
                    format="GIF",
                    disposal=2,
                    optimize=True,
                    **options,
                )
            else:
                resized_frames[0].save(
                    output,
                    format=image_format,
                    lossless=True,
                    method=6,
                    **options,
                )
        else:
            mode = "RGB" if image_format == "JPEG" else "RGBA"
            resized = image.convert(mode).resize(
                target_size,
                Image.Resampling.LANCZOS,
            )
            output = BytesIO()
            save_options = {"quality": 95, "optimize": True} if image_format == "JPEG" else {"optimize": True}
            resized.save(output, format=image_format, **save_options)

        prepared = output.getvalue()
        if len(prepared) > MAX_BANNER_BYTES:
            raise ValueError(
                "El banner adaptado supera el límite de 8 MB; no se enviará una versión demasiado pesada."
            )

        return prepared, {
            "original_width": width,
            "original_height": height,
            "width": target_size[0],
            "height": target_size[1],
            "frames": frame_count,
        }


async def apply_profile_banner(bot, source_url: str) -> dict[str, object]:
    """Upload the existing Bixie banner and confirm the PATCH /me response."""
    data, content_type = await download_profile_banner(source_url)
    data, dimensions = prepare_profile_banner(data, content_type)

    if (
        dimensions["width"] != dimensions["original_width"]
        or dimensions["height"] != dimensions["original_height"]
    ):
        log.info(
            "Prepared the Bixie banner from %dx%d to %dx%d; kept %d animation frame(s).",
            dimensions["original_width"],
            dimensions["original_height"],
            dimensions["width"],
            dimensions["height"],
            dimensions["frames"],
        )

    media_name = await bot.files.upload_media(data, content_type)
    if not isinstance(media_name, str) or not media_name.strip():
        raise RuntimeError("Matador no devolvió el identificador de la imagen subida.")

    # Match the working Matador example: PATCH /me directly with the
    # uploaded media name. Use the PATCH response as the confirmation instead
    # of relying on GET /me, which may omit fields accepted by this endpoint.
    patch_result = await bot.request(
        "PATCH",
        "/me",
        body={"banner": media_name.strip()},
    )
    confirmed_banner = patch_result.get("banner") if isinstance(patch_result, dict) else None
    if not isinstance(confirmed_banner, str) or not confirmed_banner.strip():
        raise RuntimeError(
            "Matador no confirmó el banner en la respuesta de PATCH /me. "
            "La API no devolvió un campo 'banner' válido; revisa la respuesta del endpoint."
        )

    log.info(
        "Matador PATCH /me confirmed the uploaded Bixie banner (%s).",
        confirmed_banner.strip()[:180],
    )
    log.info(
        "Confirmed the existing Bixie profile banner on Matator (%d bytes, %s, %dx%d, %d frame(s)).",
        len(data),
        content_type,
        dimensions["width"],
        dimensions["height"],
        dimensions["frames"],
    )
    return {
        "status": "applied",
        "bytes": len(data),
        "content_type": content_type,
        **dimensions,
    }

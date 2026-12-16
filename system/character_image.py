"""Image validation and resizing for the Character Generator."""

from io import BytesIO
from typing import List, Tuple

from PIL import Image, ImageOps, UnidentifiedImageError


OUTPUT_SIZE = 450
MAX_ANIMATION_DURATION_MS = 10_000
# Timestamp of the still preview frame shown when animated WebP cannot play.
PREVIEW_FRAME_TIME_MS = 5_000
MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_UPLOAD_MB = 5
MAX_IMAGE_UPLOAD_BYTES = MAX_IMAGE_UPLOAD_MB * 1024 * 1024
IMAGE_UPLOAD_TOO_LARGE_ERROR = f"Image uploads must be {MAX_IMAGE_UPLOAD_MB} MB or smaller."


class CharacterImageError(ValueError):
    """Raised when an uploaded image is unsupported or invalid."""


def _webp_frame_durations(data: bytes) -> List[int]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise CharacterImageError("Animated WebP data is invalid.")

    riff_end = int.from_bytes(data[4:8], "little") + 8
    if riff_end > len(data) or riff_end < 12:
        raise CharacterImageError("Animated WebP data is incomplete.")

    durations = []
    offset = 12
    while offset + 8 <= riff_end:
        chunk_type = data[offset:offset + 4]
        chunk_size = int.from_bytes(data[offset + 4:offset + 8], "little")
        payload_start = offset + 8
        payload_end = payload_start + chunk_size
        if payload_end > riff_end:
            raise CharacterImageError("Animated WebP data is malformed.")
        if chunk_type == b"ANMF":
            if chunk_size < 16:
                raise CharacterImageError("Animated WebP frame data is malformed.")
            durations.append(int.from_bytes(data[payload_start + 12:payload_start + 15], "little"))
        offset = payload_end + (chunk_size & 1)

    if offset != riff_end or not durations:
        raise CharacterImageError("Animated WebP frame data is malformed.")
    return durations


def process_character_image(data: bytes) -> Tuple[bytes, bool, int, int]:
    """Return processed image bytes, animation status, and dimensions.

    Stills are resized to 450 × 450 PNG. Animated WebP must already be
    450 × 450 and no longer than ten seconds; its original bytes are returned
    untouched so every frame, duration and loop setting survives both the
    local save and the public ImgBB upload.
    """
    try:
        image = Image.open(BytesIO(data))
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CharacterImageError(
            "Upload a valid JPG, JPEG, PNG, or WebP image."
        ) from exc

    try:
        with image:
            image_format = image.format
            if image_format not in ("JPEG", "PNG", "WEBP"):
                raise CharacterImageError("Only JPG, JPEG, PNG, and WebP images are supported.")

            oriented = ImageOps.exif_transpose(image) if image_format != "WEBP" else image
            width, height = oriented.size
            if width != height:
                raise CharacterImageError(
                    "Image must be square. This upload is {}×{}.".format(width, height)
                )
            if width * height > MAX_IMAGE_PIXELS:
                raise CharacterImageError("Image dimensions are too large to process.")

            frame_count = getattr(image, "n_frames", 1)
            if image_format == "WEBP" and frame_count > 1:
                durations = _webp_frame_durations(data)
                if len(durations) != frame_count:
                    raise CharacterImageError("Animated WebP frame data is malformed.")
                if width != OUTPUT_SIZE or height != OUTPUT_SIZE:
                    raise CharacterImageError(
                        "Animated WebP must be exactly {} × {} px. This upload is {}×{}.".format(
                            OUTPUT_SIZE, OUTPUT_SIZE, width, height
                        )
                    )
                if sum(durations) > MAX_ANIMATION_DURATION_MS:
                    raise CharacterImageError(
                        "Animated WebP must be ten seconds or shorter."
                    )
                return data, True, width, height

            still = oriented.convert("RGBA").resize(
                (OUTPUT_SIZE, OUTPUT_SIZE),
                Image.Resampling.LANCZOS,
            )
            output = BytesIO()
            still.save(output, format="PNG", optimize=True)
            return output.getvalue(), False, width, height
    except CharacterImageError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise CharacterImageError("The uploaded image could not be processed.") from exc


def image_bytes_to_jpeg(data: bytes, quality: int = 90) -> bytes:
    """Return *data* as JPEG bytes, converting any other supported format.

    ImgBB hosts the public thumbnails for the Character Generator and the
    Story Creator, and both pages must hand it a JPG rather than a PNG. PNG and
    WebP input is flattened onto white (JPEG has no alpha channel) and
    re-encoded, while input that is already a still JPEG is returned untouched
    so it is not re-compressed. Animated images use their first frame.
    """
    try:
        with Image.open(BytesIO(data)) as image:
            if image.format == "JPEG" and getattr(image, "n_frames", 1) == 1:
                return data
            image.seek(0)
            oriented = ImageOps.exif_transpose(image)
            rgba = oriented.convert("RGBA")
            jpeg = Image.new("RGB", rgba.size, (255, 255, 255))
            jpeg.paste(rgba, mask=rgba.getchannel("A"))
            output = BytesIO()
            jpeg.save(output, format="JPEG", quality=quality, optimize=True)
            return output.getvalue()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise CharacterImageError(
            "The image could not be converted to JPEG."
        ) from exc


def character_image_to_jpeg(data: bytes) -> bytes:
    """Validate a character image and return its first frame as a JPEG."""
    resized, _, _, _ = process_character_image(data)
    return image_bytes_to_jpeg(resized)


def character_image_for_saving(data: bytes) -> Tuple[bytes, str]:
    """Validate a character image and return ``(bytes, extension)``.

    Saved portraits keep an animated WebP as ``.webp`` so the animation
    survives; stills become the usual ``.jpg``.
    """
    output, animated, _, _ = process_character_image(data)
    if animated:
        return output, ".webp"
    return image_bytes_to_jpeg(output), ".jpg"


def is_animated_webp(data: bytes) -> bool:
    """True when *data* is a decodable WebP with more than one frame."""
    try:
        with Image.open(BytesIO(data)) as image:
            return image.format == "WEBP" and getattr(image, "n_frames", 1) > 1
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return False


def animation_preview_frame(
    data: bytes, time_ms: int = PREVIEW_FRAME_TIME_MS
) -> bytes:
    """Return the frame shown *time_ms* into an animated WebP, as PNG bytes.

    Used as the still preview when the browser cannot play the animation.
    Shorter animations fall back to their last frame.
    """
    try:
        with Image.open(BytesIO(data)) as image:
            frame_count = getattr(image, "n_frames", 1)
            if image.format != "WEBP" or frame_count <= 1:
                raise CharacterImageError(
                    "Only animated WebP images have a preview frame."
                )
            durations = _webp_frame_durations(data)
            if len(durations) != frame_count:
                raise CharacterImageError("Animated WebP frame data is malformed.")

            frame_index = 0
            elapsed = 0
            for index, duration in enumerate(durations):
                frame_index = index
                if time_ms < elapsed + duration:
                    break
                elapsed += duration

            image.seek(frame_index)
            frame = image.convert("RGBA")
            output = BytesIO()
            frame.save(output, format="PNG", optimize=True)
            return output.getvalue()
    except CharacterImageError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise CharacterImageError(
            "The animation preview frame could not be generated."
        ) from exc

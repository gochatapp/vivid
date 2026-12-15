"""Image validation and resizing for the Character Generator."""

from io import BytesIO
from typing import List, Tuple

from PIL import Image, ImageOps, UnidentifiedImageError


OUTPUT_SIZE = 450
MAX_ANIMATION_DURATION_MS = 5000
MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_UPLOAD_BYTES = 25 * 1024 * 1024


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
    """Return resized image bytes, animation status, and original dimensions."""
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
                duration = sum(durations)
                if duration > MAX_ANIMATION_DURATION_MS:
                    raise CharacterImageError(
                        "Animated WebP must be five seconds or shorter."
                    )

                frames = []
                for frame_index in range(frame_count):
                    image.seek(frame_index)
                    frame = image.convert("RGBA")
                    frames.append(
                        frame.resize(
                            (OUTPUT_SIZE, OUTPUT_SIZE),
                            Image.Resampling.LANCZOS,
                        )
                    )

                output = BytesIO()
                frames[0].save(
                    output,
                    format="WEBP",
                    save_all=True,
                    append_images=frames[1:],
                    duration=durations,
                    loop=image.info.get("loop", 0),
                    quality=90,
                    method=6,
                )
                return output.getvalue(), True, width, height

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

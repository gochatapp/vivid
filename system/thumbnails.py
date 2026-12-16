"""
Thumbnail helpers for chat media listings (`.r i s` / `.persona i s`).

The `.r i` / `.persona i` commands send one image per role/persona, which is
slow on mobile when the source images are large. Adding `s` / `small` sends a
downscaled copy (``SMALL_IMAGE_MAX_DIM``) and adding `vs` sends a very small
one (``VERY_SMALL_IMAGE_MAX_DIM``). Tune those constants to change the sizes.
"""

import io
from pathlib import Path
from typing import Optional, Tuple

from PIL import Image, ImageOps

# Longest side (width or height, in pixels) used for `.r i s` / `.persona i s`.
# Role/persona images are saved as 450x450 squares, so 250 yields square
# 250x250 thumbnails while staying much smaller over Telegram.
SMALL_IMAGE_MAX_DIM = 250
# Longest side used for `.r i vs` / `.persona i vs` (very small) -> 150x150.
VERY_SMALL_IMAGE_MAX_DIM = 150
# JPEG quality for the downscaled copy.
SMALL_IMAGE_JPEG_QUALITY = 80

# Still-image formats Pillow can downscale. MP4 is never resized (that would
# need ffmpeg); callers fall back to sending the original file.
RESIZABLE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


def make_small_image(media_path: Path, max_dim: int = SMALL_IMAGE_MAX_DIM) -> Optional[Tuple[bytes, str]]:
    """Downscales a still image so its longest side fits within ``max_dim``.

    Returns ``(jpeg_bytes, filename)`` or ``None`` when the file is not a
    resizable image (e.g. ``.mp4``) or cannot be decoded by Pillow. Aspect ratio
    is preserved and images that already fit are never upscaled. Animated WebP
    images are reduced to their first frame.
    """
    path = Path(media_path)
    if path.suffix.lower() not in RESIZABLE_EXTENSIONS:
        return None
    try:
        with Image.open(path) as image:
            image.seek(0)  # first frame for animated images
            still = ImageOps.exif_transpose(image)
            if still.mode in ("RGBA", "LA", "P"):
                # Flatten transparency onto white so the JPEG looks clean.
                background = Image.new("RGB", still.size, (255, 255, 255))
                rgba = still.convert("RGBA")
                background.paste(rgba, mask=rgba.split()[-1])
                still = background
            else:
                still = still.convert("RGB")
            still.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            still.save(buffer, format="JPEG", quality=SMALL_IMAGE_JPEG_QUALITY, optimize=True)
            return buffer.getvalue(), f"{path.stem}.jpg"
    except Exception as e:
        print(f"⚠️ Failed to shrink {path.name}: {e}")
        return None

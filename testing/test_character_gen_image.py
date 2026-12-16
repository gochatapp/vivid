"""Tests for Character Generator image validation and resizing.

Run: python testing/test_character_gen_image.py
"""

import asyncio
import sys
from io import BytesIO
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
from system.character_image import (  # noqa: E402
    MAX_IMAGE_UPLOAD_BYTES,
    _webp_frame_durations,
)
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


def make_still(image_format, size=(600, 600)):
    image = Image.new("RGB", size, (50, 100, 150))
    output = BytesIO()
    image.save(output, format=image_format)
    return output.getvalue()


def make_animation(durations, size=(450, 450), colors=("red", "blue")):
    if isinstance(durations, int):
        durations = [durations, durations]
    frames = [
        Image.new("RGBA", size, color)
        for color in colors
    ]
    output = BytesIO()
    frames[0].save(
        output,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=2,
    )
    return output.getvalue()


def dominant_channel(pixel):
    return max(range(3), key=lambda index: pixel[index])


async def run():
    async with TestClient(TestServer(ws.create_web_app())) as client:
        for image_format, content_type in (
            ("JPEG", "image/jpeg"),
            ("PNG", "image/png"),
            ("WEBP", "image/webp"),
        ):
            response = await client.post(
                "/api/character_gen_image",
                data=make_still(image_format),
                headers={"Content-Type": content_type},
            )
            assert response.status == 200
            assert response.content_type == "image/png"
            assert response.headers["X-Image-Width"] == "450"
            assert response.headers["X-Image-Height"] == "450"
            assert response.headers["X-Image-Animated"] == "false"
            resized = Image.open(BytesIO(await response.read()))
            assert resized.format == "PNG"
            assert resized.size == (450, 450)

        non_square = await client.post(
            "/api/character_gen_image",
            data=make_still("PNG", (600, 450)),
            headers={"Content-Type": "image/png"},
        )
        error = await non_square.json()
        assert non_square.status == 400
        assert "must be square" in error["error"]

        # A 450 × 450 animation of ten seconds or less is accepted as-is: the
        # original bytes are what gets saved and uploaded.
        animation = make_animation([2500, 2500])
        assert sum(_webp_frame_durations(animation)) == 5000
        accepted_animation = await client.post(
            "/api/character_gen_image",
            data=animation,
            headers={"Content-Type": "image/webp"},
        )
        assert accepted_animation.status == 200
        assert accepted_animation.content_type == "image/webp"
        assert accepted_animation.headers["X-Image-Animated"] == "true"
        assert accepted_animation.headers["X-Image-Width"] == "450"
        assert accepted_animation.headers["X-Image-Height"] == "450"
        assert accepted_animation.headers["X-Original-Width"] == "450"
        assert accepted_animation.headers["X-Original-Height"] == "450"
        animated_bytes = await accepted_animation.read()
        assert animated_bytes == animation, "animated WebP must be returned untouched"
        with Image.open(BytesIO(animated_bytes)) as accepted_image:
            assert accepted_image.size == (450, 450)
            assert accepted_image.n_frames == 2

        # Exactly ten seconds is still accepted.
        ten_seconds = make_animation([5000, 5000])
        assert sum(_webp_frame_durations(ten_seconds)) == 10000
        accepted_ten = await client.post(
            "/api/character_gen_image",
            data=ten_seconds,
            headers={"Content-Type": "image/webp"},
        )
        assert accepted_ten.status == 200, await accepted_ten.text()
        assert await accepted_ten.read() == ten_seconds

        # An animation that is not 450 × 450 is rejected, not resized.
        wrong_size = await client.post(
            "/api/character_gen_image",
            data=make_animation([1000, 1000], size=(600, 600)),
            headers={"Content-Type": "image/webp"},
        )
        error = await wrong_size.json()
        assert wrong_size.status == 400
        assert "exactly 450 × 450" in error["error"], error["error"]
        assert "600×600" in error["error"], error["error"]

        long_animation = await client.post(
            "/api/character_gen_image",
            data=make_animation([6000, 5000]),
            headers={"Content-Type": "image/webp"},
        )
        error = await long_animation.json()
        assert long_animation.status == 400
        assert "ten seconds or shorter" in error["error"], error["error"]

        # Upload size limit: exactly 5 MB is accepted, anything larger is a 413.
        assert MAX_IMAGE_UPLOAD_BYTES == 5 * 1024 * 1024
        at_limit = animation + b"\x00" * (MAX_IMAGE_UPLOAD_BYTES - len(animation))
        accepted_at_limit = await client.post(
            "/api/character_gen_image",
            data=at_limit,
            headers={"Content-Type": "image/webp"},
        )
        assert accepted_at_limit.status == 200, await accepted_at_limit.text()
        assert await accepted_at_limit.read() == at_limit

        over_limit = at_limit + b"\x00"
        oversized = await client.post(
            "/api/character_gen_image",
            data=over_limit,
            headers={"Content-Type": "image/webp"},
        )
        error = await oversized.json()
        assert oversized.status == 413
        assert error["error"] == "Image uploads must be 5 MB or smaller.", error["error"]

        oversized_frame = await client.post(
            "/api/character_gen_image/frame",
            data=over_limit,
            headers={"Content-Type": "image/webp"},
        )
        error = await oversized_frame.json()
        assert oversized_frame.status == 413
        assert error["error"] == "Image uploads must be 5 MB or smaller.", error["error"]

        # Preview frame: the frame on screen at the 5 second mark (the 5 s
        # timestamp falls inside the middle frame, 2 s – 6 s).
        preview_source = make_animation(
            [2000, 4000, 2000], colors=("red", "lime", "blue")
        )
        frame_response = await client.post(
            "/api/character_gen_image/frame",
            data=preview_source,
            headers={"Content-Type": "image/webp"},
        )
        assert frame_response.status == 200
        assert frame_response.content_type == "image/png"
        frame = Image.open(BytesIO(await frame_response.read()))
        assert frame.format == "PNG"
        assert frame.size == (450, 450)
        frame_pixel = frame.convert("RGB").getpixel((225, 225))
        assert dominant_channel(frame_pixel) == 1, frame_pixel  # green

        # Animations shorter than five seconds fall back to their last frame.
        short_frame_response = await client.post(
            "/api/character_gen_image/frame",
            data=make_animation([1000, 1000]),
            headers={"Content-Type": "image/webp"},
        )
        assert short_frame_response.status == 200
        short_frame = Image.open(BytesIO(await short_frame_response.read()))
        short_pixel = short_frame.convert("RGB").getpixel((225, 225))
        assert dominant_channel(short_pixel) == 2, short_pixel  # blue (last frame)

        # A still image has no animation preview frame.
        still_frame = await client.post(
            "/api/character_gen_image/frame",
            data=make_still("PNG"),
            headers={"Content-Type": "image/png"},
        )
        error = await still_frame.json()
        assert still_frame.status == 400
        assert "Only animated WebP" in error["error"], error["error"]

    print("Character Generator image tests passed.")


if __name__ == "__main__":
    asyncio.run(run())

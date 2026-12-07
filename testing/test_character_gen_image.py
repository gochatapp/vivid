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
from system.character_image import _webp_frame_durations  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


def make_still(image_format, size=(600, 600)):
    image = Image.new("RGB", size, (50, 100, 150))
    output = BytesIO()
    image.save(output, format=image_format)
    return output.getvalue()


def make_animation(duration):
    frames = [
        Image.new("RGBA", (600, 600), color)
        for color in ("red", "blue")
    ]
    output = BytesIO()
    frames[0].save(
        output,
        format="WEBP",
        save_all=True,
        append_images=frames[1:],
        duration=[duration, duration],
        loop=2,
    )
    return output.getvalue()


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

        accepted_animation = await client.post(
            "/api/character_gen_image",
            data=make_animation(2500),
            headers={"Content-Type": "image/webp"},
        )
        assert accepted_animation.status == 200
        assert accepted_animation.content_type == "image/webp"
        assert accepted_animation.headers["X-Image-Animated"] == "true"
        animated_bytes = await accepted_animation.read()
        resized_animation = Image.open(BytesIO(animated_bytes))
        assert resized_animation.size == (450, 450)
        assert resized_animation.n_frames == 2
        assert sum(_webp_frame_durations(animated_bytes)) == 5000
        resized_animation.seek(0)
        first_frame_pixel = resized_animation.convert("RGB").getpixel((225, 225))
        resized_animation.seek(1)
        second_frame_pixel = resized_animation.convert("RGB").getpixel((225, 225))
        assert first_frame_pixel != second_frame_pixel

        long_animation = await client.post(
            "/api/character_gen_image",
            data=make_animation(3000),
            headers={"Content-Type": "image/webp"},
        )
        error = await long_animation.json()
        assert long_animation.status == 400
        assert "five seconds or shorter" in error["error"]

    print("Character Generator image tests passed.")


if __name__ == "__main__":
    asyncio.run(run())

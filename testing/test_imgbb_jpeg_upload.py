"""Verify Character Generator / Story Creator images reach ImgBB as JPEG.

Run: python testing/test_imgbb_jpeg_upload.py
"""

import asyncio
import base64
import sys
from io import BytesIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

import system.web_server as ws  # noqa: E402
from system.character_image import image_bytes_to_jpeg  # noqa: E402

IMGBB_URL = "https://i.ibb.co/abc123/character.jpg"


def make_png(size=(450, 450)):
    """A transparent RGBA PNG, like the Character Generator's portrait output."""
    image = Image.new("RGBA", size, (20, 40, 200, 0))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class FakeFormData:
    def __init__(self):
        self.fields = []

    def add_field(self, name, value, **kwargs):
        self.fields.append((name, value, kwargs))


class FakeImgbbResponse:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def json(self, content_type=None):
        return {"success": True, "data": {"display_url": IMGBB_URL}}


class FakeImgbbSession:
    def __init__(self):
        self.url = ""
        self.form = None

    def post(self, url, data=None, timeout=None):
        self.url = url
        self.form = data
        return FakeImgbbResponse()


async def run():
    # A PNG (with alpha) is converted to an RGB JPEG of the same size.
    png = make_png()
    jpeg = image_bytes_to_jpeg(png)
    assert jpeg.startswith(b"\xff\xd8\xff"), "PNG did not convert to JPEG"
    with Image.open(BytesIO(jpeg)) as converted:
        assert converted.format == "JPEG"
        assert converted.mode == "RGB"
        assert converted.size == (450, 450)
        assert converted.getpixel((225, 225)) == (255, 255, 255), \
            "transparent pixels must flatten to white"

    # An image that is already a still JPEG is passed through unchanged.
    jpeg_source = BytesIO()
    Image.new("RGB", (10, 10), (1, 2, 3)).save(jpeg_source, format="JPEG")
    jpeg_bytes = jpeg_source.getvalue()
    assert image_bytes_to_jpeg(jpeg_bytes) == jpeg_bytes

    # _imgbb_upload_base64 posts JPEG data, never the original PNG payload.
    session = FakeImgbbSession()
    form = FakeFormData()
    data_url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    with mock.patch.object(ws, "get_imgbb_api_key", return_value="test-key"), \
         mock.patch.object(ws.aiohttp, "FormData", return_value=form):
        url = await ws._imgbb_upload_base64(session, data_url, "Test Character")

    assert url == IMGBB_URL
    assert session.url == "https://api.imgbb.com/1/upload"
    fields = {name: value for name, value, _ in form.fields}
    assert fields["key"] == "test-key"
    assert fields["name"] == "Test Character"
    posted = base64.b64decode(fields["image"])
    assert posted.startswith(b"\xff\xd8\xff"), "ImgBB received a non-JPEG payload"
    with Image.open(BytesIO(posted)) as posted_image:
        assert posted_image.format == "JPEG"

    # An animated WebP is uploaded untouched so the public thumbnail keeps
    # its animation instead of becoming a first-frame JPEG.
    animation_frames = [
        Image.new("RGBA", (450, 450), color) for color in ("red", "blue")
    ]
    animation = BytesIO()
    animation_frames[0].save(
        animation,
        format="WEBP",
        save_all=True,
        append_images=animation_frames[1:],
        duration=[1000, 1000],
        loop=0,
    )
    animation_bytes = animation.getvalue()
    session = FakeImgbbSession()
    form = FakeFormData()
    animation_url = "data:image/webp;base64," + base64.b64encode(animation_bytes).decode("ascii")
    with mock.patch.object(ws, "get_imgbb_api_key", return_value="test-key"), \
         mock.patch.object(ws.aiohttp, "FormData", return_value=form):
        url = await ws._imgbb_upload_base64(session, animation_url, "Animated Character")

    assert url == IMGBB_URL
    fields = {name: value for name, value, _ in form.fields}
    posted = base64.b64decode(fields["image"])
    assert posted == animation_bytes, "animated WebP must reach ImgBB untouched"
    with Image.open(BytesIO(posted)) as posted_animation:
        assert posted_animation.format == "WEBP"
        assert posted_animation.n_frames == 2

    # Invalid image data is rejected before any upload happens.
    try:
        await ws._imgbb_upload_base64(
            session, base64.b64encode(b"not an image").decode("ascii")
        )
    except RuntimeError as exc:
        assert "JPEG" in str(exc), str(exc)
    else:
        raise AssertionError("invalid image data should fail")

    print("ImgBB JPEG conversion verified.")
    return True


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

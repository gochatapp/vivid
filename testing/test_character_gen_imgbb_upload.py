"""Verify character publishing gets a public ImgBB URL from the upload API."""

import asyncio
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)
IMGBB_URL = "https://i.ibb.co/abc123/character.jpg"


async def run():
    calls = []

    async def upload_imgbb(session, image_base64, name):
        calls.append((image_base64, name))
        return IMGBB_URL

    async def fail_imgbb(session, image_base64, name):
        raise RuntimeError("ImgBB upload failed.")

    async with TestClient(TestServer(ws.create_web_app())) as client:
        with mock.patch.object(ws, "_imgbb_upload_base64", new=upload_imgbb):
            response = await client.post(
                "/api/imgbb/upload",
                json={"image_base64": TINY_PNG_B64, "name": "Test Character"},
            )
            result = await response.json()

        assert response.status == 200
        assert result == {"url": IMGBB_URL, "host": "imgbb"}
        assert calls == [(TINY_PNG_B64, "Test Character")]

        response = await client.post("/api/imgbb/upload", json={})
        assert response.status == 400

        with mock.patch.object(ws, "_imgbb_upload_base64", new=fail_imgbb):
            response = await client.post(
                "/api/imgbb/upload", json={"image_base64": TINY_PNG_B64}
            )
            result = await response.json()
        assert response.status == 502
        assert "ImgBB upload failed" in result["error"]

    print("Character ImgBB upload API verified.")
    return True


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

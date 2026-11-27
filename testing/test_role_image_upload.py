"""Verify SpicyChat role thumbnail upload routes to the selected host."""

import asyncio
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


class FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


class FakeCatboxResponse:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def text(self):
        return "https://files.catbox.moe/direct.jpg"


class FakeCatboxSession:
    def __init__(self):
        self.url = ""
        self.form = None

    def post(self, url, data, timeout):
        self.url = url
        self.form = data
        return FakeCatboxResponse()


async def run():
    calls = []

    async def upload_imgbb(session, image_base64, name):
        calls.append(("imgbb", image_base64, name))
        return "https://i.ibb.co/role.jpg"

    async def upload_catbox(session, image_base64, name):
        calls.append(("catbox", image_base64, name))
        return "https://files.catbox.moe/role.jpg"

    fake_session = FakeSession()
    catbox_session = FakeCatboxSession()
    catbox_url = await ws._catbox_upload_base64(catbox_session, "dGVzdA==", "Test Role")
    assert catbox_url == "https://files.catbox.moe/direct.jpg"
    assert catbox_session.url == "https://catbox.moe/user/api.php"
    assert catbox_session.form is not None

    app = ws.create_web_app()
    async with TestClient(TestServer(app)) as client:
        with mock.patch.object(ws.aiohttp, "ClientSession", return_value=fake_session):
            with mock.patch.object(ws, "_imgbb_upload_base64", new=upload_imgbb):
                response = await client.post("/api/roles/image_upload", json={
                    "host": "imgbb",
                    "name": "Test Role",
                    "image_base64": "dGVzdA==",
                })
                imgbb_status = response.status
                imgbb_result = await response.json()

            with mock.patch.object(ws, "_catbox_upload_base64", new=upload_catbox):
                response = await client.post("/api/roles/image_upload", json={
                    "host": "catbox",
                    "name": "Test Role",
                    "image_base64": "dGVzdA==",
                })
                catbox_status = response.status
                catbox_result = await response.json()

            response = await client.post("/api/roles/image_upload", json={
                "host": "unknown",
                "image_base64": "dGVzdA==",
            })
            invalid_status = response.status
            invalid_result = await response.json()

    assert imgbb_status == 200
    assert imgbb_result == {"url": "https://i.ibb.co/role.jpg", "host": "imgbb"}
    assert catbox_status == 200
    assert catbox_result == {"url": "https://files.catbox.moe/role.jpg", "host": "catbox"}
    assert invalid_status == 400
    assert "host must be imgbb or catbox" in invalid_result["error"]
    assert [call[0] for call in calls] == ["imgbb", "catbox"]
    print("ImgBB/Catbox upload dispatch and Catbox request verified.")
    return True


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

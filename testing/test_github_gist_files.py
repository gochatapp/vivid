"""Verify the gist API accepts string and Role Maker file payloads."""

import asyncio
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


class FakeResponse:
    status = 201

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def json(self):
        return {
            "html_url": "https://gist.github.com/test",
            "id": "0123456789abcdef0123456789abcdef",
        }


class FakeSession:
    def __init__(self):
        self.payload = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    def post(self, url, json, headers, timeout):
        self.payload = json
        return FakeResponse()


async def run():
    fake_session = FakeSession()
    payload = {
        "description": "A test role",
        "files": {
            "GOCHATAPPROLETAG_Test.txt": "role body",
            "image_prompt.md": {"content": "portrait prompt"},
        },
    }

    with mock.patch.dict(ws.CONFIG, {"GITHUB_TOKEN": "test-token"}):
        with mock.patch("aiohttp.ClientSession", return_value=fake_session):
            app = ws.create_web_app()
            async with TestClient(TestServer(app)) as client:
                response = await client.post("/api/github/gist", json=payload)
                result = await response.json()

    assert response.status == 200, result
    assert result["html_url"] == "https://gist.github.com/test"
    assert result["id"] == "0123456789abcdef0123456789abcdef"
    assert fake_session.payload["files"] == {
        "GOCHATAPPROLETAG_Test.txt": {"content": "role body"},
        "image_prompt.md": {"content": "portrait prompt"},
    }
    print("Gist files accepted in string and Role Maker formats.")
    return True


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

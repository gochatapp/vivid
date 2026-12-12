"""
Smoke test for the Story Creator page and its LLM Configuration wiring.

Only issues GET requests, so it never starts bots, touches the real config or
calls an LLM. It verifies the page still serves, carries the LLM Configuration
card (server + model pickers, model filter), references the updated page script,
and that the two endpoints the pickers use answer with the expected shape.

Run:  python testing/test_story_creator_page.py
"""

import asyncio
import sys
from pathlib import Path

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from system.web_server import create_web_app
from aiohttp.test_utils import TestClient, TestServer


PASS = 0
FAIL = 0


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


async def run():
    app = create_web_app()
    async with TestClient(TestServer(app)) as client:
        print("\nGET /story_creator")
        resp = await client.get("/story_creator")
        check("/story_creator 200", resp.status == 200, f"got {resp.status}")
        check("/story_creator is html", "text/html" in resp.headers.get("Content-Type", ""))
        body = await resp.text()

        check("references the page script", "/static/story_creator.js?v=2" in body)
        check("llm card present", 'class="llmCard"' in body)
        check("llm card titled", "LLM Configuration" in body)
        check("server picker present", 'id="scLlmServer"' in body)
        check("model picker present", 'id="scLlmModel"' in body)
        check("model filter present", 'id="scLlmModelFilter"' in body)
        check("filter counter present", 'id="scLlmFilterCount"' in body)
        check("tags field present", 'id="storyTags"' in body)
        check("record format explained", "Story_&lt;Slug&gt;.md" in body)
        check("icon font loaded", "font-awesome" in body)
        # The enhance copy should point at the new card, not the Setup page.
        check("enhance help mentions the card",
              "LLM Configuration card above" in body)
        check("old setup-page copy gone",
              "configured provider and model (Setup page)" not in body)

        print("\nGET /static/story_creator.js")
        resp = await client.get("/static/story_creator.js")
        check("/static/story_creator.js 200", resp.status == 200, f"got {resp.status}")
        script = await resp.text()
        check("script loads servers", '"/api/servers"' in script)
        check("script loads models", '"/api/server_models?server="' in script)
        check("script persists the choice", '"storyCreatorLlm"' in script)
        check("script maps url to provider name",
              "function scLlmProviderName" in script)
        check("enhance payload carries provider",
              "payload.provider = provider" in script)
        check("enhance payload carries model",
              "payload.model = choice.model" in script)

        print("\nGET /api/servers")
        resp = await client.get("/api/servers")
        check("/api/servers 200", resp.status == 200, f"got {resp.status}")
        data = await resp.json()
        servers = data.get("servers", [])
        check("servers is a list", isinstance(servers, list), str(type(servers)))
        check("servers carry name + url",
              all(s.get("name") and s.get("url") for s in servers),
              str(servers[:2]))
        check("models is a list", isinstance(data.get("models"), list),
              str(type(data.get("models"))))
        check("default server supplied", bool(data.get("default_server")),
              str(data.get("default_server")))

        print("\nGET /api/server_models (unknown server)")
        resp = await client.get("/api/server_models?server=does-not-exist")
        check("/api/server_models 200", resp.status == 200, f"got {resp.status}")
        data = await resp.json()
        check("unknown server returns an empty list",
              data.get("models") == [] and data.get("live") is False, str(data))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    ok = asyncio.run(run())
    sys.exit(0 if ok else 1)

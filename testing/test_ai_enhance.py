"""Tests for POST /api/ai/enhance, the server-side helper behind AI Enhance.

The provider is faked, so no LLM is called and nothing touches the network.

Run:  python testing/test_ai_enhance.py
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as web_server  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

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


class FakeProvider:
    """Minimal LLMProvider stand-in that records the call it received."""

    def __init__(self, reply="Enhanced description."):
        self.reply = reply
        self.calls = []

    async def chat(self, model, messages, options):
        self.calls.append({"model": model, "messages": messages, "options": options})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


async def run():
    original = {
        "providers": web_server.providers,
        "AI_PROVIDERS": web_server.AI_PROVIDERS,
        "providers_config": web_server.providers_config,
    }
    try:
        app = web_server.create_web_app()
        async with TestClient(TestServer(app)) as client:
            print("\nPOST /api/ai/enhance")
            provider = FakeProvider("Enhanced description.")
            web_server.providers = {"test-provider": provider}
            web_server.AI_PROVIDERS = ["test-provider"]
            web_server.providers_config = [
                {"name": "test-provider", "model": "test-model"}
            ]

            resp = await client.post("/api/ai/enhance", json={})
            check("missing prompt -> 400", resp.status == 400, f"got {resp.status}")

            resp = await client.post(
                "/api/ai/enhance",
                json={"system": "You write descriptions.", "prompt": "A lighthouse."},
            )
            data = await resp.json()
            check("status 200", resp.status == 200, f"got {resp.status} ({data})")
            check("text returned", data.get("text") == "Enhanced description.", str(data))
            check("provider reported", data.get("provider") == "test-provider", str(data))
            check("model taken from providers_config",
                  data.get("model") == "test-model", str(data))
            check("system message forwarded",
                  len(provider.calls) == 1
                  and provider.calls[0]["messages"][0]
                  == {"role": "system", "content": "You write descriptions."},
                  str(provider.calls))
            check("user message forwarded",
                  bool(provider.calls) and provider.calls[0]["messages"][-1]
                  == {"role": "user", "content": "A lighthouse."},
                  str(provider.calls))

            provider.reply = RuntimeError("model exploded")
            resp = await client.post("/api/ai/enhance", json={"prompt": "x"})
            check("provider failure -> 502", resp.status == 502, f"got {resp.status}")

            web_server.providers = {}
            web_server.AI_PROVIDERS = []
            resp = await client.post("/api/ai/enhance", json={"prompt": "x"})
            check("no provider -> 400", resp.status == 400, f"got {resp.status}")
    finally:
        for name, value in original.items():
            setattr(web_server, name, value)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

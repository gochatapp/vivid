"""Regression test for the Persona Maker page markup and 50-word summary flow.

Covers:
  * GET /persona_maker serves markup without leaked attribute text
    (the old bug rendered `="text-xs">` on screen),
  * the LLM card appears only once (single #serverSelect inside <details>),
  * POST /api/personas with save_to_gist+generate_summary fills summary_50w,
  * an over-long summary_50w is capped at 50 words.

Runs against temporary persona dirs with a blank GitHub token, so no gist is
uploaded. Run:  python testing/test_persona_summary.py
"""

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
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


async def run():
    with tempfile.TemporaryDirectory() as tmp:
        personas_dir = Path(tmp) / "personas"
        personas_dir.mkdir()
        tpl_dir = Path(tmp) / "templates"
        tpl_dir.mkdir()
        no_token_config = dict(ws.CONFIG)
        no_token_config["GITHUB_TOKEN"] = ""

        with mock.patch.object(ws, "CHAT_PERSONAS_DIR", personas_dir), \
             mock.patch.object(ws, "PERSONA_TEMPLATES_DIR", tpl_dir), \
             mock.patch.object(ws, "USER_PERSONA_TEMPLATES_DIR", tpl_dir), \
             mock.patch.object(ws, "CONFIG", no_token_config):
            app = ws.create_web_app()
            async with TestClient(TestServer(app)) as client:
                print("\nGET /persona_maker (markup)")
                resp = await client.get("/persona_maker")
                body = await resp.text()
                check("status 200", resp.status == 200, f"got {resp.status}")
                check("no leaked attribute text", '="text-xs">' not in body)
                check("LLM card present", "<details" in body)
                check("single serverSelect", body.count('id="serverSelect"') == 1,
                      f"count={body.count('id=\"serverSelect\"')}")
                check("single modelSelect", body.count('id="modelSelect"') == 1)
                check("summary label present",
                      body.count('id="personaSummary"') == 1)
                check("read-only summary label, not a textarea",
                      '<textarea id="personaSummary"' not in body)

                print("\nPOST /api/personas (generate_summary fallback)")
                long_text = " ".join(f"word{i}" for i in range(1, 81))
                resp = await client.post("/api/personas", json={
                    "name": "SummaryFallback",
                    "text": long_text,
                    "save_to_gist": True,
                    "generate_summary": True,
                })
                data = await resp.json()
                check("status 200", resp.status == 200, f"got {resp.status}")
                summary = data.get("summary_50w", "")
                check("summary has 50 words", len(summary.split()) == 50,
                      f"got {len(summary.split())}")
                check("summary is the head of the text",
                      summary.split()[:3] == ["word1", "word2", "word3"])

                print("\nPOST /api/personas (explicit over-long summary capped)")
                resp = await client.post("/api/personas", json={
                    "name": "SummaryCapped",
                    "text": "short persona text",
                    "summary_50w": " ".join(f"s{i}" for i in range(1, 61)),
                    "save_to_gist": True,
                })
                data = await resp.json()
                check("status 200", resp.status == 200, f"got {resp.status}")
                check("summary capped to 50 words",
                      len(data.get("summary_50w", "").split()) == 50)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

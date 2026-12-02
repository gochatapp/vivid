"""
Regression test: Role Maker image prompts must be framed from the hips up, must
sell the character as attractive and smiling, and must tie the mouth/expression
(and pose) to their personality.

Runs the real /api/create_role_stream endpoint against a fake provider injected
into the live provider registry, so no LLM call and no config change happens.

Run:  python testing/test_role_image_prompt.py
"""

import asyncio
import json
import sys
from pathlib import Path

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import system.web_server as ws
from system.web_server import IMAGE_PROMPT_RULES, create_web_app
from aiohttp.test_utils import TestClient, TestServer


PASS = 0
FAIL = 0

FAKE_NAME = "__image_prompt_test__"
FAKE_URL = "http://image-prompt-test.local"


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


class FakeProvider:
    """Captures the role prompt and returns a canned LLM reply."""

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    async def chat(self, model, messages, options=None):
        self.prompts.append(messages[0]["content"])
        return self.reply


def sse_events(text):
    events = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            try:
                events.append(json.loads(line[5:].strip()))
            except ValueError:
                pass
    return events


def install_fake(reply):
    fake = FakeProvider(reply)
    ws.providers[FAKE_NAME] = fake
    ws.providers_config.append({"name": FAKE_NAME, "url": FAKE_URL, "model": "fake-model"})
    return fake


def remove_fake():
    ws.providers.pop(FAKE_NAME, None)
    ws.providers_config[:] = [c for c in ws.providers_config if c.get("name") != FAKE_NAME]


async def request_role(client, general_description):
    return await client.post("/api/create_role_stream", json={
        "template_text": "TEMPLATE BODY",
        "general_description": general_description,
        "server_url": FAKE_URL,
        "model": "fake-model",
        "image_look": "sultry",
    })


async def request_opening_scene(client, scene):
    return await client.post("/api/create_role_stream", json={
        "template_text": "Output only the enhanced opening scene text.",
        "general_description": scene,
        "server_url": FAKE_URL,
        "model": "fake-model",
        "image_look": "",
        "output_mode": "opening_scene",
    })


async def run():
    # --- Prompt rules -------------------------------------------------------
    print("\nIMAGE_PROMPT_RULES")
    rules = IMAGE_PROMPT_RULES.lower()
    check("mentions hips up", "from the hips up" in rules)
    check("ruled out close-up", "close-up" in rules)
    check("asks for an attractive character", "attractive" in rules)
    check("asks for a smile", "smile" in rules and "never a blank stare" in rules)
    check("ties mouth to personality", "mouth" in rules and "personality" in rules)

    # --- One source of truth for both pages --------------------------------
    print("\nshared image-prompt instructions")
    from tools import spicychat_converter as sc
    from tools.image_prompt_rules import (
        IMAGE_PROMPT_DETAILS as SHARED_DETAILS,
        IMAGE_PROMPT_RULES as SHARED_RULES,
    )
    check("Role Maker re-exports the shared rules", IMAGE_PROMPT_RULES is SHARED_RULES)
    check("SpicyChat converter uses the shared rules", sc.IMAGE_PROMPT_RULES is SHARED_RULES)
    check("converter asks for the same visual details", sc.IMAGE_PROMPT_DETAILS is SHARED_DETAILS)

    # --- The converter's post-processing guard -----------------------------
    print("\nenforce_image_prompt_rules")
    from tools.image_prompt_rules import enforce_image_prompt_rules

    check("guard adds the missing framing, attractiveness and smile",
          enforce_image_prompt_rules("long black hair, blue eyes") ==
          "medium shot from the hips up, attractive, smiling warmly, "
          "long black hair, blue eyes")
    check("guard accepts the model's own wording",
          enforce_image_prompt_rules("hips-up portrait, beautiful, grinning") ==
          "hips-up portrait, beautiful, grinning")
    check("guard drops a close-up and a scowl",
          "close-up" not in enforce_image_prompt_rules("close-up, scowling, red hair")
          and "scowl" not in enforce_image_prompt_rules("close-up, scowling, red hair"))
    check("guard never returns an empty prompt",
          enforce_image_prompt_rules("close-up, scowling") ==
          "medium shot from the hips up, attractive, smiling warmly")

    full_reply = (
        "=== ROLE ===\nRole body text.\n\n"
        "=== FILENAME ===\nTest_Role\n\n"
        "=== IMAGE PROMPT ===\nA canned image prompt.\n\n"
        "=== SUMMARY ===\nShort summary.\n"
    )
    fake = install_fake(full_reply)
    try:
        app = create_web_app()
        async with TestClient(TestServer(app)) as client:
            # --- Prompt sent to the LLM ------------------------------------
            print("\nPOST /api/create_role_stream (LLM prompt)")
            resp = await request_role(client, "A bratty cheerleader")
            check("status 200", resp.status == 200, f"got {resp.status}")
            text = await resp.text()
            check("one prompt captured", len(fake.prompts) == 1, f"got {len(fake.prompts)}")
            sent = fake.prompts[0].lower() if fake.prompts else ""
            check("prompt asks for hips-up view", "from the hips up" in sent)
            check("prompt asks for an attractive character", "attractive" in sent)
            check("prompt asks for a smile", "smile" in sent)
            check("prompt asks for mouth/expression", "mouth" in sent)
            check("prompt asks for personality match", "personality" in sent)

            events = sse_events(text)

            # --- 50-word summary step ---------------------------------------
            print("\nPOST /api/create_role_stream (50-word summary)")
            summary_events = [e for e in events if e.get("step") == "summary"]
            check("summary event streamed", bool(summary_events), events)
            check("summary passed through",
                  bool(summary_events) and
                  summary_events[0].get("summary") == "Short summary.")
            check("prompt asks for an about-50-word gist description",
                  "about 50 words" in sent and "gist description" in sent)

            image_events = [e for e in events if e.get("step") == "image"]
            check("image event streamed", bool(image_events))
            check("image prompt passed through",
                  image_events and image_events[0].get("image_description") == "A canned image prompt.")

            # --- Fallback when the LLM omits an image prompt ----------------
            print("\nPOST /api/create_role_stream (fallback image prompt)")
            fake.reply = (
                "=== ROLE ===\nRole body text.\n\n"
                "=== FILENAME ===\nTest_Role\n\n"
                "=== SUMMARY ===\nShort summary.\n"
            )
            resp = await request_role(client, "A bratty cheerleader")
            check("status 200", resp.status == 200, f"got {resp.status}")
            image_events = [e for e in sse_events(await resp.text()) if e.get("step") == "image"]
            fallback = (image_events[0].get("image_description") or "").lower() if image_events else ""
            check("fallback is hips-up", "hips-up shot" in fallback)
            check("fallback is attractive", "attractive" in fallback)
            check("fallback is smiling", "smile" in fallback)
            check("fallback matches personality", "personality" in fallback)

            # --- Collapsed one-line markers (the delimiter bug) ------------
            print("\nPOST /api/create_role_stream (collapsed === markers)")
            fake.reply = (
                "=== ROLE === Lucifer is a fallen angel. "
                "=== FILENAME === Lucifer_Brightstart "
                "=== IMAGE PROMPT === a winged angel in a dark cathedral "
                "=== SUMMARY === A brooding fallen angel with silver wings."
            )
            resp = await request_role(client, "a fallen angel")
            check("status 200", resp.status == 200, f"got {resp.status}")
            events = sse_events(await resp.text())
            filename_events = [e for e in events if e.get("step") == "filename"]
            image_events = [e for e in events if e.get("step") == "image"]
            summary_events = [e for e in events if e.get("step") == "summary"]
            check("collapsed filename parsed",
                  bool(filename_events) and
                  filename_events[0].get("filename") ==
                  "GOCHATAPPROLETAG_Lucifer_Brightstart.txt",
                  events)
            check("collapsed image prompt parsed",
                  bool(image_events) and
                  image_events[0].get("image_description") ==
                  "a winged angel in a dark cathedral",
                  events)
            check("collapsed summary has no markers",
                  bool(summary_events) and
                  summary_events[0].get("summary") ==
                  "A brooding fallen angel with silver wings.",
                  events)

            # --- Opening scene AI enhancement ------------------------------
            print("\nPOST /api/create_role_stream (opening scene enhancement)")
            opening_scene = "Mara waits at the station during a thunderstorm."
            fake.reply = "Rain drums on the station roof as Mara turns toward you."
            resp = await request_opening_scene(client, opening_scene)
            check("opening-scene status 200", resp.status == 200, f"got {resp.status}")
            events = sse_events(await resp.text())
            role_events = [
                e for e in events
                if e.get("step") == "role" and e.get("status") == "done"
            ]
            check("enhanced scene returned unchanged",
                  len(role_events) == 1
                  and role_events[0].get("role") == fake.reply)
            check("only opening-scene events emitted",
                  all(e.get("step") == "role" for e in events), events)
            opening_prompt = fake.prompts[-1] if fake.prompts else ""
            check("opening scene included in prompt", opening_scene in opening_prompt)
            check("no full-role output instructions",
                  "Generate a complete character role" not in opening_prompt
                  and "=== FILENAME ===" not in opening_prompt)

            # --- Page hint --------------------------------------------------
            print("\nGET /role_maker")
            resp = await client.get("/role_maker")
            check("/role_maker 200", resp.status == 200, f"got {resp.status}")
            body = (await resp.text()).lower()
            check("page mentions hips up", "from the hips up" in body)
            check("page mentions an attractive smile",
                  "attractive, smiling face" in body)
            check("page mentions personality expression", "personality" in body)
            check("AI enhancer requests opening-scene mode",
                  'output_mode: "opening_scene"' in body)
            check("page auto-fills the 50-word summary",
                  'getelementbyid("rolesummary")' in body and "capwords(" in body)
    finally:
        remove_fake()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    ok = asyncio.run(run())
    sys.exit(0 if ok else 1)

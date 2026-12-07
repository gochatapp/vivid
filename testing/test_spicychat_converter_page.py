"""
Smoke test for the SpicyChat Converter page's publish wiring.

Only issues GET requests plus one deliberately invalid POST, so it never starts
bots, touches the real config or calls an LLM. It verifies the page serves, that
Role Name sits inside the Process & Publish card (it gates both publish buttons),
that the visible "what is still missing" hint exists, that the page script
prefills the name from the API's role_name field without clobbering typed input,
and that every generated output field is hand-editable.

Run:  python testing/test_spicychat_converter_page.py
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
        print("\nGET /spicychat_converter")
        resp = await client.get("/spicychat_converter")
        check("/spicychat_converter 200", resp.status == 200, f"got {resp.status}")
        check("/spicychat_converter is html",
              "text/html" in resp.headers.get("Content-Type", ""))
        body = await resp.text()

        # The publish buttons were stranded: Process filled the text fields but
        # nothing filled #roleNameInput, so both buttons stayed disabled.
        check("role name input present once", body.count('id="roleNameInput"') == 1,
              f"count={body.count('id=\"roleNameInput\"')}")

        card_start = body.find("4. Process & Publish")
        card_end = body.find('id="publishHint"')
        name_at = body.find('id="roleNameInput"')
        check("publish card found", card_start >= 0 and card_end > card_start,
              f"start={card_start} end={card_end}")
        check("role name input lives in the publish card",
              card_start < name_at < card_end,
              f"card={card_start}..{card_end} input={name_at}")
        check("role name is auto-fill aware",
              "Auto-filled from your SpicyChat paste after Process" in body)
        check("role name hint explains the invented surname",
              "a fitting surname is invented when the paste only gives a first name" in body)

        # Re-uploaded cards carry a stale name in the body ("Allie" header,
        # "Mora" personality), so the page has to say which name won.
        note_at = body.find('id="roleNameNote"')
        check("rename note present once", body.count('id="roleNameNote"') == 1,
              f"count={body.count('id=\"roleNameNote\"')}")
        check("rename note sits in the publish card under the name input",
              card_start < name_at < note_at < card_end,
              f"card={card_start}..{card_end} input={name_at} note={note_at}")
        check("rename note starts hidden",
              'style="display:none"' in body[note_at:note_at + 120])

        hint_at = body.find('id="publishGateHint"')
        check("gate hint present", hint_at >= 0)
        check("gate hint sits in the publish card before the publish hint",
              card_start < hint_at < card_end,
              f"card={card_start}..{card_end} hint={hint_at}")

        # The editable gist-summary box drifted out of sync with the generated
        # summary (its one-way "touched" guard kept stale text), so the gist now
        # uses the Role Summary output directly and the box is gone.
        check("gist summary box removed",
              'id="gistSummaryInput"' not in body
              and "50-word Summary (for gist description)" not in body,
              str(body.count('id="gistSummaryInput"')))
        check("script no longer touches the gist summary box",
              "gistSummaryInput" not in body)
        check("gist description hint points at the Role Summary",
              "The gist description is the Role Summary (50 words) generated below." in body)
        check("gist description uses the generated summary",
              "description: roleSummaryOut.value.trim()" in body)
        check("local save sends the generated summary",
              "summary_50w: roleSummaryOut.value.trim()" in body)

        # Role Maker and the converter now share one set of image-prompt rules
        # (tools/image_prompt_rules.py): hips up, attractive, smiling, with the
        # expression still tied to personality.
        check("image prompt hint matches Role Maker's hips-up framing",
              "framed from the hips up, with an attractive, smiling face and "
              "the mouth and expression matched to the character's personality"
              in body)
        check("no waist-up framing left on the page",
              "waist up" not in body.lower() and "waist-up" not in body.lower())

        # The Role Description is the bot's role file now: the converter asks the
        # LLM for 400+ words opening with the Name/Age/Gender/Location header.
        check("role description hint states the 400-word floor",
              "400+ words" in body and "Name, Age, Gender and Location / Setting" in body)
        check("role description hint mentions the invented surname",
              "the surname, age, gender and setting are invented" in body)
        check("role description placeholder mentions the header fields",
              "Role description (400+ words, opening with Name / Age / Gender / Location)"
              in body)
        check("role description field is tall enough for a full sheet",
              'id="roleDescriptionOut" rows="20"' in body)

        # Every generated output is hand-editable: the page's input listeners
        # refresh both publish gates, so edits flow into the gist description,
        # the local save and the published files.
        for field_id in ("openingSceneOut", "roleDescriptionOut",
                         "roleSummaryOut", "imagePromptOut"):
            tag_start = body.find('id="' + field_id + '"')
            tag = body[tag_start:body.find(">", tag_start)] if tag_start >= 0 else ""
            check(field_id + " output exists once",
                  body.count('id="' + field_id + '"') == 1,
                  "count=" + str(body.count('id="' + field_id + '"')))
            check(field_id + " output is editable", "readonly" not in tag, tag)
        check("page says the outputs are editable",
              "All fields below are editable" in body)

        check("publish local button present", 'id="publishLocalBtn"' in body)
        check("publish online button present", 'id="publishOnlineBtn"' in body)
        check("publish local starts disabled",
              'id="publishLocalBtn" type="button" disabled' in body)
        check("publish online starts disabled",
              'id="publishOnlineBtn" type="button" disabled' in body)

        print("\ninline page script")
        check("script reads the API role_name", "data.role_name" in body)
        check("script sends the Role Name box to the API",
              "role_name: roleNameInput.value.trim()" in body)
        check("script asks the API to enhance the opening scene",
              "enhance_opening_scene: true" in body)
        check("script guards typed names",
              "roleNameInput.dataset.touched !== '1'" in body)
        check("script explains a rename",
              "function applyConversionName(data)" in body
              and "data.renamed_from" in body)
        check("script reports the invented surname",
              "data.completed_from" in body
              and "surname was invented for the role name" in body)
        check("note helper defined", "function setRoleNameNote(message)" in body)
        note_clears = body.count("setRoleNameNote('');")
        check("rename note is cleared on process and reset",
              note_clears >= 2, f"count={note_clears}")
        check("typing marks the name as touched",
              "roleNameInput.dataset.touched = '1'" in body)
        check("reset clears the touched flag",
              "delete roleNameInput.dataset.touched" in body)
        check("gate hint refresher defined",
              "function refreshPublishGateHint()" in body)
        check("local refresh updates the hint",
              "refreshPublishGateHint();" in body)
        check("online button sets its own tooltip",
              "publishOnlineBtn.title = !publishHasToken" in body)
        check("online button owns the publish handler",
              "publishOnlineBtn.onclick = async () => {" in body)

        # The old thumbnail card repeated "Publish Role to Online Library" and
        # offered a JSON dump nobody used — card 4 already has both publish
        # buttons, so those duplicates were dropped.
        check("duplicate publish button removed", 'id="publishBtn"' not in body)
        check("JSON export button removed",
              'id="exportJsonBtn"' not in body and "Export All as JSON" not in body)

        print("\nPOST /api/spicychat_convert (no text)")
        resp = await client.post("/api/spicychat_convert", json={})
        check("missing spicychat_text is a 400", resp.status == 400,
              f"got {resp.status}")
        data = await resp.json()
        check("error explains the missing field",
              "spicychat_text" in (data.get("error") or ""), str(data))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    ok = asyncio.run(run())
    sys.exit(0 if ok else 1)

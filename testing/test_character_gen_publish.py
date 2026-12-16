"""Tests for local Character Generator publishing and Markdown chat definitions."""

import asyncio
import base64
from io import BytesIO
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.content as content  # noqa: E402
import system.web_server as ws  # noqa: E402
from system.character_image import (  # noqa: E402
    character_image_for_saving,
    character_image_to_jpeg,
)
from system.chat_files import get_chat_persona_files, get_chat_role_files  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


async def run():
    png = BytesIO()
    Image.new("RGB", (4, 4), (30, 60, 90)).save(png, format="PNG")
    assert character_image_to_jpeg(png.getvalue()).startswith(b"\xff\xd8")
    still_bytes, still_ext = character_image_for_saving(png.getvalue())
    assert still_ext == ".jpg"
    assert still_bytes.startswith(b"\xff\xd8")

    def fake_image_for_saving(data):
        if data == b"animated webp":
            return b"webp image", ".webp"
        return b"jpeg image", ".jpg"

    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        personas_dir = root / "chats" / "personas"
        roles_dir = root / "chats" / "roles"
        payload = {
            "name": "Ada Lovelace",
            "character_description": "Name: Ada Lovelace\nSpecies: Human",
            "image_base64": base64.b64encode(b"test image").decode("ascii"),
            "opening_scene": "Ada waits by the library window.",
        }

        with mock.patch.object(ws, "CHAT_PERSONAS_DIR", personas_dir), \
             mock.patch.object(ws, "CHAT_ROLES_DIR", roles_dir), \
             mock.patch.object(ws, "character_image_for_saving", side_effect=fake_image_for_saving):
            async with TestClient(TestServer(ws.create_web_app())) as client:
                page = await client.get("/character_gen")
                page_body = await page.text()
                assert page.status == 200
                assert 'id="publishLocalBtn"' in page_body
                assert "let onlinePublished = false" in page_body
                assert "publishBothButton.disabled = onlinePublished" in page_body
                reset_start = page_body.index("onlinePublished = false;", page_body.index("const message = messages.join"))
                reset_fields = page_body.index("clearAllCharacterFields();", reset_start)
                assert reset_start < reset_fields < page_body.index('showStatus("Character published", message, false)')
                assert "window.scrollTo({ top: 0, behavior: \"smooth\" });" in page_body
                assert 'data-publish-type="persona"' in page_body
                assert 'data-publish-type="role"' in page_body
                assert '"/api/character_gen/save_local"' in page_body
                # Publishing goes into the creator pack now, not a fresh gist.
                assert '"/api/creator_pack/character"' in page_body
                assert '"/api/github/gist"' not in page_body
                assert "GOCHATAPPCHARACTERTAG_" not in page_body
                assert '"image_prompt.md"' not in page_body
                assert '"tags.md"' not in page_body
                assert '"opening_scene.md"' not in page_body
                assert '"thumb.md"' not in page_body
                assert "opening_scene: includeOpeningScene ? openingSceneInput.value.trim() : \"\"" in page_body
                assert "tags: characterTagsInput.value.trim()" in page_body
                assert "image_base64: imageBase64 || \"\"" in page_body
                assert "result.thumb_warning" in page_body
                assert page_body.index("onlineResult = await publishCharacterOnline") < page_body.index("localResult = await saveCharacterLocally")
                assert 'onlineResult.id' in page_body
                assert "gist_id: gistId" in page_body
                assert 'mode === "online" || contentType === "role"' in page_body
                assert 'contentType === "role" ? openingSceneInput.value.trim() : ""' in page_body
                assert '"/api/character_gen_image/frame"' in page_body
                # Animated WebP previews start on the 5 second poster frame,
                # with a Play animation button that swaps in the full WebP.
                assert 'id="toggleAnimationButton"' in page_body
                assert "PLAY_ANIMATION_NOTE" in page_body
                assert "renderImageAnimation" in page_body


                # The animated-WebP probe handed to browsers is a real 2-frame
                # WebP whose frames differ, so the canvas animation check works.
                probe_match = re.search(
                    r'ANIMATED_WEBP_PROBE = "data:image/webp;base64,([^"]+)"',
                    page_body,
                )
                assert probe_match, "animated WebP probe data URI is missing"
                with Image.open(BytesIO(base64.b64decode(probe_match.group(1)))) as probe:
                    assert probe.format == "WEBP"
                    assert probe.n_frames >= 2
                    probe.seek(0)
                    first_pixel = probe.convert("RGB").getpixel((0, 0))
                    probe.seek(1)
                    second_pixel = probe.convert("RGB").getpixel((0, 0))
                    assert first_pixel != second_pixel

                response = await client.post(
                    "/api/character_gen/save_local",
                    json={**payload, "type": "persona"},
                )
                result = await response.json()
                assert response.status == 200, result
                assert result["name"] == "Ada_Lovelace"
                assert (personas_dir / "Ada_Lovelace.md").read_text(encoding="utf-8") == payload["character_description"]
                assert (personas_dir / "Ada_Lovelace.jpg").read_bytes() == b"jpeg image"
                assert not (personas_dir / "Ada_Lovelace+opening_scene.md").exists()

                duplicate = await client.post(
                    "/api/character_gen/save_local",
                    json={**payload, "type": "persona", "character_description": "Changed"},
                )
                assert duplicate.status == 409
                assert (personas_dir / "Ada_Lovelace.md").read_text(encoding="utf-8") == payload["character_description"]

                invalid_gist_id = await client.post(
                    "/api/character_gen/save_local",
                    json={**payload, "type": "role", "gist_id": "../bad"},
                )
                assert invalid_gist_id.status == 400

                role = await client.post(
                    "/api/character_gen/save_local",
                    json={
                        **payload,
                        "type": "role",
                        "gist_id": "12cb42f3283180898c29004e2f475bee",
                    },
                )
                role_result = await role.json()
                assert role.status == 200, role_result
                role_stem = "Ada_Lovelace!12cb42f3283180898c29004e2f475bee"
                assert role_result["name"] == role_stem
                assert (roles_dir / f"{role_stem}.md").exists()
                assert (roles_dir / f"{role_stem}.jpg").read_bytes() == b"jpeg image"
                assert (roles_dir / f"{role_stem}+opening_scene.md").read_text(encoding="utf-8") == payload["opening_scene"]

                # An animated WebP portrait is saved as .webp, not .jpg.
                animated = await client.post(
                    "/api/character_gen/save_local",
                    json={
                        "name": "Grace Hopper",
                        "character_description": "Name: Grace Hopper\nSpecies: Human",
                        "image_base64": base64.b64encode(b"animated webp").decode("ascii"),
                        "type": "persona",
                    },
                )
                animated_result = await animated.json()
                assert animated.status == 200, animated_result
                assert (personas_dir / "Grace_Hopper.md").exists()
                assert (personas_dir / "Grace_Hopper.webp").read_bytes() == b"webp image"
                assert not (personas_dir / "Grace_Hopper.jpg").exists()
                assert any(path.endswith("Grace_Hopper.webp") for path in animated_result["files"])

        assert [path.stem for path in get_chat_role_files(roles_dir)] == [role_stem]
        assert [path.stem for path in get_chat_persona_files(personas_dir)] == [
            "Ada_Lovelace",
            "Grace_Hopper",
        ]
        with mock.patch.object(content, "CHAT_ROLES_DIR", roles_dir), \
             mock.patch.object(content, "CHAT_PERSONAS_DIR", personas_dir):
            role_content = content.get_role_content(
                "Ada_Lovelace!12cb42f3283180898c29004e2f475bee"
            )
            persona_content = content.get_persona_content("Ada_Lovelace")
            assert role_content.startswith("You will answer as the character described")
            assert payload["character_description"] in role_content
            assert role_content.rstrip().endswith("[END OF ROLE: Ada Lovelace]")
            assert persona_content.startswith("USER PERSONA - context for the user")
            assert payload["character_description"] in persona_content
            assert persona_content.rstrip().endswith("[END OF USER PERSONA: Ada Lovelace]")

    print("Character Generator local publishing and Gist wiring passed.")
    return True


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

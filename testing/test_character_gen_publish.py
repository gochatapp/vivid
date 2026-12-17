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
        backups_dir = root / "chats" / "backups"
        stories_dir = root / "stories"
        for folder in (personas_dir, roles_dir, backups_dir, stories_dir):
            folder.mkdir(parents=True)
        payload = {
            "name": "Ada Lovelace",
            "character_description": "Name: Ada Lovelace\nSpecies: Human",
            "image_base64": base64.b64encode(b"test image").decode("ascii"),
            "opening_scene": "Ada waits by the library window.",
        }

        with mock.patch.object(ws, "CHAT_PERSONAS_DIR", personas_dir), \
             mock.patch.object(ws, "CHAT_ROLES_DIR", roles_dir), \
             mock.patch.object(ws, "CHAT_BACKUPS_DIR", backups_dir), \
             mock.patch.object(ws, "STORIES_DIR", stories_dir), \
             mock.patch.object(ws, "BASE_DIR", root), \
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
                assert "onlineResult.url" in page_body
                assert 'mode === "online" || contentType === "role"' in page_body
                assert 'contentType === "role" ? openingSceneInput.value.trim() : ""' in page_body
                assert '"/api/character_gen_image/frame"' in page_body
                # Animated WebP previews start on the 5 second poster frame,
                # with a Play animation button that swaps in the full WebP.
                assert 'id="toggleAnimationButton"' in page_body
                assert "PLAY_ANIMATION_NOTE" in page_body
                assert "renderImageAnimation" in page_body

                # One "Edit a Character" dropdown right below the LLM
                # Configuration section: it scans the local Name!local roles and
                # personas plus the user's own published records. The old
                # three-picker "Load a Character" block is gone.
                assert 'id="editCharacterBar"' in page_body
                assert 'id="editCharacterSelect"' in page_body
                assert 'id="editTargetStatus"' in page_body
                assert (
                    page_body.index('id="llmConfigurationSection"')
                    < page_body.index('id="editCharacterSelect"')
                    < page_body.index("2. Character Description")
                )
                assert 'id="loadCharacterSection"' not in page_body
                assert 'id="localRolesSelect"' not in page_body
                assert 'id="localPersonasSelect"' not in page_body
                assert 'id="onlineRecordsSelect"' not in page_body
                assert '"/api/character_gen/local"' in page_body
                assert '"/api/character_gen/online"' in page_body
                assert "let editTarget = null;" in page_body
                assert "resetEditTarget();" in page_body
                assert "overwrite: true, stem: editTarget.stem" in page_body
                assert "payload.replace = true;" in page_body
                assert "New character — nothing selected." in page_body
                # Local saves are always Name!local: the client sends no gist id.
                assert "gist_id: gistId" not in page_body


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
                # A new local save is stored in the local state: Name!local.
                assert result["name"] == "Ada_Lovelace!local"
                assert (personas_dir / "Ada_Lovelace!local.md").read_text(encoding="utf-8") == payload["character_description"]
                assert (personas_dir / "Ada_Lovelace!local.jpg").read_bytes() == b"jpeg image"
                assert not (personas_dir / "Ada_Lovelace!local+opening_scene.md").exists()

                duplicate = await client.post(
                    "/api/character_gen/save_local",
                    json={**payload, "type": "persona", "character_description": "Changed"},
                )
                assert duplicate.status == 409
                assert (personas_dir / "Ada_Lovelace!local.md").read_text(encoding="utf-8") == payload["character_description"]

                # Re-editing a local character overwrites the same stem verbatim.
                edited = await client.post(
                    "/api/character_gen/save_local",
                    json={
                        **payload,
                        "type": "persona",
                        "character_description": "Name: Ada Lovelace\nSpecies: Human\nEdited.",
                        "overwrite": True,
                        "stem": "Ada_Lovelace!local",
                    },
                )
                edited_result = await edited.json()
                assert edited.status == 200, edited_result
                assert edited_result["name"] == "Ada_Lovelace!local"
                assert edited_result.get("overwritten") is True
                assert (personas_dir / "Ada_Lovelace!local.md").read_text(encoding="utf-8").endswith("Edited.")
                assert (personas_dir / "Ada_Lovelace!local.jpg").read_bytes() == b"jpeg image"

                untouched = await client.post(
                    "/api/character_gen/save_local",
                    json={**payload, "type": "persona", "character_description": "Again"},
                )
                assert untouched.status == 409

                unsafe_stem = await client.post(
                    "/api/character_gen/save_local",
                    json={**payload, "type": "persona", "overwrite": True, "stem": "../escape"},
                )
                assert unsafe_stem.status == 400

                # A save that also published online still lands on Name!local:
                # a gist id in the payload is ignored, never part of the stem.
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
                role_stem = "Ada_Lovelace!local"
                assert role_result["name"] == role_stem
                assert (roles_dir / f"{role_stem}.md").exists()
                assert (roles_dir / f"{role_stem}.jpg").read_bytes() == b"jpeg image"
                assert (roles_dir / f"{role_stem}+opening_scene.md").read_text(encoding="utf-8") == payload["opening_scene"]

                # Re-editing that local role overwrites the same !local stem.
                relinked = await client.post(
                    "/api/character_gen/save_local",
                    json={
                        **payload,
                        "type": "role",
                        "character_description": "Name: Ada Lovelace\nSpecies: Human\nEdited online copy.",
                        "opening_scene": "",
                        "overwrite": True,
                        "stem": role_stem,
                    },
                )
                relinked_result = await relinked.json()
                assert relinked.status == 200, relinked_result
                assert relinked_result["name"] == role_stem
                assert (roles_dir / f"{role_stem}.md").read_text(encoding="utf-8").endswith("Edited online copy.")
                assert not (roles_dir / f"{role_stem}+opening_scene.md").exists()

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
                assert animated_result["name"] == "Grace_Hopper!local"
                assert (personas_dir / "Grace_Hopper!local.md").exists()
                assert (personas_dir / "Grace_Hopper!local.webp").read_bytes() == b"webp image"
                assert not (personas_dir / "Grace_Hopper!local.jpg").exists()
                assert any(path.endswith("Grace_Hopper!local.webp") for path in animated_result["files"])

                # Only Name!local files are local. An installed copy of a
                # published record (Name!<gist_id>) must not be listed.
                installed_stem = "Alice_Vance!22ceb42f3283180898c29004e2f475bee"
                installed_file = personas_dir / f"{installed_stem}.md"
                installed_file.write_text("Name: Alice Vance\nSpecies: Human", encoding="utf-8")

                print("\nlocal pickers (GET /api/character_gen/local + load)")
                resp = await client.get("/api/character_gen/local")
                listing = await resp.json()
                assert resp.status == 200, listing
                role_entries = {entry["stem"]: entry for entry in listing["roles"]}
                persona_entries = {entry["stem"]: entry for entry in listing["personas"]}
                assert role_stem in role_entries, role_entries
                assert role_entries[role_stem]["name"] == "Ada Lovelace"
                assert "state" not in role_entries[role_stem]
                assert "gist_id" not in role_entries[role_stem]
                assert "Ada_Lovelace!local" in persona_entries, persona_entries
                assert persona_entries["Ada_Lovelace!local"]["name"] == "Ada Lovelace"
                assert installed_stem not in persona_entries, persona_entries
                assert all(entry["stem"].endswith("!local") for entry in persona_entries.values())
                assert all("+opening_scene" not in stem for stem in persona_entries)
                assert listing["stories"] == []

                resp = await client.get(
                    "/api/character_gen/local/load",
                    params={"kind": "role", "stem": role_stem},
                )
                loaded = await resp.json()
                assert resp.status == 200, loaded
                assert loaded["description"].endswith("Edited online copy.")
                assert loaded["name"] == "Ada Lovelace"
                assert "state" not in loaded
                assert "gist_id" not in loaded
                assert loaded["image_data_url"].startswith("data:image/jpeg;base64,")
                assert loaded["opening_scene"] == ""

                # The published record's file is not a local character: no load.
                resp = await client.get(
                    "/api/character_gen/local/load",
                    params={"kind": "persona", "stem": installed_stem},
                )
                assert resp.status == 404
                installed_file.unlink()

                resp = await client.get(
                    "/api/character_gen/local/load",
                    params={"kind": "persona", "stem": "Nobody!local"},
                )
                assert resp.status == 404

                resp = await client.get(
                    "/api/character_gen/local/load",
                    params={"kind": "persona", "stem": "../etc"},
                )
                assert resp.status == 400

                print("\nPOST /api/local_delete")
                resp = await client.post(
                    "/api/local_delete",
                    json={"kind": "persona", "stem": "Ada_Lovelace!local"},
                )
                deleted = await resp.json()
                assert resp.status == 200, deleted
                assert deleted["ok"] is True
                assert "local_deletes" in deleted["backup"]
                assert not (personas_dir / "Ada_Lovelace!local.md").exists()
                assert not (personas_dir / "Ada_Lovelace!local.jpg").exists()
                backup_dir = root / deleted["backup"]
                assert (backup_dir / "Ada_Lovelace!local.md").exists()
                assert (backup_dir / "Ada_Lovelace!local.jpg").exists()

                resp = await client.post(
                    "/api/local_delete",
                    json={"kind": "persona", "stem": "Ada_Lovelace!local"},
                )
                assert resp.status == 404

                resp = await client.post(
                    "/api/local_delete",
                    json={"kind": "story", "stem": "x"},
                )
                assert resp.status == 400

        assert [path.stem for path in get_chat_role_files(roles_dir)] == [role_stem]
        assert [path.stem for path in get_chat_persona_files(personas_dir)] == [
            "Grace_Hopper!local",
        ]
        with mock.patch.object(content, "CHAT_ROLES_DIR", roles_dir), \
             mock.patch.object(content, "CHAT_PERSONAS_DIR", personas_dir):
            role_content = content.get_role_content(role_stem)
            persona_content = content.get_persona_content("Grace_Hopper!local")
            assert role_content.startswith("You will answer as the character described")
            assert "Edited online copy." in role_content
            assert role_content.rstrip().endswith("[END OF ROLE: Ada Lovelace]")
            assert persona_content.startswith("USER PERSONA - context for the user")
            assert "Name: Grace Hopper\nSpecies: Human" in persona_content
            assert persona_content.rstrip().endswith("[END OF USER PERSONA: Grace Hopper]")

    print("Character Generator local publishing and Gist wiring passed.")
    return True


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

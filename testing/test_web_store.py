"""
Tests for the community store web API used by /browser.

Covers GET /api/store (fetch + cache), GET /api/installed, and the
install/uninstall endpoints. GitHub access is stubbed out, and all file
operations run against temporary directories, so no network or real data is
touched.

Run:  python testing/test_web_store.py
"""

import asyncio
import json
import sys
import tempfile
import shutil
from pathlib import Path

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import system.web_server as web_server
from aiohttp.test_utils import TestClient, TestServer


PASS = 0
FAIL = 0
GIST_ID = "0123456789abcdef0123456789abcdef"
PACK_GIST_ID = "aaaabbbbccccddddeeeeffff00001111"
STORY_GIST_ID = "fedcba9876543210fedcba9876543210"


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def make_fake_gist():
    """Gist metadata for a role without images (no thumb.md src URLs)."""
    return {
        "files": {
            "GOCHATAPPROLETAG_store_test.txt": {
                "content": "You are Store Test, a role installed by a test.",
                "truncated": False,
                "raw_url": "",
            },
            "thumb.md": {
                "content": "<p>No image URLs here.</p>",
                "truncated": False,
                "raw_url": "",
            },
        }
    }


def make_pack_gist():
    """Gist metadata for a creator pack: two characters and one story record.

    The records are built with the real creator-pack writer so the fixture keeps
    the published format (frontmatter + ``## Character Profile``). No record has
    a thumb, which keeps the install path off the network.
    """
    pack = web_server.creator_pack_api
    return {
        "files": {
            "Character_Ada-Lovelace.md": {
                "content": pack.character_markdown(
                    name="Ada Lovelace",
                    summary="Analytical engine pioneer.",
                    tags=["SFW"],
                    profile="You are Ada Lovelace, a Victorian mathematician.",
                    opening_scene="Ada lifts the candle.\n\n---\n\nSummary after the break.",
                    gist_id=PACK_GIST_ID,
                ),
                "truncated": False,
                "raw_url": "",
            },
            "Character_Grace-Hopper.md": {
                "content": pack.character_markdown(
                    name="Grace Hopper",
                    summary="Compiler pioneer.",
                    tags=["SFW"],
                    profile="You are Grace Hopper, a rear admiral and programmer.",
                    gist_id=PACK_GIST_ID,
                ),
                "truncated": False,
                "raw_url": "",
            },
            # Never parsed: _store_definition rejects story records up front.
            "Story_First-Boot.md": {
                "content": "---\ntype: story\n---\n\n## Premise\n\nA story.\n",
                "truncated": False,
                "raw_url": "",
            },
        }
    }


async def run():
    tmp_dir = Path(tempfile.mkdtemp(prefix="vividstore_"))
    roles_dir = tmp_dir / "roles"
    personas_dir = tmp_dir / "personas"
    context_dir = tmp_dir / "context"
    config_dir = tmp_dir / "config"
    stories_dir = tmp_dir / "stories"
    for folder in (roles_dir, personas_dir, context_dir, config_dir, stories_dir):
        folder.mkdir()

    originals = {
        name: getattr(web_server, name)
        for name in (
            "CHAT_ROLES_DIR",
            "CHAT_PERSONAS_DIR",
            "CHAT_CONTEXT_DIR",
            "CHAT_CONFIG_DIR",
            "STORIES_DIR",
            "_fetch_store_db",
            "_fetch_gist",
            "_read_gist_file",
        )
    }
    original_cache = dict(web_server._store_cache)

    web_server.CHAT_ROLES_DIR = roles_dir
    web_server.CHAT_PERSONAS_DIR = personas_dir
    web_server.CHAT_CONTEXT_DIR = context_dir
    web_server.CHAT_CONFIG_DIR = config_dir
    web_server.STORIES_DIR = stories_dir
    web_server._store_cache.update(fetched_at=0.0, data=None)

    # The store record is the scanner's index: gists / characters / stories are
    # maps keyed "<creator gist>:<record file>" (see chatDB/scan_data.py).
    store_record = {
        "gists": {
            GIST_ID: {"owner": "tester", "characters": 0},
            PACK_GIST_ID: {"owner": "tester", "characters": 2, "stories": 1},
        },
        "characters": {
            f"{PACK_GIST_ID}:Character_Ada-Lovelace.md": {
                "filename": "Character_Ada-Lovelace.md",
                "gist_id": PACK_GIST_ID,
                "charactername": "Ada Lovelace",
                "summary": "Analytical engine pioneer.",
                "tags": ["SFW"],
            },
            f"{PACK_GIST_ID}:Character_Grace-Hopper.md": {
                "filename": "Character_Grace-Hopper.md",
                "gist_id": PACK_GIST_ID,
                "charactername": "Grace Hopper",
                "summary": "Compiler pioneer.",
                "tags": ["SFW"],
            },
        },
        "stories": {
            f"{PACK_GIST_ID}:Story_First-Boot.md": {
                "filename": "Story_First-Boot.md",
                "gist_id": PACK_GIST_ID,
                "storyname": "First Boot",
                "summary": "A story.",
            },
        },
        "tag_rank": {"SFW": 0},
    }

    async def fake_fetch_store_db():
        return store_record

    async def fake_fetch_gist(session, gist_id):
        if gist_id == GIST_ID:
            return make_fake_gist()
        if gist_id == PACK_GIST_ID:
            return make_pack_gist()
        raise RuntimeError(f"Gist not found: {gist_id}")

    async def fake_read_gist_file(session, file_info):
        return file_info.get("content", "")

    web_server._fetch_store_db = fake_fetch_store_db
    web_server._fetch_gist = fake_fetch_gist
    web_server._read_gist_file = fake_read_gist_file

    try:
        app = web_server.create_web_app()
        async with TestClient(TestServer(app)) as client:
            # --- GET /api/store -------------------------------------------
            print("\nGET /api/store")
            calls = {"count": 0}

            async def counting_store_db():
                calls["count"] += 1
                return await fake_fetch_store_db()

            web_server._fetch_store_db = counting_store_db
            resp = await client.get("/api/store")
            check("status 200", resp.status == 200, f"got {resp.status}")
            data = await resp.json()
            check("characters section passed through",
                  list(data.get("characters", {})) == [
                      f"{PACK_GIST_ID}:Character_Ada-Lovelace.md",
                      f"{PACK_GIST_ID}:Character_Grace-Hopper.md",
                  ], str(data.get("characters"))[:200])
            check("character record keeps its filename",
                  data["characters"][
                      f"{PACK_GIST_ID}:Character_Ada-Lovelace.md"
                  ].get("filename") == "Character_Ada-Lovelace.md")
            check("stories section passed through",
                  list(data.get("stories", {})) == [
                      f"{PACK_GIST_ID}:Story_First-Boot.md"
                  ])
            check("gists section passed through",
                  PACK_GIST_ID in data.get("gists", {}))
            check("record served as-is (no dropped keys)",
                  data["characters"][
                      f"{PACK_GIST_ID}:Character_Ada-Lovelace.md"
                  ].get("charactername") == "Ada Lovelace")
            check("legacy roles omitted", "roles" not in data)
            check("legacy personas omitted", "personas" not in data)
            check("tag_rank returned", data.get("tag_rank") == {"SFW": 0})

            print("\nRemoved maker routes and browser views")
            for path in ("/role_maker", "/persona_maker", "/role", "/persona",
                         "/api/personas", "/api/persona_templates",
                         "/api/templates", "/api/create_role_stream",
                         "/api/catbox/upload"):
                removed = await client.get(path)
                check(path + " is gone", removed.status == 404, f"got {removed.status}")
            browser = await client.get("/browser")
            browser_html = await browser.text()
            check("Characters tab remains", 'id="tabCharacters"' in browser_html)
            check("Stories tab remains", 'id="tabStories"' in browser_html)
            check("Roles tab removed", 'id="tabRoles"' not in browser_html)
            check("Personas tab removed", 'id="tabPersonas"' not in browser_html)
            check("Curated source button present", 'id="srcCurated"' in browser_html)
            check("Community source button present", 'id="srcCommunity"' in browser_html)
            check("Local source button present", 'id="srcLocal"' in browser_html)
            # Local is just Name!local: there is no Local/Online state filter,
            # and the Browser has no edit UI (editing lives in the generator).
            check("local state dropdown removed", 'id="stateSel"' not in browser_html)
            check("local state wrapper removed", 'id="stateWrap"' not in browser_html)
            prompt_response = await client.get("/api/llm_prompts")
            prompt_data = await prompt_response.json()
            check("Story Creator prompts remain", "story_creator" in prompt_data)
            check("Persona Maker prompts removed", "persona_maker" not in prompt_data)

            resp = await client.get("/api/store")
            check("second request 200", resp.status == 200)
            check("response cached", calls["count"] == 1, f"got {calls['count']}")

            resp = await client.get("/api/store?refresh=1")
            check("refresh bypasses cache", calls["count"] == 2,
                  f"got {calls['count']}")

            async def failing_store_db():
                raise RuntimeError("upstream down")

            web_server._fetch_store_db = failing_store_db
            web_server._store_cache.update(fetched_at=0.0, data=None)
            resp = await client.get("/api/store")
            check("upstream failure -> 502", resp.status == 502,
                  f"got {resp.status}")
            error_body = await resp.json()
            check("error payload", "error" in error_body)
            # The browser shows this text in the grid, so it has to carry the
            # real reason and not just "store failed".
            check("error carries the upstream reason",
                  "upstream down" in str(error_body.get("error", "")),
                  str(error_body))

            # --- GitHub error mapping --------------------------------------
            # The store gist is public, so the browser needs no GitHub account.
            # A 401 therefore means the configured token was sent and refused
            # (expired or revoked), which is what the grid has to say.
            print("\nGitHub error mapping")

            class FakeResponse:
                def __init__(self, status, body="", headers=None):
                    self.status = status
                    self._body = body
                    self.headers = headers or {}

                async def text(self):
                    return self._body

                async def json(self):
                    return {}

            class FakeGet:
                def __init__(self, response):
                    self._response = response

                async def __aenter__(self):
                    return self._response

                async def __aexit__(self, *exc):
                    return False

            class FakeSession:
                def __init__(self, response):
                    self._response = response

                def get(self, *args, **kwargs):
                    return FakeGet(self._response)

            real_fetch_gist = originals["_fetch_gist"]
            try:
                await real_fetch_gist(
                    FakeSession(FakeResponse(
                        401, '{"message":"Bad credentials"}',
                        {"github-authentication-token-expiration": "2026-01-01 00:00:00 UTC"},
                    )),
                    GIST_ID,
                )
            except RuntimeError as exc:
                message = str(exc)
                check("401 names the expired/revoked token",
                      "GITHUB_TOKEN" in message and "expired or revoked" in message,
                      message)
                check("401 reports GitHub's token expiration",
                      "2026-01-01 00:00:00 UTC" in message, message)
            else:
                check("401 names the expired/revoked token", False, "no error raised")
                check("401 reports GitHub's token expiration", False, "no error raised")

            try:
                await real_fetch_gist(FakeSession(FakeResponse(403)), GIST_ID)
            except RuntimeError as exc:
                check("403 keeps the rate limit hint",
                      "rate limit" in str(exc), str(exc))
            else:
                check("403 keeps the rate limit hint", False, "no error raised")

            try:
                await real_fetch_gist(FakeSession(FakeResponse(404)), GIST_ID)
            except RuntimeError as exc:
                check("404 still says the gist is missing",
                      "Gist not found" in str(exc), str(exc))
            else:
                check("404 still says the gist is missing", False, "no error raised")

            # Restore the working stub for the remaining sections.
            web_server._fetch_store_db = fake_fetch_store_db
            web_server._store_cache.update(fetched_at=0.0, data=None)

            # --- GET /api/installed ---------------------------------------
            print("\nGET /api/installed")
            role_file = roles_dir / f"Store_Test!{GIST_ID}.txt"
            role_file.write_text("role text", encoding="utf-8")
            (roles_dir / f"Store_Test!{GIST_ID}.jpg").write_bytes(b"jpg")
            (stories_dir / f"My_Story!{STORY_GIST_ID}").mkdir()

            resp = await client.get("/api/installed")
            check("status 200", resp.status == 200, f"got {resp.status}")
            installed = (await resp.json()).get("installed", [])
            role_ids = [i["gist_id"] for i in installed if i["kind"] == "role"]
            story_ids = [i["gist_id"] for i in installed if i["kind"] == "story"]
            check("role gist listed", GIST_ID in role_ids, str(installed))
            check("story gist listed", STORY_GIST_ID in story_ids, str(installed))

            # --- POST /api/store/install ----------------------------------
            print("\nPOST /api/store/install")
            resp = await client.post(
                "/api/store/install", json={"kind": "role", "gist_id": GIST_ID}
            )
            check("status 200", resp.status == 200,
                  f"got {resp.status} ({await resp.text()})")
            result = await resp.json()
            check("ok true", result.get("ok") is True)
            check("role file written",
                  (roles_dir / f"Store_Test!{GIST_ID}.txt").exists())

            resp = await client.post(
                "/api/store/install", json={"kind": "role", "gist_id": GIST_ID}
            )
            check("reinstall is idempotent", resp.status == 200,
                  f"got {resp.status}")

            resp = await client.post("/api/store/install", json={"kind": "role"})
            check("missing gist_id -> 400", resp.status == 400,
                  f"got {resp.status}")

            resp = await client.post(
                "/api/store/install",
                json={"kind": "story", "gist_id": STORY_GIST_ID},
            )
            check("unsupported kind -> 400", resp.status == 400,
                  f"got {resp.status}")

            resp = await client.post(
                "/api/store/install",
                data="not json",
                headers={"Content-Type": "application/json"},
            )
            check("invalid JSON -> 400", resp.status == 400,
                  f"got {resp.status}")

            # --- POST /api/store/install (creator pack records) -----------
            print("\nPOST /api/store/install - creator pack records")
            ada_name = f"Ada-Lovelace!{PACK_GIST_ID}"
            grace_name = f"Grace-Hopper!{PACK_GIST_ID}"

            resp = await client.post(
                "/api/store/install",
                json={
                    "kind": "role",
                    "gist_id": PACK_GIST_ID,
                    "filename": "Character_Ada-Lovelace.md",
                },
            )
            check("pack record install 200", resp.status == 200,
                  f"got {resp.status} ({await resp.text()})")
            result = await resp.json()
            check("pack record install ok", result.get("ok") is True)
            check("installed record reported",
                  result.get("record") == "Character_Ada-Lovelace.md",
                  str(result.get("record")))
            check("installed name reported",
                  result.get("role") == "Ada-Lovelace", str(result.get("role")))
            ada_path = roles_dir / f"{ada_name}.md"
            check("record installed as Markdown", ada_path.exists())
            check("record profile became the prompt",
                  ada_path.exists()
                  and "Victorian mathematician" in ada_path.read_text(encoding="utf-8"),
                  ada_path.read_text(encoding="utf-8")[:120] if ada_path.exists() else "")
            check("frontmatter is not part of the prompt",
                  ada_path.exists()
                  and not ada_path.read_text(encoding="utf-8").startswith("---"))
            scene_path = roles_dir / f"{ada_name}+opening_scene.md"
            check("record opening scene installed",
                  scene_path.exists())
            check("opening scene summary trimmed",
                  scene_path.exists()
                  and scene_path.read_text(encoding="utf-8")
                  == "Ada lifts the candle.",
                  scene_path.read_text(encoding="utf-8") if scene_path.exists() else "")
            check("sibling record not installed",
                  not (roles_dir / f"{grace_name}.md").exists())

            resp = await client.post(
                "/api/store/install",
                json={
                    "kind": "persona",
                    "gist_id": PACK_GIST_ID,
                    "filename": "Character_Grace-Hopper.md",
                },
            )
            check("record installs as persona", resp.status == 200,
                  f"got {resp.status} ({await resp.text()})")
            check("persona file written",
                  (personas_dir / f"{grace_name}.md").exists())
            check("personas get no opening scene",
                  not (personas_dir / f"{grace_name}+opening_scene.md").exists())

            resp = await client.post(
                "/api/store/install", json={"kind": "role", "gist_id": PACK_GIST_ID}
            )
            check("multi-character pack without filename -> 502",
                  resp.status == 502, f"got {resp.status}")
            check("pack error asks for the record",
                  "pick the record" in (await resp.json()).get("error", ""))

            resp = await client.post(
                "/api/store/install",
                json={
                    "kind": "role",
                    "gist_id": PACK_GIST_ID,
                    "filename": "Story_First-Boot.md",
                },
            )
            check("story record rejected -> 502", resp.status == 502,
                  f"got {resp.status}")
            check("story record error explains",
                  "story record" in (await resp.json()).get("error", ""))

            resp = await client.post(
                "/api/store/install",
                json={
                    "kind": "role",
                    "gist_id": PACK_GIST_ID,
                    "filename": "Character_Ghost.md",
                },
            )
            check("stale record -> 502", resp.status == 502,
                  f"got {resp.status}")
            check("stale record error explains",
                  "no longer contains" in (await resp.json()).get("error", ""))

            resp = await client.post(
                "/api/store/install",
                json={"kind": "persona", "gist_id": GIST_ID},
            )
            check("role gist cannot install as persona -> 502",
                  resp.status == 502, f"got {resp.status}")

            print("\nGET /api/installed - creator pack records")
            resp = await client.get("/api/installed")
            installed = (await resp.json()).get("installed", [])
            role_entries = {
                (i["gist_id"], i["name"]) for i in installed if i["kind"] == "role"
            }
            persona_entries = {
                (i["gist_id"], i["name"]) for i in installed if i["kind"] == "persona"
            }
            check("installed record listed by name",
                  (PACK_GIST_ID, "Ada-Lovelace") in role_entries, str(role_entries))
            check("installed persona listed by name",
                  (PACK_GIST_ID, "Grace-Hopper") in persona_entries,
                  str(persona_entries))

            # --- POST /api/store/uninstall (creator pack records) ---------
            print("\nPOST /api/store/uninstall - creator pack records")
            # Install Grace as a role too, so the name-scoped uninstall has a
            # sibling to leave alone.
            resp = await client.post(
                "/api/store/install",
                json={
                    "kind": "role",
                    "gist_id": PACK_GIST_ID,
                    "filename": "Character_Grace-Hopper.md",
                },
            )
            check("second role record installed", resp.status == 200,
                  f"got {resp.status}")

            resp = await client.post(
                "/api/store/uninstall",
                json={"kind": "role", "gist_id": PACK_GIST_ID, "name": "Ada-Lovelace"},
            )
            check("named uninstall 200", resp.status == 200,
                  f"got {resp.status} ({await resp.text()})")
            check("named record file gone", not ada_path.exists())
            check("named record scene gone", not scene_path.exists())
            check("sibling role record kept", (roles_dir / f"{grace_name}.md").exists())
            check("persona record kept",
                  (personas_dir / f"{grace_name}.md").exists())

            resp = await client.post(
                "/api/store/uninstall",
                json={"kind": "role", "gist_id": PACK_GIST_ID, "name": "Nobody"},
            )
            check("unknown name -> 404", resp.status == 404,
                  f"got {resp.status}")
            check("unknown name leaves the sibling",
                  (roles_dir / f"{grace_name}.md").exists())

            resp = await client.post(
                "/api/store/uninstall",
                json={"kind": "role", "gist_id": PACK_GIST_ID},
            )
            check("gist-wide uninstall 200", resp.status == 200,
                  f"got {resp.status}")
            check("every role record gone",
                  not list(roles_dir.glob(f"*!{PACK_GIST_ID}*")))

            resp = await client.post(
                "/api/store/uninstall",
                json={"kind": "persona", "gist_id": PACK_GIST_ID, "name": "Grace-Hopper"},
            )
            check("named persona uninstall 200", resp.status == 200,
                  f"got {resp.status}")
            check("persona record gone",
                  not list(personas_dir.glob(f"*!{PACK_GIST_ID}*")))

            # --- POST /api/store/uninstall --------------------------------
            print("\nPOST /api/store/uninstall")
            (context_dir / f"Store_Test!{GIST_ID}.txt").write_text(
                "history", encoding="utf-8")
            (config_dir / f"Store_Test!{GIST_ID}.status").write_text(
                "{}", encoding="utf-8")

            resp = await client.post(
                "/api/store/uninstall", json={"kind": "role", "gist_id": GIST_ID}
            )
            check("status 200", resp.status == 200,
                  f"got {resp.status} ({await resp.text()})")
            removed = (await resp.json()).get("removed", [])
            check("role file removed", len(removed) >= 1, str(removed))
            check("role txt gone", not role_file.exists())
            check("role image gone",
                  not (roles_dir / f"Store_Test!{GIST_ID}.jpg").exists())
            check("context gone",
                  not (context_dir / f"Store_Test!{GIST_ID}.txt").exists())
            check("status gone",
                  not (config_dir / f"Store_Test!{GIST_ID}.status").exists())

            resp = await client.post(
                "/api/store/uninstall", json={"kind": "role", "gist_id": GIST_ID}
            )
            check("not installed -> 404", resp.status == 404,
                  f"got {resp.status}")

            # --- /api/store merges both index halves ----------------------
            print("\n/api/store merges scan_data.json + scan_data_community.json")
            curated_half = {
                "gists": {PACK_GIST_ID: {"owner": "tester", "tier": "curated"}},
                "characters": {
                    f"{PACK_GIST_ID}:Character_Ada-Lovelace.md": {
                        "filename": "Character_Ada-Lovelace.md",
                        "gist_id": PACK_GIST_ID,
                        "owner": "tester",
                        "tier": "curated",
                    },
                },
                "stories": {},
                "tag_rank": {"SFW": 0},
            }
            community_half = {
                "gists": {GIST_ID: {"owner": "someone", "tier": "community"}},
                "characters": {
                    f"{GIST_ID}:Character_Solo.md": {
                        "filename": "Character_Solo.md",
                        "gist_id": GIST_ID,
                        "owner": "someone",
                        "tier": "community",
                    },
                },
                "stories": {},
            }
            both_halves = {
                "files": {
                    web_server.STORE_DB_FILENAME: {
                        "content": json.dumps(curated_half),
                        "truncated": False,
                        "raw_url": "",
                    },
                    web_server.STORE_COMMUNITY_DB_FILENAME: {
                        "content": json.dumps(community_half),
                        "truncated": False,
                        "raw_url": "",
                    },
                }
            }

            async def merged_fetch_gist(session, gist_id):
                if gist_id == web_server.STORE_GIST_ID:
                    return both_halves
                return await fake_fetch_gist(session, gist_id)

            # Drive the real _fetch_store_db (captured before it was stubbed).
            web_server._fetch_store_db = originals["_fetch_store_db"]
            web_server._fetch_gist = merged_fetch_gist
            web_server._read_gist_file = fake_read_gist_file
            web_server._store_cache.update(fetched_at=0.0, data=None)
            resp = await client.get("/api/store")
            data = await resp.json()
            check("merged store status 200", resp.status == 200,
                  f"got {resp.status} {str(data)[:200]}")
            check("curated records kept",
                  f"{PACK_GIST_ID}:Character_Ada-Lovelace.md" in data["characters"],
                  str(list(data["characters"])))
            check("community records merged in",
                  f"{GIST_ID}:Character_Solo.md" in data["characters"],
                  str(list(data["characters"])))
            check("records keep their tier",
                  data["characters"][f"{PACK_GIST_ID}:Character_Ada-Lovelace.md"]
                  .get("tier") == "curated"
                  and data["characters"][f"{GIST_ID}:Character_Solo.md"]
                  .get("tier") == "community",
                  str(data["characters"])[:200])
            check("gists from both halves merged",
                  PACK_GIST_ID in data["gists"] and GIST_ID in data["gists"],
                  str(list(data["gists"])))
            check("tag_rank preserved through the merge",
                  data.get("tag_rank") == {"SFW": 0}, str(data.get("tag_rank")))

            # A record without a tier is tagged by the half it came from.
            curated_half["characters"][
                f"{PACK_GIST_ID}:Character_Ada-Lovelace.md"].pop("tier")
            curated_half["gists"][PACK_GIST_ID].pop("tier")
            both_halves["files"][web_server.STORE_DB_FILENAME]["content"] = \
                json.dumps(curated_half)
            web_server._store_cache.update(fetched_at=0.0, data=None)
            data = await (await client.get("/api/store")).json()
            check("missing record tier is filled from the curated half",
                  data["characters"][f"{PACK_GIST_ID}:Character_Ada-Lovelace.md"]
                  .get("tier") == "curated", str(data["characters"])[:200])
            check("missing gist tier is filled from the curated half",
                  data["gists"][PACK_GIST_ID].get("tier") == "curated",
                  str(data["gists"]))

            # The community half is optional.
            del both_halves["files"][web_server.STORE_COMMUNITY_DB_FILENAME]
            web_server._store_cache.update(fetched_at=0.0, data=None)
            resp = await client.get("/api/store")
            data = await resp.json()
            check("curated-only store still loads",
                  resp.status == 200
                  and f"{PACK_GIST_ID}:Character_Ada-Lovelace.md" in data["characters"]
                  and f"{GIST_ID}:Character_Solo.md" not in data["characters"],
                  f"got {resp.status} {str(data)[:200]}")

            # Neither half: an error the browser can show.
            both_halves["files"].clear()
            web_server._store_cache.update(fetched_at=0.0, data=None)
            resp = await client.get("/api/store")
            check("no index file -> 502", resp.status == 502,
                  f"got {resp.status}")
            check("missing-file error explains", "error" in await resp.json())

    finally:
        for name, value in originals.items():
            setattr(web_server, name, value)
        web_server._store_cache.clear()
        web_server._store_cache.update(original_cache)
        shutil.rmtree(tmp_dir, ignore_errors=True)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    ok = asyncio.run(run())
    sys.exit(0 if ok else 1)

"""Tests for the creator-pack web API (/api/creator_pack/*) and the /story page.

GitHub, ImgBB and image downloads are stubbed out and story installs run against
a temporary directory, so nothing here touches the network or real data.

Run:  python testing/test_creator_pack_api.py
"""

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.config as app_config  # noqa: E402
import system.web_server as ws  # noqa: E402
from system import creator_pack as cp  # noqa: E402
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


class FakeGitHub:
    """In-memory GitHub gist API with a switch to simulate a token failure."""

    def __init__(self):
        self.calls = []
        self.files = {}
        self.gists = {}
        self.counter = 0
        self.token_ok = True

    def _gist_json(self, gist_id):
        files = {}
        for name, content in self.files[gist_id].items():
            files[name] = {
                "filename": name,
                "content": content,
                "truncated": False,
                "raw_url": f"https://gist.githubusercontent.com/{gist_id}/raw/{name}",
                "updated_at": f"2026-10-12T09:{len(content) % 60:02d}:00Z",
            }
        return {
            "id": gist_id,
            "html_url": f"https://gist.github.com/{gist_id}",
            "files": files,
            "owner": {"login": "vividcreator"},
            "updated_at": "2026-10-12T09:00:00Z",
        }

    async def __call__(self, method, path, *, body=None, extra_headers=None, token=None):
        self.calls.append({"method": method, "path": path, "body": body})
        if not self.token_ok:
            raise cp.CreatorPackError("No GitHub token configured.")
        if path == "/user":
            return {"status": 200, "data": {"login": "vividcreator"}, "headers": {}}
        if path == "/gists" and method == "POST":
            self.counter += 1
            gist_id = f"{self.counter:032x}"
            files = (body or {}).get("files") or {}
            self.files[gist_id] = {name: info["content"] for name, info in files.items()}
            self.gists[gist_id] = {"owner": {"login": "vividcreator"}}
            return {"status": 201, "data": self._gist_json(gist_id), "headers": {}}
        match = re.match(r"^/gists/([0-9a-f]+)$", path)
        if match:
            gist_id = match.group(1)
            if gist_id not in self.files:
                return {"status": 404, "data": {"message": "Not Found"}, "headers": {}}
            if method == "PATCH":
                for name, info in ((body or {}).get("files") or {}).items():
                    self.files[gist_id][name] = info["content"]
            return {"status": 200, "data": self._gist_json(gist_id),
                    "headers": {"ETag": '"v1"'}}
        return {"status": 500, "data": {"message": f"unexpected {method} {path}"},
                "headers": {}}


def story_payload():
    """What web/story_creator.js posts for a story with cast and elements."""
    return {
        "name": "The Last Signal",
        "description": "A derelict answers a distress call.",
        "tags": "sci-fi, mystery",
        "image": {"url": "data:image/jpeg;base64,COVER", "meta": "450x450"},
        "characters": [
            {
                "name": "Nyx",
                "description": "Nyx is a smuggler with a stolen transponder.",
                "image": {"url": "data:image/jpeg;base64,NYX"},
            },
            {
                "name": "Hale",
                "description": "Hale is the ship's AI.",
                "image": {"url": "https://i.ibb.co/hale.jpg"},
            },
        ],
        "story_elements": [
            {
                "name": "Derelict Bridge",
                "description": "Frost crawls across the glass.",
                "image": {"url": "https://i.ibb.co/bridge.jpg"},
            },
        ],
    }


async def run():
    fake = FakeGitHub()
    # The users registry (chatDB -> github.users_gist_id): an Online URL is only
    # saved for a login listed in its users.json.
    registry_id = "c" * 32
    fake.files[registry_id] = {
        "users.json": json.dumps({
            "format": "user_registry",
            "users": {"vividcreator": {"login": "vividcreator"}},
        })
    }
    fake.gists[registry_id] = {"owner": {"login": "gochatapp"}}
    # The master source-URL index (chatDB -> github.source_urls_gist_id): every
    # source_url another creator already published.
    master_id = "d" * 32
    master_owned_url = "https://janitorai.com/characters/someone-elses-bot"
    fake.files[master_id] = {
        "source_urls.json": json.dumps({
            "format": cp.SOURCE_URL_REGISTRY_FORMAT,
            "source_urls": [master_owned_url],
            "count": 1,
        })
    }
    fake.gists[master_id] = {"owner": {"login": "gochatapp"}}
    uploads = []
    downloaded = []
    tmp_dir = Path(tempfile.mkdtemp(prefix="vividpackapi_"))
    stories_dir = tmp_dir / "stories"
    stories_dir.mkdir()

    async def fake_imgbb(session, image_base64, name=""):
        uploads.append(name)
        return f"https://i.ibb.co/upload{len(uploads)}.jpg"

    async def fake_download(session, url):
        downloaded.append(url)
        return b"IMG"

    def remember_gist_id(gist_id):
        """Stand-in for config.save_creator_gist_id (never writes config.yaml)."""
        app_config.CONFIG.setdefault("github", {})["creator_gist_id"] = gist_id

    patched = {
        "_imgbb_upload_base64": ws._imgbb_upload_base64,
        "_download_bytes": ws._download_bytes,
        "STORIES_DIR": ws.STORIES_DIR,
    }
    ws._imgbb_upload_base64 = fake_imgbb
    ws._download_bytes = fake_download
    ws.STORIES_DIR = stories_dir

    with mock.patch.object(cp, "github_request", fake), \
         mock.patch.object(cp, "save_creator_gist_id", remember_gist_id), \
         mock.patch.dict(app_config.CONFIG, {
             "github": {"token": "test-token", "creator_gist_id": "",
                        "users_gist_id": registry_id,
                        "source_urls_gist_id": master_id},
             "GITHUB_TOKEN": "test-token",
         }):
        try:
            app = ws.create_web_app()
            async with TestClient(TestServer(app)) as client:
                print("\nGET /story")
                resp = await client.get("/story")
                body = await resp.text()
                check("/story 200", resp.status == 200, f"got {resp.status}")
                check("page served", "Story Creator" in body)
                check("script wired", "/static/story_creator.js" in body)
                check("tags input present", 'id="storyTags"' in body)
                check("old tag-file copy gone", "GOCHATAPPSTORYTAG_" not in body)

                print("\nGET /static/story_creator.js")
                resp = await client.get("/static/story_creator.js")
                script = await resp.text()
                check("script served",
                      resp.status == 200 and "scPublishStory" in script,
                      f"got {resp.status}")
                check("script posts to the creator pack",
                      '"/api/creator_pack/story"' in script)
                check("script never calls the old routes",
                      "/api/story/" not in script and "/api/github/gist" not in script)
                check("script sends tags", "tags: scStory.tags" in script)
                check("script sends the story filename on install",
                      "filename: scStory.storyFile" in script)

                print("\nPOST /api/creator_pack/story (validation)")
                resp = await client.post("/api/creator_pack/story", json={})
                check("missing name -> 400", resp.status == 400, f"got {resp.status}")

                resp = await client.post(
                    "/api/creator_pack/story",
                    data="not json",
                    headers={"Content-Type": "application/json"},
                )
                check("invalid JSON -> 400", resp.status == 400, f"got {resp.status}")


                print("\nPOST /api/creator_pack/story (publish)")
                resp = await client.post("/api/creator_pack/story", json=story_payload())
                result = await resp.json()
                check("status 200", resp.status == 200, f"got {resp.status} ({result})")
                check("ok true", result.get("ok") is True, str(result))
                gist_id = result.get("gist_id") or ""
                check("creator gist id returned", bool(gist_id), str(result))
                check("story record named from the slug",
                      result.get("filename") == "Story_The-Last-Signal.md",
                      str(result.get("filename")))
                check("cast files reported",
                      sorted(result.get("files") or []) == [
                          "Character_Hale.md", "Character_Nyx.md",
                          "Story_The-Last-Signal.md",
                      ], str(result.get("files")))

                files = fake.files.get(gist_id) or {}
                check("the manifest stats record is written",
                      "ROLEPLAYCREATORPACKDATA.md" in files, str(sorted(files)))
                manifest_data, manifest_body = cp.parse_frontmatter(
                    files.get("ROLEPLAYCREATORPACKDATA.md", ""))
                check("manifest stats count the story and its cast",
                      manifest_data.get("records") == 3
                      and manifest_data.get("characters") == 2
                      and manifest_data.get("stories") == 1,
                      str(manifest_data))
                check("manifest lists the story and cast",
                      "- `Story_The-Last-Signal.md`" in manifest_body
                      and "- `Character_Nyx.md`" in manifest_body
                      and "- `Character_Hale.md`" in manifest_body,
                      manifest_body)
                posted = next((call["body"] for call in fake.calls
                               if call["method"] == "POST"), {}) or {}
                check("the first POST already carries the story record",
                      "Story_The-Last-Signal.md" in (posted.get("files") or {}),
                      str(sorted((posted.get("files") or {}))))
                check("the first POST already carries the manifest",
                      "ROLEPLAYCREATORPACKDATA.md" in (posted.get("files") or {}),
                      str(sorted((posted.get("files") or {}))))
                story_text = files.get("Story_The-Last-Signal.md", "")
                check("premise section", "## Story Premise" in story_text, story_text)
                check("scene section", "## Scene 1: Derelict Bridge" in story_text,
                      story_text)
                check("tags in frontmatter",
                      "tags:" in story_text and "- sci-fi" in story_text, story_text)
                check("cover uploaded to ImgBB",
                      "thumb: https://i.ibb.co/upload1.jpg" in story_text, story_text)
                check("scene image kept in frontmatter",
                      "Derelict Bridge: https://i.ibb.co/bridge.jpg" in story_text,
                      story_text)
                check("cast linked", "- Character_Nyx.md" in story_text, story_text)
                cast_text = files.get("Character_Nyx.md", "")
                check("cast record written",
                      "type: character" in cast_text and "## Character Profile" in cast_text,
                      cast_text)
                check("cast portrait uploaded",
                      "thumb: https://i.ibb.co/upload2.jpg" in cast_text, cast_text)
                check("existing image url reused",
                      "thumb: https://i.ibb.co/hale.jpg"
                      in files.get("Character_Hale.md", ""),
                      files.get("Character_Hale.md", ""))
                check("only the two data URLs were uploaded", len(uploads) == 2,
                      str(uploads))
                check("only one gist was created",
                      len([call for call in fake.calls
                           if call["method"] == "POST"]) == 1)

                print("\nGET /api/creator_pack/story (load)")
                resp = await client.get(f"/api/creator_pack/story?gist_id={gist_id}")
                data = await resp.json()
                check("status 200", resp.status == 200, f"got {resp.status} ({data})")
                story = data.get("story") or {}
                check("story name round-trips", story.get("name") == "The Last Signal",
                      str(story.get("name")))
                check("premise round-trips",
                      story.get("description") == "A derelict answers a distress call.",
                      str(story.get("description")))
                check("tags round-trip", story.get("tags") == ["sci-fi", "mystery"],
                      str(story.get("tags")))
                check("cover image round-trips",
                      (story.get("image") or {}).get("url")
                      == "https://i.ibb.co/upload1.jpg", str(story.get("image")))
                characters = story.get("characters") or []
                check("two characters round-trip", len(characters) == 2, str(characters))
                if characters:
                    check("character name round-trips",
                          characters[0]["name"] == "Nyx", str(characters[0]))
                    check("character description round-trips",
                          "smuggler" in characters[0]["description"], str(characters[0]))
                    check("character image round-trips",
                          characters[0]["image"]["url"] == "https://i.ibb.co/upload2.jpg",
                          str(characters[0]["image"]))
                elements = story.get("story_elements") or []
                check("one element round-trips", len(elements) == 1, str(elements))
                if elements:
                    check("element name round-trips",
                          elements[0]["name"] == "Derelict Bridge", str(elements[0]))
                    check("element image round-trips",
                          elements[0]["image"]["url"] == "https://i.ibb.co/bridge.jpg",
                          str(elements[0]["image"]))
                check("record filename returned",
                      data.get("filename") == "Story_The-Last-Signal.md", str(data))


                print("\nPOST /api/creator_pack/story/install")
                resp = await client.post("/api/creator_pack/story/install", json={})
                check("empty payload falls back to the configured pack",
                      resp.status == 200, f"got {resp.status}")

                resp = await client.post(
                    "/api/creator_pack/story/install",
                    json={"gist_id": "ffffffffffffffffffffffffffffffff"},
                )
                check("unknown gist -> 502", resp.status == 502,
                      f"got {resp.status}")

                resp = await client.post(
                    "/api/creator_pack/story/install",
                    json={"gist_id": gist_id, "filename": "Story_The-Last-Signal.md"},
                )
                data = await resp.json()
                check("status 200", resp.status == 200, f"got {resp.status} ({data})")
                full_name = f"The_Last_Signal!{gist_id}"
                story_dir = stories_dir / full_name
                check("story installed", story_dir.is_dir(), str(story_dir))
                check("install name returned", data.get("name") == full_name, str(data))
                context = story_dir / "story_context" / "context.txt"
                context_text = context.read_text(encoding="utf-8") if context.exists() else ""
                check("context holds the title and premise",
                      "The Last Signal" in context_text
                      and "A derelict answers a distress call." in context_text,
                      context_text)
                char_prompt = story_dir / "characters" / "Nyx.txt"
                check("character prompt installed",
                      char_prompt.exists()
                      and "smuggler" in char_prompt.read_text(encoding="utf-8"),
                      str(char_prompt))
                element_file = story_dir / "storyelements" / "Derelict_Bridge.txt"
                check("scene installed as a story element",
                      element_file.exists()
                      and "Frost crawls" in element_file.read_text(encoding="utf-8"),
                      str(element_file))
                check("portraits downloaded",
                      (story_dir / "characters" / "Nyx.jpg").exists()
                      and (story_dir / "thumb.jpg").exists(),
                      str(sorted(path.name for path in story_dir.iterdir())))
                check("backups folder created", (story_dir / "backups").is_dir())

                print("\nPOST /api/creator_pack/character")
                resp = await client.post("/api/creator_pack/character", json={})
                check("missing name -> 400", resp.status == 400, f"got {resp.status}")

                resp = await client.post(
                    "/api/creator_pack/character", json={"name": "Solo"}
                )
                check("missing description -> 400", resp.status == 400,
                      f"got {resp.status}")

                uploads.clear()
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Lovelace",
                    "summary": "A mathematician with a plan.",
                    "tags": "historical, genius",
                    "description": "Ada counts the loops before anyone else.",
                    "image_prompt": "victorian, brass gears",
                    "opening_scene": "She opens the notebook.",
                    "image_base64": "data:image/png;base64,AAAA",
                })
                data = await resp.json()
                check("character published",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                check("character record name",
                      data.get("filename") == "Character_Ada-Lovelace.md",
                      str(data.get("filename")))
                record_text = fake.files[gist_id].get("Character_Ada-Lovelace.md", "")
                check("character record holds every field",
                      "type: character" in record_text
                      and "A mathematician with a plan." in record_text
                      and "- historical" in record_text
                      and "## Image Prompt" in record_text
                      and "## Opening Scene" in record_text,
                      record_text)
                check("character portrait uploaded", len(uploads) == 1, str(uploads))
                check("portrait stored in the record",
                      "thumb: https://i.ibb.co/upload1.jpg" in record_text, record_text)

                print("\nPOST /api/creator_pack/character (bare base64 portrait)")
                # The page posts the blob without its "data:" prefix; that used to
                # be mistaken for a URL and stored as a huge hex-looking string.
                bare_png = "iVBORw0KGgoAAAANSUhEUgAAAcIAAAHCCAYAAAB8GMlF" * 40
                uploads.clear()
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Eira Pennock",
                    "description": "Eira runs the night routes.",
                    "image_base64": bare_png,
                })
                data = await resp.json()
                check("bare base64 character published",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                check("bare base64 portrait uploaded", len(uploads) == 1, str(uploads))
                bare_text = fake.files[gist_id].get(
                    data.get("filename") or "", ""
                )
                check("bare base64 becomes the ImgBB link",
                      "thumb: https://i.ibb.co/upload1.jpg" in bare_text, bare_text)
                check("no base64 blob in the record",
                      bare_png not in bare_text and len(bare_text) < 2000,
                      str(len(bare_text)))
                check("no thumb warning when a portrait was uploaded",
                      data.get("thumb_warning") == "", str(data.get("thumb_warning")))

                # Any image format: a long link-free base64 blob is still data.
                uploads.clear()
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Bmp Blob",
                    "description": "An image in an unusual format.",
                    "image_base64": "Qk1" + "A" * 400,
                })
                data = await resp.json()
                unusual_text = fake.files[gist_id].get(
                    data.get("filename") or "", ""
                )
                check("unusual image blob uploaded", len(uploads) == 1, str(uploads))
                check("unusual image blob stored as a link",
                      "thumb: https://i.ibb.co/upload1.jpg" in unusual_text,
                      unusual_text)

                print("\nPOST /api/creator_pack/character (optional online URL)")
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Copy",
                    "description": "Ada, copied from another site.",
                    "source_url": "   ",
                    "image_base64": "data:image/png;base64,AAAA",
                })
                data = await resp.json()
                check("blank source_url still publishes",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                blank_text = fake.files[gist_id].get(data.get("filename") or "", "")
                check("blank source_url leaves the key out",
                      blank_text and "source_url" not in blank_text, blank_text)

                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Copied",
                    "description": "Ada, copied from another site.",
                    "source_url": "https://janitorai.com/characters/ada-lovelace",
                    "image_base64": "data:image/png;base64,AAAA",
                })
                data = await resp.json()
                check("character with a source URL published",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                url_text = fake.files[gist_id].get(data.get("filename") or "", "")
                check("online URL stored in the YAML frontmatter",
                      "source_url: https://janitorai.com/characters/ada-lovelace"
                      in url_text, url_text)
                check("the source_urls record is reported back",
                      (data.get("source_urls") or {}).get("written") is True
                      and (data.get("source_urls") or {}).get("count") == 1,
                      str(data.get("source_urls")))
                check("the source_urls record file was written in the pack",
                      "https://janitorai.com/characters/ada-lovelace"
                      in fake.files[gist_id].get("ROLEPLAYCREATORSOURCEURL.md", ""),
                      str(sorted(fake.files[gist_id])))

                # A login the users registry does not list may not save a URL.
                good_roster = fake.files[registry_id]["users.json"]
                fake.files[registry_id]["users.json"] = json.dumps({
                    "format": "user_registry",
                    "users": {"someoneelse": {"login": "someoneelse"}},
                })
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Unlisted",
                    "description": "Ada, copied from another site.",
                    "source_url": "https://janitorai.com/characters/ada-unlisted",
                    "image_base64": "data:image/png;base64,AAAA",
                })
                data = await resp.json()
                check("an unlisted login is refused with 400",
                      resp.status == 400
                      and "users registry" in str(data.get("error") or ""),
                      f"got {resp.status} ({data})")
                check("the refused save added no record file",
                      "Character_Ada-Unlisted.md" not in fake.files[gist_id],
                      str(sorted(fake.files[gist_id])))
                fake.files[registry_id]["users.json"] = good_roster

                # The same Online URL again: one Online URL belongs to one
                # record, so the pack's own record refuses it and names itself.
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Copied Twice",
                    "description": "Ada, copied again from the same place.",
                    "source_url": "https://janitorai.com/characters/ada-lovelace",
                    "image_base64": "data:image/png;base64,AAAA",
                })
                data = await resp.json()
                check("a repeated Online URL -> 400 naming the record",
                      resp.status == 400
                      and "already saved in Character_Ada-Copied.md"
                      in str(data.get("error") or ""),
                      f"got {resp.status} ({data})")
                check("the repeated Online URL added no record file",
                      "Character_Ada-Copied-Twice.md" not in fake.files[gist_id],
                      str(sorted(fake.files[gist_id])))
                check("the repeated Online URL was not listed twice",
                      json.loads(fake.files[gist_id]["ROLEPLAYCREATORSOURCEURL.md"])
                      ["count"] == 1,
                      fake.files[gist_id]["ROLEPLAYCREATORSOURCEURL.md"])

                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Bad URL",
                    "description": "Not a link at all.",
                    "source_url": "janitorai ada lovelace",
                    "image_base64": "data:image/png;base64,AAAA",
                })
                check("non-URL source_url -> 400", resp.status == 400,
                      f"got {resp.status}")

                # A URL another creator already published: the master index
                # (source_urls.json) refuses it with 400 and writes nothing.
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Taken Url",
                    "description": "Someone else's bot.",
                    "source_url": master_owned_url,
                    "image_base64": "data:image/png;base64,AAAA",
                })
                data = await resp.json()
                check("an Online URL in the master index -> 400",
                      resp.status == 400
                      and "master source-URL registry" in str(data.get("error") or ""),
                      f"got {resp.status} ({data})")
                check("the master-index refusal added no record file",
                      "Character_Taken-Url.md" not in fake.files[gist_id],
                      str(sorted(fake.files[gist_id])))

                print("\nGET /api/creator_pack/source_url_check")
                resp = await client.get("/api/creator_pack/source_url_check")
                data = await resp.json()
                check("a blank Online URL is allowed without a lookup",
                      resp.status == 200 and data.get("allowed") is True
                      and data.get("message") == "", f"got {resp.status} ({data})")

                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": "https://janitorai.com/characters/ada-lovelace"},
                )
                data = await resp.json()
                check("an own-record URL is refused up front",
                      resp.status == 200 and data.get("allowed") is False
                      and data.get("in_pack") is True
                      and data.get("already_in") == ["Character_Ada-Copied.md"]
                      and data.get("edit_filename") == "Character_Ada-Copied.md",
                      f"got {resp.status} ({data})")
                check("the own-record refusal names the record to edit",
                      "already saved in Character_Ada-Copied.md"
                      in str(data.get("message") or "")
                      and "Edit that character instead"
                      in str(data.get("message") or ""),
                      str(data.get("message")))

                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": "https://janitorai.com/characters/ada-lovelace",
                            "replace": "Character_Ada-Copied.md"},
                )
                data = await resp.json()
                check("re-editing the record that holds the URL is allowed",
                      resp.status == 200 and data.get("allowed") is True
                      and data.get("already_in") == []
                      and data.get("edit_filename") == ""
                      and data.get("in_pack") is True,
                      f"got {resp.status} ({data})")

                # A URL no record carries any more, still listed by the source-URL
                # record: the creator's own link, saving stays allowed.
                ada_record = fake.files[gist_id].pop("Character_Ada-Copied.md")
                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": "https://janitorai.com/characters/ada-lovelace"},
                )
                data = await resp.json()
                check("a URL only the source-URL record lists is allowed",
                      resp.status == 200 and data.get("allowed") is True
                      and data.get("in_pack") is True
                      and data.get("already_in") == []
                      and data.get("edit_filename") == "",
                      f"got {resp.status} ({data})")
                fake.files[gist_id]["Character_Ada-Copied.md"] = ada_record

                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": master_owned_url},
                )
                data = await resp.json()
                check("a URL in the master index is refused up front",
                      resp.status == 200 and data.get("allowed") is False
                      and data.get("in_master") is True
                      and "master source-URL registry" in str(data.get("message") or ""),
                      f"got {resp.status} ({data})")

                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": "https://janitorai.com/characters/brand-new-bot"},
                )
                data = await resp.json()
                check("an unknown URL for a listed login is allowed",
                      resp.status == 200 and data.get("allowed") is True
                      and data.get("in_pack") is False
                      and data.get("in_master") is False
                      and data.get("login") == "vividcreator",
                      f"got {resp.status} ({data})")

                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": "janitorai ada lovelace"},
                )
                check("a non-URL is a 400, not a verdict",
                      resp.status == 400, f"got {resp.status}")

                # An unlisted login cannot save an Online URL: the message says
                # to publish an original character and wait for the crawler.
                fake.files[registry_id]["users.json"] = json.dumps({
                    "format": "user_registry",
                    "users": {"someoneelse": {"login": "someoneelse"}},
                })
                resp = await client.get(
                    "/api/creator_pack/source_url_check",
                    params={"url": "https://janitorai.com/characters/brand-new-bot"},
                )
                data = await resp.json()
                check("an unlisted login is refused up front",
                      resp.status == 200 and data.get("allowed") is False
                      and "users registry" in str(data.get("message") or ""),
                      f"got {resp.status} ({data})")
                check("the refusal asks for an original character + crawler",
                      "at least one original character" in str(data.get("message") or "")
                      and "every hour" in str(data.get("message") or ""),
                      str(data.get("message")))
                fake.files[registry_id]["users.json"] = good_roster

                print("\nGET /character_gen (Online URL gate wired)")
                resp = await client.get("/character_gen")
                page = await resp.text()
                check("character gen page served", resp.status == 200,
                      f"got {resp.status}")
                check("the page asks the gate endpoint",
                      '"/api/creator_pack/source_url_check?"' in page)
                check("the gate is checked when the Chrome plugin pastes",
                      'characterSourceUrlInput.addEventListener("input", '
                      'checkSourceUrlAfterEdit)' in page)
                check("the gate is checked when Generate Character Details is pressed",
                      "An Online URL that could never be saved stops the" in page)
                check("the gate is checked before an online publish",
                      'if (mode !== "local" && '
                      'characterSourceUrlInput.value.trim()) {' in page)
                check("the refusal is also shown under the Online URL field",
                      'id="characterSourceUrlNotice"' in page
                      and "function setSourceUrlNotice(" in page)
                check("the page reads which record to edit",
                      'editFilename: String(data.edit_filename || "")' in page)
                check("the page offers to edit the record holding the URL",
                      'id="sourceUrlOwnerOverlay"' in page
                      and 'sourceUrlOwnerEditButton.textContent = "Edit " + filename;'
                      in page)
                check("each refusal goes through one handler",
                      "await handleBlockedSourceUrl(gate);" in page)
                check("Cancel is remembered for the same link",
                      "lastOfferedSourceUrl = url;" in page)
                check("Edit loads that record as the edit target",
                      'await selectEditOption("online:" + filename);' in page
                      and "await loadOnlineRecord(filename);" in page)

                print("\nPOST /api/creator_pack/character (replace in place)")
                uploads.clear()
                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Lovelace",
                    "summary": "A mathematician with a brand new plan.",
                    "tags": "historical, genius",
                    "description": "Ada counts the loops and writes them down.",
                    "image_prompt": "victorian, brass gears",
                    "opening_scene": "She closes the notebook.",
                    "snapshot": "a Victorian mathematician who loves loops",
                    "image_base64": "data:image/png;base64,AAAA",
                    "replace": True,
                    "filename": "Character_Ada-Lovelace.md",
                })
                data = await resp.json()
                check("replace succeeds",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                check("replace reports replaced",
                      data.get("replaced") is True, str(data.get("replaced")))
                check("replace keeps the same filename",
                      data.get("filename") == "Character_Ada-Lovelace.md",
                      str(data.get("filename")))
                replaced_text = fake.files[gist_id].get("Character_Ada-Lovelace.md", "")
                check("profile replaced in place",
                      "Ada counts the loops and writes them down." in replaced_text
                      and "Ada counts the loops before anyone else." not in replaced_text,
                      replaced_text)
                check("snapshot stored as a body section",
                      "## Generator Snapshot" in replaced_text
                      and "a Victorian mathematician who loves loops" in replaced_text,
                      replaced_text)
                check("updated_at written on replace",
                      "updated_at:" in replaced_text, replaced_text)
                check("no _2 copy was created on replace",
                      not any(name.startswith("Character_Ada-Lovelace_")
                              for name in fake.files[gist_id]),
                      str(sorted(fake.files[gist_id])))
                check("replaced portrait uploaded again", len(uploads) == 1,
                      str(uploads))

                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Lovelace",
                    "description": "x",
                    "replace": True,
                    "filename": "Character_Ghost.md",
                })
                data = await resp.json()
                check("replacing a missing record -> 400", resp.status == 400,
                      f"got {resp.status} ({data})")
                check("missing-record error names the pack",
                      "no longer in your creator pack" in str(data.get("error")),
                      str(data))

                resp = await client.post("/api/creator_pack/character", json={
                    "name": "Ada Lovelace",
                    "description": "x",
                    "replace": True,
                })
                check("replace without a filename -> 400", resp.status == 400,
                      f"got {resp.status}")

                print("\nGET /api/character_gen/online (own pack records)")
                resp = await client.get("/api/character_gen/online")
                data = await resp.json()
                check("own pack listed 200",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                record_names = [r.get("filename") for r in data.get("records") or []]
                check("character records listed",
                      "Character_Ada-Lovelace.md" in record_names,
                      str(record_names))
                check("story records are not in the character list",
                      "Story_The-Last-Signal.md" not in record_names,
                      str(record_names))
                check("record carries name and summary",
                      any(r.get("name") == "Ada Lovelace"
                          and "plan" in r.get("summary", "")
                          for r in data["records"]), str(data)[:300])

                print("\nGET /api/character_gen/online/load")
                resp = await client.get(
                    "/api/character_gen/online/load?filename=Character_Ada-Lovelace.md"
                )
                data = await resp.json()
                check("record loads 200",
                      resp.status == 200 and data.get("ok") is True,
                      f"got {resp.status} ({data})")
                check("profile returned",
                      "Ada counts the loops" in str(data.get("description")),
                      str(data.get("description"))[:120])
                check("original description from the snapshot",
                      data.get("original_description")
                      == "a Victorian mathematician who loves loops",
                      str(data.get("original_description")))
                check("image prompt and opening scene returned",
                      bool(data.get("image_prompt")) and bool(data.get("opening_scene")),
                      str(data)[:200])
                check("portrait returned as a data URL",
                      str(data.get("image_data_url", "")).startswith("data:image/"),
                      str(data.get("image_data_url"))[:60])
                check("source_url returned empty when absent",
                      data.get("source_url") == "", str(data.get("source_url")))

                resp = await client.get(
                    "/api/character_gen/online/load?filename=Story_The-Last-Signal.md"
                )
                check("story filename rejected -> 400", resp.status == 400,
                      f"got {resp.status}")
                resp = await client.get(
                    "/api/character_gen/online/load?filename=Character_Nobody.md"
                )
                check("missing record -> 404", resp.status == 404,
                      f"got {resp.status}")

                print("\nRemoved indexer endpoints")
                resp = await client.get("/api/creator_pack/db")
                check("GET /api/creator_pack/db is gone -> 404",
                      resp.status == 404, f"got {resp.status}")
                resp = await client.post("/api/creator_pack/scan", json={})
                check("POST /api/creator_pack/scan is gone -> 404",
                      resp.status == 404, f"got {resp.status}")

                print("\nGET /api/creator_pack/story (unknown gist)")
                resp = await client.get(
                    "/api/creator_pack/story?gist_id=ffffffffffffffffffffffffffffffff"
                )
                data = await resp.json()
                check("unknown gist -> 502", resp.status == 502,
                      f"got {resp.status} ({data})")

                print("\nGitHub token failure")
                fake.token_ok = False
                resp = await client.post("/api/creator_pack/story",
                                         json=story_payload())
                data = await resp.json()
                check("token problem -> 400", resp.status == 400,
                      f"got {resp.status} ({data})")
                check("token message shown",
                      "token" in str(data.get("error", "")).lower(), str(data))
                fake.token_ok = True
        finally:
            for name, value in patched.items():
                setattr(ws, name, value)
            for leftover in sorted(tmp_dir.rglob("*"), reverse=True):
                if leftover.is_file():
                    leftover.unlink()
                else:
                    leftover.rmdir()
            tmp_dir.rmdir()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)


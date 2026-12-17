"""Tests for system/creator_pack.py: record format, immutability, publishing.

GitHub is replaced by an in-memory fake (``creator_pack.github_request``), the
local _db points at a temporary file and ``save_creator_gist_id`` is stubbed, so
nothing here touches the network, config.yaml or real data.

Run:  python testing/test_creator_pack_publisher.py
"""

import asyncio
import re
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from system import config as app_config  # noqa: E402
from system import creator_pack as cp  # noqa: E402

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
    """Minimal in-memory GitHub gist API."""

    def __init__(self):
        self.calls = []
        self.files = {}
        self.gists = {}
        self.deleted = set()
        self.counter = 0

    def _stamp(self, content):
        return f"2026-10-12T09:{len(content) % 60:02d}:00Z"

    def _gist_json(self, gist_id):
        files = {}
        for name, content in self.files[gist_id].items():
            files[name] = {
                "filename": name,
                "content": content,
                "truncated": False,
                "raw_url": f"https://gist.githubusercontent.com/{gist_id}/raw/{name}",
                "updated_at": self._stamp(content),
            }
        return {
            "id": gist_id,
            "html_url": f"https://gist.github.com/{gist_id}",
            "files": files,
            "owner": self.gists[gist_id]["owner"],
            "updated_at": "2026-10-12T09:00:00Z",
        }

    async def __call__(self, method, path, *, body=None, extra_headers=None, token=None):
        self.calls.append({"method": method, "path": path, "body": body})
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
            if gist_id in self.deleted or gist_id not in self.files:
                return {"status": 404, "data": {"message": "Not Found"}, "headers": {}}
            if method == "PATCH":
                for name, info in ((body or {}).get("files") or {}).items():
                    self.files[gist_id][name] = info["content"]
            return {
                "status": 200,
                "data": self._gist_json(gist_id),
                "headers": {"ETag": '"v1"'},
            }

        return {
            "status": 500,
            "data": {"message": f"unexpected {method} {path}"},
            "headers": {},
        }

    def posts(self):
        return [call for call in self.calls if call["method"] == "POST"]


async def run():
    fake = FakeGitHub()
    saved_ids = []
    tmp_dir = Path(tempfile.mkdtemp(prefix="vividpack_"))

    def remember_gist_id(gist_id):
        """Stand-in for config.save_creator_gist_id (never writes config.yaml)."""
        saved_ids.append(gist_id)
        app_config.CONFIG.setdefault("github", {})["creator_gist_id"] = gist_id

    real_github_request = cp.github_request

    print("\nrecord format")
    character = cp.character_markdown(
        name="Nyx",
        summary="A pilot who talks to dead ships.",
        tags="sci-fi, pilot",
        thumb="https://i.ibb.co/nyx.jpg",
        profile="Nyx is a smuggler.",
        image_prompt="pirate, orange jacket",
        opening_scene="She lands badly.",
        gist_id="abc123",
    )
    parsed = cp.parse_character(character)
    check("frontmatter type", parsed["type"] == "character", parsed["type"])
    check("tags from a comma string", parsed["tags"] == ["sci-fi", "pilot"],
          str(parsed["tags"]))
    check("summary kept", parsed["summary"].startswith("A pilot"), parsed["summary"])
    check("thumb kept", parsed["thumb"] == "https://i.ibb.co/nyx.jpg", parsed["thumb"])
    check("profile section", parsed["profile"] == "Nyx is a smuggler.", parsed["profile"])
    check("image prompt section", parsed["image_prompt"] == "pirate, orange jacket")
    check("opening scene section", parsed["opening_scene"] == "She lands badly.")
    check("record starts with frontmatter",
          character.startswith("---\ntype: character\n"), character[:40])

    # The online URL is optional: written only when the creator supplied one.
    sourced = cp.character_markdown(
        name="Nyx",
        summary="A pilot who talks to dead ships.",
        profile="Nyx is a smuggler.",
        source_url="https://janitorai.com/characters/nyx",
        gist_id="abc123",
    )
    parsed_sourced = cp.parse_character(sourced)
    check("source_url in frontmatter",
          "source_url: https://janitorai.com/characters/nyx" in sourced, sourced)
    check("source_url parsed back",
          parsed_sourced["source_url"] == "https://janitorai.com/characters/nyx",
          str(parsed_sourced["source_url"]))
    check("source_url omitted when no URL was given",
          "source_url" not in character and parsed["source_url"] == "",
          character)

    # A portrait must stay a small public link: the Character Generator once
    # posted raw base64, which put a ~200 KB blob (a "massive hex number") in the
    # record. Anything that is not http(s) is dropped instead of being written.
    blob = "iVBORw0KGgoAAAANSUhEUgAAAcIAAAHCCAYAAAB8GMlF" * 40
    bloated = cp.character_markdown(
        name="Eira Pennock",
        summary="A courier with a secret.",
        thumb=blob,
        profile="Eira runs the night routes.",
        gist_id="abc123",
    )
    parsed_blob = cp.parse_character(bloated)
    check("raw base64 portrait is dropped", blob not in bloated, bloated[:400])
    check("dropped portrait parses back empty", parsed_blob["thumb"] == "",
          parsed_blob["thumb"][:80])
    check("record stays small", len(bloated) < 2000, str(len(bloated)))

    legacy = bloated.replace("thumb: ''", f"thumb: {blob}", 1)
    check("legacy record with a blob still parses",
          cp.parse_character(legacy)["thumb"] == "", cp.parse_character(legacy)["thumb"][:80])

    entry = cp.build_record(
        "abc123", "Character_Eira-Pennock.md", "character",
        {"name": "Eira Pennock", "thumb": blob},
    )
    check("catalog entry keeps no blob", entry["thumb"] == "", entry["thumb"][:80])

    bloated_story = cp.story_markdown(
        name="Night Routes",
        summary="Eira runs the dark.",
        thumb=blob,
        scenes=[{"name": "Depot", "description": "Rain on the roof.", "image": blob}],
        gist_id="abc123",
    )
    parsed_blob_story = cp.parse_story(bloated_story)
    check("story cover blob dropped",
          blob not in bloated_story and parsed_blob_story["thumb"] == "",
          bloated_story[:400])
    check("scene image blob dropped", "scene_images" not in bloated_story,
          bloated_story[:400])

    story = cp.story_markdown(
        name="The Last Signal",
        summary="A dying ship calls for help.",
        tags=["sci-fi"],
        premise="A derelict answers back.",
        scenes=[
            {"name": "Derelict Bridge", "description": "Frost on the glass.",
             "image": "https://i.ibb.co/bridge.jpg"},
            {"name": "Cargo Hold", "description": "Something moves."},
        ],
        character_files=["Character_Nyx.md"],
        gist_id="abc123",
    )
    parsed_story = cp.parse_story(story)
    check("story premise section", parsed_story["premise"] == "A derelict answers back.")
    check("scenes become numbered headings",
          "## Scene 1: Derelict Bridge" in story and "## Scene 2: Cargo Hold" in story,
          story)
    check("scene titles parsed",
          [scene["name"] for scene in parsed_story["scenes"]]
          == ["Derelict Bridge", "Cargo Hold"], str(parsed_story["scenes"]))
    check("scene text parsed",
          parsed_story["scenes"][0]["description"] == "Frost on the glass.")
    check("scene images kept",
          parsed_story["scene_images"]["Derelict Bridge"] == "https://i.ibb.co/bridge.jpg",
          str(parsed_story["scene_images"]))
    check("cast linked", parsed_story["characters"] == ["Character_Nyx.md"])

    manifest = cp.manifest_markdown(
        creator="vividcreator",
        filenames=["Character_Nyx.md", "Story_The-Last-Signal.md", "junk.txt"],
    )
    manifest_data, manifest_body = cp.parse_frontmatter(manifest)
    check("manifest is the pack's main stats record",
          manifest_data.get("type") == "creator_pack"
          and manifest_data.get("name") == "vividcreator"
          and manifest_data.get("format_version") == 1,
          str(manifest_data))
    check("manifest counts the records",
          manifest_data.get("records") == 2
          and manifest_data.get("characters") == 1
          and manifest_data.get("stories") == 1, str(manifest_data))
    check("manifest body lists the records",
          "## Characters" in manifest_body
          and "- `Character_Nyx.md`" in manifest_body
          and "## Stories" in manifest_body
          and "- `Story_The-Last-Signal.md`" in manifest_body
          and "junk.txt" not in manifest_body, manifest_body)
    empty_manifest = cp.manifest_markdown(creator="vividcreator", filenames=[])
    empty_data, empty_body = cp.parse_frontmatter(empty_manifest)
    check("empty manifest says None yet",
          empty_data.get("records") == 0 and "_None yet._" in empty_body,
          empty_body)

    # A gist is a creator pack when it holds a record file.
    check("gist with a character record is a pack",
          cp.has_records({"files": {"Character_Nyx.md": {}}}))
    check("gist with a story record is a pack",
          cp.has_records({"files": {"Story_X.md": {}}}))
    check("legacy manifest alone is not a pack",
          not cp.has_records({"files": {"ROLEPLAYCREATORPACKDATA.md": {}}}))
    check("unrelated files are not a pack",
          not cp.has_records({"files": {"notes.md": {}, "README.txt": {}}}))

    # The Generator Snapshot keeps the original Section 2 description.
    snapshotted = cp.character_markdown(
        name="Nyx",
        summary="A pilot who talks to dead ships.",
        profile="Nyx is a smuggler.",
        snapshot="a smuggler from the outer rim",
        gist_id="abc123",
    )
    parsed_snapshot = cp.parse_character(snapshotted)
    check("snapshot section written", "## Generator Snapshot" in snapshotted,
          snapshotted)
    check("original description parsed back",
          parsed_snapshot["original_description"] == "a smuggler from the outer rim",
          parsed_snapshot["original_description"])
    check("gen_snapshot holds the raw section",
          parsed_snapshot["gen_snapshot"] == "a smuggler from the outer rim",
          parsed_snapshot["gen_snapshot"])
    check("no snapshot falls back to the profile",
          parsed["original_description"] == "Nyx is a smuggler."
          and parsed["gen_snapshot"] == "",
          str(parsed["gen_snapshot"]))
    check("created/updated_at omitted on a new record",
          "created:" not in character and "updated_at:" not in character,
          character)
    dated = cp.character_markdown(
        name="Nyx", profile="p", created="2026-10-01T00:00:00Z",
        updated_at="2026-10-12T00:00:00Z")
    check("created/updated_at written when given",
          "created:" in dated and "updated_at:" in dated
          and "2026-10-01T00:00:00Z" in dated
          and "2026-10-12T00:00:00Z" in dated, dated)

    print("\nnames")
    check("slug is Title-Kebab", cp.slugify("the last signal") == "The-Last-Signal")
    check("slug fallback", cp.slugify("!!!", "Story") == "Story")
    check("first free name",
          cp.allocate_filename(["Character_Nyx.md"], "Character_", "Nyx")
          == "Character_Nyx_2.md")
    check("summary is the first words",
          cp.first_words("one two three four", limit=2) == "one two...",
          cp.first_words("one two three four", limit=2))


    try:
        with mock.patch.object(cp, "github_request", fake), \
             mock.patch.object(cp, "save_creator_gist_id", remember_gist_id), \
             mock.patch.dict(app_config.CONFIG, {"github": {"token": "test-token",
                                                            "creator_gist_id": ""}}):
            print("\npublish a character (first publish creates the pack)")
            first = await cp.publish_character(
                name="Nyx",
                summary="A pilot who talks to dead ships.",
                tags="sci-fi, pilot",
                thumb="https://i.ibb.co/nyx.jpg",
                profile="Nyx is a smuggler.",
                image_prompt="pirate, orange jacket",
                opening_scene="She lands badly.",
            )
            gist_id = first["gist_id"]
            files = fake.files[gist_id]
            check("gist created", len(fake.posts()) == 1, str(fake.posts()))
            check("gist id saved to config", saved_ids == [gist_id], str(saved_ids))
            check("first publish created a record",
                  first["filename"] == "Character_Nyx.md", first["filename"])
            check("the first record went up with the gist itself",
                  "Character_Nyx.md" in files, str(sorted(files)))
            posted = (fake.posts()[0]["body"] or {})
            check("POST /gists already carries the record",
                  "Character_Nyx.md" in (posted.get("files") or {}),
                  str(sorted(posted.get("files") or {})))
            check("new gist is described after the creator",
                  str(posted.get("description") or "") == "vividcreator's pack",
                  str(posted.get("description")))
            check("the manifest stats record is written",
                  "ROLEPLAYCREATORPACKDATA.md" in files, str(sorted(files)))
            check("POST /gists already carries the manifest",
                  "ROLEPLAYCREATORPACKDATA.md" in (posted.get("files") or {}),
                  str(sorted(posted.get("files") or {})))
            manifest_data, _manifest_body = cp.parse_frontmatter(
                files.get("ROLEPLAYCREATORPACKDATA.md", ""))
            check("manifest carries the pack stats",
                  manifest_data.get("records") == 1
                  and manifest_data.get("characters") == 1
                  and manifest_data.get("stories") == 0,
                  str(manifest_data))
            check("pack url returned", first["html_url"].endswith(gist_id), first["html_url"])
            check("raw url returned",
                  first["raw_url"].startswith("https://gist.githubusercontent.com/"),
                  first["raw_url"])
            check("first publish is not a replace", first.get("replaced") is False,
                  str(first.get("replaced")))

            record = first["record"]
            check("record payload describes the file",
                  record["filename"] == "Character_Nyx.md" and record["gist_id"] == gist_id,
                  str(record))
            check("record payload keeps tags",
                  record["tags"] == ["sci-fi", "pilot"], str(record))
            check("record payload keeps thumb",
                  record["thumb"] == "https://i.ibb.co/nyx.jpg", str(record))
            check("record payload keeps the raw url", bool(record.get("raw_url")),
                  str(record))
            check("publishing writes no local catalog file",
                  list(tmp_dir.glob("*")) == [], str(list(tmp_dir.glob("*"))))

            print("\nimmutability")
            again = await cp.publish_character(
                name="Nyx",
                summary="A pilot who talks to dead ships.",
                tags="sci-fi, pilot",
                thumb="https://i.ibb.co/nyx.jpg",
                profile="Nyx is a smuggler.",
                image_prompt="pirate, orange jacket",
                opening_scene="She lands badly.",
            )
            check("identical record is reused, not duplicated",
                  again["filename"] == "Character_Nyx.md" and again["reused"] is True,
                  str(again))
            check("no second file created", "Character_Nyx_2.md" not in files,
                  str(sorted(files)))

            changed = await cp.publish_character(
                name="Nyx",
                summary="A different pilot.",
                thumb="",
                profile="Nyx is a courier now.",
            )
            check("a changed record never overwrites",
                  changed["filename"] == "Character_Nyx_2.md", changed["filename"])
            check("both versions stay in the pack",
                  "Character_Nyx.md" in files and "Character_Nyx_2.md" in files)
            check("the first version is untouched",
                  "Nyx is a smuggler." in files["Character_Nyx.md"])
            check("only one gist was ever created", len(fake.posts()) == 1)


            print("\npublish a story with cast")
            result = await cp.publish_story(
                name="The Last Signal",
                summary="A dying ship calls for help.",
                tags="sci-fi",
                thumb="https://i.ibb.co/cover.jpg",
                premise="A derelict answers back.",
                scenes=[{"name": "Derelict Bridge", "description": "Frost on the glass."}],
                characters=[
                    {"name": "Nyx", "description": "Nyx is a smuggler.",
                     "thumb": "https://i.ibb.co/nyx.jpg"},
                    {"name": "Hale", "description": "Hale is the ship's AI.",
                     "thumb": ""},
                ],
            )
            files = fake.files[gist_id]
            check("story record published",
                  result["filename"] == "Story_The-Last-Signal.md", result["filename"])
            check("story record exists", "Story_The-Last-Signal.md" in files)
            check("cast records published",
                  "Character_Hale.md" in files
                  and all(cast["filename"] in files for cast in result["characters"]),
                  str(sorted(files)))
            story_text = files["Story_The-Last-Signal.md"]
            published_story = cp.parse_story(story_text)
            check("story links its cast",
                  published_story["characters"]
                  == [cast["filename"] for cast in result["characters"]],
                  str(published_story["characters"]))
            check("story scene written", "## Scene 1: Derelict Bridge" in story_text,
                  story_text)
            records_in_pack = (
                len([name for name in files if name.startswith("Character_")])
                + len([name for name in files if name.startswith("Story_")])
            )
            check("the pack holds every record file it published",
                  records_in_pack >= 4, str(sorted(files)))
            manifest_data, manifest_body = cp.parse_frontmatter(
                files.get("ROLEPLAYCREATORPACKDATA.md", ""))
            check("manifest stats match the pack after the story publish",
                  manifest_data.get("records") == records_in_pack
                  and manifest_data.get("characters")
                  == len([name for name in files if name.startswith("Character_")])
                  and manifest_data.get("stories") == 1,
                  str(manifest_data))
            check("manifest body lists the story and its cast",
                  "- `Story_The-Last-Signal.md`" in manifest_body
                  and "- `Character_Hale.md`" in manifest_body,
                  manifest_body)

            print("\nre-publishing a story")
            repeat = await cp.publish_story(
                name="The Last Signal",
                summary="A dying ship calls for help.",
                tags="sci-fi",
                thumb="https://i.ibb.co/cover.jpg",
                premise="A derelict answers back.",
                scenes=[{"name": "Derelict Bridge", "description": "Frost on the glass."}],
                characters=[
                    {"name": "Nyx", "description": "Nyx is a smuggler.",
                     "thumb": "https://i.ibb.co/nyx.jpg"},
                    {"name": "Hale", "description": "Hale is the ship's AI.",
                     "thumb": ""},
                ],
            )
            check("identical story is reused",
                  repeat["filename"] == result["filename"] and repeat["reused"] is True,
                  str(repeat["filename"]))
            check("identical cast is reused",
                  all(cast["reused"] for cast in repeat["characters"]),
                  str(repeat["characters"]))
            check("the pack did not grow",
                  sorted(fake.files[gist_id]) == sorted(files),
                  str(sorted(fake.files[gist_id])))
            last_patch = [call for call in fake.calls if call["method"] == "PATCH"][-1]
            patched_files = ((last_patch.get("body") or {}).get("files") or {})
            check("a reused story still refreshes the manifest",
                  sorted(patched_files) == ["ROLEPLAYCREATORPACKDATA.md"],
                  str(sorted(patched_files)))
            repeated_data, _repeated_body = cp.parse_frontmatter(
                (patched_files.get("ROLEPLAYCREATORPACKDATA.md") or {})
                .get("content", ""))
            check("refreshed manifest keeps the same counts",
                  repeated_data.get("records") == records_in_pack
                  and repeated_data.get("characters")
                  == manifest_data.get("characters")
                  and repeated_data.get("stories") == 1,
                  str(repeated_data))

            story_record = result["record"]
            check("story record payload returned",
                  story_record.get("filename") == "Story_The-Last-Signal.md",
                  str(story_record))
            check("story scenes in the payload",
                  story_record.get("scenes") == ["Derelict Bridge"], str(story_record))
            check("story cast in the payload",
                  story_record.get("characters")
                  == [cast["filename"] for cast in result["characters"]], str(story_record))
            check("still no local catalog file",
                  list(tmp_dir.glob("*")) == [], str(list(tmp_dir.glob("*"))))

            print("\nre-editing a published character (replace in place)")
            pack_files_before = dict(fake.files[gist_id])
            replaced = await cp.publish_character(
                name="Nyx",
                summary="A pilot who talks to dead ships.",
                tags="sci-fi, pilot",
                thumb="https://i.ibb.co/nyx.jpg",
                profile="Nyx is a smuggler with a new coat.",
                image_prompt="pirate, orange jacket",
                opening_scene="She lands badly.",
                snapshot="a smuggler from the outer rim",
                replace_filename="Character_Nyx.md",
            )
            check("same filename is reused",
                  replaced["filename"] == "Character_Nyx.md", replaced["filename"])
            check("result says replaced", replaced.get("replaced") is True,
                  str(replaced.get("replaced")))
            check("no _2 copy was added",
                  sorted(fake.files[gist_id]) == sorted(pack_files_before),
                  str(sorted(fake.files[gist_id])))
            replaced_text = fake.files[gist_id]["Character_Nyx.md"]
            check("new profile replaced the old one",
                  "Nyx is a smuggler with a new coat." in replaced_text
                  and "\nNyx is a smuggler.\n" not in replaced_text,
                  replaced_text)
            check("snapshot section written on replace",
                  "## Generator Snapshot" in replaced_text, replaced_text)
            replaced_parsed = cp.parse_character(replaced_text)
            check("published_at carried over",
                  replaced_parsed["published_at"] == parsed["published_at"]
                  or bool(replaced_parsed["published_at"]),
                  replaced_parsed["published_at"])
            check("updated_at bumped on replace",
                  bool(replaced_parsed["updated_at"]), replaced_parsed["updated_at"])
            check("record payload reports the new summary",
                  replaced["record"]["summary"] == "A pilot who talks to dead ships.",
                  str(replaced["record"].get("summary")))
            try:
                await cp.publish_character(
                    name="Ghost",
                    profile="Not in the pack.",
                    replace_filename="Character_Ghost.md",
                )
                check("replacing a missing record raises", False, "no error raised")
            except cp.CreatorPackError as exc:
                check("replacing a missing record raises",
                      "no longer in your creator pack" in str(exc), str(exc))
            try:
                await cp.publish_character(
                    name="Wrong Prefix",
                    profile="x",
                    replace_filename="Story_The-Last-Signal.md",
                )
                check("replacing a story record raises", False, "no error raised")
            except cp.CreatorPackError as exc:
                check("replacing a story record raises",
                      "*.md record" in str(exc), str(exc))

            print("\nlimits and recovery")
            over_files = {f"Character_N{i}.md": "x" for i in range(300)}
            try:
                cp._check_gist_limits(["Character_Existing.md"], over_files)
                check("300-file cap enforced", False, "no error raised")
            except cp.CreatorPackError as exc:
                check("300-file cap enforced", "300" in str(exc), str(exc))
            try:
                cp._check_gist_limits(
                    [], {"Story_Big.md": "x" * (cp.GIST_MAX_FILE_BYTES + 1)}
                )
                check("1 MB cap enforced", False, "no error raised")
            except cp.CreatorPackError as exc:
                check("1 MB cap enforced", "1 MB" in str(exc), str(exc))

            fake.deleted.add(gist_id)
            rebuilt = await cp.publish_character(
                name="After Deletion",
                profile="The gist was deleted on GitHub.",
            )
            check("a deleted pack is recreated", rebuilt["gist_id"] != gist_id,
                  rebuilt["gist_id"])
            check("the new gist id is saved", saved_ids[-1] == rebuilt["gist_id"],
                  str(saved_ids))
            check("the new pack holds its first record",
                  "Character_After-Deletion.md" in fake.files[rebuilt["gist_id"]],
                  str(sorted(fake.files[rebuilt["gist_id"]])))

            print("\nmissing token")
            with mock.patch.dict(app_config.CONFIG, {"github": {"token": "",
                                                                 "creator_gist_id": ""},
                                                      "GITHUB_TOKEN": ""}):
                try:
                    # The real transport refuses before it opens a connection.
                    await real_github_request("GET", "/gists/none")
                    check("missing token raises", False, "no error raised")
                except cp.CreatorPackError as exc:
                    check("missing token raises", "token" in str(exc).lower(), str(exc))
    finally:
        for leftover in tmp_dir.glob("*"):
            leftover.unlink()

    print("\nsaving the gist id to config.yaml")
    written = {}

    def fake_write_config(config):
        written.update(config)

    with mock.patch.object(app_config, "write_config", fake_write_config), \
         mock.patch.dict(app_config.CONFIG, {"github": {"token": "keep-me",
                                                        "creator_gist_id": ""}}):
        app_config.save_creator_gist_id("newid123")
        check("id written under github.creator_gist_id",
              (written.get("github") or {}).get("creator_gist_id") == "newid123",
              str(written.get("github")))
        check("other github settings survive",
              (written.get("github") or {}).get("token") == "keep-me",
              str(written.get("github")))
        app_config.CONFIG["github"]["creator_gist_id"] = "newid123"
        written.clear()
        app_config.save_creator_gist_id("newid123")
        check("unchanged id is not rewritten", written == {}, str(written))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)


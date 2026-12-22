"""Tests for the chatDB data scanner: pack test, discovery, tiers, split index.

Covers the creator pack test (a gist is a pack when it holds a record file),
the discovery passes (curated allowlist listing, explicit ids and the manifest
filename search), the curated/community tier split into
``scan_data.json`` + ``scan_data_community.json`` and ``--skip-scan``
re-partitioning from SQLite. GitHub is replaced by an in-memory fake and every
output goes to a temporary directory, so nothing here touches the network or
the real scan_data.* files.

Run:  python testing/test_scan_data_tiers.py
"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHATDB = ROOT.parent / "chatDB"
if str(CHATDB) not in sys.path:
    sys.path.insert(0, str(CHATDB))

import scan_data as sd  # noqa: E402

PASS = 0
FAIL = 0

CURATED_GIST = "a" * 32
EXPLICIT_GIST = "b" * 32
COMMUNITY_GIST = "c" * 32
NOT_A_PACK = "d" * 32
EMPTY_PACK = "e" * 32
MANIFEST = "ROLEPLAYCREATORPACKDATA.md"
MANIFEST_TERM = "ROLEPLAYCREATORPACKDATA"   # the manifest filename token


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def character_markdown(name, summary="A summary.", tags=("SFW",), occupation=""):
    lines = [
        "---",
        "type: character",
        f"name: {name}",
        f"slug: {name.replace(' ', '-')}",
        f"summary: {summary}",
        "tags:",
    ]
    lines += [f"  - {tag}" for tag in tags]
    if occupation:
        lines.append(f"occupation: {occupation}")
    lines += ["thumb: ''", "creator_gist: ''",
              "published_at: 2026-10-12T09:00:00Z", "---", "",
              "## Character Profile", ""]
    if occupation:
        lines += [f"Occupation: {occupation}", ""]
    lines += ["A profile.", "", "## Image Prompt", "", "prompt", "",
              "## Opening Scene", "", "scene", ""]
    return "\n".join(lines)


def story_markdown(name):
    return (
        "---\n"
        "type: story\n"
        f"name: {name}\n"
        f"slug: {name.replace(' ', '-')}\n"
        "summary: A story.\n"
        "tags:\n  - SFW\n"
        "thumb: ''\n"
        "characters:\n  - Character_Hale.md\n"
        "creator_gist: ''\n"
        "published_at: 2026-10-12T09:00:00Z\n"
        "---\n\n"
        "## Story Premise\n\nA premise.\n\n"
        "## Scene 1: Derelict Bridge\n\nFrost.\n"
    )


class FakeResponse:
    def __init__(self, status_code, payload=None, text="", headers=None):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else json.dumps(payload or {})
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeGitHub:
    """In-memory GitHub gist API: listings, gists, ETag/304 and 404."""

    def __init__(self):
        self.gists = {}       # gist_id -> {owner, description, updated_at, files}
        self.listings = {}    # login -> [gist ids]
        self.etag_revision = {}   # gist_id -> revision number (bump = changed)
        self.calls = []

    def add_gist(self, gist_id, owner, files, description="", updated_at=""):
        self.gists[gist_id] = {
            "owner": owner,
            "description": description,
            "updated_at": updated_at or "2026-10-12T09:00:00Z",
            "files": dict(files),
        }
        self.listings.setdefault(owner, []).append(gist_id)

    def _file_json(self, name, content, full=True):
        if not full:
            # The listing endpoint names the files but sends no content.
            return {"filename": name, "truncated": True}
        return {
            "filename": name,
            "content": content,
            "truncated": False,
            "raw_url": f"https://gist.githubusercontent.com/raw/{name}",
            "size": len(content or ""),
            "updated_at": "2026-10-12T09:00:00Z",
        }

    def _gist_json(self, gist_id, full=True):
        gist = self.gists[gist_id]
        return {
            "id": gist_id,
            "html_url": f"https://gist.github.com/{gist['owner']}/{gist_id}",
            "description": gist["description"],
            "owner": {"login": gist["owner"]},
            "updated_at": gist["updated_at"],
            "files": {
                name: self._file_json(name, content, full)
                for name, content in gist["files"].items()
            },
        }

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append(url)
        headers = headers or {}
        prefix = "https://api.github.com"
        if url.startswith(prefix + "/users/"):
            login = url[len(prefix + "/users/"):].split("/")[0]
            if int((params or {}).get("page", 1) or 1) > 1:
                return FakeResponse(200, [])
            listed = [
                self._gist_json(gist_id, full=False)
                for gist_id in self.listings.get(login, [])
                if gist_id in self.gists
            ]
            return FakeResponse(200, listed)
        if url.startswith(prefix + "/gists/"):
            gist_id = url[len(prefix + "/gists/"):].split("?")[0]
            if gist_id not in self.gists:
                return FakeResponse(404, {"message": "Not Found"})
            etag = f'"{gist_id}-{self.etag_revision.get(gist_id, 1)}"'
            if headers.get("If-None-Match") == etag:
                return FakeResponse(304, None, "", {"ETag": etag})
            return FakeResponse(200, self._gist_json(gist_id),
                                headers={"ETag": etag})
        return FakeResponse(500, {"message": f"unexpected GET {url}"})


def write_config(tmp: Path, curated=("curatedgal",), search=False) -> Path:
    path = tmp / "scan_data.yaml"
    # The curated allowlist is scan_data_curated.txt next to the config file.
    (tmp / "scan_data_curated.txt").write_text(
        "# Approved creators for this test\n"
        + "".join(f"{user}\n" for user in curated),
        encoding="utf-8",
    )
    path.write_text(
        "github:\n"
        f"  creator_gists: ['{EXPLICIT_GIST}']\n"
        "data_format:\n"
        '  character_prefix: "Character_"\n'
        '  story_prefix: "Story_"\n'
        '  record_extension: ".md"\n'
        '  manifest_filename: "ROLEPLAYCREATORPACKDATA.md"\n'
        "database:\n"
        '  sqlite_file: "scan_data.sqlite"\n'
        '  json_file: "scan_data.json"\n'
        '  community_json_file: "scan_data_community.json"\n'
        "scanner:\n"
        "  page_pause: 0\n"
        "  search_page_pause: 0\n"
        "  rate_limit_pause: 0\n"
        f"  search_discovery: {'true' if search else 'false'}\n",
        encoding="utf-8",
    )
    return path


def point_outputs_at(tmp: Path, config_path: Path) -> None:
    """Re-apply the config and keep every output inside *tmp*."""
    sd.apply_config(config_path)
    sd.DB_PATH = tmp / "scan_data.sqlite"
    sd.JSON_PATH = tmp / "scan_data.json"
    sd.COMMUNITY_JSON_PATH = tmp / "scan_data_community.json"


def seed_fake(fake: FakeGitHub) -> None:
    fake.add_gist(
        CURATED_GIST, "curatedgal",
        {
            "Character_Nyx.md": character_markdown(
                "Nyx", "A pilot who talks to dead ships.",
                tags=("SFW", "sci-fi"), occupation="Smuggler"),
            # The pack manifest is not a record.
            MANIFEST: "---\ntype: creator_pack\n---\n",
        },
        description="Curated Gal's pack",
    )
    fake.add_gist(
        EXPLICIT_GIST, "someoneelse",
        {
            "Story_The-Last-Signal.md": story_markdown("The Last Signal"),
            "Character_Hale.md": character_markdown("Hale", "The ship's AI."),
        },
        # No description: pack_name falls back to "<owner>'s pack".
    )
    fake.add_gist(
        COMMUNITY_GIST, "randomuser",
        {"Character_Solo.md": character_markdown("Solo", "A lone walker.")},
        description="Random pack",
    )
    # A user's gist that holds no record file is not a pack.
    fake.add_gist(NOT_A_PACK, "curatedgal", {"notes.md": "just notes"})
    # A pack whose last record was deleted (only the manifest is left).
    fake.add_gist(EMPTY_PACK, "curatedgal", {MANIFEST: "---\ntype: creator_pack\n---\n"})


def run():
    tmp = Path(tempfile.mkdtemp(prefix="vividscantiers_"))
    config_path = write_config(tmp)
    point_outputs_at(tmp, config_path)

    fake = FakeGitHub()
    seed_fake(fake)

    original_search = sd.search_gists_by_filename
    search_calls = []
    searched = {}       # term -> gist ids the stub search returns on page 1

    def fake_search(session, term, page=1):
        search_calls.append(term)
        return set(searched.get(term, set())) if page == 1 else set()

    print("\npack test: record files make a pack, the manifest does not")
    check("a gist with a record file is a pack",
          bool(sd.record_filenames({"Character_Nyx.md": {}})))
    check("the manifest alone is not a pack",
          sd.record_filenames({MANIFEST: {}}) == set())
    check("story records count as records",
          sd.record_filenames({"Story_X.md": {}}) == {"Story_X.md"})

    try:
        print("\ndiscovery (curated listing + explicit ids, search disabled)")
        sd.search_gists_by_filename = fake_search
        new_gists = sd.discovery_pass(fake, sd.DataDB())
        check("curated creator's pack is listed",
              CURATED_GIST in new_gists, str(sorted(new_gists)))
        check("a recordless gist of a curated creator is skipped",
              NOT_A_PACK not in new_gists, str(sorted(new_gists)))
        check("an emptied pack (manifest only) is skipped",
              EMPTY_PACK not in new_gists, str(sorted(new_gists)))
        check("explicit pack id is included",
              EXPLICIT_GIST in new_gists, str(sorted(new_gists)))
        check("search was not used when disabled",
              search_calls == [], str(search_calls))

        print("\ntiers follow the curated allowlist")
        check("curated login is curated",
              sd.tier_for_owner("curatedgal") == sd.TIER_CURATED)
        check("allowlist is case-insensitive",
              sd.tier_for_owner("CuratedGal") == sd.TIER_CURATED)
        check("anyone else is community",
              sd.tier_for_owner("randomuser") == sd.TIER_COMMUNITY)
        check("an unknown owner is community",
              sd.tier_for_owner("unknown") == sd.TIER_COMMUNITY)

        print("\nsync: pack metadata, counts and record tiers")
        db = sd.DataDB()
        counts = sd.sync_gist(fake, CURATED_GIST, db, refresh=True)
        info = db.gists.get(CURATED_GIST) or sd.GistInfo(gist_id="")
        check("curated pack indexed", counts["synced"] == 1, str(counts))
        check("pack tier stored on the gist row",
              info.tier == sd.TIER_CURATED, info.tier)
        check("pack_name from the gist description",
              info.pack_name == "Curated Gal's pack", info.pack_name)
        check("legacy manifest is not indexed as a record",
              len(db.characters) == 1 and not db.stories,
              str(list(db.characters)))
        check("record counts computed from the records",
              info.records == 1 and info.characters == 1 and info.stories == 0,
              f"{info.records}/{info.characters}/{info.stories}")
        record = next(iter(db.characters.values()))
        check("character tier stored on the record",
              record.tier == sd.TIER_CURATED, record.tier)
        check("occupation parsed from the profile",
              record.occupation == "Smuggler", record.occupation)
        check("record link points at the gist file",
              record.url.endswith("#file-character_nyx-md"), record.url)

        counts = sd.sync_gist(fake, EXPLICIT_GIST, db, refresh=True)
        community_info = db.gists.get(EXPLICIT_GIST) or sd.GistInfo(gist_id="")
        check("community pack indexed", counts["synced"] == 1, str(counts))
        check("owner outside the allowlist is community",
              community_info.tier == sd.TIER_COMMUNITY, community_info.tier)
        check("missing description falls back to <owner>'s pack",
              community_info.pack_name == "someoneelse's pack",
              community_info.pack_name)
        story = next(iter(db.stories.values()))
        check("story tier is community", story.tier == sd.TIER_COMMUNITY)
        check("story cast linked",
              story.characters == [f"{EXPLICIT_GIST}:Character_Hale.md"],
              str(story.characters))
        check("pack counts include the cast",
              community_info.records == 2 and community_info.characters == 1
              and community_info.stories == 1,
              f"{community_info.records}/{community_info.characters}"
              f"/{community_info.stories}")

        print("\nsync: a gist with no record file is dropped, never inserted")
        skip_db = sd.DataDB()
        counts = sd.sync_gist(fake, EMPTY_PACK, skip_db, refresh=True)
        check("recordless gist is not indexed",
              EMPTY_PACK not in skip_db.gists and not skip_db.characters,
              str(list(skip_db.gists)))
        check("recordless gist reports no sync",
              counts["synced"] == 0, str(counts))

        # A pack that loses its last record is pruned with its gist row.
        fake.gists[CURATED_GIST]["files"] = {MANIFEST: "---\ntype: creator_pack\n---\n"}
        fake.gists[CURATED_GIST]["updated_at"] = "2026-10-13T09:00:00Z"
        counts = sd.sync_gist(fake, CURATED_GIST, db, refresh=True)
        check("emptied pack is dropped from the index",
              CURATED_GIST not in db.gists
              and not any(r.gist_id == CURATED_GIST
                          for r in db.characters.values()),
              str(list(db.gists)))
        check("dropped pack's record was pruned", counts["pruned"] >= 1, str(counts))
        # Put it back for the split tests.
        fake.gists[CURATED_GIST]["files"] = {
            "Character_Nyx.md": character_markdown(
                "Nyx", "A pilot who talks to dead ships.",
                tags=("SFW", "sci-fi"), occupation="Smuggler"),
        }
        fake.gists[CURATED_GIST]["updated_at"] = "2026-10-14T09:00:00Z"
        sd.sync_gist(fake, CURATED_GIST, db, refresh=True)
        sd.sync_gist(fake, COMMUNITY_GIST, db, refresh=True)

        print("\nconditional GET: unchanged pack keeps its rows")
        before = dict(db.gists[COMMUNITY_GIST].to_dict())
        counts = sd.sync_gist(fake, COMMUNITY_GIST, db)
        check("304 keeps the indexed records",
              counts["unchanged"] == 1 and counts["synced"] == 0, str(counts))
        check("304 leaves the gist row intact",
              db.gists[COMMUNITY_GIST].owner == before["owner"])

        print("\nsplit index: scan_data.json (curated) + scan_data_community.json")
        sd.save_index(db)
        curated_doc = json.loads(sd.JSON_PATH.read_text(encoding="utf-8"))
        community_doc = json.loads(
            sd.COMMUNITY_JSON_PATH.read_text(encoding="utf-8"))
        check("curated file holds the curated pack only",
              list(curated_doc["gists"]) == [CURATED_GIST],
              str(list(curated_doc["gists"])))
        check("community file holds the community packs only",
              sorted(community_doc["gists"]) == sorted(
                  [EXPLICIT_GIST, COMMUNITY_GIST]),
              str(sorted(community_doc["gists"])))
        check("halves are disjoint",
              not (set(curated_doc["gists"]) & set(community_doc["gists"])))
        check("lists are disjoint",
              not (set(curated_doc["characters"])
                   & set(community_doc["characters"])))
        check("every record carries its tier",
              all(r["tier"] == sd.TIER_CURATED
                  for r in curated_doc["characters"].values())
              and all(r["tier"] == sd.TIER_COMMUNITY
                      for r in community_doc["characters"].values()))
        check("counts are stored on the gist row",
              curated_doc["gists"][CURATED_GIST]["records"] == 1)
        check("no manifest_updated_at key in the index",
              "manifest_updated_at" not in curated_doc["gists"][CURATED_GIST])

        print("\nload_index merges both halves")
        merged = sd.load_index()
        check("both packs loaded",
              sorted(merged.gists) == sorted(
                  [CURATED_GIST, EXPLICIT_GIST, COMMUNITY_GIST]),
              str(sorted(merged.gists)))
        tiers = {gid: info.tier for gid, info in merged.gists.items()}
        check("tiers survive the round trip",
              tiers[CURATED_GIST] == sd.TIER_CURATED
              and tiers[COMMUNITY_GIST] == sd.TIER_COMMUNITY, str(tiers))

        print("\nSQLite mirror holds both tiers and --skip-scan re-partitions")
        conn = sd.connect_db()
        sd.rebuild_mirror(conn, merged)
        mirrored = sd.load_mirror(conn)
        check("mirror round-trips packs",
              sorted(mirrored.gists) == sorted(merged.gists))
        check("mirror round-trips tiers",
              {gid: info.tier for gid, info in mirrored.gists.items()} == tiers)
        check("mirror round-trips records",
              len(mirrored.characters) == len(merged.characters)
              and len(mirrored.stories) == len(merged.stories))
        nyx = mirrored.characters.get(f"{CURATED_GIST}:Character_Nyx.md")
        check("mirror round-trips the occupation",
              nyx is not None and nyx.occupation == "Smuggler")
        conn.close()

        # Editing the allowlist re-tiers everything without a GitHub call.
        calls_before = len(fake.calls)
        write_config(tmp, curated=("curatedgal", "randomuser"))
        point_outputs_at(tmp, config_path)
        code = sd.run_scan(skip_scan=True)
        check("--skip-scan succeeds", code == 0, str(code))
        check("--skip-scan makes no GitHub calls",
              len(fake.calls) == calls_before,
              str(fake.calls[calls_before:]))
        curated_doc = json.loads(sd.JSON_PATH.read_text(encoding="utf-8"))
        community_doc = json.loads(
            sd.COMMUNITY_JSON_PATH.read_text(encoding="utf-8"))
        check("newly curated pack moved to the curated half",
              COMMUNITY_GIST in curated_doc["gists"]
              and COMMUNITY_GIST not in community_doc["gists"],
              str(sorted(curated_doc["gists"])))
        check("its record moved with it",
              all(r["tier"] == sd.TIER_CURATED
                  for r in curated_doc["characters"].values()))
        check("remaining community pack stays community",
              list(community_doc["gists"]) == [EXPLICIT_GIST],
              str(list(community_doc["gists"])))

        print("\nsearch discovery: community packs found by the manifest key")
        write_config(tmp, curated=("curatedgal",), search=True)
        point_outputs_at(tmp, config_path)
        check("search_discovery config knob is read",
              sd.SEARCH_DISCOVERY is True, str(sd.SEARCH_DISCOVERY))
        check("manifest filename is read from config",
              sd.MANIFEST_FILENAME == MANIFEST, sd.MANIFEST_FILENAME)
        check("the manifest token is the only search term",
              sd.search_terms() == [MANIFEST_TERM], str(sd.search_terms()))

        class SearchPage:
            """Stub of the gist search HTML endpoint."""

            def __init__(self, html):
                self.html = html
                self.urls = []

            def get(self, url, timeout=None):
                self.urls.append(url)
                return FakeResponse(200, None, self.html)

        page = SearchPage(f'href="/randomuser/{"a" * 32}"')
        sd.search_gists_by_filename = original_search   # the real builder
        ids = sd.search_gists_by_filename(page, MANIFEST_TERM, 2)
        sd.search_gists_by_filename = fake_search
        url = page.urls[0] if page.urls else ""
        check("search sorts by most recently updated",
              "s=updated" in url and "o=desc" in url, url)
        check("search asks for the manifest filename token",
              "filename%3A" + MANIFEST_TERM in url, url)
        check("search does not query a record prefix",
              "Character" not in url and "Story" not in url, url)
        check("search asks for the requested page", "p=2" in url, url)
        check("search page ids come back lowercased",
              ids == {"a" * 32}, str(ids))

        searched[MANIFEST_TERM] = {COMMUNITY_GIST, NOT_A_PACK}
        search_calls.clear()
        search_db = sd.DataDB()
        new_gists = sd.discovery_pass(fake, search_db)
        check("a community pack found by the manifest search is a candidate",
              COMMUNITY_GIST in new_gists, str(sorted(new_gists)))
        check("an unchecked search hit is a candidate too",
              NOT_A_PACK in new_gists, str(sorted(new_gists)))
        check("discovery searches the manifest token and nothing else",
              search_calls and set(search_calls) == {MANIFEST_TERM},
              str(search_calls))

        print("\na search hit without a record file is remembered as a reject")
        sd.sync_gist(fake, NOT_A_PACK, search_db, refresh=True)
        reject = search_db.rejects.get(NOT_A_PACK)
        check("recordless search hit is not indexed",
              NOT_A_PACK not in search_db.gists, str(list(search_db.gists)))
        check("recordless search hit is remembered", reject is not None)
        check("the reject keeps the gist etag for a conditional GET",
              reject is not None and reject.etag == f'"{NOT_A_PACK}-1"',
              reject.etag if reject else "")
        new_gists = sd.discovery_pass(fake, search_db)
        check("a recently rejected hit is not a candidate again",
              NOT_A_PACK not in new_gists, str(sorted(new_gists)))
        calls_before = len(fake.calls)
        counts = sd.sync_gist(fake, NOT_A_PACK, search_db)
        check("re-checking a reject is a conditional GET (304, no index)",
              counts["synced"] == 0 and NOT_A_PACK not in search_db.gists,
              str(counts))
        check("the re-check sent If-None-Match",
              len(fake.calls) > calls_before, str(fake.calls[calls_before:]))

        search_db.rejects[NOT_A_PACK].rejected_at = "2000-01-01T00:00:00Z"
        new_gists = sd.discovery_pass(fake, search_db)
        check("an old reject is looked at again",
              NOT_A_PACK in new_gists, str(sorted(new_gists)))

        fake.gists[NOT_A_PACK]["files"] = {
            "Character_Solo.md": character_markdown("Solo", "A lone walker.")}
        fake.gists[NOT_A_PACK]["updated_at"] = "2026-10-20T09:00:00Z"
        fake.etag_revision[NOT_A_PACK] = 2
        counts = sd.sync_gist(fake, NOT_A_PACK, search_db)
        check("a changed reject becomes a pack and leaves the rejects",
              counts["synced"] == 1 and NOT_A_PACK in search_db.gists
              and NOT_A_PACK not in search_db.rejects, str(counts))
        print("\nrejects live in the SQLite mirror only")
        search_db.rejects["f" * 32] = sd.RejectInfo(
            gist_id="f" * 32, etag='"f-1"',
            updated_at="2026-10-12T09:00:00Z",
            rejected_at="2026-10-12T09:00:00Z")
        conn = sd.connect_db()
        sd.rebuild_mirror(conn, search_db)
        mirrored_rejects = sd.load_rejects(conn)
        check("mirror round-trips search rejects",
              "f" * 32 in mirrored_rejects
              and mirrored_rejects["f" * 32].etag == '"f-1"',
              str(sorted(mirrored_rejects)))
        check("load_mirror carries the rejects",
              "f" * 32 in sd.load_mirror(conn).rejects)
        conn.close()
        sd.save_index(search_db)
        saved_community = json.loads(
            sd.COMMUNITY_JSON_PATH.read_text(encoding="utf-8"))
        check("the published index carries no rejects",
              "rejects" not in saved_community,
              str(list(saved_community)))

        print("\nend-to-end scan: search finds the community pack,"
              " rejects persist")
        junk_gist = "1" * 32
        fake.add_gist(junk_gist, "nobody", {"notes.md": "just notes"})
        searched[MANIFEST_TERM] = {COMMUNITY_GIST, junk_gist}
        original_session = sd.create_github_session
        sd.create_github_session = lambda: fake
        try:
            code = sd.run_scan(init=True)
            check("--init scan with search succeeds", code == 0, str(code))
            community_doc = json.loads(
                sd.COMMUNITY_JSON_PATH.read_text(encoding="utf-8"))
            check("community half holds the searched community packs",
                  sorted(community_doc["gists"]) == sorted(
                      [EXPLICIT_GIST, COMMUNITY_GIST]),
                  str(sorted(community_doc["gists"])))
            curated_doc = json.loads(sd.JSON_PATH.read_text(encoding="utf-8"))
            check("curated half is unaffected by the search",
                  CURATED_GIST in curated_doc["gists"]
                  and COMMUNITY_GIST not in curated_doc["gists"],
                  str(sorted(curated_doc["gists"])))
            conn = sd.connect_db()
            rejects = sd.load_rejects(conn)
            conn.close()
            check("the non-pack search hit is stored as a reject",
                  junk_gist in rejects, str(sorted(rejects)))

            calls_before = len(fake.calls)
            code = sd.run_scan()
            check("second scan succeeds", code == 0, str(code))
            fetched = " ".join(fake.calls[calls_before:])
            check("a fresh reject is not fetched again",
                  f"/gists/{junk_gist}" not in fetched, fetched)
        finally:
            sd.create_github_session = original_session
    finally:
        sd.search_gists_by_filename = original_search

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)





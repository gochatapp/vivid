"""Tests for the creator-pack lookup that runs before anything is written.

Publishing must read GitHub first. The configured pack gist is fetched, and when
it answers 404 the account's gist list is searched for a pack that still works,
so the app adopts the existing pack instead of creating a new gist on every
attempt. A gist that is listed but answers 404 is hidden (GitHub does that to
auto-flagged gists): publishing into it is impossible, so the app explains it
instead of littering the account with empty packs.

GitHub is replaced by an in-memory fake (``creator_pack.github_request``), the
local _db points at a temporary file and ``save_creator_gist_id`` is stubbed, so
nothing here touches the network, config.yaml or real data.

Run:  python testing/test_creator_pack_pack_recovery.py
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

# Packs carry a stats manifest, but detection is record based: a pack is a gist
# holding at least one record file.
RECORD = "Character_Existing.md"
RECORD_TEXT = (
    "---\n"
    "type: character\n"
    "name: Existing\n"
    "slug: Existing\n"
    "summary: An already published character.\n"
    "tags:\n  - SFW\n"
    "thumb: ''\n"
    "creator_gist: ''\n"
    "published_at: 2026-10-12T09:00:00Z\n"
    "---\n\n"
    "## Character Profile\n\nExisting character.\n"
)


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")



class FakeGitHub:
    """In-memory gist API with the by-id quirk GitHub shows for flagged gists."""

    def __init__(self):
        self.calls = []
        self.files = {}
        self.hidden = set()
        self.owners = {}
        self.login = "vividcreator"
        self.counter = 0
        self.new_gist_hidden = False

    def add_pack(self, gist_id, records=None, owner=None):
        """Register an existing pack gist (a gist holding record files)."""
        self.files[gist_id] = dict(records) if records else {RECORD: RECORD_TEXT}
        if owner:
            self.owners[gist_id] = owner

    def _json(self, gist_id):
        return {
            "id": gist_id,
            "html_url": f"https://gist.github.com/{gist_id}",
            "files": {
                name: {
                    "filename": name,
                    "content": content,
                    "truncated": False,
                    "raw_url": f"https://gist.githubusercontent.com/{gist_id}/raw/{name}",
                    "updated_at": "2026-10-12T09:00:00Z",
                }
                for name, content in self.files[gist_id].items()
            },
            "owner": {"login": self.owners.get(gist_id, self.login)},
        }

    async def __call__(self, method, path, *, body=None, extra_headers=None, token=None):
        self.calls.append({"method": method, "path": path, "body": body})
        if path == "/user":
            return {"status": 200, "data": {"login": self.login}, "headers": {}}

        if method == "GET" and path.startswith("/gists?"):
            listed = []
            for gist_id in self.files:
                summary = self._json(gist_id)
                # The list endpoint names the files but does not send their text.
                summary["files"] = {
                    name: {"filename": name, "truncated": True}
                    for name in self.files[gist_id]
                }
                listed.append(summary)
            return {"status": 200, "data": listed, "headers": {}}

        if path == "/gists" and method == "POST":
            self.counter += 1
            gist_id = f"{self.counter:032x}"
            self.files[gist_id] = {
                name: info["content"]
                for name, info in ((body or {}).get("files") or {}).items()
            }
            if self.new_gist_hidden:
                self.hidden.add(gist_id)
            return {"status": 201, "data": self._json(gist_id), "headers": {}}

        match = re.match(r"^/gists/([0-9a-f]+)$", path)
        if match:
            gist_id = match.group(1)
            if gist_id in self.hidden or gist_id not in self.files:
                return {"status": 404, "data": {"message": "Not Found"}, "headers": {}}
            if method == "PATCH":
                for name, info in ((body or {}).get("files") or {}).items():
                    self.files[gist_id][name] = info["content"]
            return {
                "status": 200,
                "data": self._json(gist_id),
                "headers": {"ETag": '"v1"'},
            }

        return {
            "status": 500,
            "data": {"message": f"unexpected {method} {path}"},
            "headers": {},
        }

    def posts(self):
        return [call for call in self.calls if call["method"] == "POST"]


async def run_case(fake, configured_id, action):
    """Run *action* against the fake; returns ``(result, error, saved_ids)``."""
    saved = []

    def remember(gist_id):
        saved.append(gist_id)
        app_config.CONFIG.setdefault("github", {})["creator_gist_id"] = gist_id

    result = None
    error = None
    with mock.patch.object(cp, "github_request", fake), \
         mock.patch.object(cp, "save_creator_gist_id", remember), \
         mock.patch.dict(app_config.CONFIG, {"github": {
             "token": "test-token", "creator_gist_id": configured_id}}):
        try:
            result = await action()
        except cp.CreatorPackError as exc:
            error = exc
    return result, error, saved


async def run():
    tmp_dir = Path(tempfile.mkdtemp(prefix="vividrecovery_"))

    try:
        print("\na pack the account already publishes into is adopted")
        fake = FakeGitHub()
        fake.add_pack("a" * 32)
        result, error, saved = await run_case(fake, "", cp.ensure_creator_gist)
        check("no error", error is None, str(error))
        check("the existing pack is used",
              (result or {}).get("gist_id") == "a" * 32, str(result))
        check("no new gist was created", fake.posts() == [], str(fake.posts()))
        check("the found id is saved", saved == ["a" * 32], str(saved))

        print("\na hidden pack is skipped for one that still works")
        fake = FakeGitHub()
        fake.add_pack("b" * 32)
        fake.hidden.add("b" * 32)
        fake.add_pack("c" * 32)
        result, error, saved = await run_case(fake, "b" * 32,
                                              cp.ensure_creator_gist)
        check("no error", error is None, str(error))
        check("the readable pack is adopted",
              (result or {}).get("gist_id") == "c" * 32, str(result))
        check("no new gist was created", fake.posts() == [], str(fake.posts()))
        check("the hidden id is replaced", saved == ["c" * 32], str(saved))

        print("\na hidden pack with no alternative is reported, not duplicated")
        fake = FakeGitHub()
        fake.add_pack("d" * 32)
        fake.hidden.add("d" * 32)
        result, error, saved = await run_case(fake, "d" * 32,
                                              cp.ensure_creator_gist)
        check("publishing fails with a creator-pack error",
              isinstance(error, cp.CreatorPackError), str(error))
        check("the error explains the 404 and the flag",
              "404" in str(error) and "auto-flagged" in str(error), str(error))
        check("the error shows the gist id", "d" * 32 in str(error), str(error))
        check("no empty pack was created", fake.posts() == [], str(fake.posts()))
        check("the configured id is left alone", saved == [], str(saved))

        print("\nno pack yet: nothing is created by a bare lookup")
        fake = FakeGitHub()
        result, error, saved = await run_case(fake, "", cp.ensure_creator_gist)
        check("a lookup without initial files raises",
              isinstance(error, cp.CreatorPackError)
              and "publish a record" in str(error), str(error))
        check("no empty gist was created", fake.posts() == [], str(fake.posts()))
        check("nothing was saved", saved == [], str(saved))

        print("\na pack that is gone from GitHub is recreated by the first publish")
        fake = FakeGitHub()
        result, error, saved = await run_case(
            fake, "e" * 32,
            lambda: cp.publish_character(
                name="After Deletion",
                profile="The gist was deleted on GitHub.",
            ),
        )
        check("no error", error is None, str(error))
        new_id = (result or {}).get("gist_id") or ""
        check("a new pack replaces the deleted one", bool(new_id) and new_id != "e" * 32,
              new_id)
        check("exactly one gist was created", len(fake.posts()) == 1,
              str(fake.posts()))
        check("the new id is saved", saved == [new_id], str(saved))
        check("the new pack holds its first record",
              "Character_After-Deletion.md" in fake.files.get(new_id, {}),
              str(fake.files.get(new_id)))
        check("the first record went up with the gist",
              "Character_After-Deletion.md"
              in ((fake.posts()[0].get("body") or {}).get("files") or {}),
              str((fake.posts()[0].get("body") or {}).get("files")))

        print("\na brand-new pack that GitHub hides straight away is reported once")
        fake = FakeGitHub()
        fake.new_gist_hidden = True
        result, error, saved = await run_case(
            fake, "",
            lambda: cp.create_creator_gist({"Character_Nyx.md": RECORD_TEXT}),
        )
        created = list(fake.files)
        check("the failure is explained",
              isinstance(error, cp.CreatorPackError) and "auto-flagged" in str(error),
              str(error))
        check("only one gist was created", len(fake.posts()) == 1, str(fake.posts()))
        check("the unusable id is remembered so no pack is added next time",
              saved == created, str(saved))

        # The next attempt reads that id first and must not create another pack.
        fake2 = FakeGitHub()
        hidden_id = "0" * 31 + "1"
        fake2.files[hidden_id] = dict(fake.files[created[0]])
        fake2.hidden.add(hidden_id)
        result, error, saved = await run_case(fake2, hidden_id,
                                              cp.ensure_creator_gist)
        check("the retry creates no extra pack",
              fake2.posts() == [] and isinstance(error, cp.CreatorPackError),
              str(fake2.posts()))

        print("\na pack id left over from the previous account is not published into")
        fake = FakeGitHub()
        fake.add_pack("c" * 32, owner="oldcreator")
        result, error, saved = await run_case(
            fake, "c" * 32,
            lambda: cp.publish_character(
                name="Fresh Start",
                profile="Published from the new account.",
            ),
        )
        new_id = (result or {}).get("gist_id") or ""
        check("no error", error is None, str(error))
        check("this account gets its own pack",
              bool(new_id) and new_id != "c" * 32, new_id)
        check("nothing was patched into the other account's gist",
              not any(call["method"] == "PATCH" for call in fake.calls),
              str(fake.calls))
        check("the new id replaces the stale one", saved == [new_id], str(saved))
        check("the other account's pack is untouched",
              sorted(fake.files["c" * 32]) == [RECORD],
              str(sorted(fake.files["c" * 32])))

        print("\nan unknown token login does not block a readable pack")
        fake = FakeGitHub()
        fake.login = ""
        fake.add_pack("a" * 32)
        result, error, saved = await run_case(fake, "a" * 32,
                                              cp.ensure_creator_gist)
        check("no error", error is None, str(error))
        check("the configured pack is used",
              (result or {}).get("gist_id") == "a" * 32, str(result))
        check("no gist was created", fake.posts() == [], str(fake.posts()))

        print("\npublishing reuses the record the pack already holds")
        fake = FakeGitHub()
        existing = cp.character_markdown(
            name="Nyx",
            summary="A pilot who talks to dead ships.",
            profile="Nyx is a smuggler.",
            gist_id="f" * 32,
        )
        fake.add_pack("f" * 32, {"Character_Nyx.md": existing})
        result, error, saved = await run_case(
            fake,
            "",
            lambda: cp.publish_character(
                name="Nyx",
                summary="A pilot who talks to dead ships.",
                profile="Nyx is a smuggler.",
            ),
        )
        check("no error", error is None, str(error))
        check("the existing record is linked, not duplicated",
              (result or {}).get("filename") == "Character_Nyx.md"
              and (result or {}).get("reused") is True, str(result))
        check("the pack gained no second copy",
              sorted(fake.files["f" * 32])
              == sorted(["Character_Nyx.md", "ROLEPLAYCREATORPACKDATA.md"]),
              str(sorted(fake.files["f" * 32])))
        check("the adopted pack id is saved", saved == ["f" * 32], str(saved))
    finally:
        leftovers = sorted(path.name for path in tmp_dir.glob("*"))
        check("nothing is written to disk", leftovers == [], str(leftovers))
        for leftover in tmp_dir.glob("*"):
            leftover.unlink()
        tmp_dir.rmdir()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)


"""
Tests for the `.bio` command and its gist record resolver.

Covers the required ``r``/``role`` or ``p``/``persona`` type parameter,
record-file matching inside creator-pack gists, legacy tag gists, local-only
definitions, browser fallback, and command registration. GitHub and the
browser are stubbed; definitions use a temporary directory.

Run:  python testing/test_bio_command.py
"""

import asyncio
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import system.handlers as handlers
import system.bio_link as bio_link

PASS = 0
FAIL = 0
GIST_ID = "22ceb815dabefa3839ff2852968a6c44"
ROLE_STEM = f"Alice-Vance!{GIST_ID}"
PERSONA_STEM = f"Evan-Lindqvist!{GIST_ID}"


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def pack_files():
    """Creator-pack style gist files (plus noise that must be ignored)."""
    return {
        "ROLEPLAYCREATORPACKDATA.md": {
            "content": "---\ntype: creator_pack\nname: Pack\n---\n",
            "truncated": False,
        },
        "thumb.md": {"content": "<p>Thumb</p>", "truncated": False},
        "Character_Alice-Vance.md": {
            "content": (
                "---\ntype: character\nname: Alice Vance\n"
                "slug: Alice-Vance\n---\n\n## Character Profile\n\nAlice.\n"
            ),
            "truncated": False,
        },
        "Character_Evan-Lindqvist.md": {
            "content": (
                "---\ntype: character\nname: Evan Lindqvist\n"
                "slug: Evan-Lindqvist\n---\n\n## Character Profile\n\nEvan.\n"
            ),
            "truncated": False,
        },
        "Character_Alice-Vance+opening_scene.md": {
            "content": "Not a record.",
            "truncated": False,
        },
        "Story_First-Boot.md": {
            "content": "---\ntype: story\nname: First Boot\n---\n",
            "truncated": False,
        },
    }


def test_helpers():
    print("\ngist helpers")
    check("installed gist id parsed", bio_link.installed_gist_id(ROLE_STEM) == GIST_ID)
    check(
        "gist id lowercased",
        bio_link.installed_gist_id(
            "Alice!22CEB815DABEFA3839FF2852968A6C44"
        ) == GIST_ID,
    )
    check("local name has no gist id", bio_link.installed_gist_id("Local-Role") == "")
    check(
        "gist anchor matches GitHub format",
        bio_link.gist_file_anchor("Character_Alice-Vance.md")
        == "file-character_alice-vance-md",
        bio_link.gist_file_anchor("Character_Alice-Vance.md"),
    )
    check(
        "deep link built",
        bio_link.build_gist_url(GIST_ID, "Character_Alice-Vance.md")
        == f"https://gist.github.com/{GIST_ID}#file-character_alice-vance-md",
    )
    check(
        "plain gist link without record",
        bio_link.build_gist_url(GIST_ID) == f"https://gist.github.com/{GIST_ID}",
    )

    print("\nrecord matching")
    files = pack_files()
    check(
        "role record matched in creator pack",
        bio_link.pick_record_file(files, ["Alice-Vance"], "role")
        == "Character_Alice-Vance.md",
    )
    check(
        "persona record matched in creator pack",
        bio_link.pick_record_file(files, ["Evan Lindqvist"], "persona")
        == "Character_Evan-Lindqvist.md",
    )
    check(
        "missing name in multi-record pack stays unresolved",
        bio_link.pick_record_file(files, ["Nobody"], "role") == "",
    )
    check(
        "frontmatter name match works",
        bio_link.pick_record_file(files, ["Evan Lindqvist"], "role")
        == "Character_Evan-Lindqvist.md",
    )
    legacy_role = {
        "GOCHATAPPROLETAG_assistant.txt": {"content": "Role text", "truncated": False}
    }
    check(
        "single legacy record matched without name",
        bio_link.pick_record_file(legacy_role, ["Renamed"], "role")
        == "GOCHATAPPROLETAG_assistant.txt",
    )
    both_tags = {
        "GOCHATAPPROLETAG_Hero.txt": {"content": "Role", "truncated": False},
        "GOCHATAPPPERSONATAG_Hero.txt": {"content": "Persona", "truncated": False},
    }
    check(
        "kind picks role tag",
        bio_link.pick_record_file(both_tags, ["Hero"], "role")
        == "GOCHATAPPROLETAG_Hero.txt",
    )
    check(
        "kind picks persona tag",
        bio_link.pick_record_file(both_tags, ["Hero"], "persona")
        == "GOCHATAPPPERSONATAG_Hero.txt",
    )
    check(
        "empty gist yields no record",
        bio_link.pick_record_file({}, ["Hero"], "role") == "",
    )

    print("\n.bio argument parsing")
    check(".bio r -> current role", handlers._parse_bio_args(["r"]) == ("role", ""))
    check(".bio role -> current role", handlers._parse_bio_args(["role"]) == ("role", ""))
    check(".bio p -> current persona", handlers._parse_bio_args(["p"]) == ("persona", ""))
    check(
        ".bio persona -> current persona",
        handlers._parse_bio_args(["persona"]) == ("persona", ""),
    )
    check(".bio 2 p -> persona 2", handlers._parse_bio_args(["2", "p"]) == ("persona", "2"))
    check(
        ".bio Alice r -> role Alice",
        handlers._parse_bio_args(["Alice", "r"]) == ("role", "Alice"),
    )
    check(
        ".bio role 3 -> role 3",
        handlers._parse_bio_args(["role", "3"]) == ("role", "3"),
    )
    check(
        "missing type parameter rejected",
        handlers._parse_bio_args(["Alice"]) == (None, None),
    )


def make_bot():
    return types.SimpleNamespace(
        current_role=ROLE_STEM,
        current_persona=PERSONA_STEM,
    )


async def run():
    test_helpers()

    print("\n.bio command")
    with tempfile.TemporaryDirectory(prefix="vividbio_") as tmp:
        tmp_dir = Path(tmp)
        roles_dir = tmp_dir / "roles"
        personas_dir = tmp_dir / "personas"
        roles_dir.mkdir()
        personas_dir.mkdir()
        (roles_dir / f"{ROLE_STEM}.md").write_text(
            "Name: Alice Vance\nOccupation: Designer\n", encoding="utf-8"
        )
        (roles_dir / "Local-Role.md").write_text(
            "Name: Local Role\nOccupation: Tester\n", encoding="utf-8"
        )
        (personas_dir / f"{PERSONA_STEM}.md").write_text(
            "Name: Evan Lindqvist\nOccupation: Developer\n", encoding="utf-8"
        )

        sent = []
        opened = []
        open_box = [True]
        files_box = [pack_files()]
        bot_box = [make_bot()]

        async def fake_fetch(gist_id):
            return files_box[0]

        def fake_open(url, new=0, autoraise=True):
            opened.append(url)
            return open_box[0]

        async def fake_reply(update, text, is_command=True, bot=None):
            sent.append(text)

        async def run_bio(args, bot=None):
            sent.clear()
            opened.clear()
            if bot is not None:
                bot_box[0] = bot
            update = types.SimpleNamespace(
                effective_user=types.SimpleNamespace(id=42)
            )
            context = types.SimpleNamespace(args=list(args))
            await handlers.bio_command(update, context)
            return (sent[-1] if sent else ""), list(opened)

        with mock.patch.object(handlers, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(handlers, "CHAT_PERSONAS_DIR", personas_dir), \
                mock.patch.object(handlers, "get_telegram_user_id", return_value=42), \
                mock.patch.object(
                    handlers, "get_bot", lambda context, update: bot_box[0]
                ), \
                mock.patch.object(handlers, "reply_and_log", fake_reply), \
                mock.patch.object(bio_link, "fetch_gist_files", fake_fetch), \
                mock.patch.object(bio_link.webbrowser, "open", fake_open):
            # Current role -> role record deep link.
            bot_box[0] = make_bot()
            msg, urls = await run_bio(["r"])
            expected_role = (
                f"https://gist.github.com/{GIST_ID}#file-character_alice-vance-md"
            )
            check("`.bio r` opens role record", urls == [expected_role], str(urls))
            check("`.bio r` reports role name", "Role: Alice-Vance" in msg, msg)
            check(
                "`.bio r` lists the matched record",
                "Record: `Character_Alice-Vance.md`" in msg,
                msg,
            )
            check("`.bio r` includes link", expected_role in msg, msg)
            check("`.bio r` reports browser opened", "Opened in your browser." in msg, msg)

            # Current persona -> persona record deep link.
            msg, urls = await run_bio(["p"])
            expected_persona = (
                f"https://gist.github.com/{GIST_ID}#file-character_evan-lindqvist-md"
            )
            check("`.bio p` opens persona record", urls == [expected_persona], str(urls))
            check("`.bio p` reports persona name", "Persona: Evan-Lindqvist" in msg, msg)
            check(
                "`.bio p` picks the persona record, not the role",
                "Character_Evan-Lindqvist.md" in msg,
                msg,
            )

            # Target by index with the type as second parameter.
            msg, urls = await run_bio(["1", "r"])
            check("`.bio 1 r` opens role 1", urls == [expected_role], str(urls))
            msg, urls = await run_bio(["role", "1"])
            check("`.bio role 1` opens role 1", urls == [expected_role], str(urls))
            msg, urls = await run_bio(["Evan", "p"])
            check("`.bio Evan p` opens persona", urls == [expected_persona], str(urls))

            # Local-only role: no gist to open.
            msg, urls = await run_bio(["Local", "r"])
            check("local role does not open a browser", urls == [], str(urls))
            check("local role explains no gist", "no gist record" in msg, msg)

            # Missing type parameter is an error (the second parameter is required).
            msg, urls = await run_bio(["Alice"])
            check("missing type makes no browser call", urls == [], str(urls))
            check("missing type shows error", "needs a type parameter" in msg, msg)
            check("missing type shows usage", "Usage:" in msg, msg)
            msg, urls = await run_bio([])
            check("no args shows usage", "Usage:" in msg and urls == [], msg)

            # Unknown target and no active definition.
            msg, urls = await run_bio(["Nobody", "r"])
            check("unknown role reported", "not found" in msg and urls == [], msg)
            no_role_bot = types.SimpleNamespace(
                current_role="", current_persona=PERSONA_STEM
            )
            msg, urls = await run_bio(["r"], bot=no_role_bot)
            check("no active role reported", "No active role" in msg and urls == [], msg)

            # Browser failure still returns the link.
            open_box[0] = False
            msg, urls = await run_bio(["r"], bot=make_bot())
            check("browser failure still builds link", urls == [expected_role], str(urls))
            check(
                "browser failure explained",
                "Could not open a browser automatically" in msg,
                msg,
            )
            open_box[0] = True

            # Legacy single-file gist deep link.
            files_box[0] = {
                "GOCHATAPPROLETAG_Alice-Vance.txt": {
                    "content": "You are Alice.",
                    "truncated": False,
                }
            }
            msg, urls = await run_bio(["r"])
            expected_legacy = (
                f"https://gist.github.com/{GIST_ID}"
                "#file-gochatapproletag_alice-vance-txt"
            )
            check("legacy gist deep link", urls == [expected_legacy], str(urls))

            # Failed gist lookup falls back to the plain gist page.
            files_box[0] = {}
            msg, urls = await run_bio(["r"])
            check(
                "failed lookup falls back to plain gist URL",
                urls == [f"https://gist.github.com/{GIST_ID}"],
                str(urls),
            )
            check("fallback omits Record line", "Record:" not in msg, msg)

        # resolve_record_file swallows network errors.
        async def broken_fetch(gist_id):
            raise RuntimeError("offline")

        with mock.patch.object(bio_link, "fetch_gist_files", broken_fetch):
            resolved = await bio_link.resolve_record_file(GIST_ID, ["Alice"], "role")
        check("resolve_record_file handles fetch errors", resolved == "", resolved)

    print("\nregistration")
    check(
        "bio is in LAZY_COMMAND_MAP",
        handlers.LAZY_COMMAND_MAP.get("bio") is handlers.bio_command,
    )
    registered = []

    class FakeApp:
        def add_handler(self, handler, *args, **kwargs):
            registered.append(handler)

    handlers.setup_handlers(FakeApp())
    names = {
        str(command).lstrip(".").lower()
        for handler in registered
        for command in (getattr(handler, "commands", ()) or ())
    }
    check("bio registered in setup_handlers", "bio" in names, str(sorted(names)))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

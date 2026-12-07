"""
Regression test: character gists (GOCHATAPPCHARACTERTAG_*) install either as a
role or as a persona from browser.html, and are saved as Markdown.

Covers:
  * ``_store_definition`` accepts a character gist for both install targets and
    keeps reporting where the gist really came from
  * ``_install_role_from_store`` writes ``<name>!<gist_id>.md`` plus the
    ``+opening_scene.md`` sidecar into chats/roles/ - never chats/personas/
  * ``_install_persona_from_store`` writes the definition and image into
    chats/personas/ but not the role's opening-scene sidecar
  * role and persona gists install as themselves only: asking for the other
    target fails with a clear message
  * an empty character file fails instead of writing an empty definition
  * ``_installed_entries`` reports the installed character for both targets
  * uninstall removes the ``.md`` definition, its images and the opening scene
    sidecar, and leaves the other target's copy alone

Everything runs against temporary directories with the gist fetch mocked, so no
network or real store data is touched.

Run:  python testing/test_install_character.py
"""

import asyncio
import sys
import tempfile
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as web_server  # noqa: E402

PASS = 0
FAIL = 0

GIST_ID = "0123456789abcdef0123456789abcdef"
CHAR_NAME = "Mira_Vale"
FULL_NAME = f"{CHAR_NAME}!{GIST_ID}"
CHAR_TAG = f"{web_server.CHARACTER_TAG_PREFIX}{CHAR_NAME}.md"
ROLE_TAG = f"{web_server.ROLE_TAG_PREFIX}Aria.txt"
PERSONA_TAG = f"{web_server.PERSONA_TAG_PREFIX}Mikey_T.txt"
PERSONA_SUMMARY = f"{web_server.PERSONA_TAG_PREFIX}Mikey_T_summary.txt"

CHARACTER_TEXT = (
    "# Mira Vale\n\nA homicide detective who never sleeps and never explains "
    "why she already knows the answer."
)
OPENING_SCENE = "Rain hammers the morgue windows.\n\n---\n\nMira arrives early."
CLEAN_SCENE = "Rain hammers the morgue windows."


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def make_gist(files: dict) -> dict:
    """Build the /gists/<id> JSON shape the installer reads."""
    return {"files": {name: {"content": body} for name, body in files.items()}}


async def install(gist: dict, install_as: str, roles_dir: Path,
                  personas_dir: Path) -> dict:
    """Run a store install with the gist fetch and the store dirs patched."""

    async def fake_fetch_gist(session, gist_id):
        return gist

    async def fake_read_gist_file(session, file_info):
        return file_info.get("content", "")

    installer = (
        web_server._install_role_from_store if install_as == "role"
        else web_server._install_persona_from_store
    )
    with mock.patch.object(web_server, "CHAT_ROLES_DIR", roles_dir), \
            mock.patch.object(web_server, "CHAT_PERSONAS_DIR", personas_dir), \
            mock.patch.object(web_server, "_fetch_gist", fake_fetch_gist), \
            mock.patch.object(web_server, "_read_gist_file", fake_read_gist_file):
        return await installer(GIST_ID)


async def run():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        roles_dir = tmp_dir / "roles"
        personas_dir = tmp_dir / "personas"

        print("\n_store_definition")
        character_files = {CHAR_TAG: {}, "opening_scene.md": {}}
        check("character gist accepted as a role",
              web_server._store_definition(character_files, "role")
              == (CHAR_TAG, "character"),
              str(web_server._store_definition(character_files, "role")))
        check("character gist accepted as a persona",
              web_server._store_definition(character_files, "persona")
              == (CHAR_TAG, "character"))
        check("role gist installed as a role",
              web_server._store_definition({ROLE_TAG: {}}, "role")
              == (ROLE_TAG, "role"))
        check("persona gist installed as a persona",
              web_server._store_definition({PERSONA_TAG: {}}, "persona")
              == (PERSONA_TAG, "persona"))
        check("persona summary is never the definition",
              web_server._store_definition(
                  {PERSONA_SUMMARY: {}, PERSONA_TAG: {}}, "persona"
              ) == (PERSONA_TAG, "persona"))
        try:
            web_server._store_definition({ROLE_TAG: {}}, "persona")
        except RuntimeError as exc:
            check("role gist rejected for the persona target",
                  web_server.CHARACTER_TAG_PREFIX in str(exc), str(exc))
        else:
            check("role gist rejected for the persona target", False, "no error")
        try:
            web_server._store_definition({PERSONA_TAG: {}}, "role")
        except RuntimeError as exc:
            check("persona gist rejected for the role target",
                  web_server.CHARACTER_TAG_PREFIX in str(exc), str(exc))
        else:
            check("persona gist rejected for the role target", False, "no error")

        char_gist = make_gist({
            CHAR_TAG: CHARACTER_TEXT,
            "opening_scene.md": OPENING_SCENE,
        })

        print("\ninstall a character as a role")
        result = await install(char_gist, "role", roles_dir, personas_dir)
        role_md = roles_dir / f"{FULL_NAME}.md"
        role_scene = roles_dir / f"{FULL_NAME}+opening_scene.md"
        check("writes <name>!<gist>.md", role_md.exists(),
              str([p.name for p in roles_dir.iterdir()])
              if roles_dir.exists() else "roles dir missing")
        check("character text preserved",
              role_md.exists()
              and role_md.read_text(encoding="utf-8") == CHARACTER_TEXT)
        check("no legacy .txt copy",
              not (roles_dir / f"{FULL_NAME}.txt").exists())
        check("writes +opening_scene.md", role_scene.exists(),
              str([p.name for p in roles_dir.iterdir()]))
        check("scene summary after --- trimmed",
              role_scene.exists()
              and role_scene.read_text(encoding="utf-8") == CLEAN_SCENE)
        check("nothing lands in chats/personas",
              not personas_dir.exists() or not any(personas_dir.iterdir()))
        check("result reports the install target",
              result.get("kind") == "role", str(result))
        check("result reports the gist type",
              result.get("item_type") == "character", str(result))
        check("result returns the sanitized name",
              result.get("role") == CHAR_NAME and result.get("name") == FULL_NAME,
              str(result))
        check("result lists the written files",
              f"chats/roles/{FULL_NAME}.md" in result.get("files", []), str(result))

        print("\ninstall the same character as a persona")
        result = await install(char_gist, "persona", roles_dir, personas_dir)
        persona_md = personas_dir / f"{FULL_NAME}.md"
        check("writes <name>!<gist>.md", persona_md.exists(),
              str([p.name for p in personas_dir.iterdir()]))
        check("character text preserved",
              persona_md.exists()
              and persona_md.read_text(encoding="utf-8") == CHARACTER_TEXT)
        check("does not install the role opening scene for a persona",
              not (personas_dir / f"{FULL_NAME}+opening_scene.md").exists())
        check("role copy is untouched",
              role_md.exists() and role_scene.exists())
        check("result reports the persona target",
              result.get("kind") == "persona"
              and result.get("item_type") == "character", str(result))
        check("result returns the sanitized persona name",
              result.get("persona") == CHAR_NAME, str(result))

        print("\nrole/persona gists stay single-target")
        role_gist = make_gist({ROLE_TAG: "Aria is a knight."})
        try:
            await install(role_gist, "persona", roles_dir, personas_dir)
        except RuntimeError as exc:
            check("role gist cannot install as a persona",
                  web_server.CHARACTER_TAG_PREFIX in str(exc), str(exc))
        else:
            check("role gist cannot install as a persona", False, "no error")
        persona_gist = make_gist({
            PERSONA_SUMMARY: "Blue eyes.",
            PERSONA_TAG: "Mikey T is shy.",
        })
        try:
            await install(persona_gist, "role", roles_dir, personas_dir)
        except RuntimeError as exc:
            check("persona gist cannot install as a role",
                  web_server.CHARACTER_TAG_PREFIX in str(exc), str(exc))
        else:
            check("persona gist cannot install as a role", False, "no error")
        check("rejected installs wrote nothing",
              not any(roles_dir.glob("Aria*"))
              and not any(personas_dir.glob("Mikey*")),
              str([p.name for p in roles_dir.iterdir()]))

        print("\nempty character file")
        empty_gist = make_gist({CHAR_TAG: "   \n"})
        empty_roles = tmp_dir / "roles_empty"
        try:
            await install(empty_gist, "role", empty_roles, personas_dir)
        except RuntimeError as exc:
            check("reports an empty character",
                  "character" in str(exc).lower(), str(exc))
        else:
            check("reports an empty character", False, "no error")
        check("writes nothing",
              not empty_roles.exists() or not any(empty_roles.iterdir()))

        print("\n_installed_entries")
        # Images/sidecars the installer would download from thumb.md are created
        # by hand here, so the test does not need a network session.
        (roles_dir / f"{FULL_NAME}.png").write_bytes(b"png")
        (roles_dir / f"{FULL_NAME}_1.png").write_bytes(b"png")
        (personas_dir / f"{FULL_NAME}.png").write_bytes(b"png")
        stories_dir = tmp_dir / "stories"
        stories_dir.mkdir(exist_ok=True)
        context_dir = tmp_dir / "context"
        context_dir.mkdir(exist_ok=True)
        (context_dir / f"{FULL_NAME}.txt").write_text("history", encoding="utf-8")
        config_dir = tmp_dir / "config"
        config_dir.mkdir(exist_ok=True)
        (config_dir / f"{FULL_NAME}.status").write_text("{}", encoding="utf-8")
        with mock.patch.object(web_server, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(web_server, "CHAT_PERSONAS_DIR", personas_dir), \
                mock.patch.object(web_server, "STORIES_DIR", stories_dir):
            entries = web_server._installed_entries()
        kinds = sorted(e["kind"] for e in entries
                       if e["gist_id"] == GIST_ID and e["name"] == CHAR_NAME)
        check("installed list reports both targets",
              kinds == ["persona", "role"], str(kinds))
        check("installed entries point at the .md files",
              all(str(e["file"]).endswith(".md") for e in entries
                  if e["gist_id"] == GIST_ID), str(entries))

        print("\nuninstall")
        with mock.patch.object(web_server, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(web_server, "CHAT_PERSONAS_DIR", personas_dir), \
                mock.patch.object(web_server, "CHAT_CONTEXT_DIR", context_dir), \
                mock.patch.object(web_server, "CHAT_CONFIG_DIR", config_dir), \
                mock.patch.object(web_server, "BASE_DIR", tmp_dir):
            removed_role = web_server._uninstall_role(GIST_ID)
            role_left = sorted(p.name for p in roles_dir.iterdir())
            persona_left = sorted(p.name for p in personas_dir.iterdir())
            removed_persona = web_server._uninstall_persona(GIST_ID)
            persona_left_after = sorted(p.name for p in personas_dir.iterdir())

        check("role uninstall drops the definition, scene and images",
              not any(name.startswith(CHAR_NAME) for name in role_left),
              str(role_left))
        check("role uninstall leaves the persona copy alone",
              persona_left == sorted([
                  f"{FULL_NAME}.md", f"{FULL_NAME}.png",
              ]), str(persona_left))
        check("role uninstall reports what it deleted",
              any(path.endswith(f"{FULL_NAME}.md") for path in removed_role)
              and any(path.endswith(f"{FULL_NAME}+opening_scene.md")
                      for path in removed_role),
              str(removed_role))
        check("role uninstall clears context and status",
              not (context_dir / f"{FULL_NAME}.txt").exists()
              and not (config_dir / f"{FULL_NAME}.status").exists())
        check("persona uninstall clears chats/personas",
              persona_left_after == [], str(persona_left_after))
        check("persona uninstall reports what it deleted",
              any(path.endswith(f"{FULL_NAME}.md") for path in removed_persona),
              str(removed_persona))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

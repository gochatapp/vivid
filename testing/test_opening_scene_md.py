"""
Regression test: role opening scenes travel as ``opening_scene.md``, not ``.txt``.

Covers:
  * ``.install`` (``_install_role_from_gist``) writes
    ``<role>!<gist>+opening_scene.md``
  * legacy gists that only carry ``opening_scene.txt`` still install
  * ``/browser`` (``_install_role_from_store``, used by web/browser.html) writes
    the ``.md`` sidecar and prefers ``opening_scene.md`` when both exist
  * ``get_opening_scene()`` reads ``.md`` and falls back to the legacy ``.txt``

Everything runs against temporary directories, so no network or real role data
is touched.

Run:  python testing/test_opening_scene_md.py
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

import system.content as content  # noqa: E402
import system.handlers as handlers  # noqa: E402
import system.web_server as web_server  # noqa: E402


PASS = 0
FAIL = 0
GIST_ID = "0123456789abcdef0123456789abcdef"


class StubStatusMessage:
    """Minimal stand-in for the Telegram status message."""

    def __init__(self):
        self.text = ""

    async def edit_text(self, text):
        self.text = text


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def make_gist_dir(root: Path, opening_files: dict) -> Path:
    """Write a role tag plus the given opening scene files; return the folder."""
    root.mkdir(parents=True, exist_ok=True)
    tag = root / "GOCHATAPPROLETAG_aria.txt"
    tag.write_text("You are Aria, a test role.", encoding="utf-8")
    for filename, body in opening_files.items():
        (root / filename).write_text(body, encoding="utf-8")
    return root



async def run():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        roles_dir = tmp_dir / "roles"
        roles_dir.mkdir()

        print("\n.install: gist publishes opening_scene.md")
        gist_root = make_gist_dir(
            tmp_dir / "gist_md", {"opening_scene.md": "The tavern is loud."}
        )
        with mock.patch.object(handlers, "CHAT_ROLES_DIR", roles_dir):
            await handlers._install_role_from_gist(
                GIST_ID, gist_root, gist_root / "GOCHATAPPROLETAG_aria.txt",
                StubStatusMessage(),
            )
        sidecar_md = roles_dir / f"aria!{GIST_ID}+opening_scene.md"
        sidecar_txt = roles_dir / f"aria!{GIST_ID}+opening_scene.txt"
        check("writes +opening_scene.md", sidecar_md.exists(),
              str([p.name for p in roles_dir.iterdir()]))
        check("no +opening_scene.txt", not sidecar_txt.exists())
        check("content preserved",
              sidecar_md.exists()
              and sidecar_md.read_text(encoding="utf-8") == "The tavern is loud.")

        print("\n.install: legacy gist with opening_scene.txt still installs")
        legacy_root = make_gist_dir(
            tmp_dir / "gist_txt", {"opening_scene.txt": "Legacy scene text."}
        )
        with mock.patch.object(handlers, "CHAT_ROLES_DIR", roles_dir):
            await handlers._install_role_from_gist(
                GIST_ID, legacy_root, legacy_root / "GOCHATAPPROLETAG_aria.txt",
                StubStatusMessage(),
            )
        check("legacy text saved under the .md name",
              sidecar_md.exists()
              and sidecar_md.read_text(encoding="utf-8") == "Legacy scene text.")
        check("still no +opening_scene.txt", not sidecar_txt.exists())

        print("\nget_opening_scene")
        with mock.patch.object(content, "CHAT_ROLES_DIR", roles_dir):
            check("reads the .md sidecar",
                  content.get_opening_scene(f"aria!{GIST_ID}") == "Legacy scene text.")
        (roles_dir / "old!abc+opening_scene.txt").write_text(
            "Old text scene.", encoding="utf-8"
        )
        with mock.patch.object(content, "CHAT_ROLES_DIR", roles_dir):
            check("falls back to the legacy .txt sidecar",
                  content.get_opening_scene("old!abc") == "Old text scene.")
            check("missing sidecar -> empty string",
                  content.get_opening_scene("nope") == "")

    print("\nbrowser.html store install (/api/store/install)")
    with tempfile.TemporaryDirectory() as tmp:
        roles_dir = Path(tmp)
        gist = {
            "files": {
                "GOCHATAPPROLETAG_store_role.txt": {"content": "Store role body."},
                "opening_scene.md": {"content": "New markdown scene."},
                "opening_scene.txt": {"content": "Old text scene."},
            }
        }

        async def fake_fetch_gist(session, gist_id):
            return gist

        async def fake_read_gist_file(session, file_info):
            return file_info.get("content", "")

        with mock.patch.object(web_server, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(web_server, "_fetch_gist", fake_fetch_gist), \
                mock.patch.object(web_server, "_read_gist_file", fake_read_gist_file):
            result = await web_server._install_role_from_store(GIST_ID)

        sidecar = roles_dir / f"store_role!{GIST_ID}+opening_scene.md"
        old_sidecar = roles_dir / f"store_role!{GIST_ID}+opening_scene.txt"
        check("install succeeded",
              result.get("name") == f"store_role!{GIST_ID}", str(result))
        check("writes +opening_scene.md", sidecar.exists(),
              str([p.name for p in roles_dir.iterdir()]))
        check("prefers opening_scene.md over the legacy .txt",
              sidecar.exists()
              and sidecar.read_text(encoding="utf-8") == "New markdown scene.")
        check("no +opening_scene.txt", not old_sidecar.exists())
        check("response lists the .md sidecar",
              any(f.endswith("+opening_scene.md") for f in result.get("files", [])),
              str(result.get("files")))

    print("\nbrowser.html store install: legacy-only gist")
    with tempfile.TemporaryDirectory() as tmp:
        roles_dir = Path(tmp)
        legacy_gist = {
            "files": {
                "GOCHATAPPROLETAG_old_role.txt": {"content": "Old role body."},
                "opening_scene.txt": {"content": "Installed from a legacy gist."},
            }
        }

        async def fake_fetch_legacy(session, gist_id):
            return legacy_gist

        async def fake_read_legacy(session, file_info):
            return file_info.get("content", "")

        with mock.patch.object(web_server, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(web_server, "_fetch_gist", fake_fetch_legacy), \
                mock.patch.object(web_server, "_read_gist_file", fake_read_legacy):
            await web_server._install_role_from_store(GIST_ID)

        legacy_sidecar = roles_dir / f"old_role!{GIST_ID}+opening_scene.md"
        check("legacy .txt installed as .md",
              legacy_sidecar.exists()
              and legacy_sidecar.read_text(encoding="utf-8")
              == "Installed from a legacy gist.")

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)


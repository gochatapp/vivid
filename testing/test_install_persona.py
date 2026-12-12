"""
Regression test: ``.install`` recognises persona gists and installs them into
chats/personas/ in the same format browser.html uses.

Covers:
  * ``_detect_gist_tag`` finds GOCHATAPPPERSONATAG_* and ignores the
    ``*_summary.txt`` blurb persona gists ship next to the real file
  * a plain ``.install <link>`` is story-only: persona and role gists are
    refused with a pointer at ``.install persona`` / ``.install role``
  * ``.install persona <link>`` routes the gist to the store installer used by
    browser.html, which writes ``<name>!<gist_id>.txt`` plus
    ``<name>!<gist_id>.png`` (image taken from thumb.md) into
    ``CHAT_PERSONAS_DIR`` - never chats/roles/
  * the chat-side ``_install_persona_from_gist`` writes the same files
  * opening scenes are not installed with personas
  * persona names are sanitised exactly like web_server._sanitize_role_name
  * an empty persona file fails with a clear message
  * the chat installer and browser.html's ``_install_persona_from_store`` write
    identical files for the same gist

Everything runs against temporary directories with urllib mocked, so no network
or real persona data is touched.

Run:  python testing/test_install_persona.py
"""

import asyncio
import io
import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.handlers as handlers  # noqa: E402
import system.web_server as web_server  # noqa: E402

PASS = 0
FAIL = 0

# Mirrors gist https://gist.github.com/CharacterXIFan/a99a57834224109d5a8ee91a02010687
GIST_ID = "a99a57834224109d5a8ee91a02010687"
PERSONA_NAME = "Mikey_T"
TAG_FILE = f"{handlers.PERSONA_TAG_PREFIX}{PERSONA_NAME}.txt"
SUMMARY_FILE = f"{handlers.PERSONA_TAG_PREFIX}{PERSONA_NAME}_summary.txt"
IMAGE_URL = "https://i.ibb.co/LD4rd1dv/image.png"
PNG_BYTES = b"\x89PNG\r\n\x1a\n-fake-persona-image"

PERSONA_TEXT = (
    "Mikey T (Michael) is a striking contradiction: a man who possesses the "
    "physical presence of a model and the heart of a timid wallflower."
)
SUMMARY_TEXT = "Strikingly handsome with an athletic build and blue eyes."
THUMB_TEXT = f'<img width="450" height="450" alt="image" src="{IMAGE_URL}" />'


class StubStatusMessage:
    """Minimal stand-in for the Telegram status message."""

    def __init__(self):
        self.text = ""

    async def edit_text(self, text):
        self.text = text


class StubMessage:
    """Minimal stand-in for update.message (reply_text returns the status)."""

    def __init__(self):
        self.text = ""
        self.status = None

    async def reply_text(self, text, **kwargs):
        self.text = text
        self.status = StubStatusMessage()
        return self.status


class StubUpdate:
    """Minimal stand-in for a Telegram Update."""

    def __init__(self, user_id):
        self.effective_user = mock.Mock()
        self.effective_user.id = user_id
        self.message = StubMessage()


class StubContext:
    """Minimal stand-in for ContextTypes.DEFAULT_TYPE."""

    def __init__(self, args):
        self.args = args


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def make_gist_dir(root: Path, extra_files=None) -> Path:
    """Write a persona gist folder (tag + summary + thumb) and return it."""
    root.mkdir(parents=True, exist_ok=True)
    (root / TAG_FILE).write_text(PERSONA_TEXT, encoding="utf-8")
    (root / SUMMARY_FILE).write_text(SUMMARY_TEXT, encoding="utf-8")
    (root / "image_prompt.md").write_text("portrait of a shy man", encoding="utf-8")
    (root / "thumb.md").write_text(THUMB_TEXT, encoding="utf-8")
    for filename, body in (extra_files or {}).items():
        (root / filename).write_text(body, encoding="utf-8")
    return root


class UrlOpenRecorder:
    """Serve gist JSON for api.github.com and fake image bytes otherwise."""

    def __init__(self, api_payload=None):
        self.urls = []
        self.api_payload = api_payload or {}

    def __call__(self, request, timeout=None, **kwargs):
        url = getattr(request, "full_url", None) or str(request)
        self.urls.append(url)
        if "api.github.com" in url:
            return io.BytesIO(json.dumps(self.api_payload).encode("utf-8"))
        return io.BytesIO(PNG_BYTES)


def make_api_payload(gist_root: Path) -> dict:
    """Build the GitHub /gists/<id> JSON for the files in gist_root."""
    files = {}
    for path in sorted(gist_root.rglob("*")):
        if path.is_file():
            name = path.relative_to(gist_root).as_posix()
            files[name] = {
                "filename": name,
                "raw_url": (
                    f"https://gist.githubusercontent.com/tester/{GIST_ID}/raw/{name}"
                ),
                "truncated": False,
            }
    return {"id": GIST_ID, "files": files}


def make_fake_urlretrieve(gist_root: Path):
    """Copy gist files from gist_root instead of hitting raw.githubusercontent."""

    def fake_urlretrieve(url, filename=None, *args, **kwargs):
        name = url.rsplit("/", 1)[-1]
        target = Path(filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        source = gist_root / name
        target.write_bytes(source.read_bytes() if source.exists() else b"")
        return str(target), None

    return fake_urlretrieve


async def run():
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)

        print("\n_detect_gist_tag")
        check(
            "persona gist detected",
            handlers._detect_gist_tag([TAG_FILE]) == (None, None, TAG_FILE),
            str(handlers._detect_gist_tag([TAG_FILE])),
        )
        check(
            "summary skipped even when listed first",
            handlers._detect_gist_tag([SUMMARY_FILE, TAG_FILE])
            == (None, None, TAG_FILE),
            str(handlers._detect_gist_tag([SUMMARY_FILE, TAG_FILE])),
        )
        check(
            "summary-only gist is not a persona",
            handlers._detect_gist_tag([SUMMARY_FILE]) == (None, None, None),
            str(handlers._detect_gist_tag([SUMMARY_FILE])),
        )
        check(
            "role gist still detected",
            handlers._detect_gist_tag(["GOCHATAPPROLETAG_aria.txt"])
            == ("GOCHATAPPROLETAG_aria.txt", None, None),
        )
        check(
            "story gist still detected",
            handlers._detect_gist_tag(["GOCHATAPPSTORYTAG_Story.md"])
            == (None, "GOCHATAPPSTORYTAG_Story.md", None),
        )

        print("\n.install: character target is required")
        character_files = {
            f"{handlers.CHARACTER_TAG_PREFIX}Mira.md": {
                "filename": f"{handlers.CHARACTER_TAG_PREFIX}Mira.md",
                "raw_url": "https://example.com/character.md",
            }
        }
        character_api = {"files": character_files}
        update = StubUpdate(handlers.get_telegram_user_id())
        with mock.patch.object(
            handlers.urllib.request,
            "urlopen",
            return_value=io.BytesIO(json.dumps(character_api).encode("utf-8")),
        ):
            await handlers.install_command(update, StubContext([GIST_ID]))
        status_text = update.message.status.text if update.message.status else ""
        check("unqualified character install reports target usage",
              f".install role {GIST_ID}" in status_text
              and f".install persona {GIST_ID}" in status_text,
              status_text)

        print("\n.install: explicit character targets")
        for target in ("role", "persona"):
            calls = []

            async def fake_store_install(gist_id):
                calls.append(gist_id)
                return {
                    "item_type": "character",
                    "name": f"Mira!{gist_id}",
                }

            update = StubUpdate(handlers.get_telegram_user_id())
            with mock.patch.object(
                web_server,
                f"_install_{target}_from_store",
                fake_store_install,
            ):
                await handlers.install_command(
                    update, StubContext([target, GIST_ID])
                )
            status_text = update.message.status.text if update.message.status else ""
            check(f".install {target} routes character gist",
                  calls == [GIST_ID]
                  and f"installed as {target}" in status_text,
                  f"calls={calls}, status={status_text}")

        print("\n_sanitize_persona_name")
        check("spaces become underscores",
              handlers._sanitize_persona_name("Mikey T") == "Mikey_T")
        check("punctuation is dropped",
              handlers._sanitize_persona_name("Mikey  T!!") == "Mikey_T")
        check("empty name falls back",
              handlers._sanitize_persona_name(" ") == "persona")

        print("\n.install: plain install is story-only")
        gist_root = make_gist_dir(tmp_dir / "gist_persona")
        personas_dir = tmp_dir / "personas"
        roles_dir = tmp_dir / "roles"
        roles_dir.mkdir()
        recorder = UrlOpenRecorder(make_api_payload(gist_root))
        update = StubUpdate(handlers.get_telegram_user_id())
        with mock.patch.object(handlers, "CHAT_PERSONAS_DIR", personas_dir), \
                mock.patch.object(handlers, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(handlers.urllib.request, "urlopen", recorder), \
                mock.patch.object(handlers.urllib.request, "urlretrieve",
                                  make_fake_urlretrieve(gist_root)):
            await handlers.install_command(update, StubContext([GIST_ID]))
        status_text = update.message.status.text if update.message.status else ""
        check("plain .install refuses a persona gist",
              f".install persona {GIST_ID}" in status_text, status_text)
        check("refused persona install writes nothing",
              not personas_dir.exists()
              and not any(roles_dir.iterdir()),
              str([p.name for p in personas_dir.iterdir()])
              if personas_dir.exists() else "")

        role_tag = "GOCHATAPPROLETAG_Aria.txt"
        role_recorder = UrlOpenRecorder({
            "files": {
                role_tag: {
                    "filename": role_tag,
                    "raw_url": (
                        f"https://gist.githubusercontent.com/tester/{GIST_ID}"
                        f"/raw/{role_tag}"
                    ),
                }
            }
        })
        update = StubUpdate(handlers.get_telegram_user_id())
        with mock.patch.object(handlers.urllib.request, "urlopen", role_recorder):
            await handlers.install_command(update, StubContext([GIST_ID]))
        status_text = update.message.status.text if update.message.status else ""
        check("plain .install refuses a role gist",
              f".install role {GIST_ID}" in status_text, status_text)

        print("\n_install_persona_from_gist: persona file layout")
        status = StubStatusMessage()
        with mock.patch.object(handlers, "CHAT_PERSONAS_DIR", personas_dir), \
                mock.patch.object(handlers, "CHAT_ROLES_DIR", roles_dir), \
                mock.patch.object(handlers.urllib.request, "urlopen", recorder), \
                mock.patch.object(handlers.urllib.request, "urlretrieve",
                                  make_fake_urlretrieve(gist_root)):
            await handlers._install_persona_from_gist(
                GIST_ID, gist_root, gist_root / TAG_FILE, status,
            )

        persona_txt = personas_dir / f"{PERSONA_NAME}!{GIST_ID}.txt"
        persona_png = personas_dir / f"{PERSONA_NAME}!{GIST_ID}.png"
        summary_txt = personas_dir / f"{PERSONA_NAME}_summary!{GIST_ID}.txt"
        status_text = status.text
        check("writes <name>!<gist>.txt", persona_txt.exists(),
              str([p.name for p in personas_dir.iterdir()])
              if personas_dir.exists() else "personas dir missing")
        check("persona text preserved",
              persona_txt.exists()
              and persona_txt.read_text(encoding="utf-8") == PERSONA_TEXT)
        check("writes <name>!<gist>.png from thumb.md", persona_png.exists(),
              str([p.name for p in personas_dir.iterdir()]))
        check("image bytes downloaded",
              persona_png.exists() and persona_png.read_bytes() == PNG_BYTES)
        check("summary not installed as a persona", not summary_txt.exists())
        check("nothing installed into chats/roles", not any(roles_dir.iterdir()))
        check("status confirms the install",
              "Persona installed" in status_text
              and f"{PERSONA_NAME}!{GIST_ID}" in status_text,
              status_text)
        check("status points at `.persona`", "`.persona`" in status_text, status_text)

        print("\n.install: persona ignores opening scene")
        scene_root = make_gist_dir(
            tmp_dir / "gist_scene",
            {"opening_scene.md": "The gym is empty.\n\n---\n\nA short summary."},
        )
        scene_dir = tmp_dir / "personas_scene"
        with mock.patch.object(handlers, "CHAT_PERSONAS_DIR", scene_dir):
            await handlers._install_persona_from_gist(
                GIST_ID, scene_root, scene_root / TAG_FILE, StubStatusMessage(),
            )
        sidecar = scene_dir / f"{PERSONA_NAME}!{GIST_ID}+opening_scene.md"
        check("does not write +opening_scene.md", not sidecar.exists(),
              str([p.name for p in scene_dir.iterdir()]))

        print("\n.install: extensionless thumb falls back to .jpg")
        jpg_root = make_gist_dir(tmp_dir / "gist_jpg")
        (jpg_root / "thumb.md").write_text(
            '<img src="https://example.com/image" />', encoding="utf-8"
        )
        jpg_dir = tmp_dir / "personas_jpg"
        with mock.patch.object(handlers, "CHAT_PERSONAS_DIR", jpg_dir), \
                mock.patch.object(handlers.urllib.request, "urlopen", UrlOpenRecorder()):
            await handlers._install_persona_from_gist(
                GIST_ID, jpg_root, jpg_root / TAG_FILE, StubStatusMessage(),
            )
        check("saved as .jpg", (jpg_dir / f"{PERSONA_NAME}!{GIST_ID}.jpg").exists(),
              str([p.name for p in jpg_dir.iterdir()]))

        print("\n.install: empty persona file")
        empty_root = tmp_dir / "gist_empty"
        empty_root.mkdir()
        (empty_root / TAG_FILE).write_text("   \n", encoding="utf-8")
        empty_dir = tmp_dir / "personas_empty"
        empty_status = StubStatusMessage()
        with mock.patch.object(handlers, "CHAT_PERSONAS_DIR", empty_dir):
            await handlers._install_persona_from_gist(
                GIST_ID, empty_root, empty_root / TAG_FILE, empty_status,
            )
        check("reports an empty persona", "empty" in empty_status.text.lower(),
              empty_status.text)
        check("writes nothing",
              not empty_dir.exists() or not any(empty_dir.iterdir()))

        print("\nbrowser.html parity (/api/store/install)")
        gist = {
            "files": {
                TAG_FILE: {"content": PERSONA_TEXT},
                SUMMARY_FILE: {"content": SUMMARY_TEXT},
                "opening_scene.md": {"content": "A quiet cafe.\n\n---\n\nSummary."},
            }
        }

        async def fake_fetch_gist(session, gist_id):
            return gist

        async def fake_read_gist_file(session, file_info):
            return file_info.get("content", "")

        browser_dir = tmp_dir / "personas_browser"
        with mock.patch.object(web_server, "CHAT_PERSONAS_DIR", browser_dir), \
                mock.patch.object(web_server, "_fetch_gist", fake_fetch_gist), \
                mock.patch.object(web_server, "_read_gist_file", fake_read_gist_file):
            result = await web_server._install_persona_from_store(GIST_ID)

        chat_dir = tmp_dir / "personas_chat"
        parity_root = make_gist_dir(
            tmp_dir / "gist_parity",
            {"opening_scene.md": "A quiet cafe.\n\n---\n\nSummary."},
        )
        (parity_root / "thumb.md").unlink()
        with mock.patch.object(handlers, "CHAT_PERSONAS_DIR", chat_dir):
            await handlers._install_persona_from_gist(
                GIST_ID, parity_root, parity_root / TAG_FILE, StubStatusMessage(),
            )

        browser_files = sorted(p.name for p in browser_dir.iterdir())
        chat_files = sorted(p.name for p in chat_dir.iterdir())
        check("browser install succeeded",
              result.get("name") == f"{PERSONA_NAME}!{GIST_ID}", str(result))
        check("same file names as browser.html", browser_files == chat_files,
              f"browser={browser_files} chat={chat_files}")
        check("same persona bytes as browser.html",
              (browser_dir / f"{PERSONA_NAME}!{GIST_ID}.txt").read_text(
                  encoding="utf-8")
              == (chat_dir / f"{PERSONA_NAME}!{GIST_ID}.txt").read_text(
                  encoding="utf-8"))
        check("browser and chat persona installs omit opening scene",
              not (browser_dir / f"{PERSONA_NAME}!{GIST_ID}+opening_scene.md").exists()
              and not (chat_dir / f"{PERSONA_NAME}!{GIST_ID}+opening_scene.md").exists())
        check("browser install also ignores the summary",
              not (browser_dir / f"{PERSONA_NAME}_summary!{GIST_ID}.txt").exists())

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

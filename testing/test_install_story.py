"""
Regression test: a plain ``.install <link>`` installs story gists.

Covers:
  * ``install_command`` recognises GOCHATAPPSTORYTAG_* and lays the gist out as
    ``stories/<name>!<gist_id>/`` with characters/, storyelements/,
    story_context/context.txt, backups/, thumb.jpg and character images
  * a gist without a story tag reports the story-only rule instead of guessing
    (role/persona/character routing lives in test_install_persona.py)

Everything runs against temporary directories with urllib mocked, so no network
or real story data is touched.

Run:  python testing/test_install_story.py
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

PASS = 0
FAIL = 0

GIST_ID = "ae5ed1170352b40652205083d75ceda0"
STORY_NAME = "Detour"
TAG_FILE = f"{handlers.STORY_TAG_PREFIX}{STORY_NAME}.md"
CHARACTER_FILE = "character_Mira.txt"
CHARACTER_THUMB = "character_Mira_thumb.md"
ELEMENT_FILE = "storyelement_Rooftop.txt"
PNG_BYTES = b"\x89PNG\r\n\x1a\n-fake-story-image"

STORY_TEXT = "# Detour\n\nA night shift goes wrong.\n"
CHARACTER_TEXT = "Mira is a tired detective.\n"
ELEMENT_TEXT = "The rooftop is wet and windy.\n"


class StubStatusMessage:
    """Minimal stand-in for the Telegram status message."""

    def __init__(self):
        self.text = ""

    async def edit_text(self, text):
        self.text = text


class StubMessage:
    """Minimal stand-in for update.message (reply_text returns the status)."""

    def __init__(self):
        self.status = None

    async def reply_text(self, text, **kwargs):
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


def make_gist_dir(root: Path) -> Path:
    """Write a story gist folder and return it."""
    root.mkdir(parents=True, exist_ok=True)
    (root / TAG_FILE).write_text(STORY_TEXT, encoding="utf-8")
    (root / CHARACTER_FILE).write_text(CHARACTER_TEXT, encoding="utf-8")
    (root / CHARACTER_THUMB).write_text(
        '<img src="https://example.com/mira.png" />', encoding="utf-8"
    )
    (root / ELEMENT_FILE).write_text(ELEMENT_TEXT, encoding="utf-8")
    (root / "thumb.md").write_text(
        '<img src="https://example.com/story.png" />', encoding="utf-8"
    )
    return root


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

        print("\n.install: story gist")
        gist_root = make_gist_dir(tmp_dir / "gist_story")
        stories_dir = tmp_dir / "stories"
        recorder = UrlOpenRecorder(make_api_payload(gist_root))
        update = StubUpdate(handlers.get_telegram_user_id())
        with mock.patch.object(handlers, "STORIES_DIR", stories_dir), \
                mock.patch.object(handlers.urllib.request, "urlopen", recorder), \
                mock.patch.object(handlers.urllib.request, "urlretrieve",
                                  make_fake_urlretrieve(gist_root)):
            await handlers.install_command(update, StubContext([GIST_ID]))
        status_text = update.message.status.text if update.message.status else ""

        story_dir = stories_dir / f"{STORY_NAME}!{GIST_ID}"
        check(
            "creates stories/<name>!<gist>",
            story_dir.exists(),
            str([p.name for p in stories_dir.iterdir()])
            if stories_dir.exists() else "stories dir missing",
        )
        for subdir in ("characters", "storyelements", "story_context", "backups"):
            check(f"creates {subdir}/", (story_dir / subdir).is_dir())
        check(
            "writes story_context/context.txt",
            (story_dir / "story_context" / "context.txt").read_text(
                encoding="utf-8") == STORY_TEXT,
        )
        check(
            "writes characters/<name>.txt",
            (story_dir / "characters" / "Mira.txt").read_text(
                encoding="utf-8") == CHARACTER_TEXT,
        )
        check(
            "writes storyelements/<name>.txt",
            (story_dir / "storyelements" / "Rooftop.txt").read_text(
                encoding="utf-8") == ELEMENT_TEXT,
        )
        check(
            "writes thumb.jpg",
            (story_dir / "thumb.jpg").exists()
            and (story_dir / "thumb.jpg").read_bytes() == PNG_BYTES,
        )
        check(
            "writes the character image",
            (story_dir / "characters" / "Mira.jpg").exists()
            and (story_dir / "characters" / "Mira.jpg").read_bytes() == PNG_BYTES,
        )
        check(
            "status confirms the install",
            "Story installed" in status_text
            and f"{STORY_NAME}!{GIST_ID}" in status_text,
            status_text,
        )
        check("fetches the gist through the API",
              any("api.github.com/gists/" in url for url in recorder.urls))

        print("\n.install: gist without a story tag")
        empty_root = tmp_dir / "gist_untagged"
        empty_root.mkdir()
        (empty_root / "notes.md").write_text("nothing to install", encoding="utf-8")
        refused_dir = tmp_dir / "stories_refused"
        update = StubUpdate(handlers.get_telegram_user_id())
        with mock.patch.object(handlers, "STORIES_DIR", refused_dir), \
                mock.patch.object(
                    handlers.urllib.request,
                    "urlopen",
                    UrlOpenRecorder(make_api_payload(empty_root)),
                ):
            await handlers.install_command(update, StubContext([GIST_ID]))
        status_text = update.message.status.text if update.message.status else ""
        check(
            "untagged gist explains the story-only rule",
            "only installs stories" in status_text
            and ".install role" in status_text
            and ".install persona" in status_text,
            status_text,
        )
        check("untagged gist writes nothing", not refused_dir.exists())

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

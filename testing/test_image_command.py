"""
Verifies the mode-aware `.image` command.

- Chat mode: sends the current role image and (when set) the persona image.
- Story mode: sends the story cover image and every character image, marking
  active characters, and never sends chat role/persona images.

Run:  python testing/test_image_command.py
"""

import asyncio
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.handlers as handlers_mod  # noqa: E402
import system.content as content_mod  # noqa: E402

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


class FakeMessage:
    """Records which media type each reply used (and its caption)."""

    def __init__(self):
        self.photos = []
        self.videos = []

    async def reply_photo(self, photo=None, caption=None, **kwargs):
        self.photos.append(caption)

    async def reply_video(self, video=None, caption=None, **kwargs):
        self.videos.append(caption)


class FakeBot:
    def __init__(self, mode="chat", role="", persona="", story="", characters=None):
        self.current_mode = mode
        self.current_role = role
        self.current_persona = persona
        self.active_story = story
        self.active_characters = list(characters or [])


def make_update(user_id=42):
    message = FakeMessage()
    update = types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=user_id),
        message=message,
    )
    return update, message


def run_image(bot, stories_dir, roles_dir, personas_dir, user_id=42):
    """Calls `.image` and returns the recorded FakeMessage plus log lines."""
    update, message = make_update(user_id)
    logs = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        logs.append(text)

    with mock.patch.object(handlers_mod, "STORIES_DIR", stories_dir), \
            mock.patch.object(content_mod, "STORIES_DIR", stories_dir), \
            mock.patch.object(handlers_mod, "ROLE_IMAGES_DIR", roles_dir), \
            mock.patch.object(handlers_mod, "CHAT_PERSONAS_DIR", personas_dir), \
            mock.patch.object(handlers_mod, "get_bot", lambda c, u: bot), \
            mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log):
        asyncio.run(handlers_mod.image_command(update, None))
    return message, logs


def captions(items):
    return " ".join(str(c) for c in items if c)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        roles_dir = tmp / "roles"
        personas_dir = tmp / "personas"
        stories_dir = tmp / "stories"
        roles_dir.mkdir()
        personas_dir.mkdir()
        stories_dir.mkdir()

        # Chat assets: role image + persona image.
        (roles_dir / "Role_One.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (personas_dir / "My_Persona.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        # Story A: cover + three character images + a character without one.
        story_a = stories_dir / "Story_A"
        chars_a = story_a / "characters"
        chars_a.mkdir(parents=True)
        (story_a / "thumb.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (chars_a / "Alice.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (chars_a / "Bob.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (chars_a / "Carol.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        (chars_a / "Dave.txt").write_text("no image", encoding="utf-8")
        # Eric has both a static image and an MP4 -> jpg wins, one image only.
        (chars_a / "Eric.jpg").write_bytes(b"\xff\xd8\xff\xe0")
        (chars_a / "Eric.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

        # Story B: no thumb, cover lives in images/.
        story_b = stories_dir / "Story_B"
        (story_b / "images").mkdir(parents=True)
        (story_b / "images" / "cover.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        # Story C: nothing at all.
        (stories_dir / "Story_C").mkdir()

        print("\n`.image` chat mode")
        bot = FakeBot(mode="chat", role="Role_One", persona="My_Persona")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        check("role image sent as photo", len(msg.photos) == 2, msg.photos)
        check("no videos in chat mode", not msg.videos, msg.videos)
        check("role name logged", any("🎭 Role: `Role One`" in line for line in logs), logs)
        check("persona name logged",
              any("👤 Persona: `My Persona`" in line for line in logs), logs)
        check("no error message when both images exist",
              not any("No image" in line for line in logs), logs)

        bot = FakeBot(mode="chat", role="Role_One", persona="")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        check("role image sent without persona", len(msg.photos) == 1, msg.photos)
        check("role name logged", any("🎭 Role: `Role One`" in line for line in logs), logs)

        bot = FakeBot(mode="chat", role="Role_One", persona="Missing_Persona")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        check("role name logged", any("🎭 Role: `Role One`" in line for line in logs), logs)
        check("missing persona image reported",
              any("No image found for persona" in line for line in logs), logs)

        print("\n`.image` story mode")
        bot = FakeBot(mode="story", role="Role_One", persona="My_Persona",
                      story="Story_A", characters=["Alice"])
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        photos = captions(msg.photos)
        videos = captions(msg.videos)
        check("story cover sent as photo", "Story A" in photos, photos)
        check("character jpg sent as photo", "Alice" in photos, photos)
        check("character png sent as photo", "Bob" in photos, photos)
        check("character mp4 sent as video", "Carol" in videos, videos)
        check("mp4 character not also sent as photo", "Carol" not in photos, photos)
        check("static image preferred over mp4", photos.count("Eric") == 1, photos)
        check("active character marked", "✅ `Alice`" in photos, photos)
        check("chat role image not sent in story mode", "Role One" not in photos, photos)
        check("chat persona image not sent in story mode", "My Persona" not in photos, photos)
        check("no error message for story with images", not logs, logs)

        bot = FakeBot(mode="story", story="Story_B")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        check("images/ fallback used when thumb is missing", len(msg.photos) == 1, msg.photos)

        bot = FakeBot(mode="story", story="Story_C")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        check("story with no images sends no media", not msg.photos and not msg.videos,
              (msg.photos, msg.videos))
        check("story with no images reported",
              any("No images found for story" in line for line in logs), logs)

        bot = FakeBot(mode="story", story="")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir)
        check("story mode without active story sends no media",
              not msg.photos and not msg.videos, (msg.photos, msg.videos))
        check("story mode without active story explained",
              any("No active story" in line for line in logs), logs)

        print("\n`.image` access control")
        bot = FakeBot(mode="chat", role="Role_One", persona="My_Persona")
        msg, logs = run_image(bot, stories_dir, roles_dir, personas_dir, user_id=7)
        check("other users get no media", not msg.photos and not msg.videos,
              (msg.photos, msg.videos))
        check("other users get no messages", not logs, logs)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

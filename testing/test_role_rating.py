"""
Verifies the SFW/NSFW rating shown beside role names in the role listings:

- `.role` / `.r` list, `.roles` list and `.role i` / `.r i` captions each show
  `— SFW` or `— NSFW` after the role name
- `.role N` switch confirmation names the rating too
- the rating comes from the role sheet's own record fields written by the
  Character Generator (`Content Rating:`, `Scene Intensity:`, `Adult Age
  Rule:`), with the same precedence as contentRatingTag() in
  web/character_gen.html: Content Rating wins, then Scene Intensity, then the
  Adult Age Rule; a sheet with no rating fields counts as SFW (matching the
  store browser where an untagged card is SFW).

Run:  python testing/test_role_rating.py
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

import system.content as content_mod  # noqa: E402
import system.handlers as handlers_mod  # noqa: E402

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
    def __init__(self):
        self.photos = []
        self.videos = []

    async def reply_photo(self, photo=None, caption=None, **kwargs):
        self.photos.append(caption)

    async def reply_video(self, video=None, caption=None, **kwargs):
        self.videos.append(caption)


class FakeBot:
    def __init__(self, role=""):
        self.name = "TestBot"
        self.current_role = role
        self.current_persona = ""
        self.current_mode = "chat"

    async def switch_role(self, role):
        self.current_role = role
        return True, None


def make_update(user_id=42):
    message = FakeMessage()
    update = types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=user_id),
        message=message,
    )
    return update, message


def run_handler(coro_factory, roles_dir, images_dir, args=(), bot=None, user_id=42):
    """Runs a handler with mocked dirs/IO; returns (sent texts, FakeMessage, bot)."""
    update, message = make_update(user_id)
    bot = bot or FakeBot()
    context = types.SimpleNamespace(args=list(args))
    sent = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        sent.append(text)

    async def fake_reply_transient(update, context, text, **kwargs):
        sent.append(text)

    with mock.patch.object(handlers_mod, "CHAT_ROLES_DIR", roles_dir), \
            mock.patch.object(handlers_mod, "ROLE_IMAGES_DIR", images_dir), \
            mock.patch.object(handlers_mod, "get_bot", lambda c, u: bot), \
            mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers_mod, "reply_transient", fake_reply_transient), \
            mock.patch.object(handlers_mod.tracker, "get_chat_owner", lambda stem: None):
        asyncio.run(coro_factory(update, context))
    return sent, message, bot



# Rating fields as the Character Generator writes them into a role sheet.
ROLE_SHEETS = {
    "alpha": "Name: Alpha\nContent Rating: Suggestive\nScene Intensity: Romantic\n",
    "bravo": "Name: Bravo\nContent Rating: Explicit adult\nScene Intensity: Explicit\n",
    "charlie": "Name: Charlie\nOccupation: Barista\n",
    "delta": "Name: Delta\nContent Rating: Suggestive\nScene Intensity: Explicit\n",
    "echo": "Name: Echo\nAdult Age Rule: 18+ only\n",
    "foxtrot": "Name: Foxtrot\nAdult Age Rule: All ages\nScene Intensity: Graphic\n",
}


def role_line(text, name):
    """Returns the listing line whose role name matches ``name``."""
    for line in text.splitlines():
        if f"`{name}`" in line:
            return line
    return ""


def main():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        roles_dir = tmp / "roles"
        images_dir = tmp / "images"
        roles_dir.mkdir()
        images_dir.mkdir()
        for stem, body in ROLE_SHEETS.items():
            (roles_dir / f"{stem}.md").write_text(body, encoding="utf-8")

        print("\nrole_rating_from_content()")
        cases = [
            ("Content Rating: Suggestive", "SFW"),
            ("Content Rating: Explicit adult", "NSFW"),
            ("Content Rating: Graphic adult", "NSFW"),
            ("Scene Intensity: Romantic", "SFW"),
            ("Scene Intensity: Suggestive", "SFW"),
            ("Scene Intensity: Explicit", "NSFW"),
            ("Scene Intensity: Graphic", "NSFW"),
            ("Adult Age Rule: 18+ only", "NSFW"),
            ("Adult Age Rule: 21+ only", "NSFW"),
            ("Adult Age Rule: All ages", "SFW"),
            ("Occupation: Barista", "SFW"),
            ("", "SFW"),
        ]
        for sheet, expected in cases:
            got = content_mod.role_rating_from_content(sheet)
            check(f"{sheet or '(empty sheet)'} -> {expected}", got == expected, got)

        check("Content Rating wins over Scene Intensity",
              content_mod.role_rating_from_content(
                  "Content Rating: Suggestive\nScene Intensity: Explicit\n") == "SFW")
        check("Scene Intensity wins over Adult Age Rule",
              content_mod.role_rating_from_content(
                  "Scene Intensity: Romantic\nAdult Age Rule: 18+ only\n") == "SFW")
        check("labels are case-insensitive",
              content_mod.role_rating_from_content(
                  "content rating: EXPLICIT ADULT\n") == "NSFW")

        print("\nget_role_rating(role_file)")
        check("reads the rating from a role sheet",
              content_mod.get_role_rating(roles_dir / "bravo.md") == "NSFW")
        check("untagged role sheet is SFW",
              content_mod.get_role_rating(roles_dir / "charlie.md") == "SFW")
        check("None role file is SFW", content_mod.get_role_rating(None) == "SFW")
        check("missing role file is SFW",
              content_mod.get_role_rating(roles_dir / "nope.md") == "SFW")

        print("\n`.role` listing")
        sent, _, _ = run_handler(handlers_mod.role_command, roles_dir, images_dir)
        listing = sent[0] if sent else ""
        checks = [
            ("alpha", "SFW"), ("bravo", "NSFW"), ("charlie", "SFW"),
            ("delta", "SFW"), ("echo", "NSFW"), ("foxtrot", "NSFW"),
        ]
        for stem, expected in checks:
            name = handlers_mod.format_role_display(stem)
            line = role_line(listing, name)
            check(f"`{name}` is listed as {expected}",
                  line.endswith(f"— {expected}"), line)

        active_bot = FakeBot(role="bravo")
        sent, _, _ = run_handler(handlers_mod.role_command, roles_dir, images_dir,
                                 bot=active_bot)
        line = role_line(sent[0], "Bravo")
        check("active marker stays next to the name, rating after it",
              "`Bravo` ✅ — NSFW" in line, line)

        print("\n`.roles` listing")
        sent, _, _ = run_handler(handlers_mod.roles_command, roles_dir, images_dir)
        listing = sent[0] if sent else ""
        check("`Alpha` is listed as SFW", "`Alpha` — SFW" in listing, listing)
        check("`Bravo` is listed as NSFW", "`Bravo` — NSFW" in listing, listing)

        print("\n`.r i` captions")
        sent, _, _ = run_handler(handlers_mod.role_command, roles_dir, images_dir,
                                 args=["i"])
        joined = "\n".join(sent)
        check("no-image captions carry the SFW rating",
              "`Alpha` — SFW" in joined, joined)
        check("no-image captions carry the NSFW rating",
              "`Bravo` — NSFW" in joined, joined)

        print("\n`.role N` switch confirmation")
        switch_bot = FakeBot()
        sent, _, _ = run_handler(handlers_mod.role_command, roles_dir, images_dir,
                                 args=["2"], bot=switch_bot)
        joined = "\n".join(sent)
        check("switch confirmation names the role rating",
              "✅ Switched to `Bravo` — NSFW." in joined, joined)

        print("\naccess control")
        sent, _, _ = run_handler(handlers_mod.role_command, roles_dir, images_dir,
                                 user_id=7)
        check("other users get no listing", not sent, sent)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

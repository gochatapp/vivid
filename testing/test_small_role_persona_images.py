"""
Verifies the small-image variants of the role/persona image listings:

- `.r i s` / `.r i small` / `.r image s` / `.r image small` (and `.role ...`)
- `.persona i s` / `.persona i small` / `.persona image s` / `.persona image small`
- `.r i vs` / `.persona i vs` (very small, `VERY_SMALL_IMAGE_MAX_DIM`, 150 px)

Small mode resizes still images to fit `SMALL_IMAGE_MAX_DIM` (250 px by default;
role/persona images are saved as 450x450 squares, so they come out as square
250x250 thumbnails) and sends them as JPEG. `vs` does the same with
`VERY_SMALL_IMAGE_MAX_DIM` (150 px -> 150x150 squares). Aspect ratio is kept and
images are never upscaled. MP4s cannot be resized and fall back to the original
video, corrupt images fall back to the original photo. Normal `.r i` /
`.persona i` keep sending the original files untouched.

Run:  python testing/test_small_role_persona_images.py
"""

import asyncio
import io
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

import system.handlers as handlers_mod  # noqa: E402
import system.thumbnails as thumbs_mod  # noqa: E402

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


def read_media_bytes(media):
    """Reads the payload from either an InputFile or an open file handle."""
    data = getattr(media, "input_file_content", None)
    if data is not None:
        return data
    if hasattr(media, "read"):
        if hasattr(media, "seek"):
            media.seek(0)
        return media.read()
    return b""


class FakeMessage:
    """Records each photo/video reply as (caption, raw bytes)."""

    def __init__(self):
        self.photos = []
        self.videos = []

    async def reply_photo(self, photo=None, caption=None, **kwargs):
        self.photos.append((caption, read_media_bytes(photo)))

    async def reply_video(self, video=None, caption=None, **kwargs):
        self.videos.append((caption, read_media_bytes(video)))


class FakeBot:
    def __init__(self, role="", persona=""):
        self.name = "TestBot"
        self.current_role = role
        self.current_persona = persona
        self.current_mode = "chat"


def make_update(user_id=42):
    message = FakeMessage()
    update = types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=user_id),
        message=message,
    )
    return update, message


def media_info(data):
    """Returns (width, height, format) of encoded image bytes."""
    with Image.open(io.BytesIO(data)) as img:
        return img.size[0], img.size[1], img.format


def image_size(data):
    width, height, _ = media_info(data)
    return width, height


def fits(data, original_size, max_dim):
    """True when ``data`` keeps the aspect ratio and fits within ``max_dim``."""
    width, height = image_size(data)
    orig_w, orig_h = original_size
    target = min(max(orig_w, orig_h), max_dim)
    return max(width, height) == target and abs(width / height - orig_w / orig_h) <= 0.02


def write_image(path, size, fmt="JPEG", color=(200, 120, 40), mode="RGB"):
    Image.new(mode, size, color).save(path, format=fmt)
    return path


async def fake_reply_and_log(update, text, is_command=True, bot=None):
    return None


def run_role_command(args, roles_dir, images_dir, user_id=42):
    """Runs `.role ...` (also `.r ...`) and returns the recorded FakeMessage."""
    update, message = make_update(user_id)
    bot = FakeBot()
    context = types.SimpleNamespace(args=list(args))
    with mock.patch.object(handlers_mod, "CHAT_ROLES_DIR", roles_dir), \
            mock.patch.object(handlers_mod, "ROLE_IMAGES_DIR", images_dir), \
            mock.patch.object(handlers_mod, "get_bot", lambda c, u: bot), \
            mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log):
        asyncio.run(handlers_mod.role_command(update, context))
    return message


def run_persona_command(args, personas_dir, user_id=42):
    """Runs `.persona ...` and returns the recorded FakeMessage."""
    update, message = make_update(user_id)
    bot = FakeBot()
    context = types.SimpleNamespace(args=list(args))
    with mock.patch.object(handlers_mod, "CHAT_PERSONAS_DIR", personas_dir), \
            mock.patch.object(handlers_mod, "get_bot", lambda c, u: bot), \
            mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log):
        asyncio.run(handlers_mod.persona_command(update, context))
    return message


def photo_for(message, name):
    """Returns the bytes of the photo whose caption mentions ``name``."""
    for caption, data in message.photos:
        if caption and name in caption:
            return data
    return None


def main():
    print("\nSMALL_IMAGE_MAX_DIM =", thumbs_mod.SMALL_IMAGE_MAX_DIM)
    print("VERY_SMALL_IMAGE_MAX_DIM =", thumbs_mod.VERY_SMALL_IMAGE_MAX_DIM)
    max_dim = thumbs_mod.SMALL_IMAGE_MAX_DIM
    very_small = thumbs_mod.VERY_SMALL_IMAGE_MAX_DIM

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        roles_dir = tmp / "roles"
        images_dir = tmp / "images"
        personas_dir = tmp / "personas"
        for directory in (roles_dir, images_dir, personas_dir):
            directory.mkdir()

        # Roles sorted casefold -> alpha, beta, delta, epsilon, gamma.
        for stem in ["alpha", "beta", "delta", "epsilon", "gamma"]:
            (roles_dir / f"{stem}.txt").write_text("role body", encoding="utf-8")

        # alpha: landscape JPEG 1200x900
        alpha_path = write_image(images_dir / "alpha.jpg", (1200, 900))
        # beta: portrait RGBA PNG 800x1600
        beta_path = write_image(
            images_dir / "beta.png", (800, 1600), fmt="PNG",
            color=(20, 80, 160, 255), mode="RGBA",
        )
        # gamma: webp (640x480) plus mp4 -> small mode prefers the shrinkable webp
        write_image(images_dir / "gamma.webp", (640, 480), fmt="WEBP")
        (images_dir / "gamma.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")
        # delta: already tiny JPEG 100x50 -> must not be upscaled
        delta_path = write_image(images_dir / "delta.jpg", (100, 50))
        # epsilon: mp4 only -> cannot be shrunk, falls back to video
        (images_dir / "epsilon.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42")

        # Personas: one.png 1000x500, two.jpg 400x400.
        one_path = write_image(personas_dir / "one.png", (1000, 500), fmt="PNG")
        two_path = write_image(personas_dir / "two.jpg", (400, 400))
        (personas_dir / "one.txt").write_text("persona one", encoding="utf-8")
        (personas_dir / "two.txt").write_text("persona two", encoding="utf-8")

        print("\nargument parsing")
        check("`i` alone is not small", not handlers_mod.wants_small_images(["i"]))
        check("`i s` is small", handlers_mod.wants_small_images(["i", "s"]))
        check("`i small` is small", handlers_mod.wants_small_images(["i", "small"]))
        check("`image SMALL` is small (case-insensitive)",
              handlers_mod.wants_small_images(["image", "SMALL"]))
        check("`i other` is not small",
              not handlers_mod.wants_small_images(["i", "other"]))
        check("`i vs` is small", handlers_mod.wants_small_images(["i", "vs"]))
        check("`image VS` is small (case-insensitive)",
              handlers_mod.wants_small_images(["image", "VS"]))
        check("`i vs` resolves to VERY_SMALL_IMAGE_MAX_DIM",
              handlers_mod.small_image_max_dim(["i", "vs"]) == very_small)
        check("`i verysmall` resolves to VERY_SMALL_IMAGE_MAX_DIM",
              handlers_mod.small_image_max_dim(["i", "verysmall"]) == very_small)
        check("`i s` resolves to SMALL_IMAGE_MAX_DIM",
              handlers_mod.small_image_max_dim(["i", "s"]) == max_dim)
        check("`i` alone resolves to full size (None)",
              handlers_mod.small_image_max_dim(["i"]) is None)
        check("very small is smaller than small", very_small < max_dim,
              (very_small, max_dim))

        print("\n`.r i` (default: original files)")
        msg = run_role_command(["i"], roles_dir, images_dir)
        check("alpha sent unchanged as original jpeg bytes",
              photo_for(msg, "Alpha") == alpha_path.read_bytes())
        check("beta sent unchanged as original png bytes",
              photo_for(msg, "Beta") == beta_path.read_bytes())
        check("delta sent unchanged as original jpeg bytes",
              photo_for(msg, "Delta") == delta_path.read_bytes())
        check("gamma mp4 sent as video (normal extension order unchanged)",
              any(c and "Gamma" in c for c, _ in msg.videos))
        check("epsilon mp4 sent as video",
              any(c and "Epsilon" in c for c, _ in msg.videos))
        check("default jpeg keeps full 1200x900 size",
              image_size(photo_for(msg, "Alpha")) == (1200, 900),
              image_size(photo_for(msg, "Alpha")))

        print("\n`.r i s` (small images)")
        msg = run_role_command(["i", "s"], roles_dir, images_dir)
        alpha = photo_for(msg, "Alpha")
        beta = photo_for(msg, "Beta")
        delta = photo_for(msg, "Delta")
        gamma = photo_for(msg, "Gamma")

        print("  sizes: alpha=%s beta=%s delta=%s gamma=%s" % (
            image_size(alpha), image_size(beta), image_size(delta), image_size(gamma)))

        check("alpha shrunk to fit max dim", fits(alpha, (1200, 900), max_dim),
              image_size(alpha))
        check("beta portrait shrunk to fit max dim", fits(beta, (800, 1600), max_dim),
              image_size(beta))
        check("delta is not upscaled", image_size(delta) == (100, 50), image_size(delta))
        check("gamma webp preferred over mp4 in small mode",
              gamma is not None and not any(c and "Gamma" in c for c, _ in msg.videos))
        check("gamma webp shrunk to fit max dim", fits(gamma, (640, 480), max_dim),
              image_size(gamma))
        check("small images are sent as jpeg", media_info(alpha)[2] == "JPEG",
              media_info(alpha))
        check("small images are smaller than originals",
              len(alpha) < len(alpha_path.read_bytes()),
              (len(alpha), len(alpha_path.read_bytes())))
        check("mp4-only role still falls back to video",
              any(c and "Epsilon" in c for c, _ in msg.videos))
        check("all five roles still produce media",
              len(msg.photos) + len(msg.videos) == 5,
              (len(msg.photos), len(msg.videos)))

        print("\n`.r i small` / `.r image small` aliases")
        for args in (["i", "small"], ["image", "s"], ["image", "small"]):
            msg = run_role_command(args, roles_dir, images_dir)
            check(f"`.r {' '.join(args)}` sends small alpha",
                  fits(photo_for(msg, "Alpha"), (1200, 900), max_dim),
                  image_size(photo_for(msg, "Alpha")))

        print("\n`.r i vs` (very small images)")
        msg = run_role_command(["i", "vs"], roles_dir, images_dir)
        alpha = photo_for(msg, "Alpha")
        beta = photo_for(msg, "Beta")
        delta = photo_for(msg, "Delta")
        gamma = photo_for(msg, "Gamma")

        print("  sizes: alpha=%s beta=%s delta=%s gamma=%s" % (
            image_size(alpha), image_size(beta), image_size(delta), image_size(gamma)))

        check("alpha shrunk to fit very small max dim", fits(alpha, (1200, 900), very_small),
              image_size(alpha))
        check("beta portrait shrunk to fit very small max dim",
              fits(beta, (800, 1600), very_small), image_size(beta))
        check("delta is not upscaled in vs mode",
              image_size(delta) == (100, 50), image_size(delta))
        check("gamma webp preferred over mp4 in vs mode",
              gamma is not None and not any(c and "Gamma" in c for c, _ in msg.videos))
        check("gamma webp shrunk to fit very small max dim",
              fits(gamma, (640, 480), very_small), image_size(gamma))
        check("vs images are sent as jpeg", media_info(alpha)[2] == "JPEG",
              media_info(alpha))
        check("vs images are smaller than s images",
              len(alpha) < len(photo_for(run_role_command(["i", "s"], roles_dir, images_dir), "Alpha")),
              len(alpha))
        check("mp4-only role still falls back to video in vs mode",
              any(c and "Epsilon" in c for c, _ in msg.videos))
        check("vs mode sends all five roles",
              len(msg.photos) + len(msg.videos) == 5,
              (len(msg.photos), len(msg.videos)))

        print("\n`.r i vs` aliases")
        for args in (["image", "vs"], ["image", "VS"]):
            msg = run_role_command(args, roles_dir, images_dir)
            check(f"`.r {' '.join(args)}` sends very small alpha",
                  fits(photo_for(msg, "Alpha"), (1200, 900), very_small),
                  image_size(photo_for(msg, "Alpha")))

        print("\n`.persona i` vs `.persona i s`")
        msg = run_persona_command(["i"], personas_dir)
        check("persona listing sends both originals untouched",
              [data for _, data in msg.photos] == [one_path.read_bytes(), two_path.read_bytes()],
              [image_size(data) for _, data in msg.photos])

        msg = run_persona_command(["i", "s"], personas_dir)
        sizes = [image_size(data) for _, data in msg.photos]
        print("  persona sizes:", sizes)
        check("persona one shrunk keeping its 2:1 ratio",
              sizes and fits(msg.photos[0][1], (1000, 500), max_dim), sizes)
        check("persona two shrunk to a max_dim square",
              len(sizes) > 1 and sizes[1] == (max_dim, max_dim), sizes)
        check("persona small images are jpeg",
              all(media_info(data)[2] == "JPEG" for _, data in msg.photos))

        for args in (["i", "small"], ["image", "s"], ["image", "small"]):
            msg = run_persona_command(args, personas_dir)
            sizes = [image_size(data) for _, data in msg.photos]
            check(f"`.persona {' '.join(args)}` sends small images",
                  len(sizes) == 2
                  and fits(msg.photos[0][1], (1000, 500), max_dim)
                  and sizes[1] == (max_dim, max_dim), sizes)

        print("\n`.persona i vs` (very small images)")
        msg = run_persona_command(["i", "vs"], personas_dir)
        sizes = [image_size(data) for _, data in msg.photos]
        print("  persona vs sizes:", sizes)
        check("persona one shrunk keeping its 2:1 ratio at very small size",
              len(sizes) == 2 and fits(msg.photos[0][1], (1000, 500), very_small), sizes)
        check("persona two shrunk to a very small square",
              len(sizes) > 1 and sizes[1] == (very_small, very_small), sizes)
        check("persona vs images are jpeg",
              all(media_info(data)[2] == "JPEG" for _, data in msg.photos))

        print("\nthumbnail sizing (make_small_image)")
        for target, expected in ((200, (200, 150)), (160, (160, 120)), (64, (64, 48))):
            data, filename = thumbs_mod.make_small_image(alpha_path, max_dim=target)
            check(f"max_dim={target} -> {expected}",
                  image_size(data) == expected and filename == "alpha.jpg",
                  (image_size(data), filename))
        data, _ = thumbs_mod.make_small_image(alpha_path)
        check("default max_dim matches SMALL_IMAGE_MAX_DIM",
              fits(data, (1200, 900), max_dim), image_size(data))
        data, filename = thumbs_mod.make_small_image(alpha_path, max_dim=very_small)
        check(f"max_dim={very_small} fits the 1200x900 source",
              fits(data, (1200, 900), very_small) and filename == "alpha.jpg",
              (image_size(data), filename))
        data, _ = thumbs_mod.make_small_image(delta_path, max_dim=very_small)
        check("very small max_dim still never upscales small images",
              image_size(data) == (100, 50), image_size(data))
        check("mp4 is not resizable",
              thumbs_mod.make_small_image(images_dir / "epsilon.mp4") is None)

        print("\nreal-world 450x450 square images")
        square_dir = tmp / "square"
        square_roles = square_dir / "roles"
        square_images = square_dir / "images"
        square_personas = square_dir / "personas"
        for directory in (square_roles, square_images, square_personas):
            directory.mkdir(parents=True)
        (square_roles / "sq.txt").write_text("role body", encoding="utf-8")
        write_image(square_images / "sq.jpg", (450, 450))
        (square_personas / "per.txt").write_text("persona body", encoding="utf-8")
        write_image(square_personas / "per.jpg", (450, 450))

        msg = run_role_command(["i", "s"], square_roles, square_images)
        check("450x450 role image becomes a square max_dim thumbnail",
              image_size(photo_for(msg, "Sq")) == (max_dim, max_dim),
              image_size(photo_for(msg, "Sq")))
        small_square_bytes = photo_for(msg, "Sq")
        msg = run_role_command(["i", "vs"], square_roles, square_images)
        vs_square = photo_for(msg, "Sq")
        check("450x450 role image becomes a square very small thumbnail",
              image_size(vs_square) == (very_small, very_small),
              image_size(vs_square))
        check("450x450 vs thumbnail is lighter than the s thumbnail",
              len(vs_square) < len(small_square_bytes),
              (len(vs_square), len(small_square_bytes)))
        msg = run_role_command(["i"], square_roles, square_images)
        check("450x450 role image stays 450x450 without `s`",
              image_size(photo_for(msg, "Sq")) == (450, 450),
              image_size(photo_for(msg, "Sq")))
        msg = run_persona_command(["i", "s"], square_personas)
        check("450x450 persona image becomes a square max_dim thumbnail",
              [image_size(data) for _, data in msg.photos] == [(max_dim, max_dim)],
              [image_size(data) for _, data in msg.photos])
        msg = run_persona_command(["i", "vs"], square_personas)
        check("450x450 persona image becomes a square very small thumbnail",
              [image_size(data) for _, data in msg.photos] == [(very_small, very_small)],
              [image_size(data) for _, data in msg.photos])

        print("\nsmall mode fallback for unreadable images")
        broken_dir = tmp / "broken"
        broken_roles = broken_dir / "roles"
        broken_images = broken_dir / "images"
        broken_roles.mkdir(parents=True)
        broken_images.mkdir()
        (broken_roles / "broken.txt").write_text("role body", encoding="utf-8")
        broken_bytes = b"not a real jpeg"
        (broken_images / "broken.jpg").write_bytes(broken_bytes)
        msg = run_role_command(["i", "s"], broken_roles, broken_images)
        check("unreadable image falls back to the original photo",
              len(msg.photos) == 1 and msg.photos[0][1] == broken_bytes,
              [data[:16] for _, data in msg.photos])

        print("\naccess control")
        msg = run_role_command(["i", "s"], roles_dir, images_dir, user_id=7)
        check("other users get no role media in small mode",
              not msg.photos and not msg.videos, (msg.photos, msg.videos))
        msg = run_persona_command(["i", "s"], personas_dir, user_id=7)
        check("other users get no persona media in small mode",
              not msg.photos and not msg.videos, (msg.photos, msg.videos))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

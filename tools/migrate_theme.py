"""One-off migration: apply the PsychoMate red scheme across web/ pages.

The reference scheme (see psychochat.github.io css/psycho.css) is a single red
accent on near-black:

    primary  #ed414a
    hover    #ff6269  (lighter red)
    line     #34383d

Every cool accent left over from the old Character.XI / Vivid palette
(indigo / blue / purple / violet / fuchsia / sky / cyan / teal / emerald /
green / pink, plus the old blue #4f7cff / #8fb0ff) is remapped to that red
scale. Semantic colours are deliberately left alone:

    amber / orange      star ratings + AI "sparkle" buttons
    green #22c55e / #86efac / --ok   success states (.ok, .copied)
    red   #ff6b6b / #b3261e ...      NSFW + destructive (uninstall)

The script is idempotent: once the cool tokens are gone, a second run changes
nothing. Run it from the repo root:  python tools/migrate_theme.py
"""

from __future__ import annotations

import re
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent / "web"

# Tailwind colour families that must disappear from the UI.
COOL = (
    "indigo", "blue", "purple", "violet", "fuchsia", "sky",
    "cyan", "teal", "emerald", "green", "pink",
)

# Red scale that replaces the cool families (shade-preserving).
RED_SCALE = {
    "50": "#fff0f0",
    "100": "#ffe0e1",
    "200": "#ffc4c6",
    "300": "#ff9aa0",
    "400": "#ff6269",
    "500": "#ed414a",
    "600": "#d93a42",
    "700": "#b32f36",
    "800": "#8f262c",
    "900": "#6e1d22",
    "950": "#3a1114",
}

# Composite gradients get the exact two-stop red used by the already converted
# headers/buttons so every page matches.
COMPOSITE = [
    ("from-indigo-600 to-blue-500", "from-[#ed414a] to-[#ff6269]"),
    ("from-indigo-600 to-violet-500", "from-[#ed414a] to-[#ff6269]"),
    ("from-emerald-500 to-teal-600", "from-[#ed414a] to-[#ff6269]"),
    ("hover:from-indigo-500 hover:to-blue-500",
     "hover:from-[#ff6269] hover:to-[#ed414a]"),
]

# Inline <style> / CSS hex swaps (case-insensitive on match).
HEX = {
    "#6366f1": "#ed414a",   # indigo-500
    "#818cf8": "#ff6269",   # indigo-400
    "#a5b4fc": "#ff9aa0",   # indigo-300
    "#c7d2fe": "#ffc4c6",   # indigo-200
    "#e0e7ff": "#ffe0e1",   # indigo-100
    "#4f46e5": "#d93a42",   # indigo-600
    "#4338ca": "#b32f36",   # indigo-700
    "#3b82f6": "#ed414a",   # blue-500
    "#2563eb": "#d93a42",   # blue-600
    "#93c5fd": "#ff9aa0",   # blue-300
    "#4f7cff": "#ed414a",   # old Vivid blue (styles.css)
    "#8fb0ff": "#ff6269",   # old Vivid light blue
    "#a8c0ff": "#ff6269",   # old fileBlock heading blue
    "#2e456e": "#3a2126",   # old blue hover well (red-tinted now)
    "#6c5cff": "#ed414a",   # story_creator --acc
    "#8b7fff": "#ff6269",   # story_creator --acc2
}

# rgba() cool forms → red.
RGBA = [
    (re.compile(r"rgba\(99,\s*102,\s*241,"), "rgba(237, 65, 74,"),
    (re.compile(r"rgba\(79,\s*70,\s*229,"), "rgba(217, 58, 66,"),
    (re.compile(r"rgba\(59,\s*130,\s*246,"), "rgba(237, 65, 74,"),
    (re.compile(r"rgba\(129,\s*140,\s*248,"), "rgba(255, 98, 105,"),
    (re.compile(r"rgba\(96,\s*165,\s*250,"), "rgba(237, 65, 74,"),
]

SHADES = "|".join(sorted(RED_SCALE, key=len, reverse=True))
CLASS_RE = re.compile(r"\b(" + "|".join(COOL) + r")-(?:" + SHADES + r")\b")

FILES = [
    "browser.html",
    "character_gen.html",
    "commands.html",
    "index.html",
    "setup.html",
    "story_creator.html",
    "styles.css",
    "static/styles.css",
]


def migrate(text: str) -> tuple[str, int]:
    count = 0

    for old, new in COMPOSITE:
        if old in text:
            count += text.count(old)
            text = text.replace(old, new)

    def _class_sub(m: re.Match) -> str:
        return "[%s]" % RED_SCALE[m.group(0).split("-")[-1]]

    text, n = CLASS_RE.subn(_class_sub, text)
    count += n

    for old_hex, new_hex in HEX.items():
        pat = re.compile(re.escape(old_hex), re.IGNORECASE)
        text, n = pat.subn(new_hex, text)
        count += n

    for pat, repl in RGBA:
        text, n = pat.subn(repl, text)
        count += n

    return text, count


def main() -> None:
    for name in FILES:
        path = WEB / name
        original = path.read_text(encoding="utf-8")
        updated, count = migrate(original)
        if updated != original:
            path.write_text(updated, encoding="utf-8")
        print(f"{name:24s} {count:4d} replacements")


if __name__ == "__main__":
    main()

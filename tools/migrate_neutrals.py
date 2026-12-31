"""Remove the leftover blue cast from the UI surfaces.

The accent is already PsychoMate red, but the neutral scale is still Tailwind
`slate` / navy hexes (#0f172a, #161f2e, #1e293b, #94a3b8, ...), which read as
blue-grey.  The reference site (psychochat.github.io) uses *pure neutral* greys
(#101113, #181a1d, #202327, #34383d, #f3f3f1, #a5a8ad, #73777d).

This tool:
  * maps Tailwind ``slate-<n>`` colour utilities to ``neutral-<n>``;
  * rewrites every blue-tinted hex / rgba() colour to a grey of equal perceived
    luminance (R == G == B), so the dark hierarchy is preserved with zero blue.

Reds (accent) and semantic green/gold are untouched.  Idempotent: greys have
R == G == B, so a second run performs 0 rewrites.
"""
from pathlib import Path
import re

WEB = Path(__file__).resolve().parent.parent / "web"
EXTS = {".html", ".css", ".js"}

HEX_RE = re.compile(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b")
RGBA_RE = re.compile(
    r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})"
    r"(?:\s*,\s*([0-9.]+)\s*)?\)"
)
# Restrict to Tailwind colour utilities so the word "slate" in prose is safe.
SLATE_RE = re.compile(
    r"\b(bg|text|border|ring|ring-offset|from|via|to|placeholder|divide|"
    r"shadow|outline|decoration|fill|stroke|accent|caret)-slate-(\d{2,3})\b"
)

# Rec.601 luma weights: keeps the perceived brightness of each shade.
Y_R, Y_G, Y_B = 0.299, 0.587, 0.114


def is_blue_tinted(r, g, b):
    """True when blue clearly leads red and green (i.e. a slate/navy colour)."""
    return (b - r) >= 4 and (b - g) >= 2


def grey(r, g, b):
    return max(0, min(255, int(round(Y_R * r + Y_G * g + Y_B * b))))


def _hex_to_rgb(h):
    if len(h) == 3:
        return tuple(int(c * 2, 16) for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def remap_hex(m):
    r, g, b = _hex_to_rgb(m.group(1))
    if not is_blue_tinted(r, g, b):
        return m.group(0)
    y = grey(r, g, b)
    return f"#{y:02x}{y:02x}{y:02x}"


def remap_rgba(m):
    r, g, b = (int(m.group(i)) for i in (1, 2, 3))
    if not is_blue_tinted(r, g, b):
        return m.group(0)
    y = grey(r, g, b)
    alpha = m.group(4)
    if alpha is None:
        return f"rgb({y}, {y}, {y})"
    return f"rgba({y}, {y}, {y}, {alpha})"


def sub_changed(regex, repl, text):
    """re.sub while counting only the matches that actually changed."""
    count = 0

    def _wrap(m):
        nonlocal count
        new = repl(m)
        if new != m.group(0):
            count += 1
        return new

    return regex.sub(_wrap, text), count


def main():
    files = total = 0
    for p in sorted(WEB.rglob("*")):
        if p.suffix.lower() not in EXTS:
            continue
        src = p.read_text(encoding="utf-8")
        out, n_slate = sub_changed(
            SLATE_RE, lambda m: f"{m.group(1)}-neutral-{m.group(2)}", src
        )
        out, n_hex = sub_changed(HEX_RE, remap_hex, out)
        out, n_rgba = sub_changed(RGBA_RE, remap_rgba, out)
        n = n_slate + n_hex + n_rgba
        if n:
            p.write_text(out, encoding="utf-8")
            files += 1
            total += n
            print(f"{p.name}: {n} (slate {n_slate}, hex {n_hex}, rgba {n_rgba})")
    print(f"TOTAL: {total} replacements in {files} files")


if __name__ == "__main__":
    main()

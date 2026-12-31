"""Inventory hex colors, rgba(), and gray-family Tailwind classes across web/."""
from collections import Counter
from pathlib import Path
import re

WEB = Path(__file__).resolve().parent.parent / "web"
EXTS = {".html", ".css", ".js"}

hex_re = re.compile(r"#(?:[0-9a-fA-F]{3,8})\b")
tw_re = re.compile(
    r"\b(?:bg|text|border|ring|from|via|to|placeholder|divide|shadow|outline|"
    r"decoration|fill|stroke|accent|caret)-(slate|gray|zinc|neutral|stone)-(\d{2,3})\b"
)
rgba_re = re.compile(r"rgba?\([^)]*\)")


def main():
    hexes = Counter()
    tw = Counter()
    rgbas = Counter()
    for p in sorted(WEB.rglob("*")):
        if p.suffix.lower() not in EXTS:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        hexes.update(h.lower() for h in hex_re.findall(txt))
        for fam, shade in tw_re.findall(txt):
            tw[f"{fam}-{shade}"] += 1
        rgbas.update(re.sub(r"\s+", "", m) for m in rgba_re.findall(txt))
    out = ["== HEX COLORS =="]
    for h, c in sorted(hexes.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"{c:5d}  {h}")
    out.append("")
    out.append("== GRAY-FAMILY CLASSES ==")
    for t, c in sorted(tw.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"{c:5d}  {t}")
    out.append("")
    out.append("== RGBA ==")
    for t, c in sorted(rgbas.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"{c:5d}  {t}")
    dest = Path(__file__).resolve().parent / "_colors.txt"
    dest.write_text("\n".join(out), encoding="utf-8")
    print("wrote", dest)


if __name__ == "__main__":
    main()

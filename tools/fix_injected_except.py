"""
Repair a file damaged by an automated edit that injected
"except Exception:\n        pass" blocks in front of every indented line.

How the damage looks (system/handlers.py, 2026-11-19 07:47):

    from .config import (
        except Exception:
            passBASE_DIR,
        except Exception:
            passCHAT_CONTEXT_DIR,
    )

The injector emitted the literal unit

    "    except Exception:\n        pass"

repeated ``indent // 4`` times in front of the line content with its
leading whitespace stripped. Because the unit ends with "pass" the units
tile the text contiguously, so the damage can be reverted exactly by
consuming the literal unit at every logical line start.

Edge case: when the original line content itself began with "pass"
(e.g. a bare ``pass`` statement), the last unit's "pass" merges with it
and produces "passpass". Those are collapsed back to "pass".

The broken edit also *deleted* a handful of ``except Exception: pass``
handlers outright, which leaves ``try:`` blocks without a handler. Those
are detected and re-created (that is the only handler style this module
uses).

It also deleted whole *lines* in some places (in the 2026-11-19 repair of
``system/handlers.py`` the ``def`` line of ``length_command`` was gone, so
its body had been absorbed into the preceding function). That kind of loss
is invisible to unit stripping; it shows up as a ``missing`` code object in
``tools/verify_handlers_pyc.py`` and has to be restored by hand.

Usage:
    python tools/fix_injected_except.py                 # dry run (report only)
    python tools/fix_injected_except.py --write         # repair in place
    python tools/fix_injected_except.py --file X --write
    python tools/fix_injected_except.py --scan          # report damaged files

The tool refuses to touch a file that already parses and shows no injector
signature, because the unit it strips also occurs in legitimate code
(``--force`` overrides that guard).
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import shutil
import sys
import time
import tokenize
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TARGET = BASE_DIR / "system" / "handlers.py"

# The injected block, exactly as it appears between lines (file uses CRLF).
NEXT_LINE = "\r\n"
UNIT = "    except Exception:" + NEXT_LINE + "        pass"
INDENT_UNIT = 4
MARKER = "except Exception:"
INLINE_UNIT_RE = re.compile(r"(?:    except Exception:\n        pass)+")
TRY_RE = re.compile(r"^( *)try:$")


def repair_text(text: str) -> tuple[str, dict]:
    """Return (repaired_text, stats)."""
    stats = {
        "units_removed": 0,
        "lines_restored": 0,
        "pass_merges_fixed": 0,
        "residual_markers": 0,
    }

    out: list[str] = []
    pos = 0
    length = len(text)

    while pos < length:
        # Count how many injected units start here.
        k = 0
        while text.startswith(UNIT, pos + k * len(UNIT)):
            k += 1
        pos += k * len(UNIT)

        # Everything up to the end of the physical line is the real content.
        eol = text.find(NEXT_LINE, pos)
        if eol == -1:
            content = text[pos:]
            pos = length
        else:
            content = text[pos:eol]
            pos = eol + len(NEXT_LINE)

        # The trailing "pass" of the last unit merged with content "pass...").
        if content.startswith("passpass"):
            content = content[len("pass"):]
            stats["pass_merges_fixed"] += 1

        if k:
            stats["units_removed"] += k
            stats["lines_restored"] += 1

        out.append(" " * (INDENT_UNIT * k) + content)

    repaired = NEXT_LINE.join(out)
    stats["residual_markers"] = sum(
        1 for line in repaired.split(NEXT_LINE) if line.strip() == MARKER
    )
    return repaired, stats


def restore_missing_try_handlers(lines: list[str]) -> tuple[list[str], list[int]]:
    """Re-create ``except Exception: pass`` handlers that were deleted.

    Returns (lines, one_based_line_numbers_of_insertions).
    """
    out = list(lines)
    inserted_at: list[int] = []
    i = 0

    while i < len(out):
        match = TRY_RE.match(out[i])
        if not match:
            i += 1
            continue

        base = len(match.group(1))

        # Walk past the try body to the first significant line at <= base.
        j = i + 1
        while j < len(out):
            stripped = out[j].strip()
            if stripped:
                indent = len(out[j]) - len(out[j].lstrip(" "))
                if indent <= base:
                    break
            j += 1

        terminator = out[j].lstrip(" ") if j < len(out) else ""
        if terminator.startswith(("except", "finally", "else")):
            i += 1
            continue

        # Handler is gone. Place the new one before the comment block that
        # documents the following statement, if any.
        insert_at = j
        k = j - 1
        while k > i and (not out[k].strip() or out[k].strip().startswith("#")):
            if out[k].strip().startswith("#"):
                insert_at = k
            k -= 1

        block = [f"{' ' * base}except Exception:", f"{' ' * (base + 4)}pass"]
        out[insert_at:insert_at] = block
        inserted_at.append(insert_at + 1)
        i = insert_at + len(block)

    return out, inserted_at


def restore_inline_units(text: str) -> tuple[str, dict]:
    """Undo injection that landed inside multi-line string literals.

    Multi-line strings were mangled in two ways:

    * every non-empty line got one unit prepended (the repair offset that to
      four spaces of indentation), and
    * each run of ``n >= 4`` spaces inside the line became ``n // 4`` units.

    ``pass``-style merges cannot happen mid-line, so collapsing the unit runs
    back into four spaces per unit and then removing the one stray indent unit
    from each line of the literal restores the original text exactly.

    Returns (repaired_text, stats).
    """
    stats = {"strings_fixed": 0, "inline_units_removed": 0}

    normalized = text.replace(NEXT_LINE, "\n")
    if "\r" in normalized:
        raise ValueError("file mixes line endings; refusing to guess")

    line_starts = [0]
    for line in normalized.split("\n"):
        line_starts.append(line_starts[-1] + len(line) + 1)

    edits: list[tuple[int, int, str]] = []
    for token in tokenize.generate_tokens(io.StringIO(normalized).readline):
        if token.type != tokenize.STRING or MARKER not in token.string:
            continue
        start = line_starts[token.start[0] - 1] + token.start[1]
        end = line_starts[token.end[0] - 1] + token.end[1]
        fixed, removed = _restore_string_literal(token.string)
        stats["strings_fixed"] += 1
        stats["inline_units_removed"] += removed
        edits.append((start, end, fixed))

    out = normalized
    for start, end, fixed in reversed(edits):
        out = out[:start] + fixed + out[end:]

    return out.replace("\n", NEXT_LINE), stats


def _restore_string_literal(literal: str) -> tuple[str, int]:
    """Return (fixed_literal, units_removed) for one STRING token."""
    prefix = re.match(r"[A-Za-z]*", literal).group(0)
    quoted = literal[len(prefix):]
    quote = quoted[:3] if quoted[:3] in ('"""', "'''") else quoted[:1]
    body = quoted[len(quote):len(quoted) - len(quote)]

    collapsed, removed = _collapse_unit_runs(body)

    if len(quote) == 3:
        lines = collapsed.split("\n")
        for index in range(1, len(lines)):
            line = lines[index]
            # Every physical line inside the literal except a truly empty one
            # received the stray unit, including the whitespace that precedes
            # the closing quotes.
            if line and line.startswith(" " * INDENT_UNIT):
                lines[index] = line[INDENT_UNIT:]
        collapsed = "\n".join(lines)

    return prefix + quote + collapsed + quote, removed


def _collapse_unit_runs(body: str) -> tuple[str, int]:
    """Replace every run of N units with 4 * N spaces."""
    removed = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal removed
        count = match.group(0).count(MARKER)
        removed += count
        return " " * (INDENT_UNIT * count)

    return INLINE_UNIT_RE.sub(replace, body), removed


def _count_leftover_markers(text: str) -> int:
    """Count injected markers that survived the repair.

    Legitimate ``except Exception:`` clauses are not counted; anything else
    (a marker inside a string literal or in the middle of a line) is.
    """
    leftover = 0
    for line in text.split(NEXT_LINE):
        stripped = line.lstrip(" ")
        if MARKER not in line:
            continue
        if not stripped.startswith("except Exception:"):
            leftover += 1
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return leftover
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            leftover += node.value.count(MARKER)
    return leftover


SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules",
             ".mypy_cache", ".pytest_cache", "chats_stories"}

# Strong damage signature: the injector's last unit glues its "pass" to the
# content that follows it at the start of a line ("passif update...",
# "pass\"\"\"", "passBASE_DIR,"). Clean code never starts a line with a
# ``pass`` keyword followed immediately by another token (prose like
# "print(f'... passed')" is mid-line and therefore not matched).
GLUED_PASS_RE = re.compile(r"^pass(?=[A-Za-z_\"'\[(])")


def detect_damage(text: str) -> tuple[int, int]:
    """Return (midline_markers, glued_pass) counts for one file."""
    midline = 0
    glued = 0
    for line in text.splitlines():
        if MARKER in line and not line.lstrip(" ").startswith(MARKER):
            midline += 1
        if GLUED_PASS_RE.match(line.lstrip(" ")):
            glued += 1
    return midline, glued


def scan_tree(root: Path) -> int:
    """Report every .py file under root that still carries the damage."""
    self_path = Path(__file__).resolve()
    damaged: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.resolve() == self_path:
            continue
        try:
            text = path.read_text(encoding="utf-8", newline="")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"skip {path}: {exc}")
            continue
        midline, glued = detect_damage(text)
        if not (midline or glued):
            continue
        damaged.append(path)
        try:
            compile(text, str(path), "exec", dont_inherit=True)
            syntax = "parses (damage masked)"
        except SyntaxError as exc:
            syntax = f"SyntaxError line {exc.lineno}"
        print(f"DAMAGED {path.relative_to(root)}: "
              f"{midline} midline markers, {glued} glued pass tokens - {syntax}")
    if not damaged:
        print(f"clean: no injected except blocks under {root}")
        return 0
    print(f"\n{len(damaged)} damaged file(s) found")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, default=DEFAULT_TARGET,
                        help=f"file to repair (default: {DEFAULT_TARGET})")
    parser.add_argument("--write", action="store_true",
                        help="write the repaired file (default is a dry run)")
    parser.add_argument("--output", type=Path, default=None,
                        help="write the repaired text to this path (no backup)")
    parser.add_argument("--scan", action="store_true",
                        help="scan every .py file under --root instead of repairing")
    parser.add_argument("--root", type=Path, default=BASE_DIR,
                        help=f"root directory for --scan (default: {BASE_DIR})")
    parser.add_argument("--force", action="store_true",
                        help="repair even if the file compiles and shows no damage")
    args = parser.parse_args(argv)

    if args.scan:
        root = args.root if args.root.is_absolute() else (Path.cwd() / args.root).resolve()
        return scan_tree(root)

    target: Path = args.file
    if not target.is_absolute():
        target = (Path.cwd() / target).resolve()
    if not target.exists():
        print(f"error: file not found: {target}", file=sys.stderr)
        return 2

    text = target.read_text(encoding="utf-8", newline="")

    # Guard: a damaged file either fails to compile or shows one of the
    # injector signatures. A healthy file can legitimately contain the bare
    # unit ("except Exception:" + "pass"), so repairing it would destroy code.
    midline, glued = detect_damage(text)
    try:
        compile(text, str(target), "exec", dont_inherit=True)
        healthy = True
    except SyntaxError:
        healthy = False
    if healthy and not (midline or glued) and not args.force:
        print(f"refusing to repair {target}: it compiles and shows no injector "
              f"damage (pass --force to override)", file=sys.stderr)
        return 3

    repaired, stats = repair_text(text)

    repaired, inline_stats = restore_inline_units(repaired)
    lines, insertions = restore_missing_try_handlers(repaired.split(NEXT_LINE))
    repaired = NEXT_LINE.join(lines)

    stats["residual_markers"] = _count_leftover_markers(repaired)

    print(f"file            : {target}")
    print(f"size before     : {len(text)} chars")
    print(f"size after      : {len(repaired)} chars")
    print(f"units removed   : {stats['units_removed'] + inline_stats['inline_units_removed']}")
    print(f"lines restored  : {stats['lines_restored']}")
    print(f"pass merges     : {stats['pass_merges_fixed']}")
    print(f"string literals : {inline_stats['strings_fixed']} fixed "
          f"({inline_stats['inline_units_removed']} inline units removed)")
    print(f"residual markers: {stats['residual_markers']}")
    print(f"try handlers restored: {len(insertions)}")
    for line_no in insertions:
        print(f"  - except Exception added at line {line_no}")

    # Sanity check: the repaired source must parse.
    try:
        compile(repaired, str(target), "exec")
    except SyntaxError as exc:
        print(f"\nSYNTAX ERROR after repair: {exc}", file=sys.stderr)
        if exc.text:
            print(f"  line {exc.lineno}: {exc.text.rstrip()}", file=sys.stderr)
        return 1
    print("syntax check    : OK")

    if args.output:
        args.output.write_text(repaired, encoding="utf-8", newline="")
        print(f"\nrepaired text written to {args.output} (original untouched)")
        return 0

    if not args.write:
        print("\ndry run - nothing written (pass --write to repair in place)")
        return 0

    backup = target.with_suffix(target.suffix + f".{int(time.time())}.bak")
    shutil.copy2(target, backup)
    target.write_text(repaired, encoding="utf-8", newline="")
    print(f"\nbackup written  : {backup}")
    print(f"repaired        : {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""
Verify a repaired source file against a pre-damage __pycache__ .pyc file.

The .pyc left behind by the last successful import is an oracle: if the
repaired source is faithful, every code object (module, function, nested
function, comprehension) must have the same qualified name, argument
names, local/global name lists, constants and bytecode. Only line number
tables may differ (they are deliberately ignored).

Usage:
    python tools/verify_handlers_pyc.py
    python tools/verify_handlers_pyc.py --source system/handlers.py \
        --pyc system/__pycache__/handlers.cpython-314.pyc
"""

from __future__ import annotations

import argparse
import difflib
import dis
import marshal
import re
import sys
import types
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = BASE_DIR / "system" / "handlers.py"
DEFAULT_PYC = BASE_DIR / "system" / "__pycache__" / "handlers.cpython-314.pyc"


def iter_code(code: types.CodeType, prefix: str = ""):
    """Yield (qualified_name, code_object) for code and all nested code."""
    name = f"{prefix}{code.co_name}"
    yield name, code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from iter_code(const, f"{name}.")


CODE_OBJ_RE = re.compile(r"<code object .*? at 0x[0-9a-fA-F]+, file .*?, line \d+>")


def signature(code: types.CodeType) -> tuple:
    """Semantic fingerprint of a code object (ignores line tables)."""
    consts = tuple(
        c for c in code.co_consts if not isinstance(c, types.CodeType)
    )
    instructions = tuple(
        # A nested code object's repr embeds its memory address and filename,
        # which differ between two compiles of the same source.
        (instr.opname, CODE_OBJ_RE.sub("<code object>", instr.argrepr))
        for instr in dis.get_instructions(code)
    )
    return (
        code.co_argcount,
        code.co_posonlyargcount,
        code.co_kwonlyargcount,
        code.co_flags,
        code.co_varnames,
        code.co_names,
        consts,
        instructions,
    )


def load_pyc(path: Path) -> types.CodeType:
    data = path.read_bytes()
    return marshal.loads(data[16:])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--pyc", type=Path, default=DEFAULT_PYC)
    parser.add_argument("--show", type=int, default=10,
                        help="how many differing code objects to print")
    parser.add_argument("--debug", action="store_true",
                        help="print the differing fields of each mismatch")
    args = parser.parse_args(argv)

    source = args.source.read_text(encoding="utf-8", newline="")
    reference = load_pyc(args.pyc)
    # dont_inherit keeps *this* module's "from __future__ import annotations"
    # from leaking into the candidate (that would change co_flags and every
    # annotations code object).
    candidate = compile(source, str(args.source), "exec", dont_inherit=True)

    ref = dict(iter_code(reference))
    cand = dict(iter_code(candidate))

    missing = sorted(set(ref) - set(cand))
    extra = sorted(set(cand) - set(ref))
    mismatched = [
        name for name in sorted(set(ref) & set(cand))
        if signature(ref[name]) != signature(cand[name])
    ]

    print(f"source        : {args.source}")
    print(f"pyc           : {args.pyc}")
    print(f"code objects  : reference={len(ref)} candidate={len(cand)}")
    print(f"missing       : {len(missing)}")
    for name in missing[: args.show]:
        print(f"  - {name}")
    print(f"unexpected    : {len(extra)}")
    for name in extra[: args.show]:
        print(f"  - {name}")
    print(f"mismatched    : {len(mismatched)}")
    for name in mismatched[: args.show]:
        print(f"  - {name}")

    if args.debug:
        field_names = ("argcount", "posonly", "kwonly", "flags", "varnames",
                       "names", "consts", "instr")
        for name in mismatched[: args.show]:
            sa, sb = signature(ref[name]), signature(cand[name])
            differing = [f for f, x, y in zip(field_names, sa, sb) if x != y]
            print(f"  * {name}: {differing}")
            if "instr" in differing:
                for line in difflib.unified_diff(
                    [f"{i.opname} {i.argrepr}" for i in dis.get_instructions(ref[name])],
                    [f"{i.opname} {i.argrepr}" for i in dis.get_instructions(cand[name])],
                    "reference", "candidate", lineterm="", n=1,
                ):
                    print(f"      {line}")

    if missing or extra or mismatched:
        print("\nRESULT: differences found")
        return 1

    print("\nRESULT: repaired source matches the pre-damage bytecode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

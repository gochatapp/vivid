"""Drops the stale ``context_limit`` key from PyChat status and session files.

PyChat used to persist a second token budget (``context_limit``, default 4096)
next to ``num_ctx`` (32768). Nothing updated it when the model window changed,
so the prompt was cut to ~4k tokens and the role/persona plus the opening scene
fell out of the payload. The budget is now derived from ``num_ctx`` with an 8k
floor, which means the stored key is dead weight that can still confuse older
builds reading the same files.

This script only removes that key. It never changes ``num_ctx`` and never
touches conversation history.

Dry run (default, prints what would change):
    python tools/strip_legacy_context_limit.py

Apply:
    python tools/strip_legacy_context_limit.py --apply
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from system.config import CHAT_CONFIG_DIR, CHAT_SESSIONS_DIR  # noqa: E402


def candidate_files():
    """Every status/session JSON file that may still hold the legacy key."""
    files = []
    for directory in (CHAT_CONFIG_DIR, CHAT_SESSIONS_DIR):
        if not directory.exists():
            continue
        files.extend(sorted(directory.glob("*.status")))
        files.extend(sorted(directory.glob("*.json")))
    return files


def strip_legacy_key(payload) -> bool:
    """Removes ``context_limit`` from a status dict or a session metadata block."""
    removed = False
    if isinstance(payload, dict) and "context_limit" in payload:
        payload.pop("context_limit")
        removed = True
    metadata = payload.get("metadata") if isinstance(payload, dict) else None
    if isinstance(metadata, dict) and "context_limit" in metadata:
        metadata.pop("context_limit")
        removed = True
    return removed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true",
                        help="write the cleaned files (default is a dry run)")
    args = parser.parse_args(argv)

    scanned = 0
    changed = 0
    for path in candidate_files():
        scanned += 1
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"skip  {path.name}: {exc}")
            continue
        if not strip_legacy_key(payload):
            continue
        changed += 1
        verb = "strip" if args.apply else "would strip"
        print(f"{verb} context_limit: {path}")
        if args.apply:
            path.write_text(
                json.dumps(payload, indent=4, ensure_ascii=False),
                encoding="utf-8",
            )

    print(f"\n{scanned} file(s) scanned, {changed} with a legacy context_limit key.")
    if changed and not args.apply:
        print("Re-run with --apply to remove the key.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

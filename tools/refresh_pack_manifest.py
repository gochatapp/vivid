"""Rewrite ROLEPLAYCREATORPACKDATA.md in the configured creator gist.

Publishing a record (Character Generator / Story Creator) already rewrites the
manifest, so this one-off is only needed for a pack published while the manifest
was missing: it reads the pack, counts the records it holds and PATCHes the
stats record in place without touching any record file.

Run:
    python tools/refresh_pack_manifest.py            # write the manifest
    python tools/refresh_pack_manifest.py --dry-run  # print it instead
"""

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from system import config as app_config  # noqa: E402
from system import creator_pack as cp  # noqa: E402


async def refresh(dry_run: bool = False) -> int:
    """Build the manifest from the pack's current files and write it back."""
    settings = app_config.get_creator_pack_config()
    manifest_filename = settings["manifest_filename"]
    try:
        gist = await cp.find_creator_gist()
    except cp.CreatorPackError as exc:
        print(f"No creator pack to refresh: {exc}")
        return 1
    if not gist:
        print("No creator pack found for this token; publish a record first.")
        return 1

    files = gist.get("files") or {}
    creator = str(gist.get("owner") or "") or await cp._creator_login()
    manifest = cp.manifest_markdown(
        creator=creator,
        filenames=set(files) | {manifest_filename},
        character_prefix=settings["character_prefix"],
        story_prefix=settings["story_prefix"],
    )
    data, _body = cp.parse_frontmatter(manifest)
    print(
        f"Pack {gist.get('gist_id')} "
        f"({gist.get('html_url')}): {data.get('records')} record(s), "
        f"{data.get('characters')} character(s), {data.get('stories')} story(ies)"
    )
    if dry_run:
        print("\n" + manifest)
        return 0

    result = await cp.publish_gist_files(
        gist["gist_id"],
        {manifest_filename: manifest},
        existing_names=files,
    )
    print(f"Wrote {manifest_filename} -> {result.get('html_url')}")
    return 0


def main() -> int:
    dry_run = "--dry-run" in sys.argv[1:]
    return asyncio.run(refresh(dry_run))


if __name__ == "__main__":
    sys.exit(main())

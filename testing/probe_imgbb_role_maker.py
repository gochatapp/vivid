"""Diagnose ImgBB thumbnail uploads used by Role Maker's "Publish" button.

Checks three things, in order:
  1. Does IMGBB_API_KEY from config.yaml work against https://api.imgbb.com?
  2. What does POST /api/imgbb/upload (the endpoint role_maker.html calls) return?
  3. What does POST /api/roles/image_upload (the real ImgBB helper) return?

Run:  python testing/probe_imgbb_role_maker.py [base_url]
"""

import asyncio
import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aiohttp  # noqa: E402
import yaml  # noqa: E402

# 1x1 transparent PNG
TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)
DEFAULT_BASE = "http://127.0.0.1:3030"


def key_from_config() -> str:
    with open(ROOT / "config.yaml", "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}
    return str(cfg.get("IMGBB_API_KEY", "") or "").strip()


async def direct_imgbb(api_key: str) -> None:
    print("\n[1] Direct ImgBB API with IMGBB_API_KEY from config.yaml")
    print(f"    key length: {len(api_key)}")
    if not api_key:
        print("    RESULT: no key configured")
        return
    form = aiohttp.FormData()
    form.add_field("key", api_key)
    form.add_field("image", TINY_PNG_B64)
    form.add_field("name", "pychat-probe")
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.imgbb.com/1/upload",
            data=form,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            raw = await resp.text()
            print(f"    HTTP {resp.status}")
            print(f"    body: {raw[:400]}")
            try:
                body = json.loads(raw)
            except Exception:
                body = {}
            if isinstance(body, dict) and body.get("success"):
                print("    RESULT: key is VALID ->", body.get("data", {}).get("url"))
            else:
                print("    RESULT: key was REJECTED by ImgBB")


async def post_json(session: aiohttp.ClientSession, base: str, path: str, payload: dict):
    async with session.post(
        base.rstrip("/") + path,
        json=payload,
        timeout=aiohttp.ClientTimeout(total=90),
    ) as resp:
        raw = await resp.text()
        return resp.status, raw


async def service_probe(base: str) -> None:
    async with aiohttp.ClientSession() as session:
        print(f"\n[2] POST {base}/api/imgbb/upload  (what role_maker.html calls)")
        status, raw = await post_json(
            session, base, "/api/imgbb/upload", {"image_base64": TINY_PNG_B64}
        )
        print(f"    HTTP {status}")
        print(f"    body: {raw[:400]}")
        try:
            body = json.loads(raw)
        except Exception:
            body = {}
        has_link = isinstance(body, dict) and bool(body.get("link"))
        print(f"    response has 'link' key: {has_link}")
        if isinstance(body, dict) and body.get("url"):
            print("    NOTE: returned a relative/local url, not an ImgBB url")

        print(f"\n[3] POST {base}/api/roles/image_upload  host=imgbb (real helper)")
        status, raw = await post_json(
            session,
            base,
            "/api/roles/image_upload",
            {"host": "imgbb", "name": "pychat-probe", "image_base64": TINY_PNG_B64},
        )
        print(f"    HTTP {status}")
        print(f"    body: {raw[:400]}")


async def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_BASE
    api_key = key_from_config()
    await direct_imgbb(api_key)

    print(f"\n[2/3] probing local service at {base}")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(base, timeout=aiohttp.ClientTimeout(total=5)):
                pass
    except Exception as exc:
        print(f"    service not reachable ({exc}); skipping endpoint probes")
        return 0
    await service_probe(base)
    print("\ndecoded test image size:", len(base64.b64decode(TINY_PNG_B64)), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

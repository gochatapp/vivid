"""Regression test: Role Maker's thumbnail upload must reach a real image host.

The Publish button posts the resized 450x450 thumbnail to ``/api/imgbb/upload``
or ``/api/catbox/upload`` and puts the returned URL in a public gist. Those
routes used to be local-storage stubs: they wrote web/role_images/role_img_*.png
and answered ``{"url": "/static/role_images/..."}``, while the page read
``uploaded.link`` — so publishing always died with "imgbb returned no image URL"
(and a relative URL would have been useless in a public gist anyway).

Run:  python testing/test_role_maker_imgbb_upload.py [--live]
      --live also uploads a 1x1 PNG to the real ImgBB API through the app.
"""

import asyncio
import re
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg=="
)
IMGBB_URL = "https://i.ibb.co/abc123/role.jpg"
CATBOX_URL = "https://files.catbox.moe/abc123.jpg"

PASS = 0
FAIL = 0


def check(label, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f"  ({detail})" if detail else ""))


def page_html() -> str:
    return (ROOT / "web" / "role_maker.html").read_text(encoding="utf-8")


def local_image_files() -> set:
    directory = ws.ROLE_IMAGES_DIR
    if not directory.exists():
        return set()
    return {p.name for p in directory.iterdir() if p.is_file()}


async def run_endpoints(live: bool):
    calls = []

    async def fake_imgbb(session, image_base64, name):
        calls.append(("imgbb", image_base64, name))
        return IMGBB_URL

    async def fake_catbox(session, image_base64, name):
        calls.append(("catbox", image_base64, name))
        return CATBOX_URL

    async def failing_imgbb(session, image_base64, name):
        raise RuntimeError("ImgBB upload failed: Invalid API v1 key.")

    before = local_image_files()
    app = ws.create_web_app()

    print("\nPOST /api/imgbb/upload (mocked ImgBB)")
    async with TestClient(TestServer(app)) as client:
        with mock.patch.object(ws, "_imgbb_upload_base64", new=fake_imgbb):
            resp = await client.post(
                "/api/imgbb/upload",
                json={"image_base64": TINY_PNG_B64, "name": "Test Role"},
            )
            status = resp.status
            body = await resp.json()
        check("status 200", status == 200, status)
        check("returns link", body.get("link") == IMGBB_URL, body)
        check("returns url alias", body.get("url") == IMGBB_URL, body)
        check("host reported", body.get("host") == "imgbb", body)
        check("helper received name", bool(calls) and calls[0][2] == "Test Role", calls)

        print("\nPOST /api/catbox/upload (mocked Catbox)")
        with mock.patch.object(ws, "_catbox_upload_base64", new=fake_catbox):
            resp = await client.post(
                "/api/catbox/upload",
                json={"image_base64": TINY_PNG_B64, "name": "Test Role"},
            )
            status = resp.status
            body = await resp.json()
        check("status 200", status == 200, status)
        check("returns link", body.get("link") == CATBOX_URL, body)
        check("host reported", body.get("host") == "catbox", body)

        print("\nImgBB rejection is surfaced as 502")
        with mock.patch.object(ws, "_imgbb_upload_base64", new=failing_imgbb):
            resp = await client.post(
                "/api/imgbb/upload", json={"image_base64": TINY_PNG_B64}
            )
            status = resp.status
            body = await resp.json()
        check("status 502", status == 502, status)
        check("error names the key", "Invalid API v1 key" in str(body.get("error")), body)

        print("\nBad input")
        resp = await client.post("/api/imgbb/upload", json={})
        check("no image_base64 -> 400", resp.status == 400, resp.status)
        resp = await client.post("/api/imgbb/upload", data="not json")
        check("bad JSON -> 400", resp.status == 400, resp.status)

        after = local_image_files()
        check("no local fallback files written", after == before, after - before)

        print("\nMissing IMGBB_API_KEY message")
        with mock.patch.object(ws, "get_imgbb_api_key", return_value=""):
            try:
                await ws._imgbb_upload_base64(mock.Mock(), TINY_PNG_B64, "x")
            except RuntimeError as exc:
                check("mentions IMGBB_API_KEY", "IMGBB_API_KEY" in str(exc), exc)
            else:
                check("raises when no key", False, "no exception")

        if live:
            print("\nLIVE ImgBB upload through the app (real network)")
            async with TestClient(TestServer(ws.create_web_app())) as live_client:
                resp = await live_client.post(
                    "/api/imgbb/upload",
                    json={"image_base64": TINY_PNG_B64, "name": "pychat-probe"},
                )
                status = resp.status
                body = await resp.json()
            check("live status 200", status == 200, (status, body))
            check(
                "live URL points at ImgBB",
                str(body.get("link", "")).startswith("https://i.ibb.co/"),
                body,
            )



def run_page_checks():
    html = page_html()
    print("\nweb/role_maker.html wiring")
    check("still posts to /api/imgbb/upload", '"/api/imgbb/upload"' in html)
    check("still posts to /api/catbox/upload", '"/api/catbox/upload"' in html)
    check(
        "reads link or url",
        re.search(r"uploaded\.link\s*\|\|\s*uploaded\.url", html) is not None,
    )
    check("rejects non-public URLs", re.search(r"\^https\?:", html) is not None)
    check("parses JSON error bodies", "function responseError(res)" in html)
    check(
        "uses responseError for both calls",
        html.count("await responseError(") == 2,
        html.count("await responseError("),
    )


def run_script_syntax():
    html = page_html()
    scripts = re.findall(r"<script>([\s\S]*?)</script>", html)
    print("\ninline <script> syntax")
    check("inline script found", len(scripts) > 0, len(scripts))
    if not scripts:
        return
    tmp = ROOT / "testing" / "_role_maker_inline_check.js"
    tmp.write_text(max(scripts, key=len), encoding="utf-8")
    try:
        import subprocess

        result = subprocess.run(
            ["node", "--check", str(tmp)], capture_output=True, text=True
        )
        check("node --check passes", result.returncode == 0, result.stderr.strip()[:300])
    except FileNotFoundError:
        print("  SKIP  node not installed")
    finally:
        tmp.unlink(missing_ok=True)


def main() -> int:
    live = "--live" in sys.argv[1:]
    run_page_checks()
    run_script_syntax()
    asyncio.run(run_endpoints(live))
    print(f"\n{PASS} passed, {FAIL} failed")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


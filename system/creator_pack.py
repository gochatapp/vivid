"""Creator packs: one GitHub Gist per creator.

A creator pack is a single public Gist that holds every record a creator
publishes. Records are plain Markdown files with a YAML frontmatter block::

    ROLEPLAYCREATORPACKDATA.md   the pack's main record: stats (counts + listings)
    Character_<Slug>.md          one character record
    Story_<Slug>.md              one story record

``ROLEPLAYCREATORPACKDATA.md`` is rewritten on every publish so its frontmatter
counts (``records`` / ``characters`` / ``stories``) and its ``## Characters`` /
``## Stories`` listings always match the pack. It is informational only: a gist
is a creator pack when it holds at least one record file (``has_records()``),
so a gist with just the manifest is not a pack. The first record of a brand-new
account is posted together with the gist itself (manifest included) so GitHub
never sees an empty gist.

New records are immutable. Publishing a name that is already taken never
overwrites the existing file: ``allocate_filename()`` picks ``_2``, ``_3``, ...
instead. The one exception is a byte-identical file, which is linked rather
than duplicated so re-publishing an unchanged record does not litter the Gist.
A character can also be re-edited: ``publish_character(..., replace_filename=)``
replaces that record in place under its own filename, keeping ``published_at``
and ``created`` and bumping ``updated_at``.

Character record::

    ---
    type: character
    name: Nyx
    slug: Nyx
    summary: One or two sentences.
    tags: [sci-fi, pilot]
    thumb: https://i.ibb.co/.../nyx.jpg
    source_url: https://janitorai.com/characters/nyx
    creator_gist: 0123456789abcdef
    published_at: 2026-10-12T09:00:00Z
    ---
    ## Character Profile
    ...
    ## Image Prompt
    ...
    ## Opening Scene
    ...

Story record::

    ---
    type: story
    name: The Last Signal
    slug: The-Last-Signal
    summary: ...
    tags: [sci-fi]
    thumb: https://...
    characters: [Character_Nyx.md, Character_Hale.md]
    scene_images: {Derelict Bridge: https://...}
    creator_gist: 0123456789abcdef
    published_at: 2026-10-12T09:00:00Z
    ---
    ## Story Premise
    ...
    ## Scene 1: Derelict Bridge
    ...

``scene_images`` is an additive, optional map so an element thumbnail survives
publishing, loading the story back into the editor and publishing again.

``source_url`` is optional and only written when the creator pasted the URL of the
bot/role a character was copied from (SpicyChat, JanitorAI, ...). It is there so
the same character is not published twice; a character without one simply has no
``source_url`` key.

Known GitHub limits, surfaced as clear errors instead of silent data loss: a
Gist holds at most 300 files and 1 MB per file.

This module is a *writer* and nothing else: it publishes records into the
creator's own gist. Discovery and indexing of published packs belongs to the
separate ``chatDB`` project (``C:/dev/vivid/chatDB``), whose ``scan_data.py``
finds creator packs by listing curated creators, reading explicit pack ids and
searching ``filename:ROLEPLAYCREATORPACKDATA`` (the manifest written above), so
nothing here polls GitHub or keeps a local catalog.
"""

import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import aiohttp
import yaml

from .config import (
    get_creator_pack_config,
    save_creator_gist_id,
)

GITHUB_API = "https://api.github.com"
HTTP_TIMEOUT = 60
# Hard limits of the Gist API (record files only).
GIST_MAX_FILES = 300
GIST_MAX_FILE_BYTES = 1024 * 1024

RECORD_TYPE_CHARACTER = "character"
RECORD_TYPE_STORY = "story"
RECORD_TYPE_MANIFEST = "creator_pack"


class CreatorPackError(RuntimeError):
    """A creator-pack operation failed; the message is safe to show the user."""


# --- names / slugs ---------------------------------------------------------

def slugify(value: str, fallback: str = "Record") -> str:
    """Turn a display name into a gist-safe, Title-Kebab slug.

    ``"The Last Signal"`` -> ``"The-Last-Signal"``, so the published file name
    still reads like the record it holds.
    """
    words = re.findall(r"[A-Za-z0-9]+", str(value or ""))
    if not words:
        return fallback
    slug = "-".join(word[:1].upper() + word[1:] for word in words)
    return slug[:80]


def allocate_filename(
    existing: Iterable[str], prefix: str, slug: str, extension: str = ".md"
) -> str:
    """First free ``<prefix><slug>[_n].md`` name for a new record."""
    taken = {str(name) for name in (existing or [])}
    stem = f"{prefix}{slug}"
    candidate = f"{stem}{extension}"
    counter = 2
    while candidate in taken:
        candidate = f"{stem}_{counter}{extension}"
        counter += 1
    return candidate


def now_iso() -> str:
    """UTC timestamp in the format the records carry."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize_tags(value: Any) -> List[str]:
    """Accept a list or a comma-separated string and return clean tag labels."""
    if isinstance(value, str):
        parts: Sequence[Any] = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        parts = list(value)
    else:
        parts = []
    tags: List[str] = []
    for part in parts:
        tag = str(part or "").strip()
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def _paragraph(value: Any) -> str:
    """Plain text for a body section (lists are joined with newlines)."""
    if isinstance(value, (list, tuple)):
        value = "\n".join(str(part) for part in value)
    return str(value or "").strip()


def _public_image_url(value: Any) -> str:
    """Keep an image reference only when it is a real public URL.

    A record lives in a public Gist, so an image has to be a link: base64 image
    data (the Character Generator once posted it without the ``data:`` prefix) or
    a local path would bloat the record to hundreds of KB and never render, so it
    is dropped instead of being written.
    """
    text = _paragraph(value)
    if text.lower().startswith(("http://", "https://")):
        return text
    return ""


def first_words(value: Any, limit: int = 50) -> str:
    """First *limit* words of a text: the record's one-line summary."""
    words = _paragraph(value).split()
    if len(words) <= limit:
        return " ".join(words)
    return " ".join(words[:limit]).rstrip(",.;:") + "..."


# --- frontmatter -----------------------------------------------------------

def render_frontmatter(data: Dict[str, Any]) -> str:
    """YAML frontmatter block for a record (keys keep their insertion order)."""
    body = yaml.safe_dump(
        data, sort_keys=False, allow_unicode=True, default_flow_style=False
    ).strip()
    return f"---\n{body}\n---\n"


def parse_frontmatter(text: str) -> Tuple[Dict[str, Any], str]:
    """Split a record into (frontmatter dict, body text)."""
    content = str(text or "").lstrip("\ufeff")
    if not content.startswith("---"):
        return {}, content.strip()
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?", content, re.DOTALL)
    if not match:
        return {}, content.strip()
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    return data, content[match.end():].strip()


def split_sections(body: str) -> List[Tuple[str, str]]:
    """Split a Markdown body into (``## heading``, text) pairs."""
    sections: List[Tuple[str, str]] = []
    heading = ""
    lines: List[str] = []
    for line in str(body or "").splitlines():
        if line.startswith("## "):
            if heading or "".join(lines).strip():
                sections.append((heading, "\n".join(lines).strip()))
            heading = line[3:].strip()
            lines = []
        else:
            lines.append(line)
    if heading or "".join(lines).strip():
        sections.append((heading, "\n".join(lines).strip()))
    return sections


def _section_text(body: str, wanted: str) -> str:
    """Text of the first ``## <wanted>`` section (case-insensitive)."""
    target = wanted.strip().lower()
    for heading, text in split_sections(body):
        if heading.strip().lower() == target:
            return text
    return ""


def build_markdown(
    frontmatter: Dict[str, Any], sections: Sequence[Tuple[str, str]]
) -> str:
    """Record text: frontmatter followed by the non-empty ``##`` sections."""
    parts = [render_frontmatter(frontmatter).rstrip("\n")]
    for heading, text in sections:
        cleaned = _paragraph(text)
        if cleaned:
            parts.append(f"## {heading}\n\n{cleaned}")
    return "\n\n".join(parts).strip() + "\n"


# --- record builders -------------------------------------------------------

def character_markdown(
    *,
    name: str,
    summary: Any = "",
    tags: Any = None,
    thumb: str = "",
    source_url: str = "",
    profile: Any = "",
    image_prompt: Any = "",
    opening_scene: Any = "",
    snapshot: Any = "",
    gist_id: str = "",
    published_at: str = "",
    created: str = "",
    updated_at: str = "",
) -> str:
    """Text of one ``Character_<Slug>.md`` record.

    ``source_url`` is optional: when it is blank the frontmatter key is left out
    entirely, so records that were never copied from another site stay unchanged.

    ``snapshot`` is the original Character Generator description (Section 2) and
    is stored as the ``## Generator Snapshot`` body section; ``created`` and
    ``updated_at`` are only written when they are non-empty, so a brand-new
    record has neither.
    """
    frontmatter: Dict[str, Any] = {
        "type": RECORD_TYPE_CHARACTER,
        "name": _paragraph(name),
        "slug": slugify(name, "Character"),
        "summary": _paragraph(summary),
        "tags": normalize_tags(tags),
        "thumb": _public_image_url(thumb),
    }
    source = _paragraph(source_url)
    if source:
        frontmatter["source_url"] = source
    frontmatter["creator_gist"] = _paragraph(gist_id)
    frontmatter["published_at"] = published_at or now_iso()
    if _paragraph(created):
        frontmatter["created"] = _paragraph(created)
    if _paragraph(updated_at):
        frontmatter["updated_at"] = _paragraph(updated_at)
    return build_markdown(
        frontmatter,
        [
            ("Character Profile", profile),
            ("Image Prompt", image_prompt),
            ("Opening Scene", opening_scene),
            ("Generator Snapshot", snapshot),
        ],
    )


def _scene_title(scene: Dict[str, Any], index: int) -> str:
    title = str(scene.get("name") or scene.get("title") or "").strip()
    return title or f"Scene {index}"


def story_markdown(
    *,
    name: str,
    summary: Any = "",
    tags: Any = None,
    thumb: str = "",
    premise: Any = "",
    scenes: Sequence[Dict[str, Any]] = (),
    character_files: Sequence[str] = (),
    gist_id: str = "",
    published_at: str = "",
) -> str:
    """Text of one ``Story_<Slug>.md`` record."""
    scene_sections: List[Tuple[str, str]] = []
    scene_images: Dict[str, str] = {}
    for index, scene in enumerate(scenes or (), start=1):
        title = _scene_title(scene, index)
        text = _paragraph(scene.get("description") or scene.get("text") or "")
        scene_sections.append((f"Scene {index}: {title}", text))
        image = _public_image_url(scene.get("image") or scene.get("thumb") or "")
        if image:
            scene_images[title] = image

    frontmatter: Dict[str, Any] = {
        "type": RECORD_TYPE_STORY,
        "name": _paragraph(name),
        "slug": slugify(name, "Story"),
        "summary": _paragraph(summary),
        "tags": normalize_tags(tags),
        "thumb": _public_image_url(thumb),
        "characters": [str(item) for item in character_files or ()],
    }
    if scene_images:
        frontmatter["scene_images"] = scene_images
    frontmatter["creator_gist"] = _paragraph(gist_id)
    frontmatter["published_at"] = published_at or now_iso()

    return build_markdown(frontmatter, [("Story Premise", premise)] + scene_sections)


def _listing(items: Sequence[str]) -> str:
    """Markdown bullet list of file names (or a placeholder when empty)."""
    if not items:
        return "_None yet._"
    return "\n".join(f"- `{item}`" for item in items)


def manifest_markdown(
    *,
    creator: str = "",
    filenames: Iterable[str] = (),
    character_prefix: str = "Character_",
    story_prefix: str = "Story_",
) -> str:
    """Text of the ``ROLEPLAYCREATORPACKDATA.md`` stats record (the pack's main file).

    Rewritten on every publish: the frontmatter carries the record counts and
    the body lists every ``Character_*.md`` / ``Story_*.md`` the pack holds.
    """
    names = [str(name) for name in filenames or ()]
    characters = sorted(
        name for name in names
        if name.startswith(character_prefix) and name.lower().endswith(".md")
    )
    stories = sorted(
        name for name in names
        if name.startswith(story_prefix) and name.lower().endswith(".md")
    )
    frontmatter: Dict[str, Any] = {
        "type": RECORD_TYPE_MANIFEST,
        "name": _paragraph(creator) or "Creator Pack",
        "format_version": 1,
        "records": len(characters) + len(stories),
        "characters": len(characters),
        "stories": len(stories),
        "updated_at": now_iso(),
    }
    return build_markdown(
        frontmatter,
        [
            (
                "About",
                "This gist is a creator pack: every record this creator published "
                f"lives here as {character_prefix}*.md or {story_prefix}*.md and is "
                "never overwritten. This file is the pack's main record: the stats "
                "of the pack are rewritten on every publish.",
            ),
            ("Characters", _listing(characters)),
            ("Stories", _listing(stories)),
        ],
    )


# --- record parsers --------------------------------------------------------

def parse_character(text: str) -> Dict[str, Any]:
    """Read a ``Character_*.md`` record back into a plain dict.

    ``original_description`` is the ``## Generator Snapshot`` section (the
    Section 2 description the character was built from), falling back to the
    profile for records published before the snapshot existed. ``gen_snapshot``
    is that section verbatim - empty when the record carries none - so a caller
    can tell "no snapshot" from "empty snapshot".
    """
    data, body = parse_frontmatter(text)
    profile = _section_text(body, "Character Profile") or body
    snapshot = _section_text(body, "Generator Snapshot")
    return {
        "type": str(data.get("type") or RECORD_TYPE_CHARACTER),
        "name": _paragraph(data.get("name")),
        "summary": _paragraph(data.get("summary")),
        "tags": normalize_tags(data.get("tags")),
        "thumb": _public_image_url(data.get("thumb")),
        "source_url": _paragraph(data.get("source_url")),
        "published_at": _paragraph(data.get("published_at")),
        "created": _paragraph(data.get("created")),
        "updated_at": _paragraph(data.get("updated_at")),
        "profile": profile,
        "image_prompt": _section_text(body, "Image Prompt"),
        "opening_scene": _section_text(body, "Opening Scene"),
        "original_description": snapshot or profile,
        "gen_snapshot": snapshot,
    }


_SCENE_HEADING_RE = re.compile(r"^scene\s*\d*\s*[:\-]\s*(.+)$", re.IGNORECASE)


def parse_story(text: str) -> Dict[str, Any]:
    """Read a ``Story_*.md`` record back into a plain dict.

    ``## Story Premise`` is the story description; every other ``##`` section is
    one story element, titled from ``## Scene <n>: <Title>``.
    """
    data, body = parse_frontmatter(text)
    premise = ""
    scenes: List[Dict[str, str]] = []
    for heading, section in split_sections(body):
        if heading.strip().lower() == "story premise":
            premise = section
            continue
        match = _SCENE_HEADING_RE.match(heading.strip())
        title = match.group(1).strip() if match else heading.strip()
        if not title and not section:
            continue
        scenes.append({
            "name": title or f"Scene {len(scenes) + 1}",
            "description": section,
        })

    characters = data.get("characters") or []
    if isinstance(characters, str):
        characters = [characters]
    scene_images = data.get("scene_images") or {}
    if not isinstance(scene_images, dict):
        scene_images = {}
    return {
        "type": str(data.get("type") or RECORD_TYPE_STORY),
        "name": _paragraph(data.get("name")),
        "summary": _paragraph(data.get("summary")),
        "tags": normalize_tags(data.get("tags")),
        "thumb": _public_image_url(data.get("thumb")),
        "published_at": _paragraph(data.get("published_at")),
        "characters": [str(item).strip() for item in characters if str(item).strip()],
        "scene_images": {
            str(key): image
            for key, image in (
                (key, _public_image_url(value)) for key, value in scene_images.items()
            )
            if image
        },
        "premise": premise,
        "scenes": scenes,
    }



# --- GitHub transport ------------------------------------------------------

def _auth_headers(token: str, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Headers for one GitHub API call, authenticated with *token*."""
    if not token:
        raise CreatorPackError(
            "No GitHub token configured. Add one on the Setup page "
            "(Setup -> GitHub token) or set github.token in config.yaml."
        )
    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "Vivid-Chat-Creator-Pack",
    }
    if extra:
        headers.update({str(k): str(v) for k, v in extra.items() if v})
    return headers


def _error_from(response: Dict[str, Any]) -> CreatorPackError:
    """Translate a failed GitHub response into a message the UI can show."""
    status = int(response.get("status") or 0)
    data = response.get("data") or {}
    message = str(data.get("message") or "") if isinstance(data, dict) else ""
    if status == 401:
        return CreatorPackError("GitHub rejected the token (401). Check the token on the Setup page.")
    if status == 403:
        return CreatorPackError(
            "GitHub refused the request (403): rate limit or token scope. "
            "A token with the 'gist' scope lifts the limit to 5000 requests/hour."
        )
    if status == 413:
        return CreatorPackError("GitHub rejected the upload (413): the gist would exceed 1 MB.")
    if status == 422:
        return CreatorPackError(
            message or "GitHub rejected the gist (422): a gist holds at most 300 files."
        )
    if status == 404:
        return CreatorPackError(
            "GitHub could not find that gist (404). It may have been deleted, or "
            "GitHub is hiding it: every gist on an account that has been "
            "auto-flagged answers 404, even to its owner. Open the gist URL in a "
            "browser to check, then publish again."
        )
    if message:
        return CreatorPackError(f"GitHub API error {status}: {message[:200]}")
    return CreatorPackError(f"GitHub API error {status}.")


def describe_error(response: Dict[str, Any]) -> CreatorPackError:
    """Public wrapper for the GitHub error translation (used by the scanner)."""
    return _error_from(response)


async def github_request(
    method: str,
    path: str,
    *,
    body: Optional[Dict[str, Any]] = None,
    extra_headers: Optional[Dict[str, str]] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    """One GitHub API call. Returns ``{status, data, headers}``.

    Every network call in this module goes through here, so tests can stub a
    single function instead of a whole HTTP session.
    """
    token = get_creator_pack_config()["token"] if token is None else token
    headers = _auth_headers(str(token or ""), extra_headers)
    url = path if str(path).startswith("http") else f"{GITHUB_API}{path}"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.request(
                method.upper(),
                url,
                json=body,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT),
            ) as resp:
                text = await resp.text()
                data: Any = {}
                if text:
                    try:
                        data = json.loads(text)
                    except ValueError:
                        data = {"message": text.strip()}
                return {
                    "status": resp.status,
                    "data": data,
                    "headers": resp.headers,
                }
    except aiohttp.ClientError as exc:
        raise CreatorPackError(f"Could not reach GitHub: {exc}") from exc
    except OSError as exc:
        raise CreatorPackError(f"Could not reach GitHub: {exc}") from exc


async def fetch_gist(gist_id: str, *, etag: str = "") -> Dict[str, Any]:
    """Fetch gist metadata. A conditional request returns 304 when unchanged."""
    gist_id = str(gist_id or "").strip()
    if not gist_id:
        raise CreatorPackError("No creator gist id configured yet.")
    response = await github_request(
        "GET", f"/gists/{gist_id}", extra_headers={"If-None-Match": etag} if etag else None
    )
    headers = response.get("headers")
    response["etag"] = str(headers.get("ETag") or "") if headers is not None else ""
    return response


async def fetch_gist_file_text(
    file_info: Dict[str, Any], *, token: Optional[str] = None
) -> str:
    """Text of a gist file, downloading its raw URL when the API truncated it."""
    content = file_info.get("content")
    if content is not None and not file_info.get("truncated"):
        return str(content)
    raw_url = str(file_info.get("raw_url") or "")
    if not raw_url:
        raise CreatorPackError("Gist file cannot be downloaded (no raw URL).")
    response = await github_request("GET", raw_url, token=token)
    if int(response.get("status") or 0) >= 400:
        raise CreatorPackError(
            f"HTTP {response.get('status')} downloading gist file from GitHub."
        )
    data = response.get("data")
    if isinstance(data, dict):
        return str(data.get("message") or "")
    return str(data or "")


async def _creator_login() -> str:
    """Login of the token owner, used as the pack gist description."""
    try:
        response = await github_request("GET", "/user")
    except CreatorPackError:
        return ""
    if int(response.get("status") or 0) >= 400:
        return ""
    data = response.get("data") or {}
    return str(data.get("login") or "") if isinstance(data, dict) else ""



# --- publishing into the pack ----------------------------------------------

def _gist_result(response: Dict[str, Any], gist_id: str) -> Dict[str, Any]:
    """Normalize a successful gist response."""
    data = response.get("data") or {}
    data = data if isinstance(data, dict) else {}
    owner = data.get("owner") or {}
    return {
        "gist_id": gist_id,
        "html_url": str(data.get("html_url") or f"https://gist.github.com/{gist_id}"),
        "files": data.get("files") or {},
        "owner": str(owner.get("login") or "") if isinstance(owner, dict) else "",
        "etag": str(response.get("etag") or ""),
    }


def _gist_owner(gist: Dict[str, Any]) -> str:
    """Login that owns *gist* (``""`` when GitHub did not send an owner)."""
    owner = gist.get("owner")
    return str(owner.get("login") or "") if isinstance(owner, dict) else ""


def _is_own_gist(result: Dict[str, Any], login: str) -> bool:
    """True when the token may publish into *result*'s gist.

    A gist owned by someone else - for example the pack stored in the config of an
    account whose token was replaced - cannot be PATCHed by this token, so it is
    never used. When GitHub does not report an owner, or the login is unknown, the
    gist is trusted and the PATCH result decides.
    """
    owner = str(result.get("owner") or "")
    return not owner or not login or owner.lower() == login.lower()


def _hidden_gist_error(gist_id: str) -> CreatorPackError:
    """Error for a pack the token can list but GitHub refuses to read or update."""
    return CreatorPackError(
        f"GitHub returns 404 for your creator pack gist {gist_id}, although the "
        "account still lists it. That happens when a gist (or the whole account) "
        "is auto-flagged: the owner's gist list still shows it, but the API and "
        f"https://gist.github.com/{gist_id} answer 404 for everyone. Nothing was "
        "written. Open that URL in a browser - if it 404s there too, ask GitHub "
        "support to lift the flag, or publish from a different account/token."
    )


async def account_gists() -> List[Dict[str, Any]]:
    """One page of the gists this token can see (``[]`` when listing is unavailable).

    Used to look for the creator pack before anything is written: publishing must
    reuse the pack the account already has instead of creating a new gist per
    attempt.
    """
    try:
        response = await github_request("GET", "/gists?per_page=100")
    except CreatorPackError:
        return []
    if int(response.get("status") or 0) != 200:
        return []
    data = response.get("data")
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def has_records(
    gist: Dict[str, Any],
    character_prefix: str = "Character_",
    story_prefix: str = "Story_",
) -> bool:
    """True when *gist* holds at least one record file, so it is a creator pack.

    ``Character_*.md`` / ``Story_*.md`` are the pack. The stats manifest
    (``ROLEPLAYCREATORPACKDATA.md``) does not count: a gist holding only that
    file is not a pack.
    """
    files = gist.get("files")
    if not isinstance(files, dict):
        return False
    return any(
        isinstance(name, str)
        and name.lower().endswith(".md")
        and (name.startswith(character_prefix) or name.startswith(story_prefix))
        for name in files
    )


async def readable_creator_pack(
    listed: Sequence[Dict[str, Any]],
    *,
    skip: Iterable[str] = (),
    login: str = "",
    character_prefix: str = "Character_",
    story_prefix: str = "Story_",
) -> Dict[str, Any]:
    """The first listed creator pack this account can still read (``{}`` if none).

    Packs owned by someone else are skipped: only a gist of the token's own
    account can be published into.
    """
    excluded = {str(item) for item in skip or ()}
    for gist in listed or ():
        gist_id = str(gist.get("id") or "")
        if not gist_id or gist_id in excluded:
            continue
        owner = _gist_owner(gist)
        if login and owner and owner.lower() != login.lower():
            continue
        if not has_records(gist, character_prefix, story_prefix):
            continue
        response = await fetch_gist(gist_id)
        if int(response.get("status") or 0) == 200:
            return _gist_result(response, gist_id)
    return {}


def pack_description(login: str) -> str:
    """Gist description of a new pack (the scanner reads it as ``pack_name``)."""
    login = str(login or "").strip()
    return f"{login}'s pack" if login else "Roleplay creator pack"


async def find_creator_gist() -> Dict[str, Any]:
    """The creator's pack gist, or ``{}`` when the account has none yet.

    GitHub is always read before anything is written. The configured gist is
    fetched first; when it is gone, hidden, or owned by another account, the
    account's own gist list is searched for a readable pack (a gist holding a
    record file) so an existing pack is adopted rather than a new one being
    created. Nothing is created here - a new pack is only ever created together
    with its first record (``create_creator_gist``).

    A gist that is still listed but answers 404 is *hidden* (GitHub does that to
    auto-flagged gists). Nothing can be published into it, so that case raises an
    explanation instead of littering the account with another empty pack.
    """
    settings = get_creator_pack_config()
    character_prefix = settings["character_prefix"]
    story_prefix = settings["story_prefix"]
    gist_id = settings["creator_gist_id"]
    login = await _creator_login()
    listed: Optional[List[Dict[str, Any]]] = None

    if gist_id:
        response = await fetch_gist(gist_id)
        status = int(response.get("status") or 0)
        if status == 200:
            result = _gist_result(response, gist_id)
            if _is_own_gist(result, login):
                return result
            # The stored id belongs to another account (a replaced token, or a
            # shared config). GitHub refuses to PATCH a gist this token does not
            # own, so this account gets its own pack instead.
            gist_id = ""
        elif status == 404:
            # 404: either the gist is gone, or GitHub hides it. Read the account's
            # gists before writing anything: adopt a pack that still works, and
            # only report "deleted" for a gist the account no longer lists at all.
            listed = await account_gists()
            adopted = await readable_creator_pack(
                listed, skip={gist_id}, login=login,
                character_prefix=character_prefix, story_prefix=story_prefix,
            )
            if adopted:
                save_creator_gist_id(adopted["gist_id"])
                return adopted
            if any(str(item.get("id") or "") == gist_id for item in listed):
                raise _hidden_gist_error(gist_id)
            gist_id = ""
        else:
            raise _error_from(response)

    if not gist_id and listed is None:
        # No usable pack id: reuse a pack this account already publishes into.
        adopted = await readable_creator_pack(
            await account_gists(), login=login,
            character_prefix=character_prefix, story_prefix=story_prefix,
        )
        if adopted:
            save_creator_gist_id(adopted["gist_id"])
            return adopted
    return {}


async def create_creator_gist(files: Dict[str, str]) -> Dict[str, Any]:
    """Create the creator pack with its first record file(s) in one POST.

    GitHub rejects an empty gist (422), so the first record goes up together
    with the gist. The new id is saved to ``config.yaml``. A brand-new gist
    that GitHub hides straight away (auto-flagged accounts answer 404 for their
    own gists) is remembered and reported instead of failing later with a bare
    404 on the PATCH.
    """
    if not files:
        raise CreatorPackError(
            "Creating a creator pack needs at least one record file "
            "(Character_*.md or Story_*.md)."
        )
    login = await _creator_login()
    response = await github_request(
        "POST",
        "/gists",
        body={
            "description": pack_description(login),
            "public": True,
            "files": {name: {"content": content} for name, content in files.items()},
        },
    )
    if int(response.get("status") or 0) not in (200, 201):
        raise _error_from(response)
    data = response.get("data") or {}
    new_id = str(data.get("id") or "") if isinstance(data, dict) else ""
    if not new_id:
        raise CreatorPackError("GitHub created a gist but did not return its id.")

    # GitHub must be able to read back what it just created.
    check = await fetch_gist(new_id)
    if int(check.get("status") or 0) != 200:
        save_creator_gist_id(new_id)
        raise _hidden_gist_error(new_id)
    save_creator_gist_id(new_id)
    return _gist_result(check, new_id)


async def ensure_creator_gist(
    initial_files: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Return the creator's pack gist, creating it on first use.

    With ``initial_files`` a missing pack is created holding those files (the
    only way to create one); without them a missing pack raises, because a
    record has to be published before a pack exists (the first publish also
    carries the stats manifest).
    """
    gist = await find_creator_gist()
    if gist:
        return gist
    if not initial_files:
        raise CreatorPackError(
            "This account has no creator pack yet; publish a record to create one."
        )
    return await create_creator_gist(initial_files)


def _check_gist_limits(existing_names: Iterable[str], files: Dict[str, str]) -> None:
    """Fail early, with a clear message, on the two hard Gist limits."""
    total = len(set(str(name) for name in existing_names) | set(files))
    if total > GIST_MAX_FILES:
        raise CreatorPackError(
            f"This pack would hold {total} files; GitHub caps a gist at "
            f"{GIST_MAX_FILES}. Publish fewer records per creator."
        )
    for name, content in files.items():
        size = len(str(content).encode("utf-8"))
        if size > GIST_MAX_FILE_BYTES:
            raise CreatorPackError(
                f"{name} is {size // 1024} KB; GitHub caps a single gist file at 1 MB. "
                "Shorten the record and publish again."
            )


async def publish_gist_files(
    gist_id: str,
    files: Dict[str, str],
    *,
    existing_names: Iterable[str] = (),
    description: Optional[str] = None,
) -> Dict[str, Any]:
    """PATCH files into the pack (new records, or a replaced character record).

    Other files are never touched. ``description`` is left alone unless one is
    given, so the pack keeps the name the creator (or scanner) gave it.
    """
    _check_gist_limits(existing_names, files)
    body: Dict[str, Any] = {
        "files": {name: {"content": content} for name, content in files.items()},
    }
    if description:
        body["description"] = description
    response = await github_request("PATCH", f"/gists/{gist_id}", body=body)
    if int(response.get("status") or 0) not in (200, 201):
        raise _error_from(response)
    data = response.get("data") or {}
    data = data if isinstance(data, dict) else {}
    return {
        "gist_id": gist_id,
        "html_url": str(data.get("html_url") or f"https://gist.github.com/{gist_id}"),
        "files": data.get("files") or {},
    }


def _record_signature(text: str) -> str:
    """Comparable form of a record, ignoring the fields that always change."""
    data, body = parse_frontmatter(text)
    for key in ("published_at", "creator_gist", "slug"):
        data.pop(key, None)
    return json.dumps(
        {"frontmatter": data, "body": body}, sort_keys=True, ensure_ascii=False, default=str
    )


def _existing_text(files: Dict[str, Any], name: str) -> str:
    """Text of an already-published file, when the API included it in full."""
    info = files.get(name) or {}
    if not isinstance(info, dict):
        return ""
    content = info.get("content")
    if content is None or info.get("truncated"):
        return ""
    return str(content)


def reserve_record_name(
    files: Dict[str, Any], prefix: str, slug: str, content: str
) -> Tuple[str, bool]:
    """Name for a new record: reuse a byte-identical one, else ``_2``, ``_3``...

    Returns ``(filename, reused)``; ``reused`` means the pack already holds this
    exact record, so nothing has to be uploaded.
    """
    signature = _record_signature(content)
    existing = {str(name) for name in files}
    stem = f"{prefix}{slug}"
    candidate = f"{stem}.md"
    counter = 2
    while candidate in existing:
        if signature and _record_signature(_existing_text(files, candidate)) == signature:
            return candidate, True
        candidate = f"{stem}_{counter}.md"
        counter += 1
    return candidate, False


# --- record payload -------------------------------------------------------


def build_record(
    gist_id: str,
    filename: str,
    kind: str,
    data: Dict[str, Any],
    *,
    raw_url: str = "",
    updated_at: str = "",
    html_url: str = "",
) -> Dict[str, Any]:
    """Response payload for one published record.

    Pure data: publishing already wrote the record into the gist, so this only
    describes what landed (GitHub stamps ``raw_url`` / ``updated_at``). There is
    no local catalog any more — the separate chatDB project indexes published
    packs.
    """
    scenes = data.get("scenes") or []
    return {
        "gist_id": str(gist_id or ""),
        "filename": str(filename or ""),
        "kind": kind,
        "name": str(data.get("name") or filename.rsplit(".", 1)[0]),
        "summary": str(data.get("summary") or ""),
        "tags": list(data.get("tags") or []),
        "thumb": _public_image_url(data.get("thumb")),
        "source_url": str(data.get("source_url") or ""),
        "characters": list(data.get("characters") or []),
        "scenes": [
            str(scene.get("name") or "") for scene in scenes if isinstance(scene, dict)
        ],
        "published_at": str(data.get("published_at") or ""),
        "updated_at": str(updated_at or ""),
        "raw_url": str(raw_url or ""),
        "html_url": str(html_url or ""),
    }


# --- public publishers -----------------------------------------------------


def _file_info(result: Dict[str, Any], files: Dict[str, Any], name: str) -> Dict[str, Any]:
    """Best available metadata for one file after a PATCH."""
    info = (result.get("files") or {}).get(name)
    if not info:
        info = files.get(name) or {}
    return info if isinstance(info, dict) else {}


async def publish_character(
    *,
    name: str,
    summary: Any = "",
    tags: Any = None,
    thumb: str = "",
    source_url: str = "",
    profile: Any = "",
    image_prompt: Any = "",
    opening_scene: Any = "",
    snapshot: Any = "",
    owner: str = "",
    replace_filename: str = "",
) -> Dict[str, Any]:
    """Publish one ``Character_<Slug>.md`` record into the creator pack.

    ``source_url`` is the optional link to the bot/role this character was copied
    from; it is only stored when the creator supplied one. ``snapshot`` is the
    original Character Generator description, kept as ``## Generator Snapshot``.

    New characters get the first free ``Character_<Slug>[_n].md`` name (a
    byte-identical record is linked instead of duplicated). With
    ``replace_filename`` the named record is replaced in place: same filename,
    ``published_at``/``created`` carried over, ``updated_at`` bumped, and the
    result says ``replaced: True``. On a brand-new account the pack gist is
    created with this record and the stats manifest as its first files. The
    ``ROLEPLAYCREATORPACKDATA.md`` manifest is rewritten on every publish.
    """
    display_name = _paragraph(name)
    if not display_name:
        raise CreatorPackError("A character needs a name before it can be published.")

    settings = get_creator_pack_config()
    gist = await find_creator_gist()
    gist_id = str(gist.get("gist_id") or "")
    files = gist.get("files") or {}

    replace_name = str(replace_filename or "").strip()
    replaced = bool(replace_name)
    published_at = ""
    created = ""
    updated_at = ""
    if replaced:
        if not gist_id:
            raise CreatorPackError(
                "This account has no creator pack yet, so there is nothing to replace."
            )
        if not replace_name.startswith(str(settings["character_prefix"])) \
                or not replace_name.lower().endswith(".md"):
            raise CreatorPackError(
                f"{replace_name} is not a {settings['character_prefix']}*.md record."
            )
        if replace_name not in files:
            raise CreatorPackError(
                f"{replace_name} is no longer in your creator pack. "
                "Refresh the Online list and try again."
            )
        previous, _body = parse_frontmatter(_existing_text(files, replace_name))
        published_at = _paragraph(previous.get("published_at"))
        created = _paragraph(previous.get("created"))
        updated_at = now_iso()

    content = character_markdown(
        name=display_name,
        summary=summary if _paragraph(summary) else first_words(profile),
        tags=tags,
        thumb=thumb,
        source_url=source_url,
        profile=profile,
        image_prompt=image_prompt,
        opening_scene=opening_scene,
        snapshot=snapshot,
        gist_id=gist_id,
        published_at=published_at,
        created=created,
        updated_at=updated_at,
    )

    uploads: Dict[str, str] = {}
    reused = False
    if replaced:
        filename = replace_name
        uploads[filename] = content
    else:
        filename, reused = reserve_record_name(
            files, settings["character_prefix"],
            slugify(display_name, "Character"), content,
        )
        if not reused:
            uploads[filename] = content

    # The pack's main record (stats) is rewritten on every publish, including a
    # byte-identical re-publish, so its counts always match the pack.
    manifest = manifest_markdown(
        creator=owner or gist.get("owner") or "",
        filenames=set(files) | set(uploads) | {filename},
        character_prefix=settings["character_prefix"],
        story_prefix=settings["story_prefix"],
    )
    manifest_filename = settings["manifest_filename"]

    if not gist_id:
        # First record of a brand-new account: the pack is created holding the
        # record and the manifest in the same POST (GitHub rejects an empty gist).
        gist = await create_creator_gist(
            {filename: content, manifest_filename: manifest}
        )
        gist_id = gist["gist_id"]
        files = gist.get("files") or {}
        result = {
            "gist_id": gist_id,
            "html_url": str(gist.get("html_url") or ""),
            "files": files,
        }
    else:
        uploads[manifest_filename] = manifest
        result = await publish_gist_files(gist_id, uploads, existing_names=files)

    info = _file_info(result, files, filename)
    record = build_record(
        gist_id,
        filename,
        RECORD_TYPE_CHARACTER,
        parse_character(content),
        raw_url=str(info.get("raw_url") or ""),
        updated_at=str(info.get("updated_at") or ""),
        html_url=str(result.get("html_url") or ""),
    )

    return {
        "gist_id": gist_id,
        "html_url": str(result.get("html_url") or gist.get("html_url") or ""),
        "filename": filename,
        "name": display_name,
        "reused": reused,
        "replaced": replaced,
        "raw_url": record["raw_url"],
        "record": record,
    }



async def publish_story(
    *,
    name: str,
    summary: Any = "",
    tags: Any = None,
    thumb: str = "",
    premise: Any = "",
    scenes: Sequence[Dict[str, Any]] = (),
    characters: Sequence[Dict[str, Any]] = (),
    owner: str = "",
) -> Dict[str, Any]:
    """Publish one ``Story_<Slug>.md`` record plus its cast into the pack.

    Every cast member becomes its own immutable ``Character_<Slug>.md`` record
    and is linked from the story's ``characters:`` frontmatter. The
    ``ROLEPLAYCREATORPACKDATA.md`` stats manifest is rewritten on every publish.
    """
    display_name = _paragraph(name)
    if not display_name:
        raise CreatorPackError("A story needs a name before it can be published.")

    settings = get_creator_pack_config()
    gist = await find_creator_gist()
    gist_id = str(gist.get("gist_id") or "")
    files = gist.get("files") or {}
    uploads: Dict[str, str] = {}
    available = {str(key): value for key, value in files.items()}

    cast_results: List[Dict[str, Any]] = []
    cast_files: List[str] = []
    for item in characters or ():
        if not isinstance(item, dict):
            continue
        cast_name = _paragraph(item.get("name"))
        if not cast_name:
            continue
        cast_content = character_markdown(
            name=cast_name,
            summary=item.get("summary")
            or first_words(item.get("description") or item.get("profile") or ""),
            tags=item.get("tags") or tags,
            thumb=str(item.get("thumb") or ""),
            profile=item.get("description") or item.get("profile") or "",
            gist_id=gist_id,
        )
        cast_file, cast_reused = reserve_record_name(
            available,
            settings["character_prefix"],
            slugify(cast_name, "Character"),
            cast_content,
        )
        if not cast_reused:
            uploads[cast_file] = cast_content
            available[cast_file] = {"content": cast_content}
        cast_files.append(cast_file)
        cast_results.append({
            "filename": cast_file,
            "name": cast_name,
            "reused": cast_reused,
            "content": cast_content,
        })

    content = story_markdown(
        name=display_name,
        summary=summary if _paragraph(summary) else first_words(premise),
        tags=tags,
        thumb=thumb,
        premise=premise,
        scenes=scenes,
        character_files=cast_files,
        gist_id=gist_id,
    )
    story_file, story_reused = reserve_record_name(
        available, settings["story_prefix"], slugify(display_name, "Story"), content
    )
    if not story_reused:
        uploads[story_file] = content

    # The pack's main record (stats) is rewritten on every publish, including a
    # byte-identical re-publish, so its counts always match the pack.
    manifest = manifest_markdown(
        creator=owner or gist.get("owner") or "",
        filenames=set(files) | set(uploads) | {story_file},
        character_prefix=settings["character_prefix"],
        story_prefix=settings["story_prefix"],
    )
    manifest_filename = settings["manifest_filename"]

    if not gist_id:
        # First records of a brand-new account: the pack is created holding
        # this story, its cast and the manifest.
        first_files = dict(uploads or {story_file: content})
        first_files[manifest_filename] = manifest
        gist = await create_creator_gist(first_files)
        gist_id = gist["gist_id"]
        files = gist.get("files") or {}
        result = {
            "gist_id": gist_id,
            "html_url": str(gist.get("html_url") or ""),
            "files": files,
        }
    else:
        uploads[manifest_filename] = manifest
        result = await publish_gist_files(gist_id, uploads, existing_names=files)
    html_url = str(result.get("html_url") or gist.get("html_url") or "")

    story_info = _file_info(result, files, story_file)
    story_record = build_record(
        gist_id,
        story_file,
        RECORD_TYPE_STORY,
        parse_story(content),
        raw_url=str(story_info.get("raw_url") or ""),
        updated_at=str(story_info.get("updated_at") or ""),
        html_url=html_url,
    )

    return {
        "gist_id": gist_id,
        "html_url": html_url,
        "filename": story_file,
        "name": display_name,
        "reused": story_reused,
        "raw_url": story_record["raw_url"],
        "characters": [
            {"filename": cast["filename"], "name": cast["name"], "reused": cast["reused"]}
            for cast in cast_results
        ],
        "record": story_record,
    }


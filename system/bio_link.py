"""Resolve and open the gist record behind an installed role or persona.

Installed definitions are named ``<Name>!<gist_id>``. A creator-pack gist can
hold many records (one per character), so opening the right record means both
knowing whether the caller asked for a role or a persona and matching the
installed name against the record file (``Character_<Slug>.md`` or a legacy
``GOCHATAPP*TAG_*`` file).
"""

from __future__ import annotations

import re
import webbrowser
from typing import Any, Dict, Iterable, List

import aiohttp

from .config import CONFIG

GIST_ID_RE = re.compile(r"[0-9a-fA-F]{16,}")
INSTALLED_SUFFIX_RE = re.compile(r"!([0-9a-fA-F]{16,})$")
GIST_PAGE_URL = "https://gist.github.com/{gist_id}"
GIST_API_URL = "https://api.github.com/gists/{gist_id}"

ROLE_TAG_PREFIX = "GOCHATAPPROLETAG_"
PERSONA_TAG_PREFIX = "GOCHATAPPPERSONATAG_"
CHARACTER_TAG_PREFIX = "GOCHATAPPCHARACTERTAG_"
CHARACTER_PREFIX = "Character_"
_RECORD_PREFIXES = (
    CHARACTER_PREFIX,
    ROLE_TAG_PREFIX,
    PERSONA_TAG_PREFIX,
    CHARACTER_TAG_PREFIX,
)
_NON_RECORD_FILES = {
    "thumb.md",
    "image_prompt.md",
    "image_desc.md",
    "image.md",
    "roleplaycreatorpackdata.md",
}
_NON_RECORD_SUFFIXES = (
    "+opening_scene.md",
    "+opening_scene.txt",
    ".gist_id",
    ".image",
    ".image_desc",
)


def installed_gist_id(stem: str) -> str:
    """Return the gist id from an installed name like ``Role!<gist_id>``."""
    match = INSTALLED_SUFFIX_RE.search(str(stem or "").strip())
    return match.group(1).lower() if match else ""


def compact_name(value: str) -> str:
    """Lowercase alphanumeric key used to compare role/persona names."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def gist_file_anchor(filename: str) -> str:
    """GitHub's anchor for one file inside a gist page."""
    name = str(filename or "").strip().rsplit("/", 1)[-1].lower()
    if not name:
        return ""
    anchor = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    return f"file-{anchor}" if anchor else ""


def build_gist_url(gist_id: str, record_filename: str = "") -> str:
    """Gist page URL, deep-linked to *record_filename* when given."""
    gist_id = str(gist_id or "").strip()
    url = GIST_PAGE_URL.format(gist_id=gist_id)
    anchor = gist_file_anchor(record_filename)
    return f"{url}#{anchor}" if anchor else url


def open_in_browser(url: str) -> bool:
    """Open *url* in the host's default browser; never raises."""
    try:
        opener = getattr(webbrowser, "open")
        return bool(opener(url, new=2))
    except Exception as exc:
        print(f"⚠️ Could not open browser for {url}: {exc}")
        return False


def _github_headers() -> dict:
    headers = {
        "User-Agent": "Vivid-Chat-Bio",
        "Accept": "application/vnd.github+json",
    }
    token = str(CONFIG.get("GITHUB_TOKEN", "") or "").strip()
    if token and token != "your-github-token":
        headers["Authorization"] = f"token {token}"
    return headers


async def fetch_gist_files(gist_id: str) -> Dict[str, Any]:
    """Return the gist's ``files`` map, or ``{}`` when GitHub fails."""
    url = GIST_API_URL.format(gist_id=str(gist_id or "").strip())
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession() as session:
        async with session.get(
            url, headers=_github_headers(), timeout=timeout
        ) as resp:
            if resp.status >= 400:
                return {}
            data = await resp.json()
    files = data.get("files") if isinstance(data, dict) else None
    return files if isinstance(files, dict) else {}


def _file_content(file_info: Any) -> str:
    if not isinstance(file_info, dict):
        return ""
    content = file_info.get("content")
    return content if isinstance(content, str) else ""


def _frontmatter_field(content: str, key: str) -> str:
    match = re.search(
        rf"^{re.escape(key)}\s*:\s*(.+)$",
        content,
        re.MULTILINE | re.IGNORECASE,
    )
    if not match:
        return ""
    return match.group(1).strip().strip("'\"")


def _content_names(content: str) -> List[str]:
    """Names declared by a record's frontmatter or plain profile header."""
    names: List[str] = []
    if not content:
        return names
    block = re.match(r"^\ufeff?---\s*\n(.*?)\n---", content, re.DOTALL)
    if block:
        frontmatter = block.group(1)
        for key in ("name", "slug"):
            value = _frontmatter_field(frontmatter, key)
            if value:
                names.append(value)
        return names
    name = _frontmatter_field(content[:1200], "name")
    if name:
        names.append(name)
    return names


def _strip_record_prefix(stem: str) -> str:
    for prefix in _RECORD_PREFIXES:
        if stem.startswith(prefix):
            return stem[len(prefix):]
    return stem


def _is_record_file(filename: str, file_info: Any) -> bool:
    lower = str(filename or "").lower()
    name = lower.rsplit("/", 1)[-1]
    if not name or name in _NON_RECORD_FILES:
        return False
    if name.endswith(_NON_RECORD_SUFFIXES):
        return False
    if not name.endswith((".md", ".txt")):
        return False
    if lower.startswith("story_"):
        return False
    if lower.startswith(_RECORD_PREFIXES):
        return True
    content = _file_content(file_info)
    if content and re.search(
        r"^type\s*:\s*character\s*$", content[:2000], re.MULTILINE | re.IGNORECASE
    ):
        return True
    return False


def _candidate_names(filename: str, file_info: Any) -> List[str]:
    name = str(filename or "").rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0]
    base = _strip_record_prefix(stem)
    names = [base]
    deduped = re.sub(r"_\d+$", "", base)
    if deduped != base:
        names.append(deduped)
    names.extend(_content_names(_file_content(file_info)))
    return names


def _score_candidate(
    filename: str,
    file_info: Any,
    match_keys: Iterable[str],
    kind: str,
) -> int:
    keys = {key for key in match_keys if key}
    if not keys:
        return 0
    score = 0
    for name in _candidate_names(filename, file_info):
        compact = compact_name(name)
        if not compact:
            continue
        if compact in keys:
            score = max(score, 100)
        elif any(compact.startswith(key) or key.startswith(compact) for key in keys):
            score = max(score, 60)
    if not score:
        return 0

    lower = str(filename or "").lower()
    if kind == "role" and lower.startswith(
        (ROLE_TAG_PREFIX.lower(), CHARACTER_TAG_PREFIX.lower())
    ):
        score += 5
    elif kind == "persona" and lower.startswith(
        (PERSONA_TAG_PREFIX.lower(), CHARACTER_TAG_PREFIX.lower())
    ):
        score += 5
    elif lower.startswith(CHARACTER_PREFIX.lower()):
        score += 2
    return score


def pick_record_file(
    files: Dict[str, Any],
    match_names: Iterable[str],
    kind: str = "",
) -> str:
    """Choose the record filename inside *files* for *match_names*."""
    if not isinstance(files, dict) or not files:
        return ""

    match_keys = {
        compact_name(name) for name in match_names or () if compact_name(name)
    }
    candidates = [
        (filename, file_info)
        for filename, file_info in files.items()
        if _is_record_file(filename, file_info)
    ]
    if not candidates:
        # Fall back to a single plain text record (older hand-made gists).
        plain = [
            (filename, info)
            for filename, info in files.items()
            if str(filename or "").lower().endswith((".md", ".txt"))
            and str(filename or "").lower().rsplit("/", 1)[-1]
            not in _NON_RECORD_FILES
            and not str(filename or "").lower().startswith("story_")
            and not str(filename or "").lower().endswith(_NON_RECORD_SUFFIXES)
        ]
        candidates = plain

    scored = []
    for filename, file_info in candidates:
        score = _score_candidate(filename, file_info, match_keys, kind)
        if score:
            scored.append((score, filename))
    if scored:
        scored.sort(key=lambda item: (-item[0], item[1].casefold()))
        return scored[0][1]

    # A gist with exactly one record can be deep-linked even without a name
    # match (e.g. a renamed local file whose content has no Name: header).
    if len(candidates) == 1:
        return candidates[0][0]
    return ""


async def resolve_record_file(
    gist_id: str,
    match_names: Iterable[str],
    kind: str = "",
) -> str:
    """Fetch *gist_id* and return the matching record filename (or ``''``)."""
    gist_id = str(gist_id or "").strip()
    if not gist_id:
        return ""
    try:
        files = await fetch_gist_files(gist_id)
    except Exception as exc:
        print(f"⚠️ Bio gist lookup failed for {gist_id}: {exc}")
        return ""
    return pick_record_file(files, match_names, kind)

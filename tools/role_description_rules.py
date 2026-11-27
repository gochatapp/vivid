"""
Shared Role Description requirements for the SpicyChat converter.

The converted Role Description is saved as the bot's role file, so it is written
as a full character sheet instead of the raw Personality + Example Dialogues
paste: a Name / Age / Gender / Location header followed by a long write-up.
SpicyChat cards often never state an age, gender, surname or setting, so the LLM
is explicitly allowed to invent them as long as it stays faithful to the
personality that *is* in the paste.

Everything here is used by ``tools/spicychat_converter.py`` only; editing this
module changes the converter's prompt and its safety-net formatting at once.
"""

import re

# A converted role has to carry a personality, not a blurb: 400 words is the
# floor the LLM is asked for and the retry threshold checked after the call.
ROLE_DESCRIPTION_MIN_WORDS = 400

# The labelled header every role description must open with, in this order.
ROLE_DESCRIPTION_FIELDS = ("Name", "Age", "Gender", "Location / Setting")

# Spelling variants the model (or a hand edit) may use for each label.
_FIELD_ALIASES = {
    "Name": ("Name",),
    "Age": ("Age",),
    "Gender": ("Gender", "Gender / Pronouns"),
    "Location / Setting": ("Location / Setting", "Location"),
}

_FIELD_PATTERNS = {
    field: re.compile(
        r"^\s*(?:\*\*|__)?\s*(?:"
        + "|".join(re.escape(alias) for alias in aliases)
        + r")\s*(?:\*\*|__)?\s*:",
        re.IGNORECASE | re.MULTILINE,
    )
    for field, aliases in _FIELD_ALIASES.items()
}

# The value behind the ``Name:`` label. The converter reads the surname the
# model invented there and promotes it to the Role Name.
_NAME_LINE_RE = re.compile(
    r"^\s*(?:\*\*|__)?\s*Name\s*(?:\*\*|__)?\s*:\s*(.+)$",
    re.IGNORECASE | re.MULTILINE,
)

# One word of a personal name: letters plus the hyphens/apostrophes that show up
# in real surnames (O'Brien, Delacroix-Vance).
_NAME_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’-]+")

# The labelled line the model writes when it could not decide on a name.
_UNSET_NAMES = {"unspecified", "unknown", "unnamed", "not specified", "none", "n/a", "na", "tbd"}

# What the instructions tell the model to write.
ROLE_DESCRIPTION_RULES = (
    f"Write a full role description of at least {ROLE_DESCRIPTION_MIN_WORDS} words "
    "(longer is fine) -- never a short summary and never a bare list of traits. "
    "You may invent details that fit the character whenever the source text "
    "leaves them out: a surname when the source only gives a first name, age, "
    "gender, home city and setting, occupation, history, daily habits, how they "
    "met the player. Invent freely, but stay consistent with the personality, "
    "quirks, speech style and example dialogues the source does provide."
)

ROLE_DESCRIPTION_FORMAT = (
    "Open with these four labelled lines, in this exact order, before any other "
    "text (blank line between each):\n"
    "Name: <the character's full name -- invent a fitting surname when only a "
    "first name is known>\n"
    "Age: <age or age range>\n"
    "Gender: <gender>\n"
    "Location / Setting: <where they live and where the scene takes place>"
)


def word_count(text: str) -> int:
    """Number of whitespace-separated words in ``text``."""
    return len((text or "").split())


def has_role_description_field(text: str, field: str) -> bool:
    """True when ``text`` contains ``field`` as its own ``Label:`` line."""
    pattern = _FIELD_PATTERNS.get(field)
    return bool(pattern and pattern.search(text or ""))


def missing_role_description_fields(text: str) -> list:
    """Labels from ``ROLE_DESCRIPTION_FIELDS`` that ``text`` never spells out."""
    return [f for f in ROLE_DESCRIPTION_FIELDS if not has_role_description_field(text, f)]


def _clean_name_value(value: str) -> str:
    """Trim the chrome models put around the ``Name:`` value."""
    value = (value or "").split("(")[0]
    value = value.split(",")[0]
    value = re.sub(r"\s+", " ", value)
    return value.strip(" \t\r\n\"'`*_.,;:!?–—-")


def role_description_name(text: str, base: str = "") -> str:
    """Personal name the description's ``Name:`` line declares ('' when unsure).

    The converter asks the LLM to complete a first-name-only character with an
    invented surname, so the ``Name:`` line is where that surname shows up and
    where the Role Name box reads it from. Only a plausible 1-3 word personal
    name is accepted; anything else (``Unspecified``, a sentence, a name with a
    stray age in it) returns ``''`` and the caller keeps the name it already had.

    ``base`` is the name the converter resolved before the description was
    written. When it is given, the result has to start with it, so a model that
    renames the character outright cannot slip a different person into the Role
    Name box.
    """
    match = _NAME_LINE_RE.search(text or "")
    if not match:
        return ""
    value = _clean_name_value(match.group(1))
    tokens = value.split()
    if not 1 <= len(tokens) <= 3 or len(value) > 40:
        return ""
    if value.lower() in _UNSET_NAMES:
        return ""
    if not all(_NAME_TOKEN_RE.fullmatch(token) for token in tokens):
        return ""
    base_tokens = (base or "").split()
    if base_tokens and [token.lower() for token in tokens[:len(base_tokens)]] != [
        token.lower() for token in base_tokens
    ]:
        return ""
    return value


def role_description_header(name: str = "") -> str:
    """The four labelled lines, filled with what the converter actually knows."""
    values = {
        "Name": (name or "").strip() or "Unspecified",
        "Age": "Unspecified",
        "Gender": "Unspecified",
        "Location / Setting": "Unspecified",
    }
    return "\n\n".join(f"{field}: {values[field]}" for field in ROLE_DESCRIPTION_FIELDS)


def ensure_role_description_header(text: str, name: str = "") -> str:
    """Prepend any labelled line the model skipped, keeping the field order.

    The LLM is asked to invent age/gender/setting, so this is only the safety
    net for a model that answers without the header at all.
    """
    body = (text or "").strip()
    missing = missing_role_description_fields(body)
    if not missing:
        return body
    values = {"Name": (name or "").strip() or "Unspecified"}
    lines = [
        f"{field}: {values.get(field, 'Unspecified')}"
        for field in ROLE_DESCRIPTION_FIELDS
        if field in missing
    ]
    header = "\n\n".join(lines)
    return f"{header}\n\n{body}".strip() if body else header


# One "Label: value" line of the header block, using any accepted spelling.
_HEADER_LINE_RE = re.compile(
    r"^\s*(?:\*\*|__)?\s*(?:"
    + "|".join(
        re.escape(alias)
        for aliases in _FIELD_ALIASES.values()
        for alias in aliases
    )
    + r")\s*(?:\*\*|__)?\s*:",
    re.IGNORECASE,
)


def strip_role_description_header(text: str) -> str:
    """Drop the leading ``Label:`` header block, leaving the prose behind.

    The no-LLM summary and image-prompt fallbacks reuse the description as raw
    material, and "Name: .../Age: ..." must not leak into a summary or become
    the subject of a portrait prompt.
    """
    lines = (text or "").splitlines()
    index = 0
    while index < len(lines) and (
        not lines[index].strip() or _HEADER_LINE_RE.match(lines[index])
    ):
        index += 1
    return "\n".join(lines[index:]).strip()


def role_description_fallback(source: str, name: str = "") -> str:
    """No-LLM role description: the header plus the untranslated source text.

    Nothing can be invented without a model, so the word floor is not enforced
    here -- the paste is kept verbatim underneath the labelled header.
    """
    body = (source or "").strip()
    header = role_description_header(name)
    return f"{header}\n\n{body}".strip() if body else header

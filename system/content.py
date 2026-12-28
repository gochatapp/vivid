"""
Content loading helpers for roles, personas, characters, story elements, and scenes.
Extracted from vivid.py content functions.
"""

import re
from pathlib import Path
from typing import Optional

from .config import (
    CHAT_ROLES_DIR,
    ROLES_DIR,
    CHAT_PERSONAS_DIR,
    STORIES_DIR,
    BASE_DIR,
)
from .bot_instance import get_current_default_bot
from .chat_files import find_chat_persona_file, find_chat_role_file


def display_name(file_or_role_name: str) -> str:
    """Human-readable character name from a role/persona file stem.

    ``Chloe-Miller!22ceb...`` becomes ``Chloe Miller`` so the system prompt can
    name the played character and the user's character instead of only tagging
    anonymous blocks. ``!`` separates the Gist id and ``+opening_scene`` is a
    sidecar suffix, so both are stripped.
    """
    stem = (file_or_role_name or "").split("!", 1)[0]
    stem = stem.replace("+opening_scene", "").replace("_", " ").replace("-", " ")
    return " ".join(stem.split())


def _user_turn_rules(persona_display: str) -> str:
    """Rules that stop the model from writing the user's character for them."""
    if persona_display:
        return (
            f"The human player writes {persona_display} in the first person, so every user "
            f"message is {persona_display}'s own words, thoughts and actions.\n"
            "You will not talk as the persona of the user, and you will not speak, narrate, "
            f"think, or act for the user's persona. Never write {persona_display}'s dialogue, "
            "thoughts, feelings, body or actions, and never continue the user's turn for them.\n"
        )
    return (
        "The human player writes their own character in the first person. You will not talk "
        "as the persona of the user, and you will not speak, narrate, think, or act for the "
        "user's persona. Never write the user's dialogue, thoughts, feelings, body or actions, "
        "and never continue the user's turn for them.\n"
    )


def substitute_names(text: str, role_name: str = "", persona_name: str = "") -> str:
    """Replaces the ``{{user}}``/``{{char}}`` placeholders used by role sheets.

    Installed sheets refer to the player as ``{{user}}`` and to the played
    character as ``{{char}}``. Left unresolved, the model reads the braces as
    literal text (and sometimes invents a name for them), so they are expanded
    to the real display names before the prompt is built.
    """
    if not text:
        return text
    role_display = display_name(role_name) or "the character"
    persona_display = display_name(persona_name) or "the user"
    for token in ("{{user}}", "{{User}}", "{{USER}}"):
        text = text.replace(token, persona_display)
    for token in ("{{char}}", "{{Char}}", "{{CHAR}}"):
        text = text.replace(token, role_display)
    return text


def build_role_block(content: str, role_name: str, persona_name: str = "") -> str:
    """Wraps a role sheet in a named, delimited block with the identity rules.

    The block opens by naming the character being played and closes with a
    delimiter, so the persona that follows is never read as part of the role.
    """
    role_display = display_name(role_name) or "the character"
    return (
        f"You will answer as the character described in the ROLE section below: {role_display}.\n"
        f"You play {role_display} only.\n"
        f"{_user_turn_rules(display_name(persona_name))}"
        f"\nROLE:\n{content}\n\n[END OF ROLE: {role_display}]\n"
    )


def build_persona_block(content: str, persona_name: str) -> str:
    """Wraps a persona sheet as reference-only, named and delimited user context."""
    persona_display = display_name(persona_name) or "the user"
    return (
        f"USER PERSONA - context for the user, not a character for you to portray. "
        f"The human player is {persona_display}.\n"
        f"You will not answer as this persona or speak dialogue for the user. Never write "
        f"{persona_display}'s dialogue, thoughts, feelings, body or actions.\n"
        f"\n[USER PERSONA: {persona_display} - reference only, DO NOT PORTRAY]\n{content}\n"
        f"[END OF USER PERSONA: {persona_display}]\n"
    )


# A role sheet written by the Character Generator carries its own rating
# fields ("Content Rating:", "Scene Intensity:", "Adult Age Rule:"). These are
# the same values contentRatingTag() in web/character_gen.html turns into the
# store's SFW/NSFW/Mature/18+ tags. The chat listing is binary, so Mature and
# 18+ fold into NSFW, matching NSFW_RATING_TAGS in web/app.js.
ROLE_NSFW_CONTENT_RATINGS = {"explicit adult", "graphic adult"}
ROLE_SFW_CONTENT_RATINGS = {"suggestive"}
ROLE_NSFW_SCENE_INTENSITIES = {"explicit", "graphic"}
ROLE_SFW_SCENE_INTENSITIES = {"romantic", "suggestive"}
ROLE_ADULT_AGE_RULES = {"18+ only", "21+ only"}
ROLE_RATING_FIELDS = ("content rating", "scene intensity", "adult age rule")


def role_rating_from_content(content: str) -> str:
    """Returns "SFW" or "NSFW" from a role sheet's own rating record fields.

    Content Rating wins when present, then Scene Intensity, then the Adult Age
    Rule - the same precedence as the Character Generator. A sheet with no
    rating fields counts as SFW, matching the store browser where an untagged
    card is SFW.
    """
    fields = {}
    for line in (content or "").splitlines():
        label, sep, value = line.partition(":")
        if not sep:
            continue
        key = label.strip().casefold()
        if key in ROLE_RATING_FIELDS:
            fields[key] = value.strip().casefold()

    rating = fields.get("content rating", "")
    if rating in ROLE_NSFW_CONTENT_RATINGS:
        return "NSFW"
    if rating in ROLE_SFW_CONTENT_RATINGS:
        return "SFW"
    intensity = fields.get("scene intensity", "")
    if intensity in ROLE_NSFW_SCENE_INTENSITIES:
        return "NSFW"
    if intensity in ROLE_SFW_SCENE_INTENSITIES:
        return "SFW"
    if fields.get("adult age rule", "") in ROLE_ADULT_AGE_RULES:
        return "NSFW"
    return "SFW"


def get_role_rating(role_file: Optional[Path]) -> str:
    """Returns "SFW"/"NSFW" for a role definition file (SFW when unreadable)."""
    if role_file is None:
        return "SFW"
    try:
        content = role_file.read_text(encoding="utf-8")
    except OSError:
        return "SFW"
    return role_rating_from_content(content)


def get_role_content(role_name: str, persona_name: str = "") -> str:
    """
    Reads the persona/role definition from a .txt or .md file and wraps it in a
    named, delimited block.
    Returns a fallback string if the role file is missing.
    Supports both local files and Gist-backed files (name!gist_id.txt).
    """
    role_file = find_chat_role_file(role_name, CHAT_ROLES_DIR)
    if role_file:
        content = role_file.read_text(encoding='utf-8').strip()
        if not content:
            return "You are a helpful AI assistant."
        return build_role_block(
            substitute_names(content, role_name, persona_name), role_name, persona_name
        )
    return "You are a helpful AI assistant."


def get_persona_content(persona_name: str) -> str:
    """
    Reads the persona definition from a .txt or .md file in the personas directory
    and wraps it as reference-only context for the played character.
    Returns empty string if the persona file is missing.
    """
    if not persona_name:
        return ""
    persona_file = find_chat_persona_file(persona_name, CHAT_PERSONAS_DIR)
    if persona_file:
        content = persona_file.read_text(encoding='utf-8').strip()
        if not content:
            return ""
        return build_persona_block(substitute_names(content, "", persona_name), persona_name)
    return ""


def get_story_characters_dir(active_story: str = "") -> Optional[Path]:
    """Returns the characters directory for the active story."""
    story = active_story or getattr(get_current_default_bot(), 'active_story', "")
    if story:
        return STORIES_DIR / story / "characters"
    return None


def get_story_elements_dir(active_story: str = "") -> Optional[Path]:
    """Returns the story elements directory for the active story."""
    story = active_story or getattr(get_current_default_bot(), 'active_story', "")
    if story:
        return STORIES_DIR / story / "storyelements"
    return None


def get_character_content(char_name: str, active_story: str = "") -> str:
    """
    Reads the character description from a .txt file in the active story's characters directory.
    Only works in story mode with an active story selected.
    """
    chars_dir = get_story_characters_dir(active_story)
    if not chars_dir or not chars_dir.exists():
        return ""
    char_file = chars_dir / f"{char_name}.txt"
    if char_file.exists():
        return char_file.read_text(encoding='utf-8').strip()
    return ""


def get_element_content(element_name: str, active_story: str = "") -> str:
    """
    Reads the story element (location, item, etc.) description from a .txt file
    in the active story's storyelements directory.
    Only works in story mode with an active story selected.
    """
    elements_dir = get_story_elements_dir(active_story)
    if not elements_dir or not elements_dir.exists():
        return ""
    element_file = elements_dir / f"{element_name}.txt"
    if element_file.exists():
        return element_file.read_text(encoding='utf-8').strip()
    return ""


def get_scene_content(scene_name: str) -> str:
    """Reads legacy scene description from scenes directory."""
    scene_file = BASE_DIR / "scenes" / f"{scene_name}.txt"
    if scene_file.exists():
        return scene_file.read_text(encoding='utf-8').strip()
    return ""


def get_opening_scene(role_name: str) -> str:
    """
    Reads the opening scene for a role from the roles directory.
    Looks for {role_name}+opening_scene.md format (e.g., assistant_nsfw!abc123+opening_scene.md)
    and falls back to the legacy .txt sidecar for roles installed before the switch.
    Returns empty string if not found.
    """
    for suffix in (".md", ".txt"):
        opening_scene_file = CHAT_ROLES_DIR / f"{role_name}+opening_scene{suffix}"
        if opening_scene_file.exists():
            return opening_scene_file.read_text(encoding='utf-8').strip()
    return ""


# Backward compatibility aliases (these take no args, use default bot's active_story)
def get_character_content_legacy(char_name: str) -> str:
    """
    Reads the character description from a .txt file in the active story's characters directory.
    Only works in story mode with an active story selected.
    """
    chars_dir = get_story_characters_dir()
    if not chars_dir or not chars_dir.exists():
        return ""
    char_file = chars_dir / f"{char_name}.txt"
    if char_file.exists():
        return char_file.read_text(encoding='utf-8').strip()
    return ""


def get_element_content_legacy(element_name: str) -> str:
    """
    Reads the story element (location, item, etc.) description from a .txt file
    in the active story's storyelements directory.
    Only works in story mode with an active story selected.
    """
    elements_dir = get_story_elements_dir()
    if not elements_dir or not elements_dir.exists():
        return ""
    element_file = elements_dir / f"{element_name}.txt"
    if element_file.exists():
        return element_file.read_text(encoding='utf-8').strip()
    return ""
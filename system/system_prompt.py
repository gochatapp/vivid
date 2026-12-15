"""
Single source of truth for the chat/story system prompt.

Every path that talks to the model (normal turn, `.reload`, `.clear`/`.reset`,
role switch, story load, web status) used to assemble its own prompt, and each
variant ordered the pieces differently: the persona sheet could end up as the
last character-formatted text the model read, with no delimiter telling it that
the persona is the *user's* character. That is how the model started writing the
user's character in the first person.

The order is fixed here and must stay fixed:

    identity binding -> ROLE -> story writer/backstory -> intensity
    -> characters -> scenes -> response length -> USER PERSONA
    -> closing reminder naming both characters
"""

from typing import Any, List, Optional

from .config import SETTINGS_DIR
from .content import (
    display_name,
    get_character_content,
    get_element_content,
    get_persona_content,
    get_role_content,
    get_scene_content,
)


def _read_setting(*parts: str) -> str:
    """Reads an optional settings snippet, returning '' when it is absent."""
    try:
        path = SETTINGS_DIR.joinpath(*parts)
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
    except Exception:
        pass
    return ""


def identity_binding(role_name: str, persona_name: str = "") -> str:
    """Names the played character and the human player's character up front."""
    role_display = display_name(role_name) or "the character"
    persona_display = display_name(persona_name)
    if persona_display:
        return (
            f"You are {role_display}. The human player writes {persona_display} in the first "
            f"person, so their messages are {persona_display}'s own words, thoughts and actions. "
            f"Never write {persona_display}'s dialogue, thoughts, feelings, body or actions, and "
            f"never reply on their behalf."
        )
    return (
        f"You are {role_display}. The human player writes their own character in the first "
        "person. Never write the human player's dialogue, thoughts, feelings, body or actions, "
        "and never reply on their behalf."
    )


def closing_reminder(role_name: str, persona_name: str = "") -> str:
    """Tail reminder: small models weight the last instruction the heaviest."""
    role_display = display_name(role_name) or "the character"
    persona_display = display_name(persona_name)
    if persona_display:
        return (
            f"FINAL REMINDER: You are {role_display}. Reply only as {role_display}, in "
            f"{role_display}'s voice and body. {persona_display} is the human player's character: "
            f"never write {persona_display}'s dialogue, thoughts, feelings, body or actions, "
            f"never swap roles with {persona_display}, and never continue the user's turn."
        )
    return (
        f"FINAL REMINDER: You are {role_display}. Reply only as {role_display}, in "
        f"{role_display}'s voice and body. Never write the human player's dialogue, thoughts, "
        "feelings, body or actions, and never continue the user's turn."
    )



def build_system_prompt(
    role_name: str,
    persona_name: str = "",
    *,
    mode: str = "chat",
    story_name: str = "",
    characters: Optional[List[str]] = None,
    scenes: Optional[List[str]] = None,
    intensity: int = 1,
    response_length: Optional[int] = None,
    backstory: str = "",
    role_block: Optional[str] = None,
    persona_block: Optional[str] = None,
    character_loader=None,
    element_loader=None,
    scene_loader=None,
) -> str:
    """Builds the full system prompt: role and persona first, history after it.

    ``role_block``/``persona_block`` let a caller pass already-loaded (and
    therefore monkeypatchable) content; when they are omitted the content
    helpers are used with both character names, so the wrapper can name the
    human player's character explicitly.
    """
    persona_display = display_name(persona_name)

    if role_block is None:
        role_block = get_role_content(role_name, persona_name)
    if persona_block is None and persona_name:
        persona_block = get_persona_content(persona_name)

    blocks: List[str] = []

    # 1. Identity binding first: the model must know who it plays before it
    #    reads any history, and it must know the user's character is off-limits.
    if not persona_display or persona_display not in role_block:
        blocks.append(identity_binding(role_name, persona_name))

    # 2. The role sheet, always labelled and delimited.
    if role_block:
        if "ROLE:" not in role_block:
            role_block = f"ROLE:\n{role_block}"
        blocks.append(role_block)

    # 3. Story framing belongs with the role, never after the persona.
    if mode == "story":
        writer = _read_setting("story_mode", "story_writer.txt")
        if writer:
            blocks.append(f"STORY WRITER: {writer}")
    if backstory:
        blocks.append(f"STORY BACKSTORY / PREMISE:\n{backstory}")

    intensity_desc = _read_setting("intensity_levels", f"{intensity}.txt")
    if intensity_desc:
        blocks.append(f"SPICY INTENSITY ({intensity}): {intensity_desc}")

    char_loader = character_loader or get_character_content
    char_blocks = []
    for char_name in characters or []:
        content = char_loader(char_name, story_name)
        if content:
            char_blocks.append(f"--- CHARACTER: {char_name} ---\n{content}")
    if char_blocks:
        blocks.append("ACTIVE CHARACTERS IN SCENE:\n" + "\n\n".join(char_blocks))

    element_loader = element_loader or get_element_content
    scene_loader = scene_loader or get_scene_content
    scene_blocks = []
    for scene_name in scenes or []:
        if mode == "story" and story_name:
            content = element_loader(scene_name, story_name)
        else:
            content = scene_loader(scene_name)
        if content:
            scene_blocks.append(f"--- SCENE/LOCATION: {scene_name} ---\n{content}")
    if scene_blocks:
        blocks.append("CURRENT SCENE SETTING:\n" + "\n\n".join(scene_blocks))

    if response_length:
        blocks.append(
            "IMPORTANT INSTRUCTION: Your response must be approximately "
            f"{response_length} words long."
        )

    # 4. The persona is the *user's* character: reference only, never portrayed.
    if persona_block:
        if "USER PERSONA" not in persona_block:
            persona_block = (
                "USER PERSONA - context for the user, not a character for you to portray:\n"
                f"{persona_block}"
            )
        blocks.append(persona_block)

    # 5. Close by restating the role so the last thing read is the identity.
    blocks.append(closing_reminder(role_name, persona_name))
    return "\n\n".join(block.strip() for block in blocks if block.strip()) + "\n"


def build_system_prompt_for_bot(bot: Any, **overrides: Any) -> str:
    """Builds the system prompt for a BotInstance (or a stub with the same fields)."""
    return build_system_prompt(
        getattr(bot, "current_role", "") or "",
        getattr(bot, "current_persona", "") or "",
        mode=getattr(bot, "current_mode", "chat") or "chat",
        story_name=getattr(bot, "active_story", "") or "",
        characters=list(getattr(bot, "active_characters", []) or []),
        scenes=list(getattr(bot, "active_scenes", []) or []),
        intensity=getattr(bot, "smut_intensity", 1) or 1,
        response_length=getattr(bot, "response_length", None),
        backstory=getattr(bot, "story_backstory", "") or "",
        **overrides,
    )

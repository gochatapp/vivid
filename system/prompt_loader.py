"""
Prompt Loader - Reads LLM prompts from settings/llm_prompts/ files.

No caching - reads fresh on every call for live editing.
Falls back to hardcoded defaults if files are missing.
"""

from pathlib import Path
from typing import Optional

SETTINGS_DIR = Path(__file__).parent.parent / "settings"
PROMPTS_DIR = SETTINGS_DIR / "llm_prompts"


def _read_prompt_file(path: Path, fallback: str = "") -> str:
    try:
        content = path.read_text(encoding="utf-8").strip()
        return content if content else fallback
    except Exception:
        return fallback


def load_prompt(category: str, name: str, fallback: str = "") -> str:
    path = PROMPTS_DIR / category / f"{name}.txt"
    return _read_prompt_file(path, fallback)


def load_prompt_system(category: str, name: str, fallback: str = "") -> str:
    path = PROMPTS_DIR / category / f"{name}_system.txt"
    return _read_prompt_file(path, fallback)


# Story Creator prompts
def get_story_creator_story_description() -> str:
    return load_prompt("story_creator", "story_description",
        "Enhance the story description into a vivid, immersive narrative premise. Expand sensory details, "
        "establish the setting clearly, define the core conflict and tone. Keep it focused and evocative - "
        "suitable as a story bible for collaborative roleplay. Return only the enhanced description.")

def get_story_creator_story_description_system() -> str:
    return load_prompt_system("story_creator", "story_description",
        "Enhance the story description into a vivid, immersive narrative premise. Expand sensory details, "
        "establish the setting clearly, define the core conflict and tone. Keep it focused and evocative - "
        "suitable as a story bible for collaborative roleplay. Return only the enhanced description.")

def get_story_creator_character_description() -> str:
    return load_prompt("story_creator", "character_description",
        "Write a rich character profile for a story character. Include personality, appearance, background, "
        "motivations, speech patterns, and relationships. Make them feel alive and consistent. Return only the "
        "character description.")

def get_story_creator_character_description_system() -> str:
    return load_prompt_system("story_creator", "character_description",
        "Write a rich character profile for a story character. Include personality, appearance, background, "
        "motivations, speech patterns, and relationships. Make them feel alive and consistent. Return only the "
        "character description.")

def get_story_creator_element_description() -> str:
    return load_prompt("story_creator", "element_description",
        "Write a rich description for a story element (location, item, faction, or concept). Include sensory "
        "details, history, significance to the story, and how characters interact with it. Make it feel real and "
        "integrated into the world. Return only the element description.")

def get_story_creator_element_description_system() -> str:
    return load_prompt_system("story_creator", "element_description",
        "Write a rich description for a story element (location, item, faction, or concept). Include sensory "
        "details, history, significance to the story, and how characters interact with it. Make it feel real and "
        "integrated into the world. Return only the element description.")

def get_story_creator_character_image_prompt() -> str:
    return load_prompt("story_creator", "character_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a character. Use only "
        "appearance details from the character description. Frame from mid-thigh up and make the shot sexy and "
        "flattering. For an adult woman, use a skirt with pantyhose, short skirt, shorts, or tight pants where "
        "appropriate. For an adult man, use equally flattering fitted or tailored clothing. Use age-appropriate, "
        "non-sexual styling for minors or characters whose age is unknown. Include hair, eyes, face, body type, "
        "clothing, lighting. Centered composition, clean background, soft lighting. No medium/technique mentions. One paragraph, "
        "comma-separated tags only. No labels, no markdown.")

def get_story_creator_character_image_prompt_system() -> str:
    return load_prompt_system("story_creator", "character_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a character. Use only "
        "appearance details from the character description. Frame from mid-thigh up and make the shot sexy and "
        "flattering. For an adult woman, use a skirt with pantyhose, short skirt, shorts, or tight pants where "
        "appropriate. For an adult man, use equally flattering fitted or tailored clothing. Use age-appropriate, "
        "non-sexual styling for minors or characters whose age is unknown. Include hair, eyes, face, body type, "
        "clothing, lighting. Centered composition, clean background, soft lighting. No medium/technique mentions. One paragraph, "
        "comma-separated tags only. No labels, no markdown.")

def get_story_creator_element_image_prompt() -> str:
    return load_prompt("story_creator", "element_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a story element (location, item, or "
        "concept). Use visual details from the element description. Establish mood, lighting, composition "
        "appropriate to the element type. Clean background, detailed, atmospheric. No medium/technique mentions. "
        "One paragraph, comma-separated tags only. No labels, no markdown.")

def get_story_creator_element_image_prompt_system() -> str:
    return load_prompt_system("story_creator", "element_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a story element (location, item, or "
        "concept). Use visual details from the element description. Establish mood, lighting, composition "
        "appropriate to the element type. Clean background, detailed, atmospheric. No medium/technique mentions. "
        "One paragraph, comma-separated tags only. No labels, no markdown.")

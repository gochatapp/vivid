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


def load_shared_prompt(name: str, fallback: str = "") -> str:
    path = PROMPTS_DIR / "shared" / f"{name}.txt"
    return _read_prompt_file(path, fallback)


def load_prompt_system(category: str, name: str, fallback: str = "") -> str:
    path = PROMPTS_DIR / category / f"{name}_system.txt"
    return _read_prompt_file(path, fallback)

# Shared prompts
def get_image_prompt_rules() -> str:
    return load_shared_prompt("image_prompt_rules",
        "Frame the shot from the hips up (hips/waist to the top of the head); never a head-and-shoulders close-up. "
        "Always make the character look attractive: a flattering angle and light, their best features to the fore, "
        "well-groomed hair and clear skin. Always make them smile: a warm, genuine smile with the mouth and eyes "
        "clearly showing it -- never a blank stare, pout, scowl or frown. The flavour of that smile (e.g. smirk, "
        "soft smile, grin, shy smile, bitten lip) and the pose and body language still have to match the character's "
        "personality, which wins over IMAGE LOOK for the face.")

def get_image_prompt_details() -> str:
    return "Include hair, eyes, an attractive smiling face, body type, clothing, lighting, and art style."

def get_role_description_rules() -> str:
    return load_shared_prompt("role_description_rules",
        "Write a full role description of at least 400 words (longer is fine) -- never a short summary and never a bare list of traits. "
        "You may invent details that fit the character whenever the source text leaves them out: a surname when the source only gives a first name, "
        "age, gender, home city and setting, occupation, history, daily habits, how they met the player. Invent freely, but stay consistent with "
        "the personality, quirks, speech style and example dialogues the source does provide.\n\n"
        "Open with these four labelled lines, in this exact order, before any other text (blank line between each):\n"
        "Name: <the character's full name -- invent a fitting surname when only a first name is known>\n"
        "Age: <age or age range>\n"
        "Gender: <gender>\n"
        "Location / Setting: <where they live and where the scene takes place>")

def get_summary_rules() -> str:
    return ("Write one paragraph of exactly 50 words. The hard limit is 55 words -- a longer summary is rejected, so "
            "count the words and stop at the budget instead of writing a full bio. Capture the character's core identity, "
            "their key personality traits, their visual signature (hair, eyes, build, style) and how they treat the player: "
            "one or two vivid details beat a long list.")

def get_summary_format() -> str:
    return ("One plain paragraph: no header lines, no name label, no bullet points, no quotes and no commentary -- "
            "just the summary text.")
# Role Maker prompts
def get_role_maker_role_generation() -> str:
    return load_prompt("role_maker", "role_generation",
        "{template_text}\n\n=== GENERAL DESCRIPTION === \n{general_description}\n\n=== IMAGE LOOK === \n{image_look}\n\n"
        "Generate a complete character role following the template structure above. Output in this exact format:\n\n"
        "=== ROLE ===\n<the full role text>\n\n=== FILENAME ===\n<suggested filename without extension, e.g. My_Character>\n\n"
        "=== IMAGE PROMPT ===\n<detailed image generation prompt for the character. {image_prompt_rules} {image_prompt_details}>\n\n"
        "=== SUMMARY ===\n<one compact paragraph of about 50 words describing the character, usable as a GitHub gist description>")

def get_role_maker_opening_scene_enhance() -> str:
    return load_prompt("role_maker", "opening_scene_enhance",
        "You are an opening scene enhancer for roleplay. Take the following rough scene idea and flesh it out into a vivid, "
        "immersive opening scene between the USER and the PERSONA. Fix spelling/grammar, organize ideas logically, expand sensory "
        "details (sights, sounds, smells, atmosphere), establish the setting clearly, and write the persona's first words/actions "
        "naturally. Keep it to 2-4 paragraphs max. Write in second person addressing the user as 'you'.\n\n---\n\n{general_description}\n{focus_filter}")

def get_role_maker_image_prompt_fallback() -> str:
    return load_prompt("role_maker", "image_prompt_fallback",
        "Hips-up shot of {subject}, framed from the hips to the top of the head, attractive with a warm genuine smile, "
        "mouth and facial expression matching their personality{image_look}, detailed, high quality")
# SpicyChat Converter prompts
def get_spicychat_role_description() -> str:
    return load_prompt("spicychat_converter", "role_description",
        "You are writing the role file for a roleplay bot. Turn the SpicyChat copy below into a single Role Description.\n\n"
        "REQUIREMENTS:\n- {role_description_rules}\n- Keep the character's personality, quirks and speech style, and keep their example dialogues "
        "(write {{char}} for the character and {{user}} for the player, exactly like the source text).\n"
        "- Plain prose only: no markdown headings beyond the four labelled lines above, no bullet lists, no commentary.\n"
        "{name_rule}SpicyChat Source (Personality + Example Dialogues):\n{source}\n\n"
        "Opening Scene (for setting, tone and the current situation):\n{opening_scene}\n\n"
        "Output ONLY the role description.")

def get_spicychat_role_description_system() -> str:
    return load_prompt_system("spicychat_converter", "role_description",
        "You write complete roleplay character sheets of at least 400 words. Output only the role description.")

def get_spicychat_role_description_expand() -> str:
    return load_prompt("spicychat_converter", "role_description_expand",
        "The role description below is only {current_words} words. Rewrite it at 400 words or more.\n\n"
        "- {role_description_rules}\n- Keep every fact, line of dialogue and personality detail already there; "
        "add depth, history, mannerisms and scene detail around them.\n\n"
        "Role Description:\n{text}\n\nOutput ONLY the rewritten role description.")

def get_spicychat_role_description_expand_system() -> str:
    return load_prompt_system("spicychat_converter", "role_description_expand",
        "You expand roleplay character sheets to at least 400 words. Output only the role description.")

def get_spicychat_summary_50_words() -> str:
    return load_prompt("spicychat_converter", "summary_50_words",
        "You are a character summarizer for roleplay.\n\n"
        "REQUIREMENTS:\n- {summary_rules}\n- {summary_format}\n{name_rule}Character Description:\n{role_description}\n\n"
        "Opening Scene Context:\n{opening_scene}\n\nOutput ONLY the summary text.")

def get_spicychat_summary_50_words_system() -> str:
    return load_prompt_system("spicychat_converter", "summary_50_words",
        "You are a precise character summarizer. Never write more than 55 words.")

def get_spicychat_summary_retry() -> str:
    return load_prompt("spicychat_converter", "summary_retry",
        "Rewrite the character summary below to 50 words.\n\n"
        "The draft is {draft_words} words; the hard limit is 55 words.\n"
        "- {summary_rules}\n- {summary_format}\n- Keep the character's name, their core personality and their visual signature.\n"
        "{name_rule}Draft summary:\n{draft}\n\nOutput ONLY the rewritten summary.")

def get_spicychat_summary_retry_system() -> str:
    return load_prompt_system("spicychat_converter", "summary_retry",
        "You compress character summaries to about 50 words. Output only the summary.")

def get_spicychat_image_prompt() -> str:
    return load_prompt("spicychat_converter", "image_prompt",
        "You are an expert at writing Perchance.org AI image generation prompts. Create a detailed image prompt for a character based on their description.\n\n"
        "REQUIREMENTS:\n- {image_prompt_rules}\n- {image_prompt_details}\n- Focus: visual appearance ONLY -- no story plot, no meta-instructions, no roleplay directions, no character names\n"
        "- Style: clean, comma-separated descriptive tags/phrases suitable for Perchance image generators\n"
        "- Art style tags: e.g., \"anime style\", \"manga style\", \"detailed illustration\", \"cel shaded\", \"soft lighting\"\n"
        "{name_rule}{look_rule}\nCharacter Description:\n{role_description}\n\n"
        "Opening Scene Context (for vibe):\n{opening_scene}\n\n"
        "Output ONLY the image prompt as a single line of comma-separated tags. No explanations, no markdown, no labels.")

def get_spicychat_image_prompt_system() -> str:
    return load_prompt_system("spicychat_converter", "image_prompt",
        "You are a Perchance.org image prompt expert. Output only comma-separated visual tags.")

def get_spicychat_opening_scene_enhance() -> str:
    return load_prompt("spicychat_converter", "opening_scene_enhance",
        "You are an opening scene enhancer for roleplay. Rewrite the rough scene text below into a "
        "vivid, immersive opening scene that kicks off the chat between the character and the player.\n\n"
        "REQUIREMENTS:\n"
        "- Fix spelling and grammar and organize the ideas logically.\n"
        "- Expand sensory details: sights, sounds, smells, and atmosphere.\n"
        "- Establish the setting and the current situation clearly.\n"
        "- Write the character's first words and actions naturally, in their voice.\n"
        "- Keep every concrete fact from the source (people, place, time, situation); never contradict it.\n"
        "- Keep the source's point of view and any character/player placeholder tokens exactly as they are.\n"
        "- Write 2-4 paragraphs. Do not add a title, headings, notes, or commentary.\n"
        "{name_rule}\n"
        "Rough scene text:\n{opening_scene}\n\n"
        "Output ONLY the enhanced opening scene text.")

def get_spicychat_opening_scene_enhance_system() -> str:
    return load_prompt_system("spicychat_converter", "opening_scene_enhance",
        "You are an opening scene enhancer for roleplay. Output only the enhanced opening scene text.")

# Persona Maker prompts
def get_persona_maker_persona_description() -> str:
    return load_prompt("persona_maker", "persona_description",
        "You are an expert character-persona writer. Rewrite the user's rough persona idea into a vivid, "
        "consistent persona description that works as a system prompt for a chatbot persona. Fill in missing details, "
        "keep it coherent, and add clear sections when helpful. Never leave fields blank or write 'unknown'/'not specified'. "
        "Return only the finished persona description - no preamble, no commentary, no template markers."
        "{focus_filter}{template_guidance}")

def get_persona_maker_persona_description_system() -> str:
    return load_prompt_system("persona_maker", "persona_description",
        "You are an expert character-persona writer. Rewrite the user's rough persona idea into a vivid, "
        "consistent persona description that works as a system prompt for a chatbot persona. Fill in missing details, "
        "keep it coherent, and add clear sections when helpful. Never leave fields blank or write 'unknown'/'not specified'. "
        "Return only the finished persona description - no preamble, no commentary, no template markers.")

def get_persona_maker_persona_image_prompt() -> str:
    return load_prompt("persona_maker", "persona_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a character portrait. Use only appearance "
        "details that can be gleaned from the persona description and fill gaps with simple, neutral defaults. Frame the "
        "shot from the hips up, make the character look attractive and flattering, with a warm genuine smile, and match "
        "their pose/expression to their personality. Include hair, eyes, face, body type, clothing and lighting. Use "
        "centered composition, a clean background and soft lighting. Do not mention the medium or rendering technique - "
        "the user sets that. Start directly with the visual description: no greeting, no preamble, no label such as "
        "'Prompt:', no explanation, no quotes, no bullet points, one paragraph only.")

def get_persona_maker_persona_image_prompt_system() -> str:
    return load_prompt_system("persona_maker", "persona_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a character portrait. Use only appearance "
        "details that can be gleaned from the persona description and fill gaps with simple, neutral defaults. Frame the "
        "shot from the hips up, make the character look attractive and flattering, with a warm genuine smile, and match "
        "their pose/expression to their personality. Include hair, eyes, face, body type, clothing and lighting. Use "
        "centered composition, a clean background and soft lighting. Do not mention the medium or rendering technique - "
        "the user sets that. Start directly with the visual description: no greeting, no preamble, no label such as "
        "'Prompt:', no explanation, no quotes, no bullet points, one paragraph only.")

def get_persona_maker_persona_summary_50_words() -> str:
    return load_prompt("persona_maker", "persona_summary_50_words",
        "You are a precise character summarizer. Summarize the persona description into exactly one paragraph of about "
        "50 words (hard limit 55 words). Capture the character's core identity, key personality traits, visual signature "
        "(hair, eyes, build, style), and how they treat the player. One or two vivid details beat a long list. No header "
        "lines, no name label, no bullet points, no quotes, no commentary - just the summary text.")

def get_persona_maker_persona_summary_50_words_system() -> str:
    return load_prompt_system("persona_maker", "persona_summary_50_words",
        "You are a precise character summarizer. Summarize the persona description into exactly one paragraph of about "
        "50 words (hard limit 55 words). Capture the character's core identity, key personality traits, visual signature "
        "(hair, eyes, build, style), and how they treat the player. One or two vivid details beat a long list. No header "
        "lines, no name label, no bullet points, no quotes, no commentary - just the summary text.")

def get_persona_maker_persona_name() -> str:
    return load_prompt("persona_maker", "persona_name",
        'Suggest a fitting first and last name for this persona. Return only the name (e.g., "Aiko Tanaka"). '
        "No preamble, no quotes, no explanation.")

def get_persona_maker_persona_name_system() -> str:
    return load_prompt_system("persona_maker", "persona_name",
        'Suggest a fitting first and last name for this persona. Return only the name (e.g., "Aiko Tanaka"). '
        "No preamble, no quotes, no explanation.")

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
        "You write a single detailed Perchance AI text-to-image prompt for a character portrait. Use only "
        "appearance details from the character description. Frame from the hips up, make them attractive with a "
        "genuine smile matching their personality. Include hair, eyes, face, body type, clothing, lighting. "
        "Centered composition, clean background, soft lighting. No medium/technique mentions. One paragraph, "
        "comma-separated tags only. No labels, no markdown.")

def get_story_creator_character_image_prompt_system() -> str:
    return load_prompt_system("story_creator", "character_image_prompt",
        "You write a single detailed Perchance AI text-to-image prompt for a character portrait. Use only "
        "appearance details from the character description. Frame from the hips up, make them attractive with a "
        "genuine smile matching their personality. Include hair, eyes, face, body type, clothing, lighting. "
        "Centered composition, clean background, soft lighting. No medium/technique mentions. One paragraph, "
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
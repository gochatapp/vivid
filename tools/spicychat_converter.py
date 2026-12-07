#!/usr/bin/env python3
"""
SpicyChat to Structured Role Converter

Parses raw SpicyChat character text and converts it to structured role fields
using an LLM for the role description, the 50-word summary and the image prompt.

Usage:
    python tools/spicychat_converter.py --input spicychat.txt --output result.json
    python tools/spicychat_converter.py --input spicychat.txt --pretty
    cat spicychat.txt | python tools/spicychat_converter.py --pretty
"""

import sys
import os
import re
import json
import argparse
import asyncio
from pathlib import Path
from typing import Dict, Optional, List
from dataclasses import dataclass

# Add project root to path for imports
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from openai import AsyncOpenAI
    HAS_OPENAI = True
except ImportError:
    HAS_OPENAI = False

# Role Maker's image-prompt instructions: the converter must ask the LLM for the
# same hips-up, attractive, smiling, personality-driven portrait, so the wording
# is shared instead of copied.
from tools.image_prompt_rules import (
    # Re-exported on purpose: testing/test_role_image_prompt.py asserts this
    # module and system/web_server share the exact same rules objects.
    IMAGE_PROMPT_DETAILS,
    IMAGE_PROMPT_RULES,
    enforce_image_prompt_rules,
    image_prompt_fallback,
)

# The converted Role Description is a full character sheet (400+ words, opening
# with Name/Age/Gender/Location), so its requirements live in one shared module
# too.
from tools.role_description_rules import (
    ROLE_DESCRIPTION_FORMAT,
    ROLE_DESCRIPTION_MIN_WORDS,
    ROLE_DESCRIPTION_RULES,
    ensure_role_description_header,
    role_description_fallback,
    role_description_name,
    strip_role_description_header,
    word_count,
)

# The 50-word summary is the gist description downstream, so its budget is
# shared too: models overshoot it when they see the long role description.
from tools.summary_rules import (
    SUMMARY_FORMAT,
    SUMMARY_MAX_WORDS,
    SUMMARY_RULES,
    SUMMARY_TARGET_WORDS,
    clamp_summary,
    summary_length_ok,
    summary_word_count,
)

# Prompt loader for externalized LLM prompts
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from system.prompt_loader import (
    get_spicychat_role_description,
    get_spicychat_role_description_system,
    get_spicychat_role_description_expand,
    get_spicychat_role_description_expand_system,
    get_spicychat_summary_50_words,
    get_spicychat_summary_50_words_system,
    get_spicychat_summary_retry,
    get_spicychat_summary_retry_system,
    get_spicychat_image_prompt,
    get_spicychat_image_prompt_system,
    get_spicychat_opening_scene_enhance,
    get_spicychat_opening_scene_enhance_system,
    get_image_prompt_rules,
    get_image_prompt_details,
    get_role_description_rules,
    get_summary_rules,
    get_summary_format,
)



# Tokens that can follow "{{char}}:" or precede "is a/an/the" but are pronouns,
# articles, or page chrome instead of the character's name.
NAME_STOPWORDS = {
    "she", "he", "they", "you", "i", "we", "it", "his", "her", "him", "them",
    "their", "its", "our", "your", "my", "me", "us", "who", "what", "when",
    "where", "why", "how", "this", "that", "these", "those", "there", "here",
    "then", "now", "wait", "well", "hey", "hi", "hello", "oh", "ok", "okay",
    "yes", "no", "not", "but", "and", "or", "if", "so", "as", "at", "by",
    "for", "from", "in", "into", "on", "of", "out", "up", "with", "without",
    "while", "after", "before", "once", "even", "just", "still", "only",
    "also", "maybe", "please", "sorry", "thanks", "thank", "char", "user",
    "greeting", "personality", "scenario", "example", "dialogues", "dialog",
    "show", "more", "less", "chat", "favorite", "share", "suggest", "tag",
    "spicy", "spicychat",
}

# "Mora's", "O'Brien's" -> "Mora", "O'Brien" when collecting name candidates.
_POSSESSIVE_RE = re.compile(r"[’']s$")

_PUNCTUATION = " \t\r\n.,!?;:\"'()[]{}*_–—"


def _name_token(value: str) -> str:
    """Trim punctuation and possessives off a candidate name token."""
    token = (value or "").strip().strip(_PUNCTUATION)
    stripped = _POSSESSIVE_RE.sub("", token)
    return stripped.strip(_PUNCTUATION)


def _is_name_like(token: str) -> bool:
    """True for a single capitalised word that could be a character name."""
    if not token or len(token) > 20:
        return False
    if not re.fullmatch(r"[A-Z][A-Za-z'’-]{1,19}", token):
        return False
    return sum(1 for char in token if char.isalpha()) >= 2


def sanitize_name(value: str) -> str:
    """Normalise a user-supplied role name; returns '' for unusable input."""
    if not value:
        return ""
    text = re.sub(r"[@{}<>\x00-\x1f\x7f]", " ", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    text = text.strip(_PUNCTUATION)
    return text[:60]


def rename_in_text(text: str, old: str, new: str) -> "tuple[str, int]":
    """Replace whole-word occurrences of ``old`` with ``new``.

    Possessives follow along (``Mora's`` -> ``Allie's``) and ``@handles`` or
    longer words are left alone, so the rewrite cannot touch ``@MoraFan``.
    """
    if not text or not old or not new or old.lower() == new.lower():
        return text, 0
    pattern = re.compile(r"(?<![\w@])" + re.escape(old) + r"(?!\w)", re.IGNORECASE)
    return pattern.subn(new, text)


def _clean_llm_block(text: str) -> str:
    """Strip the wrapping/labels models like to add around a prose answer."""
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    cleaned = re.sub(
        r"^(?:role\s+description|summary|role|output)\s*:\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned.strip()


@dataclass
class SpicyChatSections:
    """Extracted sections from SpicyChat text."""
    greeting: str = ""
    personality: str = ""
    scenario: str = ""
    example_dialogues: str = ""
    
    def has_content(self) -> bool:
        return any([self.greeting, self.personality, self.scenario, self.example_dialogues])


@dataclass
class RoleOutput:
    """Final structured role output."""

    opening_scene: str
    role_description: str
    role_summary_50_words: str
    perchance_image_prompt: str
    # Name bookkeeping for the converter page: ``role_name`` is the canonical
    # name the text was normalised to, ``renamed_from`` the stale name that
    # was replaced (SpicyChat copies often keep the original owner's name in
    # the body after someone re-titles the bot) and ``completed_from`` the
    # first-name-only name the LLM's invented surname was added to. None of
    # them is part of the JSON export, so the CLI/API contract stays the four
    # generated fields.
    role_name: str = ""
    renamed_from: str = ""
    completed_from: str = ""

    def to_dict(self) -> Dict:
        return {
            "opening_scene": self.opening_scene,
            "role_description": self.role_description,
            "role_summary_50_words": self.role_summary_50_words,
            "perchance_image_prompt": self.perchance_image_prompt,
        }
    
    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False)
    
    def to_formatted_text(self) -> str:
        lines = [
            "=" * 60,
            "SPICYCHAT CONVERTER OUTPUT",
            "=" * 60,
            "",
            "📖 OPENING SCENE:",
            "-" * 60,
            self.opening_scene or "(empty)",
            "",
            "📝 ROLE DESCRIPTION:",
            "-" * 60,
            self.role_description or "(empty)",
            "",
            "📋 ROLE SUMMARY (50 words):",
            "-" * 60,
            self.role_summary_50_words or "(empty)",
            "",
            "🎨 PERCHANCE IMAGE PROMPT:",
            "-" * 60,
            self.perchance_image_prompt or "(empty)",
            "",
            "=" * 60,
        ]
        return "\n".join(lines)


class SpicyChatParser:
    """Parses raw SpicyChat text into structured sections."""
    
    # Section headers to detect (case-insensitive)
    SECTION_HEADERS = [
        "Greeting",
        "Personality",
        "Scenario", 
        "Example Dialogues",
        "Example Dialogs",  # alternative spelling
    ]
    
    # Noise lines to strip completely
    NOISE_LINES = [
        "SHOW LESS",
        "SHOW MORE",
        "Chat Now",
        "Favorite",
        "Share",
        "Suggest Tag",
    ]
    
    def __init__(self):
        # Build regex pattern for section headers
        header_pattern = '|'.join(re.escape(h) for h in self.SECTION_HEADERS)
        self.section_re = re.compile(f'^\\s*({header_pattern})\\s*$', re.IGNORECASE | re.MULTILINE)
        noise_pattern = '|'.join(re.escape(n) for n in self.NOISE_LINES)
        self.noise_re = re.compile(f'^\\s*(?:{noise_pattern})\\s*$', re.IGNORECASE | re.MULTILINE)
        self.show_noise_re = re.compile(r'\bSHOW\s+(?:LESS|MORE)\b', re.IGNORECASE)
        # Name detection: "{{char}}: Mora ...", "Mora is a ...", "Mora's ..."
        self.char_self_re = re.compile(
            r"^\s*\{\{char\}\}\s*:\s*([A-Z][A-Za-z'’-]+)", re.MULTILINE
        )
        self.self_description_re = re.compile(
            r"\b([A-Z][A-Za-z'’-]+)\s+is\s+"
            r"(?:a|an|the|your|my|very|too|still|actually|just|not|extremely|incredibly|now|only)\b"
        )
        self.possessive_re = re.compile(r"\b([A-Z][A-Za-z'’-]+)(?:’s|'s)\b")

    def _clean_content(self, content: str) -> str:
        content = self.noise_re.sub('', content)
        content = self.show_noise_re.sub('', content)
        return re.sub(r'\n{3,}', '\n\n', content).strip()

    def extract_name(self, text: str) -> str:
        """Best-effort character name from a SpicyChat paste ('' when unsure).

        A full-page copy starts with ``SpicyChat`` followed by the character
        name, then ``@handle`` and the stat/tag chrome. Those lines sit before
        the first section header, so ``parse()`` drops them; the converter page
        uses the name to prefill its Role Name box instead.
        """
        if not text:
            return ""
        lines = [line.strip() for line in text.replace('\ufeff', '').splitlines()]
        stat_re = re.compile(r'^[\d,.%kKmM\s]+$')
        chrome = {'spicychat', 'chat now', 'favorite', 'share', 'suggest tag', 'show less'}
        for index, line in enumerate(lines[:12]):
            if line.lower() != 'spicychat':
                continue
            for candidate in lines[index + 1:index + 6]:
                if (not candidate or candidate.startswith('@')
                        or candidate.lower() in chrome
                        or candidate[0].isdigit() or stat_re.match(candidate)):
                    continue
                return candidate[:80]
            break
        # Partial pastes start straight with the name, so only look at the top
        # few lines -- deeper down is tagline/tag chrome, not a character name.
        for line in [line for line in lines if line][:4]:
            if (line.startswith('@') or line.lower() in chrome
                    or line[0].isdigit() or stat_re.match(line)):
                continue
            if self.section_re.match(line):
                break
            if len(line) <= 40 and len(line.split()) <= 4 and re.search(r'[A-Za-z]', line):
                return line[:80]
        return ""

    def detect_body_name(self, sections: SpicyChatSections, exclude: str = "") -> str:
        """Best-effort name the *body* uses for the character ('' when unsure).

        SpicyChat cards are often re-uploaded with a new title while the
        personality/dialogue text still names the original character, so a page
        header can disagree with every section below it. Two independent
        signals have to agree before this returns a name:

        * the character speaking as itself in the example dialogues
          (``{{char}}: Mora blanks ...``), and
        * a self-description (``Mora is a sarcastic ...`` / ``Mora's eyes``).

        Requiring both keeps a scene partner out of it -- "She is dating the
        university quarterback, Jake" plus "{{char}}: Jake laughs" is still a
        guess, so a name only mentioned once in the body also needs to open the
        personality section. Callers pass ``exclude`` to keep the canonical
        name (the Role Name box) out of the result.
        """
        spoken: Dict[str, List] = {}
        for match in self.char_self_re.finditer(sections.example_dialogues or ''):
            token = _name_token(match.group(1))
            if not _is_name_like(token):
                continue
            entry = spoken.setdefault(token.lower(), [0, token])
            entry[0] += 1

        described = set()
        self_ref = '\n'.join(
            part for part in (sections.personality, sections.scenario) if part
        )
        for pattern in (self.self_description_re, self.possessive_re):
            for match in pattern.finditer(self_ref):
                token = _name_token(match.group(1))
                if _is_name_like(token):
                    described.add(token.lower())

        # "Mora is a sarcastic ..." opening the personality section is how these
        # cards introduce the character, so it counts even without repeats.
        opening = set()
        for match in self.self_description_re.finditer((sections.personality or '')[:120]):
            token = _name_token(match.group(1))
            if _is_name_like(token):
                opening.add(token.lower())

        blocked = sanitize_name(exclude).lower()
        candidates = [
            (count, display)
            for key, (count, display) in spoken.items()
            if key not in NAME_STOPWORDS and key != blocked and key in described
            and (count >= 2 or key in opening)
        ]
        if not candidates:
            return ""
        # Most-mentioned wins; ties keep first-seen order.
        candidates.sort(key=lambda item: -item[0])
        return candidates[0][1]

    def parse(self, text: str) -> SpicyChatSections:
        """Parse SpicyChat text and extract sections."""
        if not text or not text.strip():
            return SpicyChatSections()
        
        # Strip BOM if present
        if text.startswith('\ufeff'):
            text = text[1:]
        
        # First, remove noise lines
        text = self._clean_content(text)
        
        # Find all section headers with their positions
        sections = {}
        matches = list(self.section_re.finditer(text))
        
        if not matches:
            # No recognized sections - treat entire text as personality
            return SpicyChatSections(personality=text)
        
        # Extract content between headers
        for i, match in enumerate(matches):
            header = match.group(1).strip()
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            content = self._clean_content(text[start:end])
            
            # Normalize header to our internal names
            header_lower = header.lower()
            if header_lower == "greeting":
                sections['greeting'] = content
            elif header_lower == "personality":
                sections['personality'] = content
            elif header_lower == "scenario":
                sections['scenario'] = content
            elif header_lower in ("example dialogues", "example dialogs"):
                sections['example_dialogues'] = content
        
        return SpicyChatSections(
            greeting=sections.get('greeting', ''),
            personality=sections.get('personality', ''),
            scenario=sections.get('scenario', ''),
            example_dialogues=sections.get('example_dialogues', ''),
        )


class LLMClient:
    """Simple LLM client for OpenAI-compatible APIs."""
    
    def __init__(self, base_url: str, api_key: str, model: str):
        if not HAS_OPENAI:
            raise ImportError("openai package not installed. Run: pip install openai")
        self.client = AsyncOpenAI(
            base_url=base_url,
            api_key=api_key,
            timeout=60.0
        )
        self.model = model
    
    async def chat(self, messages: List[Dict[str, str]], temperature: float = 0.7, max_tokens: int = 2000) -> str:
        """Send chat completion request."""
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        return response.choices[0].message.content or ""


class SpicyChatConverter:
    """Main converter class."""
    
    def __init__(self, llm_client: Optional[LLMClient] = None):
        self.parser = SpicyChatParser()
        self.llm_client = llm_client
    
    def build_opening_scene(self, sections: SpicyChatSections) -> str:
        """Combine Greeting and Scenario into opening_scene.

        The two parts are separated by a blank line, never a '---' rule. The
        save paths in system/web_server.py and system/handlers.py keep only the
        text before a '\\n---\\n' marker (it introduces an optional summary), so
        a horizontal rule here would silently drop the Scenario on save.
        Flowing one-paragraph prose is the LLM's job (enhance_opening_scene),
        not something a blind string merge can do.
        """
        parts = []
        if sections.greeting:
            parts.append(sections.greeting.strip())
        if sections.scenario:
            parts.append(sections.scenario.strip())
        return "\n\n".join(parts) if parts else ""
    
    async def enhance_opening_scene(self, raw_scene: str, name: str = "") -> str:
        """Rewrite the combined Greeting + Scenario into a polished opening scene.

        SpicyChat greetings are usually a rough sketch, so when an LLM client is
        available the raw scene is rewritten into something vivid and immersive
        before it is used as context for the other fields. Any failure falls back
        to the raw scene so a conversion never loses the source text.
        """
        raw_scene = (raw_scene or "").strip()
        if not self.llm_client or not raw_scene:
            return raw_scene

        name_rule = (
            f"The character is {name}. Keep that name throughout and never "
            "introduce a different name for them, even when the source text uses "
            "one.\n"
            if name else ""
        )
        prompt = get_spicychat_opening_scene_enhance().format(
            name_rule=name_rule,
            opening_scene=raw_scene[:4000],
        )
        system_prompt = get_spicychat_opening_scene_enhance_system()

        try:
            raw = await self.llm_client.chat([
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ], temperature=0.8, max_tokens=1500)
        except Exception:
            return raw_scene

        enhanced = _clean_llm_block(raw)
        return enhanced or raw_scene

    def build_role_description(self, sections: SpicyChatSections) -> str:
        """Combine Personality and Example Dialogues into role_description.

        Blank-line join for the same reason as ``build_opening_scene``: a '---'
        rule is the app's "summary follows" marker, so it must not leak into
        source text the model can echo back into a saved field.
        """
        parts = []
        if sections.personality:
            parts.append(sections.personality.strip())
        if sections.example_dialogues:
            parts.append(sections.example_dialogues.strip())
        return "\n\n".join(parts) if parts else ""
    
    async def generate_role_description(self, source: str, opening_scene: str = "", name: str = "") -> str:
        """Write the Role Description field as a full 400+ word character sheet.

        The paste only carries Personality + Example Dialogues, and SpicyChat
        cards rarely state an age, gender, surname or setting, so the model is
        allowed to invent them (see ``tools/role_description_rules.py``). The
        result always opens with the Name / Age / Gender / Location lines, even
        when the model forgets them or answers shorter than the word floor.
        """
        source = (source or "").strip()
        if not self.llm_client:
            return role_description_fallback(source, name)

        name_rule = (
            f"The character's name is {name}. Open with that name in the Name line "
            "and never introduce another first name for them, even when the source "
            "text uses a different one. If that name has no surname, invent one "
            "that fits the character and use the full name in the Name line.\n"
            if name else ""
        )
        prompt_template = get_spicychat_role_description()
        prompt = prompt_template.format(
            role_description_rules=get_role_description_rules(),
            name_rule=name_rule,
            source=source[:6000],
            opening_scene=(opening_scene or "").strip()[:1500],
        )

        system_prompt = get_spicychat_role_description_system()

        raw = await self.llm_client.chat([
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ], temperature=0.8, max_tokens=1500)

        cleaned = _clean_llm_block(raw)
        if not cleaned:
            raise ValueError("LLM returned an empty role description")
        cleaned = ensure_role_description_header(cleaned, name)
        if word_count(cleaned) < ROLE_DESCRIPTION_MIN_WORDS:
            cleaned = await self._expand_role_description(cleaned, name)
        return cleaned

    async def _expand_role_description(self, text: str, name: str = "") -> str:
        """One retry when the model undershoots the 400-word floor."""
        prompt_template = get_spicychat_role_description_expand()
        prompt = prompt_template.format(
            role_description_rules=get_role_description_rules(),
            current_words=word_count(text),
            text=text[:6000],
        )

        system_prompt = get_spicychat_role_description_expand_system()

        try:
            raw = await self.llm_client.chat([
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ], temperature=0.8, max_tokens=1800)
        except Exception:
            # The word floor is a nice-to-have: a failed retry must not throw
            # away the description the model already wrote.
            return text

        expanded = _clean_llm_block(raw)
        if not expanded or word_count(expanded) < word_count(text):
            return text
        return ensure_role_description_header(expanded, name)

    async def generate_summary_50_words(self, role_description: str, opening_scene: str, name: str = "") -> str:
        """Generate a ~50 word character summary using the LLM.

        The 400+ word role description makes models overshoot the word budget,
        so an out-of-range draft is rewritten once and then fitted to the
        budget instead of failing the whole conversion (see
        ``tools/summary_rules.py``).
        """
        if not self.llm_client:
            # Fallback: simple truncation, without the header block.
            body = strip_role_description_header(role_description or opening_scene)
            words = body.split()
            return " ".join(words[:SUMMARY_TARGET_WORDS]) + (
                "..." if len(words) > SUMMARY_TARGET_WORDS else ""
            )

        name_rule = (
            f"The character's name is {name}. Refer to the character only by that "
            "name and never introduce another name for them, even when the source "
            "text uses a different one.\n"
            if name else ""
        )
        prompt_template = get_spicychat_summary_50_words()
        prompt = prompt_template.format(
            summary_rules=SUMMARY_RULES,
            summary_format=SUMMARY_FORMAT,
            name_rule=name_rule,
            role_description=role_description[:6000],
            opening_scene=(opening_scene or "")[:1000],
        )
        
        result = _clean_llm_block(await self.llm_client.chat([
            {"role": "system", "content": get_spicychat_summary_50_words_system()},
            {"role": "user", "content": prompt}
        ], temperature=0.5, max_tokens=200))
        if not result:
            raise ValueError("LLM returned an empty character summary")
        if summary_length_ok(result):
            return result

        tightened = await self._retry_summary(result, name_rule)
        if summary_length_ok(tightened):
            return tightened
        # Still out of budget: fit it rather than losing the conversion.
        return clamp_summary(tightened or result)

    async def _retry_summary(self, draft: str, name_rule: str = "") -> str:
        """One corrective rewrite when the draft misses the word budget."""
        prompt_template = get_spicychat_summary_retry()
        prompt = prompt_template.format(
            summary_rules=get_summary_rules(),
            summary_format=get_summary_format(),
            draft_words=summary_word_count(draft),
            name_rule=name_rule,
            draft=draft,
        )

        system_prompt = get_spicychat_summary_retry_system()

        try:
            raw = await self.llm_client.chat([
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": prompt},
            ], temperature=0.3, max_tokens=200)
        except Exception:
            # The retry is a nicety: a failure must not lose the draft.
            return ""
        return _clean_llm_block(raw)
    
    async def generate_perchance_image_prompt(self, role_description: str, opening_scene: str, name: str = "", image_look: str = "") -> str:
        """Generate Perchance.org-style image prompt using LLM.

        The prompt lives in ``settings/llm_prompts/spicychat_converter/image_prompt.txt``
        and is filled with Role Maker's shared instructions
        (``settings/llm_prompts/shared/image_prompt_rules.txt``), so a converted
        SpicyChat character gets the same hips-up, attractive, smiling,
        personality-driven portrait Role Maker produces.
        """
        if not self.llm_client:
            # Fallback: same framing the LLM instructions ask for, with the
            # Name/Age/Gender/Location header kept out of the subject.
            subject = (
                strip_role_description_header(role_description or opening_scene)[:200]
                or "the character"
            )
            return image_prompt_fallback(subject, image_look)

        name_rule = (
            f"The character is {name}. Do not put the name in the prompt: describe "
            "only what is visible, and never use another name from the source "
            "text.\n"
            if name else ""
        )
        look_rule = (
            f"IMAGE LOOK: {image_look}. Incorporate this look into the visual style.\n"
            if image_look else ""
        )
        prompt_template = get_spicychat_image_prompt()
        prompt = prompt_template.format(
            image_prompt_rules=get_image_prompt_rules(),
            image_prompt_details=get_image_prompt_details(),
            name_rule=name_rule,
            look_rule=look_rule,
            role_description=role_description[:6000],
            opening_scene=(opening_scene or "")[:500],
        )

        result = await self.llm_client.chat([
            {"role": "system", "content": get_spicychat_image_prompt_system()},
            {"role": "user", "content": prompt}
        ], temperature=0.7, max_tokens=300)

        cleaned = result.strip()
        cleaned = re.sub(r'^(?:image\s+)?prompt\s*:\s*', '', cleaned, flags=re.IGNORECASE)
        cleaned = cleaned.strip('`"\'')
        if not cleaned:
            raise ValueError("LLM returned an empty Perchance image prompt")

        # Keep the shared rules even when the model ignored them: the guard adds
        # the missing hips-up framing, attractiveness and smile, and drops
        # contradictory wording (close-up framing, a scowl or frown).
        return enforce_image_prompt_rules(cleaned)
    
    def _rename_sections(self, sections: SpicyChatSections, old: str, new: str) -> SpicyChatSections:
        """Return a copy of ``sections`` with the stale name replaced."""
        return SpicyChatSections(
            greeting=rename_in_text(sections.greeting, old, new)[0],
            personality=rename_in_text(sections.personality, old, new)[0],
            scenario=rename_in_text(sections.scenario, old, new)[0],
            example_dialogues=rename_in_text(sections.example_dialogues, old, new)[0],
        )

    def resolve_name(self, text: str, sections: SpicyChatSections, name: str = "") -> str:
        """Pick the one name the output should use.

        The Role Name box wins, then the page header, then whatever the body
        itself calls the character. Returning ``''`` means we could not tell.
        """
        return (sanitize_name(name)
                or self.parser.extract_name(text)
                or self.parser.detect_body_name(sections))

    def complete_role_name(self, role_description: str, name: str) -> str:
        """Return ``name`` completed with the surname the description invented.

        SpicyChat cards usually only give a first name (or none at all), so the
        Role Description prompt asks the model for the character's *full* name
        -- the Name line is where that invented surname shows up. Only a
        one-word name is completed, and only when the Name line keeps that
        first name, so a model that renames the character cannot win over the
        name the user typed. Anything unexpected leaves the name untouched.
        """
        base = sanitize_name(name)
        if not base or len(base.split()) != 1:
            return base
        full = role_description_name(role_description, base=base)
        if not full or len(full.split()) <= 1:
            return base
        return sanitize_name(full)

    async def convert(self, text: str, name: str = "", image_look: str = "sultry",
                      enhance_opening_scene: bool = False) -> RoleOutput:
        """Convert SpicyChat text to structured role output.

        ``name`` is the canonical character name -- the converter page passes
        its Role Name box. A SpicyChat copy can keep the previous owner's name
        in the body after somebody re-titled the bot, so every field is
        normalised to the canonical name instead of blending the two. A
        first-name-only name is then completed with the surname the Role
        Description invents, so the Role Name box gets a full name as well.

        ``enhance_opening_scene`` rewrites the combined Greeting + Scenario into
        a polished opening scene with the LLM before it is used as context for
        the other fields. It is opt-in so callers that only want the four parsed
        fields keep the raw scene, and it falls back to the raw scene whenever
        there is no LLM client or the model returns nothing usable.
        """
        # Parse sections
        sections = self.parser.parse(text)
        
        if not sections.has_content():
            raise ValueError("No recognizable content found in input text")
        
        canonical = self.resolve_name(text, sections, name)
        stale = self.parser.detect_body_name(sections, exclude=canonical)
        renamed_from = ""
        if stale and canonical and stale.lower() != canonical.lower():
            renamed_from = stale
            sections = self._rename_sections(sections, stale, canonical)
        
        # Build combined fields
        opening_scene = self.build_opening_scene(sections)
        if enhance_opening_scene and opening_scene:
            opening_scene = await self.enhance_opening_scene(
                opening_scene, name=canonical)
        source_description = self.build_role_description(sections) or opening_scene

        # The Role Description is the bot's role file, so the LLM writes it as a
        # full character sheet (400+ words, Name/Age/Gender/Location header).
        role_description = await self.generate_role_description(
            source_description, opening_scene, name=canonical)

        # The prose keeps referring to the character by the name it already had;
        # only the name handed to the prompts and returned to the page grows a
        # surname (see ``complete_role_name``).
        prose_name = canonical
        canonical = self.complete_role_name(role_description, canonical)
        completed_from = prose_name if canonical != prose_name else ""

        # Generate the remaining LLM fields from that description
        role_summary_50_words = await self.generate_summary_50_words(
            role_description, opening_scene, name=canonical)
        perchance_image_prompt = await self.generate_perchance_image_prompt(
            role_description, opening_scene, name=canonical, image_look=image_look)

        if renamed_from:
            # The prompts already ask for one name; this keeps a stray mention
            # of the old one from slipping into the saved role text.
            role_description = rename_in_text(
                role_description, renamed_from, prose_name)[0]
            role_summary_50_words = rename_in_text(
                role_summary_50_words, renamed_from, prose_name)[0]
            perchance_image_prompt = rename_in_text(
                perchance_image_prompt, renamed_from, prose_name)[0]
        
        return RoleOutput(
            opening_scene=opening_scene,
            role_description=role_description,
            role_summary_50_words=role_summary_50_words,
            perchance_image_prompt=perchance_image_prompt,
            role_name=canonical,
            renamed_from=renamed_from,
            completed_from=completed_from,
        )


async def main():
    parser = argparse.ArgumentParser(
        description="Convert SpicyChat character text to structured role fields",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Examples:
  python tools/spicychat_converter.py -i character.txt -o output.json
  python tools/spicychat_converter.py -i character.txt --pretty
  cat character.txt | python tools/spicychat_converter.py --pretty

Environment variables for LLM (optional):
  SPICYCHAT_LLM_URL      - OpenAI-compatible API base URL (default: http://localhost:8080/v1)
  SPICYCHAT_LLM_KEY      - API key (default: not-needed)
  SPICYCHAT_LLM_MODEL    - Model name (default: auto-detect from server)
"""
    )
    parser.add_argument('-i', '--input', help='Input file (default: stdin)')
    parser.add_argument('-o', '--output', help='Output JSON file (default: stdout)')
    parser.add_argument('--pretty', action='store_true', help='Pretty print formatted text to stdout')
    parser.add_argument('--no-llm', action='store_true', help='Skip LLM calls, use fallback only')
    parser.add_argument('--no-enhance-opening-scene', action='store_true',
                        help='Keep the raw Greeting + Scenario as the opening scene')
    parser.add_argument('--name', help='Canonical character name (default: page header)')
    parser.add_argument('--llm-url', help='LLM API base URL')
    parser.add_argument('--llm-key', help='LLM API key')
    parser.add_argument('--llm-model', help='LLM model name')
    
    args = parser.parse_args()
    
    # Read input
    if args.input:
        input_text = Path(args.input).read_text(encoding='utf-8')
    else:
        input_text = sys.stdin.read()
    
    if not input_text.strip():
        print("Error: Empty input", file=sys.stderr)
        sys.exit(1)
    
    # Setup LLM client
    llm_client = None
    if not args.no_llm and HAS_OPENAI:
        llm_url = args.llm_url or os.environ.get('SPICYCHAT_LLM_URL', 'http://localhost:8080/v1')
        llm_key = args.llm_key or os.environ.get('SPICYCHAT_LLM_KEY', 'not-needed')
        llm_model = args.llm_model or os.environ.get('SPICYCHAT_LLM_MODEL', '')
        
        # If no model specified, try to fetch from server
        if not llm_model:
            try:
                import aiohttp
                async with aiohttp.ClientSession() as session:
                    headers = {}
                    if llm_key != 'not-needed':
                        headers['Authorization'] = f'Bearer {llm_key}'
                    async with session.get(f'{llm_url.rstrip("/")}/models', headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            models = [m.get('id') for m in data.get('data', []) if m.get('id')]
                            if models:
                                llm_model = models[0]
            except Exception as e:
                print(f"Warning: Could not discover an LLM model: {e}", file=sys.stderr)
        
        if llm_model:
            llm_client = LLMClient(llm_url, llm_key, llm_model)
            print(f"Using LLM: {llm_model} at {llm_url}", file=sys.stderr)
        else:
            print("Warning: No LLM model available, using fallback mode", file=sys.stderr)
    elif args.no_llm:
        print("LLM disabled by --no-llm flag", file=sys.stderr)
    else:
        print("Warning: openai package not installed, using fallback mode", file=sys.stderr)
    
    # Convert
    converter = SpicyChatConverter(llm_client)
    try:
        result = await converter.convert(
            input_text, name=args.name or "",
            enhance_opening_scene=not args.no_enhance_opening_scene)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    if result.renamed_from:
        print(
            f'Renamed "{result.renamed_from}" to "{result.role_name}" in the converted text',
            file=sys.stderr,
        )
    if result.completed_from:
        print(
            f'Role name completed with an invented surname: '
            f'"{result.completed_from}" -> "{result.role_name}"',
            file=sys.stderr,
        )
    
    # Output
    if args.pretty:
        print(result.to_formatted_text())
    
    if args.output:
        Path(args.output).write_text(result.to_json(), encoding='utf-8')
        print(f"JSON saved to {args.output}", file=sys.stderr)
    elif not args.pretty:
        # Default: output JSON to stdout
        print(result.to_json())


if __name__ == '__main__':
    asyncio.run(main())
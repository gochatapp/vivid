"""
Shared Perchance image-prompt instructions.

Role Maker (``/api/create_role_stream``) and the SpicyChat converter
(``/api/spicychat_convert``) have to describe a character the same way, so the
wording handed to the LLM lives here: both call sites build their prompt from
``IMAGE_PROMPT_RULES`` / ``IMAGE_PROMPT_DETAILS`` and fall back to
``image_prompt_fallback`` when the model leaves the section out. Editing this
module changes both pages at once -- never copy the text into a page.

``enforce_image_prompt_rules`` is the post-processing guard the SpicyChat
converter runs over the model's reply, so a prompt that ignored the instructions
still ships an attractive, smiling, hips-up portrait.
"""

import re

# Composition rules every generated image prompt must follow: the character is
# shown from the hips up, has to look attractive, has to be smiling, and that
# smile/pose still has to read as their personality.
IMAGE_PROMPT_RULES = (
    "Frame the shot from the hips up (hips/waist to the top of the head); never a "
    "head-and-shoulders close-up. Always make the character look attractive: a "
    "flattering angle and light, their best features to the fore, well-groomed hair "
    "and clear skin. Always make them smile: a warm, genuine smile with the mouth "
    "and eyes clearly showing it -- never a blank stare, pout, scowl or frown. The "
    "flavour of that smile (e.g. smirk, soft smile, grin, shy smile, bitten lip) "
    "and the pose and body language still have to match the character's "
    "personality, which wins over IMAGE LOOK for the face."
)

# The visual details every prompt has to spell out.
IMAGE_PROMPT_DETAILS = (
    "Include hair, eyes, an attractive smiling face, body type, clothing, "
    "lighting, and art style."
)


def image_prompt_fallback(subject: str, image_look: str = "") -> str:
    """Hips-up prompt used when the model leaves the IMAGE PROMPT section empty."""
    lead = (
        f"Hips-up shot of {subject}, framed from the hips to the top of the head, "
        f"attractive with a warm genuine smile, mouth and facial expression "
        f"matching their personality"
    )
    look = f", {image_look}" if image_look else ""
    return f"{lead}{look}, detailed, high quality"


# The rule keywords the guard looks for. The model words "attractive" and
# "smiling" however it likes, so these catch the synonyms it picks and the guard
# only adds what is actually missing.
_ATTRACTIVE_WORDS = (
    "attractive", "beautiful", "handsome", "gorgeous", "stunning",
    "alluring", "lovely", "cute", "good-looking", "good looking", "sexy",
)
_SMILE_RE = re.compile(r"\b(?:smil|smirk|grin)", re.IGNORECASE)

# Wording that fights the rules above: frowns/scowls contradict "always smiling"
# and close-up framing contradicts the hips-up shot, so the guard drops them
# instead of shipping "smiling warmly, ... scowling".
_CONTRADICTORY_FACE_RE = re.compile(
    r"\b(?:scowl|scowling|frown|frowning|glower|glowering|glare|glaring|pout|"
    r"pouting|sneer|sneering|deadpan|unsmiling|neutral (?:expression|face)|"
    r"angry (?:expression|face)|sad (?:expression|face))\b[,\s]*",
    re.IGNORECASE,
)
_CLOSE_UP_RE = re.compile(
    r"\b(?:head[-\s]and[-\s]shoulders\s+)?close[-\s]?up"
    r"(?:\s+(?:shot|portrait|photo|view))?[,\s]*",
    re.IGNORECASE,
)
# What a half-removed tag looks like ("of a girl" left over from "close-up of
# a girl"): the remaining fragment is dropped instead of shipped as a tag.
_TAG_FRAGMENT_RE = re.compile(
    r"^(?:of|with|and|in|on|at|to|from|for|a|an|the|her|his|their|its)\b",
    re.IGNORECASE,
)


def enforce_image_prompt_rules(prompt: str) -> str:
    """Return ``prompt`` guaranteed to follow ``IMAGE_PROMPT_RULES``.

    Models skip the framing, the attractiveness or the smile, and now and then
    write the opposite (``close-up``, ``scowling``). The contradictory wording is
    removed and the missing tags are prepended, so the prompt that reaches the
    image generator always shows an attractive, smiling character from the hips
    up. A prompt that already words all three its own way is returned untouched.
    """
    text = (prompt or "").strip()
    if not text:
        return text

    # Tags are comma separated, so clean them one at a time: a tag that was only
    # "close-up" or "frowning" disappears instead of leaving a dangling phrase.
    kept = []
    for tag in re.split(r"[,\n]+", text):
        tag = _CLOSE_UP_RE.sub("", tag)
        tag = _CONTRADICTORY_FACE_RE.sub("", tag)
        tag = re.sub(r"\s+", " ", tag).strip(" .;")
        if not tag or len(tag) < 3 or _TAG_FRAGMENT_RE.match(tag):
            continue
        kept.append(tag)
    text = ", ".join(kept)
    if not text:
        # Everything the model wrote was a contradiction, so ship the rules.
        return "medium shot from the hips up, attractive, smiling warmly"

    lowered = text.lower()
    leading = []
    if "hip" not in lowered:
        leading.append("medium shot from the hips up")
    if not any(word in lowered for word in _ATTRACTIVE_WORDS):
        leading.append("attractive")
    if not _SMILE_RE.search(lowered):
        leading.append("smiling warmly")
    return ", ".join(leading + [text]) if leading else text

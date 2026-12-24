"""
Telegram TTS module for Vivid Chat.

Provides:
- strip_markdown(text) — strips markdown formatting so TTS reads clean text
- strip_punctuation(text) — strips punctuation so TTS reads plain words (`.punct off`)
- async synthesize_speech(text, voice=None, speed=None, punct=True) -> Optional[bytes] — returns MP3 audio bytes

Text-to-speech is powered by ``edge-tts``, which streams MP3 audio straight from
Microsoft Edge's online TTS service. No external binaries (ffmpeg, mpv, ...) are
required — the only dependency is ``pip install edge-tts``.
"""

import io
import re
from typing import Optional

# Text-to-speech engine: Microsoft Edge TTS (MP3 output, pure Python)
try:
    import edge_tts
    HAS_EDGE_TTS = True
except ImportError:
    edge_tts = None
    HAS_EDGE_TTS = False

from .voices import DEFAULT_SPEED, default_voice_name, speed_to_rate

DEFAULT_VOICE = default_voice_name()


def strip_markdown(text: str) -> str:
    """Strip common Markdown formatting so TTS engines read clean text.

    Avoids reading asterisks, underscores, backticks, links, etc. as spoken characters.
    """
    if not text:
        return ""

    # Remove bold/italic markers: **text**, *text*, __text__, _text_
    text = re.sub(r'(\*\*|__)(.*?)\1', r'\2', text)

    # Remove inline code: `text`
    text = re.sub(r'`([^`]*)`', r'\1', text)

    # Remove images: ![alt](url) -> alt
    text = re.sub(r'!\[([^\]]*)\]\([^)]*\)', r'\1', text)

    # Remove links: [text](url) -> text
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)

    # Remove headers: # text, ## text, etc.
    text = re.sub(r'(?m)^\s{0,3}#{1,6}\s+', '', text)

    # Remove blockquotes: > text
    text = re.sub(r'(?m)^\s{0,3}>\s?', '', text)

    # Remove horizontal rules: ---, ***, ___
    text = re.sub(r'(?m)^\s{0,3}((-{3,})|(\*{3,})|(_{3,}))\s*$', '', text)

    # Remove list markers: - item, * item, + item, 1. item
    text = re.sub(r'(?m)^\s{0,3}([-*+]|\d+\.)\s+', '', text)

    # Remove strikethrough: ~~text~~
    text = re.sub(r'~~(.*?)~~', r'\1', text)

    # Clean up any leftover markdown characters
    for ch in ['**', '__', '*', '_', '`', '~~']:
        text = text.replace(ch, '')

    # Collapse multiple spaces and newlines
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def strip_punctuation(text: str) -> str:
    """Strip punctuation so TTS reads plain words (used when `.punct` is off).

    Periods, commas, quotes, dashes, ellipses and emoji are removed; the gaps
    they leave collapse into a single space. Apostrophes inside a word are kept
    ("don't", "it's", "o'clock") because dropping them makes the engine
    mispronounce contractions.
    """
    if not text:
        return ""

    # Curly apostrophes behave like the straight one.
    text = text.replace("\u2019", "'").replace("\u2018", "'")

    # Turn quotes/possessive apostrophes into spaces, keep in-word apostrophes.
    text = re.sub(r"(?<!\w)'|'(?!\w)", " ", text)

    # Drop every remaining non-word character except whitespace and apostrophes.
    text = re.sub(r"[^\w\s']", "", text)

    # Tidy the spacing the removed punctuation left behind.
    text = re.sub(r"\s+", " ", text)
    return text.strip()


async def synthesize_speech(
    text: str,
    voice: Optional[str] = None,
    speed: Optional[float] = None,
    punct: bool = True,
) -> Optional[bytes]:
    """Convert text to MP3 bytes using Microsoft Edge TTS (edge-tts).

    ``voice`` defaults to the catalog default and ``speed`` (a multiplier such
    as 1.2) defaults to normal 1.0x playback. ``punct`` keeps punctuation in the
    spoken text (natural pauses and intonation); pass ``False`` to strip it.
    Returns MP3 audio bytes, or None if synthesis fails or edge-tts is unavailable.
    """
    clean_text = strip_markdown(text)
    if not punct:
        clean_text = strip_punctuation(clean_text)
    if not clean_text:
        return None

    if not HAS_EDGE_TTS or edge_tts is None:
        print("⚠️ TTS warning: edge-tts is not installed; run `pip install edge-tts` to enable voice replies")
        return None

    selected_voice = voice or default_voice_name()
    rate = speed_to_rate(speed if speed is not None else DEFAULT_SPEED)
    try:
        comm = edge_tts.Communicate(clean_text, selected_voice, rate=rate)
        buf = io.BytesIO()
        async for chunk in comm.stream():
            # Handle both object and dict representations of chunks
            if isinstance(chunk, dict):
                if chunk.get('type') == "audio":
                    buf.write(chunk.get('data', b''))
            else:
                if getattr(chunk, 'type', None) == "audio":
                    buf.write(getattr(chunk, 'data', b''))

        mp3_bytes = buf.getvalue()
        return mp3_bytes if mp3_bytes else None
    except Exception as e:
        print(f"⚠️ TTS synthesis error: {e}")
        return None

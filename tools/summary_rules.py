#!/usr/bin/env python3
"""Shared requirements for the ~50 word character summary.

The summary becomes the gist description in Role Maker and on the SpicyChat
converter page, so it has to land in a narrow word budget. A long role
description makes models overshoot that budget, and failing the whole
conversion over it is worse than fitting the text: the constants, the prompt
wording and the fitting helper live here so they cannot drift apart.
"""

import re
from typing import List, Optional

SUMMARY_TARGET_WORDS = 50
SUMMARY_MIN_WORDS = 45
SUMMARY_MAX_WORDS = 55

SUMMARY_RULES = (
    f"Write one paragraph of exactly {SUMMARY_TARGET_WORDS} words. The hard "
    f"limit is {SUMMARY_MAX_WORDS} words -- a longer summary is rejected, so "
    "count the words and stop at the budget instead of writing a full bio. "
    "Capture the character's core identity, their key personality traits, "
    "their visual signature (hair, eyes, build, style) and how they treat the "
    "player: one or two vivid details beat a long list."
)

SUMMARY_FORMAT = (
    "One plain paragraph: no header lines, no name label, no bullet points, no "
    "quotes and no commentary -- just the summary text."
)


def summary_word_count(text: str) -> int:
    """Whitespace word count of a candidate summary."""
    return len((text or "").split())


def summary_length_ok(text: str) -> bool:
    """True when ``text`` sits inside the accepted word budget."""
    return SUMMARY_MIN_WORDS <= summary_word_count(text) <= SUMMARY_MAX_WORDS


def _sentences(text: str) -> List[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", text) if part.strip()]


def clamp_summary(
    text: str,
    min_words: Optional[int] = None,
    max_words: Optional[int] = None,
) -> str:
    """Fit an over-long summary into the word budget.

    Sentences are kept whole while they fit, so the trimmed summary still reads
    like prose; a single huge sentence falls back to a hard cut. Text that is
    already short is returned unchanged -- nothing can be invented here, and the
    summary is only the gist description.
    """
    min_words = SUMMARY_MIN_WORDS if min_words is None else min_words
    max_words = SUMMARY_MAX_WORDS if max_words is None else max_words

    clean = " ".join((text or "").split())
    words = clean.split()
    if len(words) <= max_words:
        return clean

    kept = ""
    for sentence in _sentences(clean):
        candidate = f"{kept} {sentence}".strip()
        if summary_word_count(candidate) > max_words:
            break
        kept = candidate
    if kept and summary_word_count(kept) >= min_words:
        return kept

    # "..."/no space keeps the cut inside the budget.
    return f"{' '.join(words[:max_words]).rstrip(' ,;:-')}..."

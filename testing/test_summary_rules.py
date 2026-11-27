"""
Regression tests for the shared 50-word summary budget.

A 400+ word role description makes models overshoot the summary budget, and the
converter used to fail the whole conversion instead of fixing the summary. The
budget, the prompt wording and the fitting helper live in
``tools/summary_rules.py``; this test pins them and the converter's wiring.

Run:  python testing/test_summary_rules.py
"""

import sys
from pathlib import Path

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools.summary_rules as sr
import tools.spicychat_converter as sc


PASS = 0
FAIL = 0


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def words(count, prefix="word"):
    return " ".join(f"{prefix}{index}" for index in range(1, count + 1))


def run():
    print("\nshared budget")
    check("target is 50 words", sr.SUMMARY_TARGET_WORDS == 50,
          str(sr.SUMMARY_TARGET_WORDS))
    check("accepted range is 45-55",
          (sr.SUMMARY_MIN_WORDS, sr.SUMMARY_MAX_WORDS) == (45, 55))
    check("rules state the target",
          f"exactly {sr.SUMMARY_TARGET_WORDS} words" in sr.SUMMARY_RULES)
    check("rules state the hard limit",
          f"hard limit is {sr.SUMMARY_MAX_WORDS} words" in sr.SUMMARY_RULES)
    check("rules forbid longer summaries",
          "rejected" in sr.SUMMARY_RULES)
    check("format asks for a single paragraph",
          "One plain paragraph" in sr.SUMMARY_FORMAT)
    check("converter imports the same rules object",
          sc.SUMMARY_RULES is sr.SUMMARY_RULES)
    check("converter imports the same format object",
          sc.SUMMARY_FORMAT is sr.SUMMARY_FORMAT)
    check("converter imports the same target",
          sc.SUMMARY_TARGET_WORDS == sr.SUMMARY_TARGET_WORDS)
    check("converter imports the same limit",
          sc.SUMMARY_MAX_WORDS == sr.SUMMARY_MAX_WORDS)

    print("\nlength checks")
    check("word count ignores extra whitespace",
          sr.summary_word_count("one  two\nthree") == 3)
    check("empty text is zero words", sr.summary_word_count("") == 0)
    check("44 words is below the budget",
          not sr.summary_length_ok(words(44)))
    check("45 words is inside the budget", sr.summary_length_ok(words(45)))
    check("55 words is inside the budget", sr.summary_length_ok(words(55)))
    check("56 words is above the budget",
          not sr.summary_length_ok(words(56)))

    print("\nfitting an over-long summary")
    tight = sr.clamp_summary(words(95))
    check("over-long text is cut to the budget",
          sr.summary_word_count(tight) <= sr.SUMMARY_MAX_WORDS,
          str(sr.summary_word_count(tight)))
    check("the cut text still satisfies the range",
          sr.summary_length_ok(tight), str(sr.summary_word_count(tight)))
    check("the cut ends with an ellipsis", tight.endswith("..."), tight[-20:])

    sentences = " ".join(
        f"Sentence number {index} keeps a few of its own words here."
        for index in range(1, 21)
    )
    fitted = sr.clamp_summary(sentences)
    check("a sentence-aware cut stops at a full stop",
          fitted.endswith("."), fitted[-40:])
    check("the sentence-aware cut fits the budget",
          sr.summary_word_count(fitted) <= sr.SUMMARY_MAX_WORDS,
          str(sr.summary_word_count(fitted)))
    check("the sentence-aware cut is still usable",
          sr.summary_word_count(fitted) >= sr.SUMMARY_MIN_WORDS,
          str(sr.summary_word_count(fitted)))

    short = "Too short to fill the budget."
    check("short text is returned unchanged",
          sr.clamp_summary(short) == short, sr.clamp_summary(short))
    check("blank text stays blank", sr.clamp_summary("") == "")
    check("an empty summary cannot be padded",
          sr.summary_word_count(sr.clamp_summary("")) == 0)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

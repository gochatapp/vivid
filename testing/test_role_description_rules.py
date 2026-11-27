"""
Regression tests for the shared Role Description requirements.

The converted Role Description is saved as the bot's role file, so it must be at
least 400 words, may invent the details SpicyChat never states (a surname for a
first-name-only character included), and always opens with Name / Age / Gender /
Location. The wording lives in ``tools/role_description_rules.py`` and the
converter imports it directly -- this test pins both the helpers and the
single-source-of-truth wiring.

Run:  python testing/test_role_description_rules.py
"""

import sys
from pathlib import Path

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tools.role_description_rules as rdr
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


def run():
    print("\nshared rules")
    check("400-word floor", rdr.ROLE_DESCRIPTION_MIN_WORDS == 400,
          str(rdr.ROLE_DESCRIPTION_MIN_WORDS))
    check("rules state the floor",
          "at least 400 words" in rdr.ROLE_DESCRIPTION_RULES)
    check("rules allow inventing details",
          "invent" in rdr.ROLE_DESCRIPTION_RULES.lower())
    check("rules allow inventing a surname",
          "surname" in rdr.ROLE_DESCRIPTION_RULES.lower(),
          rdr.ROLE_DESCRIPTION_RULES)
    check("format asks for the full name",
          "full name" in rdr.ROLE_DESCRIPTION_FORMAT.lower()
          and "surname" in rdr.ROLE_DESCRIPTION_FORMAT.lower(),
          rdr.ROLE_DESCRIPTION_FORMAT)
    check("rules require every field",
          all(f"{field}:" in rdr.ROLE_DESCRIPTION_FORMAT
              for field in rdr.ROLE_DESCRIPTION_FIELDS),
          rdr.ROLE_DESCRIPTION_FORMAT)
    check("field order is Name/Age/Gender/Location",
          rdr.ROLE_DESCRIPTION_FIELDS
          == ("Name", "Age", "Gender", "Location / Setting"))
    check("converter imports the same rules object",
          sc.ROLE_DESCRIPTION_RULES is rdr.ROLE_DESCRIPTION_RULES)
    check("converter imports the same format object",
          sc.ROLE_DESCRIPTION_FORMAT is rdr.ROLE_DESCRIPTION_FORMAT)
    check("converter imports the same word floor",
          sc.ROLE_DESCRIPTION_MIN_WORDS == rdr.ROLE_DESCRIPTION_MIN_WORDS)

    print("\nfield detection")
    header = "Name: Alex\n\nAge: 29\n\nGender: Female\n\nLocation / Setting: Portland."
    check("plain labels are found",
          rdr.missing_role_description_fields(header) == [],
          str(rdr.missing_role_description_fields(header)))
    check("bold labels are found",
          rdr.missing_role_description_fields("**Name:** Alex\n**Age:** 29")
          == ["Gender", "Location / Setting"])
    check("Gender / Pronouns spelling is accepted",
          rdr.has_role_description_field("Gender / Pronouns: she/her", "Gender"))
    check("Location shorthand is accepted",
          rdr.has_role_description_field("Location: Portland", "Location / Setting"))
    check("a sentence mentioning a label does not count",
          not rdr.has_role_description_field("Her name is Alex.", "Name"))
    check("empty text misses every field",
          rdr.missing_role_description_fields("") == list(rdr.ROLE_DESCRIPTION_FIELDS))

    # The model is asked to invent a surname; the converter reads it back out of
    # this line and promotes it to the Role Name, so only a real personal name
    # may come back.
    print("\nname line")
    check("full name is read off the Name line",
          rdr.role_description_name("Name: Mara Delacroix\n\nAge: 23") == "Mara Delacroix",
          rdr.role_description_name("Name: Mara Delacroix\n\nAge: 23"))
    check("bold labels and emphasis are tolerated",
          rdr.role_description_name("**Name:** **Mara Delacroix**") == "Mara Delacroix",
          rdr.role_description_name("**Name:** **Mara Delacroix**"))
    check("a trailing parenthetical is dropped",
          rdr.role_description_name("Name: Mara Delacroix (a goth roommate)") == "Mara Delacroix",
          rdr.role_description_name("Name: Mara Delacroix (a goth roommate)"))
    check("a first name alone is returned as-is",
          rdr.role_description_name("Name: Mara") == "Mara")
    check("the invented surname builds on the resolved name",
          rdr.role_description_name("Name: Mara Delacroix", base="Mara") == "Mara Delacroix",
          rdr.role_description_name("Name: Mara Delacroix", base="Mara"))
    check("a different first name is rejected",
          rdr.role_description_name("Name: Mora Delacroix", base="Mara") == "",
          rdr.role_description_name("Name: Mora Delacroix", base="Mara"))
    check("placeholder names are rejected",
          rdr.role_description_name("Name: Unspecified") == "")
    check("prose instead of a label is ignored",
          rdr.role_description_name("Mara Delacroix is a goth roommate.") == "")
    check("a sentence behind the label is rejected",
          rdr.role_description_name("Name: Mara and her roommate Alex") == "")
    check("four words are rejected",
          rdr.role_description_name("Name: Mara Delacroix of Portland") == "")
    check("a stray age is rejected",
          rdr.role_description_name("Name: Mara 23") == "")

    print("\nheader safety net")
    filled = rdr.ensure_role_description_header("Alex waves from the loft.", "Alex")
    check("missing header is prepended", filled.startswith("Name: Alex"), filled[:60])
    check("every label ends up present",
          rdr.missing_role_description_fields(filled) == [],
          str(rdr.missing_role_description_fields(filled)))
    check("body is preserved", "Alex waves from the loft." in filled)
    check("existing header is left alone",
          rdr.ensure_role_description_header(header, "Mora") == header)
    check("only the missing lines are added",
          rdr.ensure_role_description_header("Name: Alex\n\nAge: 29", "")
          .startswith("Gender: Unspecified\n\nLocation / Setting: Unspecified"),
          rdr.ensure_role_description_header("Name: Alex\n\nAge: 29", ""))
    check("blank text still yields all four labels",
          rdr.missing_role_description_fields(rdr.ensure_role_description_header(""))
          == [])

    print("\nno-LLM fallback")
    fallback = rdr.role_description_fallback("Alex is clever.", "Alex")
    check("fallback keeps the name", fallback.startswith("Name: Alex"), fallback[:40])
    check("fallback keeps the paste", "Alex is clever." in fallback)
    check("fallback carries the header fields",
          rdr.missing_role_description_fields(fallback) == [])
    check("header can be stripped back off for the fallbacks",
          rdr.strip_role_description_header(fallback) == "Alex is clever.",
          rdr.strip_role_description_header(fallback))
    check("stripping prose only is a no-op",
          rdr.strip_role_description_header("Alex waves.") == "Alex waves.")

    print("\nword count")
    check("word_count counts whitespace words", rdr.word_count("one two  three\nfour") == 4)
    check("word_count tolerates empty input", rdr.word_count("") == 0)

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

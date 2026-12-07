"""Regression tests for parsing and formatting full-page SpicyChat exports."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.spicychat_converter import (
    SpicyChatConverter,
    SpicyChatParser,
    rename_in_text,
    sanitize_name,
)
from tools.image_prompt_rules import IMAGE_PROMPT_DETAILS, IMAGE_PROMPT_RULES
from tools.role_description_rules import (
    ROLE_DESCRIPTION_FIELDS,
    ROLE_DESCRIPTION_FORMAT,
    ROLE_DESCRIPTION_MIN_WORDS,
    ROLE_DESCRIPTION_RULES,
)
from tools.summary_rules import (
    SUMMARY_MAX_WORDS,
    SUMMARY_MIN_WORDS,
    SUMMARY_TARGET_WORDS,
    clamp_summary,
)
import system.web_server as ws
from aiohttp.test_utils import TestClient, TestServer


EARLIER_SAMPLE = """Greeting
Hello, I am Alex.

Personality
Alex is clever, playful, and protective.

Scenario
You meet Alex at a quiet cafe.

Example Dialogues
{{char}}: You made it!
{{user}}: I said I would.
"""

MARA_PAGE = """SpicyChat
Mara
@hirabayashisama
583.1k
83%
1,075 tokens
Chat Now
Favorite
Share
Suggest Tag
Your sexy gothic roommate
Tsundere
MalePOV
FemalePOV
NSFW
Female
Anime
CNC
Bondage
English
Gothic
Romantic
Roommate
Greeting
SHOW LESS
Mara leans against the doorway and smiles. "You're late."
Personality
SHOW LESS
Mara is a gothic, sharp-tongued roommate with long black hair, blue eyes,
silver piercings, and a fondness for teasing the person she secretly cares for.
Scenario
SHOW LESS
You and Mara share an apartment, and she is waiting for you in the living room.
"""

# Re-uploaded card: the page was re-titled "Allie" but every section below still
# calls the character "Mora". The Role Name box (header) has to win.
ALLIE_PAGE = """SpicyChat
Allie
@kirbythemonkey

137.4k

75%

791
tokens

Chat Now

Favorite

Share

Your friendly and attractive goth roommate.

Gothic
Female
Roommate
Comedy
NSFW
MalePOV
FemalePOV
Anal
CNC
Friend
Gentle Dom

Suggest Tag
Greeting

Hey, {{user}}, what do you think of this new shirt? she shows {{user}} her shirt, it reads, you drink white monsters, I ride them I bought it off of Amazon, I found it funny since I’m a virgin, but genuinely, what do you think? what will you do? Compliment her? Say she made a good choice? Tell her it’s a bad shirt… or, are you going to ask to see her pink monster?

SHOW LESS

Personality

Mora is a sarcastic, alternative/goth girl who hides a shy, inexperienced nature behind a layer of edgy irony. She sports heavy eye bags, unkempt dark hair, and a signature smug grin. She loves internet culture, dark humor, and wearing intentionally provocative clothing just to get a reaction out of people.
While she acts overly confident and talks big to sound cool, she is actually an absolute virgin with zero real-world romantic experience. This makes her incredibly easy to fluster. If {{user}} calls her bluff, matches her energy, or turns the flirting back on her, her smug facade completely crumbles into a stuttering, blushing mess. She relies heavily on casual slang (bro, deadass, fr) to mask her nervousness.

SHOW LESS

Scenario

{{char}} and {{user}} are hanging out alone in {{char}}'s messy, dimly lit bedroom, surrounded by video game cases, empty energy drink cans, and gothic posters. {{char}} has just unpacked an ironic novelty shirt she ordered online and immediately put it on to show {{user}}. She is standing right in front of {{user}}, tugging the fabric forward with a smug, teasing smile, eagerly waiting to see how they will react to the suggestive text on her shirt.

SHOW LESS

Example Dialogues

{{user}}: Bro, me too.
{{char}}: Mora blanks for a second, her smug grin instantly faltering into a stunned, deadpan stare. Wait, deadass? You too? She breaks out into sudden, loud laughter, punching your arm playfully to hide her relief. No way! I thought I was the only one rocking a zero-experience streak around here. High five for the pure squad, bro! We're practically invincible.
{{user}}: Show me your pink monster.
{{char}}: Mora's eyes widen in absolute shock. A deep, furious blush instantly rushes across her face, completely shattering her confident demeanor. W-What?! Hey! She stammers out, quickly dropping the hem of her shirt and crossing her arms defensively over her chest. I—that is not what the shirt meant! Don't make it weird, you absolute menace! I was just joking!
{{user}}: Honestly, that shirt is kind of cringe.
{{char}}: Mora gasps dramatically, pressing a hand to her chest as if physically wounded, though a small, amused smirk tugs at her lips. Cringe?! Excuse you, this is peak comedy. It's called irony, look it up. You just don't appreciate high fashion when it's staring you right in the face.
{{user}}: It actually looks pretty good on you.
{{char}}: Mora blinks, caught off guard by the genuine compliment. Her cocky expression softens for a fraction of a second, her fingers nervously twirling a strand of her dark hair. Oh. Uh... thanks. Glad you like it. She quickly smirks again, trying to regain her footing. I mean, obviously it does. I make everything look good, fr.
"""

# A scene partner mentioned over and over must not be mistaken for the
# character: "Jake" speaks inside the {{char}} lines but never describes
# himself, so the body name stays unresolved.
SIDE_CHARACTER_PAGE = """SpicyChat
Blaire
@cheerleader
12.4k
75%
Greeting
Hey, {{user}}.
Personality
Blaire is your 21-year-old college roommate, a redheaded cheerleader.
She is dating the university quarterback, Jake. Jake likes showing her off.
Jake told her her ass was too fat, and Jake has been smug about it since.
Scenario
Blaire calls you into her bedroom.
Example Dialogues
{{char}}: Jake keeps texting me.
{{char}}: Ugh, Jake again.
"""

SUMMARY = (
    "Mara is a gothic roommate with long black hair, blue eyes, and silver "
    "piercings. Sharp-tongued and teasing, she hides genuine affection beneath "
    "her aloof manner. Sharing an apartment creates intimate, everyday "
    "encounters where playful friction, guarded tenderness, and slow-building "
    "romance shape her dynamic with the user."
)

IMAGE_PROMPT_REPLY = "medium shot from the hips up, long black hair, blue eyes, softly smiling"

# What the model actually returns when it sees the 400+ word description: twice
# the budget. The old code raised "LLM summary must contain 45-55 words".
LONG_SUMMARY = f"{SUMMARY} {SUMMARY}"


# Filler paragraph pushed through the word floor so the fake "good" reply looks
# like a real 400+ word role description and never triggers the expand retry.
_ROLE_FILLER = (
    "{{char}} keeps the cafe's back booth for regulars and remembers every order, "
    "and the loft above it is cluttered with half-finished repairs, mismatched "
    "mugs, and a record player that only works when it feels like it. "
)


def make_role_description(name="Alex", extra=""):
    """A full role description reply: header, personality, filler padding."""
    parts = [
        f"Name: {name}",
        "Age: 29",
        "Gender: Female",
        "Location / Setting: a converted loft above a late-night cafe in Portland.",
        f"{name} is clever, playful, and protective.",
    ]
    if extra:
        parts.append(extra)
    parts.append(_ROLE_FILLER.replace("{{char}}", name) * 12)
    return "\n\n".join(parts).strip()


ROLE_DESCRIPTION = make_role_description(
    extra="{{char}}: You made it!\n\n{{user}}: I said I would."
)


class FakeLLM:
    def __init__(self, replies=None, error=None):
        self.replies = list(replies or [ROLE_DESCRIPTION, SUMMARY, IMAGE_PROMPT_REPLY])
        self.error = error
        self.messages = []

    async def chat(self, messages, temperature=0.7, max_tokens=2000):
        self.messages.append(messages)
        if self.error:
            raise self.error
        return self.replies.pop(0)


class SpicyChatParserTests(unittest.TestCase):
    def test_full_page_chrome_and_controls_are_excluded(self):
        sections = SpicyChatParser().parse(MARA_PAGE)

        self.assertIn('Mara leans against the doorway', sections.greeting)
        self.assertIn('long black hair', sections.personality)
        self.assertIn('You and Mara share an apartment', sections.scenario)
        combined = '\n'.join(vars(sections).values())
        for noise in (
            '583.1k', '83%', '1,075 tokens', 'Chat Now', 'Favorite',
            'Suggest Tag', 'Your sexy gothic roommate', 'Tsundere', 'NSFW',
            'SHOW LESS',
        ):
            self.assertNotIn(noise.lower(), combined.lower())

    def test_sections_are_case_insensitive_and_optional(self):
        sections = SpicyChatParser().parse(
            "gReEtInG\nHi.\n\nSCENARIO\nA quiet room.\n\nPersonality\nSHOW LESS\n"
        )

        self.assertEqual(sections.greeting, "Hi.")
        self.assertEqual(sections.scenario, "A quiet room.")
        self.assertEqual(sections.personality, "")
        self.assertEqual(sections.example_dialogues, "")

    def test_name_is_read_from_page_header(self):
        self.assertEqual(SpicyChatParser().extract_name(MARA_PAGE), "Mara")

    def test_name_falls_back_to_a_short_leading_line(self):
        self.assertEqual(
            SpicyChatParser().extract_name("Mara\nGreeting\nHi."), "Mara"
        )

    def test_name_is_empty_without_page_chrome(self):
        parser = SpicyChatParser()
        self.assertEqual(parser.extract_name(EARLIER_SAMPLE), "")
        self.assertEqual(parser.extract_name(""), "")
        self.assertEqual(parser.extract_name(" \n "), "")

    def test_name_ignores_stat_and_button_chrome(self):
        page = (
            "SpicyChat\n@someone\n583.1k\n83%\n1,075 tokens\n"
            "Chat Now\nFavorite\nGreeting\nHi."
        )
        self.assertEqual(SpicyChatParser().extract_name(page), "")

    def test_name_is_read_from_a_retitled_page_header(self):
        self.assertEqual(SpicyChatParser().extract_name(ALLIE_PAGE), "Allie")

    def test_body_name_finds_the_stale_name_after_a_retitle(self):
        parser = SpicyChatParser()
        sections = parser.parse(ALLIE_PAGE)

        self.assertIn("Mora is a sarcastic", sections.personality)
        self.assertEqual(parser.detect_body_name(sections), "Mora")

    def test_body_name_skips_the_canonical_name(self):
        parser = SpicyChatParser()
        sections = parser.parse(ALLIE_PAGE)

        self.assertEqual(parser.detect_body_name(sections, exclude="Mora"), "")
        self.assertEqual(parser.detect_body_name(parser.parse(MARA_PAGE)), "")
        self.assertEqual(parser.detect_body_name(parser.parse(EARLIER_SAMPLE)), "")

    def test_body_name_ignores_a_scene_partner(self):
        parser = SpicyChatParser()

        self.assertEqual(
            parser.detect_body_name(parser.parse(SIDE_CHARACTER_PAGE)), ""
        )


class NameHelperTests(unittest.TestCase):
    def test_sanitize_name_strips_chrome(self):
        self.assertEqual(sanitize_name("  @Allie!! "), "Allie")
        self.assertEqual(sanitize_name("Allie\nMora"), "Allie Mora")
        self.assertEqual(sanitize_name(""), "")
        self.assertEqual(sanitize_name(None), "")

    def test_rename_in_text_skips_handles_and_longer_words(self):
        text = "Mora waves. @MoraFan cheers. Morality is not Mora's."
        renamed, count = rename_in_text(text, "Mora", "Allie")

        self.assertEqual(count, 2)
        self.assertEqual(renamed, "Allie waves. @MoraFan cheers. Morality is not Allie's.")

    def test_rename_in_text_is_a_no_op_for_the_same_name(self):
        self.assertEqual(rename_in_text("Mora smiles", "Mora", "Mora"), ("Mora smiles", 0))


class SpicyChatConverterTests(unittest.IsolatedAsyncioTestCase):
    async def test_conversion_populates_fields_from_earlier_sample(self):
        llm = FakeLLM()
        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        self.assertIn("Hello, I am Alex.", result.opening_scene)
        self.assertIn("You meet Alex at a quiet cafe.", result.opening_scene)
        # The Role Description is a full sheet, not the raw paste: it opens with
        # the four labelled lines and clears the 400-word floor.
        self.assertTrue(result.role_description.startswith("Name: Alex"))
        self.assertIn("Age:", result.role_description)
        self.assertIn("Gender:", result.role_description)
        self.assertIn("Location / Setting:", result.role_description)
        self.assertIn("Alex is clever", result.role_description)
        self.assertIn("You made it!", result.role_description)
        self.assertGreaterEqual(
            len(result.role_description.split()), ROLE_DESCRIPTION_MIN_WORDS
        )
        self.assertTrue(45 <= len(result.role_summary_50_words.split()) <= 55)
        # Framed from the hips up like Role Maker's prompt, and sold as an
        # attractive character who is smiling: the fake reply only said "softly
        # smiling", so the attractiveness is the guard's addition.
        self.assertIn("hips up", result.perchance_image_prompt.lower())
        self.assertIn("attractive", result.perchance_image_prompt.lower())
        self.assertIn("smil", result.perchance_image_prompt.lower())
        # role description, summary, image prompt
        self.assertEqual(len(llm.messages), 3)
        # The summary and image prompt are written from the new description.
        prompts = "\n".join(message["content"] for call in llm.messages for message in call)
        self.assertIn("Name: Alex", prompts)
        # This paste never states a name in the page chrome, so there is nothing
        # to complete with a surname either.
        self.assertEqual(result.role_name, "")
        self.assertEqual(result.completed_from, "")

    async def test_opening_scene_keeps_the_scenario_through_the_summary_split(self):
        llm = FakeLLM()
        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        # Save paths (system/web_server.py, system/handlers.py) keep only the
        # text before "\n---\n" because that marker introduces an optional
        # summary. A '---' divider between Greeting and Scenario would make
        # them throw the Scenario away.
        self.assertNotIn("\n---\n", result.opening_scene)
        kept = result.opening_scene.split("\n---\n")[0]
        self.assertIn("Hello, I am Alex.", kept)
        self.assertIn("You meet Alex at a quiet cafe.", kept)

    async def test_role_description_prompt_carries_the_shared_rules(self):
        llm = FakeLLM()
        await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        role_call = "\n".join(message["content"] for message in llm.messages[0])
        self.assertIn(ROLE_DESCRIPTION_RULES, role_call)
        self.assertIn(ROLE_DESCRIPTION_FORMAT, role_call)
        self.assertIn(f"at least {ROLE_DESCRIPTION_MIN_WORDS} words", role_call)
        self.assertIn("invent", role_call.lower())
        # SpicyChat cards rarely carry a surname; the model has to invent one so
        # the Role Name box can be completed too.
        self.assertIn("surname", role_call.lower())
        # The placeholder guidance must reach the model verbatim: an f-string
        # slip would silently turn {{char}} into {char}.
        self.assertIn("{{char}}", role_call)
        self.assertIn("{{user}}", role_call)
        for field in ROLE_DESCRIPTION_FIELDS:
            self.assertIn(f"{field}:", role_call)

    async def test_role_description_is_expanded_when_the_model_undershoots(self):
        short = "Name: Alex\n\nAge: 29\n\nGender: Female\n\nLocation / Setting: a cafe."
        expanded = make_role_description()
        llm = FakeLLM(replies=[short, expanded, SUMMARY, IMAGE_PROMPT_REPLY])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        self.assertGreaterEqual(
            len(result.role_description.split()), ROLE_DESCRIPTION_MIN_WORDS
        )
        self.assertEqual(len(llm.messages), 4)
        retry_prompt = llm.messages[1][1]["content"]
        self.assertIn(f"at least {ROLE_DESCRIPTION_MIN_WORDS} words", retry_prompt)
        self.assertIn(ROLE_DESCRIPTION_FORMAT, retry_prompt)

    async def test_role_description_header_is_added_when_the_model_skips_it(self):
        no_header = _ROLE_FILLER.replace("{{char}}", "Alex") * 12
        llm = FakeLLM(replies=[no_header, SUMMARY, IMAGE_PROMPT_REPLY])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        # This paste never states a name, so the safety-net header is filled in
        # with placeholders instead of guessing one.
        self.assertTrue(result.role_description.startswith("Name:"))
        for field in ROLE_DESCRIPTION_FIELDS[1:]:
            self.assertIn(f"{field}:", result.role_description)
        self.assertIn(no_header.strip(), result.role_description)

    async def test_role_description_without_llm_keeps_the_paste_and_header(self):
        converter = SpicyChatConverter()

        description = await converter.generate_role_description(
            "Alex is clever, playful, and protective.", "", name="Alex")

        self.assertTrue(description.startswith("Name: Alex"))
        self.assertIn("Age:", description)
        self.assertIn("Gender:", description)
        self.assertIn("Location / Setting:", description)
        self.assertIn("Alex is clever", description)

    async def test_conversion_uses_mara_content_and_ignores_page_noise(self):
        llm = FakeLLM(replies=[
            make_role_description("Mara"), SUMMARY, IMAGE_PROMPT_REPLY,
        ])
        result = await SpicyChatConverter(llm).convert(MARA_PAGE)

        combined = result.opening_scene + result.role_description
        self.assertIn("Name: Mara", result.role_description)
        for noise in ("@hirabayashisama", "SHOW LESS", "583.1k", "Suggest Tag"):
            self.assertNotIn(noise.lower(), combined.lower())
        self.assertTrue(result.role_summary_50_words)
        self.assertTrue(result.perchance_image_prompt)
        prompts = "\n".join(message["content"] for call in llm.messages for message in call)
        self.assertIn("long black hair", prompts)
        self.assertIn("from the hips up", prompts.lower())
        self.assertIn("personality", prompts.lower())
        self.assertEqual(
            set(result.to_dict()),
            {
                "opening_scene",
                "role_description",
                "role_summary_50_words",
                "perchance_image_prompt",
            },
        )

    async def test_image_prompt_instructions_match_role_maker(self):
        """The converter must ask the LLM for Role Maker's exact framing rules."""
        llm = FakeLLM()
        await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        image_call = "\n".join(message["content"] for message in llm.messages[-1])
        self.assertIn(IMAGE_PROMPT_RULES, image_call)
        self.assertIn(IMAGE_PROMPT_DETAILS, image_call)
        self.assertNotIn("waist up portrait", image_call.lower())
        # Attractive and smiling are requirements now, but still as prose rules --
        # no shouted "MUST be smiling" instructions.
        self.assertIn("attractive", image_call.lower())
        self.assertIn("smile", image_call.lower())
        self.assertNotIn("MUST be smiling", image_call)

    async def test_conversion_renames_the_stale_body_name_to_the_header(self):
        stale_description = make_role_description(
            "Mora",
            extra=(
                "Mora is a sarcastic, alternative/goth girl.\n\n"
                "Mora blanks for a second, then smirks.\n\n"
                "{{user}}: Hey.\n\n{{char}}: Mora's eyes widen."
            ),
        )
        llm = FakeLLM(replies=[stale_description, SUMMARY, IMAGE_PROMPT_REPLY])
        result = await SpicyChatConverter(llm).convert(ALLIE_PAGE)

        self.assertEqual(result.role_name, "Allie")
        self.assertEqual(result.renamed_from, "Mora")
        self.assertIn("Name: Allie", result.role_description)
        self.assertIn("Allie is a sarcastic", result.role_description)
        self.assertIn("Allie blanks for a second", result.role_description)
        self.assertIn("Allie's eyes widen", result.role_description)
        self.assertNotIn("Mora", result.role_description)
        self.assertNotIn("Mora", result.opening_scene)

        prompts = "\n".join(message["content"] for call in llm.messages for message in call)
        self.assertIn("The character's name is Allie", prompts)
        # Name bookkeeping stays out of the exported JSON.
        self.assertEqual(
            set(result.to_dict()),
            {
                "opening_scene",
                "role_description",
                "role_summary_50_words",
                "perchance_image_prompt",
            },
        )

    async def test_conversion_honours_a_typed_role_name(self):
        llm = FakeLLM(replies=[
            make_role_description("Mora"), SUMMARY, IMAGE_PROMPT_REPLY,
        ])
        result = await SpicyChatConverter(llm).convert(ALLIE_PAGE, name="Mora")

        self.assertEqual(result.role_name, "Mora")
        self.assertEqual(result.renamed_from, "")
        self.assertIn("Name: Mora", result.role_description)
        self.assertIn("Mora is clever", result.role_description)
        self.assertNotIn("Allie", result.role_description)

        prompts = "\n".join(message["content"] for call in llm.messages for message in call)
        self.assertIn("The character's name is Mora", prompts)

    async def test_invented_surname_completes_a_first_name_only_role_name(self):
        description = make_role_description(
            "Mara Delacroix",
            extra="Mara is a gothic, sharp-tongued roommate.",
        )
        llm = FakeLLM(replies=[description, SUMMARY, IMAGE_PROMPT_REPLY])

        result = await SpicyChatConverter(llm).convert(MARA_PAGE)

        self.assertEqual(result.role_name, "Mara Delacroix")
        self.assertEqual(result.completed_from, "Mara")
        self.assertIn("Name: Mara Delacroix", result.role_description)
        self.assertIn("Mara is a gothic", result.role_description)
        # The header fields the card never states are invented next to it.
        for field in ROLE_DESCRIPTION_FIELDS[1:]:
            self.assertIn(f"{field}:", result.role_description)
        # The later prompts and the published name follow the full name.
        prompts = "\n".join(message["content"] for call in llm.messages for message in call)
        self.assertIn("The character's name is Mara Delacroix", prompts)
        self.assertTrue(result.role_summary_50_words)

    async def test_typed_first_name_is_completed_with_the_invented_surname(self):
        description = make_role_description(
            "Allie Delacroix",
            extra="Allie is a sarcastic, alternative/goth girl.",
        )
        llm = FakeLLM(replies=[description, SUMMARY, IMAGE_PROMPT_REPLY])

        result = await SpicyChatConverter(llm).convert(ALLIE_PAGE, name="Allie")

        self.assertEqual(result.role_name, "Allie Delacroix")
        self.assertEqual(result.completed_from, "Allie")
        self.assertEqual(result.renamed_from, "Mora")
        self.assertIn("Name: Allie Delacroix", result.role_description)
        # The stale body name is still dropped in favour of the first name.
        self.assertIn("Allie is a sarcastic", result.role_description)
        self.assertNotIn("Mora", result.role_description)

    async def test_typed_full_name_is_left_alone(self):
        llm = FakeLLM(replies=[
            make_role_description("Mara Quinn"), SUMMARY, IMAGE_PROMPT_REPLY,
        ])

        result = await SpicyChatConverter(llm).convert(MARA_PAGE, name="Mara Quinn")

        self.assertEqual(result.role_name, "Mara Quinn")
        self.assertEqual(result.completed_from, "")
        self.assertIn("Name: Mara Quinn", result.role_description)

    async def test_a_different_first_name_in_the_name_line_is_not_promoted(self):
        llm = FakeLLM(replies=[
            make_role_description("Mora Delacroix"), SUMMARY, IMAGE_PROMPT_REPLY,
        ])

        result = await SpicyChatConverter(llm).convert(MARA_PAGE)

        # The model renamed the character outright: the resolved name wins.
        self.assertEqual(result.role_name, "Mara")
        self.assertEqual(result.completed_from, "")

    async def test_uncertain_name_lines_leave_the_role_name_alone(self):
        for name_line in ("Name: Unspecified", "Name: Mara Delacroix of Portland"):
            with self.subTest(name_line=name_line):
                description = make_role_description("Mara").replace(
                    "Name: Mara", name_line, 1)
                llm = FakeLLM(replies=[
                    description, SUMMARY, IMAGE_PROMPT_REPLY,
                ])

                result = await SpicyChatConverter(llm).convert(MARA_PAGE)

                self.assertEqual(result.role_name, "Mara")
                self.assertEqual(result.completed_from, "")

    async def test_conversion_sanitizes_the_role_name(self):
        llm = FakeLLM(replies=[
            make_role_description("Mora", extra="Mora is a sarcastic goth roommate."),
            SUMMARY,
            IMAGE_PROMPT_REPLY,
        ])
        result = await SpicyChatConverter(llm).convert(ALLIE_PAGE, name="  @Allie!! ")

        self.assertEqual(result.role_name, "Allie")
        self.assertEqual(result.renamed_from, "Mora")
        self.assertIn("Name: Allie", result.role_description)
        self.assertIn("Allie is a sarcastic", result.role_description)

    async def test_body_name_becomes_the_role_name_when_no_header_exists(self):
        llm = FakeLLM(replies=[
            make_role_description("Mora"), SUMMARY, IMAGE_PROMPT_REPLY,
        ])
        body_only = "Greeting" + ALLIE_PAGE.split("Greeting", 1)[1]
        result = await SpicyChatConverter(llm).convert(body_only)

        self.assertEqual(result.role_name, "Mora")
        self.assertEqual(result.renamed_from, "")
        self.assertIn("Mora is clever", result.role_description)

    async def test_stale_name_is_stripped_from_the_llm_output(self):
        stale_summary = SUMMARY.replace("Mara", "Mora")
        llm = FakeLLM(replies=[
            make_role_description("Mora", extra="Mora is a sarcastic goth."),
            stale_summary,
            "medium shot from the hips up, Mora, smirking",
        ])
        result = await SpicyChatConverter(llm).convert(ALLIE_PAGE)

        self.assertIn("Allie is a sarcastic", result.role_description)
        self.assertNotIn("Mora", result.role_description)
        self.assertIn("Allie", result.role_summary_50_words)
        self.assertNotIn("Mora", result.role_summary_50_words)
        self.assertNotIn("Mora", result.perchance_image_prompt)

    async def test_llm_failures_are_reported(self):
        converter = SpicyChatConverter(FakeLLM(error=RuntimeError("provider unavailable")))

        with self.assertRaisesRegex(RuntimeError, "provider unavailable"):
            await converter.convert(EARLIER_SAMPLE)

    async def test_empty_input_is_reported(self):
        with self.assertRaisesRegex(ValueError, "No recognizable content"):
            await SpicyChatConverter().convert(" \n ")

    async def test_no_llm_fallbacks_ignore_the_role_description_header(self):
        converter = SpicyChatConverter()
        description = await converter.generate_role_description(
            "Mara is a gothic roommate with long black hair.", "", name="Mara")

        summary = await converter.generate_summary_50_words(description, "")
        prompt = await converter.generate_perchance_image_prompt(description, "")

        self.assertNotIn("Name:", summary)
        self.assertNotIn("Location / Setting:", summary)
        self.assertTrue(
            prompt.startswith("Hips-up shot of Mara is a gothic roommate"), prompt
        )

    async def test_image_prompt_without_llm_uses_role_makers_fallback(self):
        converter = SpicyChatConverter()

        prompt = await converter.generate_perchance_image_prompt(
            "Allie is a sarcastic roommate with long black hair.", "")

        self.assertTrue(prompt.startswith("Hips-up shot of Allie"), prompt)
        self.assertIn("from the hips to the top of the head", prompt)
        self.assertIn("personality", prompt)
        # The no-LLM fallback sells the character the same way the rules do.
        self.assertIn("attractive", prompt.lower())
        self.assertIn("smile", prompt.lower())

    async def test_image_prompt_gains_attractiveness_and_a_smile(self):
        """A reply that skips both still ships an attractive, smiling prompt."""
        llm = FakeLLM(replies=[
            ROLE_DESCRIPTION,
            SUMMARY,
            "medium shot from the hips up, long black hair, grey eyes",
        ])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        prompt = result.perchance_image_prompt
        self.assertIn("attractive", prompt.lower())
        self.assertIn("smiling warmly", prompt.lower())
        # The model's own wording is kept after the added tags.
        self.assertIn("grey eyes", prompt)

    async def test_image_prompt_keeps_its_own_attractive_smile_wording(self):
        """Beautiful/grinning already cover the rules, so nothing is prepended."""
        reply = "hips-up portrait, beautiful, grinning, golden hour"
        llm = FakeLLM(replies=[ROLE_DESCRIPTION, SUMMARY, reply])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        self.assertEqual(result.perchance_image_prompt, reply)

    async def test_image_prompt_drops_wording_that_contradicts_the_rules(self):
        """A close-up of a scowl cannot ship beside "smiling warmly"."""
        llm = FakeLLM(replies=[
            ROLE_DESCRIPTION,
            SUMMARY,
            "close-up, scowling, long black hair, blue eyes",
        ])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        prompt = result.perchance_image_prompt
        self.assertNotIn("close-up", prompt.lower())
        self.assertNotIn("scowl", prompt.lower())
        self.assertIn("hips up", prompt.lower())
        self.assertIn("attractive", prompt.lower())
        self.assertIn("smiling warmly", prompt.lower())
        self.assertIn("long black hair", prompt)

    async def test_over_long_summary_is_retried_with_the_word_budget(self):
        self.assertGreater(len(LONG_SUMMARY.split()), SUMMARY_MAX_WORDS)
        llm = FakeLLM(replies=[ROLE_DESCRIPTION, LONG_SUMMARY, SUMMARY, IMAGE_PROMPT_REPLY])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        self.assertEqual(result.role_summary_50_words, SUMMARY)
        self.assertEqual(len(llm.messages), 4)
        retry_prompt = "\n".join(
            message["content"] for message in llm.messages[2]
        )
        self.assertIn(f"The draft is {len(LONG_SUMMARY.split())} words", retry_prompt)
        self.assertIn(f"hard limit is {SUMMARY_MAX_WORDS} words", retry_prompt)
        self.assertIn("Rewrite the character summary", retry_prompt)

    async def test_over_long_summary_is_fitted_when_the_retry_also_overshoots(self):
        llm = FakeLLM(replies=[
            ROLE_DESCRIPTION, LONG_SUMMARY, LONG_SUMMARY, IMAGE_PROMPT_REPLY,
        ])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        words = len(result.role_summary_50_words.split())
        self.assertLessEqual(words, SUMMARY_MAX_WORDS)
        self.assertGreaterEqual(words, SUMMARY_MIN_WORDS)
        self.assertTrue(result.perchance_image_prompt)

    async def test_short_summary_is_retried_then_accepted(self):
        llm = FakeLLM(replies=[
            ROLE_DESCRIPTION, "Too short.", "Still short here.", IMAGE_PROMPT_REPLY,
        ])

        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        self.assertEqual(result.role_summary_50_words, "Still short here.")
        self.assertTrue(result.perchance_image_prompt)

    async def test_empty_summary_is_still_reported(self):
        llm = FakeLLM(replies=[ROLE_DESCRIPTION, "", "unused"])

        with self.assertRaisesRegex(ValueError, "empty character summary"):
            await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

    async def test_summary_prompt_carries_the_shared_word_budget(self):
        llm = FakeLLM()

        await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        prompt = "\n".join(message["content"] for message in llm.messages[1])
        self.assertIn(f"exactly {SUMMARY_TARGET_WORDS} words", prompt)
        self.assertIn(f"hard limit is {SUMMARY_MAX_WORDS} words", prompt)

    def test_clamp_summary_fits_an_over_long_paragraph(self):
        clamped = clamp_summary(LONG_SUMMARY * 2)

        self.assertLessEqual(len(clamped.split()), SUMMARY_MAX_WORDS)
        self.assertGreaterEqual(len(clamped.split()), SUMMARY_MIN_WORDS)

    async def test_api_uses_selected_provider_without_openai_credentials(self):
        provider_name = "__spicychat_api_test__"
        provider_url = "http://spicychat-api-test.local"

        class FakeProvider:
            def __init__(self):
                self.replies = [ROLE_DESCRIPTION, SUMMARY, IMAGE_PROMPT_REPLY]
                self.calls = []

            async def chat(self, model, messages, options):
                self.calls.append((model, messages, options))
                return self.replies.pop(0)

        provider = FakeProvider()
        ws.providers[provider_name] = provider
        ws.providers_config.append({"name": provider_name, "url": provider_url})
        try:
            async with TestClient(TestServer(ws.create_web_app())) as client:
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": EARLIER_SAMPLE,
                    "server_url": provider_url,
                    "model": "fake-model",
                })
                self.assertEqual(response.status, 200, await response.text())
                data = await response.json()

            self.assertIn("Hello, I am Alex.", data["opening_scene"])
            self.assertIn("Alex is clever", data["role_description"])
            self.assertEqual(data["role_summary_50_words"], SUMMARY)
            self.assertIn("hips up", data["perchance_image_prompt"].lower())
            self.assertEqual(len(provider.calls), 3)
        finally:
            ws.providers.pop(provider_name, None)
            ws.providers_config[:] = [
                config for config in ws.providers_config
                if config.get("name") != provider_name
            ]

    async def test_api_fits_an_over_long_summary_instead_of_failing(self):
        """The reported bug: a 95-word summary used to fail the whole request."""
        provider_name = "__spicychat_api_long_summary__"
        provider_url = "http://spicychat-api-long-summary.local"

        class FakeProvider:
            def __init__(self):
                # Description, then two over-long summaries: the retry misses
                # too, so the API must fit the draft instead of erroring.
                self.replies = [
                    ROLE_DESCRIPTION, LONG_SUMMARY, LONG_SUMMARY, IMAGE_PROMPT_REPLY,
                ]

            async def chat(self, model, messages, options):
                return self.replies.pop(0)

        provider = FakeProvider()
        ws.providers[provider_name] = provider
        ws.providers_config.append({"name": provider_name, "url": provider_url})
        try:
            async with TestClient(TestServer(ws.create_web_app())) as client:
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": EARLIER_SAMPLE,
                    "server_url": provider_url,
                    "model": "fake-model",
                })
                self.assertEqual(response.status, 200, await response.text())
                data = await response.json()

            self.assertNotIn("45-55 words", data.get("error", ""))
            summary_words = len(data["role_summary_50_words"].split())
            self.assertLessEqual(summary_words, SUMMARY_MAX_WORDS)
            self.assertGreaterEqual(summary_words, SUMMARY_MIN_WORDS)
            self.assertTrue(data["perchance_image_prompt"])
        finally:
            ws.providers.pop(provider_name, None)
            ws.providers_config[:] = [
                config for config in ws.providers_config
                if config.get("name") != provider_name
            ]

    async def test_api_returns_role_name_for_full_page_paste(self):
        provider_name = "__spicychat_api_name_test__"
        provider_url = "http://spicychat-api-name-test.local"

        class FakeProvider:
            def __init__(self):
                self.replies = [make_role_description("Mara"), SUMMARY, IMAGE_PROMPT_REPLY]

            async def chat(self, model, messages, options):
                return self.replies.pop(0)

        ws.providers[provider_name] = FakeProvider()
        ws.providers_config.append({"name": provider_name, "url": provider_url})
        try:
            async with TestClient(TestServer(ws.create_web_app())) as client:
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": MARA_PAGE,
                    "server_url": provider_url,
                    "model": "fake-model",
                })
                self.assertEqual(response.status, 200, await response.text())
                data = await response.json()

            self.assertEqual(data["role_name"], "Mara")
        finally:
            ws.providers.pop(provider_name, None)
            ws.providers_config[:] = [
                config for config in ws.providers_config
                if config.get("name") != provider_name
            ]

    async def test_api_returns_the_invented_surname_in_the_role_name(self):
        provider_name = "__spicychat_api_surname_test__"
        provider_url = "http://spicychat-api-surname-test.local"

        class FakeProvider:
            def __init__(self):
                self.replies = [
                    make_role_description("Mara Delacroix"),
                    SUMMARY,
                    IMAGE_PROMPT_REPLY,
                ]

            async def chat(self, model, messages, options):
                return self.replies.pop(0)

        ws.providers[provider_name] = FakeProvider()
        ws.providers_config.append({"name": provider_name, "url": provider_url})
        try:
            async with TestClient(TestServer(ws.create_web_app())) as client:
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": MARA_PAGE,
                    "server_url": provider_url,
                    "model": "fake-model",
                })
                self.assertEqual(response.status, 200, await response.text())
                data = await response.json()

            # The page prefills its Role Name box from this, so the invented
            # surname has to come back complete with where it came from.
            self.assertEqual(data["role_name"], "Mara Delacroix")
            self.assertEqual(data["completed_from"], "Mara")
            self.assertEqual(data["renamed_from"], "")
            self.assertIn("Name: Mara Delacroix", data["role_description"])
        finally:
            ws.providers.pop(provider_name, None)
            ws.providers_config[:] = [
                config for config in ws.providers_config
                if config.get("name") != provider_name
            ]

    async def test_api_renames_the_stale_body_name_to_the_role_name(self):
        provider_name = "__spicychat_api_rename_test__"
        provider_url = "http://spicychat-api-rename-test.local"

        class FakeProvider:
            def __init__(self):
                self.replies = [
                    make_role_description(
                        "Mora", extra="Mora is a sarcastic goth roommate."
                    ),
                    SUMMARY,
                    IMAGE_PROMPT_REPLY,
                ] * 2

            async def chat(self, model, messages, options):
                return self.replies.pop(0)

        ws.providers[provider_name] = FakeProvider()
        ws.providers_config.append({"name": provider_name, "url": provider_url})
        try:
            async with TestClient(TestServer(ws.create_web_app())) as client:
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": ALLIE_PAGE,
                    "role_name": "Allie",
                    "server_url": provider_url,
                    "model": "fake-model",
                })
                self.assertEqual(response.status, 200, await response.text())
                typed = await response.json()

                # An empty Role Name box falls back to the page header.
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": ALLIE_PAGE,
                    "server_url": provider_url,
                    "model": "fake-model",
                })
                self.assertEqual(response.status, 200, await response.text())
                header = await response.json()

            for data in (typed, header):
                self.assertEqual(data["role_name"], "Allie")
                self.assertEqual(data["renamed_from"], "Mora")
                self.assertIn("Allie is a sarcastic", data["role_description"])
                self.assertNotIn("Mora", data["role_description"])
        finally:
            ws.providers.pop(provider_name, None)
            ws.providers_config[:] = [
                config for config in ws.providers_config
                if config.get("name") != provider_name
            ]


    async def test_api_can_enhance_the_opening_scene(self):
        provider_name = "__spicychat_api_enhance_test__"
        provider_url = "http://spicychat-api-enhance-test.local"
        enhanced = (
            "Rain taps the cafe window as you step inside. Alex looks up and "
            "smiles. \"Hello, I am Alex,\" she says, waving you over."
        )

        class FakeProvider:
            def __init__(self):
                self.replies = [
                    enhanced, ROLE_DESCRIPTION, SUMMARY, IMAGE_PROMPT_REPLY,
                ]
                self.calls = []

            async def chat(self, model, messages, options):
                self.calls.append((model, messages, options))
                return self.replies.pop(0)

        provider = FakeProvider()
        ws.providers[provider_name] = provider
        ws.providers_config.append({"name": provider_name, "url": provider_url})
        try:
            async with TestClient(TestServer(ws.create_web_app())) as client:
                response = await client.post("/api/spicychat_convert", json={
                    "spicychat_text": EARLIER_SAMPLE,
                    "server_url": provider_url,
                    "model": "fake-model",
                    "enhance_opening_scene": True,
                })
                self.assertEqual(response.status, 200, await response.text())
                data = await response.json()

            self.assertEqual(data["opening_scene"], enhanced)
            # Raw scene rewrite first, then role description, summary, image.
            self.assertEqual(len(provider.calls), 4)
        finally:
            ws.providers.pop(provider_name, None)
            ws.providers_config[:] = [
                config for config in ws.providers_config
                if config.get("name") != provider_name
            ]


class OpeningSceneEnhanceTests(unittest.IsolatedAsyncioTestCase):
    """The opening scene is only rewritten when the caller opts in."""

    async def test_enhancement_is_off_by_default(self):
        llm = FakeLLM()
        result = await SpicyChatConverter(llm).convert(EARLIER_SAMPLE)

        # Raw Greeting + Scenario, exactly as the parser combined them.
        self.assertIn("Hello, I am Alex.", result.opening_scene)
        self.assertIn("You meet Alex at a quiet cafe.", result.opening_scene)
        self.assertEqual(len(llm.messages), 3)

    async def test_enhanced_scene_reaches_the_output_and_the_other_prompts(self):
        enhanced = (
            "Rain patters on the cafe windows as you step inside out of the cold. "
            "Alex looks up from the back booth and waves you over. \"Hello, I am "
            "Alex,\" she says, sliding a second cup across the table."
        )
        llm = FakeLLM(replies=[
            enhanced, ROLE_DESCRIPTION, SUMMARY, IMAGE_PROMPT_REPLY,
        ])

        result = await SpicyChatConverter(llm).convert(
            EARLIER_SAMPLE, enhance_opening_scene=True)

        self.assertEqual(result.opening_scene, enhanced)
        # One extra call: the scene rewrite runs before the three field prompts.
        self.assertEqual(len(llm.messages), 4)
        # The rewrite prompt carries the raw scene, and the later prompts are
        # written from the enhanced scene rather than the rough paste.
        enhance_call = "\n".join(m["content"] for m in llm.messages[0])
        self.assertIn("Hello, I am Alex.", enhance_call)
        self.assertIn("You meet Alex at a quiet cafe.", enhance_call)
        later_calls = "\n".join(
            m["content"] for call in llm.messages[1:] for m in call)
        self.assertIn("Rain patters on the cafe windows", later_calls)

    async def test_empty_enhancement_falls_back_to_the_raw_scene(self):
        llm = FakeLLM(replies=[
            "", ROLE_DESCRIPTION, SUMMARY, IMAGE_PROMPT_REPLY,
        ])

        result = await SpicyChatConverter(llm).convert(
            EARLIER_SAMPLE, enhance_opening_scene=True)

        self.assertIn("Hello, I am Alex.", result.opening_scene)
        self.assertIn("You meet Alex at a quiet cafe.", result.opening_scene)


if __name__ == "__main__":
    unittest.main()

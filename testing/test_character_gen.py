"""Focused tests for Character Generator detail generation.

Run: python testing/test_character_gen.py
"""

import asyncio
from contextlib import redirect_stdout
from io import StringIO
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.web_server as ws  # noqa: E402
from system.character_generator import (  # noqa: E402
    CHARACTER_DETAILS_SCHEMA,
    normalize_character_details,
    load_allowed_character_tag_categories,
    load_allowed_character_tags,
)
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402


class FakeProvider:
    def __init__(self):
        self.response = (
            '{"firstName":"Nia","lastName":"Okafor","species":"Nigerian",'
            '"age":29,"gender":["Female","Unknown"],"build":["Athletic"],'
            '"eyeColor":"Brown","hairColor":"Black",'
            '"hairStyle":"Short natural curls","heightUnit":"metric","heightCm":171,'
            '"temperament":["Sarcastic & teasing","Warm & empathetic",'
            '"Cold & analytical","Shy & reserved"],'
            '"relationshipPace":"Fast"}'
        )
        self.calls = []
        self.error = None

    async def chat(self, model, messages, options):
        self.calls.append((model, messages, options))
        if self.error:
            raise self.error
        return self.response


async def run():
    tag_categories = load_allowed_character_tag_categories()
    assert sum(len(tags) for tags in tag_categories.values()) == len(
        load_allowed_character_tags()
    ) + 4
    assert sum("Historical" in tags for tags in tag_categories.values()) == 2
    assert normalize_character_details(
        {"relationshipToUser": "Partner / Spouse"}
    )["relationshipToUser"] == "Partner / Spouse"
    assert normalize_character_details(
        {"relationshipToUser": "Nemesis"}
    )["relationshipToUser"] == ""

    provider = FakeProvider()
    server_config = {
        "name": "character-test",
        "url": "https://llm.example/v1",
        "model": "test-model",
        "show_on_provider_list": True,
    }

    with mock.patch.object(ws, "providers", {"character-test": provider}), \
         mock.patch.object(ws, "providers_config", [server_config]):
        async with TestClient(TestServer(ws.create_web_app())) as client:
            page = await client.get("/character_gen")
            page_body = await page.text()
            assert page.status == 200
            assert 'id="generateCharacterDetailsBtn"' in page_body
            assert 'id="generateCharacterBtn"' in page_body
            assert 'id="clearAllCharacterFields"' in page_body
            assert 'id="clearAllCharacterFieldsFromDescription"' in page_body
            assert page_body.count("addEventListener(\"click\", clearAllCharacterFields)") == 2
            assert page_body.index('id="identityHeading"') < page_body.index('id="clearAllCharacterFields"')
            assert page_body.index('id="clearAllCharacterFields"') < page_body.index('id="firstName"')
            assert 'id="llmConfigurationSection"' in page_body
            assert 'querySelectorAll("main input, main select, main textarea")' in page_body
            assert "if (llmConfiguration.contains(field)) return" in page_body
            assert "clearCharacterImage()" in page_body
            assert 'id="generateCharacterDocumentBtn"' not in page_body
            assert 'id="characterSummary" rows="2"' in page_body
            assert 'id="copyPerchancePromptButton"' in page_body
            assert 'id="regenImagePromptButton"' in page_body
            assert "Regen Image Prompt" in page_body
            assert "async function regenerateImagePrompt()" in page_body
            assert 'regenImagePromptButton.addEventListener("click", regenerateImagePrompt)' in page_body
            assert "Create a new, meaningfully different prompt" in page_body
            assert "navigator.clipboard.writeText(prompt)" in page_body
            assert "copyTextWithFallback(prompt)" in page_body
            assert 'id="imagePromptCopyStatus"' in page_body
            assert "Character Summary (50 words max)" in page_body
            assert 'id="statusOkay"' in page_body
            assert 'class="w-full max-w-2xl rounded-2xl border border-neutral-700 bg-[#1e1e1e] p-5 shadow-2xl"' in page_body
            assert 'statusOkayButton.addEventListener("click", hideStatus)' in page_body
            assert "summaryWordLimitExceeded = true" in page_body
            assert "do not cut off mid-sentence" in page_body
            assert "summary.split(/\\s+/).filter(Boolean).length" in page_body
            assert ".slice(0, 50).join(\" \")" not in page_body
            assert "function buildCharacterDescription(fields)" in page_body
            assert "Species / Nationality / Ethnicity" in page_body
            assert 'id="species" type="text" placeholder="Romulan, Japanese, Canadian, American, Spanish..."' in page_body
            assert 'id="species" type="text" value="Human"' not in page_body
            assert "Role, Relationship &amp; Living Situation" in page_body
            assert 'id="relationshipToUser"' in page_body
            for relationship in (
                "Roommate",
                "Classmate",
                "Friend",
                "Coworker",
                "Manager / Boss",
                "Close Friend",
                "Partner / Spouse",
                "Family",
                "Online / Gaming Friend",
                "Neighbor",
                "Met in Person / Out &amp; About",
                "Other",
            ):
                assert f"<option>{relationship}</option>" in page_body
            assert 'relationshipToUser: document.getElementById("relationshipToUser").value' in page_body
            assert '["Relationship to User", fields.relationshipToUser]' in page_body
            assert '["eyeColor", "relationshipToUser", "livingSituation"' in page_body
            assert 'id="characterDetailsSection"' in page_body
            assert 'id="fillDetailsFromDescriptionBtn"' in page_body
            assert 'id="fillDetailsStatus"' in page_body
            assert "Fill Character Details from Description" in page_body
            assert "const CHARACTER_DESCRIPTION_FIELD_MAP = {" in page_body
            assert (
                '"Relationship to User": { kind: "select", field: "relationshipToUser" }'
                in page_body
            )
            assert "function parseCharacterDescription(text, options)" in page_body
            assert "parseCharacterDescription(characterOutputInput.value)" in page_body
            assert "applyCharacterFields(parsed)" in page_body
            assert (
                'fillDetailsFromDescriptionBtn.addEventListener("click", fillDetailsFromDescription)'
                in page_body
            )
            assert "function resetCharacterDetailFields()" in page_body
            assert "resetCharacterDetailFields();" in page_body
            assert "framing the character from mid-thigh up" in page_body
            assert "quality terms such as 4K" in page_body
            assert page_body.count('log_context: "character_gen"') == 2
            assert "/api/character_gen_details" in page_body
            assert "Choose this many distinct labels per category" in page_body
            assert "Do not use personality traits, physical traits, city names, occupations" in page_body
            assert 'log_label: logLabel' in page_body
            assert '"summary"' in page_body
            assert '"image_prompt"' in page_body
            assert '"tags"' in page_body
            assert "Return only the summary as plain text, with no JSON" in page_body
            assert "Return only the image prompt as plain text, with no JSON" in page_body
            assert "Return only a JSON object with exactly the keys genre, setting, themes, and relationship" in page_body
            assert "parseGeneratedCharacterTags(tagResponse, tagCategories, tagQuotas)" in page_body
            assert "buildCharacterTags(characterFields, generatedTags)" in page_body
            assert "/api/character_gen_tags" in page_body
            assert "allowed tag list" in page_body
            assert page_body.count('data-enhance-field="') == 3
            assert all(
                f'data-enhance-field="{field}"' in page_body
                for field in ("secret", "currentGoal", "openingScene")
            )
            assert 'id="resetOpeningSceneBtn"' in page_body
            assert 'id="undoOpeningSceneBtn"' in page_body
            assert 'id="openingSceneCharacterReference" class="text-amber-300">{{char}}</code>' in page_body
            assert "320–450 words" not in page_body
            assert "function updateOpeningSceneCharacterReference()" in page_body
            assert "openingSceneCharacterReference.textContent = firstName || \"{{char}}\"" in page_body
            assert '["firstName", "age", "gender", "species"]' in page_body
            assert "function openingSceneCharacterContext()" in page_body
            assert "function characterPronouns(fields)" in page_body
            assert "function baseVerbForm(word)" in page_body
            assert "function fixSubjectVerbAgreement(rest)" in page_body
            assert "function convertCharacterPlaceholders(text, fields)" in page_body
            assert "function normalizeOpeningScenePlaceholders()" in page_body
            assert 'openingSceneInput.addEventListener("paste"' in page_body
            assert "convertCharacterPlaceholders(data.text.trim(), currentCharacterFields())" in page_body
            opening_prompt_start = page_body.index("const systemPrompt = isOpeningScene")
            opening_prompt_end = page_body.index(
                'const response = await fetch("/api/ai/enhance"',
                opening_prompt_start,
            )
            opening_prompt = page_body[opening_prompt_start:opening_prompt_end]
            assert "Write or embellish an immersive, roleplay-ready OPENING SCENE." in opening_prompt
            assert "strictly 320–450 words" not in opening_prompt
            assert "**PLACEHOLDERS (SpicyChat / JanitorAI imports):**" in opening_prompt
            assert "Replace every {{user}} with second person" in opening_prompt
            assert "Dialogue spoken by the character is first person" in opening_prompt
            assert "Never output the literal tokens {{user}} or {{char}}" in opening_prompt
            assert "Fix subject-verb agreement after the replacement" in opening_prompt
            assert "'{{user}} just nods' becomes 'you just nod'" in opening_prompt
            assert "Never control the user's dialogue or internal thoughts." in opening_prompt
            assert "Setting & Atmosphere (Paragraph 1)" in opening_prompt
            assert "The Hook (Final Paragraph)" in opening_prompt
            assert "Use 3 to 4 distinct paragraphs" in opening_prompt
            assert "Write in third-person present tense. Return ONLY the final scene text." in opening_prompt
            assert "wordCount < 320" not in page_body
            opening_request_start = opening_prompt.index("const requestPrompt = isOpeningScene")
            opening_request_end = opening_prompt.index(
                ": JSON.stringify({",
                opening_request_start,
            )
            opening_request = opening_prompt[opening_request_start:opening_request_end]
            assert "currentText: field.value" in opening_request
            assert "character: openingSceneCharacterContext()" in opening_request
            assert "characterFields: currentCharacterFields()" not in opening_request
            assert 'id="greeting"' not in page_body
            assert "Chat Mode Greeting / Opening Scene" not in page_body
            assert page_body.index("5. Opening Scene") < page_body.index("6. Image")
            assert 'title="AI enhancement will be connected later"' not in page_body
            for label in (
                "Generate last name with AI",
                "Generate nickname or alias with AI",
                "Generate species or race with AI",
                "Generate era with AI",
                "Generate hair color with AI",
            ):
                assert label not in page_body
            assert 'aria-label="Generate origin or hometown with AI"' not in page_body
            assert 'aria-label="Generate occupation with AI"' not in page_body
            assert 'title="AI fill placeholder"' not in page_body

            tags_response = await client.get("/api/character_gen_tags")
            tags_data = await tags_response.json()
            assert tags_response.status == 200
            assert "SFW" in tags_data["tags"]
            assert "Female Lead" in tags_data["tags"]
            assert len(tags_data["tags"]) == len(set(tag.casefold() for tag in tags_data["tags"]))
            assert set(tags_data["categories"]) == {
                "content_rating",
                "lead_character",
                "genre",
                "relationship",
                "setting",
                "themes",
            }
            assert tags_data["categories"]["content_rating"] == ["SFW", "NSFW", "Mature", "18+"]
            assert tags_data["categories"]["lead_character"] == [
                "Female Lead",
                "Male Lead",
                "Nonbinary Lead",
            ]
            assert len(tags_data["categories"]["genre"]) == 18
            assert len(tags_data["categories"]["relationship"]) == 24
            assert len(tags_data["categories"]["setting"]) == 40
            assert len(tags_data["categories"]["themes"]) == 54
            assert "Historical" in tags_data["categories"]["genre"]
            assert "Historical" in tags_data["categories"]["setting"]
            assert "Found Family" in tags_data["categories"]["relationship"]
            assert "Found Family" in tags_data["categories"]["themes"]
            assert tags_data["quotas"] == {
                "genre": 2,
                "setting": 3,
                "themes": 2,
                "relationship": 1,
            }

            response = await client.post("/api/character_gen_details", json={
                "server": server_config["url"],
                "model": "test-model",
                "description": "A kind city watch captain.",
                "fields": {"firstName": "ExistingName"},
            })
            data = await response.json()
            assert response.status == 200, data
            fields = data["fields"]
            assert set(fields) == set(CHARACTER_DETAILS_SCHEMA)
            assert fields["firstName"] == "Nia"
            assert fields["lastName"] == "Okafor"
            assert fields["species"] == "Nigerian"
            assert fields["age"] == 29
            assert fields["gender"] == ["Female"]
            assert fields["build"] == ["Athletic"]
            assert fields["eyeColor"] == "Brown"
            assert fields["hairColor"] == "Black"
            assert fields["hairStyle"] == "Short natural curls"
            assert fields["heightCm"] == 171
            assert fields["temperament"] == [
                "Sarcastic & teasing",
                "Warm & empathetic",
                "Cold & analytical",
            ]
            assert fields["relationshipPace"] == ""
            assert fields["relationshipToUser"] == ""

            _, messages, options = provider.calls[-1]
            assert messages[0]["role"] == "system"
            assert "Fiercely loyal" in messages[0]["content"]
            assert "do not use the generic value 'Human'" in messages[0]["content"]
            assert "Japanese, Canadian, American, or Spanish" in messages[0]["content"]
            assert "do not leave these fields blank" in messages[0]["content"]
            assert "lastName, species, eyeColor or otherEyeColor, hairColor, hairStyle, and build" in messages[0]["content"]
            assert '"startingIdea": "A kind city watch captain."' in messages[1]["content"]
            assert '"firstName": "ExistingName"' in messages[1]["content"]
            assert options["temperature"] == 0.3

            original_response = provider.response
            provider.response = f"```json\n{original_response}\n```"
            fenced_response = await client.post("/api/character_gen_details", json={
                "server": server_config["url"],
                "model": "test-model",
                "description": "A kind city watch captain.",
                "fields": {},
            })
            fenced_data = await fenced_response.json()
            assert fenced_response.status == 200, fenced_data
            assert fenced_data["fields"]["firstName"] == "Nia"
            provider.response = original_response

            invalid_server = await client.post("/api/character_gen_details", json={
                "server": "https://unknown.example",
                "model": "test-model",
            })
            invalid_data = await invalid_server.json()
            assert invalid_server.status == 400
            assert "not configured" in invalid_data["error"]
            assert len(provider.calls) == 2

            malformed_request = await client.post(
                "/api/character_gen_details",
                data="{",
                headers={"Content-Type": "application/json"},
            )
            malformed_data = await malformed_request.json()
            assert malformed_request.status == 400
            assert "valid JSON" in malformed_data["error"]

            provider.response = "not valid JSON"
            invalid_response = await client.post("/api/character_gen_details", json={
                "server": server_config["url"],
                "model": "test-model",
            })
            invalid_data = await invalid_response.json()
            assert invalid_response.status == 502
            assert "invalid JSON" in invalid_data["error"]

            provider.error = RuntimeError("test provider failure")
            log_output = StringIO()
            with redirect_stdout(log_output):
                failed_details = await client.post("/api/character_gen_details", json={
                    "server": server_config["url"],
                    "model": "test-model",
                })
            assert failed_details.status == 502
            assert "--------------" in log_output.getvalue()
            assert "test provider failure" in log_output.getvalue()

            log_output = StringIO()
            with redirect_stdout(log_output):
                failed_enhance = await client.post("/api/ai/enhance", json={
                    "provider": server_config["name"],
                    "model": "test-model",
                    "log_context": "character_gen",
                    "log_label": "tags",
                    "prompt": "test prompt",
                })
            assert failed_enhance.status == 502
            assert "--------------" in log_output.getvalue()
            assert "task=tags" in log_output.getvalue()
            assert "test provider failure" in log_output.getvalue()
            provider.error = None

    print("Character Generator tests passed.")


if __name__ == "__main__":
    asyncio.run(run())

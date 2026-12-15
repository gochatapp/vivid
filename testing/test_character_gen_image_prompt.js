"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const html = fs.readFileSync(
  path.join(__dirname, "..", "web", "character_gen.html"),
  "utf8"
);
const parserStart = html.indexOf("    function parseGeneratedImagePrompt");
const parserEnd = html.indexOf("    function parseGeneratedCharacterTags", parserStart);
assert(parserStart >= 0 && parserEnd > parserStart, "image prompt parser should exist");

const sourceFieldsStart = html.indexOf("    function imagePromptSourceFields");
const sourceFieldsEnd = html.indexOf("    function openingSceneCharacterContext", sourceFieldsStart);
assert(sourceFieldsStart >= 0 && sourceFieldsEnd > sourceFieldsStart, "image prompt source helper should exist");
const appearanceStart = html.indexOf("    function imagePromptAppearanceDetails");
assert(appearanceStart >= 0 && appearanceStart < sourceFieldsStart, "image prompt appearance helper should exist");

const context = {};
vm.runInNewContext(
  html.slice(parserStart, parserEnd)
    + html.slice(appearanceStart, sourceFieldsEnd)
    + "\nthis.parseGeneratedImagePrompt = parseGeneratedImagePrompt;"
    + "\nthis.ensureMidThighUpImagePrompt = ensureMidThighUpImagePrompt;"
    + "\nthis.imagePromptAppearanceDetails = imagePromptAppearanceDetails;"
    + "\nthis.imagePromptSourceFields = imagePromptSourceFields;",
  context
);

assert(
  /id="imagePromptSourceCharacter"[^>]*checked/.test(html),
  "character description should be the default image-prompt source"
);
assert(
  /id="imagePromptSourceOpeningScene"[^>]*value="opening_scene"/.test(html),
  "opening-scene source option should be available"
);
assert(
  /Based on Opening Scene \+ Char Desc/.test(html),
  "opening-scene source label should use the abbreviated character description"
);
assert(
  /id="imagePromptSourceCustomPrompt"[^>]*value="custom_perchance_prompt"/.test(html),
  "custom Perchance prompt source option should be available"
);
assert(
  /framing the character from mid-thigh up, regardless of scene or pose/.test(html),
  "standard image prompts should require mid-thigh-up framing"
);
assert(
  /Use the supplied openingScene as the scene source/.test(html)
  && /visually identifiable background details/.test(html),
  "opening-scene image prompts should include explicit background details"
);
assert(
  /Always frame the character from mid-thigh up, overriding any conflicting framing in the custom prompt/.test(html),
  "custom image prompts should require mid-thigh-up framing"
);
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(context.imagePromptSourceFields("Character details", "A first meeting.", "character_description"))),
  { characterDescription: "Character details" }
);
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(context.imagePromptSourceFields(
    "Character details",
    "A first meeting.",
    "opening_scene",
    { hairColor: "Auburn", eyeColor: "Blue", bodyType: ["Curvy"] }
  ))),
  {
    characterDescription: "Character details",
    appearanceDetails: { hairColor: "Auburn", eyeColor: "Blue", bodyType: ["Curvy"] },
    openingScene: "A first meeting."
  }
);
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(context.imagePromptSourceFields("Character details", "  ", "opening_scene", {}))),
  { characterDescription: "Character details", appearanceDetails: {} }
);
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(context.imagePromptSourceFields(
    "Character details",
    "A first meeting.",
    "custom_perchance_prompt",
    { hairColor: "Auburn", eyeColor: "Blue", bodyType: ["Curvy"] },
    "A woman in a garden."
  ))),
  {
    customPerchancePrompt: "A woman in a garden.",
    appearanceDetails: { hairColor: "Auburn", eyeColor: "Blue", bodyType: ["Curvy"] }
  }
);
assert.deepStrictEqual(
  JSON.parse(JSON.stringify(context.imagePromptAppearanceDetails({
    hairColor: " Auburn ",
    hairStyle: " Long and wavy ",
    eyeColor: "Blue",
    otherEyeColor: "",
    build: ["Curvy"]
  }))),
  {
    hairColor: "Auburn",
    hairStyle: "Long and wavy",
    eyeColor: "Blue",
    bodyType: ["Curvy"]
  }
);

const plainPrompt = "A yoga instructor with long wavy hair, smiling warmly.";
assert.strictEqual(context.parseGeneratedImagePrompt(plainPrompt), plainPrompt);
assert.strictEqual(
  context.ensureMidThighUpImagePrompt(plainPrompt),
  "Mid-thigh-up framing: " + plainPrompt
);
assert.strictEqual(
  context.ensureMidThighUpImagePrompt("A yoga instructor, viewed from mid-thigh up."),
  "A yoga instructor, viewed from mid-thigh up."
);
assert.strictEqual(
  context.ensureMidThighUpImagePrompt("A yoga instructor in a mid-thigh-up portrait."),
  "A yoga instructor in a mid-thigh-up portrait."
);
assert.strictEqual(
  context.parseGeneratedImagePrompt(JSON.stringify({ imagePrompt: plainPrompt })),
  plainPrompt
);

const malformedJson = "```json\n{\"imagePrompt\": \"A woman at 5'6\". \"She smiles warmly.\"}\n```";
assert.strictEqual(
  context.parseGeneratedImagePrompt(malformedJson),
  "A woman at 5'6\". \"She smiles warmly."
);

console.log("Character Generator image-prompt parsing tests passed.");

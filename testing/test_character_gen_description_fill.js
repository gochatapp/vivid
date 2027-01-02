"use strict";

// Regression test: the Character Description ("Label: value" lines written by
// buildCharacterDescription) can be read back into the Section 3 form fields by
// parseCharacterDescription, so an edited or loaded description can refill the
// form without an LLM. The parser must invert the builder for every value the
// form can produce, and ignore anything it does not recognise instead of
// inventing values.
//
// Run: node testing/test_character_gen_description_fill.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const html = fs.readFileSync(
  path.join(__dirname, "..", "web", "character_gen.html"),
  "utf8"
);
const parserStart = html.indexOf("    function formatCharacterDescriptionValue");
const parserEnd = html.indexOf("    function parseCharacterResponseObject", parserStart);
assert(parserStart >= 0 && parserEnd > parserStart, "description parser helpers should exist");

const context = {};
vm.runInNewContext(
  html.slice(parserStart, parserEnd)
    + "\nthis.buildCharacterDescription = buildCharacterDescription;"
    + "\nthis.parseCharacterDescription = parseCharacterDescription;"
    + "\nthis.CHARACTER_DESCRIPTION_FIELD_MAP = CHARACTER_DESCRIPTION_FIELD_MAP;",
  context
);

const buildDescription = context.buildCharacterDescription;
const rawParseDescription = context.parseCharacterDescription;
// Objects built inside the vm realm keep that realm's prototypes, so copy the
// parse result into plain JSON before deep-comparing it.
function parseDescription(text, parseOptions) {
  return JSON.parse(JSON.stringify(rawParseDescription(text, parseOptions)));
}

// Mirrors the checkbox groups and select options offered by Section 3 of the
// form. The page helper characterDescriptionFieldOptions() reads the same lists
// from the DOM, which this Node harness does not have.
const options = {
  choices: {
    gender: ["Female", "Male", "Non-binary", "Trans", "Agender"],
    build: ["Petite", "Athletic", "Tall / Slender", "Muscular", "Curvy", "Stocky"],
    temperament: [
      "Sarcastic & teasing", "Cold & analytical", "Warm & empathetic",
      "Shy & reserved", "Loud & boisterous", "Unpredictable & chaotic",
      "Stoic & guarded", "Arrogant & conceited", "Gentle & soft-spoken"
    ],
    stress: [
      "Quiet and distant", "Hostile sarcasm or aggression", "Deflects with humor",
      "Panics or becomes anxious", "Overly formal and clinical"
    ],
    flaw: ["Stubborn", "Paranoid", "Easily flattered", "Blunt honesty", "Possessive", "Forgetful"]
  },
  selects: {
    eyeColor: ["Blue", "Green", "Hazel", "Grey", "Brown"],
    relationshipToUser: [
      "Roommate", "Classmate", "Friend", "Coworker", "Manager / Boss", "Close Friend",
      "Partner / Spouse", "Family", "Online / Gaming Friend", "Neighbor",
      "Met in Person / Out & About", "Other"
    ],
    livingSituation: ["Roommate", "Lives alone", "Landlord / tenant", "Family", "Other"],
    pacing: ["Short & blunt", "Flowery & detailed", "Technical", "Other"],
    vocabulary: ["Formal / eloquent", "Casual", "Archaic", "Slang-heavy"],
    initialExterior: ["Guarded", "Hostile", "Shy", "Professional", "Teasing"],
    unlockedInterior: ["Affectionate", "Clingy", "Fiercely loyal", "Uninhibited"],
    relationshipPace: ["Slow burn", "Instant attraction", "Enemies to lovers", "Strictly rivalry"],
    adultAgeMode: ["All ages", "18+ only", "21+ only"],
    contentRating: ["Suggestive", "Explicit adult", "Graphic adult"],
    sexualOpenness: ["Reserved", "Open to suggestion", "Eager", "Very forward"],
    consentStandard: ["Consent required", "Mutual and enthusiastic"],
    sceneIntensity: ["Romantic", "Suggestive", "Explicit", "Graphic"],
    relationshipIntent: ["Casual", "Friends with benefits", "Romantic and sexual", "Purely sexual"],
    powerDynamic: ["Equal", "Dominant", "Submissive", "Switch"]
  }
};

// Every label buildCharacterDescription() can write has a reverse entry.
const map = JSON.parse(JSON.stringify(context.CHARACTER_DESCRIPTION_FIELD_MAP));
assert.strictEqual(Object.keys(map).length, 37);
assert.deepStrictEqual(map["Relationship to User"],
  { kind: "select", field: "relationshipToUser" });
assert.deepStrictEqual(map["Height"], { kind: "height" });

// Full form -> description -> form round trip.
const fullFields = {
  firstName: "Alice",
  lastName: "Vance",
  nickname: "Ali",
  gender: ["Female", "Non-binary"],
  otherGender: ["Genderfluid"],
  species: "Scottish",
  age: "29",
  era: "Modern",
  build: ["Petite", "Athletic"],
  heightDescription: "Short",
  heightUnit: "imperial",
  heightFeet: "5",
  heightInches: "7",
  heightCm: "",
  eyeColor: "Brown",
  otherEyeColor: "",
  hairColor: "Auburn",
  hairStyle: "Long, braided",
  hometown: "Scottish Highlands",
  occupation: "Highland scout",
  relationshipToUser: "Partner / Spouse",
  livingSituation: "Lives alone",
  livingSituationDetails: "A croft in the hills",
  householdDynamic: "Territorial over space, constant banter",
  pacing: "Short & blunt",
  vocabulary: "Casual",
  forbiddenSpeech: "Never apologizes",
  secret: "Hiding an unpaid debt: to a local clan",
  currentGoal: "Laying low",
  temperament: ["Sarcastic & teasing", "Warm & empathetic"],
  stress: ["Deflects with humor", "Quiet and distant"],
  flaw: ["Stubborn", "Possessive"],
  initialExterior: "Guarded",
  unlockedInterior: "Fiercely loyal",
  relationshipPace: "Slow burn",
  adultAgeMode: "18+ only",
  contentRating: "Suggestive",
  sexualOpenness: "Open to suggestion",
  consentStandard: "Consent required",
  sceneIntensity: "Romantic",
  relationshipIntent: "Romantic and sexual",
  powerDynamic: "Equal",
  sexualPreferences: "teasing, affectionate",
  hardLimits: "No permanent harm"
};
const fullDescription = buildDescription(fullFields);
assert(fullDescription.includes("Gender / Sex: Female, Non-binary, Genderfluid"));
assert(fullDescription.includes("Height: Short; 5 ft; 7 in"));
assert(fullDescription.includes("Relationship to User: Partner / Spouse"));
assert(fullDescription.includes("Secret / Hidden Motive: Hiding an unpaid debt: to a local clan"));

assert.deepStrictEqual(parseDescription(fullDescription, options), {
  firstName: "Alice",
  lastName: "Vance",
  nickname: "Ali",
  gender: ["Female", "Non-binary"],
  otherGender: "Genderfluid",
  species: "Scottish",
  age: "29",
  era: "Modern",
  build: ["Petite", "Athletic"],
  heightDescription: "Short",
  heightUnit: "imperial",
  heightFeet: "5",
  heightInches: "7",
  eyeColor: "Brown",
  hairColor: "Auburn",
  hairStyle: "Long, braided",
  hometown: "Scottish Highlands",
  occupation: "Highland scout",
  relationshipToUser: "Partner / Spouse",
  livingSituation: "Lives alone",
  livingSituationDetails: "A croft in the hills",
  householdDynamic: "Territorial over space, constant banter",
  pacing: "Short & blunt",
  vocabulary: "Casual",
  forbiddenSpeech: "Never apologizes",
  secret: "Hiding an unpaid debt: to a local clan",
  currentGoal: "Laying low",
  temperament: ["Sarcastic & teasing", "Warm & empathetic"],
  stress: ["Deflects with humor", "Quiet and distant"],
  flaw: ["Stubborn", "Possessive"],
  initialExterior: "Guarded",
  unlockedInterior: "Fiercely loyal",
  relationshipPace: "Slow burn",
  adultAgeMode: "18+ only",
  contentRating: "Suggestive",
  sexualOpenness: "Open to suggestion",
  consentStandard: "Consent required",
  sceneIntensity: "Romantic",
  relationshipIntent: "Romantic and sexual",
  powerDynamic: "Equal",
  sexualPreferences: "teasing, affectionate",
  hardLimits: "No permanent harm"
});

// Metric height round trips without leaving imperial numbers behind.
const metricParsed = parseDescription(buildDescription(Object.assign({}, fullFields, {
  heightUnit: "metric",
  heightFeet: "",
  heightInches: "",
  heightCm: "171",
  heightDescription: "Average"
})), options);
assert.strictEqual(metricParsed.heightUnit, "metric");
assert.strictEqual(metricParsed.heightCm, "171");
assert.strictEqual(metricParsed.heightDescription, "Average");
assert(!("heightFeet" in metricParsed), "metric height must not report feet");
assert(!("heightInches" in metricParsed), "metric height must not report inches");

// Height parts: imperial feet only, exact inches (including 0), and a
// description with no numbers at all.
assert.deepStrictEqual(parseDescription("Height: 6 ft; 0 in", options),
  { heightUnit: "imperial", heightFeet: "6", heightInches: "0" });
assert.deepStrictEqual(parseDescription("Height: Tall", options), { heightDescription: "Tall" });
assert.deepStrictEqual(parseDescription("Height: 180cm", options),
  { heightCm: "180", heightUnit: "metric" });
assert.deepStrictEqual(parseDescription("Height: 5 ft; Not sure", options),
  { heightFeet: "5", heightUnit: "imperial", heightDescription: "Not sure" });

// Gender: offered choices map to the checkboxes, anything else becomes the
// free-form "other" value. "Male" must never be matched inside "Female".
assert.deepStrictEqual(parseDescription("Gender / Sex: Female", options),
  { gender: ["Female"] });
assert.deepStrictEqual(parseDescription("Gender / Sex: Female, Male", options),
  { gender: ["Female", "Male"] });
assert.deepStrictEqual(parseDescription("Gender / Sex: female, agender", options),
  { gender: ["Female", "Agender"] });
assert.deepStrictEqual(parseDescription("Gender / Sex: Genderfluid", options),
  { otherGender: "Genderfluid" });
assert.deepStrictEqual(parseDescription("Gender / Sex: Female, Demigirl", options),
  { gender: ["Female"], otherGender: "Demigirl" });

// Eye color: an offered option fills the select, anything else the free-form field.
assert.deepStrictEqual(parseDescription("Eye Color: hazel", options), { eyeColor: "Hazel" });
assert.deepStrictEqual(parseDescription("Eye Color: Red", options), { otherEyeColor: "Red" });
assert.deepStrictEqual(parseDescription("Eye Color: piercing grey", options),
  { otherEyeColor: "piercing grey" });

// Selects only accept values the form offers; other checkbox groups keep the
// choices they recognise and drop the rest.
assert.deepStrictEqual(parseDescription("Relationship to User: Nemesis", options), {});
assert.deepStrictEqual(parseDescription("Relationship to User: partner / spouse", options),
  { relationshipToUser: "Partner / Spouse" });
assert.deepStrictEqual(parseDescription("Build / Body Type: Petite, Lanky", options),
  { build: ["Petite"] });
assert.deepStrictEqual(
  parseDescription("Primary Temperament / Vibe: Cold & analytical, Warm & empathetic", options),
  { temperament: ["Cold & analytical", "Warm & empathetic"] }
);

// Age must be a plain number.
assert.deepStrictEqual(parseDescription("Age: 24", options), { age: "24" });
assert.deepStrictEqual(parseDescription("Age: Twenty-four", options), {});
assert.deepStrictEqual(parseDescription("Age: 24 years", options), {});

// Names split on the first token; labels and blank lines are handled loosely.
assert.deepStrictEqual(parseDescription("Name: Mary Jane Watson", options),
  { firstName: "Mary", lastName: "Jane Watson" });
assert.deepStrictEqual(parseDescription("Name: Cher", options), { firstName: "Cher" });
assert.deepStrictEqual(parseDescription("occupation: Barista\r\nERA: Modern\r\n", options),
  { occupation: "Barista", era: "Modern" });
assert.deepStrictEqual(parseDescription("Hair Style: Short\nHair Style: Long", options),
  { hairStyle: "Long" });

// Unknown labels, blank values and prose without labels produce nothing.
assert.deepStrictEqual(parseDescription("Hair Length: Long", options), {});
assert.deepStrictEqual(parseDescription("Occupation:\nNickname:   \n", options), {});
assert.deepStrictEqual(parseDescription(": value", options), {});
assert.deepStrictEqual(parseDescription(
  "She grew up in the Highlands and distrusts strangers.\nTall, guarded, sardonic.",
  options
), {});
assert.deepStrictEqual(parseDescription("", options), {});
assert.deepStrictEqual(parseDescription(undefined, options), {});

// --- Preferences / Kinks auto-expands as the creator types ------------------
// The field is one of the auto-growing textareas (the page grows every
// <textarea> on input), so a long list of kinks stays readable while typing.
assert(
  /<textarea id="sexualPreferences" rows="1"[^>]*><\/textarea>/.test(html),
  "Preferences / Kinks should be an auto-growing single-row textarea"
);
assert(
  !/<input id="sexualPreferences"/.test(html),
  "Preferences / Kinks should no longer be a fixed single-line input"
);
assert(
  html.includes('document.querySelectorAll("textarea")'),
  "the page should grow every textarea on input"
);

// A value typed over several lines still writes one "Label: value" line, so the
// description reads back into the same field instead of dropping the rest.
const multiLinePreferences = Object.assign({}, fullFields, {
  sexualPreferences: "teasing,\naffectionate,\nplayful dominance"
});
const multiLineDescription = buildDescription(multiLinePreferences);
assert(
  multiLineDescription.includes(
    "Preferences / Kinks: teasing, affectionate, playful dominance"
  ),
  multiLineDescription
);
assert.strictEqual(
  parseDescription(multiLineDescription, options).sexualPreferences,
  "teasing, affectionate, playful dominance"
);

console.log("Character Generator description fill tests passed.");

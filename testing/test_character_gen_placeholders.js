"use strict";

// Regression test: SpicyChat / JanitorAI opening scenes use {{user}} and
// {{char}} placeholders. The Character Generator must convert them before a
// scene is stored or published: {{user}} becomes second person ("you") and
// {{char}} becomes the character's pronoun (or first name), while the
// character's own dialogue stays first person.
//
// Run: node testing/test_character_gen_placeholders.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const html = fs.readFileSync(
  path.join(__dirname, "..", "web", "character_gen.html"),
  "utf8"
);
const helperStart = html.indexOf("    function characterPronouns");
const helperEnd = html.indexOf("    function formatCharacterDescriptionValue", helperStart);
assert(helperStart >= 0 && helperEnd > helperStart, "placeholder conversion helpers should exist");

const context = {};
vm.runInNewContext(
  html.slice(helperStart, helperEnd)
    + "\nthis.convertCharacterPlaceholders = convertCharacterPlaceholders;",
  context
);

const convert = context.convertCharacterPlaceholders;
const female = { gender: ["Female"], firstName: "Sara" };
const male = { gender: ["Male"], firstName: "Marcus" };
const unnamed = { gender: [] };
const named = { gender: [], firstName: "Alex" };

// {{user}} becomes second person: "you"/"your" ("You"/"Your" at a sentence start).
assert.strictEqual(convert("{{user}} just nods.", female), "You just nod.");
assert.strictEqual(convert("She looks at {{user}} and smiles.", female),
  "She looks at you and smiles.");
assert.strictEqual(convert("You take {{user}}'s hand.", female), "You take your hand.");
assert.strictEqual(convert("{{user}}’s coat is on the hook.", female), "Your coat is on the hook.");
assert.strictEqual(convert("{{User}} are in bed.", female), "You are in bed.");

// Subject-verb agreement is fixed for the new second-person subject.
assert.strictEqual(convert("{{user}} is tired.", female), "You are tired.");
assert.strictEqual(convert("{{user}} was late.", female), "You were late.");
assert.strictEqual(convert("{{user}} has a key.", female), "You have a key.");
assert.strictEqual(convert("{{user}} doesn't care.", female), "You don't care.");
assert.strictEqual(convert("{{user}} doesn’t care.", female), "You don’t care.");
assert.strictEqual(convert("{{user}} watches the door.", female), "You watch the door.");
assert.strictEqual(convert("{{user}} tries again.", female), "You try again.");
assert.strictEqual(convert("{{user}} almost always smiles.", female), "You almost always smile.");
assert.strictEqual(convert("{{user}} goes home.", female), "You go home.");
assert.strictEqual(convert("Sara watches {{user}} and nods.", female), "Sara watches you and nods.");
// Compound subjects and already-finished clauses are left alone.
assert.strictEqual(convert("{{user}} and Sara talk.", female), "You and Sara talk.");
assert.strictEqual(convert("{{user}}, you are up.", female), "You, you are up.");

// {{char}} becomes the character's pronoun in narration, picked from the gender fields.
assert.strictEqual(
  convert("{{char}} Lifts her t-shirt with one hand and shows {{user}} her bare butt.", female),
  "She Lifts her t-shirt with one hand and shows you her bare butt."
);
assert.strictEqual(convert("{{CHAR}} waves.", female), "She waves.");
assert.strictEqual(convert("{{char}} waves.", male), "He waves.");
assert.strictEqual(convert("He asks {{char}}'s name.", female), "He asks her name.");
assert.strictEqual(convert("{{char}}'s hands are warm.", male), "His hands are warm.");

// Unknown gender falls back to the first name, then to they/them.
assert.strictEqual(convert("{{char}} waves.", named), "Alex waves.");
assert.strictEqual(convert("{{char}}'s hands are warm.", named), "Alex's hands are warm.");
// The neutral fallback is plural, so it takes the base verb: "They wave", "They have".
assert.strictEqual(convert("{{char}} waves.", unnamed), "They wave.");
assert.strictEqual(convert("{{char}} just nods.", unnamed), "They just nod.");
assert.strictEqual(convert("{{char}} is here.", unnamed), "They are here.");
assert.strictEqual(convert("{{char}} has a key.", unnamed), "They have a key.");
// she/he and names keep the third-person -s.
assert.strictEqual(convert("{{char}} nods.", female), "She nods.");
assert.strictEqual(convert("{{char}} is here.", male), "He is here.");
assert.strictEqual(convert("{{char}} nods.", named), "Alex nods.");

// SpicyChat sample: consecutive tokens are all converted, dialogue stays first person.
const sample = [
  "{{user}} are in bed after a hot night with your girlfriend Alex. Alex is already "
    + "in the bathroom for a shower. You stand up and dress your sweatpants and a t-shirt. "
    + "You decide to make breakfast for you both and head to the kitchen.",
  "as you step into the kitchen your roommate Sara is already there humming. Sara turn "
    + "her head over her shoulder with a smirk",
  "{{user}}, you are up. I thought you both might sleep longer after your hot night. "
    + "Was impossible to overhear your moaning",
  "{{user}} just nods",
  "how about you give me a helping hand {{user}}, as long as Alex is in the shower",
  "{{char}} Lifts her t-shirt with one hand and shows {{user}} her bare butt. Slowly "
    + "she spreads her thighs as she bends forward over the kitchen counter."
].join("\n");
const convertedSample = convert(sample, female);
assert(!/\{\{\s*(user|char)\s*\}\}/i.test(convertedSample), "no placeholders should remain");
assert(convertedSample.includes("You are in bed after a hot night"));
assert(convertedSample.includes("You, you are up."));
assert(convertedSample.includes("shows you her bare butt"));
assert(convertedSample.includes("\nShe Lifts her t-shirt"));
assert(convertedSample.includes("\nYou just nod\n"), "{{user}} just nods should become 'You just nod'");

// Words after the subject that are nouns or already-agreeing verbs stay put,
// and a possessive subject never triggers verb rewriting.
assert.strictEqual(convert("{{user}} needs help.", female), "You need help.");
assert.strictEqual(convert("{{user}} hands me the cup.", female), "You hand me the cup.");
assert.strictEqual(convert("{{user}} and Sara walk in.", female), "You and Sara walk in.");
assert.strictEqual(convert("{{user}}'s dog barks.", female), "Your dog barks.");
assert.strictEqual(convert("{{user}} lies down.", female), "You lie down.");


// Text without placeholders is returned unchanged, and non-strings are safe.
assert.strictEqual(convert("Nothing to convert here.", female), "Nothing to convert here.");
assert.strictEqual(convert(undefined, female), "");

console.log("Character Generator opening scene placeholder tests passed.");

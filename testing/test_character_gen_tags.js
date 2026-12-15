"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const html = fs.readFileSync(
  path.join(__dirname, "..", "web", "character_gen.html"),
  "utf8"
);
const parserStart = html.indexOf("    function parseCharacterResponseObject");
const parserEnd = html.indexOf("    async function requestCharacterContent", parserStart);
assert(parserStart >= 0 && parserEnd > parserStart, "character response parsers should exist");

const context = {};
vm.runInNewContext(
  html.slice(parserStart, parserEnd)
    + "\nthis.parseGeneratedCharacterTags = parseGeneratedCharacterTags;"
    + "\nthis.buildCharacterTags = buildCharacterTags;"
    + "\nthis.contentRatingTag = contentRatingTag;"
    + "\nthis.leadCharacterTag = leadCharacterTag;",
  context
);

const categories = {
  content_rating: ["SFW", "NSFW", "Mature", "18+"],
  lead_character: ["Female Lead", "Male Lead", "Nonbinary Lead"],
  genre: ["Fantasy", "Sci-Fi", "Romance", "Horror"],
  setting: ["Modern Day", "Medieval", "Cyberpunk", "Space Opera"],
  themes: ["Slow Burn", "Redemption", "Angst", "Betrayal", "Found Family"],
  relationship: ["Slow Burn Romance", "Enemies to Lovers", "Friendship", "Found Family"]
};
const quotas = { genre: 2, setting: 3, themes: 2, relationship: 1 };

// Tag 1: the content rating follows the Section 3 fields.
assert.strictEqual(context.contentRatingTag({ contentRating: "Suggestive" }), "SFW");
assert.strictEqual(context.contentRatingTag({ contentRating: "Explicit adult" }), "NSFW");
assert.strictEqual(context.contentRatingTag({ contentRating: "Graphic adult" }), "18+");
assert.strictEqual(
  context.contentRatingTag({ contentRating: "", adultAgeMode: "All ages" }),
  "SFW"
);
assert.strictEqual(
  context.contentRatingTag({ contentRating: "", adultAgeMode: "18+ only" }),
  "Mature"
);
assert.strictEqual(
  context.contentRatingTag({ contentRating: "", sceneIntensity: "Graphic" }),
  "18+"
);

// Tag 2: the lead character follows the selected gender.
assert.strictEqual(context.leadCharacterTag({ gender: ["Female"] }), "Female Lead");
assert.strictEqual(context.leadCharacterTag({ gender: ["Male"] }), "Male Lead");
assert.strictEqual(context.leadCharacterTag({ gender: ["Non-binary"] }), "Nonbinary Lead");
assert.strictEqual(context.leadCharacterTag({ gender: ["Trans", "Female"] }), "Female Lead");
assert.strictEqual(
  context.leadCharacterTag({ gender: [], otherGender: "a young woman" }),
  "Female Lead"
);
assert.strictEqual(context.leadCharacterTag({ gender: [] }), "Nonbinary Lead");

// The eight remaining tags are capped per category in genre, setting, themes, relationship order.
assert.deepStrictEqual(
  Array.from(context.parseGeneratedCharacterTags(JSON.stringify({
    genre: ["Fantasy", "Horror", "Sci-Fi"],
    setting: ["Cyberpunk", "modern day", "Space Opera"],
    themes: ["Angst", "slow burn"],
    relationship: ["Friendship"]
  }), categories, quotas)),
  ["Fantasy", "Horror", "Cyberpunk", "Modern Day", "Space Opera", "Angst", "Slow Burn", "Friendship"]
);

// A short category is topped up from spare picks, setting first.
assert.deepStrictEqual(
  Array.from(context.parseGeneratedCharacterTags(JSON.stringify({
    genre: ["Fantasy"],
    setting: ["Medieval", "Cyberpunk", "Space Opera", "Modern Day"],
    themes: ["Angst", "Betrayal"],
    relationship: []
  }), categories, quotas)),
  ["Fantasy", "Medieval", "Cyberpunk", "Space Opera", "Modern Day", "Angst", "Betrayal"]
);

// A label listed in two categories is counted once, keeping the earlier category's quota.
assert.deepStrictEqual(
  Array.from(context.parseGeneratedCharacterTags(JSON.stringify({
    genre: [],
    setting: [],
    themes: ["Found Family", "Slow Burn"],
    relationship: ["Found Family", "Friendship"]
  }), categories, quotas)),
  ["Found Family", "Slow Burn", "Friendship"]
);

assert.deepStrictEqual(
  Array.from(context.parseGeneratedCharacterTags(JSON.stringify({
    genre: ["Fantasy", "Tokyo", 42, "  "],
    setting: null,
    themes: "Slow Burn",
    relationship: ["Enemies to Lovers"]
  }), categories, quotas)),
  ["Fantasy", "Enemies to Lovers"]
);

// Tags 1-2 are always first and are never repeated by the generated tags.
assert.deepStrictEqual(
  Array.from(context.buildCharacterTags(
    { contentRating: "Explicit adult", gender: ["Female"] },
    ["Fantasy", "NSFW", "Cyberpunk", "Vampire"]
  )),
  ["NSFW", "Female Lead", "Fantasy", "Cyberpunk", "Vampire"]
);

assert.throws(
  () => context.parseGeneratedCharacterTags("not json", categories, quotas),
  /invalid tag JSON/
);
assert.throws(
  () => context.parseGeneratedCharacterTags(JSON.stringify(["SFW"]), categories, quotas),
  /invalid response/
);

console.log("Character Generator tag quota tests passed.");

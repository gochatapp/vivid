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
const parserEnd = html.indexOf("    function parseGeneratedImagePrompt", parserStart);
assert(parserStart >= 0 && parserEnd > parserStart, "summary parser functions should exist");

const context = {};
vm.runInNewContext(
  html.slice(parserStart, parserEnd)
    + "\nthis.parseGeneratedCharacterSummary = parseGeneratedCharacterSummary;",
  context
);

const fiftyWords = Array.from({ length: 50 }, (_, index) => "word" + index).join(" ");
assert.strictEqual(
  context.parseGeneratedCharacterSummary(fiftyWords),
  fiftyWords
);

const fiftyOneWords = fiftyWords + " extra";
assert.throws(
  () => context.parseGeneratedCharacterSummary(fiftyOneWords),
  (error) => error.summaryWordLimitExceeded && error.wordCount === 51
);

assert.strictEqual(
  context.parseGeneratedCharacterSummary(JSON.stringify({ summary: "A JSON summary." })),
  "A JSON summary."
);

console.log("Character Generator summary word-limit tests passed.");

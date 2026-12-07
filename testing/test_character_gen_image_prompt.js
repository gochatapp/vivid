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

const context = {};
vm.runInNewContext(
  html.slice(parserStart, parserEnd)
    + "\nthis.parseGeneratedImagePrompt = parseGeneratedImagePrompt;",
  context
);

const plainPrompt = "A yoga instructor with long wavy hair, smiling warmly.";
assert.strictEqual(context.parseGeneratedImagePrompt(plainPrompt), plainPrompt);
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

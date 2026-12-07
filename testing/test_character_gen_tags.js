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
    + "\nthis.parseGeneratedCharacterTags = parseGeneratedCharacterTags;",
  context
);

const allowedTags = ["SFW", "Female Lead", "Slow Burn Romance"];
assert.deepStrictEqual(
  Array.from(context.parseGeneratedCharacterTags(JSON.stringify({
    tags: ["SFW", "Modern", "female lead", "Tokyo", "Slow Burn Romance", "SFW"]
  }), allowedTags)),
  ["SFW", "Female Lead", "Slow Burn Romance"]
);
assert.deepStrictEqual(
  Array.from(context.parseGeneratedCharacterTags(JSON.stringify({
    tags: ["Modern", "Tokyo"]
  }), allowedTags)),
  []
);
assert.throws(
  () => context.parseGeneratedCharacterTags(JSON.stringify({ tags: "SFW" }), allowedTags),
  /tags array/
);

console.log("Character Generator allowed-tag filtering tests passed.");

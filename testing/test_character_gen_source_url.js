"use strict";

// Section 2's optional "Online URL" field: the page must collect it, validate it
// as an optional http(s) link, and forward it as source_url to the creator-pack
// API so it lands in the Character_<Slug>.md YAML frontmatter.
//
// Run: node testing/test_character_gen_source_url.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const html = fs.readFileSync(
  path.join(__dirname, "..", "web", "character_gen.html"),
  "utf8"
);

// --- the field lives in Section 2, right below the Generate button ----------
const sectionTwoStart = html.indexOf("2. Character Description");
const sectionThreeStart = html.indexOf("3. Character Details");
const generateButtonIndex = html.indexOf('id="generateCharacterDetailsBtn"');
const fieldIndex = html.indexOf('id="characterSourceUrl"');

assert(sectionTwoStart >= 0, "Section 2 should exist");
assert(sectionThreeStart > sectionTwoStart, "Section 3 should follow Section 2");
assert(
  fieldIndex > sectionTwoStart && fieldIndex < sectionThreeStart,
  "the online URL field belongs in Section 2"
);
assert(
  generateButtonIndex >= 0 && fieldIndex > generateButtonIndex,
  "the online URL field belongs below the Generate Character Details button"
);
assert.strictEqual(
  (html.match(/id="characterSourceUrl"/g) || []).length,
  1,
  "the online URL input should be defined once"
);
assert(
  html.includes(
    "If you are copying a bot/role from SpicyChat or JanitorAI, paste the URL here so we can avoid duplicates."
  ),
  "the field should explain why the URL is wanted"
);
assert(
  html.includes('const characterSourceUrlInput = document.getElementById("characterSourceUrl");'),
  "the page should hold a reference to the field"
);

// --- the value is posted as source_url and stays out of the LLM prompts -----
assert(
  html.includes("source_url: characterSourceUrlInput.value.trim(),"),
  "the publish payload should send source_url"
);
const fieldsStart = html.indexOf("    function currentCharacterFields()");
const fieldsEnd = html.indexOf("    function characterContentFields()", fieldsStart);
assert(fieldsStart >= 0 && fieldsEnd > fieldsStart, "currentCharacterFields should exist");
assert(
  !/source/i.test(html.slice(fieldsStart, fieldsEnd)),
  "the online URL must not be sent to the LLM with the other character fields"
);

// --- optional, but must be a full link when something is pasted -------------
const validatorStart = html.indexOf("    function isValidSourceUrl");
const validatorEnd = html.indexOf("    function validateAdultCharacterAge", validatorStart);
assert(validatorStart >= 0 && validatorEnd > validatorStart, "isValidSourceUrl should exist");

const context = {};
vm.runInNewContext(
  html.slice(validatorStart, validatorEnd) + "\nthis.isValidSourceUrl = isValidSourceUrl;",
  context
);

assert.strictEqual(context.isValidSourceUrl(""), true, "blank is allowed");
assert.strictEqual(context.isValidSourceUrl("   "), true, "whitespace is allowed");
assert.strictEqual(
  context.isValidSourceUrl("https://janitorai.com/characters/nyx"),
  true,
  "janitorai links pass"
);
assert.strictEqual(
  context.isValidSourceUrl("  http://spicychat.ai/chat/abc  "),
  true,
  "spicychat links pass and are trimmed"
);
assert.strictEqual(
  context.isValidSourceUrl("janitorai.com/characters/nyx"),
  false,
  "a URL without a scheme is rejected"
);
assert.strictEqual(context.isValidSourceUrl("https://"), false, "an empty host is rejected");

// --- the field must inherit the page's dark input theme ---------------------
// A type="url" input is not covered by the browser/Tailwind defaults the other
// fields rely on, so it renders as a white box unless the shared input rule
// lists it explicitly.
const styleStart = html.indexOf("<style>");
const styleEnd = html.indexOf("</style>", styleStart);
assert(styleStart >= 0 && styleEnd > styleStart, "the page should inline its styles");
const styles = html.slice(styleStart, styleEnd);

assert(
  /select,[^{]*input\[type="url"\][^{]*\{[^}]*background-color:\s*#0f0f0f/i.test(styles),
  'input[type="url"] should share the dark input background instead of the browser default'
);
assert(
  /input\[type="url"\]:focus/.test(styles),
  'the shared input theme should also cover the URL field\'s focus state'
);

// --- a link one of the creator's own records already carries ---------------
// The gate refuses it the same way the master index does and then offers to
// edit the record that holds it, so the same bot is not published twice.
const noticeIndex = html.indexOf('id="characterSourceUrlNotice"');
assert(
  noticeIndex > fieldIndex,
  "the refusal notice sits below the Online URL field"
);
assert(
  html.includes(
    'const characterSourceUrlNotice = document.getElementById("characterSourceUrlNotice");'
  ),
  "the page should hold a reference to the refusal notice"
);
assert(
  html.indexOf('id="sourceUrlOwnerOverlay"') >= 0,
  "the page should have an edit-that-character dialog"
);
assert(
  html.includes('id="sourceUrlOwnerEdit"') && html.includes('id="sourceUrlOwnerCancel"'),
  "the dialog should offer Edit and Cancel"
);
assert(
  html.includes('sourceUrlOwnerEditButton.textContent = "Edit " + filename;'),
  "the edit button should name the record that already holds the URL"
);
assert(
  html.includes('editFilename: String(data.edit_filename || "")'),
  "the gate should read which record to edit"
);
assert(
  html.includes('return { allowed: true, message: "", alreadyIn: [], editFilename: "" };'),
  "a blank field allows and carries no edit target"
);
assert(
  html.includes("if (result.allowed) sourceUrlGateCache.set(key, result);"),
  "only an allowed answer is cached"
);
assert.strictEqual(
  (html.match(/await handleBlockedSourceUrl\(gate\);/g) || []).length,
  3,
  "the field, Generate and Publish should share one refusal handler"
);
assert(
  html.includes("if (!filename || url === lastOfferedSourceUrl) return;"),
  "Cancel should not be asked again for the same link"
);
assert(
  html.includes('await selectEditOption("online:" + filename);')
  && html.includes("await loadOnlineRecord(filename);"),
  "Edit should load the owning record as the edit target"
);

console.log("Character Generator online URL tests passed.");

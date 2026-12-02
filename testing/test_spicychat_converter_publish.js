// Regression test: the SpicyChat Converter's publish buttons must light up as
// soon as Process fills the fields — Role Name included — and the amber hint
// must name whatever is still missing instead of leaving a dead grey button.
//
// The page keeps its helpers inline, so this test extracts roleNameSlug(),
// setRoleNameNote(), applyConversionName(), publishData(),
// refreshPublishGateHint(), refreshPublishButton() and refreshLocalButton()
// from web/spicychat_converter.html and drives them against a tiny element
// stub, then checks the Process/Reset wiring by inspection.
//
// Run:  node testing/test_spicychat_converter_publish.js

const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(ROOT, "web", "spicychat_converter.html"), "utf8");

let PASS = 0;
let FAIL = 0;

function check(name, condition, detail) {
  if (condition) {
    PASS++;
    console.log(`  [PASS] ${name}`);
  } else {
    FAIL++;
    console.log(`  [FAIL] ${name}  ${detail || ""}`);
  }
}

// Pull a top-level `function name(...) { ... }` out of the page source.
function extractFunction(name) {
  const start = html.indexOf("function " + name + "(");
  if (start < 0) throw new Error("missing function " + name);
  const brace = html.indexOf("{", start);
  let depth = 0;
  for (let i = brace; i < html.length; i++) {
    if (html[i] === "{") depth++;
    else if (html[i] === "}") {
      depth--;
      if (depth === 0) return html.slice(start, i + 1);
    }
  }
  throw new Error("unbalanced function " + name);
}

// --- Element stub: only the fields the gate helpers touch -----------------
const roleNameInput = { value: "", dataset: {} };
const roleDescriptionOut = { value: "" };
const roleSummaryOut = { value: "" };
const imagePromptOut = { value: "" };
const openingSceneOut = { value: "" };
const thumbHostCatbox = { checked: false };
const processBtn = { disabled: true };
const publishProcessBtn = { disabled: true };
const publishResetBtn = { disabled: false };
const publishLocalBtn = { disabled: true, title: "" };
const publishOnlineBtn = { disabled: true, title: "" };
const publishGateHint = { textContent: "", style: { display: "" } };
const roleNameNote = { textContent: "", style: { display: "none" } };

let publishHasToken = false;
let publishBusy = false;
let publishLocalBusy = false;
let publishedPayload = "";
let savedLocalPayload = "";
let roleImageBlob = null;
let roleImageRevision = 0;

eval(
  [
    "roleNameSlug",
    "selectedThumbnailHost",
    "setRoleNameNote",
    "applyConversionName",
    "publishData",
    "currentPublishSignature",
    "refreshPublishGateHint",
    "refreshPublishButton",
    "refreshLocalButton",
  ]
    .map(extractFunction)
    .join("\n") +
    "\n;globalThis.__refreshPublishButton = refreshPublishButton;" +
    "globalThis.__refreshLocalButton = refreshLocalButton;" +
    "globalThis.__applyConversionName = applyConversionName;" +
    "globalThis.__publishData = publishData;"
);

// Aliased: a top-level `const refreshPublishButton` would collide with the
// eval'd function declaration of the same name.
const refreshPub = globalThis.__refreshPublishButton;
const refreshLoc = globalThis.__refreshLocalButton;
const applyName = globalThis.__applyConversionName;
const makePublishData = globalThis.__publishData;

function refreshBoth() {
  refreshPub();
  refreshLoc();
}

// Process succeeded: fields filled, spinner off, name prefilled by the API.
function simulateProcessedPage() {
  roleNameInput.value = "Mara";
  roleDescriptionOut.value = "Mara is a gothic roommate.";
  imagePromptOut.value = "gothic roommate, long black hair";
  openingSceneOut.value = "Mara leans against the doorway.";
  processBtn.disabled = false;
  publishHasToken = true;
  publishedPayload = "";
  savedLocalPayload = "";
}

console.log("\ngate priority");
refreshBoth();
check("no token: both buttons disabled",
  publishLocalBtn.disabled && publishOnlineBtn.disabled);
check("no token: hint points at Setup",
  /GitHub token/.test(publishGateHint.textContent), publishGateHint.textContent);
check("no token: hint visible", publishGateHint.style.display === "");

publishHasToken = true;
processBtn.disabled = false;
refreshBoth();
check("no name: both buttons disabled",
  publishLocalBtn.disabled && publishOnlineBtn.disabled);
check("no name: hint names Role Name",
  /Role Name/.test(publishGateHint.textContent), publishGateHint.textContent);
check("no name: online tooltip explains",
  /role name/i.test(publishOnlineBtn.title), publishOnlineBtn.title);

roleNameInput.value = "Mara";
refreshBoth();
check("name but no text: both buttons disabled",
  publishLocalBtn.disabled && publishOnlineBtn.disabled);
check("name but no text: hint asks for Process",
  /Process/.test(publishGateHint.textContent), publishGateHint.textContent);

console.log("\nafter Process (no thumbnail yet)");
simulateProcessedPage();
refreshBoth();
check("Publish Local enables with just a name + description",
  publishLocalBtn.disabled === false, publishLocalBtn.disabled);
check("Publish Online still needs a thumbnail", publishOnlineBtn.disabled);
check("hint explains the thumbnail requirement",
  /thumbnail/.test(publishGateHint.textContent), publishGateHint.textContent);
check("hint says local works without one",
  /Publish Local works without one/.test(publishGateHint.textContent),
  publishGateHint.textContent);
check("online button explains the thumbnail gate itself",
  /thumbnail/i.test(publishOnlineBtn.title), publishOnlineBtn.title);

console.log("\nafter pasting a 450x450 thumbnail");
roleImageBlob = { size: 1000 };
roleImageRevision = 1;
refreshBoth();
check("Publish Online enables", publishOnlineBtn.disabled === false);
check("Publish Local stays enabled", publishLocalBtn.disabled === false);
check("hint clears", publishGateHint.textContent === "", publishGateHint.textContent);
check("cleared hint is hidden", publishGateHint.style.display === "none");

console.log("\nafter saving locally");
savedLocalPayload = JSON.stringify({
  name: "Mara",
  text: roleDescriptionOut.value.trim(),
  opening_scene: openingSceneOut.value.trim(),
  summary: roleSummaryOut.value.trim(),
  thumbnail_revision: roleImageRevision,
});
refreshBoth();
check("Publish Local disables for an unchanged save", publishLocalBtn.disabled);
check("unchanged save is explained",
  /already saved locally/.test(publishLocalBtn.title), publishLocalBtn.title);
check("Publish Online is unaffected", publishOnlineBtn.disabled === false);

roleImageRevision = 2;
refreshBoth();
check("new thumbnail re-enables Publish Local", publishLocalBtn.disabled === false);

// The outputs are hand-editable, so a summary-only edit still has to reach
// the saved .txt (its summary_50w) instead of leaving the button dead.
console.log("\nediting an output field");
savedLocalPayload = JSON.stringify({
  name: "Mara",
  text: roleDescriptionOut.value.trim(),
  opening_scene: openingSceneOut.value.trim(),
  summary: roleSummaryOut.value.trim(),
  thumbnail_revision: roleImageRevision,
});
refreshBoth();
check("matching save payload disables Publish Local", publishLocalBtn.disabled);
roleSummaryOut.value = "Mara keeps her soft streak well hidden.";
refreshBoth();
check("editing the Role Summary re-enables Publish Local",
  publishLocalBtn.disabled === false, publishLocalBtn.title);
roleSummaryOut.value = "";
refreshBoth();

console.log("\nbusy state");
publishLocalBusy = true;
refreshBoth();
check("saving disables both buttons",
  publishLocalBtn.disabled && publishOnlineBtn.disabled);
check("saving is shown on the local button", /Saving/.test(publishLocalBtn.title),
  publishLocalBtn.title);
publishLocalBusy = false;

console.log("\ngist description");
// The separate gist-summary box is gone: its one-way "touched" guard kept
// stale text (a personality tail showed up where a 50-word summary belonged),
// so the gist description now comes straight from the Role Summary output.
const gistSummary = "Mara is a gothic roommate who hides a soft streak behind sharp jokes.";
roleSummaryOut.value = gistSummary;
let gist = makePublishData();
check("gist description is the generated Role Summary",
  !!gist && gist.payload.description === gistSummary, gist && gist.payload.description);

roleSummaryOut.value = "";
gist = makePublishData();
check("empty summary falls back to a placeholder description",
  !!gist && gist.payload.description === "Character.XI role: " + gist.filename,
  gist && gist.payload.description);
roleSummaryOut.value = gistSummary;

console.log("\nrole name note (Allie header, Mora body)");
roleNameInput.value = "";
delete roleNameInput.dataset.touched;
applyName({ role_name: "Allie", renamed_from: "Mora" });
check("auto-fill uses the canonical name", roleNameInput.value === "Allie", roleNameInput.value);
check("note names the stale name", /"Mora"/.test(roleNameNote.textContent), roleNameNote.textContent);
check("note names the name now in use", /"Allie"/.test(roleNameNote.textContent), roleNameNote.textContent);
check("note says how to switch back", /Process again/.test(roleNameNote.textContent), roleNameNote.textContent);
check("note is visible", roleNameNote.style.display === "");

applyName({ role_name: "Mora", renamed_from: "" });
check("no rename keeps the resolved name", roleNameInput.value === "Mora", roleNameInput.value);
check("no rename clears the note",
  roleNameNote.textContent === "" && roleNameNote.style.display === "none",
  roleNameNote.textContent);

roleNameInput.dataset.touched = "1";
roleNameInput.value = "MyCustomName";
applyName({ role_name: "Allie", renamed_from: "Mora" });
check("a hand-typed name beats the API name", roleNameInput.value === "MyCustomName",
  roleNameInput.value);
check("note still reports the rename", /"Mora"/.test(roleNameNote.textContent),
  roleNameNote.textContent);
delete roleNameInput.dataset.touched;

console.log("\nrole name note (first name only, invented surname)");
roleNameInput.value = "";
delete roleNameInput.dataset.touched;
applyName({ role_name: "Mara Delacroix", renamed_from: "", completed_from: "Mara" });
check("auto-fill uses the completed name",
  roleNameInput.value === "Mara Delacroix", roleNameInput.value);
check("note names the first name the paste gave",
  /"Mara"/.test(roleNameNote.textContent), roleNameNote.textContent);
check("note names the completed role name",
  /"Mara Delacroix"/.test(roleNameNote.textContent), roleNameNote.textContent);
check("note says how to keep your own full name",
  /full name/.test(roleNameNote.textContent) && /Process again/.test(roleNameNote.textContent),
  roleNameNote.textContent);
check("surname note is visible", roleNameNote.style.display === "");

applyName({ role_name: "Mara", renamed_from: "", completed_from: "" });
check("no completion clears the surname note",
  roleNameNote.textContent === "" && roleNameNote.style.display === "none",
  roleNameNote.textContent);

console.log("\nweb/spicychat_converter.html inline script");
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
check("inline script found", scripts.length > 0, scripts.length);
scripts.forEach((code, i) => {
  let ok = true;
  let err = "";
  try {
    new Function(code);
  } catch (e) {
    ok = false;
    err = e.message;
  }
  check("script block " + i + " parses", ok, err);
});

console.log("\nweb/spicychat_converter.html wiring");
check("single #roleNameInput",
  (html.match(/id="roleNameInput"/g) || []).length === 1);
check("Process applies the conversion name through the helper",
  html.includes("applyConversionName(data);"));
check("Process sends the Role Name box to the API",
  html.includes("role_name: roleNameInput.value.trim()"));
check("rename note element exists once",
  (html.match(/id="roleNameNote"/g) || []).length === 1);
check("rename note starts hidden",
  /id="roleNameNote"[^>]*style="display:none"/.test(html));
check("Hand-typed names are never overwritten by the API",
  html.includes("roleNameInput.dataset.touched !== '1'"));
check("a hand-typed name wins",
  html.includes("roleNameInput.dataset.touched = '1'"));
check("Reset clears the touched marker",
  html.includes("delete roleNameInput.dataset.touched;"));
check("gate hint element exists once",
  (html.match(/id="publishGateHint"/g) || []).length === 1);
check("both refresh paths update the hint",
  (html.match(/refreshPublishGateHint\(\);/g) || []).length === 2,
  (html.match(/refreshPublishGateHint\(\);/g) || []).length);
check("publish local no longer gates on raw whitespace",
  !html.includes("!roleNameInput.value.trim() ? 'Enter a role name first.'"));
check("gist summary box is gone", !html.includes("gistSummaryInput"));
check("gist description comes from the Role Summary",
  html.includes("description: roleSummaryOut.value.trim()"));
check("Publish Local sends the Role Summary as summary_50w",
  html.includes("summary_50w: roleSummaryOut.value.trim()"));
check("Publish Local tracks summary edits in its save signature",
  (html.match(/summary: roleSummaryOut\.value\.trim\(\)/g) || []).length === 2,
  (html.match(/summary: roleSummaryOut\.value\.trim\(\)/g) || []).length);
check("the publish card explains where the description comes from",
  html.includes("The gist description is the Role Summary (50 words) generated below."));
check("no duplicate publish button",
  !html.includes('id="publishBtn"'));
check("no JSON export button",
  !html.includes('id="exportJsonBtn"') && !html.includes("Export All as JSON"));
check("the online button runs the publish flow itself",
  html.includes("publishOnlineBtn.onclick = async () => {"));

console.log(`\n=== ${PASS} passed, ${FAIL} failed ===`);
process.exit(FAIL === 0 ? 0 : 1);

// Regression test: Role Maker's Process run must fill the "50-word Summary"
// box (#roleSummary) with the capped streamed summary, Reset must clear it
// again, and the online gist description must prefer it over the longer
// generated summary.
//
// The page keeps its helpers inline, so this test extracts capWords() and
// resetRoleSummary() from web/role_maker.html and drives them against a small
// document stub, then checks the Process/Reset/publish wiring by inspection.
//
// Run:  node testing/test_role_maker_summary.js

const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(ROOT, "web", "role_maker.html"), "utf8");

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

// resetRoleSummary() writes into the page's #roleSummary textarea, so stub the
// only bits of document it touches.
const stub = { value: "stale summary", dataset: { touched: "1" } };
globalThis.document = { getElementById: (id) => (id === "roleSummary" ? stub : null) };

eval(extractFunction("capWords") + "\n" + extractFunction("resetRoleSummary") +
  "\n;globalThis.__capWords = capWords;" +
  "globalThis.__resetRoleSummary = resetRoleSummary;");
// Aliased: a top-level `const capWords` would collide with the eval'd
// function declaration of the same name.
const cap = globalThis.__capWords;
const resetSummary = globalThis.__resetRoleSummary;

// --- capWords() -----------------------------------------------------------
console.log("\ncapWords()");
const sixty = Array.from({ length: 60 }, (_, i) => "w" + (i + 1)).join(" ");
const capped = cap(sixty);
check("caps at 50 words", capped.split(" ").length === 50, capped.split(" ").length);
check("keeps the first words", capped.startsWith("w1 w2") && capped.endsWith("w50"));
check("collapses newlines and space runs",
  cap(" one \n two\t\tthree  ") === "one two three");
check("empty text stays empty", cap("") === "" && cap(null) === "");
check("custom limit honoured", cap("a b c d", 2) === "a b");

// --- resetRoleSummary() ---------------------------------------------------
console.log("\nresetRoleSummary()");
resetSummary();
check("clears the box", stub.value === "");
check("clears the touched marker", !("touched" in stub.dataset));

// --- Inline script syntax -------------------------------------------------
console.log("\nweb/role_maker.html inline script");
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

// --- Page wiring ----------------------------------------------------------
console.log("\nweb/role_maker.html wiring");
check("single #roleSummary textarea", (html.match(/id="roleSummary"/g) || []).length === 1);
check("Process auto-fills #roleSummary",
  html.includes('const roleSummaryEl = document.getElementById("roleSummary");') &&
  html.includes('roleSummaryEl.value = capWords(ev.summary || "");'));
check("a hand-typed summary wins",
  html.includes('roleSummaryEl.dataset.touched !== "1"') &&
  html.includes("roleSummaryInput.dataset.touched ="));
check("Reset clears #roleSummary", html.includes("resetRoleSummary();"));
check("gist description prefers the 50-word summary",
  /const description = \(\(summary50El && summary50El\.value\) \|\|/.test(html));
check("Publish Local still sends summary_50w", html.includes("summary_50w: summary"));

console.log(`\n=== ${PASS} passed, ${FAIL} failed ===`);
process.exit(FAIL === 0 ? 0 : 1);

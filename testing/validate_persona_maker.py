"""Static layout checks for web/persona_maker.html.

Verifies the restructured Persona Maker page:
  * no duplicated element ids (each control exists exactly once),
  * balanced <details>/<summary> tags (only the LLM card is a <details>),
  * no leaked attribute text such as ="text-xs"> inside the icon markup,
  * setup card (persona/template) is collapsible via its header button and starts
    collapsed, with aria-expanded kept in sync,
  * four-card layout: card 3 is the rough idea (user edit), the status banner sits
    between card 3 and card 4, and card 4 opens with the save toolbar and then
    shows the outputs in the order image prompt -> name -> summary -> description,
  * the generated fields are label boxes and only the Perchance prompt has a
    "Copy Prompt" button, while the persona description is an editable,
    auto-growing textarea whose .value is what gets saved,
  * the Select Persona picker lists only personas saved on this computer, so
    published copies that carry a gist id stay out of it,
  * AI Enhance fills an empty Persona Name with a cleaned model suggestion and
    re-enables the save buttons,
  * AI Enhance fills card 4 only and never overwrites the starting idea,
  * AI Enhance clears the card 4 outputs before each run, and the image prompt is
    cleaned of model chatter ("Here's a detailed ...:", "**Prompt:**"),
  * the three save buttons stay disabled until a Persona Name is entered and a
    portrait image is pasted,
  * the image prompt always asks for an attractive, flattering look and leaves
    the art style to Perchance (no look picker, no hard-coded style),
  * image is always resized to 450x450 and is added by Ctrl+V paste only
    (no paste/upload/clear buttons),
  * AI Enhance uses three sequential /api/ai/enhance calls (no === markers),
  * the save buttons save with local/gist/both modality and clear the form,
  * the removed edit-history UI and template "Use" button stay removed.

Run:  python testing/validate_persona_maker.py
"""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import json
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "web" / "persona_maker.html"

VOID = {"br", "img", "input", "meta", "link", "hr", "source",
        "area", "base", "col", "embed", "param", "track", "wbr"}

REQUIRED_IDS = (
    "serverSelect", "modelSelect", "modelFilter", "modelFilterCount",
    "serverHint", "llmRow",
    "setupToggle", "setupContent", "personaSelect", "tplSelect", "tplPreviewBtn",
    "saveLocalBtn", "saveGistBtn", "saveBothBtn",
    "personaImageDesc", "imgPreview", "imgMeta", "imgStatus",
    "personaName", "personaSummary", "personaDesc", "personaDescOut",
    "enhanceBtn", "undoBtn", "clearBtn",
)

REMOVED_MARKERS = (
    "tplUseBtn",
    "historyList",
    "Edit History",
    "imgW",
    "imgH",
    "imgSizeWrap",
    "PERSONA_DETAILS_",
    "3. Persona Details",
    "Saved as:",
    "Keep it under 50 words",
    "Use <b>Drawn Anime</b>, Shape",
    "imageLook",
    "Image look",
    "imgTools",
    "pasteImgBtn",
    "uploadImgBtn",
    "uploadImgInput",
    "clearImgBtn",
    "Perchance Prompt Output",
)


class Checker(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        if tag not in VOID:
            self.stack.append((tag, self.getpos()))

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()
            return
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                self.errors.append(
                    f"misnested </{tag}> at {self.getpos()} "
                    f"(open <{self.stack[i][0]}> {self.stack[i][1]})"
                )
                self.stack = self.stack[:i]
                return
        self.errors.append(f"unmatched </{tag}> at {self.getpos()}")


def check_js_syntax(html: str, failures: list) -> None:
    """Run `node --check` on the inline script block (skipped without node)."""
    match = re.search(r"<script>\s*(.*?)</script>", html, re.S)
    if not match:
        failures.append("inline <script> block not found")
        return
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True)
    except Exception:
        print("node not available - skipping JS syntax check")
        return
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
        handle.write(match.group(1))
        temp_path = Path(handle.name)
    try:
        result = subprocess.run(["node", "--check", str(temp_path)],
                                capture_output=True, text=True)
        print(f"node --check rc={result.returncode}")
        if result.returncode != 0:
            failures.append("JS syntax error: " + (result.stderr or result.stdout).strip())
    finally:
        temp_path.unlink(missing_ok=True)


CLEANER_CASES = (
    (
        "Here's a detailed Perchance AI text-to-image prompt based on your persona description:\n\n"
        "**Prompt:**\n\na young woman, red hair, green eyes, warm smile, drawn anime style",
        "a young woman, red hair, green eyes, warm smile, drawn anime style",
    ),
    (
        '**Prompt:**\n"an anime girl with long blue hair, blue eyes, hips-up portrait, drawn anime style"',
        "an anime girl with long blue hair, blue eyes, hips-up portrait, drawn anime style",
    ),
    (
        "Prompt: a tall man, short black hair, dark coat, drawn anime style, soft lighting",
        "a tall man, short black hair, dark coat, drawn anime style, soft lighting",
    ),
    (
        "Here is the image prompt you asked for:\n\na boy, silver hair, hoodie, drawn anime style, clean background",
        "a boy, silver hair, hoodie, drawn anime style, clean background",
    ),
    (
        "```\nPrompt: a girl with braided hair, freckles, drawn anime style, warm rim light\n```",
        "a girl with braided hair, freckles, drawn anime style, warm rim light",
    ),
    (
        "a young woman, red hair, drawn anime style",
        "a young woman, red hair, drawn anime style",
    ),
    (
        "Here's a detailed Perchance AI text-to-image prompt based on your persona description: "
        "a young woman, red hair, drawn anime style",
        "a young woman, red hair, drawn anime style",
    ),
    (
        "Sure!\nHere is the prompt:\na boy, silver hair, drawn anime style, soft light",
        "a boy, silver hair, drawn anime style, soft light",
    ),
)


def run_js_cases(function_name: str, function_source: str, cases, failures: list, label: str) -> None:
    """Execute one extracted JS function in node over ``(input, expected)`` cases."""
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True)
    except Exception:
        print(f"node not available - skipping {function_name} cases")
        return
    payload = json.dumps([[value, want] for value, want in cases])
    script = (
        function_source + "\n"
        "const CASES = " + payload + ";\n"
        "let fails = 0;\n"
        "for (const [value, want] of CASES) {\n"
        f"  const got = {function_name}(value);\n"
        "  if (got !== want) {\n"
        "    fails++;\n"
        "    console.log('MISMATCH', JSON.stringify(value), '=>', JSON.stringify(got),\n"
        "                'want', JSON.stringify(want));\n"
        "  }\n"
        "}\n"
        f"console.log('{label}' + (CASES.length - fails) + '/' + CASES.length);\n"
        "process.exit(fails ? 1 : 0);\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
        handle.write(script)
        temp_path = Path(handle.name)
    try:
        result = subprocess.run(["node", str(temp_path)], capture_output=True, text=True)
        print((result.stdout or "").strip())
        if result.returncode != 0:
            failures.append(f"{function_name}() failed its cases: "
                            + (result.stdout or result.stderr).strip())
    finally:
        temp_path.unlink(missing_ok=True)


def check_image_prompt_cleaner(html: str, failures: list) -> None:
    """Run cleanImagePrompt() in node over the chatter-wrapped replies seen in use."""
    match = re.search(r"function cleanImagePrompt\(raw\) \{.*?\n    \}", html, re.S)
    if not match:
        failures.append("cleanImagePrompt() helper is missing")
        return
    run_js_cases("cleanImagePrompt", match.group(0), CLEANER_CASES, failures,
                 "cleanImagePrompt cases ")


PERSONA_NAME_CASES = (
    ("Aiko", "Aiko"),
    ("Mira Vale", "Mira Vale"),
    ("Mira Vale\n\nShe runs a cafe.", "Mira Vale"),          # first + last kept
    ('"Mira Vale"', "Mira Vale"),
    ("Name: Mira Vale.", "Mira Vale"),
    ("**Mira Vale**\n\nThe cheerful cafe owner.", "Mira Vale"),
    ("Mira Vale, the cheerful cafe owner", "Mira Vale"),
    ("Mira Vale \u2014 the cheerful cafe owner", "Mira Vale"),
    ("Dr. Mira Vale", "Mira Vale"),                          # honorific dropped
    ("Ms. Mira Vale", "Mira Vale"),
    ("Miss Fortune", "Miss Fortune"),                        # 2 words: not an honorific
    ("Jos\u00e9 \u00c1lvarez", "Jos\u00e9 \u00c1lvarez"),    # accented name survives
    ("", ""),
    ("!!!", ""),
)


def check_persona_name_cleaner(html: str, failures: list) -> None:
    """AI Enhance must fill the empty Persona Name box with a first + last name."""
    match = re.search(r"function cleanPersonaName\(raw\) \{.*?\n    \}", html, re.S)
    if not match:
        failures.append("cleanPersonaName() helper is missing")
        return
    if "Suggesting a persona name" not in html:
        failures.append("AI Enhance does not show a name-suggestion step")
    if "nameEl.value = cleanPersonaName(" not in html or "if (!nameEl.value.trim())" not in html:
        failures.append("AI Enhance does not fill an empty Persona Name")
    if "a first name followed" not in html or "by a last name" not in html:
        failures.append("name prompt does not ask for first + last name")
    if "syncSaveButtons();\n        }" not in html:
        failures.append("AI Enhance does not re-enable the save buttons after naming")
    run_js_cases("cleanPersonaName", match.group(0), PERSONA_NAME_CASES, failures,
                 "cleanPersonaName cases ")


LOCAL_PERSONA_CASES = (
    ("Aiko", True),
    ("Aiko!0123456789abcdef", False),   # published copy: base!<gist_id>
    ("Aiko!0123456789abcdef0", False),
    ("Aiko!one", True),                 # not a gist id -> plain local name
    ("", False),
)


def check_local_persona_filter(html: str, failures: list) -> None:
    """The Select Persona picker must hide published "base!<gist_id>" copies."""
    if "function isLocalPersona(name)" not in html:
        failures.append("isLocalPersona() helper is missing")
        return
    if ".filter(isLocalPersona)" not in html:
        failures.append("loadPersonas() does not filter out published (gist) personas")
    if "Only personas saved on this computer are listed" not in html:
        failures.append("Select Persona does not explain that only local personas are listed")
    match = re.search(r"function isLocalPersona\(name\) \{.*?\n    \}", html, re.S)
    if not match:
        failures.append("isLocalPersona() could not be extracted")
        return
    run_js_cases("isLocalPersona", match.group(0), LOCAL_PERSONA_CASES, failures,
                 "isLocalPersona cases ")


SETUP_TOGGLE_HARNESS = """
// Minimal stand-in for the parts of the DOM the setup card touches.
function makeEl(id) {
  const classes = new Set();
  const attrs = {};
  return {
    id,
    onclick: null,
    classList: {
      toggle(name, force) {
        const want = force === undefined ? !classes.has(name) : !!force;
        if (want) classes.add(name); else classes.delete(name);
        return want;
      },
      add(name) { classes.add(name); },
      remove(name) { classes.delete(name); },
      contains(name) { return classes.has(name); },
    },
    setAttribute(name, value) { attrs[name] = String(value); },
    attribute(name) { return attrs[name]; },
  };
}
const els = { setupToggle: makeEl("setupToggle"), setupContent: makeEl("setupContent") };
const document = { getElementById: id => els[id] || null };
"""

SETUP_TOGGLE_ASSERTS = """
const fails = [];
const check = (ok, message) => { if (!ok) fails.push(message); };
check(setupContent.classList.contains("hidden"), "setup card should start hidden");
check(setupToggle.classList.contains("collapsed"), "header should start collapsed");
check(setupToggle.attribute("aria-expanded") === "false", "aria-expanded should start false");
setupToggle.onclick();
check(!setupContent.classList.contains("hidden"), "first click should expand the card");
check(!setupToggle.classList.contains("collapsed"), "chevron should point down when open");
check(setupToggle.attribute("aria-expanded") === "true", "aria-expanded should be true when open");
setupToggle.onclick();
check(setupContent.classList.contains("hidden"), "second click should collapse it again");
check(setupToggle.classList.contains("collapsed"), "chevron should point right when closed");
check(setupToggle.attribute("aria-expanded") === "false", "aria-expanded should return to false");
if (fails.length) {
  for (const message of fails) console.log("FAIL", message);
  process.exit(1);
}
console.log("setup toggle open/close ok");
"""


def check_setup_toggle(html: str, failures: list) -> None:
    """The setup header must expand and collapse the card on every click."""
    if 'getElementById("setupToggle")' not in html:
        failures.append("setupToggle is not wired")
        return
    match = re.search(
        r'const setupToggle = document\.getElementById\("setupToggle"\);.*?\n    \}',
        html, re.S)
    if not match:
        failures.append("setup toggle handler could not be extracted")
        return
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True)
    except Exception:
        print("node not available - skipping setup toggle check")
        return
    script = SETUP_TOGGLE_HARNESS + "\n" + match.group(0) + "\n" + SETUP_TOGGLE_ASSERTS
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
        handle.write(script)
        temp_path = Path(handle.name)
    try:
        result = subprocess.run(["node", str(temp_path)], capture_output=True, text=True)
        print((result.stdout or "").strip())
        if result.returncode != 0:
            failures.append("setup toggle does not open/close: "
                            + (result.stdout or result.stderr).strip())
    finally:
        temp_path.unlink(missing_ok=True)


EDITABLE_DESC_HARNESS = """
// Minimal stand-in for the editable description textarea.
let descOutEl = {
  value: "",
  style: {},
  get scrollHeight() { return (this.value ? Math.ceil(this.value.length / 40) : 1) * 20; },
};
"""

EDITABLE_DESC_ASSERTS = """
const fails = [];
const check = (ok, message) => { if (!ok) fails.push(message); };
setDescOut("hello");
check(descOutEl.value === "hello", "setDescOut should write .value");
const shortHeight = parseInt(descOutEl.style.height, 10);
check(shortHeight === descOutEl.scrollHeight + 2, "height should follow scrollHeight + 2");
setDescOut("x".repeat(400));
check(descOutEl.value.length === 400, "setDescOut should keep the whole text");
check(parseInt(descOutEl.style.height, 10) > shortHeight, "longer text should grow the box");
setDescOut(undefined);
check(descOutEl.value === "", "setDescOut(undefined) should clear the box");
setDescOut(null);
check(descOutEl.value === "", "setDescOut(null) should clear the box");
descOutEl.value = "typed by hand";
descOutEl.oninput();
check(parseInt(descOutEl.style.height, 10) === descOutEl.scrollHeight + 2,
      "oninput should re-size the box for typed text");
if (fails.length) {
  for (const message of fails) console.log("FAIL", message);
  process.exit(1);
}
console.log("editable persona description ok");
"""


def check_editable_description(html: str, failures: list) -> None:
    """The generated persona description must be a typed-into textarea."""
    match = re.search(
        r"function growDescOut\(\) \{.*?\n    \}\n    function setDescOut\(text\) \{.*?\n    \}",
        html, re.S)
    if not match:
        failures.append("setDescOut()/growDescOut() could not be extracted")
        return
    try:
        subprocess.run(["node", "--version"], capture_output=True, check=True)
    except Exception:
        print("node not available - skipping editable description check")
        return
    script = (EDITABLE_DESC_HARNESS + match.group(0) + "\n"
              "descOutEl.oninput = growDescOut;\n" + EDITABLE_DESC_ASSERTS)
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
        handle.write(script)
        temp_path = Path(handle.name)
    try:
        result = subprocess.run(["node", str(temp_path)], capture_output=True, text=True)
        print((result.stdout or "").strip())
        if result.returncode != 0:
            failures.append("editable persona description is broken: "
                            + (result.stdout or result.stderr).strip())
    finally:
        temp_path.unlink(missing_ok=True)


def main() -> int:
    html = PAGE.read_text(encoding="utf-8")
    failures = []

    ids = re.findall(r'id="([^"]+)"', html)
    duplicates = [name for name, count in Counter(ids).items() if count > 1]
    print(f"element ids={len(ids)} duplicates={duplicates}")
    if duplicates:
        failures.append("duplicated ids: " + ", ".join(duplicates))

    for element_id in REQUIRED_IDS:
        count = ids.count(element_id)
        if count != 1:
            failures.append(f'id="{element_id}" found {count} times (expected 1)')

    # No script handler may point at an element that was removed from the markup.
    id_set = set(ids)
    refs = set(re.findall(r'getElementById\("([^"]+)"\)', html))
    dangling = sorted(refs - id_set)
    print(f"getElementById refs={len(refs)} dangling={dangling}")
    if dangling:
        failures.append("JS references missing ids: " + ", ".join(dangling))

    print(f"<details> open={len(re.findall(r'<details', html))} "
          f"close={len(re.findall(r'</details>', html))}")
    print(f"<summary> open={len(re.findall(r'<summary', html))} "
          f"close={len(re.findall(r'</summary>', html))}")
    if len(re.findall(r"<details", html)) != 1:
        failures.append("<details> should appear exactly once (LLM card)")
    if len(re.findall(r"</details>", html)) != 1:
        failures.append("</details> should appear exactly once (LLM card)")

    if '="text-xs">' in html:
        failures.append('leaked attribute text ="text-xs"> found in markup')

    parser = Checker()
    parser.feed(html)
    print(f"parser errors={parser.errors}")
    print(f"unclosed tags={[t for t, _ in parser.stack]}")
    failures.extend(parser.errors)
    if parser.stack:
        failures.append("unclosed tags: " + ", ".join(t for t, _ in parser.stack))

    for marker in REMOVED_MARKERS:
        if marker in html:
            failures.append(f"removed UI still present: {marker}")

    # Setup card is toggled by its header button rather than a <details>.
    # It ships collapsed, and every click must flip it (expand <-> collapse).
    if 'id="setupToggle"' not in html or 'class="collapsed' not in html:
        failures.append("setup card header does not start collapsed")
    if 'id="setupContent" class="hidden space-y-4 pt-4"' not in html:
        failures.append("setup card content does not start hidden")
    if 'setSetupCollapsed(true);' not in html:
        failures.append("setup card is not reset to collapsed on load")
    if 'setupToggle.setAttribute("aria-expanded"' not in html:
        failures.append("setup chevron state is not exposed via aria-expanded")
    check_setup_toggle(html, failures)

    # Four-card reading order: rough idea -> status line -> card 4 save toolbar
    # -> generated outputs.
    order = ['3. Persona User Edit', 'id="personaDesc"', 'id="enhanceBtn"',
             'id="status"', '4. Persona to be Saved', 'id="saveLocalBtn"',
             'id="saveGistBtn"', 'id="saveBothBtn"', 'id="personaImageDesc"',
             'id="personaName"', 'id="personaSummary"', 'id="personaDescOut"']
    positions = [html.find(marker) for marker in order]
    print(f"card/field positions={positions}")
    if any(pos < 0 for pos in positions):
        failures.append("one of the Persona Maker cards/fields is missing")
    elif positions != sorted(positions):
        failures.append("order must be user edit -> status -> save toolbar -> "
                        "image prompt -> name -> summary -> description")

    # Image prompt and summary are read-only label boxes; the persona
    # description is the editable, auto-growing textarea that gets saved.
    for element_id in ("personaImageDesc", "personaSummary"):
        if f'<textarea id="{element_id}"' in html:
            failures.append(f"{element_id} must be a read-only label, not a textarea")
        if f'id="{element_id}" class="labelBox' not in html:
            failures.append(f'{element_id} is not rendered as a .labelBox')
    if '<textarea id="personaDescOut"' not in html:
        failures.append("personaDescOut must be an editable textarea")
    if 'id="personaDescOut" rows="8"' not in html or 'class="labelBox labelBox--desc"' not in html:
        failures.append("personaDescOut textarea lost its labelBox styling")
    if "edit it freely before saving" not in html:
        failures.append("personaDescOut does not say it is editable")

    # Only the Perchance prompt keeps a Copy button, labelled "Copy Prompt".
    if 'data-copy="personaImageDesc"' not in html:
        failures.append("Perchance prompt has no Copy Prompt button")
    if "Copy Prompt" not in html:
        failures.append('image prompt Copy button is not labelled "Copy Prompt"')
    if 'class="copyBtn' not in html or html.count('data-copy="') != 1:
        failures.append("copy buttons must exist exactly once (Perchance prompt)")
    for element_id in ("personaSummary", "personaDescOut"):
        if f'data-copy="{element_id}"' in html:
            failures.append(f"{element_id} still has a Copy button")

    # The look picker is gone: the prompt always asks for an attractive look.
    if "attractive and flattering" not in html:
        failures.append("image prompt no longer defaults to an attractive, flattering look")

    # Art style is picked in Perchance, so the generated prompt must not hard-code one.
    for marker in ("drawn-anime", "drawn anime", "art style"):
        if marker in html:
            failures.append(f"image prompt still hard-codes an art style: {marker}")

    # The save toolbar hint is body text, not micro print.
    save_hint = next((line for line in html.splitlines()
                      if "Saves immediately and clears the form" in line), "")
    if not save_hint:
        failures.append("save toolbar hint text is missing")
    elif "text-xs" not in save_hint:
        failures.append("save toolbar hint should use text-xs, not micro print")

    # Same size for the "name is required" note under the Persona Name box.
    name_hint = next((line for line in html.splitlines()
                      if "cannot be saved or published without a name" in line), "")
    if not name_hint:
        failures.append("Persona Name required hint is missing")
    elif "text-xs" not in name_hint:
        failures.append('"Required" hint should use text-xs, not micro print')

    # Images still come in by Ctrl+V even though the tool buttons were removed.
    if 'window.addEventListener("paste"' not in html:
        failures.append("Ctrl+V image paste is not wired")

    # AI Enhance fills the card 4 fields and leaves the rough idea untouched.
    if "setDescOut(enhanced)" not in html:
        failures.append("AI Enhance does not write the persona into personaDescOut")
    if "descEl.value = enhanced" in html:
        failures.append("AI Enhance overwrites the starting description")
    if "imgEl.textContent = imagePrompt" not in html:
        failures.append("AI Enhance does not write into personaImageDesc")
    if "summaryEl.textContent = summary" not in html:
        failures.append("AI Enhance does not write into personaSummary")
    if "summaryEl.value" in html or "imgEl.value" in html:
        failures.append("read-only outputs are still written through .value")
    # The editable description must be read back with .value, not .textContent,
    # or manual edits would be dropped on save.
    for snippet in ('desc: descOutEl ? descOutEl.value : ""',
                    'const desc = (descOutEl ? descOutEl.value : "").trim()'):
        if snippet not in html:
            failures.append(f"personaDescOut is not read through .value: {snippet}")
    if "descOutEl.textContent" in html:
        failures.append("personaDescOut is still treated as a read-only label")
    # Auto-growing editable box: setDescOut() + a re-size handler.
    for snippet in ("function setDescOut(text)", "function growDescOut()",
                    'descOutEl.style.height = (descOutEl.scrollHeight + 2) + "px"',
                    "if (descOutEl) descOutEl.oninput = growDescOut"):
        if snippet not in html:
            failures.append(f"editable persona description is incomplete: {snippet}")

    # Current Perchance instructions (the old one-liner must be gone).
    for phrase in ("Set Shape: Square.", "Painted Anime", "REJECTED"):
        if phrase not in html:
            failures.append(f"image instructions missing: {phrase}")

    # Image handling is fixed at 450x450.
    if "resizeImage(blob, 450, 450)" not in html:
        failures.append("image is not resized to 450x450")

    # AI Enhance: four sequential /api/ai/enhance calls (description, image
    # prompt, summary, name), no SSE section parser.
    if "/api/ai/enhance" not in html:
        failures.append("AI Enhance does not use /api/ai/enhance")
    if html.count("callAi(") < 5:  # definition + 4 call sites
        failures.append("AI Enhance should make 4 sequential callAi() calls")
    if "create_role_stream" in html:
        failures.append("Persona Maker still uses /api/create_role_stream")
    if 'ev.step === "summary"' in html:
        failures.append("old SSE summary parsing still present")
    if 'getElementById("personaSummary")' not in html:
        failures.append("AI Enhance does not write into personaSummary")
    if ".slice(0, 50)" not in html:
        failures.append("summary is not capped at 50 words")

    # Save wiring + clearing.
    for modality in ("local", "gist", "both"):
        if f'savePersona("{modality}")' not in html and f"savePersona('{modality}')" not in html:
            failures.append(f"save {modality} button not wired to savePersona")
    if "modality: modality" not in html:
        failures.append("save payload does not send the modality")
    if "resetForm();" not in html:
        failures.append("save does not clear the form")
    if "name!gistid.txt" not in html:
        failures.append("page does not explain the name!gistid.txt local naming")

    # AI Enhance starts from a clean slate: every generated output is cleared up
    # front (after the Undo snapshot) so a failed run cannot be saved as-is.
    enhance_start = html.find("enhanceBtn.onclick = async () => {")
    enhance_end = html.find("function resetForm()", enhance_start)
    enhance_src = html[enhance_start:enhance_end] if enhance_start >= 0 and enhance_end > enhance_start else ""
    if not enhance_src:
        failures.append("AI Enhance handler not found")
    else:
        for snippet in ('setDescOut("");',
                        'if (imgEl) imgEl.textContent = "";',
                        'if (summaryEl) summaryEl.textContent = "";'):
            if snippet not in enhance_src:
                failures.append(f"AI Enhance does not clear an output up front: {snippet}")
        snapshot_at = enhance_src.find("setUndoSnapshot(snapshotOutputs())")
        clears = [pos for pos in (enhance_src.find('setDescOut("");'),
                                  enhance_src.find('textContent = "";')) if pos >= 0]
        first_clear = min(clears) if clears else -1
        if snapshot_at < 0 or (0 <= first_clear < snapshot_at):
            failures.append("AI Enhance must snapshot the outputs before clearing them")
        if "cleanImagePrompt(rawPrompt)" not in enhance_src:
            failures.append("AI Enhance does not clean the image prompt reply")

    # cleanImagePrompt() drops the chatter models wrap around the prompt.
    check_image_prompt_cleaner(html, failures)

    # AI Enhance suggests a Persona Name when the box is empty.
    check_persona_name_cleaner(html, failures)

    # Select Persona only offers personas saved on this computer.
    check_local_persona_filter(html, failures)

    # The generated persona description is editable and saved from .value.
    check_editable_description(html, failures)

    # Save buttons are gated on a Persona Name AND a pasted portrait image.
    if "function syncSaveButtons()" not in html:
        failures.append("syncSaveButtons() helper is missing")
    if "const hasImage = !!currentImageBlob;" not in html:
        failures.append("save buttons do not require a pasted portrait image")
    if "const ready = hasName && hasImage;" not in html:
        failures.append("syncSaveButtons() does not AND the name and image requirements")
    if "btn.disabled = !ready" not in html:
        failures.append("save buttons are not disabled while a requirement is missing")
    if "if (!currentImageBlob)" not in html:
        failures.append("savePersona() does not refuse a save without a portrait image")
    if "a persona cannot be saved or published without a name" not in html:
        failures.append("Persona Name box does not explain that it is required")
    if "the portrait image is pasted above" not in html:
        failures.append("save toolbar does not explain the image requirement")
    if "stay disabled until this image and the Persona Name below are both set" not in html:
        failures.append("image hint does not explain that the portrait is required")
    if html.count("syncSaveButtons();") < 5:
        failures.append("syncSaveButtons() is not refreshed wherever the name or image changes")

    # A successfully pasted image re-checks the save buttons.
    image_src = html[html.find("async function setImageBlob(blob)"):]
    if "syncSaveButtons();" not in image_src[:1200]:
        failures.append("setImageBlob() does not re-enable the save buttons after a paste")

    check_js_syntax(html, failures)

    if failures:
        print("\nFAIL")
        for failure in failures:
            print(" -", failure)
        return 1
    print("\nPASS - persona_maker.html layout is consistent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

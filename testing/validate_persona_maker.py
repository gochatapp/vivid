"""Static layout checks for web/persona_maker.html.

Verifies:
  * no duplicated element ids (the LLM card must exist only once),
  * balanced <details>/<summary> tags,
  * no leaked attribute text such as ="text-xs"> inside the icon markup,
  * AI Enhance captures the SSE "summary" step,
  * the save-modality pills trigger savePersona().

Run:  python testing/validate_persona_maker.py
"""
from html.parser import HTMLParser
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "web" / "persona_maker.html"

VOID = {"br", "img", "input", "meta", "link", "hr", "source",
        "area", "base", "col", "embed", "param", "track", "wbr"}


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


def main() -> int:
    html = PAGE.read_text(encoding="utf-8")
    failures = []

    for element_id in ("serverSelect", "modelSelect", "modelFilter",
                       "modelFilterCount", "serverHint", "llmRow",
                       "personaSummary", "enhanceBtn"):
        count = html.count(f'id="{element_id}"')
        if count != 1:
            failures.append(f'id="{element_id}" found {count} times (expected 1)')
    if 'id="saveBtn"' in html:
        failures.append("saveBtn element still present")

    print(f"<details> open={len(re.findall(r'<details', html))} "
          f"close={len(re.findall(r'</details>', html))}")
    print(f"<summary> open={len(re.findall(r'<summary', html))} "
          f"close={len(re.findall(r'</summary>', html))}")
    if len(re.findall(r"<details", html)) != 1:
        failures.append("<details> should appear exactly once")
    if len(re.findall(r"</details>", html)) != 1:
        failures.append("</details> should appear exactly once")

    if '="text-xs">' in html:
        failures.append('leaked attribute text ="text-xs"> found in markup')

    parser = Checker()
    parser.feed(html)
    print(f"parser errors={parser.errors}")
    print(f"unclosed tags={[t for t, _ in parser.stack]}")
    failures.extend(parser.errors)
    if parser.stack:
        failures.append("unclosed tags: " + ", ".join(t for t, _ in parser.stack))

    if 'ev.step === "summary"' not in html:
        failures.append("AI Enhance does not capture the SSE summary step")
    if 'getElementById("personaSummary")' not in html:
        failures.append("AI Enhance does not write into personaSummary")
    # Check for new save modality buttons instead of radio pills
    if 'id="saveLocalBtn"' not in html:
        failures.append("saveLocalBtn missing")
    if 'id="saveGistBtn"' not in html:
        failures.append("saveGistBtn missing")
    if 'id="saveBothBtn"' not in html:
        failures.append("saveBothBtn missing")
    if 'savePersona("local")' not in html and "savePersona('local')" not in html:
        failures.append("saveLocalBtn not wired to savePersona")
    if 'savePersona("gist")' not in html and "savePersona('gist')" not in html:
        failures.append("saveGistBtn not wired to savePersona")
    if 'savePersona("both")' not in html and "savePersona('both')" not in html:
        failures.append("saveBothBtn not wired to savePersona")
    # Check for Opening Scene section
    if 'id="openingScene"' not in html:
        failures.append("Opening Scene textarea missing")
    if 'id="enhanceOpeningBtn"' not in html:
        failures.append("Opening Scene AI Enhance button missing")
    if 'id="undoOpeningBtn"' not in html:
        failures.append("Opening Scene Undo button missing")
    if 'id="clearOpeningBtn"' not in html:
        failures.append("Opening Scene Clear button missing")

    if failures:
        print("\nFAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("\nPASS - persona_maker.html layout is consistent")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

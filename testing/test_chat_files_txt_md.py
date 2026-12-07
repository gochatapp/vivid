"""Regression coverage for role/persona .txt and .md definition files."""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from system.chat_files import (  # noqa: E402
    find_chat_persona_file,
    find_chat_role_file,
    get_chat_persona_files,
    get_chat_role_files,
)
import system.content as content  # noqa: E402


PASS = 0
FAIL = 0


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def run():
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        (directory / "Legacy.txt").write_text("Legacy role", encoding="utf-8")
        (directory / "Modern.md").write_text("Modern role", encoding="utf-8")
        (directory / "Both.txt").write_text("Legacy copy", encoding="utf-8")
        (directory / "Both.md").write_text("Preferred copy", encoding="utf-8")
        (directory / "Scene+opening_scene.md").write_text("scene", encoding="utf-8")
        (directory / "thumb.md").write_text("image metadata", encoding="utf-8")
        (directory / "image_prompt.md").write_text("image prompt", encoding="utf-8")

        role_files = get_chat_role_files(directory)
        stems = [path.stem for path in role_files]
        check("role listing includes .txt", "Legacy" in stems)
        check("role listing includes .md", "Modern" in stems)
        check("role listing excludes opening scenes",
              "Scene+opening_scene" not in stems)
        check("role listing deduplicates stems", stems.count("Both") == 1)

        persona_files = get_chat_persona_files(directory)
        persona_stems = [path.stem for path in persona_files]
        check("persona listing includes .txt", "Legacy" in persona_stems)
        check("persona listing includes .md", "Modern" in persona_stems)
        check("persona listing excludes opening scenes",
              "Scene+opening_scene" not in persona_stems)
        check("persona listing excludes Markdown metadata",
              "thumb" not in persona_stems
              and "image_prompt" not in persona_stems)
        check("persona prefers .md when duplicate",
              find_chat_persona_file("Both", directory).suffix == ".md")

        original_roles_dir = content.CHAT_ROLES_DIR
        original_personas_dir = content.CHAT_PERSONAS_DIR
        content.CHAT_ROLES_DIR = directory
        content.CHAT_PERSONAS_DIR = directory
        try:
            markdown_role = content.get_role_content("Modern")
            check("Markdown role is wrapped",
                  "You will answer as" in markdown_role
                  and "You will not talk as" in markdown_role
                  and "ROLE:" in markdown_role)
            check("Markdown role wrapper retains content",
                  "Modern role" in markdown_role)

            markdown_persona = content.get_persona_content("Modern")
            check("Markdown persona is identified as user context",
                  "USER PERSONA" in markdown_persona
                  and "You will not answer as" in markdown_persona)
        finally:
            content.CHAT_ROLES_DIR = original_roles_dir
            content.CHAT_PERSONAS_DIR = original_personas_dir

        check("role finds .txt", find_chat_role_file("Legacy", directory).suffix == ".txt")
        check("role finds .md", find_chat_role_file("Modern", directory).suffix == ".md")
        check("role prefers .md when duplicate",
              find_chat_role_file("Both", directory).suffix == ".md")
        check("persona finds .txt",
              find_chat_persona_file("Legacy", directory).suffix == ".txt")
        check("persona prefers .md when duplicate",
              find_chat_persona_file("Both", directory).suffix == ".md")

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

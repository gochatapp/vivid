"""
Verifies the unified `.summary` command:
  * `.summary r [N]` / `.summary role [N]` dispatch to the role summary,
  * `.summary per [N]` / `.summary persona [N]` dispatch to the persona summary,
  * `.summary char [N]` dispatches to the character summary, which summarizes
    the active story's characters in story mode and the current role plus the
    active persona in chat mode, reading `characters_recap.json` (falling back
    to `roles_recap.json`),
  * `.summary chat [N]` dispatches to the conversation recap,
  * the persona summary reads `personas_recap.json` and works without a
    Telegram ``context.bot`` (the web command endpoint uses a mock context),
  * `.summary` is registered in `setup_handlers` and `LAZY_COMMAND_MAP`.

Run:  python testing/test_summary_command.py
"""

import asyncio
import json
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import system.handlers as handlers_mod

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


def make_update(text=".summary"):
    return types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=42),
        effective_chat=types.SimpleNamespace(id=123),
        message=types.SimpleNamespace(text=text),
    )


def make_context(args):
    """Mock context without a ``bot`` attribute, like web_server's MockContext."""
    return types.SimpleNamespace(args=list(args))


def run_summary(args):
    """Runs summary_command with fake subcommands; returns (sent, calls)."""
    update = make_update()
    context = make_context(args)
    sent = []
    calls = {}

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        sent.append(text)

    def make_fake(name):
        async def fake(update, context):
            calls[name] = list(context.args)
        return fake

    with mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "get_bot", return_value=types.SimpleNamespace()), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers_mod, "role_summary_command", make_fake("role")), \
            mock.patch.object(handlers_mod, "persona_summary_command", make_fake("persona")), \
            mock.patch.object(handlers_mod, "character_summary_command", make_fake("character")), \
            mock.patch.object(handlers_mod, "recap_command", make_fake("chat")):
        asyncio.run(handlers_mod.summary_command(update, context))

    return sent, calls


def run_persona_summary(args, settings_dir, current_persona="Test_Persona",
                        persona_content="Persona body", generate_reply="PERSONA SUMMARY"):
    """Runs persona_summary_command with mocked IO; returns (sent, prompts, lookup)."""
    update = make_update()
    context = make_context(args)
    bot = types.SimpleNamespace(current_persona=current_persona)
    sent = []
    prompts = []
    lookup = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        sent.append(text)

    async def fake_generate(payload, bot=None):
        prompts.append(payload[0]["content"])
        return generate_reply

    def fake_get_persona_content(name):
        lookup.append(name)
        return persona_content

    with mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "get_bot", return_value=bot), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers_mod, "get_persona_content", fake_get_persona_content), \
            mock.patch.object(handlers_mod, "generate_response", fake_generate), \
            mock.patch.object(handlers_mod, "SETTINGS_DIR", Path(settings_dir)):
        asyncio.run(handlers_mod.persona_summary_command(update, context))

    return sent, prompts, lookup


def write_characters_recap(settings_dir, instructions=None):
    (Path(settings_dir) / "characters_recap.json").write_text(
        json.dumps(instructions or ["CHAR INSTRUCTION ONE", "CHAR INSTRUCTION TWO"]),
        encoding="utf-8",
    )


def run_character_summary(args, settings_dir, mode="chat", story="", role="",
                          persona="", characters=None, role_exists=True,
                          generate_reply="CHARACTER SUMMARY"):
    """Runs character_summary_command with mocked IO; returns (sent, prompts)."""
    update = make_update()
    context = make_context(args)
    bot = types.SimpleNamespace(
        current_mode=mode,
        active_story=story,
        current_role=role,
        current_persona=persona,
    )
    sent = []
    prompts = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        sent.append(text)

    async def fake_generate(payload, bot=None):
        prompts.append(payload[0]["content"])
        return generate_reply

    chars_dir = None
    if characters is not None:
        chars_dir = Path(settings_dir) / "characters"
        chars_dir.mkdir(parents=True, exist_ok=True)
        for name, content in characters.items():
            (chars_dir / f"{name}.txt").write_text(content, encoding="utf-8")

    def fake_chars_dir(story_name=""):
        return chars_dir

    def fake_character_content(name, story_name=""):
        return (characters or {}).get(name, "")

    def fake_find_role(name, directory=None):
        if role_exists and role and name == role:
            return Path(settings_dir) / f"{name}.md"
        return None

    def fake_role_content(name, persona_name=""):
        return f"ROLE BODY {name}"

    def fake_persona_content(name):
        return f"PERSONA BODY {name}"

    with mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "get_bot", return_value=bot), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers_mod, "get_story_characters_dir", fake_chars_dir), \
            mock.patch.object(handlers_mod, "get_character_content", fake_character_content), \
            mock.patch.object(handlers_mod, "find_chat_role_file", fake_find_role), \
            mock.patch.object(handlers_mod, "get_role_content", fake_role_content), \
            mock.patch.object(handlers_mod, "get_persona_content", fake_persona_content), \
            mock.patch.object(handlers_mod, "generate_response", fake_generate), \
            mock.patch.object(handlers_mod, "SETTINGS_DIR", Path(settings_dir)):
        asyncio.run(handlers_mod.character_summary_command(update, context))

    return sent, prompts


def test_dispatch():
    print("\n.summary dispatch")
    sent, calls = run_summary([])
    check("no args shows usage", bool(sent) and "Summary command" in sent[0], str(sent))
    check("no args dispatches nothing", not calls, str(calls))

    for target, expected in (
        ("r", "role"), ("role", "role"),
        ("per", "persona"), ("persona", "persona"),
        ("char", "character"), ("chars", "character"),
        ("character", "character"), ("characters", "character"),
        ("chat", "chat"),
    ):
        sent, calls = run_summary([target, "2"])
        check(f".summary {target} dispatches to {expected}", expected in calls, str(calls))
        check(f".summary {target} forwards N", calls.get(expected) == ["2"], str(calls))
        check(f".summary {target} sends no usage error", not sent, str(sent))

    sent, calls = run_summary(["bogus"])
    check("unknown target errors",
          bool(sent) and "Unknown summary target" in sent[0], str(sent))
    check("unknown target dispatches nothing", not calls, str(calls))


def test_persona_summary():
    print("\n.summary persona")
    with tempfile.TemporaryDirectory() as tmp:
        settings_dir = Path(tmp)
        (settings_dir / "personas_recap.json").write_text(
            json.dumps(["INSTRUCTION ONE", "INSTRUCTION TWO"]),
            encoding="utf-8",
        )

        sent, prompts, lookup = run_persona_summary([], settings_dir)
        check("default prompt used", prompts and "INSTRUCTION ONE" in prompts[0], str(prompts))
        check("persona content included",
              prompts and "Persona body" in prompts[0], str(prompts))
        check("active persona is loaded", lookup == ["Test_Persona"], str(lookup))
        check("summary reply is labelled",
              bool(sent) and "Persona Summary: Test Persona" in sent[-1], str(sent))
        check("model output is included",
              bool(sent) and "PERSONA SUMMARY" in sent[-1], str(sent))

        sent, prompts, _ = run_persona_summary(["2"], settings_dir)
        check("prompt N selects the instruction",
              prompts and "INSTRUCTION TWO" in prompts[0], str(prompts))

        sent, prompts, _ = run_persona_summary(["9"], settings_dir)
        check("out-of-range prompt errors",
              bool(sent) and "out of range" in sent[0], str(sent))
        check("out-of-range prompt skips the model", not prompts, str(prompts))

        sent, prompts, _ = run_persona_summary(["abc"], settings_dir)
        check("non-numeric prompt errors",
              bool(sent) and "Usage:" in sent[0], str(sent))
        check("non-numeric prompt skips the model", not prompts, str(prompts))

    with tempfile.TemporaryDirectory() as tmp:
        sent, prompts, lookup = run_persona_summary([], tmp, current_persona="")
        check("missing persona errors",
              bool(sent) and "No persona is active" in sent[0], str(sent))
        check("missing persona does not load content", not lookup, str(lookup))
        check("missing persona skips the model", not prompts, str(prompts))

    with tempfile.TemporaryDirectory() as tmp:
        sent, prompts, lookup = run_persona_summary([], tmp, persona_content="")
        check("empty persona file errors",
              bool(sent) and "was not found" in sent[0], str(sent))
        check("empty persona skips the model", not prompts, str(prompts))

    print("\n.summary persona (older install fallback)")
    with tempfile.TemporaryDirectory() as tmp:
        settings_dir = Path(tmp)
        (settings_dir / "roles_recap.json").write_text(
            json.dumps(["FALLBACK INSTRUCTION"]),
            encoding="utf-8",
        )
        sent, prompts, _ = run_persona_summary([], settings_dir)
        check("falls back to roles_recap.json",
              prompts and "FALLBACK INSTRUCTION" in prompts[0], str(prompts))
        check("fallback still posts a summary",
              bool(sent) and "Persona Summary" in sent[-1], str(sent))


def test_character_summary_story():
    print("\n.summary char (story mode)")
    with tempfile.TemporaryDirectory() as tmp:
        settings_dir = Path(tmp)
        write_characters_recap(settings_dir)
        characters = {
            "dax_gunderson": "Dax is 6'2\" tall and blonde.",
            "gemma_diamond": "Gemma runs the all-night diner.",
        }

        sent, prompts = run_character_summary(
            [], settings_dir, mode="story", story="dax_and_gemma!abc123",
            characters=characters,
        )
        check("story instruction is used",
              prompts and "CHAR INSTRUCTION ONE" in prompts[0], str(prompts))
        check("story prompt names the section",
              prompts and "STORY CHARACTERS:" in prompts[0], str(prompts))
        check("first story character included",
              prompts and "--- CHARACTER: dax_gunderson ---" in prompts[0]
              and "Dax is 6'2\" tall and blonde." in prompts[0], str(prompts))
        check("second story character included",
              prompts and "--- CHARACTER: gemma_diamond ---" in prompts[0]
              and "Gemma runs the all-night diner." in prompts[0], str(prompts))
        check("story reply is labelled",
              bool(sent) and "Character Summary: Dax And Gemma" in sent[-1], str(sent))
        check("model output is included",
              bool(sent) and "CHARACTER SUMMARY" in sent[-1], str(sent))

        sent, prompts = run_character_summary(["2"], settings_dir, mode="story",
                                              story="dax_and_gemma!abc123",
                                              characters=characters)
        check("prompt N selects the instruction",
              prompts and "CHAR INSTRUCTION TWO" in prompts[0], str(prompts))

        sent, prompts = run_character_summary([], settings_dir, mode="story",
                                              story="dax_and_gemma!abc123",
                                              characters={})
        check("story without characters errors",
              bool(sent) and "No characters found" in sent[0], str(sent))
        check("story without characters skips the model", not prompts, str(prompts))

        sent, prompts = run_character_summary([], settings_dir, mode="story",
                                              story="", characters=characters)
        check("story mode without an active story falls back to chat",
              not prompts or "CHAT CHARACTERS:" in prompts[0], str(prompts))


def test_character_summary_chat():
    print("\n.summary char (chat mode)")
    with tempfile.TemporaryDirectory() as tmp:
        settings_dir = Path(tmp)
        write_characters_recap(settings_dir)

        sent, prompts = run_character_summary(
            [], settings_dir, mode="chat",
            role="Chloe_Miller", persona="Evan_Lindqvist",
        )
        check("chat instruction is used",
              prompts and "CHAR INSTRUCTION ONE" in prompts[0], str(prompts))
        check("chat prompt names the section",
              prompts and "CHAT CHARACTERS:" in prompts[0], str(prompts))
        check("role block included",
              prompts and "--- ROLE: Chloe Miller ---" in prompts[0]
              and "ROLE BODY Chloe_Miller" in prompts[0], str(prompts))
        check("persona block included",
              prompts and "--- USER PERSONA: Evan Lindqvist ---" in prompts[0]
              and "PERSONA BODY Evan_Lindqvist" in prompts[0], str(prompts))
        check("chat reply names role and persona",
              bool(sent) and "Character Summary: Chloe Miller & Evan Lindqvist" in sent[-1],
              str(sent))
        check("model output is included",
              bool(sent) and "CHARACTER SUMMARY" in sent[-1], str(sent))

        sent, prompts = run_character_summary([], settings_dir, role="Chloe_Miller")
        check("role-only label",
              bool(sent) and "Character Summary: Chloe Miller" in sent[-1], str(sent))
        check("role-only omits the persona block",
              prompts and "USER PERSONA" not in prompts[0], str(prompts))

        sent, prompts = run_character_summary([], settings_dir, persona="Evan_Lindqvist")
        check("persona-only label",
              bool(sent) and "Character Summary: Evan Lindqvist" in sent[-1], str(sent))
        check("persona-only omits the role block",
              prompts and "--- ROLE:" not in prompts[0], str(prompts))

        sent, prompts = run_character_summary([], settings_dir, role="Chloe_Miller",
                                              persona="Evan_Lindqvist", role_exists=False)
        check("missing role file is skipped",
              prompts and "--- ROLE:" not in prompts[0], str(prompts))
        check("missing role file still summarizes the persona",
              bool(sent) and "Character Summary: Evan Lindqvist" in sent[-1], str(sent))

        sent, prompts = run_character_summary([], settings_dir)
        check("no role or persona errors",
              bool(sent) and "No role or persona is active" in sent[0], str(sent))
        check("no role or persona skips the model", not prompts, str(prompts))


def test_character_summary_prompt_args():
    print("\n.summary char (prompt selection and fallback)")
    with tempfile.TemporaryDirectory() as tmp:
        settings_dir = Path(tmp)
        write_characters_recap(settings_dir)

        sent, prompts = run_character_summary(["9"], settings_dir, role="Chloe_Miller")
        check("out-of-range prompt errors",
              bool(sent) and "out of range" in sent[0], str(sent))
        check("out-of-range prompt skips the model", not prompts, str(prompts))

        sent, prompts = run_character_summary(["abc"], settings_dir, role="Chloe_Miller")
        check("non-numeric prompt errors",
              bool(sent) and "Usage:" in sent[0], str(sent))
        check("non-numeric prompt skips the model", not prompts, str(prompts))

    with tempfile.TemporaryDirectory() as tmp:
        settings_dir = Path(tmp)
        (settings_dir / "roles_recap.json").write_text(
            json.dumps(["FALLBACK INSTRUCTION"]), encoding="utf-8")
        sent, prompts = run_character_summary([], settings_dir, role="Chloe_Miller")
        check("falls back to roles_recap.json",
              prompts and "FALLBACK INSTRUCTION" in prompts[0], str(prompts))
        check("fallback still posts a summary",
              bool(sent) and "Character Summary" in sent[-1], str(sent))

    with tempfile.TemporaryDirectory() as tmp:
        sent, prompts = run_character_summary([], tmp, role="Chloe_Miller")
        check("missing recap files error",
              bool(sent) and "characters_recap.json" in sent[0], str(sent))
        check("missing recap files skip the model", not prompts, str(prompts))


def test_registration():
    print("\n.summary registration")
    handlers = []

    class FakeApp:
        def add_handler(self, handler, *args, **kwargs):
            handlers.append(handler)

    handlers_mod.setup_handlers(FakeApp())

    names = set()
    for handler in handlers:
        for command in getattr(handler, "commands", ()) or ():
            names.add(str(command).lstrip(".").lower())

    check(".summary is registered", "summary" in names, str(sorted(names)))
    check(".summary is in LAZY_COMMAND_MAP",
          "summary" in handlers_mod.LAZY_COMMAND_MAP)
    check(".summary maps to summary_command",
          handlers_mod.LAZY_COMMAND_MAP.get("summary") is handlers_mod.summary_command)


def main():
    test_dispatch()
    test_persona_summary()
    test_character_summary_story()
    test_character_summary_chat()
    test_character_summary_prompt_args()
    test_registration()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

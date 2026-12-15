"""
Regression tests for role/persona prompt order.

The system block used to append the persona sheet *after* the role and then
keep going with intensity, characters, scenes and response length, so the last
character-formatted text the model read was the user's own persona. Small
models follow the last thing they read: they started writing the user's
character, in the user's voice.

The prompt now opens with the identity binding (naming BOTH characters), keeps
the role sheet delimited, and puts the persona last as reference-only context
under a DO NOT PORTRAY delimiter, closing with a reminder that names both.

Run:  python testing/test_role_persona_wrapper.py
"""

import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.content as content  # noqa: E402
import system.handlers as handlers  # noqa: E402
from system.system_prompt import (  # noqa: E402
    build_system_prompt,
    build_system_prompt_for_bot,
)


PASS = 0
FAIL = 0

ROLE_MD = "Name: Mara Reyes\nGender: Female\nShe runs the late-night diner."
PERSONA_MD = "Name: Toby Callahan\nHe is a drifter with a duffel bag."


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def make_dirs(root: Path):
    roles = root / "roles"
    personas = root / "personas"
    roles.mkdir(parents=True)
    personas.mkdir(parents=True)
    (roles / "Mara-Reyes!abc123.md").write_text(ROLE_MD, encoding="utf-8")
    (personas / "Toby-Callahan!abc123.md").write_text(PERSONA_MD, encoding="utf-8")
    (roles / "Legacy-Role.txt").write_text("Legacy sheet body.", encoding="utf-8")
    (personas / "Legacy-Persona.txt").write_text("Legacy persona body.", encoding="utf-8")
    (roles / "Placeholder-Role.md").write_text(
        "She watches {{user}} from across the room, waiting for {{char}} to speak.",
        encoding="utf-8",
    )
    return roles, personas


def make_prompt(**overrides):
    kwargs = dict(
        mode="chat",
        intensity=1,
        response_length=150,
        characters=["Dax"],
        scenes=["Rooftop"],
        character_loader=lambda name, story: "Dax the barman, wiping a glass.",
        element_loader=lambda name, story: "",
        scene_loader=lambda name: "Rain hammers the rooftop.",
    )
    kwargs.update(overrides)
    return build_system_prompt("Mara-Reyes!abc123", "Toby-Callahan!abc123", **kwargs)


def test_prompt_order():
    print("\nrole leads, persona is a delimited reference at the tail")
    prompt = make_prompt()
    first_block = prompt.split("\n\n")[0]
    check("prompt opens with the role binding",
          prompt.startswith("You will answer as the character described"), prompt[:80])
    check("first block names the played character", "Mara Reyes" in first_block, first_block)
    check("first block names the human player", "Toby Callahan" in first_block, first_block)

    markers = [
        "ROLE:",
        "[END OF ROLE: Mara Reyes]",
        "ACTIVE CHARACTERS IN SCENE:",
        "CURRENT SCENE SETTING:",
        "IMPORTANT INSTRUCTION:",
        "USER PERSONA",
        "[END OF USER PERSONA: Toby Callahan]",
        "FINAL REMINDER",
    ]
    positions = [prompt.find(marker) for marker in markers]
    check("every marker is present", all(p >= 0 for p in positions), str(positions))
    check("markers are in the fixed order", positions == sorted(positions), str(positions))

    check("role sheet stays inside the ROLE block",
          ROLE_MD.split("\n")[-1] in prompt
          and prompt.index(ROLE_MD.split("\n")[-1]) < prompt.index("[END OF ROLE"), prompt[:200])
    check("persona body comes after the role block",
          prompt.index("He is a drifter") > prompt.index("[END OF ROLE"), "")
    check("persona is labelled DO NOT PORTRAY",
          "DO NOT PORTRAY" in prompt, prompt[prompt.find("USER PERSONA"):][:160])
    tail = prompt[-420:]
    check("closing reminder names both characters",
          "FINAL REMINDER" in tail and "Mara Reyes" in tail and "Toby Callahan" in tail, tail)


def test_story_backstory_precedes_persona():
    print("\nstory backstory stays with the role, before the persona")
    prompt = make_prompt(mode="story", backstory="A storm closes the mountain pass.")
    check("backstory is present", "A storm closes the mountain pass." in prompt, "")
    check("backstory precedes the persona",
          prompt.index("A storm closes the mountain pass.") < prompt.index("USER PERSONA"), "")


def test_txt_roles_are_wrapped():
    print("\n.txt role and persona sheets get the same delimiters")
    role = content.get_role_content("Legacy-Role")
    check("txt role is wrapped", role.startswith("You will answer as the character described"), role[:80])
    check("txt role body is kept", "Legacy sheet body." in role, role)
    check("txt role is delimited", "[END OF ROLE: Legacy Role]" in role, role[-80:])

    persona = content.get_persona_content("Legacy-Persona")
    check("txt persona is reference-only",
          persona.startswith("USER PERSONA - context for the user"), persona[:80])
    check("txt persona body is kept", "Legacy persona body." in persona, persona)
    check("txt persona is delimited",
          "[END OF USER PERSONA: Legacy Persona]" in persona, persona[-80:])


def test_placeholders_are_substituted():
    print("\n{{user}}/{{char}} placeholders are expanded")
    prompt = build_system_prompt("Placeholder-Role", "Toby-Callahan!abc123")
    check("{{user}} is replaced", "{{user}}" not in prompt, prompt[:300])
    check("{{char}} is replaced", "{{char}}" not in prompt, prompt[:300])
    check("placeholder resolves to the persona name", "Toby Callahan" in prompt, prompt[:300])
    check("placeholder resolves to the role name", "Placeholder Role" in prompt, prompt[:300])


def make_bot():
    bot = types.SimpleNamespace()
    bot.current_role = "Mara-Reyes!abc123"
    bot.current_persona = "Toby-Callahan!abc123"
    bot.current_mode = "chat"
    bot.active_story = ""
    bot.active_characters = []
    bot.active_scenes = []
    bot.smut_intensity = 1
    bot.response_length = None
    bot.story_backstory = ""
    return bot


def test_payload_shape():
    print("\npayload[0] is the system block, payload[1] starts the conversation")
    bot = make_bot()
    system_block = handlers.build_full_system_prompt(bot)
    check("handlers path uses the shared builder",
          system_block == build_system_prompt_for_bot(bot), system_block[:80])
    check("handlers path names both characters",
          "Mara Reyes" in system_block.split("\n\n")[0]
          and "Toby Callahan" in system_block.split("\n\n")[0], system_block[:160])

    bot.chat_history = [
        {"role": "system", "content": system_block, "msg_ids": [], "is_command": False},
        {"role": "user", "content": "I push the diner door open.", "is_command": False},
    ]
    history = bot.chat_history[1:]
    system_tokens = handlers.estimate_tokens(system_block)
    kept = handlers.truncate_history_by_tokens(history, system_tokens, 32768)
    payload = [{"role": "system", "content": system_block}] + kept

    check("payload starts with the system block", payload[0]["role"] == "system", str(payload[0]["role"]))
    check("payload[1] is the user turn",
          len(payload) > 1 and payload[1]["role"] == "user",
          str([m["role"] for m in payload]))
    check("rolling history never contains the system block",
          all(m["role"] != "system" for m in kept), str([m["role"] for m in kept]))

    tiny = handlers.truncate_history_by_tokens(history, system_tokens + 100000, 4096)
    check("a tiny budget still keeps the latest user turn",
          len(tiny) == 1 and tiny[0]["role"] == "user", str([m["role"] for m in tiny]))
    check("the system block survives a tiny budget (built outside the history)",
          "FINAL REMINDER" in system_block, system_block[-80:])


def run():
    with tempfile.TemporaryDirectory() as tmp:
        roles, personas = make_dirs(Path(tmp))
        with mock.patch.object(content, "CHAT_ROLES_DIR", roles), \
             mock.patch.object(content, "CHAT_PERSONAS_DIR", personas):
            test_prompt_order()
            test_story_backstory_precedes_persona()
            test_txt_roles_are_wrapped()
            test_placeholders_are_substituted()
            test_payload_shape()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)


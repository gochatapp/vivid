"""
Regression tests for `.ask`.

`.ask` used to replay the conversation with its real roles and then append the
question as a plain trailing user turn:

    system (neutral one-liner) + assistant narrative... + user question

An assistant turn in the payload reads to the model as a prefill, so the request came
back as the next chapter of the story instead of an answer - worst of all in story mode,
where the mode filter left no user turns at all. `.recap` answers the same kind of
question correctly because it flattens the history into one user message; `.ask` now
does the same.

Checks:
  * the payload is exactly [system, user] - no assistant turn, so no prefill - for a long
    roleplay history in both chat and story mode,
  * the neutral prompt is used instead of the role's system prompt,
  * the question and the anti-continuation instruction are in the final user message,
  * story mode still shows the user's steering prompts in the transcript,
  * command output and stray system entries never reach the transcript,
  * the question's own tokens are reserved, so the payload stays inside `context_limit`,
  * the question/answer are never appended to the conversation and the answer is logged
    as a command,
  * `.ask` runs from the web command endpoint, whose mock context has no `bot`,
  * the same holds for the newest real story `context.txt` on disk at the 8k floor (the
    case that was reported; skipped when no story context exists).

Run:  python testing/test_ask_command.py
"""

import asyncio
import sys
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


def make_update(text=".ask what happened?"):
    return types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=42),
        effective_chat=types.SimpleNamespace(id=123),
        message=types.SimpleNamespace(text=text, message_id=7),
    )


def make_context(args):
    """Mock context without a ``bot`` attribute, like web_server's MockContext."""
    return types.SimpleNamespace(args=list(args))


def make_bot(history, mode="chat", context_limit=32768, response_length=None,
             trace_mode=False):
    return types.SimpleNamespace(
        name="testbot",
        current_mode=mode,
        chat_history=list(history),
        context_limit=context_limit,
        response_length=response_length,
        trace_mode=trace_mode,
        current_provider="test-provider",
        current_model="test-model",
    )


def roleplay_history(turns=8, mode="chat"):
    """A role's system prompt plus alternating turns, as a session stores them."""
    history = [{
        "role": "system",
        "content": "You are Chloe Miller. ROLE: night shift waitress.",
        "msg_ids": [],
        "is_command": False,
    }]
    for i in range(turns):
        history.append({
            "role": "user",
            "content": f"steer {i}: I push the diner door open." if mode == "story"
                       else f"user line {i}",
            "msg_ids": [100 + i],
            "is_command": False,
        })
        history.append({
            "role": "assistant",
            "content": f"Chapter {i}. Rain hammered the window as she turned to face him.",
            "msg_ids": [200 + i],
            "is_command": False,
        })
    return history


def run_ask(args, bot, reply_text="ANSWER"):
    """Runs ask_command with a mocked model; returns (payloads, sent)."""
    update = make_update()
    context = make_context(args)
    payloads = []
    sent = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        sent.append((text, is_command))

    async def fake_generate(payload, bot=None):
        payloads.append(payload)
        return reply_text

    with mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers_mod, "get_bot", return_value=bot), \
            mock.patch.object(handlers_mod, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers_mod, "generate_response", fake_generate):
        asyncio.run(handlers_mod.ask_command(update, context))

    return payloads, sent


def test_chat_mode_payload():
    print("\nchat mode: system message plus one flattened user message")
    bot = make_bot(roleplay_history(8, "chat"))
    payloads, sent = run_ask(["what", "did", "we", "talk", "about?"], bot)

    check("the model is called once", len(payloads) == 1, str(len(payloads)))
    payload = payloads[0] if payloads else []
    roles = [m["role"] for m in payload]
    check("payload is exactly [system, user]", roles == ["system", "user"], str(roles))
    check("no assistant turn is replayed (no prefill)", "assistant" not in roles, str(roles))
    check("the neutral prompt is the system message",
          payload[0]["content"] == handlers_mod.ASK_SYSTEM_PROMPT,
          payload[0]["content"][:120])
    check("the role's system prompt is not sent",
          "Chloe Miller" not in payload[0]["content"], payload[0]["content"][:160])

    blob = payload[-1]["content"]
    check("the transcript labels both sides",
          "USER: user line 0" in blob and "ASSISTANT: Chapter 0." in blob, blob[:300])
    check("the question is in the final user message",
          "QUESTION: what did we talk about?" in blob, blob[-300:])
    check("the model is told not to continue the story",
          "Do not resume the story" in blob, blob[-300:])
    check("the reply keeps the Ask/Answer header",
          bool(sent) and "what did we talk about?" in sent[-1][0], str(sent[-1:])[:200])


def test_story_mode_payload():
    print("\nstory mode: the narrative is quoted, never replayed as turns")
    bot = make_bot(roleplay_history(26, "story"), mode="story")
    payloads, sent = run_ask(["who", "is", "Raven?"], bot)

    payload = payloads[0] if payloads else []
    roles = [m["role"] for m in payload]
    check("payload is still exactly [system, user]", roles == ["system", "user"], str(roles))
    check("there is exactly one system message",
          sum(1 for m in payload if m["role"] == "system") == 1, str(roles))

    blob = payload[-1]["content"]
    check("the narrative is quoted inside the transcript",
          "ASSISTANT: Chapter 0." in blob, blob[:300])
    check("the user's steering prompts stay in the transcript",
          "USER: steer 0:" in blob, blob[:300])
    check("the question is asked", "QUESTION: who is Raven?" in blob, blob[-300:])
    check("the Ask/Answer header still shows the question",
          bool(sent) and "who is Raven?" in sent[-1][0], str(sent[-1:])[:200])


def test_tight_window_keeps_the_question():
    print("\na tight window still ends with the question, inside the budget")
    bot = make_bot(roleplay_history(26, "story"), mode="story", context_limit=8192)
    question = "Summarize the whole story so far? " * 20
    payloads, _ = run_ask(question.split(), bot)

    payload = payloads[0] if payloads else []
    roles = [m["role"] for m in payload]
    check("payload is still [system, user]", roles == ["system", "user"], str(roles))
    check("the question survives truncation",
          "QUESTION: Summarize the whole story so far?" in payload[-1]["content"],
          payload[-1]["content"][-200:])

    total = sum(handlers_mod.estimate_tokens(m["content"]) for m in payload)
    check("the question's tokens are budgeted, not borrowed",
          total <= bot.context_limit, f"{total} tokens > {bot.context_limit}")
    check("the transcript still has content to answer from",
          "ASSISTANT:" in payload[-1]["content"], payload[-1]["content"][:200])


def test_command_and_system_entries_excluded():
    print("\ncommand output and stray system entries never reach the transcript")
    history = roleplay_history(2, "chat")
    history.append({"role": "user", "content": ".recap", "msg_ids": [5], "is_command": True})
    history.append({"role": "assistant", "content": "Conversation Recap: command chatter",
                    "msg_ids": [6], "is_command": True})
    history.append({"role": "system", "content": "You are a SECOND persona.",
                    "msg_ids": [], "is_command": False})
    bot = make_bot(history, mode="chat")
    payloads, _ = run_ask(["what", "did", "we", "discuss?"], bot)

    payload = payloads[0] if payloads else []
    roles = [m["role"] for m in payload]
    check("payload is still [system, user]", roles == ["system", "user"], str(roles))
    blob = payload[-1]["content"]
    check("the `.recap` chatter is dropped", "Conversation Recap" not in blob, blob[-200:])
    check("the command itself is dropped", "USER: .recap" not in blob, blob[:200])
    check("a stray system entry cannot override the neutral prompt",
          "SECOND persona" not in blob and "SECOND persona" not in payload[0]["content"],
          payload[0]["content"][:160])


def test_empty_history():
    print("\nno conversation yet: the question goes out on its own")
    bot = make_bot([{"role": "system", "content": "sys", "msg_ids": [], "is_command": False}])
    payloads, _ = run_ask(["what", "is", "this?"], bot)

    payload = payloads[0] if payloads else []
    roles = [m["role"] for m in payload]
    check("payload is [system, user]", roles == ["system", "user"], str(roles))
    check("the question is not wrapped in an empty transcript",
          payload[-1]["content"] == "what is this?", payload[-1]["content"][:120])
    check("the neutral prompt is still used",
          payload[0]["content"] == handlers_mod.ASK_SYSTEM_PROMPT)


def test_answer_stays_out_of_the_conversation():
    print("\nthe question and the answer stay out of the conversation")
    bot = make_bot(roleplay_history(3, "chat"), mode="chat")
    before = [(m["role"], m["content"]) for m in bot.chat_history]
    payloads, sent = run_ask(["what", "happened?"], bot,
                             reply_text="They talked about the diner.")

    after = [(m["role"], m["content"]) for m in bot.chat_history]
    check("chat_history is untouched", before == after, f"{len(before)} -> {len(after)}")
    check("the answer is logged as a command",
          bool(sent) and sent[-1][1] is True, str(sent[-1:])[:200])
    blob = "\n".join(str(m.get("content", "")) for m in bot.chat_history)
    check("the answer is not in the history", "They talked about the diner." not in blob)
    check("the question is not in the history", "what happened?" not in blob)


def test_web_endpoint_context_and_usage_guard():
    print("\nthe web command endpoint (no context.bot) and the usage guard")
    bot = make_bot(roleplay_history(2, "chat"))
    payloads, sent = run_ask(["what", "happened?"], bot)
    check("runs without a context.bot (web MockContext)",
          len(payloads) == 1 and len(sent) == 1, f"{len(payloads)} / {len(sent)}")

    payloads, sent = run_ask([], bot)
    check("no arguments prints the usage line",
          bool(sent) and "Usage:" in sent[-1][0], str(sent))
    check("the model is not called without a question", not payloads, str(payloads))


def parse_story_context(path):
    """Parses an on-disk `context.txt` dump ("user -----------" / "assistant -----------")."""
    turns = []
    role = None
    buf = []

    def flush():
        if role and any(line.strip() for line in buf):
            turns.append({"role": role, "content": "\n".join(buf).strip(),
                          "is_command": False})

    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("user ---"):
            flush()
            role, buf = "user", []
        elif stripped.startswith("assistant ---"):
            flush()
            role, buf = "assistant", []
        else:
            buf.append(line)
    flush()
    return turns


def test_real_story_context():
    print("\nreal on-disk story context at the 8k floor (the reported case)")
    contexts = sorted(ROOT.glob("chats_stories/stories/*/story_context/context.txt"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    if not contexts:
        print("  [SKIP] no story context on disk")
        return

    path = contexts[0]
    history = parse_story_context(path)
    if len(history) < 4:
        print(f"  [SKIP] {path} holds only {len(history)} turns")
        return

    bot = make_bot(history, mode="story", context_limit=handlers_mod.MIN_CONTEXT_TOKENS)
    payloads, _ = run_ask(["what", "is", "the", "setting", "of", "the", "story?"], bot)

    payload = payloads[0] if payloads else []
    roles = [m["role"] for m in payload]
    check("payload is [system, user] for a real story",
          roles == ["system", "user"], str(roles))
    blob = payload[-1]["content"]
    check("the question is present",
          "QUESTION: what is the setting of the story?" in blob, blob[-200:])
    check("the transcript carries narrative", "ASSISTANT:" in blob, blob[:200])
    total = sum(handlers_mod.estimate_tokens(m["content"]) for m in payload)
    check("the payload fits the 8k floor",
          total <= handlers_mod.MIN_CONTEXT_TOKENS,
          f"{total} tokens > {handlers_mod.MIN_CONTEXT_TOKENS}")
    print(f"  (source: {path.parent.parent.name}, {len(history)} turns, "
          f"{total} tokens, {len(blob)} chars)")


def test_registration():
    print("\n.ask registration")
    app_handlers = []

    class FakeApp:
        def add_handler(self, handler, *args, **kwargs):
            app_handlers.append(handler)

    handlers_mod.setup_handlers(FakeApp())

    names = set()
    for handler in app_handlers:
        for command in getattr(handler, "commands", ()) or ():
            names.add(str(command).lstrip(".").lower())

    check(".ask is registered", "ask" in names, str(sorted(names)))
    check(".ask is in LAZY_COMMAND_MAP", "ask" in handlers_mod.LAZY_COMMAND_MAP)
    check(".ask maps to ask_command",
          handlers_mod.LAZY_COMMAND_MAP.get("ask") is handlers_mod.ask_command)


def main():
    test_chat_mode_payload()
    test_story_mode_payload()
    test_tight_window_keeps_the_question()
    test_command_and_system_entries_excluded()
    test_empty_history()
    test_answer_stays_out_of_the_conversation()
    test_web_endpoint_context_and_usage_guard()
    test_real_story_context()
    test_registration()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

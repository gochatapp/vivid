"""
Regression tests for `.open` (opening-scene injection).

`.open` used to append the opening scene to `chat_history[0]` - the system
slot. `handle_message` never sends that slot: it rebuilds the system prompt
from disk (`build_full_system_prompt`) and slices the payload from
`chat_history[1:]`. The scene therefore never reached the model, and it was
dropped again on the next turn, on `.reload`, on persona switches, and on
restart (the context file only stores user/assistant turns).

`.open` now stores the scene as a real assistant turn, so it:
  * appears in the payload `handle_message` sends,
  * is written to `chats/chat_context/<role>.txt` by `format_context_text`,
  * reloads with the conversation instead of being rebuilt away.

Run:  python testing/test_open_command.py
"""

import asyncio
import sys
import types
from pathlib import Path
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.handlers as handlers  # noqa: E402
from system.bot_instance import format_context_text, parse_context_text  # noqa: E402


PASS = 0
FAIL = 0

SCENE = (
    "Rain hammers the diner window as Mara slides into the booth.\n"
    "\"You're late,\" she says, tapping the table twice."
)
USER_REPLY = "I sit down across from her and shake the rain off my coat."


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}  {detail}")


def make_bot(history=None, mode="chat", role="Mara_Reyes", voice_mode=False,
             voice_name="en-US-AvaNeural", voice_speed=1.0, voice_punct=True):
    """Minimal BotInstance stand-in with the persistence calls stubbed out."""
    bot = types.SimpleNamespace()
    bot.name = "TestBot"
    bot.current_role = role
    bot.current_persona = ""
    bot.current_mode = mode
    bot.active_story = ""
    bot.active_characters = []
    bot.active_scenes = []
    bot.smut_intensity = "medium"
    bot.response_length = None
    bot.context_limit = 8192
    bot.lazy_mode = False
    bot.trace_mode = False
    bot.verbose_mode = False
    bot.think_mode = False
    bot.voice_mode = voice_mode
    bot.voice_name = voice_name
    bot.voice_speed = voice_speed
    bot.voice_punct = voice_punct
    bot.current_provider = "none"
    bot.current_model = "none"
    bot.last_latency = 0.0
    bot.total_messages_sent = 0
    bot.generation_options = {}
    bot.chat_history = history if history is not None else [
        {"role": "system", "content": "You are Mara.", "msg_ids": [], "is_command": False}
    ]
    bot.saved = 0
    bot.rewritten = 0

    def save_active_context_and_status():
        bot.saved += 1

    def rewrite_log_from_history():
        bot.rewritten += 1

    bot.save_active_context_and_status = save_active_context_and_status
    bot.rewrite_log_from_history = rewrite_log_from_history
    bot.append_to_log = lambda msg: None
    return bot


def make_update(text=".open"):
    async def reply_text(*args, **kwargs):
        return types.SimpleNamespace(message_id=100)

    message = types.SimpleNamespace(text=text, message_id=1, reply_text=reply_text)
    return types.SimpleNamespace(
        effective_user=types.SimpleNamespace(id=42),
        effective_chat=types.SimpleNamespace(id=7),
        message=message,
    )


def make_context():
    async def send_chat_action(chat_id=None, action=None):
        return None

    async def delete_message(chat_id=None, message_id=None):
        return None

    return types.SimpleNamespace(
        args=[],
        bot=types.SimpleNamespace(
            send_chat_action=send_chat_action,
            delete_message=delete_message,
        ),
    )


def run_open(bot, scene=SCENE):
    """Runs `.open` with Telegram and the context file patched out."""
    notices = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        notices.append(text)

    async def fake_reply_transient(update, context, text, delay=5):
        notices.append(text)

    with mock.patch.object(handlers, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers, "get_bot", return_value=bot), \
            mock.patch.object(handlers, "get_opening_scene", return_value=scene), \
            mock.patch.object(handlers, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers, "reply_transient", fake_reply_transient):
        asyncio.run(handlers.open_command(make_update(), make_context()))
    return notices


def run_handle_message(bot, prompt=USER_REPLY):
    """Runs the real message handler and returns the payload sent to the LLM."""
    payloads = []

    async def fake_generate_response(messages, options=None, bot=None):
        payloads.append(messages)
        return "Mara smirks and slides the coffee across the table."

    async def fake_send_with_fallback(send, text, parse_mode=None):
        return types.SimpleNamespace(message_id=101)

    with mock.patch.object(handlers, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers, "get_bot", return_value=bot), \
            mock.patch.object(handlers, "generate_response", fake_generate_response), \
            mock.patch.object(handlers, "send_with_fallback", fake_send_with_fallback):
        asyncio.run(handlers.handle_message(make_update(prompt), make_context()))

    assert payloads, "handle_message never called the provider"
    return payloads[0]


def test_opening_scene_reaches_the_model():
    print("\nopening scene reaches the model")
    bot = make_bot()

    run_open(bot)

    last = bot.chat_history[-1]
    check("scene stored as an assistant turn",
          last.get("role") == "assistant" and last.get("content") == SCENE, str(last))
    check("scene stored as narrative, not a command",
          last.get("is_command") is False, str(last))
    check("context + log were persisted", bot.saved > 0 and bot.rewritten > 0,
          f"saved={bot.saved} rewritten={bot.rewritten}")

    payload = run_handle_message(bot)

    check("system prompt is still the fresh role prompt",
          payload[0]["role"] == "system" and "OPENING SCENE" not in payload[0]["content"],
          payload[0]["content"])
    check("scene is in the payload sent to the LLM",
          payload[1] == {"role": "assistant", "content": SCENE}, str(payload))
    check("user reply follows the scene",
          payload[-1] == {"role": "user", "content": USER_REPLY}, str(payload[-1]))

    context_text = format_context_text(bot.chat_history)
    check("scene is written to the context file",
          SCENE.splitlines()[0] in context_text, context_text)

    reloaded = parse_context_text(context_text)
    check("scene survives a context reload",
          any(m["role"] == "assistant" and m["content"].strip() == SCENE.strip()
              for m in reloaded), str(reloaded))


def test_system_prompt_is_left_alone():
    print("\nsystem prompt is left alone")
    bot = make_bot()
    before = bot.chat_history[0]["content"]

    run_open(bot)

    check("system prompt unchanged", bot.chat_history[0]["content"] == before,
          bot.chat_history[0]["content"])
    check("no scene text in the system slot",
          "OPENING SCENE" not in bot.chat_history[0]["content"],
          bot.chat_history[0]["content"])


def test_first_message_survives_without_a_system_prompt():
    print("\nfirst message survives without a system prompt")
    bot = make_bot(history=[
        {"role": "user", "content": "my first line", "msg_ids": [5], "is_command": False},
    ])

    run_open(bot)

    check("first user message is not overwritten",
          bot.chat_history[0]["content"] == "my first line", str(bot.chat_history))
    check("scene is appended after it",
          bot.chat_history[-1]["content"] == SCENE, str(bot.chat_history))


def test_empty_history_gets_a_system_prompt():
    print("\nempty history gets a system prompt")
    bot = make_bot(history=[])

    run_open(bot)

    check("system message seeded", bot.chat_history[0].get("role") == "system",
          str(bot.chat_history))
    check("scene follows the system message",
          bot.chat_history[-1].get("content") == SCENE, str(bot.chat_history))


def test_repeat_open_does_not_duplicate():
    print("\nrepeat .open does not duplicate")
    bot = make_bot()

    run_open(bot)
    notices = run_open(bot)

    scenes = [m for m in bot.chat_history if m.get("content") == SCENE]
    check("scene appears exactly once", len(scenes) == 1, str(bot.chat_history))
    check("second run reports it is already loaded",
          notices and "already" in notices[-1].lower(), str(notices))
    check("second run does not re-append history", len(bot.chat_history) == 2,
          str(bot.chat_history))


def test_open_guards():
    print("\n.open guards")
    bot = make_bot(mode="story")
    notices = run_open(bot)
    check("story mode is rejected",
          notices and "only works in chat mode" in notices[-1], str(notices))
    check("story mode leaves history untouched", len(bot.chat_history) == 1,
          str(bot.chat_history))

    bot = make_bot(role="")
    notices = run_open(bot)
    check("missing role is rejected",
          notices and "No active role" in notices[-1], str(notices))

    bot = make_bot()
    notices = run_open(bot, scene="")
    check("missing scene is rejected",
          notices and "No opening scene" in notices[-1], str(notices))
    check("missing scene leaves history untouched", len(bot.chat_history) == 1,
          str(bot.chat_history))


def run_open_voice(bot, scene=SCENE, mp3=b"ID3opening-scene",
                   synth_error=None, send_error=None):
    """Runs `.open` with TTS patched and records what was spoken/sent.

    Returns ``(notices, voice_calls, synth_calls)`` where ``voice_calls`` holds
    the MP3 bytes handed to Telegram and ``synth_calls`` the arguments passed to
    ``system.tts.synthesize_speech``.
    """
    notices = []
    voice_calls = []
    synth_calls = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        notices.append(text)

    async def fake_reply_transient(update, context, text, delay=5):
        notices.append(text)

    async def fake_synthesize(text, voice=None, speed=None, punct=None):
        synth_calls.append({"text": text, "voice": voice, "speed": speed, "punct": punct})
        if synth_error is not None:
            raise synth_error
        return mp3

    async def fake_send_voice_reply(update, mp3_bytes):
        voice_calls.append(mp3_bytes)
        if send_error is not None:
            raise send_error

    with mock.patch.object(handlers, "get_telegram_user_id", return_value=42), \
            mock.patch.object(handlers, "get_bot", return_value=bot), \
            mock.patch.object(handlers, "get_opening_scene", return_value=scene), \
            mock.patch.object(handlers, "reply_and_log", fake_reply_and_log), \
            mock.patch.object(handlers, "reply_transient", fake_reply_transient), \
            mock.patch.object(handlers, "send_voice_reply", fake_send_voice_reply), \
            mock.patch("system.tts.synthesize_speech", fake_synthesize):
        asyncio.run(handlers.open_command(make_update(), make_context()))
    return notices, voice_calls, synth_calls


def test_open_speaks_the_scene_when_voice_mode_is_on():
    print("\n.open speaks the scene when voice mode is on")
    bot = make_bot(voice_mode=True, voice_name="en-GB-SoniaNeural", voice_speed=1.2)
    marked_scene = "*Rain hammers* the diner window as Mara slides into the booth."

    notices, voice_calls, synth_calls = run_open_voice(bot, scene=marked_scene)

    check("scene was displayed as text",
          any(marked_scene in notice for notice in notices), str(notices))
    check("speech was synthesized once", len(synth_calls) == 1, str(synth_calls))
    check("synthesis used the bot voice",
          synth_calls and synth_calls[0]["voice"] == "en-GB-SoniaNeural", str(synth_calls))
    check("synthesis used the bot speed",
          synth_calls and synth_calls[0]["speed"] == 1.2, str(synth_calls))
    check("markdown stripped before speaking",
          synth_calls and synth_calls[0]["text"]
          == "Rain hammers the diner window as Mara slides into the booth.",
          str(synth_calls))
    check("punctuation is kept by default",
          synth_calls and synth_calls[0]["punct"] is True, str(synth_calls))
    check("voice note was sent to Telegram", voice_calls == [b"ID3opening-scene"],
          str(voice_calls))
    check("scene still stored as an assistant turn",
          bot.chat_history[-1].get("content") == marked_scene, str(bot.chat_history))


def test_open_honours_punct_off():
    print("\n.open passes the punctuation flag through when `.punct off` is set")
    bot = make_bot(voice_mode=True, voice_punct=False)

    notices, voice_calls, synth_calls = run_open_voice(bot)

    check("speech was synthesized once", len(synth_calls) == 1, str(synth_calls))
    check("synthesis was told to strip punctuation",
          synth_calls and synth_calls[0]["punct"] is False, str(synth_calls))
    check("voice note was still sent", voice_calls == [b"ID3opening-scene"],
          str(voice_calls))


def test_open_stays_silent_when_voice_mode_is_off():
    print("\n.open stays silent when voice mode is off")
    bot = make_bot()

    notices, voice_calls, synth_calls = run_open_voice(bot)

    check("no speech was synthesized", not synth_calls, str(synth_calls))
    check("no voice note was sent", not voice_calls, str(voice_calls))
    check("scene was still displayed", any(SCENE in notice for notice in notices),
          str(notices))


def test_open_survives_tts_failures():
    print("\n.open survives TTS failures")
    bot = make_bot(voice_mode=True)

    notices, voice_calls, synth_calls = run_open_voice(
        bot, synth_error=RuntimeError("edge-tts exploded")
    )
    check("synthesis was attempted", len(synth_calls) == 1, str(synth_calls))
    check("no voice note after synthesis error", not voice_calls, str(voice_calls))
    check("scene still displayed after synthesis error",
          any(SCENE in notice for notice in notices), str(notices))
    check("scene still stored after synthesis error",
          bot.chat_history[-1].get("content") == SCENE, str(bot.chat_history))

    bot = make_bot(voice_mode=True)
    notices, voice_calls, synth_calls = run_open_voice(bot, mp3=None)
    check("empty audio sends nothing", not voice_calls, str(voice_calls))

    bot = make_bot(voice_mode=True)
    notices, voice_calls, synth_calls = run_open_voice(
        bot, send_error=RuntimeError("telegram rejected the voice note")
    )
    check("voice send error did not raise", len(synth_calls) == 1, str(synth_calls))
    check("scene still displayed after send error",
          any(SCENE in notice for notice in notices), str(notices))


def main():
    test_opening_scene_reaches_the_model()
    test_system_prompt_is_left_alone()
    test_first_message_survives_without_a_system_prompt()
    test_empty_history_gets_a_system_prompt()
    test_repeat_open_does_not_duplicate()
    test_open_guards()
    test_open_speaks_the_scene_when_voice_mode_is_on()
    test_open_honours_punct_off()
    test_open_stays_silent_when_voice_mode_is_off()
    test_open_survives_tts_failures()

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)

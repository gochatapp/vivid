"""Tests for the `.resend <n>` / `.retry <n>` retry behaviour.

Covers:
  * `.resend <n>` / `.retry <n>` pass retry_count=4 and retry_delay=n to
    handle_message.
  * `.resend` / `.retry` (no arg) keep the single-attempt default.
  * Invalid `<n>` replies with usage and returns early.
  * handle_message retries generate_response up to retry_count times on
    LLM failure, waiting retry_delay seconds between attempts, and stops
    early on success.
"""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.handlers as handlers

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


def make_bot():
    return SimpleNamespace(
        name="testbot",
        chat_history=[
            {"role": "system", "content": "sys", "msg_ids": [], "is_command": False},
            {"role": "user", "content": "hello", "msg_ids": [1], "is_command": False},
        ],
        current_provider="ollama",
        current_model="llama3.2:3b",
        current_role="Assistant",
        current_persona="",
        current_mode="chat",
        active_story="",
        active_characters=[],
        active_scenes=[],
        trace_mode=False,
        verbose_mode=False,
        voice_mode=False,
        lazy_mode=False,
        think_mode=False,
        response_length=None,
        context_limit=4096,
        generation_options={},
        total_messages_sent=0,
        last_latency=0.0,
        voice_name="default",
        voice_speed=1.0,
        voice_punct=True,
        smut_intensity=1,
        save_session=lambda name: None,
        rewrite_log_from_history=lambda: None,
        save_active_context_and_status=lambda: None,
        append_to_log=lambda msg: None,
    )


def make_context(bot, args):
    return SimpleNamespace(
        args=args,
        bot=SimpleNamespace(
            send_chat_action=lambda **kw: None,
            delete_message=lambda **kw: None,
        ),
        bot_data={"bot_instance": bot},
    )


def make_update(text="hello", user_id=1, chat_id=7):
    return SimpleNamespace(
        effective_user=SimpleNamespace(id=user_id),
        effective_chat=SimpleNamespace(id=chat_id),
        message=SimpleNamespace(text=text, message_id=100,
                                  reply_text=lambda *a, **k: SimpleNamespace(message_id=999)),
    )
async def run():
    seen = {}

    async def fake_handle(update, context, incoming_text=None, retry_count=1, retry_delay=0):
        seen["retry_count"] = retry_count
        seen["retry_delay"] = retry_delay
        seen["incoming"] = incoming_text

    # Tests 1-3: arg handling on resend/retry
    for cmd in ("resend", "retry"):
        seen.clear()
        bot = make_bot()
        ctx = make_context(bot, ["5"])
        update = make_update()
        with mock.patch.object(handlers, "get_telegram_user_id", return_value=1), \
                mock.patch.object(handlers, "get_bot", return_value=bot), \
                mock.patch.object(handlers, "handle_message", fake_handle), \
                mock.patch.object(handlers, "reply_and_log"):
            await handlers.resend_last_message(update, ctx)
        check(f"{cmd} 5 -> retry_count=4 retry_delay=5",
              seen.get("retry_count") == 4 and seen.get("retry_delay") == 5, str(seen))

    for cmd in ("resend", "retry"):
        seen.clear()
        bot = make_bot()
        ctx = make_context(bot, [])
        update = make_update()
        with mock.patch.object(handlers, "get_telegram_user_id", return_value=1), \
                mock.patch.object(handlers, "get_bot", return_value=bot), \
                mock.patch.object(handlers, "handle_message", fake_handle), \
                mock.patch.object(handlers, "reply_and_log"):
            await handlers.resend_last_message(update, ctx)
        check(f"{cmd} (no arg) -> retry_count=1 retry_delay=0",
              seen.get("retry_count") == 1 and seen.get("retry_delay") == 0, str(seen))

    sent = []

    async def fake_reply(*a, **k):
        sent.append(a)

    bot = make_bot()
    ctx = make_context(bot, ["abc"])
    update = make_update()
    seen.clear()
    with mock.patch.object(handlers, "get_telegram_user_id", return_value=1), \
            mock.patch.object(handlers, "get_bot", return_value=bot), \
            mock.patch.object(handlers, "handle_message", fake_handle), \
            mock.patch.object(handlers, "reply_and_log", fake_reply):
        await handlers.resend_last_message(update, ctx)
    check("invalid n -> usage replied, no handle_message call",
          seen == {} and any("Usage:" in str(a) for a in sent),
          f"seen={seen} sent={sent}")
    # Tests 4-5: retry loop inside handle_message
    calls = []
    sleeps = []

    async def _noop(*a, **k):
        return False

    async def fake_generate(payload, options=None, bot=None):
        calls.append(len(calls) + 1)
        if len(calls) < 3:
            return "Error generating response: boom"
        return "success reply"

    async def fake_sleep(secs):
        sleeps.append(secs)

    async def fake_send(send, text, parse_mode="MarkdownV2"):
        return SimpleNamespace(message_id=999)

    bot = make_bot()
    bot.chat_history = [
        {"role": "system", "content": "sys", "msg_ids": [], "is_command": False},
        {"role": "user", "content": "hello", "msg_ids": [], "is_command": False},
    ]
    ctx = SimpleNamespace(args=[], bot=SimpleNamespace(send_chat_action=mock.AsyncMock()),
                          bot_data={"bot_instance": bot})
    update = make_update()

    with mock.patch.object(handlers, "get_telegram_user_id", return_value=1), \
            mock.patch.object(handlers, "get_bot", return_value=bot), \
            mock.patch.object(handlers, "_dispatch_spaced_dot_command", _noop), \
            mock.patch.object(handlers, "truncate_history_by_tokens",
                              lambda h, st, bud, reserve_tokens=0: h), \
            mock.patch.object(handlers, "build_full_system_prompt", lambda b: "system"), \
            mock.patch.object(handlers, "generate_response", fake_generate), \
            mock.patch.object(handlers.asyncio, "sleep", fake_sleep), \
            mock.patch.object(handlers, "send_with_fallback", fake_send), \
            mock.patch.object(handlers, "send_voice_for_text", mock.AsyncMock()), \
            mock.patch.object(handlers, "reply_transient", lambda *a, **k: None):
        await handlers.handle_message(update, ctx, incoming_text="hello",
                                      retry_count=4, retry_delay=2)

    check("handle_message retried 3 times then succeeded", len(calls) == 3, str(calls))
    check("slept twice with delay=2", sleeps == [2, 2], str(sleeps))
    check("reply recorded in history",
          bot.chat_history[-1]["role"] == "assistant" and bot.chat_history[-1]["content"] == "success reply",
          str(bot.chat_history[-1]))

    # Test 5: exhaust all retries on persistent failure
    calls.clear()
    sleeps.clear()

    async def always_fail(payload, options=None, bot=None):
        calls.append(1)
        return "Error generating response: permanent"

    bot2 = make_bot()
    bot2.chat_history = [
        {"role": "system", "content": "sys", "msg_ids": [], "is_command": False},
        {"role": "user", "content": "hello", "msg_ids": [], "is_command": False},
    ]
    ctx2 = SimpleNamespace(args=[], bot=SimpleNamespace(send_chat_action=mock.AsyncMock()),
                           bot_data={"bot_instance": bot2})
    update2 = make_update()

    error_sent = []
    with mock.patch.object(handlers, "get_telegram_user_id", return_value=1), \
            mock.patch.object(handlers, "get_bot", return_value=bot2), \
            mock.patch.object(handlers, "_dispatch_spaced_dot_command", _noop), \
            mock.patch.object(handlers, "truncate_history_by_tokens",
                              lambda h, st, bud, reserve_tokens=0: h), \
            mock.patch.object(handlers, "build_full_system_prompt", lambda b: "system"), \
            mock.patch.object(handlers, "generate_response", always_fail), \
            mock.patch.object(handlers.asyncio, "sleep", fake_sleep), \
            mock.patch.object(handlers, "send_with_fallback", fake_send), \
            mock.patch.object(handlers, "send_voice_for_text", mock.AsyncMock()), \
            mock.patch.object(handlers, "reply_transient", lambda *a, **k: None), \
            mock.patch.object(update2.message, "reply_text", lambda *a, **k: error_sent.append(a)):
        await handlers.handle_message(update2, ctx2, incoming_text="hello",
                                      retry_count=4, retry_delay=1)

    check("handle_message exhausted all 4 retries", len(calls) == 4, str(len(calls)))
    check("slept 3 times between 4 attempts", sleeps == [1, 1, 1], str(sleeps))

    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(run()) else 1)

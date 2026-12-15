"""
Regression tests for the conversation-window (``num_ctx``) handling.

``context_limit`` used to be a second, persisted budget (default 4096) sitting
next to ``num_ctx`` (32768 from config.yaml). Nothing ever updated it when the
model window was changed, so the payload was cut to ~4k tokens: the role and
persona (which live in the system prompt) plus the opening scene were dropped
and the model drifted out of character.

The window is now derived from ``num_ctx`` with an 8k floor, is never
persisted, ``.context`` refuses anything below the floor, and truncation
reserves room for the reply (and never starts a window on an assistant turn).

Run:  python testing/test_context_window.py
"""

import asyncio
import sys
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.handlers as handlers  # noqa: E402
from system import config  # noqa: E402
from system.bot_instance import (  # noqa: E402
    BotInstance,
    apply_status_dict,
    get_bot_status_dict,
)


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


class FakeUser:
    id = 12345


class FakeUpdate:
    effective_user = FakeUser()
    message = None


def new_bot(role="Test_Role"):
    bot = BotInstance("testbot", "token")
    bot.current_role = role
    bot.generation_options["num_ctx"] = config.DEFAULT_CONTEXT_TOKENS
    return bot


def test_window_derives_from_num_ctx():
    print("\nthe window is derived from num_ctx")
    bot = new_bot()
    check("window starts at the configured num_ctx",
          bot.context_limit == config.DEFAULT_CONTEXT_TOKENS, str(bot.context_limit))
    check("window is never below the floor",
          bot.context_limit >= config.MIN_CONTEXT_TOKENS, str(bot.context_limit))
    check("configured window is at least 8k",
          config.DEFAULT_CONTEXT_TOKENS >= 8192, str(config.DEFAULT_CONTEXT_TOKENS))

    bot.generation_options["num_ctx"] = 16384
    check("window follows num_ctx", bot.context_limit == 16384, str(bot.context_limit))

    bot.generation_options["num_ctx"] = 4096
    check("window floors a too-small num_ctx",
          bot.context_limit == config.MIN_CONTEXT_TOKENS, str(bot.context_limit))


def test_legacy_assignment_moves_num_ctx():
    print("\nlegacy `bot.context_limit = n` assignments still work")
    bot = new_bot()
    bot.context_limit = 12000
    check("legacy assignment sets num_ctx",
          bot.generation_options["num_ctx"] == 12000, str(bot.generation_options))
    check("legacy assignment is readable back",
          bot.context_limit == 12000, str(bot.context_limit))
    bot.context_limit = 4096
    check("legacy assignment clamps to the floor",
          bot.generation_options["num_ctx"] == config.MIN_CONTEXT_TOKENS,
          str(bot.generation_options))


def test_legacy_status_is_ignored():
    print("\nlegacy status files cannot shrink the window")
    bot = new_bot()
    apply_status_dict(bot, {"context_limit": 4096, "num_ctx": 32768})
    check("num_ctx wins over a stale context_limit",
          bot.context_limit == 32768, str(bot.context_limit))
    check("context_limit is not turned into a stored attribute",
          "context_limit" not in bot.__dict__, str(sorted(bot.__dict__)))

    legacy_only = new_bot()
    apply_status_dict(legacy_only, {"context_limit": 4096})
    check("a 4k-only status file falls back to the configured window",
          legacy_only.context_limit == config.DEFAULT_CONTEXT_TOKENS,
          str(legacy_only.context_limit))


def test_window_is_not_persisted():
    print("\nthe window is stored once (num_ctx), never as context_limit")
    bot = new_bot()
    status = get_bot_status_dict(bot)
    check("status has no context_limit", "context_limit" not in status, str(sorted(status)))
    check("status keeps num_ctx",
          status.get("num_ctx") == config.DEFAULT_CONTEXT_TOKENS, str(status.get("num_ctx")))

    session = bot.get_session_data()
    meta = session.get("metadata", session)
    check("session metadata has no context_limit",
          "context_limit" not in meta, str(sorted(meta)))
    check("session metadata keeps num_ctx",
          meta.get("num_ctx") == config.DEFAULT_CONTEXT_TOKENS, str(meta.get("num_ctx")))


def test_truncation_reserves_reply_room():
    print("\ntruncation reserves the reply headroom")
    history = [
        {"role": "user", "content": "u" * 4000, "is_command": False},
        {"role": "assistant", "content": "a" * 4000, "is_command": False},
        {"role": "user", "content": "u" * 4000, "is_command": False},
    ]  # ~1000 tokens each
    kept = handlers.truncate_history_by_tokens(history, 1000, 5000, reserve_tokens=3000)
    check("reserve shrinks what fits",
          len(kept) == 1 and kept[-1] is history[-1], str([m["role"] for m in kept]))
    without_reserve = handlers.truncate_history_by_tokens(history, 1000, 5000)
    check("without the reserve more history fits", len(without_reserve) == 3,
          str(len(without_reserve)))


def test_truncated_window_starts_on_user_turn():
    print("\na truncated window never starts on an assistant turn")
    history = [
        {"role": "user", "content": "u" * 400},
        {"role": "assistant", "content": "a" * 400},
        {"role": "user", "content": "u" * 4000},
        {"role": "assistant", "content": "a" * 4000},
        {"role": "user", "content": "u" * 400},
    ]
    tight = handlers.truncate_history_by_tokens(history, 0, 1300)
    check("orphaned assistant turn is dropped", tight[0]["role"] == "user",
          str([m["role"] for m in tight]))
    check("latest user turn is preserved", tight[-1] is history[-1])

    roomy = handlers.truncate_history_by_tokens(history, 0, 2200)
    check("window extends back to the user turn",
          [m["role"] for m in roomy] == ["user", "assistant", "user"],
          str([m["role"] for m in roomy]))


def run_context_command(bot, args):
    captured = []

    async def fake_reply_and_log(update, text, is_command=True, bot=None):
        captured.append(text)

    async def fake_reply_transient(update, context, text, *a, **k):
        captured.append(text)

    ctx = types.SimpleNamespace(args=args)
    with mock.patch.object(handlers, "get_telegram_user_id", return_value=12345), \
         mock.patch.object(handlers, "get_bot", return_value=bot), \
         mock.patch.object(handlers, "reply_and_log", fake_reply_and_log), \
         mock.patch.object(handlers, "reply_transient", fake_reply_transient), \
         mock.patch.object(bot, "save_active_context_and_status", lambda: None), \
         mock.patch.object(bot, "refresh_system_prompt", lambda: None):
        asyncio.run(handlers.context_command(FakeUpdate(), ctx))
    return "\n".join(captured)


def test_context_command_floor():
    print("\n`.context` enforces the 8k floor")
    bot = new_bot()
    before = bot.generation_options["num_ctx"]
    text = run_context_command(bot, ["4k"])
    check("4k is rejected", "Minimum context window" in text, text)
    check("rejected value changes nothing",
          bot.generation_options["num_ctx"] == before, str(bot.generation_options["num_ctx"]))

    text = run_context_command(bot, ["8k"])
    check("8k is accepted",
          bot.generation_options["num_ctx"] == 8192, str(bot.generation_options["num_ctx"]))
    check("acceptance is reported", "set to" in text, text)

    text = run_context_command(bot, [])
    check("status shows the window", "8192" in text, text)


def run():
    test_window_derives_from_num_ctx()
    test_legacy_assignment_moves_num_ctx()
    test_legacy_status_is_ignored()
    test_window_is_not_persisted()
    test_truncation_reserves_reply_room()
    test_truncated_window_starts_on_user_turn()
    test_context_command_floor()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    return FAIL == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)

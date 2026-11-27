"""
Prints the rendered `.status` output for chat and story modes so the layout and
mode-aware filtering can be checked by eye.

Run:  python testing/verify_status_layout.py
"""

import asyncio
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import system.handlers as handlers_mod
from system.bot_instance import BotInstance


class FakeUser:
    id = 12345


class FakeMessage:
    async def reply_text(self, *args, **kwargs):
        return None


class FakeUpdate:
    effective_user = FakeUser()
    message = FakeMessage()


def build_bot(mode):
    bot = BotInstance("testbot", "token")
    bot.current_mode = mode
    bot.current_role = "Eli_2"
    bot.current_persona = "mikie_t_gentle_giant"
    bot.current_provider = "gemini"
    bot.current_model = "gemini-3.5-flash-lite"
    bot.voice_mode = True
    bot.voice_name = "en-GB-SoniaNeural"
    bot.voice_speed = 1.0
    bot.lazy_mode = False
    bot.trace_mode = False
    bot.context_limit = 4096
    bot.response_length = 100
    bot.active_characters = ["dax_gunderson"]
    bot.active_scenes = ["rooftop"]
    return bot


def render(mode):
    captured = {}

    async def fake_reply(update, text, is_command=True, bot=None):
        captured["text"] = text

    bot = build_bot(mode)
    with mock.patch.object(handlers_mod, "get_telegram_user_id", return_value=12345), \
         mock.patch.object(handlers_mod, "get_bot", return_value=bot), \
         mock.patch.object(handlers_mod, "reply_and_log", side_effect=fake_reply), \
         mock.patch.object(handlers_mod, "build_full_system_prompt", return_value="system prompt"):
        asyncio.run(handlers_mod.status_command(FakeUpdate(), None))
    return captured["text"]


def main():
    for mode in ("chat", "story"):
        print(f"==== {mode} mode ====")
        print(render(mode))
        print()


if __name__ == "__main__":
    main()

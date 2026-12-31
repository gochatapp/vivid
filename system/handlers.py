"""
Telegram command handlers for Vivid Chat.
Adapted from original vivid.py for modular system structure.
"""

import asyncio
import sys
import time
import json
import os
import io
import urllib.request
import urllib.parse
import zipfile
import tempfile
import shutil
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from telegram import Update, InputFile
from telegram.ext import Application, PrefixHandler, MessageHandler, filters, ContextTypes

from .config import (
    BASE_DIR,
    CHAT_CONTEXT_DIR,
    CHAT_CONFIG_DIR,
    CHAT_SESSIONS_DIR,
    CHAT_ROLES_DIR,
    ROLES_DIR,
    CHAT_PERSONAS_DIR,
    STORIES_DIR,
    SETTINGS_DIR,
    CONTEXT_DIR,
    ROLE_IMAGES_DIR,
    CONTEXT_LIMIT,
    MIN_CONTEXT_TOKENS,
    DEFAULT_CONTEXT_TOKENS,
    clamp_context_tokens,
    GENERATION_OPTIONS,
    AI_PROVIDERS,
    providers,
    provider_display_info,
    get_telegram_user_id,
    VIVID_PREFIX,
    CONFIG,
    BOT_INSTANCES,
    BOT_INSTANCES_BY_ID,
    BOT_INSTANCES_BY_TOKEN,
    get_bot,
    get_current_default_bot,
)
from .content import (
    get_role_content,
    get_role_rating,
    get_persona_content,
    get_story_characters_dir,
    get_story_elements_dir,
    get_character_content,
    get_element_content,
    get_scene_content,
    get_opening_scene,
)
from .chat_files import find_chat_role_file, get_chat_persona_files, get_chat_role_files
from .thumbnails import (
    SMALL_IMAGE_MAX_DIM,
    VERY_SMALL_IMAGE_MAX_DIM,
    make_small_image,
)
from . import bio_link
from .system_prompt import build_system_prompt_for_bot
from .bot_instance import (
    BotInstance,
    format_context_text,
    parse_context_text,
    get_bot_status_dict,
    apply_status_dict,
    save_to_json,
    load_from_json,
    generate_response,
    reply_and_log,
    reply_transient,
    send_with_fallback,
)
from .tracker import BotUsageTracker, tracker
from .voices import (
    describe_speed,
    describe_voice,
    group_voices,
    load_voices,
    parse_speed,
    resolve_voice,
)


def escape_markdown(text: str) -> str:
    escape_chars = r'_*[]()~`>#+-=|{}.!'
    return ''.join(f'\\{c}' if c in escape_chars else c for c in text)


def format_role_display(role_name: str) -> str:
    if '!' in role_name:
        role_name = role_name.split('!')[0]
    role_name = role_name.replace('_', ' ')
    return role_name.title()


def format_story_display(story_name: str) -> str:
    if '!' in story_name:
        story_name = story_name.split('!')[0]
    story_name = story_name.replace('_', ' ')
    return story_name.title()


def backup_note(bot) -> str:
    """Returns a short 'backup saved' note for the last switch, or an empty string."""
    path = getattr(bot, "last_backup_path", None)
    if not path:
        return ""
    return f"\n💾 Backup: `{path.name}`"


def estimate_tokens(text: str) -> int:
    """Rough token estimate: ~4 characters per token for English text.
    This is a heuristic since we don't require tiktoken as a dependency.
    For code, non-English, or whitespace-heavy text, actual tokens may vary.
    """
    if not text:
        return 0
    return max(1, len(text) // 4)


async def send_typing_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sends a typing indicator when the current context supports it.

    The web command endpoint uses a lightweight mock context without a
    ``bot`` attribute, so shared summary handlers must not assume Telegram's
    full context object is present.
    """
    try:
        chat = getattr(update, "effective_chat", None)
        bot_api = getattr(context, "bot", None)
        if chat is not None and bot_api is not None:
            await bot_api.send_chat_action(chat_id=chat.id, action="typing")
    except Exception:
        pass


def build_full_system_prompt(bot: 'BotInstance') -> str:
    """Build the complete system prompt including role, persona, characters, and scenes.

    Delegates to ``system_prompt.build_system_prompt`` so the role and persona
    always come first (identity -> role -> story -> ... -> user persona ->
    closing reminder) and the rolling history is appended after them.
    """
    return build_system_prompt_for_bot(bot)


OUTPUT_RESERVE_TOKENS = 4096


def reply_token_reserve(bot) -> int:
    """Tokens held back from the window so the model has room to answer."""
    try:
        length = int(getattr(bot, "response_length", 0) or 0)
    except (TypeError, ValueError):
        length = 0
    if length > 0:
        return max(512, min(8192, int(length * 1.4)))
    return OUTPUT_RESERVE_TOKENS


def _start_on_user_turn(result, history, available, tokens_used):
    """Moves a truncated window back to a user turn, or drops the orphan turns.

    A payload whose first conversational message is an ``assistant`` turn reads
    as a prefill/continuation to the model: it keeps writing in that voice
    instead of answering as the role. Extending back one turn keeps the natural
    user -> assistant exchange intact; otherwise the orphan turns are dropped.
    """
    if not result:
        return result
    first_index = next((i for i, msg in enumerate(history) if msg is result[0]), 0)
    while first_index > 0 and result[0].get("role") != "user":
        candidate = history[first_index - 1]
        candidate_tokens = estimate_tokens(candidate.get("content", ""))
        if tokens_used + candidate_tokens > available:
            break
        result.insert(0, candidate)
        tokens_used += candidate_tokens
        first_index -= 1
    while len(result) > 1 and result[0].get("role") != "user":
        result.pop(0)
    return result


def truncate_history_by_tokens(history: List[Dict[str, Any]], system_tokens: int, budget: int,
                               reserve_tokens: int = 0) -> List[Dict[str, Any]]:
    """Truncate conversation history to fit within token budget.

    Keeps the system prompt implicitly (not in history), walks backward from
    most recent messages, always preserves the latest user message, and never
    returns a window that starts on an assistant turn.
    """
    if not history:
        return []

    # Reserve tokens for the system prompt plus the response headroom
    available = budget - system_tokens - max(0, reserve_tokens)
    if available <= 0:
        # Budget too small for even system prompt; return just latest user msg
        for msg in reversed(history):
            if msg.get("role") == "user":
                return [msg]
        return [history[-1]] if history else []

    result = []
    tokens_used = 0

    # Walk backward through history
    for msg in reversed(history):
        content = msg.get("content", "")
        msg_tokens = estimate_tokens(content)

        if tokens_used + msg_tokens > available:
            # Stop here, but ensure we keep at least the latest user message
            if not result:
                return [history[-1]]
            break

        result.insert(0, msg)
        tokens_used += msg_tokens

    # Ensure latest user message is always included
    if result and result[-1].get("role") != "user":
        # Find latest user message
        for msg in reversed(history):
            if msg.get("role") == "user":
                if msg not in result:
                    result.append(msg)
                break

    if len(result) < len(history):
        result = _start_on_user_turn(result, history, available, tokens_used)

    return result


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays the available bot commands to the user."""
    if update.effective_user.id != get_telegram_user_id():
        print(f"🚫 Help command rejected: user {update.effective_user.id} != config {get_telegram_user_id()}")
        return

    help_text = (
        "🤖 *Vivid commands*\n"
        "Commands start with a dot. Use the shown arguments where needed.\n\n"
        "*Help and roles*\n"
        "• `.help` / `.h` - Show this command list\n"
        "• `.role` / `.r` - List roles (each marked SFW or NSFW); `.role N` switches role\n"
        f"• `.role i` / `.role image` / `.r i` / `.r image` - List all roles with their images (add `s`/`small` for {SMALL_IMAGE_MAX_DIM}px, e.g. `.r i s`, or `vs` for {VERY_SMALL_IMAGE_MAX_DIM}px, e.g. `.r i vs`)\n"
        "• `.reload` - Reload current role; `.image` - Show role/persona images (chat) or story/character images (story)\n"
        "• `.summary r [N]` / `.summary role [N]` - Summarize the current role (aliases: `.rs [N]` / `.rolesummary [N]`)\n"
        "• `.summary char [N]` / `.summary chars [N]` / `.summary character [N]` / `.summary characters [N]` / `.summary all [N]` - Summarize the story characters (story) or the role and persona (chat)\n"
        "• `.roles` - List all available roles (chat mode only)\n"
        "• `.bio r|role [N|NAME]` / `.bio p|persona [N|NAME]` - Open the gist record for a role or persona (defaults to the current one)\n"
        "• `.open` - Load opening scene for current role into the conversation (spoken as a voice note when voice mode is on)\n\n"
        "• `.web` - Show the Vivid web dashboard link\n\n"
        "*Personas (user identity)*\n"
        "• `.persona` / `.per` - List personas; `.persona N` switches persona\n"
        f"• `.persona i` / `.persona image` - List all personas with their images (add `s`/`small` for {SMALL_IMAGE_MAX_DIM}px, e.g. `.persona i s`, or `vs` for {VERY_SMALL_IMAGE_MAX_DIM}px, e.g. `.persona i vs`)\n"
        "• `.persona clear` - Clear current persona\n"
        "• `.summary per [N]` / `.summary persona [N]` - Summarize the active persona\n\n"
        "*Providers and models*\n"
        "• `.provider` / `.p` - List providers; `.provider N` switches provider\n"
        "• `.model` / `.m` - List models; `.model N` switches model\n"
        "• `.mf [NAME|n|next|prev]` / `.modelsfiltered` - Filter/select models on any provider\n"
        "• `.think` - Toggle think mode\n"
        "• `.context [Nk]` / `.c` - Show/set the model context window (min `8k`), e.g. `16k`\n\n"
        "*Stories*\n"
        "• `.story select` - List stories; `.story select NAME|N` activates one\n"
        "• `.stories` / `.st` - List stories (story mode only); `.st [N]` selects story\n"
        "• `.stories image` / `.stories i` - Show story thumbnails\n"
        "• `.char` - List characters; `.char [N|NAME] [on|off]` toggles one\n"
        "• `.char all off` - Deactivate all characters\n"
        "• `.char edit N`; `.char save NAME TEXT`\n"
        "• `.element` / `.el` - List story elements\n"
        "• `.element [N|NAME] [on|off]`; `.element all off`\n"
        "• `.element edit N`; `.element save NAME TEXT`\n"
        "• `.install GIST_ID_OR_URL` - Install a story gist\n"
        "• `.install role GIST_ID_OR_URL` - Install a character (or role) gist as a role\n"
        "• `.install persona GIST_ID_OR_URL` - Install a character (or persona) gist as a persona\n\n"
        "*Chats and history*\n"
        "• `.clear` - Clear conversation memory; backs up the chat or story first\n"
        "• `.clean` / `.cl` - Clear memory, back it up, and remove chat messages\n"
        "• `.mode [chat|story]` / `.mo` - Show or change mode\n"
        f"• `.recap [N]` / `.summary chat [N]` / `.summary conversation [N]` - Summarize recent conversation (token-limited), with optional prompt N\n"
        "• `.ask QUESTION` - Ask about conversation history\n"
        "• `.last [N]` - Show recent messages (3 by default)\n"
        "• `.length [N]` / `.len [N]` / `.l [N]` - Set target response length (~N words); `.length clear` resets\n"
        "• `.del` - Delete last exchange; `.resend <n>` / `.retry <n>` - Retry last user message (up to 4 tries, n seconds apart)\n\n"
        "*Settings and status*\n"
        "• `.status` / `.s` - Show current settings\n"
        "• `.verbose` / `.v` - Toggle response details\n"
        "• `.trace [on|off]` - Toggle request tracing\n"
        "• `.lazy` / `.lz` - Toggle commands without the dot\n"
        "• `.spicy [1-5]` - Set spice level: 🌶️ / 🌶️🌶️ / 🌶️🌶️🌶️ / 🌶️🌶️🌶️🌶️ / 🌶️🌶️🌶️🌶️🌶️\n\n"
        "*Voice (text to speech)*\n"
        "• `.voice` / `.voice on|off` - Toggle spoken replies\n"
        "• `.voice [1-10]` - Set speed: `1` = normal, `2` = 1.2x, `9`+ = 1.9x; decimals like `1.5` work\n"
        "• `.punct [on|off]` / `.punctuation` - Keep punctuation in spoken text (`off` strips it)\n"
        "• `.nar` / `.narrator` - List voices with numbers, current voice and speed\n"
        "• `.nar [n|name]` - Select a voice, e.g. `.nar 3` or `.nar sonia`\n"
        "• `.voice gen` - Speak the last assistant message as a voice note\n"
    )
    await reply_and_log(update, help_text)


async def p_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await provider_command(update, context)


async def provider_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Main entry point for .provider command.
    Lists providers if no args, otherwise switches provider.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    if not context.args:
        await list_providers(update, context)
    else:
        await switch_provider(update, context)


async def m_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await model_command(update, context)


async def list_providers(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lists all configured providers."""
    bot = get_bot(context, update)
    text = f"🌐 **AI Providers (Bot: {bot.name})**\n\n"
    idx = 1

    for p in AI_PROVIDERS:
        active = "✅" if p == bot.current_provider else ""
        desc = provider_display_info.get(p, p)
        text += f"{idx}. `{desc}` {active}\n"
        idx += 1
    await reply_and_log(update, text, bot=bot)


async def switch_provider(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Switches the active provider for this bot based on list index."""
    bot = get_bot(context, update)
    try:
        index = int(context.args[0]) - 1
        bot.current_provider = AI_PROVIDERS[index]
        bot.save_active_context_and_status()
        display = provider_display_info.get(bot.current_provider, bot.current_provider)
        await reply_transient(update, context, f"🚀 Using: `{display}`")
    except:
        await reply_and_log(update, "❌ Usage: `.provider [n]`", bot=bot)


async def list_models(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Lists models available on the currently selected provider for this bot.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    provider = providers.get(bot.current_provider)
    if not provider:
        provider_name = escape_markdown(bot.current_provider)
        await reply_and_log(update, f"⚠️ Provider '{provider_name}' not found.", bot=bot)
        return

    try:
        models = await provider.list_models()
        if not models:
            await reply_and_log(update, "📭 No models found.", bot=bot)
            return

        bot.cached_models = models
        models.sort()

        model_list = []
        for i, m in enumerate(models):
            active = " ✅" if m == bot.current_model else ""
            model_list.append(f"{i+1}) `{m}`{active}")

        display = provider.get_display_name()
        text = f"🤖 **`{display}` Models (Bot: {bot.name}):**\n" + "\n".join(model_list)
        await reply_and_log(update, text, bot=bot)
    except Exception as e:
        display = provider.get_display_name()
        await reply_and_log(update, f"❌ Failed to reach {display}: {e}", bot=bot)


async def model_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Main entry point for .model command.
    Lists models if no args, otherwise switches model by index or sub-command.
    """
    if not context.args:
        await list_models(update, context)
    else:
        await switch_model(update, context)


async def switch_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles model switching:
    - Switches model by number (.model 3)
    """
    bot = get_bot(context, update)
    provider = providers.get(bot.current_provider)
    if not provider:
        provider_name = escape_markdown(bot.current_provider)
        await reply_and_log(update, f"⚠️ Provider '{provider_name}' not found.", bot=bot)
        return

    sub_cmd = context.args[0].lower()

    # Switch by number (.model 3)
    try:
        index = int(sub_cmd) - 1
        if not bot.cached_models:
            models = await provider.list_models()
            models.sort()
            bot.cached_models = models

        bot.current_model = bot.cached_models[index]
        bot.save_active_context_and_status()
        await reply_transient(update, context, f"🧠 Switched to: `{bot.current_model}`")
    except:
        await reply_and_log(update, "❌ Invalid command or index. Use `.model` for options.", bot=bot)


async def reload_role_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Reloads the current role's system prompt from disk without clearing
    user/assistant history (unless history is empty).
    Also reapplies the current persona if one is active.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    # Rebuild through the shared builder so a reload keeps the same order as the
    # sent payload: identity -> ROLE -> ... -> USER PERSONA -> closing reminder.
    new_content = build_full_system_prompt(bot)

    if bot.chat_history:
        bot.chat_history[0] = {"role": "system", "content": new_content, "msg_ids": [], "is_command": False}
        display_name = format_role_display(bot.current_role)
        await reply_transient(update, context, f"🔄 Role `{display_name}` reloaded.")
    else:
        bot.chat_history = [{"role": "system", "content": new_content, "msg_ids": [], "is_command": False}]
        display_name = format_role_display(bot.current_role)
        await reply_transient(update, context, f"✨ Role `{display_name}` reloaded.")


async def r_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Alias for role_command."""
    await role_command(update, context)


async def role_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Lists available roles or switches to a new one.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    # Exclude +opening_scene.md sidecars (and legacy .txt ones) from the role
    # listing so they never show up as separate roles.
    role_files = get_chat_role_files(CHAT_ROLES_DIR)

    if not context.args:
        text = f"🎭 **Available Roles (Bot: {bot.name}):**\n"
        for i, f in enumerate(role_files):
            r_stem = f.stem
            is_active = (r_stem == bot.current_role)
            owner = tracker.get_chat_owner(r_stem)
            if is_active:
                indicator = " ✅"
            elif owner and owner != bot.name:
                indicator = f" 🔒 (in use by {owner})"
            else:
                indicator = ""
            display_name = format_role_display(r_stem)
            text += f"{i+1}. `{display_name}`{indicator} — {get_role_rating(f)}\n"
        await reply_and_log(update, text, bot=bot)
        return

    # Handle .role i - list all roles with their images (same as .role image)
    if context.args[0].lower() in ["i", "image"]:
        await list_roles_with_images(update, context, max_dim=small_image_max_dim(context.args))
        return

    try:
        idx = int(context.args[0]) - 1
        selected_file = role_files[idx]
        target_role = selected_file.stem

        success, err = await bot.switch_role(target_role)
        if not success:
            await reply_and_log(update, f"❌ {err}", bot=bot)
            return

        display_name = format_role_display(bot.current_role)
        await reply_transient(update, context, f"✅ Switched to `{display_name}` — {get_role_rating(selected_file)}.{backup_note(bot)}")
        await show_role_image(update, context, bot.current_role)
    except:
        await reply_and_log(update, "❌ Use `.role [number]`", bot=bot)


SMALL_IMAGE_FLAGS = ("s", "small")
VERY_SMALL_IMAGE_FLAGS = ("vs", "verysmall")


def small_image_max_dim(args) -> Optional[int]:
    """Target longest side for `.r i s` / `.r i small` / `.r i vs`; None for full size."""
    if len(args) < 2:
        return None
    flag = str(args[1]).lower()
    if flag in VERY_SMALL_IMAGE_FLAGS:
        return VERY_SMALL_IMAGE_MAX_DIM
    if flag in SMALL_IMAGE_FLAGS:
        return SMALL_IMAGE_MAX_DIM
    return None


def wants_small_images(args) -> bool:
    """True when `.r i s` / `.r i small` / `.r i vs` (or `.persona ...`) asked for smaller images."""
    return small_image_max_dim(args) is not None


async def send_small_image(message, media_path: Path, caption: Optional[str] = None,
                           max_dim: int = SMALL_IMAGE_MAX_DIM) -> bool:
    """Sends a downscaled copy of an image as a photo. Returns False if it cannot be shrunk."""
    small = make_small_image(media_path, max_dim=max_dim)
    if not small:
        return False
    data, filename = small
    try:
        await message.reply_photo(
            photo=InputFile(io.BytesIO(data), filename=filename),
            caption=caption,
        )
        return True
    except Exception as e:
        print(f"⚠️ Failed to send small image {media_path.name}: {e}")
        return False


async def show_role_image(update: Update, context: ContextTypes.DEFAULT_TYPE, role_name: str,
                          max_dim: Optional[int] = None):
    """Display the image associated with a role, if it exists.

    Passing ``max_dim`` sends a downscaled copy (`.r i s` / `.r i vs`).
    """
    bot = get_bot(context, update)
    # In small mode prefer still images that can be shrunk over an MP4.
    extensions = [".jpg", ".jpeg", ".png", ".webp", ".mp4"] if max_dim else [".jpg", ".jpeg", ".png", ".mp4", ".webp"]
    for ext in extensions:
        media_path = ROLE_IMAGES_DIR / f"{role_name}{ext}"
        if media_path.exists():
            try:
                if max_dim and await send_small_image(update.message, media_path, max_dim=max_dim):
                    return
                with open(media_path, 'rb') as media:
                    if ext == ".mp4":
                        await update.message.reply_video(video=media)
                    else:
                        await update.message.reply_photo(photo=media)
                return
            except Exception as e:
                print(f"⚠️ Failed to send role image: {e}")
    display_name = format_role_display(role_name)
    await reply_and_log(update, f"🖼️ No image found for role `{display_name}`.", bot=bot)


async def show_persona_image(update: Update, context: ContextTypes.DEFAULT_TYPE, persona_name: str,
                             max_dim: Optional[int] = None):
    """Display the image associated with a persona, if it exists.

    Passing ``max_dim`` sends a downscaled copy (`.persona i s` / `.persona i vs`).
    """
    bot = get_bot(context, update)
    # Animated WebP portraits are included so `.persona` finds them too.
    for ext in [".jpg", ".jpeg", ".png", ".webp"]:
        img_path = CHAT_PERSONAS_DIR / f"{persona_name}{ext}"
        if img_path.exists():
            try:
                if max_dim and await send_small_image(update.message, img_path, max_dim=max_dim):
                    return
                with open(img_path, 'rb') as photo:
                    await update.message.reply_photo(photo=photo)
                return
            except Exception as e:
                print(f"⚠️ Failed to send persona image: {e}")
    # No image found
    display_name = format_role_display(persona_name)
    await reply_and_log(update, f"🖼️ No image found for persona `{display_name}`.", bot=bot)


async def list_personas_with_images(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                    max_dim: Optional[int] = None):
    """Lists all personas with their images - name then image for each."""
    bot = get_bot(context, update)
    persona_files = get_chat_persona_files(CHAT_PERSONAS_DIR)

    if not persona_files:
        await reply_and_log(update, "📭 No personas found in chats/personas/", bot=bot)
        return

    await reply_and_log(update, f"👤 **Available Personas (Bot: {bot.name}):**", bot=bot)

    for i, f in enumerate(persona_files):
        p_stem = f.stem
        is_active = (p_stem == bot.current_persona)
        display_name = format_role_display(p_stem)
        indicator = "✅" if is_active else ""

        # Send the persona name/number
        await reply_and_log(update, f"{i+1}. `{display_name}` {indicator}", bot=bot)

        # Send the image immediately after
        await show_persona_image(update, context, p_stem, max_dim=max_dim)


async def persona_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
Lists available personas or switches to a new one.
Usage:
  .persona              - List all personas
  .persona [number]     - Switch to persona by number
  .persona i / image    - List personas with images
"""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    persona_files = get_chat_persona_files(CHAT_PERSONAS_DIR)

    if not context.args:
        text = f"👤 **Available Personas (Bot: {bot.name}):**\n"
        for i, f in enumerate(persona_files):
            p_stem = f.stem
            is_active = (p_stem == bot.current_persona)
            display_name = format_role_display(p_stem)
            indicator = "✅" if is_active else ""
            text += f"{i+1}. `{display_name}` {indicator}\n"
        if not persona_files:
            text += "\nNo personas found. Create .txt or .md files in chats/personas/"
        await reply_and_log(update, text, bot=bot)
        return

    # Handle .persona i / image - show personas with images
    if context.args[0].lower() in ["i", "image"]:
        await list_personas_with_images(update, context, max_dim=small_image_max_dim(context.args))
        return

    # Handle .persona clear - clear current persona
    if context.args[0].lower() in ["clear", "none", "reset"]:
        success, err = await bot.switch_persona("")
        if success:
            await reply_transient(update, context, "✅ Persona cleared.")
        else:
            await reply_and_log(update, f"❌ {err}", bot=bot)
        return

    try:
        idx = int(context.args[0]) - 1
        selected_file = persona_files[idx]
        target_persona = selected_file.stem

        success, err = await bot.switch_persona(target_persona)
        if not success:
            await reply_and_log(update, f"❌ {err}", bot=bot)
            return

        display_name = format_role_display(bot.current_persona)
        await reply_transient(update, context, f"✅ Switched to persona `{display_name}`.{backup_note(bot)}")
        await show_persona_image(update, context, bot.current_persona)
    except:
        await reply_and_log(update, "❌ Use `.persona [number]`, `.persona i`, or `.persona clear`", bot=bot)


async def list_roles_with_images(update: Update, context: ContextTypes.DEFAULT_TYPE,
                                 max_dim: Optional[int] = None):
    """List all available roles with their images (each role name shown with its image as caption).

    Passing ``max_dim`` sends downscaled copies (`.r i s` / `.r i vs`).
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    role_files = get_chat_role_files(CHAT_ROLES_DIR)

    if not role_files:
        await reply_and_log(update, "📭 No roles found.", bot=bot)
        return

    # In small mode prefer still images that can be shrunk over an MP4.
    extensions = [".jpg", ".jpeg", ".png", ".webp", ".mp4"] if max_dim else [".jpg", ".jpeg", ".png", ".mp4", ".webp"]

    # Send each role with its image as caption (no separate text list)
    for i, f in enumerate(role_files):
        display_name = format_role_display(f.stem)
        active = "✅ " if f.stem == bot.current_role else ""
        caption = f"{i+1}. {active}`{display_name}` — {get_role_rating(f)}"

        # Check for image
        image_found = False
        for ext in extensions:
            media_path = ROLE_IMAGES_DIR / f"{f.stem}{ext}"
            if media_path.exists():
                try:
                    if max_dim and await send_small_image(update.message, media_path, caption, max_dim=max_dim):
                        image_found = True
                        break
                    with open(media_path, 'rb') as media:
                        if ext == ".mp4":
                            await update.message.reply_video(video=media, caption=caption)
                        else:
                            await update.message.reply_photo(photo=media, caption=caption)
                    image_found = True
                    break
                except Exception as e:
                    print(f"⚠️ Failed to send role image for {f.stem}: {e}")

        if not image_found:
            await reply_and_log(update, f"🖼️ {caption} — *No image*", bot=bot)


# Image extensions in priority order (matches `.stories image` thumbnails).
IMAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".webp"]
# Media extensions add MP4 last, so a static image always wins for characters.
MEDIA_EXTENSIONS = IMAGE_EXTENSIONS + [".mp4"]


async def send_media_file(message, media_path: Path, caption: Optional[str] = None) -> bool:
    """Sends an image/video file as a photo or video. Returns True on success."""
    try:
        with open(media_path, 'rb') as media:
            if media_path.suffix.lower() == ".mp4":
                await message.reply_video(video=media, caption=caption)
            else:
                await message.reply_photo(photo=media, caption=caption)
        return True
    except Exception as e:
        print(f"⚠️ Failed to send media {media_path.name}: {e}")
        return False


def find_story_image(story_name: str) -> Optional[Path]:
    """Returns a story's cover image (`thumb.*`, else the first file in `images/`)."""
    story_dir = STORIES_DIR / story_name
    for ext in IMAGE_EXTENSIONS:
        thumb = story_dir / f"thumb{ext}"
        if thumb.exists():
            return thumb
    images_dir = story_dir / "images"
    if images_dir.exists():
        for ext in IMAGE_EXTENSIONS:
            matches = sorted(images_dir.glob(f"*{ext}"))
            if matches:
                return matches[0]
    return None


def find_character_images(story_name: str) -> List[Path]:
    """Returns one image per character in a story (static image preferred over MP4)."""
    chars_dir = get_story_characters_dir(story_name)
    if not chars_dir or not chars_dir.exists():
        return []
    stems = sorted({f.stem for f in chars_dir.iterdir() if f.suffix.lower() in MEDIA_EXTENSIONS})
    images = []
    for stem in stems:
        for ext in MEDIA_EXTENSIONS:
            candidate = chars_dir / f"{stem}{ext}"
            if candidate.exists():
                images.append(candidate)
                break
    return images


async def show_story_image(update: Update, context: ContextTypes.DEFAULT_TYPE, story_name: str) -> bool:
    """Displays a story's cover image. Returns True if an image was sent."""
    img_path = find_story_image(story_name)
    if not img_path:
        return False
    caption = f"📖 `{format_story_display(story_name)}`"
    return await send_media_file(update.message, img_path, caption)


async def show_character_images(update: Update, context: ContextTypes.DEFAULT_TYPE, story_name: str) -> int:
    """Displays every character image for a story. Returns the number sent."""
    bot = get_bot(context, update)
    sent = 0
    for img_path in find_character_images(story_name):
        name = img_path.stem
        active = "✅ " if name in bot.active_characters else ""
        caption = f"👥 {active}`{format_role_display(name)}`"
        if await send_media_file(update.message, img_path, caption):
            sent += 1
    return sent


async def show_story_images(update: Update, context: ContextTypes.DEFAULT_TYPE, story_name: str):
    """Shows a story's cover image plus its character images (used by `.image`)."""
    bot = get_bot(context, update)
    display_name = format_story_display(story_name)

    story_sent = await show_story_image(update, context, story_name)
    characters_sent = await show_character_images(update, context, story_name)

    if not story_sent and not characters_sent:
        await reply_and_log(update, f"🖼️ No images found for story `{display_name}`.", bot=bot)


async def image_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Shows images for the current context:
    - Chat mode: the current role image and persona image
    - Story mode: the active story image and its character images
    Usage: .image
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)

    if bot.current_mode == "story":
        if not bot.active_story:
            await reply_and_log(update, "❌ No active story. Use `.story select <name>` first.", bot=bot)
            return
        await show_story_images(update, context, bot.active_story)
        return

    await show_role_image(update, context, bot.current_role)
    display_name = format_role_display(bot.current_role)
    await reply_and_log(update, f"🎭 Role: `{display_name}`", bot=bot)
    if bot.current_persona:
        await show_persona_image(update, context, bot.current_persona)
        persona_display = format_role_display(bot.current_persona)
        await reply_and_log(update, f"👤 Persona: `{persona_display}`", bot=bot)


async def clear_actions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles memory clearing actions: .clear, .clean, and .cl.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    words = update.message.text.lower().split() if update.message.text else []
    first_word = words[0] if words else ""
    if first_word == "." and len(words) > 1:
        first_word = f".{words[1]}"
    is_clean = first_word in [".clean", ".cl", "clean", "cl"]

    # Preserve the conversation before wiping it from memory and disk.
    backup_path = bot.backup_current_history(reason="clear")

    if is_clean:
        chat_id = update.effective_chat.id
        # Physically delete messages from Telegram UI (Bottom-to-Top)
        for msg in reversed(bot.chat_history[1:]):
            for mid in reversed(msg.get("msg_ids", [])):
                try:
                    await context.bot.delete_message(chat_id=chat_id, message_id=mid)
                except:
                    pass

    # Filter history: keep only system prompt, clear all conversation messages
    if bot.chat_history and bot.chat_history[0]["role"] == "system":
        # Keep only the system prompt, discard all user/assistant messages
        bot.chat_history = [bot.chat_history[0]]
    else:
        # No system prompt found, create one and clear history
        bot.chat_history = [
            {"role": "system", "content": build_full_system_prompt(bot), "msg_ids": [], "is_command": False}
        ]
    bot.save_active_context_and_status()
    bot.rewrite_log_from_history()

    notice = "🧹 Chat and UI cleaned." if is_clean else "✨ Memory cleared."
    if backup_path:
        notice += f" Backup: `{backup_path.name}`"
    await reply_transient(update, context, notice)


async def chat_actions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Legacy shim for clear_actions kept for test backward-compatibility.
    """
    await clear_actions(update, context)


async def resend_last_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Finds the most recent user message in history, removes it, and
    re-triggers the handle_message flow. Useful if the bot failed or
    if settings were changed.

    Optional argument: `.resend <n>` / `.retry <n>` retries submitting the
    message to the LLM up to 4 times, waiting `n` seconds between attempts,
    stopping early on success.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)

    retry_count = 1
    retry_delay = 0
    if context.args:
        try:
            retry_delay = float(context.args[0])
            if retry_delay < 0:
                raise ValueError
            retry_count = 4
        except (TypeError, ValueError):
            await reply_and_log(update, "❌ Usage: `.resend <n>` / `.retry <n>` (n = seconds between retries)", bot=bot)
            return

    if len(bot.chat_history) < 2:
        await reply_and_log(update, "❌ No message history to resend.", bot=bot)
        return

    last_user_msg = None
    # Look backwards to find the most recent 'user' entry
    for i in range(len(bot.chat_history) - 1, -1, -1):
        if bot.chat_history[i]["role"] == "user":
            last_user_msg = bot.chat_history[i]["content"]
            # Remove it so handle_message doesn't create a duplicate in history
            msg_to_resend = bot.chat_history.pop(i)
            # Also remove and physically delete the bot's following response if it exists
            if i < len(bot.chat_history) and bot.chat_history[i]["role"] == "assistant":
                bot_msg = bot.chat_history.pop(i)
                for mid in bot_msg.get("msg_ids", []):
                    try:
                        await context.bot.delete_message(chat_id=update.effective_chat.id, message_id=mid)
                    except:
                        pass
            break

    if last_user_msg:
        bot.save_session("last_session")
        bot.rewrite_log_from_history()
        await handle_message(update, context, incoming_text=last_user_msg,
                             retry_count=retry_count, retry_delay=retry_delay)
    else:
        await reply_and_log(update, "❌ Could not find a user message to resend.", bot=bot)


async def toggle_lazy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggles 'Lazy Mode' allowing commands to work without the leading dot."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    bot.lazy_mode = not bot.lazy_mode
    bot.save_active_context_and_status()
    status = "ON 😴 (Commands work without dots)" if bot.lazy_mode else "OFF ⚡ (Dots required)"
    await reply_and_log(update, f"Lazy Mode: {status}", bot=bot)


async def send_voice_reply(update: Update, mp3_bytes: bytes) -> None:
    """Sends synthesized MP3 bytes as a voice note.

    No caption is attached: the spoken text was already posted as a message
    above, so a caption would just duplicate it under the audio bubble.
    """
    await update.message.reply_voice(
        voice=InputFile(io.BytesIO(mp3_bytes), filename="voice.mp3"),
    )


async def send_voice_for_text(update: Update, text: str, bot) -> bool:
    """Speaks *text* as a Telegram voice note when voice mode is enabled.

    Shared by `.open` and ``handle_message`` so both narrate the same way and
    a TTS failure never breaks the text reply. Returns True when a voice note
    was actually sent.
    """
    if not text or not getattr(bot, "voice_mode", False):
        return False

    try:
        from .tts import synthesize_speech, strip_markdown
        clean_text = strip_markdown(text)
        if not clean_text:
            return False
        mp3_bytes = await synthesize_speech(
            clean_text,
            voice=getattr(bot, "voice_name", None),
            speed=getattr(bot, "voice_speed", None),
            punct=getattr(bot, "voice_punct", True),
        )
        if not mp3_bytes:
            return False
        try:
            await send_voice_reply(update, mp3_bytes)
        except Exception as e:
            print(f"⚠️ Voice send error: {e}")
            return False
        return True
    except Exception as e:
        print(f"⚠️ TTS error: {e}")
        return False


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE, incoming_text=None,
                         retry_count: int = 1, retry_delay: float = 0):
    """
    The primary message handler for LLM interactions.
    Constructs the payload (System Prompt + History Slicing), selects the
    correct provider client, and streams the response back to Telegram.

    retry_count: total number of submission attempts (default 1).
    retry_delay: seconds to wait between failed attempts.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    start_time = time.time()

    # Use the provided text (for resends) or the actual message text
    prompt = incoming_text if incoming_text else update.message.text

    if not prompt:
        return

    if await _dispatch_spaced_dot_command(update, context, prompt):
        return

    # --- LAZY MODE COMMAND CHECK ---
    if bot.lazy_mode and not prompt.startswith("."):
        parts = prompt.split()
        if parts:
            cmd_name = parts[0].lower()
            if cmd_name in LAZY_COMMAND_MAP:
                # Simulate PrefixHandler args and execute the mapped function
                context.args = parts[1:]
                await LAZY_COMMAND_MAP[cmd_name](update, context)
                return  # Stop here; do not send to LLM

    if not bot.chat_history:
        bot.chat_history = [
            {"role": "system", "content": build_full_system_prompt(bot), "msg_ids": [], "is_command": False}
        ]

    # Build the full system prompt (role + persona + characters + scenes)
    full_system_prompt = build_full_system_prompt(bot)
    system_tokens = estimate_tokens(full_system_prompt)

    # Track ID for the user's incoming prompt
    user_entry = {"role": "user", "content": prompt, "is_command": False}
    if not incoming_text:
        user_entry["msg_ids"] = [update.message.message_id]
    bot.chat_history.append(user_entry)
    bot.append_to_log(user_entry)
    bot.save_active_context_and_status()

    # Token-based history truncation
    history = bot.chat_history[1:]  # Exclude system message from history
    history_subset = truncate_history_by_tokens(
        history, system_tokens, bot.context_limit, reserve_tokens=reply_token_reserve(bot)
    )

    if bot.current_mode == "story":
        # Filter: Only narrative assistant responses (not command outputs)
        narrative_assistants = [m for m in history_subset[:-1] if m["role"] == "assistant" and not m.get("is_command")]
        payload = [{"role": "system", "content": full_system_prompt}] + narrative_assistants + [history_subset[-1]]
    else:
        # Chat mode: AI sees history, but we still exclude meta-command logs
        clean_history = [m for m in history_subset if not m.get("is_command")]
        payload = [{"role": "system", "content": full_system_prompt}] + clean_history

    # Sanitize payload: LLMs only want 'role' and 'content'
    api_payload = [{"role": m["role"], "content": m["content"]} for m in payload]

    if bot.trace_mode:
        try:
            trace_file = CONTEXT_DIR / f"{bot.name}_last_payload.json"
            with open(trace_file, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=4, ensure_ascii=False)
        except Exception as e:
            print(f"❌ Trace failed: {e}")

    await context.bot.send_chat_action(chat_id=update.effective_chat.id, action="typing")

    try:
        # Use centralized helper (retry up to retry_count times on LLM failure)
        reply = None
        for attempt in range(1, retry_count + 1):
            reply = await generate_response(api_payload, bot=bot)
            if not str(reply).startswith("Error generating response:"):
                break
            if attempt < retry_count:
                await asyncio.sleep(retry_delay)

        if bot.trace_mode:
            try:
                resp_file = CONTEXT_DIR / f"{bot.name}_last_response.json"
                with open(resp_file, 'w', encoding='utf-8') as f:
                    json.dump({"response": reply, "provider": bot.current_provider, "model": bot.current_model}, f, indent=4, ensure_ascii=False)
            except Exception as e:
                print(f"❌ Response Trace failed: {e}")

        bot.last_latency = round(time.time() - start_time, 2)
        bot.total_messages_sent += 1

        sent_ids = []
        for i in range(0, len(reply), 4000):
            sent_msg = await send_with_fallback(
                update.message.reply_text, reply[i:i+4000], 'Markdown'
            )
            sent_ids.append(sent_msg.message_id)

        bot.chat_history.append({"role": "assistant", "content": reply, "msg_ids": sent_ids, "is_command": False})
        bot.append_to_log(bot.chat_history[-1])
        bot.save_active_context_and_status()

        # Voice mode: speak the reply after the text has been delivered
        if not reply or reply.startswith("Error generating response:"):
            pass  # Skip voice generation for error messages
        else:
            await send_voice_for_text(update, reply, bot)

        if bot.verbose_mode:
            minutes = int(bot.last_latency // 60)
            seconds = int(bot.last_latency % 60)
            latency_str = f"{minutes}m{seconds}s" if minutes > 0 else f"{seconds}s"
            history_json = json.dumps(bot.chat_history)
            size_kb = int(len(history_json.encode('utf-8')) / 1024)
            v_text = f"Status: {latency_str}, {len(payload)}msg, {size_kb}kb"
            await send_with_fallback(update.message.reply_text, v_text, 'Markdown')
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {e}")


async def toggle_think(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggles 'Think Mode' for Ollama models (adds <think> logic to options)."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    bot.think_mode = not bot.think_mode
    bot.save_active_context_and_status()
    await reply_transient(update, context, f"Think Mode: {'ON 🧠' if bot.think_mode else 'OFF ⚡'}")


async def context_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Shows or sets the model context window (num_ctx). Requires 'k' suffix to set.

    There is no separate conversation budget any more: the rolling history is
    derived from ``num_ctx`` minus the system prompt and the reply headroom, so
    a window smaller than MIN_CONTEXT_TOKENS is rejected instead of silently
    dropping the role/persona context from the payload.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    window = getattr(bot, "context_limit", DEFAULT_CONTEXT_TOKENS)
    if not context.args:
        reserve = reply_token_reserve(bot)
        await reply_and_log(
            update,
            f"🧠 Model Context Window (num_ctx): `{window}` tokens "
            f"(history budget ≈ `{max(512, window - reserve)}` after reply headroom)",
            bot=bot,
        )
        return

    val = context.args[0].lower()
    if not val.endswith("k"):
        await reply_and_log(update, "❌ Error: Context must be specified with 'k' (e.g., 16k, 32k, 128k).", bot=bot)
        return

    try:
        num = int(val[:-1]) * 1024
    except ValueError:
        await reply_and_log(update, "❌ Error: Invalid number format. Use e.g., 16k.", bot=bot)
        return

    if num < MIN_CONTEXT_TOKENS:
        await reply_and_log(
            update,
            f"❌ Error: Minimum context window is `{MIN_CONTEXT_TOKENS}` "
            f"({MIN_CONTEXT_TOKENS // 1024}k) - a smaller window pushes the role and persona "
            "out of the prompt and the model drifts out of character.",
            bot=bot,
        )
        return

    bot.generation_options["num_ctx"] = clamp_context_tokens(num)
    refresh = getattr(bot, "refresh_system_prompt", None)
    if callable(refresh):
        refresh()
    bot.save_active_context_and_status()
    await reply_transient(update, context, f"✅ Model context window set to `{num}` ({val}).")


async def llmcontext_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Backward-compatibility wrapper for context_command."""
    await context_command(update, context)


async def set_context_limit(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Backward-compatibility wrapper for context_command."""
    await context_command(update, context)


async def toggle_verbose(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggles the display of metadata (latency, size) after each message."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    bot.verbose_mode = not bot.verbose_mode
    bot.save_active_context_and_status()
    await reply_transient(update, context, f"Verbose Mode: {'ON ✅' if bot.verbose_mode else 'OFF ❌'}")


async def toggle_trace(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggles 'Trace Mode' to write LLM payloads to the context folder."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if context.args:
        arg = context.args[0].lower()
        if arg == "on":
            bot.trace_mode = True
        elif arg == "off":
            bot.trace_mode = False
    else:
        bot.trace_mode = not bot.trace_mode

    bot.save_active_context_and_status()
    await reply_transient(update, context, f"Trace Mode: {'ON 📝' if bot.trace_mode else 'OFF ❌'}")


async def toggle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Toggles voice output, or sets playback speed with `.voice [n]`."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not context.args:
        bot.voice_mode = not bot.voice_mode
    else:
        arg = context.args[0].lower()
        if arg == "on":
            bot.voice_mode = True
        elif arg == "off":
            bot.voice_mode = False
        elif arg == "gen":
            await voice_gen_command(update, context)
            return
        else:
            speed = parse_speed(arg)
            if speed is None:
                await reply_and_log(
                    update,
                    f"❌ Unknown voice setting `{arg}`. Use `.voice on|off` or a speed "
                    "`1-10` (1 = normal, 2 = 1.2x, 9+ = 1.9x).",
                    bot=bot,
                )
                return
            bot.voice_speed = speed
            bot.save_active_context_and_status()
            note = "" if bot.voice_mode else "\nVoice output is OFF - use `.voice on`."
            await reply_transient(
                update,
                context,
                f"🎙️ Voice speed: `{describe_speed(speed)}`{note}",
            )
            return

    bot.save_active_context_and_status()
    await reply_transient(update, context, f"Voice Mode: {'ON 🔊' if bot.voice_mode else 'OFF 🔇'}")


async def toggle_punct(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Keeps or strips punctuation in spoken replies (`.punct [on|off]`).

    Punctuation stays in the text that reaches text-to-speech when ON, which
    gives the engine its pauses and intonation. OFF strips it (and emoji) so the
    voice reads plain words. A bare `.punct` flips the current setting.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    current = getattr(bot, "voice_punct", True)
    if not context.args:
        bot.voice_punct = not current
    else:
        arg = context.args[0].lower()
        if arg == "on":
            bot.voice_punct = True
        elif arg == "off":
            bot.voice_punct = False
        else:
            await reply_and_log(
                update,
                f"❌ Unknown punctuation setting `{arg}`. Use `.punct on|off`.",
                bot=bot,
            )
            return

    bot.save_active_context_and_status()
    state = "ON - punctuation kept 🗣️" if bot.voice_punct else "OFF - punctuation stripped 🔇"
    await reply_transient(update, context, f"Punctuation: {state}")


async def voice_gen_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Speaks the last assistant message as a voice note.

    Takes the most recent assistant reply from chat_history and synthesizes
    speech for it using the bot's current voice and speed settings. Works
    regardless of whether voice mode is enabled.
    Usage: .voice gen
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)

    # Walk backward to find the most recent assistant message
    last_assistant = None
    for i in range(len(bot.chat_history) - 1, -1, -1):
        if bot.chat_history[i]["role"] == "assistant":
            last_assistant = bot.chat_history[i]["content"]
            break

    if not last_assistant:
        await reply_and_log(update, "❌ No assistant message found to speak.", bot=bot)
        return

    try:
        from .tts import synthesize_speech, strip_markdown
        clean_text = strip_markdown(last_assistant)
        if not clean_text:
            await reply_and_log(update, "❌ Nothing speakable in the last message.", bot=bot)
            return
        mp3_bytes = await synthesize_speech(
            clean_text,
            voice=getattr(bot, "voice_name", None),
            speed=getattr(bot, "voice_speed", None),
            punct=getattr(bot, "voice_punct", True),
        )
        if not mp3_bytes:
            await reply_and_log(update, "❌ Voice synthesis failed.", bot=bot)
            return
        await send_voice_reply(update, mp3_bytes)
    except Exception as e:
        await reply_and_log(update, f"❌ Voice generation failed: {e}", bot=bot)


async def list_voices(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lists the configured TTS voices grouped by region, marking the active one."""
    bot = get_bot(context, update)
    voices = load_voices()
    if not voices:
        await reply_and_log(update, "📭 No TTS voices configured in `settings/voices.json`.", bot=bot)
        return

    text = (
        f"🎙️ **TTS Voices (Bot: {bot.name})**\n"
        f"Current: `{bot.voice_name}`\n"
    )
    for region, region_voices in group_voices(voices):
        locale = region_voices[0].get("locale") or "unknown"
        text += f"\n**{region} ({locale})**\n"
        for voice in region_voices:
            marker = " ✅" if voice["name"] == bot.voice_name else ""
            text += f"{voice['number']}. `{voice['name']}` • {describe_voice(voice)}{marker}\n"

    text += (
        "\nUse `.nar [n]` to select a voice, `.voice [1-10]` for speed "
        f"(now `{describe_speed(bot.voice_speed)}`), `.voice on` to hear replies."
    )
    await reply_and_log(update, text, bot=bot)


async def narrator_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lists available TTS voices (`.narrator`)."""
    if update.effective_user.id != get_telegram_user_id():
        return
    await list_voices(update, context)


async def nar_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
Lists TTS voices or selects one.
Usage:
  .nar              - List all voices with their numbers
  .nar [n]          - Select voice number n
  .nar [voice name] - Select a voice by name, e.g. `.nar sonia`
"""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not context.args:
        await list_voices(update, context)
        return

    token = context.args[0].strip()
    voice = resolve_voice(token)
    if voice is None:
        if token.lstrip("+").isdigit():
            count = len(load_voices())
            await reply_and_log(
                update,
                f"❌ Voice number out of range (1-{count}). Use `.nar` to list voices.",
                bot=bot,
            )
        else:
            await reply_and_log(
                update,
                f"❌ Unknown voice `{token}`. Use `.nar` to list voices.",
                bot=bot,
            )
        return

    bot.voice_name = voice["name"]
    bot.save_active_context_and_status()

    note = "" if bot.voice_mode else "\nVoice output is OFF - use `.voice on`."
    await reply_transient(
        update,
        context,
        f"🎙️ Voice: `{voice['name']}` • {describe_voice(voice)}{note}",
    )


async def s_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await status_command(update, context)


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays current configuration and session statistics."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    history_json = json.dumps(bot.chat_history)
    size_kb = round(len(history_json.encode('utf-8')) / 1024, 1)
    
    # Estimate tokens in conversation history (excluding system message)
    history_tokens = sum(estimate_tokens(m.get("content", "")) for m in bot.chat_history[1:])
    system_prompt = build_full_system_prompt(bot)
    system_tokens = estimate_tokens(system_prompt)
    total_estimated = history_tokens + system_tokens
    
    display = provider_display_info.get(bot.current_provider, bot.current_provider)
    display_name = format_role_display(bot.current_role)
    persona_display = format_role_display(bot.current_persona) if bot.current_persona else "None"
    if bot.voice_mode:
        punct_status = "ON" if getattr(bot, "voice_punct", True) else "OFF"
        voice_status = (
            f"🎙️ Voice: `{bot.voice_name}` Speed: `{describe_speed(bot.voice_speed)}`"
            f" Punct: `{punct_status}`"
        )
    else:
        voice_status = "Voice mode off"

    is_story_mode = bot.current_mode == "story"

    # Mode-aware layout:
    #   Mode / Role / Persona / Chars / Scenes, then Provider / Model, then
    #   Voice / Lazy / Context / Length / Trace.
    # Story mode hides Role and Persona (they come from the story), while chat
    # mode hides the active characters and story elements.
    status_lines = [f"📖 Mode: `{bot.current_mode}`"]
    if not is_story_mode:
        status_lines.append(f"🎭 Role: `{display_name}`")
        status_lines.append(f"👤 Persona: `{persona_display}`")
    else:
        status_lines.append(f"👥 Active Chars: `{', '.join(bot.active_characters) if bot.active_characters else 'None'}`")
        status_lines.append(f"🎬 Active Scenes: `{', '.join(bot.active_scenes) if bot.active_scenes else 'None'}`")

    status_lines.append(f"🌐 Provider: `{display}`")
    status_lines.append(f"🧠 Model: `{bot.current_model}`")

    status_lines.append(voice_status)
    status_lines.append(f"😴 Lazy Mode: `{'ON' if bot.lazy_mode else 'OFF'}`")
    status_lines.append(f"🌶️ Spicy: `{bot.smut_intensity}` {'🌶️' * bot.smut_intensity}")
    status_lines.append(f"💾 Context: ~{total_estimated//1024}.{total_estimated%1024//100}k used of {bot.context_limit//1024}k tokens (≈{len(bot.chat_history)-1} msgs, {size_kb}KB)")
    status_lines.append(f"📏 Length: `{f'~{bot.response_length} words' if bot.response_length else 'None'}`")
    status_lines.append(f"📝 Trace Mode: `{'ON' if bot.trace_mode else 'OFF'}`")

    status_text = "\n".join(status_lines)
    await reply_and_log(update, status_text, bot=bot)


def sync_mode_ownership(bot, new_mode: str,
                        usage_tracker: Optional[BotUsageTracker] = None) -> Optional[str]:
    """Moves a bot's exclusive chat-role/story claim to match ``new_mode``.

    A bot in story mode does not hold a chat role and vice versa, so switching
    modes has to hand the old claim back. Returns an error message (and changes
    nothing) when the target role/story is held by another bot, otherwise None.
    """
    usage_tracker = usage_tracker or tracker

    if new_mode == "chat":
        if usage_tracker.is_chat_in_use(bot.current_role, bot.name):
            owner = usage_tracker.get_chat_owner(bot.current_role)
            return (
                f"Role `{format_role_display(bot.current_role)}` is currently in use by bot "
                f"`{owner}`. No two bots can use the same role or chat."
            )
        usage_tracker.release_story(bot.name)
        usage_tracker.claim_chat(bot.current_role, bot.name)
        return None

    if bot.active_story and usage_tracker.is_story_in_use(bot.active_story, bot.name):
        owner = usage_tracker.get_story_owner(bot.active_story)
        return (
            f"Story `{bot.active_story}` is currently in use by bot `{owner}`. "
            f"No two bots can use the same story."
        )
    usage_tracker.release_chat(bot.name)
    if bot.active_story:
        usage_tracker.claim_story(bot.active_story, bot.name)
    return None


async def mode_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Switches between chat mode (full history) and story mode (assistant only history)."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not context.args:
        await reply_and_log(update, f"📖 Current Mode: `{bot.current_mode}`\nUsage: `.mode [chat/story]`", bot=bot)
        return

    new_mode = context.args[0].lower()
    if new_mode not in ["chat", "story"]:
        await reply_and_log(update, "❌ Invalid mode. Use `.mode chat` or `.mode story`.", bot=bot)
        return

    # Exclusive ownership has to follow the mode switch: a bot in story mode
    # does not hold a chat role, and a bot in chat mode does not hold a story.
    # Without this the tracker kept locks for a mode the bot had already left,
    # so the other bots saw a permanent "(in use by ...)" marker.
    error = sync_mode_ownership(bot, new_mode)
    if error:
        await reply_and_log(update, f"❌ {error}", bot=bot)
        return

    bot.save_current_context()
    bot.save_current_status()
    # Preserve the outgoing conversation before the mode switch reloads context.
    backup_path = bot.backup_current_history(reason=f"mode:{new_mode}")
    bot.current_mode = new_mode
    if new_mode == "chat":
        bot.load_role_context_and_status(bot.current_role, backup=False)
        if bot.current_persona:
            bot.load_persona_context_and_status(bot.current_persona, backup=False)
    elif new_mode == "story" and bot.active_story:
        bot.load_story_context_and_status(bot.active_story, backup=False)
    bot.save_session("last_session")
    notice = f"✅ Mode switched to `{bot.current_mode}`."
    if backup_path:
        notice += f" Backup: `{backup_path.name}`"
    await reply_transient(update, context, notice)


# `.ask` is an out-of-band question, not a turn of the conversation. The transcript is
# flattened into ONE user message (the shape `.recap` uses and answers correctly) instead
# of replaying the roleplay turns with their real roles: an assistant turn in the payload
# reads to the model as a prefill/continuation, so a payload of assistant narrative turns
# followed by a question was answered with the next chapter of the story.
ASK_SYSTEM_PROMPT = (
    "You are a helpful assistant answering a question about a conversation the user had "
    "with a roleplay or story bot. If the user message contains a transcript, that "
    "transcript is fictional reference material only: read it, answer the question about "
    "it, and never continue it or write as any character."
)

ASK_TRANSCRIPT_HEADER = (
    "TRANSCRIPT (fictional roleplay/story conversation - reference material only, do not "
    "continue it or add to it):\n"
)

ASK_QUESTION_TEMPLATE = (
    "\n\nQUESTION: {question}\n\n"
    "Answer the QUESTION directly in plain prose as a neutral assistant. Do not resume the "
    "story, do not write as any character, and do not add narration, dialogue or scene "
    "description. If the transcript does not contain the answer, say that you cannot find "
    "it. This is a one-off question about the transcript, not the next turn of the story."
)


async def ask_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Asks a question about the conversation history.
    Does not include roles, characters, or scenes.
    The question and result are not saved to context.

    The history is flattened into a single user message instead of being replayed with
    its real roles: `.ask` is an out-of-band question, and a payload of assistant
    narrative turns was treated as a story to continue. Command output is excluded, and
    both the user's turns and the assistant's replies are part of the transcript so the
    question is answered from what was actually said in both chat and story mode.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not context.args:
        await reply_and_log(update, "❌ Usage: `.ask [question]`", bot=bot)
        return

    question = " ".join(context.args)
    system_prompt = ASK_SYSTEM_PROMPT

    # Conversation turns only: the role's system prompt is replaced by the neutral one
    # above, and command meta-chatter never belongs in a transcript.
    history = [
        m for m in bot.chat_history[1:]
        if m.get("role") in ("user", "assistant")
        and not m.get("is_command")
        and str(m.get("content", "")).strip()
    ]

    question_block = ASK_QUESTION_TEMPLATE.format(question=question)

    # Hold back room for the reply, the framing and the question itself so appending the
    # question can never push the payload past the model window - the provider would then
    # silently drop the front of the prompt, i.e. the instructions.
    reserve = (
        reply_token_reserve(bot)
        + estimate_tokens(question_block)
        + estimate_tokens(ASK_TRANSCRIPT_HEADER)
    )
    history_subset = truncate_history_by_tokens(
        history, estimate_tokens(system_prompt), bot.context_limit, reserve_tokens=reserve
    )

    transcript = "\n".join(
        f"{m['role'].upper()}: {str(m.get('content', '')).strip()}" for m in history_subset
    )
    user_content = (
        f"{ASK_TRANSCRIPT_HEADER}{transcript}{question_block}" if transcript else question
    )

    # Role/content only, and no assistant turn anywhere in the payload.
    payload = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    if bot.trace_mode:
        try:
            trace_file = CONTEXT_DIR / f"{bot.name}_ask_payload.json"
            with open(trace_file, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=4, ensure_ascii=False)
        except Exception as e:
            print(f"❌ Trace failed: {e}")

    # Safe typing action: the web command endpoint uses a mock context with no `bot`.
    await send_typing_action(update, context)

    try:
        reply = await generate_response(payload, bot=bot)

        if bot.trace_mode:
            try:
                resp_file = CONTEXT_DIR / f"{bot.name}_ask_response.json"
                with open(resp_file, 'w', encoding='utf-8') as f:
                    json.dump({"response": reply, "provider": bot.current_provider, "model": bot.current_model}, f, indent=4, ensure_ascii=False)
            except Exception as e:
                print(f"❌ Response Trace failed: {e}")

        header = f"❓ **Ask:** {question}\n\n💡 **Answer:**\n"
        full_response = header + reply
        await reply_and_log(update, full_response, is_command=True, bot=bot)
    except Exception as e:
        await reply_and_log(update, f"❌ Ask failed: {e}", bot=bot)


async def delete_last_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Removes the last assistant response and the last user message
    from the active context.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if len(bot.chat_history) < 2:
        await reply_and_log(update, "❌ Not enough messages to delete.", bot=bot)
        return

    chat_id = update.effective_chat.id
    for _ in range(2):
        if len(bot.chat_history) > 1:
            msg = bot.chat_history.pop()
            for mid in msg.get("msg_ids", []):
                try:
                    await context.bot.delete_message(chat_id=chat_id, message_id=mid)
                except:
                    pass

    bot.save_active_context_and_status()
    bot.rewrite_log_from_history()
    await reply_and_log(update, "🗑️ Deleted last entries from history and chat.", bot=bot)


async def role_summary_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Generates a summary of the current role based on instructions in roles_recap.json."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    index = 0
    if context.args:
        try:
            index = int(context.args[0]) - 1
        except ValueError:
            await reply_and_log(update, "❌ Usage: `.rs [n]` where n is a number.", bot=bot)
            return

    recap_file = SETTINGS_DIR / "roles_recap.json"
    if not recap_file.exists():
        await reply_and_log(update, f"❌ `roles_recap.json` not found in `{SETTINGS_DIR}`", bot=bot)
        return

    try:
        with open(recap_file, 'r', encoding='utf-8') as f:
            instructions = json.load(f)

        if not (0 <= index < len(instructions)):
            await reply_and_log(update, f"❌ Index {index + 1} out of range. (Available: 1-{len(instructions)})", bot=bot)
            return

        instruction_text = instructions[index]
    except json.JSONDecodeError as e:
        await reply_and_log(update, f"❌ Error parsing `roles_recap.json`: {e}", bot=bot)
        return

    role_content = build_full_system_prompt(bot)
    prompt = f"{instruction_text}\n\nROLE PROFILE CONTENT:\n{role_content}"

    await send_typing_action(update, context)

    try:
        summary = await generate_response([{"role": "user", "content": prompt}], bot=bot)
        display_name = format_role_display(bot.current_role)
        await reply_and_log(update, f"🎭 **Role Summary: {display_name}**\n\n{summary}", bot=bot)
    except Exception as e:
        await reply_and_log(update, f"❌ Role summary failed: {e}", bot=bot)


async def persona_summary_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Generates a summary of the active user persona from personas_recap.json.

    Falls back to roles_recap.json for older installs that predate the persona
    prompt file.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not bot.current_persona:
        await reply_and_log(
            update,
            "❌ No persona is active. Use `.persona [n]` to select one first.",
            bot=bot,
        )
        return

    index = 0
    if context.args:
        try:
            index = int(context.args[0]) - 1
        except ValueError:
            await reply_and_log(update, "❌ Usage: `.summary persona [n]` where n is a number.", bot=bot)
            return

    persona_content = get_persona_content(bot.current_persona)
    if not persona_content:
        display_name = format_role_display(bot.current_persona)
        await reply_and_log(update, f"❌ Persona `{display_name}` was not found.", bot=bot)
        return

    recap_file = SETTINGS_DIR / "personas_recap.json"
    if not recap_file.exists():
        recap_file = SETTINGS_DIR / "roles_recap.json"
    if not recap_file.exists():
        await reply_and_log(
            update,
            f"❌ `personas_recap.json` not found in `{SETTINGS_DIR}`",
            bot=bot,
        )
        return

    try:
        with open(recap_file, 'r', encoding='utf-8') as f:
            instructions = json.load(f)

        if not (0 <= index < len(instructions)):
            await reply_and_log(
                update,
                f"❌ Index {index + 1} out of range. (Available: 1-{len(instructions)})",
                bot=bot,
            )
            return

        instruction_text = instructions[index]
    except json.JSONDecodeError as e:
        await reply_and_log(update, f"❌ Error parsing `{recap_file.name}`: {e}", bot=bot)
        return

    prompt = f"{instruction_text}\n\nUSER PERSONA CONTENT:\n{persona_content}"

    await send_typing_action(update, context)

    try:
        summary = await generate_response([{"role": "user", "content": prompt}], bot=bot)
        display_name = format_role_display(bot.current_persona)
        await reply_and_log(update, f"👤 **Persona Summary: {display_name}**\n\n{summary}", bot=bot)
    except Exception as e:
        await reply_and_log(update, f"❌ Persona summary failed: {e}", bot=bot)


async def character_summary_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Generates a summary of the story characters or the chat role and persona.

    Story mode summarizes every character in the active story's ``characters/``
    folder. Chat mode has no story characters, so the current role and the
    active persona are summarized together instead.

    Instructions come from ``characters_recap.json``, falling back to
    ``roles_recap.json`` for older installs that predate the file.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)

    index = 0
    if context.args:
        try:
            index = int(context.args[0]) - 1
        except ValueError:
            await reply_and_log(update, "❌ Usage: `.summary char [n]` where n is a number.", bot=bot)
            return

    recap_file = SETTINGS_DIR / "characters_recap.json"
    if not recap_file.exists():
        recap_file = SETTINGS_DIR / "roles_recap.json"
    if not recap_file.exists():
        await reply_and_log(
            update,
            f"❌ `characters_recap.json` not found in `{SETTINGS_DIR}`",
            bot=bot,
        )
        return

    try:
        with open(recap_file, 'r', encoding='utf-8') as f:
            instructions = json.load(f)

        if not (0 <= index < len(instructions)):
            await reply_and_log(
                update,
                f"❌ Index {index + 1} out of range. (Available: 1-{len(instructions)})",
                bot=bot,
            )
            return

        instruction_text = instructions[index]
    except json.JSONDecodeError as e:
        await reply_and_log(update, f"❌ Error parsing `{recap_file.name}`: {e}", bot=bot)
        return

    blocks: List[str] = []
    display_names: List[str] = []

    if getattr(bot, "current_mode", "chat") == "story" and getattr(bot, "active_story", ""):
        chars_dir = get_story_characters_dir(bot.active_story)
        char_files = sorted(chars_dir.glob("*.txt")) if chars_dir and chars_dir.exists() else []
        for char_file in char_files:
            content = get_character_content(char_file.stem, bot.active_story)
            if content:
                blocks.append(f"--- CHARACTER: {char_file.stem} ---\n{content}")
        if not blocks:
            await reply_and_log(
                update,
                f"❌ No characters found for story `{format_story_display(bot.active_story)}`.",
                bot=bot,
            )
            return
        display_names.append(format_story_display(bot.active_story))
        content_heading = "STORY CHARACTERS:"
    else:
        role_name = getattr(bot, "current_role", "") or ""
        persona_name = getattr(bot, "current_persona", "") or ""
        if role_name and find_chat_role_file(role_name, CHAT_ROLES_DIR):
            content = get_role_content(role_name, persona_name)
            if content:
                blocks.append(f"--- ROLE: {format_role_display(role_name)} ---\n{content}")
                display_names.append(format_role_display(role_name))
        if persona_name:
            content = get_persona_content(persona_name)
            if content:
                blocks.append(f"--- USER PERSONA: {format_role_display(persona_name)} ---\n{content}")
                display_names.append(format_role_display(persona_name))
        if not blocks:
            await reply_and_log(
                update,
                "❌ No role or persona is active to summarize. Use `.role [n]` or `.persona [n]` first.",
                bot=bot,
            )
            return
        content_heading = "CHAT CHARACTERS:"

    prompt = f"{instruction_text}\n\n{content_heading}\n" + "\n\n".join(blocks)

    await send_typing_action(update, context)

    try:
        summary = await generate_response([{"role": "user", "content": prompt}], bot=bot)
        label = " & ".join(display_names)
        await reply_and_log(update, f"👥 **Character Summary: {label}**\n\n{summary}", bot=bot)
    except Exception as e:
        await reply_and_log(update, f"❌ Character summary failed: {e}", bot=bot)


async def story_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles story commands.
    Subcommands:
    - select [name]
    - image / i : list stories with their images
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not context.args:
        await reply_and_log(update, "❌ Usage: `.story select [name]`", bot=bot)
        return

    subcommand = context.args[0].lower()

    # New subcommand to list story images
    if subcommand in ["image", "i"]:
        await list_story_images(update, context)
        return

    if subcommand == "select":
        if len(context.args) == 1:
            story_dirs = sorted([d for d in STORIES_DIR.iterdir() if d.is_dir()])
            if not story_dirs:
                await reply_and_log(update, "📂 No story containers found in `chats_stories/stories/`.", bot=bot)
                return
            text = f"📖 **Available Stories (Bot: {bot.name}):**\n---\n"
            for i, story_dir in enumerate(story_dirs):
                s_name = story_dir.name
                current_marker = " ← CURRENT" if s_name == bot.active_story else ""
                owner = tracker.get_story_owner(s_name)
                if owner and owner != bot.name:
                    current_marker = f" 🔒 (in use by {owner})"
                text += f"{i+1}. `{s_name}`{current_marker}\n"
            text += "\nUse `.story select <number/name>` to activate a story."
            await reply_and_log(update, text, bot=bot)
            return
        arg = context.args[1]
        story_dirs = sorted([d for d in STORIES_DIR.iterdir() if d.is_dir()])
        available_stories = [d.name for d in story_dirs]
        target_story = None
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(available_stories):
                target_story = available_stories[idx]
        elif arg in available_stories:
            target_story = arg
        if not target_story:
            await reply_and_log(update, "❌ Story not found.", bot=bot)
            return
        success, err = await bot.switch_story(target_story)
        if not success:
            await reply_and_log(update, f"❌ {err}", bot=bot)
            return
        await reply_and_log(update, f"📖 Active story set to: `{bot.active_story}`{backup_note(bot)}", bot=bot)
        return
    else:
        await reply_and_log(update, "❌ Unknown subcommand. Use `.story select [name]`", bot=bot)
        return


async def roles_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lists available roles. Only works in chat mode."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if bot.current_mode != "chat":
        await reply_and_log(update, "❌ `.roles` only works in chat mode. Use `.mode chat` to switch.", bot=bot)
        return

    role_files = get_chat_role_files(CHAT_ROLES_DIR)

    if not role_files:
        await reply_and_log(update, "📭 No roles found.", bot=bot)
        return

    text = f"🎭 **Available Roles (Bot: {bot.name}):**\n---\n"
    for i, f in enumerate(role_files):
        r_stem = f.stem
        is_active = (r_stem == bot.current_role)
        owner = tracker.get_chat_owner(r_stem)
        if is_active:
            indicator = " ✅"
        elif owner and owner != bot.name:
            indicator = f" 🔒 (in use by {owner})"
        else:
            indicator = ""
        display_name = format_role_display(r_stem)
        text += f"{i+1}. `{display_name}`{indicator} — {get_role_rating(f)}\n"

    text += "\nUse `.role [number/name]` to switch roles."
    await reply_and_log(update, text, bot=bot)


async def stories_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Lists available stories with thumbnails. Only works in story mode."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if bot.current_mode != "story":
        await reply_and_log(update, "❌ `.stories` only works in story mode. Use `.mode story` to switch.", bot=bot)
        return

    # Handle subcommands: image, i
    if context.args and context.args[0].lower() in ["image", "i"]:
        await list_story_images(update, context)
        return

    story_dirs = sorted([d for d in STORIES_DIR.iterdir() if d.is_dir()])

    if not story_dirs:
        await reply_and_log(update, "📂 No story containers found in `chats_stories/stories/`.", bot=bot)
        return

    text = f"📖 **Available Stories (Bot: {bot.name}):**\n---\n"
    for i, story_dir in enumerate(story_dirs):
        s_name = story_dir.name
        display_name = format_story_display(s_name)
        current_marker = " ← CURRENT" if s_name == bot.active_story else ""
        owner = tracker.get_story_owner(s_name)
        if owner and owner != bot.name:
            current_marker = f" 🔒 (in use by {owner})"
        text += f"{i+1}. `{display_name}`{current_marker}\n"

    text += "\nUse `.st [number]` or `.story select [number/name]` to activate a story."
    text += "\nUse `.stories image` or `.stories i` to view story thumbnails."
    await reply_and_log(update, text, bot=bot)


async def st_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Alias for stories command. With a number argument, selects the story."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if bot.current_mode != "story":
        await reply_and_log(update, "❌ `.st` only works in story mode. Use `.mode story` to switch.", bot=bot)
        return

    # If no args, delegate to stories_command to list stories
    if not context.args:
        await stories_command(update, context)
        return

    # If first arg is "image" or "i", show thumbnails
    if context.args[0].lower() in ["image", "i"]:
        await list_story_images(update, context)
        return

    # Otherwise, try to select story by number or name
    story_dirs = sorted([d for d in STORIES_DIR.iterdir() if d.is_dir()])
    available_stories = [d.name for d in story_dirs]

    if not available_stories:
        await reply_and_log(update, "📂 No story containers found in `chats_stories/stories/`.", bot=bot)
        return

    arg = context.args[0]
    target_story = None

    if arg.isdigit():
        idx = int(arg) - 1
        if 0 <= idx < len(available_stories):
            target_story = available_stories[idx]
    elif arg in available_stories:
        target_story = arg

    if not target_story:
        await reply_and_log(update, "❌ Story not found.", bot=bot)
        return

    success, err = await bot.switch_story(target_story)
    if not success:
        await reply_and_log(update, f"❌ {err}", bot=bot)
        return

    await reply_and_log(update, f"📖 Active story set to: `{bot.active_story}`{backup_note(bot)}", bot=bot)


async def list_story_images(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List all available stories with their images (each story shown with its image as caption)."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    story_dirs = sorted([d for d in STORIES_DIR.iterdir() if d.is_dir()])

    if not story_dirs:
        await reply_and_log(update, "📭 No stories found.", bot=bot)
        return

    # Send each story with its image as caption
    for i, story_dir in enumerate(story_dirs):
        s_name = story_dir.name
        display_name = format_story_display(s_name)
        current_marker = "✅ " if s_name == bot.active_story else ""
        caption = f"{i+1}. {current_marker}`{display_name}`"

        # Check for image in story directory (thumb.png/jpg/webp is the standard story thumbnail)
        image_found = False
        for filename in ["thumb"]:
            for ext in [".png", ".jpg", ".jpeg", ".webp"]:
                img_path = story_dir / f"{filename}{ext}"
                if img_path.exists():
                    try:
                        with open(img_path, 'rb') as photo:
                            await update.message.reply_photo(photo=photo, caption=caption)
                        image_found = True
                        break
                    except Exception as e:
                        print(f"⚠️ Failed to send story image for {s_name}: {e}")
            if image_found:
                break

        # Also check for image in a common images subdirectory
        if not image_found:
            images_dir = story_dir / "images"
            if images_dir.exists():
                for ext in [".jpg", ".jpeg", ".png", ".webp"]:
                    for img_file in images_dir.glob(f"*{ext}"):
                        try:
                            with open(img_file, 'rb') as photo:
                                await update.message.reply_photo(photo=photo, caption=caption)
                            image_found = True
                            break
                        except Exception as e:
                            print(f"⚠️ Failed to send story image for {s_name}: {e}")
                if image_found:
                    break

        if not image_found:
            await reply_and_log(update, f"🖼️ {caption} — *No image*", bot=bot)


async def recap_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Generates a summary of the current conversation history using a
    pre-defined prompt instruction from recap.json.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if len(bot.chat_history) < 2:
        await reply_and_log(update, "❌ No conversation history to recap.", bot=bot)
        return

    system_prompt = "Summarize the conversation history as instructed."
    system_tokens = estimate_tokens(system_prompt)
    history = bot.chat_history[1:]  # Exclude system message
    history_to_recap = truncate_history_by_tokens(
        history, system_tokens, bot.context_limit, reserve_tokens=reply_token_reserve(bot)
    )

    index = 0
    if context.args:
        try:
            index = int(context.args[0]) - 1
        except ValueError:
            await reply_and_log(update, "❌ Usage: `.recap [n]` where n is a number.", bot=bot)
            return

    recap_file = SETTINGS_DIR / "recap.json"
    if not recap_file.exists():
        await reply_and_log(update, f"❌ `recap.json` not found in `{SETTINGS_DIR}`", bot=bot)
        return

    try:
        with open(recap_file, 'r', encoding='utf-8') as f:
            instructions = json.load(f)

        if not (0 <= index < len(instructions)):
            await reply_and_log(update, f"❌ Index {index + 1} out of range. (Available: 1-{len(instructions)})", bot=bot)
            return

        instruction_text = instructions[index]
    except Exception as e:
        await reply_and_log(update, f"❌ Error reading `recap.json`: {e}", bot=bot)
        return

    formatted_history = "\n".join([f"{msg['role'].upper()}: {msg['content']}" for msg in history_to_recap])
    recap_prompt = f"{instruction_text}\n\n{formatted_history}"

    await send_typing_action(update, context)

    try:
        summary = await generate_response([{"role": "user", "content": recap_prompt}], bot=bot)
        text = f"📝 **Conversation Recap (≈{sum(estimate_tokens(m.get('content','')) for m in history_to_recap)} tokens):**\n\n{summary}"
        await reply_and_log(update, text, bot=bot)
    except Exception as e:
        await reply_and_log(update, f"❌ Recap failed: {e}", bot=bot)


SUMMARY_USAGE = (
    "📋 **Summary command**\n"
    "• `.summary r [N]` / `.summary role [N]` - Summarize the current role\n"
    "• `.summary per [N]` / `.summary persona [N]` - Summarize the active persona\n"
    "• `.summary char [N]` / `.summary all [N]` - Summarize the story characters (story) or the role and persona (chat)\n"
    "• `.summary chat [N]` / `.summary conversation [N]` - Summarize the current conversation"
)


async def summary_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Unified summary dispatcher.

    Usage:
      .summary r [N] / .summary role [N]      - Role summary
      .summary per [N] / .summary persona [N] - User persona summary
      .summary char [N] / .summary all [N]    - Story characters (story) or role + persona (chat)
      .summary chat [N]                      - Conversation recap
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    args = list(context.args or [])

    if not args:
        await reply_and_log(update, SUMMARY_USAGE, bot=bot)
        return

    target = args[0].lower()
    rest = args[1:]

    if target in ("r", "role"):
        context.args = rest
        await role_summary_command(update, context)
    elif target in ("per", "persona"):
        context.args = rest
        await persona_summary_command(update, context)
    elif target in ("char", "chars", "character", "characters", "all"):
        context.args = rest
        await character_summary_command(update, context)
    elif target in ("chat", "conversation"):
        context.args = rest
        await recap_command(update, context)
    else:
        await reply_and_log(
            update,
            f"❌ Unknown summary target `{args[0]}`.\n\n{SUMMARY_USAGE}",
            bot=bot,
        )


def extract_gist_id(input_str: str) -> str:
    """
    Extract gist ID from various input formats:
    - Plain gist ID: 30dd3afbbcbf2c42eb504f9361b41860
    - Full URL: https://gist.github.com/psychomate/30dd3afbbcbf2c42eb504f9361b41860
    - Full URL without username: https://gist.github.com/30dd3afbbcbf2c42eb504f9361b41860
    - Raw URL: https://gist.githubusercontent.com/psychomate/30dd3afbbcbf2c42eb504f9361b41860/raw/...
    """
    import re
    # Pattern to match gist ID (32+ hex characters)
    gist_id_pattern = r'([a-f0-9]{32,})'

    # Try to extract from URL first
    match = re.search(gist_id_pattern, input_str)
    if match:
        return match.group(1)

    # Fallback: return as-is (might be just the ID)
    return input_str.strip()


ROLE_TAG_PREFIX = "GOCHATAPPROLETAG_"
STORY_TAG_PREFIX = "GOCHATAPPSTORYTAG_"
PERSONA_TAG_PREFIX = "GOCHATAPPPERSONATAG_"
CHARACTER_TAG_PREFIX = "GOCHATAPPCHARACTERTAG_"


def _detect_gist_tag(files):
    """
    Return (role_tag, story_tag, persona_tag) filenames from a gist's files.

    Persona gists publish ``GOCHATAPPPERSONATAG_<name>_summary.txt`` next to the
    real persona file, so ``*_summary`` entries are skipped: the summary is a
    store blurb, not a persona.
    """
    role_tag = story_tag = persona_tag = None
    for filename in files:
        if ROLE_TAG_PREFIX in filename:
            role_tag = filename
        elif STORY_TAG_PREFIX in filename:
            story_tag = filename
        elif (PERSONA_TAG_PREFIX in filename
              and not Path(filename).stem.endswith("_summary")):
            persona_tag = filename
    return role_tag, story_tag, persona_tag


def _sanitize_persona_name(name):
    """
    Sanitize a persona name for the filesystem.

    Matches web_server._sanitize_role_name so a gist installed from chat and
    from browser.html end up with the same file names.
    """
    name = (name or "").strip().replace(" ", "_")
    name = re.sub(r"[^A-Za-z0-9_-]", "", name)
    name = re.sub(r"[_-]{2,}", "_", name)
    name = name.strip("_-")
    return name[:80] or "persona"


async def install_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Installs a story, role, or persona from a GitHub Gist using the GitHub API.

    Usage:
      .install <gist_id_or_url>                  story gists only
      .install role <gist_id_or_url>             install a role/character gist as a role
      .install persona <gist_id_or_url>          install a persona/character gist as a persona

    A plain `.install` is story-only because a character gist has two valid
    targets (role and persona) and the bot cannot guess which one the user
    wants. Character gists (GOCHATAPPCHARACTERTAG_*, see CHARACTER_TAG_PREFIX)
    and bare role/persona gists point the user at the explicit form instead.
    GOCHATAPPROLETAG_* installs into chats/roles/, GOCHATAPPSTORYTAG_* into
    stories/ and GOCHATAPPPERSONATAG_* into chats/personas/.
    Accepts full gist URLs or just the gist ID.
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    args = list(context.args)
    install_as = None
    if args and args[0].lower() in ("role", "persona"):
        install_as = args.pop(0).lower()
    if not args:
        await reply_and_log(
            update,
            "❌ Usage: `.install <story_link>`, "
            "`.install role <link>` or `.install persona <link>`",
        )
        return

    # Join all args in case URL was split (though Telegram usually keeps it as one arg)
    input_str = " ".join(args).strip()
    gist_id = extract_gist_id(input_str)

    # Get GitHub token from config for higher rate limits (5000/hr vs 60/hr)
    github_token = CONFIG.get("GITHUB_TOKEN")

    status_msg = await update.message.reply_text(f"⬇️ Fetching gist `{gist_id}` via GitHub API...")

    # Build headers with optional auth
    api_headers = {"User-Agent": "Vivid-Chat-Bot"}
    if github_token and github_token != "your-github-token":
        api_headers["Authorization"] = f"token {github_token}"

    try:
        if install_as:
            from .web_server import _install_persona_from_store, _install_role_from_store

            installer = (
                _install_role_from_store if install_as == "role"
                else _install_persona_from_store
            )
            result = await installer(gist_id)
            await status_msg.edit_text(
                f"✅ {result['item_type'].capitalize()} installed as {install_as}: "
                f"`{result['name']}`. Use `.{install_as}` to select it."
            )
            return

        # Fetch gist metadata from GitHub API
        api_url = f"https://api.github.com/gists/{gist_id}"
        req = urllib.request.Request(api_url, headers=api_headers)
        with urllib.request.urlopen(req, timeout=30) as response:
            gist_data = json.load(response)

        files = gist_data.get("files", {})
        if not files:
            await status_msg.edit_text("❌ No files found in gist.")
            return

        if any(
            Path(filename).name.startswith(CHARACTER_TAG_PREFIX)
            for filename in files
        ):
            await status_msg.edit_text(
                "❌ That is a character gist. Use "
                f"`.install role {gist_id}` or `.install persona {gist_id}`."
            )
            return

        # Detect role, story, or persona tag
        role_tag_filename, story_tag_filename, persona_tag_filename = _detect_gist_tag(files)

        # A plain `.install` only handles stories: role and persona gists need
        # the explicit target so the same gist can be installed either way.
        if role_tag_filename:
            await status_msg.edit_text(
                "❌ That is a role gist. Use "
                f"`.install role {gist_id}` to install it."
            )
            return
        if persona_tag_filename:
            await status_msg.edit_text(
                "❌ That is a persona gist. Use "
                f"`.install persona {gist_id}` to install it."
            )
            return
        if not story_tag_filename:
            await status_msg.edit_text(
                "❌ No story tag found (GOCHATAPPSTORYTAG_*). A plain "
                "`.install <link>` only installs stories - use "
                "`.install role <link>` or `.install persona <link>` for characters."
            )
            return

        # Download all files to temp directory
        with tempfile.TemporaryDirectory() as tmpdir:
            gist_root = Path(tmpdir) / gist_id
            gist_root.mkdir()

            # Build headers for raw file downloads
            raw_headers = {"User-Agent": "Vivid-Chat-Bot"}
            if github_token and github_token != "your-github-token":
                raw_headers["Authorization"] = f"token {github_token}"

            for filename, file_info in files.items():
                raw_url = file_info.get("raw_url")
                if raw_url:
                    file_path = gist_root / filename
                    file_path.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        req = urllib.request.Request(raw_url, headers=raw_headers)
                        urllib.request.urlretrieve(raw_url, file_path)
                    except Exception as e:
                        print(f"Failed to download {filename}: {e}")

            story_tag_file = gist_root / story_tag_filename
            await _install_story_from_gist(gist_id, gist_root, story_tag_file, status_msg, github_token)

    except urllib.error.HTTPError as e:
        if e.code == 404:
            await status_msg.edit_text(f"❌ Gist not found: `{gist_id}`")
        elif e.code == 403:
            await status_msg.edit_text(f"❌ GitHub API rate limit exceeded. Add GITHUB_TOKEN to config.yaml for higher limits (5000/hr vs 60/hr).")
        else:
            await status_msg.edit_text(f"❌ GitHub API error: {e.code} {e.reason}")
    except Exception as e:
        await status_msg.edit_text(f"❌ Install failed: {e}")


async def _install_role_from_gist(gist_id, gist_root, role_tag_file, status_msg, github_token=None):
    """Helper to install a role from gist files."""
    # Extract role name from tag file (e.g., GOCHATAPPROLETAG_assistant_nsfw.txt -> assistant_nsfw)
    role_name = role_tag_file.stem.replace("GOCHATAPPROLETAG_", "")
    full_name = f"{role_name}!{gist_id}"

    # Read role content
    role_content = role_tag_file.read_text(encoding='utf-8')

    # Look for image files (thumb.md, image_prompt.md) and the opening scene
    # sidecar. New gists publish opening_scene.md; opening_scene.txt is still
    # honoured so older gists keep installing their opening scene.
    thumb_md = None
    image_prompt_md = None
    opening_scene_candidates = {}
    for f in gist_root.rglob("*"):
        if f.is_file():
            if f.name == "thumb.md":
                thumb_md = f.read_text(encoding='utf-8')
            elif f.name == "image_prompt.md":
                image_prompt_md = f.read_text(encoding='utf-8')
            elif f.name in ("opening_scene.md", "opening_scene.txt"):
                opening_scene_candidates[f.name] = f.read_text(encoding='utf-8')

    opening_scene_content = (
        opening_scene_candidates.get("opening_scene.md")
        or opening_scene_candidates.get("opening_scene.txt")
    )

    # Save role text
    role_file = CHAT_ROLES_DIR / f"{full_name}.txt"
    role_file.write_text(role_content, encoding='utf-8')

    # Save opening scene if present
    if opening_scene_content:
        # Keep only the narrative scene, discard summary after ---
        clean_scene = opening_scene_content.split('\n---\n')[0].strip()
        opening_scene_file = CHAT_ROLES_DIR / f"{full_name}+opening_scene.md"
        opening_scene_file.write_text(clean_scene, encoding='utf-8')
        print(f"✅ Saved opening scene: {opening_scene_file.name}")

    # Build headers for image downloads
    img_headers = {'User-Agent': 'Mozilla/5.0'}
    if github_token and github_token != "your-github-token":
        img_headers['Authorization'] = f"token {github_token}"

    # Download and save images if thumb.md contains image URLs
    if thumb_md:
        img_urls = re.findall(r'src="([^"]+)"', thumb_md)
        for i, url in enumerate(img_urls):
            try:
                # Extract file extension from URL (default to .jpg)
                parsed_url = urllib.parse.urlparse(url)
                ext = os.path.splitext(parsed_url.path)[1]
                if not ext:
                    ext = ".jpg"
                img_name = f"{full_name}{ext}" if i == 0 else f"{full_name}_{i}{ext}"
                img_path = CHAT_ROLES_DIR / img_name

                # Use urllib with headers
                req = urllib.request.Request(url, headers=img_headers)
                with urllib.request.urlopen(req, timeout=30) as response:
                    img_path.write_bytes(response.read())
                print(f"✅ Downloaded role image: {img_name}")
            except Exception as e:
                print(f"⚠️ Failed to download role image from {url}: {e}")

    await status_msg.edit_text(f"✅ Role installed: `{full_name}.txt`\nUse `.role` to select it.")


async def _install_persona_from_gist(gist_id, gist_root, persona_tag_file, status_msg, github_token=None):
    """
    Helper to install a persona from gist files.

    Mirrors web_server._install_persona_from_store (used by browser.html) so the
    same gist yields the same files from either installer:
      chats/personas/<name>!<gist_id>.txt
      chats/personas/<name>!<gist_id>.<ext>              (image from thumb.md)
    """
    # Extract persona name from tag file (GOCHATAPPPERSONATAG_Mikey_T.txt -> Mikey_T)
    persona_name = persona_tag_file.stem.replace(PERSONA_TAG_PREFIX, "")
    persona_name = _sanitize_persona_name(persona_name)
    full_name = f"{persona_name}!{gist_id}"

    # Read persona content
    persona_content = persona_tag_file.read_text(encoding='utf-8')
    if not persona_content.strip():
        await status_msg.edit_text("❌ The persona file in this gist is empty.")
        return

    CHAT_PERSONAS_DIR.mkdir(parents=True, exist_ok=True)

    # Personas use the thumbnail, but opening scenes belong to roles.
    thumb_md = None
    for f in gist_root.rglob("*"):
        if f.is_file():
            if f.name == "thumb.md":
                thumb_md = f.read_text(encoding='utf-8')

    # Save persona text
    persona_file = CHAT_PERSONAS_DIR / f"{full_name}.txt"
    persona_file.write_text(persona_content, encoding='utf-8')

    # Build headers for image downloads
    img_headers = {'User-Agent': 'Mozilla/5.0'}
    if github_token and github_token != "your-github-token":
        img_headers['Authorization'] = f"token {github_token}"

    # Download and save images if thumb.md contains image URLs
    if thumb_md:
        img_urls = re.findall(r'src="([^"]+)"', thumb_md)
        for i, url in enumerate(img_urls):
            try:
                # Extract file extension from URL (default to .jpg)
                parsed_url = urllib.parse.urlparse(url)
                ext = os.path.splitext(parsed_url.path)[1]
                if not ext:
                    ext = ".jpg"
                img_name = f"{full_name}{ext}" if i == 0 else f"{full_name}_{i}{ext}"
                img_path = CHAT_PERSONAS_DIR / img_name

                # Use urllib with headers
                req = urllib.request.Request(url, headers=img_headers)
                with urllib.request.urlopen(req, timeout=30) as response:
                    img_path.write_bytes(response.read())
                print(f"✅ Downloaded persona image: {img_name}")
            except Exception as e:
                print(f"⚠️ Failed to download persona image from {url}: {e}")

    await status_msg.edit_text(
        f"✅ Persona installed: `{full_name}.txt`\nUse `.persona` to select it."
    )


async def _install_story_from_gist(gist_id, gist_root, story_tag_file, status_msg, github_token=None):
    """Helper to install a story from gist files."""
    # Read story metadata
    story_content = story_tag_file.read_text(encoding='utf-8')

    # Extract story name from tag file
    story_name = story_tag_file.stem.replace("GOCHATAPPSTORYTAG_", "")
    full_story_name = f"{story_name}!{gist_id}"

    # Create story directory
    story_dir = STORIES_DIR / full_story_name
    story_dir.mkdir(parents=True, exist_ok=True)

    # Create subdirectories
    (story_dir / "characters").mkdir(exist_ok=True)
    (story_dir / "storyelements").mkdir(exist_ok=True)
    (story_dir / "story_context").mkdir(exist_ok=True)
    (story_dir / "backups").mkdir(exist_ok=True)

    # Save story context (backstory)
    (story_dir / "story_context" / "context.txt").write_text(story_content, encoding='utf-8')

    # Build headers for image downloads
    img_headers = {'User-Agent': 'Mozilla/5.0'}
    if github_token and github_token != "your-github-token":
        img_headers['Authorization'] = f"token {github_token}"

    # Process all files
    # First pass: collect character names from character_*.txt files
    character_names = set()
    for f in gist_root.rglob("*"):
        if f.is_file() and f.name.startswith("character_") and f.suffix == ".txt":
            char_name = f.stem.replace("character_", "")
            character_names.add(char_name)
            (story_dir / "characters" / f"{char_name}.txt").write_text(f.read_text(encoding='utf-8'), encoding='utf-8')

    # Second pass: process thumb files and other files
    for f in gist_root.rglob("*"):
        if not f.is_file():
            continue

        # Character thumb files - match both character_*_thumb.md and *_thumb.md for known characters
        if "thumb" in f.name and f.suffix == ".md" and f.name != "thumb.md":
            # Try to extract character name
            stem = f.stem.replace("_thumb", "")
            # Check if it matches a known character (with or without character_ prefix)
            char_name = None
            if stem in character_names:
                char_name = stem
            elif stem.startswith("character_") and stem[10:] in character_names:
                char_name = stem[10:]

            if char_name:
                thumb_content = f.read_text(encoding='utf-8')
                img_urls = re.findall(r'src="([^"]+)"', thumb_content)
                for url in img_urls:
                    try:
                        req = urllib.request.Request(url, headers=img_headers)
                        with urllib.request.urlopen(req, timeout=30) as response:
                            (story_dir / "characters" / f"{char_name}.jpg").write_bytes(response.read())
                    except Exception:
                        pass

        # Story element files
        elif f.name.startswith("storyelement_") and f.suffix == ".txt":
            elem_name = f.stem.replace("storyelement_", "")
            (story_dir / "storyelements" / f"{elem_name}.txt").write_text(f.read_text(encoding='utf-8'), encoding='utf-8')

        # Story thumb
        elif f.name == "thumb.md":
            thumb_content = f.read_text(encoding='utf-8')
            img_urls = re.findall(r'src="([^"]+)"', thumb_content)
            for url in img_urls:
                try:
                    req = urllib.request.Request(url, headers=img_headers)
                    with urllib.request.urlopen(req, timeout=30) as response:
                        (story_dir / "thumb.jpg").write_bytes(response.read())
                except Exception:
                    pass

    await status_msg.edit_text(f"✅ Story installed: `{full_story_name}`\nUse `.story select {full_story_name}` to activate it.")


async def last_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays the last n messages from the chat history."""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    n = 3
    if context.args:
        try:
            n = int(context.args[0])
        except ValueError:
            await reply_and_log(update, "❌ Usage: `.last [n]` where n is a number.", bot=bot)
            return

    if not bot.chat_history:
        await reply_and_log(update, "📜 History is empty.", bot=bot)
        return

    history_slice = bot.chat_history[-n:]
    text = f"📜 **Showing last {len(history_slice)} messages (Bot: {bot.name}):**\n\n"

    for msg in history_slice:
        role_icon = "👤" if msg['role'] == 'user' else "🤖"
        if msg['role'] == 'system':
            role_icon = "⚙️"

        line = f"{role_icon} **{msg['role'].capitalize()}**:\n{msg['content']}\n\n"
        text += line

    await reply_and_log(update, text, bot=bot)


async def spicy_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Set or display the SPICY intensity level (1-5)."""
    if update.effective_user.id != get_telegram_user_id():
        return
    bot = get_bot(context, update)
    if not context.args:
        # display current
        peppers = "🌶️" * bot.smut_intensity
        await reply_and_log(update, f"🌶️ Current SPICY level: {bot.smut_intensity} {peppers}", bot=bot)
        return
    arg = context.args[0].lower()
    if arg in ["clear", "reset", "off", "none"]:
        bot.smut_intensity = 1
        bot.save_active_context_and_status()
        await reply_and_log(update, "🌶️ SPICY level reset to default (1) 🌶️", bot=bot)
        return
    if arg in ["help", "h", "?"]:
        # Display help with all spice levels - doesn't go to context
        from .config import SETTINGS_DIR
        intensity_dir = SETTINGS_DIR / "intensity_levels"
        lines = ["🌶️ **SPICY LEVELS** 🌶️\n"]
        for i in range(1, 6):
            peppers = "🌶️" * i
            level_file = intensity_dir / f"{i}.txt"
            desc = level_file.read_text(encoding="utf-8").strip() if level_file.exists() else "No description"
            # Remove the leading "1 | " from the file content
            if desc.startswith("1 | "):
                desc = desc[4:]
            lines.append(f"**Level {i}** {peppers}\n{desc}\n")
        lines.append("Usage: `.spicy [1-5]` | `.spicy clear` | `.spicy help`")
        await update.message.reply_text("\n".join(lines), parse_mode="Markdown")
        return
    try:
        val = int(arg)
        if val < 1 or val > 5:
            raise ValueError
        bot.smut_intensity = val
        bot.save_active_context_and_status()
        peppers = "🌶️" * val
        await reply_and_log(update, f"🌶️ SPICY level set to {val} {peppers}", bot=bot)
    except ValueError:
        await reply_and_log(update, "❌ Usage: `.spicy [1-5]` or `.spicy clear` to reset.", bot=bot)


async def length_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
Sets, displays, or clears target response length for the LLM.
Usage:
    .length [n] / .l [n]  - Instructs LLM to return response of ~n words
    .length clear         - Clears response length restriction
    .length               - Displays current response length setting
"""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if not context.args:
        if bot.response_length:
            await reply_and_log(update, f"📏 Current response length: ~{bot.response_length} words.", bot=bot)
        else:
            await reply_and_log(update, "📏 No response length limit set (default).", bot=bot)
        return

    arg = context.args[0].lower()
    if arg in ["clear", "reset", "off", "none"]:
        bot.response_length = None
        bot.save_active_context_and_status()
        await reply_and_log(update, "📏 Response length limit cleared.", bot=bot)
        return

    try:
        val = int(arg)
        if val <= 0:
            raise ValueError
        bot.response_length = val
        bot.save_active_context_and_status()
        await reply_and_log(update, f"📏 Response length set to ~{val} words.", bot=bot)
    except ValueError:
        await reply_and_log(update, "❌ Usage: `.length [N]`, `.length clear`, or `.length` to display.", bot=bot)


async def char_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Manages story characters (only in story mode with active story).
    Usage: .char (list), .char [n/name] on/off, .char all off, .char save [name] [text], .char edit [n]
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if bot.current_mode != "story" or not bot.active_story:
        await reply_and_log(update, "❌ `.char` only works in story mode with an active story (`.story select <name>`).", bot=bot)
        return

    chars_dir = get_story_characters_dir(bot.active_story)
    if not chars_dir or not chars_dir.exists():
        chars_dir.mkdir(parents=True, exist_ok=True)

    char_files = sorted(list(chars_dir.glob("*.txt")))
    available_chars = [f.stem for f in char_files]

    if not context.args:
        text = f"👥 **Story Characters: {bot.active_story} (Bot: {bot.name})**\n---\n"
        if not available_chars:
            text += "No character files found in this story's `characters/`."
        for i, name in enumerate(available_chars):
            status = "✅ (ON)" if name in bot.active_characters else "❌ (OFF)"
            text += f"{i+1}. `{name}` {status}\n"
        text += "\nUse `.char [n/name] on/off`, `.char all off`, `.char save [name] [text]`, `.char edit [n]`"
        await reply_and_log(update, text, bot=bot)
        return

    arg1 = context.args[0].lower()

    if arg1 == "all" and len(context.args) > 1 and context.args[1].lower() == "off":
        bot.active_characters = []
        await reply_transient(update, context, "🧹 All story characters deactivated.")
        bot.save_active_context_and_status()
        return

    if len(context.args) >= 3 and arg1 == "save":
        target = context.args[1]
        content = " ".join(context.args[2:])
        (chars_dir / f"{target}.txt").write_text(content, encoding='utf-8')
        await reply_and_log(update, f"💾 Story character `{target}` saved.", bot=bot)
        return

    if arg1 == "edit" and len(context.args) > 1:
        try:
            idx = int(context.args[1]) - 1
            name = available_chars[idx]
            content = get_character_content(name, bot.active_story)
            text = f".char save {name} {content}"
            for i in range(0, len(text), 4000):
                await update.message.reply_text(text[i:i+4000])
            return
        except Exception:
            await reply_and_log(update, "❌ Use `.char edit [number]`", bot=bot)
            return

    target = None
    if arg1.isdigit():
        idx = int(arg1) - 1
        if 0 <= idx < len(available_chars):
            target = available_chars[idx]
    elif arg1 in available_chars:
        target = arg1

    if not target:
        await reply_and_log(update, "❌ Character not found.", bot=bot)
        return

    action = context.args[1].lower() if len(context.args) > 1 else "on"
    if action == "on":
        if target not in bot.active_characters:
            bot.active_characters.append(target)
        await reply_transient(update, context, f"👤 Story character `{target}` activated.")
    elif action == "off":
        if target in bot.active_characters:
            bot.active_characters.remove(target)
        await reply_transient(update, context, f"👤 Story character `{target}` deactivated.")

    bot.save_active_context_and_status()


async def element_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Manages story elements (locations, items, props) - only in story mode with active story.
    Usage: .element (list), .element [n/name] on/off, .element all off, .element save [name] [text], .element edit [n]
    Aliases: .el
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    if bot.current_mode != "story" or not bot.active_story:
        await reply_and_log(update, "❌ `.element` only works in story mode with an active story (`.story select <name>`).", bot=bot)
        return

    elements_dir = get_story_elements_dir(bot.active_story)
    if not elements_dir or not elements_dir.exists():
        elements_dir.mkdir(parents=True, exist_ok=True)

    element_files = sorted(list(elements_dir.glob("*.txt")))
    available_elements = [f.stem for f in element_files]

    if not context.args:
        text = f"🏗️ **Story Elements: {bot.active_story} (Bot: {bot.name})**\n---\n"
        if not available_elements:
            text += "No element files found in this story's `storyelements/`."
        for i, name in enumerate(available_elements):
            status = "✅ (ON)" if name in bot.active_scenes else "❌ (OFF)"
            text += f"{i+1}. `{name}` {status}\n"
        text += "\nUse `.element [n/name] on/off`, `.element all off`, `.element save [name] [text]`, `.element edit [n]`"
        await reply_and_log(update, text, bot=bot)
        return

    arg1 = context.args[0].lower()

    if arg1 == "all" and len(context.args) > 1 and context.args[1].lower() == "off":
        bot.active_scenes = []
        await reply_transient(update, context, "🧹 All story elements deactivated.")
        bot.save_active_context_and_status()
        return

    if len(context.args) >= 3 and arg1 == "save":
        target = context.args[1]
        content = " ".join(context.args[2:])
        (elements_dir / f"{target}.txt").write_text(content, encoding='utf-8')
        await reply_and_log(update, f"💾 Story element `{target}` saved.", bot=bot)
        return

    if arg1 == "edit" and len(context.args) > 1:
        try:
            idx = int(context.args[1]) - 1
            name = available_elements[idx]
            content = get_element_content(name, bot.active_story)
            text = f".element save {name} {content}"
            for i in range(0, len(text), 4000):
                await update.message.reply_text(text[i:i+4000])
            return
        except Exception:
            await reply_and_log(update, "❌ Use `.element edit [number]`", bot=bot)
            return

    target = None
    if arg1.isdigit():
        idx = int(arg1) - 1
        if 0 <= idx < len(available_elements):
            target = available_elements[idx]
    elif arg1 in available_elements:
        target = arg1

    if not target:
        await reply_and_log(update, "❌ Element not found.", bot=bot)
        return

    action = context.args[1].lower() if len(context.args) > 1 else "on"
    if action == "on":
        if target not in bot.active_scenes:
            bot.active_scenes.append(target)
        await reply_transient(update, context, f"🏗️ Story element `{target}` activated.")
    elif action == "off":
        if target in bot.active_scenes:
            bot.active_scenes.remove(target)
        await reply_transient(update, context, f"🏗️ Story element `{target}` deactivated.")

    bot.save_active_context_and_status()


async def mf_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Filters models by partial name and allows selection from the filtered list.

Works on any provider that can list models (Ollama, OpenRouter, llama.cpp,
Gemini, NVIDIA NIM, ...).

Usage:
    .mf [partial_name]  - Filter models by partial name and show/store the filtered list
    .mf [n]             - Select model by index from the stored filtered list
    .mf next|prev       - Cycle through the stored filtered list
    .mf                 - Show the current stored filtered list
"""
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    provider = providers.get(bot.current_provider)
    if not provider:
        provider_name = escape_markdown(bot.current_provider)
        await reply_and_log(update, f"❌ Provider '{provider_name}' not found.", bot=bot)
        return

    display_name = provider.get_display_name()

    # Initialize filtered_models on bot if not exists
    if not hasattr(bot, 'filtered_models'):
        bot.filtered_models = []

    # `.mf` with no arguments only re-displays the stored list, so no provider call is needed
    if not context.args:
        if not bot.filtered_models:
            await reply_and_log(update, f"ℹ️ No filtered model list stored. Use `.mf [partial_name]` to filter models.", bot=bot)
            return

        text = f"🔍 **Filtered Models (`{display_name}` - Bot: {bot.name}):**\n"
        for i, name in enumerate(bot.filtered_models):
            active = " ✅" if name == bot.current_model else ""
            text += f"{i+1}. `{name}`{active}\n"
        await reply_and_log(update, text, bot=bot)
        return

    try:
        all_models = await provider.list_models()
        all_models.sort()
    except Exception as e:
        await reply_and_log(update, f"❌ Failed to list models on `{display_name}`: {e}", bot=bot)
        return

    if not all_models:
        await reply_and_log(
            update,
            f"⚠️ `{display_name}` does not expose a model list, so `.mf` is unavailable.",
            bot=bot,
        )
        return

    # Selection/cycling works on the stored filtered list, falling back to every listed model
    pool = bot.filtered_models or all_models

    arg = context.args[0]
    sub_cmd = arg.lower()

    # Cycle through the pool (.mf next / .mf prev)
    if sub_cmd in ("next", "prev"):
        step = 1 if sub_cmd == "next" else -1
        try:
            current_index = pool.index(bot.current_model)
        except ValueError:
            current_index = -1 if step == 1 else 0
        bot.current_model = pool[(current_index + step) % len(pool)]
        bot.save_active_context_and_status()
        await reply_transient(update, context, f"🧠 Switched to model: `{bot.current_model}`")
        return

    # Check if argument is a number (index selection)
    try:
        index = int(sub_cmd) - 1
    except ValueError:
        index = None

    if index is not None:
        if 0 <= index < len(pool):
            bot.current_model = pool[index]
            bot.save_active_context_and_status()
            await reply_transient(update, context, f"🧠 Switched to model: `{bot.current_model}`")
        else:
            await reply_and_log(update, "❌ Invalid model number.", bot=bot)
        return

    # Not a number, treat as partial model name for filtering
    partial_name = sub_cmd
    filtered = [m for m in all_models if partial_name in m.lower()]

    if not filtered:
        await reply_and_log(update, f"ℹ️ No models found matching `{arg}` on `{display_name}`.", bot=bot)
        return

    # Store the filtered list
    bot.filtered_models = filtered

    text = f"🔍 **Filtered Models (`{display_name}` - Bot: {bot.name})** — matching `{arg}`:\n"
    for i, name in enumerate(filtered):
        active = " ✅" if name == bot.current_model else ""
        text += f"{i+1}. `{name}`{active}\n"
    text += f"\nUse `.mf [number]` to select a model."
    await reply_and_log(update, text, bot=bot)


async def h_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await help_command(update, context)


async def c_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await context_command(update, context)


async def web_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Shows the local Vivid web dashboard link."""
    if update.effective_user.id != get_telegram_user_id():
        return

    port = int(os.environ.get("VIVID_WEB_PORT", "3030"))
    web_url = f"http://localhost:{port}"
    await reply_and_log(
        update,
        f"🌐 **Vivid Web Dashboard**\n{web_url}",
        bot=get_bot(context, update),
    )


BIO_TYPE_ALIASES = {
    "r": "role",
    "role": "role",
    "p": "persona",
    "persona": "persona",
}

BIO_USAGE = (
    "📇 **Bio**\n"
    "Usage: `.bio <r|role> [N|NAME]` or `.bio <p|persona> [N|NAME]`\n"
    "The type parameter (`r`/`role` or `p`/`persona`) tells `.bio` which "
    "definition to look up.\n"
    "Examples: `.bio r` (current role), `.bio p` (current persona), "
    "`.bio 2 p`, `.bio Alice r`, `.bio role 3`"
)


def _parse_bio_args(tokens):
    """Return ``(kind, target)`` for ``.bio`` tokens, or ``(None, None)``."""
    aliases = BIO_TYPE_ALIASES
    first = aliases.get(tokens[0].casefold())
    last = aliases.get(tokens[-1].casefold()) if len(tokens) > 1 else None
    if first and not last:
        return first, " ".join(tokens[1:]).strip()
    if last:
        return last, " ".join(tokens[:-1]).strip()
    if first:
        return first, ""
    return None, None


def _find_bio_definition(files, token):
    """Find a role/persona file by index, exact name, or unique prefix."""
    token = str(token or "").strip()
    if not token:
        return None
    if token.isdigit():
        index = int(token) - 1
        return files[index] if 0 <= index < len(files) else None

    wanted = bio_link.compact_name(token)
    if not wanted:
        return None

    exact = []
    prefix = []
    for path in files:
        base = path.stem.split("!", 1)[0]
        names = [
            path.stem,
            base,
            base.replace("_", " ").replace("-", " "),
            format_role_display(path.stem),
        ]
        keys = [bio_link.compact_name(name) for name in names]
        keys = [key for key in keys if key]
        if wanted in keys:
            exact.append(path)
        elif any(key.startswith(wanted) for key in keys):
            prefix.append(path)
    if len(exact) == 1:
        return exact[0]
    if not exact and len(prefix) == 1:
        return prefix[0]
    return None


def _bio_match_names(stem, path=None):
    """Names a gist record may use for an installed definition."""
    base = stem.split("!", 1)[0]
    names = [
        base,
        base.replace("_", " ").replace("-", " "),
        format_role_display(stem),
    ]
    if path is not None:
        try:
            head = path.read_text(encoding="utf-8", errors="ignore")[:1200]
            match = re.search(r"^\s*Name\s*:\s*(.+)$", head, re.MULTILINE | re.IGNORECASE)
            if match:
                names.append(match.group(1).strip())
        except Exception:
            pass
    return names


async def bio_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Open the gist record for a role or persona in the browser and chat.

    Usage: ``.bio <r|role> [N|NAME]`` / ``.bio <p|persona> [N|NAME]``
    (``.bio [N|NAME] r|role|p|persona`` is accepted too).
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)
    args = getattr(context, "args", None) or []
    tokens = [str(arg).strip() for arg in args if str(arg).strip()]
    if not tokens:
        await reply_and_log(update, BIO_USAGE, bot=bot)
        return

    kind, target = _parse_bio_args(tokens)
    if not kind:
        await reply_and_log(
            update,
            "❌ `.bio` needs a type parameter: `r`/`role` or `p`/`persona`.\n\n"
            + BIO_USAGE,
            bot=bot,
        )
        return

    if kind == "role":
        files = get_chat_role_files(CHAT_ROLES_DIR)
        current = bot.current_role
        label = "Role"
        list_cmd = ".role"
    else:
        files = get_chat_persona_files(CHAT_PERSONAS_DIR)
        current = bot.current_persona
        label = "Persona"
        list_cmd = ".persona"

    if target:
        path = _find_bio_definition(files, target)
        if path is None:
            await reply_and_log(
                update,
                f"❌ {label} `{target}` not found. "
                f"Use `{list_cmd}` to see available {kind}s.",
                bot=bot,
            )
            return
        stem = path.stem
    else:
        if not current:
            await reply_and_log(
                update,
                f"❌ No active {kind}. Use `{list_cmd}` to select one or pass "
                f"a name/number: `.bio {kind} [N|NAME]`.",
                bot=bot,
            )
            return
        stem = current
        path = next((item for item in files if item.stem == stem), None)

    display_name = format_role_display(stem)
    gist_id = bio_link.installed_gist_id(stem)
    if not gist_id:
        await reply_and_log(
            update,
            f"📇 **{label}: {display_name}**\n"
            f"`{display_name}` is a local {kind} with no gist record to open.",
            bot=bot,
        )
        return

    record_file = await bio_link.resolve_record_file(
        gist_id, _bio_match_names(stem, path), kind
    )
    url = bio_link.build_gist_url(gist_id, record_file)
    opened = bio_link.open_in_browser(url)

    lines = [f"📇 **{label}: {display_name}**"]
    if record_file:
        lines.append(f"Record: `{record_file}`")
    lines.append(url)
    lines.append(
        "Opened in your browser."
        if opened
        else "Could not open a browser automatically - open the link above."
    )
    await reply_and_log(update, "\n".join(lines), bot=bot)


async def open_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Loads the opening scene for the current role, displays it to the user,
    and adds it to the conversation as an assistant turn so it is sent to the
    LLM (and saved to the context file) with the user's next reply.
    Usage: .open
    """
    if update.effective_user.id != get_telegram_user_id():
        return

    bot = get_bot(context, update)

    if bot.current_mode != "chat":
        await reply_and_log(update, "❌ `.open` only works in chat mode.", bot=bot)
        return

    if not bot.current_role:
        await reply_and_log(update, "❌ No active role. Use `.role` to select one first.", bot=bot)
        return

    opening_scene = get_opening_scene(bot.current_role)
    if not opening_scene:
        display_name = format_role_display(bot.current_role)
        await reply_and_log(update, f"❌ No opening scene found for role `{display_name}`.", bot=bot)
        return

    # Store the scene as a real assistant turn. handle_message sends
    # `chat_history[1:]` and rebuilds the system prompt from disk on every
    # turn, so writing into chat_history[0] would never reach the model. An
    # assistant entry is part of the payload, lands in the context file, and
    # reloads with the conversation.
    if not bot.chat_history:
        bot.chat_history.append({
            "role": "system",
            "content": build_full_system_prompt(bot),
            "msg_ids": [],
            "is_command": False,
        })

    last_msg = bot.chat_history[-1]
    already_loaded = (
        last_msg.get("role") == "assistant"
        and last_msg.get("content", "").strip() == opening_scene.strip()
    )

    if not already_loaded:
        bot.chat_history.append({
            "role": "assistant",
            "content": opening_scene,
            "msg_ids": [],
            "is_command": False,
        })

    # Display the scene to the user. `reply_and_log` saves the session and
    # attaches the Telegram message ids to the assistant turn added above, so
    # `.del` / `.clean` can remove it again.
    await reply_and_log(update, f"📖 **Opening Scene:**\n\n{opening_scene}", bot=bot)

    # Voice mode: narrate the scene as a voice note too, so opening a role
    # sounds the same as a normal bot reply.
    await send_voice_for_text(update, opening_scene, bot)

    if not already_loaded:
        bot.save_active_context_and_status()
        bot.rewrite_log_from_history()

    display_name = format_role_display(bot.current_role)
    if already_loaded:
        notice = f"ℹ️ Opening scene already in context for `{display_name}`."
    else:
        notice = f"✅ Opening scene added to context for `{display_name}`. You can now respond to it."
    await reply_transient(update, context, notice)


LAZY_COMMAND_MAP = {
    "help": help_command, "h": h_command,
    "role": role_command, "r": r_command, "reload": reload_role_command,
    "roles": roles_command,
    "persona": persona_command, "per": persona_command,
    "image": image_command,
    "provider": provider_command, "p": p_command,
    "model": model_command, "m": m_command,
    "think": toggle_think, "verbose": toggle_verbose, "v": toggle_verbose,
    "trace": toggle_trace, "voice": toggle_voice, "lazy": toggle_lazy, "lz": toggle_lazy,
    "punct": toggle_punct, "punctuation": toggle_punct,
    "nar": nar_command, "narrator": narrator_command,
    "rs": role_summary_command, "rolesummary": role_summary_command,
    "summary": summary_command,
    "mf": mf_command, "modelsfiltered": mf_command,
    "clear": clear_actions, "clean": clear_actions, "cl": clear_actions,
    "spicy": spicy_command,
    "del": delete_last_message, "context": context_command, "c": c_command,
    "recap": recap_command, "story": story_command,
    "stories": stories_command, "st": st_command,
    "last": last_command, "length": length_command, "len": length_command, "l": length_command, "ask": ask_command,
    "mode": mode_command, "mo": mode_command,
    "status": status_command, "s": s_command,
    "resend": resend_last_message, "retry": resend_last_message, "char": char_command,
    "element": element_command, "el": element_command,
    "install": install_command,
    "open": open_command,
    "bio": bio_command,
    "web": web_command,
}


async def _dispatch_spaced_dot_command(
    update: Update, context: ContextTypes.DEFAULT_TYPE, text: str
) -> bool:
    """Dispatch a known dot-command when whitespace follows the dot."""
    if len(text) < 3 or text[0] != "." or not text[1].isspace():
        return False

    parts = text[1:].split()
    if not parts:
        return False

    handler = LAZY_COMMAND_MAP.get(parts[0].lower())
    if handler is None:
        return False

    context.args = parts[1:]
    await handler(update, context)
    return True


async def handle_failed_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Catch-all for messages starting with a dot that do not match a
    registered command prefix.
    """
    text = update.message.text
    if await _dispatch_spaced_dot_command(update, context, text):
        return

    bot = get_bot(context, update)
    if text.startswith("."):
        error_text = (
            "⚠️ **Unknown Command or Typo Detected**\n"
            "It looks like you tried a command but added a space or typo. "
            "Please use `.help` to see valid commands."
        )
        await reply_and_log(update, error_text, is_command=True, bot=bot)
        return


def setup_handlers(app: Application):
    """Configures handlers on an application instance."""
    app.add_handler(PrefixHandler(".", "help", help_command))
    app.add_handler(PrefixHandler(".", "h", h_command))
    app.add_handler(PrefixHandler(".", "role", role_command))
    app.add_handler(PrefixHandler(".", "r", r_command))
    app.add_handler(PrefixHandler(".", "reload", reload_role_command))
    app.add_handler(PrefixHandler(".", "persona", persona_command))
    app.add_handler(PrefixHandler(".", "per", persona_command))
    app.add_handler(PrefixHandler(".", "image", image_command))
    app.add_handler(PrefixHandler(".", "provider", provider_command))
    app.add_handler(PrefixHandler(".", "p", p_command))
    app.add_handler(PrefixHandler(".", "model", model_command))
    app.add_handler(PrefixHandler(".", "m", m_command))
    app.add_handler(PrefixHandler(".", "think", toggle_think))
    app.add_handler(PrefixHandler(".", "verbose", toggle_verbose))
    app.add_handler(PrefixHandler(".", "trace", toggle_trace))
    app.add_handler(PrefixHandler(".", "voice", toggle_voice))
    app.add_handler(PrefixHandler(".", "punct", toggle_punct))
    app.add_handler(PrefixHandler(".", "punctuation", toggle_punct))
    app.add_handler(PrefixHandler(".", "nar", nar_command))
    app.add_handler(PrefixHandler(".", "narrator", narrator_command))
    app.add_handler(PrefixHandler(".", "lazy", toggle_lazy))
    app.add_handler(PrefixHandler(".", "lz", toggle_lazy))
    app.add_handler(PrefixHandler(".", "v", toggle_verbose))
    app.add_handler(PrefixHandler(".", "rs", role_summary_command))
    app.add_handler(PrefixHandler(".", "rolesummary", role_summary_command))
    app.add_handler(PrefixHandler(".", "summary", summary_command))
    app.add_handler(PrefixHandler(".", "mf", mf_command))
    app.add_handler(PrefixHandler(".", "modelsfiltered", mf_command))
    app.add_handler(PrefixHandler(".", "clear", clear_actions))
    app.add_handler(PrefixHandler(".", "clean", clear_actions))
    app.add_handler(PrefixHandler(".", "cl", clear_actions))
    app.add_handler(PrefixHandler(".", "del", delete_last_message))
    app.add_handler(PrefixHandler(".", "context", context_command))
    app.add_handler(PrefixHandler(".", "c", c_command))
    app.add_handler(PrefixHandler(".", "recap", recap_command))
    app.add_handler(PrefixHandler(".", "story", story_command))
    app.add_handler(PrefixHandler(".", "stories", stories_command))
    app.add_handler(PrefixHandler(".", "st", st_command))
    app.add_handler(PrefixHandler(".", "roles", roles_command))
    app.add_handler(PrefixHandler(".", "last", last_command))
    app.add_handler(PrefixHandler(".", "length", length_command))
    app.add_handler(PrefixHandler(".", "len", length_command))
    app.add_handler(PrefixHandler(".", "l", length_command))
    app.add_handler(PrefixHandler(".", "ask", ask_command))
    app.add_handler(PrefixHandler(".", "mode", mode_command))
    app.add_handler(PrefixHandler(".", "mo", mode_command))
    app.add_handler(PrefixHandler(".", "status", status_command))
    app.add_handler(PrefixHandler(".", "s", s_command))
    app.add_handler(PrefixHandler(".", "resend", resend_last_message))
    app.add_handler(PrefixHandler(".", "retry", resend_last_message))
    app.add_handler(PrefixHandler(".", "char", char_command))
    app.add_handler(PrefixHandler(".", "element", element_command))
    app.add_handler(PrefixHandler(".", "el", element_command))
    app.add_handler(PrefixHandler(".", "install", install_command))
    app.add_handler(PrefixHandler(".", "open", open_command))
    app.add_handler(PrefixHandler(".", "bio", bio_command))
    app.add_handler(PrefixHandler(".", "web", web_command))
    app.add_handler(PrefixHandler(".", "spicy", spicy_command))
    app.add_handler(MessageHandler(filters.Regex(r"^\.help(\s|$)"), help_command))
    app.add_handler(MessageHandler(filters.Regex(r"^\.h(\s|$)"), h_command))
    app.add_handler(MessageHandler(filters.Regex(r"^\."), handle_failed_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))


async def run_all_bots(bot_instances: List[BotInstance]):
    """Initializes and starts polling for all bots concurrently."""
    for bot in bot_instances:
        await bot.app.initialize()
        BOT_INSTANCES_BY_ID[bot.app.bot.id] = bot
        await bot.app.start()
        await bot.app.updater.start_polling(drop_pending_updates=True)
        print(f"--- Bot Active: {bot.name} (Role: {bot.current_role}, Mode: {bot.current_mode}) ---")

    print(f"✅ All {len(bot_instances)} bot(s) started and listening!")

    try:
        while True:
            await asyncio.sleep(1)
    except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
        pass
    finally:
        print("\nStopping all bots...")
        for bot in bot_instances:
            try:
                if bot.app.updater and bot.app.updater.running:
                    await bot.app.updater.stop()
                if bot.app.running:
                    await bot.app.stop()
                await bot.app.shutdown()
            except Exception as e:
                print(f"Error stopping bot {bot.name}: {e}")


def main():
    global tracker, BOT_INSTANCES, BOT_INSTANCES_BY_TOKEN, BOT_INSTANCES_BY_ID

    tracker = BotUsageTracker(SETTINGS_DIR / "bot_assignments.json")
    tracker.load()

    tokens = CONFIG.get("TELEGRAM_TOKENS", {})
    if not tokens:
        single_token = CONFIG.get("TELEGRAM_TOKEN")
        if single_token:
            tokens = {"bot": single_token}

    if not tokens:
        print("❌ Error: No TELEGRAM_TOKENS found in config.yaml.")
        return

    # If CLI arg provided, only run that specific bot (e.g. python vivid.py chat1)
    if len(sys.argv) > 1 and sys.argv[1] in tokens:
        target_tokens = {sys.argv[1]: tokens[sys.argv[1]]}
    else:
        target_tokens = tokens

    bot_instances = []
    for bot_name, token in target_tokens.items():
        if not token or token.startswith("your-"):
            print(f"⚠️ Skipping bot '{bot_name}': Invalid or placeholder token.")
            continue
        bot = BotInstance(name=bot_name, token=token)
        app = (
            Application.builder()
            .token(bot.token)
            .read_timeout(60)
            .write_timeout(60)
            .connect_timeout(60)
            .build()
        )
        setup_handlers(app)
        app.bot_data["bot_instance"] = bot
        bot.app = app
        BOT_INSTANCES[bot_name] = bot
        BOT_INSTANCES_BY_TOKEN[token] = bot
        bot.init_state(tracker)
        bot_instances.append(bot)

    if not bot_instances:
        print("❌ Error: No valid bots initialized.")
        return

    try:
        asyncio.run(run_all_bots(bot_instances))
    except (KeyboardInterrupt, SystemExit):
        print("\nBots stopped.")


if __name__ == "__main__":
    main()
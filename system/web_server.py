"""
Web server with aiohttp - serves dashboard and web chat UI.
All web-specific code lives here, NOT in vivid.py.
"""

import base64
import binascii
import asyncio
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import aiohttp
from aiohttp import web
from aiohttp.web import Request, Response

from .config import (
    BASE_DIR,
    CHAT_CONFIG_DIR,
    CHAT_CONTEXT_DIR,
    CHAT_PERSONAS_DIR,
    CHAT_ROLES_DIR,
    CONFIG,
    CONFIG_PATH,
    AI_PROVIDERS,
    STORIES_DIR,
    get_imgbb_api_key,
    providers,
    provider_display_info,
    providers_config,
    reload_config,
    write_config,
    TELEGRAM_USER_ID,
    BOT_INSTANCES,
)
from .bot_instance import BotInstance
from .providers import create_provider
from .character_generator import generate_character_details, load_allowed_character_tags
from .character_image import (
    CharacterImageError,
    MAX_IMAGE_UPLOAD_BYTES,
    OUTPUT_SIZE as CHARACTER_IMAGE_OUTPUT_SIZE,
    character_image_to_jpeg,
    process_character_image,
)
from .chat_files import (
    find_chat_persona_file,
    get_chat_persona_files,
    get_chat_role_files,
)

# Shared Perchance image-prompt instructions (identical for Role Maker and the
# SpicyChat converter), re-exported here because tests and pages read them from
# this module.
from tools.image_prompt_rules import (
    IMAGE_PROMPT_DETAILS,
    IMAGE_PROMPT_RULES,
    image_prompt_fallback,
)

# Prompt loader for externalized LLM prompts
from .prompt_loader import (
    get_role_maker_role_generation,
    get_role_maker_opening_scene_enhance,
    get_role_maker_image_prompt_fallback,
    get_image_prompt_rules,
    get_image_prompt_details,
)


# Path to web static files
WEB_DIR = BASE_DIR / "web"
ROLE_TEMPLATES_DIR = WEB_DIR / "role_templates"
PERSONA_TEMPLATES_DIR = WEB_DIR / "persona_templates"
USER_PERSONA_TEMPLATES_DIR = WEB_DIR / "user" / "persona_templates"

# Ensure persona template directories exist
PERSONA_TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
USER_PERSONA_TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

# --- Community store (GitHub Gist) -----------------------------------------
# The browser at /browse reads the community role/story database published in a
# public gist. Fetching it server-side keeps the GitHub rate limit on the app
# (optionally authenticated with GITHUB_TOKEN) instead of the visitor's IP.
STORE_GIST_ID = "4f4cde4c3ff29da02a89a613e039f900"
STORE_DB_FILENAME = "db_chatgo.json"
STORE_CACHE_TTL = 300  # seconds
STORE_GIST_ID_RE = re.compile(r"([0-9a-fA-F]{16,})")
STORE_INSTALLED_SUFFIX_RE = re.compile(r"!([0-9a-fA-F]{16,})$")
# Gist file prefixes that say what a store item is. Characters are the odd ones
# out: a single GOCHATAPPCHARACTERTAG_* gist can be installed *either* as a role
# or as a persona, so both installers accept it.
ROLE_TAG_PREFIX = "GOCHATAPPROLETAG_"
PERSONA_TAG_PREFIX = "GOCHATAPPPERSONATAG_"
CHARACTER_TAG_PREFIX = "GOCHATAPPCHARACTERTAG_"
_store_cache = {"fetched_at": 0.0, "data": None}


def _live_user_id() -> int:
    """Telegram user id from the live CONFIG (reflects setup-page reloads)."""
    return int(CONFIG.get("TELEGRAM_USER_ID", TELEGRAM_USER_ID) or 0)


async def index(request: Request) -> Response:
    """Serve the main dashboard page."""
    index_file = WEB_DIR / "index.html"
    if index_file.exists():
        return web.FileResponse(index_file)
    return web.Response(text="Dashboard not found. Create web/index.html", status=404)


async def chat_page(request: Request) -> Response:
    """Serve the web chat interface."""
    chat_file = WEB_DIR / "chat.html"
    if chat_file.exists():
        return web.FileResponse(chat_file)
    return web.Response(text="Chat page not found. Create web/chat.html", status=404)


# --- API Endpoints ---

async def api_bots(request: Request) -> Response:
    """List all bot instances with their current state."""
    bots_data = []
    for name, bot in BOT_INSTANCES.items():
        bots_data.append({
            "name": bot.name,
            "provider": bot.current_provider,
            "model": bot.current_model,
            "role": bot.current_role,
            "persona": bot.current_persona,
            "mode": bot.current_mode,
            "active_story": bot.active_story,
            "active_characters": bot.active_characters,
            "active_scenes": bot.active_scenes,
            "context_limit": bot.context_limit,
            "lazy_mode": bot.lazy_mode,
            "think_mode": bot.think_mode,
            "verbose_mode": bot.verbose_mode,
            "trace_mode": bot.trace_mode,
            "voice_mode": bot.voice_mode,
            "total_messages_sent": bot.total_messages_sent,
            "history_length": len(bot.chat_history),
        })
    return web.json_response({"bots": bots_data})


async def api_bot_status(request: Request) -> Response:
    """Get detailed status for a specific bot."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    from .bot_instance import get_bot_status_dict
    return web.json_response(get_bot_status_dict(bot))


async def api_bot_history(request: Request) -> Response:
    """Get chat history for a specific bot."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    limit = int(request.query.get("limit", 100))
    history = bot.chat_history[-limit:] if bot.chat_history else []

    return web.json_response({
        "bot": bot_name,
        "history": history,
        "total_messages": len(bot.chat_history)
    })


async def api_send_message(request: Request) -> Response:
    """Send a message to a bot from the web UI."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    try:
        data = await request.json()
        message = data.get("message", "").strip()
        if not message:
            return web.json_response({"error": "Empty message"}, status=400)

        from .handlers import handle_message
        from telegram import Update
        from telegram.ext import ContextTypes
        import time

        class MockMessage:
            def __init__(self, text):
                self.text = text
                self.message_id = int(time.time() * 1000)
            
            async def reply_text(self, text, parse_mode=None):
                class MockSent:
                    def __init__(self, text):
                        self.message_id = int(time.time() * 1000) + 1
                        self.text = text
                return MockSent(text)

        class MockChat:
            id = 12345

        class MockUpdate:
            def __init__(self, message_text):
                self.message = MockMessage(message_text)
                self.effective_chat = MockChat()
                self.effective_user = type('obj', (object,), {'id': _live_user_id()})()

        class MockBot:
            async def send_chat_action(self, chat_id, action):
                pass

        class MockContext:
            def __init__(self, bot_instance):
                self.bot = MockBot()
                self.bot_data = {"bot_instance": bot_instance}
                self.args = []

        mock_update = MockUpdate(message)
        mock_context = MockContext(bot)

        await handle_message(mock_update, mock_context, incoming_text=message)

        response = ""
        if bot.chat_history and bot.chat_history[-1]["role"] == "assistant":
            response = bot.chat_history[-1]["content"]

        return web.json_response({
            "success": True,
            "bot": bot_name,
            "response": response,
            "history_length": len(bot.chat_history)
        })

    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_switch_role(request: Request) -> Response:
    """Switch role for a bot."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    try:
        data = await request.json()
        role = data.get("role")
        if not role:
            return web.json_response({"error": "Role name required"}, status=400)

        success, error = await bot.switch_role(role)
        if not success:
            return web.json_response({"error": error}, status=400)

        return web.json_response({
            "success": True,
            "bot": bot_name,
            "role": bot.current_role
        })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_switch_provider(request: Request) -> Response:
    """Switch provider for a bot."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    try:
        data = await request.json()
        provider = data.get("provider")
        if not provider or provider not in providers:
            return web.json_response({"error": "Invalid provider"}, status=400)

        bot.current_provider = provider
        bot.save_active_context_and_status()

        return web.json_response({
            "success": True,
            "bot": bot_name,
            "provider": bot.current_provider
        })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_switch_model(request: Request) -> Response:
    """Switch model for a bot."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    try:
        data = await request.json()
        model = data.get("model")
        if not model:
            return web.json_response({"error": "Model name required"}, status=400)

        provider = providers.get(bot.current_provider)
        if not provider:
            return web.json_response({"error": "No provider selected"}, status=400)

        models = await provider.list_models()
        if model not in models:
            return web.json_response({"error": f"Model '{model}' not available on current provider"}, status=400)

        bot.current_model = model
        bot.save_active_context_and_status()

        return web.json_response({
            "success": True,
            "bot": bot_name,
            "model": bot.current_model
        })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_providers(request: Request) -> Response:
    """List all available providers."""
    providers_list = []
    for name in AI_PROVIDERS:
        providers_list.append({
            "name": name,
            "display": provider_display_info.get(name, name)
        })
    return web.json_response({"providers": providers_list})


async def api_models(request: Request) -> Response:
    """List models for a specific provider."""
    provider_name = request.match_info.get("provider")
    provider = providers.get(provider_name)
    if not provider:
        return web.json_response({"error": f"Provider '{provider_name}' not found"}, status=404)

    try:
        models = await provider.list_models()
        return web.json_response({"provider": provider_name, "models": models})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_execute_command(request: Request) -> Response:
    """Execute a dot-command on a bot."""
    bot_name = request.match_info.get("name")
    bot = BOT_INSTANCES.get(bot_name)
    if not bot:
        return web.json_response({"error": f"Bot '{bot_name}' not found"}, status=404)

    try:
        data = await request.json()
        command = data.get("command", "").strip()
        if not command.startswith("."):
            command = "." + command
        command = re.sub(r"^\.\s+", ".", command)

        parts = command.split()
        cmd_name = parts[0][1:]
        args = parts[1:] if len(parts) > 1 else []

        from .handlers import LAZY_COMMAND_MAP
        if cmd_name not in LAZY_COMMAND_MAP:
            return web.json_response({"error": f"Unknown command: {cmd_name}"}, status=400)

        class MockContext:
            def __init__(self, bot_instance, args_list):
                self.bot_data = {"bot_instance": bot_instance}
                self.args = args_list

        class MockMessage:
            def __init__(self):
                self.text = command
                self.message_id = int(time.time() * 1000)
            
            async def reply_text(self, text, parse_mode=None):
                class MockSent:
                    def __init__(self):
                        self.message_id = int(time.time() * 1000) + 1
                return MockSent()

        class MockChat:
            id = 12345

        class MockUpdate:
            def __init__(self):
                self.message = MockMessage()
                self.effective_chat = MockChat()
                self.effective_user = type('obj', (object,), {'id': _live_user_id()})()

        mock_update = MockUpdate()
        mock_context = MockContext(bot, args)

        await LAZY_COMMAND_MAP[cmd_name](mock_update, mock_context)

        return web.json_response({
            "success": True,
            "bot": bot_name,
            "command": command
        })

    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


# --- Setup / config editor endpoints -----------------------------------------

# Mapping between the editor's provider "type" values and the pychat provider
# schema (provider type + default base URL).
_EDITOR_TYPES = {
    "ollama": ("ollama", "http://localhost:11434"),
    "ollama_cloud": ("ollama", "https://ollama.com"),
    "llamacpp": ("openai_compatible", "http://localhost:8080/v1"),
    "openrouter": ("openai_compatible", "https://openrouter.ai/api/v1"),
    "deepseek": ("openai_compatible", "https://api.deepseek.com/v1"),
    "nvidia": ("openai_compatible", "https://integrate.api.nvidia.com/v1"),
    "google": ("gemini", "https://generativelanguage.googleapis.com/"),
}


def _provider_to_editor(p: dict) -> dict:
    """Convert a pychat provider config dict into the setup editor's shape."""
    pychat_type = (p.get("type") or "ollama").lower()
    url = p.get("url") or ""
    low = url.lower()
    if pychat_type == "ollama":
        editor_type = "ollama_cloud" if "ollama.com" in low else "ollama"
    elif pychat_type == "gemini":
        editor_type = "google"
    elif "nvidia" in low:
        editor_type = "nvidia"
    elif "deepseek" in low:
        editor_type = "deepseek"
    elif "openrouter" in low:
        editor_type = "openrouter"
    elif "googleapis" in low or "generativelanguage" in low:
        editor_type = "google"
    else:
        editor_type = "llamacpp"
    return {
        "name": p.get("name", ""),
        "type": editor_type,
        "api_key": p.get("api_key", "") or "",
        "model": p.get("model", "") or "",
        "base": url,
        "api_base": url,
    }


def _editor_to_provider(row: dict, existing: dict) -> dict:
    """Convert a setup editor row into a pychat provider config dict.

    ``existing`` holds the current config for the same provider name (if any);
    unknown keys are preserved so hand-edited options survive a UI save.
    """
    editor_type = (row.get("type") or "ollama").lower()
    pychat_type, default_base = _EDITOR_TYPES.get(editor_type, ("openai_compatible", ""))
    base = (row.get("api_base") or row.get("base") or "").strip() or default_base

    cfg = dict(existing or {})
    cfg["name"] = (row.get("name") or "").strip()
    cfg["type"] = pychat_type
    if base:
        cfg["url"] = base
    else:
        cfg.pop("url", None)

    api_key = (row.get("api_key") or "").strip()
    if api_key:
        cfg["api_key"] = api_key
    else:
        cfg.pop("api_key", None)

    model = (row.get("model") or "").strip()
    if model:
        cfg["model"] = model
    else:
        cfg.pop("model", None)

    cfg.setdefault("show_on_provider_list", True)
    return cfg


def _ephemeral_config(row: dict) -> dict:
    """Build a throwaway provider config from an editor row (for test/models)."""
    editor_type = (row.get("type") or "ollama").lower()
    pychat_type, default_base = _EDITOR_TYPES.get(editor_type, ("openai_compatible", ""))
    base = (row.get("api_base") or row.get("base") or "").strip() or default_base
    cfg = {"name": row.get("name") or "test", "type": pychat_type, "url": base}
    if row.get("api_key"):
        cfg["api_key"] = row["api_key"]
    if row.get("model"):
        cfg["model"] = row["model"]
    return cfg


async def _list_models_for(row: dict):
    """Create a transient provider from an editor row and return its models."""
    cfg = _ephemeral_config(row)
    provider = create_provider(cfg["name"], cfg)
    try:
        return await provider.list_models()
    finally:
        client = getattr(provider, "client", None)
        close = getattr(client, "close", None)
        if close is not None:
            try:
                result = close()
                if hasattr(result, "__await__"):
                    await result
            except Exception:
                pass


async def api_config_get(request: Request) -> Response:
    """Return the current config in the shape expected by web/setup.js."""
    bots = [
        {"name": name, "token": token}
        for name, token in (CONFIG.get("TELEGRAM_TOKENS") or {}).items()
    ]
    editor_providers = [_provider_to_editor(p) for p in providers_config]
    return web.json_response({
        "user_id": CONFIG.get("TELEGRAM_USER_ID", 0),
        "debug": bool(CONFIG.get("DEBUG", False)),
        "gist_github_token": CONFIG.get("GITHUB_TOKEN", "") or "",
        "imgbb_api_key": get_imgbb_api_key(),
        "bots": bots,
        "providers": editor_providers,
    })


async def api_config_post(request: Request) -> Response:
    """Persist a config posted by web/setup.js, then reload it in memory."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"invalid JSON body: {e}"}, status=400)
    if not isinstance(data, dict):
        return web.json_response({"error": "expected a JSON object"}, status=400)

    new_config = dict(CONFIG)

    if "user_id" in data:
        try:
            new_config["TELEGRAM_USER_ID"] = int(data.get("user_id") or 0)
        except (TypeError, ValueError):
            new_config["TELEGRAM_USER_ID"] = 0

    if "debug" in data:
        new_config["DEBUG"] = bool(data.get("debug"))

    if "gist_github_token" in data:
        new_config["GITHUB_TOKEN"] = data.get("gist_github_token") or ""

    if "imgbb_api_key" in data:
        new_config["IMGBB_API_KEY"] = str(data.get("imgbb_api_key") or "").strip()

    if "bots" in data:
        tokens = {}
        for bot in data.get("bots") or []:
            name = (bot.get("name") or "").strip()
            token = (bot.get("token") or "").strip()
            if name and token:
                tokens[name] = token
        new_config["TELEGRAM_TOKENS"] = tokens

    if "providers" in data:
        existing_by_name = {p.get("name"): p for p in providers_config}
        new_providers = []
        for row in data.get("providers") or []:
            name = (row.get("name") or "").strip()
            if not name:
                continue
            new_providers.append(_editor_to_provider(row, existing_by_name.get(name, {})))
        new_config["PROVIDERS"] = new_providers
        # We now write the canonical PROVIDERS list; drop legacy keys so they
        # don't get merged back in on the next reload.
        new_config.pop("OLLAMA_LOCAL", None)
        new_config.pop("OLLAMA_ONLINE", None)

    try:
        write_config(new_config)
    except Exception as e:
        return web.json_response({"error": f"failed to write config: {e}"}, status=500)

    # Start/stop bots to match the new config so a fresh install can chat
    # immediately, without restarting the process.
    try:
        from .runner import sync_bots_with_config
        bot_sync = await sync_bots_with_config()
    except Exception as e:
        bot_sync = {"started": [], "stopped": [], "errors": [str(e)]}
        print(f"⚠️ Bot sync after config save failed: {e}")

    return web.json_response({
        "success": True,
        "providers": [p.get("name") for p in providers_config],
        "bots": list(BOT_INSTANCES.keys()),
        "bot_sync": bot_sync,
    })


async def api_config_reload(request: Request) -> Response:
    """Re-read config.yaml from disk and rebuild providers in the running app."""
    try:
        reload_config()
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

    # Also bring the running bots in line with the reloaded config.
    try:
        from .runner import sync_bots_with_config
        bot_sync = await sync_bots_with_config()
    except Exception as e:
        bot_sync = {"started": [], "stopped": [], "errors": [str(e)]}

    return web.json_response({
        "success": True,
        "providers": list(providers.keys()),
        "bots": list(BOT_INSTANCES.keys()),
        "bot_sync": bot_sync,
    })


async def api_test_telegram(request: Request) -> Response:
    """Validate a bot token against the Telegram getMe endpoint."""
    try:
        data = await request.json()
    except Exception:
        data = {}
    token = (data.get("token") or "").strip()
    if not token:
        return web.json_response({"error": "token is required"}, status=400)

    import aiohttp
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                payload = await resp.json(content_type=None)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

    if not payload.get("ok"):
        return web.json_response(
            {"error": payload.get("description", "invalid token")}, status=400
        )
    result = payload.get("result") or {}
    return web.json_response({
        "username": result.get("username", ""),
        "id": result.get("id"),
    })


async def api_test_provider(request: Request) -> Response:
    """Validate an editor provider row by fetching its model list."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"invalid JSON body: {e}"}, status=400)
    try:
        models = await _list_models_for(data)
        return web.json_response({"ok": True, "models": models})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


async def api_models_query(request: Request) -> Response:
    """List models for an ad-hoc provider described via query parameters."""
    row = {
        "type": request.query.get("type", "ollama"),
        "api_key": request.query.get("key", ""),
        "api_base": request.query.get("base", ""),
        "model": request.query.get("model", ""),
    }
    try:
        models = await _list_models_for(row)
        return web.json_response({"models": models})
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


# ============================================================
# Role Maker API Endpoints
# ============================================================

async def api_templates(request: Request) -> Response:
    """List templates or return a single template's text."""
    name = request.query.get("name")
    names_only = request.query.get("names_only") == "1"

    if not ROLE_TEMPLATES_DIR.exists():
        if names_only:
            return web.json_response({"templates": []})
        return web.json_response({"error": "Templates directory not found"}, status=404)

    if names_only:
        templates = []
        for f in sorted(ROLE_TEMPLATES_DIR.glob("*.txt")):
            templates.append({"name": f.stem})
        return web.json_response({"templates": templates})

    if not name:
        return web.json_response({"error": "Template name required"}, status=400)

    template_file = ROLE_TEMPLATES_DIR / f"{name}.txt"
    if not template_file.exists():
        return web.json_response({"error": f"Template '{name}' not found"}, status=404)

    text = template_file.read_text(encoding="utf-8")
    return web.json_response({"text": text})


def _sanitize_install_name(name: str) -> str:
    """Mirror the Go ``sanitizeInstallName`` used by the persona/store APIs.

    Spaces become underscores, anything outside ``[A-Za-z0-9_-]`` is dropped,
    leading/trailing ``_`` or ``-`` are trimmed, and an empty result becomes
    ``untitled``.
    """
    import re
    name = (name or "").strip().replace(" ", "_")
    name = re.sub(r"[^A-Za-z0-9_-]", "", name)
    name = name.strip("_-")
    return name or "untitled"


_GIST_PERSONA_STEM_RE = re.compile(r"^[A-Za-z0-9_-]+![0-9a-fA-F]{16,}$")


def _persona_file_stem(name: str) -> str:
    """Resolve a persona name to its on-disk file stem.

    Personas published online reuse the store convention ``name!<gist_id>`` so
    they can be re-installed/uninstalled; that stem must survive sanitizing,
    which would otherwise drop the ``!gist_id`` suffix.
    """
    raw = (name or "").strip()
    if _GIST_PERSONA_STEM_RE.match(raw):
        return raw
    return _sanitize_install_name(name)


async def api_personas(request: Request) -> Response:
    """Persona Maker: list or show personas, and save one.

    GET  /api/personas?name=X  -> {"name", "text", "image_desc"?}
    GET  /api/personas         -> {"personas": [names]}
    POST /api/personas         -> {"status": "saved", "name": stem, "gist_id"?}
    """
    if request.method == "GET":
        name = request.query.get("name")
        if name:
            safe_name = _persona_file_stem(name)
            persona_file = find_chat_persona_file(safe_name, CHAT_PERSONAS_DIR)
            if persona_file is None:
                return web.json_response(
                    {"error": f"Persona '{name}' not found"}, status=404
                )
            out = {
                "name": safe_name,
                "text": persona_file.read_text(encoding="utf-8"),
            }
            image_desc_file = CHAT_PERSONAS_DIR / f"{safe_name}.image_desc"
            if image_desc_file.exists():
                out["image_desc"] = image_desc_file.read_text(encoding="utf-8")
            opening_scene_file = CHAT_PERSONAS_DIR / f"{safe_name}.opening_scene"
            if opening_scene_file.exists():
                out["opening_scene"] = opening_scene_file.read_text(encoding="utf-8")
            return web.json_response(out)

        # List persona names, skipping image-description sidecars.
        names = [path.stem for path in get_chat_persona_files(CHAT_PERSONAS_DIR)]
        return web.json_response({"personas": names})

    # POST -> save (always overwrites, mirroring the Go handler)
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "invalid JSON"}, status=400)

    name = data.get("name", "") or ""
    text = data.get("text", "") or ""
    image_desc = data.get("image_desc", "") or ""
    image_jpeg = data.get("image_jpeg", "") or ""
    opening_scene = data.get("opening_scene", "") or ""
    save_to_gist = data.get("save_to_gist", False) or False
    generate_summary = data.get("generate_summary", False) or False
    summary_50w = data.get("summary_50w", "") or ""

    if not name:
        return web.json_response({"error": "name required"}, status=400)

    # "local", "gist" or "both". Older callers only send save_to_gist, so map
    # that flag onto the new modality (gist=True historically also wrote a local
    # copy, hence "both").
    modality = str(data.get("modality") or "").strip().lower()
    if modality not in ("local", "gist", "both"):
        modality = "both" if save_to_gist else "local"

    # A persona loaded from the store is named "base!<gist_id>"; publish under the
    # clean base name, but keep the exact local stem for a local-only re-save.
    raw_name = name.strip()
    safe_name = _sanitize_install_name(re.sub(r"![0-9a-fA-F]{16,}$", "", raw_name))

    # --- Publish online first, so "both" can name the local files with the id ---
    gist_url = None
    gist_id = None
    if modality in ("gist", "both"):
        if not summary_50w and generate_summary:
            summary_50w = " ".join(text.split()[:50])
        if summary_50w:
            summary_50w = " ".join(summary_50w.split()[:50])

        gist_files = {f"GOCHATAPPPERSONATAG_{safe_name}.txt": {"content": text}}
        if summary_50w:
            gist_files[f"GOCHATAPPPERSONATAG_{safe_name}_summary.txt"] = {"content": summary_50w}
        clean_scene = opening_scene.split("\n---\n")[0].strip()
        if clean_scene:
            gist_files["opening_scene.md"] = {"content": clean_scene}

        github_token = CONFIG.get("GITHUB_TOKEN", "").strip()
        if github_token and github_token != "your-github-token":
            gist_data = {
                "description": summary_50w or "Character persona",
                "public": True,
                "files": gist_files,
            }
            headers = {
                "Authorization": f"token {github_token}",
                "Accept": "application/vnd.github.v3+json",
                "User-Agent": "vivid-persona-maker",
            }
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(
                        "https://api.github.com/gists", json=gist_data, headers=headers,
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as resp:
                        if resp.status >= 400:
                            err_text = await resp.text()
                            return web.json_response(
                                {"error": f"GitHub API error: {err_text}"},
                                status=resp.status,
                            )
                        result = await resp.json()
                        gist_url = result.get("html_url", "")
                        gist_id = result.get("id", "")
            except Exception as e:
                # Log but don't fail the rest of the save.
                print(f"Gist save failed: {e}")
                gist_url = None
                gist_id = None
        else:
            print("No GitHub token configured, skipping gist save")

    # Local files use the store convention "name!gistid" when we have an id, so
    # the persona can be matched to (and removed with) its online install.
    local_name = safe_name
    if modality == "both" and gist_id:
        local_name = f"{safe_name}!{gist_id}"
    elif modality == "local" and _GIST_PERSONA_STEM_RE.match(raw_name):
        # Re-saving a published persona locally updates its existing files.
        local_name = raw_name

    if modality in ("local", "both"):
        CHAT_PERSONAS_DIR.mkdir(parents=True, exist_ok=True)
        (CHAT_PERSONAS_DIR / f"{local_name}.txt").write_text(text, encoding="utf-8")

        # Image description sidecar. Using ".image_desc" (instead of the Go
        # ".image.txt") keeps it out of the bot's *.txt persona listing.
        image_desc_file = CHAT_PERSONAS_DIR / f"{local_name}.image_desc"
        if image_desc.strip():
            image_desc_file.write_text(image_desc, encoding="utf-8")
        elif image_desc_file.exists():
            image_desc_file.unlink()

        # Opening Scene sidecar (narrative only, summary after --- dropped).
        opening_scene_file = CHAT_PERSONAS_DIR / f"{local_name}.opening_scene"
        clean_scene = opening_scene.split("\n---\n")[0].strip()
        if clean_scene:
            opening_scene_file.write_text(clean_scene, encoding="utf-8")
        elif opening_scene_file.exists():
            opening_scene_file.unlink()

        # Optional JPEG avatar supplied as base64 (page strips the data: prefix).
        image_path = CHAT_PERSONAS_DIR / f"{local_name}.jpg"
        if image_jpeg.strip():
            try:
                raw = base64.b64decode(image_jpeg.split(",")[-1])
            except Exception:
                return web.json_response(
                    {"error": "invalid image_jpeg base64"}, status=400
                )
            image_path.write_bytes(raw)
        elif image_path.exists():
            image_path.unlink()

    return web.json_response({
        "status": "saved",
        "modality": modality,
        "name": local_name if modality in ("local", "both") else safe_name,
        "gist_url": gist_url,
        "gist_id": gist_id,
        "summary_50w": summary_50w,
    })


def _template_names_from_dir(directory: Path) -> list:
    """Return sorted template stems (*.txt) for a directory."""
    if not directory.exists():
        return []
    return sorted(f.stem for f in directory.glob("*.txt") if f.is_file())


def _read_template_text_from_dir(directory: Path, name: str):
    """Read one template's text from a directory, or None if missing."""
    path = directory / f"{_sanitize_install_name(name)}.txt"
    if path.exists():
        return path.read_text(encoding="utf-8")
    return None


def _read_merged_persona_template(name: str):
    """Merge user + builtin persona templates, like the Go helper."""
    parts = []
    for directory in (USER_PERSONA_TEMPLATES_DIR, PERSONA_TEMPLATES_DIR):
        text = _read_template_text_from_dir(directory, name)
        if text is not None:
            parts.append(text)
    if not parts:
        return None
    return "\n---\n".join(parts)


async def api_persona_templates(request: Request) -> Response:
    """Persona Maker: list templates or return one merged template's text."""
    name = request.query.get("name")
    if name:
        text = _read_merged_persona_template(name)
        if text is None:
            # Templates are optional; mirror Go by returning empty text (200).
            return web.json_response({"name": name, "text": ""})
        return web.json_response({"name": name, "text": text})

    # Merge builtin + user template names.
    all_names = sorted(
        set(_template_names_from_dir(PERSONA_TEMPLATES_DIR))
        | set(_template_names_from_dir(USER_PERSONA_TEMPLATES_DIR))
    )

    if request.query.get("names_only") == "1":
        return web.json_response({"templates": all_names})

    out = []
    for n in all_names:
        text = _read_merged_persona_template(n)
        if text is not None:
            out.append({"name": n, "text": text})
    return web.json_response({"templates": out})


async def api_servers(request: Request) -> Response:
    """List all configured LLM servers/providers for the role maker."""
    servers = []
    all_models = []
    default_server = None

    for cfg in providers_config:
        if not cfg.get("show_on_provider_list", True):
            continue
        name = cfg.get("name", "")
        url = cfg.get("url", "")
        model = cfg.get("model", "")
        if not name or not url:
            continue
        servers.append({
            "name": name,
            "url": url,
            "model": model
        })
        if model and model not in all_models:
            all_models.append(model)
        if default_server is None:
            default_server = url

    return web.json_response({
        "servers": servers,
        "models": all_models,
        "default_server": default_server
    })


async def api_server_models(request: Request) -> Response:
    """List models for a specific server/provider."""
    server = request.query.get("server", "")
    if not server:
        return web.json_response({"models": [], "live": False, "error": "No server was selected."})

    provider = None
    for name, prov in providers.items():
        cfg = None
        for pc in providers_config:
            if pc.get("name") == name:
                cfg = pc
                break
        if cfg and (cfg.get("name") == server or cfg.get("url") == server):
            provider = prov
            break

    if not provider:
        return web.json_response({"models": [], "live": False, "error": "The selected server is not available."})

    try:
        models = await asyncio.wait_for(provider.list_models(), timeout=12)
        return web.json_response({"models": models, "live": True})
    except asyncio.TimeoutError:
        return web.json_response({
            "models": [],
            "live": False,
            "error": "Timed out while reading models from the selected server."
        })
    except Exception as exc:
        detail = str(exc).strip()
        return web.json_response({
            "models": [],
            "live": False,
            "error": "Unable to read models from the selected server."
            + ((" " + detail) if detail else "")
        })


async def api_character_gen_details(request: Request) -> Response:
    """Generate the Character Generator's Section 3 fields using a selected LLM."""
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError, web.HTTPBadRequest):
        return web.json_response({"error": "Request body must be valid JSON."}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "Request body must be a JSON object."}, status=400)

    server = payload.get("server")
    model = payload.get("model")
    description = payload.get("description", "")
    current_fields = payload.get("fields", {})
    if not isinstance(server, str) or not server.strip():
        return web.json_response({"error": "Select an LLM server."}, status=400)
    if not isinstance(model, str) or not model.strip():
        return web.json_response({"error": "Select an LLM model."}, status=400)
    if not isinstance(description, str):
        return web.json_response({"error": "Character description must be text."}, status=400)
    if not isinstance(current_fields, dict):
        return web.json_response({"error": "Character fields must be a JSON object."}, status=400)

    server = server.strip()
    model = model.strip()
    selected_config = next(
        (
            config for config in providers_config
            if config.get("url") == server and config.get("show_on_provider_list", True)
        ),
        None,
    )
    if selected_config is None:
        return web.json_response({"error": "The selected LLM server is not configured."}, status=400)

    provider = providers.get(selected_config.get("name"))
    if provider is None:
        return web.json_response({"error": "The selected LLM provider is unavailable."}, status=400)

    try:
        fields = await generate_character_details(
            provider,
            model,
            description,
            current_fields,
        )
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=502)
    except RuntimeError as exc:
        return web.json_response({"error": str(exc)}, status=502)

    return web.json_response({"fields": fields})


async def api_character_gen_tags(request: Request) -> Response:
    """Return the allowed tag labels used by Character Generator."""
    try:
        tags = load_allowed_character_tags()
    except (OSError, ValueError):
        return web.json_response(
            {"error": "Character Generator tags could not be loaded."},
            status=500,
        )
    return web.json_response({"tags": tags})


async def api_character_gen_image(request: Request) -> Response:
    """Validate and resize a Character Generator portrait upload."""
    if request.content_length and request.content_length > MAX_IMAGE_UPLOAD_BYTES:
        return web.json_response({"error": "Image uploads must be 25 MB or smaller."}, status=413)

    image_data = bytearray()
    async for chunk in request.content.iter_chunked(64 * 1024):
        image_data.extend(chunk)
        if len(image_data) > MAX_IMAGE_UPLOAD_BYTES:
            return web.json_response({"error": "Image uploads must be 25 MB or smaller."}, status=413)
    if not image_data:
        return web.json_response({"error": "Choose an image to upload."}, status=400)

    try:
        output, animated, width, height = process_character_image(bytes(image_data))
    except CharacterImageError as exc:
        return web.json_response({"error": str(exc)}, status=400)

    return web.Response(
        body=output,
        content_type="image/webp" if animated else "image/png",
        headers={
            "X-Image-Animated": "true" if animated else "false",
            "X-Image-Width": str(CHARACTER_IMAGE_OUTPUT_SIZE),
            "X-Image-Height": str(CHARACTER_IMAGE_OUTPUT_SIZE),
            "X-Original-Width": str(width),
            "X-Original-Height": str(height),
            "Cache-Control": "no-store",
        },
    )


_ROLE_SECTION_RE = re.compile(r"===\s*([A-Za-z][A-Za-z ]*?)\s*===")


def _split_role_sections(text: str) -> dict:
    """Split a role reply into ``{section: body}`` using ``=== NAME ===`` markers.

    Models do not reliably put one marker per line - they happily stream
    ``=== ROLE === Lucifer ... === FILENAME === Lucifer_Brightstart ===`` on a
    single line. Matching every marker wherever it appears (instead of only
    line-anchored ones) keeps those markers out of the role text, filename,
    image prompt and summary. Duplicate sections are concatenated.
    """
    text = text or ""
    matches = list(_ROLE_SECTION_RE.finditer(text))
    if not matches:
        return {}

    sections = {}
    for index, match in enumerate(matches):
        key = match.group(1).strip().lower()
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if key in sections and body:
            sections[key] = f"{sections[key]}\n{body}".strip()
        elif key not in sections:
            sections[key] = body
    return sections


async def api_create_role_stream(request: Request) -> Response:
    """Stream role generation via SSE using the selected LLM."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)

    template_text = data.get("template_text", "")
    general_description = data.get("general_description", "")
    server_url = data.get("server_url", "")
    model = data.get("model", "")
    image_look = data.get("image_look", "sultry")
    output_mode = data.get("output_mode", "")

    if not template_text or not general_description:
        return web.json_response({"error": "template_text and general_description required"}, status=400)

    provider = None
    for name, prov in providers.items():
        cfg = None
        for pc in providers_config:
            if pc.get("name") == name:
                cfg = pc
                break
        if cfg and cfg.get("url") == server_url:
            provider = prov
            break

    if not provider:
        return web.json_response({"error": f"Provider for server '{server_url}' not found"}, status=400)

    if output_mode == "opening_scene":
        prompt_template = get_role_maker_opening_scene_enhance()
        focus_filter = ""
        if "Focus/Filter:" in general_description:
            parts = general_description.split("Focus/Filter:", 1)
            general_description = parts[0].strip()
            focus_filter = "\n\nFocus/Filter: " + parts[1].strip()
        prompt = prompt_template.format(
            template_text="Output only the enhanced opening scene text.",
            general_description=general_description,
            focus_filter=focus_filter,
        )
    else:
        prompt_template = get_role_maker_role_generation()
        prompt = prompt_template.format(
            template_text=template_text,
            general_description=general_description,
            image_look=image_look,
            image_prompt_rules=get_image_prompt_rules(),
            image_prompt_details=get_image_prompt_details(),
        )

    async def generate():
        try:
            yield f"data: {json.dumps({'step': 'role', 'status': 'started'})}\n\n"
            role_text = await provider.chat(model, [{"role": "user", "content": prompt}], {"temperature": 0.8})
            yield f"data: {json.dumps({'step': 'role', 'status': 'done', 'role': role_text})}\n\n"
            if output_mode == "opening_scene":
                return

            sections = _split_role_sections(role_text)

            role_content = sections.get("role", "").strip()
            filename = sections.get("filename", "").strip().replace(".txt", "").replace(".jpg", "")
            image_prompt = sections.get("image prompt", "").strip()
            summary = sections.get("summary", "").strip()

            if not role_content:
                role_content = role_text
            if not filename:
                import re
                filename = re.sub(r'[^A-Za-z0-9_-]+', '_', general_description[:50]).strip('_')
            if not image_prompt:
                fallback_template = get_role_maker_image_prompt_fallback()
                image_prompt = fallback_template.format(
                    subject=general_description[:200] or "the character",
                    image_look=f", {image_look}" if image_look else "",
                )
            if not summary:
                summary = general_description[:300]

            yield f"data: {json.dumps({'step': 'filename', 'status': 'done', 'filename': f'GOCHATAPPROLETAG_{filename}.txt'})}\n\n"
            yield f"data: {json.dumps({'step': 'image', 'status': 'done', 'image_description': image_prompt})}\n\n"
            yield f"data: {json.dumps({'step': 'summary', 'status': 'done', 'summary': summary})}\n\n"

        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    response = web.StreamResponse(
        status=200,
        reason='OK',
        headers={
            'Content-Type': 'text/event-stream',
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
        }
    )
    await response.prepare(request)

    async for chunk in generate():
        await response.write(chunk.encode('utf-8'))

    await response.write_eof()
    return response


async def api_spicychat_convert(request: Request) -> Response:
    """Convert SpicyChat character text to structured role fields."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)

    spicychat_text = data.get("spicychat_text", "")
    server_url = data.get("server_url", "")
    model = data.get("model", "")
    image_look = data.get("image_look", "sultry")
    # Opt-in: the converter page asks for it, but API callers that only want
    # the parsed fields keep the raw Greeting + Scenario unchanged.
    enhance_opening_scene = bool(data.get("enhance_opening_scene", False))

    if not spicychat_text:
        return web.json_response({"error": "spicychat_text required"}, status=400)
    if not server_url or not model:
        return web.json_response({"error": "server_url and model required"}, status=400)

    provider = None
    for name, prov in providers.items():
        cfg = None
        for pc in providers_config:
            if pc.get("name") == name:
                cfg = pc
                break
        if cfg and cfg.get("url") == server_url:
            provider = prov
            break

    if not provider:
        return web.json_response({"error": f"Provider for server '{server_url}' not found"}, status=400)

    # The Role Name box on the converter page is the canonical name: SpicyChat
    # copies often keep the previous owner's name in the body after a re-title,
    # so the box wins over both the page header and anything in the text.
    from tools.spicychat_converter import SpicyChatConverter, SpicyChatParser, sanitize_name

    request_name = sanitize_name(data.get("role_name") or "")

    class ProviderWrapper:
        """Wrap the existing provider to match the LLMClient interface."""
        def __init__(self, provider, model):
            self.provider = provider
            self.model = model

        async def chat(self, messages, temperature=0.7, max_tokens=2000):
            # Convert messages format if needed
            formatted_messages = []
            for msg in messages:
                formatted_messages.append({"role": msg.get("role", "user"), "content": msg.get("content", "")})
            # Use the provider's chat method
            options = {"temperature": temperature}
            if max_tokens:
                options["num_ctx"] = max_tokens
            return await self.provider.chat(self.model, formatted_messages, options)

    converter = SpicyChatConverter(ProviderWrapper(provider, model))

    try:
        result = await converter.convert(
            spicychat_text, name=request_name, image_look=image_look,
            enhance_opening_scene=enhance_opening_scene)
        # The name line is chrome to the section parser, so pull it out
        # separately when the converter could not resolve one; the page
        # prefills its Role Name box with the result.
        role_name = result.role_name or SpicyChatParser().extract_name(spicychat_text)
        return web.json_response({
            "role_name": role_name,
            # Non-empty when the pasted body used a different name and the
            # converted text was rewritten to the canonical one.
            "renamed_from": result.renamed_from,
            # Non-empty when the description invented a surname for a
            # first-name-only character, so the page can say where it came from.
            "completed_from": result.completed_from,
            "opening_scene": result.opening_scene,
            "role_description": result.role_description,
            "role_summary_50_words": result.role_summary_50_words,
            "perchance_image_prompt": result.perchance_image_prompt,
        })
    except ValueError as e:
        return web.json_response({"error": str(e)}, status=400)
    except Exception as e:
        return web.json_response({"error": f"Conversion failed: {e}"}, status=500)


async def api_imgbb_upload(request: Request) -> Response:
    """Upload a base64 role thumbnail to ImgBB and return its public URL.

    Role Maker's Publish button posts here. The gist it creates is public, so a
    local ``/static`` copy would not resolve on any other install —
    the URL has to be a real ImgBB link.
    """
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"error": "JSON body must be an object"}, status=400)
    image_base64 = str(data.get("image_base64") or "").strip()
    if not image_base64:
        return web.json_response({"error": "image_base64 required"}, status=400)

    try:
        async with aiohttp.ClientSession() as session:
            url = await _imgbb_upload_base64(
                session, image_base64, str(data.get("name") or "role")
            )
    except Exception as e:
        return web.json_response({"error": str(e)}, status=502)

    # ``link`` is the key role_maker.html reads (Catbox's legacy shape); ``url``
    # is kept so anything written against the old response still works.
    return web.json_response({"link": url, "url": url, "host": "imgbb"})


async def api_catbox_upload(request: Request) -> Response:
    """Upload a base64 role thumbnail to Catbox and return its public URL."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"error": "JSON body must be an object"}, status=400)
    image_base64 = str(data.get("image_base64") or "").strip()
    if not image_base64:
        return web.json_response({"error": "image_base64 required"}, status=400)

    try:
        async with aiohttp.ClientSession() as session:
            url = await _catbox_upload_base64(
                session, image_base64, str(data.get("name") or "role")
            )
    except Exception as e:
        return web.json_response({"error": str(e)}, status=502)

    return web.json_response({"link": url, "url": url, "host": "catbox"})


async def _catbox_upload_base64(
    session: aiohttp.ClientSession, image_base64: str, name: str = "role"
) -> str:
    """Upload a base64 JPEG to Catbox and return its public URL."""
    payload = str(image_base64 or "").strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    if not payload:
        raise ValueError("No image data to upload.")

    image_data = base64.b64decode(payload, validate=True)
    safe_name = _sanitize_role_name(name) or "role"
    form = aiohttp.FormData()
    form.add_field("reqtype", "fileupload")
    form.add_field(
        "fileToUpload",
        image_data,
        filename=f"{safe_name}.jpg",
        content_type="image/jpeg",
    )
    async with session.post(
        "https://catbox.moe/user/api.php",
        data=form,
        timeout=aiohttp.ClientTimeout(total=60),
    ) as resp:
        url = (await resp.text()).strip()
        if resp.status >= 400 or not re.fullmatch(r"https?://[^\s]+", url):
            detail = url or f"HTTP {resp.status}"
            raise RuntimeError(f"Catbox upload failed: {detail}")
        return url


async def api_role_image_upload(request: Request) -> Response:
    """Upload a role thumbnail to ImgBB or Catbox and return its public URL."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    if not isinstance(payload, dict):
        return web.json_response({"error": "JSON body must be an object"}, status=400)
    image_base64 = str(payload.get("image_base64") or "").strip()
    host = str(payload.get("host") or "").strip().lower()
    if not image_base64:
        return web.json_response({"error": "image_base64 required"}, status=400)
    if host not in ("imgbb", "catbox"):
        return web.json_response({"error": "host must be imgbb or catbox"}, status=400)

    try:
        async with aiohttp.ClientSession() as session:
            if host == "imgbb":
                url = await _imgbb_upload_base64(
                    session, image_base64, str(payload.get("name") or "role")
                )
            else:
                url = await _catbox_upload_base64(
                    session, image_base64, str(payload.get("name") or "role")
                )
    except Exception as exc:
        return web.json_response({"error": str(exc)}, status=502)

    return web.json_response({"url": url, "host": host})


async def api_github_gist(request: Request) -> Response:
    """Create a GitHub gist with the role files."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)

    files = data.get("files", {})
    description = data.get("description", "Character role")

    if not files:
        return web.json_response({"error": "No files provided"}, status=400)

    github_token = CONFIG.get("GITHUB_TOKEN", "").strip()
    if not github_token or github_token == "your-github-token":
        return web.json_response({"error": "GitHub token not configured"}, status=400)

    import aiohttp
    gist_data = {
        "description": description,
        "public": True,
        "files": {}
    }
    for fname, fcontent in files.items():
        content = fcontent.get("content") if isinstance(fcontent, dict) else fcontent
        if not isinstance(content, str):
            return web.json_response({"error": f"Invalid content for gist file: {fname}"}, status=400)
        gist_data["files"][fname] = {"content": content}

    url = "https://api.github.com/gists"
    headers = {
        "Authorization": f"token {github_token}",
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": "vivid-role-maker"
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=gist_data, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                if resp.status >= 400:
                    err_text = await resp.text()
                    return web.json_response({"error": f"GitHub API error: {err_text}"}, status=resp.status)
                result = await resp.json()
                return web.json_response({
                    "html_url": result.get("html_url", ""),
                    "id": result.get("id", ""),
                })
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)


def _sanitize_role_name(name: str) -> str:
    """Sanitize role name for filesystem."""
    import re
    name = (name or "").strip().replace(" ", "_")
    name = re.sub(r"[^A-Za-z0-9_-]", "", name)
    name = re.sub(r"[_-]{2,}", "_", name)
    name = name.strip("_-")
    return name[:80] or "role"


async def api_roles_save(request: Request) -> Response:
    """Save a role locally to chats/roles/. Handles conflicts with _2 suffix."""
    try:
        data = await request.json()
    except Exception as e:
        return web.json_response({"error": f"Invalid JSON: {e}"}, status=400)

    name = data.get("name", "").strip()
    text = data.get("text", "")
    image_png = data.get("image_png", "")
    opening_scene = data.get("opening_scene", "")
    # Extension for the saved portrait. The Role Maker sends ".webp" for an
    # animated WebP (so its frames survive) and ".jpg" for the resized still;
    # anything unexpected falls back to ".jpg".
    image_ext = str(data.get("image_ext", ".jpg") or ".jpg").lower()
    if image_ext not in (".jpg", ".jpeg", ".png", ".webp", ".mp4"):
        image_ext = ".jpg"
    overwrite = bool(data.get("overwrite", False))

    if not name or not text:
        return web.json_response({"error": "name and text required"}, status=400)

    safe_name = _sanitize_role_name(name)
    txt_path = CHAT_ROLES_DIR / f"{safe_name}.txt"
    img_path = CHAT_ROLES_DIR / f"{safe_name}{image_ext}"

    if txt_path.exists() and not overwrite:
        base = safe_name
        counter = 2
        while (CHAT_ROLES_DIR / f"{base}_{counter}.txt").exists():
            counter += 1
        suggested = f"{base}_{counter}"
        return web.json_response({
            "conflict": True,
            "data": {"suggested": suggested}
        }, status=409)

    txt_path.write_text(text, encoding="utf-8")
    files_saved = [f"chats/roles/{safe_name}.txt"]

    if image_png:
        try:
            image_data = base64.b64decode(image_png)
            img_path.write_bytes(image_data)
            files_saved.append(f"chats/roles/{safe_name}{image_ext}")
        except Exception:
            pass

    # Opening Scene sidecar
    opening_scene_file = CHAT_ROLES_DIR / f"{safe_name}.opening_scene"
    if opening_scene.strip():
        # Keep only the narrative scene, discard summary after ---
        clean_scene = opening_scene.split('\n---\n')[0].strip()
        opening_scene_file.write_text(clean_scene, encoding="utf-8")
        files_saved.append(f"chats/roles/{safe_name}.opening_scene")
    elif opening_scene_file.exists():
        opening_scene_file.unlink()

    return web.json_response({
        "data": {
            "name": safe_name,
            "files": files_saved,
            "suggested": safe_name
        }
    })


async def api_character_gen_save_local(request: Request) -> Response:
    """Save a generated character definition and JPEG as a local role/persona."""
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError, web.HTTPBadRequest):
        return web.json_response({"error": "Invalid JSON"}, status=400)

    if not isinstance(data, dict):
        return web.json_response({"error": "JSON body must be an object"}, status=400)

    name = str(data.get("name") or "").strip()
    content_type = str(data.get("type") or "").strip().lower()
    text = str(data.get("character_description") or "").strip()
    image_base64 = str(data.get("image_base64") or "").strip()
    gist_id = str(data.get("gist_id") or "").strip().lower()
    opening_scene = str(data.get("opening_scene") or "").strip()
    if not name or not text or not image_base64:
        return web.json_response(
            {"error": "name, character_description, and image_base64 are required"},
            status=400,
        )
    if content_type not in ("persona", "role"):
        return web.json_response({"error": "type must be persona or role"}, status=400)
    if gist_id and not re.fullmatch(r"[a-f0-9]{32}", gist_id):
        return web.json_response({"error": "gist_id must be a 32-character hexadecimal ID"}, status=400)

    try:
        image_data = base64.b64decode(image_base64.split(",")[-1], validate=True)
    except (ValueError, binascii.Error):
        return web.json_response({"error": "image_base64 must contain valid base64"}, status=400)
    if len(image_data) > MAX_IMAGE_UPLOAD_BYTES:
        return web.json_response({"error": "Image uploads must be 25 MB or smaller."}, status=413)
    try:
        jpeg_data = character_image_to_jpeg(image_data)
    except CharacterImageError as exc:
        return web.json_response({"error": str(exc)}, status=400)

    safe_name = _sanitize_role_name(name)
    if gist_id:
        safe_name += "!" + gist_id
    directory = CHAT_PERSONAS_DIR if content_type == "persona" else CHAT_ROLES_DIR
    markdown_path = directory / f"{safe_name}.md"
    image_path = directory / f"{safe_name}.jpg"
    scene_path = directory / f"{safe_name}+opening_scene.md"
    if (directory / f"{safe_name}.txt").exists():
        return web.json_response(
            {"error": f"A {content_type} named '{safe_name}' already exists as a legacy .txt file."},
            status=409,
        )
    files_to_write = [
        (markdown_path, text),
        (image_path, jpeg_data),
    ]
    if content_type == "role" and opening_scene:
        files_to_write.append((scene_path, opening_scene))
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return web.json_response({"error": f"Could not create save directory: {exc}"}, status=500)

    created_paths = []
    try:
        for path, content in files_to_write:
            if isinstance(content, bytes):
                with path.open("xb") as output:
                    output.write(content)
            else:
                with path.open("x", encoding="utf-8") as output:
                    output.write(content)
            created_paths.append(path)
    except FileExistsError:
        for path in created_paths:
            path.unlink(missing_ok=True)
        return web.json_response(
            {"error": f"A {content_type} named '{safe_name}' already exists."},
            status=409,
        )
    except OSError as exc:
        for path in created_paths:
            path.unlink(missing_ok=True)
        return web.json_response({"error": f"Could not save character: {exc}"}, status=500)

    return web.json_response({
        "ok": True,
        "type": content_type,
        "name": safe_name,
        "files": [str(path) for path, _ in files_to_write],
    })


# --- Community store API ---------------------------------------------------
# Backs /browse: the store database, the installed-role list and the
# install/uninstall buttons on each role card.

def _parse_gist_id(value) -> str:
    """Extract a gist id from a plain id or any gist URL, lowercased."""
    match = STORE_GIST_ID_RE.search(str(value or ""))
    return match.group(1).lower() if match else ""


def _installed_gist_id(stem: str) -> str:
    """Return the gist id from an installed name like 'role!<gist_id>'."""
    match = STORE_INSTALLED_SUFFIX_RE.search(stem or "")
    return match.group(1).lower() if match else ""


def _github_headers() -> dict:
    """Headers for GitHub API/raw requests, authenticated when configured."""
    headers = {
        "User-Agent": "Vivid-Chat-Web",
        "Accept": "application/vnd.github+json",
    }
    token = str(CONFIG.get("GITHUB_TOKEN", "") or "").strip()
    if token and token != "your-github-token":
        headers["Authorization"] = f"token {token}"
    return headers


async def _fetch_gist(session: aiohttp.ClientSession, gist_id: str) -> dict:
    """Fetch gist metadata from the GitHub API."""
    url = f"https://api.github.com/gists/{gist_id}"
    async with session.get(
        url, headers=_github_headers(), timeout=aiohttp.ClientTimeout(total=30)
    ) as resp:
        if resp.status == 404:
            raise RuntimeError(f"Gist not found: {gist_id}")
        if resp.status == 403:
            raise RuntimeError(
                "GitHub API rate limit exceeded. Add GITHUB_TOKEN to config.yaml "
                "for higher limits (5000/hr vs 60/hr)."
            )
        if resp.status >= 400:
            detail = (await resp.text()).strip()
            raise RuntimeError(f"GitHub API error {resp.status}: {detail[:200]}")
        return await resp.json()


async def _read_gist_file(session: aiohttp.ClientSession, file_info: dict) -> str:
    """Return a gist file's text, falling back to its raw URL when truncated."""
    content = file_info.get("content")
    if content is not None and not file_info.get("truncated"):
        return content
    raw_url = file_info.get("raw_url")
    if not raw_url:
        raise RuntimeError("Gist file cannot be downloaded (no raw URL).")
    async with session.get(
        raw_url, headers=_github_headers(), timeout=aiohttp.ClientTimeout(total=30)
    ) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status} downloading gist file")
        return await resp.text()


async def _fetch_store_db() -> dict:
    """Download and parse the community store database from its gist."""
    async with aiohttp.ClientSession() as session:
        gist = await _fetch_gist(session, STORE_GIST_ID)
        files = gist.get("files") or {}
        file_info = files.get(STORE_DB_FILENAME)
        if file_info is None:
            raise RuntimeError(
                f"The store gist does not contain {STORE_DB_FILENAME}."
            )
        text = await _read_gist_file(session, file_info)

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON in {STORE_DB_FILENAME}: {exc}") from exc

    if not isinstance(data, dict):
        raise RuntimeError(f"{STORE_DB_FILENAME} is not a JSON object.")
    data.setdefault("roles", [])
    data.setdefault("stories", [])
    data.setdefault("personas", [])
    data.setdefault("characters", [])
    return data


async def api_store(request: Request) -> Response:
    """Serve the community store database, cached for a few minutes."""
    refresh = request.query.get("refresh", "").lower() in ("1", "true", "yes")
    now = time.monotonic()
    cached = _store_cache["data"]
    if (
        not refresh
        and cached is not None
        and now - _store_cache["fetched_at"] < STORE_CACHE_TTL
    ):
        return web.json_response(cached)

    try:
        data = await _fetch_store_db()
    except Exception as exc:
        return web.json_response(
            {"error": f"Could not load store data: {exc}"}, status=502
        )

    _store_cache["data"] = data
    _store_cache["fetched_at"] = time.monotonic()
    return web.json_response(data)


def _installed_entries() -> list[dict]:
    """List roles, stories and personas installed from the store (name!<gist_id>)."""
    entries = []
    if CHAT_ROLES_DIR.exists():
        for path in get_chat_role_files(CHAT_ROLES_DIR):
            gist_id = _installed_gist_id(path.stem)
            if not gist_id:
                continue
            entries.append({
                "kind": "role",
                "name": path.stem.rsplit("!", 1)[0],
                "gist_id": gist_id,
                "file": f"chats/roles/{path.name}",
            })
    if STORIES_DIR.exists():
        for path in sorted(STORIES_DIR.iterdir()):
            if not path.is_dir():
                continue
            gist_id = _installed_gist_id(path.name)
            if not gist_id:
                continue
            entries.append({
                "kind": "story",
                "name": path.name.rsplit("!", 1)[0],
                "gist_id": gist_id,
                "file": f"stories/{path.name}",
            })
    if CHAT_PERSONAS_DIR.exists():
        for path in get_chat_persona_files(CHAT_PERSONAS_DIR):
            # Skip sidecar files like .image_desc, .opening_scene, .gist_id
            if path.stem.endswith(".image") or path.suffix in (".image_desc", ".opening_scene", ".gist_id"):
                continue
            gist_id = _installed_gist_id(path.stem)
            if not gist_id:
                continue
            entries.append({
                "kind": "persona",
                "name": path.stem.rsplit("!", 1)[0],
                "gist_id": gist_id,
                "file": f"chats/personas/{path.name}",
            })
    return entries


async def api_installed(request: Request) -> Response:
    """List every role/story installed from the community store."""
    return web.json_response({"installed": _installed_entries()})


def _find_store_tag(files: dict, prefix: str) -> str:
    """Return the gist file name carrying ``prefix`` (persona summaries skipped)."""
    for name in files:
        if prefix not in name:
            continue
        # Persona gists publish a ``*_summary.txt`` blurb next to the real file;
        # installing that instead of the persona would save the wrong text.
        if prefix == PERSONA_TAG_PREFIX and Path(name).stem.endswith("_summary"):
            continue
        return name
    return ""


def _store_definition(files: dict, install_as: str) -> tuple[str, str]:
    """Pick the definition file of a store gist and report what the gist is.

    ``install_as`` is the requested install target ("role" or "persona").
    A role/persona gist installs as itself; a character gist
    (GOCHATAPPCHARACTERTAG_*) installs either way, which is why characters have
    two install paths while roles only have one. Returns
    ``(file_name, item_type)`` where item_type is "role", "persona" or
    "character".
    """
    own_prefix = ROLE_TAG_PREFIX if install_as == "role" else PERSONA_TAG_PREFIX
    own_tag = _find_store_tag(files, own_prefix)
    if own_tag:
        return own_tag, install_as
    character_tag = _find_store_tag(files, CHARACTER_TAG_PREFIX)
    if character_tag:
        return character_tag, "character"
    expected = (
        f"{ROLE_TAG_PREFIX}* role file"
        if install_as == "role"
        else f"{PERSONA_TAG_PREFIX}* persona file"
    )
    raise RuntimeError(
        f"This gist does not contain a {expected} or a "
        f"{CHARACTER_TAG_PREFIX}* character file."
    )


async def _install_from_store(gist_id: str, install_as: str) -> dict:
    """Install a store gist into chats/roles/ or chats/personas/.

    Definitions and thumb.md images are installed for both targets; opening
    scenes are installed only for roles. ``install_as`` is the target ("role"
    or "persona"); roles and personas keep the legacy .txt description name
    while characters - published as Markdown - are saved as .md, because the
    very same gist can be installed by either path.
    """
    target_dir = CHAT_ROLES_DIR if install_as == "role" else CHAT_PERSONAS_DIR
    target_path = "chats/roles" if install_as == "role" else "chats/personas"
    async with aiohttp.ClientSession() as session:
        gist = await _fetch_gist(session, gist_id)
        files = gist.get("files") or {}

        tag_name, item_type = _store_definition(files, install_as)
        name_prefix = (
            CHARACTER_TAG_PREFIX if item_type == "character"
            else ROLE_TAG_PREFIX if item_type == "role"
            else PERSONA_TAG_PREFIX
        )
        item_name = _sanitize_role_name(
            Path(tag_name).stem.replace(name_prefix, "")
        )
        full_name = f"{item_name}!{gist_id}"

        item_text = await _read_gist_file(session, files[tag_name])
        if not item_text.strip():
            raise RuntimeError(f"The {item_type} file in this gist is empty.")

        target_dir.mkdir(parents=True, exist_ok=True)
        suffix = ".md" if item_type == "character" else ".txt"
        definition_path = target_dir / f"{full_name}{suffix}"
        definition_path.write_text(item_text, encoding="utf-8")
        saved = [f"{target_path}/{definition_path.name}"]

        if install_as == "role":
            # Prefer the Markdown sidecar, while still supporting legacy gists.
            opening_scene_name = next(
                (name for name in files if Path(name).name == "opening_scene.md"), None
            ) or next(
                (name for name in files if Path(name).name == "opening_scene.txt"), None
            )
            if opening_scene_name:
                opening_scene_text = await _read_gist_file(session, files[opening_scene_name])
                if opening_scene_text and opening_scene_text.strip():
                    # Keep only the narrative scene, discard summary after ---.
                    clean_scene = opening_scene_text.split('\n---\n')[0].strip()
                    opening_scene_path = target_dir / f"{full_name}+opening_scene.md"
                    opening_scene_path.write_text(clean_scene, encoding="utf-8")
                    saved.append(f"{target_path}/{opening_scene_path.name}")
                    print(f"✅ Saved opening scene: {opening_scene_path.name}")

        thumb_name = next(
            (name for name in files if Path(name).name == "thumb.md"), None
        )
        if thumb_name:
            thumb_text = await _read_gist_file(session, files[thumb_name]) or ""
            for index, image_url in enumerate(
                re.findall(r'src="([^"]+)"', thumb_text)
            ):
                try:
                    ext = os.path.splitext(urlparse(image_url).path)[1] or ".jpg"
                    image_name = (
                        f"{full_name}{ext}" if index == 0
                        else f"{full_name}_{index}{ext}"
                    )
                    async with session.get(
                        image_url,
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as resp:
                        if resp.status >= 400:
                            raise RuntimeError(f"HTTP {resp.status}")
                        (target_dir / image_name).write_bytes(await resp.read())
                    saved.append(f"{target_path}/{image_name}")
                except Exception as exc:
                    print(f"Failed to download {item_type} image {image_url}: {exc}")

    return {
        "name": full_name,
        "kind": install_as,
        "item_type": item_type,
        install_as: item_name,
        "files": saved,
    }


async def _install_role_from_store(gist_id: str) -> dict:
    """Install a role gist - or a character gist - into chats/roles/."""
    return await _install_from_store(gist_id, "role")


async def _install_persona_from_store(gist_id: str) -> dict:
    """Install a persona gist - or a character gist - into chats/personas/."""
    return await _install_from_store(gist_id, "persona")


async def api_store_install(request: Request) -> Response:
    """Install a store item into chats/roles/ or chats/personas/.

    ``kind`` is the install *target* ("role" or "persona"). Characters are
    published once (GOCHATAPPCHARACTERTAG_*) but installable either way, so a
    character gist is accepted by both targets; role and persona gists install
    as themselves only.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    kind = str(payload.get("kind") or "role").strip().lower()
    gist_id = _parse_gist_id(payload.get("gist_id") or payload.get("id"))
    if not gist_id:
        return web.json_response(
            {"error": "A valid gist_id is required."}, status=400
        )
    if kind not in ("role", "persona"):
        return web.json_response(
            {"error": f"Installing '{kind}' items is not supported."}, status=400
        )

    try:
        if kind == "role":
            result = await _install_role_from_store(gist_id)
        else:
            result = await _install_persona_from_store(gist_id)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({"ok": True, **result})


def _uninstall_role(gist_id: str) -> list[str]:
    """Delete an installed role, its images, context and status files."""
    removed = []

    def _remove(path: Path) -> None:
        try:
            path.unlink()
        except OSError as exc:
            print(f"Failed to remove {path}: {exc}")
            return
        try:
            rel = path.relative_to(BASE_DIR)
        except ValueError:
            rel = path
        removed.append(str(rel).replace("\\", "/"))

    full_names = set()
    if CHAT_ROLES_DIR.exists():
        # Both .md and .txt definitions count as installed names. Opening scene
        # sidecars are not names: turning them into prefixes would make the
        # cleanup below look for "<name>+opening_scene_*" files.
        for path in CHAT_ROLES_DIR.iterdir():
            if (
                path.is_file()
                and path.suffix in (".txt", ".md")
                and not path.stem.endswith("+opening_scene")
                and _installed_gist_id(path.stem) == gist_id
            ):
                full_names.add(path.stem)

        for path in CHAT_ROLES_DIR.iterdir():
            if not path.is_file():
                continue
            stem = path.stem
            # "<name>!<gist>" matches the definition and every plain image;
            # "<name>!<gist>+..." / "<name>!<gist>_..." match the opening scene
            # sidecar and any extra gallery image.
            if stem.endswith(f"!{gist_id}") or any(
                stem.startswith(f"{name}+") or stem.startswith(f"{name}_")
                for name in full_names
            ):
                _remove(path)

    for folder, suffix in ((CHAT_CONTEXT_DIR, ".txt"), (CHAT_CONFIG_DIR, ".status")):
        if not folder.exists():
            continue
        for path in folder.iterdir():
            if (
                path.is_file()
                and path.suffix == suffix
                and _installed_gist_id(path.stem) == gist_id
            ):
                _remove(path)

    return removed


def _uninstall_persona(gist_id: str) -> list[str]:
    """Delete an installed persona, its images, context and status files."""
    removed = []

    def _remove(path: Path) -> None:
        try:
            path.unlink()
        except OSError as exc:
            print(f"Failed to remove {path}: {exc}")
            return
        try:
            rel = path.relative_to(BASE_DIR)
        except ValueError:
            rel = path
        removed.append(str(rel).replace("\\", "/"))

    full_names = set()
    if CHAT_PERSONAS_DIR.exists():
        # Personas installed as characters are stored as .md, so both suffixes
        # count; opening scene sidecars are not names.
        for path in CHAT_PERSONAS_DIR.iterdir():
            if (
                path.is_file()
                and path.suffix in (".txt", ".md")
                and not path.stem.endswith("+opening_scene")
                and _installed_gist_id(path.stem) == gist_id
            ):
                full_names.add(path.stem)

        for path in CHAT_PERSONAS_DIR.iterdir():
            if not path.is_file():
                continue
            stem = path.stem
            # Same cleanup rule as roles: the definition and its images end in
            # "!<gist_id>", sidecars append "+..." or "_..." to that name.
            if stem.endswith(f"!{gist_id}") or any(
                stem.startswith(f"{name}+") or stem.startswith(f"{name}_")
                for name in full_names
            ):
                _remove(path)

    for folder, suffix in ((CHAT_CONTEXT_DIR, ".txt"), (CHAT_CONFIG_DIR, ".status")):
        if not folder.exists():
            continue
        for path in folder.iterdir():
            if (
                path.is_file()
                and path.suffix == suffix
                and _installed_gist_id(path.stem) == gist_id
            ):
                _remove(path)

    return removed


async def api_store_uninstall(request: Request) -> Response:
    """Uninstall a role or persona installed from the community store."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    kind = str(payload.get("kind") or "role").strip().lower()
    gist_id = _parse_gist_id(payload.get("gist_id") or payload.get("id"))
    if not gist_id:
        return web.json_response(
            {"error": "A valid gist_id is required."}, status=400
        )
    if kind not in ("role", "persona"):
        return web.json_response(
            {"error": f"Uninstalling '{kind}' items is not supported."}, status=400
        )

    if kind == "role":
        removed = _uninstall_role(gist_id)
        not_found_msg = "That role is not installed."
    else:
        removed = _uninstall_persona(gist_id)
        not_found_msg = "That persona is not installed."
    if not removed:
        return web.json_response(
            {"ok": False, "error": not_found_msg}, status=404
        )
    return web.json_response({"ok": True, "removed": removed})


# --- Story Creator (public gist publishing) ---------------------------------
# /story runs web/story_creator.html. The page builds a story in the browser and
# posts it here, and this module publishes it as a public gist in the GOCHATAPP
# convention so any install can pick it up with /api/story/install:
#
#   GOCHATAPPSTORYTAG_<story>.md    story backstory -> story_context/context.txt
#   character_<name>.txt            one file per character
#   <name>_thumb.md                 <img src="..."> portrait for that character
#   storyelement_<name>.txt         one file per story element
#   thumb.md                        <img src="..."> story cover
#
# Gist files are text only, so images are uploaded to ImgBB (IMGBB_API_KEY) and
# the gist carries the public URLs.

STORY_TAG_PREFIX = "GOCHATAPPSTORYTAG_"
STORY_IMAGE_SIZE = 450


def _story_file_slug(value: str) -> str:
    """Sanitize a story/character/element name into a gist-safe file stem."""
    return _sanitize_role_name(str(value or ""))


def _story_thumb_markdown(image_url: str, size: int = STORY_IMAGE_SIZE) -> str:
    """Wrap a public image URL in the <img> markup the installers parse."""
    safe = (
        str(image_url or "")
        .replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<img width="{size}" height="{size}" alt="image" src="{safe}" />\n'


def _story_first_image_url(text: str) -> str:
    """First src="..." URL inside a thumb markdown file."""
    match = re.search(r'src="([^"]+)"', text or "")
    return match.group(1) if match else ""


def _story_description_text(value) -> str:
    """Normalize a description (string or list of lines) to plain text."""
    if isinstance(value, (list, tuple)):
        value = "\n".join(str(part) for part in value)
    return str(value or "").strip()


def _story_unique_stem(stem: str, used: set) -> str:
    """Return a file stem that is not in *used* yet, and reserve it."""
    candidate = stem or "story"
    counter = 2
    while candidate in used:
        candidate = f"{stem}_{counter}"
        counter += 1
    used.add(candidate)
    return candidate


async def _imgbb_upload_base64(
    session: aiohttp.ClientSession, image_base64: str, name: str = ""
) -> str:
    """Upload a base64 (or data-URL) image to ImgBB and return its public URL."""
    api_key = get_imgbb_api_key().strip()
    if not api_key:
        raise RuntimeError(
            "ImgBB API key is not configured. Add IMGBB_API_KEY to config.yaml "
            "or on the Setup page."
        )

    payload = str(image_base64 or "").strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    if not payload:
        raise RuntimeError("No image data to upload.")

    form = aiohttp.FormData()
    form.add_field("key", api_key)
    form.add_field("image", payload)
    if name:
        form.add_field("name", str(name)[:64])

    async with session.post(
        "https://api.imgbb.com/1/upload",
        data=form,
        timeout=aiohttp.ClientTimeout(total=60),
    ) as resp:
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = {}
        if resp.status >= 400 or not isinstance(body, dict) or not body.get("success"):
            error = body.get("error") if isinstance(body, dict) else None
            if isinstance(error, dict):
                error = error.get("message")
            raise RuntimeError(
                f"ImgBB upload failed: {error or f'HTTP {resp.status}'}"
            )
        data = body.get("data") or {}
        url = str(data.get("display_url") or data.get("url") or "")
        if not url:
            raise RuntimeError("ImgBB returned no image URL.")
        return url


async def _story_public_image_url(
    session: aiohttp.ClientSession, image, label: str
) -> str:
    """Resolve an image entry to a public URL (data URLs go up to ImgBB)."""
    if isinstance(image, str):
        image = {"url": image}
    if not isinstance(image, dict):
        return ""
    url = str(image.get("url") or image.get("data_url") or "").strip()
    if not url:
        return ""
    if url.startswith("data:"):
        return await _imgbb_upload_base64(session, url, label)
    return url


async def _create_gist(gist_data: dict) -> dict:
    """POST a new gist to GitHub and return the API JSON."""
    github_token = str(CONFIG.get("GITHUB_TOKEN", "") or "").strip()
    headers = {
        "Authorization": f"token {github_token}",
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": "Vivid-Story-Creator",
    }
    async with aiohttp.ClientSession() as session:
        async with session.post(
            "https://api.github.com/gists",
            json=gist_data,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            if resp.status >= 400:
                detail = (await resp.text()).strip()
                raise RuntimeError(f"GitHub API error {resp.status}: {detail[:300]}")
            return await resp.json()


async def _download_bytes(session: aiohttp.ClientSession, url: str) -> bytes:
    """Download one image (ImgBB or GitHub raw) as bytes."""
    async with session.get(
        url,
        headers={"User-Agent": "Mozilla/5.0"},
        timeout=aiohttp.ClientTimeout(total=60),
    ) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"HTTP {resp.status}")
        return await resp.read()


async def api_story_save(request: Request) -> Response:
    """Publish the Story Creator's story as a new public GitHub gist."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    name = str(payload.get("name") or "").strip()
    if not name:
        return web.json_response(
            {"error": "A story name is required."}, status=400
        )

    github_token = str(CONFIG.get("GITHUB_TOKEN", "") or "").strip()
    if not github_token or github_token == "your-github-token":
        return web.json_response({"error": "GitHub token not configured"}, status=400)

    characters = payload.get("characters") or []
    elements = payload.get("story_elements")
    if elements is None:
        elements = payload.get("storyElements")
    elements = elements or []
    if not isinstance(characters, list) or not isinstance(elements, list):
        return web.json_response(
            {"error": "characters and story_elements must be lists."}, status=400
        )
    characters = [entry for entry in characters if isinstance(entry, dict)]
    elements = [entry for entry in elements if isinstance(entry, dict)]

    story_slug = _story_file_slug(name)
    description = _story_description_text(payload.get("description"))

    # Upload any new (data URL) images first: a failed upload must not leave a
    # half-published gist behind.
    async with aiohttp.ClientSession() as session:
        try:
            story_image = await _story_public_image_url(
                session, payload.get("image"), f"{story_slug}_thumb"
            )
            character_images = [
                await _story_public_image_url(
                    session,
                    entry.get("image"),
                    f"character_{_story_file_slug(entry.get('name'))}",
                )
                for entry in characters
            ]
            element_images = [
                await _story_public_image_url(
                    session,
                    entry.get("image"),
                    f"storyelement_{_story_file_slug(entry.get('name'))}",
                )
                for entry in elements
            ]
        except Exception as exc:
            return web.json_response(
                {"ok": False, "error": f"Image upload failed: {exc}"}, status=502
            )

    files: dict[str, str] = {}
    used: set[str] = set()

    tag_stem = _story_unique_stem(story_slug, used)
    files[f"{STORY_TAG_PREFIX}{tag_stem}.md"] = (
        f"# {name}\n\n{description}\n" if description else f"# {name}\n"
    )
    if story_image:
        files["thumb.md"] = _story_thumb_markdown(story_image)

    for entry, image_url in zip(characters, character_images):
        display = str(entry.get("name") or "").strip()
        text = _story_description_text(entry.get("description"))
        if not display or not text:
            continue
        stem = _story_unique_stem(_story_file_slug(display), used)
        files[f"character_{stem}.txt"] = text + "\n"
        if image_url:
            files[f"{stem}_thumb.md"] = _story_thumb_markdown(image_url)

    for entry, image_url in zip(elements, element_images):
        display = str(entry.get("name") or "").strip()
        text = _story_description_text(entry.get("description"))
        if not display or not text:
            continue
        stem = _story_unique_stem(_story_file_slug(display), used)
        files[f"storyelement_{stem}.txt"] = text + "\n"
        if image_url:
            files[f"{stem}_thumb.md"] = _story_thumb_markdown(image_url)

    # The gist description is the Story Creator's Story Description so it shows
    # under the gist title (the field is single-line, so collapse any breaks).
    # Fall back to the story name when no description was entered.
    gist_description = " ".join(description.split()) or f"Character.XI story: {name}"
    gist_data = {
        "description": gist_description,
        "public": bool(payload.get("public", True)),
        "files": {fname: {"content": content} for fname, content in files.items()},
    }
    try:
        result = await _create_gist(gist_data)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({
        "ok": True,
        "gist_id": result.get("id", ""),
        "html_url": result.get("html_url", ""),
        "files": sorted(files),
    })


async def _read_story_gist(
    session: aiohttp.ClientSession, files: dict
) -> dict | None:
    """Parse a GOCHATAPP story gist into the Story Creator's story shape."""
    tag_name = next(
        (name for name in files if STORY_TAG_PREFIX in Path(name).name), None
    )
    if not tag_name:
        return None

    tag_text = await _read_gist_file(session, files[tag_name]) or ""
    story_slug = Path(tag_name).stem.replace(STORY_TAG_PREFIX, "")

    story_name = story_slug
    description = tag_text.strip()
    if description.startswith("# "):
        first_line, _, rest = description.partition("\n")
        story_name = first_line[2:].strip() or story_slug
        description = rest.strip()

    story = {
        "name": story_name,
        "description": description,
        "image": {"url": "", "meta": ""},
        "characters": [],
        "story_elements": [],
    }

    thumb_cache: dict[str, str] = {}

    async def _thumb_url(slug: str) -> str:
        for candidate in (
            f"{slug}_thumb.md",
            f"character_{slug}_thumb.md",
            f"storyelement_{slug}_thumb.md",
        ):
            info = files.get(candidate)
            if info is None:
                continue
            if candidate not in thumb_cache:
                text = await _read_gist_file(session, info) or ""
                thumb_cache[candidate] = _story_first_image_url(text)
            return thumb_cache[candidate]
        return ""

    if "thumb.md" in files:
        text = await _read_gist_file(session, files["thumb.md"]) or ""
        story["image"]["url"] = _story_first_image_url(text)

    for name, info in files.items():
        base = Path(name).name
        stem = Path(base).stem
        if base.startswith("character_") and base.endswith(".txt"):
            slug = stem[len("character_"):]
            text = await _read_gist_file(session, info) or ""
            story["characters"].append({
                "name": slug.replace("_", " "),
                "description": text.strip(),
                "image": {"url": await _thumb_url(slug), "meta": ""},
            })
        elif base.startswith("storyelement_") and base.endswith(".txt"):
            slug = stem[len("storyelement_"):]
            text = await _read_gist_file(session, info) or ""
            story["story_elements"].append({
                "name": slug.replace("_", " "),
                "description": text.strip(),
                "image": {"url": await _thumb_url(slug), "meta": ""},
            })

    return story


async def api_story_gist(request: Request) -> Response:
    """Read a story gist back into the Story Creator."""
    gist_id = _parse_gist_id(
        request.query.get("gist_id") or request.query.get("id")
    )
    if not gist_id:
        return web.json_response(
            {"error": "A valid gist_id is required."}, status=400
        )

    try:
        async with aiohttp.ClientSession() as session:
            gist = await _fetch_gist(session, gist_id)
            files = gist.get("files") or {}
            story = await _read_story_gist(session, files)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    if story is None:
        return web.json_response(
            {
                "ok": False,
                "error": "That gist does not contain a "
                f"{STORY_TAG_PREFIX}* story file.",
            },
            status=400,
        )

    return web.json_response({
        "ok": True,
        "gist_id": gist_id,
        "html_url": f"https://gist.github.com/{gist_id}",
        "story": story,
    })


async def _install_story_gist(gist_id: str) -> dict:
    """Download a story gist into chats_stories/stories/<name>!<gist_id>/."""
    async with aiohttp.ClientSession() as session:
        gist = await _fetch_gist(session, gist_id)
        files = gist.get("files") or {}

        tag_name = next(
            (name for name in files if STORY_TAG_PREFIX in Path(name).name), None
        )
        if not tag_name:
            raise RuntimeError(
                f"This gist does not contain a {STORY_TAG_PREFIX}* story file."
            )

        tag_text = await _read_gist_file(session, files[tag_name]) or ""
        story_name = _sanitize_role_name(
            Path(tag_name).stem.replace(STORY_TAG_PREFIX, "")
        )
        full_name = f"{story_name}!{gist_id}"
        story_dir = STORIES_DIR / full_name

        (story_dir / "characters").mkdir(parents=True, exist_ok=True)
        (story_dir / "storyelements").mkdir(parents=True, exist_ok=True)
        (story_dir / "story_context").mkdir(parents=True, exist_ok=True)
        (story_dir / "backups").mkdir(parents=True, exist_ok=True)

        context_path = story_dir / "story_context" / "context.txt"
        context_path.write_text(tag_text, encoding="utf-8")
        saved = [f"stories/{full_name}/story_context/context.txt"]

        async def _save_image(url: str, dest: Path) -> None:
            if not url:
                return
            try:
                dest.write_bytes(await _download_bytes(session, url))
            except Exception as exc:
                print(f"Failed to download story image {url}: {exc}")
                return
            saved.append(f"stories/{full_name}/{dest.relative_to(story_dir).as_posix()}")

        for name, info in files.items():
            base = Path(name).name
            stem = Path(base).stem
            if base.startswith("character_") and base.endswith(".txt"):
                slug = stem[len("character_"):]
                text = await _read_gist_file(session, info) or ""
                dest = story_dir / "characters" / f"{slug}.txt"
                dest.write_text(text, encoding="utf-8")
                saved.append(f"stories/{full_name}/characters/{dest.name}")
                thumb = files.get(f"{slug}_thumb.md")
                if thumb is None:
                    thumb = files.get(f"character_{slug}_thumb.md")
                if thumb is not None:
                    await _save_image(
                        _story_first_image_url(
                            await _read_gist_file(session, thumb) or ""
                        ),
                        story_dir / "characters" / f"{slug}.jpg",
                    )
            elif base.startswith("storyelement_") and base.endswith(".txt"):
                slug = stem[len("storyelement_"):]
                text = await _read_gist_file(session, info) or ""
                dest = story_dir / "storyelements" / f"{slug}.txt"
                dest.write_text(text, encoding="utf-8")
                saved.append(f"stories/{full_name}/storyelements/{dest.name}")
                thumb = files.get(f"{slug}_thumb.md")
                if thumb is not None:
                    await _save_image(
                        _story_first_image_url(
                            await _read_gist_file(session, thumb) or ""
                        ),
                        story_dir / "storyelements" / f"{slug}.jpg",
                    )
            elif base.lower() == "thumb.md":
                await _save_image(
                    _story_first_image_url(
                        await _read_gist_file(session, info) or ""
                    ),
                    story_dir / "thumb.jpg",
                )

    return {"name": full_name, "story": story_name, "files": saved}


async def api_story_install(request: Request) -> Response:
    """Install a published story gist into chats_stories/stories/."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    gist_id = _parse_gist_id(payload.get("gist_id") or payload.get("id"))
    if not gist_id:
        return web.json_response(
            {"error": "A valid gist_id is required."}, status=400
        )

    try:
        result = await _install_story_gist(gist_id)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({"ok": True, **result})


async def api_story_imgbb(request: Request) -> Response:
    """Upload one Story Creator image to ImgBB and return its public URL."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    image_base64 = payload.get("image_base64") or payload.get("image") or ""
    if not image_base64:
        return web.json_response({"error": "image_base64 required"}, status=400)

    try:
        async with aiohttp.ClientSession() as session:
            url = await _imgbb_upload_base64(
                session, image_base64, str(payload.get("name") or "story")
            )
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({"ok": True, "url": url, "link": url})


async def api_ai_enhance(request: Request) -> Response:
    """Run one server-side completion for the Story Creator's AI Enhance."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    prompt = str(payload.get("prompt") or payload.get("user") or "").strip()
    if not prompt:
        return web.json_response({"error": "prompt required"}, status=400)
    system = str(payload.get("system") or "").strip()

    requested = str(payload.get("provider") or "").strip()
    provider = providers.get(requested) if requested else None
    provider_name = requested if provider is not None else ""
    if provider is None:
        for candidate in AI_PROVIDERS:
            if candidate in providers:
                provider_name, provider = candidate, providers[candidate]
                break
    if provider is None and providers:
        provider_name, provider = next(iter(providers.items()))
    if provider is None:
        return web.json_response(
            {"error": "No LLM provider is configured. Add one on the Setup page."},
            status=400,
        )

    model = str(payload.get("model") or "").strip()
    if not model:
        for cfg in providers_config:
            if cfg.get("name") == provider_name:
                model = str(cfg.get("model") or "").strip()
                break
    if not model:
        for bot in BOT_INSTANCES.values():
            if getattr(bot, "current_provider", "") == provider_name:
                model = str(getattr(bot, "current_model", "") or "").strip()
                if model:
                    break
    if not model:
        return web.json_response(
            {"error": f"No model selected for provider '{provider_name}'."},
            status=400,
        )

    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    log_character_gen_call = payload.get("log_context") == "character_gen"
    if log_character_gen_call:
        log_label = {
            "summary": "summary",
            "image_prompt": "image prompt",
            "tags": "tags",
            "field_enhancement": "field enhancement",
        }.get(payload.get("log_label"), "completion")
        print("\n--------------", flush=True)
        print(
            f"Character Generator LLM call | task={log_label} | provider={provider_name} | model={model}",
            flush=True,
        )
    try:
        text = await provider.chat(model, messages, {"temperature": 0.8})
    except Exception as exc:
        if log_character_gen_call:
            print(f"Character Generator LLM error: {exc}", flush=True)
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    text = str(text or "").strip()
    if not text:
        if log_character_gen_call:
            print("Character Generator LLM error: the model returned an empty reply.", flush=True)
        return web.json_response(
            {"ok": False, "error": "The model returned an empty reply."}, status=502
        )
    return web.json_response({
        "ok": True,
        "text": text,
        "provider": provider_name,
        "model": model,
    })


async def api_llm_prompts(request: Request) -> Response:
    """Return all LLM prompts for frontend tools (Persona Maker, Story Creator)."""
    from .prompt_loader import (
        get_persona_maker_persona_description,
        get_persona_maker_persona_description_system,
        get_persona_maker_persona_image_prompt,
        get_persona_maker_persona_image_prompt_system,
        get_persona_maker_persona_summary_50_words,
        get_persona_maker_persona_summary_50_words_system,
        get_persona_maker_persona_name,
        get_persona_maker_persona_name_system,
        get_story_creator_story_description,
        get_story_creator_story_description_system,
        get_story_creator_character_description,
        get_story_creator_character_description_system,
        get_story_creator_element_description,
        get_story_creator_element_description_system,
        get_story_creator_character_image_prompt,
        get_story_creator_character_image_prompt_system,
        get_story_creator_element_image_prompt,
        get_story_creator_element_image_prompt_system,
    )
    
    return web.json_response({
        "persona_maker": {
            "persona_description": {
                "system": get_persona_maker_persona_description_system(),
                "user": get_persona_maker_persona_description(),
            },
            "persona_image_prompt": {
                "system": get_persona_maker_persona_image_prompt_system(),
                "user": get_persona_maker_persona_image_prompt(),
            },
            "persona_summary_50_words": {
                "system": get_persona_maker_persona_summary_50_words_system(),
                "user": get_persona_maker_persona_summary_50_words(),
            },
            "persona_name": {
                "system": get_persona_maker_persona_name_system(),
                "user": get_persona_maker_persona_name(),
            },
        },
        "story_creator": {
            "story_description": {
                "system": get_story_creator_story_description_system(),
                "user": get_story_creator_story_description(),
            },
            "character_description": {
                "system": get_story_creator_character_description_system(),
                "user": get_story_creator_character_description(),
            },
            "element_description": {
                "system": get_story_creator_element_description_system(),
                "user": get_story_creator_element_description(),
            },
            "character_image_prompt": {
                "system": get_story_creator_character_image_prompt_system(),
                "user": get_story_creator_character_image_prompt(),
            },
            "element_image_prompt": {
                "system": get_story_creator_element_image_prompt_system(),
                "user": get_story_creator_element_image_prompt(),
            },
        },
    })


async def role_maker_page(request: Request) -> Response:
    """Serve the Role Maker page."""
    return await _serve_page("role_maker.html")


async def spicychat_converter_page(request: Request) -> Response:
    """Serve the SpicyChat Converter page."""
    return await _serve_page("spicychat_converter.html")


async def story_creator_page(request: Request) -> Response:
    """Serve the Story Creator page (builds and publishes story gists)."""
    return await _serve_page("story_creator.html")


async def persona_maker_page(request: Request) -> Response:
    """Serve the Persona Maker page."""
    return await _serve_page("persona_maker.html")


async def character_gen_page(request: Request) -> Response:
    """Serve the Character Generator page."""
    return await _serve_page("character_gen.html")


async def commands_page(request: Request) -> Response:
    """Serve the Commands Reference page."""
    return await _serve_page("commands.html")


async def _serve_page(filename: str) -> Response:
    page = WEB_DIR / filename
    if page.exists():
        return web.FileResponse(page)
    return web.Response(text=f"{filename} not found", status=404)


async def setup_page(request: Request) -> Response:
    return await _serve_page("setup.html")


async def browser_page(request: Request) -> Response:
    return await _serve_page("browser.html")


async def browser_static_page(request: Request) -> Response:
    return await _serve_page("browser_static.html")


def create_web_app() -> web.Application:
    """Create and configure the aiohttp web application."""
    app = web.Application(client_max_size=MAX_IMAGE_UPLOAD_BYTES * 2)

    if WEB_DIR.exists():
        app.router.add_static("/static/", path=WEB_DIR, name="static")

    app.router.add_get("/", index, name="index")
    # Some pages (role_maker.html, persona_maker.html) link back with a
    # relative "index.html"; serve the dashboard there too.
    app.router.add_get("/index.html", index, name="index_html")
    app.router.add_get("/chat", chat_page, name="chat")
    app.router.add_get("/setup", setup_page, name="setup")
    app.router.add_get("/browse", browser_page, name="browse")
    app.router.add_get("/browser", browser_page, name="browser")
    app.router.add_get("/browser_static", browser_static_page, name="browser_static")
    app.router.add_get("/role_maker", role_maker_page, name="role_maker")
    app.router.add_get("/role", role_maker_page, name="role")
    app.router.add_get("/persona_maker", persona_maker_page, name="persona_maker")
    app.router.add_get("/persona", persona_maker_page, name="persona")
    app.router.add_get("/character_gen", character_gen_page, name="character_gen")
    app.router.add_get("/story_creator", story_creator_page, name="story_creator")
    # The dashboard's Story Maker cards link to /story and /story2.
    app.router.add_get("/story", story_creator_page, name="story")
    app.router.add_get("/story2", story_creator_page, name="story2")
    app.router.add_get("/commands", commands_page, name="commands")

    app.router.add_get("/api/bots", api_bots)
    app.router.add_get("/api/bots/{name}/status", api_bot_status)
    app.router.add_get("/api/bots/{name}/history", api_bot_history)
    app.router.add_post("/api/bots/{name}/message", api_send_message)
    app.router.add_post("/api/bots/{name}/role", api_switch_role)
    app.router.add_post("/api/bots/{name}/provider", api_switch_provider)
    app.router.add_post("/api/bots/{name}/model", api_switch_model)
    app.router.add_post("/api/bots/{name}/command", api_execute_command)
    app.router.add_get("/api/providers", api_providers)
    app.router.add_get("/api/models/{provider}", api_models)
    app.router.add_get("/api/models", api_models_query)

    # Role Maker API
    app.router.add_get("/api/templates", api_templates)
    app.router.add_get("/api/servers", api_servers)
    app.router.add_get("/api/server_models", api_server_models)
    app.router.add_post("/api/character_gen_details", api_character_gen_details)
    app.router.add_get("/api/character_gen_tags", api_character_gen_tags)
    app.router.add_post("/api/character_gen_image", api_character_gen_image)
    app.router.add_post("/api/create_role_stream", api_create_role_stream)
    app.router.add_post("/api/imgbb/upload", api_imgbb_upload)
    app.router.add_post("/api/catbox/upload", api_catbox_upload)
    app.router.add_post("/api/roles/image_upload", api_role_image_upload)
    app.router.add_post("/api/github/gist", api_github_gist)
    app.router.add_post("/api/roles/save", api_roles_save)
    app.router.add_post("/api/character_gen/save_local", api_character_gen_save_local)

    # SpicyChat Converter API
    app.router.add_get("/spicychat_converter", spicychat_converter_page, name="spicychat_converter")
    app.router.add_post("/api/spicychat_convert", api_spicychat_convert)

    # Persona Maker API
    app.router.add_get("/api/personas", api_personas)
    app.router.add_post("/api/personas", api_personas)
    app.router.add_get("/api/persona_templates", api_persona_templates)

    # Community store API (backs /browse)
    app.router.add_get("/api/store", api_store)
    app.router.add_get("/api/installed", api_installed)
    app.router.add_post("/api/store/install", api_store_install)
    app.router.add_post("/api/store/uninstall", api_store_uninstall)

    # Story Creator API (backs /story)
    app.router.add_post("/api/story/save", api_story_save)
    app.router.add_get("/api/story/gist", api_story_gist)
    app.router.add_post("/api/story/install", api_story_install)
    app.router.add_post("/api/story/imgbb", api_story_imgbb)
    app.router.add_post("/api/ai/enhance", api_ai_enhance)

    # LLM Prompts API (for frontend tools)
    app.router.add_get("/api/llm_prompts", api_llm_prompts)

    app.router.add_get("/api/config", api_config_get)
    app.router.add_post("/api/config", api_config_post)
    app.router.add_post("/api/config/reload", api_config_reload)
    app.router.add_post("/api/test/telegram", api_test_telegram)
    app.router.add_post("/api/test/provider", api_test_provider)

    return app
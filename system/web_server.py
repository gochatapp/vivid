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
    CHAT_BACKUPS_DIR,
    CHAT_CONFIG_DIR,
    CHAT_CONTEXT_DIR,
    CHAT_PERSONAS_DIR,
    CHAT_ROLES_DIR,
    CONFIG,
    CONFIG_PATH,
    AI_PROVIDERS,
    STORIES_DIR,
    get_creator_pack_config,
    get_imgbb_api_key,
    providers,
    provider_display_info,
    providers_config,
    reload_config,
    write_config,
    TELEGRAM_USER_ID,
    BOT_INSTANCES,
)
from . import creator_pack as creator_pack_api
from .bot_instance import BotInstance
from .providers import create_provider
from .character_generator import (
    CHARACTER_TAG_QUOTAS,
    generate_character_details,
    load_allowed_character_tag_categories,
    load_allowed_character_tags,
)
from .character_image import (
    CharacterImageError,
    IMAGE_UPLOAD_TOO_LARGE_ERROR,
    MAX_IMAGE_UPLOAD_BYTES,
    OUTPUT_SIZE as CHARACTER_IMAGE_OUTPUT_SIZE,
    animation_preview_frame,
    character_image_for_saving,
    image_bytes_to_jpeg,
    is_animated_webp,
    process_character_image,
)
from .chat_files import (
    get_chat_persona_files,
    get_chat_role_files,
)

# Path to web static files
WEB_DIR = BASE_DIR / "web"

# --- Community store (GitHub Gist) -----------------------------------------
# The browser at /browser is a *read-only* consumer of the scan record the
# separate chatDB scanner publishes (chatDB/scan_data.py -> scan_data.json).
# Nothing in pychat writes the store record: publishing is the scanner's job,
# so /browser only ever reads it. Fetching it server-side keeps the GitHub rate
# limit on the app (optionally authenticated with GITHUB_TOKEN) instead of the
# visitor's IP.
STORE_GIST_ID = "4f4cde4c3ff29da02a89a613e039f900"
STORE_DB_FILENAME = "scan_data.json"
STORE_COMMUNITY_DB_FILENAME = "scan_data_community.json"
STORE_TIER_CURATED = "curated"
STORE_TIER_COMMUNITY = "community"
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
# LLM and Character Generator APIs
# ============================================================

async def api_servers(request: Request) -> Response:
    """List configured LLM servers/providers for browser-based tools."""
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
        categories = load_allowed_character_tag_categories()
    except (OSError, ValueError):
        return web.json_response(
            {"error": "Character Generator tags could not be loaded."},
            status=500,
        )
    return web.json_response(
        {"tags": tags, "categories": categories, "quotas": CHARACTER_TAG_QUOTAS}
    )


async def api_character_gen_image(request: Request) -> Response:
    """Validate a Character Generator portrait upload.

    Stills are resized to 450 × 450 PNG; animated WebP must already be
    450 × 450 and at most ten seconds long, and is returned untouched so the
    original animation is what gets saved and uploaded.
    """
    if request.content_length and request.content_length > MAX_IMAGE_UPLOAD_BYTES:
        return web.json_response({"error": IMAGE_UPLOAD_TOO_LARGE_ERROR}, status=413)

    image_data = bytearray()
    async for chunk in request.content.iter_chunked(64 * 1024):
        image_data.extend(chunk)
        if len(image_data) > MAX_IMAGE_UPLOAD_BYTES:
            return web.json_response({"error": IMAGE_UPLOAD_TOO_LARGE_ERROR}, status=413)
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


async def api_character_gen_image_frame(request: Request) -> Response:
    """Return the still preview frame of a pasted animated WebP.

    The Character Generator previews this PNG when the browser cannot play
    the animation; the animated WebP itself is still what gets saved.
    """
    if request.content_length and request.content_length > MAX_IMAGE_UPLOAD_BYTES:
        return web.json_response({"error": IMAGE_UPLOAD_TOO_LARGE_ERROR}, status=413)

    image_data = bytearray()
    async for chunk in request.content.iter_chunked(64 * 1024):
        image_data.extend(chunk)
        if len(image_data) > MAX_IMAGE_UPLOAD_BYTES:
            return web.json_response({"error": IMAGE_UPLOAD_TOO_LARGE_ERROR}, status=413)
    if not image_data:
        return web.json_response({"error": "Choose an image to upload."}, status=400)

    try:
        frame = animation_preview_frame(bytes(image_data))
    except CharacterImageError as exc:
        return web.json_response({"error": str(exc)}, status=400)

    return web.Response(
        body=frame,
        content_type="image/png",
        headers={"Cache-Control": "no-store"},
    )








async def api_imgbb_upload(request: Request) -> Response:
    """Upload a base64 character thumbnail to ImgBB and return its public URL.

    Character gists are public, so a local ``/static`` copy would not resolve
    on another install; the URL has to be a real ImgBB link.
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
                session, image_base64, str(data.get("name") or "character")
            )
    except Exception as e:
        return web.json_response({"error": str(e)}, status=502)

    return web.json_response({"url": url, "host": "imgbb"})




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
    """Upload a character thumbnail to ImgBB or Catbox and return its public URL."""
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


def _sanitize_role_name(name: str) -> str:
    """Sanitize role name for filesystem."""
    import re
    name = (name or "").strip().replace(" ", "_")
    name = re.sub(r"[^A-Za-z0-9_-]", "", name)
    name = re.sub(r"[_-]{2,}", "_", name)
    name = name.strip("_-")
    return name[:80] or "role"


# --- Local character state (Character Generator pickers + /browser Local) ---
LOCAL_STEM_SUFFIX = "!local"
LOCAL_PORTRAIT_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".mp4")


def _local_stem_for(safe_name: str) -> str:
    """File stem of a newly saved local character: always ``Name!local``.

    The ``!local`` suffix is what makes a character local (the third storage
    state next to curated and community); it is used even when the same
    character is also published online, so the local copy never carries a
    Gist id.
    """
    return f"{safe_name}{LOCAL_STEM_SUFFIX}"


def _is_safe_stem(stem: str) -> bool:
    """True when *stem* is a plain file stem (no separators or traversal)."""
    text = str(stem or "").strip()
    if not text or text in (".", "..") or ".." in text:
        return False
    return not any(ch in text for ch in '/\\:*?"<>|')


def _is_local_stem(stem: str) -> bool:
    """True when *stem* is a local character: its name ends in ``!local``.

    Installed copies of published records (``Name!<gist_id>``) and legacy
    plain stems are not local characters.
    """
    return str(stem or "").strip().lower().endswith(LOCAL_STEM_SUFFIX)


def _character_files(directory: Path) -> list:
    """Role/persona definition files in *directory* (sidecars skipped)."""
    if not directory.exists():
        return []
    files = {}
    for suffix in (".md", ".txt"):
        for path in directory.glob(f"*{suffix}"):
            stem = path.stem
            if stem.endswith(("+opening_scene", ".image", ".gist_id")):
                continue
            if stem in ("thumb", "image", "image_prompt"):
                continue
            files.setdefault(stem, path)
    return [files[stem] for stem in sorted(files, key=str.casefold)]


def _portrait_path(directory: Path, stem: str):
    """The portrait file stored next to a local character, if any."""
    for ext in LOCAL_PORTRAIT_EXTS:
        candidate = directory / f"{stem}{ext}"
        if candidate.is_file():
            return candidate
    return None


def _mime_for_suffix(suffix: str) -> str:
    return {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".mp4": "video/mp4",
    }.get(str(suffix).lower(), "application/octet-stream")


def _image_data_url(data: bytes, mime: str) -> str:
    """Data URL for image bytes (the browser previews it without CORS)."""
    if not data:
        return ""
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _image_mime_from_bytes(data: bytes, fallback: str = "image/jpeg") -> str:
    """Sniff an image's MIME type from its magic bytes."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return fallback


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
    # Extension for the saved portrait. The converter sends ".webp" for an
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
    """Save a generated character definition and portrait as a local role/persona.

    The portrait is a JPEG for stills and an animated WebP (saved as ``.webp``)
    when the pasted image was an animation.
    """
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
    opening_scene = str(data.get("opening_scene") or "").strip()
    if not name or not text or not image_base64:
        return web.json_response(
            {"error": "name, character_description, and image_base64 are required"},
            status=400,
        )
    if content_type not in ("persona", "role"):
        return web.json_response({"error": "type must be persona or role"}, status=400)

    try:
        image_data = base64.b64decode(image_base64.split(",")[-1], validate=True)
    except (ValueError, binascii.Error):
        return web.json_response({"error": "image_base64 must contain valid base64"}, status=400)
    if len(image_data) > MAX_IMAGE_UPLOAD_BYTES:
        return web.json_response({"error": IMAGE_UPLOAD_TOO_LARGE_ERROR}, status=413)
    try:
        portrait_data, portrait_ext = character_image_for_saving(image_data)
    except CharacterImageError as exc:
        return web.json_response({"error": str(exc)}, status=400)

    safe_name = _sanitize_role_name(name)
    overwrite = bool(data.get("overwrite"))
    requested_stem = str(data.get("stem") or "").strip()
    if overwrite:
        # Re-editing a local character: overwrite the same ``Name!local`` stem
        # verbatim.
        stem = requested_stem or _local_stem_for(safe_name)
        if not _is_safe_stem(stem):
            return web.json_response(
                {"error": "stem must be a plain file stem (no paths)."}, status=400
            )
        safe_name = stem
    else:
        safe_name = _local_stem_for(safe_name)
    directory = CHAT_PERSONAS_DIR if content_type == "persona" else CHAT_ROLES_DIR
    markdown_path = directory / f"{safe_name}.md"
    image_path = directory / f"{safe_name}{portrait_ext}"
    scene_path = directory / f"{safe_name}+opening_scene.md"
    if (directory / f"{safe_name}.txt").exists():
        return web.json_response(
            {"error": f"A {content_type} named '{safe_name}' already exists as a legacy .txt file."},
            status=409,
        )
    files_to_write = [
        (markdown_path, text),
        (image_path, portrait_data),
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
                if overwrite:
                    path.write_bytes(content)
                else:
                    with path.open("xb") as output:
                        output.write(content)
            else:
                if overwrite:
                    path.write_text(content, encoding="utf-8")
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

    if overwrite:
        # An overwrite replaces the character outright: a stale opening scene
        # sidecar and an old portrait in another format would otherwise linger
        # next to it.
        if content_type != "role" or not opening_scene:
            (directory / f"{safe_name}+opening_scene.md").unlink(missing_ok=True)
        (directory / f"{safe_name}.character_gen.json").unlink(missing_ok=True)
        for ext in (".jpg", ".jpeg", ".png", ".webp", ".mp4"):
            old_portrait = directory / f"{safe_name}{ext}"
            if old_portrait != image_path:
                old_portrait.unlink(missing_ok=True)

    return web.json_response({
        "ok": True,
        "type": content_type,
        "name": safe_name,
        "overwritten": overwrite,
        "files": [str(path) for path, _ in files_to_write],
    })


def _local_character_files(directory: Path) -> list:
    """Only the ``Name!local`` definition files of *directory*.

    Installed copies of published records (``Name!<gist_id>``) and legacy
    plain stems are not local characters and are skipped.
    """
    return [path for path in _character_files(directory) if _is_local_stem(path.stem)]


def _local_display_name(stem: str) -> str:
    """Human name of a local stem: ``Ada_Lovelace!local`` -> ``Ada Lovelace``."""
    base = str(stem or "")
    if _is_local_stem(base):
        base = base[: -len(LOCAL_STEM_SUFFIX)]
    return base.replace("_", " ")


def _local_entry(path: Path) -> dict:
    """Picker/browser entry for one local definition file."""
    return {
        "stem": path.stem,
        "name": _local_display_name(path.stem),
        "file": path.name,
    }


async def api_character_gen_local(request: Request) -> Response:
    """List the local characters: ``Name!local`` roles, personas and stories.

    ``source=local`` in the Browser and the Character Generator's edit dropdown
    both read this. Only stems ending in ``!local`` are local; a published
    record's local copy is no longer a separate state.
    """
    roles = [_local_entry(path) for path in _local_character_files(CHAT_ROLES_DIR)]
    personas = [_local_entry(path) for path in _local_character_files(CHAT_PERSONAS_DIR)]
    stories = []
    if STORIES_DIR.exists():
        for path in sorted(STORIES_DIR.iterdir(),
                           key=lambda item: item.name.casefold()):
            if not path.is_dir() or path.name.startswith("."):
                continue
            if not _is_local_stem(path.name):
                continue
            stories.append({
                "stem": path.name,
                "name": _local_display_name(path.name),
            })
    return web.json_response({
        "ok": True, "roles": roles, "personas": personas, "stories": stories,
    })


async def api_character_gen_local_load(request: Request) -> Response:
    """Load one local role/persona into the Character Generator."""
    kind = str(request.query.get("kind") or "role").strip().lower()
    stem = str(request.query.get("stem") or "").strip()
    if kind not in ("role", "persona"):
        return web.json_response({"error": "kind must be role or persona"}, status=400)
    if not _is_safe_stem(stem):
        return web.json_response({"error": "stem is required"}, status=400)
    if not _is_local_stem(stem):
        return web.json_response(
            {"error": f"'{stem}' is not a local character (its name must end in {LOCAL_STEM_SUFFIX})."},
            status=404,
        )
    directory = CHAT_PERSONAS_DIR if kind == "persona" else CHAT_ROLES_DIR
    definition = None
    for suffix in (".md", ".txt"):
        candidate = directory / f"{stem}{suffix}"
        if candidate.is_file():
            definition = candidate
            break
    if definition is None:
        return web.json_response(
            {"error": f"No local {kind} named '{stem}'."}, status=404
        )
    try:
        text = definition.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return web.json_response(
            {"error": f"Could not read {definition.name}: {exc}"}, status=500
        )
    opening_scene = ""
    scene_path = directory / f"{stem}+opening_scene.md"
    if scene_path.is_file():
        try:
            opening_scene = scene_path.read_text(
                encoding="utf-8", errors="replace"
            ).strip()
        except OSError:
            opening_scene = ""
    image_data_url = ""
    image_ext = ""
    portrait = _portrait_path(directory, stem)
    if portrait is not None:
        image_ext = portrait.suffix.lower()
        try:
            data = portrait.read_bytes()
        except OSError:
            data = b""
        image_data_url = _image_data_url(data, _mime_for_suffix(image_ext))
    return web.json_response({
        "ok": True,
        "kind": kind,
        "stem": stem,
        "name": _local_display_name(stem),
        "description": text,
        "opening_scene": opening_scene,
        "image_data_url": image_data_url,
        "image_ext": image_ext,
    })


async def _own_pack_records() -> tuple:
    """``(gist, records)`` for the user's own creator pack.

    Reads the pack (``find_creator_gist()`` adopts a pack the account already
    publishes into) and returns one entry per ``Character_*.md`` record.
    """
    settings = get_creator_pack_config()
    character_prefix = str(settings["character_prefix"])
    gist = await creator_pack_api.find_creator_gist()
    files = gist.get("files") or {}
    records = []
    for name in sorted(files):
        if not name.startswith(character_prefix) \
                or not name.lower().endswith(".md"):
            continue
        info = files.get(name) or {}
        try:
            content = await creator_pack_api.fetch_gist_file_text(info)
        except creator_pack_api.CreatorPackError:
            content = ""
        record = creator_pack_api.parse_character(content) if content else {}
        records.append({
            "filename": name,
            "name": record.get("name")
            or name[len(character_prefix):-3].replace("-", " "),
            "summary": record.get("summary") or "",
            "tags": record.get("tags") or [],
            "thumb": record.get("thumb") or "",
            "published_at": record.get("published_at") or "",
            "updated_at": record.get("updated_at")
            or str(info.get("updated_at") or ""),
        })
    return gist, records


async def api_character_gen_online(request: Request) -> Response:
    """List the records of the user's own creator pack (Online picker)."""
    try:
        gist, records = await _own_pack_records()
    except creator_pack_api.CreatorPackError as exc:
        return _creator_pack_error(exc)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)
    return web.json_response({
        "ok": True,
        "gist_id": str(gist.get("gist_id") or ""),
        "html_url": str(gist.get("html_url") or ""),
        "records": records,
    })


async def api_character_gen_online_load(request: Request) -> Response:
    """Load one Character_*.md record of the user's pack into the generator.

    The portrait is downloaded server-side and returned as ``image_data_url``:
    the browser cannot read an ImgBB image back into a canvas (CORS), so the
    generator could not re-use the portrait otherwise.
    """
    filename = str(request.query.get("filename") or "").strip()
    settings = get_creator_pack_config()
    character_prefix = str(settings["character_prefix"])
    if not filename.startswith(character_prefix) \
            or not filename.lower().endswith(".md") \
            or not _is_safe_stem(filename):
        return web.json_response(
            {"error": f"filename must be a {character_prefix}*.md record."},
            status=400,
        )
    try:
        gist = await creator_pack_api.find_creator_gist()
    except creator_pack_api.CreatorPackError as exc:
        return _creator_pack_error(exc)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)
    gist_id = str(gist.get("gist_id") or "")
    files = gist.get("files") or {}
    info = files.get(filename)
    if not gist_id or not info:
        return web.json_response(
            {"error": f"Your creator pack does not contain {filename}."},
            status=404,
        )
    try:
        text = await creator_pack_api.fetch_gist_file_text(info)
    except creator_pack_api.CreatorPackError as exc:
        return _creator_pack_error(exc)
    record = creator_pack_api.parse_character(text)
    image_data_url = ""
    if record["thumb"]:
        try:
            async with aiohttp.ClientSession() as session:
                data = await _download_bytes(session, record["thumb"])
            image_data_url = _image_data_url(data, _image_mime_from_bytes(data))
        except Exception:
            image_data_url = ""
    return web.json_response({
        "ok": True,
        "gist_id": gist_id,
        "filename": filename,
        "name": record["name"],
        "summary": record["summary"],
        "tags": record["tags"],
        "description": record["profile"],
        "image_prompt": record["image_prompt"],
        "opening_scene": record["opening_scene"],
        "source_url": record["source_url"],
        "original_description": record["original_description"],
        "published_at": record["published_at"],
        "created": record["created"],
        "updated_at": record["updated_at"],
        "image_data_url": image_data_url,
    })


def _local_delete_backup_dir() -> Path:
    """Fresh backup folder for one local delete (``<timestamp>[_n]``)."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = CHAT_BACKUPS_DIR / "local_deletes" / stamp
    candidate = base
    counter = 2
    while candidate.exists():
        candidate = base.with_name(f"{stamp}_{counter}")
        counter += 1
    return candidate


async def api_local_delete(request: Request) -> Response:
    """Move one local character's files into the local-deletes backup folder.

    Nothing is destroyed: the definition (``<stem>.md``/``.txt``), its
    portrait, ``<stem>+opening_scene.md`` and ``<stem>.character_gen.json`` are
    moved to ``chats_stories/chats/backups/local_deletes/<timestamp>/``. 404
    when no file matched.
    """
    try:
        payload = await request.json()
    except Exception:
        return web.json_response({"error": "Invalid JSON"}, status=400)
    if not isinstance(payload, dict):
        return web.json_response({"error": "JSON body must be an object"}, status=400)
    kind = str(payload.get("kind") or "").strip().lower()
    stem = str(payload.get("stem") or "").strip()
    if kind not in ("role", "persona"):
        return web.json_response({"error": "kind must be role or persona"}, status=400)
    if not _is_safe_stem(stem):
        return web.json_response({"error": "stem is required"}, status=400)
    directory = CHAT_PERSONAS_DIR if kind == "persona" else CHAT_ROLES_DIR
    candidates = [
        directory / f"{stem}.md",
        directory / f"{stem}.txt",
        directory / f"{stem}+opening_scene.md",
        directory / f"{stem}.character_gen.json",
    ] + [directory / f"{stem}{ext}" for ext in LOCAL_PORTRAIT_EXTS]
    existing = [path for path in candidates if path.is_file()]
    if not existing:
        return web.json_response(
            {"error": f"No local {kind} named '{stem}'."}, status=404
        )
    backup_dir = _local_delete_backup_dir()
    moved = []
    try:
        backup_dir.mkdir(parents=True, exist_ok=True)
        for path in existing:
            path.replace(backup_dir / path.name)
            moved.append(path.name)
    except OSError as exc:
        return web.json_response(
            {"error": f"Could not move the files: {exc}"}, status=500
        )
    try:
        backup = backup_dir.relative_to(BASE_DIR).as_posix()
    except ValueError:
        backup = str(backup_dir)
    return web.json_response({
        "ok": True,
        "kind": kind,
        "stem": stem,
        "backup": backup,
        "moved": moved,
    })


# --- Community store API ---------------------------------------------------
# Backs /browser: the character/story database, install targets and
# install/uninstall buttons on character cards.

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
        if resp.status == 401:
            # The store gist is public, so a 401 means the configured token was
            # sent and refused: a classic token stops working on its expiry date
            # (or when revoked). GitHub sends the expiry in
            # ``github-authentication-token-expiration``.
            expires = resp.headers.get("github-authentication-token-expiration") if resp.headers else None
            reason = f" (token expiration: {expires})" if expires else ""
            raise RuntimeError(
                "GitHub rejected GITHUB_TOKEN with 401 Bad credentials"
                f"{reason}. The token is expired or revoked; create a new token "
                "with the 'gist' scope and paste it into the Setup page or "
                "config.yaml."
            )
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


def _tag_store_section(data: dict, tier: str) -> None:
    """Stamp *tier* on every pack/record entry that does not carry one."""
    for section in ("gists", "characters", "stories"):
        entries = data.get(section)
        if isinstance(entries, dict):
            for entry in entries.values():
                if isinstance(entry, dict):
                    entry.setdefault("tier", tier)


def _normalize_store_half(raw: dict, tier: str, source_name: str) -> dict:
    """Validate one index half and give its rows a tier."""
    if not isinstance(raw, dict):
        raise RuntimeError(f"{source_name} is not a JSON object.")
    data = dict(raw)
    for key in ("characters", "stories"):
        section = data.get(key)
        if section is None:
            data[key] = {}
        elif not isinstance(section, (dict, list)):
            raise RuntimeError(f"{source_name} has an invalid '{key}' section.")
    data.setdefault("gists", {})
    _tag_store_section(data, tier)
    return data


async def _fetch_store_db() -> dict:
    """Download and merge the store's scan record (both index halves).

    The record is the creator-pack index built by the chatDB scanner, split in
    two disjoint files in the same gist:

      ``scan_data.json``            curated packs
      ``scan_data_community.json``  community packs

    Each file holds ``gists`` (one entry per pack), ``characters`` (records
    keyed ``"<creator gist>:<Character_*.md>"``) and ``stories`` (records keyed
    ``"<creator gist>:<Story_*.md>"``). Both are merged here into one payload
    and every entry is tagged with its ``tier``, so ``web/app.js`` can show
    Curated and Community from one fetch. There is no local store database and
    no write path here - the scanner owns the record.
    """
    halves = (
        (STORE_DB_FILENAME, STORE_TIER_CURATED),
        (STORE_COMMUNITY_DB_FILENAME, STORE_TIER_COMMUNITY),
    )
    merged: dict = {}
    found = 0
    async with aiohttp.ClientSession() as session:
        gist = await _fetch_gist(session, STORE_GIST_ID)
        files = gist.get("files") or {}
        for filename, tier in halves:
            file_info = files.get(filename)
            if file_info is None:
                continue
            text = await _read_gist_file(session, file_info)
            try:
                raw = json.loads(text)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Invalid JSON in {filename}: {exc}") from exc
            half = _normalize_store_half(raw, tier, filename)
            found += 1
            merged.setdefault("tag_rank", half.get("tag_rank") or {})
            for section in ("gists", "characters", "stories"):
                target = merged.setdefault(section, {})
                entries = half.get(section) or {}
                items = entries.items() if isinstance(entries, dict) \
                    else enumerate(entries)
                for key, entry in items:
                    target[key] = entry
    if not found:
        raise RuntimeError(
            f"The store gist does not contain {STORE_DB_FILENAME} or "
            f"{STORE_COMMUNITY_DB_FILENAME}."
        )
    merged.setdefault("gists", {})
    merged.setdefault("characters", {})
    merged.setdefault("stories", {})
    merged.setdefault("tag_rank", {})
    return merged


async def api_store(request: Request) -> Response:
    """Serve the store's scan record (scan_data.json) as-is, cached briefly."""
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
        # Print too: on a headless Linux box (nohup.out) this is the only place
        # the real cause shows up - GitHub rate limit from a missing
        # GITHUB_TOKEN, DNS/TLS failure, timeout, or a gist that lost its files.
        print(
            f"Store fetch failed ({type(exc).__name__}): {exc}",
            flush=True,
        )
        return web.json_response(
            {"error": f"Could not load store data: {exc}"}, status=502
        )

    _store_cache["data"] = data
    _store_cache["fetched_at"] = time.monotonic()
    return web.json_response(data)


def _installed_entries() -> list[dict]:
    """List installed character targets and stories (name!<gist_id>)."""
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


def _creator_pack_record_kind(filename: str) -> str:
    """Report what a creator-pack record file is ("" when it is not one).

    Creator packs (see system/creator_pack.py) keep every record in one gist as
    ``Character_<Slug>.md`` / ``Story_<Slug>.md``. Legacy tag-style gists keep a
    single ``GOCHATAPP*TAG_*`` file instead, which is still supported so old
    bookmarks keep installing.
    """
    name = Path(str(filename or "")).name
    if not name.lower().endswith(".md"):
        return ""
    settings = get_creator_pack_config()
    if name.startswith(str(settings["character_prefix"])):
        return "character"
    if name.startswith(str(settings["story_prefix"])):
        return "story"
    return ""


def _store_definition(
    files: dict, install_as: str, filename: str = ""
) -> tuple[str, str]:
    """Pick the definition file of a store gist and report what the gist is.

    ``install_as`` is the requested install target ("role" or "persona") and
    ``filename`` names one creator-pack record (``Character_<Slug>.md``); the
    store index lists every record separately, so the card's record has to be
    installed, not "whatever the gist holds first".

    Without ``filename`` a legacy tag gist installs its single definition, and a
    creator pack installs its only character record - more than one is an error,
    because guessing would install the wrong character.

    A role/persona gist installs as itself; a character record installs either
    way, which is why characters have two install paths while roles only have
    one. Returns ``(file_name, item_type)`` where item_type is "role",
    "persona" or "character".
    """
    own_prefix = ROLE_TAG_PREFIX if install_as == "role" else PERSONA_TAG_PREFIX
    character_records = [
        name for name in files if _creator_pack_record_kind(name) == "character"
    ]

    if filename:
        if filename not in files:
            raise RuntimeError(
                f"This gist no longer contains {filename}. "
                "Refresh the store and try again."
            )
        kind = _creator_pack_record_kind(filename)
        if kind == "story":
            raise RuntimeError(
                "That is a story record; stories are installed from the Story Creator."
            )
        if kind == "character":
            return filename, "character"
        if filename.startswith(own_prefix):
            return filename, install_as
        if filename.startswith(CHARACTER_TAG_PREFIX):
            return filename, "character"
        raise RuntimeError(f"{Path(filename).name} is not a {install_as} definition.")

    own_tag = _find_store_tag(files, own_prefix)
    if own_tag:
        return own_tag, install_as
    character_tag = _find_store_tag(files, CHARACTER_TAG_PREFIX)
    if character_tag:
        return character_tag, "character"
    if len(character_records) == 1:
        return character_records[0], "character"
    if len(character_records) > 1:
        raise RuntimeError(
            f"This gist is a creator pack holding {len(character_records)} "
            "characters; pick the record to install."
        )
    expected = (
        f"{ROLE_TAG_PREFIX}* role file"
        if install_as == "role"
        else f"{PERSONA_TAG_PREFIX}* persona file"
    )
    raise RuntimeError(
        f"This gist does not contain a {expected}, a "
        f"{CHARACTER_TAG_PREFIX}* character file or a "
        f"{get_creator_pack_config()['character_prefix']}* record."
    )


async def _install_from_store(
    gist_id: str, install_as: str, filename: str = ""
) -> dict:
    """Install a store item into chats/roles/ or chats/personas/.

    ``filename`` selects one creator-pack record (``Character_<Slug>.md``); it
    is empty for legacy tag gists. Definitions and thumb.md images are installed
    for both targets; opening scenes are installed only for roles.

    Creator-pack records are Markdown, so their ``## Character Profile`` section
    - the character itself - becomes the installed prompt (the frontmatter is
    index metadata), and the record's ``thumb`` / ``## Opening Scene`` replace
    the sidecar files. Roles and personas keep the legacy .txt description name
    while characters - published as Markdown - are saved as .md, because the
    very same gist can be installed by either path.
    """
    target_dir = CHAT_ROLES_DIR if install_as == "role" else CHAT_PERSONAS_DIR
    target_path = "chats/roles" if install_as == "role" else "chats/personas"
    async with aiohttp.ClientSession() as session:
        gist = await _fetch_gist(session, gist_id)
        files = gist.get("files") or {}

        tag_name, item_type = _store_definition(files, install_as, filename)
        item_text = await _read_gist_file(session, files[tag_name])
        if not item_text.strip():
            raise RuntimeError(f"The {item_type} file in this gist is empty.")

        pack_record = _creator_pack_record_kind(tag_name) == "character"
        opening_scene_text = ""
        thumb_url = ""
        if pack_record:
            settings = get_creator_pack_config()
            record = creator_pack_api.parse_character(item_text)
            item_name = _sanitize_role_name(
                Path(tag_name).stem[len(str(settings["character_prefix"])):]
            )
            item_text = record.get("profile") or item_text
            opening_scene_text = record.get("opening_scene") or ""
            thumb_url = record.get("thumb") or ""
        else:
            name_prefix = (
                CHARACTER_TAG_PREFIX if item_type == "character"
                else ROLE_TAG_PREFIX if item_type == "role"
                else PERSONA_TAG_PREFIX
            )
            item_name = _sanitize_role_name(
                Path(tag_name).stem.replace(name_prefix, "")
            )
        full_name = f"{item_name}!{gist_id}"

        target_dir.mkdir(parents=True, exist_ok=True)
        suffix = ".md" if item_type == "character" else ".txt"
        definition_path = target_dir / f"{full_name}{suffix}"
        definition_path.write_text(item_text, encoding="utf-8")
        saved = [f"{target_path}/{definition_path.name}"]

        if install_as == "role":
            if not opening_scene_text:
                # Prefer the Markdown sidecar, while still supporting legacy gists.
                opening_scene_name = next(
                    (name for name in files if Path(name).name == "opening_scene.md"), None
                ) or next(
                    (name for name in files if Path(name).name == "opening_scene.txt"), None
                )
                if opening_scene_name:
                    opening_scene_text = await _read_gist_file(
                        session, files[opening_scene_name]
                    )
            if opening_scene_text and opening_scene_text.strip():
                # Keep only the narrative scene, discard summary after ---.
                clean_scene = opening_scene_text.split('\n---\n')[0].strip()
                opening_scene_path = target_dir / f"{full_name}+opening_scene.md"
                opening_scene_path.write_text(clean_scene, encoding="utf-8")
                saved.append(f"{target_path}/{opening_scene_path.name}")
                print(f"✅ Saved opening scene: {opening_scene_path.name}")

        if thumb_url:
            try:
                ext = os.path.splitext(urlparse(thumb_url).path)[1] or ".jpg"
                image_name = f"{full_name}{ext}"
                (target_dir / image_name).write_bytes(
                    await _download_bytes(session, thumb_url)
                )
                saved.append(f"{target_path}/{image_name}")
            except Exception as exc:
                print(f"Failed to download {item_type} image {thumb_url}: {exc}")

        thumb_name = next(
            (name for name in files if Path(name).name == "thumb.md"), None
        )
        if thumb_name:
            thumb_text = await _read_gist_file(session, files[thumb_name]) or ""
            for index, image_url in enumerate(
                re.findall(r'src="([^"]+)"', thumb_text)
            ):
                if thumb_url and index == 0:
                    # The record's own thumb is already saved above.
                    continue
                try:
                    ext = os.path.splitext(urlparse(image_url).path)[1] or ".jpg"
                    image_name = (
                        f"{full_name}{ext}" if index == 0
                        else f"{full_name}_{index}{ext}"
                    )
                    (target_dir / image_name).write_bytes(
                        await _download_bytes(session, image_url)
                    )
                    saved.append(f"{target_path}/{image_name}")
                except Exception as exc:
                    print(f"Failed to download {item_type} image {image_url}: {exc}")

    return {
        "name": full_name,
        "kind": install_as,
        "item_type": item_type,
        install_as: item_name,
        "record": Path(tag_name).name,
        "files": saved,
    }


async def _install_role_from_store(gist_id: str, filename: str = "") -> dict:
    """Install a role gist - or one character record - into chats/roles/."""
    return await _install_from_store(gist_id, "role", filename)


async def _install_persona_from_store(gist_id: str, filename: str = "") -> dict:
    """Install a persona gist - or one character record - into chats/personas/."""
    return await _install_from_store(gist_id, "persona", filename)


async def api_store_install(request: Request) -> Response:
    """Install one store item into chats/roles/ or chats/personas/.

    ``kind`` is the install *target* ("role" or "persona") and ``filename`` is
    the creator-pack record picked in the store (``Character_<Slug>.md``), so a
    pack holding many characters installs exactly the card that was clicked.
    Characters are published once but installable either way, so a character
    record is accepted by both targets; role and persona gists install as
    themselves only.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    kind = str(payload.get("kind") or "role").strip().lower()
    gist_id = _parse_gist_id(payload.get("gist_id") or payload.get("id"))
    filename = str(payload.get("filename") or "").strip()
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
            result = await _install_role_from_store(gist_id, filename)
        else:
            result = await _install_persona_from_store(gist_id, filename)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({"ok": True, **result})


def _uninstall_items(folder: Path, gist_id: str, name: str = "") -> list[str]:
    """Delete installed items of one gist, their images, context and status.

    ``name`` narrows the cleanup to a single ``<name>!<gist_id>`` item, because
    a creator pack keeps many characters in one gist: uninstalling one card must
    not remove its siblings. With an empty ``name`` everything from that gist is
    removed (the legacy behaviour and what the bot's .uninstall uses).
    """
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

    wanted = _sanitize_role_name(name) if name else ""

    def _is_wanted(path: Path) -> bool:
        if _installed_gist_id(path.stem) != gist_id:
            return False
        if not wanted:
            return True
        return path.stem.rsplit("!", 1)[0] == wanted

    full_names = set()
    if folder.exists():
        # Both .md and .txt definitions count as installed names (roles are
        # legacy .txt, characters install as .md). Opening scene sidecars are
        # not names: turning them into prefixes would make the cleanup below
        # look for "<name>+opening_scene_*" files.
        for path in folder.iterdir():
            if (
                path.is_file()
                and path.suffix in (".txt", ".md")
                and not path.stem.endswith("+opening_scene")
                and _is_wanted(path)
            ):
                full_names.add(path.stem)

        for path in folder.iterdir():
            if not path.is_file():
                continue
            stem = path.stem
            # "<name>!<gist>" matches the definition and every plain image;
            # "<name>!<gist>+..." / "<name>!<gist>_..." match the opening scene
            # sidecar and any extra gallery image.
            if _is_wanted(path) or any(
                stem.startswith(f"{full}+") or stem.startswith(f"{full}_")
                for full in full_names
            ):
                _remove(path)

    for context_folder, suffix in (
        (CHAT_CONTEXT_DIR, ".txt"),
        (CHAT_CONFIG_DIR, ".status"),
    ):
        if not context_folder.exists():
            continue
        for path in context_folder.iterdir():
            if path.is_file() and path.suffix == suffix and _is_wanted(path):
                _remove(path)

    return removed


def _uninstall_role(gist_id: str, name: str = "") -> list[str]:
    """Delete an installed role (or one record of a pack) and its files."""
    return _uninstall_items(CHAT_ROLES_DIR, gist_id, name)


def _uninstall_persona(gist_id: str, name: str = "") -> list[str]:
    """Delete an installed persona (or one record of a pack) and its files."""
    return _uninstall_items(CHAT_PERSONAS_DIR, gist_id, name)


async def api_store_uninstall(request: Request) -> Response:
    """Uninstall a role or persona installed from the community store.

    ``name`` (optional) is the installed ``<name>`` part of
    ``<name>!<gist_id>``; the store passes it because one creator pack can hold
    several characters and only the clicked one may be removed.
    """
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    kind = str(payload.get("kind") or "role").strip().lower()
    gist_id = _parse_gist_id(payload.get("gist_id") or payload.get("id"))
    name = str(payload.get("name") or "").strip()
    if not gist_id:
        return web.json_response(
            {"error": "A valid gist_id is required."}, status=400
        )
    if kind not in ("role", "persona"):
        return web.json_response(
            {"error": f"Uninstalling '{kind}' items is not supported."}, status=400
        )

    if kind == "role":
        removed = _uninstall_role(gist_id, name)
        not_found_msg = "That role is not installed."
    else:
        removed = _uninstall_persona(gist_id, name)
        not_found_msg = "That persona is not installed."
    if not removed:
        return web.json_response(
            {"ok": False, "error": not_found_msg}, status=404
        )
    return web.json_response({"ok": True, "removed": removed})


# --- Creator packs (Character Generator + Story Creator publishing) ----------
# /character_gen and /story publish into ONE gist per creator instead of making
# a new gist per record (see system/creator_pack.py). A gist is a creator pack
# when it holds at least one record file (the stats manifest does not count).
#
#   ROLEPLAYCREATORPACKDATA.md   the pack's main stats record (rewritten each publish)
#   Character_<Slug>.md          one character record (re-edited in place)
#   Story_<Slug>.md              one story record (+ cast links)
#
# A new record with a taken name gets a _2, _3, ... suffix, and a byte-identical
# record is linked instead of duplicated. A character can be re-edited: the
# pack is patched with the same filename and the record carries updated_at.
# Images are uploaded to ImgBB (IMGBB_API_KEY) because gist files are text
# only; the records carry the public URLs in their frontmatter.
#
#   POST /api/creator_pack/character        publish one character record
#   GET  /api/creator_pack/source_url_check may this login save this Online URL?
#   POST /api/creator_pack/story            publish one story record (+ its cast)
#   GET  /api/creator_pack/story            load a story record into /story
#   POST /api/creator_pack/story/install    install a story record locally
#   GET  /api/character_gen/local           list local roles/personas/stories
#   GET  /api/character_gen/local/load      load one local character
#   GET  /api/character_gen/online          list the user's own pack records
#   GET  /api/character_gen/online/load     load one online character
#   POST /api/local_delete                  move a local character to backups
#
# pychat only writes: there is no scanner and no local catalog. Indexing the
# published packs is the job of the separate chatDB project.

def _story_file_slug(value: str) -> str:
    """Sanitize a story/character/element name into a gist-safe file stem."""
    return _sanitize_role_name(str(value or ""))


def _story_description_text(value) -> str:
    """Normalize a description (string or list of lines) to plain text."""
    if isinstance(value, (list, tuple)):
        value = "\n".join(str(part) for part in value)
    return str(value or "").strip()


SOURCE_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)


def _optional_source_url(value) -> str:
    """The optional link a character was copied from, or ``""`` when not given.

    The field is optional: most characters have no online source, so a blank
    value is normal and simply means the record carries no ``source_url``.
    Raises ``ValueError`` when something that is not an http(s) URL was pasted.
    """
    url = _story_description_text(value)
    if not url:
        return ""
    if not SOURCE_URL_RE.match(url):
        raise ValueError(
            "The online URL must be a full link starting with http:// or https://."
        )
    return url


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
    """Upload a base64 (or data-URL) image to ImgBB and return its public URL.

    The image is normalised to JPEG first: the Character Generator produces PNG
    portraits and the Story Creator expects JPG thumbnails, but ImgBB is the
    public host for both (and for role images). An animated WebP is the one
    exception: it is uploaded untouched so the public thumbnail keeps its
    animation.
    """
    api_key = get_imgbb_api_key().strip()
    if not api_key:
        raise RuntimeError(
            "ImgBB API key is not configured. Add IMGBB_API_KEY to config.yaml "
            "or on the Setup page."
        )

    payload = str(image_base64 or "").strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    payload = "".join(payload.split())
    if not payload:
        raise RuntimeError("No image data to upload.")

    try:
        image_data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise RuntimeError("The image data was not valid base64.") from exc
    try:
        if is_animated_webp(image_data):
            upload_data = image_data
        else:
            upload_data = image_bytes_to_jpeg(image_data)
    except CharacterImageError as exc:
        raise RuntimeError(str(exc)) from exc

    form = aiohttp.FormData()
    form.add_field("key", api_key)
    form.add_field("image", base64.b64encode(upload_data).decode("ascii"))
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


# First characters of a base64 image payload. The Character Generator strips the
# "data:image/...;base64," prefix before posting, so its portrait arrives as plain
# base64 and has to be recognised before it can be mistaken for a URL.
BASE64_IMAGE_MAGIC = (
    "iVBORw0KGgo",  # PNG
    "/9j/",  # JPEG
    "R0lGOD",  # GIF
    "UklGR",  # WEBP
)
BASE64_RE = re.compile(r"[A-Za-z0-9+/=\r\n]+")


def _is_base64_image(value: str) -> bool:
    """True when *value* is a bare base64 image blob instead of a URL."""
    text = str(value or "").strip()
    if not text or text.startswith("data:") or "://" in text:
        return False
    if text.startswith(BASE64_IMAGE_MAGIC):
        return True
    # Unknown format: a long, link-free base64 blob is still image data.
    return len(text) >= 256 and BASE64_RE.fullmatch(text) is not None


async def _story_public_image_url(
    session: aiohttp.ClientSession, image, label: str
) -> str:
    """Resolve an image entry to a public URL (image data goes up to ImgBB)."""
    if isinstance(image, str):
        image = {"url": image}
    if not isinstance(image, dict):
        return ""
    url = str(image.get("url") or image.get("data_url") or "").strip()
    if not url:
        return ""
    if url.startswith("data:") or _is_base64_image(url):
        # Gists are text only and a base64 portrait is hundreds of KB, so the
        # image is uploaded and the record keeps the small ImgBB link instead.
        return await _imgbb_upload_base64(session, url, label)
    return url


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


def _creator_pack_error(exc: Exception) -> Response:
    """JSON error for a failed creator-pack call (config errors are not 5xx)."""
    message = str(exc)
    status = 400 if "token" in message.lower() else 502
    return web.json_response({"ok": False, "error": message}, status=status)


def _pack_scene_entries(payload) -> list:
    """Story elements from the page payload (``scenes`` or ``story_elements``)."""
    raw = payload.get("scenes")
    if raw is None:
        raw = payload.get("story_elements")
    if raw is None:
        raw = payload.get("storyElements")
    scenes = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        title = _story_description_text(entry.get("name") or entry.get("title"))
        text = _story_description_text(entry.get("description") or entry.get("text"))
        if not title and not text:
            continue
        scenes.append({
            "name": title or f"Scene {len(scenes) + 1}",
            "description": text,
            "image": entry.get("image"),
        })
    return scenes


def _pack_cast_entries(payload) -> list:
    """Story characters from the page payload, in the order they were given."""
    return [entry for entry in payload.get("characters") or [] if isinstance(entry, dict)]


async def api_creator_pack_character(request: Request) -> Response:
    """Publish one character as a Character_<Slug>.md record.

    ``replace: true`` plus ``filename`` re-edits that record in place (same
    filename, bumped ``updated_at``); without them a new record is added
    (byte-identical ones are reused, a taken name gets ``_2``...).
    """
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    name = _story_description_text(payload.get("name"))
    if not name:
        return web.json_response({"error": "A character name is required."}, status=400)

    profile = _story_description_text(
        payload.get("description") or payload.get("profile")
    )
    if not profile:
        return web.json_response(
            {"error": "A character description is required."}, status=400
        )

    try:
        source_url = _optional_source_url(payload.get("source_url"))
    except ValueError as exc:
        return web.json_response({"error": str(exc)}, status=400)

    replace_filename = ""
    if bool(payload.get("replace")):
        replace_filename = str(payload.get("filename") or "").strip()
        if not replace_filename:
            return web.json_response(
                {"error": "replace needs the filename of the record to replace."},
                status=400,
            )

    image = {
        "url": payload.get("thumb")
        or payload.get("image")
        or payload.get("image_base64")
        or ""
    }
    async with aiohttp.ClientSession() as session:
        try:
            thumb = await _story_public_image_url(
                session, image, f"character_{_story_file_slug(name)}"
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "error": f"Image upload failed: {exc}"}, status=502
            )

    try:
        result = await creator_pack_api.publish_character(
            name=name,
            summary=payload.get("summary"),
            tags=payload.get("tags"),
            thumb=thumb,
            source_url=source_url,
            profile=profile,
            image_prompt=payload.get("image_prompt") or "",
            opening_scene=payload.get("opening_scene") or "",
            snapshot=payload.get("snapshot") or "",
            replace_filename=replace_filename,
        )
    except creator_pack_api.CreatorPackError as exc:
        message = str(exc)
        if ("no longer in your creator pack" in message
                or "nothing to replace" in message
                or "*.md record" in message
                or "users registry" in message
                or "already saved in" in message
                or "master source-URL registry" in message):
            return web.json_response({"ok": False, "error": message}, status=400)
        return _creator_pack_error(exc)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({
        "ok": True,
        "gist_id": result["gist_id"],
        "html_url": result["html_url"],
        "filename": result["filename"],
        "raw_url": result.get("raw_url", ""),
        "reused": bool(result.get("reused")),
        "replaced": bool(result.get("replaced")),
        "files": [result["filename"]],
        "thumb_warning": "" if thumb else "No portrait was uploaded for this record.",
        "record": result.get("record") or {},
        "source_urls": result.get("source_urls") or {},
    })


async def api_creator_pack_source_url_check(request: Request) -> Response:
    """GET - may this login save this Online URL, and does it already exist?

    The Character Generator asks this when the Online URL field is filled (the
    Chrome plugin pastes it) and when Generate Character Details is pressed. It
    writes nothing: the same users-registry gate, own-records and master
    source-URL index checks the publish makes, answered up front so the refusal
    is shown before the creator starts generating.

    ``already_in`` names the creator's own records that carry the URL;
    ``edit_filename`` is the one to edit instead (the page offers it).
    """
    raw = str(request.query.get("url") or "").strip()
    replace = str(request.query.get("replace") or "").strip()
    if not raw:
        return web.json_response({
            "ok": True, "allowed": True, "message": "", "already_in": [],
        })
    try:
        url = _optional_source_url(raw)
    except ValueError as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)
    try:
        result = await creator_pack_api.source_url_check(url, replace_filename=replace)
    except creator_pack_api.CreatorPackError as exc:
        return _creator_pack_error(exc)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({
        "ok": True,
        "allowed": bool(result.get("allowed")),
        "message": result.get("message") or "",
        "reason": result.get("reason") or "",
        "login": result.get("login") or "",
        "url": result.get("url") or url,
        "already_in": result.get("already_in") or [],
        "edit_filename": result.get("edit_filename") or "",
        "in_pack": bool(result.get("in_pack")),
        "in_master": bool(result.get("in_master")),
    })


async def api_creator_pack_story(request: Request) -> Response:
    """Publish the Story Creator's story as a Story_<Slug>.md record + cast."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    name = _story_description_text(payload.get("name"))
    if not name:
        return web.json_response({"error": "A story name is required."}, status=400)

    premise = _story_description_text(
        payload.get("description") or payload.get("premise")
    )
    scenes = _pack_scene_entries(payload)
    cast = _pack_cast_entries(payload)
    story_slug = _story_file_slug(name)

    # Upload the new (data URL) images first: a failed upload must not leave a
    # half-published record behind.
    async with aiohttp.ClientSession() as session:
        try:
            thumb = await _story_public_image_url(
                session,
                payload.get("image") or payload.get("thumb"),
                f"{story_slug}_thumb",
            )
            for entry in cast:
                entry["thumb"] = await _story_public_image_url(
                    session,
                    entry.get("image"),
                    f"character_{_story_file_slug(entry.get('name'))}",
                )
            for scene in scenes:
                scene["image"] = await _story_public_image_url(
                    session,
                    scene.get("image"),
                    f"scene_{_story_file_slug(scene.get('name'))}",
                )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "error": f"Image upload failed: {exc}"}, status=502
            )

    try:
        result = await creator_pack_api.publish_story(
            name=name,
            summary=payload.get("summary"),
            tags=payload.get("tags"),
            thumb=thumb,
            premise=premise,
            scenes=scenes,
            characters=cast,
        )
    except creator_pack_api.CreatorPackError as exc:
        return _creator_pack_error(exc)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    cast_files = [entry["filename"] for entry in result.get("characters") or []]
    return web.json_response({
        "ok": True,
        "gist_id": result["gist_id"],
        "html_url": result["html_url"],
        "filename": result["filename"],
        "story_filename": result["filename"],
        "raw_url": result.get("raw_url", ""),
        "reused": bool(result.get("reused")),
        "files": [result["filename"]] + cast_files,
        "characters": result.get("characters") or [],
        "record": result.get("record") or {},
    })



async def _read_story_pack(gist_id: str, filename: str = "") -> dict:
    """Load one Story_*.md record plus its cast into the Story Creator's shape."""
    settings = get_creator_pack_config()
    story_prefix = settings["story_prefix"]
    response = await creator_pack_api.fetch_gist(gist_id)
    if int(response.get("status") or 0) != 200:
        raise creator_pack_api.describe_error(response)

    data = response.get("data") or {}
    data = data if isinstance(data, dict) else {}
    files = data.get("files") or {}
    html_url = str(data.get("html_url") or f"https://gist.github.com/{gist_id}")

    records = [
        str(name) for name in files
        if str(name).startswith(story_prefix) and str(name).lower().endswith(".md")
    ]
    if filename and filename in files:
        story_file = filename
    elif records:
        # No filename given: the most recently published story wins.
        story_file = max(
            records,
            key=lambda name: str((files.get(name) or {}).get("updated_at") or ""),
        )
    else:
        raise creator_pack_api.CreatorPackError(
            f"That gist holds no {story_prefix}*.md story record."
        )

    record = creator_pack_api.parse_story(
        await creator_pack_api.fetch_gist_file_text(files[story_file] or {})
    )

    characters = []
    for cast_name in record["characters"]:
        info = files.get(cast_name)
        if not info:
            continue
        cast = creator_pack_api.parse_character(
            await creator_pack_api.fetch_gist_file_text(info)
        )
        characters.append({
            "name": cast["name"] or str(cast_name),
            "description": cast["profile"],
            "image": {"url": cast["thumb"], "meta": ""},
        })

    scene_images = record.get("scene_images") or {}
    story_elements = [
        {
            "name": scene["name"],
            "description": scene["description"],
            "image": {"url": scene_images.get(scene["name"], ""), "meta": ""},
        }
        for scene in record["scenes"]
    ]

    return {
        "gist_id": gist_id,
        "filename": story_file,
        "html_url": html_url,
        "story": {
            "name": record["name"] or story_file.rsplit(".", 1)[0],
            "description": record["premise"],
            "summary": record["summary"],
            "tags": record["tags"],
            "image": {"url": record["thumb"], "meta": ""},
            "characters": characters,
            "story_elements": story_elements,
        },
    }


async def api_creator_pack_story_get(request: Request) -> Response:
    """Read a Story_*.md record back into the Story Creator."""
    gist_id = _parse_gist_id(request.query.get("gist_id") or request.query.get("id"))
    if not gist_id:
        gist_id = get_creator_pack_config()["creator_gist_id"]
    if not gist_id:
        return web.json_response(
            {"error": "A gist_id is required (publish a story first)."}, status=400
        )

    try:
        result = await _read_story_pack(
            gist_id, str(request.query.get("filename") or "").strip()
        )
    except creator_pack_api.CreatorPackError as exc:
        message = str(exc)
        status = 400 if (".md" in message and "holds no" in message) else 502
        return web.json_response({"ok": False, "error": message}, status=status)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({
        "ok": True,
        "gist_id": result["gist_id"],
        "filename": result["filename"],
        "html_url": result["html_url"],
        "story": result["story"],
    })


async def _install_story_pack(gist_id: str, filename: str = "") -> dict:
    """Install one story record into chats_stories/stories/<name>!<gist_id>/."""
    loaded = await _read_story_pack(gist_id, filename)
    story = loaded["story"]
    premise = _story_description_text(story.get("description"))
    story_name = _sanitize_role_name(story.get("name") or "story")
    full_name = f"{story_name}!{gist_id}"
    story_dir = STORIES_DIR / full_name

    for folder in ("characters", "storyelements", "story_context", "backups"):
        (story_dir / folder).mkdir(parents=True, exist_ok=True)

    context_text = f"# {story['name']}\n\n{premise}".strip() + "\n"
    (story_dir / "story_context" / "context.txt").write_text(
        context_text, encoding="utf-8"
    )
    saved = [f"stories/{full_name}/story_context/context.txt"]

    async with aiohttp.ClientSession() as session:

        async def _save_image(url: str, dest: Path) -> None:
            if not url:
                return
            try:
                dest.write_bytes(await _download_bytes(session, url))
            except Exception as exc:
                print(f"Failed to download story image {url}: {exc}")
                return
            saved.append(f"stories/{full_name}/{dest.relative_to(story_dir).as_posix()}")

        used: set[str] = set()
        for element in story.get("story_elements") or []:
            slug = _story_unique_stem(_story_file_slug(element.get("name")), used)
            dest = story_dir / "storyelements" / f"{slug}.txt"
            dest.write_text(str(element.get("description") or "") + "\n", encoding="utf-8")
            saved.append(f"stories/{full_name}/storyelements/{dest.name}")
            await _save_image(
                (element.get("image") or {}).get("url") or "",
                story_dir / "storyelements" / f"{slug}.jpg",
            )

        for character in story.get("characters") or []:
            slug = _story_unique_stem(_story_file_slug(character.get("name")), used)
            dest = story_dir / "characters" / f"{slug}.txt"
            dest.write_text(str(character.get("description") or "") + "\n", encoding="utf-8")
            saved.append(f"stories/{full_name}/characters/{dest.name}")
            await _save_image(
                (character.get("image") or {}).get("url") or "",
                story_dir / "characters" / f"{slug}.jpg",
            )

        await _save_image(
            (story.get("image") or {}).get("url") or "", story_dir / "thumb.jpg"
        )

    return {"name": full_name, "story": story_name, "files": saved}


async def api_creator_pack_story_install(request: Request) -> Response:
    """Install one published story record into chats_stories/stories/."""
    try:
        payload = await request.json()
    except Exception as exc:
        return web.json_response({"error": f"Invalid JSON: {exc}"}, status=400)

    gist_id = _parse_gist_id(payload.get("gist_id") or payload.get("id"))
    if not gist_id:
        gist_id = get_creator_pack_config()["creator_gist_id"]
    if not gist_id:
        return web.json_response(
            {"error": "A valid gist_id is required."}, status=400
        )

    filename = str(payload.get("filename") or payload.get("story_file") or "").strip()
    try:
        result = await _install_story_pack(gist_id, filename)
    except creator_pack_api.CreatorPackError as exc:
        message = str(exc)
        status = 400 if (".md" in message and "holds no" in message) else 502
        return web.json_response({"ok": False, "error": message}, status=status)
    except Exception as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=502)

    return web.json_response({"ok": True, **result})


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
    """Return LLM prompts used by the Story Creator."""
    from .prompt_loader import (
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


async def story_creator_page(request: Request) -> Response:
    """Serve the Story Creator page (builds and publishes story gists)."""
    return await _serve_page("story_creator.html")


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
    """Serve the Browser page: the community store of characters and stories."""
    return await _serve_page("browser.html")


async def browse_redirect(request: Request) -> Response:
    """Send old /browse bookmarks to the Browser page.

    The page is called "Browser" everywhere (web/browser.html, /browser), so
    /browse exists only as a redirect: one page, one name.
    """
    query = request.query_string
    raise web.HTTPFound(f"/browser?{query}" if query else "/browser")


async def browser_static_page(request: Request) -> Response:
    return await _serve_page("browser_static.html")


def create_web_app() -> web.Application:
    """Create and configure the aiohttp web application."""
    app = web.Application(client_max_size=MAX_IMAGE_UPLOAD_BYTES * 2)

    if WEB_DIR.exists():
        app.router.add_static("/static/", path=WEB_DIR, name="static")

    app.router.add_get("/", index, name="index")
    # Pages that link to "index.html" can return to the dashboard.
    app.router.add_get("/index.html", index, name="index_html")
    app.router.add_get("/chat", chat_page, name="chat")
    app.router.add_get("/setup", setup_page, name="setup")
    app.router.add_get("/browser", browser_page, name="browser")
    # The HTML file name works as a direct link too, so browser_static.html can
    # frame /browser.html both locally and on a static host.
    app.router.add_get("/browser.html", browser_page, name="browser_html")
    # One page, one name: /browse only redirects old bookmarks to /browser.
    app.router.add_get("/browse", browse_redirect, name="browse_redirect")
    app.router.add_get("/browser_static", browser_static_page, name="browser_static")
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

    # Shared provider APIs and Character Generator.
    app.router.add_get("/api/servers", api_servers)
    app.router.add_get("/api/server_models", api_server_models)
    app.router.add_post("/api/character_gen_details", api_character_gen_details)
    app.router.add_get("/api/character_gen_tags", api_character_gen_tags)
    app.router.add_post("/api/character_gen_image", api_character_gen_image)
    app.router.add_post("/api/character_gen_image/frame", api_character_gen_image_frame)
    app.router.add_post("/api/imgbb/upload", api_imgbb_upload)
    app.router.add_post("/api/roles/image_upload", api_role_image_upload)
    app.router.add_post("/api/roles/save", api_roles_save)
    app.router.add_post("/api/character_gen/save_local", api_character_gen_save_local)
    # Three-state character storage: local / curated / community pickers.
    app.router.add_get("/api/character_gen/local", api_character_gen_local)
    app.router.add_get("/api/character_gen/local/load", api_character_gen_local_load)
    app.router.add_get("/api/character_gen/online", api_character_gen_online)
    app.router.add_get("/api/character_gen/online/load", api_character_gen_online_load)
    app.router.add_post("/api/local_delete", api_local_delete)

    # Community store API (backs /browser)
    app.router.add_get("/api/store", api_store)
    app.router.add_get("/api/installed", api_installed)
    app.router.add_post("/api/store/install", api_store_install)
    app.router.add_post("/api/store/uninstall", api_store_uninstall)

    # Creator pack API (backs /character_gen publish and /story)
    app.router.add_post("/api/creator_pack/character", api_creator_pack_character)
    app.router.add_get(
        "/api/creator_pack/source_url_check", api_creator_pack_source_url_check
    )
    app.router.add_post("/api/creator_pack/story", api_creator_pack_story)
    app.router.add_get("/api/creator_pack/story", api_creator_pack_story_get)
    app.router.add_post(
        "/api/creator_pack/story/install", api_creator_pack_story_install
    )
    app.router.add_post("/api/ai/enhance", api_ai_enhance)

    # LLM Prompts API (for frontend tools)
    app.router.add_get("/api/llm_prompts", api_llm_prompts)

    app.router.add_get("/api/config", api_config_get)
    app.router.add_post("/api/config", api_config_post)
    app.router.add_post("/api/config/reload", api_config_reload)
    app.router.add_post("/api/test/telegram", api_test_telegram)
    app.router.add_post("/api/test/provider", api_test_provider)

    return app
"""
Configuration loading, paths, and global constants.
Extracted from vivid.py top-level initialization.
"""

import os
import yaml
from pathlib import Path
from typing import Any, Dict, List

# ============================================================================
# BASE DIRECTORY & CONFIG LOADING
# =============================================================================

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config.yaml"


def get_imgbb_api_key() -> str:
    """Current ImgBB API key, read live from ``CONFIG``.

    Handlers call this per request so a key entered on the /setup page takes effect
    without restarting the process.
    """
    try:
        return CONFIG.get("IMGBB_API_KEY", "") or ""
    except (TypeError, ValueError):
        return ""


# ============================================================================
# BASE DIRECTORY & CONFIG LOADING
# =============================================================================

BASE_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE_DIR / "config.yaml"

if not CONFIG_PATH.exists():
    print(f"❌ Error: {CONFIG_PATH} not found.")
    exit(1)

with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
    CONFIG = yaml.safe_load(f)

# Optional paths override
PATHS_CONFIG_PATH = BASE_DIR / "config.paths.yaml"
if PATHS_CONFIG_PATH.exists():
    try:
        with open(PATHS_CONFIG_PATH, 'r', encoding='utf-8') as f:
            CONFIG.update(yaml.safe_load(f))
    except Exception as e:
        print(f"⚠️ Warning: Failed to load {PATHS_CONFIG_PATH}: {e}")

# =============================================================================
# GLOBAL CONSTANTS
# =============================================================================

LAST_LATENCY = 0
TOTAL_MESSAGES_SENT = 0
TELEGRAM_USER_ID = int(CONFIG.get("TELEGRAM_USER_ID", 0))


def get_telegram_user_id() -> int:
    """Current owner Telegram user id, read live from ``CONFIG``.

    Handlers call this per update instead of importing the value once, so a user
    id entered on the /setup page takes effect without restarting the process.
    """
    try:
        return int(CONFIG.get("TELEGRAM_USER_ID", 0) or 0)
    except (TypeError, ValueError):
        return 0


# The rolling-conversation budget is *derived* from the model context window
# (``num_ctx``); it is never stored as a second, independent value. Keeping a
# persisted ``context_limit`` next to ``num_ctx`` is what used to leave the
# budget at 4096 tokens while the model actually ran with 32768, which silently
# dropped the opening scene and any earlier role/persona context from the
# payload. MIN_CONTEXT_TOKENS is the smallest window we accept, so a stale or
# legacy value can never shrink the prompt back to that size.
MIN_CONTEXT_TOKENS = 8192
DEFAULT_CONTEXT_TOKENS = max(
    MIN_CONTEXT_TOKENS,
    int(CONFIG.get("OLLAMA_NUM_CTX", 32768) or 32768),
)

# Backwards-compatible alias: older modules and tests import CONTEXT_LIMIT.
CONTEXT_LIMIT = DEFAULT_CONTEXT_TOKENS


def clamp_context_tokens(value, default: int = DEFAULT_CONTEXT_TOKENS) -> int:
    """Normalizes a context-window value and enforces the minimum window size."""
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        return default
    if tokens <= 0:
        return default
    return max(MIN_CONTEXT_TOKENS, tokens)

# Telegram's Bot API rejects a single message longer than 4096 characters with
# "BadRequest: Message is too long". The limit is counted in UTF-16 units, so
# emoji count as two. Use a conservative 4000-char chunk size (matching the
# manual chunking already used in handlers.py) so long replies such as `.last`
# history dumps are split safely into multiple messages.
TELEGRAM_MESSAGE_LIMIT = 4000

# Suggested default params for the bot
GENERATION_OPTIONS = {
    "repeat_penalty": 1.2,
    "top_p": 0.9,
    "temperature": 0.8,
    "repeat_last_n": 64,
    "num_ctx": DEFAULT_CONTEXT_TOKENS,
}

TELEGRAM_TOKENS = CONFIG.get("TELEGRAM_TOKENS", {})
VIVID_PREFIX = "bot"

suffix = "_WINDOWS" if os.name == 'nt' else "_LINUX"

# =============================================================================
# DIRECTORY STRUCTURE (chats_stories layout)
# =============================================================================

# Base directory for all chats and stories
CHATS_STORIES_DIR = BASE_DIR / "chats_stories"

# Chats section (one-on-one roles, chat histories, backups)
CHATS_DIR = CHATS_STORIES_DIR / "chats"
CHAT_PERSONAS_DIR = CHATS_DIR / "personas"
CHAT_ROLES_DIR = CHATS_DIR / "roles"  # Definition files and their image files go here
CHAT_CONTEXT_DIR = CHATS_DIR / "chat_context"
CHAT_CONFIG_DIR = CHATS_DIR / "config"
CHAT_BACKUPS_DIR = CHATS_DIR / "backups"
CHAT_SESSIONS_DIR = CHATS_DIR / "session"

# Stories section (multi-character narrative containers)
STORIES_DIR = CHATS_STORIES_DIR / "stories"

# Legacy directory aliases (pointing to new structure for backward compatibility)
ROLES_DIR = CHAT_ROLES_DIR
ROLE_IMAGES_DIR = CHAT_ROLES_DIR  # Images stored alongside .txt and .md files
CONTEXT_DIR = CHAT_CONTEXT_DIR
SETTINGS_DIR = BASE_DIR / "settings"

# Ensure directories exist
for d in [
    CHATS_DIR, CHAT_PERSONAS_DIR, CHAT_ROLES_DIR, CHAT_CONTEXT_DIR,
    CHAT_CONFIG_DIR, CHAT_BACKUPS_DIR, CHAT_SESSIONS_DIR, STORIES_DIR, SETTINGS_DIR
]:
    d.mkdir(parents=True, exist_ok=True)

# =============================================================================
# CREATOR PACK (one Gist per creator)
# =============================================================================
# A creator pack is a single public Gist holding every record a creator
# publishes. The settings live under ``github:`` in config.yaml so they can be
# changed in one place; the defaults below keep a config without that block
# working, and ``creator_gist_id`` is filled in automatically on first publish.
# ``manifest_filename`` is the pack's main stats record (rewritten on every
# publish with the record counts). It is not what makes a gist a creator pack:
# a gist is a pack when it holds at least one ``Character_*.md`` / ``Story_*.md``
# record.

CREATOR_PACK_DEFAULTS: Dict[str, Any] = {
    "token": "",
    "creator_gist_id": "",
    "manifest_filename": "ROLEPLAYCREATORPACKDATA.md",
    "character_prefix": "Character_",
    "story_prefix": "Story_",
    # The per-user source_url record written next to the records. It is the
    # source_urls.json registry format for one user (see
    # ``creator_pack.source_url_markdown()``) and is only written while the
    # creator is listed in the users registry gist below.
    "source_url_filename": "ROLEPLAYCREATORSOURCEURL.md",
    # Gist that holds the users roster (``users.json``, format user_registry),
    # owned by the registry account: chatDB -> github.users_gist_id. A source_url
    # record is never written for a login that is not listed there, so an empty
    # id (or a gist this token cannot read) disables the record instead of
    # writing one for an unknown user.
    "users_gist_id": "",
    # Gist that holds the master source-URL index (``source_urls.json``, format
    # source_url_registry), owned by the registry account: chatDB ->
    # source_urls_gist_id. Checked after the pack's own source_url list, so an
    # Online URL another creator already published is refused. Read-only here.
    "source_urls_gist_id": "",
}


def _clean_text(value: Any, fallback: str) -> str:
    """Return a stripped string, or *fallback* when the value is empty."""
    text = str(value or "").strip()
    return text or fallback


def get_creator_pack_config() -> Dict[str, Any]:
    """Creator-pack settings from the live ``CONFIG``, merged over the defaults.

    Read per call (never cached) so edits made on the /setup page take effect
    without restarting the process.
    """
    block = CONFIG.get("github")
    settings: Dict[str, Any] = dict(CREATOR_PACK_DEFAULTS)
    if isinstance(block, dict):
        for key in CREATOR_PACK_DEFAULTS:
            value = block.get(key)
            if value not in (None, ""):
                settings[key] = value

    settings["manifest_filename"] = _clean_text(
        settings.get("manifest_filename"), CREATOR_PACK_DEFAULTS["manifest_filename"]
    )
    settings["character_prefix"] = _clean_text(
        settings.get("character_prefix"), CREATOR_PACK_DEFAULTS["character_prefix"]
    )
    settings["story_prefix"] = _clean_text(
        settings.get("story_prefix"), CREATOR_PACK_DEFAULTS["story_prefix"]
    )
    settings["source_url_filename"] = _clean_text(
        settings.get("source_url_filename"),
        CREATOR_PACK_DEFAULTS["source_url_filename"],
    )
    settings["creator_gist_id"] = _clean_text(settings.get("creator_gist_id"), "")
    settings["users_gist_id"] = _clean_text(settings.get("users_gist_id"), "")
    settings["source_urls_gist_id"] = _clean_text(
        settings.get("source_urls_gist_id"), ""
    )

    # ``github.token`` wins; otherwise fall back to the token saved on /setup.
    token = _clean_text(settings.get("token"), "")
    if not token:
        token = _clean_text(CONFIG.get("GITHUB_TOKEN"), "")
    if token == "your-github-token":
        token = ""
    settings["token"] = token
    return settings


def save_creator_gist_id(gist_id: str) -> None:
    """Persist the creator's pack gist id under ``github.creator_gist_id``."""
    value = str(gist_id or "").strip()
    if not value:
        return
    block = CONFIG.get("github")
    if isinstance(block, dict) and str(block.get("creator_gist_id") or "").strip() == value:
        return

    new_config = dict(CONFIG)
    github_block = dict(new_config.get("github") or {})
    github_block["creator_gist_id"] = value
    new_config["github"] = github_block
    write_config(new_config)


# =============================================================================
# PROVIDER INITIALIZATION
# =============================================================================

def build_providers_config(conf: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build the provider config list from a config dict.

    Supports the new ``PROVIDERS`` list and the legacy ``OLLAMA_LOCAL`` /
    ``OLLAMA_ONLINE`` entries (converted on the fly).
    """
    result: List[Dict[str, Any]] = [dict(p) for p in (conf.get("PROVIDERS") or [])]
    if result:
        return result

    for i, cfg in enumerate(conf.get("OLLAMA_LOCAL", []) or []):
        is_dict = isinstance(cfg, dict)
        url = cfg.get("url") if is_dict else cfg
        display = cfg.get("description", url) if is_dict else url
        show = cfg.get("show_on_provider_list", True) if is_dict else True
        result.append({
            "name": f"local-{i}",
            "type": "ollama",
            "url": url,
            "description": display,
            "show_on_provider_list": show,
        })

    for i, cfg in enumerate(conf.get("OLLAMA_ONLINE", []) or []):
        is_dict = isinstance(cfg, dict)
        url = cfg.get("url", "https://ollama.com") if is_dict else cfg
        display = cfg.get("description", url) if is_dict else url
        api_key = cfg.get("api_key") if is_dict else None
        show = cfg.get("show_on_provider_list", True) if is_dict else True
        provider_cfg = {
            "name": f"online-{i}",
            "type": "ollama",
            "url": url,
            "description": display,
            "show_on_provider_list": show,
        }
        if api_key:
            provider_cfg["api_key"] = api_key
        result.append(provider_cfg)

    return result


# Load providers from new PROVIDERS config, with backward compatibility
providers_config = build_providers_config(CONFIG)

# Create provider instances (will be populated after providers module is loaded)
providers: Dict[str, Any] = {}
provider_display_info: Dict[str, str] = {}
AI_PROVIDERS: List[str] = []

# Backward compatibility: ollama_clients dict for old code
ollama_clients: Dict[str, Any] = {}

# These will be initialized in providers.py after classes are defined
def initialize_providers():
    """Initialize provider instances from config. Called after provider classes are defined.

    The provider containers are mutated in place (never rebound) so that modules
    which imported them by reference keep seeing the live objects after a reload.
    """
    from .providers import create_provider, OllamaProvider

    providers.clear()
    provider_display_info.clear()
    AI_PROVIDERS.clear()

    for cfg in providers_config:
        name = cfg.get("name")
        if not name:
            continue
        try:
            provider = create_provider(name, cfg)
            providers[name] = provider
            if provider.show_on_provider_list:
                AI_PROVIDERS.append(name)
                provider_display_info[name] = provider.get_display_name()
        except Exception as e:
            print(f"⚠️ Failed to initialize provider '{name}': {e}")

    # Backward compatibility
    ollama_clients.clear()
    for name, provider in providers.items():
        if isinstance(provider, OllamaProvider):
            ollama_clients[name] = provider.client


# =============================================================================
# RUNTIME RELOAD / SAVE (used by the web setup editor)
# =============================================================================

def _read_yaml(path: Path) -> Dict[str, Any]:
    """Read a YAML file, returning an empty dict when it is empty."""
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def reload_config() -> Dict[str, Any]:
    """Re-read config.yaml (plus optional paths override) and rebuild providers.

    Mutates the existing ``CONFIG`` dict and provider containers in place so that
    live references held by handlers / bot instances pick up the new values.
    """
    global TELEGRAM_USER_ID, TELEGRAM_TOKENS

    fresh = _read_yaml(CONFIG_PATH)
    if PATHS_CONFIG_PATH.exists():
        try:
            fresh.update(_read_yaml(PATHS_CONFIG_PATH))
        except Exception as e:
            print(f"⚠️ Warning: Failed to load {PATHS_CONFIG_PATH}: {e}")

    CONFIG.clear()
    CONFIG.update(fresh)

    TELEGRAM_USER_ID = int(CONFIG.get("TELEGRAM_USER_ID", TELEGRAM_USER_ID) or 0)
    TELEGRAM_TOKENS = CONFIG.get("TELEGRAM_TOKENS", {}) or {}
    GENERATION_OPTIONS["num_ctx"] = clamp_context_tokens(
        CONFIG.get("OLLAMA_NUM_CTX", GENERATION_OPTIONS.get("num_ctx", DEFAULT_CONTEXT_TOKENS))
    )

    new_providers = build_providers_config(CONFIG)
    providers_config.clear()
    providers_config.extend(new_providers)

    initialize_providers()

    # Keep already-running bots pointing at a provider that still exists, so a
    # config save that removes the active provider doesn't break live chats.
    if BOT_INSTANCES and providers:
        fallback = next(iter(providers))
        for bot in BOT_INSTANCES.values():
            if getattr(bot, "current_provider", None) not in providers:
                bot.current_provider = fallback

    return CONFIG


def write_config(new_config: Dict[str, Any]) -> Dict[str, Any]:
    """Persist ``new_config`` to config.yaml (atomically) and reload it into memory."""
    tmp_path = CONFIG_PATH.with_name(CONFIG_PATH.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        yaml.safe_dump(
            new_config, f, allow_unicode=True, sort_keys=False, default_flow_style=False
        )
    os.replace(tmp_path, CONFIG_PATH)
    return reload_config()


# =============================================================================
# GLOBAL BOT INSTANCES (shared state across modules)
# =============================================================================

from typing import Dict, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from .bot_instance import BotInstance
    from telegram.ext import ContextTypes
    from telegram import Update

# Global bot instances dictionaries (used by other modules)
BOT_INSTANCES: Dict[str, "BotInstance"] = {}
BOT_INSTANCES_BY_ID: Dict[int, "BotInstance"] = {}
BOT_INSTANCES_BY_TOKEN: Dict[str, "BotInstance"] = {}


def get_current_default_bot() -> "BotInstance":
    """Returns the primary active bot instance or a fallback."""
    if BOT_INSTANCES:
        return next(iter(BOT_INSTANCES.values()))
    # Import here to avoid circular import
    from .bot_instance import BotInstance
    dummy = BotInstance("bot", "")
    return dummy


def get_bot(context: Optional["ContextTypes.DEFAULT_TYPE"] = None, update: Optional["Update"] = None) -> "BotInstance":
    """Resolves the BotInstance corresponding to the current request."""
    if context and hasattr(context, 'bot_data') and context.bot_data and "bot_instance" in context.bot_data:
        return context.bot_data["bot_instance"]
    if update:
        bot_obj = update.get_bot()
        if bot_obj:
            if bot_obj.id in BOT_INSTANCES_BY_ID:
                return BOT_INSTANCES_BY_ID[bot_obj.id]
            if bot_obj.token in BOT_INSTANCES_BY_TOKEN:
                return BOT_INSTANCES_BY_TOKEN[bot_obj.token]
    return get_current_default_bot()
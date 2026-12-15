"""
Vivid Chat - System Modules
"""

import sys as _sys

# Windows consoles (and redirected output) often use a legacy code page that
# cannot encode the emoji used in status messages. Degrade unencodable
# characters instead of crashing the process on startup.
for _stream in (_sys.stdout, _sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass

from .config import (
    BASE_DIR,
    CONFIG,
    CONFIG_PATH,
    PATHS_CONFIG_PATH,
    CHATS_STORIES_DIR,
    CHATS_DIR,
    CHAT_PERSONAS_DIR,
    CHAT_ROLES_DIR,
    CHAT_CONTEXT_DIR,
    CHAT_CONFIG_DIR,
    CHAT_BACKUPS_DIR,
    CHAT_SESSIONS_DIR,
    STORIES_DIR,
    ROLES_DIR,
    ROLE_IMAGES_DIR,
    CONTEXT_DIR,
    SETTINGS_DIR,
    TELEGRAM_USER_ID,
    TELEGRAM_TOKENS,
    VIVID_PREFIX,
    GENERATION_OPTIONS,
    CONTEXT_LIMIT,
    MIN_CONTEXT_TOKENS,
    DEFAULT_CONTEXT_TOKENS,
    clamp_context_tokens,
    AI_PROVIDERS,
    providers,
    provider_display_info,
    ollama_clients,
    LAST_LATENCY,
    TOTAL_MESSAGES_SENT,
)
from .providers import (
    LLMProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    GeminiProvider,
    create_provider,
)
from .tracker import BotUsageTracker, tracker
from .bot_instance import (
    BotInstance,
    format_context_text,
    parse_context_text,
    get_bot_status_dict,
    apply_status_dict,
)
from .content import (
    get_role_content,
    get_persona_content,
    get_story_characters_dir,
    get_story_elements_dir,
    get_character_content,
    get_element_content,
    get_scene_content,
    get_opening_scene,
)
from .system_prompt import build_system_prompt, build_system_prompt_for_bot
from .handlers import (
    setup_handlers,
    LAZY_COMMAND_MAP,
    _install_role_from_gist,
    _install_story_from_gist,
    _install_persona_from_gist,
)
from .web_server import create_web_app
from .runner import main

__all__ = [
    # config
    "BASE_DIR",
    "CONFIG",
    "CONFIG_PATH",
    "PATHS_CONFIG_PATH",
    "CHATS_STORIES_DIR",
    "CHATS_DIR",
    "CHAT_PERSONAS_DIR",
    "CHAT_ROLES_DIR",
    "CHAT_CONTEXT_DIR",
    "CHAT_CONFIG_DIR",
    "CHAT_BACKUPS_DIR",
    "CHAT_SESSIONS_DIR",
    "STORIES_DIR",
    "ROLES_DIR",
    "ROLE_IMAGES_DIR",
    "CONTEXT_DIR",
    "SETTINGS_DIR",
    "TELEGRAM_USER_ID",
    "TELEGRAM_TOKENS",
    "VIVID_PREFIX",
    "GENERATION_OPTIONS",
    "CONTEXT_LIMIT",
    "MIN_CONTEXT_TOKENS",
    "DEFAULT_CONTEXT_TOKENS",
    "clamp_context_tokens",
    "AI_PROVIDERS",
    "providers",
    "provider_display_info",
    "ollama_clients",
    "LAST_LATENCY",
    "TOTAL_MESSAGES_SENT",
    # providers
    "LLMProvider",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "GeminiProvider",
    "create_provider",
    # tracker
    "BotUsageTracker",
    "tracker",
    # bot_instance
    "BotInstance",
    "format_context_text",
    "parse_context_text",
    "get_bot_status_dict",
    "apply_status_dict",
    # content
    "get_role_content",
    "get_persona_content",
    "get_story_characters_dir",
    "get_story_elements_dir",
    "get_character_content",
    "get_element_content",
    "get_scene_content",
    "get_opening_scene",
    # system_prompt
    "build_system_prompt",
    "build_system_prompt_for_bot",
    # handlers
    "setup_handlers",
    "LAZY_COMMAND_MAP",
    "_install_role_from_gist",
    "_install_story_from_gist",
    "_install_persona_from_gist",
    # web_server
    "create_web_app",
    # runner
    "main",
]
"""
Main runner - orchestrates Telegram bots and web server.
This replaces the main() function in vivid.py.
"""

import os
import sys
import asyncio
import socket
from typing import Dict, List, Optional, Tuple

from .config import (
    CONFIG,
    CHAT_ROLES_DIR,
    STORIES_DIR,
    initialize_providers,
)
from .tracker import BotUsageTracker, tracker
from .bot_instance import BotInstance, BOT_INSTANCES, BOT_INSTANCES_BY_ID, BOT_INSTANCES_BY_TOKEN
from .handlers import setup_handlers
from .web_server import create_web_app
from .chat_files import get_chat_role_files
from telegram.ext import Application

WEB_PORT = int(os.environ.get("VIVID_WEB_PORT", "3030"))
SETUP_URL = f"http://localhost:{WEB_PORT}/setup"


def _get_lan_ip() -> str:
    """Return the IPv4 address used for outbound traffic, or loopback as fallback."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            address = sock.getsockname()[0]
            if address and not address.startswith("127."):
                return address
    except OSError:
        pass

    try:
        addresses = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        addresses = []
    for address in addresses:
        ip = address[4][0]
        if ip and not ip.startswith("127."):
            return ip
    return "127.0.0.1"


# The one tracker every module shares. ``bot_instance.py`` and ``handlers.py``
# import this same object from ``.tracker``, so loading it here (once) is what
# makes ``settings/bot_assignments.json`` authoritative for the whole process.
_tracker_loaded = False


def _configured_tokens() -> Dict[str, str]:
    """Return the usable {name: token} map from the live CONFIG.

    Reads ``CONFIG`` on every call so changes saved from /setup are picked up,
    and ignores empty / placeholder tokens ("your-bot-token-here").
    """
    tokens = CONFIG.get("TELEGRAM_TOKENS") or {}
    if not tokens:
        single = CONFIG.get("TELEGRAM_TOKEN")
        if single:
            tokens = {"bot": single}
    return {
        name: token
        for name, token in tokens.items()
        if token and not str(token).startswith("your-")
    }


def _known_roles() -> set:
    """Role names on disk, excluding opening-scene sidecars."""
    return {path.stem for path in get_chat_role_files(CHAT_ROLES_DIR)}


def _known_stories() -> set:
    """Story container names on disk."""
    if not STORIES_DIR.exists():
        return set()
    return {path.name for path in STORIES_DIR.iterdir() if path.is_dir()}


def _shared_tracker() -> BotUsageTracker:
    """Return the loaded tracker every bot uses, loading it exactly once.

    Pruning here (before any bot claims anything) removes assignments whose
    owner bot or role/story no longer exists, so they cannot block the bots
    that are about to start.
    """
    global _tracker_loaded
    if not _tracker_loaded:
        tracker.load()
        removed = tracker.prune(
            known_bots=set(_configured_tokens()),
            known_roles=_known_roles(),
            known_stories=_known_stories(),
        )
        if removed:
            print(f"🧹 Pruned {removed} stale bot assignment(s) from bot_assignments.json")
        _tracker_loaded = True
    return tracker


def _live_assignments() -> Tuple[Dict[str, str], Dict[str, str]]:
    """``({role: bot}, {story: bot})`` for the bots actually running right now."""
    return (
        {
            bot.current_role: bot.name
            for bot in BOT_INSTANCES.values()
            if bot.current_mode == "chat" and bot.current_role
        },
        {
            bot.active_story: bot.name
            for bot in BOT_INSTANCES.values()
            if bot.current_mode == "story" and bot.active_story
        },
    )


def _rebuild_assignments(usage_tracker: BotUsageTracker) -> None:
    """Rewrite the assignment map from the live bots (the file is only a cache)."""
    usage_tracker.rebuild(*_live_assignments())


def build_bot(name: str, token: str) -> BotInstance:
    """Create a BotInstance + Telegram Application and register it globally."""
    bot = BotInstance(name=name, token=token)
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
    BOT_INSTANCES[name] = bot
    BOT_INSTANCES_BY_TOKEN[token] = bot
    return bot


async def start_bot(bot: BotInstance, usage_tracker: Optional[BotUsageTracker] = None) -> None:
    """Initialize a bot and start polling for updates."""
    if usage_tracker is not None:
        bot.init_state(usage_tracker)
    await bot.app.initialize()
    BOT_INSTANCES_BY_ID[bot.app.bot.id] = bot
    await bot.app.start()
    await bot.app.updater.start_polling(drop_pending_updates=True)
    print(f"--- Bot Active: {bot.name} (Role: {bot.current_role}, Mode: {bot.current_mode}) ---")


async def stop_bot(bot: BotInstance) -> None:
    """Stop a running bot and remove it from the global registries."""
    try:
        if bot.app:
            if bot.app.updater and bot.app.updater.running:
                await bot.app.updater.stop()
            if bot.app.running:
                await bot.app.stop()
            await bot.app.shutdown()
    except Exception as e:
        print(f"Error stopping bot {bot.name}: {e}")

    # A stopped bot must not keep its role/story locked for the other bots.
    tracker.release_all(bot.name)

    BOT_INSTANCES.pop(bot.name, None)
    BOT_INSTANCES_BY_TOKEN.pop(bot.token, None)
    for bot_id, known in list(BOT_INSTANCES_BY_ID.items()):
        if known is bot:
            BOT_INSTANCES_BY_ID.pop(bot_id, None)
    print(f"--- Bot Stopped: {bot.name} ---")


async def sync_bots_with_config() -> Dict[str, List[str]]:
    """Start bots added in config, stop removed/changed ones.

    Called after /api/config saves, so a first-run install can go from an empty
    config to a live bot without restarting the process.
    """
    usage_tracker = _shared_tracker()
    desired = _configured_tokens()
    result: Dict[str, List[str]] = {"started": [], "stopped": [], "errors": []}

    # Stop bots that were removed or whose token changed.
    for name, bot in list(BOT_INSTANCES.items()):
        if name not in desired or desired[name] != bot.token:
            await stop_bot(bot)
            result["stopped"].append(name)

    # Start new bots (including a changed token under the same name).
    for name, token in desired.items():
        existing = BOT_INSTANCES.get(name)
        if existing and existing.token == token:
            continue

        bot = None
        try:
            bot = build_bot(name, token)
            await asyncio.wait_for(start_bot(bot, usage_tracker), timeout=30)
            result["started"].append(name)
        except Exception as e:
            if bot is not None:
                await stop_bot(bot)
            result["errors"].append(f"{name}: {e}")
            print(f"❌ Failed to start bot '{name}': {e}")

    # Startup from the setup page follows the same rule as run_all_bots(): the
    # running bots, not the file, decide who owns what.
    _rebuild_assignments(usage_tracker)

    return result


async def run_all_bots(bot_instances: List[BotInstance], web_app=None):
    """Start the web server first, then start polling for every configured bot."""
    # Initialize providers first
    initialize_providers()

    # One loaded tracker for the whole process: bot_instance.py / handlers.py
    # import this exact object, so this is what makes the saved assignments real.
    usage_tracker = _shared_tracker()

    # Nothing is running yet, so every entry in the file belongs to a previous
    # process. Clearing it means a bot cannot fall back to a different role just
    # because a dead claim still pointed at its preferred one; claims are rebuilt
    # by init_state() as each bot starts and normalised again below.
    usage_tracker.rebuild({}, {})

    # Start the web server first: on a fresh install (no bots configured yet)
    # the setup page is exactly what the user needs to reach.
    web_runner = None
    if web_app:
        from aiohttp import web
        web_runner = web.AppRunner(web_app)
        await web_runner.setup()
        site = web.TCPSite(web_runner, "0.0.0.0", WEB_PORT)
        try:
            await site.start()
        except OSError as e:
            # Port already in use: almost always a previous instance of the bot
            # is still running (in another window, or a leftover background
            # process). Give a clear message instead of a raw traceback.
            port_in_use = getattr(e, "winerror", None) == 10048 or e.errno in (98, 10048)
            if not port_in_use:
                raise
            await web_runner.cleanup()
            print(
                f"❌ Port {WEB_PORT} is already in use.\n"
                f"   Another instance of the bot is probably still running.\n"
                f"   Close it (or end the leftover python.exe process) and try again.\n"
                f"   Or run on a different port, e.g.:  set VIVID_WEB_PORT=8090"
            )
            return
        print(f"🌐 Web server started on http://0.0.0.0:{WEB_PORT}")
        print(f"   LAN access: http://{_get_lan_ip()}:{WEB_PORT}")
        print(f"🛠️  Setup / config editor: {SETUP_URL}")

    for bot in bot_instances:
        try:
            await start_bot(bot, usage_tracker)
        except Exception as e:
            print(f"❌ Failed to start bot '{bot.name}': {e}")
            await stop_bot(bot)

    # Every bot has just claimed its real role/story in init_state(), so the live
    # state wins over the file and the map stays truthful after partial failures.
    _rebuild_assignments(usage_tracker)

    if bot_instances:
        print(f"✅ {len(bot_instances)} bot(s) configured and listening!")
    else:
        print("⚠️  No Telegram bots configured yet.")
        print(f"👉 Open {SETUP_URL} to add your bot token and user id.")
        print("   Bots start automatically as soon as you save the config.")

    try:
        while True:
            await asyncio.sleep(1)
    except (KeyboardInterrupt, SystemExit, asyncio.CancelledError):
        pass
    finally:
        print("\nStopping all bots...")
        for bot in list(BOT_INSTANCES.values()):
            await stop_bot(bot)

        if web_runner:
            await web_runner.cleanup()
            print("🌐 Web server stopped")

        print("\nBots stopped.")


def main():
    """Entry point: always start the web server, plus any configured bots."""
    initialize_providers()

    # If a CLI arg is provided, only run that specific bot (e.g. python vivid.py chat1)
    desired = _configured_tokens()
    if len(sys.argv) > 1 and sys.argv[1] in desired:
        desired = {sys.argv[1]: desired[sys.argv[1]]}

    bot_instances = []
    for name, token in desired.items():
        try:
            bot_instances.append(build_bot(name, token))
        except Exception as e:
            # A malformed token must not stop the web server / setup page.
            print(f"❌ Invalid token for bot '{name}': {e}")

    # The web app is always created: /setup is how a fresh install gets its
    # first bot token and user id.
    web_app = create_web_app()

    try:
        asyncio.run(run_all_bots(bot_instances, web_app))
    except (KeyboardInterrupt, SystemExit):
        print("\nBots stopped.")

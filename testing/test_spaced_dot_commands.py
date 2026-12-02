"""Regression tests for dot-commands with whitespace after the dot."""

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

# Make the project root importable when run directly.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import system.handlers as handlers
import system.web_server as web_server


async def run():
    calls = []

    async def fake_role_command(update, context):
        calls.append((update, context.args))

    update = SimpleNamespace(message=SimpleNamespace(text=". role 2"))
    context = SimpleNamespace(args=[])
    with mock.patch.dict(handlers.LAZY_COMMAND_MAP, {"role": fake_role_command}):
        await handlers.handle_failed_command(update, context)
        assert calls == [(update, ["2"])]

        dispatched = await handlers._dispatch_spaced_dot_command(
            update, context, ".   role"
        )
        assert dispatched
        assert calls[-1] == (update, [])

        dispatched = await handlers._dispatch_spaced_dot_command(
            update, context, ". unknown"
        )
        assert not dispatched

        dispatched = await handlers._dispatch_spaced_dot_command(
            update, context, ".role 2"
        )
        assert not dispatched

        async def request_json():
            return {"command": ". role 2"}

        request = SimpleNamespace(
            match_info={"name": "test"},
            json=request_json,
        )
        with mock.patch.dict(web_server.BOT_INSTANCES, {"test": object()}):
            response = await web_server.api_execute_command(request)

        assert response.status == 200
        result = json.loads(response.text)
        assert result["command"] == ".role 2"
        assert calls[-1][1] == ["2"]

    deleted_messages = []

    async def delete_message(chat_id, message_id):
        deleted_messages.append((chat_id, message_id))

    async def fake_reply_transient(update, context, text):
        pass

    bot = SimpleNamespace(
        chat_history=[
            {"role": "system", "content": "system"},
            {"role": "user", "content": "message", "msg_ids": [42]},
        ],
        backup_current_history=lambda reason: None,
        save_active_context_and_status=lambda: None,
        rewrite_log_from_history=lambda: None,
    )
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=1),
        effective_chat=SimpleNamespace(id=7),
        message=SimpleNamespace(text=". clean"),
    )
    context = SimpleNamespace(
        bot=SimpleNamespace(delete_message=delete_message),
    )
    with mock.patch.object(handlers, "get_telegram_user_id", return_value=1), \
            mock.patch.object(handlers, "get_bot", return_value=bot), \
            mock.patch.object(handlers, "reply_transient", fake_reply_transient):
        await handlers.clear_actions(update, context)

    assert deleted_messages == [(7, 42)]

    print("Spaced dot-command tests passed.")


if __name__ == "__main__":
    asyncio.run(run())

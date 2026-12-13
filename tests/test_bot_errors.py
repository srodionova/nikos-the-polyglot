from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from telegram import Chat, Message, Update, User

from language_learning_bot.bot import app


async def test_error_logs_exclude_update_text_and_exception_details(monkeypatch, caplog):
    send_message = AsyncMock()
    monkeypatch.setattr(Chat, "send_message", send_message)
    message = Message(
        9, datetime.now(UTC), Chat(123, "private"),
        from_user=User(123, "Private name", False), text="private learner text",
    )
    update = Update(456, message=message)
    context = SimpleNamespace(error=RuntimeError("private backend details"))

    await app._on_error(update, context)

    assert "Update 456" in caplog.text
    assert "RuntimeError" in caplog.text
    assert "private" not in caplog.text.lower()
    send_message.assert_awaited_once()

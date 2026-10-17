"""/missing: list and clear words the dictionary didn't have."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.bot.handlers import missing
from language_learning_bot.repositories.missing_words import MissingWordRepository
from language_learning_bot.repositories.users import UserRepository

TELEGRAM_ID = 5005


@pytest.fixture
async def user_id(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(missing, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")
        missing_repo = MissingWordRepository(session)
        await missing_repo.record(user.id, "el", "σπιτ")
        await missing_repo.record(user.id, "el", "κουκουλοφόρος")
        await missing_repo.record(user.id, "el", "κουκουλοφορος")
        return user.id


async def show(context) -> MagicMock:
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()
    await missing.missing_command(update, context)
    return update.message.reply_text.await_args


async def tap(context, action: str) -> MagicMock:
    update = MagicMock()
    update.callback_query.data = missing.MISSING_PREFIX + action
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await missing.on_callback(update, context)
    return update.callback_query.edit_message_text.await_args


async def test_list_most_looked_up_first(user_id):
    call = await show(SimpleNamespace())

    text = call.args[0]
    assert "Not found in the Greek dictionary</b> (2)" in text
    assert "1. <b>κουκουλοφορος</b> · 2×" in text
    assert "2. <b>σπιτ</b>" in text


async def test_clear_after_confirmation(user_id):
    confirm = await tap(SimpleNamespace(), missing.CLEAR)
    assert "Clear the whole list" in confirm.args[0]

    cleared = await tap(SimpleNamespace(), missing.CONFIRM_CLEAR)

    assert "No missing words" in cleared.args[0]


async def test_cancel_keeps_list(user_id):
    call = await tap(SimpleNamespace(), missing.CANCEL)

    assert "(2)" in call.args[0]

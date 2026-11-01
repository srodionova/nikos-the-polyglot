"""Onboarding: the learner's own language first, then the one to study."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.bot import texts
from language_learning_bot.bot.handlers import start
from language_learning_bot.bot.keyboards.settings import NATIVE_PREFIX, STUDY_PREFIX
from language_learning_bot.repositories.users import UserRepository

TELEGRAM_ID = 5005


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(start, "SessionLocal", maker)
    return maker


async def stored(maker):
    async with maker() as session:
        return await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)


def tg_user(target) -> None:
    target.id = TELEGRAM_ID
    target.username = "tester"
    target.first_name = "Test"


async def send_start():
    update = MagicMock()
    tg_user(update.effective_user)
    update.message.reply_text = AsyncMock()
    await start.start(update, None)
    return update.message.reply_text.await_args


async def tap(handler, data: str):
    update = MagicMock()
    update.callback_query.data = data
    tg_user(update.callback_query.from_user)
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await handler(update, None)
    return update.callback_query.edit_message_text.await_args


def labels(call) -> list[str]:
    return [button.text for row in call.kwargs["reply_markup"].inline_keyboard for button in row]


async def test_russian_speaker_is_asked_in_russian_and_cant_pick_russian_to_study(sessionmaker):
    first = await send_start()
    assert first.args[0] == texts.CHOOSE_NATIVE
    assert labels(first) == ["🇬🇧 English", "🇷🇺 Russian"]

    second = await tap(start.choose_native_language, f"{NATIVE_PREFIX}ru")
    assert second.args[0] == "Какой язык вы учите?"

    last = await tap(start.choose_study_language, f"{STUDY_PREFIX}en")

    assert last.args[0].startswith("✅ Готово!")
    assert "Вы учите язык: английский, переводы: русский." in last.args[0]
    user = await stored(sessionmaker)
    assert (user.native_language, user.study_language) == ("ru", "en")


async def test_english_speaker_is_not_offered_english(sessionmaker):
    await send_start()

    call = await tap(start.choose_native_language, f"{NATIVE_PREFIX}en")

    assert labels(call) == ["🇬🇷 Greek"]


async def test_switching_native_to_the_studied_language_clears_it(sessionmaker):
    await send_start()
    await tap(start.choose_native_language, f"{NATIVE_PREFIX}ru")
    await tap(start.choose_study_language, f"{STUDY_PREFIX}en")

    await tap(start.choose_native_language, f"{NATIVE_PREFIX}en")

    user = await stored(sessionmaker)
    assert user.study_language is None
    assert not user.is_onboarded


async def test_old_keyboard_for_the_same_language_asks_again(sessionmaker):
    await send_start()
    await tap(start.choose_native_language, f"{NATIVE_PREFIX}en")

    call = await tap(start.choose_study_language, f"{STUDY_PREFIX}en")

    assert "can't learn" in call.args[0]
    assert (await stored(sessionmaker)).study_language is None


async def test_study_language_before_native_goes_back_to_the_start(sessionmaker):
    await send_start()

    call = await tap(start.choose_study_language, f"{STUDY_PREFIX}el")

    assert call.args[0] == texts.CHOOSE_NATIVE


async def test_settings_changes_languages_keeping_the_learners_language(sessionmaker):
    await send_start()
    await tap(start.choose_native_language, f"{NATIVE_PREFIX}ru")
    await tap(start.choose_study_language, f"{STUDY_PREFIX}el")

    update = MagicMock()
    tg_user(update.effective_user)
    update.message.reply_text = AsyncMock()
    await start.settings(update, None)

    assert update.message.reply_text.await_args.args[0] == "На каком языке показывать переводы и инструкции?"

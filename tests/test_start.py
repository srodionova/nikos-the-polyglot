"""Onboarding: the learner's own language first, then the one to study."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from telegram.error import Forbidden

from language_learning_bot.bot.commands import COMMANDS, menu, set_chat_menu
from language_learning_bot.bot.handlers import start
from language_learning_bot.bot.keyboards.settings import NATIVE_PREFIX, STUDY_PREFIX
from language_learning_bot.i18n import LOCALES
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


async def tap(handler, data: str, bot=None):
    update = MagicMock()
    update.callback_query.data = data
    tg_user(update.callback_query.from_user)
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await handler(update, SimpleNamespace(user_data={}, bot=bot or AsyncMock()))
    return update.callback_query.edit_message_text.await_args


def labels(call) -> list[str]:
    return [button.text for row in call.kwargs["reply_markup"].inline_keyboard for button in row]


async def test_russian_speaker_is_asked_in_russian_and_cant_pick_russian_to_study(sessionmaker):
    first = await send_start()
    assert first.args[0] == "Hi! 👋 Which language do you speak?\nПривет! 👋 На каком языке вы говорите?"
    assert labels(first) == ["🇬🇧 English", "🇷🇺 Russian"]

    second = await tap(start.choose_native_language, f"{NATIVE_PREFIX}ru")
    assert second.args[0] == "Какой язык вы учите?"

    last = await tap(start.choose_study_language, f"{STUDY_PREFIX}en")

    assert last.args[0].startswith("✅ Готово!")
    assert "Вы учите язык: английский, перевод: русский." in last.args[0]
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

    assert call.args[0].startswith("Hi! 👋")


async def test_settings_changes_languages_keeping_the_learners_language(sessionmaker):
    await send_start()
    await tap(start.choose_native_language, f"{NATIVE_PREFIX}ru")
    await tap(start.choose_study_language, f"{STUDY_PREFIX}el")

    update = MagicMock()
    tg_user(update.effective_user)
    update.message.reply_text = AsyncMock()
    await start.settings(update, None)

    assert update.message.reply_text.await_args.args[0] == "На каком языке показывать переводы и инструкции?"


async def test_command_menu_follows_the_chosen_language(sessionmaker):
    bot = AsyncMock()
    await send_start()

    await tap(start.choose_native_language, f"{NATIVE_PREFIX}ru", bot=bot)

    call = bot.set_my_commands.await_args
    assert call.kwargs["scope"].chat_id == TELEGRAM_ID
    assert {command.command: command.description for command in call.args[0]}["suggest"] == "Предложить слова для вашего уровня"


async def test_a_blocked_chat_does_not_stop_anything():
    bot = AsyncMock()
    bot.set_my_commands.side_effect = Forbidden("blocked")

    await set_chat_menu(bot, TELEGRAM_ID, "ru")


def test_every_command_is_in_the_menu_in_every_language():
    for code in LOCALES:
        assert len(menu(code)) == len(COMMANDS)

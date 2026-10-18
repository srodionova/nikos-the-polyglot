"""/reminders settings and the reminder job."""

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from telegram.error import Forbidden
from telegram.ext import ApplicationHandlerStop

from language_learning_bot.bot.handlers import reminders
from language_learning_bot.bot.keyboards import reminders as kb
from language_learning_bot.models import PartOfSpeech
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository

TELEGRAM_ID = 4004
# 17:00 UTC = 20:00 in Athens (UTC+3 in October)
NOW = datetime(2026, 10, 17, 17, 0, tzinfo=timezone.utc)


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(reminders, "SessionLocal", maker)
    monkeypatch.setattr(reminders, "utcnow", lambda: NOW)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en", timezone="Europe/Athens")

    return maker


async def get_user(sessionmaker):
    async with sessionmaker() as session:
        return await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)


async def set_user(sessionmaker, **fields):
    async with sessionmaker() as session:
        repo = UserRepository(session)
        await repo.update(await repo.get_by_telegram_id(TELEGRAM_ID), **fields)


async def add_word(sessionmaker, lemma="γράφω"):
    """A word added the day before NOW, so it's due at the pinned NOW whatever the real date."""
    user = await get_user(sessionmaker)
    async with sessionmaker() as session:
        word = await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma=lemma,
            part_of_speech=PartOfSpeech.VERB, translation="to write",
        )
        word.created_at = NOW - timedelta(days=1)
        for card in word.review_cards:
            card.due = NOW - timedelta(days=1)
        await session.commit()


@pytest.fixture
def context():
    return SimpleNamespace(user_data={}, bot_data={}, bot=AsyncMock())


async def tap(context, action, arg=None):
    update = MagicMock()
    update.callback_query.data = kb.callback(action, arg)
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await reminders.on_callback(update, context)
    return update.callback_query.edit_message_text.await_args


# --- settings -------------------------------------------------------------------------------

async def test_settings_screen(sessionmaker, context):
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()

    await reminders.reminders_command(update, context)

    text = update.message.reply_text.await_args.args[0]
    assert "Off. Pick a time" in text
    assert "Time zone: Europe/Athens" in text


async def test_set_hour_later_today_reminds_today(sessionmaker, context):
    call = await tap(context, kb.SET_HOUR, 22)  # it's 20:00 in Athens

    assert "Reminder set for 22:00" in call.args[0]
    user = await get_user(sessionmaker)
    assert (user.reminder_hour, user.last_reminder_date) == (22, None)


async def test_set_hour_already_passed_starts_tomorrow(sessionmaker, context):
    await tap(context, kb.SET_HOUR, 8)

    user = await get_user(sessionmaker)
    assert (user.reminder_hour, user.last_reminder_date) == (8, date(2026, 10, 17))


async def test_turn_off(sessionmaker, context):
    await set_user(sessionmaker, reminder_hour=8)

    call = await tap(context, kb.OFF)

    assert "Reminders are off" in call.args[0]
    assert (await get_user(sessionmaker)).reminder_hour is None


async def test_pick_timezone(sessionmaker, context):
    await tap(context, kb.SET_TIMEZONE, "Europe/Moscow")

    assert (await get_user(sessionmaker)).timezone == "Europe/Moscow"


async def test_type_other_timezone(sessionmaker, context):
    await tap(context, kb.OTHER_TIMEZONE)

    async def send(text):
        update = MagicMock()
        update.effective_user.id = TELEGRAM_ID
        update.message.text = text
        update.message.reply_text = AsyncMock()
        with pytest.raises(ApplicationHandlerStop):
            await reminders.on_text(update, context)
        return update.message.reply_text.await_args.args[0]

    assert "don't know the time zone" in await send("Mars/Olympus")
    assert "Time zone set to Asia/Tbilisi" in await send("Asia/Tbilisi")
    assert (await get_user(sessionmaker)).timezone == "Asia/Tbilisi"


async def test_text_passes_through_when_not_asked(sessionmaker, context):
    update = MagicMock()
    update.message.text = "γράφω"

    await reminders.on_text(update, context)  # no ApplicationHandlerStop


# --- the job ------------------------------------------------------------------------------------

async def test_reminds_once_per_day(sessionmaker, context):
    await add_word(sessionmaker)
    await set_user(sessionmaker, reminder_hour=19)

    await reminders.send_due_reminders(context)
    await reminders.send_due_reminders(context)

    context.bot.send_message.assert_awaited_once()
    chat_id, text = context.bot.send_message.await_args.args
    assert chat_id == TELEGRAM_ID
    assert text == "📚 1 Greek card is due. /review"
    assert (await get_user(sessionmaker)).last_reminder_date == date(2026, 10, 17)


async def test_not_before_reminder_hour(sessionmaker, context):
    await add_word(sessionmaker)
    await set_user(sessionmaker, reminder_hour=21)  # it's 20:00 in Athens

    await reminders.send_due_reminders(context)

    context.bot.send_message.assert_not_awaited()


async def test_nothing_due_no_message(sessionmaker, context):
    await set_user(sessionmaker, reminder_hour=19)  # no words at all

    await reminders.send_due_reminders(context)

    context.bot.send_message.assert_not_awaited()
    assert (await get_user(sessionmaker)).last_reminder_date == date(2026, 10, 17)


async def test_blocked_bot_turns_reminders_off(sessionmaker, context):
    await add_word(sessionmaker)
    await set_user(sessionmaker, reminder_hour=19)
    context.bot.send_message.side_effect = Forbidden("bot was blocked by the user")

    await reminders.send_due_reminders(context)

    assert (await get_user(sessionmaker)).reminder_hour is None

"""/review handlers end to end, with mocked Telegram objects and a test database."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fsrs
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.bot.handlers import review
from language_learning_bot.bot.keyboards import review as kb
from language_learning_bot.models import PartOfSpeech, ReviewCard, ReviewLog
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository

TELEGRAM_ID = 2002


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(review, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")

    return maker


async def add_words(sessionmaker, *lemmas: str) -> None:
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        for lemma in lemmas:
            await WordRepository(session).create(
                user_id=user.id, language="el", native_language="en", lemma=lemma,
                part_of_speech=PartOfSpeech.VERB, translation=f"translation of {lemma}",
                forms={"present": lemma},
            )


@pytest.fixture
def context():
    return SimpleNamespace(user_data={}, bot_data={})


async def start_review(context) -> MagicMock:
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()
    await review.review_command(update, context)
    return update.message.reply_text


def tap_update(data: str) -> MagicMock:
    update = MagicMock()
    update.callback_query.data = data
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    update.callback_query.edit_message_reply_markup = AsyncMock()
    return update


async def tap(context, data: str) -> MagicMock:
    update = tap_update(data)
    await review.on_callback(update, context)
    return update.callback_query


def buttons(call) -> list[tuple[str, str]]:
    keyboard = call.kwargs.get("reply_markup")
    if keyboard is None:
        return []
    return [(b.text, b.callback_data) for row in keyboard.inline_keyboard for b in row]


def current_card(context) -> int:
    return context.user_data[review.SESSION_KEY].current_card_id


async def test_empty_list(sessionmaker, context):
    reply = await start_review(context)

    assert "Your list is empty" in reply.await_args.args[0]


async def test_full_flashcard_round(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")

    reply = await start_review(context)
    front = reply.await_args.args[0]
    assert "🇬🇷 → 🇬🇧" in front
    assert "<b>γράφω</b>" in front
    assert "translation of" not in front  # answer hidden
    assert "1 left" in front

    card_id = current_card(context)
    query = await tap(context, kb.callback(kb.SHOW, card_id))
    answer = query.edit_message_text.await_args
    assert "translation of γράφω" in answer.args[0]
    labels = [text for text, _ in buttons(answer)]
    assert labels[:3] == ["Again · 1m", "Hard · 6m", "Good · 10m"]
    # FSRS fuzzes review intervals by a day or two, so only check it's measured in days
    assert labels[3].startswith("Easy · ") and labels[3].endswith("d")

    query = await tap(context, kb.callback(kb.RATE, card_id, fsrs.Rating.Good))
    summary = query.edit_message_text.await_args.args[0]
    assert "Good · next in 10m" in summary

    async with sessionmaker() as session:
        card = await session.get(ReviewCard, card_id)
        log = (await session.execute(select(ReviewLog))).scalar_one()
        assert card.last_review is not None
        assert log.rating == fsrs.Rating.Good.value
        assert log.duration_ms is not None


async def test_last_learning_card_comes_back_early_with_note(sessionmaker, context):
    # After "Good" a new card is in its 10-minute learning step; with nothing else left it's shown early
    await add_words(sessionmaker, "γράφω")
    await start_review(context)
    card_id = current_card(context)

    query = await tap(context, kb.callback(kb.RATE, card_id, fsrs.Rating.Good))

    text = query.edit_message_text.await_args.args[0]
    assert current_card(context) == card_id
    assert "<b>γράφω</b>" in text
    assert "comes back early" in text


@pytest.mark.parametrize("rating", [fsrs.Rating.Again, fsrs.Rating.Hard, fsrs.Rating.Good])
async def test_rated_card_does_not_repeat_while_other_words_wait(sessionmaker, context, rating):
    # Regression: rating a card used to show the very same card again, forever with "Again"
    await add_words(sessionmaker, "πρώτο", "δεύτερο", "τρίτο")
    await start_review(context)

    shown, screens = [], []
    for _ in range(3):
        card_id = current_card(context)
        query = await tap(context, kb.callback(kb.RATE, card_id, rating))
        shown.append(card_id)
        screens.append(query.edit_message_text.await_args.args[0])

    assert len(set(shown)) == 3
    # While other words were waiting, nothing was repeated early...
    assert not any("comes back early" in screen for screen in screens[:2])
    # ...and once all three are in learning steps, the first one returns, flagged as early
    assert current_card(context) == shown[0]
    assert "comes back early" in screens[2]


async def test_easy_finishes_session_with_summary(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)

    query = await tap(context, kb.callback(kb.RATE, current_card(context), fsrs.Rating.Easy))

    summary = query.edit_message_text.await_args.args[0]
    assert "All done for now" in summary
    assert "Reviewed: 1" in summary
    assert "Next card in" in summary
    assert review.SESSION_KEY not in context.user_data


async def test_cards_in_order_words_were_added(sessionmaker, context):
    await add_words(sessionmaker, "πρώτο", "δεύτερο")
    reply = await start_review(context)
    assert "<b>πρώτο</b>" in reply.await_args.args[0]
    assert "2 left" in reply.await_args.args[0]

    query = await tap(context, kb.callback(kb.RATE, current_card(context), fsrs.Rating.Easy))

    assert "<b>δεύτερο</b>" in query.edit_message_text.await_args.args[0]


async def test_stale_button_is_rejected(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)
    card_id = current_card(context)
    await tap(context, kb.callback(kb.RATE, card_id, fsrs.Rating.Easy))

    query = await tap(context, kb.callback(kb.RATE, card_id, fsrs.Rating.Easy))  # double tap

    assert "no longer active" in query.answer.await_args.args[0]
    async with sessionmaker() as session:
        logs = (await session.execute(select(ReviewLog))).scalars().all()
        assert len(logs) == 1


async def test_stop(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)

    query = await tap(context, kb.callback(kb.STOP))

    assert "Session stopped" in query.edit_message_text.await_args.args[0]
    assert review.SESSION_KEY not in context.user_data


async def test_daily_new_card_limit(sessionmaker, context, monkeypatch):
    monkeypatch.setattr(review.settings, "new_cards_per_day", 1)
    await add_words(sessionmaker, "πρώτο", "δεύτερο")

    await start_review(context)
    query = await tap(context, kb.callback(kb.RATE, current_card(context), fsrs.Rating.Easy))

    summary = query.edit_message_text.await_args.args[0]
    assert "All done for now" in summary  # δεύτερο waits for tomorrow

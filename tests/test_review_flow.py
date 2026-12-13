"""/review handlers end to end, with mocked Telegram objects and a test database."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fsrs
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from telegram.ext import ApplicationHandlerStop

from language_learning_bot.bot.handlers import review
from language_learning_bot.bot.keyboards import review as kb
from language_learning_bot.models.review import Confidence
from language_learning_bot.config import settings
from language_learning_bot.db.types import utcnow
from language_learning_bot.models import Direction, PartOfSpeech, QuizMode, ReviewCard, ReviewLog, Word
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository

TELEGRAM_ID = 2002

GRAFO_EXAMPLE = {"text": "Χθες έγραψα ένα γράμμα.", "translation": "Yesterday I wrote a letter.", "word_form": "έγραψα"}


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "codex")
    monkeypatch.setattr(settings, "ai_allowed_user_ids", frozenset({TELEGRAM_ID}))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(review, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")

    return maker


async def add_words(sessionmaker, *lemmas: str, examples: list[dict] | None = None) -> None:
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        for lemma in lemmas:
            await WordRepository(session).create(
                user_id=user.id, language="el", native_language="en", lemma=lemma,
                part_of_speech=PartOfSpeech.VERB, translation=f"meaning of {lemma}",
                forms={"present": lemma}, examples=examples,
            )


async def make_known(sessionmaker, lemma: str, direction: Direction, stability: float) -> None:
    """Put a word's cards into the Review state with the given stability; only `direction` is due.

    Both cards were last reviewed days ago, so neither is held back as a sibling.
    """
    async with sessionmaker() as session:
        word = (await session.execute(select(Word).where(Word.lemma == lemma))).scalar_one()
        for card in word.review_cards:
            card.last_review = utcnow() - timedelta(days=3)
            card.state = fsrs.State.Review.value
            card.stability = stability
            card.difficulty = 5.0
            card.step = None
            card.due = utcnow() - timedelta(hours=1) if card.direction == direction else utcnow() + timedelta(days=30)
        await session.commit()


async def postpone_all(sessionmaker, except_lemma: str) -> None:
    """Make every other word not due, so the session shows only `except_lemma`."""
    async with sessionmaker() as session:
        for card in (await session.execute(select(ReviewCard))).scalars():
            word = await session.get(Word, card.word_id)
            if word.lemma != except_lemma:
                card.last_review = utcnow() - timedelta(days=3)
                card.state = fsrs.State.Review.value
                card.stability = 30.0
                card.difficulty = 5.0
                card.step = None
                card.due = utcnow() + timedelta(days=30)
        await session.commit()


async def logs(sessionmaker) -> list[ReviewLog]:
    async with sessionmaker() as session:
        return list((await session.execute(select(ReviewLog).order_by(ReviewLog.id))).scalars())


@pytest.fixture
def context():
    return SimpleNamespace(user_data={}, bot_data={}, bot=AsyncMock())


def sent_message() -> MagicMock:
    return MagicMock(chat_id=TELEGRAM_ID, message_id=900)


async def start_review(context) -> str:
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock(return_value=sent_message())
    await review.review_command(update, context)
    return update.message.reply_text.await_args.args[0]


async def type_answer(context, text: str) -> tuple[str | None, bool]:
    """Send a text message; returns (bot reply or None, whether the review handler consumed it)."""
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.text = text
    update.message.reply_text = AsyncMock(return_value=sent_message())
    try:
        await review.on_text(update, context)
    except ApplicationHandlerStop:
        return update.message.reply_text.await_args.args[0], True
    return None, False


async def tap(
    context, action: str, card_id: int | None = None, arg: int | None = None, *, message_id: int = 900,
) -> MagicMock:
    update = MagicMock()
    session = context.user_data.get(review.SESSION_KEY)
    current = session.challenge if session is not None else None
    if current is not None and current.card_id == card_id and action != kb.MORE:
        card_id = current.presentation_id
    update.callback_query.data = kb.callback(action, card_id, arg)
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.message = sent_message()
    update.callback_query.message.message_id = message_id
    update.callback_query.message.text_html = "<b>Typing question</b>"
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    update.callback_query.edit_message_reply_markup = AsyncMock()
    await review.on_callback(update, context)
    return update.callback_query


async def rate(context, rating: fsrs.Rating) -> MagicMock:
    current = challenge(context)
    if current.phase is review.Phase.QUESTION:
        await tap(context, kb.SHOW, current.card_id)
    return await tap(context, kb.RATE, current.presentation_id, rating)


def screen(query) -> str:
    return query.edit_message_text.await_args.args[0]


def buttons(query) -> list[str]:
    keyboard = query.edit_message_text.await_args.kwargs.get("reply_markup")
    if keyboard is None:
        return []
    return [b.text for row in keyboard.inline_keyboard for b in row]


def challenge(context) -> review.Challenge:
    return context.user_data[review.SESSION_KEY].challenge


# --- flashcards (new cards) ---------------------------------------------------------------

async def test_empty_list(sessionmaker, context):
    assert "Your list is empty" in await start_review(context)


async def test_full_flashcard_round(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")

    front = await start_review(context)
    assert "🇬🇷 → 🇬🇧" in front
    assert "<b>γράφω</b>" in front
    assert "meaning of" not in front  # answer hidden
    assert "1 left" in front
    assert challenge(context).mode == QuizMode.FLASHCARD

    card_id = challenge(context).card_id
    query = await tap(context, kb.SHOW, card_id)
    assert "meaning of γράφω" in screen(query)
    assert "❌ forgot · 😬 hard · 🙂 good · 😎 easy" in screen(query)
    labels = buttons(query)
    assert labels[:3] == ["❌ 1m", "😬 6m", "🙂 10m"]
    # FSRS fuzzes review intervals by a day or two, so only check it's measured in days
    assert labels[3].startswith("😎 ") and labels[3].endswith("d")

    query = await rate(context, fsrs.Rating.Good)
    assert "🙂 Good · next in 10m" in screen(query)

    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Good
    assert log.mode == QuizMode.FLASHCARD
    assert log.duration_ms is not None


async def test_turning_down_a_memory_hook(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    async with sessionmaker() as session:
        word = (await session.execute(select(Word))).scalar_one()
        word.memory_hook = "a far-fetched pun"
        await session.commit()

    await start_review(context)
    card_id = challenge(context).card_id
    shown = await tap(context, kb.SHOW, card_id)
    assert "🧠 a far-fetched pun" in screen(shown)
    assert "🧠 👎" in buttons(shown)

    update = MagicMock()
    update.callback_query.data = kb.callback(kb.BAD_HOOK, challenge(context).presentation_id)
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    update.callback_query.message.text_html = screen(shown)
    update.callback_query.message.reply_markup = shown.edit_message_text.await_args.kwargs["reply_markup"]
    await review.on_callback(update, context)

    query = update.callback_query
    assert "far-fetched" not in screen(query)
    assert "different association" in screen(query)
    assert "🧠 👎" not in buttons(query)
    assert "❌ 1m" in buttons(query)  # still waiting for the rating
    async with sessionmaker() as session:
        word = (await session.execute(select(Word))).scalar_one()
    assert word.memory_hook is None
    assert word.rejected_hooks == ["a far-fetched pun"]

    await rate(context, fsrs.Rating.Good)
    assert len(await logs(sessionmaker)) == 1


async def test_forms_card_of_a_known_word(sessionmaker, context):
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma="γράφω",
            part_of_speech=PartOfSpeech.VERB, translation="to write",
            forms={"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"},
        )
    await make_known(sessionmaker, "γράφω", Direction.RECALL, stability=10.0)
    async with sessionmaker() as session:
        for card in (await session.execute(select(ReviewCard))).scalars():
            if card.direction == Direction.RECALL:
                card.due = utcnow() + timedelta(days=10)  # the meaning is fine; only forms are left
            if card.direction == Direction.FORMS:  # make_known started it too: make it new again
                card.state, card.step, card.stability, card.difficulty = fsrs.State.Learning.value, 0, None, None
                card.last_review, card.due = None, utcnow()
        await session.commit()

    front = await start_review(context)
    assert "🧩 Forms" in front
    assert "<b>γράφω</b> · to write" in front
    assert challenge(context).mode == QuizMode.FORM
    expected = challenge(context).expected
    assert expected in {"έγραψα", "θα γράψω"}

    reply, consumed = await type_answer(context, expected)
    assert consumed
    assert "✅ Correct" in reply
    [log] = await logs(sessionmaker)
    assert log.mode == QuizMode.FORM


async def test_last_learning_card_comes_back_early_with_note(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)
    card_id = challenge(context).card_id

    query = await rate(context, fsrs.Rating.Good)

    assert challenge(context).card_id == card_id
    assert "comes back early" in screen(query)


@pytest.mark.parametrize("rating", [fsrs.Rating.Again, fsrs.Rating.Hard, fsrs.Rating.Good])
async def test_rated_card_does_not_repeat_while_other_words_wait(sessionmaker, context, rating):
    # Regression: rating a card used to show the very same card again, forever with "Again"
    await add_words(sessionmaker, "πρώτο", "δεύτερο", "τρίτο")
    await start_review(context)

    shown, screens = [], []
    for _ in range(3):
        card_id = challenge(context).card_id
        query = await rate(context, rating)
        shown.append(card_id)
        screens.append(screen(query))

    assert len(set(shown)) == 3
    assert not any("comes back early" in text for text in screens[:2])
    assert challenge(context).card_id == shown[0]
    assert "comes back early" in screens[2]


async def test_easy_finishes_session_with_summary(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)

    query = await rate(context, fsrs.Rating.Easy)

    assert "All done for now" in screen(query)
    assert "Reviewed: 1" in screen(query)
    assert "Next card in" in screen(query)
    assert review.SESSION_KEY not in context.user_data


async def test_cards_in_order_words_were_added(sessionmaker, context):
    await add_words(sessionmaker, "πρώτο", "δεύτερο")
    front = await start_review(context)
    assert "<b>πρώτο</b>" in front
    assert "2 left" in front

    query = await rate(context, fsrs.Rating.Easy)

    assert "<b>δεύτερο</b>" in screen(query)


async def finish_card(context) -> MagicMock:
    return await tap(context, kb.SKIP, challenge(context).card_id)


async def test_session_stops_at_the_limit_and_offers_the_next_batch(sessionmaker, context, monkeypatch):
    monkeypatch.setattr(review.settings, "review_session_size", 2)
    await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω", "τρέχω")

    assert "2 left" in await start_review(context)  # the session's size, not all 5
    await finish_card(context)
    query = await finish_card(context)

    assert "Good session" in screen(query)
    assert "3 more words are waiting" in screen(query)
    assert buttons(query) == ["▶️ Next 2"]
    assert review.SESSION_KEY not in context.user_data

    query = await tap(context, kb.MORE)

    assert "2 left" in screen(query)
    assert review.SESSION_KEY in context.user_data


async def test_session_that_ends_exactly_at_the_limit_offers_nothing_more(sessionmaker, context, monkeypatch):
    monkeypatch.setattr(review.settings, "review_session_size", 2)
    await add_words(sessionmaker, "γράφω", "τρώω")

    await start_review(context)
    await finish_card(context)
    query = await finish_card(context)

    assert "All done" in screen(query)
    assert buttons(query) == []


async def test_listen_sends_word_and_example_then_clears_on_rating(sessionmaker, context, monkeypatch, tmp_path):
    spoken = []

    async def speech(text, language):
        spoken.append(text)
        return tmp_path / "speech.m4a"

    monkeypatch.setattr(review.audio, "speech", speech)
    monkeypatch.setattr(review.audio, "available", lambda language: True)
    context.bot.send_voice.return_value = MagicMock(message_id=77)
    await add_words(sessionmaker, "γράφω", examples=[GRAFO_EXAMPLE])

    await start_review(context)
    card_id = challenge(context).card_id
    query = await tap(context, kb.SHOW, card_id)
    assert "🔊 Listen" in buttons(query)

    query = await tap(context, kb.LISTEN, card_id)

    assert spoken == ["γράφω. Χθες έγραψα ένα γράμμα."]
    query.edit_message_text.assert_not_awaited()  # the answer stays on screen
    context.bot.delete_message.assert_not_awaited()

    await rate(context, fsrs.Rating.Good)

    assert context.bot.delete_message.await_args.args[1] == 77


async def test_listen_says_so_when_the_audio_fails(sessionmaker, context, monkeypatch):
    async def speech(text, language):
        raise review.audio.AudioError("no voice")

    monkeypatch.setattr(review.audio, "speech", speech)
    await add_words(sessionmaker, "γράφω")

    await start_review(context)
    await tap(context, kb.SHOW, challenge(context).card_id)
    await tap(context, kb.LISTEN, challenge(context).card_id)

    assert "Couldn't make the audio" in context.bot.send_message.await_args.args[1]


async def test_confidence_is_logged_and_a_sure_mistake_is_pointed_out(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω")

    await start_review(context)
    card_id = challenge(context).card_id
    query = await tap(context, kb.SHOW, card_id, Confidence.SURE.value)
    assert "👉" in screen(query)  # the same tap reveals the answer

    query = await rate(context, fsrs.Rating.Again)

    assert "You felt sure" in screen(query)
    assert (await logs(sessionmaker))[0].confidence == Confidence.SURE


async def test_unsure_mistake_gets_no_remark(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω")

    await start_review(context)
    card_id = challenge(context).card_id
    await tap(context, kb.SHOW, card_id, Confidence.NO_IDEA.value)
    query = await rate(context, fsrs.Rating.Again)

    assert "You felt sure" not in screen(query)


async def test_stale_button_is_rejected(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)
    current = challenge(context)
    await tap(context, kb.SHOW, current.card_id)
    await tap(context, kb.RATE, current.presentation_id, fsrs.Rating.Easy)

    query = await tap(context, kb.RATE, current.presentation_id, fsrs.Rating.Easy)

    assert "no longer active" in query.answer.await_args.args[0]
    assert len(await logs(sessionmaker)) == 1


async def test_old_rating_cannot_rate_the_same_card_when_it_returns_early(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)
    first = challenge(context)
    premature = await tap(context, kb.RATE, first.presentation_id, fsrs.Rating.Good)
    assert "no longer active" in premature.answer.await_args.args[0]
    assert await logs(sessionmaker) == []

    await rate(context, fsrs.Rating.Good)
    next_challenge = challenge(context)
    assert next_challenge.card_id == first.card_id
    await tap(context, kb.SHOW, next_challenge.card_id)
    stale = await tap(context, kb.RATE, first.presentation_id, fsrs.Rating.Good)
    assert "no longer active" in stale.answer.await_args.args[0]
    stale.edit_message_reply_markup.assert_not_awaited()
    assert len(await logs(sessionmaker)) == 1


async def test_stop(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)

    query = await tap(context, kb.STOP)

    assert "Session stopped" in screen(query)
    assert review.SESSION_KEY not in context.user_data


async def test_daily_new_card_limit(sessionmaker, context, monkeypatch):
    monkeypatch.setattr(settings, "new_cards_per_day", 1)
    await add_words(sessionmaker, "πρώτο", "δεύτερο")

    await start_review(context)
    query = await rate(context, fsrs.Rating.Easy)

    assert "All done for now" in screen(query)  # δεύτερο waits for tomorrow


# --- multiple choice ------------------------------------------------------------------------

async def start_multiple_choice(sessionmaker, context, direction=Direction.RECOGNITION) -> str:
    await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω")
    await postpone_all(sessionmaker, except_lemma="γράφω")
    await make_known(sessionmaker, "γράφω", direction, stability=2)
    return await start_review(context)


async def test_multiple_choice_recognition_correct(sessionmaker, context):
    front = await start_multiple_choice(sessionmaker, context)

    current = challenge(context)
    assert current.mode == QuizMode.MULTIPLE_CHOICE
    assert "What does it mean?" in front
    assert set(current.options) == {f"meaning of {w}" for w in ["γράφω", "τρώω", "πίνω", "παίζω"]}

    query = await tap(context, kb.CHOOSE, current.card_id, current.correct_option)

    assert "✅ Correct · next in" in screen(query)
    [log] = await logs(sessionmaker)
    assert (log.rating, log.mode) == (fsrs.Rating.Good, QuizMode.MULTIPLE_CHOICE)


async def test_multiple_choice_recall_shows_words(sessionmaker, context):
    front = await start_multiple_choice(sessionmaker, context, Direction.RECALL)

    assert "🇬🇧 → 🇬🇷" in front
    assert "Which word is it?" in front
    assert set(challenge(context).options) == {"γράφω", "παίζω", "πίνω", "τρώω"}


async def test_multiple_choice_wrong_shows_answer_then_next(sessionmaker, context):
    await start_multiple_choice(sessionmaker, context)
    current = challenge(context)
    wrong = (current.correct_option + 1) % 4

    query = await tap(context, kb.CHOOSE, current.card_id, wrong)

    assert "Not quite" in screen(query)
    assert f"You chose: {current.options[wrong]}" in screen(query)
    assert "meaning of γράφω" in screen(query)
    assert "✋ I was right" not in buttons(query)
    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Again

    await tap(context, kb.NEXT, current.card_id)
    assert len(await logs(sessionmaker)) == 1  # Again was already recorded


async def test_multiple_choice_needs_four_words(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω")
    await postpone_all(sessionmaker, except_lemma="γράφω")
    await make_known(sessionmaker, "γράφω", Direction.RECOGNITION, stability=3)

    await start_review(context)

    assert challenge(context).mode == QuizMode.FLASHCARD


@pytest.mark.parametrize(("stability", "mode", "rating"), [
    (3, QuizMode.SPELLING, fsrs.Rating.Good),
    (5, QuizMode.SPELLING_HARD, fsrs.Rating.Again),
])
async def test_scheduled_spelling_records_the_result(sessionmaker, context, stability, mode, rating):
    word = "γράφω"
    await add_words(sessionmaker, word)
    await make_known(sessionmaker, word, Direction.RECALL, stability=stability)

    front = await start_review(context)
    current = challenge(context)
    assert current.mode == mode
    assert "<b>_ _ _ _ _</b>" in front
    assert len(current.spelling.letters) == len(word) + (3 if mode is QuizMode.SPELLING_HARD else 0)
    answer = word if rating is fsrs.Rating.Good else word[::-1]
    for letter in answer:
        await tap(context, kb.SPELL_LETTER, current.card_id, current.spelling.letters.index(letter))

    result = await tap(context, kb.SPELL_CHECK, current.card_id)
    if rating is fsrs.Rating.Good:
        assert "✅ Correct · next in" in screen(result)
    else:
        assert "Correct: <b>γράφω</b>" in screen(result)
        await tap(context, kb.NEXT, current.card_id)
    [log] = await logs(sessionmaker)
    assert (log.rating, log.mode) == (rating, mode)


# --- fill the gap and typing ---------------------------------------------------------------

async def start_typed(sessionmaker, context, stability: float, examples=None) -> str:
    await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω")
    if examples:
        async with sessionmaker() as session:
            word = (await session.execute(select(Word).where(Word.lemma == "γράφω"))).scalar_one()
            word.examples = examples
            await session.commit()
    await postpone_all(sessionmaker, except_lemma="γράφω")
    await make_known(sessionmaker, "γράφω", Direction.RECALL, stability=stability)
    return await start_review(context)


async def test_fill_the_gap(sessionmaker, context):
    front = await start_typed(sessionmaker, context, stability=10, examples=[GRAFO_EXAMPLE])

    assert challenge(context).mode == QuizMode.FILL_GAP
    assert "Χθες ＿＿＿ ένα γράμμα." in front
    assert "έγραψα" not in front

    reply, consumed = await type_answer(context, "έγραψα")

    assert consumed
    assert "✅ Correct" in reply
    [log] = await logs(sessionmaker)
    assert (log.rating, log.mode) == (fsrs.Rating.Good, QuizMode.FILL_GAP)
    context.bot.edit_message_reply_markup.assert_awaited()  # old question's buttons removed


async def test_fill_the_gap_with_lemma_is_hard(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=10, examples=[GRAFO_EXAMPLE])

    reply, _ = await type_answer(context, "γράφω")

    assert "Right word, but the sentence needs <b>έγραψα</b>" in reply
    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Hard


async def test_fill_the_gap_without_example_falls_back_to_typing(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=10)

    assert challenge(context).mode == QuizMode.TYPING


async def test_typing_accent_mistake_is_hard(sessionmaker, context):
    front = await start_typed(sessionmaker, context, stability=30)

    assert challenge(context).mode == QuizMode.TYPING
    assert "Type the Greek word" in front
    assert "<b>meaning of γράφω</b>" in front

    reply, _ = await type_answer(context, "γραφω")

    assert "check the accent, <b>γράφω</b>" in reply
    [log] = await logs(sessionmaker)
    assert (log.rating, log.mode) == (fsrs.Rating.Hard, QuizMode.TYPING)


async def test_typing_hints_reveal_two_letters_and_grade_correct_answer_hard(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=30)
    card_id = challenge(context).card_id

    first = await tap(context, kb.HINT, card_id, 1)
    assert "<b>Typing question</b>" in screen(first)
    assert "<code>γ _ _ _ _</code>" in screen(first)
    assert "💡 One more letter" in buttons(first)

    duplicate = await tap(context, kb.HINT, card_id, 1)
    duplicate.edit_message_text.assert_not_awaited()
    duplicate.edit_message_reply_markup.assert_not_awaited()

    second = await tap(context, kb.HINT, card_id, 2)
    assert "<code>γ ρ _ _ _</code>" in screen(second)
    assert buttons(second) == ["🤷 Don't know", "⏹ Stop"]
    assert await logs(sessionmaker) == []

    _, consumed = await type_answer(context, "γράφω")
    assert consumed
    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Hard


@pytest.mark.parametrize("word, hints", [("a", ()), ("go", ("g _",)), ("νά", ("ν _",))])
def test_typing_hints_leave_one_letter_hidden(word, hints):
    assert review._typing_hints(word) == hints


async def test_typing_wrong_then_i_was_right(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=30)
    card_id = challenge(context).card_id

    reply, _ = await type_answer(context, "σημειώνω")

    assert "You wrote: σημειώνω" in reply
    assert "Correct: <b>γράφω</b>" in reply
    assert await logs(sessionmaker) == []  # nothing recorded until the learner decides

    await tap(context, kb.I_WAS_RIGHT, card_id)

    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Good


async def test_typing_wrong_then_next_records_again(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=30)
    card_id = challenge(context).card_id
    await type_answer(context, "σημειώνω")

    await tap(context, kb.NEXT, card_id)

    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Again


async def test_dont_know(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=30)
    card_id = challenge(context).card_id

    query = await tap(context, kb.DONT_KNOW, card_id)

    assert "Here's the answer" in screen(query)
    assert "✋ I was right" not in buttons(query)
    [log] = await logs(sessionmaker)
    assert log.rating == fsrs.Rating.Again


async def test_text_passes_through_when_no_typed_answer_expected(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)  # flashcard on screen

    reply, consumed = await type_answer(context, "σπίτι")

    assert not consumed
    assert reply is None


# --- skip -----------------------------------------------------------------------------------

async def test_skip_new_card_counts_as_easy_without_showing_answer(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω")
    await start_review(context)
    card_id = challenge(context).card_id

    query = await tap(context, kb.SKIP, card_id)

    text = screen(query)
    assert "⏭ Skipped · next in" in text
    assert "meaning of γράφω" not in text  # never revealed
    assert "<b>τρώω</b>" in text           # straight to the next card
    [log] = await logs(sessionmaker)
    assert (log.rating, log.mode) == (fsrs.Rating.Easy, QuizMode.FLASHCARD)


async def test_skip_learning_card_counts_as_good(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_review(context)
    card_id = challenge(context).card_id
    await rate(context, fsrs.Rating.Again)  # now in a learning step, shown again

    await tap(context, kb.SKIP, card_id)

    assert [log.rating for log in await logs(sessionmaker)] == [fsrs.Rating.Again, fsrs.Rating.Good]


async def test_skip_button_shows_interval(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock(return_value=sent_message())

    await review.review_command(update, context)

    keyboard = update.message.reply_text.await_args.kwargs["reply_markup"]
    labels = [b.text for row in keyboard.inline_keyboard for b in row]
    assert labels[:3] == ["😎 Sure", "🤔 Maybe", "🤷 No idea"]
    assert labels[3].startswith("⏭ Skip · ") and labels[3].endswith("d")


async def test_skip_not_accepted_for_quiz_modes(sessionmaker, context):
    await start_multiple_choice(sessionmaker, context)

    query = await tap(context, kb.SKIP, challenge(context).card_id)

    assert "no longer active" in query.answer.await_args.args[0]
    assert await logs(sessionmaker) == []


async def test_flashcard_rating_not_accepted_for_typing_question(sessionmaker, context):
    await start_typed(sessionmaker, context, stability=30)

    query = await tap(context, kb.RATE, challenge(context).presentation_id, fsrs.Rating.Easy)

    assert "no longer active" in query.answer.await_args.args[0]
    assert await logs(sessionmaker) == []

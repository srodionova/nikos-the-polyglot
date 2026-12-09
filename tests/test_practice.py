"""/practice: round planning and full rounds; nothing may touch the review schedule."""

import random
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from language_learning_bot.bot.handlers import review
from language_learning_bot.bot.keyboards import review as kb
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.models import Direction, QuizMode, ReviewCard
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.review.practice import NotEnoughWords, PracticeMode, plan_round
from test_review_flow import (  # noqa: F401  (fixtures)
    GRAFO_EXAMPLE,
    TELEGRAM_ID,
    add_words,
    buttons,
    challenge,
    context,
    logs,
    screen,
    sessionmaker,
    tap,
    type_answer,
)
from test_review_queue import make_word


GREEK = STUDY_LANGUAGES["el"]


def cards_of(*words):
    return [card for word in words for card in word.review_cards]


def with_example(word):
    word.examples = [GRAFO_EXAMPLE]
    return word


# --- planning -------------------------------------------------------------------------------

def test_typing_round_uses_recall_cards_one_per_word():
    words = [make_word(f"λέξη{i}") for i in range(3)]

    items = plan_round(cards_of(*words), PracticeMode.TYPING, GREEK, random.Random(1))

    assert len(items) == 3
    assert {card.word_id for card, _ in items} == {word.id for word in words}
    assert all(card.direction == Direction.RECALL and mode == QuizMode.TYPING for card, mode in items)


def test_round_is_capped():
    words = [make_word(f"λέξη{i}") for i in range(15)]

    assert len(plan_round(cards_of(*words), PracticeMode.MIXED, GREEK, random.Random(1))) == 10


def test_fill_gap_only_uses_words_with_examples():
    words = [with_example(make_word("γράφω")), make_word("τρώω")]

    items = plan_round(cards_of(*words), PracticeMode.FILL_GAP, GREEK, random.Random(1))

    assert [card.word.lemma for card, _ in items] == ["γράφω"]


@pytest.mark.parametrize(("mode", "count"), [
    (PracticeMode.MULTIPLE_CHOICE, 3),  # needs 4 words
    (PracticeMode.FILL_GAP, 5),         # no examples
    (PracticeMode.TYPING, 0),
])
def test_not_enough_words(mode, count):
    words = [make_word(f"λέξη{i}") for i in range(count)]

    with pytest.raises(NotEnoughWords):
        plan_round(cards_of(*words), mode, GREEK, random.Random(1))


def test_mixed_never_picks_impossible_modes():
    words = [make_word(f"λέξη{i}") for i in range(2)]  # too few for multiple choice, no examples

    items = plan_round(cards_of(*words), PracticeMode.MIXED, GREEK, random.Random(1))

    assert {mode for _, mode in items} == {QuizMode.TYPING}


# --- rounds ---------------------------------------------------------------------------------

async def start_practice(context, mode: PracticeMode) -> MagicMock:
    update = MagicMock()
    update.callback_query.data = kb.PRACTICE_PREFIX + mode.value
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.message = MagicMock(chat_id=TELEGRAM_ID, message_id=700)
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await review.on_practice_callback(update, context)
    return update.callback_query


async def schedule_snapshot(sessionmaker):
    async with sessionmaker() as session:
        cards = (await session.execute(select(ReviewCard).order_by(ReviewCard.id))).scalars()
        return [(c.id, c.state, c.due, c.last_review, c.stability) for c in cards]


async def test_menu(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()

    await review.practice_command(update, context)

    keyboard = update.message.reply_text.await_args.kwargs["reply_markup"]
    labels = [b.text for row in keyboard.inline_keyboard for b in row]
    assert labels == [
        "🔀 Mixed", "🔤 Multiple choice", "📝 Fill the gap", "✍️ Typing", "🧩 Forms", "🎧 Dictation",
        "🔡 Spelling", "🔡 Spelling (hard)",
    ]


@pytest.mark.parametrize(("mode", "extras"), [(PracticeMode.SPELLING, 0), (PracticeMode.SPELLING_HARD, 3)])
async def test_spelling_round_with_duplicate_letters_and_undo(sessionmaker, context, mode, extras):
    word = "γράμμα"
    await add_words(sessionmaker, word, "κάνω μπάνιο")
    before = await schedule_snapshot(sessionmaker)

    start = await start_practice(context, mode)
    current = challenge(context)
    puzzle = current.spelling
    assert current.expected == word
    assert len(puzzle.letters) == len(word) + extras
    assert puzzle.letters != list(word)
    assert "Practice · 1 / 1" in screen(start)
    assert "✓ Check" not in buttons(start)

    first = puzzle.letters.index(word[0])
    await tap(context, kb.SPELL_LETTER, current.card_id, first, message_id=700)
    duplicate = await tap(context, kb.SPELL_LETTER, current.card_id, first, message_id=700)
    duplicate.edit_message_text.assert_not_awaited()
    assert puzzle.answer == word[0]
    await tap(context, kb.SPELL_UNDO, current.card_id, message_id=700)
    assert puzzle.answer == ""

    for letter in word:
        index = next(i for i, tile in enumerate(puzzle.letters) if tile == letter and i not in puzzle.selected)
        filled = await tap(context, kb.SPELL_LETTER, current.card_id, index, message_id=700)

    assert "✓ Check" in buttons(filled)
    finished = await tap(context, kb.SPELL_CHECK, current.card_id, message_id=700)
    assert "Correct: 1 / 1" in screen(finished)
    assert await logs(sessionmaker) == []
    assert await schedule_snapshot(sessionmaker) == before


async def test_spelling_wrong_order_shows_correct_spelling(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")
    await start_practice(context, PracticeMode.SPELLING)
    current = challenge(context)

    for letter in reversed(current.expected):
        index = current.spelling.letters.index(letter)
        await tap(context, kb.SPELL_LETTER, current.card_id, index, message_id=700)

    mistake = await tap(context, kb.SPELL_CHECK, current.card_id, message_id=700)
    assert "Correct: <b>γράφω</b>" in screen(mistake)
    finished = await tap(context, kb.NEXT, current.card_id, message_id=700)
    assert "Correct: 0 / 1" in screen(finished)


async def test_typing_round_scores_and_changes_nothing(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω")
    before = await schedule_snapshot(sessionmaker)

    query = await start_practice(context, PracticeMode.TYPING)
    assert "Practice · 1 / 2" in screen(query)
    assert challenge(context).mode == QuizMode.TYPING

    # Answer the first one right, the second wrong
    first = challenge(context)
    lemma = first.expected
    reply, consumed = await type_answer(context, lemma)
    assert consumed
    assert "✅ Correct" in reply
    assert "next in" not in reply  # no schedule in practice
    assert "Practice · 2 / 2" in reply

    second = challenge(context)
    await type_answer(context, "λάθος")
    query = await tap(context, kb.NEXT, second.card_id)

    assert "Practice done" in screen(query)
    assert "Correct: 1 / 2" in screen(query)
    assert await logs(sessionmaker) == []
    assert await schedule_snapshot(sessionmaker) == before


async def test_multiple_choice_round(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω")

    await start_practice(context, PracticeMode.MULTIPLE_CHOICE)
    current = challenge(context)
    assert current.mode == QuizMode.MULTIPLE_CHOICE

    query = await tap(context, kb.CHOOSE, current.card_id, current.correct_option)

    assert "✅ Correct" in screen(query)
    assert "Practice · 2 / 4" in screen(query)
    assert await logs(sessionmaker) == []


async def test_fill_gap_round(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω", examples=[GRAFO_EXAMPLE])

    query = await start_practice(context, PracticeMode.FILL_GAP)

    assert challenge(context).mode == QuizMode.FILL_GAP
    assert "＿＿＿" in screen(query)


async def test_empty_list_says_so_instead_of_the_menu(sessionmaker, context):
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()

    await review.practice_command(update, context)

    assert "Your list is empty" in update.message.reply_text.await_args.args[0]
    assert "reply_markup" not in update.message.reply_text.await_args.kwargs


async def test_not_enough_words_keeps_menu(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")

    # Twice: the same notice again must still show (an identical edit would fail silently)
    for _ in range(2):
        query = await start_practice(context, PracticeMode.MULTIPLE_CHOICE)
        assert "needs at least 4 words" in query.answer.await_args.args[0]
        assert query.answer.await_args.kwargs["show_alert"] is True
        query.edit_message_text.assert_not_awaited()  # the menu stays as it is
    assert review.SESSION_KEY not in context.user_data


async def add_noun(sessionmaker, forms) -> None:
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma="δρόμος",
            part_of_speech=PartOfSpeech.NOUN, translation="road", forms=forms,
        )


NOUN_FORMS = {
    "gender": "masculine", "nominative_singular": "ο δρόμος",
    "genitive_singular": "του δρόμου", "nominative_plural": "οι δρόμοι",
}


async def test_form_drill_round(sessionmaker, context, monkeypatch):
    await add_noun(sessionmaker, NOUN_FORMS)
    await add_words(sessionmaker, "γράφω")  # present only, so no form to drill
    monkeypatch.setattr(review._random, "choice", lambda options: options[-1])

    query = await start_practice(context, PracticeMode.FORMS)

    assert "🧩 Plural?" in screen(query)
    assert "<b>δρόμος</b>" in screen(query)
    assert "Practice · 1 / 1" in screen(query)  # γράφω isn't in the round
    assert challenge(context).expected == "οι δρόμοι"

    reply, consumed = await type_answer(context, "δρόμοι")  # the article may be left out

    assert consumed
    assert "✅ Correct" in reply
    assert "Practice done" in reply
    assert await logs(sessionmaker) == []


async def test_wrong_form_shows_the_answer(sessionmaker, context, monkeypatch):
    await add_noun(sessionmaker, NOUN_FORMS)
    monkeypatch.setattr(review._random, "choice", lambda options: options[0])

    query = await start_practice(context, PracticeMode.FORMS)
    assert challenge(context).expected == "ο"
    assert "ο δρόμος" not in screen(query)  # the question doesn't give the answer away

    reply, _ = await type_answer(context, "η")

    assert "Not quite" in reply
    assert "Correct: <b>ο</b>" in reply


async def test_no_forms_to_drill(sessionmaker, context):
    await add_words(sessionmaker, "γράφω")

    query = await start_practice(context, PracticeMode.FORMS)

    assert "forms to practise" in query.answer.await_args.args[0]


def test_mixed_never_picks_dictation():
    words = [make_word(f"word{n}") for n in range(8)]

    items = plan_round(cards_of(*words), PracticeMode.MIXED, GREEK, random.Random(1))

    assert QuizMode.DICTATION not in {mode for _, mode in items}


@pytest.fixture
def fake_speech(monkeypatch, tmp_path):
    spoken = []

    async def speech(text, language):
        spoken.append(text)
        return tmp_path / "speech.m4a"

    monkeypatch.setattr(review.audio, "speech", speech)
    monkeypatch.setattr(review.audio, "available", lambda language: True)
    return spoken


async def test_dictation_sends_the_word_and_clears_it_after_the_answer(sessionmaker, context, fake_speech):
    await add_words(sessionmaker, "γράφω")
    context.bot.send_voice.return_value = MagicMock(message_id=55)

    query = await start_practice(context, PracticeMode.DICTATION)

    assert "Type the word you hear" in screen(query)
    assert "γράφω" not in screen(query)  # the answer stays hidden
    assert fake_speech == ["γράφω"]

    reply, _ = await type_answer(context, "γράφω")

    assert "✅ Correct" in reply
    assert context.bot.delete_message.await_args.args[1] == 55
    assert fake_speech == ["γράφω"]  # nothing spoken after the round ended


async def test_a_right_dictation_answer_shows_the_translation(sessionmaker, context, fake_speech):
    await add_words(sessionmaker, "γράφω", "τρώω")
    context.bot.send_voice.return_value = MagicMock(message_id=55)

    await start_practice(context, PracticeMode.DICTATION)
    lemma = challenge(context).expected
    reply, _ = await type_answer(context, lemma)

    assert f"✅ Correct · meaning of {lemma}" in reply
    assert lemma not in reply.split("\n")[0].replace(f"meaning of {lemma}", "")  # only the translation


async def test_other_typed_modes_add_no_translation(sessionmaker, context):
    await add_noun(sessionmaker, NOUN_FORMS)

    await start_practice(context, PracticeMode.TYPING)
    reply, _ = await type_answer(context, challenge(context).expected)

    assert "road" not in reply.split("\n")[0]


async def test_dictation_without_audio(sessionmaker, context, monkeypatch):
    await add_words(sessionmaker, "γράφω")
    monkeypatch.setattr(review.audio, "available", lambda language: False)

    query = await start_practice(context, PracticeMode.DICTATION)

    assert "needs audio" in query.answer.await_args.args[0]
    assert review.SESSION_KEY not in context.user_data


async def test_stop_practice(sessionmaker, context):
    await add_words(sessionmaker, "γράφω", "τρώω")
    await start_practice(context, PracticeMode.TYPING)

    query = await tap(context, kb.STOP)

    assert "Practice stopped" in screen(query)
    assert review.SESSION_KEY not in context.user_data

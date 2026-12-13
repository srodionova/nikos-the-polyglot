"""/practice: round planning and full rounds; nothing may touch the review schedule."""

import random
from types import SimpleNamespace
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
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.review import clues as clue_service
from language_learning_bot.services.review.clues import Clue, ClueBatch
from language_learning_bot.services.review.drills import ordinal_from_names, ordinal_question, ordinal_round, time_round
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
        "🧩 Words that go together", "💬 Recall from a definition",
        "🕒 Time expressions", "🔢 Ordinal numbers",
        "🔢 Choose an ordinal number",
    ]


@pytest.mark.parametrize(("mode", "prompt", "options"), [
    (PracticeMode.COLLOCATION, "γράφω ένα ___", ["γράμμα", "κουτάλι", "παπούτσι"]),
    (PracticeMode.DEFINITION, "Βάζω λέξεις στο χαρτί.", []),
])
async def test_generated_practice_round(sessionmaker, context, monkeypatch, mode, prompt, options):
    await add_words(sessionmaker, "γράφω")
    before = await schedule_snapshot(sessionmaker)
    monkeypatch.setattr(review.settings, "agent_fallback", True)

    async def clues(words, language, quiz_mode):
        assert language.code == "el" and quiz_mode.value == mode.value
        [word] = words
        return {word.id: Clue(word_id=word.id, prompt=prompt, options=options)}

    monkeypatch.setattr(review, "generate_clues", clues)
    start = await start_practice(context, mode)
    assert prompt in screen(start)
    current = challenge(context)
    if options:
        assert set(options) <= set(buttons(start))
        done = screen(await tap(context, kb.CHOOSE, current.card_id, current.correct_option))
    else:
        assert "γράφω" not in screen(start)
        done, consumed = await type_answer(context, "γράφω")
        assert consumed

    assert "Correct: 1 / 1" in done
    assert await logs(sessionmaker) == []
    assert await schedule_snapshot(sessionmaker) == before


async def test_generated_practice_failure_restores_menu(sessionmaker, context, monkeypatch):
    await add_words(sessionmaker, "γράφω")
    monkeypatch.setattr(review.settings, "agent_fallback", True)
    monkeypatch.setattr(review, "generate_clues", AsyncMock(side_effect=CardGenerationError()))

    result = await start_practice(context, PracticeMode.DEFINITION)

    assert "Couldn't prepare questions" in screen(result)
    assert "💬 Recall from a definition" in buttons(result)
    assert review.SESSION_KEY not in context.user_data


@pytest.mark.parametrize(("mode", "prompt", "options"), [
    (QuizMode.COLLOCATION, "Πρέπει να πάρουμε μια ___ σήμερα.", ["απόφαση", "παπούτσι", "κουτάλι"]),
    (QuizMode.COLLOCATION, "Μια ___ σήμερα, γιατί η απόφαση είναι σημαντική.", ["απόφαση", "παπούτσι", "κουτάλι"]),
    (QuizMode.DEFINITION, "Μια ΑΠΟΦΑΣΗ για το τι θα κάνουμε.", []),
])
async def test_generated_questions_reject_a_misplaced_answer(monkeypatch, mode, prompt, options):
    word = SimpleNamespace(id=1, lemma="απόφαση", translation="decision", examples=[])
    response = ClueBatch(questions=[Clue(word_id=1, prompt=prompt, options=options)])
    monkeypatch.setattr(clue_service, "ask_structured", AsyncMock(return_value=response))

    assert await clue_service.generate_clues([word], GREEK, mode) == {}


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
    picked = await tap(context, kb.SPELL_LETTER, current.card_id, first, message_id=700)
    assert "<b>γ _ _ _ _ _</b>" in screen(picked)
    picked_tiles = picked.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard
    selected_tile = picked_tiles[first // 6][first % 6]
    assert selected_tile.text == f"{word[0]}\u0336"
    assert selected_tile.style is None
    assert buttons(picked)[:len(puzzle.letters)] == [
        f"{letter}\u0336" if index == first else letter for index, letter in enumerate(puzzle.letters)
    ]
    duplicate = await tap(context, kb.SPELL_LETTER, current.card_id, first, message_id=700)
    duplicate.edit_message_text.assert_not_awaited()
    assert puzzle.answer == word[0]
    undone = await tap(context, kb.SPELL_UNDO, current.card_id, message_id=700)
    assert puzzle.answer == ""
    undone_tiles = undone.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard
    restored_tile = undone_tiles[first // 6][first % 6]
    assert restored_tile.text == word[0]
    assert restored_tile.style == "primary"

    for letter in word:
        index = next(i for i, tile in enumerate(puzzle.letters) if tile == letter and i not in puzzle.selected)
        filled = await tap(context, kb.SPELL_LETTER, current.card_id, index, message_id=700)

    assert "✓ Check" in buttons(filled)
    assert buttons(filled)[:len(puzzle.letters)] == [
        f"{letter}\u0336" if index in puzzle.selected else letter for index, letter in enumerate(puzzle.letters)
    ]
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


async def test_typing_round_scores_and_changes_nothing(sessionmaker, context, monkeypatch):
    await add_words(sessionmaker, "γράφω", "τρώω")
    before = await schedule_snapshot(sessionmaker)
    load_queue = AsyncMock(side_effect=AssertionError("Practice must not rebuild the due queue"))
    monkeypatch.setattr(review, "load_queue", load_queue)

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
    load_queue.assert_not_awaited()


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


async def test_empty_vocabulary_still_offers_builtin_drills(sessionmaker, context):
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()

    await review.practice_command(update, context)

    keyboard = update.message.reply_text.await_args.kwargs["reply_markup"]
    assert [button.text for row in keyboard.inline_keyboard for button in row] == [
        "🕒 Time expressions", "🔢 Ordinal numbers",
        "🔢 Choose an ordinal number",
    ]


@pytest.mark.parametrize("mode", [PracticeMode.TIME, PracticeMode.ORDINALS])
async def test_builtin_round_scores_without_vocabulary_or_review_logs(sessionmaker, context, mode):
    before = await schedule_snapshot(sessionmaker)
    start = await start_practice(context, mode)
    assert "Practice · 1 / 12" in screen(start)
    first = challenge(context)
    wrong = (first.correct_option + 1) % len(first.options)

    feedback = await tap(context, kb.CHOOSE, first.card_id, wrong, message_id=700)
    assert f"<b>{first.drill_solution}</b>" in screen(feedback)
    await tap(context, kb.NEXT, first.card_id, message_id=700)
    stale = await tap(context, kb.NEXT, first.card_id, message_id=700)
    stale.edit_message_reply_markup.assert_not_awaited()

    for _ in range(11):
        current = challenge(context)
        done = await tap(context, kb.CHOOSE, current.card_id, current.correct_option, message_id=700)

    assert "Correct: 11 / 12" in screen(done)
    assert await logs(sessionmaker) == []
    assert await schedule_snapshot(sessionmaker) == before


@pytest.mark.parametrize(("code", "expected", "time_words"), [
    ("en", {"one → first", "twelve → twelfth", "thirty-one → thirty-first"}, {"at", "in", "on"}),
    ("el", {"ένα → πρώτος", "δώδεκα → δωδέκατος", "τριάντα ένα → τριακοστός πρώτος"}, {"στις", "τον"}),
])
def test_builtin_drills_cover_number_range_and_time_categories(code, expected, time_words):
    rounds = [ordinal_round(code, random.Random(seed)) for seed in range(20)]
    assert all(len(round_) == 12 for round_ in rounds)
    questions = [question for round_ in rounds for question in round_]
    assert expected <= {question.solution for question in questions}
    assert {int(question.prompt.split()[0]) for question in questions} == set(range(1, 32))
    assert all(len(set([question.answer, *question.distractors])) == 4 for question in questions)
    time = time_round(code, random.Random(1))
    assert time_words <= {question.answer for question in time}


@pytest.mark.parametrize(("code", "number", "expected"), [
    ("en", 21, "twenty-first"),
    ("en", 125, "one hundred twenty-fifth"),
    ("en", 1000, "one thousandth"),
    ("el", 125, "εκατοστός εικοστός πέμπτος"),
    ("el", 1000, "χιλιοστός"),
])
def test_custom_ordinal_names(code, number, expected):
    question = ordinal_question(code, number, random.Random(1))
    assert question.answer == expected and expected not in question.distractors


async def test_custom_ordinal_accepts_number_and_offers_another(sessionmaker, context):
    prompt = await start_practice(context, PracticeMode.CUSTOM_ORDINAL)
    assert "positive whole number" in screen(prompt)
    error, consumed = await type_answer(context, "0")
    assert consumed and "positive whole number" in error

    question, consumed = await type_answer(context, "125")
    assert consumed and "125 · εκατόν είκοσι πέντε" in question
    current = challenge(context)
    done = await tap(context, kb.CHOOSE, current.card_id, current.correct_option)
    assert "εκατοστός εικοστός πέμπτος" in screen(done)
    assert "🔢 Choose an ordinal number" in buttons(done)
    assert await logs(sessionmaker) == []


async def test_large_custom_ordinal_uses_codex_without_blocking(sessionmaker, context, monkeypatch):
    await start_practice(context, PracticeMode.CUSTOM_ORDINAL)
    monkeypatch.setattr(review.settings, "agent_fallback", True)
    generated = ordinal_from_names("el", 2000, "δύο χιλιάδες", "δισχιλιοστός",
                                   ("χιλιοστός", "τρισχιλιοστός", "τετρακισχιλιοστός"))
    generate = AsyncMock(return_value=generated)
    monkeypatch.setattr(review, "large_ordinal_question", generate)
    context.application = SimpleNamespace(create_task=MagicMock())

    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.text = "2000"
    status = MagicMock(chat_id=TELEGRAM_ID, message_id=900)
    status.edit_text = AsyncMock()
    update.message.reply_text = AsyncMock(return_value=status)
    with pytest.raises(review.ApplicationHandlerStop):
        await review.on_text(update, context)

    generate.assert_not_awaited()
    await context.application.create_task.call_args.args[0]
    generate.assert_awaited_once_with(GREEK, 2000)
    assert generated.prompt in status.edit_text.await_args.args[0]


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


async def test_failed_synthesis_does_not_show_a_silent_dictation_question(sessionmaker, context, monkeypatch):
    await add_words(sessionmaker, "γράφω")
    monkeypatch.setattr(review.audio, "available", lambda language: True)

    async def fail(*args):
        raise review.audio.AudioError("could not synthesize")

    monkeypatch.setattr(review.audio, "speech", fail)

    query = await start_practice(context, PracticeMode.DICTATION)

    assert "Couldn't make the audio" in query.edit_message_text.await_args.args[0]
    assert review.SESSION_KEY not in context.user_data
    context.bot.send_voice.assert_not_awaited()

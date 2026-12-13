"""/vocabulary: browse, search, open, edit, delete."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fsrs
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker
from telegram.ext import ApplicationHandlerStop

from language_learning_bot.bot.handlers import review, words
from language_learning_bot.bot.keyboards import review as review_kb
from language_learning_bot.bot.keyboards import words as kb
from language_learning_bot.db.types import utcnow
from language_learning_bot.models import PartOfSpeech, ReviewCard, Word
from language_learning_bot.models.review import WORD_DIRECTIONS
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.stats import MATURE_DAYS, Stage

TELEGRAM_ID = 3003


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(words, "SessionLocal", maker)
    monkeypatch.setattr(review, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")

    return maker


async def add_word(sessionmaker, lemma: str, translation: str, pos=PartOfSpeech.VERB, forms=None) -> int:
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        word = await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma=lemma,
            part_of_speech=pos, translation=translation, forms=forms or {"present": lemma},
        )
        return word.id


@pytest.fixture
def context():
    return SimpleNamespace(user_data={}, bot_data={}, bot=AsyncMock(), args=[])


async def send_list(context, *args: str) -> MagicMock:
    context.args = list(args)
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()
    await words.list_command(update, context)
    return update.message.reply_text.await_args


async def tap(context, action: str, word_id=None, arg=None) -> MagicMock:
    update = MagicMock()
    update.callback_query.data = kb.callback(action, word_id, arg)
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.message = MagicMock(message_id=600)
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await words.on_callback(update, context)
    return update.callback_query.edit_message_text.await_args


async def send_text(context, text: str) -> tuple[MagicMock | None, bool]:
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.effective_chat.id = TELEGRAM_ID
    update.message.text = text
    update.message.reply_text = AsyncMock()
    try:
        await words.on_text(update, context)
    except ApplicationHandlerStop:
        return update.message.reply_text.await_args, True
    return None, False


def labels(call) -> list[str]:
    keyboard = call.kwargs.get("reply_markup")
    return [b.text for row in keyboard.inline_keyboard for b in row] if keyboard else []


async def test_list_newest_first_with_stage_icons(sessionmaker, context):
    await add_word(sessionmaker, "γράφω", "to write, pen")
    await add_word(sessionmaker, "δρόμος", "road", PartOfSpeech.NOUN,
                   {"gender": "masculine", "nominative_singular": "ο δρόμος"})

    await send_list(context)
    call = await tap(context, kb.SHOW_ALL)

    text = call.args[0]
    assert "📖 <b>Your words</b> (2)" in text
    assert text.index("ο δρόμος") < text.index("γράφω")
    assert "1. 🆕 <b>ο δρόμος</b> — road" in text
    assert "2. 🆕 <b>γράφω</b> — to write" in text
    assert labels(call) == ["1", "2", "🔎 Search", "📁 Folders"]


async def test_folders_follow_review_progress_and_keep_navigation(sessionmaker, context):
    word_id = await add_word(sessionmaker, "γράφω", "to write")
    await add_word(sessionmaker, "τρώω", "to eat")
    async with sessionmaker() as session:
        cards = await session.scalars(select(ReviewCard).where(
            ReviewCard.word_id == word_id, ReviewCard.direction.in_(WORD_DIRECTIONS),
        ))
        for card in cards:
            card.last_review = utcnow()
            card.state = fsrs.State.Review.value
            card.stability = MATURE_DAYS
        await session.commit()

    folders = await send_list(context)
    assert labels(folders) == [
        "🆕 New (1)", "🌱 Learning (0)", "🌿 In review (0)", "🌳 Well known (1)",
        "All words", "🔎 Search",
    ]

    folder = await tap(context, kb.STAGE, arg=Stage.MATURE)
    assert "γράφω" in folder.args[0]
    assert "τρώω" not in folder.args[0]
    await tap(context, kb.OPEN, word_id)
    assert (await tap(context, kb.BACK_TO_LIST)).args == folder.args
    await tap(context, kb.SEARCH)
    results, consumed = await type_search(context, "eat")
    assert consumed and "τρώω" in results.args[0]
    empty = await tap(context, kb.STAGE, arg=Stage.LEARNING)
    assert "No words" in empty.args[0]
    assert "📁 Folders" in labels(empty)
    assert labels(await tap(context, kb.FOLDERS)) == labels(folders)


async def test_folders_distinguish_partially_started_and_young_words(sessionmaker, context):
    learning = await add_word(sessionmaker, "γράφω", "to write")
    young = await add_word(sessionmaker, "τρώω", "to eat")
    async with sessionmaker() as session:
        cards = await session.scalars(select(ReviewCard).where(
            ReviewCard.word_id.in_((learning, young)), ReviewCard.direction.in_(WORD_DIRECTIONS),
        ).order_by(ReviewCard.id))
        started_learning = False
        for card in cards:
            if card.word_id == learning and started_learning:
                continue
            card.last_review = utcnow()
            card.state = fsrs.State.Review.value
            card.stability = MATURE_DAYS if card.word_id == learning else MATURE_DAYS - 1
            started_learning |= card.word_id == learning
        await session.commit()

    folders = await send_list(context)
    assert labels(folders)[1:3] == ["🌱 Learning (1)", "🌿 In review (1)"]
    assert "γράφω" in (await tap(context, kb.STAGE, arg=Stage.LEARNING)).args[0]
    assert "τρώω" in (await tap(context, kb.STAGE, arg=Stage.YOUNG)).args[0]


async def test_pagination(sessionmaker, context):
    for i in range(23):
        await add_word(sessionmaker, f"λέξη{i:02}", f"word {i}")

    await send_list(context)
    call = await tap(context, kb.STAGE, arg=Stage.NEW)
    assert "page 1/3" in call.args[0]
    assert labels(call)[-3:] == ["Next ▶", "🔎 Search", "📁 Folders"]

    call = await tap(context, kb.PAGE, arg=2)
    assert "page 3/3" in call.args[0]
    assert labels(call) == ["1", "2", "3", "◀ Previous", "🔎 Search", "📁 Folders"]


async def test_search_ignores_accents_and_matches_translations(sessionmaker, context):
    await add_word(sessionmaker, "γράφω", "to write")
    await add_word(sessionmaker, "τρώω", "to eat")

    assert "1 found" in (await send_list(context, "γραφ")).args[0]
    assert "τρώω" in (await send_list(context, "eat")).args[0]
    assert "Nothing found" in (await send_list(context, "xyz")).args[0]


async def test_open_word_shows_card_and_schedule(sessionmaker, context):
    word_id = await add_word(sessionmaker, "γράφω", "to write")

    call = await tap(context, kb.OPEN, word_id)

    assert "<b>γράφω</b>" in call.args[0]
    assert "🇬🇷 → 🇬🇧: not started" in call.args[0]
    assert labels(call) == ["✏️ Edit", "🗑 Delete", "↩️ Back to list"]


async def test_edit_saved_word(sessionmaker, context):
    word_id = await add_word(sessionmaker, "γράφω", "to write")

    menu = await tap(context, kb.EDIT, word_id)
    assert labels(menu) == ["Translation", "Present", "Past", "Future", "↩️ Back"]

    await tap(context, kb.FIELD, word_id, "aorist")
    reply, consumed = await send_text(context, "έγραψα")

    assert consumed
    assert "✅ Saved" in reply.args[0]
    assert "past: έγραψα" in reply.args[0]
    async with sessionmaker() as session:
        assert (await session.get(Word, word_id)).forms["aorist"] == "έγραψα"


async def test_edit_present_to_existing_word_is_refused(sessionmaker, context):
    word_id = await add_word(sessionmaker, "γράφω", "to write")
    await add_word(sessionmaker, "τρώω", "to eat")

    await tap(context, kb.FIELD, word_id, "present")
    reply, _ = await send_text(context, "τρώω")

    assert "already in your list" in reply.args[0]
    assert context.user_data[words.EDITING_KEY][0] == word_id  # still waiting for a value


async def test_text_passes_through_without_pending_edit(sessionmaker, context):
    await add_word(sessionmaker, "γράφω", "to write")
    await tap(context, kb.EDIT, word_id=1)  # menu open, no field picked

    assert await send_text(context, "σπίτι") == (None, False)


async def test_delete_with_confirmation(sessionmaker, context):
    word_id = await add_word(sessionmaker, "γράφω", "to write")
    await add_word(sessionmaker, "τρώω", "to eat")

    confirm = await tap(context, kb.DELETE, word_id)
    assert "Delete <b>γράφω</b>?" in confirm.args[0]

    call = await tap(context, kb.CONFIRM_DELETE, word_id)

    assert "🗑 Deleted <b>γράφω</b>." in call.args[0]
    assert "(1)" in call.args[0]
    async with sessionmaker() as session:
        assert await session.get(Word, word_id) is None
        assert len((await session.execute(select(ReviewCard))).scalars().all()) == 3  # the other word's cards


async def test_review_survives_word_deleted_mid_card(sessionmaker, context):
    word_id = await add_word(sessionmaker, "γράφω", "to write")
    await add_word(sessionmaker, "τρώω", "to eat")

    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock(return_value=MagicMock(chat_id=TELEGRAM_ID, message_id=1))
    await review.review_command(update, context)
    presentation_id = context.user_data[review.SESSION_KEY].challenge.presentation_id

    await tap(context, kb.CONFIRM_DELETE, word_id)  # deletes the word on screen (first added)

    query = MagicMock()
    query.callback_query.data = review_kb.callback(review_kb.SHOW, presentation_id)
    query.callback_query.from_user.id = TELEGRAM_ID
    query.callback_query.answer = AsyncMock()
    query.callback_query.edit_message_text = AsyncMock()
    await review.on_callback(query, context)

    text = query.callback_query.edit_message_text.await_args.args[0]
    assert "That word was deleted" in text
    assert "<b>τρώω</b>" in text


async def type_search(context, text: str) -> tuple[MagicMock, bool]:
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.effective_chat.id = TELEGRAM_ID
    update.message.text = text
    update.message.reply_text = AsyncMock()
    try:
        await words.on_text(update, context)
    except ApplicationHandlerStop:
        return update.message.reply_text.await_args, True
    return update.message.reply_text.await_args, False


def button_labels(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


async def test_search_button_then_show_all(sessionmaker, context):
    await add_word(sessionmaker, "γράφω", "to write", forms={"present": "γράφω", "aorist": "έγραψα"})
    await add_word(sessionmaker, "τρώω", "to eat")

    listing = await send_list(context)
    assert "🔎 Search" in button_labels(listing.kwargs["reply_markup"])

    await tap(context, kb.SEARCH)
    results, consumed = await type_search(context, "εγραψα")  # an inflected form, without its accent

    assert consumed
    assert "1 found" in results.args[0]
    assert "γράφω" in results.args[0]
    assert "τρώω" not in results.args[0]
    assert "✖️ Show all" in button_labels(results.kwargs["reply_markup"])

    call = await tap(context, kb.SHOW_ALL)

    assert "(2)" in call.args[0]


async def test_finds_adjective_forms(sessionmaker, context):
    await add_word(
        sessionmaker, "καλός", "good", pos=PartOfSpeech.ADJECTIVE,
        forms={"feminine": {"nom_sg": "καλή"}, "neuter": {"nom_sg": "καλό"}},
    )

    await tap(context, kb.SEARCH)
    results, _ = await type_search(context, "καλή")

    assert "1 found" in results.args[0]


async def test_nothing_found_offers_the_way_back(sessionmaker, context):
    await add_word(sessionmaker, "τρώω", "to eat")

    await tap(context, kb.SEARCH)
    results, _ = await type_search(context, "θάλασσα")

    assert "Nothing found" in results.args[0]
    assert button_labels(results.kwargs["reply_markup"]) == ["🔎 New search", "✖️ Show all"]


async def test_text_is_only_a_search_right_after_the_button(sessionmaker, context):
    await add_word(sessionmaker, "τρώω", "to eat")

    _, consumed = await type_search(context, "new word")
    assert not consumed

    await tap(context, kb.SEARCH)
    await tap(context, kb.BACK_TO_LIST)
    _, consumed = await type_search(context, "new word")
    assert not consumed


async def test_a_quiz_answer_is_not_taken_for_a_search(sessionmaker, context):
    await add_word(sessionmaker, "τρώω", "to eat")

    await tap(context, kb.SEARCH)
    context.user_data[review.SESSION_KEY] = review.ReviewSession()
    _, consumed = await type_search(context, "τρώω")

    assert not consumed
    assert words.SEARCHING_KEY not in context.user_data

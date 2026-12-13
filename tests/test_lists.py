"""/lists: the repository, the list screens, typed words, and review/practice of one list."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import fsrs
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker
from telegram.ext import ApplicationHandlerStop

from language_learning_bot.bot.handlers import bundle, lists, review
from language_learning_bot.bot.handlers.add_word import FALLBACK_KEY, GENERATOR_KEY
from language_learning_bot.bot.keyboards import review as review_kb
from language_learning_bot.config import settings
from language_learning_bot.db.types import utcnow
from language_learning_bot.languages.base import InvalidInput
from language_learning_bot.models import PartOfSpeech, Word
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.word_lists import WordListRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import BundleResponse
from language_learning_bot.services.cards.generator import Lookup
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.review.due import load_queue
from language_learning_bot.services.review.practice import PracticeMode

TELEGRAM_ID = 5005


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    for module in (lists, bundle, review):
        monkeypatch.setattr(module, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")
    return maker


async def the_user(sessionmaker):
    async with sessionmaker() as session:
        return await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)


async def add_words(sessionmaker, *lemmas: str) -> list[int]:
    user = await the_user(sessionmaker)
    ids = []
    async with sessionmaker() as session:
        for lemma in lemmas:
            word = await WordRepository(session).create(
                user_id=user.id, language="el", native_language="en", lemma=lemma,
                part_of_speech=PartOfSpeech.VERB, translation=f"meaning of {lemma}",
            )
            ids.append(word.id)
    return ids


async def make_list(sessionmaker, name: str, word_ids: list[int] = ()):
    user = await the_user(sessionmaker)
    async with sessionmaker() as session:
        repo = WordListRepository(session)
        word_list = await repo.create(user.id, "el", name)
        await repo.add_words(word_list.id, word_ids)
    return word_list


async def list_lemmas(sessionmaker, list_id: int) -> list[str]:
    async with sessionmaker() as session:
        return [word.lemma for word in await WordListRepository(session).words(list_id)]


# --- repository ------------------------------------------------------------------------------

async def test_repository(sessionmaker):
    user = await the_user(sessionmaker)
    grafo, troo, pino = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω")

    async with sessionmaker() as session:
        repo = WordListRepository(session)
        kitchen = await repo.create(user.id, "el", "Kitchen")
        kitchen_id = kitchen.id
        with pytest.raises(IntegrityError):
            await repo.create(user.id, "el", "Kitchen")
        await session.rollback()
        kitchen = await repo.get(kitchen_id, user.id)

        assert (await repo.create_with_free_name(user.id, "el", "Kitchen")).name == "Kitchen (2)"
        assert (await repo.create_with_free_name(user.id, "el", "Kitchen")).name == "Kitchen (3)"
        assert (await repo.create(user.id, "en", "Kitchen")).name == "Kitchen"  # another language

        assert await repo.add_words(kitchen.id, [troo, pino, troo]) == 2
        assert await repo.add_words(kitchen.id, [pino, grafo]) == 1
        counts = {word_list.name: count for word_list, count in await repo.with_counts(user.id, "el")}
        assert counts == {"Kitchen": 3, "Kitchen (2)": 0, "Kitchen (3)": 0}

        await repo.remove_words(kitchen.id, [pino])
        assert await repo.word_ids(kitchen.id) == {troo, grafo}

        await session.delete(await session.get(Word, troo))
        await session.commit()
        assert await repo.word_ids(kitchen.id) == {grafo}  # a deleted word leaves its lists

        await repo.delete(kitchen)
        assert await session.get(Word, grafo) is not None  # deleting a list keeps its words


# --- queue -----------------------------------------------------------------------------------

async def test_list_queue_has_only_its_words_and_no_daily_limit(sessionmaker, monkeypatch):
    monkeypatch.setattr(settings, "new_cards_per_day", 1)
    ids = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω")
    user = await the_user(sessionmaker)

    async with sessionmaker() as session:
        repo = ReviewRepository(session)
        _, everything = await load_queue(repo, user, "el", utcnow())
        cards, queue = await load_queue(repo, user, "el", utcnow(), set(ids[1:3]))

    assert len(everything.cards) == 1
    assert [card.word.lemma for card in queue.cards] == ["τρώω", "πίνω"]
    assert len(cards) == 6  # Other words are fetched separately if a question needs distractors.


# --- Telegram flows --------------------------------------------------------------------------

class FakeGenerator:
    """Knows a few verbs; the "agent" one also knows phrases."""

    def __init__(self, known):
        self.known = known

    async def generate(self, text, language, native, previous=None, feedback=None):
        if text not in self.known:
            raise InvalidInput("Not a Greek word", [])
        lemma = self.known[text]
        return Lookup([CardData(lemma=lemma, part_of_speech=PartOfSpeech.VERB, translation=f"meaning of {lemma}")])


def make_context(fallback=None, source=None) -> SimpleNamespace:
    tasks = []

    def create_task(coroutine, **kwargs):
        task = asyncio.create_task(coroutine)
        tasks.append(task)
        return task

    return SimpleNamespace(
        tasks=tasks,
        application=SimpleNamespace(create_task=create_task),
        user_data={},
        bot_data={
            GENERATOR_KEY: FakeGenerator({"έγραψα": "γράφω", "τρώω": "τρώω", "πίνω": "πίνω"}),
            FALLBACK_KEY: fallback,
            bundle.SOURCE_KEY: source,
        },
        bot=AsyncMock(),
    )


def make_message(message_id: int = 700) -> MagicMock:
    message = MagicMock(message_id=message_id, chat_id=TELEGRAM_ID)
    message.edit_text = AsyncMock()
    message.delete = AsyncMock()
    message.chat.send_action = AsyncMock()
    message.chat.send_message = AsyncMock(return_value=message)
    replies = []

    async def reply(text, **kwargs):
        sent = make_message(message_id + 1 + len(replies))
        sent.text, sent.kwargs = text, kwargs
        replies.append(sent)
        return sent

    message.reply_text = AsyncMock(side_effect=reply)
    message.replies = replies
    return message


async def tap(context, action: str, list_id: int | None = None, arg: int | None = None) -> MagicMock:
    query = MagicMock()
    query.data = lists.LISTS_PREFIX + ":".join(str(part) for part in (action, list_id, arg) if part is not None)
    query.from_user.id = TELEGRAM_ID
    query.message = make_message()
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.edit_message_reply_markup = AsyncMock()
    await lists.on_callback(SimpleNamespace(callback_query=query), context)
    await asyncio.gather(*context.tasks)
    return query


async def send(context, text: str) -> MagicMock:
    """A typed message; returns it, with the bot's replies in .replies."""
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.effective_chat.id = TELEGRAM_ID
    update.message = make_message(800)
    update.message.text = text
    with pytest.raises(ApplicationHandlerStop):
        await lists.on_text(update, context)
    await asyncio.gather(*context.tasks)
    return update.message


def labels(markup) -> list[str]:
    return [button.text for row in markup.inline_keyboard for button in row]


async def test_no_lists_yet(sessionmaker):
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()
    await lists.lists_command(update, make_context())

    reply = update.message.reply_text.await_args
    assert "Group words by topic" in reply.args[0]
    assert labels(reply.kwargs["reply_markup"]) == ["➕ New list"]


async def test_make_a_list_by_hand(sessionmaker):
    await add_words(sessionmaker, "τρώω")  # saved already: goes in the list too
    context = make_context()

    query = await tap(context, lists.NEW)
    assert "What should the new list be called?" in query.edit_message_text.await_args.args[0]

    message = await send(context, "  Food  ")
    choice = message.replies[0]
    assert "List «Food» made" in choice.text
    assert labels(choice.kwargs["reply_markup"]) == ["✍️ Type words", "📚 From my words", "↩️ Back"]

    async with sessionmaker() as session:
        [(food, _)] = await WordListRepository(session).with_counts((await the_user(sessionmaker)).id, "el")
    query = await tap(context, lists.TYPE, food.id)
    assert "Send the words for «Food»" in query.edit_message_text.await_args.args[0]

    message = await send(context, "έγραψα, τρώω\nπίνω\nxyz")
    preview = message.replies[0].edit_text.await_args
    assert preview.args[0].startswith("📦 <b>Food</b> · 3 words")
    assert "✅ 1. <b>γράφω</b>" in preview.args[0]
    assert "✓ 2. <b>τρώω</b>" in preview.args[0]
    assert "Not found, so not in the list: xyz" in message.replies[1].text

    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]
    added = await tap_bundle(context, bundle.ADD, bundle_id)
    assert "The list «Food» has 3 words now" in added.edit_message_text.await_args.args[0]
    assert sorted(await list_lemmas(sessionmaker, food.id)) == ["γράφω", "πίνω", "τρώω"]


async def tap_bundle(context, action: str, bundle_id: str) -> MagicMock:
    query = MagicMock()
    query.data = f"{bundle.BUNDLE_PREFIX}{action}:{bundle_id}"
    query.from_user.id = TELEGRAM_ID
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    await bundle.on_callback(SimpleNamespace(callback_query=query), context)
    return query


async def test_words_all_saved_already_just_fill_the_list(sessionmaker):
    await add_words(sessionmaker, "τρώω", "πίνω")
    word_list = await make_list(sessionmaker, "Food")
    context = make_context()
    await tap(context, lists.TYPE, word_list.id)

    message = await send(context, "τρώω, πίνω")
    preview = message.replies[0].edit_text.await_args
    assert labels(preview.kwargs["reply_markup"]) == ["📂 Add to the list", "✖️ Cancel"]

    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]
    await tap_bundle(context, bundle.ADD, bundle_id)
    assert await list_lemmas(sessionmaker, word_list.id) == ["τρώω", "πίνω"]


async def test_phrases_and_unknown_words_go_to_the_ai(sessionmaker):
    context = make_context(fallback=FakeGenerator({"κάνω μπάνιο": "κάνω μπάνιο"}))
    word_list = await make_list(sessionmaker, "Home")
    await tap(context, lists.TYPE, word_list.id)

    message = await send(context, "κάνω μπάνιο")

    assert "<b>κάνω μπάνιο</b>" in message.replies[0].edit_text.await_args.args[0]


async def test_name_taken_and_too_long(sessionmaker):
    await make_list(sessionmaker, "Food")
    context = make_context()
    await tap(context, lists.NEW)

    message = await send(context, "Food")
    assert "You have a list called «Food» already" in message.replies[0].text
    message = await send(context, "x" * 61)
    assert "1 to 60 characters" in message.replies[0].text
    message = await send(context, "Drinks")
    assert "List «Drinks» made" in message.replies[0].text


async def test_list_screen_rename_and_delete(sessionmaker):
    ids = await add_words(sessionmaker, "γράφω", "τρώω")
    word_list = await make_list(sessionmaker, "Verbs", ids)
    context = make_context()

    query = await tap(context, lists.OPEN, word_list.id)
    screen, markup = query.edit_message_text.await_args.args[0], query.edit_message_text.await_args.kwargs["reply_markup"]
    assert screen == "📂 <b>Verbs</b>\n2 words · 2 to review now"
    assert labels(markup)[:2] == ["🔁 Review · 2", "🏋️ Practice"]

    await tap(context, lists.RENAME, word_list.id)
    message = await send(context, "Old verbs")
    assert message.replies[0].text.startswith("📂 <b>Old verbs</b>")

    query = await tap(context, lists.DELETE, word_list.id)
    assert "Delete the list «Old verbs»?" in query.edit_message_text.await_args.args[0]
    query = await tap(context, lists.DELETE_SURE, word_list.id)
    assert "Deleted «Old verbs»" in query.edit_message_text.await_args.args[0]

    query = await tap(context, lists.OPEN, word_list.id)
    query.answer.assert_awaited_with("This list doesn't exist any more.", show_alert=True)
    async with sessionmaker() as session:
        assert len((await session.execute(select(Word))).scalars().all()) == 2


async def test_take_words_out(sessionmaker):
    ids = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω")
    word_list = await make_list(sessionmaker, "Verbs", ids)
    context = make_context()

    query = await tap(context, lists.WORDS, word_list.id)
    words_message = query.message.replies[0]
    assert "1. <b>γράφω</b> — meaning of γράφω\n2. <b>τρώω</b>" in words_message.text

    await tap(context, lists.REMOVE, word_list.id)
    message = await send(context, "1 and 3, 9")
    assert "Took out 2" in message.replies[0].text
    assert await list_lemmas(sessionmaker, word_list.id) == ["τρώω"]


async def test_more_like_this(sessionmaker):
    ids = await add_words(sessionmaker, "τρώω")
    word_list = await make_list(sessionmaker, "Food", ids)
    source = SimpleNamespace(calls=[])

    async def word_list_of(topic, size, language, native, avoid=()):
        source.calls.append((topic, size, list(avoid)))
        return BundleResponse.model_validate({"title": "x", "words": [
            {"word": "πίνω", "part_of_speech": "verb", "translation": "to drink", "example": None},
        ]})

    source.word_list = word_list_of
    context = make_context(source=source)

    query = await tap(context, lists.MORE, word_list.id)

    topic, size, avoid = source.calls[0]
    assert "«Food»" in topic and "τρώω" in topic and avoid == ["τρώω"]
    status = query.message.replies[0]
    assert "✅ 1. <b>πίνω</b>" in status.edit_text.await_args.args[0]
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]
    await tap_bundle(context, bundle.ADD, bundle_id)
    assert await list_lemmas(sessionmaker, word_list.id) == ["τρώω", "πίνω"]


async def test_more_like_this_needs_the_ai(sessionmaker):
    word_list = await make_list(sessionmaker, "Food")

    query = await tap(make_context(), lists.MORE, word_list.id)

    assert "AI" in query.answer.await_args.args[0]


# --- review and practice of a list -------------------------------------------------------------

async def test_review_a_list(sessionmaker, monkeypatch):
    monkeypatch.setattr(settings, "new_cards_per_day", 1)
    ids = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω")
    word_list = await make_list(sessionmaker, "Two", ids[1:])
    context = make_context()

    query = await tap(context, lists.REVIEW, word_list.id)

    first = query.message.replies[0].text
    assert "τρώω" in first and "2 left · 📂 Two" in first
    session = context.user_data[review.SESSION_KEY]
    assert session.list_id == word_list.id

    presentation_id = session.challenge.presentation_id
    review_query = MagicMock()
    review_query.data = review_kb.callback(review_kb.SHOW, presentation_id)
    review_query.from_user.id = TELEGRAM_ID
    review_query.answer = AsyncMock()
    review_query.edit_message_text = AsyncMock()
    await review.on_callback(SimpleNamespace(callback_query=review_query), context)

    review_query.data = review_kb.callback(review_kb.RATE, session.challenge.presentation_id, fsrs.Rating.Easy)
    await review.on_callback(SimpleNamespace(callback_query=review_query), context)

    second = review_query.edit_message_text.await_args.args[0]
    assert "πίνω" in second and "1 left · 📂 Two" in second  # past the daily limit of 1


async def test_next_batch_stays_in_the_list(sessionmaker, monkeypatch):
    monkeypatch.setattr(settings, "review_session_size", 1)
    ids = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω")
    word_list = await make_list(sessionmaker, "Two", ids[1:])
    context = make_context()
    await tap(context, lists.REVIEW, word_list.id)

    presentation_id = context.user_data[review.SESSION_KEY].challenge.presentation_id
    query = MagicMock()
    query.data = review_kb.callback(review_kb.SKIP, presentation_id)
    query.from_user.id = TELEGRAM_ID
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    await review.on_callback(SimpleNamespace(callback_query=query), context)

    more = query.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
    assert more.callback_data == review_kb.callback(review_kb.MORE, word_list.id)

    query.data = more.callback_data
    await review.on_callback(SimpleNamespace(callback_query=query), context)
    assert "πίνω" in query.edit_message_text.await_args.args[0]
    assert context.user_data[review.SESSION_KEY].list_id == word_list.id


async def test_practice_a_list(sessionmaker):
    ids = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω", "τρέχω")
    word_list = await make_list(sessionmaker, "Two", ids[:2])
    context = make_context()

    query = await tap(context, lists.PRACTICE, word_list.id)
    menu = query.message.replies[0]
    assert menu.text.startswith("📂 <b>Two</b>")
    data = menu.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
    assert data == f"{review_kb.PRACTICE_PREFIX}{PracticeMode.MIXED.value}:{word_list.id}"

    practice_query = MagicMock()
    practice_query.data = f"{review_kb.PRACTICE_PREFIX}{PracticeMode.TYPING.value}:{word_list.id}"
    practice_query.from_user.id = TELEGRAM_ID
    practice_query.answer = AsyncMock()
    practice_query.edit_message_text = AsyncMock()
    await review.on_practice_callback(SimpleNamespace(callback_query=practice_query), context)

    practice = context.user_data[review.SESSION_KEY].practice
    async with sessionmaker() as session:
        asked = {(await ReviewRepository(session).get(card_id, (await the_user(sessionmaker)).id)).word_id
                 for card_id, _ in practice.items}
    assert practice.total == 2
    assert asked <= set(ids[:2])
    assert "📂 Two" in practice_query.edit_message_text.await_args.args[0]


async def test_empty_list_cannot_be_practised(sessionmaker):
    await add_words(sessionmaker, "γράφω")
    word_list = await make_list(sessionmaker, "Empty")
    query = MagicMock()
    query.data = f"{review_kb.PRACTICE_PREFIX}{PracticeMode.MIXED.value}:{word_list.id}"
    query.from_user.id = TELEGRAM_ID
    query.answer = AsyncMock()
    await review.on_practice_callback(SimpleNamespace(callback_query=query), make_context())

    query.answer.assert_awaited_with("This list has no words yet.", show_alert=True)


# --- picking saved words -------------------------------------------------------------------------

def screen_of(query) -> tuple[str, list[str]]:
    call = query.edit_message_text.await_args
    return call.args[0], labels(call.kwargs["reply_markup"])


async def test_add_words_asks_how(sessionmaker):
    word_list = await make_list(sessionmaker, "Food")

    query = await tap(make_context(), lists.ADD, word_list.id)

    text, buttons = screen_of(query)
    assert "How would you like to fill «Food»?" in text
    assert buttons == ["✍️ Type words", "📚 From my words", "↩️ Back"]


async def test_pick_from_saved_words(sessionmaker, monkeypatch):
    monkeypatch.setattr(lists, "PICK_PAGE_SIZE", 2)
    grafo, troo, pino, paizo = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω", "παίζω")
    word_list = await make_list(sessionmaker, "Food", [grafo])
    context = make_context()

    query = await tap(context, lists.PICK, word_list.id)
    text, buttons = screen_of(query)
    # Newest first, without the word in the list already
    assert "⬜ 1. <b>παίζω</b> — meaning of παίζω\n⬜ 2. <b>πίνω</b>" in text
    assert "γράφω" not in text
    assert buttons == ["1", "2", "◀️", "1 / 2", "▶️", "🔎 Search", "➕ Add 0", "Cancel"]

    query = await tap(context, lists.PICK_TOGGLE, word_list.id, pino)
    assert "✅ 2. <b>πίνω</b>" in screen_of(query)[0]
    query = await tap(context, lists.PICK_PAGE, word_list.id, 1)
    assert "⬜ 3. <b>τρώω</b>" in screen_of(query)[0]
    await tap(context, lists.PICK_TOGGLE, word_list.id, troo)

    query = await tap(context, lists.PICK_ADD, word_list.id)
    text, _ = screen_of(query)
    assert text.startswith("<i>📂 Added 2 to the list.</i>")
    assert await list_lemmas(sessionmaker, word_list.id) == ["γράφω", "πίνω", "τρώω"]
    assert lists.PICKER_KEY not in context.user_data


async def test_search_keeps_the_ticks(sessionmaker):
    grafo, troo, pino = await add_words(sessionmaker, "γράφω", "τρώω", "πίνω")
    word_list = await make_list(sessionmaker, "Food")
    context = make_context()
    await tap(context, lists.PICK, word_list.id)
    await tap(context, lists.PICK_TOGGLE, word_list.id, grafo)

    query = await tap(context, lists.PICK_SEARCH, word_list.id)
    assert "Send a word or part of it" in query.message.replies[0].text

    message = await send(context, "ΤΡΩ")  # any case, no accents
    result = message.replies[0]
    assert "🔎 <i>ΤΡΩ</i>" in result.text
    assert "⬜ 1. <b>τρώω</b>" in result.text and "πίνω" not in result.text
    assert "➕ Add 1" in labels(result.kwargs["reply_markup"])

    message = await send_none(context, "zzz")
    await tap(context, lists.PICK_SEARCH, word_list.id)
    message = await send(context, "zzz")
    assert "No words match" in message.replies[0].text

    query = await tap(context, lists.PICK_ALL, word_list.id)
    text, buttons = screen_of(query)
    assert "✅ 3. <b>γράφω</b>" in text and "✖️ Show all" not in buttons


async def send_none(context, text: str) -> None:
    """A typed message nothing in /lists is waiting for: it passes through."""
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.text = text
    await lists.on_text(update, context)


async def test_nothing_to_pick(sessionmaker):
    ids = await add_words(sessionmaker, "γράφω")
    word_list = await make_list(sessionmaker, "Food", ids)

    query = await tap(make_context(), lists.PICK, word_list.id)

    query.answer.assert_awaited_with("All your words are in this list already.", show_alert=True)


async def test_stale_picker(sessionmaker):
    ids = await add_words(sessionmaker, "γράφω")
    word_list = await make_list(sessionmaker, "Food")

    query = await tap(make_context(), lists.PICK_TOGGLE, word_list.id, ids[0])

    assert "out of date" in query.answer.await_args.args[0]


async def test_list_generation_releases_the_update_while_ai_is_pending(sessionmaker):
    word_list = await make_list(sessionmaker, "Food")
    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return BundleResponse(title="Food", words=[])

    context = make_context(source=SimpleNamespace(word_list=delayed))
    query = MagicMock()
    query.data = f"{lists.LISTS_PREFIX}{lists.MORE}:{word_list.id}"
    query.from_user.id = TELEGRAM_ID
    query.message = make_message()
    query.answer = AsyncMock()
    update = SimpleNamespace(callback_query=query)

    try:
        await asyncio.wait_for(lists.on_callback(update, context), timeout=1)
        await asyncio.wait_for(started.wait(), timeout=1)
        await lists.on_callback(update, context)
        assert len(context.tasks) == 1
        assert query.answer.await_args.kwargs["show_alert"]
    finally:
        release.set()
        await asyncio.gather(*context.tasks)

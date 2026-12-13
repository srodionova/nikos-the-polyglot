import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl
import pytest
import xlwt
from sqlalchemy.ext.asyncio import async_sessionmaker
from telegram import Update

from language_learning_bot.bot.handlers import bundle, stats, suggest
from language_learning_bot.bot.updates import LearnerUpdateProcessor
from language_learning_bot.i18n import set_language
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import BundleResponse
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.generator import DictionaryCardGenerator
from language_learning_bot.services.dictionary.levels import (
    LevelList,
    LevelWord,
    from_frequency,
    read_greek_kelly,
    read_kelly,
    write_levels,
)
from language_learning_bot.services.dictionary.store import Match

TELEGRAM_ID = 4004


def test_reads_kelly_rows(tmp_path):
    book = xlwt.Workbook()
    sheet = book.add_sheet("words")
    rows = [
        ("ID number", "Word", "Part of Speech", "CEFR", "Points"),
        (1, "go", "Verb", "“A1”", 6),
        (2, "shock", "noun", "“C1”", 2),
        (3, "of", "Preposition", "“A1”", 6),
        (4, "junk", "Noun", "", 0),
    ]
    for row, values in enumerate(rows):
        for column, value in enumerate(values):
            sheet.write(row, column, value)
    path = tmp_path / "kelly.xls"
    book.save(path)

    assert read_kelly(path) == [
        LevelWord("A1", "go", PartOfSpeech.VERB),
        LevelWord("C1", "shock", PartOfSpeech.NOUN),
        LevelWord("A1", "of", PartOfSpeech.OTHER),
    ]


def test_reads_greek_kelly_most_frequent_first_with_a_known_variant(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["ID", "Frequency", "‰", "CEF level", "Lemma", "MWE", "Part of speech", "Translation"])
    sheet.append([None, 0, 0, "C2", "σπάνιος", None, "Επίθετο", None])
    sheet.append([20, 900, 0.1, "A1", "αβγό, τρώω", None, "Ρήμα", None])
    sheet.append([10, 990, 0.2, "A1", None, "στο μεταξύ", "Επίρρημα", None])
    sheet.append([30, 800, 0.1, None, "χωρίς επίπεδο", None, "Ουσιαστικό", None])
    path = tmp_path / "kelly.xlsx"
    book.save(path)

    assert read_greek_kelly(path, FakeStore()) == [
        LevelWord("A1", "στο μεταξύ", PartOfSpeech.ADVERB),
        LevelWord("A1", "τρώω", PartOfSpeech.VERB),  # the variant the dictionary has
        LevelWord("C2", "σπάνιος", PartOfSpeech.ADJECTIVE),
    ]


class FakeStore:
    CARDS = {
        "γράφω": "γράφω", "έγραψα": "γράφω", "τρώω": "τρώω", "Μαρία": "Μαρία",
    }

    def lookup(self, text, limit=5):
        if text not in self.CARDS:
            return []
        lemma = self.CARDS[text]
        card = CardData(lemma=lemma, part_of_speech=PartOfSpeech.VERB, translation=f"meaning of {lemma}")
        return [Match(card, text, None, text == lemma)]


def test_frequency_counts_forms_per_word_and_skips_names(tmp_path):
    path = tmp_path / "frequency.txt"
    path.write_text("τρώω 100\nγράφω 60\nέγραψα 50\nΜαρία 500\nάγνωστο 900\n", encoding="utf-8")

    words = from_frequency(path, FakeStore())

    assert [word.lemma for word in words] == ["γράφω", "τρώω"]  # 110 uses against 100
    assert {word.level for word in words} == {"A1"}


def test_level_list_round_trip(tmp_path):
    path = tmp_path / "levels.tsv"
    write_levels([LevelWord("A1", "go", PartOfSpeech.VERB), LevelWord("B1", "give up", PartOfSpeech.OTHER)], path)

    assert LevelList(path).words("B1") == [LevelWord("B1", "give up", PartOfSpeech.OTHER)]


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(suggest, "SessionLocal", maker)
    monkeypatch.setattr(bundle, "SessionLocal", maker)
    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")
        await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma="τρώω",
            part_of_speech=PartOfSpeech.VERB, translation="to eat",
        )
    return maker


def make_context(levels) -> SimpleNamespace:
    generator = DictionaryCardGenerator({"el": FakeStore()})
    tasks = []

    def create_task(coroutine, *, update):
        task = asyncio.create_task(coroutine)
        tasks.append(task)
        return task

    return SimpleNamespace(
        user_data={},
        bot_data={suggest.LEVELS_KEY: levels, suggest.GENERATOR_KEY: generator},
        application=SimpleNamespace(create_task=create_task),
        tasks=tasks,
    )


def level_update(level: str) -> Update:
    message = MagicMock()
    message.edit_text = AsyncMock()
    message.chat.send_action = AsyncMock()
    query = MagicMock(data=suggest.SUGGEST_PREFIX + level, message=message)
    query.from_user.id = TELEGRAM_ID
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    return Update(1, callback_query=query)


async def tap_level(context, level: str) -> MagicMock:
    update = level_update(level)
    await suggest.on_callback(update, context)
    await asyncio.gather(*context.tasks)
    return update.callback_query


@pytest.fixture
def levels(tmp_path):
    path = tmp_path / "levels.tsv"
    write_levels([LevelWord("A1", "τρώω", PartOfSpeech.VERB), LevelWord("A1", "γράφω", PartOfSpeech.VERB)], path)
    return {"el": LevelList(path)}


async def test_offers_words_not_in_the_list_with_add_button(sessionmaker, levels):
    context = make_context(levels)

    query = await tap_level(context, "A1")

    preview = query.message.edit_text.await_args
    assert "γράφω" in preview.args[0]
    assert "τρώω" not in preview.args[0]  # already saved
    keyboard = preview.kwargs["reply_markup"]
    assert keyboard.inline_keyboard[0][0].text == "1"
    assert "✅ 1. <b>γράφω</b>" in preview.args[0]
    assert keyboard.inline_keyboard[-1][0].text == "➕ Add 1"


async def test_level_finished(sessionmaker, levels):
    query = await tap_level(make_context(levels), "B1")

    assert "every B1 word" in query.edit_message_text.await_args.args[0]


async def test_missing_list_says_how_to_build_it(sessionmaker):
    query = await tap_level(make_context({}), "A1")

    assert "uv run import-dictionary el" in query.edit_message_text.await_args.args[0]


async def test_in_the_learners_language(sessionmaker, levels):
    set_language("ru")
    try:
        update = MagicMock()
        update.effective_user.id = TELEGRAM_ID
        update.message.reply_text = AsyncMock()
        await suggest.suggest_command(update, make_context(levels))
        assert "Для какого уровня" in update.message.reply_text.await_args.args[0]
        assert "греческий" in update.message.reply_text.await_args.args[0]

        query = await tap_level(make_context(levels), "A1")
        preview = query.message.edit_text.await_args
        assert preview.args[0].startswith("📦 <b>греческий, A1</b> · слов: 1")
        assert preview.kwargs["reply_markup"].inline_keyboard[-1][0].text == "➕ Добавить: 1"

        query = await tap_level(make_context(levels), "B1")
        assert "уровня B1" in query.edit_message_text.await_args.args[0]
    finally:
        set_language(None)


PHRASES = BundleResponse.model_validate({"title": "whatever", "words": [
    {"word": "κάνω μπάνιο", "part_of_speech": "verb", "translation": "to have a bath", "example": None},
    {"word": "παίρνω μέρος", "part_of_speech": "verb", "translation": "to take part", "example": None},
    {"word": "βρέχει καρεκλοπόδαρα", "part_of_speech": "other", "translation": "it's raining cats and dogs",
     "example": None, "literal_meaning": "it's raining chair legs"},
]})


class FakeSource:
    def __init__(self, response=None, error=False):
        self.response = response
        self.error = error
        self.calls = []

    async def word_list(self, topic, size, language, native, avoid=()):
        self.calls.append((topic, size))
        self.avoided = list(avoid)
        if self.error:
            raise CardGenerationError("timed out")
        return self.response


async def test_phrases_for_a_level(sessionmaker, levels):
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma="παίρνω μέρος",
            part_of_speech=PartOfSpeech.VERB, translation="to take part",
        )
    source = FakeSource(PHRASES)
    context = make_context(levels)
    context.bot_data[bundle.SOURCE_KEY] = source

    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()
    await suggest.suggest_command(update, context)
    keyboard = update.message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert keyboard[-1][0].text == "🗣 Phrases and idioms"

    query = await tap_level(context, suggest.PHRASES)
    levels_keyboard = query.edit_message_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert levels_keyboard[0][0].callback_data == "suggest:phrases:A1"

    query = await tap_level(context, "phrases:B1")

    topic, size, *_ = source.calls[0]
    assert "B1" in topic and size == suggest.SUGGESTION_SIZE
    assert source.avoided == ["παίρνω μέρος"]  # saved phrases, not single words like τρώω
    preview = query.message.edit_text.await_args.args[0]
    assert preview.startswith("📦 <b>Greek B1: phrases</b>")
    assert "✅ 1. <b>κάνω μπάνιο</b>" in preview
    assert "✓ 2. <b>παίρνω μέρος</b>" in preview  # already saved
    assert "✅ 3. <b>βρέχει καρεκλοπόδαρα</b>" in preview


async def test_no_phrases_button_without_the_ai(sessionmaker, levels):
    update = MagicMock()
    update.effective_user.id = TELEGRAM_ID
    update.message.reply_text = AsyncMock()
    await suggest.suggest_command(update, make_context(levels))

    keyboard = update.message.reply_text.await_args.kwargs["reply_markup"].inline_keyboard
    assert all(button.text != "🗣 Phrases and idioms" for row in keyboard for button in row)


async def test_phrase_suggestions_fail(sessionmaker, levels):
    context = make_context(levels)
    context.bot_data[bundle.SOURCE_KEY] = FakeSource(error=True)

    query = await tap_level(context, "phrases:A2")

    assert "Couldn't make the list" in query.edit_message_text.await_args.args[0]


async def test_phrase_generation_releases_the_update_slot_for_stats(sessionmaker, levels, monkeypatch):
    monkeypatch.setattr(stats, "SessionLocal", sessionmaker)
    other_learner = TELEGRAM_ID + 1
    async with sessionmaker() as session:
        users = UserRepository(session)
        user = await users.create(other_learner, "other", "Other learner")
        await users.update(user, study_language="el", native_language="en")
        await WordRepository(session).create(
            user_id=user.id, language="el", native_language="en", lemma="γράφω",
            part_of_speech=PartOfSpeech.VERB, translation="to write",
        )

    started, release = asyncio.Event(), asyncio.Event()

    async def delayed(*args):
        started.set()
        await release.wait()
        return PHRASES

    context = make_context(levels)
    context.bot_data[bundle.SOURCE_KEY] = SimpleNamespace(word_list=AsyncMock(side_effect=delayed))
    processor = LearnerUpdateProcessor(1)
    phrase_update = level_update("phrases:B1")
    phrase_task = asyncio.create_task(
        processor.process_update(phrase_update, suggest.on_callback(phrase_update, context)),
    )
    stats_task = None
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        stats_message = MagicMock()
        stats_message.from_user.id = other_learner
        stats_message.reply_text = AsyncMock()
        stats_update = Update(2, message=stats_message)
        stats_task = asyncio.create_task(
            processor.process_update(stats_update, stats.stats_command(stats_update, context)),
        )
        await asyncio.wait_for(asyncio.shield(stats_task), timeout=1)
        assert "/review" in stats_message.reply_text.await_args.args[0]
        assert not context.tasks[0].done()

        duplicate = level_update("phrases:B2")
        await processor.process_update(duplicate, suggest.on_callback(duplicate, context))
        assert duplicate.callback_query.answer.await_args.kwargs["show_alert"]
        context.bot_data[bundle.SOURCE_KEY].word_list.assert_awaited_once()
    finally:
        release.set()
        await phrase_task
        if stats_task is not None:
            await stats_task
        await asyncio.gather(*context.tasks)

    assert "Greek B1: phrases" in phrase_update.callback_query.message.edit_text.await_args.args[0]

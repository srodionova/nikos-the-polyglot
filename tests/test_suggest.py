from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import openpyxl
import pytest
import xlwt
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.bot.handlers import bundle, suggest
from language_learning_bot.i18n import set_language
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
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
        card = CardData(lemma=lemma, part_of_speech=PartOfSpeech.VERB, translation=f"meaning of {lemma}", notes="x")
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
    return SimpleNamespace(
        user_data={},
        bot_data={suggest.LEVELS_KEY: levels, suggest.GENERATOR_KEY: generator},
    )


async def tap_level(context, level: str) -> MagicMock:
    message = MagicMock()
    message.edit_text = AsyncMock()
    update = MagicMock()
    update.callback_query.data = suggest.SUGGEST_PREFIX + level
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.message = message
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = AsyncMock()
    await suggest.on_callback(update, context)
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
    assert keyboard.inline_keyboard[0][0].text == "➕ Add 1 new"
    [pending] = context.user_data[bundle.BUNDLES_KEY].values()
    assert pending[0].notes is None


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
        assert preview.kwargs["reply_markup"].inline_keyboard[0][0].text == "➕ Добавить новые: 1"

        query = await tap_level(make_context(levels), "B1")
        assert "уровня B1" in query.edit_message_text.await_args.args[0]
    finally:
        set_language(None)

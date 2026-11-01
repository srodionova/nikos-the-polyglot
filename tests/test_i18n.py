import re
import string
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot import i18n
from language_learning_bot.bot import app
from language_learning_bot.bot.handlers import review
from language_learning_bot.bot.keyboards import review as review_kb
from language_learning_bot.bot.keyboards import words as words_kb
from language_learning_bot.i18n import LOCALES, in_every_language, set_language, t
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository

ENGLISH = LOCALES["en"]


@pytest.fixture(autouse=True)
def reset_language():
    yield
    set_language(None)


def placeholders(value) -> set[str]:
    texts = value if isinstance(value, list) else [value]
    return {name for text in texts for _, name, _, _ in string.Formatter().parse(text) if name}


@pytest.mark.parametrize("code", sorted(set(LOCALES) - {"en"}))
def test_every_language_has_every_text_with_the_same_placeholders(code):
    locale = LOCALES[code]

    assert set(locale) == set(ENGLISH)
    for key, value in ENGLISH.items():
        assert placeholders(locale[key]) == placeholders(value), key


@pytest.mark.parametrize("code", sorted(LOCALES))
def test_every_language_names_every_language(code):
    for name in [*STUDY_LANGUAGES, *NATIVE_LANGUAGES]:
        assert f"language.{name}" in LOCALES[code]


def test_native_languages_come_from_the_locale_files():
    assert list(NATIVE_LANGUAGES) == sorted(LOCALES)
    assert NATIVE_LANGUAGES["ru"].label == "🇷🇺 Russian"


def test_a_new_locale_file_is_all_it_takes(monkeypatch):
    spanish = {**ENGLISH, "_name": "Spanish", "_flag": "🇪🇸", "button.stop": "⏹ Parar"}
    monkeypatch.setitem(LOCALES, "es", spanish)

    set_language("es")

    assert t("button.stop") == "⏹ Parar"
    assert "Hi! 👋" in in_every_language("onboarding.choose_native_first")


def test_a_missing_text_falls_back_to_english(monkeypatch):
    monkeypatch.setitem(LOCALES, "es", {"_name": "Spanish", "_flag": "🇪🇸"})
    set_language("es")

    assert t("button.stop") == "⏹ Stop"


def test_unknown_language_is_english():
    set_language("xx")

    assert t("button.stop") == "⏹ Stop"


def labels(keyboard) -> list[str]:
    return [button.text for row in keyboard.inline_keyboard for button in row]


def test_keyboards_follow_the_learners_language():
    assert "🔎 Search" in labels(words_kb.list_keyboard([1], 0, 1))

    set_language("ru")

    assert "🔎 Поиск" in labels(words_kb.list_keyboard([1], 0, 1))
    assert labels(review_kb.practice_menu_keyboard())[0] == "🔀 Вперемешку"


def test_no_button_is_left_hard_coded():
    root = Path(i18n.__file__).parent / "bot"
    literal = re.compile(r"""InlineKeyboardButton\(\s*f?["'][^"']*[A-Za-zА-Яа-я]""")
    for path in [*root.glob("keyboards/*.py"), *root.glob("handlers/*.py")]:
        code = re.sub(r"\{[^}]*\}", "", path.read_text(encoding="utf-8"))  # f-string values aren't text
        assert not literal.search(code), path


async def test_language_is_set_from_the_learner(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(app, "SessionLocal", maker)
    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(7, "tester", "Test")
        await repo.update(user, study_language="en", native_language="ru")

    update = MagicMock()
    update.effective_user.id = 7
    await app._set_language(update, None)
    assert t("button.stop") == "⏹ Стоп"

    update.effective_user.id = 8  # not known yet
    await app._set_language(update, None)
    assert t("button.stop") == "⏹ Stop"


LATIN_WORD = re.compile(r"[A-Za-z]{3,}")


def test_russian_texts_are_russian_apart_from_commands_and_examples():
    for key, value in LOCALES["ru"].items():
        for text in value if isinstance(value, list) else [value]:
            bare = re.sub(r"<code>.*?</code>|Europe/Athens|uv run import-dictionary|AGENT_FALLBACK=false", "", text)
            bare = re.sub(r"\{[^}]*\}|</?\w+>|/\w+|UTC", "", bare)
            if not key.startswith("_"):
                assert not LATIN_WORD.search(bare), (key, text)


async def test_a_review_in_russian(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(review, "SessionLocal", maker)
    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(9, "tester", "Test")
        await repo.update(user, study_language="en", native_language="ru")
        await WordRepository(session).create(
            user_id=user.id, language="en", native_language="ru", lemma="go",
            part_of_speech=PartOfSpeech.VERB, translation="идти", forms={"past": "went"},
        )

    set_language("ru")
    context = SimpleNamespace(user_data={}, bot_data={}, bot=AsyncMock())
    update = MagicMock()
    update.effective_user.id = 9
    update.message.reply_text = AsyncMock(return_value=MagicMock(chat_id=9, message_id=1))
    await review.review_command(update, context)

    screen = update.message.reply_text.await_args
    assert "глагол" in screen.args[0]
    assert "Знаете это слово?" in screen.args[0]
    assert "осталось: 1" in screen.args[0]
    assert labels(screen.kwargs["reply_markup"])[:3] == ["😎 Точно знаю", "🤔 Возможно", "🤷 Не знаю"]
    assert "дн" in labels(screen.kwargs["reply_markup"])[3]


async def test_a_reminder_uses_the_learners_language_not_the_current_one():
    assert t("reminders.due_many", ui="ru", language=t("language.el", ui="ru"), count=3) == (
        "📚 Пора повторить карточки (греческий): 3. /review"
    )

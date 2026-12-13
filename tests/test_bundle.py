"""/bundle end to end, with a fake word-list source and mocked Telegram objects."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.config import settings
from language_learning_bot.bot.handlers import bundle
from language_learning_bot.i18n import set_language
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.word_lists import WordListRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.bundles import BundleResponse, build_bundle, bundle_size
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData, Example
from language_learning_bot.services.dictionary.store import Match

TELEGRAM_ID = 2002

RESPONSE = BundleResponse.model_validate({
    "title": "Сленг",
    "words": [
        {"word": "lit", "part_of_speech": "adjective", "translation": "офигенный",
         "example": {"text": "The party was lit.", "translation": "Вечеринка была огонь.", "word_form": "lit"}},
        {"word": "bro", "part_of_speech": "noun", "translation": "братан", "example": None},
        {"word": "chill", "part_of_speech": "verb", "translation": "отдыхать", "example": None},
        {"word": "bro", "part_of_speech": "noun", "translation": "бро", "example": None},  # duplicate
    ],
})

DICTIONARY_LIT = CardData(
    lemma="lit", part_of_speech=PartOfSpeech.ADJECTIVE, translation="освещённый", forms={"ipa": "/lɪt/"},
    examples=[Example(text="He walked down the lit corridor.", translation="", word_form="lit")],
)


class FakeStore:
    def lookup(self, text, limit=5):
        if text == "lit":
            return [Match(DICTIONARY_LIT, "lit", None, True)]
        return []


class FakeSource:
    def __init__(self, response=RESPONSE, error=False):
        self.response = response
        self.error = error
        self.calls = []

    async def word_list(self, topic, size, language, native, avoid=()):
        self.calls.append((topic, size, language.code, native.code))
        self.avoided = list(avoid)
        if self.error:
            raise CardGenerationError("timed out")
        return self.response


@pytest.mark.parametrize(("topic", "size"), [
    ("top 50 slang words", 50),
    ("kitchen", 30),
    ("top 1000 verbs", 100),
    ("3 colors", 5),
])
def test_bundle_size(topic, size):
    assert bundle_size(topic) == size


def test_idioms_keep_their_literal_meaning():
    response = BundleResponse.model_validate({"title": "Idioms", "words": [
        {"word": "lit", "part_of_speech": "adjective", "translation": "офигенный", "example": None,
         "literal_meaning": "зажжённый"},
        {"word": "spill the beans", "part_of_speech": "other", "translation": "проболтаться", "example": None,
         "literal_meaning": "рассыпать бобы"},
    ]})

    lit, beans = build_bundle(response, FakeStore()).cards

    assert lit.forms == {"ipa": "/lɪt/", "literal": "зажжённый"}
    assert DICTIONARY_LIT.forms == {"ipa": "/lɪt/"}  # the dictionary's card is left alone
    assert beans.forms == {"literal": "рассыпать бобы"}


def test_bundle_uses_the_topic_translation_and_dictionary_forms():
    result = build_bundle(RESPONSE, FakeStore())

    assert [card.lemma for card in result.cards] == ["lit", "bro", "chill"]  # duplicate dropped
    lit = result.cards[0]
    assert lit.translation == "офигенный"  # the slang meaning, not the dictionary's "освещённый"
    assert lit.forms == {"ipa": "/lɪt/"}
    assert [example.text for example in lit.examples] == ["The party was lit."]  # not the dictionary's "lit corridor"
    assert result.cards[1].forms == {}  # not in the dictionary: the AI's word as is


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "codex")
    monkeypatch.setattr(settings, "ai_allowed_user_ids", frozenset({TELEGRAM_ID}))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(bundle, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="en", native_language="ru")
        await WordRepository(session).create(
            user_id=user.id, language="en", native_language="ru",
            lemma="chill", part_of_speech=PartOfSpeech.VERB, translation="расслабляться",
        )

    return maker


def make_context(source=None, args=()) -> SimpleNamespace:
    return SimpleNamespace(user_data={}, bot_data={bundle.SOURCE_KEY: source}, args=list(args), bot=AsyncMock())


def make_message() -> MagicMock:
    message = MagicMock()
    message.edit_text = AsyncMock()
    message.reply_text = AsyncMock()
    message.delete = AsyncMock()
    message.chat.send_action = AsyncMock()
    message.chat.send_message = AsyncMock()
    return message


async def run_command(context) -> tuple[MagicMock, MagicMock]:
    """Returns (the command message, the status message the bot replied with)."""
    status = make_message()
    update = MagicMock()
    update.message.reply_text = AsyncMock(return_value=status)
    update.effective_user.id = TELEGRAM_ID
    await bundle.bundle_command(update, context)
    return update.message, status


async def tap(context, action: str, bundle_id: str, arg: int | None = None) -> MagicMock:
    message = make_message()
    message.text_html = "📦 preview"
    update = MagicMock()
    update.callback_query.data = f"{bundle.BUNDLE_PREFIX}{action}:{bundle_id}" + ("" if arg is None else f":{arg}")
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.message = message
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = message.edit_text
    update.callback_query.edit_message_reply_markup = message.edit_reply_markup = AsyncMock()
    await bundle.on_callback(update, context)
    return message


def edited(message: MagicMock) -> tuple[str, list[str]]:
    """(text, button labels) of the message after a tap that changed the ticks."""
    call = message.edit_text.await_args
    return call.args[0], [button.text for row in call.kwargs["reply_markup"].inline_keyboard for button in row]


def buttons(message: MagicMock) -> list[str]:
    keyboard = message.edit_text.await_args.kwargs.get("reply_markup")
    return [button.text for row in keyboard.inline_keyboard for button in row] if keyboard else []


async def lemmas(maker) -> list[str]:
    async with maker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        return sorted(word.lemma for word in await WordRepository(session).list_all(user.id, "en"))


async def test_preview_then_add_new_words(sessionmaker):
    source = FakeSource()
    context = make_context(source, ["top", "50", "slang", "words"])

    _, status = await run_command(context)

    assert source.calls == [("top 50 slang words", 50, "en", "ru")]
    preview = status.edit_text.await_args.args[0]
    assert "✅ 1. <b>lit</b> — офигенный" in preview
    assert "✓ 3. <b>chill</b> — отдыхать" in preview  # already in the list
    assert "Tap a word's number to untick it" in preview
    assert buttons(status) == ["1", "2", "✅ All", "⬜ None", "➕ Add 2", "✖️ Cancel"]

    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]
    message = await tap(context, bundle.ADD, bundle_id)

    assert await lemmas(sessionmaker) == ["bro", "chill", "lit"]
    result = message.edit_text.await_args.args[0]
    assert "Added 2 words · 3 in your list" in result
    # The topic is a list now, with the word saved before too
    assert "The list «Сленг» has 3 words now" in result
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        repo = WordListRepository(session)
        [(slang, count)] = await repo.with_counts(user.id, "en")
        assert (slang.name, count) == ("Сленг", 3)
        assert [word.lemma for word in await repo.words(slang.id)] == ["lit", "bro", "chill"]

    # The same topic again gets a list of its own
    await run_command(context)
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]
    message = await tap(context, bundle.ADD, bundle_id)
    assert "The list «Сленг (2)» has 3 words now" in message.edit_text.await_args.args[0]


async def test_untick_words_to_leave_them_out(sessionmaker):
    context = make_context(FakeSource(), ["slang"])
    await run_command(context)
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]

    message = await tap(context, bundle.TOGGLE, bundle_id, 0)
    text, labels = edited(message)
    assert "⬜ 1. <b>lit</b>" in text
    assert "✅ 2. <b>bro</b>" in text
    assert "➕ Add 1" in labels

    message = await tap(context, bundle.ADD, bundle_id)
    assert await lemmas(sessionmaker) == ["bro", "chill"]
    result = message.edit_text.await_args.args[0]
    assert "⬜ 1. <b>lit</b>" in result  # the ticks show what went in
    assert "Added 1 word · 2 in your list" in result
    assert "Tap a word's number" not in result


async def test_none_then_add_asks_for_a_word(sessionmaker):
    context = make_context(FakeSource(), ["slang"])
    await run_command(context)
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]

    message = await tap(context, bundle.NONE, bundle_id)
    assert "✅" not in edited(message)[0].split("\n\n")[1]

    message = await tap(context, bundle.ADD, bundle_id)
    assert message.edit_text.await_count == 0
    assert await lemmas(sessionmaker) == ["chill"]
    assert bundle_id in context.user_data[bundle.BUNDLES_KEY]  # still there to pick from

    message = await tap(context, bundle.ALL, bundle_id)
    assert "➕ Add 2" in edited(message)[1]


async def test_cancel_adds_nothing(sessionmaker):
    context = make_context(FakeSource(), ["slang"])
    await run_command(context)
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]

    message = await tap(context, bundle.CANCEL, bundle_id)

    assert await lemmas(sessionmaker) == ["chill"]
    assert "Not added" in message.edit_text.await_args.args[0]
    # The same buttons again do nothing
    message = await tap(context, bundle.ADD, bundle_id)
    assert "no longer available" in message.reply_text.await_args.args[0]
    assert await lemmas(sessionmaker) == ["chill"]


async def test_long_list_is_split_into_messages(sessionmaker):
    words = [
        {"word": f"word{n}", "part_of_speech": "noun", "translation": "очень длинный перевод " * 4, "example": None}
        for n in range(100)
    ]
    context = make_context(FakeSource(BundleResponse(title="Длинный", words=words)), ["100", "words"])

    _, status = await run_command(context)

    assert status.reply_text.await_count >= 1  # the first parts
    assert status.delete.await_count == 1
    last = status.chat.send_message.await_args
    assert len(last.args[0]) <= 4096
    labels = [button.text for row in last.kwargs["reply_markup"].inline_keyboard for button in row]
    assert labels[:3] == ["1", "2", "3"]
    assert "1 / 3" in labels  # 40 number keys a page
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]

    message = await tap(context, bundle.PAGE, bundle_id, 2)
    keyboard = message.edit_reply_markup.await_args.kwargs["reply_markup"]  # only the keys changed
    assert keyboard.inline_keyboard[0][0].text == "81"

    # Unticking word 1 redraws the first part, which is another message
    await tap(context, bundle.TOGGLE, bundle_id, 0)
    first_part = context.bot.edit_message_text.await_args.args[0]
    assert first_part.startswith("📦 <b>Длинный</b>")
    assert "⬜ 1. <b>word0</b>" in first_part


async def test_usage_without_topic(sessionmaker):
    message, _ = await run_command(make_context(FakeSource()))
    assert "/bundle top 50 slang words" in message.reply_text.await_args.args[0]


async def test_usage_in_the_learners_language(sessionmaker):
    set_language("ru")
    try:
        message, _ = await run_command(make_context(FakeSource()))
    finally:
        set_language(None)
    assert "/bundle топ 50 сленговых слов" in message.reply_text.await_args.args[0]


async def test_needs_the_ai(sessionmaker):
    message, _ = await run_command(make_context(None, ["slang"]))
    assert "need the AI" in message.reply_text.await_args.args[0]


async def test_ai_failure(sessionmaker):
    _, status = await run_command(make_context(FakeSource(error=True), ["slang"]))
    assert "Couldn't make the list" in status.edit_text.await_args.args[0]


async def test_bundle_expires_after_native_language_changes(sessionmaker):
    context = make_context(FakeSource(), ["slang"])
    before = await lemmas(sessionmaker)
    await run_command(context)
    [bundle_id] = context.user_data[bundle.BUNDLES_KEY]
    async with sessionmaker() as session:
        users = UserRepository(session)
        user = await users.get_by_telegram_id(TELEGRAM_ID)
        await users.update(user, native_language="en", study_language=None)

    message = await tap(context, bundle.ADD, bundle_id)

    assert "no longer available" in message.reply_text.await_args.args[0]
    assert await lemmas(sessionmaker) == before

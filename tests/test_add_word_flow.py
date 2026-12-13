"""Add-word handlers end to end, with a fake card generator and mocked Telegram objects."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.bot.handlers import add_word
from language_learning_bot.bot.keyboards import add_word as kb
from language_learning_bot.config import settings
from language_learning_bot.languages.base import InvalidInput
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.missing_words import MissingWordRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.cards.generator import CardGenerationError, Lookup
from language_learning_bot.services.cards.models import CardData

TELEGRAM_ID = 1001

GRAFO = CardData(
    lemma="γράφω",
    part_of_speech=PartOfSpeech.VERB,
    translation="to write",
    forms={"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"},
)
KALA_ADVERB = CardData(lemma="καλά", part_of_speech=PartOfSpeech.ADVERB, translation="well")
KALOS = CardData(lemma="καλός", part_of_speech=PartOfSpeech.ADJECTIVE, translation="good")


class FakeGenerator:
    """Dictionary-like by default; `agent=True` behaves like the LLM generator."""

    def __init__(self, agent: bool = False):
        self.supports_feedback = agent
        self.supports_regenerate = agent
        self.can_describe_unknown_words = agent
        self.calls = []

    async def generate(self, text, language, native, previous=None, feedback=None):
        self.calls.append(dict(text=text, previous=previous, feedback=feedback))
        if text.lower() in ("xyz", "κουκουλοφόρος", "κάνω μπάνιο", "βρέχει καρεκλοπόδαρα"):
            raise InvalidInput("Not a Greek word", ["ξέρω"])
        if text == "καλά":
            return Lookup([KALA_ADVERB, KALOS])
        if text == "γραφο":
            return Lookup([GRAFO], notice="🔤 «γραφο» isn't in the dictionary, so here's the closest match.")
        if feedback:
            return Lookup([previous.model_copy(update={"translation": "to write, to text"})])
        return Lookup([GRAFO])


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "codex")
    monkeypatch.setattr(settings, "ai_allowed_user_ids", frozenset({TELEGRAM_ID}))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(add_word, "SessionLocal", maker)

    async with maker() as session:
        repo = UserRepository(session)
        user = await repo.create(TELEGRAM_ID, "tester", "Test")
        await repo.update(user, study_language="el", native_language="en")

    return maker


KOUKOULOFOROS = CardData(lemma="κουκουλοφόρος", part_of_speech=PartOfSpeech.NOUN, translation="hooded person")


# What the fake agent finds for words the fake dictionary lacks or only guesses
AGENT_KNOWS = {
    "κουκουλοφόρος": KOUKOULOFOROS,
    "κάνω μπάνιο": CardData(lemma="κάνω μπάνιο", part_of_speech=PartOfSpeech.VERB, translation="to have a bath"),
    "γραφο": CardData(lemma="γραφό", part_of_speech=PartOfSpeech.OTHER, translation="(the AI's reading)"),
}


class FakeAgent(FakeGenerator):
    """Knows the word the dictionary lacks."""

    def __init__(self):
        super().__init__(agent=True)

    async def generate(self, text, language, native, previous=None, feedback=None):
        if text in AGENT_KNOWS and not feedback:
            self.calls.append(dict(text=text, previous=previous, feedback=feedback))
            return Lookup([AGENT_KNOWS[text]])
        return await super().generate(text, language, native, previous, feedback)


def make_context(agent: bool = False, fallback: FakeGenerator | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        user_data={},
        bot_data={add_word.GENERATOR_KEY: FakeGenerator(agent=agent), add_word.FALLBACK_KEY: fallback},
        bot=AsyncMock(),
    )


@pytest.fixture
def context():
    return make_context()


def make_message(message_id: int = 500) -> MagicMock:
    message = MagicMock(message_id=message_id)
    message.edit_text = AsyncMock()
    message.reply_text = AsyncMock()
    message.chat.send_action = AsyncMock()
    return message


def text_update(text: str) -> tuple[MagicMock, MagicMock]:
    """Update for a user's text message; returns (update, status message the bot replies with)."""
    status = make_message()
    update = MagicMock()
    update.message.text = text
    update.message.reply_text = AsyncMock(return_value=status)
    update.effective_user.id = TELEGRAM_ID
    update.effective_chat.id = TELEGRAM_ID
    return update, status


def callback_update(action: str, draft_id: str, arg: str | None = None) -> tuple[MagicMock, MagicMock]:
    """Update for a button tap on a preview message; returns (update, that message)."""
    message = make_message()
    update = MagicMock()
    update.callback_query.data = kb.callback(action, draft_id, arg)
    update.callback_query.from_user.id = TELEGRAM_ID
    update.callback_query.message = message
    update.callback_query.answer = AsyncMock()
    update.callback_query.edit_message_text = message.edit_text
    update.callback_query.edit_message_reply_markup = AsyncMock()
    return update, message


def last_text(message: MagicMock) -> str:
    return message.edit_text.await_args.args[0]


def button_labels(message: MagicMock) -> list[str]:
    keyboard = message.edit_text.await_args.kwargs.get("reply_markup")
    if keyboard is None:
        return []
    return [button.text for row in keyboard.inline_keyboard for button in row]


async def send_word(context, text: str = "έγραψα") -> tuple[MagicMock, str | None]:
    update, status = text_update(text)
    await add_word.on_text(update, context)
    drafts = context.user_data.get(add_word.DRAFTS_KEY, {})
    return status, next(reversed(drafts), None)


async def tap(context, action: str, draft_id: str, arg: str | None = None) -> MagicMock:
    update, message = callback_update(action, draft_id, arg)
    await add_word.on_callback(update, context)
    return message


async def test_preview_then_save(sessionmaker, context):
    status, draft_id = await send_word(context)

    assert "<b>γράφω</b>" in last_text(status)
    assert button_labels(status) == ["✅ Save", "✏️ Edit", "🗑 Discard"]

    message = await tap(context, kb.SAVE, draft_id)

    assert "✅ Saved · 1 word in your list" in last_text(message)
    assert context.user_data[add_word.DRAFTS_KEY] == {}

    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        word = await WordRepository(session).find(user.id, "el", "γράφω", PartOfSpeech.VERB)
        assert word.forms["aorist"] == "έγραψα"
        assert word.native_language == "en"
        assert len(word.review_cards) == 3


async def test_existing_word_is_shown_without_save(sessionmaker, context):
    _, draft_id = await send_word(context)
    await tap(context, kb.SAVE, draft_id)

    status, _ = await send_word(context, "γράφω")

    assert "Already in your list" in last_text(status)
    assert button_labels(status) == []


async def test_cycle_meanings_and_save_second(sessionmaker, context):
    status, draft_id = await send_word(context, "καλά")

    assert "<b>καλά</b>" in last_text(status)
    assert "🔀 Other meaning (1/2)" in button_labels(status)

    message = await tap(context, kb.NEXT_MEANING, draft_id)
    assert "<b>καλός</b>" in last_text(message)
    assert "🔀 Other meaning (2/2)" in button_labels(message)

    message = await tap(context, kb.SAVE, draft_id)
    assert "✅ Saved" in last_text(message)

    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        repo = WordRepository(session)
        assert await repo.find(user.id, "el", "καλός", PartOfSpeech.ADJECTIVE) is not None
        assert await repo.find(user.id, "el", "καλά", PartOfSpeech.ADVERB) is None


async def test_saved_meaning_still_lets_you_see_others(sessionmaker, context):
    _, draft_id = await send_word(context, "καλά")
    await tap(context, kb.SAVE, draft_id)  # saves the adverb

    status, draft_id = await send_word(context, "καλά")

    assert "Already in your list" in last_text(status)
    assert button_labels(status) == ["🔀 Other meaning (1/2)"]

    message = await tap(context, kb.NEXT_MEANING, draft_id)
    assert "Already in your list" not in last_text(message)
    assert "✅ Save" in button_labels(message)


async def edit_field(context, draft_id: str, field: str, value: str) -> MagicMock:
    """Open the edit menu, pick `field`, send `value`; returns the updated preview message."""
    await tap(context, kb.EDIT, draft_id)
    await tap(context, kb.EDIT_FIELD, draft_id, field)
    status, _ = await send_word(context, value)
    return status


async def test_edit_menu_lists_verb_fields(sessionmaker, context):
    _, draft_id = await send_word(context)

    menu = await tap(context, kb.EDIT, draft_id)

    assert "What do you want to edit?" in last_text(menu)
    assert button_labels(menu) == ["Translation", "Present", "Past", "Future", "↩️ Back to card"]


async def test_edit_menu_for_non_verb_has_translation_only(sessionmaker, context):
    _, draft_id = await send_word(context, "καλά")

    menu = await tap(context, kb.EDIT, draft_id)

    assert button_labels(menu) == ["Translation", "↩️ Back to card"]


async def test_edit_translation(sessionmaker, context):
    _, draft_id = await send_word(context)

    status = await edit_field(context, draft_id, "translation", "to write, to compose")

    assert "to write, to compose" in last_text(status)
    assert len(context.bot_data[add_word.GENERATOR_KEY].calls) == 1  # no regeneration
    context.bot.edit_message_reply_markup.assert_awaited()  # old prompt's button removed

    message = await tap(context, kb.SAVE, draft_id)
    assert "to write, to compose" in last_text(message)


async def test_edit_past_and_present_then_save(sessionmaker, context):
    _, draft_id = await send_word(context)

    await edit_field(context, draft_id, "aorist", "έγραφα")
    status = await edit_field(context, draft_id, "present", "γράφω!")

    assert "past: έγραφα" in last_text(status)
    assert "<b>γράφω!</b>" in last_text(status)

    await tap(context, kb.SAVE, draft_id)

    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        word = await WordRepository(session).find(user.id, "el", "γράφω!", PartOfSpeech.VERB)
        assert word.forms["aorist"] == "έγραφα"
        assert word.forms["present"] == "γράφω!"


async def test_edit_future_adds_tha_and_dash_removes(sessionmaker, context):
    _, draft_id = await send_word(context)

    status = await edit_field(context, draft_id, "future", "γράψω")
    assert "future: θα γράψω" in last_text(status)

    status = await edit_field(context, draft_id, "future", "-")
    assert "future:" not in last_text(status)


async def test_invalid_edit_keeps_waiting_for_same_field(sessionmaker, context):
    _, draft_id = await send_word(context)

    await tap(context, kb.EDIT, draft_id)
    prompt = await tap(context, kb.EDIT_FIELD, draft_id, "present")
    assert "Now: <code>γράφω</code>" in last_text(prompt)

    update, _ = text_update("-")
    await add_word.on_text(update, context)

    assert "can't be removed" in update.message.reply_text.await_args.args[0]
    assert context.user_data[add_word.EDITING_KEY][2] == "present"

    status, _ = await send_word(context, "γράφω")
    assert "<b>γράφω</b>" in last_text(status)


async def test_agent_edit_regenerates_with_feedback(sessionmaker):
    context = make_context(agent=True)
    status, draft_id = await send_word(context)
    assert "🔄 Regenerate" in button_labels(status)

    menu = await tap(context, kb.EDIT, draft_id)
    assert "💬 Ask AI to change…" in button_labels(menu)

    prompt = await tap(context, kb.EDIT_FEEDBACK, draft_id)
    assert "What should I change?" in last_text(prompt)

    status, _ = await send_word(context, "add 'to text'")

    call = context.bot_data[add_word.GENERATOR_KEY].calls[-1]
    assert call["text"] == "έγραψα"          # original input, not the feedback
    assert call["feedback"] == "add 'to text'"
    assert call["previous"] == GRAFO
    assert "to write, to text" in last_text(status)
    assert add_word.EDITING_KEY not in context.user_data


async def test_invalid_input_shows_suggestions(sessionmaker, context):
    status, draft_id = await send_word(context, "xyz")

    assert "Not a Greek word" in last_text(status)
    assert "<b>ξέρω</b>" in last_text(status)
    assert draft_id is None


async def test_expired_preview(sessionmaker, context):
    update, message = callback_update(kb.SAVE, "deadbeef")
    await add_word.on_callback(update, context)

    message.reply_text.assert_awaited_with("This preview has expired. Send the word again.")


async def test_not_onboarded_user_is_sent_to_start(engine, monkeypatch, context):
    monkeypatch.setattr(add_word, "SessionLocal", async_sessionmaker(engine))
    update, _ = text_update("γράφω")

    await add_word.on_text(update, context)

    update.message.reply_text.assert_awaited_with("Let's set up your languages first: /start")


# --- words not found ------------------------------------------------------------------------

async def missing_words(sessionmaker) -> list[tuple[str, int]]:
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        return [(m.text, m.lookups) for m in await MissingWordRepository(session).list(user.id, "el")]


async def test_word_not_in_dictionary_is_saved_for_later(sessionmaker, context):
    status, _ = await send_word(context, "xyz")

    assert "📝 Saved to your list of words to describe later: /missing" in last_text(status)
    assert await missing_words(sessionmaker) == [("xyz", 1)]


async def test_repeated_lookups_are_counted_once_per_word(sessionmaker, context):
    await send_word(context, "xyz")
    await send_word(context, "XYZ")

    assert await missing_words(sessionmaker) == [("XYZ", 2)]


async def test_found_word_leaves_the_missing_list(sessionmaker, context):
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        await MissingWordRepository(session).record(user.id, "el", "έγραψα")

    await send_word(context, "εγραψα")  # found now; same word without the accent

    assert await missing_words(sessionmaker) == []


async def test_agent_mode_does_not_save_missing_words(sessionmaker):
    context = make_context(agent=True)

    status, _ = await send_word(context, "xyz")

    assert "Saved to your list" not in last_text(status)
    assert await missing_words(sessionmaker) == []


async def test_typo_shows_closest_match_with_notice_not_saved(sessionmaker, context):
    status, draft_id = await send_word(context, "γραφο")

    assert "closest match" in last_text(status)
    assert "<b>γράφω</b>" in last_text(status)
    assert await missing_words(sessionmaker) == []  # a typo, not a missing word

    message = await tap(context, kb.SAVE, draft_id)

    assert "closest match" not in last_text(message)
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        word = await WordRepository(session).find(user.id, "el", "γράφω", PartOfSpeech.VERB)
        assert word.notes is None


# --- agent fallback -------------------------------------------------------------------------

async def test_not_found_offers_ai_and_skip(sessionmaker):
    context = make_context(fallback=FakeAgent())

    status, draft_id = await send_word(context, "κουκουλοφόρος")

    assert "Or ask AI to describe it now?" in last_text(status)
    assert button_labels(status) == ["🤖 Ask AI", "⏭ Skip"]
    assert context.bot_data[add_word.FALLBACK_KEY].calls == []  # nothing asked until the user taps


async def test_unlisted_learner_gets_dictionary_without_ai_offer(sessionmaker, monkeypatch):
    monkeypatch.setattr(settings, "ai_backend", "openai")
    monkeypatch.setattr(settings, "openai_api_key", "test-key")
    monkeypatch.setattr(settings, "ai_allowed_user_ids", frozenset())
    agent = FakeAgent()
    context = make_context(fallback=agent)

    status, _ = await send_word(context, "γράφω")
    assert "<b>γράφω</b>" in last_text(status)
    assert "🤖 Ask AI" not in button_labels(status)

    missing, _ = await send_word(context, "κουκουλοφόρος")
    assert "🤖 Ask AI" not in button_labels(missing)
    assert agent.calls == []


async def test_ask_ai_builds_card_and_clears_missing(sessionmaker):
    agent = FakeAgent()
    context = make_context(fallback=agent)
    _, draft_id = await send_word(context, "κουκουλοφόρος")
    assert await missing_words(sessionmaker) == [("κουκουλοφόρος", 1)]

    message = await tap(context, kb.ASK_AGENT, draft_id)

    assert "<b>κουκουλοφόρος</b>" in last_text(message)
    assert [call["text"] for call in agent.calls] == ["κουκουλοφόρος"]
    # An AI-generated card gets AI-generated extras
    assert "🔄 Regenerate" in button_labels(message)
    assert await missing_words(sessionmaker) == []

    menu = await tap(context, kb.EDIT, draft_id)
    assert "💬 Ask AI to change…" in button_labels(menu)

    await tap(context, kb.SAVE, draft_id)
    async with sessionmaker() as session:
        user = await UserRepository(session).get_by_telegram_id(TELEGRAM_ID)
        assert await WordRepository(session).find(user.id, "el", "κουκουλοφόρος", PartOfSpeech.NOUN) is not None


async def test_skip_keeps_word_in_missing(sessionmaker):
    agent = FakeAgent()
    context = make_context(fallback=agent)
    _, draft_id = await send_word(context, "κουκουλοφόρος")

    message = await tap(context, kb.SKIP_AGENT, draft_id)

    assert "kept in /missing" in last_text(message)
    assert agent.calls == []
    assert await missing_words(sessionmaker) == [("κουκουλοφόρος", 1)]


async def test_failed_ai_edit_can_retry_the_same_feedback(sessionmaker):
    context = make_context(agent=True)
    _, draft_id = await send_word(context)
    await tap(context, kb.EDIT_FEEDBACK, draft_id)
    generator = context.bot_data[add_word.GENERATOR_KEY]
    generator.generate = AsyncMock(side_effect=[CardGenerationError(), Lookup([GRAFO])])

    status, failed_id = await send_word(context, "add 'to text'")

    assert button_labels(status) == ["🔄 Try again", "Continue without AI"]
    message = await tap(context, kb.RETRY_GENERATION, failed_id)
    assert "<b>γράφω</b>" in last_text(message)
    assert generator.generate.await_count == 2
    first, second = generator.generate.await_args_list
    assert first == second
    assert second.kwargs == {"previous": GRAFO, "feedback": "add 'to text'"}


@pytest.mark.parametrize("text, has_preview", [("γραφο", True), ("κουκουλοφόρος", False)])
async def test_failed_ai_fallback_can_continue_without_ai(sessionmaker, text, has_preview):
    agent = FakeAgent()
    agent.generate = AsyncMock(side_effect=CardGenerationError())
    context = make_context(fallback=agent)
    _, draft_id = await send_word(context, text)
    await tap(context, kb.ASK_AGENT, draft_id)
    failed_id = next(reversed(context.user_data[add_word.DRAFTS_KEY]))

    message = await tap(context, kb.CONTINUE_WITHOUT_AI, failed_id)

    agent.generate.assert_awaited_once()
    if has_preview:
        assert "<b>γράφω</b>" in last_text(message)
        assert "🤖 Ask AI" not in button_labels(message)
        assert await missing_words(sessionmaker) == []
    else:
        assert "kept in /missing" in last_text(message)
        assert await missing_words(sessionmaker) == [(text, 1)]


async def test_ai_does_not_know_either(sessionmaker):
    context = make_context(fallback=FakeAgent())
    _, draft_id = await send_word(context, "xyz")

    message = await tap(context, kb.ASK_AGENT, draft_id)

    assert "Not a Greek word" in last_text(message)
    assert button_labels(message) == []  # no second offer


async def test_no_offer_without_fallback(sessionmaker, context):
    status, _ = await send_word(context, "κουκουλοφόρος")

    assert "Ask AI" not in last_text(status)
    assert button_labels(status) == []


async def test_closest_match_offers_ask_ai_for_the_typed_word(sessionmaker):
    agent = FakeAgent()
    context = make_context(fallback=agent)

    status, draft_id = await send_word(context, "γραφο")
    assert "closest match" in last_text(status)
    assert "🤖 Ask AI" in button_labels(status)

    message = await tap(context, kb.ASK_AGENT, draft_id)

    assert [call["text"] for call in agent.calls] == ["γραφο"]  # what was typed, not the guess
    assert "(the AI's reading)" in last_text(message)
    assert "closest match" not in last_text(message)
    assert "🤖 Ask AI" not in button_labels(message)


async def test_every_dictionary_card_offers_ask_ai(sessionmaker):
    # An exact dictionary hit can still be the wrong word (e.g. an accentless spelling
    # of another word), so the AI is offered there too
    context = make_context(fallback=FakeAgent())

    status, draft_id = await send_word(context, "έγραψα")
    assert "🤖 Ask AI" in button_labels(status)

    message = await tap(context, kb.NEXT_MEANING, draft_id)  # stays on re-render
    assert "🤖 Ask AI" in button_labels(message)


async def test_no_ask_ai_without_fallback(sessionmaker, context):
    for word in ("γραφο", "έγραψα"):
        status, _ = await send_word(context, word)
        assert "🤖 Ask AI" not in button_labels(status)


def test_split_words():
    assert add_word.split_words("έγραψα") == ["έγραψα"]
    assert add_word.split_words("give up") == ["give up"]
    assert add_word.split_words("γράφω, καλά;σπίτι\n\nτο νερό\n,") == ["γράφω", "καλά", "σπίτι", "το νερό"]
    assert add_word.split_words("καλά, καλά") == ["καλά"]
    assert add_word.split_words(" , \n") == []


async def send_words(context, text: str) -> list[MagicMock]:
    """Send one message; returns every message the bot replied with, in order."""
    update, _ = text_update(text)
    replies = []

    async def reply(text, **kwargs):
        replies.append(make_message(len(replies)))
        replies[-1].text = text
        return replies[-1]

    update.message.reply_text = AsyncMock(side_effect=reply)
    await add_word.on_text(update, context)
    return replies


async def test_several_words_get_a_card_each(sessionmaker, context):
    replies = await send_words(context, "έγραψα\nκαλά, xyz")

    assert [call["text"] for call in context.bot_data[add_word.GENERATOR_KEY].calls] == ["έγραψα", "καλά", "xyz"]
    assert "<b>γράφω</b>" in last_text(replies[0])
    assert "<b>καλά</b>" in last_text(replies[1])
    assert "Not a Greek word" in last_text(replies[2])
    assert len(context.user_data[add_word.DRAFTS_KEY]) == 2


async def test_too_many_words_takes_the_first(sessionmaker, context, monkeypatch):
    monkeypatch.setattr(add_word, "MAX_WORDS_PER_MESSAGE", 2)
    replies = await send_words(context, "a, b, c, d")

    assert len(replies) == 3
    assert [call["text"] for call in context.bot_data[add_word.GENERATOR_KEY].calls] == ["a", "b"]
    assert replies[2].text == "I took the first 2 words. Send the rest again: c, d"


async def test_a_too_long_word_does_not_stop_the_others(sessionmaker, context):
    replies = await send_words(context, "x" * 61 + "\nέγραψα")

    assert [call["text"] for call in context.bot_data[add_word.GENERATOR_KEY].calls] == ["έγραψα"]
    assert replies[0].text == "Send me one word or a short phrase."
    replies[0].edit_text.assert_not_awaited()
    assert "<b>γράφω</b>" in last_text(replies[1])


async def test_phrase_the_dictionary_lacks_goes_to_the_ai_at_once(sessionmaker):
    agent = FakeAgent()
    context = make_context(fallback=agent)

    status, draft_id = await send_word(context, "κάνω μπάνιο")

    assert "<b>κάνω μπάνιο</b>" in last_text(status)
    assert [call["text"] for call in agent.calls] == ["κάνω μπάνιο"]
    assert "🔄 Regenerate" in button_labels(status)
    assert await missing_words(sessionmaker) == []


async def test_phrase_unknown_to_the_ai_too(sessionmaker):
    status, _ = await send_word(make_context(fallback=FakeAgent()), "βρέχει καρεκλοπόδαρα")

    assert "Not a Greek word" in last_text(status)
    assert button_labels(status) == []


async def test_phrase_without_ai_is_saved_for_later(sessionmaker, context):
    status, _ = await send_word(context, "κάνω μπάνιο")

    assert "Ask AI" not in last_text(status)
    assert await missing_words(sessionmaker) == [("κάνω μπάνιο", 1)]


async def test_preview_cannot_save_after_a_study_language_change(sessionmaker, context):
    _, draft_id = await send_word(context, "γράφω")
    async with sessionmaker() as session:
        users = UserRepository(session)
        user = await users.get_by_telegram_id(TELEGRAM_ID)
        await users.update(user, study_language="en", native_language="ru")

    message = await tap(context, kb.SAVE, draft_id)

    assert "expired" in message.reply_text.await_args.args[0]
    async with sessionmaker() as session:
        assert not await WordRepository(session).list_all(user.id, "en")
        assert not await WordRepository(session).list_all(user.id, "el")


async def test_generation_finishing_after_a_language_change_expires(sessionmaker, context):
    import asyncio

    from language_learning_bot.bot.decks import deck_changed

    started = asyncio.Event()
    release = asyncio.Event()
    generator = context.bot_data[add_word.GENERATOR_KEY]
    original = generator.generate

    async def delayed(*args, **kwargs):
        started.set()
        await release.wait()
        return await original(*args, **kwargs)

    generator.generate = delayed
    update, status = text_update("γράφω")
    task = asyncio.create_task(add_word.on_text(update, context))
    try:
        await asyncio.wait_for(started.wait(), timeout=1)
        deck_changed(context.user_data)
        deck_changed(context.user_data)  # switched back before generation completed
    finally:
        release.set()
        await task

    assert "expired" in last_text(status)
    assert not context.user_data.get(add_word.DRAFTS_KEY)

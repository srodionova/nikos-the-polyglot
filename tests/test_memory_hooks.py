import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.word import PartOfSpeech, Word
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services import memory_hooks
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData, Example
from language_learning_bot.services.memory_hooks import HooksResponse, fill_next_batch

GREEK = STUDY_LANGUAGES["el"]
ENGLISH = NATIVE_LANGUAGES["en"]


class FakeSource:
    def __init__(self, skip=(), error=False):
        self.skip = skip
        self.error = error
        self.calls = []

    async def hooks(self, words, language, native):
        self.calls.append(([word.lemma for word in words], language.code, native.code))
        if self.error:
            raise CardGenerationError("timed out")
        return HooksResponse(hooks=[
            {"id": word.id, "emoji": "🌊", "hook": f"hook for {word.lemma}"}
            for word in words if word.lemma not in self.skip
        ])


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(memory_hooks, "SessionLocal", maker)
    async with maker() as session:
        user = await UserRepository(session).create(1, "tester", "Test")
        for lemma, language, native in [("θάλασσα", "el", "en"), ("dog", "en", "ru"), ("γράφω", "el", "en")]:
            await WordRepository(session).create(
                user_id=user.id, language=language, native_language=native, lemma=lemma,
                part_of_speech=PartOfSpeech.NOUN, translation="meaning",
            )
    return maker


async def saved(maker) -> dict[str, tuple[str | None, str | None]]:
    async with maker() as session:
        words = (await session.execute(select(Word))).scalars()
        return {word.lemma: (word.emoji, word.memory_hook) for word in words}


async def test_newest_words_first_one_language_pair_per_call(sessionmaker):
    source = FakeSource()

    assert await fill_next_batch(source) == 2  # the Greek words; dog is another language pair
    assert await fill_next_batch(source) == 1
    assert await fill_next_batch(source) == 0

    assert source.calls == [(["γράφω", "θάλασσα"], "el", "en"), (["dog"], "en", "ru")]
    assert (await saved(sessionmaker))["dog"] == ("🌊", "hook for dog")


async def test_a_word_the_ai_skipped_is_not_asked_again(sessionmaker):
    source = FakeSource(skip={"γράφω"})

    await fill_next_batch(source)

    assert (await saved(sessionmaker))["γράφω"] == ("", "")
    await fill_next_batch(source)
    assert all("γράφω" not in lemmas for lemmas, _, _ in source.calls[1:])


async def test_failure_leaves_words_for_the_next_run(sessionmaker):
    assert await fill_next_batch(FakeSource(error=True)) == 0

    assert (await saved(sessionmaker))["γράφω"] == (None, None)
    assert await fill_next_batch(FakeSource()) == 2


def test_answer_order_hook_examples_forms():
    card = CardData(
        lemma="θάλασσα", part_of_speech=PartOfSpeech.NOUN, translation="sea",
        forms={"article": "η", "genitive": "της θάλασσας"},
        examples=[Example(text="Η θάλασσα.", translation="The sea.", word_form="θάλασσα")],
        emoji="🌊", memory_hook="Thalia <splashes>",
    )

    answer = GREEK.render_answer(card, recall=False, native=ENGLISH)

    assert "🌊 👉 🇬🇧 <b>sea</b>" in answer
    assert "🧠 Thalia &lt;splashes&gt;" in answer
    assert answer.index("🧠") < answer.index("💬")
    if "📚" in answer:
        assert answer.index("💬") < answer.index("📚")
    # The question side must not give the answer away
    assert "🌊" not in GREEK.render_front(card, recall=True)


def test_answer_without_a_hook_has_no_gaps():
    card = CardData(lemma="dog", part_of_speech=PartOfSpeech.NOUN, translation="sea", emoji="", memory_hook="")

    answer = GREEK.render_answer(card, recall=False, native=ENGLISH)

    assert "🧠" not in answer
    assert "\n\n👉" in answer

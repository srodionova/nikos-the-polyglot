from datetime import timedelta

import fsrs
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.db.types import utcnow
from language_learning_bot.languages import NATIVE_LANGUAGES, STUDY_LANGUAGES
from language_learning_bot.models.review import QuizMode, ReviewCard, ReviewLog
from language_learning_bot.models.word import PartOfSpeech, Word
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services import leeches
from language_learning_bot.services.cards.generator import CardGenerationError
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.leeches import LeechResponse, fill_next_batch

GREEK = STUDY_LANGUAGES["el"]


class FakeSource:
    def __init__(self, error=False, skip=False):
        self.error = error
        self.skip = skip
        self.calls = []

    async def help(self, words, language, native):
        self.calls.append(words)
        if self.error:
            raise CardGenerationError("timed out")
        if self.skip:
            return LeechResponse(words=[])
        return LeechResponse(words=[
            {
                "id": word["id"], "hook": "new hook", "contrast": "Not πεινάω!",
                "example": {"text": "Πίνω νερό.", "translation": "I drink water.", "word_form": "Πίνω"},
            }
            for word in words
        ])


@pytest.fixture
async def sessionmaker(engine, monkeypatch):
    maker = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(leeches, "SessionLocal", maker)
    async with maker() as session:
        user = await UserRepository(session).create(1, "tester", "Test")
        for lemma in ("πίνω", "πεινάω", "δρόμος"):
            await WordRepository(session).create(
                user_id=user.id, language="el", native_language="en", lemma=lemma,
                part_of_speech=PartOfSpeech.VERB, translation=f"meaning of {lemma}",
                examples=[{"text": "Old.", "translation": "Old.", "word_form": "Old"}],
            )
    return maker


async def fail(maker, lemma: str, days: list[int], rating=fsrs.Rating.Again) -> None:
    async with maker() as session:
        word = (await session.execute(select(Word).where(Word.lemma == lemma))).scalar_one()
        card = (await session.execute(select(ReviewCard).where(ReviewCard.word_id == word.id))).scalars().first()
        for day in days:
            session.add(ReviewLog(
                review_card_id=card.id, rating=rating.value, mode=QuizMode.FLASHCARD,
                reviewed_at=utcnow() - timedelta(days=day),
            ))
        await session.commit()


async def word(maker, lemma: str) -> Word:
    async with maker() as session:
        return (await session.execute(select(Word).where(Word.lemma == lemma))).scalar_one()


async def test_many_fails_on_one_day_are_just_learning(sessionmaker):
    await fail(sessionmaker, "πίνω", [0, 0, 0, 0, 0])
    source = FakeSource()

    assert await fill_next_batch(source) == 0
    assert source.calls == []


async def test_good_answers_do_not_count(sessionmaker):
    await fail(sessionmaker, "πίνω", [1, 2, 3], rating=fsrs.Rating.Good)

    assert await fill_next_batch(FakeSource()) == 0


async def test_leech_gets_a_new_hook_example_and_contrast_once(sessionmaker):
    await fail(sessionmaker, "πίνω", [0, 1, 2])
    source = FakeSource()

    assert await fill_next_batch(source) == 1

    saved = await word(sessionmaker, "πίνω")
    assert saved.memory_hook == "new hook"
    assert saved.leech_hint == "Not πεινάω!"
    assert [example["text"] for example in saved.examples] == ["Πίνω νερό.", "Old."]
    assert saved.leech_fail_days == 3
    assert await fill_next_batch(source) == 0


async def test_look_alikes_reach_the_ai(sessionmaker):
    await fail(sessionmaker, "πίνω", [0, 1, 2])
    source = FakeSource()

    await fill_next_batch(source)

    assert [item["word"] for item in source.calls[0][0]["look_alikes"]] == ["πεινάω"]


async def test_three_more_failed_days_get_another_go(sessionmaker):
    await fail(sessionmaker, "πίνω", [0, 1, 2])
    source = FakeSource()
    await fill_next_batch(source)

    await fail(sessionmaker, "πίνω", [3, 4])
    assert await fill_next_batch(source) == 0

    await fail(sessionmaker, "πίνω", [5])
    assert await fill_next_batch(source) == 1


async def test_failure_retries_and_a_skip_does_not(sessionmaker):
    await fail(sessionmaker, "πίνω", [0, 1, 2])

    assert await fill_next_batch(FakeSource(error=True)) == 0
    assert (await word(sessionmaker, "πίνω")).leech_fail_days == 0

    assert await fill_next_batch(FakeSource(skip=True)) == 1
    assert (await word(sessionmaker, "πίνω")).memory_hook is None
    assert await fill_next_batch(FakeSource()) == 0


async def test_stats_counts(sessionmaker):
    await fail(sessionmaker, "πίνω", [0, 1, 2])
    await fill_next_batch(FakeSource())

    async with sessionmaker() as session:
        assert await ReviewRepository(session).count_leeches(1, "el") == 1


def test_contrast_shows_on_the_answer():
    card = CardData(
        lemma="πίνω", part_of_speech=PartOfSpeech.VERB, translation="to drink", leech_hint="Not <πεινάω>!",
    )

    answer = GREEK.render_answer(card, recall=False, native=NATIVE_LANGUAGES["en"])

    assert "🩹 Not &lt;πεινάω&gt;!" in answer

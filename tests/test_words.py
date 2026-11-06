from datetime import timedelta

import fsrs
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from language_learning_bot.db.types import utcnow
from language_learning_bot.models import Direction, PartOfSpeech, ReviewCard, User, Word
from language_learning_bot.repositories.words import WordRepository


async def _add_grafo(session, user) -> Word:
    return await WordRepository(session).create(
        user_id=user.id,
        language="el",
        native_language="en",
        lemma="γράφω",
        part_of_speech=PartOfSpeech.VERB,
        translation="to write",
        forms={"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"},
        examples=[{"text": "Γράφω ένα γράμμα.", "translation": "I am writing a letter."}],
    )


async def test_create_word_adds_card_per_direction(session, user):
    word = await _add_grafo(session, user)

    directions = {card.direction for card in word.review_cards}
    assert directions == {Direction.RECOGNITION, Direction.RECALL, Direction.FORMS}

    for card in word.review_cards:
        assert card.due <= utcnow()
        assert card.due.tzinfo is not None


async def test_forms_and_examples_round_trip(session, user):
    word = await _add_grafo(session, user)
    session.expunge_all()

    loaded = await WordRepository(session).get(word.id, user.id)

    assert loaded.forms["aorist"] == "έγραψα"
    assert loaded.examples[0]["translation"] == "I am writing a letter."
    assert loaded.part_of_speech is PartOfSpeech.VERB


async def test_find_duplicate(session, user):
    await _add_grafo(session, user)
    repo = WordRepository(session)

    assert await repo.find(user.id, "el", "γράφω", PartOfSpeech.VERB) is not None
    assert await repo.find(user.id, "el", "γράφω", PartOfSpeech.NOUN) is None


async def test_same_word_twice_is_rejected(session, user):
    await _add_grafo(session, user)

    with pytest.raises(IntegrityError):
        await _add_grafo(session, user)


async def test_get_does_not_return_other_users_words(session, user):
    word = await _add_grafo(session, user)

    assert await WordRepository(session).get(word.id, user_id=user.id + 1) is None


async def test_deleting_user_cascades_in_database(session, user):
    await _add_grafo(session, user)

    # Raw SQL delete: relies on ON DELETE CASCADE + PRAGMA foreign_keys, not ORM cascade
    await session.execute(delete(User).where(User.id == user.id))
    await session.commit()

    assert await session.scalar(select(func.count(Word.id))) == 0
    assert await session.scalar(select(func.count(ReviewCard.id))) == 0


async def test_fsrs_state_round_trip(session, user):
    word = await _add_grafo(session, user)
    card = word.review_cards[0]

    now = utcnow()
    updated, _ = fsrs.Scheduler().review_card(card.to_fsrs(), fsrs.Rating.Good, now)
    card.apply_fsrs(updated)
    await session.commit()
    session.expunge_all()

    loaded = await session.get(ReviewCard, card.id)

    assert loaded.due > now
    assert loaded.due == updated.due
    assert loaded.last_review == now
    assert loaded.stability == pytest.approx(updated.stability)
    # Rebuilt card behaves the same in the scheduler
    again, _ = fsrs.Scheduler().review_card(loaded.to_fsrs(), fsrs.Rating.Good, now + timedelta(days=1))
    assert again.stability is not None

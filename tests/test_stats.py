from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import fsrs
from sqlalchemy.ext.asyncio import async_sessionmaker

from language_learning_bot.bot.handlers.stats import render
from language_learning_bot.models.review import Direction, QuizMode, ReviewLog
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.repositories.users import UserRepository
from language_learning_bot.repositories.words import WordRepository
from language_learning_bot.services.review.queue import build_queue
from language_learning_bot.services.stats import Stage, compute_stats, summarize_reviews, word_stage
from test_review_queue import LEARN_AHEAD, NOW, make_word, recall, recognition, reviewed

UTC = timezone.utc


def stats_for(*words, reviews=()):
    cards = [card for word in words for card in word.review_cards]
    queue = build_queue(cards, NOW, 20, LEARN_AHEAD)
    return compute_stats(cards, queue, summarize_reviews(reviews, UTC), NOW, UTC)


def test_word_stages():
    new, learning, young, mature = (make_word(name) for name in ["new", "learning", "young", "mature"])

    reviewed(recognition(learning), at=NOW, due=NOW + timedelta(minutes=10), state=fsrs.State.Learning)
    for word, stability in [(young, 5), (mature, 30)]:
        for card in word.review_cards:
            reviewed(card, at=NOW - timedelta(days=2), due=NOW + timedelta(days=stability))
            card.stability = stability

    assert [word_stage(w.review_cards) for w in (new, learning, young, mature)] == [
        Stage.NEW, Stage.LEARNING, Stage.YOUNG, Stage.MATURE,
    ]


def test_word_with_only_recognition_started_is_learning():
    word = make_word("σπίτι")
    reviewed(recognition(word), at=NOW - timedelta(days=1), due=NOW + timedelta(days=3))

    assert word_stage(word.review_cards) == Stage.LEARNING


def test_due_counts():
    due_now, due_tomorrow = make_word("α"), make_word("β")
    for word in (due_now, due_tomorrow):
        reviewed(recall(word), at=NOW - timedelta(days=5), due=NOW + timedelta(days=9))
    reviewed(recognition(due_now), at=NOW - timedelta(days=3), due=NOW - timedelta(hours=1))
    reviewed(recognition(due_tomorrow), at=NOW - timedelta(days=3), due=NOW + timedelta(hours=20))

    stats = stats_for(due_now, due_tomorrow)

    assert stats.due_now == 1
    assert stats.due_tomorrow == 1


def test_accuracy_and_streak():
    today = NOW - timedelta(hours=1)
    reviews = [
        (today, fsrs.Rating.Good), (today, fsrs.Rating.Again), (today, fsrs.Rating.Good), (today, fsrs.Rating.Easy),
        (NOW - timedelta(days=1), fsrs.Rating.Good),
        (NOW - timedelta(days=2), fsrs.Rating.Again),
        (NOW - timedelta(days=4), fsrs.Rating.Good),  # gap on day 3 ends the streak
        (NOW - timedelta(days=10), fsrs.Rating.Good),  # outside the 7-day window
    ]

    stats = stats_for(make_word("α"), reviews=reviews)

    assert (stats.reviews_today, stats.accuracy_today) == (4, 0.75)
    assert (stats.reviews_week, stats.accuracy_week) == (7, 5 / 7)
    assert stats.streak_days == 3


def test_streak_survives_until_todays_first_review():
    stats = stats_for(make_word("α"), reviews=[(NOW - timedelta(days=1), fsrs.Rating.Good)])

    assert stats.streak_days == 1
    assert stats.reviews_today == 0


def test_render():
    stats = stats_for(make_word("α"), make_word("β"))

    text = render(stats, "🇬🇷 Greek")

    assert "<b>2</b> words" in text
    assert "🆕 2 not started" in text
    assert "Due now: <b>2</b> · /review" in text
    assert "Today: no reviews" in text
    assert "Streak" not in text


async def test_sql_review_statistics_respect_local_midnight_after_dst_change(engine):
    tz = ZoneInfo("America/New_York")
    cutoff = datetime(2026, 3, 9, 4, tzinfo=UTC)  # Local midnight after the shift to daylight time.
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        user = await UserRepository(session).create(321, None, "Test")
        word = await WordRepository(session).create(
            user.id, "el", "en", "γράφω", PartOfSpeech.VERB, "write",
        )
        cards = {card.direction: card.id for card in word.review_cards}
        reviews = [
            (Direction.RECOGNITION, cutoff - timedelta(seconds=1), fsrs.Rating.Good),
            (Direction.RECOGNITION, cutoff, fsrs.Rating.Again),
            (Direction.RECALL, cutoff, fsrs.Rating.Good),
            (Direction.FORMS, cutoff + timedelta(minutes=5), fsrs.Rating.Easy),
        ]
        session.add_all([
            ReviewLog(review_card_id=cards[direction], rating=rating.value, mode=QuizMode.FLASHCARD, reviewed_at=at)
            for direction, at, rating in reviews
        ])
        await session.commit()

        repo = ReviewRepository(session)
        assert await repo.reviews_per_day(user.id, "el", cutoff - timedelta(days=1), tz) == summarize_reviews(
            ((at, rating.value) for _, at, rating in reviews), tz,
        )
        assert await repo.count_new_introductions(user.id, "el", cutoff) == (1, 1)

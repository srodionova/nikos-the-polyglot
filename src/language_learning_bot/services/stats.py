"""Learning statistics. Pure functions over cards and review history."""

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from enum import StrEnum

import fsrs

from language_learning_bot.models.review import WORD_DIRECTIONS, ReviewCard
from language_learning_bot.services.review.queue import Queue, day_start

# Stability (days) from which a card counts as well known
MATURE_DAYS = 21


class Stage(StrEnum):
    NEW = "new"            # never reviewed
    LEARNING = "learning"  # in learning steps, or only partly started
    YOUNG = "young"        # all directions in regular review
    MATURE = "mature"      # all directions remembered for 3+ weeks

    @property
    def icon(self) -> str:
        return {"new": "🆕", "learning": "🌱", "young": "🌿", "mature": "🌳"}[self.value]


def word_stage(cards: list[ReviewCard]) -> Stage:
    """Stage of a word from its review cards (one per direction): as known as its weakest card.

    Only the meaning counts: the forms card is extra practice, and many words have no forms.
    """
    cards = [card for card in cards if card.direction in WORD_DIRECTIONS]
    if all(card.last_review is None for card in cards):
        return Stage.NEW

    in_review = [
        card for card in cards
        if card.last_review is not None and card.state == fsrs.State.Review.value
    ]
    if len(in_review) < len(cards):
        return Stage.LEARNING
    if all((card.stability or 0) >= MATURE_DAYS for card in cards):
        return Stage.MATURE
    return Stage.YOUNG


@dataclass
class Stats:
    stages: Counter[Stage]
    due_now: int
    due_tomorrow: int
    reviews_today: int
    accuracy_today: float | None   # share of answers that weren't "Again"
    reviews_week: int
    accuracy_week: float | None
    streak_days: int               # consecutive days with at least one review, up to today


def compute_stats(
    cards: list[ReviewCard],
    queue: Queue,
    reviews: list[tuple[datetime, int]],  # (reviewed_at, rating)
    now: datetime,
    tz: tzinfo,
) -> Stats:

    words: dict[int, list[ReviewCard]] = {}
    for card in cards:
        words.setdefault(card.word_id, []).append(card)
    stages = Counter(word_stage(word_cards) for word_cards in words.values())

    today = day_start(now, tz)
    tomorrow = day_start(today + timedelta(days=1, hours=12), tz)
    day_after = day_start(tomorrow + timedelta(days=1, hours=12), tz)
    week_start = day_start(today - timedelta(days=6) + timedelta(hours=12), tz)

    due_tomorrow = sum(
        1 for card in cards
        if card.last_review is not None and tomorrow <= card.due < day_after
    )

    today_ratings = [rating for at, rating in reviews if at >= today]
    week_ratings = [rating for at, rating in reviews if at >= week_start]

    return Stats(
        stages=stages,
        due_now=0 if queue.early else len(queue.cards),
        due_tomorrow=due_tomorrow,
        reviews_today=len(today_ratings),
        accuracy_today=_accuracy(today_ratings),
        reviews_week=len(week_ratings),
        accuracy_week=_accuracy(week_ratings),
        streak_days=_streak({at.astimezone(tz).date() for at, _ in reviews}, now.astimezone(tz).date()),
    )


def _accuracy(ratings: list[int]) -> float | None:
    if not ratings:
        return None
    return sum(1 for rating in ratings if rating != fsrs.Rating.Again) / len(ratings)


def _streak(review_days: set[date], today: date) -> int:
    """Days in a row with reviews. Today without reviews (yet) doesn't break the streak."""
    day = today if today in review_days else today - timedelta(days=1)
    streak = 0
    while day in review_days:
        streak += 1
        day -= timedelta(days=1)
    return streak

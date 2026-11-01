"""FSRS scheduling helpers."""

from datetime import datetime, timedelta

import fsrs

from language_learning_bot.i18n import t
from language_learning_bot.models.review import ReviewCard

SCHEDULER = fsrs.Scheduler()


def preview(card: ReviewCard, now: datetime) -> dict[fsrs.Rating, timedelta]:
    """Interval until the card is due again for each possible rating (shown on the buttons)."""
    current = card.to_fsrs()
    return {
        rating: SCHEDULER.review_card(current, rating, now)[0].due - now
        for rating in fsrs.Rating
    }


def review(card: ReviewCard, rating: fsrs.Rating, now: datetime) -> timedelta:
    """Apply a rating to the card in place; returns the interval until it's due again."""
    updated, _ = SCHEDULER.review_card(card.to_fsrs(), rating, now)
    card.apply_fsrs(updated)
    return updated.due - now


def format_interval(interval: timedelta) -> str:
    """Compact human interval: 1m, 10m, 5h, 3d, 2mo, 1.5y."""
    minutes = interval.total_seconds() / 60

    if minutes < 60:
        return t("interval.minutes", count=max(1, round(minutes)))
    hours = minutes / 60
    if hours < 24:
        return t("interval.hours", count=round(hours))
    days = hours / 24
    if days < 30:
        return t("interval.days", count=round(days))
    if days < 365:
        return t("interval.months", count=round(days / 30))
    return t("interval.years", count=f"{days / 365:.1f}")

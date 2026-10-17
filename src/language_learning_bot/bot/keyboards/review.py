from datetime import timedelta

import fsrs
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from language_learning_bot.services.review.scheduler import format_interval

REVIEW_PREFIX = "rev:"

SHOW = "show"
RATE = "rate"
STOP = "stop"

RATING_LABELS = {
    fsrs.Rating.Again: "Again",
    fsrs.Rating.Hard: "Hard",
    fsrs.Rating.Good: "Good",
    fsrs.Rating.Easy: "Easy",
}


def callback(action: str, card_id: int | None = None, rating: fsrs.Rating | None = None) -> str:
    parts = [action]
    if card_id is not None:
        parts.append(str(card_id))
    if rating is not None:
        parts.append(str(rating.value))
    return REVIEW_PREFIX + ":".join(parts)


def parse_callback(data: str) -> tuple[str, int | None, fsrs.Rating | None]:
    action, *rest = data.removeprefix(REVIEW_PREFIX).split(":")
    card_id = int(rest[0]) if rest else None
    rating = fsrs.Rating(int(rest[1])) if len(rest) > 1 else None
    return action, card_id, rating


def front_keyboard(card_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👀 Show answer", callback_data=callback(SHOW, card_id))],
        [InlineKeyboardButton("⏹ Stop", callback_data=callback(STOP))],
    ])


def rating_keyboard(card_id: int, intervals: dict[fsrs.Rating, timedelta]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"{label} · {format_interval(intervals[rating])}",
                callback_data=callback(RATE, card_id, rating),
            )
            for rating, label in RATING_LABELS.items()
        ],
        [InlineKeyboardButton("⏹ Stop", callback_data=callback(STOP))],
    ])

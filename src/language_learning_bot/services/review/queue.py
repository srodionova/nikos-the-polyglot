"""Which review card comes next. Pure functions over a user's cards, no database access.

Rules (similar to Anki):
- A card is available from its FSRS due time. Only when nothing else is available,
  cards in the short learning steps (1-10 minutes after rating a new card) may be
  shown up to `learn_ahead` early, so a session doesn't stall waiting for them.
- Each word has two cards (recognition, recall). Once one of them was reviewed today,
  the other waits until tomorrow, so the first answer doesn't give away the second.
- A new word starts with recognition; its recall card unlocks the day after.
- At most `new_allowance` never-reviewed cards are introduced (the daily new-card limit).
- Order: reviews due earliest first, then new cards in the order words were added.
"""

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone, tzinfo

import fsrs

from language_learning_bot.models.review import Direction, ReviewCard

LEARNING_STATES = {fsrs.State.Learning.value, fsrs.State.Relearning.value}


@dataclass
class Queue:
    cards: list[ReviewCard]          # available now, in order
    next_available: datetime | None  # when the next card unlocks, if nothing is available
    early: bool = False              # `cards` are learning cards shown before their due time


def day_start(moment: datetime, tz: tzinfo = timezone.utc) -> datetime:
    """Midnight (in `tz`) of the day `moment` falls on, as an aware datetime."""
    local = moment.astimezone(tz)
    return datetime.combine(local.date(), time.min, tzinfo=tz)


def build_queue(
    cards: list[ReviewCard],
    now: datetime,
    new_allowance: int,
    learn_ahead: timedelta,
    tz: tzinfo = timezone.utc,
) -> Queue:
    """`tz`: the learner's time zone; "today" and "tomorrow" follow their midnight."""

    today = day_start(now, tz)
    tomorrow = day_start(today + timedelta(days=1, hours=12), tz)  # DST-safe next midnight

    reviews: list[ReviewCard] = []
    new: list[ReviewCard] = []
    learning_soon: list[ReviewCard] = []
    upcoming: list[datetime] = []

    for card in cards:
        available_at = _available_at(card, today, tomorrow, new_allowance)
        is_learning = card.last_review is not None and card.state in LEARNING_STATES

        if available_at <= now:
            (new if card.last_review is None else reviews).append(card)
        elif is_learning and available_at <= now + learn_ahead:
            learning_soon.append(card)
        else:
            upcoming.append(available_at)

    reviews.sort(key=lambda card: card.due)
    new.sort(key=lambda card: (card.word.created_at, card.word_id, card.direction != Direction.RECOGNITION))

    # Only one new card per word at a time: the recall sibling unlocks tomorrow anyway
    new_queued = _one_per_word(new)[:max(new_allowance, 0)]
    if len(new_queued) < len(new):
        upcoming.append(tomorrow)

    queued = reviews + new_queued
    if queued:
        return Queue(cards=queued, next_available=None)

    if learning_soon:
        # Nothing else left: rather than make the learner wait a few minutes, show these early
        learning_soon.sort(key=lambda card: card.due)
        return Queue(cards=learning_soon, next_available=None, early=True)

    return Queue(cards=[], next_available=min(upcoming, default=None))


def _available_at(card: ReviewCard, today: datetime, tomorrow: datetime, new_allowance: int) -> datetime:
    available_at = card.due

    sibling = next((other for other in card.word.review_cards if other.id != card.id), None)
    sibling_reviewed_today = (
        sibling is not None and sibling.last_review is not None and sibling.last_review >= today
    )
    if sibling_reviewed_today:
        available_at = max(available_at, tomorrow)

    if card.last_review is None:
        if new_allowance <= 0:
            available_at = max(available_at, tomorrow)
        if card.direction == Direction.RECALL and (sibling is None or sibling.last_review is None):
            # Unlocks the day after its recognition card is first reviewed
            available_at = max(available_at, tomorrow)

    return available_at


def _one_per_word(cards: list[ReviewCard]) -> list[ReviewCard]:
    seen: set[int] = set()
    result = []
    for card in cards:
        if card.word_id not in seen:
            seen.add(card.word_id)
            result.append(card)
    return result

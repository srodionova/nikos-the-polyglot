"""The learner's current review queue, as used by /review, /stats and reminders."""

from datetime import datetime, timedelta

from language_learning_bot.config import settings
from language_learning_bot.models.review import ReviewCard
from language_learning_bot.models.user import User
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.services.review.queue import Queue, build_queue, day_start


async def load_queue(
    repo: ReviewRepository,
    user: User,
    language: str,
    now: datetime,
) -> tuple[list[ReviewCard], Queue]:
    """All of the user's cards in `language` and the queue built from them."""

    cards = await repo.all_cards(user.id, language)
    introduced_today = await repo.count_new_introduced_since(user.id, language, day_start(now, user.tz))

    queue = build_queue(
        cards,
        now,
        new_allowance=settings.new_cards_per_day - introduced_today,
        learn_ahead=timedelta(minutes=settings.learn_ahead_minutes),
        tz=user.tz,
    )
    return cards, queue

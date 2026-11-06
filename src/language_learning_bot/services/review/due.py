"""The learner's current review queue, as used by /review, /stats and reminders."""

from datetime import datetime, timedelta

from language_learning_bot.config import settings
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.models.review import ReviewCard
from language_learning_bot.models.user import User
from language_learning_bot.repositories.reviews import ReviewRepository
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.review.queue import Queue, build_queue, day_start


async def load_queue(
    repo: ReviewRepository,
    user: User,
    language: str,
    now: datetime,
) -> tuple[list[ReviewCard], Queue]:
    """All of the user's cards in `language` and the queue built from them."""

    cards = await repo.all_cards(user.id, language)
    today = day_start(now, user.tz)
    introduced_today = await repo.count_new_introduced_since(user.id, language, today)
    forms_introduced_today = await repo.count_new_introduced_since(user.id, language, today, forms=True)

    profile = STUDY_LANGUAGES[language]
    queue = build_queue(
        cards,
        now,
        new_allowance=settings.new_cards_per_day - introduced_today,
        learn_ahead=timedelta(minutes=settings.learn_ahead_minutes),
        tz=user.tz,
        new_forms_allowance=settings.new_forms_per_day - forms_introduced_today,
        has_forms=lambda card: bool(profile.form_questions(CardData.from_word(card.word))),
    )
    return cards, queue

"""The learner's current review queue, as used by /review, /stats and reminders.

Reviewing one list (/lists) only queues that list's words, and introduces its new words without
the daily limit: the learner chose to study the list now. They still count towards the day's
new words, so /review introduces fewer that day.
"""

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
    word_ids: set[int] | None = None,
) -> tuple[list[ReviewCard], Queue]:
    """All of the user's cards in `language` and the queue built from them.
    `word_ids`: only queue these words (a list), without the daily limits."""

    cards = await repo.all_cards(user.id, language)
    today = day_start(now, user.tz)
    introduced_today = await repo.count_new_introduced_since(user.id, language, today)
    forms_introduced_today = await repo.count_new_introduced_since(user.id, language, today, forms=True)

    new_allowance = settings.new_cards_per_day - introduced_today
    new_forms_allowance = settings.new_forms_per_day - forms_introduced_today
    queued = cards
    if word_ids is not None:
        queued = [card for card in cards if card.word_id in word_ids]
        new_allowance = new_forms_allowance = len(queued)

    profile = STUDY_LANGUAGES[language]
    queue = build_queue(
        queued,
        now,
        new_allowance=new_allowance,
        learn_ahead=timedelta(minutes=settings.learn_ahead_minutes),
        tz=user.tz,
        new_forms_allowance=new_forms_allowance,
        has_forms=lambda card: bool(profile.form_questions(CardData.from_word(card.word))),
    )
    return cards, queue

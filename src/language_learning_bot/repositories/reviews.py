from datetime import date, datetime
from zoneinfo import ZoneInfo

import fsrs
from sqlalchemy import case, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager
from sqlalchemy.orm.attributes import set_committed_value

from language_learning_bot.models.review import Confidence, Direction, QuizMode, ReviewCard, ReviewLog
from language_learning_bot.models.word import Word
from language_learning_bot.services.stats import DailyReviews, summarize_reviews


class ReviewRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def all_cards(
        self,
        user_id: int,
        language: str,
    ) -> list[ReviewCard]:
        """Every review card of the user's words in `language`, with words and sibling cards loaded."""

        result = await self.session.execute(
            select(ReviewCard)
            .join(ReviewCard.word)
            # The queue checks each card's sibling through word.review_cards after the session closes
            .options(contains_eager(ReviewCard.word).selectinload(Word.review_cards))
            .where(
                Word.user_id == user_id,
                Word.language == language,
            )
        )

        return list(result.unique().scalars())

    async def get(
        self,
        card_id: int,
        user_id: int,
    ) -> ReviewCard | None:

        result = await self.session.execute(
            select(ReviewCard)
            .join(ReviewCard.word)
            .options(contains_eager(ReviewCard.word).raiseload(Word.review_cards))
            .where(
                ReviewCard.id == card_id,
                Word.user_id == user_id,
            )
        )

        return result.unique().scalar_one_or_none()

    async def scheduling_cards(
        self, user_id: int, language: str, word_ids: set[int] | None = None,
    ) -> list[ReviewCard]:
        """Load schedule state and form eligibility without examples, notes or a second sibling query."""
        query = (
            select(ReviewCard)
            .join(ReviewCard.word)
            .options(
                contains_eager(ReviewCard.word)
                .load_only(Word.lemma, Word.part_of_speech, Word.translation, Word.forms, Word.created_at)
                .raiseload(Word.review_cards)
            )
            .where(Word.user_id == user_id, Word.language == language)
        )
        if word_ids is not None:
            query = query.where(ReviewCard.word_id.in_(word_ids))
        result = await self.session.scalars(query)
        cards = list(result)
        siblings: dict[int, list[ReviewCard]] = {}
        for card in cards:
            siblings.setdefault(card.word_id, []).append(card)
        for word_cards in siblings.values():
            set_committed_value(word_cards[0].word, "review_cards", word_cards)
        return cards

    async def exists(self, card_id: int, user_id: int) -> bool:
        return bool(await self.session.scalar(
            select(exists().where(ReviewCard.id == card_id, ReviewCard.word_id == Word.id, Word.user_id == user_id))
        ))

    async def count_new_introductions(
        self,
        user_id: int,
        language: str,
        since: datetime,
    ) -> tuple[int, int]:
        """Meaning and forms cards whose first review happened at or after `since`."""

        first_review = (
            select(ReviewLog.reviewed_at)
            .where(ReviewLog.review_card_id == ReviewCard.id)
            .order_by(ReviewLog.reviewed_at)
            .limit(1)
            .scalar_subquery()
        )
        forms = ReviewCard.direction == Direction.FORMS
        result = await self.session.execute(
            select(func.count().filter(~forms), func.count().filter(forms))
            .select_from(ReviewCard)
            .join(ReviewCard.word)
            .where(Word.user_id == user_id, Word.language == language, first_review >= since)
        )

        meaning_count, forms_count = result.one()
        return meaning_count, forms_count

    async def reviews_per_day(
        self,
        user_id: int,
        language: str,
        since: datetime,
        tz: ZoneInfo,
    ) -> DailyReviews:
        """Return at most one row per local day on SQLite, respecting DST and the exact cutoff."""

        history = (
            select(ReviewLog)
            .join(ReviewCard, ReviewCard.id == ReviewLog.review_card_id)
            .join(Word, Word.id == ReviewCard.word_id)
            .where(
                Word.user_id == user_id,
                Word.language == language,
                ReviewLog.reviewed_at >= since,
            )
        )
        if self.session.get_bind().dialect.name != "sqlite":
            result = await self.session.execute(history.with_only_columns(ReviewLog.reviewed_at, ReviewLog.rating))
            return summarize_reviews(((at, rating) for at, rating in result), tz)

        day = (
            func.date(ReviewLog.reviewed_at) if tz.key == "UTC"
            else func.nikos_local_day(ReviewLog.reviewed_at, tz.key)
        )
        correct = func.count().filter(ReviewLog.rating != fsrs.Rating.Again.value)
        result = await self.session.execute(history.with_only_columns(day, func.count(), correct).group_by(day))
        return {date.fromisoformat(day): (count, right) for day, count, right in result}

    async def record(
        self,
        card: ReviewCard,
        rating: int,
        mode: QuizMode,
        reviewed_at: datetime,
        duration_ms: int | None,
        confidence: int | None = None,
    ) -> None:
        """Persist the card's updated FSRS state together with a log entry."""

        self.session.add(ReviewLog(
            review_card_id=card.id,
            rating=rating,
            mode=mode,
            reviewed_at=reviewed_at,
            duration_ms=duration_ms,
            confidence=confidence,
        ))

        await self.session.commit()

    async def leeches(self, min_fail_days: int, limit: int) -> list[tuple[Word, int]]:
        """(word, days it was failed on) for words failed on `min_fail_days` more days than when last helped."""

        fail_days = func.count(func.distinct(func.date(ReviewLog.reviewed_at)))
        result = await self.session.execute(
            select(Word, fail_days)
            .join(ReviewCard, ReviewCard.word_id == Word.id)
            .join(ReviewLog, ReviewLog.review_card_id == ReviewCard.id)
            # Forgetting a past tense isn't forgetting the word: leech help is about the meaning
            .where(ReviewLog.rating == fsrs.Rating.Again.value, ReviewCard.direction != Direction.FORMS)
            .group_by(Word.id)
            .having(fail_days >= Word.leech_fail_days + min_fail_days)
            .order_by(Word.id.desc())
            .limit(limit)
        )

        return [(word, days) for word, days in result.all()]

    async def count_leeches(self, user_id: int, language: str) -> int:
        result = await self.session.execute(
            select(func.count(Word.id)).where(
                Word.user_id == user_id,
                Word.language == language,
                Word.leech_fail_days > 0,
            )
        )

        return result.scalar_one()

    async def sure_answers(self, user_id: int, language: str) -> tuple[int, int]:
        """(flashcards answered feeling sure, how many of those were right)."""

        right = func.sum(case((ReviewLog.rating != fsrs.Rating.Again.value, 1), else_=0))
        result = await self.session.execute(
            select(func.count(ReviewLog.id), right)
            .join(ReviewCard, ReviewCard.id == ReviewLog.review_card_id)
            .join(Word, Word.id == ReviewCard.word_id)
            .where(
                Word.user_id == user_id,
                Word.language == language,
                ReviewLog.confidence == Confidence.SURE.value,
            )
        )

        answers, correct = result.one()
        return answers, correct or 0

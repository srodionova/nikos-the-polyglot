from datetime import datetime

import fsrs
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from language_learning_bot.models.review import Confidence, Direction, QuizMode, ReviewCard, ReviewLog
from language_learning_bot.models.word import Word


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
            .where(
                ReviewCard.id == card_id,
                Word.user_id == user_id,
            )
        )

        return result.unique().scalar_one_or_none()

    async def count_new_introduced_since(
        self,
        user_id: int,
        language: str,
        since: datetime,
        forms: bool = False,
    ) -> int:
        """Word cards (or with `forms`, forms cards) whose very first review happened at or after `since`."""

        first_reviews = (
            select(func.min(ReviewLog.reviewed_at).label("first_review"))
            .join(ReviewCard, ReviewCard.id == ReviewLog.review_card_id)
            .join(Word, Word.id == ReviewCard.word_id)
            .where(
                Word.user_id == user_id,
                Word.language == language,
                (ReviewCard.direction == Direction.FORMS) if forms else (ReviewCard.direction != Direction.FORMS),
            )
            .group_by(ReviewLog.review_card_id)
            .subquery()
        )

        result = await self.session.execute(
            select(func.count()).select_from(first_reviews).where(first_reviews.c.first_review >= since)
        )

        return result.scalar_one()

    async def reviews_since(
        self,
        user_id: int,
        language: str,
        since: datetime,
    ) -> list[tuple[datetime, int]]:
        """(reviewed_at, rating) of every answer since `since`."""

        result = await self.session.execute(
            select(ReviewLog.reviewed_at, ReviewLog.rating)
            .join(ReviewCard, ReviewCard.id == ReviewLog.review_card_id)
            .join(Word, Word.id == ReviewCard.word_id)
            .where(
                Word.user_id == user_id,
                Word.language == language,
                ReviewLog.reviewed_at >= since,
            )
        )

        return [(reviewed_at, rating) for reviewed_at, rating in result]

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

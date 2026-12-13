from typing import Any

import fsrs
from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only, raiseload, selectinload

from language_learning_bot.models.review import WORD_DIRECTIONS, Direction, ReviewCard
from language_learning_bot.models.word import PartOfSpeech, Word
from language_learning_bot.services.stats import MATURE_DAYS, Stage

_SUMMARY_FIELDS = (Word.lemma, Word.part_of_speech, Word.translation, Word.forms)


class WordRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(
        self,
        word_id: int,
        user_id: int,
    ) -> Word | None:

        result = await self.session.execute(
            select(Word).where(
                Word.id == word_id,
                Word.user_id == user_id,
            )
        )

        return result.scalar_one_or_none()

    async def find(
        self,
        user_id: int,
        language: str,
        lemma: str,
        part_of_speech: PartOfSpeech,
    ) -> Word | None:

        result = await self.session.execute(
            select(Word).where(
                Word.user_id == user_id,
                Word.language == language,
                Word.lemma == lemma,
                Word.part_of_speech == part_of_speech,
            )
        )

        return result.scalar_one_or_none()

    async def without_memory_hook(self, limit: int) -> list[Word]:
        """Words still waiting for a memory hook, newest first: just-added words shouldn't queue behind old ones."""

        result = await self.session.execute(
            select(Word).where(Word.memory_hook.is_(None)).order_by(Word.id.desc()).limit(limit)
        )

        return list(result.scalars())

    async def with_unchecked_examples(self, limit: int) -> list[Word]:
        """Words the example job hasn't looked at, newest first."""

        result = await self.session.execute(
            select(Word).where(Word.examples_checked.is_(False)).order_by(Word.id.desc()).limit(limit)
        )

        return list(result.scalars())

    async def create(
        self,
        user_id: int,
        language: str,
        native_language: str,
        lemma: str,
        part_of_speech: PartOfSpeech,
        translation: str,
        forms: dict[str, Any] | None = None,
        examples: list[dict[str, str]] | None = None,
        notes: str | None = None,
    ) -> Word:
        """Save a word with one review card per direction, all due now.

        Every word gets a forms card; the queue leaves it out while the word has no forms to ask.
        """

        word = Word(
            user_id=user_id,
            language=language,
            native_language=native_language,
            lemma=lemma,
            part_of_speech=part_of_speech,
            translation=translation,
            forms=forms or {},
            examples=examples or [],
            notes=notes,
            review_cards=[
                ReviewCard(direction=direction)
                for direction in Direction
            ],
        )

        self.session.add(word)

        await self.session.commit()

        return word

    async def list_all(
        self,
        user_id: int,
        language: str,
    ) -> list[Word]:
        """All of the user's words in `language`, most recently added first."""

        result = await self.session.execute(
            select(Word)
            .where(
                Word.user_id == user_id,
                Word.language == language,
            )
            .order_by(Word.created_at.desc(), Word.id.desc())
        )

        return list(result.scalars())

    async def update(
        self,
        word: Word,
        **fields: Any,
    ) -> Word:
        """Change fields of a saved word. Raises IntegrityError if it would duplicate another word."""

        for name, value in fields.items():
            setattr(word, name, value)

        await self.session.commit()

        return word

    async def distractor_words(self, user_id: int, language: str, exclude: int) -> list[Word]:
        result = await self.session.scalars(
            select(Word)
            .options(load_only(*_SUMMARY_FIELDS), raiseload(Word.review_cards))
            .where(Word.user_id == user_id, Word.language == language, Word.id != exclude)
        )
        return list(result)

    async def vocabulary_rows(
        self, user_id: int, language: str, *, offset: int = 0, limit: int | None = None,
    ) -> list[Word]:
        result = await self.session.scalars(
            select(Word)
            .options(
                load_only(*_SUMMARY_FIELDS),
                selectinload(Word.review_cards.and_(ReviewCard.direction.in_(WORD_DIRECTIONS)))
                .load_only(ReviewCard.direction, ReviewCard.last_review, ReviewCard.state, ReviewCard.stability),
            )
            .where(Word.user_id == user_id, Word.language == language)
            .order_by(Word.created_at.desc(), Word.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(result)

    @staticmethod
    def _vocabulary_stages(user_id: int, language: str):
        reviewed = ReviewCard.last_review.is_not(None)
        in_review = and_(reviewed, ReviewCard.state == fsrs.State.Review.value)
        total = func.count(ReviewCard.id)
        stage = case(
            (func.count(ReviewCard.id).filter(reviewed) == 0, Stage.NEW.value),
            (func.count(ReviewCard.id).filter(in_review) < total, Stage.LEARNING.value),
            (func.count(ReviewCard.id).filter(ReviewCard.stability >= MATURE_DAYS) == total, Stage.MATURE.value),
            else_=Stage.YOUNG.value,
        )
        return (
            select(Word.id, Word.created_at, stage.label("stage"))
            .outerjoin(ReviewCard, and_(ReviewCard.word_id == Word.id, ReviewCard.direction.in_(WORD_DIRECTIONS)))
            .where(Word.user_id == user_id, Word.language == language)
            .group_by(Word.id, Word.created_at)
            .subquery()
        )

    async def vocabulary_stage_counts(self, user_id: int, language: str) -> dict[Stage, int]:
        stages = self._vocabulary_stages(user_id, language)
        result = await self.session.execute(select(stages.c.stage, func.count()).group_by(stages.c.stage))
        return {Stage(stage): count for stage, count in result}

    async def vocabulary_stage_page(
        self, user_id: int, language: str, stage: Stage, page: int, page_size: int,
    ) -> tuple[int, int, list[Word]]:
        stages = self._vocabulary_stages(user_id, language)
        matching = stages.c.stage == stage.value
        count = await self.session.scalar(select(func.count()).select_from(stages).where(matching))
        if not count:
            return 0, 0, []
        page = min(max(page, 0), (count - 1) // page_size)
        result = await self.session.scalars(
            select(Word)
            .join(stages, Word.id == stages.c.id)
            .options(load_only(*_SUMMARY_FIELDS), raiseload(Word.review_cards))
            .where(matching)
            .order_by(stages.c.created_at.desc(), stages.c.id.desc())
            .offset(page * page_size)
            .limit(page_size)
        )
        return count, page, list(result)

    async def count(
        self,
        user_id: int,
        language: str,
    ) -> int:

        result = await self.session.execute(
            select(func.count(Word.id)).where(
                Word.user_id == user_id,
                Word.language == language,
            )
        )

        return result.scalar_one()

    async def delete(
        self,
        word: Word,
    ) -> None:

        await self.session.delete(word)

        await self.session.commit()

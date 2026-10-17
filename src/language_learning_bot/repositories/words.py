from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from language_learning_bot.models.review import Direction, ReviewCard
from language_learning_bot.models.word import PartOfSpeech, Word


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
        """Save a word with one review card per direction, both due now."""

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

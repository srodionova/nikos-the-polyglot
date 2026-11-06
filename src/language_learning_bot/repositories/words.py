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

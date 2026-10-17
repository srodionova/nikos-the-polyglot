from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from language_learning_bot.db.types import utcnow
from language_learning_bot.models.missing_word import MissingWord
from language_learning_bot.services.dictionary.normalize import normalize


class MissingWordRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def record(
        self,
        user_id: int,
        language: str,
        text: str,
    ) -> MissingWord:
        """Add the word, or count one more lookup if it's already listed."""

        key = normalize(text)
        result = await self.session.execute(
            select(MissingWord).where(
                MissingWord.user_id == user_id,
                MissingWord.language == language,
                MissingWord.key == key,
            )
        )
        missing = result.scalar_one_or_none()

        if missing is None:
            missing = MissingWord(user_id=user_id, language=language, text=text, key=key)
            self.session.add(missing)
        else:
            missing.text = text
            missing.lookups += 1
            missing.last_seen = utcnow()

        await self.session.commit()

        return missing

    async def list(
        self,
        user_id: int,
        language: str,
    ) -> list[MissingWord]:
        """Most looked-up first, then most recent."""

        result = await self.session.execute(
            select(MissingWord)
            .where(
                MissingWord.user_id == user_id,
                MissingWord.language == language,
            )
            .order_by(MissingWord.lookups.desc(), MissingWord.last_seen.desc())
        )

        return list(result.scalars())

    async def resolve(
        self,
        user_id: int,
        language: str,
        text: str,
    ) -> None:
        """Remove the word once a lookup for it succeeds."""

        await self.session.execute(
            delete(MissingWord).where(
                MissingWord.user_id == user_id,
                MissingWord.language == language,
                MissingWord.key == normalize(text),
            )
        )

        await self.session.commit()

    async def clear(
        self,
        user_id: int,
        language: str,
    ) -> None:

        await self.session.execute(
            delete(MissingWord).where(
                MissingWord.user_id == user_id,
                MissingWord.language == language,
            )
        )

        await self.session.commit()

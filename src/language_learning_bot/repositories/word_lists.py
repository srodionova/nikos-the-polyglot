from collections.abc import Iterable
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from language_learning_bot.db.types import utcnow
from language_learning_bot.models.word import Word
from language_learning_bot.models.word_list import WordList, WordListItem


class WordListRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(self, user_id: int, language: str, name: str) -> WordList:
        """Raises IntegrityError if the user has a list of that name already."""

        word_list = WordList(user_id=user_id, language=language, name=name)
        self.session.add(word_list)
        await self.session.commit()
        return word_list

    async def create_with_free_name(self, user_id: int, language: str, name: str) -> WordList:
        """Like create(), but "Kitchen" becomes "Kitchen (2)" if there's a Kitchen already."""

        taken = set(await self.session.scalars(
            select(WordList.name).where(WordList.user_id == user_id, WordList.language == language)
        ))
        free = name
        number = 2
        while free in taken:
            free, number = f"{name} ({number})", number + 1
        return await self.create(user_id, language, free)

    async def get(self, list_id: int, user_id: int) -> WordList | None:
        return await self.session.scalar(
            select(WordList).where(WordList.id == list_id, WordList.user_id == user_id)
        )

    async def with_counts(self, user_id: int, language: str) -> list[tuple[WordList, int]]:
        """The user's lists in `language` with how many words each has, newest first."""

        result = await self.session.execute(
            select(WordList, func.count(WordListItem.word_id))
            .outerjoin(WordListItem, WordListItem.list_id == WordList.id)
            .where(WordList.user_id == user_id, WordList.language == language)
            .group_by(WordList.id)
            .order_by(WordList.created_at.desc(), WordList.id.desc())
        )
        return [(word_list, count) for word_list, count in result]

    async def word_ids(self, list_id: int) -> set[int]:
        return set(await self.session.scalars(
            select(WordListItem.word_id).where(WordListItem.list_id == list_id)
        ))

    async def words(self, list_id: int) -> list[Word]:
        """The list's words in the order they were added."""

        result = await self.session.scalars(
            select(Word)
            .join(WordListItem, WordListItem.word_id == Word.id)
            .where(WordListItem.list_id == list_id)
            .order_by(WordListItem.added_at, Word.id)
        )
        return list(result)

    async def add_words(self, list_id: int, word_ids: Iterable[int]) -> int:
        """Put the words in the list; ones already there are left alone. Returns how many were new."""

        before = len(await self.word_ids(list_id))
        now = utcnow()
        # A microsecond apart, so the list keeps the order they were given in
        rows = [
            {"list_id": list_id, "word_id": word_id, "added_at": now + timedelta(microseconds=position)}
            for position, word_id in enumerate(dict.fromkeys(word_ids))
        ]
        if rows:
            await self.session.execute(insert(WordListItem).values(rows).on_conflict_do_nothing())
            await self.session.commit()
        return len(await self.word_ids(list_id)) - before

    async def remove_words(self, list_id: int, word_ids: Iterable[int]) -> None:
        await self.session.execute(
            delete(WordListItem).where(WordListItem.list_id == list_id, WordListItem.word_id.in_(list(word_ids)))
        )
        await self.session.commit()

    async def rename(self, word_list: WordList, name: str) -> WordList:
        """Raises IntegrityError if the user has a list of that name already."""

        word_list.name = name
        await self.session.commit()
        return word_list

    async def delete(self, word_list: WordList) -> None:
        """The list goes; its words stay."""

        await self.session.delete(word_list)
        await self.session.commit()

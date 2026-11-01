from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from language_learning_bot.models.user import User


class UserRepository:

    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_by_telegram_id(
        self,
        telegram_id: int,
    ) -> User | None:

        result = await self.session.execute(
            select(User).where(
                User.telegram_id == telegram_id
            )
        )

        return result.scalar_one_or_none()

    async def create(
        self,
        telegram_id: int,
        username: str | None,
        first_name: str | None,
    ) -> User:

        user = User(
            telegram_id=telegram_id,
            username=username,
            first_name=first_name,
        )

        self.session.add(user)

        await self.session.commit()

        await self.session.refresh(user)

        return user
    async def get_or_create(
        self,
        telegram_id: int,
        username: str | None,
        first_name: str | None,
    ) -> User:

        user = await self.get_by_telegram_id(telegram_id)

        if user is None:
            user = await self.create(telegram_id, username, first_name)

        return user

    async def update(
        self,
        user: User,
        **fields,
    ) -> User:

        for name, value in fields.items():
            setattr(user, name, value)

        await self.session.commit()

        return user

    async def with_native_language(self) -> list[User]:
        result = await self.session.execute(select(User).where(User.native_language.is_not(None)))

        return list(result.scalars())

    async def with_reminders(self) -> list[User]:

        result = await self.session.execute(
            select(User).where(
                User.reminder_hour.is_not(None)
            )
        )

        return list(result.scalars())

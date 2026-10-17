from sqlalchemy import BigInteger
from sqlalchemy.orm import Mapped, mapped_column

from language_learning_bot.db.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )

    telegram_id: Mapped[int] = mapped_column(
        BigInteger,
        unique=True,
        index=True,
        nullable=False,
    )

    username: Mapped[str | None] = mapped_column(
        nullable=True,
    )

    first_name: Mapped[str | None] = mapped_column(
        nullable=True,
    )
    # Language codes (ISO 639-1), set during onboarding
    study_language: Mapped[str | None] = mapped_column(
        nullable=True,
    )

    native_language: Mapped[str | None] = mapped_column(
        nullable=True,
    )

    @property
    def is_onboarded(self) -> bool:
        return bool(self.study_language and self.native_language)

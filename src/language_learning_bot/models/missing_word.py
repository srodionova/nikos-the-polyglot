from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from language_learning_bot.db.base import Base
from language_learning_bot.db.types import UTCDateTime, utcnow


class MissingWord(Base):
    """A word the user looked up that the offline dictionary doesn't have.

    Kept so these can be described later by a source that can (e.g. the agent).
    """

    __tablename__ = "missing_words"
    __table_args__ = (
        UniqueConstraint("user_id", "language", "key", name="uq_missing_words_user_language_key"),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )

    language: Mapped[str] = mapped_column(String(8))

    # As the user typed it (latest spelling)
    text: Mapped[str]

    # Normalized (no accents, lowercase): "Εγραψα" and "έγραψα" are one entry
    key: Mapped[str]

    lookups: Mapped[int] = mapped_column(default=1)

    first_seen: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
    )

    last_seen: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
    )

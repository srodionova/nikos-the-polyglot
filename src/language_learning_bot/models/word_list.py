from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from language_learning_bot.db.base import Base
from language_learning_bot.db.types import UTCDateTime, utcnow


class WordList(Base):
    """A named list of the user's saved words ("Travel", "Slang: top 50"), reviewed on its own.

    A word can be in several lists; deleting a list keeps its words.
    """

    __tablename__ = "word_lists"
    __table_args__ = (
        UniqueConstraint("user_id", "language", "name", name="uq_word_lists_user_language_name"),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )

    # Language of the words (ISO 639-1), e.g. "el"
    language: Mapped[str] = mapped_column(String(8))

    name: Mapped[str]

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
    )


class WordListItem(Base):
    __tablename__ = "word_list_items"

    list_id: Mapped[int] = mapped_column(
        ForeignKey("word_lists.id", ondelete="CASCADE"),
        primary_key=True,
    )

    # Deleting the word takes it out of its lists
    word_id: Mapped[int] = mapped_column(
        ForeignKey("words.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )

    added_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
    )

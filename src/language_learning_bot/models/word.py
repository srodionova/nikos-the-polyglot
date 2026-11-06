from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from sqlalchemy import JSON, Enum, ForeignKey, String, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column, relationship

from language_learning_bot.db.base import Base
from language_learning_bot.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from language_learning_bot.models.review import ReviewCard


class PartOfSpeech(StrEnum):
    NOUN = "noun"
    VERB = "verb"
    ADJECTIVE = "adjective"
    ADVERB = "adverb"
    OTHER = "other"  # phrases, prepositions, conjunctions...


class Word(Base):
    """A vocabulary card owned by one user.

    `forms` holds grammar forms whose shape depends on the language and
    part of speech, e.g. for a Greek verb:
        {"present": "γράφω", "aorist": "έγραψα", "future": "θα γράψω"}

    `examples` is a list of {"text": ..., "translation": ...}.
    """

    __tablename__ = "words"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "language", "lemma", "part_of_speech",
            name="uq_words_user_language_lemma_pos",
        ),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )

    # Language being studied (ISO 639-1), e.g. "el"
    language: Mapped[str] = mapped_column(String(8))

    # Language of `translation` and example translations, e.g. "en"
    native_language: Mapped[str] = mapped_column(String(8))

    # Dictionary form, e.g. "γράφω" for a verb, "δρόμος" for a noun
    lemma: Mapped[str]

    part_of_speech: Mapped[PartOfSpeech] = mapped_column(
        Enum(
            PartOfSpeech,
            native_enum=False,
            length=20,
            values_callable=lambda e: [member.value for member in e],
        ),
    )

    translation: Mapped[str]

    forms: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
    )

    examples: Mapped[list[dict[str, str]]] = mapped_column(
        JSON,
        default=list,
    )

    notes: Mapped[str | None] = mapped_column(
        nullable=True,
    )

    # Filled in by a background job (services/memory_hooks.py): NULL until then, "" if skipped
    # A background job looked for examples (services/examples.py); never set means not yet
    examples_checked: Mapped[bool] = mapped_column(
        default=False,
        server_default=false(),
    )

    emoji: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
    )

    memory_hook: Mapped[str | None] = mapped_column(
        nullable=True,
    )

    # Hooks the learner turned down with 👎, so the next one tries a different idea
    rejected_hooks: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        server_default="[]",
    )

    # A line telling a keeps-being-forgotten word from a look-alike (services/leeches.py)
    leech_hint: Mapped[str | None] = mapped_column(
        nullable=True,
    )

    # Days the word had been failed on when it last got help; 0: it never needed any
    leech_fail_days: Mapped[int] = mapped_column(
        default=0,
        server_default="0",
    )

    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
    )

    review_cards: Mapped[list["ReviewCard"]] = relationship(
        back_populates="word",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

from datetime import datetime
from enum import IntEnum, StrEnum
from typing import TYPE_CHECKING

import fsrs
from sqlalchemy import Enum, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from language_learning_bot.db.base import Base
from language_learning_bot.db.types import UTCDateTime, utcnow

if TYPE_CHECKING:
    from language_learning_bot.models.word import Word


def _str_enum(enum_cls: type[StrEnum]) -> Enum:
    return Enum(
        enum_cls,
        native_enum=False,
        length=20,
        values_callable=lambda e: [member.value for member in e],
    )


class Direction(StrEnum):
    RECOGNITION = "recognition"  # target language -> native (see γράφω, recall "to write")
    RECALL = "recall"            # native -> target language (see "to write", recall γράφω)
    FORMS = "forms"              # see γράφω, type a form: past έγραψα, future θα γράψω (words with forms only)


# The two cards that ask for the word's meaning; FORMS asks for its grammar
WORD_DIRECTIONS = (Direction.RECOGNITION, Direction.RECALL)


class QuizMode(StrEnum):
    FLASHCARD = "flashcard"
    MULTIPLE_CHOICE = "multiple_choice"
    FILL_GAP = "fill_gap"
    TYPING = "typing"
    FORM = "form"  # type a grammar form of the word: forms cards, and practice
    DICTATION = "dictation"  # practice only: type the word you hear
    SPELLING = "spelling"
    SPELLING_HARD = "spelling_hard"
    COLLOCATION = "collocation"
    DEFINITION = "definition"


class Confidence(IntEnum):
    """How sure the learner felt before seeing a flashcard's answer."""

    NO_IDEA = 1
    MAYBE = 2
    SURE = 3


class ReviewCard(Base):
    """Spaced-repetition state of one word in one direction (or of its forms).

    Columns mirror fsrs.Card so it can be converted both ways.
    """

    __tablename__ = "review_cards"
    __table_args__ = (
        UniqueConstraint("word_id", "direction", name="uq_review_cards_word_direction"),
    )

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )

    word_id: Mapped[int] = mapped_column(
        ForeignKey("words.id", ondelete="CASCADE"),
        index=True,
    )

    direction: Mapped[Direction] = mapped_column(_str_enum(Direction))

    # fsrs.State value: 1 = Learning, 2 = Review, 3 = Relearning
    state: Mapped[int] = mapped_column(default=fsrs.State.Learning.value)

    step: Mapped[int | None] = mapped_column(default=0)

    stability: Mapped[float | None]

    difficulty: Mapped[float | None]

    due: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
        index=True,
    )

    last_review: Mapped[datetime | None] = mapped_column(UTCDateTime)

    word: Mapped["Word"] = relationship(
        back_populates="review_cards",
        lazy="joined",
    )

    def to_fsrs(self) -> fsrs.Card:
        return fsrs.Card(
            card_id=self.id,
            state=fsrs.State(self.state),
            step=self.step,
            stability=self.stability,
            difficulty=self.difficulty,
            due=self.due,
            last_review=self.last_review,
        )

    def apply_fsrs(self, card: fsrs.Card) -> None:
        self.state = card.state.value
        self.step = card.step
        self.stability = card.stability
        self.difficulty = card.difficulty
        self.due = card.due
        self.last_review = card.last_review


class ReviewLog(Base):
    """One answer given during review. Used for stats and quiz mode selection."""

    __tablename__ = "review_logs"
    __table_args__ = (Index("ix_review_logs_card_reviewed_at", "review_card_id", "reviewed_at"),)

    id: Mapped[int] = mapped_column(
        primary_key=True,
        autoincrement=True,
    )

    review_card_id: Mapped[int] = mapped_column(
        ForeignKey("review_cards.id", ondelete="CASCADE"),
    )

    # fsrs.Rating value: 1 = Again, 2 = Hard, 3 = Good, 4 = Easy
    rating: Mapped[int]

    mode: Mapped[QuizMode] = mapped_column(_str_enum(QuizMode))

    reviewed_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        default=utcnow,
    )

    # Milliseconds from showing the card to answering
    duration_ms: Mapped[int | None]

    # Confidence value, for flashcards
    confidence: Mapped[int | None]

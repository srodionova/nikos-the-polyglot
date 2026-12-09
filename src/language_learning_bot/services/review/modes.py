"""Which quiz mode a review card gets, based on how well the learner knows it."""

import fsrs

from language_learning_bot.models.review import Direction, QuizMode, ReviewCard
from language_learning_bot.services.cards.models import CardData, Example

# FSRS stability ~ days until recall probability drops to 90%
FILL_GAP_FROM_DAYS = 5
SPELLING_FROM_DAYS = 3
HARD_SPELLING_FROM_DAYS = 5
SPELLING_UNTIL_DAYS = 10
TYPING_FROM_DAYS = 20

MULTIPLE_CHOICE_OPTIONS = 4


def choose_mode(
    card: ReviewCard, *, can_multiple_choice: bool, can_fill_gap: bool, can_spell: bool = False,
) -> QuizMode:
    """
    New and learning cards: flashcard (the learner needs to see the answer first).
    Recognition (target -> native): multiple choice, as free-typed translations can't be graded.
    Recall (native -> target): multiple choice, spelling, fill the gap, then typing as stability grows.
    Forms: always a typed form.
    """
    if card.direction == Direction.FORMS:
        return QuizMode.FORM

    is_learning = card.last_review is None or card.state != fsrs.State.Review.value
    if is_learning:
        return QuizMode.FLASHCARD

    stability = card.stability or 0

    if card.direction == Direction.RECALL:
        if stability >= TYPING_FROM_DAYS:
            return QuizMode.TYPING
        if can_spell and SPELLING_FROM_DAYS <= stability < SPELLING_UNTIL_DAYS:
            return QuizMode.SPELLING_HARD if stability >= HARD_SPELLING_FROM_DAYS else QuizMode.SPELLING
        if stability >= FILL_GAP_FROM_DAYS:
            return QuizMode.FILL_GAP if can_fill_gap else QuizMode.TYPING

    return QuizMode.MULTIPLE_CHOICE if can_multiple_choice else QuizMode.FLASHCARD


def gap_example(card: CardData) -> Example | None:
    """First example in which the word's form can be blanked out."""
    for example in card.examples:
        if example.word_form and example.word_form in example.text:
            return example
    return None


def short_translation(translation: str, limit: int = 40) -> str:
    """First meaning only, for answer buttons: 'to write, pen; to record' -> 'to write'."""
    first = translation.split(";")[0].split(",")[0].strip()
    return first if len(first) <= limit else first[:limit - 1] + "…"

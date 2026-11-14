"""Practice rounds: quiz any words in a chosen mode, outside the FSRS schedule."""

import random
from enum import StrEnum

from language_learning_bot.i18n import t
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.models.review import WORD_DIRECTIONS, Direction, QuizMode, ReviewCard
from language_learning_bot.models.word import Word
from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.review.modes import MULTIPLE_CHOICE_OPTIONS, gap_example

ROUND_SIZE = 10


class PracticeMode(StrEnum):
    MIXED = "mixed"
    MULTIPLE_CHOICE = "mc"
    FILL_GAP = "gap"
    TYPING = "typing"
    FORMS = "forms"
    DICTATION = "dictation"


class NotEnoughWords(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def plan_round(
    cards: list[ReviewCard],
    mode: PracticeMode,
    language: LanguageProfile,
    rng: random.Random,
    size: int = ROUND_SIZE,
    word_ids: set[int] | None = None,
) -> list[tuple[ReviewCard, QuizMode]]:
    """Up to `size` (card, quiz mode) pairs, one per word, in random order.
    `word_ids`: only ask these words (a list); multiple choice still takes wrong answers from all of them.

    Fill the gap, typing, forms and dictation ask for the target-language word, so they use recall cards;
    multiple choice picks a random direction. Raises NotEnoughWords.
    """
    words: dict[int, Word] = {card.word_id: card.word for card in cards}
    enough_for_choice = len(words) >= MULTIPLE_CHOICE_OPTIONS

    items = []
    for word in words.values():
        if word_ids is not None and word.id not in word_ids:
            continue
        modes = _possible_modes(word, language, enough_for_choice)
        if mode is PracticeMode.MIXED:
            # Dictation needs headphones or a quiet room, so it's only asked for by name
            modes = [m for m in modes if m != QuizMode.DICTATION]
        else:
            modes = [m for m in modes if m == _QUIZ_MODES[mode]]
        if not modes:
            continue

        quiz_mode = rng.choice(modes)
        direction = (
            rng.choice(WORD_DIRECTIONS) if quiz_mode == QuizMode.MULTIPLE_CHOICE else Direction.RECALL
        )
        card = next(card for card in word.review_cards if card.direction == direction)
        items.append((card, quiz_mode))

    if not items:
        raise NotEnoughWords(t(_NOT_ENOUGH[mode], options=MULTIPLE_CHOICE_OPTIONS))

    rng.shuffle(items)
    return items[:size]


_QUIZ_MODES = {
    PracticeMode.MULTIPLE_CHOICE: QuizMode.MULTIPLE_CHOICE,
    PracticeMode.FILL_GAP: QuizMode.FILL_GAP,
    PracticeMode.TYPING: QuizMode.TYPING,
    PracticeMode.FORMS: QuizMode.FORM,
    PracticeMode.DICTATION: QuizMode.DICTATION,
}

_NOT_ENOUGH = {
    PracticeMode.MIXED: "practice.add_words_first",
    PracticeMode.MULTIPLE_CHOICE: "practice.needs_choices",
    PracticeMode.FILL_GAP: "practice.needs_examples",
    PracticeMode.TYPING: "practice.add_words_first",
    PracticeMode.FORMS: "practice.needs_forms",
    PracticeMode.DICTATION: "practice.add_words_first",
}


def _possible_modes(word: Word, language: LanguageProfile, enough_for_choice: bool) -> list[QuizMode]:
    modes = [QuizMode.TYPING, QuizMode.DICTATION]
    if enough_for_choice:
        modes.append(QuizMode.MULTIPLE_CHOICE)
    card = CardData.from_word(word)
    if gap_example(card) is not None:
        modes.append(QuizMode.FILL_GAP)
    if language.form_questions(card):
        modes.append(QuizMode.FORM)
    return modes

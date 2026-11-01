"""Practice rounds: quiz any words in a chosen mode, outside the FSRS schedule."""

import random
from enum import StrEnum

from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.models.review import Direction, QuizMode, ReviewCard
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
) -> list[tuple[ReviewCard, QuizMode]]:
    """Up to `size` (card, quiz mode) pairs, one per word, in random order.

    Fill the gap, typing, forms and dictation ask for the target-language word, so they use recall cards;
    multiple choice picks a random direction. Raises NotEnoughWords.
    """
    words: dict[int, Word] = {card.word_id: card.word for card in cards}
    enough_for_choice = len(words) >= MULTIPLE_CHOICE_OPTIONS

    items = []
    for word in words.values():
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
            rng.choice(list(Direction)) if quiz_mode == QuizMode.MULTIPLE_CHOICE else Direction.RECALL
        )
        card = next(card for card in word.review_cards if card.direction == direction)
        items.append((card, quiz_mode))

    if not items:
        raise NotEnoughWords(_NOT_ENOUGH[mode])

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
    PracticeMode.MIXED: "Add a few words first: send me any word to add it.",
    PracticeMode.MULTIPLE_CHOICE: f"Multiple choice needs at least {MULTIPLE_CHOICE_OPTIONS} words in your list.",
    PracticeMode.FILL_GAP: "None of your words has an example sentence to fill in yet.",
    PracticeMode.TYPING: "Add a few words first: send me any word to add it.",
    PracticeMode.FORMS: "None of your words has forms to practise yet.",
    PracticeMode.DICTATION: "Add a few words first: send me any word to add it.",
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

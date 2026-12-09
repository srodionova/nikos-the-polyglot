import fsrs
import pytest

from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.models import Direction, PartOfSpeech, QuizMode, ReviewCard
from language_learning_bot.services.cards.models import CardData, Example
from language_learning_bot.services.review.grading import Verdict, grade
from language_learning_bot.services.review.modes import choose_mode, gap_example, short_translation

greek = STUDY_LANGUAGES["el"]


def card(direction: Direction, state: fsrs.State = fsrs.State.Review, stability: float = 10, reviewed=True):
    return ReviewCard(
        direction=direction, state=state.value, stability=stability,
        last_review=object() if reviewed else None,
    )


@pytest.mark.parametrize(("direction", "state", "stability", "reviewed", "expected"), [
    (Direction.RECOGNITION, fsrs.State.Learning, None, False, QuizMode.FLASHCARD),   # new
    (Direction.RECALL, fsrs.State.Learning, 0.5, True, QuizMode.FLASHCARD),          # learning step
    (Direction.RECALL, fsrs.State.Relearning, 3, True, QuizMode.FLASHCARD),          # forgot it
    (Direction.RECOGNITION, fsrs.State.Review, 2, True, QuizMode.MULTIPLE_CHOICE),
    (Direction.RECOGNITION, fsrs.State.Review, 5, True, QuizMode.MULTIPLE_CHOICE),
    (Direction.RECOGNITION, fsrs.State.Review, 100, True, QuizMode.MULTIPLE_CHOICE),
    (Direction.RECALL, fsrs.State.Review, 2, True, QuizMode.MULTIPLE_CHOICE),
    (Direction.RECALL, fsrs.State.Review, 3, True, QuizMode.SPELLING),
    (Direction.RECALL, fsrs.State.Review, 5, True, QuizMode.SPELLING_HARD),
    (Direction.RECALL, fsrs.State.Review, 10, True, QuizMode.FILL_GAP),
    (Direction.RECALL, fsrs.State.Review, 40, True, QuizMode.TYPING),
])
def test_choose_mode(direction, state, stability, reviewed, expected):
    review_card = card(direction, state, stability, reviewed)

    assert choose_mode(review_card, can_multiple_choice=True, can_fill_gap=True, can_spell=True) == expected


def test_mode_fallbacks():
    assert choose_mode(card(Direction.RECOGNITION, stability=2), can_multiple_choice=False, can_fill_gap=True) \
        == QuizMode.FLASHCARD
    assert choose_mode(card(Direction.RECALL, stability=10), can_multiple_choice=True, can_fill_gap=False) \
        == QuizMode.TYPING
    assert choose_mode(card(Direction.RECALL, stability=5), can_multiple_choice=True, can_fill_gap=True,
                       can_spell=False) == QuizMode.FILL_GAP


def test_gap_example_needs_the_word_in_the_sentence():
    data = CardData(
        lemma="γράφω", part_of_speech=PartOfSpeech.VERB, translation="to write",
        examples=[
            Example(text="Something else.", translation="x", word_form=""),
            Example(text="Χθες έγραψα.", translation="Yesterday I wrote.", word_form="έγραψα"),
        ],
    )

    assert gap_example(data).word_form == "έγραψα"


def test_short_translation():
    assert short_translation("to write, pen; to record") == "to write"
    assert len(short_translation("a" * 100)) == 40


@pytest.mark.parametrize(("answer", "expected", "verdict"), [
    ("γράφω", "γράφω", Verdict.CORRECT),
    ("  Γράφω. ", "γράφω", Verdict.CORRECT),        # case, spaces, punctuation
    ("γραφω", "γράφω", Verdict.ACCENT),
    ("γρφω", "γράφω", Verdict.TYPO),
    ("ξέρω", "γράφω", Verdict.WRONG),
    ("ο δρόμος", "ο δρόμος", Verdict.CORRECT),
    ("δρόμος", "ο δρόμος", Verdict.CORRECT),        # article optional
    ("η δρόμος", "ο δρόμος", Verdict.ARTICLE),
    ("πω", "πει", Verdict.WRONG),                   # short words: no typo tolerance
])
def test_grade(answer, expected, verdict):
    assert grade(answer, expected, greek).verdict == verdict


def test_grade_right_word_wrong_form():
    result = grade("γράφω", "έγραψα", greek, lemma="γράφω")

    assert result.verdict == Verdict.FORM
    assert result.rating == fsrs.Rating.Hard

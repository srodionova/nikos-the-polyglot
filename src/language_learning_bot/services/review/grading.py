"""Grading typed answers, forgiving the mistakes that don't mean the word was forgotten."""

import unicodedata
from dataclasses import dataclass
from enum import StrEnum

import fsrs

from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.services.dictionary.normalize import normalize

# Below this length a one-letter difference is usually a different word
TYPO_MIN_LENGTH = 5


class Verdict(StrEnum):
    CORRECT = "correct"
    ACCENT = "accent"        # right letters, wrong or missing accents
    ARTICLE = "article"      # right noun, wrong article
    FORM = "form"            # right word, wrong inflected form (fill the gap)
    TYPO = "typo"            # one letter off
    WRONG = "wrong"


RATINGS = {
    Verdict.CORRECT: fsrs.Rating.Good,
    Verdict.ACCENT: fsrs.Rating.Hard,
    Verdict.ARTICLE: fsrs.Rating.Hard,
    Verdict.FORM: fsrs.Rating.Hard,
    Verdict.TYPO: fsrs.Rating.Hard,
    Verdict.WRONG: fsrs.Rating.Again,
}


@dataclass
class Grade:
    verdict: Verdict
    rating: fsrs.Rating


def grade(
    answer: str,
    expected: str,
    language: LanguageProfile,
    lemma: str | None = None,
) -> Grade:
    """Compare a typed `answer` with `expected`.

    `lemma`: the dictionary form, when `expected` is an inflected form (fill the gap);
    typing the lemma instead counts as "right word, wrong form".
    """
    answer_article, answer_word = language.split_article(_clean(answer))
    expected_article, expected_word = language.split_article(_clean(expected))

    verdict = _compare(answer_word, expected_word)

    if verdict is Verdict.WRONG and lemma and normalize(answer_word) == normalize(_clean(lemma)):
        verdict = Verdict.FORM

    if verdict is Verdict.CORRECT and answer_article and expected_article and answer_article != expected_article:
        verdict = Verdict.ARTICLE

    return Grade(verdict, RATINGS[verdict])


def _compare(answer: str, expected: str) -> Verdict:
    if answer == expected:
        return Verdict.CORRECT
    if normalize(answer) == normalize(expected):
        return Verdict.ACCENT
    if len(expected) >= TYPO_MIN_LENGTH and _edit_distance(normalize(answer), normalize(expected)) <= 1:
        return Verdict.TYPO
    return Verdict.WRONG


def _clean(text: str) -> str:
    """Case-insensitive, NFC, single spaces, no trailing punctuation."""
    text = unicodedata.normalize("NFC", text).casefold()
    return " ".join(text.split()).strip(".!?;·")


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein distance."""
    previous = list(range(len(b) + 1))
    for i, char_a in enumerate(a, start=1):
        current = [i]
        for j, char_b in enumerate(b, start=1):
            current.append(min(
                previous[j] + 1,                      # deletion
                current[j - 1] + 1,                   # insertion
                previous[j - 1] + (char_a != char_b),  # substitution
            ))
        previous = current
    return previous[-1]

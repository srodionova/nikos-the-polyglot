"""CEFR word lists for suggesting words at the learner's level.

English comes from the KELLY project's list (https://ssharoff.github.io/kelly/). The Greek
KELLY list (CC BY-NC-SA, CLARIN:EL) has no direct download, so it's a file placed in the data
directory by hand. Without it Greek levels are estimated: forms from a frequency list are
counted per dictionary word, and the ranking is cut into KELLY-sized levels.

Stored as a TSV of level, lemma, part of speech, most useful first within a level.
"""

import csv
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import openpyxl
import xlrd

from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.dictionary.store import DictionaryStore

# Size of each level in the English KELLY list
LEVEL_SIZES = {"A1": 800, "A2": 900, "B1": 1400, "B2": 1100, "C1": 950, "C2": 2400}
LEVELS = tuple(LEVEL_SIZES)

_KELLY_POS = {
    "noun": PartOfSpeech.NOUN,
    "verb": PartOfSpeech.VERB,
    "modal verb": PartOfSpeech.VERB,
    "adjective": PartOfSpeech.ADJECTIVE,
    "adverb": PartOfSpeech.ADVERB,
}


_GREEK_POS = {
    "ουσιαστικό": PartOfSpeech.NOUN,
    "ρήμα": PartOfSpeech.VERB,
    "επίθετο": PartOfSpeech.ADJECTIVE,
    "επίρρημα": PartOfSpeech.ADVERB,
}


@dataclass(frozen=True)
class LevelWord:
    level: str
    lemma: str
    part_of_speech: PartOfSpeech


def read_kelly(path: Path) -> list[LevelWord]:
    """A KELLY .xls: ID number, Word, Part of Speech, CEFR ("“A1”"), Points."""

    sheet = xlrd.open_workbook(path).sheet_by_index(0)
    words = []
    for row in range(1, sheet.nrows):
        _, lemma, pos, level, _ = sheet.row_values(row)
        level = level.strip('“”" ')
        if level in LEVEL_SIZES and isinstance(lemma, str) and lemma.strip():
            part_of_speech = _KELLY_POS.get(pos.strip().lower(), PartOfSpeech.OTHER)
            words.append(LevelWord(level, lemma.strip(), part_of_speech))
    return words


def read_greek_kelly(path: Path, store: DictionaryStore) -> list[LevelWord]:
    """The Greek KELLY .xlsx: ID (frequency rank, empty for rare words), frequency, ‰, CEF level,
    lemma ("αβγό, αυγό": spelling variants), multi-word expression, part of speech. Most frequent first."""

    rows = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True)
    next(rows)

    ranked = []
    for rank, _, _, level, lemma, phrase, pos, *_ in rows:
        text = lemma or phrase
        if level in LEVEL_SIZES and text:
            variants = [variant.strip() for variant in text.split(",")]
            known = [variant for variant in variants if store.lookup(variant, limit=1)]
            part_of_speech = _GREEK_POS.get((pos or "").strip().lower(), PartOfSpeech.OTHER)
            ranked.append((rank is None, rank, LevelWord(level, (known or variants)[0], part_of_speech)))

    ranked.sort(key=lambda item: item[:2] if item[1] is not None else (True, 0))
    return [word for *_, word in ranked]


def from_frequency(path: Path, store: DictionaryStore) -> list[LevelWord]:
    """Estimated levels from a "word count" file: each form counts towards its dictionary word."""

    counts: Counter[tuple[str, PartOfSpeech]] = Counter()
    with path.open(encoding="utf-8") as file:
        for line in file:
            form, count = line.split()
            matches = store.lookup(form, limit=1)
            if matches:
                card = matches[0].card
                # Capitalized: names, which subtitles are full of
                if len(card.lemma) > 1 and card.lemma[0].islower():
                    counts[(card.lemma, card.part_of_speech)] += int(count)

    ranked = [key for key, _ in counts.most_common()]
    words = []
    start = 0
    for level, size in LEVEL_SIZES.items():
        words += [LevelWord(level, lemma, pos) for lemma, pos in ranked[start:start + size]]
        start += size
    return words


def write_levels(words: list[LevelWord], output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, delimiter="\t", lineterminator="\n")
        writer.writerows((word.level, word.lemma, word.part_of_speech.value) for word in words)


class LevelList:

    def __init__(self, path: Path):
        if not path.exists():
            raise FileNotFoundError(path)

        with path.open(encoding="utf-8", newline="") as file:
            self._words = [
                LevelWord(level, lemma, PartOfSpeech(pos))
                for level, lemma, pos in csv.reader(file, delimiter="\t")
            ]

    def words(self, level: str) -> list[LevelWord]:
        return [word for word in self._words if word.level == level]

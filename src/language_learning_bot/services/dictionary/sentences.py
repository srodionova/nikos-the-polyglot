"""Example sentences from Tatoeba (https://tatoeba.org, CC BY 2.0 FR), found by word form.

Built by import-dictionary from Tatoeba's per-language exports:

    sentences(id, text, translation, length)  -- length: in words
    sentence_words(word, sentence_id)         -- each lowercase word of the sentence
"""

import bz2
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Iterator
from pathlib import Path

from language_learning_bot.services.cards.models import Example

MIN_WORDS = 4
MAX_WORDS = 12
MAX_CHARACTERS = 90
# Long enough to show the word in use, short enough to read during a review
BEST_LENGTH = 7

_WORD = re.compile(r"[^\W\d_]+")

SCHEMA = """
CREATE TABLE sentences (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    translation TEXT NOT NULL,
    length INTEGER NOT NULL
);
CREATE TABLE sentence_words (
    word TEXT NOT NULL,
    sentence_id INTEGER NOT NULL REFERENCES sentences(id),
    PRIMARY KEY (word, sentence_id)
) WITHOUT ROWID;
"""


def _words(text: str) -> list[str]:
    return [match.lower() for match in _WORD.findall(unicodedata.normalize("NFC", text))]


def _rows(path: Path) -> Iterator[list[str]]:
    with bz2.open(path, "rt", encoding="utf-8") as file:
        for line in file:
            yield line.rstrip("\n").split("\t")


def build_sentences(study: Path, translations: Path, links: Path, output: Path) -> int:
    """Write short study-language sentences that have a translation; returns how many.

    `study`, `translations`: id, language, text. `links`: study sentence id, translation id.
    """
    linked: dict[int, int] = {}
    for study_id, translation_id in _rows(links):
        linked.setdefault(int(study_id), int(translation_id))

    chosen: list[tuple[int, str, list[str]]] = []
    for sentence_id, _, text in _rows(study):
        words = _words(text)
        if int(sentence_id) in linked and MIN_WORDS <= len(words) <= MAX_WORDS and len(text) <= MAX_CHARACTERS:
            chosen.append((int(sentence_id), unicodedata.normalize("NFC", text), words))

    wanted = {linked[sentence_id] for sentence_id, _, _ in chosen}
    translated = {
        int(sentence_id): text
        for sentence_id, _, text in _rows(translations)
        if int(sentence_id) in wanted
    }

    temporary = output.with_suffix(".building")
    temporary.unlink(missing_ok=True)
    connection = sqlite3.connect(temporary)
    connection.executescript(SCHEMA)

    count = 0
    for sentence_id, text, words in chosen:
        translation = translated.get(linked[sentence_id])
        if translation is None:
            continue
        connection.execute(
            "INSERT INTO sentences (id, text, translation, length) VALUES (?, ?, ?, ?)",
            (sentence_id, text, translation, len(words)),
        )
        connection.executemany(
            "INSERT OR IGNORE INTO sentence_words (word, sentence_id) VALUES (?, ?)",
            [(word, sentence_id) for word in words],
        )
        count += 1

    connection.commit()
    connection.close()
    temporary.replace(output)
    return count


class SentenceIndex:

    def __init__(self, path: Path):
        if not path.exists():
            raise FileNotFoundError(path)

        # Read-only; lookups run in a worker thread
        self._connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)

    def find(self, forms: Iterable[str], limit: int = 2) -> list[Example]:
        """Sentences using any of the word's `forms` (exact spelling, accents included), best first."""

        wanted = {form.lower() for form in forms}
        if not wanted:
            return []

        placeholders = ",".join("?" * len(wanted))
        rows = self._connection.execute(
            f"""
            SELECT DISTINCT s.id, s.text, s.translation
            FROM sentence_words w JOIN sentences s ON s.id = w.sentence_id
            WHERE w.word IN ({placeholders})
            ORDER BY ABS(s.length - ?), s.id
            LIMIT ?
            """,
            (*wanted, BEST_LENGTH, limit),
        ).fetchall()

        examples = []
        for _, text, translation in rows:
            word_form = next(match for match in _WORD.findall(text) if match.lower() in wanted)
            examples.append(Example(text=text, translation=translation, word_form=word_form))
        return examples

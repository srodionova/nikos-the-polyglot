"""Read-only access to an offline dictionary built by the importer.

Schema:
    entries(id, lemma, pos, sense_count, card)   -- card: CardData as JSON
    forms(key, entry_id, form, description, is_lemma)
        key: normalized form; description: e.g. "first-person singular simple past"
    meta(key, value)
"""

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from language_learning_bot.services.cards.models import CardData
from language_learning_bot.services.dictionary.normalize import normalize

SCHEMA = """
CREATE TABLE entries (
    id INTEGER PRIMARY KEY,
    lemma TEXT NOT NULL,
    pos TEXT NOT NULL,
    sense_count INTEGER NOT NULL,
    card TEXT NOT NULL
);
CREATE TABLE forms (
    key TEXT NOT NULL,
    entry_id INTEGER NOT NULL REFERENCES entries(id),
    form TEXT NOT NULL,
    description TEXT,
    is_lemma INTEGER NOT NULL,
    PRIMARY KEY (key, entry_id, form)
) WITHOUT ROWID;
CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


@dataclass
class Match:
    card: CardData
    form: str                # the stored form that matched the input
    description: str | None  # grammatical description of `form`, if it isn't the lemma
    is_lemma: bool


class DictionaryStore:

    def __init__(self, path: Path):
        if not path.exists():
            raise FileNotFoundError(path)

        # Read-only; lookups run in a worker thread
        self._connection = sqlite3.connect(
            f"file:{path}?mode=ro",
            uri=True,
            check_same_thread=False,
        )

    def lookup(self, text: str, limit: int = 5) -> list[Match]:
        """Entries that have `text` as their lemma or one of their forms, best first."""

        text = text.strip()
        rows = self._connection.execute(
            """
            SELECT e.id, e.card, f.form, f.description, f.is_lemma
            FROM forms f JOIN entries e ON e.id = f.entry_id
            WHERE f.key = ?
            """,
            (normalize(text),),
        ).fetchall()

        def rank(row):
            entry_id, _, form, _, is_lemma = row
            exact = form.lower() == text.lower()
            # Entry ids follow Wiktionary page order, where the main part of speech comes first
            return (not exact, not is_lemma, entry_id)

        matches = []
        seen_cards = set()
        for _, card_json, form, description, is_lemma in sorted(rows, key=rank):
            # The same entry can match through several identical-looking forms
            if card_json in seen_cards:
                continue
            seen_cards.add(card_json)
            matches.append(Match(CardData.model_validate_json(card_json), form, description, bool(is_lemma)))

        return matches[:limit]

    def suggest(self, text: str, limit: int = 5) -> list[str]:
        """Lemmas starting with `text` (accent-insensitive), for "did you mean" hints."""

        prefix = normalize(text)
        if len(prefix) < 3:
            return []

        rows = self._connection.execute(
            """
            SELECT DISTINCT e.lemma
            FROM forms f JOIN entries e ON e.id = f.entry_id
            WHERE f.key >= ? AND f.key < ? AND f.is_lemma = 1
            ORDER BY e.sense_count DESC
            LIMIT ?
            """,
            (prefix, prefix + "￿", limit),
        ).fetchall()

        return [lemma for (lemma,) in rows]

    def meta(self) -> dict[str, str]:
        return dict(self._connection.execute("SELECT key, value FROM meta"))

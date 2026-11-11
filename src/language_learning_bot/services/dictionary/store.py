"""Read-only access to an offline dictionary built by the importer.

Schema:
    entries(id, lemma, pos, sense_count, card)   -- card: CardData as JSON
    forms(key, entry_id, form, description, is_lemma)
        key: normalized form; description: e.g. "first-person singular simple past"
    meta(key, value)
"""

import itertools
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import process
from rapidfuzz.distance import OSA

from language_learning_bot.models.word import PartOfSpeech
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


# Phrase lookup by the dictionary forms of its words: longer input isn't a set phrase
MAX_PHRASE_WORDS = 6
MAX_LEMMAS_PER_WORD = 3
MAX_PHRASE_COMBINATIONS = 50


@dataclass
class Match:
    card: CardData
    form: str                # the stored form that matched the input
    description: str | None  # grammatical description of `form`, if it isn't the lemma
    is_lemma: bool
    sense_count: int = 0     # number of meanings: a rough stand-in for how common the word is


def max_typos(sound: str) -> int:
    """Allowed differences for a typo match. Short words are within one letter of too many
    others, so they only match spellings that sound the same."""
    if len(sound) < 4:
        return 0
    return 1 if len(sound) < 7 else 2


class DictionaryStore:

    def __init__(self, path: Path, sound_key: Callable[[str], str] = normalize):
        """`sound_key`: the language's spelling-to-sound key for typo matching (see LanguageProfile.sound_key)."""
        if not path.exists():
            raise FileNotFoundError(path)
        self._sound_key = sound_key

        # Read-only; lookups run in a worker thread
        self._connection = sqlite3.connect(
            f"file:{path}?mode=ro",
            uri=True,
            check_same_thread=False,
        )

        # For typo-tolerant lookups: every stored form grouped by how it sounds
        self._keys_by_sound: dict[str, list[str]] = defaultdict(list)
        for (key,) in self._connection.execute("SELECT DISTINCT key FROM forms"):
            self._keys_by_sound[sound_key(key)].append(key)
        self._sounds = list(self._keys_by_sound)

    def lookup(self, text: str, limit: int = 5) -> list[Match]:
        """Entries that have `text` as their lemma or one of their forms, best first."""

        text = text.strip()
        rows = self._connection.execute(
            """
            SELECT e.id, e.card, e.sense_count, f.form, f.description, f.is_lemma
            FROM forms f JOIN entries e ON e.id = f.entry_id
            WHERE f.key = ?
            """,
            (normalize(text),),
        ).fetchall()

        def rank(row):
            entry_id, _, _, form, _, is_lemma = row
            exact = form.lower() == text.lower()
            # Entry ids follow Wiktionary page order, where the main part of speech comes first
            return (not exact, not is_lemma, entry_id)

        matches = []
        seen_cards = set()
        for _, card_json, sense_count, form, description, is_lemma in sorted(rows, key=rank):
            # The same entry can match through several identical-looking forms
            if card_json in seen_cards:
                continue
            seen_cards.add(card_json)
            matches.append(Match(
                CardData.model_validate_json(card_json), form, description, bool(is_lemma), sense_count,
            ))

        return matches[:limit]

    def lookup_phrase(self, text: str, limit: int = 5) -> list[Match]:
        """Phrases whose words are the dictionary forms of the words of `text`: "took part"
        finds "take part", "kicked the bucket" finds "kick the bucket"."""

        words = text.split()
        if len(words) < 2 or len(words) > MAX_PHRASE_WORDS:
            return []

        # Each word as typed, plus the dictionary forms it can be a form of
        options = []
        for word in words:
            lemmas = [word]
            for match in self.lookup(word, limit=10):
                if not match.is_lemma and " " not in match.card.lemma and match.card.lemma not in lemmas:
                    lemmas.append(match.card.lemma)
            options.append(lemmas[:MAX_LEMMAS_PER_WORD + 1])

        matches = []
        seen = set()
        for combination in itertools.islice(itertools.product(*options), MAX_PHRASE_COMBINATIONS):
            if list(combination) == words:
                continue  # that's what lookup() already tried
            for match in self.lookup(" ".join(combination)):
                if match.is_lemma and match.card.lemma not in seen:
                    seen.add(match.card.lemma)
                    matches.append(match)
        return matches[:limit]

    def word_forms(self, lemma: str, part_of_speech: PartOfSpeech) -> set[str]:
        """Every one-word form of `lemma` (exact spelling), from the entries of that part of speech if any."""

        rows = self._connection.execute(
            """
            SELECT DISTINCT e.id, e.card
            FROM forms f JOIN entries e ON e.id = f.entry_id
            WHERE f.key = ? AND f.form = ? AND f.is_lemma = 1
            """,
            (normalize(lemma), lemma),
        ).fetchall()

        by_pos = {
            entry_id: CardData.model_validate_json(card).part_of_speech
            for entry_id, card in rows
        }
        entry_ids = [entry_id for entry_id, pos in by_pos.items() if pos == part_of_speech] or list(by_pos)

        forms = set()
        for entry_id in entry_ids:
            forms.update(
                form for (form,) in self._connection.execute("SELECT form FROM forms WHERE entry_id = ?", (entry_id,))
                if " " not in form
            )
        return forms

    def lookup_typo(self, text: str, limit: int = 5) -> list[Match]:
        """Closest entries for a word that isn't in the dictionary as typed.

        Compares how words sound first (γραφο = γράφω, θαλασα = θάλασσα), then allows
        1-2 more differences (γαρφω -> γράφω; swapped letters count as one). Ties go to
        fewer letter differences, then dictionary forms, then words with more meanings.
        """
        sound = self._sound_key(text)
        typed = normalize(text)
        if not sound:
            return []

        close_sounds = process.extract(
            sound, self._sounds, scorer=OSA.distance, score_cutoff=max_typos(sound), limit=50,
        )

        candidates = []
        for close_sound, sound_distance, _ in close_sounds:
            for key in self._keys_by_sound[close_sound]:
                letter_distance = OSA.distance(typed, key)
                for match in self.lookup(key):
                    candidates.append((sound_distance, letter_distance, not match.is_lemma, -match.sense_count, match))

        candidates.sort(key=lambda candidate: candidate[:4])

        matches = []
        seen_cards = set()
        for *_, match in candidates:
            card_json = match.card.model_dump_json()
            if card_json not in seen_cards:
                seen_cards.add(card_json)
                matches.append(match)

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

"""Build the offline dictionary for a study language from kaikki.org (Wiktionary) data.

    uv run import-dictionary el            # download (cached) and build data/dictionary-el.db
    uv run import-dictionary el --refresh  # re-download the source data first

It also downloads the language's WikDict English dictionary (data/translations-el.sqlite3),
used as is, so words can be added by their English translation, and builds example sentences
from Tatoeba (data/sentences-el.sqlite3) and a list of words per level (data/levels-el.tsv).
"""

import argparse
import shutil
import sqlite3
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from language_learning_bot.config import settings
from language_learning_bot.languages import STUDY_LANGUAGES
from language_learning_bot.languages.base import LanguageProfile
from language_learning_bot.services.dictionary.levels import (
    from_frequency,
    read_greek_kelly,
    read_kelly,
    write_levels,
)
from language_learning_bot.services.dictionary.normalize import normalize
from language_learning_bot.services.dictionary.sentences import build_sentences
from language_learning_bot.services.dictionary.store import SCHEMA, DictionaryStore

TATOEBA_URL = "https://downloads.tatoeba.org/exports/per_language"

# Most informative tags first; "indicative" is the default mood, so it's left out
TAG_ORDER = [
    "first-person", "second-person", "third-person",
    "singular", "plural",
    "nominative", "genitive", "accusative", "vocative",
    "masculine", "feminine", "neuter",
    "present", "imperfect", "past", "future",
    "dependent", "perfective", "imperfective",
    "active", "passive",
    "subjunctive", "imperative", "participle", "gerund",
]


def dictionary_path(language_code: str) -> Path:
    return Path(settings.dictionary_dir) / f"dictionary-{language_code}.db"


def translations_path(language_code: str) -> Path:
    return Path(settings.dictionary_dir) / f"translations-{language_code}.sqlite3"


def sentences_path(language_code: str) -> Path:
    return Path(settings.dictionary_dir) / f"sentences-{language_code}.sqlite3"


def levels_path(language_code: str) -> Path:
    return Path(settings.dictionary_dir) / f"levels-{language_code}.tsv"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("language", choices=sorted(STUDY_LANGUAGES))
    parser.add_argument("--refresh", action="store_true", help="re-download the source data")
    args = parser.parse_args(argv)

    language = STUDY_LANGUAGES[args.language]
    sources = download(language, refresh=args.refresh)
    output = dictionary_path(language.code)

    stats = build(language, sources, output)
    print(f"Built {output}: {stats['entries']} entries, {stats['forms']} forms")

    if language.translations_url is not None:
        _fetch(language.translations_url, translations_path(language.code), args.refresh)

    import_sentences(language, args.refresh)
    import_levels(language, args.refresh)


def import_levels(language: LanguageProfile, refresh: bool = False) -> None:
    directory = Path(settings.dictionary_dir)
    store = DictionaryStore(dictionary_path(language.code), language.sound_key)
    if language.kelly_file is not None and (directory / language.kelly_file).exists():
        words = read_greek_kelly(directory / language.kelly_file, store)
    elif language.kelly_url is not None:
        words = read_kelly(_fetch(language.kelly_url, directory / f"kelly-{language.code}.xls", refresh))
    elif language.frequency_url is not None:
        source = _fetch(language.frequency_url, directory / f"frequency-{language.code}.txt", refresh)
        words = from_frequency(source, store)
    else:
        return

    output = levels_path(language.code)
    write_levels(words, output)
    print(f"Built {output}: {len(words)} words")


def import_sentences(language: LanguageProfile, refresh: bool = False) -> None:
    if language.tatoeba_codes is None:
        return

    study, translation = language.tatoeba_codes
    directory = Path(settings.dictionary_dir)
    studied = _fetch(f"{TATOEBA_URL}/{study}/{study}_sentences.tsv.bz2", directory / f"tatoeba-{study}.tsv.bz2", refresh)
    translated = _fetch(
        f"{TATOEBA_URL}/{translation}/{translation}_sentences.tsv.bz2",
        directory / f"tatoeba-{translation}.tsv.bz2",
        refresh,
    )
    links = _fetch(
        f"{TATOEBA_URL}/{study}/{study}-{translation}_links.tsv.bz2",
        directory / f"tatoeba-{study}-{translation}.tsv.bz2",
        refresh,
    )

    output = sentences_path(language.code)
    count = build_sentences(studied, translated, links, output)
    print(f"Built {output}: {count} sentences")


def download(language: LanguageProfile, refresh: bool = False) -> dict[str, Path]:
    if not language.dictionary_sources:
        sys.exit(f"No dictionary source configured for {language.name}")

    return {
        name: _fetch(url, Path(settings.dictionary_dir) / f"{name}-{language.code}.jsonl.gz", refresh)
        for name, url in language.dictionary_sources.items()
    }


def _fetch(url: str, target: Path, refresh: bool) -> Path:
    if target.exists() and not refresh:
        print(f"Using cached {target} (pass --refresh to re-download)")
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    print(f"Downloading {url} ...")

    with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as file:
        shutil.copyfileobj(response, file)

    partial.replace(target)
    return target


def build(language: LanguageProfile, sources: dict[str, Path], output: Path) -> dict[str, int]:
    """Parse the JSONL sources (named as in language.dictionary_sources) and write a fresh SQLite
    dictionary to `output`."""

    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".building")
    temporary.unlink(missing_ok=True)

    connection = sqlite3.connect(temporary)
    connection.executescript(SCHEMA)

    # lemma -> [(entry_id, pos)], to resolve "form of" entries once all headwords are known
    headwords: dict[str, list[tuple[int, str]]] = {}
    # (form, lemma, kaikki pos, description) from entries like έγραψα -> γράφω
    pointers: list[tuple[str, str, str, str]] = []

    for entry in language.dictionary_entries(sources):
        card = language.card_from_wiktionary(entry)

        if card is None:
            pointers.extend(_pointer_rows(entry))
            continue

        sense_count = sum(1 for sense in entry.get("senses", []) if sense.get("glosses"))
        entry_id = connection.execute(
            "INSERT INTO entries (lemma, pos, sense_count, card) VALUES (?, ?, ?, ?)",
            (card.lemma, card.part_of_speech.value, sense_count, card.model_dump_json()),
        ).lastrowid
        headwords.setdefault(card.lemma, []).append((entry_id, entry.get("pos")))

        # Lemma row first, so a table form identical to the lemma is ignored
        connection.executemany(
            "INSERT OR IGNORE INTO forms (key, entry_id, form, description, is_lemma) VALUES (?, ?, ?, ?, ?)",
            [(normalize(card.lemma), entry_id, card.lemma, None, 1)]
            + [
                (normalize(form), entry_id, form, _describe(tags), 0)
                for form, tags in language.wiktionary_forms(entry)
            ],
        )

    # Inflected-form entries carry Wiktionary's own descriptions; they win over generated ones.
    # A form can have several (δρόμοι: nominative plural, vocative plural); keep the first, most common one.
    described: set[tuple[str, int]] = set()
    for form, lemma, pos, description in pointers:
        candidates = headwords.get(lemma, [])
        same_pos = [entry_id for entry_id, entry_pos in candidates if entry_pos == pos]
        entry_ids = [
            entry_id for entry_id in same_pos or [entry_id for entry_id, _ in candidates]
            if (form, entry_id) not in described
        ]
        described.update((form, entry_id) for entry_id in entry_ids)
        connection.executemany(
            """
            INSERT INTO forms (key, entry_id, form, description, is_lemma) VALUES (?, ?, ?, ?, 0)
            ON CONFLICT (key, entry_id, form) DO UPDATE SET description = excluded.description
            WHERE forms.is_lemma = 0
            """,
            [
                (normalize(form), entry_id, form, description)
                for entry_id in entry_ids
            ],
        )

    connection.executemany(
        "INSERT INTO meta (key, value) VALUES (?, ?)",
        [
            ("language", language.code),
            ("source", " + ".join(language.dictionary_sources.values()) or ", ".join(map(str, sources.values()))),
            ("built_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
        ],
    )
    connection.commit()

    stats = {
        "entries": connection.execute("SELECT COUNT(*) FROM entries").fetchone()[0],
        "forms": connection.execute("SELECT COUNT(*) FROM forms").fetchone()[0],
    }
    connection.execute("VACUUM")
    connection.close()

    temporary.replace(output)
    return stats


def _pointer_rows(entry: dict) -> list[tuple[str, str, str, str]]:
    rows = []
    for sense in entry.get("senses", []):
        for target in sense.get("form_of", []) + sense.get("alt_of", []):
            gloss = sense.get("glosses", [""])[-1]
            # "first-person singular simple past of γράφω (gráfo)" -> "first-person singular simple past"
            description = gloss.rsplit(" of ", 1)[0] if " of " in gloss else gloss
            rows.append((entry["word"], target["word"], entry.get("pos"), description))
    return rows


def _describe(tags: list[str]) -> str | None:
    ordered = [tag for tag in TAG_ORDER if tag in tags]
    return " ".join(ordered) or None


if __name__ == "__main__":
    main()

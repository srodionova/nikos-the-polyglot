"""English cards for Russian speakers, from two Wiktionary editions (kaikki.org JSONL).

- Russian Wiktionary's English entries (source "ruwiktionary"): which words there are, their
  Russian meanings (main one first) and examples with Russian translations.
- English Wiktionary (source "kaikki"): reliable forms (went, gone; children; better, best),
  pronunciation and more English examples. Russian Wiktionary's forms are often missing or broken.

merge_sources() joins them: each Russian Wiktionary entry gets an "en" key with the matching
English Wiktionary entry's headword forms, sounds and examples.
"""

import gzip
import json
import re
from collections.abc import Iterator
from pathlib import Path

from language_learning_bot.languages.base import read_jsonl
from language_learning_bot.languages.wiktionary import bold_form, is_form_entry, is_pointer_sense
from language_learning_bot.models.word import PartOfSpeech
from language_learning_bot.services.cards.models import CardData, Example

POS_MAP = {
    "noun": PartOfSpeech.NOUN,
    "verb": PartOfSpeech.VERB,
    "adj": PartOfSpeech.ADJECTIVE,
    "adv": PartOfSpeech.ADVERB,
    **{
        pos: PartOfSpeech.OTHER
        for pos in ["phrase", "prep_phrase", "prep", "pron", "conj", "intj", "num", "det", "particle"]
    },
}

# Forms with these tags aren't the ones to learn (goed, yode, childer)
DISPREFERRED_TAGS = {
    "obsolete", "archaic", "nonstandard", "dialectal", "rare", "dated", "humorous", "childish",
    "alternative", "misspelling", "pronunciation-spelling", "colloquial", "Internet", "slang",
}

# Russian dictionary labels in front of a meaning: "зоол. собака", "амер., разг. потрясающий"
_LABEL = re.compile(r"^\(?([а-яёА-ЯЁ]{2,12}\.)\)?,?\s+")
_FOOTNOTE = re.compile(r"\s*\[\d+\]")
# Meanings marked like this go after the others
_MINOR_LABELS = {"устар.", "истор.", "редк.", "книжн.", "поэт.", "бран.", "архаич.", "диал."}

MAX_MEANINGS = 3
MAX_TRANSLATION_LENGTH = 100
MAX_EXAMPLES = 2
MAX_EXAMPLE_LENGTH = 120
_STRESS = "́"


def merge_sources(ruwiktionary: Path, kaikki: Path) -> Iterator[dict]:
    """Russian Wiktionary entries, each with an "en" key from the matching English Wiktionary entry."""

    entries = [entry for entry in read_jsonl(ruwiktionary) if entry.get("lang_code") == "en"]
    wanted = {(entry["word"], entry.get("pos")) for entry in entries}

    english: dict[tuple[str, str], dict] = {}
    with gzip.open(kaikki, "rt", encoding="utf-8") as lines:
        for line in lines:
            # English Wiktionary has every language; skip the others without parsing them
            if '"lang_code": "en"' not in line:
                continue
            entry = json.loads(line)
            key = (entry.get("word"), entry.get("pos"))
            if key in english or key not in wanted or entry.get("lang_code") != "en" or is_form_entry(entry):
                continue
            english[key] = {
                "forms": [form for form in entry.get("forms", []) if "source" not in form],
                "sounds": entry.get("sounds", []),
                "examples": _english_examples(entry),
            }

    for entry in entries:
        entry["en"] = english.get((entry["word"], entry.get("pos")), {})
        yield entry


def card_from_entry(entry: dict) -> CardData | None:
    part_of_speech = POS_MAP.get(entry.get("pos"))
    if part_of_speech is None:
        return None

    senses = [sense for sense in entry.get("senses", []) if sense.get("glosses") and not is_pointer_sense(sense)]
    translation = _translation(senses)
    if not translation:
        return None

    lemma = entry["word"]
    english = entry.get("en", {})
    forms = _card_forms(part_of_speech, english.get("forms") or entry.get("forms", []))

    ipa = _ipa(english.get("sounds", [])) or _ipa(entry.get("sounds", []))
    if ipa:
        forms["ipa"] = ipa

    return CardData(
        lemma=lemma,
        part_of_speech=part_of_speech,
        translation=translation,
        forms=forms,
        examples=_examples(senses, english.get("examples", [])),
    )


def lookup_forms(entry: dict) -> list[tuple[str, list[str]]]:
    """(form, tags) to find the entry by: went, gone, going; children; better, best."""
    forms = entry.get("en", {}).get("forms") or entry.get("forms", [])
    found = []
    for form in forms:
        tags = form.get("tags", [])
        if DISPREFERRED_TAGS & set(tags) or "table-tags" in tags:
            continue
        # Russian Wiktionary sometimes lists two forms in one: "got, gotten"
        for text in form["form"].split(", "):
            found.append((text, tags))
    return found


def _translation(senses: list[dict]) -> str:
    """Up to 3 meanings, minor ones (dated, rare…) last: "собака, пёс; кобель"."""
    meanings = []
    for index, sense in enumerate(senses):
        meaning, labels = _clean_gloss(sense["glosses"][-1])
        # "вариант receive": a spelling variant (recieve) is left to typo matching instead
        if meaning and not meaning.startswith("вариант "):
            meanings.append((bool(_MINOR_LABELS & labels), index, meaning))
    meanings.sort()

    # A word already given for an earlier meaning isn't repeated: "хороший; добрый", not "хороший; хороший, добрый"
    shown: set[str] = set()
    distinct = []
    for *_, meaning in meanings:
        words = [word for word in meaning.split(", ") if word not in shown]
        shown.update(words)
        if words:
            distinct.append(", ".join(words))

    translation = ""
    for meaning in distinct[:MAX_MEANINGS]:
        candidate = f"{translation}; {meaning}" if translation else meaning
        if len(candidate) > MAX_TRANSLATION_LENGTH and translation:
            break
        translation = candidate
    return translation


def _clean_gloss(gloss: str) -> tuple[str, set[str]]:
    """("собака, пёс", {"зоол."}) from "зоол. собака, пёс [1]"."""
    gloss = _FOOTNOTE.sub("", gloss).replace(_STRESS, "").strip()
    labels = set()
    while match := _LABEL.match(gloss):
        labels.add(match.group(1))
        gloss = gloss[match.end():]
    return gloss.lstrip("), ").rstrip(" ;,.").strip(), labels


def _card_forms(part_of_speech: PartOfSpeech, forms: list[dict]) -> dict[str, str]:
    def find(*tags: str) -> str | None:
        for form in forms:
            form_tags = set(form.get("tags", []))
            if form_tags == set(tags) and form["form"] != "no-table-tags":
                return form["form"]
        return None

    match part_of_speech:
        case PartOfSpeech.VERB:
            found = {"past": find("past"), "past_participle": find("past", "participle")}
        case PartOfSpeech.NOUN:
            found = {"plural": find("plural")}
        case PartOfSpeech.ADJECTIVE:
            # Only one-word forms (better, bigger): "more beautiful" is regular and needn't be learned
            found = {
                key: form
                for key, form in {"comparative": find("comparative"), "superlative": find("superlative")}.items()
                if form and not form.startswith(("more ", "most "))
            }
        case _:
            found = {}

    return {key: form for key, form in found.items() if form}


def _ipa(sounds: list[dict]) -> str | None:
    """British pronunciation if given, else American, else the first one."""
    with_ipa = [sound for sound in sounds if sound.get("ipa")]
    for preferred in ({"Received-Pronunciation", "UK"}, {"General-American", "US"}):
        for sound in with_ipa:
            if preferred & set(sound.get("tags", [])):
                return sound["ipa"]
    return with_ipa[0]["ipa"] if with_ipa else None


def _examples(senses: list[dict], english_examples: list[dict]) -> list[Example]:
    """Russian Wiktionary's examples (they come with a translation) first, then English-only ones."""
    examples = []
    for sense in senses:
        for example in sense.get("examples", []):
            text = example.get("text", "").strip()
            translation = example.get("translation", "").replace(_STRESS, "").strip()
            if text and translation and len(text) <= MAX_EXAMPLE_LENGTH and "//" not in text:
                examples.append(Example(
                    text=text, translation=translation, word_form=bold_form(text, example.get("bold_text_offsets")),
                ))

    for example in english_examples:
        if example["text"] not in [e.text for e in examples]:
            examples.append(Example(**example))

    return examples[:MAX_EXAMPLES]


def _english_examples(entry: dict) -> list[dict]:
    """Short usage examples (not literary quotations) from the first meanings, without translation."""
    examples = []
    for sense in entry.get("senses", [])[:5]:
        for example in sense.get("examples", []):
            text = example.get("text", "").strip()
            if example.get("type") == "example" and text and len(text) <= MAX_EXAMPLE_LENGTH:
                examples.append({
                    "text": text,
                    "translation": "",
                    "word_form": bold_form(text, example.get("bold_text_offsets")),
                })
            if len(examples) == MAX_EXAMPLES:
                return examples
    return examples

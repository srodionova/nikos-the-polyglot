"""Generated Greek forms from the modern-greek-inflexion library (MIT).

Used at dictionary build time to fill what English Wiktionary lacks: verb forms for
pages without a conjugation table, and adjective tables that are missing or broken.
The library returns every variant as an unordered set, including archaic ones, and is
right ~95% of the time (checked against Wiktionary tables), so callers only take a
variant when it's unambiguous or consistent with forms known from Wiktionary.
"""

import logging
import unicodedata

from modern_greek_inflexion import Adjective, Verb

logger = logging.getLogger(__name__)

GENDERS = {"masculine": "masc", "feminine": "fem", "neuter": "neut"}
CELLS = {"nom_sg": ("sg", "nom"), "acc_sg": ("sg", "acc"), "nom_pl": ("pl", "nom"), "acc_pl": ("pl", "acc")}

_VOWELS = set("αεηιουω")


def verb_parts(lemma: str) -> tuple[set[str], set[str]]:
    """(past 1st person singular variants, dependent 1st person singular variants).

    Deponent verbs (έρχομαι) come back under "active" too, so active forms are used for all.
    Empty sets when the library can't conjugate the verb.
    """
    try:
        forms = Verb(lemma).all()
    except Exception:
        # The library raises on ~12% of verbs (unusual or irregular patterns)
        logger.debug("modern-greek-inflexion can't conjugate %r", lemma)
        return set(), set()

    past = _cell(forms, "aorist", "active", "ind", "sg", "pri")
    dependent = _cell(forms, "conjunctive", "active", "ind", "sg", "pri")
    return past, dependent


def adjective_table(lemma: str) -> dict[str, dict[str, str]] | None:
    """{gender: {nom_sg, acc_sg, nom_pl, acc_pl}} like Wiktionary-built cards, or None.

    Where the library offers several variants (τιτάνιους / τιτανίους), the one stressed
    on the same syllable as the lemma is taken; if that doesn't settle it, no table.
    """
    try:
        forms = Adjective(lemma).all()
    except Exception:
        logger.debug("modern-greek-inflexion can't decline %r", lemma)
        return None

    table = {}
    for gender, key in GENDERS.items():
        cells = {}
        for cell, (number, case) in CELLS.items():
            form = _same_stress(lemma, _cell(forms, "adj", number, key, case))
            if form is None:
                return None
            cells[cell] = form
        table[gender] = cells

    # Indeclinable (οβάλ, αντιτράστ): one form everywhere, a table would only be noise
    if len({form for cells in table.values() for form in cells.values()}) == 1:
        return None
    return table


def _cell(forms: dict, *path: str) -> set[str]:
    node = forms
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return set()
        node = node[key]
    return set(node) if isinstance(node, (set, list, tuple)) else set()


def _same_stress(lemma: str, variants: set[str]) -> str | None:
    if len(variants) == 1:
        return next(iter(variants))
    matching = [form for form in variants if _stress_position(form) == _stress_position(lemma)]
    return matching[0] if len(matching) == 1 else None


def _stress_position(word: str) -> int | None:
    """Index of the accented vowel, counted from the start of the word."""
    position = 0
    for char in unicodedata.normalize("NFD", word):
        if unicodedata.combining(char):
            if char == "́":
                return position - 1
            continue
        position += 1
    return None
